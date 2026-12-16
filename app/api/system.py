"""System health (S13): the worker's latest host snapshot, worker heartbeat, last backup and restore
test (from events) and unread operations alerts. Read-only; the API never measures the host itself
(it runs in a container), so a missing or stale snapshot is shown as such."""

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import Alert, WorkerStatus
from app.db.session import get_db
from app.gateway.types import utcnow
from app.ops import deploy, health
from app.ops.health import HEARTBEAT_FRESH, SNAPSHOT_STALE

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(current_session)])


class Disk(BaseModel):
    total_mb: int
    free_mb: int


class Memory(BaseModel):
    total_mb: int
    available_mb: int
    swap_total_mb: int
    swap_free_mb: int


class LogFile(BaseModel):
    name: str
    bytes: int


class Listener(BaseModel):
    address: str
    port: int
    scope: str  # tailnet | lan | any


class BackupStats(BaseModel):
    count: int
    newest: str | None
    newest_bytes: int
    total_bytes: int


class CliAuth(BaseModel):
    """S16: one vendor CLI's sign-in. `state` is ok | expiring | failed | unknown | missing."""

    cli: str
    label: str
    state: str
    expires_at: datetime | None = None
    days_left: float | None = None
    reason: str = ""
    checked_at: datetime | None = None


class Snapshot(BaseModel):
    cli_auth: list[CliAuth]
    taken_at: datetime
    stale: bool
    disk: Disk
    memory: Memory
    load: list[float]
    cpus: int
    logs: list[LogFile]
    listeners: list[Listener]
    backups: BackupStats


class OpsEvent(BaseModel):
    kind: str
    at: datetime
    ok: bool
    detail: str


class OpsAlert(BaseModel):
    id: str
    title: str
    body: str
    created_at: datetime


class DeployStatus(BaseModel):
    """S21 (D-055): ai-org's own deploy: what is owed now and how the last one ended."""

    state: str  # requested | running | deployed | rolled_back | failed
    waiting: str | None = None
    commit: str | None = None
    last_state: str | None = None
    last_note: str | None = None
    last_commit: str | None = None
    last_finished_at: datetime | None = None
    # new deploys wait for the founder to save Settings > Autonomy (after failed / rolled back)
    held: bool = False


class SystemHealth(BaseModel):
    snapshot: Snapshot | None
    worker_alive: bool
    heartbeat_at: datetime | None
    last_backup: OpsEvent | None
    last_restore_test: OpsEvent | None
    alerts: list[OpsAlert]
    deploy: DeployStatus | None = None


def _deploy(raw: dict[str, Any] | None) -> DeployStatus | None:
    """Total: an odd stored row shows what it can, never raises."""
    if not raw:
        return None
    got = raw.get("last")
    last: dict[str, Any] = got if isinstance(got, dict) else {}

    def s(v: Any) -> str | None:
        return str(v)[:500] if v not in (None, "") else None

    finished = None
    if last.get("finished_at"):
        try:
            finished = datetime.fromisoformat(str(last["finished_at"]))
        except ValueError:
            pass
    return DeployStatus(
        state=s(raw.get("state")) or "unknown",
        waiting=s(raw.get("waiting")),
        commit=s(raw.get("commit")),
        last_state=s(last.get("state")),
        last_note=s(last.get("note")),
        last_commit=s(last.get("deployed_commit") or last.get("commit")),
        last_finished_at=finished,
    )


def _last(db: Session, prefix: str) -> OpsEvent | None:
    ev = health.last_event(db, prefix)
    if ev is None:
        return None
    return OpsEvent(
        kind=ev.kind,
        at=ev.created_at,
        ok=ev.kind.endswith(".completed"),
        detail=health.event_detail(ev),
    )


def _snapshot(raw: dict[str, Any] | None) -> Snapshot | None:
    if not raw:
        return None
    mem = raw.get("memory", {})
    taken = datetime.fromisoformat(raw["taken_at"])
    return Snapshot(
        cli_auth=[CliAuth(**x) for x in raw.get("cli_auth", [])],
        taken_at=taken,
        stale=utcnow() - taken > SNAPSHOT_STALE,
        disk=Disk(**raw["disk"]),
        memory=Memory(
            total_mb=mem.get("MemTotal", 0),
            available_mb=mem.get("MemAvailable", 0),
            swap_total_mb=mem.get("SwapTotal", 0),
            swap_free_mb=mem.get("SwapFree", 0),
        ),
        load=raw.get("load", []),
        cpus=raw.get("cpus", 1),
        logs=[LogFile(**x) for x in raw.get("logs", [])],
        listeners=[Listener(**x) for x in raw.get("listeners", [])],
        backups=BackupStats(**raw["backups"]),
    )


class Report(BaseModel):
    available: bool
    text: str
    updated_at: datetime | None


REPORT_MAX_BYTES = 300_000


@router.get("/report", response_model=Report)
def final_report() -> Report:
    """The final engineering report (S14): a file shipped with the build, shown as written."""
    path = Path(get_settings().report_path)
    try:
        with path.open("rb") as f:
            raw = f.read(REPORT_MAX_BYTES)
            updated = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime, tz=UTC)
    except OSError:
        return Report(available=False, text="", updated_at=None)
    return Report(available=True, text=raw.decode("utf-8", errors="replace"), updated_at=updated)


@router.get("/health", response_model=SystemHealth)
def system_health(db: Session = Depends(get_db)) -> SystemHealth:
    worker = db.get(WorkerStatus, 1, populate_existing=True)
    beat = worker.heartbeat_at if worker else None
    open_alerts = db.scalars(
        select(Alert)
        .where(Alert.kind.like("ops.%"), Alert.read_at.is_(None))
        .order_by(Alert.created_at.desc())
        .limit(20)
    )
    return SystemHealth(
        snapshot=_snapshot(health.load(db)),
        worker_alive=beat is not None and utcnow() - beat < HEARTBEAT_FRESH,
        heartbeat_at=beat,
        last_backup=_last(db, "backup"),
        last_restore_test=_last(db, "restore_test"),
        alerts=[
            OpsAlert(id=a.id, title=a.title, body=a.body, created_at=a.created_at)
            for a in open_alerts
        ],
        deploy=_deploy_status(db),
    )


def _deploy_status(db: Session) -> DeployStatus | None:
    raw = deploy.load(db)
    out = _deploy(raw)
    if out is not None and raw is not None:
        try:
            out.held = deploy.held(db, raw)
        except (TypeError, ValueError):  # an odd stored finish time: show what we can
            out.held = False
    return out
