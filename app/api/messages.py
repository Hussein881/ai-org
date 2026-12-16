"""Founder-sent role messages. The sender is always the founder (the only principal with a
session); agents send in-process through app/policy/chain.py. S24: the org chart's chat bubble
reads the conversation between two roles (read-only, redacted, secret tasks hidden)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.core.tasks import is_secret
from app.db.models import Message, Plan, Task
from app.db.session import get_db
from app.gateway.redact import redact_text
from app.gateway.types import check_class
from app.policy import chain

THREAD_MAX = 30
BODY_MAX = 2000
HIDDEN_BODY = "(hidden: this message belongs to a secret task)"

router = APIRouter(
    prefix="/api/messages", tags=["messages"], dependencies=[Depends(current_session)]
)


class MessageIn(BaseModel):
    recipient: str = Field(max_length=64)
    purpose: str = Field(max_length=32)
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class MessageOut(BaseModel):
    id: str
    sender: str
    recipient: str
    purpose: str


@router.post("", response_model=MessageOut, status_code=201)
def post_message(body: MessageIn, db: Session = Depends(get_db)) -> MessageOut:
    try:
        msg = chain.send(db, "founder", body.recipient, body.purpose, body.body, via_api=True)
    except chain.ChainOfCommandError as e:
        db.rollback()
        raise HTTPException(e.status, {"code": e.code, "detail": e.detail}) from None
    db.commit()
    return MessageOut.model_validate(msg, from_attributes=True)


class ThreadMessage(BaseModel):
    id: str
    sender: str
    recipient: str
    purpose: str
    body: str
    escalation: bool
    created_at: datetime
    hidden: bool = False


def _secret_class(value: str) -> bool:
    try:
        return check_class(value) == "secret"
    except ValueError:
        return True  # an unknown class is treated as the strictest (as tasks.is_secret does)


@router.get("/thread", response_model=list[ThreadMessage])
def get_thread(
    a: Annotated[str, Query(max_length=64)],
    b: Annotated[str, Query(max_length=64)],
    limit: Annotated[int, Query(ge=1, le=THREAD_MAX)] = 12,
    db: Session = Depends(get_db),
) -> list[ThreadMessage]:
    """The latest messages between roles `a` and `b` (either direction), oldest first. Bodies are
    redacted and cut to BODY_MAX; a message of a secret task, or itself secret, shows no body."""
    pair = or_(
        and_(Message.sender == a, Message.recipient == b),
        and_(Message.sender == b, Message.recipient == a),
    )
    rows = list(
        db.scalars(
            select(Message)
            .where(pair)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
    )
    # a message can belong to a task, or only to a plan (e.g. the Board's disagreement): a plan is
    # as secret as itself or the request task behind it
    plan_ids = {m.plan_id for m in rows if m.plan_id}
    plans = list(db.scalars(select(Plan).where(Plan.id.in_(plan_ids)))) if plan_ids else []
    task_ids = {m.task_id for m in rows if m.task_id} | {p.request_task_id for p in plans}
    found = list(db.scalars(select(Task).where(Task.id.in_(task_ids)))) if task_ids else []
    # fail closed: a link to a task or plan that no longer exists counts as secret
    secret_tasks = {t.id for t in found if is_secret(t)} | (task_ids - {t.id for t in found})
    secret_plans = {
        p.id for p in plans if _secret_class(p.data_class) or p.request_task_id in secret_tasks
    } | (plan_ids - {p.id for p in plans})
    out = []
    for m in reversed(rows):
        hidden = (
            _secret_class(m.data_class)
            or m.task_id in secret_tasks
            or (m.plan_id is not None and m.plan_id in secret_plans)
        )
        body = HIDDEN_BODY if hidden else redact_text(m.body or "")[:BODY_MAX]
        out.append(
            ThreadMessage(
                id=m.id,
                sender=m.sender,
                recipient=m.recipient,
                purpose=m.purpose,
                body=body,
                escalation=m.escalation,
                created_at=m.created_at,
                hidden=hidden,
            )
        )
    return out
