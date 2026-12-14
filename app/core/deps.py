"""Which ready tasks may run (S08). One place for the queue filter and the READY gate.

A plan's children run only after the plan is approved and their dependencies completed; a
board_review task only while its plan is still in review."""

from sqlalchemy import and_, exists, not_, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql import ColumnElement

from app.db.models import Plan, Task, TaskDependency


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
