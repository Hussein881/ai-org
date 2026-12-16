"""S21: the engineering pipeline on a registered repository. The code task inherits the request's
repository; the coder gets the repo's CLAUDE.md and test command; after a QA pass a `pr` repo has
its branch pushed and a PR opened (never merged), a `local-merge` repo is merged and published.
Real git, real sandbox, local bare "remotes"; models and `gh` are faked."""

import shutil
import subprocess
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import control
from app.db.models import Alert, AuditLog, QaReview, Repo, Run, Task
from app.db.session import engine
from app.engineering import pipeline, results, sandbox, workspace
from app.ops import deploy
from tests.integration.test_engineering import (  # noqa: F401 (eng is a fixture)
    coder,
    coder_calls,
    eng,
    founder_request,
    get,
    qa_reply,
    rows,
    run_next,
    scripted,
)

pytestmark = [
    pytest.mark.skipif(not sandbox.available(), reason="bubblewrap sandbox unavailable"),
    pytest.mark.usefixtures("eng"),
]

TEST_CMD = "python3 -m unittest discover -s tests -t ."
GUIDE = "Repo rule: keep functions small."


def g(cwd, *args):
    out = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        env=workspace._env(),
    )
    return out.stdout.decode().strip()


@pytest.fixture
def remote(tmp_path):
    """A bare 'remote' seeded from the toy fixture, with a CLAUDE.md and an unrelated branch."""
    work = tmp_path / "work"
    shutil.copytree(get_settings().toy_repo_seed, work)
    (work / "CLAUDE.md").write_text(GUIDE + "\n")
    g(work, "init", "-q", "-b", "main")
    g(work, "add", "-A")
    g(work, "commit", "-q", "-m", "init")
    g(work, "checkout", "-q", "-b", "other-work")
    (work / "private.txt").write_text("not for tasks\n")
    g(work, "add", "-A")
    g(work, "commit", "-q", "-m", "other")
    g(work, "checkout", "-q", "main")
    bare = tmp_path / "remote.git"
    g(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    return bare


def add_repo(url, **kw):
    with Session(engine()) as db:
        row = Repo(
            name=kw.pop("name", f"demo-{uuid.uuid4().hex[:6]}"),
            remote_url=str(url),
            default_branch="main",
            test_cmd=TEST_CMD,
            merge_mode=kw.pop("merge_mode", "pr"),
            **kw,
        )
        db.add(row)
        db.commit()
        return row.id


def request_on(repo_id):
    eid = founder_request()
    with Session(engine()) as db:
        db.get(Task, eid).repo_id = repo_id
        db.commit()
    return eid


def to_code_task(g_, eid):
    run_next(g_, eid)
    (code,) = rows(Task, Task.parent_id == eid)
    return code


def last_run(tid):
    with Session(engine()) as db:
        return db.scalar(select(Run).where(Run.task_id == tid).order_by(Run.attempt.desc()))


def pass_in_two_rounds(g_, cid):
    run_next(g_, cid)  # the canned coder's first attempt fails its own test
    run_next(g_, cid)  # repaired; QA passes
    assert get(Task, cid).status == "completed"


def test_pr_repo_pushes_the_branch_and_opens_a_pr_never_merging(remote, monkeypatch):
    opened = []
    monkeypatch.setattr(
        results,
        "PR_OPENER",
        lambda repo, branch, title, body: (
            opened.append((repo.name, branch, title, body)) or "https://github.com/acme/demo/pull/7"
        ),
    )
    rid = add_repo(remote, name="demo-pr")
    g_, provs = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    assert code.repo_id == rid  # the code task inherits the request's repository
    card = pipeline._card(Session(engine()), code)
    assert "Repository: demo-pr" in card and TEST_CMD in card

    pass_in_two_rounds(g_, code.id)
    ws = coder_calls(provs)[0].workspace
    # the repo's CLAUDE.md (default branch) first, then the generated map (S22)
    assert ws.append_system_prompt.startswith(f"{GUIDE}\n\n## Repository map")
    assert f"Bash({TEST_CMD}:*)" in ws.allowed_tools
    # the coder's clone holds the default branch only: no other branch is reachable
    clone = workspace.path_for(get_settings(), code.id)
    assert "other-work" not in g(clone, "branch", "-a") and not (clone / "private.txt").exists()

    branch = workspace.branch_for(code.id)
    (review,) = rows(QaReview, QaReview.task_id == code.id, QaReview.verdict == "pass")
    assert g(remote, "rev-parse", f"refs/heads/{branch}") == review.commit_sha  # pushed
    assert g(remote, "rev-list", "--count", "main") == "1"  # never merged
    assert opened == [("demo-pr", branch, code.title, opened[0][3])]
    result = last_run(code.id).result
    assert result["pr_url"] == "https://github.com/acme/demo/pull/7"
    assert result["pushed_commit"] == review.commit_sha and "result_pending" not in result
    assert rows(AuditLog, AuditLog.task_id == code.id, AuditLog.action == "repo.pr_opened")


def test_local_merge_repo_merges_into_main_and_publishes(remote):
    rid = add_repo(remote, name="demo-merge", merge_mode="local-merge")
    g_, _ = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    pass_in_two_rounds(g_, code.id)
    merged = last_run(code.id).result["merged_commit"]
    assert g(remote, "rev-parse", "refs/heads/main") == merged
    assert ".lower()" in g(remote, "show", f"{merged}:toy/slug.py")
    assert rows(AuditLog, AuditLog.task_id == code.id, AuditLog.action == "repo.merged")
    with Session(engine()) as db:
        assert deploy.load(db) is None  # no deploy hook: nothing owed


def test_a_merge_on_a_deploy_hook_repo_requests_a_deploy(remote):
    rid = add_repo(remote, name="demo-deploy", merge_mode="local-merge", deploy_hook=True)
    g_, _ = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    pass_in_two_rounds(g_, code.id)
    merged = last_run(code.id).result["merged_commit"]
    with Session(engine()) as db:
        s = deploy.load(db)
    assert s is not None and s["state"] == "requested" and s["commit"] == merged


def test_an_emergency_stop_after_the_pass_skips_the_result_step(remote, monkeypatch):
    """R1 #9: a stop pressed between the committed pass and the push: nothing is pushed or
    opened; the run records why and an alert asks the founder."""
    opened = []
    monkeypatch.setattr(results, "PR_OPENER", lambda *a: opened.append(a) or "x")
    real = pipeline._deliver

    def stop_then_deliver(db, task, run, repo):
        with Session(engine()) as s:
            control.request_stop(s, "founder@example.com", "hold everything")
        real(db, task, run, repo)

    monkeypatch.setattr(pipeline, "_deliver", stop_then_deliver)
    rid = add_repo(remote, name="demo-stop")
    g_, _ = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    pass_in_two_rounds(g_, code.id)
    branch = workspace.branch_for(code.id)
    assert not g(remote, "branch", "--list", branch) and opened == []
    result = last_run(code.id).result
    assert result["result"] == "error" and "emergency stop" in result["error"]
    assert "result_pending" not in result
    assert rows(Alert, Alert.kind == "repo_result_failed")


def test_a_failed_pr_step_leaves_the_task_completed_and_alerts(remote, monkeypatch):
    def refuse(*_a):
        raise results.ResultError("gh pr create failed (exit 1)")

    monkeypatch.setattr(results, "PR_OPENER", refuse)
    rid = add_repo(remote, name="demo-fail")
    g_, _ = scripted(code=[coder, coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    pass_in_two_rounds(g_, code.id)
    result = last_run(code.id).result
    assert result["result"] == "error" and "gh pr create failed" in result["error"]
    assert "result_pending" not in result
    (alert,) = rows(Alert, Alert.kind == "repo_result_failed")
    assert alert.link == f"/tasks/{code.id}" and alert.action_needed


def test_a_red_install_step_is_a_failed_round_with_no_model_call(remote):
    rid = add_repo(remote, name="demo-install", install_cmd="echo no index; exit 3")
    g_, provs = scripted(code=[coder], qa=[qa_reply("pass")])
    code = to_code_task(g_, request_on(rid))
    run_next(g_, code.id)
    (r1,) = rows(QaReview, QaReview.task_id == code.id)
    assert (r1.verdict, r1.reviewer, r1.commit_sha) == ("fail", "deterministic", None)
    assert r1.defects[0]["issue"] == "the install step failed" and "no index" in r1.tests_output
    assert coder_calls(provs) == [] and get(Task, code.id).status == "ready"


def test_a_disabled_repository_fails_the_request_instead_of_using_another(remote):
    rid = add_repo(remote, name="demo-off", enabled=False)
    g_, _ = scripted()
    eid = request_on(rid)
    run_next(g_, eid)
    assert get(Task, eid).status == "failed_execution"
    assert rows(Task, Task.parent_id == eid) == []
