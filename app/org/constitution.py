"""Constitution: founder-owned, versioned in the DB, injected into every gateway prompt prefix."""

import hashlib
import logging
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import ConstitutionVersion
from app.gateway.assemble import estimate_tokens
from app.gateway.types import DataClass
from app.org import alerts

log = logging.getLogger("aiorg.constitution")
MAX_TOKENS = 4000  # ARCH §Memory: <=4,000 tokens (conservative estimate)
DATA_CLASS: DataClass = "founder_private"  # it describes the founder


class ConstitutionError(ValueError):
    pass


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def current(db: Session) -> ConstitutionVersion | None:
    return db.scalar(select(ConstitutionVersion).order_by(ConstitutionVersion.version.desc()))


def versions(db: Session) -> list[ConstitutionVersion]:
    return list(
        db.scalars(select(ConstitutionVersion).order_by(ConstitutionVersion.version.desc()))
    )


def _add(db: Session, text: str, source: str, actor: str) -> ConstitutionVersion:
    text = text.strip() + "\n"
    if not text.strip():
        raise ConstitutionError("the constitution can't be empty")
    if estimate_tokens(text) > MAX_TOKENS:
        raise ConstitutionError(f"the constitution is over {MAX_TOKENS} tokens")
    latest = current(db)
    if latest is not None and latest.sha256 == _sha(text):
        return latest  # unchanged: no new version
    nxt = (db.scalar(select(func.max(ConstitutionVersion.version))) or 0) + 1
    row = ConstitutionVersion(
        version=nxt, text=text, sha256=_sha(text), source=source, actor=actor, data_class=DATA_CLASS
    )
    db.add(row)
    tasks.emit(db, "constitution.version", actor, payload={"version": nxt, "source": source})
    db.flush()
    return row


def save(db: Session, text: str, actor: str) -> ConstitutionVersion:
    """A founder edit from the Settings page."""
    try:
        row = _add(db, text, "founder", actor)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConstitutionError("someone else saved a version at the same time; reload") from None
    return row


HEADING = "## Founder corrections"


def append_line(db: Session, line: str, actor: str) -> ConstitutionVersion:
    """A founder correction adds one bullet under "Founder corrections" (never rewrites the
    rest). In the caller's transaction. Raises ConstitutionError (empty, too long)."""
    latest = current(db)
    text = latest.text.rstrip() if latest is not None else ""
    if HEADING not in text:
        text += f"\n\n{HEADING}"
    row = _add(db, f"{text}\n- {line}", "correction", actor)
    if latest is not None and row.id == latest.id:
        raise ConstitutionError("the Constitution already says this")
    return row


def load_file(db: Session, path: str | Path) -> ConstitutionVersion | None:
    """Imports the file when it changed since the last file import (the founder edited it).
    A Settings-page edit stays current until the file itself changes again."""
    p = Path(path)
    if not p.is_file():
        return current(db)
    text = p.read_text().strip() + "\n"
    last_file = db.scalar(
        select(ConstitutionVersion)
        .where(ConstitutionVersion.source == "file")
        .order_by(ConstitutionVersion.version.desc())
    )
    if last_file is not None and last_file.sha256 == _sha(text):
        return current(db)
    try:
        row = _add(db, text, "file", "founder-file")
        db.commit()
        return row
    except IntegrityError:  # the API and the worker started together; the other one won
        db.rollback()
        return current(db)
    except ConstitutionError as e:  # never block startup: keep the current version, tell him
        db.rollback()
        log.error("constitution file not loaded: %s", e)
        alert = alerts.raise_alert(
            db,
            kind="constitution.rejected",
            severity="warning",
            title="constitution/founder.md was not loaded",
            body=f"{e}. Agents keep using the current version until the file is fixed.",
            link="/settings",
            evidence_kind="alert",
            evidence_id="self",
            action_needed=True,
            dedupe_key=f"constitution-rejected:{_sha(text)}",
        )
        if alert is not None:
            alert.evidence_id = alert.id  # the alert is its own record
        db.commit()
        return current(db)
