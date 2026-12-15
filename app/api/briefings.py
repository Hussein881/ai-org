"""Constitution, delivery settings, briefings, alerts (dashboard bell) and evidence records."""

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.db.models import Alert, Briefing, BriefingItem, ConstitutionVersion, Outbox
from app.db.session import get_db
from app.gateway.types import utcnow
from app.org import alerts, briefing, constitution, departments, notify

router = APIRouter(prefix="/api", tags=["briefings"], dependencies=[Depends(current_session)])


# ---- constitution --------------------------------------------------------------------------
class ConstitutionOut(BaseModel):
    version: int
    text: str
    source: str
    actor: str
    created_at: datetime


class ConstitutionVersionOut(BaseModel):
    version: int
    source: str
    actor: str
    created_at: datetime


class ConstitutionIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


def _const_out(c: ConstitutionVersion) -> ConstitutionOut:
    return ConstitutionOut(
        version=c.version, text=c.text, source=c.source, actor=c.actor, created_at=c.created_at
    )


@router.get("/constitution", response_model=ConstitutionOut)
def get_constitution(db: Session = Depends(get_db)) -> ConstitutionOut:
    row = constitution.current(db)
    if row is None:
        raise HTTPException(404, "no constitution loaded yet")
    return _const_out(row)


@router.put("/constitution", response_model=ConstitutionOut)
def put_constitution(
    body: ConstitutionIn,
    db: Session = Depends(get_db),
    session: dict[str, str] = Depends(current_session),
) -> ConstitutionOut:
    try:
        return _const_out(constitution.save(db, body.text, session["email"]))
    except constitution.ConstitutionError as e:
        raise HTTPException(409 if "same time" in str(e) else 422, str(e)) from None


@router.get("/constitution/versions", response_model=list[ConstitutionVersionOut])
def constitution_versions(db: Session = Depends(get_db)) -> list[ConstitutionVersionOut]:
    return [
        ConstitutionVersionOut(
            version=c.version, source=c.source, actor=c.actor, created_at=c.created_at
        )
        for c in constitution.versions(db)
    ]


@router.get("/constitution/versions/{version}", response_model=ConstitutionOut)
def constitution_version(version: int, db: Session = Depends(get_db)) -> ConstitutionOut:
    row = db.scalar(select(ConstitutionVersion).where(ConstitutionVersion.version == version))
    if row is None:
        raise HTTPException(404, "no such version")
    return _const_out(row)


# ---- delivery settings ---------------------------------------------------------------------
@router.get("/settings/notify", response_model=notify.NotifySettings)
def get_notify(db: Session = Depends(get_db)) -> notify.NotifySettings:
    return notify.get(db)


@router.put("/settings/notify", response_model=notify.NotifySettings)
def put_notify(
    body: notify.NotifySettings,
    db: Session = Depends(get_db),
    session: dict[str, str] = Depends(current_session),
) -> notify.NotifySettings:
    return notify.put(db, body, session["email"])


# ---- briefings -----------------------------------------------------------------------------
class BriefingItemOut(BaseModel):
    id: str
    section: str
    text: str
    evidence_kind: str
    evidence_id: str
    occurred_at: datetime


class BriefingSectionOut(BaseModel):
    key: str
    title: str
    items: list[BriefingItemOut]
    overflow: int = 0


class BriefingOut(BaseModel):
    id: str
    day: date
    trigger: str
    status: str
    window_start: datetime
    window_end: datetime
    created_at: datetime
    item_count: int


class BriefingDetail(BriefingOut):
    summary: str | None
    qa_problems: list[str]
    summary_note: str | None
    sections: list[BriefingSectionOut]


def _b_out(b: Briefing) -> BriefingOut:
    return BriefingOut(
        id=b.id,
        day=b.day,
        trigger=b.trigger,
        status=b.status,
        window_start=b.window_start,
        window_end=b.window_end,
        created_at=b.created_at,
        item_count=int(b.qa.get("items", 0)),
    )


@router.get("/briefings", response_model=list[BriefingOut])
def list_briefings(limit: int = 60, db: Session = Depends(get_db)) -> list[BriefingOut]:
    rows = db.scalars(
        select(Briefing).order_by(Briefing.created_at.desc()).limit(min(max(limit, 1), 200))
    )
    return [_b_out(b) for b in rows]


@router.get("/briefings/{briefing_id}", response_model=BriefingDetail)
def get_briefing(briefing_id: str, db: Session = Depends(get_db)) -> BriefingDetail:
    b = db.get(Briefing, briefing_id)
    if b is None:
        raise HTTPException(404, "no such briefing")
    items = db.scalars(
        select(BriefingItem).where(BriefingItem.briefing_id == b.id).order_by(BriefingItem.position)
    ).all()
    titles = {s.key: (s.title, s.order) for s in briefing.sections()}
    # S12: an approved department's section is listed (empty) before it has any output
    registered = departments.briefing_sections(db, approved_before=b.created_at)
    for key, title, order in registered:
        titles.setdefault(key, (title, order))
    overflow: dict[str, int] = b.qa.get("overflow", {})
    keys = sorted(
        {i.section for i in items} | set(overflow) | {k for k, _, _ in registered},
        key=lambda k: (titles.get(k, (k, 999))[1], k),
    )
    sections = [
        BriefingSectionOut(
            key=k,
            title=titles.get(k, (k, 0))[0],
            overflow=overflow.get(k, 0),
            items=[
                BriefingItemOut(
                    id=i.id,
                    section=i.section,
                    text=i.text,
                    evidence_kind=i.evidence_kind,
                    evidence_id=i.evidence_id,
                    occurred_at=i.occurred_at,
                )
                for i in items
                if i.section == k
            ],
        )
        for k in keys
    ]
    return BriefingDetail(
        **_b_out(b).model_dump(),
        summary=b.summary,
        qa_problems=list(b.qa.get("problems", [])),
        summary_note=b.qa.get("summary_note"),
        sections=sections,
    )


@router.post("/briefings", response_model=BriefingOut, status_code=201)
def run_briefing(db: Session = Depends(get_db)) -> BriefingOut:
    """Writes a briefing now (trigger=manual). The scheduled one is unaffected."""
    b = briefing.build(db, utcnow(), "manual")
    if b is None:  # only scheduled briefings can collide; kept for type safety
        raise HTTPException(409, "briefing not written")
    return _b_out(b)


# ---- alerts (the dashboard bell) -----------------------------------------------------------
class AlertOut(BaseModel):
    id: str
    kind: str
    severity: str
    title: str
    body: str
    role: str
    action_needed: bool
    link: str
    created_at: datetime
    read_at: datetime | None
    delivery: dict[str, str]


class AlertList(BaseModel):
    unread: int
    items: list[AlertOut]


@router.get("/alerts", response_model=AlertList)
def list_alerts(limit: int = 50, db: Session = Depends(get_db)) -> AlertList:
    rows = db.scalars(
        select(Alert).order_by(Alert.created_at.desc()).limit(min(max(limit, 1), 200))
    ).all()
    deliveries: dict[str, dict[str, str]] = {}
    for o in db.scalars(select(Outbox).where(Outbox.alert_id.in_([a.id for a in rows]))):
        deliveries.setdefault(o.alert_id, {})[o.channel] = (
            o.status if o.status == "sent" else f"pending ({o.last_error or 'queued'})"
        )
    return AlertList(
        unread=alerts.unread_count(db),
        items=[
            AlertOut(
                id=a.id,
                kind=a.kind,
                severity=a.severity,
                title=a.title,
                body=a.body,
                role=a.role,
                action_needed=a.action_needed,
                link=a.link,
                created_at=a.created_at,
                read_at=a.read_at,
                delivery=deliveries.get(a.id, {}),
            )
            for a in rows
        ],
    )


class ReadIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)
    all: bool = False  # explicit: an empty id list never means "everything"


@router.post("/alerts/read", status_code=204)
def mark_read(body: ReadIn, db: Session = Depends(get_db)) -> None:
    """Marks the given alerts read; every unread alert only with `all: true`."""
    if not body.all and not body.ids:
        return
    stmt = update(Alert).where(Alert.read_at.is_(None))
    if not body.all:
        stmt = stmt.where(Alert.id.in_(body.ids))
    db.execute(stmt.values(read_at=utcnow()))
    db.commit()


@router.post("/alerts/test", response_model=AlertOut, status_code=201)
def test_alert(db: Session = Depends(get_db)) -> AlertOut:
    """Sends an action-needed test alert through the normal outbox (checks the phone mention)."""
    a = alerts.raise_alert(
        db,
        kind="test",
        severity="info",
        title="Test alert from the AI Org",
        body="If your phone showed a Notion mention for this, alerts reach you.",
        link="/alerts",
        evidence_kind="alert",
        evidence_id="self",
        action_needed=True,
    )
    if a is None:  # no dedupe key, so this cannot happen
        raise HTTPException(500, "alert not written")
    a.evidence_id = a.id
    db.commit()
    return AlertOut(
        id=a.id,
        kind=a.kind,
        severity=a.severity,
        title=a.title,
        body=a.body,
        role=a.role,
        action_needed=a.action_needed,
        link=a.link,
        created_at=a.created_at,
        read_at=None,
        delivery={"notion": "pending (queued)"},
    )


# ---- evidence ------------------------------------------------------------------------------
class EvidenceOut(BaseModel):
    kind: str
    id: str
    created_at: datetime | None
    fields: dict[str, Any]


_HIDDEN = {"password_hash"}


@router.get("/evidence/{kind}/{record_id}", response_model=EvidenceOut)
def evidence(kind: str, record_id: str, db: Session = Depends(get_db)) -> EvidenceOut:
    model = briefing.EVIDENCE.get(kind)
    if model is None:
        raise HTTPException(404, "unknown evidence kind")
    row = db.get(model, record_id)
    if row is None:
        raise HTTPException(404, "no such record")
    fields = {
        c.key: getattr(row, c.key)
        for c in model.__table__.columns
        if c.key not in _HIDDEN and c.key not in ("id", "created_at")
    }
    return EvidenceOut(
        kind=kind,
        id=record_id,
        created_at=getattr(row, "created_at", None),
        fields={
            k: (v.isoformat() if isinstance(v, datetime | date) else v) for k, v in fields.items()
        },
    )
