"""CEO + Chief of Staff deliberation (S19, D-054).

The Claude CEO drafts a plan, the Chief of Staff (Codex; a Claude fallback is labelled
"same-vendor") critiques it in at most 5 points, and the CEO writes the final plan, answering
every point (accepted or rejected, one line why). The final reply is the stamp. Bounded: one round
by default, a second only if a `blocker` was rejected and Settings > Budgets allows it.

It never blocks a plan: a CoS that is out of quota, too slow (120 s), unavailable or unreadable
leaves the CEO's draft stamped alone, marked "not reviewed by CoS". A failing finalise call keeps
the last valid plan with the open points marked "unanswered".

Everything runs inside the plan_request's one MODEL_ACK effect: a crash midway is "outcome
unknown" like any planning call, so nothing is ever sent twice. The record of the exchange is
built only from validated replies (redacted), travels in the effect result, and `store` writes it
next to the plan in the same transaction."""

import json
import logging
import math
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, Correction, Deliberation, ModelUsage, Plan, QaReview, Task
from app.gateway.redact import redact_json, redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, Halted, PromptPart, Queued, Result
from app.org import org_settings, prompts
from app.org.planning import (
    MalformedPlan,
    PlanOut,
    RouteNotPinned,
    WrongProvider,
    _card_text,
    _plan_parts,
    _Strict,
    assignees,
    check_plan,
    check_route,
    complete,
    output_of,
    parse_plan,
    parse_reply,
    reply_text,
    task_class,
)
from app.policy import governance

log = logging.getLogger("aiorg.deliberation")

COS_ROLE, COS_PURPOSE = "chief-of-staff", "review"
COS_TIMEOUT_S = 120.0
MAX_POINTS = 5
CODEX = "codex_cli"
Severity = Literal["blocker", "major", "minor"]
Reason = Literal["quota", "timeout", "unavailable", "unreadable", "cancelled"]


class Point(_Strict):
    severity: Severity
    step: str = Field(min_length=1, max_length=64)
    issue: str = Field(min_length=1, max_length=500)
    suggestion: str = Field(default="", max_length=500)


class CritiqueOut(_Strict):
    points: list[Point] = Field(max_length=MAX_POINTS)


class Mark(_Strict):
    point: int = Field(ge=1, le=MAX_POINTS)
    mark: Literal["accepted", "rejected"]
    reason: str = Field(min_length=1, max_length=300)


class FinalOut(PlanOut):
    marks: list[Mark] = Field(default_factory=list, max_length=MAX_POINTS)


class _NotReviewed(Exception):
    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


def plan_dict(plan: PlanOut) -> dict[str, Any]:
    return plan.model_dump(mode="json", include=set(PlanOut.model_fields))


def _shape(plan: PlanOut) -> Any:
    """What counts as a change: the steps, the risk, the change class and the hard floor (a
    reworded summary alone is not a change)."""
    d = plan_dict(plan)
    return [d["tasks"], d["risk"], d["change"], d["hard_floor"]]


class _Run:
    def __init__(
        self,
        db: Session,
        task: Task,
        run_id: str,
        gateway: Gateway,
        cancelled: Callable[[], bool],
    ) -> None:
        self.db, self.task, self.gateway, self.cancelled = db, task, gateway, cancelled
        self.ref = TaskRef(task.id, run_id)
        self.calls: list[dict[str, Any]] = []
        self.cls = task_class(task)
        # every prompt version is resolved up front (pinned per task, S17)
        self.cos_prompt = prompts.resolve(db, "cos_review", task.id)
        self.fin_prompt = prompts.resolve(db, "ceo_finalise", task.id)
        self.ceo_card = _card_text(db, "ceo")
        self.request = {"title": task.title, "details": task.description}

    def _call(
        self,
        step: str,
        rnd: int,
        role: str,
        purpose: str,
        parts: list[PromptPart],
        versions: dict[str, int],
        timeout_s: float = 300.0,
        cancelled: Callable[[], bool] | None = None,
        deadline: float | None = None,
    ) -> Result:
        entry: dict[str, Any] = {"step": step, "round": rnd, "ok": False, "ms": 0}
        self.calls.append(entry)
        started = time.monotonic()
        try:
            res = complete(
                self.gateway,
                self.db,
                role,
                purpose,
                self.ref,
                parts,
                versions,
                cancelled or self.cancelled,
                timeout_s,
                deadline,
            )
        finally:
            entry["ms"] = int((time.monotonic() - started) * 1000)
        entry.update(
            provider=res.provider,
            model=res.model,
            tokens_in=res.input_tokens,
            tokens_out=res.output_tokens,
            ok=True,
        )
        return res

    def _data(self, **extra: Any) -> PromptPart:
        # redacted value by value BEFORE encoding: JSON escapes would hide a secret from the
        # gateway's text-level redaction of the prompt
        body = json.dumps(redact_json({"request": self.request, **extra}))
        return PromptPart("task", body, self.cls, untrusted=True)

    # ---- the three steps ---------------------------------------------------------------------
    def draft(self) -> tuple[dict[str, str], PlanOut | None]:
        parts, base = _plan_parts(self.db, self.task)
        res = self._call("draft", 0, "ceo", "plan", parts, {base.key: base.version})
        out = output_of(res)
        try:
            return out, parse_plan(reply_text(out))
        except MalformedPlan:
            return out, None  # refused by the usual path; no CoS call is spent on it

    def critique(self, rnd: int, plan: PlanOut) -> tuple[list[Point], str]:
        """The CoS points and its vendor label. Raises _NotReviewed."""
        if self.cancelled():
            raise _NotReviewed("cancelled")
        try:
            check_route(self.gateway, COS_ROLE, COS_PURPOSE)
        except RouteNotPinned:
            raise _NotReviewed("unavailable") from None
        deadline = time.monotonic() + COS_TIMEOUT_S
        timed_out = [False]

        def stop() -> bool:  # the 120 s budget covers a fallback attempt too (see `deadline`)
            if time.monotonic() >= deadline:
                timed_out[0] = True
                return True
            return self.cancelled()

        parts = [
            PromptPart("policy", self.cos_prompt.text, "public"),
            self._data(draft=plan_dict(plan)),  # the request and the draft only: small and fast
        ]
        versions = {self.cos_prompt.key: self.cos_prompt.version}
        try:
            res = self._call(
                "critique",
                rnd,
                COS_ROLE,
                COS_PURPOSE,
                parts,
                versions,
                COS_TIMEOUT_S,
                stop,
                deadline,
            )
        except Queued:
            raise _NotReviewed("quota") from None
        except Halted:
            late = timed_out[0] or time.monotonic() >= deadline
            raise _NotReviewed("timeout" if late else "cancelled") from None
        except WrongProvider:
            raise _NotReviewed("unreadable") from None
        except GatewayError:
            raise _NotReviewed("timeout" if self._cos_timed_out() else "unavailable") from None
        try:
            got = parse_reply(CritiqueOut, reply_text(output_of(res)))
        except MalformedPlan:
            self.calls[-1]["readable"] = False
            raise _NotReviewed("unreadable") from None
        return got.points, ("codex" if res.provider == CODEX else "same-vendor")

    def _cos_timed_out(self) -> bool:
        kinds = self.db.scalars(
            select(ModelUsage.error_kind).where(
                ModelUsage.task_id == self.ref.task_id,
                ModelUsage.run_id == self.ref.run_id,
                ModelUsage.role == COS_ROLE,
                ModelUsage.purpose == COS_PURPOSE,
            )
        ).all()
        self.db.rollback()
        return "timeout" in kinds

    def finalise(
        self, rnd: int, plan: PlanOut, points: list[Point]
    ) -> tuple[PlanOut, str, list[dict[str, Any]]]:
        """(final plan, CEO model, marks). Never raises for a model problem: the last valid plan
        stands and any point without a mark is "unanswered"."""
        base = (
            f"{self.fin_prompt.text} Allowed assignees: {', '.join(sorted(assignees()))}. "
            f"At most {governance.get().planning.max_tasks} tasks; dependencies must not form a "
            "cycle."
        )
        numbered = [{"point": i, **p.model_dump(mode="json")} for i, p in enumerate(points, 1)]
        versions = {self.fin_prompt.key: self.fin_prompt.version}
        best: tuple[FinalOut, str, list[int]] | None = None
        problem = ""
        for attempt in ("final", "final_retry"):
            if self.cancelled():
                break
            note = f" Your previous reply was refused: {problem}." if problem else ""
            parts = [
                PromptPart("role_card", self.ceo_card, "public"),
                PromptPart("policy", base + note, "public"),
                self._data(draft=plan_dict(plan), points=numbered),
            ]
            try:
                res = self._call(attempt, rnd, "ceo", "plan", parts, versions)
            except WrongProvider:
                raise  # an untrusted reply fails the whole plan, as for the draft
            except GatewayError:
                break  # quota, unavailable, stopped: the last valid plan stands
            try:
                final = check_plan(parse_reply(FinalOut, reply_text(output_of(res))))
                missing = _missing(final, len(points))
            except MalformedPlan as e:
                self.calls[-1]["readable"] = False
                problem = str(e)
                continue
            best = (final, f"{res.provider}:{res.model}", missing)
            if not missing:
                break
            problem = "no mark for point(s) " + ", ".join(map(str, missing))
        if best is None:
            return plan, "", [_mark(rnd, i, "unanswered", "") for i in range(1, len(points) + 1)]
        final, model, missing = best
        marks = {m.point: _mark(rnd, m.point, m.mark, m.reason) for m in final.marks}
        for i in missing:
            marks[i] = _mark(rnd, i, "unanswered", "")
        return final, model, [marks[i] for i in sorted(marks)]


RISK_ORDER = ("low", "medium", "high")


def stricter(draft: PlanOut, final: PlanOut) -> PlanOut:
    """The final plan, never looser than the draft on what gates it: the higher risk, `major`
    if either says so, and every hard-floor item declared in either (not declared in either
    stays not declared, which waits for the founder). Deliberation may add care, never remove
    it."""
    floor: list[str] | None = None
    if draft.hard_floor is not None and final.hard_floor is not None:
        floor = list(dict.fromkeys([*draft.hard_floor, *final.hard_floor]))
    body = final.model_dump(mode="json", include=set(PlanOut.model_fields))
    body["risk"] = max(draft.risk, final.risk, key=RISK_ORDER.index)
    body["change"] = "major" if "major" in (draft.change, final.change) else "minor"
    body["hard_floor"] = floor
    return PlanOut.model_validate_json(json.dumps(body))


def _missing(final: FinalOut, n: int) -> list[int]:
    nums = [m.point for m in final.marks]
    if len(set(nums)) != len(nums) or any(x > n for x in nums):
        raise MalformedPlan("marks name a point twice or a point that does not exist")
    return [i for i in range(1, n + 1) if i not in nums]


def _mark(rnd: int, point: int, mark: str, reason: str) -> dict[str, Any]:
    return {"round": rnd, "point": point, "mark": mark, "reason": redact_text(reason)}


def run(
    db: Session, task: Task, run_id: str, gateway: Gateway, cancelled: Callable[[], bool]
) -> dict[str, str]:
    """The plan_request's output dict (as `planning.output_of`), with the exchange under
    "deliberation" (JSON). Gateway errors of the draft call propagate as before."""
    r = _Run(db, task, run_id, gateway, cancelled)
    max_rounds = org_settings.budgets(db).cos_rounds
    out, draft = r.draft()
    if draft is None:
        return out
    current, ceo_model = draft, f"{out['provider']}:{out['model']}"
    critique: list[dict[str, Any]] = []
    marks: list[dict[str, Any]] = []
    status, reason, vendor, rounds = "reviewed", None, None, 0
    for rnd in range(1, max_rounds + 1):
        try:
            points, vendor = r.critique(rnd, current)
        except _NotReviewed as e:
            if rnd == 1:
                status, reason = "not_reviewed", e.reason
            break
        rounds = rnd
        critique += [
            {"round": rnd, "point": i, **p.model_dump(mode="json")} for i, p in enumerate(points, 1)
        ]
        if not points:
            break  # nothing to answer: the draft is stamped as it is
        final, model, got = r.finalise(rnd, current, points)
        marks += got
        current, ceo_model = final, model or ceo_model
        rejected = {m["point"] for m in got if m["mark"] == "rejected"}
        if not any(p.severity == "blocker" and i in rejected for i, p in enumerate(points, 1)):
            break  # a second round only for a rejected blocker
    final_plan = stricter(draft, current)
    record = {
        "status": status,
        "reason": reason,
        "rounds": rounds,
        "changed": _shape(draft) != _shape(final_plan),
        "cos_vendor": vendor if status == "reviewed" else None,
        "draft": redact_json(plan_dict(draft)),
        "critique": redact_json(critique),
        "final": redact_json(plan_dict(final_plan)),
        "marks": redact_json(marks),
        "calls": r.calls,
        "added_ms": sum(c["ms"] for c in r.calls if c["step"] != "draft"),
    }
    provider, _, model = ceo_model.partition(":")
    return {
        "text": final_plan.model_dump_json(),
        "provider": provider,
        "model": model,
        "storable": "yes",  # rebuilt from validated replies that passed both screens
        "screen_hit": "no",
        "deliberation": json.dumps(record),
    }


def store(db: Session, task: Task, plan: Plan, raw: str | None) -> Deliberation | None:
    """Writes the exchange next to its plan (caller's transaction). Idempotent."""
    if not raw:
        return None
    existing = db.scalar(select(Deliberation).where(Deliberation.request_task_id == task.id))
    if existing is not None:
        return existing
    try:
        rec = json.loads(raw)
        row = Deliberation(
            request_task_id=task.id,
            plan_id=plan.id,
            status=str(rec["status"]),
            reason=rec.get("reason"),
            rounds=int(rec["rounds"]),
            changed=bool(rec["changed"]),
            cos_vendor=rec.get("cos_vendor"),
            draft=redact_json(rec["draft"]),
            critique=redact_json(rec["critique"]),
            final=redact_json(rec["final"]),
            marks=redact_json(rec["marks"]),
            calls=rec["calls"],
            added_ms=int(rec["added_ms"]),
            ratings={},
            data_class=task_class(task),
        )
    except (ValueError, KeyError, TypeError):
        log.warning("deliberation record for %s could not be read", task.id)
        return None
    db.add(row)
    db.flush()
    return row


def rate(
    db: Session,
    deliberation_id: str,
    rnd: int,
    point: int,
    rating: Literal["up", "down"] | None,
    actor: str,
) -> Deliberation:
    """The founder's 👍/👎 on one CoS point (None clears it). Audited; commits. Raises
    LookupError for an unknown deliberation or point."""
    row = db.get(Deliberation, deliberation_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise LookupError(deliberation_id)
    if not any(p.get("round") == rnd and p.get("point") == point for p in row.critique):
        db.rollback()
        raise LookupError(f"{rnd}.{point}")
    key = f"{rnd}.{point}"
    ratings = dict(row.ratings or {})
    if rating is None:
        ratings.pop(key, None)
    else:
        ratings[key] = rating
    row.ratings = ratings  # a new dict: JSON columns do not track in-place changes
    db.add(
        AuditLog(
            actor=actor,
            action="deliberation.rated",
            task_id=row.request_task_id,
            detail={"deliberation": row.id, "point": key, "rating": rating},
            data_class="founder_private",
        )
    )
    db.commit()
    return row


# ---- is the Chief of Staff worth it? -------------------------------------------------------
MIN_PLANS = 30  # the recommendation rule needs this many reviewed plans
LOW_ACCEPTANCE_PCT = 15
SAME_OUTCOME_PTS = 10  # outcome gaps below this many points count as "no difference"
FAILED = ("failed_execution", "failed_qa")


def _pct(n: int, d: int) -> float | None:
    return round(100 * n / d, 1) if d else None


def _rank(values: list[int], q: float) -> int | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, min(len(s) - 1, math.ceil(q * len(s)) - 1))]


def _outcomes(db: Session, rows: list[Deliberation]) -> dict[str, Any]:
    """Downstream results of these plans' steps: QA first-pass rate, failed steps, corrections."""
    plan_ids = [r.plan_id for r in rows if r.plan_id]
    steps = (
        list(db.execute(select(Task.id, Task.status).where(Task.plan_id.in_(plan_ids))))
        if plan_ids
        else []
    )
    ids = [s[0] for s in steps]
    first: dict[str, str] = {}
    if ids:
        for tid, verdict in db.execute(
            select(QaReview.task_id, QaReview.verdict)
            .where(QaReview.task_id.in_(ids), QaReview.round == 1)
            .order_by(QaReview.created_at)
        ):
            first.setdefault(tid, verdict)
    targets = ids + [r.request_task_id for r in rows]
    corrections = (
        db.scalar(
            select(func.count()).select_from(Correction).where(Correction.target_id.in_(targets))
        )
        if targets
        else 0
    ) or 0
    return {
        "plans": len(rows),
        "steps": len(steps),
        "qa_first_pass_pct": _pct(sum(v == "pass" for v in first.values()), len(first)),
        "failed_steps_pct": _pct(sum(st in FAILED for _, st in steps), len(steps)),
        "corrections": corrections,
    }


def _gap(a: float | None, b: float | None) -> float:
    return abs(a - b) if a is not None and b is not None else 0.0


def effectiveness(
    db: Session, start: datetime | None = None, end: datetime | None = None
) -> dict[str, Any]:
    """The numbers on the Usage card and in the weekly review, over [start, end) (all time when
    not given). The recommendation always reads all plans: the rule needs 30 of them."""
    q = select(Deliberation)
    usage = select(func.count()).select_from(ModelUsage)
    usage = usage.where(
        ModelUsage.provider == CODEX,
        ModelUsage.role == COS_ROLE,
        ModelUsage.purpose == COS_PURPOSE,
        # calls Codex answered (readable or not); rate-limited, halted and failed rows don't count
        ModelUsage.outcome.in_(("ok", "malformed")),
    )
    if start is not None:
        q, usage = (
            q.where(Deliberation.created_at >= start),
            usage.where(ModelUsage.created_at >= start),
        )
    if end is not None:
        q, usage = q.where(Deliberation.created_at < end), usage.where(ModelUsage.created_at < end)
    rows = list(db.scalars(q))
    reviewed = [r for r in rows if r.status == "reviewed"]
    points = sum(len(r.critique) for r in reviewed)
    accepted = sum(m.get("mark") == "accepted" for r in reviewed for m in r.marks)
    ratings = [v for r in rows for v in (r.ratings or {}).values()]
    added = [r.added_ms for r in rows]
    changed = _outcomes(db, [r for r in reviewed if r.changed])
    unchanged = _outcomes(db, [r for r in reviewed if not r.changed])
    out: dict[str, Any] = {
        "plans": len(rows),
        "reviewed": len(reviewed),
        "not_reviewed": len(rows) - len(reviewed),
        "same_vendor": sum(r.cos_vendor == "same-vendor" for r in reviewed),
        "points": points,
        "accepted": accepted,
        "acceptance_pct": _pct(accepted, points),
        "changed_pct": _pct(sum(r.changed for r in reviewed), len(reviewed)),
        "added_ms_p50": _rank(added, 0.5),
        "added_ms_p95": _rank(added, 0.95),
        "codex_calls": db.scalar(usage) or 0,
        "changed_outcomes": changed,
        "unchanged_outcomes": unchanged,
        "thumbs_up": ratings.count("up"),
        "thumbs_down": ratings.count("down"),
        "thumbs_up_pct": _pct(ratings.count("up"), len(ratings)),
    }
    out["recommendation"] = (
        recommendation(out) if start is None and end is None else recommendation(effectiveness(db))
    )
    return out


def recommendation(m: dict[str, Any]) -> str | None:
    """After 30+ reviewed plans with acceptance under 15% and no outcome difference between
    plans the CoS changed and those it did not: suggest narrowing or turning off the CoS."""
    acc = m["acceptance_pct"]
    if m["reviewed"] < MIN_PLANS or acc is None or acc >= LOW_ACCEPTANCE_PCT:
        return None
    a, b = m["changed_outcomes"], m["unchanged_outcomes"]
    gap = max(
        _gap(a["qa_first_pass_pct"], b["qa_first_pass_pct"]),
        _gap(a["failed_steps_pct"], b["failed_steps_pct"]),
    )
    if gap >= SAME_OUTCOME_PTS:
        return None
    return (
        f"The Chief of Staff's points were accepted {acc:g}% of the time over "
        f"{m['reviewed']} plans, with no difference in outcomes: consider narrowing it to "
        "high-risk plans or turning it off."
    )
