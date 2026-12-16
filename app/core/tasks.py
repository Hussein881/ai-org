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
# what a founder assignment to these roles means: the CEO plans; the Engineering Director (S09)
# dispatches the work to a coding worker, whose result must pass QA
FOUNDER_KINDS = {"ceo": "plan_request", "engineering-director": "engineering"}
# kinds whose completion needs a passing QA review row, not just any check record (S09)
QA_GATED_KINDS = frozenset({"code"})


def qa_gate_refusal(db: Session, task: Task) -> str | None:
    """Why a QA-gated task may not complete, or None: its check record must name a passing QA
    review of this very task (VALIDATION: no self-certification)."""
    from app.db.models import QaReview  # local: keeps the import list of this module stable

    rec = task.check_record if isinstance(task.check_record, dict) else {}
    rid = rec.get("qa_review_id") if rec.get("kind") == "qa" else None
    review = db.get(QaReview, rid) if isinstance(rid, str) else None
    if review is None or review.task_id != task.id or review.verdict != "pass":
        return "completion requires a passing QA review of this task"
    if not review.tests_passed:
        return "completion requires a passing QA review of this task"
    return None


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
    repo_id: str | None = None,  # S21: the repository its engineering work runs on (None = toy)
) -> Task:
    """Creates a task and routes the hand-off through the chain of command. A founder-created CEO
    task is a `plan_request` (the CEO answers with a plan; nothing else runs from it). With
    `message_body` the hand-off is also stored as a message. A task holds the founder's words or
    text derived from them, so the row and its `task.created` event are private by default."""
    from app.org import departments  # deferred: org.departments imports this module
    from app.policy import chain  # deferred: policy.chain imports this module

    if db.scalar(select(Role.id).where(Role.slug == assignee)) is None:
        raise LookupError(f"unknown role: {assignee}")
    departments.ensure_runnable(
        db, assignee
    )  # S12: a registered, inactive department takes no work
    if kind is None:
        kind = FOUNDER_KINDS.get(assignee, "work") if sender == "founder" else "work"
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
        repo_id=repo_id,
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
    if new is state.TaskStatus.COMPLETED and task.kind in QA_GATED_KINDS:
        refusal = qa_gate_refusal(db, task)
        if refusal is not None:
            raise state.InvalidTransitionError(refusal)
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
