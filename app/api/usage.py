from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import ModelUsage, ProviderQuota
from app.db.session import get_db
from app.gateway import ledger
from app.gateway.types import utcnow
from app.policy.model_policy import cached_policy

router = APIRouter(prefix="/api", tags=["usage"], dependencies=[Depends(current_session)])

LABELS = {
    "claude_cli": "Claude subscription",
    "anthropic_api": "Claude API",
    "codex_cli": "Codex",
    "gemini_api": "Gemini",
    "openrouter_free": "OpenRouter",
    "openai_api": "OpenAI",
}


class LimitGauge(BaseModel):
    window: str
    model: str | None
    unit: str
    used: float
    limit: float
    hard: bool
    resets_at: datetime | None


class ProviderGauge(BaseModel):
    provider: str
    label: str
    enabled: bool
    pricing_basis: str
    status: str  # ok | warn | exhausted | blocked | disabled
    blocked_until: datetime | None
    limits: list[LimitGauge]


class UsageOut(BaseModel):
    providers: list[ProviderGauge]


CONTEXT_DAYS = 7
CONTEXT_ROWS = 5000
TOP_KINDS = 4
# HTTP providers report the real token count of exactly the prompt we sent; a CLI adds its own
# system prompt and sums several turns, so it can't calibrate the estimator
CALIBRATING = ("anthropic_api", "gemini_api", "openrouter_free")


class Contributor(BaseModel):
    kind: str
    tokens: int


class RoleContext(BaseModel):
    role: str
    calls: int
    avg_prompt_tokens: int
    cache_hit_pct: float | None  # None: no call of this role reported cache tokens
    top: list[Contributor]


class ContextOut(BaseModel):
    days: int
    calibration: float | None  # real / estimated tokens; None until an API call reports usage
    calibration_calls: int
    cache_hit_pct: float | None
    roles: list[RoleContext]


def _hit_pct(read: int, total: int) -> float | None:
    return round(100 * read / total, 1) if total else None


@router.get("/usage/context", response_model=ContextOut)
def context(db: Session = Depends(get_db)) -> ContextOut:
    """S22: what the prompts of the last week were made of."""
    rows = db.execute(
        select(
            ModelUsage.provider,
            ModelUsage.role,
            ModelUsage.prompt_parts,
            ModelUsage.input_tokens,
            ModelUsage.cache_read_tokens,
            ModelUsage.cache_write_tokens,
        )
        .where(
            ModelUsage.outcome == "ok",
            ModelUsage.reserved_at >= utcnow() - timedelta(days=CONTEXT_DAYS),
        )
        .order_by(ModelUsage.reserved_at.desc())
        .limit(CONTEXT_ROWS)
    ).all()
    calls: dict[str, int] = defaultdict(int)
    kinds: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    cache: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # role -> [read, all input]
    real = estimated = calibrated = 0
    for provider, role, parts, tokens_in, read, write in rows:
        if read is not None or write is not None:
            cache[role][0] += read or 0
            cache[role][1] += (tokens_in or 0) + (read or 0) + (write or 0)
        if not parts:
            continue
        calls[role] += 1
        for kind, n in parts.items():
            kinds[role][kind] += n
        if provider in CALIBRATING and tokens_in is not None:
            real += tokens_in + (read or 0) + (write or 0)
            estimated += sum(parts.values())
            calibrated += 1
    factor = real / estimated if estimated and real else None
    scale = factor or 1.0
    roles = [
        RoleContext(
            role=role,
            calls=n,
            avg_prompt_tokens=round(scale * sum(kinds[role].values()) / n),
            cache_hit_pct=_hit_pct(*cache.get(role, [0, 0])),
            top=[
                Contributor(kind=k, tokens=round(scale * v / n))
                for k, v in sorted(kinds[role].items(), key=lambda kv: -kv[1])[:TOP_KINDS]
            ],
        )
        for role, n in calls.items()
    ]
    return ContextOut(
        days=CONTEXT_DAYS,
        calibration=round(factor, 2) if factor else None,
        calibration_calls=calibrated,
        cache_hit_pct=_hit_pct(
            sum(c[0] for c in cache.values()), sum(c[1] for c in cache.values())
        ),
        roles=sorted(roles, key=lambda r: -r.avg_prompt_tokens),
    )


@router.get("/usage", response_model=UsageOut)
def usage(db: Session = Depends(get_db)) -> UsageOut:
    policy = cached_policy(get_settings().model_policy_path)
    now = utcnow()
    out: list[ProviderGauge] = []
    for name, pp in policy.providers.items():
        if name == "fake":
            continue
        quota = db.scalar(select(ProviderQuota).where(ProviderQuota.provider == name))
        blocked = (
            quota.blocked_until
            if quota and quota.blocked_until and quota.blocked_until > now
            else None
        )
        gauges: list[LimitGauge] = []
        worst = 0.0
        exhausted = False
        for lim in pp.limits:
            w = ledger.window_usage(db, name, lim, now, policy)
            gauges.append(
                LimitGauge(
                    window=lim.window,
                    model=lim.model,
                    unit=w.unit,
                    used=w.used,
                    limit=w.limit,
                    hard=lim.hard,
                    resets_at=w.resets_at,
                )
            )
            pct = 100 * w.used / w.limit if w.limit else 0
            worst = max(worst, pct)
            exhausted = exhausted or (lim.hard and w.used >= w.limit)
        if not pp.enabled:
            status = "disabled"
        elif blocked:
            status = "blocked"
        elif exhausted:
            status = "exhausted"
        elif worst >= policy.prefer_api_above_pct:
            status = "warn"
        else:
            status = "ok"
        out.append(
            ProviderGauge(
                provider=name,
                label=LABELS.get(name, name),
                enabled=pp.enabled,
                pricing_basis=pp.pricing_basis,
                status=status,
                blocked_until=blocked,
                limits=gauges,
            )
        )
    return UsageOut(providers=out)
