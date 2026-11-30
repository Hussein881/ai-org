from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import Event, ModelUsage, Role, RoleVersion
from app.db.session import get_db
from app.gateway import ledger
from app.gateway.ledger import day_start
from app.gateway.types import utcnow
from app.policy.model_policy import cached_policy

router = APIRouter(prefix="/api/roles", tags=["roles"], dependencies=[Depends(current_session)])


class RoleOut(BaseModel):
    slug: str
    name: str
    department: str
    reports_to: str
    model: str
    provider: str
    status: str
    version: int


class RoleDetail(RoleOut):
    route: str
    calls_today: int
    summary: str
    responsibilities: list[str]


def _card(db: Session, role: Role) -> dict[str, Any]:
    rv = db.scalar(
        select(RoleVersion).where(
            RoleVersion.role_id == role.id, RoleVersion.version == role.current_version
        )
    )
    return rv.card if rv else {}


def _out(db: Session, role: Role) -> RoleOut:
    card = _card(db, role)
    return RoleOut(
        slug=role.slug,
        name=role.name,
        department=role.department,
        reports_to=role.reports_to,
        model=card.get("model", ""),
        provider=card.get("provider", ""),
        status=role.status,
        version=role.current_version,
    )


@router.get("", response_model=list[RoleOut])
def list_roles(db: Session = Depends(get_db)) -> list[RoleOut]:
    return [_out(db, r) for r in db.scalars(select(Role).order_by(Role.created_at, Role.slug))]


class RoleActivity(BaseModel):
    slug: str
    calls_today: int
    last_event_kind: str | None
    last_event_at: datetime | None


@router.get("/activity", response_model=list[RoleActivity])
def roles_activity(db: Session = Depends(get_db)) -> list[RoleActivity]:
    """Read-only summary for the org cards: calls today and the latest event per role."""
    policy = cached_policy(get_settings().model_policy_path)
    slugs = list(db.scalars(select(Role.slug).order_by(Role.created_at, Role.slug)))
    calls = dict(
        db.execute(
            select(ModelUsage.role, func.count())
            .where(
                ModelUsage.role.in_(slugs),
                ModelUsage.reserved_at >= day_start(utcnow(), policy.day_tz),
                ledger.counts_toward_limits(),
            )
            .group_by(ModelUsage.role)
        )
        .tuples()
        .all()
    )
    latest = (
        select(Event.actor, func.max(Event.seq).label("seq"))
        .where(Event.actor.in_(slugs))
        .group_by(Event.actor)
        .subquery()
    )
    last = {
        actor: (kind, at)
        for actor, kind, at in db.execute(
            select(Event.actor, Event.kind, Event.created_at).join(
                latest, (Event.actor == latest.c.actor) & (Event.seq == latest.c.seq)
            )
        ).tuples()
    }
    return [
        RoleActivity(
            slug=s,
            calls_today=int(calls.get(s, 0)),
            last_event_kind=last.get(s, (None, None))[0],
            last_event_at=last.get(s, (None, None))[1],
        )
        for s in slugs
    ]


@router.get("/{slug}", response_model=RoleDetail)
def get_role(slug: str, db: Session = Depends(get_db)) -> RoleDetail:
    role = db.scalar(select(Role).where(Role.slug == slug))
    if role is None:
        raise HTTPException(404, "Role not found")
    card = _card(db, role)
    policy = cached_policy(get_settings().model_policy_path)
    try:
        prov, model = policy.route_for(slug)[0]
        route = f"{prov} / {model}"
    except (KeyError, IndexError):  # no entry, or an empty list
        route = "no route"
    calls = db.scalar(
        select(func.count())
        .select_from(ModelUsage)
        .where(
            ModelUsage.role == slug,
            ModelUsage.reserved_at >= day_start(utcnow(), policy.day_tz),
            ledger.counts_toward_limits(),
        )
    )
    return RoleDetail(
        route=route,
        calls_today=int(calls or 0),
        **_out(db, role).model_dump(),
        summary=card.get("summary", ""),
        responsibilities=card.get("responsibilities", []),
    )
