"""Which ready tasks may run (S08). One place for the queue filter and the READY gate.

A plan's children run only after the plan is approved and their dependencies completed; a
board_review task only while its plan is still in review."""

from sqlalchemy import and_, exists, not_, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql import ColumnElement

from app.db.models import Plan, Task, TaskDependency
from app.gateway.redact import redact_text


def claimable() -> ColumnElement[bool]:
    """Extra WHERE clause on Task for claim_one and dispatch (on top of status/retry_at)."""
    dep = aliased(Task)
    unmet = exists(
        select(TaskDependency.task_id)
        .join(dep, dep.id == TaskDependency.depends_on_id)
        .where(TaskDependency.task_id == Task.id, dep.status != "completed")
        .correlate(Task)
    )
    approved = exists(
        select(Plan.id).where(Plan.id == Task.plan_id, Plan.status == "approved").correlate(Task)
    )
    reviewing = exists(
        select(Plan.id)
        .where(Plan.review_task_id == Task.id, Plan.status == "in_review")
        .correlate(Task)
    )
    return and_(
        not_(unmet),
        Task.plan_id.is_(None) | approved,
        (Task.kind != "board_review") | reviewing,
    )


_ENDED = {"failed_execution": "failed", "failed_qa": "failed QA", "cancelled": "was cancelled"}


def holds(db: Session, rows: list[Task]) -> dict[str, tuple[str | None, str | None]]:
    """For planned steps that have not started: task id -> (blocked_by, waiting_on).

    Derived, not stored: `blocked_by` names an upstream step that ended without completing (so
    this one cannot run unless that is retried); `waiting_on` the step it is merely waiting for."""
    held = [t for t in rows if t.plan_id is not None and t.status in ("draft", "ready")]
    if not held:
        return {}
    dep = aliased(Task)
    upstream: dict[str, list[Task]] = {}
    for task_id, parent in db.execute(
        select(TaskDependency.task_id, dep)
        .join(dep, dep.id == TaskDependency.depends_on_id)
        .where(dep.plan_id.in_({t.plan_id for t in held}))
        .order_by(dep.title)
    ):
        upstream.setdefault(task_id, []).append(parent)

    def ended(task_id: str) -> Task | None:  # plans are small and acyclic
        for parent in upstream.get(task_id, []):
            if parent.status in _ENDED:
                return parent
            if parent.status != "completed" and (found := ended(parent.id)) is not None:
                return found
        return None

    out: dict[str, tuple[str | None, str | None]] = {}
    for t in held:
        if (dead := ended(t.id)) is not None:
            # titles of rows stored before titles were redacted are redacted here too
            out[t.id] = (f"“{redact_text(dead.title)}” {_ENDED[dead.status]}", None)
        elif unmet := [p for p in upstream.get(t.id, []) if p.status != "completed"]:
            out[t.id] = (None, f"“{redact_text(unmet[0].title)}”")
    return out


def ready_refusal(db: Session, task: Task) -> str | None:
    """Why `task` may not be moved to READY, or None. Not for requeues of running work."""
    if task.plan_id is not None:
        status = db.scalar(select(Plan.status).where(Plan.id == task.plan_id))
        if status != "approved":
            return "this task belongs to a plan that is not approved"
    if task.kind == "plan_request":
        if db.scalar(select(Plan.id).where(Plan.request_task_id == task.id)) is not None:
            return "this request already has a plan: re-ask the CEO with a new request"
    if task.kind == "board_review":
        status = db.scalar(select(Plan.status).where(Plan.review_task_id == task.id))
        if status != "in_review":
            return "the plan this review belongs to is no longer in review"
    return None
