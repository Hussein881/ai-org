"""Engineering pipeline (S09): Engineering Director -> coding worker -> QA, with repair rounds.

Task kinds: `engineering` (founder -> Director: dispatches one task card), `code` (the coding
worker in its sandboxed clone, then QA), `answer` (the Director answers a worker's question).
Every function here is called by `echo.finish` with the ownership lock held and the task running.
Model calls go through the gateway with no row locks held; every outcome is written in one
transaction under the ownership lock again, the way echo does it.
"""

import hashlib
import json
import os
import re
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core import control, effects, tasks
from app.db.models import AuditLog, Message, QaReview, Run, Task, TaskDependency
from app.engineering import context_pack, lessons, repos, results, sandbox, workspace
from app.engineering.repos import RepoError, RepoSpec
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import (
    CODER_ROLE,
    QA_ROLE,
    AllRoutesFailed,
    GatewayError,
    Halted,
    PromptPart,
    Queued,
    Result,
    Workspace,
    utcnow,
)
from app.ops import deploy
from app.org import org_settings, prompts
from app.org.alerts import raise_alert
from app.policy import chain
from app.policy.chain import ChainOfCommandError
from app.workers import echo

DIRECTOR, CODER, QA = "engineering-director", CODER_ROLE, QA_ROLE
KINDS = frozenset({"engineering", "code", "answer"})
# review rounds (the first review + repair rounds; then failed_qa), coder turns and timeout come
# from Settings > Budgets at call time (app/org/org_settings.py, S17)
MAX_QUESTIONS = 2
ALLOWED_TOOLS = (
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Bash(git status:*)",
    "Bash(git diff:*)",
    "Bash(git add:*)",
    "Bash(git commit:*)",
    "Bash(git log:*)",
    "Bash(python3 -m unittest:*)",
)
# S20: QA reads a trusted checkout of the branch (read-only mount). It does NOT run the branch's
# code: a test run inside QA's own sandbox could write a forged final answer to the CLI's stdout
# (same user, same PID namespace) and fake a pass. It gets the deterministic sandboxed test
# output instead.
QA_TOOLS = ("Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)")
QA_MAX_TURNS = 30
QA_TIMEOUT_S = 600.0
MAX_BACKLOG = 5  # out-of-scope defects filed per code task
SCOPE_SLACK = 3  # lines around a changed hunk that still count as the change
MAX_TEST_DEFECTS = 10  # failing tests listed (and fingerprinted) one by one per round
# the coder's CLI session id is derived from the task id (one session per task, S20)
_SESSION_NS = uuid.UUID("5d0f3e1a-7c2b-4e8f-9a61-2b3c4d5e6f70")
UNREADABLE = "the independent review reply was unreadable"
UNAVAILABLE = "the independent review was unavailable"
NO_PROGRESS = "nothing changed since the last reviewed round"
_INFRA = frozenset({UNREADABLE, UNAVAILABLE})  # not the coder's defects: never fingerprinted
_STOPS = {"repeat": "the same defect failed twice", "no_progress": "no progress between rounds"}
_JSON_OBJ = re.compile(r"\{.*\}", re.S)
_TEST_NAME = re.compile(r"^(?:FAIL|ERROR): (\S+ \([^)]*\))", re.M)
_TRACE_FILE = re.compile(r'File "\./([^"]+)"')


class _Fail(Exception):
    """Dead-letter this task (failed_execution) with a short reason."""


# ---- shared ---------------------------------------------------------------------
def _canceller(db: Session, run: Run) -> Callable[[], bool]:
    bind, run_id = db.get_bind(), run.id

    def run_cancelled() -> bool:
        with Session(bind) as check:
            return check.scalar(select(Run.status).where(Run.id == run_id)) != "running"

    return run_cancelled


def _gateway_outcome(
    db: Session, task: Task, run: Run, exc: GatewayError, retry_reason: str = "retry_transient"
) -> None:
    """A model call did not answer. Local work only (a clone, a reply): a rerun repeats no
    external effect, so a halt or a pause always requeues. Caller does NOT hold the lock."""
    if not echo._lock_owned(db, task, run):
        return
    stop = control.stop_reason(db)
    if stop is not None:
        echo._cancel_for_stop(db, task, run, stop)
    elif isinstance(exc, Halted):
        echo._requeue(db, task, run, utcnow())
    elif isinstance(exc, Queued):
        echo._requeue(db, task, run, exc.resets_at, reason="waiting_quota")
    elif isinstance(exc, AllRoutesFailed) and exc.retryable:
        delay = echo._retry_delay(db, task)
        if delay is None:
            echo._fail(db, task, run, "model unavailable")
        else:
            echo._requeue(
                db, task, run, utcnow() + delay, run_status="transient", reason=retry_reason
            )
    else:
        echo._fail(db, task, run, f"model call failed: {type(exc).__name__}")


def _complete(db: Session, task: Task, run: Run, result: dict[str, Any], check: str) -> None:
    """Deterministic completion for the Director's own tasks. Caller holds the lock."""
    echo._emit(db, "run.output", task, run, dict(result))
    tasks.transition(db, task, "verifying", actor=DIRECTOR, commit=False)
    run.status, run.result, run.finished_at = "succeeded", dict(result), utcnow()
    record = {"kind": "deterministic", "check": check, "passed": True}
    tasks.transition(db, task, "completed", actor=DIRECTOR, check_record=record, commit=False)
    echo._emit(db, "run.finished", task, run)
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def _card(db: Session, task: Task) -> str:
    """The Director's card for a code task (the hand-off message), or its own title/description."""
    body = db.scalar(
        select(Message.body)
        .where(Message.task_id == task.id, Message.sender == DIRECTOR, Message.purpose == "work")
        .order_by(Message.created_at)
        .limit(1)
    )
    return body or f"Task: {task.title}\n{task.description}"


def card_text(task: Task, repo: RepoSpec = repos.TOY) -> str:
    where = "toy (Python, standard library)" if repo.is_toy else repo.name
    return (
        f"Task card from the Engineering Director\nRepository: {where}\n"
        f"Branch: {workspace.branch_for(task.id)}\nTitle: {task.title}\n"
        f"Details: {task.description or '(none)'}\n"
        "Done when: the change is committed on the branch, it has tests, and "
        f"`{repo.test_cmd or 'the tests'}` passes."
    )


_TOOL_CMD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/=-]{0,199}$")


def coder_tools(repo: RepoSpec) -> tuple[str, ...]:
    """The coder's allowlist. A registered repository adds `Bash(<its test command>:*)` when the
    command is plain text (nothing that could widen the rule: no `*`, `(`, `)`, `;`, newline)."""
    rule = f"Bash({repo.test_cmd.strip()}:*)"
    if repo.is_toy or not _TOOL_CMD.match(repo.test_cmd.strip()) or rule in ALLOWED_TOOLS:
        return ALLOWED_TOOLS
    return (*ALLOWED_TOOLS, rule)


def _last_json(text: str) -> dict[str, Any] | None:
    """The last JSON object in a reply (models sometimes talk first)."""
    for line in reversed(text.strip().splitlines()):
        line = line.strip().strip("`")
        if line.startswith("{"):
            try:
                v = json.loads(line)
            except json.JSONDecodeError:
                continue
            return v if isinstance(v, dict) else None
    m = _JSON_OBJ.search(text)
    if m:
        try:
            v = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
        return v if isinstance(v, dict) else None
    return None


# ---- entry ----------------------------------------------------------------------
def finish(db: Session, task: Task, run: Run, gateway: Gateway | None) -> None:
    """Caller (echo.finish) holds the ownership lock; the task is running and no stop is active."""
    if tasks.is_secret(task):
        echo._fail(db, task, run, "a secret task is never given to a model or a coding worker")
        return
    if task.kind == "engineering":
        _dispatch(db, task, run)
        return
    if gateway is None:
        echo._fail(db, task, run, "the model gateway is off")
        return
    try:
        if task.kind == "code":
            _code(db, task, run, gateway, get_settings())
        else:
            _answer(db, task, run, gateway)
    except _Fail as e:
        if echo._lock_owned(db, task, run):
            echo._fail(db, task, run, str(e))


# ---- Director: dispatch -----------------------------------------------------------
def _dispatch(db: Session, task: Task, run: Run) -> None:
    """One task card to one coding worker (scope D-047). The card is the hand-off message. The
    code task runs against the request's repository (S21; none = the toy fixture)."""
    try:
        repo = repos.for_task(db, task.repo_id)
    except RepoError as e:
        echo._fail(db, task, run, str(e))
        return
    try:
        child = tasks.create_task(
            db,
            title=task.title,
            description=task.description,
            assignee=CODER,
            actor=DIRECTOR,
            sender=DIRECTOR,
            purpose="work",
            kind="code",
            commit=False,
            message_body=card_text(task, repo),
            data_class=task.data_class,
        )
    except ChainOfCommandError as e:
        db.rollback()
        if echo._lock_owned(db, task, run):
            echo._fail(db, task, run, f"refused by policy: {e.detail}")
        return
    child.parent_id = task.id
    child.repo_id = task.repo_id
    # F1 (S20): a plan step's dependents wait for the code task (its QA), not just the hand-off
    for (dependent,) in db.execute(
        select(TaskDependency.task_id).where(TaskDependency.depends_on_id == task.id)
    ).all():
        db.add(TaskDependency(task_id=dependent, depends_on_id=child.id))
    # the card names the child's branch: rewrite it now that the child has an id
    msg = db.scalar(select(Message).where(Message.task_id == child.id))
    if msg is not None:
        msg.body = card_text(child, repo)
    _complete(
        db,
        task,
        run,
        {"dispatched": child.id, "branch": workspace.branch_for(child.id)},
        "task card dispatched to a coding worker",
    )


# ---- coding worker + QA ---------------------------------------------------------------
def _reviews(db: Session, task: Task) -> list[QaReview]:
    return list(db.scalars(select(QaReview).where(QaReview.task_id == task.id).order_by("round")))


def _failed_since_retry(db: Session, task: Task) -> int:
    """Failed rounds since the founder's last Retry (a Retry grants a fresh repair budget)."""
    q = [QaReview.task_id == task.id, QaReview.verdict == "fail"]
    since = effects.last_retry_at(db, task.id)
    if since is not None:
        q.append(QaReview.created_at > since)
    return db.scalar(select(func.count()).select_from(QaReview).where(*q)) or 0


def answers(db: Session, task: Task) -> list[tuple[str, str | None]]:
    """(question, answer or None) for each question this code task asked, oldest first."""
    out: list[tuple[str, str | None]] = []
    for q in db.scalars(
        select(Task).where(Task.parent_id == task.id, Task.kind == "answer").order_by("created_at")
    ):
        result = db.scalar(
            select(Run.result)
            .where(Run.task_id == q.id, Run.status == "succeeded")
            .order_by(Run.started_at.desc())
            .limit(1)
        )
        answer = result.get("answer") if isinstance(result, dict) else None
        out.append((q.description, answer if isinstance(answer, str) else None))
    return out


def _resume_at_qa(db: Session, task: Task, run: Run) -> bool:
    """The previous run committed work and was parked before its review: review it, not redo it."""
    prev = db.scalar(
        select(Run)
        .where(Run.task_id == task.id, Run.id != run.id)
        .order_by(Run.attempt.desc())
        .limit(1)
    )
    if prev is None or not isinstance(prev.result, dict) or not prev.result.get("coded"):
        return False
    return db.scalar(select(QaReview.id).where(QaReview.run_id == prev.id)) is None


def _session_since_retry(db: Session, task: Task) -> bool:
    """Whether the coder's session belongs to the current attempt: no founder Retry yet, or a
    round since it ended with a QA review or a question (the two ways a session is kept)."""
    since = effects.last_retry_at(db, task.id)
    if since is None:
        return True
    review = select(QaReview.id).where(QaReview.task_id == task.id, QaReview.created_at > since)
    asked = select(Task.id).where(
        Task.parent_id == task.id, Task.kind == "answer", Task.created_at > since
    )
    return db.scalar(review.limit(1)) is not None or db.scalar(asked.limit(1)) is not None


def session_id(task_id: str) -> str:
    """The coder's CLI session for this task (the same id every round)."""
    return str(uuid.uuid5(_SESSION_NS, str(uuid.UUID(task_id))))


def _coder_parts(
    db: Session, task: Task, warm: bool = False
) -> tuple[list[PromptPart], dict[str, int]]:
    """The coder's prompt and the prompt versions it uses (pinned per task, S17). `warm` (S20):
    the CLI resumes the task's session, which already holds the protocol and the card, so a
    repair round sends only what is new (the failure, the answers)."""
    protocol = prompts.resolve(db, "coder", task.id)
    head = [PromptPart("role_card", echo._card_text(db, CODER), "public")]
    full = [
        PromptPart("policy", protocol.text, "public"),
        PromptPart("task", _card(db, task), "founder_private", untrusted=True),
        *context_pack.lessons_parts(lessons.active(db, task.repo_id)),
    ]
    extra: list[PromptPart] = []
    qa = answers(db, task)
    if qa:
        lines = [f"Q: {q}\nA: {a or '(no answer)'}" for q, a in qa]
        if len(qa) >= MAX_QUESTIONS:
            lines.append("You may not ask more questions: use your best judgment.")
        extra.append(
            PromptPart(
                "memory",
                "Questions you asked and the Director's answers:\n" + "\n".join(lines),
                "founder_private",
                untrusted=True,
            )
        )
    last = _last_review(db, task)
    if last is not None and last.verdict == "fail":
        failing = [d for d in last.defects if not _is_backlog(d)]
        defects = "\n".join(f"- {_defect_line(d)}" for d in failing) or "- (none listed)"
        # S22: the output of a green run tells a repair nothing, so it is only sent when red
        output = "" if last.tests_passed else f"\nTest output:\n{last.tests_output[-1500:]}"
        extra.append(
            PromptPart(
                "failure",
                f"QA rejected your previous attempt (round {last.round}). Fix these defects on "
                f"the same branch and commit again:\n{defects}{output}",
                "founder_private",
                untrusted=True,
            )
        )
    parts = head + extra if warm and extra else head + full + extra
    return parts, {protocol.key: protocol.version}


def _last_review(db: Session, task: Task) -> QaReview | None:
    return db.scalar(
        select(QaReview).where(QaReview.task_id == task.id).order_by(QaReview.round.desc()).limit(1)
    )


def _is_backlog(d: Any) -> bool:
    return isinstance(d, dict) and d.get("backlog") is True


def _defect_line(d: Any) -> str:
    if not isinstance(d, dict):
        return str(d)[:300]
    where = d.get("file") or ""
    if d.get("line"):
        where += f":{d['line']}"
    return (f"{where} " if where else "") + str(d.get("issue", ""))[:300]


def _code(db: Session, task: Task, run: Run, gateway: Gateway, s: Settings) -> None:
    if not sandbox.available():
        raise _Fail("the coding sandbox (bubblewrap) is unavailable")
    resume = _resume_at_qa(db, task, run)
    sid = session_id(task.id)
    # warm repair (S20): resume the session a previous round left; a first round (or a lost
    # session) starts it under the same id. A founder Retry starts fresh: a session no round
    # ended since the Retry (a crash, a cancel) is dropped
    if not _session_since_retry(db, task):
        workspace.drop_session(s, task.id)
    warm = workspace.has_session(s, task.id, sid)
    parts, versions = _coder_parts(db, task, warm)
    asked = len(answers(db, task))
    budget = org_settings.budgets(db)  # Settings > Budgets, read at call time (S17)
    try:
        repo = repos.for_task(db, task.repo_id)
    except RepoError as e:
        raise _Fail(str(e)) from None
    db.rollback()  # never hold row locks across a model call or a test run
    try:
        wd = workspace.ensure_clone(s, task.id, repo)
        sessions = workspace.session_dir(s, task.id)
        guide = context_pack.build(s, repo)  # S22: CLAUDE.md and the repository map
    except (workspace.WorkspaceError, OSError, ValueError):
        raise _Fail("the task workspace could not be created") from None
    if not resume and not warm and repo.install_cmd:
        # S21: dependencies first (package indexes only), so the coder works offline with them.
        # Red: a deterministic failed round, no model call (a repeat stops the loop)
        try:
            installed, out = workspace.install(s, task.id, repo)
        except workspace.WorkspaceError as e:
            installed, out = False, str(e)
        except GatewayError as e:  # killed by a stop or cancel, or no sandbox
            _gateway_outcome(db, task, run, Halted() if e.args[:1] == ("killed",) else e)
            return
        if not installed:
            failed = {"issue": "the install step failed", "file": None}
            failed["fp"] = fingerprint(failed)
            review = _Review("deterministic", "full")
            _record(db, task, run, None, review, [failed], False, out, "", None, {}, repo)
            return
    reply: Result | None = None
    stopped_early = ""
    if not resume:
        try:
            reply = gateway.complete(
                CODER,
                TaskRef(task.id, run.id),
                parts,
                None,
                "founder_private",
                purpose="code",
                max_output_tokens=4096,
                timeout_s=float(budget.coder_timeout_s),
                cancelled=_canceller(db, run),
                workspace=Workspace(
                    str(wd),
                    coder_tools(repo),
                    budget.coder_max_turns,
                    session_id=sid,
                    resume=warm,
                    session_dir=str(sessions),
                    append_system_prompt=guide,
                ),
                prompt_versions=versions,
            )
        except AllRoutesFailed as e:
            if e.retryable:
                _gateway_outcome(db, task, run, e)
                return
            stopped_early = "the coding worker stopped before finishing"  # review what it left
        except GatewayError as e:
            _gateway_outcome(db, task, run, e)
            return
    denied = reply.denials if reply is not None else ()
    if reply is not None and reply.redactions == 0:
        said = _last_json(reply.text) or {}
        question = said.get("question")
        if said.get("status") == "question" and isinstance(question, str) and question.strip():
            if asked < MAX_QUESTIONS:
                _ask(db, task, run, question.strip(), denied)
                return
            stopped_early = "the coding worker asked again after its question budget"
    _qa(db, task, run, gateway, s, stopped_early, denied, repo)


def _audit_denials(db: Session, actor: str, task: Task, names: Sequence[str]) -> None:
    """A tool the allowlist refused (S20): audited by name, never with its input."""
    if names:
        detail = {"tools": sorted(set(names))[:20], "count": len(names)}
        action = "qa.tool_denied" if actor == QA else "coder.tool_denied"
        db.add(AuditLog(actor=actor, action=action, task_id=task.id, detail=detail))


def _ask(db: Session, task: Task, run: Run, question: str, denied: Sequence[str] = ()) -> None:
    """awaiting_info: the question goes to the Director as an `answer` task this one waits on."""
    if not echo._lock_owned(db, task, run):
        return
    stop = control.stop_reason(db)
    if stop is not None:
        echo._cancel_for_stop(db, task, run, stop)
        return
    _audit_denials(db, CODER, task, denied)
    try:
        answer = tasks.create_task(
            db,
            title=f"Question about: {task.title}"[:200],
            description=question[:2000],
            assignee=DIRECTOR,
            actor=CODER,
            sender=CODER,
            purpose="question",
            kind="answer",
            commit=False,
            message_body=question[:2000],
            data_class=task.data_class,
        )
    except ChainOfCommandError as e:
        db.rollback()
        if echo._lock_owned(db, task, run):
            echo._fail(db, task, run, f"refused by policy: {e.detail}")
        return
    answer.parent_id = task.id
    db.add(TaskDependency(task_id=task.id, depends_on_id=answer.id))
    run.status, run.finished_at = "succeeded", utcnow()
    run.result = {"question": answer.id}
    echo._emit(db, "run.finished", task, run, {"question": answer.id})
    tasks.transition(
        db, task, "awaiting_info", actor=CODER, commit=False, reason="asked the Director"
    )
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


# ---- loop guards (S20): fingerprints, scope, verify rounds -------------------------------------
def _norm_file(path: Any) -> str:
    """A repository path as QA wrote it, minus a leading `./` (nothing else is guessed: `a/x`
    may be a real directory, and a mismatch would move a defect to the backlog)."""
    p = str(path or "").strip()
    while p.startswith("./"):
        p = p[2:]
    return p[:200]


def fingerprint(d: dict[str, Any]) -> str | None:
    """file + normalised issue (case, punctuation and numbers ignored, so a reworded line number
    is the same defect). A test failure is fingerprinted on the failing tests' names."""
    issue = str(d.get("issue") or "")
    if issue in _INFRA:
        return None
    names = d.get("tests")
    if isinstance(names, list) and names:
        key = "tests|" + ",".join(sorted(str(n) for n in names))
    else:
        norm = " ".join(re.sub(r"[^a-z]+", " ", issue.lower()).split())
        key = f"{_norm_file(d.get('file'))}|{norm}"
    return hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:12]


def _failing_tests(output: str) -> list[str]:
    """`FAIL:`/`ERROR:` test names from unittest output, or the files a syntax check named."""
    names = sorted(set(_TEST_NAME.findall(output)))
    return names or sorted(set(_TRACE_FILE.findall(output)))


def _place(path: Any, files: frozenset[str] | None, roots: Sequence[str] = ()) -> tuple[str, ...]:
    """Every file of the reviewed commit QA's path can mean (none: it names no file). Only forms
    QA's tools show are mapped: the checkout's absolute path (`roots`) and git's `a/` `b/`
    prefixes. Both readings are kept when both exist (a real `b/` directory): the caller counts
    the defect as in scope if either lands on the change. Never a guess by file name."""
    p = str(path or "").strip()[:1000]
    if files is None or not p:
        return ()
    for root in roots:
        if root and p.startswith(root.rstrip("/") + "/"):
            p = p[len(root.rstrip("/")) + 1 :]
            break
    while p.startswith("./"):
        p = p[2:]
    readings = [p] if p in files else []
    if p[:2] in ("a/", "b/") and p[2:] in files:
        readings.append(p[2:])
    return tuple(readings)


def _in_scope(
    d: dict[str, Any], ranges: workspace.Ranges | None, files: frozenset[str] | None
) -> bool:
    """Fail closed: a defect counts as the change's own unless it is placed on a file of the
    reviewed commit (`files`) and a line outside the changed ranges. So a defect without a file
    or line, a path that names no file (another spelling, cut off), or unknown changed lines or
    files are all in scope."""
    file, line = d.get("file"), d.get("line")
    if ranges is None or files is None or not isinstance(line, int):
        return True
    if not isinstance(file, str) or file not in files:
        return True
    return any(lo - SCOPE_SLACK <= line <= hi + SCOPE_SLACK for lo, hi in ranges.get(file, []))


def _outside_change(
    d: dict[str, Any],
    readings: Sequence[str],
    ranges: workspace.Ranges | None,
    files: frozenset[str] | None,
) -> bool:
    """A backlog defect: its path names a file of the commit, and every reading of it is placed
    away from the change."""
    return bool(readings) and not any(_in_scope({**d, "file": r}, ranges, files) for r in readings)


def _listed(prior: QaReview | None) -> list[dict[str, Any]]:
    """The defects a verify round checks: the previous model review's failing defects."""
    if prior is None or prior.verdict != "fail" or prior.reviewer == "deterministic":
        return []
    return [
        d
        for d in prior.defects
        if isinstance(d, dict) and not _is_backlog(d) and str(d.get("issue")) not in _INFRA
    ]


def _review_parts(
    db: Session,
    task: Task,
    protocol: prompts.Resolved,
    mode: str,
    diff: str,
    tests_out: str,
    listed: list[dict[str, Any]],
) -> list[PromptPart]:
    where = (
        "You have read-only tools over a fresh checkout of the branch in your working directory "
        "(Read, Grep, Glob, `git diff`, `git log`): check claims there instead of guessing from "
        "the diff. `git diff main...HEAD` shows the whole change. The test output below comes "
        "from a sandboxed run of this commit. If the change breaks code it did not touch, report "
        "the defect at the changed line that causes it."
    )
    if mode == "verify":
        how = (
            "This is a VERIFY round. An earlier round listed the defects below (ids D1..Dn). For "
            "each, decide from the repair diff and the checkout whether it is fixed. Raise a new "
            "defect only for code the repair diff changed. Reply with only a JSON object: "
            '{"verdict": "pass" | "fail", "checked": [{"id": "D1", "fixed": true | false, '
            '"note": "<short>"}], "defects": [{"file": "<path>", "line": <number or null>, '
            '"issue": "<what is wrong>"}]}.'
        )
        lines = "\n".join(f"D{i}: {_defect_line(d)}" for i, d in enumerate(listed, 1))
        data = f"Defects to verify:\n{lines}\n\nRepair diff:\n{diff}\n\nTest output:\n{tests_out}"
    else:
        how = "This is a FULL review of the whole change."
        data = f"Diff:\n{diff}\n\nTest output:\n{tests_out}"
    return [
        PromptPart("role_card", echo._card_text(db, QA), "public"),
        PromptPart("policy", protocol.text, "public"),
        PromptPart("policy", f"{where}\n{how}", "public"),
        PromptPart("task", _card(db, task), "founder_private", untrusted=True),
        PromptPart("memory", data, "founder_private", untrusted=True),
    ]


class _Review:
    """One model review's outcome."""

    def __init__(self, reviewer: str, mode: str) -> None:
        self.reviewer, self.mode = reviewer, mode
        self.verdict = "fail"
        self.defects: list[dict[str, Any]] = []
        self.checked: list[dict[str, Any]] = []
        self.denials: tuple[str, ...] = ()


def _review_call(
    db: Session,
    task: Task,
    run: Run,
    gateway: Gateway,
    s: Settings,
    sha: str,
    diff: str,
    tests_out: str,
    prior: QaReview | None,
    repo: RepoSpec = repos.TOY,
) -> _Review:
    """QA in a fresh context over a trusted read-only checkout. Round 1 (or after a
    deterministic fail) reviews the whole diff; after a model fail it verifies the listed defects
    against the repair diff. Anything but a clean, parsed pass is a fail; defects outside the
    changed lines are marked `backlog` and never fail the round."""
    listed, mode, scope_diff = _listed(prior), "full", diff
    if listed and prior is not None and prior.commit_sha:
        try:
            scope_diff, mode = workspace.repair_diff(s, prior.commit_sha, sha, repo), "verify"
        except workspace.WorkspaceError:  # the old commit is gone: review the whole change
            listed = []
    if mode == "verify" and prior is not None and prior.commit_sha:
        ranges = workspace.changed_ranges(s, prior.commit_sha, sha, merge_base=False, repo=repo)
    else:
        ranges = workspace.changed_ranges(s, repo.default_branch, sha, repo=repo)
    files = workspace.files_at(s, sha, repo)
    protocol = prompts.resolve(db, "qa", task.id)
    parts = _review_parts(db, task, protocol, mode, scope_diff, tests_out, listed)
    parts += context_pack.lessons_parts(lessons.active(db, task.repo_id))
    db.rollback()
    guide = context_pack.build(s, repo)  # S22: the same pack the coder got
    with workspace.review_checkout(s, task.id, sha, repo) as checkout:
        roots = (str(checkout), os.path.realpath(checkout))  # QA's tools show absolute paths
        res = gateway.complete(
            QA,
            TaskRef(task.id, run.id),
            parts,
            None,
            "founder_private",
            purpose="review",
            max_output_tokens=2000,
            timeout_s=QA_TIMEOUT_S,
            cancelled=_canceller(db, run),
            workspace=Workspace(
                str(checkout),
                QA_TOOLS,
                QA_MAX_TURNS,
                writable=False,
                append_system_prompt=guide,
            ),
            prompt_versions={protocol.key: protocol.version},
        )
    out = _Review(f"{res.provider}:{res.model}"[:80], mode)
    out.denials = res.denials
    said = _last_json(res.text) if res.redactions == 0 else None
    if said is None:
        out.defects = [{"issue": UNREADABLE}]
        return out
    raw = said.get("defects")
    found: list[dict[str, Any]] = []
    for d in (raw if isinstance(raw, list) else [])[:20]:
        if not isinstance(d, dict):
            continue
        readings = _place(d.get("file"), files, roots)
        item = {
            "file": readings[0] if readings else _norm_file(d.get("file")),
            "line": d["line"] if isinstance(d.get("line"), int) else None,
            "issue": str(d.get("issue") or "")[:500],
        }
        item["fp"] = fingerprint(item)
        if _outside_change(item, readings, ranges, files):
            item["backlog"] = True
        found.append(item)
    not_fixed: list[dict[str, Any]] = []
    if mode == "verify":
        raw_checked = said.get("checked")
        by_id = {
            str(c.get("id")): c
            for c in (raw_checked if isinstance(raw_checked, list) else [])
            if isinstance(c, dict)
        }
        for i, d in enumerate(listed, 1):
            c = by_id.get(f"D{i}", {})
            fixed = c.get("fixed") if isinstance(c.get("fixed"), bool) else None
            out.checked.append(
                {
                    "id": f"D{i}",
                    "issue": _defect_line(d),
                    "fixed": fixed,
                    "note": str(c.get("note") or "")[:300],
                }
            )
            base = {k: d.get(k) for k in ("file", "line", "issue")}
            if fixed is False:  # still there: the same defect, so the same fingerprint
                not_fixed.append({**base, "fp": d.get("fp") or fingerprint(d)})
            elif fixed is None:
                # a pass needs every listed defect confirmed fixed. Unconfirmed, it stays listed
                # for the next verify round, without a fingerprint: QA's omission is not a repeat
                not_fixed.append({**base, "fp": None, "unconfirmed": True})
    failing = not_fixed + [d for d in found if not d.get("backlog")]
    backlog = [d for d in found if d.get("backlog")]
    if said.get("verdict") == "pass" and not failing:
        out.verdict, out.defects = "pass", backlog
    elif failing:
        out.defects = failing + backlog
    elif backlog:  # a fail whose every defect is outside the change: filed, not failed
        out.verdict, out.defects = "pass", backlog
    else:
        rejected = {"issue": "the reviewer rejected the change"}
        out.defects = [{**rejected, "fp": fingerprint(rejected)}]
    return out


def _same_tree(s: Settings, prior: QaReview | None, sha: str, repo: RepoSpec = repos.TOY) -> bool:
    """The new commit's files equal the last failed round's, after a coder-caused failure: the
    repair changed nothing, so another round would repeat the last one."""
    if prior is None or prior.verdict != "fail" or not prior.commit_sha:
        return False
    if not any(isinstance(d, dict) and d.get("fp") for d in prior.defects):
        return False  # the last round failed for reasons the coder can't fix (infra)
    try:
        return workspace.tree_of(s, sha, repo) == workspace.tree_of(s, prior.commit_sha, repo)
    except workspace.WorkspaceError:
        return False


def _qa(
    db: Session,
    task: Task,
    run: Run,
    gateway: Gateway,
    s: Settings,
    stopped_early: str,
    coder_denied: Sequence[str] = (),
    repo: RepoSpec = repos.TOY,
) -> None:
    """Cheap deterministic gates first (export, branch, no-progress, syntax check, tests); the
    model review only on green (S20: a red check goes back to the coder with no QA call)."""
    defects: list[dict[str, Any]] = []
    if stopped_early:
        defects.append({"issue": stopped_early})
    sha: str | None = None
    diff, tests_ok, tests_out = "", False, ""
    review = _Review("deterministic", "full")
    stop: str | None = None
    prior = _last_review(db, task)
    try:
        sha = workspace.export_head(s, task.id, repo)
        based, ahead = workspace.ahead_of_main(s, sha, repo)
        diff = workspace.diff(s, sha, repo)
        if not based:
            defects.append({"issue": f"the branch is not based on {repo.default_branch}"})
        if ahead == 0:
            defects.append({"issue": "nothing was committed on the task branch"})
        if _same_tree(s, prior, sha, repo):
            stop = "no_progress"
            defects.append({"issue": NO_PROGRESS})
        else:
            cache = None if repo.is_toy else workspace.cache_dir(s, task.id)
            tests_ok, tests_out = workspace.run_tests(s, sha, repo, cache)
            if not tests_ok:
                # one defect per failing test, so a test that fails again is a repeat even when
                # the set of failing tests changed
                names = _failing_tests(tests_out)[:MAX_TEST_DEFECTS]
                defects.extend(
                    {"issue": f"the tests failed: {n}"[:300], "file": "tests/", "tests": [n]}
                    for n in names
                )
                if not names:
                    defects.append({"issue": "the tests failed", "file": "tests/"})
    except workspace.WorkspaceError as e:
        defects.append({"issue": str(e)})
    except GatewayError as e:  # a stop or cancel killed the export or test run
        _gateway_outcome(db, task, run, Halted() if e.args[:1] == ("killed",) else e)
        return
    for d in defects:
        d["fp"] = fingerprint(d)

    if not defects and sha is not None:
        # mark the commit as coded first: a parked review resumes here, never re-runs the coder
        if not _mark_coded(db, task, run, sha):  # also turns the QA card to Working
            return
        try:
            review = _review_call(db, task, run, gateway, s, sha, diff, tests_out, prior, repo)
            db.rollback()
        except workspace.WorkspaceError:
            db.rollback()
            review.defects = [{"issue": UNAVAILABLE}]
        except AllRoutesFailed as e:
            db.rollback()
            if e.retryable:
                _free_qa(db, task.id)
                _gateway_outcome(db, task, run, e)
                return
            review.defects = [{"issue": UNAVAILABLE}]
        except GatewayError as e:
            db.rollback()
            _free_qa(db, task.id)
            _gateway_outcome(db, task, run, e)
            return
        defects = review.defects
    _record(
        db,
        task,
        run,
        sha,
        review,
        defects,
        tests_ok,
        tests_out,
        diff,
        stop,
        {CODER: tuple(coder_denied), QA: review.denials},
        repo,
    )


def _mark_coded(db: Session, task: Task, run: Run, sha: str | None) -> bool:
    if not echo._lock_owned(db, task, run):
        return False
    run.result = {"coded": True, "commit": sha}
    # under the ownership lock (task, run, then role): a run the watchdog or a cancel has closed
    # must not turn the QA card back to Working after it was freed
    tasks.set_role_status(db, QA, "working", task.id)
    db.commit()
    return True


def _free_qa(db: Session, task_id: str) -> None:
    """Frees the QA card; Working is set by `_mark_coded`, under the ownership lock."""
    db.rollback()
    control.set_idle_if_free(db, QA, task_id)
    db.commit()


def _record(
    db: Session,
    task: Task,
    run: Run,
    sha: str | None,
    outcome: _Review,
    defects: list[dict[str, Any]],
    tests_ok: bool,
    tests_out: str,
    diff: str,
    loop_stop: str | None,
    denied: dict[str, tuple[str, ...]],
    repo: RepoSpec = repos.TOY,
) -> None:
    """One transaction: the review row, the hand-off messages, the loop guards (S20) and the
    gate decision. A pass on a registered repository then runs its result step (S21)."""
    if not echo._lock_owned(db, task, run):
        return
    stop = control.stop_reason(db)
    if stop is not None:
        echo._cancel_for_stop(db, task, run, stop)
        return
    if task.status != "running":
        echo._abandon(db, task, run, "task changed while running")
        return
    verdict, reviewer = outcome.verdict, outcome.reviewer
    if verdict == "pass" and not tests_ok:  # belt and braces (the DB refuses it too)
        verdict = "fail"
    for actor, names in denied.items():
        _audit_denials(db, actor, task, names)
    if verdict == "fail" and loop_stop is None:
        seen = _earlier_fingerprints(db, task)
        if any(d.get("fp") in seen for d in defects if d.get("fp") and not _is_backlog(d)):
            loop_stop = "repeat"
    rnd = (db.scalar(select(func.max(QaReview.round)).where(QaReview.task_id == task.id)) or 0) + 1
    review = QaReview(
        task_id=task.id,
        run_id=run.id,
        round=rnd,
        verdict=verdict,
        commit_sha=sha,
        branch=workspace.branch_for(task.id),
        tests_passed=tests_ok,
        tests_output=tests_out,
        defects=defects,
        reviewer=reviewer,
        diff=diff,
        mode=outcome.mode,
        checked=outcome.checked,
        data_class="founder_private",
    )
    db.add(review)
    db.flush()
    for d in defects:
        if _is_backlog(d):
            _file_backlog(db, task, d)
    if verdict == "fail" and reviewer != "deterministic":
        lessons.suggest(db, task, defects)  # S22: recurring defects become coder lessons
    failing = sum(1 for d in defects if not _is_backlog(d))
    short = (sha or "no commit")[:8]
    chain.send(db, CODER, DIRECTOR, "report", f"Round {rnd}: committed {short}.", task_id=task.id)
    chain.send(
        db, DIRECTOR, QA, "review", f"Please review {review.branch} at {short}.", task_id=task.id
    )
    chain.send(
        db,
        QA,
        DIRECTOR,
        "review_result",
        f"Round {rnd}: {verdict.upper()}, {failing} defect(s)"
        + (f", {len(defects) - failing} filed in the backlog." if len(defects) > failing else "."),
        task_id=task.id,
    )
    run.status, run.finished_at = "succeeded", utcnow()
    run.result = {
        "coded": sha is not None,
        "commit": sha,
        "qa_review_id": review.id,
        "verdict": verdict,
    }
    deliver = verdict == "pass" and not repo.is_toy
    if deliver:  # evidence that the result step is owed, should the worker die before it ends
        run.result["result_pending"] = repo.merge_mode
    payload = {"round": rnd, "verdict": verdict, "defects": failing, "mode": outcome.mode}
    if loop_stop:
        payload["stop"] = loop_stop
    echo._emit(db, "qa.review", task, run, payload)
    tasks.transition(db, task, "verifying", actor=QA, commit=False)
    record = {"kind": "qa", "qa_review_id": review.id, "passed": verdict == "pass"}
    max_rounds = org_settings.budgets(db).max_review_rounds  # Settings > Budgets (S17)
    ended = True
    if verdict == "pass":
        tasks.transition(db, task, "completed", actor=QA, check_record=record, commit=False)
    elif loop_stop is not None:
        why = _STOPS[loop_stop]
        tasks.transition(
            db, task, "failed_qa", actor=QA, check_record=record, commit=False, reason=why
        )
        raise_alert(
            db,
            kind="qa_escalated",
            severity="warning",
            title=f"QA stopped ({why}): {task.title}"[:200],
            body=f"Round {rnd}. " + "; ".join(_defect_line(d) for d in defects[:3]),
            role=QA,
            link=f"/tasks/{task.id}",
            evidence_kind="qa_review",
            evidence_id=review.id,
            action_needed=True,
            dedupe_key=f"qa_stop:{review.id}",
        )
    elif _failed_since_retry(db, task) >= max_rounds:
        tasks.transition(
            db,
            task,
            "failed_qa",
            actor=QA,
            check_record=record,
            commit=False,
            reason=f"QA failed {max_rounds} round(s)",
        )
    else:
        ended = False
        tasks.transition(
            db,
            task,
            "ready",
            actor=QA,
            commit=False,
            reason=f"repair round {rnd} of {max_rounds - 1}",
        )
    echo._emit(db, "run.finished", task, run)
    control.set_idle_if_free(db, task.assignee, task.id)
    control.set_idle_if_free(db, QA, task.id)
    db.commit()
    if ended:  # the warm session ends with the task (a Retry starts a fresh one)
        workspace.drop_session(get_settings(), task.id)
        workspace.drop_cache(get_settings(), task.id)
    if deliver:
        _deliver(db, task, run, repo)


def _deliver(db: Session, task: Task, run: Run, repo: RepoSpec) -> None:
    """S21 result step after a committed pass, no row lock held during git or `gh`: `pr` pushes
    the branch and opens a PR (never merged); `local-merge` merges into the default branch. A
    failure leaves the task completed, records the reason on the run and raises an alert."""
    task_id, run_id, title = task.id, run.id, task.title
    db.rollback()
    stop = control.stop_reason(db)  # pressed after the pass: nothing leaves the machine
    db.rollback()
    if stop is not None:
        out = {"result": "error", "error": f"not run: the emergency stop is on ({stop})"[:300]}
    else:
        try:
            out = results.deliver(get_settings(), task_id, title, repo)
        except (results.ResultError, RepoError) as e:
            out = {"result": "error", "error": str(e)[:300]}
    with Session(db.get_bind()) as w:
        row = w.get(Run, run_id, with_for_update=True)
        owner = w.get(Task, task_id)
        if row is None or owner is None:
            return
        result = {k: v for k, v in (row.result or {}).items() if k != "result_pending"}
        row.result = {**result, **out}
        action = {"pr": "repo.pr_opened", "merged": "repo.merged"}.get(out["result"])
        w.add(
            AuditLog(
                actor=DIRECTOR,
                action=action or "repo.result_failed",
                task_id=task_id,
                detail={"repo": repo.name, **out},
            )
        )
        echo._emit(w, "run.output", owner, row, {"repo": repo.name, **out})
        if action == "repo.merged" and repo.deploy_hook:  # D-055: the ops tick deploys it
            deploy.request(w, task_id, str(out.get("merged_commit", "")))
        if action is None:
            raise_alert(
                w,
                kind="repo_result_failed",
                severity="warning",
                title=f"QA passed but the {repo.merge_mode} step failed: {title}"[:200],
                body=str(out.get("error", ""))[:500],
                role=DIRECTOR,
                link=f"/tasks/{task_id}",
                evidence_kind="run",
                evidence_id=run_id,
                action_needed=True,
                dedupe_key=f"repo_result:{run_id}",
            )
        w.commit()


def _earlier_fingerprints(db: Session, task: Task) -> set[str]:
    """Fingerprints of the failing defects of earlier failed rounds since the last Retry."""
    q = [QaReview.task_id == task.id, QaReview.verdict == "fail"]
    since = effects.last_retry_at(db, task.id)
    if since is not None:
        q.append(QaReview.created_at > since)
    seen: set[str] = set()
    for defects in db.scalars(select(QaReview.defects).where(*q)):
        for d in defects or []:
            if isinstance(d, dict) and isinstance(d.get("fp"), str) and not _is_backlog(d):
                seen.add(d["fp"])
    return seen


def _file_backlog(db: Session, task: Task, d: dict[str, Any]) -> None:
    """A defect outside the change (S20): a draft task for the Director, never a fail. One per
    fingerprint, at most MAX_BACKLOG per code task."""
    fp = str(d.get("fp") or "")
    mine = list(
        db.scalars(
            select(Task.description).where(Task.parent_id == task.id, Task.kind == "engineering")
        )
    )
    if len(mine) >= MAX_BACKLOG or any(f"Fingerprint: {fp}" in (m or "") for m in mine):
        return
    line = _defect_line(d)
    child = tasks.create_task(
        db,
        title=f"Backlog: {line}"[:200],
        description=(
            f"QA found this outside the lines changed by '{task.title}', so it did not block "
            f"that task.\n{line}\nFingerprint: {fp}"
        ),
        assignee=DIRECTOR,
        actor=QA,
        sender=QA,
        purpose="review_result",
        status="draft",
        kind="engineering",
        commit=False,
        data_class=task.data_class,
    )
    child.parent_id = task.id


# ---- Director: answer a question --------------------------------------------------------
def _answer(db: Session, task: Task, run: Run, gateway: Gateway) -> None:
    parent = db.get(Task, task.parent_id) if task.parent_id else None
    if parent is None or parent.kind != "code":
        raise _Fail("this question has no coding task")
    protocol = prompts.resolve(db, "answer", task.id)
    parts = [
        PromptPart("role_card", echo._card_text(db, DIRECTOR), "public"),
        PromptPart("policy", protocol.text, "public"),
        PromptPart("task", _card(db, parent), "founder_private", untrusted=True),
        PromptPart("memory", f"Question:\n{task.description}", "founder_private", untrusted=True),
    ]
    db.rollback()
    try:
        res = gateway.complete(
            DIRECTOR,
            TaskRef(task.id, run.id),
            parts,
            None,
            "founder_private",
            purpose="answer",
            max_output_tokens=600,
            cancelled=_canceller(db, run),
            prompt_versions={protocol.key: protocol.version},
        )
    except GatewayError as e:
        _gateway_outcome(db, task, run, e)
        return
    text = res.text.strip()[:2000]
    if not text or res.redactions:
        raise _Fail("the Director's answer was empty or had to be redacted")
    if not echo._lock_owned(db, task, run):
        return
    stop = control.stop_reason(db)
    if stop is not None:
        echo._cancel_for_stop(db, task, run, stop)
        return
    chain.send(db, DIRECTOR, CODER, "answer", text, task_id=parent.id)
    _complete_answer(db, task, run, parent, text, f"{res.provider}:{res.model}")


def _complete_answer(
    db: Session, task: Task, run: Run, parent: Task, text: str, model: str
) -> None:
    echo._emit(db, "run.output", task, run, {"reply": text[:300], "model": model})
    tasks.transition(db, task, "verifying", actor=DIRECTOR, commit=False)
    run.status, run.finished_at = "succeeded", utcnow()
    run.result = {"answer": text, "model": model}
    record = {"kind": "deterministic", "check": "the answer is non-empty", "passed": True}
    tasks.transition(db, task, "completed", actor=DIRECTOR, check_record=record, commit=False)
    echo._emit(db, "run.finished", task, run)
    db.refresh(parent, with_for_update=True)
    if parent.status == "awaiting_info":
        tasks.transition(
            db, parent, "ready", actor=DIRECTOR, commit=False, reason="the Director answered"
        )
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()
