"""Outbox delivery: retried with backoff, never blocks the caller. Postgres stays the truth.

Each row is claimed and its attempt recorded (committed) BEFORE the external call, so a crash after
a successful send is retried as a retry: the Notion channel then looks for the page it already
wrote instead of writing a second one."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import exists, select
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


def _claim(db: Session, now: datetime) -> Outbox | None:
    return db.scalar(
        select(Outbox)
        .where(Outbox.status == "pending", Outbox.next_attempt_at <= now)
        .order_by(Outbox.next_attempt_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def deliver_due(
    db: Session, now: datetime, channels: dict[str, Channel | None], base_url: str
) -> Delivered:
    out = Delivered()
    settings = notify.get(db)
    quiet = settings.in_quiet_hours(now)
    for _ in range(BATCH):
        row = _claim(db, now)
        if row is None:
            break
        alert = db.get(Alert, row.alert_id)
        channel = channels.get(row.channel)
        if alert is None:  # FK with cascade: cannot happen
            row.status = "sent"
            db.commit()
            continue
        if quiet and alert.severity != "critical":
            row.next_attempt_at = settings.quiet_ends_after(now)  # critical bypasses quiet hours
            row.failing_since = None  # the outage clock restarts after quiet hours
            db.commit()
            out.deferred += 1
            continue
        if channel is None:
            row.last_error, row.next_attempt_at = "not_configured", now + timedelta(hours=1)
            db.commit()
            out.deferred += 1
            continue
        # record the attempt first: a crash after the send must be retried as a retry
        previous = row.last_attempt_at
        row.attempts += 1
        row.last_attempt_at, row.next_attempt_at = now, now + backoff(row.attempts)
        retry, row_id = row.attempts > 1, row.id
        db.commit()
        try:
            external = channel.write(alert, base_url, retry=retry)
        except ChannelError as e:
            kind = e.kind
        except Exception as e:  # a bug or odd response must not roll back other rows
            kind = f"error_{type(e).__name__}"
        else:
            kind = ""
        row = db.get(Outbox, row_id, populate_existing=True)
        if row is None:
            continue
        if kind:
            row.last_error = kind[:200]
            restart = previous is None or settings.quiet_between(previous, now)
            row.failing_since = now if restart or row.failing_since is None else row.failing_since
            out.failed += 1
            log.warning("%s delivery of alert %s failed (%s)", row.channel, row.alert_id, kind)
        else:
            row.status, row.sent_at, row.external_id = "sent", now, external[:100]
            row.last_error = row.failing_since = None
            out.sent += 1
        db.commit()
    _escalate_notion_outage(db, now)
    return out


def _escalate_notion_outage(db: Session, now: datetime) -> None:
    """Notion failing for over an hour is a critical alert (which also goes to ntfy). It needs a
    row that has kept failing for an hour AND failed again in the last hour (rows held back by
    quiet hours are not attempts), and no Notion write succeeding meanwhile. One per day at most."""
    hour_ago = now - NOTION_DOWN_AFTER
    recent_success = exists().where(Outbox.channel == "notion", Outbox.sent_at > hour_ago)
    stuck = db.scalar(
        select(Outbox)
        .where(
            Outbox.channel == "notion",
            Outbox.status == "pending",
            Outbox.failing_since < hour_ago,
            Outbox.last_attempt_at > hour_ago,
            ~recent_success,
        )
        .order_by(Outbox.failing_since)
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
        dedupe_key=f"notion-unreachable:{now:%Y-%m-%d}",
    )
    db.commit()
