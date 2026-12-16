"""Founder approval queue (S08). Reading needs a session; deciding also needs the CSRF token."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.core.state import InvalidTransitionError
from app.db.models import Approval, Plan
from app.db.session import get_db
from app.engineering import lessons
from app.org import departments, planning, weekly

router = APIRouter(
    prefix="/api/approvals", tags=["approvals"], dependencies=[Depends(current_session)]
)


DECIDED_LIMIT = 100


class PlanTaskOut(BaseModel):
    key: str
    title: str
    description: str
    assignee: str
    depends_on: list[str]


class PlanDetailOut(BaseModel):
    id: str
    request_task_id: str
    status: str
    change: str | None
    ceo_risk: str | None
    risk: str | None
    risk_reasons: list[str]
    board_verdict: str | None
    board_rationale: str | None
    board_alternative: str | None
    tasks: list[PlanTaskOut]


class ApprovalOut(BaseModel):
    id: str
    kind: str
    title: str
    summary: str
    risk: str
    status: str
    reason: str | None
    requested_by: str
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime
    plan: PlanDetailOut | None  # None for a weekly-review proposal
    review_id: str | None = None
    policy: str | None = None  # a proposal's policy change: which policy ...
    policy_body: str | None = None  # ... and its complete new content
    constitution_line: str | None = None  # a drafted line to add to the Constitution
    department_id: str | None = None  # S12: a department registration (see /api/departments)


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=1000)


def _out(a: Approval, p: Plan | None) -> ApprovalOut:
    plan = (
        None
        if p is None
        else PlanDetailOut(
            id=p.id,
            request_task_id=p.request_task_id,
            status=p.status,
            change=p.change,
            ceo_risk=p.ceo_risk,
            risk=p.risk,
            risk_reasons=p.risk_reasons,
            board_verdict=p.board_verdict,
            board_rationale=p.board_rationale,
            board_alternative=p.board_alternative,
            tasks=[PlanTaskOut(**t) for t in p.body.get("tasks", [])],
        )
    )
    return ApprovalOut(
        id=a.id,
        kind=a.kind,
        title=a.title,
        summary=a.summary,
        risk=a.risk,
        status=a.status,
        reason=a.reason,
        requested_by=a.requested_by,
        decided_by=a.decided_by,
        decided_at=a.decided_at,
        created_at=a.created_at,
        plan=plan,
        review_id=a.review_id,
        policy=(a.proposal or {}).get("policy"),
        policy_body=(a.proposal or {}).get("body"),
        constitution_line=(a.proposal or {}).get("constitution_line"),
        department_id=(a.proposal or {}).get("department_id") if a.kind == "department" else None,
    )


@router.get("", response_model=list[ApprovalOut])
def list_approvals(
    state: Literal["pending", "decided"] = "pending", db: Session = Depends(get_db)
) -> list[ApprovalOut]:
    wanted = Approval.status == "pending" if state == "pending" else Approval.status != "pending"
    query = select(Approval, Plan).outerjoin(Plan, Plan.id == Approval.plan_id).where(wanted)
    if state == "decided":  # history is capped (the page says so); nothing undecided is ever hidden
        query = query.order_by(Approval.decided_at.desc()).limit(DECIDED_LIMIT)
    else:
        query = query.order_by(Approval.created_at.desc())
    return [_out(a, p) for a, p in db.execute(query).all()]


@router.post("/{approval_id}/decision", response_model=ApprovalOut)
def decide(
    approval_id: str,
    body: DecisionIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> ApprovalOut:
    try:
        found = db.get(Approval, approval_id)
        if found is not None and found.kind == "proposal":  # S10: a weekly-review proposal
            approval = weekly.decide_proposal(
                db, approval_id, body.decision, body.reason, session["email"]
            )
            return _out(approval, None)
        if found is not None and found.kind == lessons.KIND:  # S22: a suggested coder lesson
            approval = lessons.decide(db, approval_id, body.decision, body.reason, session["email"])
            return _out(approval, None)
        if found is not None and found.kind == "department":  # S12: register a department
            approval = departments.decide(
                db, approval_id, body.decision, body.reason, session["email"]
            )
            return _out(approval, None)
        approval = planning.decide(db, approval_id, body.decision, body.reason, session["email"])
    except (weekly.NotPending, departments.NotPending, lessons.NotPending):
        raise HTTPException(409, "This has already been decided") from None
    except LookupError:
        raise HTTPException(404, "Approval not found") from None
    except planning.NotPending:
        raise HTTPException(409, "This has already been decided") from None
    except planning.NotReviewed:
        raise HTTPException(
            409, "The Board has not reviewed this plan. Reject it and ask the CEO again."
        ) from None
    except InvalidTransitionError as e:
        db.rollback()
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    plan = db.get(Plan, approval.plan_id) if approval.plan_id else None
    if plan is None:
        raise HTTPException(404, "Plan not found")
    return _out(approval, plan)
