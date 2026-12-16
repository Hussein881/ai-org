"""S19: the CEO and Chief of Staff exchange behind a plan, the founder's 👍/👎, and whether the
Chief of Staff is worth it."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.models import Deliberation, Task
from app.db.session import get_db
from app.org import deliberation

router = APIRouter(prefix="/api", tags=["deliberations"], dependencies=[Depends(current_session)])


class PlanStep(BaseModel):
    key: str
    title: str
    description: str
    assignee: str
    depends_on: list[str]


class PlanBody(BaseModel):
    summary: str
    risk: str
    change: str
    tasks: list[PlanStep]
    hard_floor: list[str] | None = None


class CosPoint(BaseModel):
    round: int
    point: int
    severity: Literal["blocker", "major", "minor"]
    step: str
    issue: str
    suggestion: str


class PointMark(BaseModel):
    round: int
    point: int
    mark: Literal["accepted", "rejected", "unanswered"]
    reason: str


class DeliberationCall(BaseModel):
    step: str
    round: int
    ok: bool
    ms: int
    provider: str | None = None
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    readable: bool | None = None


class DeliberationOut(BaseModel):
    id: str
    request_task_id: str
    plan_id: str | None
    created_at: datetime
    status: Literal["reviewed", "not_reviewed"]
    reason: str | None
    rounds: int
    changed: bool
    cos_vendor: str | None
    draft: PlanBody
    final: PlanBody
    critique: list[CosPoint]
    marks: list[PointMark]
    calls: list[DeliberationCall]
    added_ms: int
    ratings: dict[str, Literal["up", "down"]]


class RatingIn(BaseModel):
    round: int = Field(ge=1, le=2)
    point: int = Field(ge=1, le=deliberation.MAX_POINTS)
    rating: Literal["up", "down"] | None


class Outcomes(BaseModel):
    plans: int
    steps: int
    qa_first_pass_pct: float | None
    failed_steps_pct: float | None
    corrections: int


class EffectivenessOut(BaseModel):
    plans: int
    reviewed: int
    not_reviewed: int
    same_vendor: int
    points: int
    accepted: int
    acceptance_pct: float | None
    changed_pct: float | None
    added_ms_p50: int | None
    added_ms_p95: int | None
    codex_calls: int
    changed_outcomes: Outcomes
    unchanged_outcomes: Outcomes
    thumbs_up: int
    thumbs_down: int
    thumbs_up_pct: float | None
    recommendation: str | None


def _out(row: Deliberation) -> DeliberationOut:
    data: dict[str, Any] = {c: getattr(row, c) for c in DeliberationOut.model_fields}
    return DeliberationOut.model_validate(data)


@router.get("/tasks/{task_id}/deliberation", response_model=DeliberationOut | None)
def get_deliberation(task_id: str, db: Session = Depends(get_db)) -> DeliberationOut | None:
    """The exchange behind a plan request; null while there is none (not yet, or not a plan
    request), so the task page can ask without an error. 404 only for an unknown task."""
    if db.get(Task, task_id) is None:
        raise HTTPException(404, "no such task")
    row = db.scalar(select(Deliberation).where(Deliberation.request_task_id == task_id))
    return None if row is None else _out(row)


@router.post("/deliberations/{deliberation_id}/rating", response_model=DeliberationOut)
def rate_point(
    deliberation_id: str,
    body: RatingIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> DeliberationOut:
    try:
        row = deliberation.rate(
            db, deliberation_id, body.round, body.point, body.rating, session["email"]
        )
    except LookupError:
        raise HTTPException(404, "no such deliberation or point") from None
    return _out(row)


@router.get("/usage/cos", response_model=EffectivenessOut)
def cos_effectiveness(db: Session = Depends(get_db)) -> EffectivenessOut:
    return EffectivenessOut.model_validate(deliberation.effectiveness(db))
