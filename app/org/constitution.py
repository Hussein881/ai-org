"""Constitution: founder-owned, versioned in the DB, injected into every gateway prompt prefix."""

import hashlib
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import ConstitutionVersion
from app.gateway.assemble import estimate_tokens
from app.gateway.types import DataClass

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
    row = _add(db, text, "founder", actor)
    db.commit()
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
