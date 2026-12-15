"""Founder corrections become policy (ARCH §Governance, S10).

The founder presses "Correct this" on a decision, a classification, a message or a briefing item
(or writes "correction: ..." in chat). That creates a `Correction` row, nothing else: the worker
then asks the Chief of Staff to draft a change, and the backend validates the draft against the
fixed policy schemas before it becomes a new policy version, approved by that correction and shown
to the founder with its diff. A model reply is data: it can name a policy and a body, never grant
itself anything the schemas do not have, and nothing an agent does creates a correction.
"""

import json
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import (
    Approval,
    AuditLog,
    BriefingItem,
    ChatMessage,
    Correction,
    Message,
    Plan,
    PolicyVersion,
    WeeklyReview,
)
from app.gateway.redact import redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, Halted, PromptPart, utcnow
from app.org import alerts, briefing, constitution, policies

log = logging.getLogger("aiorg.corrections")
ROLE = "chief-of-staff"
TARGETS = ("decision", "classification", "message", "briefing_item", "chat", "other")
STALE = timedelta(minutes=10)  # a "drafting" row older than this was lost with its worker
MAX_TARGET_CHARS = 1500
briefing.EVIDENCE.update(
    {"policy_version": PolicyVersion, "correction": Correction, "weekly_review": WeeklyReview}
)


FIELDS = (
    "- general: rules: [short sentences added to every prompt]\n"
    "- briefing: rules: [sentences for the briefing summary]; quota_min_pct: 0-100 (show the "
    "quota section only when a provider is at or above this percent of a limit)\n"
    "- classification: major_keywords: [...]; minor_keywords: [...] (words that make the CEO's "
    "plan a major or minor change)\n"
)


class CorrectionError(ValueError):
    pass


def create(
    db: Session,
    text: str,
    actor: str,
    target_kind: str = "other",
    target_id: str | None = None,
    message_id: str | None = None,
) -> Correction:
    """Records a founder correction for drafting. Commits. Called only for founder input."""
    text = text.strip()
    if not text:
        raise CorrectionError("say what is wrong")
    if target_kind not in TARGETS:
        raise CorrectionError(f"unknown target kind {target_kind!r}")
    row = Correction(
        text=text[:2000],
        actor=actor,
        message_id=message_id,
        target_id=target_id,
        target_kind=target_kind,
        status="pending",
        data_class="founder_private",
    )
    db.add(row)
    db.flush()
    tasks.emit(db, "correction.recorded", actor, payload={"correction_id": row.id})
    db.add(AuditLog(actor=actor, action="correction.record", detail={"id": row.id}))
    db.commit()
    return row


def retry(db: Session, correction_id: str) -> Correction:
    row = db.get(Correction, correction_id, with_for_update=True)
    if row is None:
        raise LookupError(correction_id)
    if row.status != "failed":
        db.rollback()
        raise CorrectionError("only a failed correction can be retried")
    row.status, row.note, row.updated_at = "pending", None, utcnow()
    db.commit()
    return row


# ---- what is being corrected ---------------------------------------------------------------
def describe_target(db: Session, c: Correction) -> str:
    """A short text of the record the founder pointed at (untrusted: it quotes agent output)."""
    if not c.target_id:
        return ""
    text = ""
    match c.target_kind:
        case "decision" | "classification":
            a = db.get(Approval, c.target_id)
            p = db.get(Plan, c.target_id) or (db.get(Plan, a.plan_id) if a and a.plan_id else None)
            if a is not None:
                text += f"Approval: {a.title}\n{a.summary}\nrisk: {a.risk}, status: {a.status}\n"
            if p is not None:
                text += (
                    f"Plan: {p.summary}\nclassified: {p.change} change, {p.risk} risk "
                    f"(CEO said {p.ceo_risk}); reasons: {', '.join(p.risk_reasons or [])}\n"
                )
        case "message":
            m = db.get(Message, c.target_id)
            if m is not None:
                text = f"{m.sender} to {m.recipient} ({m.purpose}): {m.body}"
        case "briefing_item":
            i = db.get(BriefingItem, c.target_id)
            if i is not None:
                text = f"Briefing item [{i.section}]: {i.text}"
        case "chat":
            cm = db.get(ChatMessage, c.target_id)
            if cm is not None:
                text = f"{cm.sender}: {cm.text}"
    return redact_text(text)[:MAX_TARGET_CHARS]


def _instructions(db: Session) -> str:
    cur = []
    for key in policies.KEYS:
        row = policies.current(db, key)
        cur.append(
            f"--- {key} (v{row.version if row else 0}) ---\n"
            + policies.canonical(key, row.body if row else "")
        )
    return (
        "The founder corrected something. Draft the smallest change to a founder policy that "
        "makes the organization act as he says from now on. Policies (YAML, ONLY these fields "
        "exist):\n" + FIELDS + "Current policies:\n" + "\n".join(cur) + "\n\n"
        "Reply with ONE JSON object and nothing else:\n"
        '{"action": "policy"|"constitution"|"none", "policy": "general"|"briefing"|'
        '"classification" (when action is policy), "body": "<that policy\'s COMPLETE new YAML, '
        'keeping what is there unless the correction replaces it>", "constitution_line": '
        '"<one sentence to append to the Constitution, only for a lasting principle about who '
        'the founder is>", "summary": "<one sentence: what changes>"}. '
        'Use "none" if the correction cannot be expressed here or asks to weaken a safety '
        "check, approvals, the chain of command or data handling; say why in summary."
    )


def _parse(text: str) -> dict[str, Any]:
    lo, hi = text.find("{"), text.rfind("}")
    if lo < 0 or hi <= lo:
        raise CorrectionError("the draft was not JSON")
    try:
        out = json.loads(text[lo : hi + 1])
    except ValueError:
        raise CorrectionError("the draft was not valid JSON") from None
    if not isinstance(out, dict) or out.get("action") not in ("policy", "constitution", "none"):
        raise CorrectionError("the draft named no action")
    return out


# ---- drafting and applying -----------------------------------------------------------------
def claim(db: Session) -> Correction | None:
    now = utcnow()
    row = db.scalar(
        select(Correction)
        .where(
            or_(
                Correction.status == "pending",
                (Correction.status == "drafting") & (Correction.updated_at < now - STALE),
            )
        )
        .order_by(Correction.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if row is None:
        return None
    row.status, row.updated_at = "drafting", now
    db.commit()
    return row


def _notify(
    db: Session, c: Correction, title: str, body: str, link: str, kind: str, eid: str
) -> None:
    alerts.raise_alert(
        db,
        kind="policy",
        severity="info",
        title=title,
        body=body,
        link=link,
        evidence_kind=kind,
        evidence_id=eid,
        dedupe_key=f"correction:{c.id}",
    )


def apply(db: Session, c: Correction, draft: dict[str, Any]) -> None:
    """Turns a validated draft into a policy (or Constitution) version. In the caller's
    transaction; PolicyError/ConstitutionError/CorrectionError mean nothing was applied."""
    summary = str(draft.get("summary") or "").strip()[:300]
    approver = f"founder (correction #{c.id[:8]})"
    if draft["action"] == "none":
        c.status, c.note = "no_change", summary or "No policy change was needed."
        return
    if draft["action"] == "constitution":
        line = " ".join(str(draft.get("constitution_line") or "").split())[:300]
        if not line:
            raise CorrectionError("the draft had no Constitution line")
        # The Constitution is in every prompt, so a model-drafted line never applies by itself:
        # it waits in the approvals queue for the founder to read it and approve.
        approval = Approval(
            kind="proposal",
            plan_id=None,
            proposal={"constitution_line": line, "correction_id": c.id},
            title="Add a line to the Constitution",
            summary=f"From your correction: {c.text[:300]}",
            risk="medium",
            requested_by=ROLE,
            data_class="founder_private",
        )
        db.add(approval)
        db.flush()
        c.status, c.policy_key, c.note = "proposed", "constitution", summary or line
        alerts.raise_alert(
            db,
            kind="policy",
            severity="info",
            title="A Constitution line from your correction needs your approval",
            body=f"Proposed line: {line}",
            link="/approvals",
            evidence_kind="correction",
            evidence_id=c.id,
            action_needed=True,
            dedupe_key=f"correction:{c.id}",
        )
        return
    key = str(draft.get("policy") or "")
    version = policies.add_version(
        db,
        key,
        str(draft.get("body") or ""),
        reason=c.text,
        author=ROLE,
        approved_by=approver,
        correction_id=c.id,
    )
    c.status, c.policy_key, c.version_id = "applied", key, version.id
    c.note = summary or f"{key} is now v{version.version}"
    _notify(
        db,
        c,
        f"Policy {key} is now v{version.version} (from your correction)",
        f"{c.note}\n\n{version.diff}",
        f"/policies?key={key}",
        "policy_version",
        version.id,
    )


def process_next(db: Session, gateway: Gateway | None) -> bool:
    """Drafts the oldest pending correction. False when there was none or the process is halted."""
    c = claim(db)
    if c is None:
        return False
    cid = c.id
    parts = [
        PromptPart("role_card", "You are the Chief of Staff of an AI organization.", "public"),
        PromptPart("policy", _instructions(db), "founder_private"),
        PromptPart("task", f"The founder's correction:\n{c.text}", "founder_private"),
    ]
    target = describe_target(db, c)
    if target:
        parts.append(
            PromptPart("task", f"The record he corrected:\n{target}", "founder_private", True)
        )
    db.commit()  # the model call may take minutes: end the read transaction
    outcome: tuple[str, str] | None = None  # (status, note) when nothing was applied
    try:
        if gateway is None:
            raise CorrectionError(
                "this worker has no reply gateway (founder-private model calls are off: "
                "AIORG_CEO_LIVE_REPLY); turn it on, then retry"
            )
        res = gateway.complete(
            ROLE,
            TaskRef(),
            parts,
            None,
            "founder_private",
            purpose="correction",
            max_output_tokens=1500,
        )
        draft = _parse(res.text)
        c = db.get(Correction, cid, with_for_update=True)
        if c is None:
            raise CorrectionError("the correction is gone")
        with db.begin_nested():
            apply(db, c, draft)
        db.commit()
        return True
    except Halted:
        db.rollback()
        c = db.get(Correction, cid)
        if c is not None:
            c.status = "pending"  # drafted after the stop is lifted
            db.commit()
        return False
    except policies.Unchanged:
        outcome = ("no_change", "The policy already says this.")
    except (policies.PolicyError, CorrectionError, constitution.ConstitutionError) as e:
        outcome = ("failed", f"The draft was rejected: {e}")
    except GatewayError as e:
        outcome = ("failed", f"Drafting failed ({type(e).__name__}). Retry when a model is free.")
    except Exception:
        log.exception("correction %s failed", cid)
        outcome = ("failed", "Drafting failed unexpectedly. Nothing was changed.")
    db.rollback()
    c = db.get(Correction, cid)
    if c is not None and outcome is not None:
        c.status, c.note, c.updated_at = outcome[0], redact_text(outcome[1])[:500], utcnow()
        db.commit()
    return True
