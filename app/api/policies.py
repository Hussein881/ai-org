"""Founder policies, corrections and the weekly review (S10). Writes need the CSRF token."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.models import Approval, Correction, WeeklyReview
from app.db.session import get_db
from app.gateway.types import utcnow
from app.org import corrections, policies, weekly

router = APIRouter(prefix="/api", tags=["policies"], dependencies=[Depends(current_session)])


# ---- policies ------------------------------------------------------------------------------
class PolicyVersionOut(BaseModel):
    id: str
    key: str
    version: int
    body: str
    reason: str
    diff: str
    author: str
    approved_by: str
    correction_id: str | None
    proposal_id: str | None
    reverted_to: int | None
    created_at: datetime


class PolicyOut(BaseModel):
    key: str
    title: str
    version: int  # 0 = never written (the empty default is in force)
    body: str
    versions: list[PolicyVersionOut]


def _v(r: Any) -> PolicyVersionOut:
    return PolicyVersionOut(
        id=r.id,
        key=r.key,
        version=r.version,
        body=r.body,
        reason=r.reason,
        diff=r.diff,
        author=r.author,
        approved_by=r.approved_by,
        correction_id=r.correction_id,
        proposal_id=r.proposal_id,
        reverted_to=r.reverted_to,
        created_at=r.created_at,
    )


def _policy(db: Session, key: str) -> PolicyOut:
    rows = policies.versions(db, key)
    return PolicyOut(
        key=key,
        title=policies.TITLES[key],
        version=rows[0].version if rows else 0,
        body=rows[0].body if rows else policies.default_body(key),
        versions=[_v(r) for r in rows],
    )


@router.get("/policies", response_model=list[PolicyOut])
def list_policies(db: Session = Depends(get_db)) -> list[PolicyOut]:
    return [_policy(db, k) for k in policies.KEYS]


class RevertIn(BaseModel):
    version: int = Field(ge=1)


@router.post("/policies/{key}/revert", response_model=PolicyOut)
def revert_policy(
    key: str,
    body: RevertIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> PolicyOut:
    """One click: a new version with the chosen older body, approved by the founder."""
    if key not in policies.KEYS:
        raise HTTPException(404, "No such policy")
    try:
        policies.revert(db, key, body.version, session["email"])
    except LookupError:
        raise HTTPException(404, "No such version") from None
    except policies.Unchanged:
        db.rollback()
        raise HTTPException(409, "That version is already in force") from None
    except policies.PolicyError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    return _policy(db, key)


# ---- corrections ---------------------------------------------------------------------------
class CorrectionIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    target_kind: Literal["decision", "classification", "message", "briefing_item", "chat", "other"]
    target_id: str | None = Field(default=None, max_length=36)


class CorrectionOut(BaseModel):
    id: str
    text: str
    target_kind: str | None
    target_id: str | None
    status: str
    policy_key: str | None
    version_id: str | None
    note: str | None
    created_at: datetime
    updated_at: datetime


def _c(c: Correction) -> CorrectionOut:
    return CorrectionOut(
        id=c.id,
        text=c.text,
        target_kind=c.target_kind,
        target_id=c.target_id,
        status=c.status,
        policy_key=c.policy_key,
        version_id=c.version_id,
        note=c.note,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


@router.post("/corrections", response_model=CorrectionOut, status_code=201)
def create_correction(
    body: CorrectionIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> CorrectionOut:
    try:
        row = corrections.create(db, body.text, session["email"], body.target_kind, body.target_id)
    except corrections.CorrectionError as e:
        raise HTTPException(422, str(e)) from None
    return _c(row)


@router.get("/corrections", response_model=list[CorrectionOut])
def list_corrections(limit: int = 50, db: Session = Depends(get_db)) -> list[CorrectionOut]:
    rows = db.scalars(
        select(Correction).order_by(Correction.created_at.desc()).limit(min(max(limit, 1), 200))
    )
    return [_c(c) for c in rows]


@router.post("/corrections/{correction_id}/retry", response_model=CorrectionOut)
def retry_correction(correction_id: str, db: Session = Depends(get_db)) -> CorrectionOut:
    try:
        return _c(corrections.retry(db, correction_id))
    except LookupError:
        raise HTTPException(404, "No such correction") from None
    except corrections.CorrectionError as e:
        raise HTTPException(409, str(e)) from None


# ---- weekly reviews ------------------------------------------------------------------------
class ProposalOut(BaseModel):
    approval_id: str
    title: str
    rationale: str
    status: str
    policy: str | None
    body: str | None
    reason: str | None


class ReviewOut(BaseModel):
    id: str
    week_start: str
    trigger: str
    status: str
    summary: str
    metrics: dict[str, Any]
    note: str | None
    created_at: datetime
    proposals: list[ProposalOut]


def _r(db: Session, r: WeeklyReview) -> ReviewOut:
    props = db.scalars(
        select(Approval).where(Approval.review_id == r.id).order_by(Approval.created_at)
    )
    return ReviewOut(
        id=r.id,
        week_start=r.week_start.isoformat(),
        trigger=r.trigger,
        status=r.status,
        summary=r.summary,
        metrics=r.metrics,
        note=r.note,
        created_at=r.created_at,
        proposals=[
            ProposalOut(
                approval_id=a.id,
                title=a.title,
                rationale=a.summary,
                status=a.status,
                policy=(a.proposal or {}).get("policy"),
                body=(a.proposal or {}).get("body"),
                reason=a.reason,
            )
            for a in props
        ],
    )


@router.get("/reviews", response_model=list[ReviewOut])
def list_reviews(limit: int = 12, db: Session = Depends(get_db)) -> list[ReviewOut]:
    rows = db.scalars(
        select(WeeklyReview).order_by(WeeklyReview.created_at.desc()).limit(min(max(limit, 1), 52))
    )
    return [_r(db, r) for r in rows]


@router.get("/reviews/{review_id}", response_model=ReviewOut)
def get_review(review_id: str, db: Session = Depends(get_db)) -> ReviewOut:
    r = db.get(WeeklyReview, review_id)
    if r is None:
        raise HTTPException(404, "No such review")
    return _r(db, r)


@router.post("/reviews/run", response_model=ReviewOut, status_code=201)
def run_review(db: Session = Depends(get_db)) -> ReviewOut:
    """Writes a review now (trigger=manual) from the numbers alone: the model lives on the
    worker host, so this one has no proposals. The scheduled review is unaffected."""
    r = weekly.build(db, utcnow(), "manual")
    if r is None:
        raise HTTPException(409, "review not written")
    return _r(db, r)
