import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.core import control, deps, effects, state, tasks
from app.db.models import Event, ModelUsage, Plan, QaReview, Repo, Run, Task
from app.db.session import engine, get_db
from app.engineering import pipeline, workspace

STREAM_MAX_SECONDS = 600

router = APIRouter(prefix="/api", tags=["tasks"], dependencies=[Depends(current_session)])


class TaskIn(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: str = Field(default="", max_length=5000)
    assignee: str = "ceo"
    repo_id: str | None = None  # S21: the repository its engineering steps work on (None = toy)


class TaskOut(BaseModel):
    id: str
    title: str
    description: str
    status: str
    assignee: str
    created_at: datetime
    updated_at: datetime
    status_reason: str | None = None
    retry_at: datetime | None = None  # a ready task waits until then (quota reset or backoff)
    blocked_by: str | None = None  # an earlier step of its plan ended without completing
    waiting_on: str | None = None  # the earlier step it is waiting for
    repo_id: str | None = None  # S21


class EventOut(BaseModel):
    seq: int
    kind: str
    actor: str
    task_id: str | None
    run_id: str | None = None
    payload: dict[str, Any]
    created_at: datetime


class QaCheckOut(BaseModel):
    """S20: one earlier defect a verify round checked (fixed is null when QA did not say)."""

    id: str
    issue: str = ""
    fixed: bool | None = None
    note: str = ""


class QaRoundOut(BaseModel):
    round: int
    verdict: str
    commit_sha: str | None
    tests_passed: bool
    tests_output: str
    # each defect: file, line, issue; `backlog: true` = outside the change, filed, not failed
    defects: list[dict[str, Any]]
    reviewer: str
    diff: str
    created_at: datetime
    mode: Literal["full", "verify"] = "full"  # S20: full review or verify round
    checked: list[QaCheckOut] = []


class LinkedTaskOut(BaseModel):
    id: str
    title: str
    kind: str
    status: str
    assignee: str


class QuestionOut(BaseModel):
    question: str
    answer: str | None


class RepoResultOut(BaseModel):
    """S21: how a passed code task's result step ended (from its newest run that has one)."""

    result: Literal["pr", "merged", "error", "pending"]
    pr_url: str | None = None
    commit: str | None = None  # pushed (pr) or merged commit
    error: str | None = None


class EngineeringOut(BaseModel):
    """S09: the coding pipeline's evidence for an engineering, code or answer task."""

    branch: str | None  # a code task's branch in its repository
    repo_name: str | None = None  # S21: None = the toy fixture
    repo_result: RepoResultOut | None = None  # S21: PR link or merged commit
    parent: LinkedTaskOut | None
    children: list[LinkedTaskOut]
    questions: list[QuestionOut]
    rounds: list[QaRoundOut]  # QA reviews, oldest first


class SegmentOut(BaseModel):
    """S18: one model call of a run, for the timeline strip."""

    role: str
    purpose: str
    provider: str
    model: str
    started_at: datetime
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    outcome: str


class RunOut(BaseModel):
    id: str
    attempt: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    segments: list[SegmentOut]


class TaskDetail(TaskOut):
    check_record: dict[str, Any] | None
    events: list[EventOut]
    engineering: EngineeringOut | None = None
    # S17: founder | headless | risk_gated, when the task's plan is approved (None otherwise)
    plan_approval: str | None = None
    runs: list[RunOut] = []  # S18: oldest first


FOUNDER_TARGETS = {"cancelled", "ready"}  # running/verifying/completed belong to workers


class TransitionIn(BaseModel):
    to: str


def _tasks_out(db: Session, rows: list[Task]) -> list[TaskOut]:
    held = deps.holds(db, rows)
    out = []
    for t in rows:
        item = TaskOut.model_validate(t, from_attributes=True)
        item.blocked_by, item.waiting_on = held.get(t.id, (None, None))
        out.append(item)
    return out


def _task_out(db: Session, t: Task) -> TaskOut:
    return _tasks_out(db, [t])[0]


def _event_out(e: Event) -> EventOut:
    return EventOut.model_validate(e, from_attributes=True)


def _linked(t: Task) -> LinkedTaskOut:
    return LinkedTaskOut.model_validate(t, from_attributes=True)


def _repo_result(db: Session, task: Task) -> RepoResultOut | None:
    """Total over odd stored rows: shows what it can, never raises."""
    for run in db.scalars(
        select(Run).where(Run.task_id == task.id).order_by(Run.started_at.desc())
    ):
        r = run.result if isinstance(run.result, dict) else {}

        def s(key: str, r: dict[str, Any] = r) -> str | None:
            v = r.get(key)
            return str(v)[:500] if v not in (None, "") else None

        kind = r.get("result")
        if kind == "pr":
            url = s("pr_url")
            return RepoResultOut(
                result="pr",
                pr_url=url if url and url.startswith("https://") else None,
                commit=s("pushed_commit"),
            )
        if kind == "merged":
            return RepoResultOut(result="merged", commit=s("merged_commit"))
        if kind == "error":
            return RepoResultOut(result="error", error=s("error"))
        if r.get("result_pending"):
            return RepoResultOut(result="pending")
    return None


def _engineering(db: Session, task: Task) -> EngineeringOut | None:
    if task.kind not in pipeline.KINDS:
        return None
    parent = db.get(Task, task.parent_id) if task.parent_id else None
    children = db.scalars(select(Task).where(Task.parent_id == task.id).order_by(Task.created_at))
    rounds = db.scalars(
        select(QaReview).where(QaReview.task_id == task.id).order_by(QaReview.round)
    )
    code = task.kind == "code"
    asked = pipeline.answers(db, task) if code else []
    repo = db.get(Repo, task.repo_id) if task.repo_id else None
    return EngineeringOut(
        branch=workspace.branch_for(task.id) if code else None,
        repo_name=repo.name if repo is not None else None,
        repo_result=_repo_result(db, task) if code else None,
        parent=_linked(parent) if parent is not None else None,
        children=[_linked(c) for c in children],
        questions=[QuestionOut(question=q, answer=a) for q, a in asked],
        rounds=[QaRoundOut.model_validate(r, from_attributes=True) for r in rounds],
    )


def _runs(db: Session, task: Task) -> list[RunOut]:
    runs = list(db.scalars(select(Run).where(Run.task_id == task.id).order_by(Run.started_at)))
    calls: dict[str, list[ModelUsage]] = {r.id: [] for r in runs}
    if runs:
        for u in db.scalars(
            select(ModelUsage)
            .where(ModelUsage.run_id.in_(list(calls)))
            .order_by(ModelUsage.reserved_at)
        ):
            calls[str(u.run_id)].append(u)
    return [
        RunOut(
            id=r.id,
            attempt=r.attempt,
            status=r.status,
            started_at=r.started_at,
            finished_at=r.finished_at,
            segments=[
                SegmentOut(
                    role=u.role,
                    purpose=u.purpose,
                    provider=u.provider,
                    model=u.model,
                    started_at=u.reserved_at,
                    latency_ms=u.latency_ms,
                    input_tokens=u.input_tokens,
                    output_tokens=u.output_tokens,
                    outcome=u.outcome,
                )
                for u in calls[r.id]
            ],
        )
        for r in runs
    ]


@router.post("/tasks", response_model=TaskOut, status_code=201)
def create_task(
    body: TaskIn, session: dict[str, str] = Depends(current_session), db: Session = Depends(get_db)
) -> TaskOut:
    if body.repo_id is not None:
        repo = db.get(Repo, body.repo_id)
        if repo is None or not repo.enabled:
            raise HTTPException(422, "repository not found or disabled")
    try:
        task = tasks.create_task(
            db,
            title=body.title,
            description=body.description,
            assignee=body.assignee,
            actor=session["email"],
            repo_id=body.repo_id,
        )
    except LookupError as e:
        raise HTTPException(422, str(e)) from None
    return _task_out(db, task)


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(db: Session = Depends(get_db)) -> list[TaskOut]:
    rows = db.scalars(select(Task).order_by(Task.created_at.desc()).limit(200))
    return _tasks_out(db, list(rows))


@router.get("/tasks/{task_id}", response_model=TaskDetail)
def get_task(task_id: str, db: Session = Depends(get_db)) -> TaskDetail:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    events = db.scalars(select(Event).where(Event.task_id == task_id).order_by(Event.seq))
    # S17: how this task's plan was approved (it is the request, or one of the plan's steps)
    plan = db.get(Plan, task.plan_id) if task.plan_id else None
    if plan is None:
        plan = db.scalar(select(Plan).where(Plan.request_task_id == task.id).limit(1))
    approved = plan is not None and plan.status == "approved"
    return TaskDetail(
        **_task_out(db, task).model_dump(),
        check_record=task.check_record,
        events=[_event_out(e) for e in events],
        engineering=_engineering(db, task),
        plan_approval=plan.approval_mode if approved and plan is not None else None,
        runs=_runs(db, task),
    )


@router.post("/tasks/{task_id}/transition", response_model=TaskOut)
def transition_task(
    task_id: str,
    body: TransitionIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> TaskOut:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    db.refresh(task, with_for_update=True)  # decide on the locked, current status
    if body.to not in FOUNDER_TARGETS or (
        body.to == "ready" and task.status in ("running", "verifying")
    ):
        raise HTTPException(409, f"a task cannot be moved to {body.to} from the dashboard")
    try:
        if task.status == "failed_execution" and body.to == "ready":
            effects.founder_retry(db, task, session["email"])
        elif body.to == "cancelled":
            control.cancel_task(db, task, session["email"])  # closes its run and frees the role
        else:
            tasks.transition(db, task, body.to, actor=session["email"])
    except state.InvalidTransitionError as e:
        db.rollback()
        raise HTTPException(409, str(e)) from None
    return _task_out(db, task)


@router.get("/events", response_model=list[EventOut])
def recent_events(limit: int = 30, db: Session = Depends(get_db)) -> list[EventOut]:
    rows = db.scalars(select(Event).order_by(Event.seq.desc()).limit(min(max(limit, 1), 200)))
    return [_event_out(e) for e in reversed(rows.all())]


REREAD_WINDOW = 200  # sequence numbers can commit out of order; re-read recent ones and dedupe


def _fetch_after(seq: int) -> list[EventOut]:
    with Session(engine()) as db:
        rows = db.scalars(
            select(Event).where(Event.seq > seq - REREAD_WINDOW).order_by(Event.seq).limit(400)
        )
        return [_event_out(e) for e in rows]


def _latest_seq() -> int:
    with Session(engine()) as db:
        last = db.scalar(select(Event.seq).order_by(Event.seq.desc()).limit(1))
        return last or 0


@router.get("/stream")
async def stream(request: Request) -> StreamingResponse:
    """Server-sent events. Reconnecting clients send Last-Event-ID and get what they missed."""
    header = request.headers.get("last-event-id")
    start = int(header) if header and header.isdigit() else await asyncio.to_thread(_latest_seq)

    async def gen() -> AsyncIterator[str]:
        last = start
        seen: set[int] = set()
        deadline = time.monotonic() + STREAM_MAX_SECONDS  # forces periodic re-authentication
        yield f"retry: 2000\nid: {start}\n\n"  # so a reconnect always resumes from here
        while time.monotonic() < deadline and not await request.is_disconnected():
            events = await asyncio.to_thread(_fetch_after, last)
            fresh = [e for e in events if e.seq > start and e.seq not in seen]
            for e in fresh:
                seen.add(e.seq)
                last = max(last, e.seq)
                data = json.dumps(e.model_dump(mode="json"))
                yield f"id: {e.seq}\nevent: aiorg\ndata: {data}\n\n"
            seen = {x for x in seen if x > last - REREAD_WINDOW}
            if not fresh:
                yield ": keepalive\n\n"
            await asyncio.sleep(0.7)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
