"""S25: one role's workspace for the org chart's role panel: its recent work and outputs, the plans
it wrote, reviewed or judged, the files it created or edited, the code changes behind its tasks,
and its latest messages. Read-only. Every text is redacted; a secret task (or a link that no longer
resolves) shows its title as SECRET_TITLE and none of its text, files or diff (fail closed)."""

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.core.tasks import SECRET_TITLE, is_secret
from app.db.models import Deliberation, Event, Message, Plan, QaReview, Role, Run, Task
from app.db.session import get_db
from app.gateway.redact import redact_text
from app.gateway.types import check_class

router = APIRouter(prefix="/api/roles", tags=["roles"], dependencies=[Depends(current_session)])

TASKS_MAX = 15
PLANS_MAX = 8
FILES_MAX = 60
STEP_SCAN = 600  # recent run.step events read for file touches
CHANGES_MAX = 8
DIFF_MAX = 20_000
TEXT_MAX = 1200
MSGS_MAX = 20
HIDDEN = "(hidden: secret task)"
# tools that write a file, and what they did to it
WRITE_TOOLS = {
    "Write": "created",
    "Edit": "edited",
    "MultiEdit": "edited",
    "NotebookEdit": "edited",
}
PLAN_ROLES = ("ceo", "chief-of-staff", "board-advisor")


class WorkItem(BaseModel):
    id: str
    title: str
    kind: str
    status: str
    from_role: str  # who created it
    updated_at: datetime
    output: str | None  # the latest run's answer or result line
    hidden: bool = False


class PlanStep(BaseModel):
    title: str
    assignee: str


class CosSummary(BaseModel):
    status: str  # reviewed|not_reviewed
    reason: str | None
    rounds: int
    points: int
    accepted: int
    rejected: int
    changed: bool
    vendor: str | None


class PlanItem(BaseModel):
    id: str
    request_task_id: str
    title: str
    status: str
    risk: str | None
    approval_mode: str | None
    summary: str
    steps: list[PlanStep]
    board_verdict: str | None
    board_rationale: str | None
    cos: CosSummary | None
    created_at: datetime
    hidden: bool = False


class FileTouch(BaseModel):
    path: str
    action: Literal["created", "edited"]
    task_id: str | None
    task_title: str | None
    at: datetime
    times: int  # write steps on this path in the window


class DiffFile(BaseModel):
    path: str
    added: int
    removed: int


class CodeChange(BaseModel):
    task_id: str
    task_title: str
    round: int
    verdict: str
    commit_sha: str | None
    branch: str
    files: list[DiffFile]
    diff: str
    truncated: bool
    created_at: datetime


class WorkspaceMessage(BaseModel):
    id: str
    sender: str
    recipient: str
    purpose: str
    body: str
    escalation: bool
    created_at: datetime
    hidden: bool = False


class RoleWorkspace(BaseModel):
    slug: str
    tasks: list[WorkItem]
    plans: list[PlanItem]
    files: list[FileTouch]
    changes: list[CodeChange]
    messages: list[WorkspaceMessage]
    hidden_items: int  # secret tasks whose files and diffs are left out


def _secret_class(value: str | None) -> bool:
    try:
        return check_class(value or "") == "secret"
    except ValueError:
        return True


def _text(value: object, cap: int = TEXT_MAX) -> str:
    return redact_text(value if isinstance(value, str) else "")[:cap]


def _output(result: dict[str, Any] | None) -> str | None:
    if not isinstance(result, dict):
        return None
    for key in ("answer", "summary", "output", "error"):
        if isinstance(result.get(key), str) and result[key].strip():
            return _text(result[key])
    if result.get("result") in ("merged", "pr") or "verdict" in result:
        bits = [
            f"QA {result['verdict']}" if result.get("verdict") else "",
            str(result.get("result") or ""),
        ]
        commit = result.get("merged_commit") or result.get("commit")
        if isinstance(commit, str):
            bits.append(commit[:8])
        return " · ".join(b for b in bits if b) or None
    return None


_DIFF_HEAD = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def diff_files(diff: str) -> list[DiffFile]:
    """Per file in a unified git diff: lines added and removed. `---`/`+++` are file headers only
    before a file's first hunk; inside a hunk they are content (a removed `-- comment`)."""
    out: list[DiffFile] = []
    cur: DiffFile | None = None
    in_hunk = False
    for line in diff.splitlines():
        m = _DIFF_HEAD.match(line)
        if m:
            cur = DiffFile(path=m.group(2), added=0, removed=0)
            out.append(cur)
            in_hunk = False
        elif cur is None:
            continue
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk:
            continue  # ---, +++, index, new file mode ...
        elif line.startswith("+"):
            cur.added += 1
        elif line.startswith("-"):
            cur.removed += 1
    return out


@router.get("/{slug}/workspace", response_model=RoleWorkspace)
def role_workspace(slug: str, db: Session = Depends(get_db)) -> RoleWorkspace:
    if db.scalar(select(Role.id).where(Role.slug == slug)) is None:
        raise HTTPException(404, "Role not found")

    # tasks this role owns, newest first, with the latest run's output
    mine = list(
        db.scalars(
            select(Task)
            .where(Task.assignee == slug)
            .order_by(Task.updated_at.desc())
            .limit(TASKS_MAX)
        )
    )
    last_run: dict[str, Run] = {}
    if mine:
        for run in db.scalars(
            select(Run).where(Run.task_id.in_([t.id for t in mine])).order_by(Run.started_at)
        ):
            last_run[run.task_id] = run
    tasks = []
    for t in mine:
        secret = is_secret(t)
        latest = last_run.get(t.id)
        tasks.append(
            WorkItem(
                id=t.id,
                title=SECRET_TITLE if secret else t.title,
                kind=t.kind,
                status=t.status,
                from_role=t.actor,
                updated_at=t.updated_at,
                output=None if secret else _output(latest.result if latest else None),
                hidden=secret,
            )
        )

    # plans: the CEO wrote them, the Chief of Staff reviewed them, the Board Advisor judged them
    plans: list[PlanItem] = []
    if slug in PLAN_ROLES:
        q = select(Plan).order_by(Plan.created_at.desc()).limit(PLANS_MAX)
        if slug == "chief-of-staff":
            q = q.where(
                Plan.id.in_(select(Deliberation.plan_id).where(Deliberation.plan_id.is_not(None)))
            )
        elif slug == "board-advisor":
            q = q.where(Plan.board_verdict.is_not(None))
        rows = list(db.scalars(q))
        req_ids = [p.request_task_id for p in rows]
        reqs = (
            {t.id: t for t in db.scalars(select(Task).where(Task.id.in_(req_ids)))} if rows else {}
        )
        dels = (
            {
                d.plan_id: d
                for d in db.scalars(
                    select(Deliberation).where(Deliberation.plan_id.in_([p.id for p in rows]))
                )
            }
            if rows
            else {}
        )
        for p in rows:
            req = reqs.get(p.request_task_id)
            secret = req is None or is_secret(req) or _secret_class(p.data_class)
            d = dels.get(p.id)
            marks = [m.get("mark") for m in (d.marks if d else []) if isinstance(m, dict)]
            body = p.body if isinstance(p.body, dict) else {}
            steps = [
                PlanStep(title=_text(s.get("title"), 200), assignee=str(s.get("assignee", "")))
                for s in body.get("tasks", [])
                if isinstance(s, dict)
            ]
            plans.append(
                PlanItem(
                    id=p.id,
                    request_task_id=p.request_task_id,
                    title=SECRET_TITLE if secret or req is None else req.title,
                    status=p.status,
                    risk=p.risk,
                    approval_mode=p.approval_mode,
                    summary=HIDDEN if secret else _text(p.summary or body.get("summary"), 2000),
                    steps=[] if secret else steps,
                    board_verdict=p.board_verdict,
                    board_rationale=None if secret else (_text(p.board_rationale) or None),
                    cos=CosSummary(
                        status=d.status,
                        reason=d.reason,
                        rounds=d.rounds,
                        points=len(d.critique or []),
                        accepted=marks.count("accepted"),
                        rejected=marks.count("rejected"),
                        changed=d.changed,
                        vendor=d.cos_vendor,
                    )
                    if d
                    else None,
                    created_at=p.created_at,
                    hidden=secret,
                )
            )

    # files the role wrote: run.step events it made (payload.role or actor), newest first
    steps_q = (
        select(Event)
        .where(
            Event.kind == "run.step",
            or_(Event.actor == slug, Event.payload["role"].as_string() == slug),
        )
        .order_by(Event.seq.desc())
        .limit(STEP_SCAN)
    )
    step_rows = list(db.scalars(steps_q))
    # code changes: QA rounds of this role's tasks, or of the tasks it dispatched (QA sees them all)
    if slug == "qa":
        qa_q = select(QaReview).order_by(QaReview.created_at.desc()).limit(CHANGES_MAX)
    else:
        owned = select(Task.id).where(
            or_(
                Task.assignee == slug,
                Task.parent_id.in_(select(Task.id).where(Task.assignee == slug)),
            )
        )
        qa_q = (
            select(QaReview)
            .where(QaReview.task_id.in_(owned))
            .order_by(QaReview.created_at.desc())
            .limit(CHANGES_MAX)
        )
    qa_rows = list(db.scalars(qa_q))
    linked = {e.task_id for e in step_rows if e.task_id} | {r.task_id for r in qa_rows}
    found = {t.id: t for t in db.scalars(select(Task).where(Task.id.in_(linked)))} if linked else {}
    # fail closed: a task that no longer exists is treated as secret
    secret_ids = {i for i in linked if i not in found or is_secret(found[i])}
    hidden_items = len(secret_ids)

    files: dict[str, FileTouch] = {}
    for e in step_rows:
        if e.task_id in secret_ids:
            continue
        payload = e.payload if isinstance(e.payload, dict) else {}
        for s in payload.get("steps") or []:
            if not isinstance(s, dict) or s.get("ok") is False:
                continue
            action = WRITE_TOOLS.get(str(s.get("tool")))
            target = s.get("target")
            if not action or not isinstance(target, str) or not target.strip():
                continue
            path = _text(target.strip(), 300)
            owner = found.get(e.task_id) if e.task_id else None
            if path in files:
                files[path].times += 1
                if action == "created":  # older events come later: an earlier Write created it
                    files[path].action = "created"
                continue
            if len(files) >= FILES_MAX:
                continue
            files[path] = FileTouch(
                path=path,
                action=action,  # type: ignore[arg-type]
                task_id=e.task_id,
                task_title=owner.title if owner else None,
                at=e.created_at,
                times=1,
            )

    changes = []
    for r in qa_rows:
        if r.task_id in secret_ids:
            continue
        diff = redact_text(r.diff or "")
        changes.append(
            CodeChange(
                task_id=r.task_id,
                task_title=found[r.task_id].title,
                round=r.round,
                verdict=r.verdict,
                commit_sha=r.commit_sha,
                branch=r.branch,
                files=diff_files(diff),
                diff=diff[:DIFF_MAX],
                truncated=len(diff) > DIFF_MAX,
                created_at=r.created_at,
            )
        )

    # messages to or from the role, newest first (same hiding rules as the chart's chat bubble)
    msgs = list(
        db.scalars(
            select(Message)
            .where(or_(Message.sender == slug, Message.recipient == slug))
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(MSGS_MAX)
        )
    )
    plan_ids = {m.plan_id for m in msgs if m.plan_id}
    mplans = list(db.scalars(select(Plan).where(Plan.id.in_(plan_ids)))) if plan_ids else []
    mtask_ids = {m.task_id for m in msgs if m.task_id} | {p.request_task_id for p in mplans}
    mtasks = list(db.scalars(select(Task).where(Task.id.in_(mtask_ids)))) if mtask_ids else []
    m_secret = {t.id for t in mtasks if is_secret(t)} | (mtask_ids - {t.id for t in mtasks})
    p_secret = {
        p.id for p in mplans if _secret_class(p.data_class) or p.request_task_id in m_secret
    } | (plan_ids - {p.id for p in mplans})
    messages = []
    for m in msgs:
        hid = (
            _secret_class(m.data_class)
            or m.task_id in m_secret
            or (m.plan_id in p_secret if m.plan_id else False)
        )
        messages.append(
            WorkspaceMessage(
                id=m.id,
                sender=m.sender,
                recipient=m.recipient,
                purpose=m.purpose,
                body=HIDDEN if hid else _text(m.body, 2000),
                escalation=m.escalation,
                created_at=m.created_at,
                hidden=hid,
            )
        )

    return RoleWorkspace(
        slug=slug,
        tasks=tasks,
        plans=plans,
        files=list(files.values()),
        changes=changes,
        messages=messages,
        hidden_items=hidden_items,
    )
