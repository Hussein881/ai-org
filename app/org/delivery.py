"""Outbox delivery: retried with backoff, never blocks the caller. Postgres stays the truth."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Alert, Outbox
from app.org import alerts, notify
from app.org.channels import ChannelError

log = logging.getLogger("aiorg.delivery")
NOTION_DOWN_AFTER = timedelta(hours=1)
MAX_BACKOFF_S = 3600
BATCH = 20


class Channel(Protocol):
    def write(self, alert: Alert, base_url: str, retry: bool) -> str: ...


@dataclass
class Delivered:
    sent: int = 0
    failed: int = 0
    deferred: int = 0


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** max(attempts - 1, 0), MAX_BACKOFF_S))


def deliver_due(
    db: Session, now: datetime, channels: dict[str, Channel | None], base_url: str
) -> Delivered:
    out = Delivered()
    settings = notify.get(db)
    quiet = settings.in_quiet_hours(now)
    rows = db.scalars(
        select(Outbox)
        .where(Outbox.status == "pending", Outbox.next_attempt_at <= now)
        .order_by(Outbox.next_attempt_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    for row in rows:
        alert = db.get(Alert, row.alert_id)
        if alert is None:  # FK with cascade: cannot happen
            continue
        channel = channels.get(row.channel)
        if quiet and alert.severity != "critical":
            row.next_attempt_at = settings.quiet_ends_after(now)  # critical bypasses quiet hours
            out.deferred += 1
            continue
        if channel is None:
            row.last_error, row.next_attempt_at = "not_configured", now + timedelta(hours=1)
            out.deferred += 1
            continue
        try:
            external = channel.write(alert, base_url, retry=row.attempts > 0)
        except ChannelError as e:
            row.attempts += 1
            row.last_error, row.next_attempt_at = e.kind[:200], now + backoff(row.attempts)
            out.failed += 1
            log.warning("%s delivery of alert %s failed (%s)", row.channel, alert.id, e.kind)
            continue
        row.attempts += 1
        row.status, row.sent_at, row.external_id, row.last_error = "sent", now, external[:100], None
        out.sent += 1
    db.commit()
    _escalate_notion_outage(db, now)
    return out


def _escalate_notion_outage(db: Session, now: datetime) -> None:
    """Notion failing for over an hour is itself a critical alert (which also goes to ntfy)."""
    stuck = db.scalar(
        select(Outbox)
        .where(
            Outbox.channel == "notion",
            Outbox.status == "pending",
            Outbox.attempts > 0,
            Outbox.created_at < now - NOTION_DOWN_AFTER,
        )
        .order_by(Outbox.created_at)
    )
    if stuck is None:
        return
    alerts.raise_alert(
        db,
        kind="notion.unreachable",
        severity="critical",
        title="Notion inbox unreachable for over an hour",
        body=f"Deliveries are queued and retrying (last error: {stuck.last_error}).",
        link="/alerts",
        evidence_kind="alert",
        evidence_id=stuck.alert_id,
        dedupe_key=f"notion-unreachable:{stuck.id}",
    )
    db.commit()
