"""Founder settings for autonomy and budgets (S17, D-054/D-055), stored in `app_settings`.

Everything here is read at call time, so a change takes effect on the next decision or model call
without a restart. A stored value that no longer validates falls back to the strictest reading
(autonomy: approve_all) or the defaults (budgets), never to something looser."""

import logging
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.db.models import AppSetting, AuditLog
from app.policy.model_policy import ModelPolicy

log = logging.getLogger("aiorg.org_settings")

AUTONOMY_KEY, BUDGETS_KEY = "autonomy", "budgets"
Level = Literal["headless", "risk_gated", "approve_all"]
LEVELS: tuple[Level, ...] = ("headless", "risk_gated", "approve_all")


class Autonomy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Level  # required: a body or stored row without it is invalid, never the loosest level
    auto_deploy: bool = True  # D-055: ai-org deploys itself after a merge (S21, app/ops/deploy.py)


class Budgets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_review_rounds: int = Field(default=3, ge=1, le=3)  # the first review + repair rounds
    coder_max_turns: int = Field(default=30, ge=5, le=100)
    coder_timeout_s: int = Field(default=900, ge=60, le=3600)
    parallel_coders: int = Field(default=2, ge=1, le=4)
    cos_rounds: int = Field(default=1, ge=1, le=2)  # Chief of Staff deliberation rounds (S19)
    route_overrides: dict[str, str] = Field(default_factory=dict, max_length=40)


class InvalidOverride(ValueError):
    pass


def route_options(policy: ModelPolicy) -> dict[str, list[str]]:
    """Route keys that have a choice (two or more entries) and the entries they may prefer."""
    return {k: list(v) for k, v in sorted(policy.routes.items()) if len(v) > 1}


def check_overrides(policy: ModelPolicy, overrides: dict[str, str]) -> None:
    """An override may only pick an entry already in that key's route: it reorders, never widens.
    A pinned route (one entry) has nothing to choose."""
    options = route_options(policy)
    for key, entry in overrides.items():
        if key not in options:
            raise InvalidOverride(f"{key!r} is not a route with a choice in model_policy.yaml")
        if entry not in options[key]:
            raise InvalidOverride(f"{entry!r} is not one of the routes for {key!r}")


def apply_override(cands: list[tuple[str, str]], entry: str | None) -> list[tuple[str, str]]:
    """`entry` first, the rest in their order. An entry not in the route changes nothing."""
    if not entry:
        return cands
    prov, _, model = entry.partition(":")
    pick = (prov, model)
    if pick not in cands:
        return cands
    return [pick, *[c for c in cands if c != pick]]


def _raw(db: Session, key: str) -> dict[str, object] | None:
    row = db.get(AppSetting, key)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else None


def autonomy(db: Session) -> Autonomy:
    raw = _raw(db, AUTONOMY_KEY)
    if raw is None:
        return Autonomy(level="headless")  # D-054 default when the founder never chose
    try:
        return Autonomy.model_validate(raw)
    except ValidationError:
        log.error("stored autonomy setting is invalid: using approve_all")
        return Autonomy(level="approve_all", auto_deploy=False)  # fail closed


def budgets(db: Session) -> Budgets:
    raw = _raw(db, BUDGETS_KEY)
    if raw is None:
        return Budgets()
    try:
        return Budgets.model_validate(raw)
    except ValidationError:
        log.error("stored budgets are invalid: using the defaults")
        return Budgets()


def _put(db: Session, key: str, value: BaseModel, actor: str) -> None:
    before = _raw(db, key)
    row = db.get(AppSetting, key, with_for_update=True)
    dumped = value.model_dump()
    if row is None:
        db.add(AppSetting(key=key, value=dumped, actor=actor))
    else:
        row.value, row.actor, row.updated_at = dumped, actor, datetime.now().astimezone()
    db.add(
        AuditLog(
            actor=actor,
            action=f"settings.{key}",
            task_id=None,
            detail={"before": before, "after": dumped},
            data_class="founder_private",
        )
    )
    db.commit()


def put_autonomy(db: Session, value: Autonomy, actor: str) -> Autonomy:
    _put(db, AUTONOMY_KEY, value, actor)
    return value


def put_budgets(db: Session, value: Budgets, actor: str, policy: ModelPolicy) -> Budgets:
    """Raises InvalidOverride."""
    check_overrides(policy, value.route_overrides)
    _put(db, BUDGETS_KEY, value, actor)
    return value
