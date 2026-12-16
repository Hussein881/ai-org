"""S21 chunk D: Settings > Repositories API, a task's repository, the result on the task page, and
`aiorgctl import-slices` on a frozen copy of TASKS.md (the live one changes as slices close)."""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ctl
from app.db.models import AuditLog, Repo, Run, Task, TaskDependency
from app.db.session import engine
from app.engineering import importer
from app.ops.deploy import AI_ORG_ID
from app.org.seed import seed_roles
from tests.integration.test_api import _csrf

TASKS_MD = Path(__file__).resolve().parents[1] / "fixtures" / "tasks_snapshot.md"

NEW = {
    "name": "site",
    "remote_url": "git@github.com:acme/site.git",
    "deploy_key_path": "/home/aiorg/keys/site_ed25519",
    "default_branch": "main",
    "install_cmd": "npm ci",
    "lint_cmd": "npm run lint",
    "test_cmd": "npm test",
    "merge_mode": "pr",
}


@pytest.fixture
def c(client):
    with Session(engine()) as db:
        seed_roles(db, "roles")
    return client, _csrf(client)


def test_list_shows_seeded_ai_org(c):
    client, _ = c
    rows = client.get("/api/repos").json()
    ai = next(r for r in rows if r["id"] == AI_ORG_ID)
    assert ai["name"] == "ai-org" and ai["is_ai_org"] and ai["deploy_hook"]
    assert ai["merge_mode"] == "local-merge" and ai["test_cmd"]


def test_create_update_audited_and_never_a_key(c):
    client, h = c
    r = client.post("/api/repos", json=NEW, headers=h)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["deploy_key_path"] == NEW["deploy_key_path"] and not body["is_ai_org"]
    upd = {**NEW, "test_cmd": "npm run test:ci", "enabled": False}
    r = client.put(f"/api/repos/{body['id']}", json=upd, headers=h)
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert r.json()["test_cmd"] == "npm run test:ci"
    with Session(engine()) as db:
        acts = [
            a.action for a in db.scalars(select(AuditLog).where(AuditLog.action.like("repo.%")))
        ]
        assert sorted(acts) == ["repo.create", "repo.update"]
        detail = db.scalars(select(AuditLog).where(AuditLog.action == "repo.create")).one().detail
        assert detail["has_key"] is True and "deploy_key_path" not in detail
    assert client.post("/api/repos", json=NEW, headers=h).status_code == 409  # name taken
    # R1 #1: an outside repo cannot be switched to local-merge on update either
    merge = {**NEW, "merge_mode": "local-merge"}
    assert client.put(f"/api/repos/{body['id']}", json=merge, headers=h).status_code == 422
    https_ok = {**NEW, "remote_url": "https://github.com/acme/site.git", "deploy_key_path": None}
    assert client.put(f"/api/repos/{body['id']}", json=https_ok, headers=h).status_code == 200
    scp_ok = {**NEW, "remote_url": "ssh://git@github.com/acme/site.git"}
    assert client.put(f"/api/repos/{body['id']}", json=scp_ok, headers=h).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"deploy_hook": True, "merge_mode": "local-merge"},  # only ai-org deploys itself
        {"merge_mode": "local-merge"},  # R1 #1: outside repos are never auto-merged
        # R1 #7: no credential in a stored remote URL
        {"remote_url": "https://user:tok@github.com/acme/site.git", "deploy_key_path": None},
        {"remote_url": "https://tok@github.com/acme/site.git", "deploy_key_path": None},
        {"remote_url": "ssh://git:pw@github.com/acme/site.git"},
        {"test_cmd": ""},  # tests are required
        {"merge_mode": "auto"},
        {"remote_url": "/srv/aiorg/secrets"},  # no new local path remote
        {"remote_url": "ext::sh -c id"},
        {"remote_url": "--upload-pack=x"},
        {"deploy_key_path": "relative/key"},
        {"deploy_key_path": "/home/aiorg/.claude/key"},  # the coder runtime sees ~/.claude
        {"deploy_key_path": "/srv/aiorg/workspaces/k"},  # under the workspaces
        {"deploy_key_path": "/etc/ssh/key"},  # sandbox-visible
        {"deploy_key_path": "/home/aiorg/keys/../.claude/k"},
        {"remote_url": "https://github.com/acme/site.git"},  # a key needs an SSH remote
        {"default_branch": "-x"},
        {"name": "toy"},
        {"name": "Bad Name"},
        {"extra": 1},
    ],
)
def test_create_refuses(c, change, monkeypatch):
    monkeypatch.setenv("AIORG_WORKSPACES_DIR", "/srv/aiorg/workspaces")
    client, h = c
    r = client.post("/api/repos", json={**NEW, **change}, headers=h)
    assert r.status_code == 422, (change, r.text)


def test_ai_org_keeps_its_local_remote_and_merge_mode(c):
    client, h = c
    ai = next(r for r in client.get("/api/repos").json() if r["id"] == AI_ORG_ID)
    keep = {k: ai[k] for k in NEW if k in ai}
    keep |= {"name": ai["name"], "deploy_hook": True, "enabled": True, "deploy_key_path": None}
    assert client.put(f"/api/repos/{AI_ORG_ID}", json=keep, headers=h).status_code == 200
    off = {**keep, "deploy_hook": False}
    assert client.put(f"/api/repos/{AI_ORG_ID}", json=off, headers=h).json()["deploy_hook"] is False
    moved = {**keep, "remote_url": "/srv/other.git"}
    assert client.put(f"/api/repos/{AI_ORG_ID}", json=moved, headers=h).status_code == 422
    pr = {**keep, "merge_mode": "pr", "deploy_hook": False}
    assert client.put(f"/api/repos/{AI_ORG_ID}", json=pr, headers=h).status_code == 422
    assert client.put("/api/repos/nope", json=keep, headers=h).status_code == 404


def test_the_seeded_ai_org_test_command_becomes_the_coders_bash_rule(c):
    """R1 #8: the seeded command is plain text, so the coder may run it (Bash(<cmd>:*))."""
    from app.engineering import pipeline, repos

    with Session(engine()) as db:
        spec = repos.for_task(db, AI_ORG_ID)
    assert f"Bash({spec.test_cmd}:*)" in pipeline.coder_tools(spec)


def test_repo_writes_need_csrf(c):
    client, _ = c
    assert client.post("/api/repos", json=NEW).status_code == 403


def test_task_repo_flows_to_plan_steps_and_detail_shows_the_result(c):
    client, h = c
    bad = client.post("/api/tasks", json={"title": "x", "repo_id": "nope"}, headers=h)
    assert bad.status_code == 422
    r = client.post("/api/tasks", json={"title": "Fix it", "repo_id": AI_ORG_ID}, headers=h)
    assert r.status_code == 201 and r.json()["repo_id"] == AI_ORG_ID
    with Session(engine()) as db:
        code = Task(
            title="code",
            description="",
            assignee="coder",
            actor="t",
            status="completed",
            kind="code",
            repo_id=AI_ORG_ID,
        )
        db.add(code)
        db.flush()
        db.add(
            Run(
                task_id=code.id,
                status="succeeded",
                result={"result": "merged", "merged_commit": "a" * 40},
            )
        )
        db.commit()
        code_id = code.id
    eng = client.get(f"/api/tasks/{code_id}").json()["engineering"]
    assert eng["repo_name"] == "ai-org"
    assert eng["repo_result"] == {
        "result": "merged",
        "pr_url": None,
        "commit": "a" * 40,
        "error": None,
    }
    with Session(engine()) as db:
        db.add(
            Run(
                task_id=code_id,
                status="succeeded",
                result={"result": "pr", "pr_url": "javascript:alert(1)", "pushed_commit": "b"},
            )
        )
        db.commit()
    got = client.get(f"/api/tasks/{code_id}").json()["engineering"]["repo_result"]
    assert got["result"] == "pr" and got["pr_url"] is None  # only https links are shown


def test_plan_steps_inherit_the_request_repo():
    """planning.create passes the request's repo_id to every step (source check: one call site)."""
    src = (Path(__file__).resolve().parents[2] / "app" / "org" / "planning.py").read_text()
    assert "repo_id=task.repo_id" in src


def test_parse_today_tasks_md():
    slices = importer.parse(TASKS_MD.read_text())
    ids = [s.id for s in slices]
    assert ids == ["S22", "S23"]  # S21 is in progress, done slices and P* backlog are not open
    s22, s23 = slices
    assert s22.title == "Context engineering" and s22.depends == ("S21",)
    assert s23.depends == ("S22",) and "### " not in s23.body and "## Build runner" not in s23.body


def test_import_slices_creates_drafts_with_deps_and_is_idempotent(c, capsys):
    assert ctl.main(["import-slices", "--file", str(TASKS_MD)]) == 0
    out = capsys.readouterr().out
    assert "created 2 (draft): S22 S23" in out and "S23<-S22" in out
    with Session(engine()) as db:
        rows = {
            t.title.split(":")[0]: t
            for t in db.scalars(select(Task).where(Task.repo_id == AI_ORG_ID))
        }
        assert set(rows) == {"S22", "S23"}
        for t in rows.values():
            assert (t.kind, t.assignee, t.status) == (
                "engineering",
                "engineering-director",
                "draft",
            )
        deps = list(db.scalars(select(TaskDependency)))
        assert [(d.task_id, d.depends_on_id) for d in deps] == [(rows["S23"].id, rows["S22"].id)]
    assert ctl.main(["import-slices", "--file", str(TASKS_MD)]) == 0
    assert "created 0" in capsys.readouterr().out
    with Session(engine()) as db:
        assert len(list(db.scalars(select(Task).where(Task.repo_id == AI_ORG_ID)))) == 2


def test_import_ready_and_partial_rerun_links_to_existing(c, tmp_path):
    md = tmp_path / "T.md"
    md.write_text(
        "## Phase\n### S30: One `[ ]`\nTier T1 · Depends S29\n- [ ] a\n"
        "### S31: Two `[ ]`\nTier T1 · Depends S30, S21\n### S32: Done `[x]`\nDepends S31\n"
    )
    with Session(engine()) as db:
        rep = importer.import_file(db, md, actor="t", ready=True)
        assert rep.created == ["S30", "S31"] and rep.dependencies == [("S31", "S30")]
        assert {t.status for t in db.scalars(select(Task).where(Task.repo_id == AI_ORG_ID))} == {
            "ready"
        }
    md.write_text(md.read_text() + "### S33: Three `[ ]`\nDepends S31\n")
    with Session(engine()) as db:
        rep = importer.import_file(db, md, actor="t")
        assert rep.created == ["S33"] and rep.skipped == ["S30", "S31"]
        assert rep.dependencies == [("S33", "S31")]


def test_a_dependency_on_an_open_slice_outside_the_org_holds_the_task(c, tmp_path, capsys):
    """R1 #3: a dependency on a `[~]`/`[-]` slice (not imported) is never dropped silently: the
    task stays a draft even with --ready and the report names it; a done slice is satisfied."""
    md = tmp_path / "T.md"
    md.write_text(
        "### S40: Busy `[~]`\nDepends S39\n### S41: Next `[ ]`\nDepends S40, S38\n"
        "### S38: Old `[x]`\n### S42: Free `[ ]`\nDepends S38\n"
    )
    assert ctl.main(["import-slices", "--file", str(md), "--ready"]) == 0
    out = capsys.readouterr().out
    assert "held as draft: S41 (waits for S40)" in out
    with Session(engine()) as db:
        got = {
            t.title.split(":")[0]: t.status
            for t in db.scalars(select(Task).where(Task.repo_id == AI_ORG_ID))
        }
    assert got == {"S41": "draft", "S42": "ready"}


def test_import_refuses_without_ai_org(c, capsys):
    with Session(engine()) as db:
        db.get(Repo, AI_ORG_ID).enabled = False
        db.commit()
    assert ctl.main(["import-slices", "--file", str(TASKS_MD)]) == 1
    assert "import failed" in capsys.readouterr().out
    assert ctl.main(["import-slices", "--file", "/nonexistent/T.md"]) == 1
