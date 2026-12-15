"""Chain of command: the one choke point for every role-sent message (ARCH §Chain of command).

`authorize` = comm_matrix check + reject audit + `message` event (the org-chart edge).
`send` = authorize + evidence + rate limit (escalations) + a `messages` row.
Only this module emits `message` events (a static test guards that)."""

import re
from collections.abc import Sequence

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import AuditLog, Event, Message, Plan, Run, Task
from app.gateway.redact import redact_text
from app.gateway.types import utcnow
from app.policy import governance
from app.policy.governance import Rule

EVIDENCE = re.compile(r"^(task|plan|run):[\w-]{1,64}$")
WINDOW_HOURS = 24


class ChainOfCommandError(Exception):
    """`status` is the HTTP code the API maps it to: 403 not allowed or bad evidence, 429 limit."""

    def __init__(self, code: str, detail: str, status: int = 403) -> None:
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


def _reject(
    db: Session, sender: str, recipient: str, purpose: str, code: str, detail: str, status: int
) -> ChainOfCommandError:
    """Audit in a separate committed session: the caller's rollback cannot erase it. Every field
    the caller supplied is redacted before it is cut or stored."""
    gov = governance.get()
    actor = redact_text(sender)[:64]
    detail = redact_text(detail)
    with Session(db.get_bind()) as aud:
        info = {
            "to": redact_text(recipient)[:64],
            "purpose": redact_text(purpose)[:64],
            "code": code,
            "reason": detail[:200],
            "policy": gov.sha256,
        }
        private = "founder_private"  # the reason quotes what the caller supplied
        aud.add(AuditLog(actor=actor, action="message.rejected", detail=info, data_class=private))
        aud.add(
            Event(
                kind="message.rejected",
                actor=actor,
                payload=dict(info),
                data_class=private,
            )
        )
        aud.commit()
    return ChainOfCommandError(code, detail, status)


def _shown(value: str, limit: int = 40) -> str:
    """A caller-supplied value quoted in a message: redacted BEFORE repr() escapes it or it is
    cut, so neither can hide a secret from redaction."""
    return repr(redact_text(value)[:limit])


def _linked(db: Session, sender: str, kind: str, ident: str) -> bool:
    """The evidence row exists AND involves the sender (assigned to it, or it acted on it)."""
    if kind == "task":
        task = db.get(Task, ident)
        if task is None:
            return False
        return task.assignee == sender or _acted(db, sender, task_id=ident)
    if kind == "run":
        run = db.get(Run, ident)
        if run is None:
            return False
        task = db.get(Task, run.task_id)
        return (task is not None and task.assignee == sender) or _acted(db, sender, run_id=ident)
    plan = db.get(Plan, ident)
    if plan is None:
        return False
    review = db.get(Task, plan.review_task_id) if plan.review_task_id else None
    return review is not None and review.assignee == sender


def _acted(
    db: Session, sender: str, *, task_id: str | None = None, run_id: str | None = None
) -> bool:
    q = select(Event.id).where(Event.actor == sender)
    if task_id:
        q = q.where(Event.task_id == task_id)
    if run_id:
        q = q.where(Event.run_id == run_id)
    if db.scalar(q.limit(1)) is not None:
        return True
    if task_id:
        return (
            db.scalar(
                select(AuditLog.id)
                .where(AuditLog.actor == sender, AuditLog.task_id == task_id)
                .limit(1)
            )
            is not None
        )
    return False


def _check(
    db: Session, sender: str, recipient: str, purpose: str, *, via_api: bool = False
) -> Rule:
    rule = governance.get().rule(sender, recipient, purpose)
    if rule is None:
        raise _reject(
            db,
            sender,
            recipient,
            purpose,
            "chain_of_command",
            f"{_shown(sender)} may not send {_shown(purpose)} to {_shown(recipient)}",
            403,
        )
    if via_api and not rule.api:
        raise _reject(
            db,
            sender,
            recipient,
            purpose,
            "chain_of_command",
            "this message cannot be sent through the API",
            403,
        )
    return rule


def _event(
    db: Session,
    sender: str,
    recipient: str,
    purpose: str,
    *,
    escalation: bool,
    task_id: str | None,
    plan_id: str | None,
) -> None:
    payload: dict[str, object] = {"from": sender, "to": recipient, "purpose": purpose}
    if escalation:
        payload["escalation"] = True
    if plan_id:
        payload["plan_id"] = plan_id
    tasks.emit(db, "message", sender, task_id=task_id, payload=payload)


def authorize(
    db: Session,
    sender: str,
    recipient: str,
    purpose: str,
    *,
    task_id: str | None = None,
    plan_id: str | None = None,
    via_api: bool = False,
) -> Rule:
    """Plain (non-escalation) traffic: chat, assignment, hand-offs. Adds the event to the caller's
    transaction. Escalation purposes must go through `send`."""
    rule = _check(db, sender, recipient, purpose, via_api=via_api)
    if rule.escalation:
        raise ValueError("escalations need evidence and a rate limit: use chain.send")
    _event(db, sender, recipient, purpose, escalation=False, task_id=task_id, plan_id=plan_id)
    return rule


def send(
    db: Session,
    sender: str,
    recipient: str,
    purpose: str,
    body: str,
    *,
    task_id: str | None = None,
    plan_id: str | None = None,
    evidence_refs: Sequence[str] = (),
    via_api: bool = False,
) -> Message:
    """Adds the message row + event to the caller's transaction (caller commits)."""
    rule = _check(db, sender, recipient, purpose, via_api=via_api)
    refs = list(evidence_refs)
    if (rule.escalation and not refs) or len(refs) > 10:
        raise _reject(
            db,
            sender,
            recipient,
            purpose,
            "evidence_required",
            "an escalation needs 1 to 10 evidence_refs; any message at most 10",
            403,
        )
    # every reference is stored, so every one is checked, on any message: only the exact
    # `kind:id` of a linked row is kept, never free text
    for ref in refs:
        if (
            not isinstance(ref, str)
            or not EVIDENCE.fullmatch(ref)
            or not _linked(db, sender, *ref.split(":", 1))
        ):
            raise _reject(
                db,
                sender,
                recipient,
                purpose,
                "evidence_invalid",
                f"evidence {_shown(str(ref))} is missing or not linked to {_shown(sender)}",
                403,
            )
    if rule.escalation:
        # serialize concurrent escalations of one sender until the caller's transaction ends
        db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"esc:{sender}"})
        since = utcnow().replace(microsecond=0)
        from datetime import timedelta

        used = (
            db.scalar(
                select(func.count())
                .select_from(Message)
                .where(
                    Message.sender == sender,
                    Message.escalation.is_(True),
                    Message.created_at > since - timedelta(hours=WINDOW_HOURS),
                )
            )
            or 0
        )
        if used >= governance.get().planning.escalation_daily_limit:
            raise _reject(
                db,
                sender,
                recipient,
                purpose,
                "rate_limited",
                "escalation limit reached for the last 24 hours",
                429,
            )
    msg = Message(
        sender=sender,
        recipient=recipient,
        purpose=purpose,
        body=redact_text(body)[:4000],
        task_id=task_id,
        plan_id=plan_id,
        evidence_refs=refs,
        escalation=rule.escalation,
        data_class="founder_private",
    )
    db.add(msg)
    db.flush()
    _event(
        db, sender, recipient, purpose, escalation=rule.escalation, task_id=task_id, plan_id=plan_id
    )
    db.add(
        AuditLog(
            actor=sender[:64],
            action="message.send",
            task_id=task_id,
            detail={"to": recipient, "purpose": purpose, "policy": governance.get().sha256},
        )
    )
    return msg
