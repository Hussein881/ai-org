"""Weekly review (S10, replaces the S11 meeting, D-047).

Once a week (default Sunday 18:00 local) the Chief of Staff writes one page from the ledger and
events: QA failure rate, repairs, quota use, corrections, escalations. The numbers are computed
here, deterministically. The model only adds a short assessment and up to three proposed
improvements; each proposal goes to the approvals queue and nothing changes until the founder
approves it. A proposal may carry a policy change (validated like any policy) that is applied as
a new version, approved by that click. A failing model still gives a review with the numbers.
"""

import json
import logging
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import (
    Approval,
    AuditLog,
    Correction,
    Event,
    Message,
    ModelUsage,
    PolicyVersion,
    QaReview,
    Task,
    WeeklyReview,
)
from app.gateway.redact import redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, Halted, PromptPart, utcnow
from app.org import alerts, briefing, constitution, notify, policies
from app.policy import chain

log = logging.getLogger("aiorg.weekly")
ROLE = "chief-of-staff"
WINDOW = timedelta(days=7)
MAX_PROPOSALS = 3


class NotPending(Exception):
    pass


# ---- the numbers ---------------------------------------------------------------------------
def metrics(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    def in_win(col: Any) -> Any:
        return (col >= start) & (col < end)

    rounds = list(db.scalars(select(QaReview).where(in_win(QaReview.created_at))))
    failed = sum(1 for r in rounds if r.verdict == "fail")
    qa = {
        "rounds": len(rounds),
        "failed_rounds": failed,
        "failure_rate_pct": round(100 * failed / len(rounds)) if rounds else 0,
        "repairs": sum(1 for r in rounds if r.round >= 2),
        "tasks_failed_qa": db.scalar(
            select(func.count(func.distinct(Event.task_id))).where(
                in_win(Event.created_at),
                Event.kind == "task.status",
                Event.payload["to"].as_string() == "failed_qa",
            )
        )
        or 0,
    }
    quota: dict[str, Any] = {}
    for provider, calls, cost in db.execute(
        select(ModelUsage.provider, func.count(), func.coalesce(func.sum(ModelUsage.cost_usd), 0))
        .where(in_win(ModelUsage.created_at))
        .group_by(ModelUsage.provider)
        .order_by(ModelUsage.provider)
    ):
        quota[provider] = {
            "calls": calls,
            "usd": round(float(cost or 0), 2),
            "fullest_limit_pct": round(briefing._provider_pct(db, provider, end)),
        }
    by_status = dict(
        db.execute(
            select(Correction.status, func.count())
            .where(in_win(Correction.created_at))
            .group_by(Correction.status)
        ).all()
    )
    escalations = dict(
        db.execute(
            select(Message.sender, func.count())
            .where(in_win(Message.created_at), Message.escalation.is_(True))
            .group_by(Message.sender)
        ).all()
    )
    created = (
        db.scalar(
            select(func.count())
            .select_from(Event)
            .where(in_win(Event.created_at), Event.kind == "task.created")
        )
        or 0
    )
    completed = (
        db.scalar(
            select(func.count())
            .select_from(Event)
            .where(
                in_win(Event.created_at),
                Event.kind == "task.status",
                Event.payload["to"].as_string() == "completed",
            )
        )
        or 0
    )
    from app.org import deliberation  # deferred: keeps the import graph acyclic

    return {
        "qa": qa,
        "cos": deliberation.effectiveness(db, start, end),  # S19
        "quota": quota,
        "corrections": {"total": sum(by_status.values()), "by_status": by_status},
        "escalations": {"total": sum(escalations.values()), "by_role": escalations},
        "work": {"created": created, "completed": completed},
        "policy_versions": db.scalar(
            select(func.count()).select_from(PolicyVersion).where(in_win(PolicyVersion.created_at))
        )
        or 0,
        "open_tasks": db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.status.notin_(("completed", "cancelled")))
        )
        or 0,
    }


def _cos_line(c: dict[str, Any]) -> str:
    """S19: the Chief of Staff's effect on this week's plans, plus the all-time advice."""
    if not c["plans"]:
        line = "Chief of Staff: no plans deliberated this week."
    else:
        acc = "n/a" if c["acceptance_pct"] is None else f"{c['acceptance_pct']:g}%"
        chg = "n/a" if c["changed_pct"] is None else f"{c['changed_pct']:g}%"
        p50 = "n/a" if c["added_ms_p50"] is None else f"{c['added_ms_p50'] / 1000:.1f} s"
        p95 = "n/a" if c["added_ms_p95"] is None else f"{c['added_ms_p95'] / 1000:.1f} s"
        line = (
            f"Chief of Staff: {c['reviewed']} of {c['plans']} plan(s) reviewed, {c['accepted']} "
            f"of {c['points']} point(s) accepted ({acc}), {chg} of plans changed, added "
            f"{p50} p50 / {p95} p95, {c['codex_calls']} Codex call(s)."
        )
    if c.get("recommendation"):
        line += " " + c["recommendation"]
    return line


def _lines(m: dict[str, Any]) -> list[str]:
    qa, work = m["qa"], m["work"]
    out = [
        f"QA: {qa['rounds']} review round(s), {qa['failed_rounds']} failed "
        f"({qa['failure_rate_pct']}%), {qa['repairs']} repair round(s), "
        f"{qa['tasks_failed_qa']} task(s) ended failed_qa.",
        f"Work: {work['created']} task(s) created, {work['completed']} completed, "
        f"{m['open_tasks']} still open.",
    ]
    if (cos := m.get("cos")) is not None:
        out.append(_cos_line(cos))
    if m["quota"]:
        out.append(
            "Quota: "
            + "; ".join(
                f"{p} {q['calls']} call(s), ${q['usd']:.2f}, "
                f"fullest limit {q['fullest_limit_pct']}%"
                for p, q in m["quota"].items()
            )
            + "."
        )
    else:
        out.append("Quota: no model calls this week.")
    c = m["corrections"]
    out.append(
        f"Corrections: {c['total']}"
        + (
            " (" + ", ".join(f"{n} {s}" for s, n in sorted(c["by_status"].items())) + ")"
            if c["total"]
            else ""
        )
        + f"; {m['policy_versions']} policy version(s) written."
    )
    e = m["escalations"]
    out.append(
        f"Escalations to you: {e['total']}"
        + (
            " (" + ", ".join(f"{r} {n}" for r, n in sorted(e["by_role"].items())) + ")"
            if e["total"]
            else ""
        )
        + "."
    )
    return out


# ---- the model's part ----------------------------------------------------------------------
def _ask(
    gateway: Gateway | None, db: Session, m: dict[str, Any]
) -> tuple[dict[str, Any], str | None]:
    """(assessment + proposals, note when skipped). Never raises for a model problem."""
    if gateway is None:
        return {}, "no gateway in this process"
    from app.org import corrections  # deferred: keeps the import graph acyclic

    parts = [
        PromptPart(
            "role_card",
            "You are the Chief of Staff of an AI organization. You write the founder's weekly "
            "review: plain, specific, no filler.",
        ),
        PromptPart(
            "policy",
            "Reply with ONE JSON object and nothing else: "
            '{"assessment": "2-3 sentences", "proposals": [{"title": str, "rationale": str, '
            '"policy": null | "general"|"briefing"|"classification", "body": null | "<COMPLETE '
            f'new YAML for that policy>"}}]}}. At most {MAX_PROPOSALS} proposals, only for things '
            "the numbers support; none is fine. A proposal with a policy body changes how the "
            "organization behaves once the founder approves it. Policy fields (YAML, ONLY "
            "these exist):\n" + corrections.FIELDS,
            "founder_private",
        ),
        PromptPart(
            "task",
            "This week's numbers (JSON):\n" + json.dumps(m, sort_keys=True),
            "founder_private",
            untrusted=True,
        ),
    ]
    try:
        res = gateway.complete(
            ROLE,
            TaskRef(),
            parts,
            None,
            "founder_private",
            purpose="weekly_review",
            max_output_tokens=1500,
        )
        lo, hi = res.text.find("{"), res.text.rfind("}")
        out = json.loads(res.text[lo : hi + 1])
        if not isinstance(out, dict):
            raise ValueError("not an object")
        return out, None
    except Halted:
        raise  # an emergency stop: write nothing, the review is retried after it is lifted
    except GatewayError as e:
        return {}, f"model skipped: {type(e).__name__}"
    except ValueError:
        return {}, "the model reply was not valid JSON"


def _proposal(db: Session, raw: Any) -> dict[str, Any] | None:
    """One validated proposal, or None. A bad policy body only drops the policy part."""
    if not isinstance(raw, dict) or not str(raw.get("title") or "").strip():
        return None
    out: dict[str, Any] = {
        "title": redact_text(str(raw["title"]).strip())[:200],
        "rationale": redact_text(str(raw.get("rationale") or "").strip())[:1500],
        "policy": None,
        "body": None,
    }
    key = raw.get("policy")
    if key in policies.KEYS and isinstance(raw.get("body"), str):
        try:
            body = policies.canonical(str(key), raw["body"])
        except policies.PolicyError:
            return out
        cur = policies.current(db, str(key))
        if body != (cur.body if cur else policies.default_body(str(key))):
            out["policy"], out["body"] = key, body
    return out


# ---- building ------------------------------------------------------------------------------
def build(
    db: Session, now: datetime, trigger: str, gateway: Gateway | None = None
) -> WeeklyReview | None:
    """Writes one review and its proposals. None if a scheduled review for the day exists."""
    local = notify.get(db).local(now)
    start = now - WINDOW
    m = metrics(db, start, now)
    db.commit()  # end the read transaction: the model call can take minutes
    try:
        drafted, note = _ask(gateway, db, m)
    except Halted:
        return None
    review = WeeklyReview(
        week_start=local.date(),
        trigger=trigger,
        window_start=start,
        window_end=now,
        status="written",
        metrics=m,
        note=note,
        data_class="founder_private",
    )
    try:
        with db.begin_nested():
            db.add(review)
            db.flush()
    except IntegrityError:
        return None
    props = [
        p for p in (_proposal(db, r) for r in (drafted.get("proposals") or [])[:MAX_PROPOSALS]) if p
    ]
    for p in props:
        db.add(
            Approval(
                kind="proposal",
                plan_id=None,
                review_id=review.id,
                proposal=p,
                title=p["title"],
                summary=p["rationale"],
                risk="medium" if p["policy"] else "low",
                requested_by=ROLE,
                data_class="founder_private",
            )
        )
    lines = _lines(m)
    assessment = redact_text(str(drafted.get("assessment") or "").strip())[:800]
    page = [f"# Weekly review {start:%d %b} to {now:%d %b %Y}", ""]
    if assessment:
        page += [assessment, ""]
    page += ["## Numbers", *[f"- {ln}" for ln in lines], "", "## Proposed improvements"]
    page += (
        [f"{i}. **{p['title']}**: {p['rationale']}" for i, p in enumerate(props, 1)]
        if props
        else ["None this week."]
    )
    if props:
        page += ["", "Each proposal waits for your decision on the Approvals page."]
    review.summary = "\n".join(page)
    alerts.raise_alert(
        db,
        kind="weekly_review",
        severity="info",
        title=f"Weekly review ready: {len(props)} proposal(s)" if props else "Weekly review ready",
        body=assessment or lines[0],
        link=f"/reviews/{review.id}",
        evidence_kind="weekly_review",
        evidence_id=review.id,
        action_needed=bool(props),
    )
    tasks.emit(
        db, "weekly_review.written", ROLE, payload={"id": review.id, "proposals": len(props)}
    )
    chain.authorize(db, ROLE, "founder", "briefing")
    db.commit()
    return review


def due(db: Session, now: datetime) -> bool:
    s = notify.get(db)
    local = s.local(now)
    if local.weekday() != s.weekly_review_day or local.time() < time.fromisoformat(
        s.weekly_review_time
    ):
        return False
    taken = db.scalar(
        select(WeeklyReview.id).where(
            WeeklyReview.trigger == "scheduler", WeeklyReview.week_start == local.date()
        )
    )
    return taken is None


def tick(db: Session, now: datetime, gateway: Gateway | None) -> WeeklyReview | None:
    """Called every minute. Catches up within the scheduled day if the worker was down."""
    if not due(db, now):
        return None
    return build(db, now, "scheduler", gateway)


# ---- the founder decides a proposal --------------------------------------------------------
def decide_proposal(
    db: Session, approval_id: str, decision: str, reason: str, actor: str
) -> Approval:
    """Approve (applies the proposal's policy change, if any) or reject. Commits. Raises
    LookupError, NotPending, ValueError (rejection without a reason)."""
    reason = redact_text(reason.strip())[:1000]
    if decision == "reject" and not reason:
        raise ValueError("a rejection needs a reason")
    db.rollback()
    a = db.get(Approval, approval_id, with_for_update=True, populate_existing=True)
    if a is None or a.kind != "proposal":
        raise LookupError(approval_id)
    if a.status != "pending":
        db.rollback()
        raise NotPending(approval_id)
    p = a.proposal or {}
    applied: int | None = None
    if p.get("constitution_line"):  # a drafted Constitution line from a correction
        corr = db.get(Correction, str(p.get("correction_id")), with_for_update=True)
        if decision == "approve":
            try:
                constitution.append_line(db, str(p["constitution_line"]), actor)
            except constitution.ConstitutionError as e:
                db.rollback()
                raise ValueError(f"the line can't be added: {e}") from None
            except IntegrityError:  # a Settings save wrote the next version at the same moment
                db.rollback()
                raise ValueError("the Constitution changed at the same time; try again") from None
        if corr is not None:
            corr.status = "applied" if decision == "approve" else "no_change"
            corr.note = (
                "You approved the Constitution line."
                if decision == "approve"
                else f"You rejected the Constitution line: {reason}"
            )
    if decision == "approve" and p.get("policy"):
        try:
            row = policies.add_version(
                db,
                str(p["policy"]),
                str(p["body"]),
                reason=f"Weekly review: {a.title}. {a.summary}",
                author=ROLE,
                approved_by=actor,
                proposal_id=a.id,
            )
            applied = row.version
        except policies.Unchanged:
            pass  # someone already made this change
        except policies.PolicyError as e:
            db.rollback()
            raise ValueError(f"the proposed policy is no longer valid: {e}") from None
    a.status = "approved" if decision == "approve" else "rejected"
    a.reason, a.decided_by, a.decided_at = reason or None, actor, utcnow()
    db.add(
        AuditLog(
            actor=actor,
            action="proposal.decided",
            detail={"approval": a.id, "decision": a.status, "policy_version": applied},
        )
    )
    tasks.emit(
        db, "approval.decided", "founder", payload={"approval_id": a.id, "decision": a.status}
    )
    db.commit()
    return a
