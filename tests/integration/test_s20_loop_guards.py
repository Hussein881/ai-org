"""S20: the loop-proof engineering pipeline. Cheap checks before QA, QA on Claude with read-only
tools, verify rounds, defect fingerprints (a repeat escalates), the no-progress stop, defects
outside the change filed in the backlog, tool denials audited, warm repair sessions, and F1 (an
approved plan step starts the coding pipeline). Providers are faked; the sandbox and git are real.
"""

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Alert, AuditLog, Event, QaReview, Task, TaskDependency
from app.db.session import engine
from app.engineering import fake_coder, pipeline, sandbox, workspace
from app.gateway.types import ProviderResponse
from app.org import prompts
from tests.integration.test_api import _csrf
from tests.integration.test_engineering import (
    coder,
    coder_calls,
    dispatch,
    eng,  # noqa: F401 (fixture)
    get,
    qa_calls,
    qa_reply,
    reviews,
    rows,
    run_next,
    scripted,
)

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap sandbox unavailable")

D1 = {"file": "toy/slug.py", "line": 2, "issue": "no unicode handling"}


def _commit(req, files: dict[str, str], msg: str, append: bool = False) -> ProviderResponse:
    op = ">>" if append else ">"
    writes = " && ".join(
        f"printf '%s' {fake_coder._shq(body)} {op} {fake_coder._shq(path)}"
        for path, body in files.items()
    )
    script = f"mkdir -p toy tests && {writes} && git add -A && git commit -q -m {msg!r}"
    code, _, _ = sandbox.run(req.workspace.path, ["sh", "-c", script], timeout_s=60)
    assert code == 0
    return ProviderResponse(text=json.dumps({"status": "done", "summary": msg}))


def good(req):
    """A correct first attempt: green cheap checks, so round 1 goes to QA."""
    return _commit(
        req, {"toy/slug.py": fake_coder._FIXED, "tests/test_slug.py": fake_coder._TEST}, "Add"
    )


def tweak(n):
    def step(req):
        return _commit(req, {"toy/slug.py": f"# note {n}\n"}, f"Tweak {n}", append=True)

    return step


def noop(req):
    return ProviderResponse(text=json.dumps({"status": "done", "summary": "nothing to change"}))


def verify_reply(verdict, checked, defects=()):
    body = {"verdict": verdict, "checked": checked, "defects": list(defects)}
    return ProviderResponse(text=json.dumps(body))


def stop_alerts():
    return rows(Alert, Alert.kind == "qa_escalated")


# ---- acceptance: a repeated defect escalates -----------------------------------------------------
def test_a_defect_that_survives_its_repair_escalates_instead_of_another_round(eng):  # noqa: F811
    still = [{"id": "D1", "fixed": False, "note": "still ASCII only"}]
    g, provs = scripted(
        code=[good, tweak(1)], qa=[qa_reply("fail", [D1]), verify_reply("fail", still)]
    )
    _, cid = dispatch(g)
    run_next(g, cid)  # round 1: green tests, QA's full review rejects D1
    (r1,) = reviews(cid)
    assert (r1.verdict, r1.mode, r1.tests_passed) == ("fail", "full", True)
    assert get(Task, cid).status == "ready"

    run_next(g, cid)  # round 2: a verify round; D1 is not fixed -> escalate, not round 3
    r1, r2 = reviews(cid)
    assert (r2.verdict, r2.mode) == ("fail", "verify")
    assert r2.checked == [
        {
            "id": "D1",
            "issue": "toy/slug.py:2 no unicode handling",
            "fixed": False,
            "note": "still ASCII only",
        }
    ]
    assert r2.defects[0]["fp"] == r1.defects[0]["fp"]  # the same defect, the same fingerprint
    task = get(Task, cid)
    assert task.status == "failed_qa"  # the round budget (3) is not what stopped it
    (alert,) = stop_alerts()
    assert alert.evidence_id == r2.id and "same defect failed twice" in alert.title
    assert alert.action_needed
    (ev,) = (e for e in rows(Event, Event.kind == "qa.review") if e.payload["round"] == 2)
    assert ev.payload["mode"] == "verify" and ev.payload["stop"] == "repeat"
    # the verify prompt carries the listed defects and the repair diff, not the whole change
    verify_prompt = qa_calls(provs)[1].prompt
    assert "VERIFY" in verify_prompt and "D1: toy/slug.py:2 no unicode handling" in verify_prompt
    assert "+# note 1" in verify_prompt and "+def slugify" not in verify_prompt
    assert (
        "FULL review" in qa_calls(provs)[0].prompt and "+def slugify" in qa_calls(provs)[0].prompt
    )


# ---- acceptance: an unchanged diff stops ---------------------------------------------------------
def test_a_repair_that_changes_nothing_stops_without_a_qa_call(eng):  # noqa: F811
    g, provs = scripted(code=[good, noop], qa=[qa_reply("fail", [D1])])
    _, cid = dispatch(g)
    run_next(g, cid)
    run_next(g, cid)  # the coder committed nothing new
    r1, r2 = reviews(cid)
    assert r2.commit_sha == r1.commit_sha and r2.reviewer == "deterministic"
    assert [d["issue"] for d in r2.defects] == [pipeline.NO_PROGRESS]
    assert r2.tests_passed is False and r2.tests_output == ""  # tests not even re-run
    assert len(qa_calls(provs)) == 1  # no QA call for a round that changed nothing
    assert get(Task, cid).status == "failed_qa"
    (alert,) = stop_alerts()
    assert "no progress" in alert.title


def test_an_unchanged_diff_after_an_unreadable_review_is_not_a_stop(eng):  # noqa: F811
    """No progress is only judged after a coder-caused failure (infra failures have no
    fingerprint): the same commit goes back to QA."""
    g, provs = scripted(
        code=[good, noop], qa=[ProviderResponse(text="looks fine"), qa_reply("pass")]
    )
    _, cid = dispatch(g)
    run_next(g, cid)
    run_next(g, cid)
    r1, r2 = reviews(cid)
    assert r1.defects == [{"issue": pipeline.UNREADABLE}] and r2.verdict == "pass"
    assert r2.mode == "full"  # nothing was listed: the reply was unreadable
    assert get(Task, cid).status == "completed" and stop_alerts() == []


# ---- acceptance: an out-of-scope defect in round 2 is filed, not failed ------------------------
def test_a_verify_round_files_a_defect_outside_the_repair_diff_in_the_backlog(eng):  # noqa: F811
    fixed = [{"id": "D1", "fixed": True, "note": "normalises now"}]
    outside = {"file": "tests/test_slug.py", "line": 3, "issue": "imports are not sorted"}
    g, provs = scripted(
        code=[good, tweak(1)],
        qa=[qa_reply("fail", [D1]), verify_reply("fail", fixed, [outside])],
    )
    _, cid = dispatch(g)
    run_next(g, cid)
    run_next(g, cid)
    r1, r2 = reviews(cid)
    assert (r2.verdict, r2.mode) == ("pass", "verify")
    assert r2.checked[0]["fixed"] is True
    (filed,) = r2.defects
    assert filed["backlog"] is True and filed["file"] == "tests/test_slug.py"
    assert get(Task, cid).status == "completed"
    (backlog,) = rows(Task, Task.parent_id == cid, Task.kind == "engineering")
    assert (backlog.status, backlog.assignee) == ("draft", "engineering-director")
    assert f"Fingerprint: {filed['fp']}" in backlog.description
    assert "imports are not sorted" in backlog.title
    # filed once per fingerprint, and at most MAX_BACKLOG per code task
    with Session(engine()) as db:
        task = db.get(Task, cid)
        pipeline._file_backlog(db, task, filed)
        for i in range(pipeline.MAX_BACKLOG + 2):
            extra = {"file": "README", "line": 1, "issue": f"typo {chr(97 + i)}"}
            pipeline._file_backlog(db, task, {**extra, "fp": pipeline.fingerprint(extra)})
        db.commit()
    assert (
        len(rows(Task, Task.parent_id == cid, Task.kind == "engineering")) == pipeline.MAX_BACKLOG
    )
    # the dashboard shows the round as a verify round with the defects it checked
    _csrf(eng)
    d = eng.get(f"/api/tasks/{cid}").json()["engineering"]
    assert [r["mode"] for r in d["rounds"]] == ["full", "verify"]
    assert d["rounds"][1]["checked"][0]["id"] == "D1" and d["rounds"][1]["checked"][0]["fixed"]


def test_an_in_scope_defect_still_fails_and_a_bare_pass_needs_every_listed_defect(eng):  # noqa: F811
    """Fail closed: a verify pass that doesn't confirm D1 is not a pass; D1 stays listed (no
    fingerprint, so QA's omission is not a repeat) and the next round verifies it again."""
    g, provs = scripted(
        code=[good, tweak(1), tweak(2)],
        qa=[
            qa_reply("fail", [D1]),
            verify_reply("pass", []),  # says pass, checks nothing
            verify_reply("pass", [{"id": "D1", "fixed": True}]),
        ],
    )
    _, cid = dispatch(g)
    for _ in range(3):
        run_next(g, cid)
    r1, r2, r3 = reviews(cid)
    assert r2.verdict == "fail" and r2.checked[0]["fixed"] is None
    assert r2.defects[0]["unconfirmed"] is True and r2.defects[0]["fp"] is None
    assert (r3.verdict, r3.mode) == ("pass", "verify")
    assert get(Task, cid).status == "completed" and stop_alerts() == []


def test_scope_parsing_fails_closed_and_ignores_header_lookalikes():
    patch = (
        b"diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,0 +2,2 @@\n"
        b"+++ b/elsewhere.py\n+x\n@@ -9 +10,0 @@\n-gone\n"
    )
    assert workspace.parse_ranges(patch) == {"a.py": [(2, 3), (10, 10)]}
    spaced = b"--- a/my file.py\t\n+++ b/my file.py\t\n@@ -1 +1 @@\n-a\n+b\n"
    assert workspace.parse_ranges(spaced) == {"my file.py": [(1, 1)]}  # git's trailing tab
    assert pipeline._norm_file("./b/x.py") == "b/x.py"  # a real `b/` directory is kept
    assert workspace.parse_ranges(b'--- a/x\n+++ "b/we\\tird"\n@@ -1 +1 @@\n-a\n+b\n') is None
    assert workspace.parse_ranges(b"--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n-a\n") is None  # cut off
    files = frozenset({"x.py"})
    far = {"file": "x.py", "line": 500, "issue": "i"}
    assert pipeline._in_scope(far, None, files)  # unknown changed lines: in
    assert pipeline._in_scope(far, {"x.py": [(1, 2)]}, None)  # unknown files: in
    assert not pipeline._in_scope(far, {"x.py": [(1, 2)]}, files)  # placed, far away: backlog


def test_qa_paths_are_placed_on_the_commit_files_or_count_as_in_scope():
    """Class: the scope check must fail closed on any path spelling it can't place."""
    files = frozenset({"toy/slug.py", "b/real.py", "README"})
    root = "/srv/x/aiorg-review-abc/repo"
    place = pipeline._place
    assert place("toy/slug.py", files, (root,)) == ("toy/slug.py",)
    assert place("./toy/slug.py", files, (root,)) == ("toy/slug.py",)
    assert place("b/toy/slug.py", files, (root,)) == ("toy/slug.py",)  # git diff's prefix
    assert place("a/toy/slug.py", files, (root,)) == ("toy/slug.py",)
    assert place(f"{root}/toy/slug.py", files, (root,)) == ("toy/slug.py",)  # QA's tools
    assert place("b/real.py", files, (root,)) == ("b/real.py",)  # a real `b/` dir
    # never a guess: another directory, a file name alone, a cut-off path, another root
    for raw in ("lib/toy/slug.py", "slug.py", "/elsewhere/toy/slug.py", "toy/slug.p", ""):
        assert place(raw, files, (root,)) == ()
    assert place("toy/slug.py", None, (root,)) == ()  # files unknown
    # both readings exist (`b/x` and `x`): both are kept, so either one on the change keeps
    # the defect in scope (the security hook's parser-differential finding)
    both = frozenset({"x.py", "b/x.py"})
    assert place("b/x.py", both, ()) == ("b/x.py", "x.py")
    d = {"file": "b/x.py", "line": 2, "issue": "i"}
    changed_x = {"x.py": [(1, 3)]}
    assert not pipeline._outside_change(d, ("b/x.py", "x.py"), changed_x, both)
    assert pipeline._outside_change(d, ("b/x.py", "x.py"), {"x.py": [(50, 60)]}, both)
    assert not pipeline._outside_change(d, (), changed_x, both)  # unplaced: in scope
    ranges = {"toy/slug.py": [(1, 5)]}
    for raw in ("x" * 250 + "/toy/slug.py", "lib/toy/slug.py", "/elsewhere/README"):
        d = {"file": pipeline._norm_file(raw), "line": 900, "issue": "i"}
        assert pipeline._in_scope(d, ranges, files)  # unplaced: the change's own


def test_changed_ranges_come_from_git_and_cover_files_the_patch_cannot_place(eng):  # noqa: F811
    from tests.integration.test_engineering import founder_request

    s = get_settings()
    tid = founder_request()
    wd = workspace.ensure_clone(s, tid)
    (wd / "blob.bin").write_bytes(b"\x00\x01binary")
    (wd / "my notes.py").write_text("x = 1\n++ b/fake.py\n")
    workspace.git(["add", "-A"], wd)
    workspace.git(["commit", "-q", "-m", "c"], wd)
    sha = workspace.export_head(s, tid)
    got = workspace.changed_ranges(s, workspace.MAIN, sha)
    assert got == {"blob.bin": [(1, workspace.WHOLE_FILE)], "my notes.py": [(1, 2)]}
    files = workspace.files_at(s, sha)
    assert files is not None and {"blob.bin", "my notes.py"} <= files
    assert pipeline._in_scope({"file": "blob.bin", "line": 99, "issue": "i"}, got, files)
    assert workspace.files_at(s, "0" * 40) is None  # unknown commit: unknown files


def test_a_defect_on_a_changed_line_fails_however_qa_spells_the_path(eng):  # noqa: F811
    """Class (review R1 D1): QA writes `b/x`, `a/x`, the checkout's absolute path or an
    over-long path for a line the change made. None of them may move it to the backlog; a
    real file outside the change, spelled with a prefix, still goes there."""

    def spelled(form):
        def reply(req):
            path = {
                "b": "b/toy/slug.py",
                "a": "a/toy/slug.py",
                "abs": f"{req.workspace.path}/toy/slug.py",
                "long": "d/" * 120 + "toy/slug.py",
            }[form]
            body = {
                "verdict": "fail",
                "defects": [
                    {"file": path, "line": 2, "issue": "no unicode handling"},
                    {"file": "b/README.md", "line": 1, "issue": "typo in the title"},
                ],
            }
            return ProviderResponse(text=json.dumps(body))

        return reply

    for form in ("b", "a", "abs", "long"):
        g, provs = scripted(code=[good], qa=[spelled(form)])
        _, cid = dispatch(g)
        run_next(g, cid)
        (r1,) = reviews(cid)
        assert r1.verdict == "fail", form
        failing = [d for d in r1.defects if not d.get("backlog")]
        assert len(failing) == 1 and failing[0]["issue"] == "no unicode handling", form
        if form != "long":
            assert failing[0]["file"] == "toy/slug.py", form  # canonical: one fingerprint
        (filed,) = (d for d in r1.defects if d.get("backlog"))
        assert filed["file"] == "README.md", form
        assert get(Task, cid).status == "ready", form


def test_a_test_that_fails_again_escalates_even_when_others_stopped_failing(eng):  # noqa: F811
    """Class (review R1 D2): failing tests are fingerprinted one by one."""
    two = "import unittest\nclass T(unittest.TestCase):\n"
    two += "    def test_a(self):\n        self.fail()\n"
    one = two + "    def test_b(self):\n        pass\n"
    two += "    def test_b(self):\n        self.fail()\n"

    def red(body, msg):
        return lambda req: _commit(req, {"tests/test_red.py": body}, msg)

    g, provs = scripted(code=[red(two, "Two red"), red(one, "One red")], qa=[])
    _, cid = dispatch(g)
    run_next(g, cid)
    run_next(g, cid)
    r1, r2 = reviews(cid)
    assert len([d for d in r1.defects if d.get("tests")]) == 2
    (again,) = (d for d in r2.defects if d.get("tests"))
    assert "test_a" in again["issue"] and again["fp"] in {d["fp"] for d in r1.defects}
    assert get(Task, cid).status == "failed_qa" and len(stop_alerts()) == 1
    assert qa_calls(provs) == []  # red cheap checks never reach QA


# ---- acceptance: a QA tool denial is audited -----------------------------------------------------
def test_tool_denials_are_audited_by_name_only(eng):  # noqa: F811
    def denied_coder(req):
        r = good(req)
        return ProviderResponse(text=r.text, denials=("WebFetch",))

    qa = ProviderResponse(
        text=json.dumps({"verdict": "pass", "defects": []}), denials=("Bash", "Write", "Bash")
    )
    g, provs = scripted(code=[denied_coder], qa=[qa])
    _, cid = dispatch(g)
    run_next(g, cid)
    assert get(Task, cid).status == "completed"
    audits = {a.action: a for a in rows(AuditLog, AuditLog.task_id == cid)}
    assert audits["qa.tool_denied"].actor == "qa"
    assert audits["qa.tool_denied"].detail == {"tools": ["Bash", "Write"], "count": 3}
    assert audits["coder.tool_denied"].detail == {"tools": ["WebFetch"], "count": 1}


# ---- acceptance: warm repair resumes the same session --------------------------------------------
def test_the_repair_round_resumes_the_coder_session_and_it_ends_with_the_task(eng):  # noqa: F811
    def with_session(req):
        # what the real CLI writes through the sandbox bind (tests/unit/test_s20_session.py)
        ws = req.workspace
        d = Path(ws.session_dir) / "-clone"
        d.mkdir(exist_ok=True)
        (d / f"{ws.session_id}.jsonl").write_text("{}\n")
        return coder(req)

    g, provs = scripted(code=[with_session, with_session], qa=[qa_reply("pass")])
    _, cid = dispatch(g)
    run_next(g, cid)  # round 1 (defective, red tests)
    run_next(g, cid)  # round 2 (repair, QA passes)
    c1, c2 = coder_calls(provs)
    sid = pipeline.session_id(cid)
    sessions = Path(get_settings().workspaces_dir) / f"{cid}.session"
    assert (c1.workspace.session_id, c1.workspace.resume) == (sid, False)
    assert (c2.workspace.session_id, c2.workspace.resume) == (sid, True)
    assert c1.workspace.session_dir == c2.workspace.session_dir == str(sessions)
    assert not str(sessions).startswith(c1.workspace.path + "/")  # never inside the clone
    # the resumed session already has the card and the protocol: only what is new is sent
    assert "Task card from the Engineering Director" in c1.prompt
    assert "Task card from the Engineering Director" not in c2.prompt
    assert prompts.DEFAULTS["coder"][:60] not in c2.prompt
    assert "QA rejected your previous attempt (round 1)" in c2.prompt
    assert get(Task, cid).status == "completed"
    assert not sessions.exists()  # dropped with the task


def test_a_founder_retry_starts_a_fresh_coder_session(eng):  # noqa: F811
    """Class (review R1 D3): a session no round ended since the last Retry (a crash, a cancel,
    failed_execution) is dropped, never resumed."""
    g, provs = scripted(code=[good], qa=[qa_reply("pass")])
    _, cid = dispatch(g)
    s, sid = get_settings(), pipeline.session_id(cid)
    stale = workspace.session_dir(s, cid) / "-clone"
    stale.mkdir()
    (stale / f"{sid}.jsonl").write_text("{}\n")
    assert workspace.has_session(s, cid, sid)
    with Session(engine()) as db:
        db.add(AuditLog(actor="founder", action="task.retry", task_id=cid, detail={}))
        db.commit()
    run_next(g, cid)
    (c1,) = coder_calls(provs)
    assert c1.workspace.resume is False  # fresh, under the same id
    assert "Task card from the Engineering Director" in c1.prompt
    assert get(Task, cid).status == "completed"


# ---- acceptance: an approved plan step starts the coding pipeline (F1) -------------------------
def test_an_approved_engineering_step_codes_and_its_dependent_waits_for_qa(eng):  # noqa: F811
    from tests.integration.test_planning import (
        board_json,
        card,
        claimable_ids,
        founder_path,
        founder_releases,
        plan_json,
        request_task,
        the_plan,
    )

    with Session(engine()) as db:
        founder_path(db)  # approve_all: the step waits for the founder like any other
    g, provs = scripted(
        code=[coder, coder],
        qa=[qa_reply("pass")],
        other=[
            ProviderResponse(text=plan_json([card("a", title="Add slugify"), card("b", "a")])),
            ProviderResponse(text=board_json("agree")),
        ],
    )
    provs["codex_cli"].script.append(ProviderResponse(text='{"points": []}'))
    run_next(g, request_task("Add slugify to the toy project"))
    a, b = sorted(rows(Task, Task.plan_id.is_not(None)), key=lambda t: t.title)
    assert (a.kind, a.status) == ("engineering", "draft")  # waits for the founder
    assert claimable_ids() == [the_plan().review_task_id]
    founder_releases(eng, g)
    assert claimable_ids() == [a.id]
    run_next(g, a.id)  # the Director dispatches the card (no model call)
    (code,) = rows(Task, Task.parent_id == a.id)
    assert code.kind == "code" and get(Task, a.id).status == "completed"
    deps = {d.depends_on_id for d in rows(TaskDependency, TaskDependency.task_id == b.id)}
    assert deps == {a.id, code.id}
    assert claimable_ids() == [code.id]  # b waits for the code task, not just the hand-off
    run_next(g, code.id)  # round 1: red tests
    assert get(Task, code.id).status == "ready"  # a repair round is due
    with Session(engine()) as db:
        from app.workers import echo

        assert echo.claim_one(db, task_id=b.id) is None  # b still waits
    run_next(g, code.id)  # round 2: QA passes
    assert get(Task, code.id).status == "completed"
    assert claimable_ids() == [b.id]  # only now does the dependent step run
    with Session(engine()) as db:
        (passed,) = db.scalars(
            select(QaReview).where(QaReview.task_id == code.id, QaReview.verdict == "pass")
        )
        assert passed.reviewer.startswith("claude_cli:")
