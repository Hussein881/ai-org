"""The worker's per-minute operations tick (S13): health snapshot and alerts, log rotation, the
nightly backup (retried up to 3 times a day, an hour apart) and a weekly restore test.

Backups run during an emergency stop too: they protect data and send nothing outside the host.
Events are the history: `backup.completed|failed`, `restore_test.completed|failed`."""

import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Alert, Event
from app.ops import backup, build_log, cli_auth, deploy, health, offsite, watchdog
from app.org import alerts

log = logging.getLogger("aiorg.ops")
ACTOR = "operations"
LINK = "/health"
MAX_ATTEMPTS = 3
RETRY_AFTER = timedelta(hours=1)
RESTORE_EVERY = timedelta(days=7)
STALE_AFTER = timedelta(hours=36)
RAM_LOW_TICKS = 10
DISK_LOW_FRACTION = 0.10


@dataclass
class OpsState:
    ram_low_streak: int = 0
    started_at: datetime | None = None  # first tick: the staleness clock while no set exists
    cli_watch: bool = False  # S16: the worker turns it on; tests and the e2e stack leave it off
    cli_cache: dict[str, dict[str, Any]] = field(default_factory=dict)  # last status probes
    cli_entries: list[dict[str, Any]] = field(default_factory=list)  # for the post-backup refresh
    build_pos: build_log.LogPosition = field(default_factory=build_log.LogPosition)  # S18
    deploy_proc: "subprocess.Popen[bytes] | None" = None  # S21: the ai-org deploy child, if any
    git_push: bool = False  # S23: the worker turns it on; tests and the e2e stack never push


class StepError(Exception):
    """A tick step failed; the message is safe to show (names, no data)."""


def _event(db: Session, kind: str, payload: dict[str, Any], at: datetime) -> Event:
    """Stamped with the tick's time, so scheduling decisions and the record agree."""
    ev = Event(kind=kind, actor=ACTOR, payload=payload, created_at=at)
    db.add(ev)
    db.flush()
    return ev


def _events_since(db: Session, kinds: tuple[str, ...], since: datetime) -> list[Event]:
    return list(
        db.scalars(
            select(Event)
            .where(Event.kind.in_(kinds), Event.created_at >= since)
            .order_by(Event.created_at)
        )
    )


def due_window(now: datetime, at: str) -> datetime | None:
    """Today's backup time (UTC) if it has passed, else None."""
    hh, mm = (int(x) for x in at.split(":"))
    start = datetime.combine(now.date(), time(hh, mm), tzinfo=UTC)
    return start if now >= start else None


def backup_due(db: Session, now: datetime, settings: Settings) -> bool:
    start = due_window(now, settings.backup_time)
    if start is None:
        return False
    today = _events_since(db, ("backup.completed", "backup.failed"), start)
    if any(e.kind == "backup.completed" for e in today):
        return False
    failed = [e for e in today if e.kind == "backup.failed"]
    return len(failed) < MAX_ATTEMPTS and (not failed or now - failed[-1].created_at >= RETRY_AFTER)


def restore_due(db: Session, now: datetime) -> bool:
    return not _events_since(db, ("restore_test.completed",), now - RESTORE_EVERY)


def _alert(
    db: Session,
    ev: Event,
    *,
    kind: str,
    title: str,
    body: str,
    day: str,
    severity: alerts.Severity = "warning",
) -> None:
    alerts.raise_alert(
        db,
        kind=kind,
        severity=severity,
        title=title,
        body=body,
        link=LINK,
        evidence_kind="event",
        evidence_id=ev.id,
        action_needed=True,
        dedupe_key=f"{kind}:{day}",
    )


def nightly(
    db: Session,
    engine: Engine,
    settings: Settings,
    now: datetime,
    *,
    take: Callable[..., backup.BackupSet] = backup.run_backup,
    verify: Callable[..., dict[str, Any]] = backup.restore_test,
) -> str | None:
    """Runs the backup if due, then retention, then the weekly restore test. Returns what ran."""
    if not backup_due(db, now, settings):
        return None
    day = now.date().isoformat()
    try:
        s = take(engine, settings, now)
    except Exception as e:  # noqa: BLE001 (any failure is recorded and alerted, never raised)
        reason = str(e) if isinstance(e, backup.BackupError) else type(e).__name__
        ev = _event(db, "backup.failed", {"reason": reason[:300]}, now)
        _alert(
            db,
            ev,
            kind="ops.backup_failed",
            title="Nightly backup failed",
            body=f"{reason[:300]}. The worker retries up to {MAX_ATTEMPTS} times today; "
            "see the System health page.",
            day=day,
        )
        db.commit()
        return "backup failed"
    _event(
        db,
        "backup.completed",
        {
            "stamp": s.stamp,
            "bytes": s.total_bytes,
            "rows": sum(s.manifest["tables"].values()),
            "revision": s.manifest.get("revision"),
        },
        now,
    )
    db.commit()
    try:
        pruned = backup.prune(Path(settings.backup_dir), settings.backup_keep_days, now)
    except OSError as e:
        log.warning("backup retention failed: %s", type(e).__name__)
        pruned = []
    if pruned:
        log.info("backup retention removed %s", ", ".join(pruned))
    if not restore_due(db, now):
        return "backup"
    try:
        result = verify(s, settings)
    except Exception as e:  # noqa: BLE001
        reason = str(e) if isinstance(e, backup.BackupError) else type(e).__name__
        ev = _event(db, "restore_test.failed", {"stamp": s.stamp, "reason": reason[:300]}, now)
        _alert(
            db,
            ev,
            kind="ops.restore_failed",
            title="Backup restore test failed",
            body=f"Set {s.stamp}: {reason[:300]}",
            day=day,
        )
        db.commit()
        return "backup, restore test failed"
    _event(db, "restore_test.completed", result, now)
    db.commit()
    return "backup, restore test"


def _alert_once(
    db: Session,
    *,
    kind: str,
    now: datetime,
    event_kind: str,
    payload: dict[str, Any],
    title: str,
    body: str,
) -> None:
    """Condition alerts: the event and the alert are written only once per kind per day."""
    day = now.date().isoformat()
    if db.scalar(select(Alert.id).where(Alert.dedupe_key == f"{kind}:{day}")):
        return
    ev = _event(db, event_kind, payload, now)
    _alert(db, ev, kind=kind, title=title, body=body, day=day)


def check(
    db: Session, snap: dict[str, Any], state: OpsState, settings: Settings, now: datetime
) -> None:
    """Alerts from a snapshot, at most one per kind per day."""
    disk = snap["disk"]
    if disk["total_mb"] and disk["free_mb"] / disk["total_mb"] < DISK_LOW_FRACTION:
        _alert_once(
            db,
            kind="ops.disk_low",
            now=now,
            event_kind="health.disk_low",
            payload=disk,
            title="Disk almost full",
            body=f"{disk['free_mb']} MB free of {disk['total_mb']} MB.",
        )
    avail = snap["memory"].get("MemAvailable", 0)
    state.ram_low_streak = state.ram_low_streak + 1 if avail < settings.min_free_ram_mb else 0
    if state.ram_low_streak >= RAM_LOW_TICKS:
        _alert_once(
            db,
            kind="ops.ram_low",
            now=now,
            event_kind="health.ram_low",
            payload={"available_mb": avail},
            title="Memory low for 10 minutes",
            body=f"{avail} MB available; agents wait below {settings.min_free_ram_mb} MB.",
        )
    newest = snap["backups"]["newest"]
    since = state.started_at
    if newest:
        since = datetime.strptime(newest, backup.STAMP).replace(tzinfo=UTC)
    if since is not None and now - since > STALE_AFTER:
        _alert_once(
            db,
            kind="ops.backup_stale",
            now=now,
            event_kind="health.backup_stale",
            payload={"newest": newest},
            title="No backup for over 36 hours",
            body=f"Newest backup set: {newest}." if newest else "No backup set exists at all.",
        )


def cli_auth_alerts(
    db: Session, entries: list[dict[str, Any]], previous: list[dict[str, Any]], now: datetime
) -> None:
    """One alert per sign-in state change: into `failed` (at once, critical) or into `expiring`
    (72 h before the end). A state that holds raises nothing more."""
    before = {p.get("cli"): p for p in previous if isinstance(p, dict)}
    for e in entries:
        state, old = e["state"], before.get(e["cli"])
        if state not in ("failed", "expiring"):
            continue
        if old and old.get("state") == state:  # a moving expiry date (token renewal) is no change
            continue
        payload = {k: e[k] for k in ("cli", "state", "expires_at", "days_left")}
        ev = _event(db, "health.cli_auth", payload, now)
        failed = state == "failed"
        days = e["days_left"]
        when = f" ({days:g} days left)" if days is not None else ""
        _alert(
            db,
            ev,
            kind=f"ops.cli_auth_{state}",
            title=f"{e['label']} sign-in {'failed' if failed else 'ends soon'}",
            body=f"{e['reason']}{when}. Run `{e['cli'].split('_')[0]} "
            f"{'auth login' if e['cli'] == 'claude_cli' else 'login'}` on the server.",
            day=f"{e['cli']}:{now.isoformat()}",
            severity="critical" if failed else "warning",
        )


STEP_TITLES = {
    "log_rotation": "Log rotation failed",
    "health": "Health snapshot failed",
    "nightly": "Backup step failed",
    "build_log": "Reading the build runner log failed",
    "watchdog": "The stuck-task check failed",
    "offsite": "Nightly push step failed",
}


def _step_failed(db: Session, step: str, reason: str, now: datetime) -> None:
    """One alert per failing step per day. Best effort: if the DB itself is down, only the log."""
    try:
        _alert_once(
            db,
            kind=f"ops.{step}_failed",
            now=now,
            event_kind="ops.step_failed",
            payload={"step": step, "reason": reason},
            title=STEP_TITLES[step],
            body=f"{reason}. The other operations steps keep running; see the worker log.",
        )
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.warning("could not record the failed %s step: %s", step, type(e).__name__)


def _guarded(db: Session, step: str, now: datetime, fn: Callable[[], Any]) -> Any:
    """Runs one tick step on its own: a failure is logged and alerted, never stops the others."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        reason = str(e)[:300] if isinstance(e, StepError | backup.BackupError) else type(e).__name__
        log.warning("operations step %s failed: %s", step, reason)
        _step_failed(db, step, reason, now)
        return None


def tick(engine: Engine, settings: Settings, state: OpsState, now: datetime | None = None) -> None:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    if state.started_at is None:
        state.started_at = now
    log_dir, backup_dir = Path(settings.log_dir), Path(settings.backup_dir)

    def rotate() -> None:
        rotated, failed = health.rotate_logs(log_dir, settings.log_rotate_bytes, settings.log_keep)
        if rotated:
            log.info("rotated %s", ", ".join(rotated))
        if failed:  # names only: safe to show
            raise StepError(f"could not rotate {', '.join(failed)} (not writable, or disk full)")

    def observe() -> None:
        previous = (health.load(db) or {}).get("cli_auth", []) if state.cli_watch else []
        if not isinstance(previous, list):
            previous = []
        if state.cli_watch:
            try:
                state.cli_entries = cli_auth.watch(db, state.cli_cache, now)
            except Exception as e:  # noqa: BLE001 (the sign-in watch never costs the snapshot)
                log.warning("cli sign-in watch failed: %s", type(e).__name__)
                db.rollback()
            if not state.cli_entries:  # keep the last known cards: an empty list would re-alert
                state.cli_entries = [p for p in previous if isinstance(p, dict)]
        snap = health.snapshot(
            backup_dir=backup_dir, log_dir=log_dir, now=now, cli_auth=state.cli_entries
        )
        health.store(db, snap)
        check(db, snap, state, settings, now)
        if state.cli_entries:
            cli_auth_alerts(db, state.cli_entries, previous, now)
        db.commit()

    def refresh() -> None:  # the page shows the new set right away
        snap = health.snapshot(
            backup_dir=backup_dir, log_dir=log_dir, now=now, cli_auth=state.cli_entries
        )
        health.store(db, snap)
        db.commit()

    def builds() -> None:
        pos = state.build_pos
        before = (pos.offset, pos.inode)
        try:
            if build_log.sync(db, log_dir, pos):
                db.commit()
        except Exception:
            pos.offset, pos.inode = before  # read the same lines again next tick
            raise

    def deploys() -> None:  # S21, D-055: starts or watches an owed ai-org deploy
        state.deploy_proc = deploy.tick(db, settings, state.deploy_proc)

    def unstick() -> None:  # S23: silent running tasks, requeued once then dead-lettered
        acted = watchdog.sweep(db, settings, now)
        if acted:
            log.warning("watchdog acted on %d stuck task(s)", len(acted))

    def copy_out() -> None:  # S23: main and tags to origin, once a night
        if not state.git_push:
            return
        start = due_window(now, settings.backup_time)
        done = offsite.nightly(db, settings, now, start, deploy.LIVE_TREE)
        if done:
            log.info("operations: %s", done)

    with Session(engine) as db:
        _guarded(db, "log_rotation", now, rotate)
        _guarded(db, "build_log", now, builds)
        _guarded(db, "deploy", now, deploys)
        _guarded(db, "watchdog", now, unstick)
        _guarded(db, "health", now, observe)
        ran = _guarded(db, "nightly", now, lambda: nightly(db, engine, settings, now))
        if ran:
            log.info("operations: %s", ran)
            _guarded(db, "health", now, refresh)
        _guarded(db, "offsite", now, copy_out)  # last: a slow network delays nothing above
