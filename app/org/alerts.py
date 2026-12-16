"""Alerts: Postgres is the record. Each alert queues one outbox row per channel it goes to."""

from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import Alert, Outbox
from app.gateway.redact import redact_text
from app.org import notify
from app.org.channels import ntfy_configured

Severity = Literal["info", "warning", "critical"]


def raise_alert(
    db: Session,
    *,
    kind: str,
    severity: Severity,
    title: str,
    body: str = "",
    role: str = "chief-of-staff",
    link: str,
    evidence_kind: str,
    evidence_id: str,
    action_needed: bool = False,
    dedupe_key: str | None = None,
    ntfy: bool | None = None,
    push: bool = False,  # S23: also send to the phone whatever the severity (the daily digest)
) -> Alert | None:
    """Adds the alert and its outbox rows to the caller's transaction. A repeated dedupe_key is a
    no-op (returns None). Text is redacted first: nothing secret-looking leaves Postgres."""
    if dedupe_key is not None and db.scalar(select(Alert.id).where(Alert.dedupe_key == dedupe_key)):
        return None
    alert = Alert(
        kind=kind,
        severity=severity,
        title=redact_text(title)[:200],
        body=redact_text(body),
        role=role,
        link=link,
        evidence_kind=evidence_kind,
        evidence_id=evidence_id,
        action_needed=action_needed,
        dedupe_key=dedupe_key,
        data_class="founder_private",
    )
    try:
        with db.begin_nested():  # a concurrent writer with the same dedupe_key wins
            db.add(alert)
            db.flush()
    except IntegrityError:
        return None
    db.add(Outbox(alert_id=alert.id, channel="notion", data_class=alert.data_class))
    wants_ntfy = (
        push or severity == "critical" or (action_needed and notify.get(db).ntfy_action_items)
    )
    if wants_ntfy and (ntfy if ntfy is not None else ntfy_configured()):
        db.add(Outbox(alert_id=alert.id, channel="ntfy", data_class=alert.data_class))
    tasks.emit(
        db, "alert.created", role, payload={"id": alert.id, "severity": severity, "kind": kind}
    )
    return alert


def unread_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Alert).where(Alert.read_at.is_(None))) or 0
