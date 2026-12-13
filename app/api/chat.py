"""Founder chat: a message creates a pending reply row; the worker answers it (ARCH §Channels)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.models import ChatMessage
from app.db.session import get_db
from app.org import chat

router = APIRouter(prefix="/api", tags=["chat"], dependencies=[Depends(current_session)])


class ChatIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    about: Annotated[str, StringConstraints(max_length=36)] | None = None  # reply being corrected


class ChatRef(BaseModel):
    kind: str
    id: str
    label: str


class ChatAction(BaseModel):
    kind: str
    id: str


class ChatMessageOut(BaseModel):
    id: str
    sender: str
    recipient: str
    text: str
    status: str  # pending | working | done
    source: str  # founder | model | fallback | action
    refs: list[ChatRef]
    actions: list[ChatAction]
    created_at: datetime


class ChatPosted(BaseModel):
    ask: ChatMessageOut
    reply: ChatMessageOut


def _out(m: ChatMessage) -> ChatMessageOut:
    return ChatMessageOut(
        id=m.id,
        sender=m.sender,
        recipient=m.recipient,
        text=m.text,
        status=m.status,
        source=m.source,
        refs=[ChatRef(**r) for r in m.refs or []],
        actions=[ChatAction(**a) for a in m.actions or []],
        created_at=m.created_at,
    )


@router.get("/chat", response_model=list[ChatMessageOut])
def list_chat(limit: int = 60, db: Session = Depends(get_db)) -> list[ChatMessageOut]:
    rows = db.scalars(
        select(ChatMessage).order_by(ChatMessage.seq.desc()).limit(min(max(limit, 1), 200))
    )
    return [_out(m) for m in reversed(rows.all())]


@router.post("/chat", response_model=ChatPosted, status_code=201)
def post_chat(
    body: ChatIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> ChatPosted:
    try:
        ask, reply = chat.post(db, body.text, session["email"], body.about)
    except chat.TooManyPending:
        raise HTTPException(429, "Earlier messages are still waiting for an answer") from None
    except chat.BadTarget:
        raise HTTPException(422, "You can only correct a reply from the organization") from None
    return ChatPosted(ask=_out(ask), reply=_out(reply))
