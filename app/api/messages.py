"""Founder-sent role messages. The sender is always the founder (the only principal with a
session); agents send in-process through app/policy/chain.py."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.session import get_db
from app.policy import chain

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
