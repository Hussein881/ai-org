"""S21 / D-055: ai-org deploys itself after a local merge. Real git (bare cache, live tree), the
real database; every docker/uv/sudo command goes through a fake runner. The rollback test forces
the health check to fail after the live tree was fast-forwarded."""

import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import tasks
from app.db.models import Alert, AppSetting, AuditLog, Event, Repo, Task
from app.db.session import engine
from app.engineering import repos, workspace
from app.ops import deploy
from app.org import org_settings
from app.org.org_settings import Autonomy
from app.org.seed import seed_roles

STAMP = "20261216T000000Z"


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
def org(client, monkeypatch, tmp_path):
    """The seeded ai-org repo pointed at a local remote; its bare cache; a live tree on main."""
    monkeypatch.setenv("AIORG_WORKSPACES_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("AIORG_BACKUP_DIR", str(tmp_path / "backups"))
    with Session(engine()) as db:
        seed_roles(db, "roles")
    work = tmp_path / "work"
    shutil.copytree(get_settings().toy_repo_seed, work)
    g(work, "init", "-q", "-b", "main")
    g(work, "add", "-A")
    g(work, "commit", "-q", "-m", "init")
    remote = tmp_path / "remote.git"
    g(tmp_path, "clone", "-q", "--bare", str(work), str(remote))
    live = tmp_path / "live"
    g(tmp_path, "clone", "-q", str(remote), str(live))
    with Session(engine()) as db:
        db.merge(
            Repo(
                id=deploy.AI_ORG_ID,
                name="ai-org",
                remote_url=str(remote),
                default_branch="main",
                test_cmd="true",
                merge_mode="local-merge",
                deploy_hook=True,
                enabled=True,
            )
        )
        db.commit()
        spec = repos.for_task(db, deploy.AI_ORG_ID)
    bare = workspace.ensure_bare(get_settings(), spec)
    return {"live": live, "bare": bare, "work": work, "spec": spec, "client": client}


def merge_commit(o):
    """A new commit on the bare's main, as `merge_local` leaves it."""
    w = o["work"]
    n = len(list(w.glob("NEW*.md")))
    (w / f"NEW{n}.md").write_text("new\n")
    g(w, "add", "-A")
    g(w, "commit", "-q", "-m", "merged task")
    g(w, "push", "-q", str(o["bare"]), "main:main")
    return g(w, "rev-parse", "HEAD")


class FakeRunner:
    """docker/uv/sudo are faked; git runs for real (the live tree really moves)."""

    def __init__(self, fail=()):
        self.fail, self.calls, self.stdin = set(fail), [], {}

    def __call__(self, argv, cwd, timeout, stdin=None):
        name = self.name(argv)
        self.calls.append(name)
        if stdin is not None:
            self.stdin[name] = stdin
        if name in self.fail:
            return 1, "forced failure\n"
        if argv[0] == "git":
            r = subprocess.run(argv, cwd=cwd, capture_output=True, env=workspace._env())  # noqa: S603
            return r.returncode, (r.stdout + r.stderr).decode()
        if name == "backup":
            return 0, f"backup {STAMP}: 10 bytes, 3 rows\npruned: nothing\n"
        if name == "rehearsal":
            return 0, '{"step": "rollback"}\nREHEARSAL OK\n'
        return 0, ""

    @staticmethod
    def name(argv):
        joined = " ".join(argv)
        for key, needle in (
            ("backup", "app.ops.backup run"),
            ("rehearsal", "app.ops.rehearse"),
            ("restart", "systemctl restart aiorg-worker.service"),
            ("build", "docker build"),
            ("health", "exec -T api python"),
            ("compose_up", "compose up"),
            ("stop_api", "compose stop api"),
            ("drop_db", "drop database aiorg"),
            ("restore_db", "pg_restore"),
            ("tag_pre", ":pre-deploy" if argv[-1].endswith(":pre-deploy") else "\0"),
            ("tag_old", "pre-deploy ai-org-api"),
            ("tag_new", "docker tag aiorg-deploy:"),
            ("ff", "merge --ff-only"),
            ("reset", "reset -q --hard"),
        ):
            if needle in joined:
                return key
        return argv[0] + ":" + argv[1]


def set_running(commit="x"):
    with Session(engine()) as db:
        deploy._save(
            db, {"state": "running", "commit": commit, "started_at": "2026-12-16T00:00:00+00:00"}
        )
        db.commit()


def running_task():
    with Session(engine()) as db:
        t = tasks.create_task(db, title="w", description="", assignee="ceo", actor="f", kind="work")
        tid = t.id
        db.get(Task, tid).status = "running"
        db.commit()
    return tid


def state():
    with Session(engine()) as db:
        return deploy.load(db)


def alerts(kind):
    with Session(engine()) as db:
        return list(db.scalars(select(Alert).where(Alert.kind == kind)))


def run(o, runner):
    return deploy.run(engine(), get_settings(), runner, live=o["live"], settle_s=0)


def test_success_backs_up_rehearses_fast_forwards_checks_health_and_restarts(org):
    old = g(org["live"], "rev-parse", "HEAD")
    target = merge_commit(org)
    set_running(target)
    r = FakeRunner()
    assert run(org, r) == "deployed"
    assert r.calls[:3] == ["backup", "tag_pre", "git:clone"]
    order = ["build", "rehearsal", "git:fetch", "ff", "tag_new", "compose_up", "health", "restart"]
    assert [c for c in r.calls if c in order] == order
    assert g(org["live"], "rev-parse", "HEAD") == target != old
    s = state()
    assert s["state"] == "deployed" and s["last"]["deployed_commit"] == target
    assert not alerts("deploy_failed")
    with Session(engine()) as db:
        assert db.scalar(select(Event).where(Event.kind == "deploy.deployed"))
        assert not deploy.blocks_dispatch(db)


def test_a_failing_health_check_rolls_back_tree_data_and_image(org):
    old = g(org["live"], "rev-parse", "HEAD")
    set_running(merge_commit(org))
    r = FakeRunner()
    first = {"done": False}
    real = r.__call__

    leak = "sk-ant-api03-" + "Z" * 24

    def health_fails_once(argv, cwd, timeout, stdin=None):
        if r.name(argv) == "health" and not first["done"]:
            first["done"] = True
            r.calls.append("health")
            return 1, f"unhealthy: Authorization uses {leak}\n"
        return real(argv, cwd, timeout, stdin)

    assert deploy.run(engine(), get_settings(), health_fails_once, org["live"], 0) == "rolled_back"
    # R1 #4: the broken merge leaves the bare's main, so the next deploy cannot ship it again
    assert g(org["bare"], "rev-parse", "refs/heads/main") == old
    # R1 #6: a step's output is redacted before it reaches the note, events, audit and alert
    with Session(engine()) as db:
        stored = [str(state())] + [str(a.body) + a.title for a in alerts("deploy_failed")]
        stored += [str(e.payload) for e in db.scalars(select(Event))]
        stored += [str(a.detail) for a in db.scalars(select(AuditLog))]
    assert not any(leak in x for x in stored)
    tail = ["stop_api", "reset", "drop_db", "restore_db", "tag_old", "compose_up", "health"]
    i = r.calls.index("stop_api")
    assert r.calls[i : i + len(tail)] == tail and r.calls[-1] == "restart"
    assert r.stdin["restore_db"] == Path(get_settings().backup_dir) / STAMP / "db.dump"
    assert g(org["live"], "rev-parse", "HEAD") == old  # the tree is back on the old commit
    s = state()
    assert s["state"] == "rolled_back" and s["last"]["touched_live"] is True
    assert "health_check failed" in s["last"]["note"]
    (a,) = alerts("deploy_failed")
    assert a.severity == "warning" and a.action_needed


def test_a_failed_rollback_raises_a_critical_alert(org):
    set_running(merge_commit(org))
    r = FakeRunner(fail={"health", "restore_db"})
    assert run(org, r) == "failed"
    (a,) = alerts("deploy_failed")
    assert a.severity == "critical" and "ROLLBACK FAILED" in state()["last"]["note"]
    assert r.calls[-1] == "restart"


def test_a_failed_rehearsal_touches_nothing_live(org):
    old = g(org["live"], "rev-parse", "HEAD")
    set_running(merge_commit(org))
    r = FakeRunner(fail={"rehearsal"})
    assert run(org, r) == "failed"
    assert not {"ff", "tag_new", "compose_up", "restart"} & set(r.calls)
    assert g(org["live"], "rev-parse", "HEAD") == old
    (a,) = alerts("deploy_failed")
    assert a.severity == "warning" and state()["last"]["touched_live"] is False


def test_a_task_that_slips_in_puts_the_deploy_back_to_requested(org):
    set_running(merge_commit(org))
    running_task()
    r = FakeRunner()
    assert run(org, r) == "requested"
    assert "ff" not in r.calls and state()["state"] == "requested"


class Spawned:
    def __init__(self):
        self.n = 0

    def __call__(self, settings):
        self.n += 1
        return FakeProc()


class FakeProc:
    code = None

    def poll(self):
        return self.code


def tick(o, proc=None, start=None):
    with Session(engine()) as db:
        return deploy.tick(db, get_settings(), proc, live=o["live"], start=start or Spawned())


def request(commit="abc"):
    with Session(engine()) as db:
        deploy.request(db, "t1", commit)
        db.commit()


def test_tick_waits_for_tasks_auto_deploy_and_a_clean_live_tree_then_starts(org):
    request()
    start = Spawned()
    tid = running_task()
    assert tick(org, start=start) is None and start.n == 0
    assert state()["waiting"] == "waiting for running tasks to finish"
    with Session(engine()) as db:
        db.get(Task, tid).status = "completed"
        org_settings.put_autonomy(db, Autonomy(level="headless", auto_deploy=False), "founder")
    assert tick(org, start=start) is None and start.n == 0
    assert "auto-deploy is off" in state()["waiting"]
    with Session(engine()) as db:
        org_settings.put_autonomy(db, Autonomy(level="headless"), "founder")
    g(org["live"], "checkout", "-q", "-b", "slice/x")  # a session is working in the live tree
    assert tick(org, start=start) is None and start.n == 0
    assert "not main" in state()["waiting"] and len(alerts("deploy_waiting")) == 1
    tick(org, start=start)
    assert len(alerts("deploy_waiting")) == 1  # not repeated every minute
    g(org["live"], "checkout", "-q", "main")
    proc = tick(org, start=start)
    assert proc is not None and start.n == 1 and state()["state"] == "running"
    with Session(engine()) as db:
        assert deploy.blocks_dispatch(db)
    assert tick(org, proc=proc, start=start) is proc and start.n == 1  # still running


def test_supervisor_dispatches_nothing_while_a_deploy_runs(org):
    from tests.integration.test_worker import supervisor

    with Session(engine()) as db:
        tasks.create_task(db, title="w", description="", assignee="ceo", actor="f", kind="work")
    sup, _ = supervisor()
    with Session(engine()) as db:
        assert len(sup.ready_to_dispatch(db)) == 1
    set_running()
    with Session(engine()) as db:
        assert sup.ready_to_dispatch(db) == []


def test_a_deploy_process_that_died_is_recorded_failed_and_critical(org):
    set_running()
    assert tick(org, proc=None) is None
    assert state()["state"] == "failed"
    (a,) = alerts("deploy_failed")
    assert a.severity == "critical"
    dead = FakeProc()
    dead.code = 3
    request()
    set_running()
    tick(org, proc=dead)
    assert "exit code 3" in state()["last"]["note"]


def test_after_a_failed_deploy_new_requests_wait_until_the_founder_saves_autonomy(org):
    set_running(merge_commit(org))
    run(org, FakeRunner(fail={"rehearsal"}))
    request()
    start = Spawned()
    assert tick(org, start=start) is None and start.n == 0
    assert "held" in state()["waiting"]
    with Session(engine()) as db:
        org_settings.put_autonomy(db, Autonomy(level="headless"), "founder")
    assert tick(org, start=start) is not None and start.n == 1


def test_a_merge_during_a_deploy_requests_the_next_one(org):
    target = merge_commit(org)
    set_running(target)
    request("later")
    assert run(org, FakeRunner()) == "deployed"
    s = state()
    assert s["state"] == "requested" and s["commit"] == "later"
    assert s["last"]["deployed_commit"] == target


def test_only_the_recorded_commit_deploys_never_a_later_tip_or_a_stray_commit(org):
    first = merge_commit(org)
    later = merge_commit(org)  # the bare's tip moved past the recorded commit
    set_running(first)
    assert run(org, FakeRunner()) == "deployed"
    assert g(org["live"], "rev-parse", "HEAD") == first != later
    w = org["work"]
    g(w, "checkout", "-q", "-b", "side")
    (w / "SIDE.md").write_text("side\n")
    g(w, "add", "-A")
    g(w, "commit", "-q", "-m", "side")
    g(w, "push", "-q", str(org["bare"]), "side:side")  # in the bare, but not on main
    for bad in (g(w, "rev-parse", "HEAD"), "x"):
        set_running(bad)
        r = FakeRunner()
        assert run(org, r) == "failed" and "backup" not in r.calls
    assert g(org["live"], "rev-parse", "HEAD") == first


def test_an_invalid_stored_autonomy_turns_auto_deploy_off(org):
    with Session(engine()) as db:
        db.merge(AppSetting(key="autonomy", value={"level": "nope"}, actor="x"))
        db.commit()
        assert org_settings.autonomy(db).auto_deploy is False


def test_autonomy_api_keeps_auto_deploy_unless_sent_and_health_shows_the_deploy(org):
    from tests.integration.test_api import _csrf

    c = org["client"]
    h = _csrf(c)
    assert c.get("/api/settings/autonomy").json()["auto_deploy"] is True  # D-055 default
    off = {"level": "headless", "auto_deploy": False}
    r = c.put("/api/settings/autonomy", json=off, headers=h)
    assert r.status_code == 200 and r.json()["auto_deploy"] is False
    r = c.put("/api/settings/autonomy", json={"level": "risk_gated"}, headers=h)  # older page
    assert r.json()["auto_deploy"] is False and r.json()["level"] == "risk_gated"
    bad = {"level": "headless", "auto_deploy": "maybe"}
    assert c.put("/api/settings/autonomy", json=bad, headers=h).status_code == 422
    extra = {"level": "headless", "deploy_now": True}
    assert c.put("/api/settings/autonomy", json=extra, headers=h).status_code == 422
    assert c.get("/api/system/health").json()["deploy"] is None
    set_running(merge_commit(org))
    run(org, FakeRunner(fail={"rehearsal"}))
    d = c.get("/api/system/health").json()["deploy"]
    assert d["state"] == "failed" and d["last_state"] == "failed"
    assert "rehearsal failed" in d["last_note"] and d["last_finished_at"]
    assert d["held"] is True  # new deploys wait for the founder's save
    c.put("/api/settings/autonomy", json={"level": "headless"}, headers=h)
    assert c.get("/api/system/health").json()["deploy"]["held"] is False
    with Session(engine()) as db:  # an odd stored finish time never breaks the page
        cur = deploy.load(db)
        cur["last"]["finished_at"] = "not a time"
        db.merge(AppSetting(key=deploy.KEY, value=cur, actor="x"))
        db.commit()
    assert c.get("/api/system/health").json()["deploy"]["held"] is False
