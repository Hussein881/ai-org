"""S18: live tool steps reach the event log, the Activity feed filters and pages, the Org page's
role states (working / waiting reasons / nested sub-steps), the task timeline and the build runs."""

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Approval, BuildRun, Event, ModelUsage, Run, Task
from app.db.session import engine
from app.gateway.providers.fake import FakeProvider
from app.gateway.router import Gateway, TaskRef
from app.gateway.steps import Step
from app.gateway.types import PromptPart, ProviderRequest, ProviderResponse, utcnow
from app.ops import build_log
from app.ops.tick import OpsState
from app.org.seed import seed_roles
from app.policy.model_policy import load_model_policy
from tests.integration.test_api import login

POLICY = load_model_policy("config/model_policy.yaml")


@pytest.fixture
def api(client):
    with Session(engine()) as db:
        seed_roles(db, "roles")
    assert login(client).status_code == 200
    return client


def mk_task(db, title="T", assignee="ceo", status="running", **kw) -> Task:
    t = Task(title=title, assignee=assignee, actor="f@x.io", status=status, **kw)
    db.add(t)
    db.flush()
    return t


def mk_run(db, task: Task, status="running", **kw) -> Run:
    r = Run(task_id=task.id, status=status, **kw)
    db.add(r)
    db.flush()
    return r


def ev(db, kind, task=None, run=None, actor="ceo", payload=None) -> Event:
    e = Event(
        kind=kind,
        actor=actor,
        task_id=task.id if task else None,
        run_id=run.id if run else None,
        payload=payload or {},
    )
    db.add(e)
    db.flush()
    return e


# ---------- the gateway writes run.step ----------
class Streaming(FakeProvider):
    """A CLI that streams tool steps, then answers."""

    supports_workspace = True

    def __init__(self, name: str, steps: list[Step]) -> None:
        super().__init__(name)
        self.steps = steps

    def call(self, req: ProviderRequest) -> ProviderResponse:
        for s in self.steps:
            assert req.on_step is not None
            req.on_step(s)
        return ProviderResponse("ok", 3, 2)


def test_gateway_records_run_steps_for_the_task_and_run(db_url):
    with Session(engine()) as db:
        seed_roles(db, "roles")
        t = mk_task(db)
        r = mk_run(db, t)
        db.commit()
        task_id, run_id = t.id, r.id
    steps = [Step("Edit", "app/x.py", 120, True), Step("Bash", "pytest -q", 4100, False)]
    provs = {"claude_cli": Streaming("claude_cli", steps), "codex_cli": FakeProvider("codex_cli")}
    gw = Gateway(sessionmaker(engine()), POLICY, provs, utcnow, lambda: False)
    gw.complete(
        "ceo", TaskRef(task_id, run_id), [PromptPart("task", "x", "public")], None, "public",
        purpose="ack",
    )  # fmt: skip
    with Session(engine()) as db:
        rows = list(db.scalars(select(Event).where(Event.kind == "run.step").order_by(Event.seq)))
    assert rows and all(e.task_id == task_id and e.run_id == run_id for e in rows)
    assert all(e.actor == "ceo" and e.data_class == "founder_private" for e in rows)
    got = [s for e in rows for s in e.payload["steps"]]
    assert [(s["tool"], s["target"], s["ms"], s["ok"]) for s in got] == [
        ("Edit", "app/x.py", 120, True),
        ("Bash", "pytest -q", 4100, False),
    ]
    assert rows[0].payload["role"] == "ceo" and rows[0].payload["provider"] == "claude_cli"
    assert len(rows) <= 2  # at most one event per second: the first, then what waited


def test_a_failing_event_write_never_fails_the_call(db_url, monkeypatch):
    with Session(engine()) as db:
        seed_roles(db, "roles")
        db.commit()
    provs = {
        "claude_cli": Streaming("claude_cli", [Step("Read", "a.py", 1, True)]),
        "codex_cli": FakeProvider("codex_cli"),
    }
    gw = Gateway(sessionmaker(engine()), POLICY, provs, utcnow, lambda: False)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.gateway.router.tasks.emit", boom)
    res = gw.complete(
        "ceo", None, [PromptPart("task", "x", "public")], None, "public", purpose="ack"
    )
    assert res.text == "ok"


# ---------- /api/activity ----------
def test_activity_filters_and_pages(api):
    with Session(engine()) as db:
        a, b = mk_task(db, "Alpha", "ceo"), mk_task(db, "Beta", "engineering-director")
        ra = mk_run(db, a)
        ev(db, "run.started", a, ra, "echo-worker")
        ev(db, "run.step", a, ra, "coding-workers", {"role": "coding-workers", "steps": []})
        ev(db, "run.failed", b, None, "echo-worker", {"reason": "x"})
        ev(db, "gateway.queued", b, None, "echo-worker")
        ev(db, "briefing.written", None, None, "chief-of-staff")
        db.commit()
        a_id = a.id
    r = api.get("/api/activity")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["kind"] for i in items][:5] == [
        "briefing.written", "gateway.queued", "run.failed", "run.step", "run.started",
    ]  # fmt: skip
    seqs = [i["seq"] for i in items]
    assert seqs == sorted(seqs, reverse=True)
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["run.failed"]["severity"] == "error"
    assert by_kind["gateway.queued"]["severity"] == "warn"
    assert by_kind["run.started"]["severity"] == "info"
    assert by_kind["run.failed"]["task_title"] == "Beta"
    assert by_kind["run.failed"]["link"].startswith("/tasks/")
    assert by_kind["briefing.written"]["link"] == "/briefings"
    assert by_kind["run.step"]["role"] == "coding-workers"
    assert {"run", "gateway", "briefing"} <= set(r.json()["kinds"])

    def kinds(**q):
        return [i["kind"] for i in api.get("/api/activity", params=q).json()["items"]]

    assert set(kinds(severity="error")) == {"run.failed"}
    assert set(kinds(severity="warn")) == {"gateway.queued"}
    assert "run.failed" not in kinds(severity="info")
    assert set(kinds(task=a_id)) >= {"run.started", "run.step"}
    assert all(k.startswith("run.") for k in kinds(kind="run"))
    assert kinds(kind="run.step") == ["run.step"]
    assert "run.failed" in kinds(role="engineering-director")  # by the task's assignee
    assert "run.step" in kinds(role="coding-workers")  # by the actor
    assert api.get("/api/activity", params={"severity": "loud"}).status_code == 422
    assert api.get("/api/activity", params={"limit": 0}).status_code == 422


def test_activity_paging_walks_every_event_once(api):
    with Session(engine()) as db:
        for i in range(7):
            ev(db, "message", None, None, "ceo", {"i": i})
        db.commit()
    seen: list[int] = []
    before = None
    for _ in range(10):
        q = {"limit": 3, **({"before": before} if before else {})}
        page = api.get("/api/activity", params=q).json()
        seen += [i["seq"] for i in page["items"]]
        before = page["next_before"]
        if before is None:
            break
    assert before is None and len(seen) == len(set(seen))
    with Session(engine()) as db:
        assert len(seen) == db.scalar(select(__import__("sqlalchemy").func.count(Event.seq)))


def test_activity_needs_a_session(client):
    assert client.get("/api/activity").status_code == 401
    assert client.get("/api/activity/builds").status_code == 401


# ---------- /api/roles/activity ----------
def by_slug(api):
    return {a["slug"]: a for a in api.get("/api/roles/activity").json()}


def test_role_is_idle_without_work(api):
    a = by_slug(api)["ceo"]
    assert a["state"] == "idle" and a["task_id"] is None and a["substeps"] == []


def test_working_role_shows_task_step_elapsed_and_nested_substeps(api):
    with Session(engine()) as db:
        eng = mk_task(db, "Build the thing", "engineering-director", kind="engineering")
        er = mk_run(db, eng)
        code = mk_task(db, "Code it", "coding-workers", kind="code", parent_id=eng.id)
        cr = mk_run(db, code)
        ev(db, "run.step", code, cr, "coding-workers", {
            "role": "coding-workers",
            "steps": [{"tool": "Read", "target": "a.py", "ms": 5, "ok": True},
                      {"tool": "Edit", "target": "app/x.py", "ms": 4100, "ok": True}],
        })  # fmt: skip
        db.commit()
        eng_id, code_id, started = eng.id, code.id, er.started_at
    a = by_slug(api)
    d = a["engineering-director"]
    assert (d["state"], d["task_id"], d["task_title"]) == ("working", eng_id, "Build the thing")
    assert d["since"] is not None and d["waiting"] is None
    assert [(s["task_id"], s["label"], s["title"]) for s in d["substeps"]] == [
        (code_id, "coder", "Code it")
    ]
    assert d["substeps"][0]["step"] == "Edit app/x.py (4.1 s, ok)"
    w = a["coding-workers"]
    assert w["state"] == "working" and w["step"] == "Edit app/x.py (4.1 s, ok)"
    assert started is not None
    with Session(engine()) as db:  # tests and QA while the code task verifies
        t = db.get(Task, code_id)
        t.status = "verifying"
        db.commit()
    assert by_slug(api)["engineering-director"]["substeps"][0]["label"] == "tests and QA"


def test_waiting_reasons(api):
    soon = utcnow() + timedelta(minutes=20)
    with Session(engine()) as db:
        mk_task(db, "Needs quota", "ceo", "ready", retry_at=soon, status_reason="waiting_quota")
        mk_task(db, "Needs an answer", "engineering-director", "awaiting_info")
        mk_task(db, "Needs the sandbox", "coding-workers", "ready", status_reason="sandbox down")
        mk_task(db, "Needs a yes", "qa", "awaiting_approval")
        db.commit()
    a = by_slug(api)
    assert (a["ceo"]["state"], a["ceo"]["waiting"]) == ("waiting", "quota")
    assert a["ceo"]["waiting_until"] is not None and a["ceo"]["task_title"] == "Needs quota"
    assert a["engineering-director"]["waiting"] == "question"
    assert a["coding-workers"]["waiting"] == "sandbox"
    assert a["qa"]["waiting"] == "approval"


def test_a_backoff_after_a_provider_error_is_a_retry_not_a_quota_wait(api):
    soon = utcnow() + timedelta(seconds=40)
    with Session(engine()) as db:
        mk_task(db, "Flaky", "ceo", "ready", retry_at=soon, status_reason="retry_transient")
        db.commit()
    a = by_slug(api)["ceo"]
    assert (a["state"], a["waiting"]) == ("waiting", "retry") and a["waiting_until"] is not None


def test_a_ready_task_whose_retry_time_passed_is_not_waiting(api):
    with Session(engine()) as db:
        mk_task(db, "Ready", "ceo", "ready", retry_at=utcnow() - timedelta(minutes=1))
        db.commit()
    assert by_slug(api)["ceo"]["state"] == "idle"


def test_working_wins_over_waiting_and_a_pending_approval_waits_its_requester(api):
    with Session(engine()) as db:
        mk_task(db, "Running", "ceo", "running")
        mk_task(db, "Also asked", "ceo", "awaiting_info")
        db.add(
            Approval(
                kind="decision",
                title="Spend?",
                risk="high",
                requested_by="chief-of-staff",
                status="pending",
            )  # fmt: skip
        )
        db.commit()
    a = by_slug(api)
    assert a["ceo"]["state"] == "working" and a["ceo"]["waiting"] is None
    assert (a["chief-of-staff"]["state"], a["chief-of-staff"]["waiting"]) == ("waiting", "approval")


# ---------- the task timeline ----------
def test_task_detail_has_a_timeline_strip_per_run(api):
    with Session(engine()) as db:
        t = mk_task(db, "Timeline", "ceo", "completed")
        r1 = mk_run(db, t, "failed", attempt=1)
        r2 = mk_run(db, t, "succeeded", attempt=2)
        for run, purpose, latency in ((r1, "work", 900), (r2, "code", 4000), (r2, "review", 1500)):
            db.add(
                ModelUsage(
                    provider="claude_cli",
                    model="sonnet",
                    role="ceo",
                    purpose=purpose,
                    task_id=t.id,
                    run_id=run.id,
                    outcome="ok",
                    input_tokens=10,
                    output_tokens=5,
                    latency_ms=latency,
                    pricing_basis="subscription",
                )  # fmt: skip
            )
        db.commit()
        tid = t.id
    runs = api.get(f"/api/tasks/{tid}").json()["runs"]
    assert [r["attempt"] for r in runs] == [1, 2]
    assert [[s["purpose"] for s in r["segments"]] for r in runs] == [["work"], ["code", "review"]]
    seg = runs[1]["segments"][0]
    assert (seg["latency_ms"], seg["input_tokens"], seg["output_tokens"]) == (4000, 10, 5)


def test_events_carry_the_run_id(api):
    with Session(engine()) as db:
        t = mk_task(db, "x", "ceo")
        r = mk_run(db, t)
        ev(db, "run.started", t, r)
        db.commit()
        rid = r.id
    assert api.get("/api/events").json()[-1]["run_id"] == rid


# ---------- build runs ----------
START = "2026-12-16T01:00:00Z runner: start S18 model=sonnet continuation=0 retries=0\n"
END = "2026-12-16T01:40:00Z runner: end S18 rc=0 status='SLICE_DONE S18'\n"


def sync(db, d: Path, pos=None) -> int:
    n = build_log.sync(db, d, pos or build_log.LogPosition())
    db.commit()
    return n


def test_build_log_lines_become_runs_and_events(db_url, tmp_path):
    (tmp_path / "build-runner.log").write_text(
        "garbage\n" + START + "2026-12-16T01:10:00Z runner: NOTIFY: x | y\n"
    )
    pos = build_log.LogPosition()
    with Session(engine()) as db:
        assert sync(db, tmp_path, pos) == 1
        run = db.scalars(select(BuildRun)).one()
        assert (run.slice_id, run.model, run.finished_at, run.outcome) == (
            "S18",
            "sonnet",
            None,
            "running",
        )
    with (tmp_path / "build-runner.log").open("a") as f:
        f.write(END + "2026-12-16T02:00:00Z runner: end S19 rc=1 status='BLOCKED S19 x'\n")
    with Session(engine()) as db:
        assert sync(db, tmp_path, pos) == 2
        runs = {r.slice_id: r for r in db.scalars(select(BuildRun))}
        assert (runs["S18"].rc, runs["S18"].outcome) == (0, "SLICE_DONE")
        assert runs["S18"].finished_at is not None
        assert (runs["S19"].rc, runs["S19"].outcome) == (1, "BLOCKED")  # its start was never seen
        kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
        assert kinds == ["build.started", "build.finished", "build.finished"]


@pytest.mark.parametrize("slice_id", ["S05b", "P1", "S18"])
def test_build_log_takes_every_kind_of_slice_id(db_url, tmp_path, slice_id):
    (tmp_path / "build-runner.log").write_text(
        f"2026-12-16T01:00:00Z runner: start {slice_id} model=opus continuation=0 retries=0\n"
        f"2026-12-16T01:05:00Z runner: end {slice_id} rc=0 status='SLICE_DONE {slice_id}'\n"
    )
    with Session(engine()) as db:
        assert sync(db, tmp_path) == 2
        assert db.scalars(select(BuildRun)).one().slice_id == slice_id


def test_events_run_id_index_matches_the_migration(db_url):
    from sqlalchemy import inspect

    names = {i["name"] for i in inspect(engine()).get_indexes("events")}
    assert "ix_events_run_id" in names
    assert "ix_events_run_id" in {i.name for i in Event.__table__.indexes}


def test_build_log_is_idempotent_when_read_again(db_url, tmp_path):
    (tmp_path / "build-runner.log").write_text(START + END)
    with Session(engine()) as db:
        assert sync(db, tmp_path) == 2
    with Session(engine()) as db:  # a restarted worker has no position
        assert sync(db, tmp_path) == 0
        assert db.scalars(select(BuildRun)).all().__len__() == 1
        assert db.scalars(select(Event)).all().__len__() == 2


def test_build_log_waits_for_a_half_written_line_and_survives_rotation(db_url, tmp_path):
    log = tmp_path / "build-runner.log"
    log.write_text(START[:30])  # cut mid-line
    pos = build_log.LogPosition()
    with Session(engine()) as db:
        assert sync(db, tmp_path, pos) == 0
    log.write_text(START)  # the whole line (and a shorter-than-offset or new file)
    with Session(engine()) as db:
        assert sync(db, tmp_path, pos) == 1
    log.unlink()
    with Session(engine()) as db:
        assert sync(db, tmp_path, pos) == 0  # no file: nothing, no error


def test_ops_tick_reads_the_build_log_and_survives_a_missing_file(db_url, tmp_path):
    from app.config import Settings
    from app.ops.tick import tick

    (tmp_path / "build-runner.log").write_text(START)
    settings = Settings(log_dir=str(tmp_path), backup_dir=str(tmp_path / "b"))
    state = OpsState()
    tick(engine(), settings, state)
    with Session(engine()) as db:
        assert db.scalars(select(BuildRun)).one().slice_id == "S18"
    (tmp_path / "build-runner.log").unlink()
    tick(engine(), settings, state)  # must not raise or alert


def test_builds_endpoint_lists_latest_first(api):
    with Session(engine()) as db:
        t0 = utcnow()
        db.add(
            BuildRun(
                slice_id="S17",
                model="opus",
                started_at=t0 - timedelta(hours=2),
                outcome="SLICE_DONE",
                rc=0,
            )
        )
        db.add(BuildRun(slice_id="S18", model="sonnet", started_at=t0 - timedelta(hours=1)))
        db.commit()
    rows = api.get("/api/activity/builds").json()
    assert [r["slice_id"] for r in rows] == ["S18", "S17"]
    assert rows[0]["finished_at"] is None and rows[0]["outcome"] == "running"
