"""The gateway: route -> data_class -> quota envelope -> fallback chain -> queue until reset."""

import logging
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core import tasks
from app.gateway import ledger
from app.gateway.assemble import assemble, estimate_tokens
from app.gateway.providers.base import Provider
from app.gateway.redact import redact, redact_json, redact_text
from app.gateway.steps import StepBatcher
from app.gateway.types import (
    CODER_ROLE,
    QA_ROLE,
    AllRoutesFailed,
    Clock,
    DataClass,
    DataClassRefused,
    GatewayError,
    Halted,
    PromptPart,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    Queued,
    RateLimited,
    Result,
    Workspace,
    WorkspaceRefused,
    check_class,
    max_class,
    utcnow,
)
from app.policy.model_policy import PUBLIC_ONLY, ModelPolicy

log = logging.getLogger("aiorg.gateway")
# Hard floor, independent of the YAML: what each provider class may ever receive.
FLOOR_PUBLIC_ONLY = PUBLIC_ONLY
BUILD_PAUSE_RETRY = timedelta(minutes=15)
STABLE_KINDS = ("constitution", "role_card", "policy")  # S22: the cacheable prefix
CACHING_PROVIDER = "anthropic_api"  # the only one we send cache_control to
PACK_KIND = "context_pack"  # ledger name for the appended repository context
# Connect failures never reached the provider; these statuses are the provider saying "try again".
RETRYABLE_KINDS = frozenset({"http_500", "http_502", "http_503", "http_529"})


@dataclass(frozen=True)
class TaskRef:
    task_id: str | None = None
    run_id: str | None = None


def systemctl_build_active() -> bool:
    """True if the build runner is active. Unknown state counts as ACTIVE (paused)."""
    try:
        out = subprocess.run(  # noqa: S603
            ["systemctl", "is-active", "build-runner"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    return out.stdout.strip() not in ("inactive", "failed")


class Gateway:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        policy: ModelPolicy,
        providers: dict[str, Provider],
        clock: Clock = utcnow,
        is_build_active: Callable[[], bool] = systemctl_build_active,
        halted: Callable[[], bool] = lambda: False,
    ) -> None:
        self.sf, self.policy, self.providers = session_factory, policy, providers
        self.clock, self.is_build_active = clock, is_build_active
        self.halted = halted

    # ---- helpers -------------------------------------------------------------
    def _claude_pct(self, db: Session, now: datetime) -> float:
        pp = self.policy.providers.get("claude_cli")
        if pp is None or not pp.limits:
            return 0.0
        pcts = []
        for lim in pp.limits:
            w = ledger.window_usage(db, "claude_cli", lim, now, self.policy)
            pcts.append(100.0 * w.used / w.limit if w.limit else 0.0)
        return max(pcts)

    def _candidates(
        self, role: str, purpose: str, db: Session, now: datetime
    ) -> list[tuple[str, str]]:
        from app.org import org_settings  # deferred: app.org imports gateway modules

        cands = self.policy.route_for(role, purpose)
        key = f"{role}.{purpose}"
        if (role in self.policy.prefer_api_roles or key in self.policy.prefer_api_roles) and (
            self._claude_pct(db, now) > self.policy.prefer_api_above_pct
        ):
            cands = sorted(cands, key=lambda c: 0 if c[0] == "anthropic_api" else 1)  # stable
        # S17: the founder's route override (Settings > Budgets) moves one entry of this route
        # first; it can only reorder, never add a provider. Same key choice as route_for.
        route_key = key if key in self.policy.routes else role
        override = org_settings.budgets(db).route_overrides.get(route_key)
        return org_settings.apply_override(cands, override)

    def _paid(self, provider: str) -> bool:
        return self.policy.providers[provider].pricing_basis == "api"

    @staticmethod
    def _allowed(provider: str, pp_classes: Sequence[str], data_class: DataClass) -> bool:
        if data_class == "secret":
            return False
        if provider in FLOOR_PUBLIC_ONLY and data_class != "public":
            return False
        return data_class in pp_classes

    def _with_constitution(
        self, parts: Sequence[PromptPart], role: str = "", purpose: str = "default"
    ) -> list[PromptPart]:
        """Every prompt starts with the current Constitution (founder_private), unless the caller
        already passed one, followed by the founder policies that apply to this role and purpose
        (S10; each cites its version). Nothing stored yet (fresh DB) means nothing to inject."""
        from app.org import constitution, policies  # deferred: app.org imports gateway modules

        out = list(parts)
        with self.sf() as db:
            row = constitution.current(db)
            text = row.text if row is not None else None
            policy_text = policies.prompt_text(db, role, purpose)
        if policy_text is not None and not any(
            p.kind == "policy" and p.text == policy_text for p in out
        ):
            out.insert(0, PromptPart("policy", policy_text, policies.DATA_CLASS))
        if text is not None and not any(p.kind == "constitution" for p in out):
            out.insert(0, PromptPart("constitution", text, constitution.DATA_CLASS))
        return out

    # ---- main entry ----------------------------------------------------------
    def complete(
        self,
        role: str,
        task_ref: TaskRef | None,
        prompt_parts: Sequence[PromptPart],
        schema: dict[str, Any] | None,
        data_class: str,
        budget_hint: int | None = None,
        *,
        purpose: str = "default",
        allow_during_build: bool = False,
        max_output_tokens: int = 1024,
        timeout_s: float = 120.0,
        cancelled: Callable[[], bool] = lambda: False,
        workspace: Workspace | None = None,
        prompt_versions: dict[str, int] | None = None,
        deadline: float | None = None,
    ) -> Result:
        """`prompt_versions` ({prompt key: version}, S17) is stored on each ledger row.
        `deadline` (time.monotonic()) caps the whole call: each attempt gets at most the time
        left, so a fallback never restarts the budget (S19)."""
        declared = check_class(data_class)
        if workspace is not None and not (
            role == CODER_ROLE or (role == QA_ROLE and not workspace.writable)
        ):
            raise WorkspaceRefused(f"role {role!r} may not use tools or a work directory")
        if declared == "secret":
            raise DataClassRefused("secret data is never sent to any model")
        prompt_parts = self._with_constitution(prompt_parts, role, purpose)
        # secret parts are stripped BEFORE assembly; they never reach any prompt
        # each part is also redacted on its own, before assembly can change how its text looks
        parts = [
            PromptPart(p.kind, "[REDACTED:secret]", "secret", False)
            if p.data_class == "secret"
            else PromptPart(p.kind, redact_text(p.text), p.data_class, p.untrusted)
            for p in prompt_parts
        ]
        effective: DataClass = declared
        for p in prompt_parts:
            if p.data_class != "secret":
                effective = max_class(effective, p.data_class)
        cap = budget_hint or self.policy.cap_for(role)
        prompt = redact_text(assemble(parts, cap))
        # S22: the stable leading blocks, and what each part kind adds to the prompt
        prefix = redact_text(assemble([p for p in parts if p.kind in STABLE_KINDS], cap))
        prefix_len = len(prefix) if prompt.startswith(prefix) else 0
        sizes: dict[str, int] = {}
        for p in parts:
            sizes[p.kind] = sizes.get(p.kind, 0) + estimate_tokens(p.text)
        if workspace is not None and workspace.append_system_prompt:
            sizes[PACK_KIND] = estimate_tokens(workspace.append_system_prompt)
        if schema is not None and redact_json(schema) != schema:  # decoded keys and values
            raise DataClassRefused("schema contains secret-looking content")
        ref = task_ref or TaskRef()
        refused = skipped = 0
        failures: list[bool] = []  # one entry per failed attempt: was it retryable?
        maybe_sent = False  # did any failed attempt possibly reach a provider?
        malformed = False  # did a provider answer with an empty/unparseable reply?
        resets: list[datetime] = []
        with self.sf() as db:
            now = self.clock()
            candidates = self._candidates(role, purpose, db, now)
        overflow = self.policy.route_key(role, purpose) in self.policy.overflow_only
        if overflow:  # D-055: paid entries go last, whatever the override or ordering said
            candidates = sorted(candidates, key=lambda c: self._paid(c[0]))  # stable
        # overflow routes: subscription entries blocked by their quota, and those that were not
        # (skipped, failed or paused). A paid entry is tried only if all of them hit their quota.
        sub_quota = sub_other = 0
        for provider, model in candidates:
            if self.halted() or cancelled():
                raise Halted(sent=maybe_sent)
            pp = self.policy.providers[provider]
            prov = self.providers.get(provider)
            sub = overflow and not self._paid(provider)
            if overflow and not sub and (sub_other or not sub_quota):
                log.info("route %s:%s for %s skipped: overflow only", provider, model, role)
                continue
            sub_other += sub  # until this entry turns out to be blocked by its quota (below)
            if not pp.enabled:
                log.info("route %s:%s for %s skipped: provider disabled", provider, model, role)
                continue
            if prov is None or not prov.available():
                log.info("route %s:%s for %s skipped: not available", provider, model, role)
                continue
            if workspace is not None and not getattr(prov, "supports_workspace", False):
                log.info("route %s:%s for %s skipped: no tool support", provider, model, role)
                continue
            if not self._allowed(provider, pp.allowed_data_classes, effective):
                refused += 1
                continue
            if provider == "claude_cli" and not allow_during_build and self.is_build_active():
                skipped += 1
                resets.append(self.clock() + BUILD_PAUSE_RETRY)  # paused: queue, not fail
                continue
            attempt_s = timeout_s
            if deadline is not None:
                attempt_s = min(timeout_s, deadline - time.monotonic())
                if attempt_s <= 0:
                    raise Halted(sent=maybe_sent)
            outcome = self._attempt(
                prov,
                provider,
                model,
                role,
                purpose,
                ref,
                prompt,
                schema,
                max_output_tokens,
                attempt_s,
                cancelled,
                workspace,
                prompt_versions,
                sizes,
                prefix_len,
            )
            if isinstance(outcome, Result):
                return outcome
            kind, reset, sent = outcome
            maybe_sent = maybe_sent or sent
            if kind == "halted":
                raise Halted(sent=maybe_sent)
            if kind == "malformed":
                malformed = True
            if kind != "blocked":
                failures.append(kind == "retryable")
            else:
                sub_quota, sub_other = sub_quota + sub, sub_other - sub
                skipped += 1
                if reset:
                    resets.append(reset)
        # only when no route was tried: a refusal must never hide an attempt that may have been sent
        if refused and not skipped and not resets and not failures:
            raise DataClassRefused(f"no route for role {role!r} may receive {effective} data")
        if resets:
            raise Queued(min(resets), maybe_sent=maybe_sent)
        raise AllRoutesFailed(
            f"all routes failed for role {role!r}",
            retryable=bool(failures) and all(failures),
            maybe_sent=maybe_sent,
            malformed=malformed,
        )

    def _step_writer(
        self, role: str, provider: str, ref: TaskRef
    ) -> Callable[[list[dict[str, Any]], int], None]:
        """One `run.step` event per batch (S18). Steps hold paths and short commands of the
        founder's work, so the event is founder_private."""

        def write(steps: list[dict[str, Any]], dropped: int) -> None:
            payload: dict[str, Any] = {"role": role, "provider": provider, "steps": steps}
            if dropped:
                payload["dropped"] = dropped
            with self.sf() as db:
                tasks.emit(
                    db,
                    "run.step",
                    role,
                    task_id=ref.task_id,
                    run_id=ref.run_id,
                    payload=payload,
                    data_class="founder_private",
                )
                db.commit()

        return write

    def _attempt(
        self,
        prov: Provider,
        provider: str,
        model: str,
        role: str,
        purpose: str,
        ref: TaskRef,
        prompt: str,
        schema: dict[str, Any] | None,
        max_out: int,
        timeout_s: float,
        cancelled: Callable[[], bool],
        workspace: Workspace | None = None,
        prompt_versions: dict[str, int] | None = None,
        prompt_sizes: dict[str, int] | None = None,
        prefix_len: int = 0,
    ) -> Result | tuple[str, datetime | None, bool]:
        """A Result, or (kind, reset, maybe_sent). kind: blocked, retryable, failed, malformed,
        halted."""
        pp = self.policy.providers[provider]
        info = pp.models[model]
        with self.sf() as db:
            now = self.clock()
            got = ledger.reserve(
                db,
                self.policy,
                provider,
                model,
                role,
                purpose,
                ref.task_id,
                ref.run_id,
                now,
                prompt,
                max_out,
                prompt_versions=prompt_versions,
                prompt_parts=prompt_sizes,
                cached=provider == CACHING_PROVIDER and prefix_len > 0,
            )
            if isinstance(got, ledger.Blocked):
                return "blocked", got.resets_at, False
            usage_id = got
        started = time.monotonic()

        def done(**kw: Any) -> None:
            with self.sf() as db:
                ledger.finalize(
                    db,
                    usage_id,
                    now=self.clock(),
                    latency_ms=int((time.monotonic() - started) * 1000),
                    **kw,
                )

        if self.halted() or cancelled():  # last gate before anything leaves this machine
            done(outcome="error", error_kind=ledger.HALTED, cost_usd=Decimal(0))
            return "halted", None, False
        batcher = StepBatcher(self._step_writer(role, provider, ref))
        try:
            resp: ProviderResponse = prov.call(
                ProviderRequest(
                    model=info.id,
                    prompt=prompt,
                    schema=schema,
                    timeout_s=timeout_s,
                    max_output_tokens=max_out,
                    workspace=workspace,
                    on_step=batcher.add,
                    cache_prefix_len=prefix_len,
                )
            )
        except RateLimited as e:
            with self.sf() as db:
                until = ledger.mark_rate_limited(db, provider, e.reset_at, self.clock())
            done(outcome="rate_limited", error_kind="rate_limited")
            return "blocked", until, False
        except ProviderError as e:
            unsent = e.not_sent or e.kind == "halted"
            if unsent:  # recorded, but it never used quota
                done(
                    outcome="error",
                    error_kind=f"{ledger.NOT_SENT}{e.kind}"[:64],
                    cost_usd=Decimal(0),
                )
            else:
                done(
                    outcome="malformed" if e.kind == "malformed_output" else "error",
                    error_kind=e.kind,
                )
            # an HTTP status means the provider answered and refused or failed the request
            sent = not unsent and not e.kind.startswith("http_")
            if self.halted():  # never fall back to another provider during a stop
                return "halted", None, sent
            retry = e.not_sent or e.kind in RETRYABLE_KINDS
            if e.kind == "malformed_output":
                return "malformed", None, sent
            return ("retryable" if retry else "failed"), None, sent
        except GatewayError:
            done(outcome="error", error_kind="gateway_error")
            return "failed", None, True
        except Exception as e:  # never let a provider bug leak raw details
            log.error("provider %s crashed: %s", provider, type(e).__name__)
            done(outcome="error", error_kind="provider_crash")
            return "failed", None, True
        finally:
            batcher.close()  # sends what is still waiting; a no-op when nothing streamed
        cost: Decimal | None = None
        if pp.pricing_basis != "api":
            cost = Decimal(0)
        elif (
            resp.input_tokens is not None
            and resp.output_tokens is not None
            and info.price_in is not None
            and info.price_out is not None
        ):
            cost = ledger.actual_cost(
                info.price_in,
                info.price_out,
                resp.input_tokens,
                resp.output_tokens,
                resp.cache_read_tokens,
                resp.cache_write_tokens,
            )
        done(
            outcome="ok",
            input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens,
            cost_usd=cost,
            cache_read_tokens=resp.cache_read_tokens,
            cache_write_tokens=resp.cache_write_tokens,
        )
        text, redactions = redact(resp.text)
        return Result(
            text,
            provider,
            info.id,
            usage_id,
            resp.input_tokens,
            resp.output_tokens,
            redactions,
            tuple(resp.denials),
        )
