"""S18: the Activity page's data: one filtered, paged log of events across all roles and tasks,
and the build runner's runs."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, not_, or_, select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.models import BuildRun, Event, Role, Task
from app.db.session import get_db

router = APIRouter(
    prefix="/api/activity", tags=["activity"], dependencies=[Depends(current_session)]
)

Severity = Literal["info", "warn", "error"]
_ERROR_SUFFIX = (".failed", ".error")
_ERROR_KINDS = ("ops.step_failed", "task.dead_lettered")
_WARN_SUFFIX = (".rejected", ".refused", ".blocked")
_WARN_KINDS = (
    "gateway.queued",
    "approval.requested",
    "control.stopped",
    "alert.created",
    "run.abandoned",
    "task.stuck",
)
_LINKS = (
    ("approval", "/approvals"),
    ("alert.", "/alerts"),
    ("briefing", "/briefings"),
    ("backup.", "/health"),
    ("restore_test.", "/health"),
    ("push.", "/health"),
    ("digest.", "/briefings"),
    ("ops.", "/health"),
)


def severity_of(kind: str) -> Severity:
    if kind.endswith(_ERROR_SUFFIX) or kind in _ERROR_KINDS:
        return "error"
    if kind.endswith(_WARN_SUFFIX) or kind in _WARN_KINDS:
        return "warn"
    return "info"


def _is_error() -> ColumnElement[bool]:
    return or_(*(Event.kind.like(f"%{s}") for s in _ERROR_SUFFIX), Event.kind.in_(_ERROR_KINDS))


def _is_warn() -> ColumnElement[bool]:
    return or_(*(Event.kind.like(f"%{s}") for s in _WARN_SUFFIX), Event.kind.in_(_WARN_KINDS))


def _severity_clause(sev: str) -> ColumnElement[bool]:
    if sev == "error":
        return _is_error()
    if sev == "warn":
        return and_(not_(_is_error()), _is_warn())
    return and_(not_(_is_error()), not_(_is_warn()))


def _link(kind: str, task_id: str | None) -> str | None:
    if task_id:
        return f"/tasks/{task_id}"
    for prefix, to in _LINKS:
        if kind.startswith(prefix):
            return to
    return None


class ActivityItem(BaseModel):
    seq: int
    kind: str
    actor: str
    role: str | None
    task_id: str | None
    task_title: str | None
    run_id: str | None
    severity: Severity
    link: str | None
    payload: dict[str, Any]
    created_at: datetime


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    next_before: int | None  # pass as `before` for the next (older) page
    kinds: list[str]  # the first part of each kind seen, for the filter


@router.get("", response_model=ActivityPage)
def activity(
    role: str | None = Query(default=None, max_length=64),
    task: str | None = Query(default=None, max_length=36),
    kind: str | None = Query(default=None, max_length=64),
    severity: Severity | None = None,
    before: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
) -> ActivityPage:
    q = select(Event).order_by(Event.seq.desc()).limit(limit + 1)
    if role:
        mine = select(Task.id).where(Task.assignee == role)
        # S25: also the steps a role ran on another role's task (QA on a code task)
        q = q.where(
            or_(
                Event.actor == role,
                Event.task_id.in_(mine),
                Event.payload["role"].as_string() == role,
            )
        )
    if task:
        q = q.where(Event.task_id == task)
    if kind:  # `run` matches every run.* kind; `run.step` only that one
        q = q.where(or_(Event.kind == kind, Event.kind.like(f"{kind}.%")))
    if severity:
        q = q.where(_severity_clause(severity))
    if before:
        q = q.where(Event.seq < before)
    rows = list(db.scalars(q))
    more = len(rows) > limit
    rows = rows[:limit]

    slugs = set(db.scalars(select(Role.slug)))
    ids = {e.task_id for e in rows if e.task_id}
    found = {t.id: t for t in db.scalars(select(Task).where(Task.id.in_(ids)))} if ids else {}
    items = []
    for e in rows:
        t = found.get(e.task_id) if e.task_id else None
        said = e.payload.get("role") if isinstance(e.payload, dict) else None
        role_of = e.actor if e.actor in slugs else (said if isinstance(said, str) else None)
        items.append(
            ActivityItem(
                seq=e.seq,
                kind=e.kind,
                actor=e.actor,
                role=role_of or (t.assignee if t else None),
                task_id=e.task_id,
                task_title=t.title if t else None,
                run_id=e.run_id,
                severity=severity_of(e.kind),
                link=_link(e.kind, e.task_id),
                payload=e.payload,
                created_at=e.created_at,
            )
        )
    all_kinds = db.scalars(select(Event.kind).distinct())  # a few dozen values
    return ActivityPage(
        items=items,
        next_before=rows[-1].seq if more and rows else None,
        kinds=sorted({k.split(".", 1)[0] for k in all_kinds}),
    )


class BuildRunOut(BaseModel):
    id: str
    slice_id: str
    model: str
    started_at: datetime
    finished_at: datetime | None
    rc: int | None
    outcome: str


@router.get("/builds", response_model=list[BuildRunOut])
def builds(db: Session = Depends(get_db)) -> list[BuildRunOut]:
    rows = db.scalars(select(BuildRun).order_by(BuildRun.started_at.desc()).limit(10))
    return [BuildRunOut.model_validate(r, from_attributes=True) for r in rows]
