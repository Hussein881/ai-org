"""S22: QA defects that keep coming back become coder lessons.

A lesson is an `approvals` row of kind `lesson`: added already approved in headless mode, else it
waits in the founder's queue. Its text comes from a model's review, so it is kept to one short,
sanitized, redacted line, and it reaches a model only as untrusted prompt data, never as system
prompt (`context_pack.lessons_parts`). One row per (repository, fingerprint), whatever its status:
a rejected lesson is never suggested again.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tasks import emit
from app.db.models import Approval, AuditLog, QaReview, Task
from app.gateway.assemble import sanitize_untrusted
from app.gateway.redact import redact_text
from app.gateway.types import utcnow
from app.org import org_settings

KIND = "lesson"
THRESHOLD = 3  # reviews of one repository that carried the same fingerprint
MAX_ACTIVE = 20
MAX_LINE = 200
MAX_SCANNED = 500  # newest failed reviews looked at
AUTO = "autonomy: headless"


class NotPending(Exception):
    pass


def line_for(d: dict[str, Any]) -> str:
    where = str(d.get("file") or "")
    text = f"{where}: {d.get('issue', '')}" if where else str(d.get("issue", ""))
    return sanitize_untrusted(redact_text(" ".join(text.split())))[:MAX_LINE]


def _rows(db: Session, repo_id: str | None, *where: Any) -> list[Approval]:
    q = select(Approval).where(Approval.kind == KIND, *where).order_by(Approval.created_at.desc())
    return [a for a in db.scalars(q) if (a.proposal or {}).get("repo_id") == repo_id]


def active(db: Session, repo_id: str | None) -> list[str]:
    """The approved lesson lines of one repository, newest first, deduplicated and capped."""
    lines = (
        str((a.proposal or {}).get("lesson", ""))
        for a in _rows(db, repo_id, Approval.status == "approved")
    )
    return list(dict.fromkeys(x for x in lines if x))[:MAX_ACTIVE]


def suggest(db: Session, task: Task, defects: Sequence[dict[str, Any]]) -> None:
    """After a failed model review (its row already flushed): suggest a lesson for every defect
    of it that THRESHOLD reviews have now carried. Does not commit."""
    wanted = {str(d["fp"]): d for d in defects if d.get("fp") and not d.get("backlog")}
    if not wanted:
        return
    known = {(a.proposal or {}).get("fp") for a in _rows(db, task.repo_id)}
    wanted = {fp: d for fp, d in wanted.items() if fp not in known}
    if not wanted:
        return
    same_repo = Task.repo_id.is_(None) if task.repo_id is None else Task.repo_id == task.repo_id
    reviews = db.scalars(
        select(QaReview.defects)
        .join(Task, Task.id == QaReview.task_id)
        .where(same_repo, QaReview.verdict == "fail", QaReview.reviewer != "deterministic")
        .order_by(QaReview.created_at.desc())
        .limit(MAX_SCANNED)
    )
    seen = dict.fromkeys(wanted, 0)
    for found in reviews:
        fps = {d.get("fp") for d in found or [] if isinstance(d, dict) and not d.get("backlog")}
        for fp in seen:
            seen[fp] += fp in fps
    headless = org_settings.autonomy(db).level == "headless"
    for fp, count in seen.items():
        line = line_for(wanted[fp])
        if count < THRESHOLD or not line:
            continue
        a = Approval(
            kind=KIND,
            plan_id=None,
            proposal={"repo_id": task.repo_id, "fp": fp, "lesson": line},
            title=f"Coder lesson: {line}"[:200],
            summary=f"QA found this defect in {count} reviews:\n{line}",
            risk="low",
            requested_by="qa",
            status="approved" if headless else "pending",
            decided_by=AUTO if headless else None,
            decided_at=utcnow() if headless else None,
            data_class="founder_private",
        )
        db.add(a)
        db.flush()
        emit(db, "lesson.added" if headless else "lesson.suggested", "qa", payload={"id": a.id})


def decide(db: Session, approval_id: str, decision: str, reason: str, actor: str) -> Approval:
    """The founder approves or rejects a suggested lesson. Commits. Raises LookupError,
    NotPending, ValueError (rejection without a reason)."""
    reason = redact_text(reason.strip())[:1000]
    if decision == "reject" and not reason:
        raise ValueError("a rejection needs a reason")
    db.rollback()
    a = db.get(Approval, approval_id, with_for_update=True, populate_existing=True)
    if a is None or a.kind != KIND:
        raise LookupError(approval_id)
    if a.status != "pending":
        db.rollback()
        raise NotPending(approval_id)
    a.status = "approved" if decision == "approve" else "rejected"
    a.reason, a.decided_by, a.decided_at = reason or None, actor, utcnow()
    db.add(AuditLog(actor=actor, action=f"lesson.{a.status}", detail={"approval_id": a.id}))
    db.commit()
    return a
