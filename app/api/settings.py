"""Settings > Autonomy, Budgets and Prompts (S17, D-054/D-055). Every save is audited."""

import difflib
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import PromptVersion
from app.db.session import get_db
from app.org import org_settings, prompts
from app.org.org_settings import Autonomy, Budgets
from app.policy import governance
from app.policy.model_policy import cached_policy

router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(current_session)])


# ---- autonomy ----------------------------------------------------------------------------
class AutonomyOut(BaseModel):
    level: org_settings.Level
    auto_deploy: bool  # S21, D-055: ai-org deploys itself after a merge
    levels: list[str]
    hard_floor: list[str]  # D-055 items that wait for the founder at every level


class AutonomyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: org_settings.Level
    auto_deploy: bool | None = None  # absent: keep the stored value (older pages send level only)


def _autonomy_out(value: Autonomy) -> AutonomyOut:
    return AutonomyOut(
        level=value.level,
        auto_deploy=value.auto_deploy,
        levels=list(org_settings.LEVELS),
        hard_floor=list(governance.HARD_FLOOR_ITEMS),
    )


@router.get("/settings/autonomy", response_model=AutonomyOut)
def get_autonomy(db: Session = Depends(get_db)) -> AutonomyOut:
    return _autonomy_out(org_settings.autonomy(db))


@router.put("/settings/autonomy", response_model=AutonomyOut)
def put_autonomy(
    body: AutonomyIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> AutonomyOut:
    keep = org_settings.autonomy(db).auto_deploy if body.auto_deploy is None else body.auto_deploy
    value = Autonomy(level=body.level, auto_deploy=keep)
    return _autonomy_out(org_settings.put_autonomy(db, value, session["email"]))


# ---- budgets -----------------------------------------------------------------------------
class Limit(BaseModel):
    min: int
    max: int
    default: int


class BudgetsOut(BaseModel):
    budgets: Budgets
    limits: dict[str, Limit]
    route_options: dict[str, list[str]]  # route key -> entries an override may put first


def _limits() -> dict[str, Limit]:
    out: dict[str, Limit] = {}
    for name, f in Budgets.model_fields.items():
        lo = next((m.ge for m in f.metadata if getattr(m, "ge", None) is not None), None)
        hi = next((m.le for m in f.metadata if getattr(m, "le", None) is not None), None)
        if isinstance(lo, int) and isinstance(hi, int) and isinstance(f.default, int):
            out[name] = Limit(min=lo, max=hi, default=f.default)
    return out


def _budgets_out(value: Budgets) -> BudgetsOut:
    policy = cached_policy(get_settings().model_policy_path)
    return BudgetsOut(
        budgets=value, limits=_limits(), route_options=org_settings.route_options(policy)
    )


@router.get("/settings/budgets", response_model=BudgetsOut)
def get_budgets(db: Session = Depends(get_db)) -> BudgetsOut:
    return _budgets_out(org_settings.budgets(db))


@router.put("/settings/budgets", response_model=BudgetsOut)
def put_budgets(
    body: Budgets,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> BudgetsOut:
    """Out-of-range values are refused by validation (422); so is a route override that names
    a route without a choice or an entry not already in that route."""
    policy = cached_policy(get_settings().model_policy_path)
    try:
        saved = org_settings.put_budgets(db, body, session["email"], policy)
    except org_settings.InvalidOverride as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    return _budgets_out(saved)


# ---- prompts -----------------------------------------------------------------------------
class PromptSummary(BaseModel):
    key: str
    label: str
    version: int
    source: str
    actor: str
    created_at: datetime | None
    is_default: bool


class PromptVersionOut(BaseModel):
    key: str
    version: int
    source: str
    actor: str
    created_at: datetime
    sha256: str
    text: str
    diff_vs_current: str  # unified diff from this version to the current text ("" if the same


class PromptVersionMeta(BaseModel):
    version: int
    source: str
    actor: str
    created_at: datetime


class PromptDetail(BaseModel):
    key: str
    label: str
    current: PromptSummary
    text: str
    default_text: str
    versions: list[PromptVersionMeta]  # newest first


class PromptIn(BaseModel):
    text: str = Field(default=..., min_length=1, max_length=prompts.MAX_CHARS)


def _key(key: str) -> str:
    if key not in prompts.DEFAULTS:
        raise HTTPException(404, "No such prompt")
    return key


def _summary(db: Session, key: str) -> PromptSummary:
    rows = prompts.history(db, key)
    cur = prompts.current(db, key)
    top = rows[0] if rows else None
    return PromptSummary(
        key=key,
        label=prompts.LABELS[key],
        version=cur.version,
        source=top.source if top else "default",
        actor=top.actor if top else "system",
        created_at=top.created_at if top else None,
        is_default=cur.text == prompts.DEFAULTS[key],
    )


def _version_out(db: Session, row: PromptVersion) -> PromptVersionOut:
    cur = prompts.current(db, row.key)
    diff = "\n".join(
        difflib.unified_diff(
            row.text.splitlines(),
            cur.text.splitlines(),
            f"v{row.version}",
            f"v{cur.version} (current)",
            lineterm="",
        )
    )
    return PromptVersionOut(
        key=row.key,
        version=row.version,
        source=row.source,
        actor=row.actor,
        created_at=row.created_at,
        sha256=row.sha256,
        text=row.text,
        diff_vs_current=diff,
    )


@router.get("/prompts", response_model=list[PromptSummary])
def list_prompts(db: Session = Depends(get_db)) -> list[PromptSummary]:
    return [_summary(db, k) for k in prompts.DEFAULTS]


@router.get("/prompts/{key}", response_model=PromptDetail)
def get_prompt(key: str, db: Session = Depends(get_db)) -> PromptDetail:
    _key(key)
    return PromptDetail(
        key=key,
        label=prompts.LABELS[key],
        current=_summary(db, key),
        text=prompts.current(db, key).text,
        default_text=prompts.DEFAULTS[key],
        versions=[
            PromptVersionMeta(
                version=r.version, source=r.source, actor=r.actor, created_at=r.created_at
            )
            for r in prompts.history(db, key)
        ],
    )


@router.get("/prompts/{key}/versions/{version}", response_model=PromptVersionOut)
def get_prompt_version(key: str, version: int, db: Session = Depends(get_db)) -> PromptVersionOut:
    _key(key)
    row = prompts.version(db, key, version)
    if row is None:
        raise HTTPException(404, "No such version")
    return _version_out(db, row)


@router.put("/prompts/{key}", response_model=PromptVersionOut)
def save_prompt(
    key: str,
    body: PromptIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> PromptVersionOut:
    """A new version (in-flight tasks keep the version they started with)."""
    _key(key)
    try:
        row = prompts.save(db, key, body.text, session["email"])
    except prompts.PromptConflict as e:
        raise HTTPException(409, str(e)) from None
    except prompts.PromptError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    return _version_out(db, row)


@router.post("/prompts/{key}/reset", response_model=PromptVersionOut)
def reset_prompt(
    key: str,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> PromptVersionOut:
    """A new version holding the built-in default; the history is kept."""
    _key(key)
    try:
        row = prompts.reset(db, key, session["email"])
    except prompts.PromptConflict as e:
        raise HTTPException(409, str(e)) from None
    return _version_out(db, row)
