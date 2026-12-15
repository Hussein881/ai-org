"""Task service: every state change is one transaction that also writes event + audit rows."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import deps, state
from app.db.models import AuditLog, Event, Role, Task
from app.gateway.redact import redact_json, redact_text
from app.gateway.types import check_class

SECRET_TITLE = "a secret task"  # noqa: S105 (a placeholder label, not a credential)


def is_secret(task: Task) -> bool:
    """Secret, or a stored class this code does not know (fail closed)."""
    try:
        return check_class(task.data_class) == "secret"
    except ValueError:
        return True


def shown_title(task: Task) -> str:
    """The title as model prompts, briefings and Notion may quote it: never a secret task's."""
    return SECRET_TITLE if is_secret(task) else task.title


def emit(
    db: Session,
    kind: str,
    actor: str,
    *,
    task_id: str | None = None,
    run_id: str | None = None,
    payload: dict[str, Any] | None = None,
    data_class: str = "public",
) -> None:
    db.add(
        Event(
            kind=kind,
            actor=actor,
            task_id=task_id,
            run_id=run_id,
            payload=redact_json(payload or {}),  # payloads can quote titles and reasons
            data_class=data_class,
        )
    )


def set_role_status(db: Session, slug: str, status: str, task_id: str | None = None) -> None:
    """Locks the role row and reads its committed status, so a concurrent idle reset either waits
    for this transaction or is seen by it. Lock order: control, task, run, role."""
    role = db.scalar(
        select(Role)
        .where(Role.slug == slug)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if role is not None and role.status != status:
        role.status = status
        emit(db, "role.status", slug, task_id=task_id, payload={"slug": slug, "status": status})


def create_task(
    db: Session,
    *,
    title: str,
    description: str,
    assignee: str,
    actor: str,
    sender: str = "founder",
    purpose: str | None = None,
    status: str = "ready",
    kind: str | None = None,
    plan_id: str | None = None,
    commit: bool = True,
    message_body: str | None = None,
    data_class: str = "founder_private",
) -> Task:
    """Creates a task and routes the hand-off through the chain of command. A founder-created CEO
    task is a `plan_request` (the CEO answers with a plan; nothing else runs from it). With
    `message_body` the hand-off is also stored as a message. A task holds the founder's words or
    text derived from them, so the row and its `task.created` event are private by default."""
    from app.policy import chain  # deferred: policy.chain imports this module

    if db.scalar(select(Role.id).where(Role.slug == assignee)) is None:
        raise LookupError(f"unknown role: {assignee}")
    if kind is None:
        kind = "plan_request" if sender == "founder" and assignee == "ceo" else "work"
    purpose = purpose or ("assign" if sender == "founder" else "work")
    if message_body is None:
        chain.authorize(db, sender, assignee, purpose)  # raises ChainOfCommandError (audited)
    # every copy of the founder's words (title, description, the task.created event) is stored
    # redacted; callers that shorten a title redact it before cutting it
    title, description = redact_text(title)[:200], redact_text(description)  # VARCHAR(200)
    task = Task(
        title=title,
        description=description,
        assignee=assignee,
        actor=actor,
        status=status,
        kind=kind,
        plan_id=plan_id,
        data_class=data_class,
    )
    db.add(task)
    db.flush()
    if message_body is not None:
        chain.send(db, sender, assignee, purpose, message_body, task_id=task.id, plan_id=plan_id)
    emit(
        db,
        "task.created",
        actor,
        task_id=task.id,
        payload={"title": title, "assignee": assignee},
        data_class=data_class,  # the title may be derived from a private request
    )
    db.add(AuditLog(actor=actor, action="task.create", task_id=task.id, detail={"to": status}))
    if commit:
        db.commit()
    else:
        db.flush()
    return task


# a board_review task ending in one of these leaves no verdict: its plan goes to the founder
_REVIEW_DEAD = ("failed_execution", "failed_qa", "cancelled")


def transition(
    db: Session,
    task: Task,
    target: str,
    *,
    actor: str,
    check_record: dict[str, Any] | None = None,
    commit: bool = True,
    reason: str | None = None,
) -> Task:
    """Validated move. Raises InvalidTransitionError; caller commits via this function."""
    db.refresh(task, with_for_update=True)  # re-read under a row lock: no stale-state transitions
    if check_record is not None:
        task.check_record = check_record
    new = state.check(task.status, target, has_check_record=task.check_record is not None)
    old = task.status
    if new is state.TaskStatus.READY and old not in ("running", "verifying"):
        refusal = deps.ready_refusal(db, task)
        if refusal is not None:
            raise state.InvalidTransitionError(refusal)
    task.status = new.value
    task.status_reason = redact_text(reason)[:200] if reason else None
    task.updated_at = datetime.now(UTC)
    emit(db, "task.status", actor, task_id=task.id, payload={"from": old, "to": new.value})
    db.add(
        AuditLog(
            actor=actor,
            action="task.transition",
            task_id=task.id,
            detail={"from": old, "to": new.value},
        )
    )
    if task.kind == "board_review" and new.value in _REVIEW_DEAD:
        from app.org import planning  # deferred: app.org.planning imports this module

        db.flush()
        planning.fail_review_closed(db, task, f"review task {new.value}")
    if commit:
        db.commit()
    else:
        db.flush()
    return task
