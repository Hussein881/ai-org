"""System health (S13): the worker's latest host snapshot, worker heartbeat, last backup and restore
test (from events) and unread operations alerts. Read-only; the API never measures the host itself
(it runs in a container), so a missing or stale snapshot is shown as such."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.admin import HEARTBEAT_FRESH
from app.api.auth import current_session
from app.config import get_settings
from app.db.models import Alert, Event, WorkerStatus
from app.db.session import get_db
from app.gateway.types import utcnow
from app.ops import health

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(current_session)])

SNAPSHOT_STALE = timedelta(minutes=5)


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


class Snapshot(BaseModel):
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


class SystemHealth(BaseModel):
    snapshot: Snapshot | None
    worker_alive: bool
    heartbeat_at: datetime | None
    last_backup: OpsEvent | None
    last_restore_test: OpsEvent | None
    alerts: list[OpsAlert]


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(n, 0) // 1024} KB"


def _detail(ev: Event) -> str:
    p: dict[str, Any] = ev.payload or {}
    if ev.kind.endswith(".failed"):
        return str(p.get("reason", "failed"))[:300]
    if ev.kind == "backup.completed":
        return (
            f"Set {p.get('stamp', '?')}, {_size(int(p.get('bytes', 0)))}, {p.get('rows', 0)} rows"
        )
    return f"Set {p.get('stamp', '?')}: {p.get('tables', 0)} tables, {p.get('rows', 0)} rows match"


def _last(db: Session, prefix: str) -> OpsEvent | None:
    ev = db.scalar(
        select(Event)
        .where(Event.kind.in_((f"{prefix}.completed", f"{prefix}.failed")))
        .order_by(Event.created_at.desc())
        .limit(1)
    )
    if ev is None:
        return None
    return OpsEvent(
        kind=ev.kind, at=ev.created_at, ok=ev.kind.endswith(".completed"), detail=_detail(ev)
    )


def _snapshot(raw: dict[str, Any] | None) -> Snapshot | None:
    if not raw:
        return None
    mem = raw.get("memory", {})
    taken = datetime.fromisoformat(raw["taken_at"])
    return Snapshot(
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
    )
