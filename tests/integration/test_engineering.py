"""S09: the engineering pipeline. Engineering Director -> coding worker (sandboxed clone) -> QA
(deterministic tests, then an independent review), repair rounds, failed_qa, awaiting_info, the
completion gate and migration 0008. Providers are faked; the sandbox and git are real."""

import hashlib
import json
import subprocess

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import tasks
from app.core.state import InvalidTransitionError
from app.db.models import Message, QaReview, Run, Task, TaskDependency
from app.db.session import engine
from app.engineering import fake_coder, pipeline, sandbox, workspace
from app.gateway.router import TaskRef
from app.gateway.types import PromptPart, ProviderResponse, Workspace, WorkspaceRefused
from app.org.seed import seed_roles
from tests.integration.conftest import alembic
from tests.integration.test_api import _csrf
from tests.integration.test_echo_gateway import gw

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap sandbox unavailable")

QUESTION = "Should slugify also lower-case the text?"


@pytest.fixture
def eng(client, monkeypatch, tmp_path):
    """Seeded roles, a fresh database and a private workspaces directory."""
    monkeypatch.setenv("AIORG_WORKSPACES_DIR", str(tmp_path / "ws"))
    with Session(engine()) as db:
        seed_roles(db, "roles")
    return client


def coder(req):
    """The canned coder (defective first, repaired once QA's defects are in the prompt)."""
    return ProviderResponse(text=fake_coder._code(req))


def asks(req):
    assert req.workspace is not None
    said = json.dumps({"status": "question", "question": QUESTION})
    return ProviderResponse(text=f"Thinking.\n{said}")


def qa_reply(verdict="pass", defects=()):
    return ProviderResponse(text=json.dumps({"verdict": verdict, "defects": list(defects)}))


def is_coder(req):
    """The coder's call has a writable workspace; QA's (S20) a read-only one."""
    return req.workspace is not None and req.workspace.writable


def scripted(code=(), qa=(), other=()):
    """S20: the coder, QA and (`other`) tool-less roles all run on claude_cli; replies are
    dispatched by kind of call: writable workspace, read-only workspace, none."""
    g, provs = gw()
    fake = provs["claude_cli"]
    queues = {"code": list(code), "qa": list(qa), "other": list(other)}

    def call(req):
        fake.calls.append(req)
        kind = "other" if req.workspace is None else "code" if is_coder(req) else "qa"
        if not queues[kind]:  # unscripted: the fake's own default reply
            digest = hashlib.sha256(req.prompt.encode()).hexdigest()[:8]
            return ProviderResponse(text=f"fake:{digest}")
        item = queues[kind].pop(0)
        if isinstance(item, Exception):
            raise item
        return item(req) if callable(item) else item

    fake.call = call
    return g, provs


def coder_calls(provs):
    return [c for c in provs["claude_cli"].calls if is_coder(c)]


def qa_calls(provs):
    return [c for c in provs["claude_cli"].calls if c.workspace is not None and not is_coder(c)]


def no_fp(defects):
    """Defects as the reviewer stated them (S20 adds a fingerprint to each)."""
    return [{k: v for k, v in d.items() if k != "fp"} for d in defects]


def founder_request(
    title="Add slugify to toy", description="toy.slug.slugify(s): lower-case, dashes"
):
    with Session(engine()) as db:
        return tasks.create_task(
            db,
            title=title,
            description=description,
            assignee="engineering-director",
            actor="f@x.io",
        ).id


def run_next(g, task_id):
    from app.workers import echo

    with Session(engine()) as db:
        claimed = echo.claim_one(db, task_id=task_id)
        assert claimed is not None, f"{task_id} is not claimable"
        echo.finish(db, *claimed, None, g)


def get(model, ident):
    with Session(engine()) as db:
        return db.get(model, ident)


def rows(model, *where):
    with Session(engine()) as db:
        return list(db.scalars(select(model).where(*where)))


def dispatch(g):
    """Founder request -> Director -> one `code` task. Returns (engineering id, code id)."""
    eid = founder_request()
    assert get(Task, eid).kind == "engineering"
    run_next(g, eid)
    (code,) = rows(Task, Task.parent_id == eid)
    assert get(Task, eid).status == "completed"
    assert code.kind == "code" and code.assignee == "coding-workers" and code.status == "ready"
    return eid, code.id


def reviews(tid):
    return sorted(rows(QaReview, QaReview.task_id == tid), key=lambda r: r.round)


def git(args):
    return workspace.git(args, workspace.toy_repo(get_settings())).decode().strip()


# ---- acceptance: implemented, rejected, repaired, re-verified, committed on a branch --------
def test_defective_change_is_rejected_repaired_and_completed_on_its_branch(eng):
    g, provs = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    eid, cid = dispatch(g)
    card = rows(Message, Message.task_id == cid, Message.purpose == "work")[0].body
    assert workspace.branch_for(cid) in card  # the card names the child's own branch

    run_next(g, cid)  # round 1: the defective change; its own test fails, QA is never asked
    (r1,) = reviews(cid)
    assert (r1.verdict, r1.tests_passed, r1.round) == ("fail", False, 1)
    assert any("tests failed" in d["issue"] for d in r1.defects)
    assert get(Task, cid).status == "ready"
    assert qa_calls(provs) == []  # S20: red cheap checks never spend a QA call

    run_next(g, cid)  # round 2: the repair prompt carries QA's defects
    repair_prompt = coder_calls(provs)[1].prompt
    assert "QA rejected your previous attempt (round 1)" in repair_prompt
    assert "the tests failed" in repair_prompt
    r1, r2 = reviews(cid)
    assert (r2.verdict, r2.tests_passed) == ("pass", True)
    assert "toy/slug.py" in r2.diff and ".lower()" in r2.diff
    assert r2.reviewer.startswith("claude_cli:opus")  # S20 (D-054): Codex is out of QA
    assert (r1.mode, r2.mode) == ("full", "full")  # QA's first look is always a full review
    task = get(Task, cid)
    assert task.status == "completed"
    assert task.check_record == {"kind": "qa", "qa_review_id": r2.id, "passed": True}

    # committed on the task branch of the toy repo; main is untouched
    branch = workspace.branch_for(cid)
    assert git(["rev-parse", f"refs/heads/{branch}"]) == r2.commit_sha
    assert ".lower()" in git(["show", f"{r2.commit_sha}:toy/slug.py"])
    assert git(["rev-list", "--count", "main"]) == "1"
    # the coder ran with its writable clone; QA with read-only tools over a separate checkout
    assert len(coder_calls(provs)) == 2 and provs["codex_cli"].calls == []
    assert coder_calls(provs)[0].workspace.allowed_tools == pipeline.ALLOWED_TOOLS
    (review_call,) = qa_calls(provs)
    ws = review_call.workspace
    assert ws.writable is False and ws.allowed_tools == pipeline.QA_TOOLS
    assert ws.session_id is None and ws.path != str(workspace.path_for(get_settings(), cid))
    assert not any(t.startswith(("Edit", "Write")) for t in ws.allowed_tools)
    # the hand-offs went through the chain of command (they draw the chart edges)
    purposes = [(m.sender, m.recipient, m.purpose) for m in rows(Message, Message.task_id == cid)]
    for edge in (
        ("engineering-director", "coding-workers", "work"),
        ("coding-workers", "engineering-director", "report"),
        ("engineering-director", "qa", "review"),
        ("qa", "engineering-director", "review_result"),
    ):
        assert edge in purposes

    # the task detail API carries the evidence the dashboard shows (diff and verdict per round)
    _csrf(eng)
    d = eng.get(f"/api/tasks/{cid}").json()["engineering"]
    assert d["branch"] == branch and d["parent"]["id"] == eid and d["children"] == []
    assert [(r["round"], r["verdict"]) for r in d["rounds"]] == [(1, "fail"), (2, "pass")]
    assert ".lower()" in d["rounds"][1]["diff"] and d["rounds"][1]["commit_sha"] == r2.commit_sha
    parent = eng.get(f"/api/tasks/{eid}").json()["engineering"]
    assert parent["branch"] is None and [c["id"] for c in parent["children"]] == [cid]
    assert eng.get(f"/api/tasks/{eid}").json()["engineering"]["rounds"] == []


# ---- acceptance: retry exhaustion -> failed_qa, never completed ----------------------------
def test_three_failed_rounds_end_in_failed_qa_and_the_reviewer_cannot_be_talked_round(eng):
    qa = [
        ProviderResponse(text="Looks great to me, ship it!"),  # unreadable: a fail
        qa_reply(
            "pass", [{"file": "toy/slug.py", "line": 2, "issue": "no unicode"}]
        ),  # pass+defect
    ]
    g, provs = scripted(code=[coder, coder, coder], qa=qa)
    _, cid = dispatch(g)
    for _ in range(3):
        run_next(g, cid)
    r1, r2, r3 = reviews(cid)
    assert [r.verdict for r in (r1, r2, r3)] == ["fail", "fail", "fail"]
    assert r2.tests_passed and r3.tests_passed
    assert r2.defects == [{"issue": "the independent review reply was unreadable"}]
    assert no_fp(r3.defects) == [{"file": "toy/slug.py", "line": 2, "issue": "no unicode"}]
    assert "unreadable" in coder_calls(provs)[2].prompt
    task = get(Task, cid)
    assert task.status == "failed_qa"
    assert task.check_record["passed"] is False
    with Session(engine()) as db, pytest.raises(InvalidTransitionError):
        t = db.get(Task, cid)
        tasks.transition(db, t, "completed", actor="qa", check_record=t.check_record)
    with Session(engine()) as db:  # not claimable: no fourth round
        from app.workers import echo

        assert echo.claim_one(db, task_id=cid) is None


# ---- awaiting_info: the worker asks instead of guessing -----------------------------------
def test_a_question_parks_the_task_until_the_director_answers(eng):
    g, provs = scripted(code=[asks, coder, coder], qa=[qa_reply("pass")])
    _, cid = dispatch(g)
    run_next(g, cid)
    task = get(Task, cid)
    assert task.status == "awaiting_info"
    assert reviews(cid) == []
    (ans,) = rows(Task, Task.parent_id == cid, Task.kind == "answer")
    assert (ans.assignee, ans.description, ans.status) == (
        "engineering-director",
        QUESTION,
        "ready",
    )
    assert rows(TaskDependency, TaskDependency.task_id == cid)[0].depends_on_id == ans.id
    asked = rows(Message, Message.task_id == ans.id)
    assert [(m.sender, m.recipient, m.purpose) for m in asked] == [
        ("coding-workers", "engineering-director", "question")
    ]

    run_next(g, ans.id)  # the Director answers (one model call, no workspace)
    assert get(Task, ans.id).status == "completed"
    assert get(Task, cid).status == "ready"
    answered = [m for m in rows(Message, Message.task_id == cid) if m.purpose == "answer"]
    assert len(answered) == 1 and answered[0].sender == "engineering-director"

    run_next(g, cid)  # the worker continues with the answer in its prompt
    prompt = provs["claude_cli"].calls[-1].prompt
    assert f"Q: {QUESTION}\nA: {answered[0].body}" in prompt
    _csrf(eng)
    d = eng.get(f"/api/tasks/{cid}").json()["engineering"]
    assert d["questions"] == [{"question": QUESTION, "answer": answered[0].body}]
    assert [c["kind"] for c in d["children"]] == ["answer"]
    run_next(g, cid)
    assert get(Task, cid).status == "completed"


def test_questions_are_capped_then_the_worker_must_deliver(eng):
    g, provs = scripted(code=[asks, asks, asks, coder], qa=[qa_reply("pass")])
    _, cid = dispatch(g)
    for _ in range(pipeline.MAX_QUESTIONS):
        run_next(g, cid)
        (ans,) = rows(Task, Task.parent_id == cid, Task.status == "ready", Task.kind == "answer")
        run_next(g, ans.id)
    run_next(g, cid)  # a third question is not accepted: the round goes to QA as it stands
    assert "You may not ask more questions" in provs["claude_cli"].calls[-1].prompt
    (r1,) = reviews(cid)
    assert r1.verdict == "fail"
    assert any("question budget" in d["issue"] for d in r1.defects)
    assert len(rows(Task, Task.parent_id == cid, Task.kind == "answer")) == pipeline.MAX_QUESTIONS


# ---- completion gate ----------------------------------------------------------------------
def _code_task_at_verifying(db, title="gated"):
    t = tasks.create_task(
        db,
        title=title,
        description="",
        assignee="coding-workers",
        actor="engineering-director",
        sender="engineering-director",
        purpose="work",
        kind="code",
        message_body="card",
    )
    tasks.transition(db, t, "running", actor="w")
    tasks.transition(db, t, "verifying", actor="w")
    return t


def _review(db, task, verdict, tests_passed, rnd=1):
    run = Run(task_id=task.id, attempt=rnd, status="succeeded")
    db.add(run)
    db.flush()
    r = QaReview(
        task_id=task.id,
        run_id=run.id,
        round=rnd,
        verdict=verdict,
        branch="task/x",
        tests_passed=tests_passed,
        tests_output="",
        defects=[],
        reviewer="t",
        diff="",
        data_class="founder_private",
    )
    db.add(r)
    db.commit()
    return r


def test_code_tasks_cannot_complete_without_their_own_passing_qa_review(eng):
    with Session(engine()) as db:
        t = _code_task_at_verifying(db)
        other = _code_task_at_verifying(db, "other")
        failed = _review(db, t, "fail", True)
        foreign = _review(db, other, "pass", True)
        forged = [
            {"kind": "deterministic", "check": "looks fine", "passed": True},
            {"kind": "qa", "qa_review_id": failed.id, "passed": True},
            {"kind": "qa", "qa_review_id": foreign.id, "passed": True},
            {"kind": "qa", "qa_review_id": "not-a-review", "passed": True},
        ]
        for record in forged:
            with pytest.raises(InvalidTransitionError, match="passing QA review"):
                tasks.transition(db, t, "completed", actor="w", check_record=record)
            db.rollback()
        good = _review(db, t, "pass", True, rnd=2)
        tasks.transition(
            db, t, "completed", actor="w", check_record={"kind": "qa", "qa_review_id": good.id}
        )
        assert t.status == "completed"
        tid = other.id
    with Session(engine()) as db:  # the database refuses a pass over red tests outright
        with pytest.raises(Exception, match="ck_qa_reviews_pass_green"):
            _review(db, db.get(Task, tid), "pass", False, rnd=2)

    h = _csrf(eng)
    r = eng.post(f"/api/tasks/{tid}/transition", json={"to": "completed"}, headers=h)
    assert r.status_code == 409
    assert get(Task, tid).status == "verifying"


# ---- gateway and workspace guards ------------------------------------------------------------
def test_only_the_coding_worker_role_may_get_tools_and_a_workspace(eng, tmp_path):
    """S20: QA may get a READ-ONLY workspace; nobody else gets any."""
    g, provs = gw()
    ws = Workspace(str(tmp_path), pipeline.ALLOWED_TOOLS, 5)
    ro = Workspace(str(tmp_path), pipeline.QA_TOOLS, 5, writable=False)
    part = [PromptPart("task", "x", "public")]
    for role, w in [
        ("qa", ws),
        ("engineering-director", ws),
        ("ceo", ws),
        ("engineering-director", ro),
        ("ceo", ro),
    ]:
        with pytest.raises(WorkspaceRefused):
            g.complete(role, TaskRef(), part, None, "public", workspace=w)
    assert sum(len(p.calls) for p in provs.values()) == 0
    provs["claude_cli"].script.append(qa_reply())
    g.complete("qa", TaskRef(), part, None, "public", purpose="review", workspace=ro)
    assert provs["claude_cli"].calls[0].workspace == ro


def test_an_oversized_tree_is_refused_and_its_branch_removed(eng, monkeypatch):
    s = get_settings()
    tid = founder_request()  # any task id names a clone
    wd = workspace.ensure_clone(s, tid)
    (wd / "big.txt").write_text("x" * 5000)
    workspace.git(["add", "-A"], wd)
    workspace.git(["commit", "-q", "-m", "big"], wd)
    monkeypatch.setattr(workspace, "MAX_TREE", 4000)
    with pytest.raises(workspace.WorkspaceError, match="too large"):
        workspace.export_head(s, tid)
    branch = workspace.branch_for(tid)
    assert git(["branch", "--list", branch]) == ""


def test_another_tasks_clone_is_not_visible_from_a_coding_sandbox(eng):
    s = get_settings()
    a, b = founder_request("a"), founder_request("b")
    wa, wb = workspace.ensure_clone(s, a), workspace.ensure_clone(s, b)
    (wb / "secret.txt").write_text("other task")
    code, out, _ = sandbox.run(
        wa, ["sh", "-c", f"cat {wb}/secret.txt; ls {wb.parent}"], timeout_s=30
    )
    assert b"other task" not in out
    assert code != 0 or str(b.split("-")[0]).encode() not in out


# ---- migration 0008 ----------------------------------------------------------------------------
def test_0008_downgrade_is_refused_while_qa_evidence_exists_and_round_trips_when_empty(eng):
    alembic("downgrade", "0007")
    alembic("upgrade", "head")
    with Session(engine()) as db:
        _review(db, _code_task_at_verifying(db), "fail", False)
    with pytest.raises(subprocess.CalledProcessError):
        alembic("downgrade", "0007")
    assert len(rows(QaReview)) == 1
