from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import Approval, Event, ModelUsage, Role, RoleVersion, Run, Task
from app.db.session import get_db
from app.gateway import ledger
from app.gateway.ledger import day_start
from app.gateway.types import utcnow
from app.policy.model_policy import cached_policy

router = APIRouter(prefix="/api/roles", tags=["roles"], dependencies=[Depends(current_session)])


class RoleOut(BaseModel):
    slug: str
    name: str
    department: str
    reports_to: str
    model: str
    provider: str
    status: str
    version: int


class RoleDetail(RoleOut):
    route: str
    calls_today: int
    summary: str
    responsibilities: list[str]


def _card(db: Session, role: Role) -> dict[str, Any]:
    rv = db.scalar(
        select(RoleVersion).where(
            RoleVersion.role_id == role.id, RoleVersion.version == role.current_version
        )
    )
    return rv.card if rv else {}


def _out(db: Session, role: Role) -> RoleOut:
    card = _card(db, role)
    return RoleOut(
        slug=role.slug,
        name=role.name,
        department=role.department,
        reports_to=role.reports_to,
        model=card.get("model", ""),
        provider=card.get("provider", ""),
        status=role.status,
        version=role.current_version,
    )


@router.get("", response_model=list[RoleOut])
def list_roles(db: Session = Depends(get_db)) -> list[RoleOut]:
    return [_out(db, r) for r in db.scalars(select(Role).order_by(Role.created_at, Role.slug))]


class SubStep(BaseModel):
    """A running piece of a role's work (the coder, the tests and QA of a code task)."""

    task_id: str
    label: str  # coder | tests and QA | answer | ...
    title: str
    step: str | None
    since: datetime | None


class RoleActivity(BaseModel):
    slug: str
    calls_today: int
    last_event_kind: str | None
    last_event_at: datetime | None
    # S18: what the role is doing right now
    state: Literal["idle", "working", "waiting"] = "idle"
    task_id: str | None = None
    task_title: str | None = None
    step: str | None = None  # the latest tool step, e.g. "Edit app/x.py"
    since: datetime | None = None  # working: when the run started
    # `retry`: a short backoff after a provider or network error (not a quota wait)
    waiting: Literal["quota", "approval", "question", "sandbox", "retry"] | None = None
    waiting_until: datetime | None = None  # quota or retry: when it can run again
    substeps: list[SubStep] = []


WORKING = ("running", "verifying")
SUB_LABEL = {"code": "coder", "answer": "answer", "engineering": "plan"}


def _step_text(payload: dict[str, Any]) -> str | None:
    steps = payload.get("steps")
    last = steps[-1] if isinstance(steps, list) and steps else None
    if not isinstance(last, dict) or not isinstance(last.get("tool"), str):
        return None
    ms, target = last.get("ms"), last.get("target")
    text = f"{last['tool']} {target}".strip() if isinstance(target, str) else last["tool"]
    bits = [f"{ms / 1000:.1f} s"] if isinstance(ms, int) else []
    bits.append("ok" if last.get("ok", True) else "failed")
    return f"{text} ({', '.join(bits)})"


def _live_states(db: Session, slugs: list[str], now: datetime) -> dict[str, dict[str, Any]]:
    """Per role: its running task, the latest tool step, why it waits, and its running sub-steps."""
    out: dict[str, dict[str, Any]] = {s: {"substeps": []} for s in slugs}
    running = list(
        db.scalars(
            select(Task).where(Task.status.in_(WORKING)).order_by(Task.updated_at.desc()).limit(50)
        )
    )
    ids = [t.id for t in running]
    steps: dict[str, str] = {}
    since: dict[str, datetime] = {}
    if ids:
        for ev in db.scalars(
            select(Event)
            .where(Event.kind == "run.step", Event.task_id.in_(ids))
            .order_by(Event.seq.desc())
            .limit(200)
        ):
            text = _step_text(ev.payload)
            if text and ev.task_id and ev.task_id not in steps:
                steps[ev.task_id] = text
        for run in db.scalars(
            select(Run)
            .where(Run.task_id.in_(ids), Run.status == "running")
            .order_by(Run.started_at)
        ):
            since[run.task_id] = run.started_at
    by_id = {t.id: t for t in running}
    for t in running:
        parent = by_id.get(t.parent_id) if t.parent_id else None
        if (
            parent is not None and parent.assignee in out
        ):  # nested under the role that dispatched it
            label = SUB_LABEL.get(t.kind, t.kind)
            if t.status == "verifying":
                label = "tests and QA"
            out[parent.assignee]["substeps"].append(
                SubStep(
                    task_id=t.id,
                    label=label,
                    title=t.title,
                    step=steps.get(t.id),
                    since=since.get(t.id),
                )
            )
        if t.assignee in out and "task_id" not in out[t.assignee]:
            out[t.assignee].update(
                state="working",
                task_id=t.id,
                task_title=t.title,
                step=steps.get(t.id),
                since=since.get(t.id),
            )
    # waiting: only roles that are not working; the first matching reason wins
    waiting_rows = db.scalars(
        select(Task)
        .where(
            Task.assignee.in_(slugs),
            or_(
                Task.status.in_(("awaiting_info", "awaiting_approval")),
                and_(Task.status == "ready", Task.retry_at.is_not(None), Task.retry_at > now),
                and_(Task.status == "ready", Task.status_reason.ilike("%sandbox%")),
            ),
        )
        .order_by(Task.updated_at.desc())
        .limit(100)
    )
    rank = {"question": 0, "approval": 1, "quota": 2, "sandbox": 3, "retry": 4}
    for t in waiting_rows:
        cur = out[t.assignee]
        if cur.get("state") == "working":
            continue
        if t.status == "awaiting_info":
            why = "question"
        elif t.status == "awaiting_approval":
            why = "approval"
        elif t.status_reason and "sandbox" in t.status_reason.lower():
            why = "sandbox"
        elif t.status_reason == "waiting_quota":
            why = "quota"
        else:
            why = "retry"
        if cur.get("waiting") is None or rank[why] < rank[cur["waiting"]]:
            cur.update(
                state="waiting",
                waiting=why,
                task_id=t.id,
                task_title=t.title,
                waiting_until=t.retry_at if why in ("quota", "retry") else None,
            )
    for a in db.scalars(select(Approval).where(Approval.status == "pending")):
        slot = out.get(a.requested_by)
        if slot is not None and slot.get("state") != "working" and slot.get("waiting") is None:
            slot.update(state="waiting", waiting="approval", task_title=a.title)
    return out


@router.get("/activity", response_model=list[RoleActivity])
def roles_activity(db: Session = Depends(get_db)) -> list[RoleActivity]:
    """Read-only summary for the org cards: calls today and the latest event per role."""
    policy = cached_policy(get_settings().model_policy_path)
    slugs = list(db.scalars(select(Role.slug).order_by(Role.created_at, Role.slug)))
    calls = dict(
        db.execute(
            select(ModelUsage.role, func.count())
            .where(
                ModelUsage.role.in_(slugs),
                ModelUsage.reserved_at >= day_start(utcnow(), policy.day_tz),
                ledger.counts_toward_limits(),
            )
            .group_by(ModelUsage.role)
        )
        .tuples()
        .all()
    )
    latest = (
        select(Event.actor, func.max(Event.seq).label("seq"))
        .where(Event.actor.in_(slugs))
        .group_by(Event.actor)
        .subquery()
    )
    last = {
        actor: (kind, at)
        for actor, kind, at in db.execute(
            select(Event.actor, Event.kind, Event.created_at).join(
                latest, (Event.actor == latest.c.actor) & (Event.seq == latest.c.seq)
            )
        ).tuples()
    }
    live = _live_states(db, slugs, utcnow())
    return [
        RoleActivity(
            slug=s,
            calls_today=int(calls.get(s, 0)),
            last_event_kind=last.get(s, (None, None))[0],
            last_event_at=last.get(s, (None, None))[1],
            **live[s],
        )
        for s in slugs
    ]


@router.get("/{slug}", response_model=RoleDetail)
def get_role(slug: str, db: Session = Depends(get_db)) -> RoleDetail:
    role = db.scalar(select(Role).where(Role.slug == slug))
    if role is None:
        raise HTTPException(404, "Role not found")
    card = _card(db, role)
    policy = cached_policy(get_settings().model_policy_path)
    try:
        prov, model = policy.route_for(slug)[0]
        route = f"{prov} / {model}"
    except (KeyError, IndexError):  # no entry, or an empty list
        route = "no route"
    calls = db.scalar(
        select(func.count())
        .select_from(ModelUsage)
        .where(
            ModelUsage.role == slug,
            ModelUsage.reserved_at >= day_start(utcnow(), policy.day_tz),
            ledger.counts_toward_limits(),
        )
    )
    return RoleDetail(
        route=route,
        calls_today=int(calls or 0),
        **_out(db, role).model_dump(),
        summary=card.get("summary", ""),
        responsibilities=card.get("responsibilities", []),
    )
