"""Departments and the skills registry (S12). Reading needs a session; writes also need the CSRF
token. A proposal goes to the approval queue (decided at POST /api/approvals/{id}/decision)."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import Department
from app.db.session import get_db
from app.org import departments, skills

router = APIRouter(prefix="/api", tags=["departments"], dependencies=[Depends(current_session)])


class DepartmentOut(BaseModel):
    id: str
    slug: str
    name: str
    purpose: str
    roles: list[dict[str, Any]]
    sources: list[str]
    schedule: str
    briefing_key: str
    briefing_title: str
    budget_usd_month: int
    backlog_ref: str | None
    status: str  # proposed | approved | rejected
    active: bool  # False until the department's own build slice ships its pipeline
    policy: dict[str, Any]
    build_slice: str | None
    approval_id: str | None
    proposed_by: str
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


def _out(d: Department) -> DepartmentOut:
    return DepartmentOut(
        id=d.id,
        slug=d.slug,
        name=d.name,
        purpose=d.purpose,
        roles=d.roles,
        sources=d.sources,
        schedule=d.schedule,
        briefing_key=d.briefing_key,
        briefing_title=d.briefing_title,
        budget_usd_month=d.budget_usd_month,
        backlog_ref=d.backlog_ref,
        status=d.status,
        active=d.active,
        policy=d.policy,
        build_slice=d.build_slice,
        approval_id=d.approval_id,
        proposed_by=d.proposed_by,
        decided_by=d.decided_by,
        decided_at=d.decided_at,
        created_at=d.created_at,
    )


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(db: Session = Depends(get_db)) -> list[DepartmentOut]:
    rows = db.scalars(select(Department).order_by(Department.created_at.desc()))
    return [_out(d) for d in rows]


@router.post("/departments", response_model=DepartmentOut, status_code=201)
def propose_department(
    body: departments.DepartmentIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> DepartmentOut:
    try:
        dept, _ = departments.propose(db, body, session["email"])
    except departments.RegistrationError as e:
        raise HTTPException(422, str(e)) from None
    return _out(dept)


@router.get("/departments/{slug}", response_model=DepartmentOut)
def get_department(slug: str, db: Session = Depends(get_db)) -> DepartmentOut:
    d = db.scalar(select(Department).where(Department.slug == slug))
    if d is None:
        raise HTTPException(404, "Department not found")
    return _out(d)


# ---- skills registry (read-only) ------------------------------------------------------------
class SkillOut(BaseModel):
    id: str
    name: str
    kind: str  # skill | plugin
    repo: str
    commit: str
    installed: str
    review: str  # approved | unreviewed | rejected
    note: str
    loadable: bool  # False for anything not approved, or not pinned to a full commit


@router.get("/skills", response_model=list[SkillOut])
def list_skills() -> list[SkillOut]:
    try:
        rows = skills.entries(get_settings().skills_registry_path)
    except (OSError, ValidationError, ValueError, skills.SkillRefused) as e:
        raise HTTPException(503, f"The skills registry can't be read: {type(e).__name__}") from None
    return [
        SkillOut(
            id=e.id,
            name=e.name,
            kind=e.kind,
            repo=e.repo,
            commit=e.commit,
            installed=e.installed,
            review=e.review,
            note=e.note,
            loadable=e.review == skills.APPROVED and (e.kind == "plugin" or len(e.commit) == 40),
        )
        for e in rows
    ]
