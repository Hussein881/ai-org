"""S15 (D-053): an approved plan's non-CEO steps do real work through the gateway; chat can cite
backup, restore-test, health and worker records; stats-only claims keep the model's own words and
never repeat. Providers are fakes; the gateway, policy and data-class floor are the real ones."""

import json
import re
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core import control, tasks
from app.db.models import Event, Plan, Role, RoleVersion, Run, Task, WorkerStatus
from app.db.session import engine
from app.gateway.router import Gateway
from app.gateway.types import ProviderError, ProviderResponse, RateLimited, utcnow
from app.ops import health
from app.org import chat
from app.org.seed import seed_roles
from app.workers import echo
from tests.integration.test_briefing import fakes
from tests.integration.test_chat import reply_json, say
from tests.integration.test_echo_gateway import gw
from tests.integration.test_gateway_router import make_policy
from tests.integration.test_planning import (
    board_json,
    card,
    children,
    founder_releases,
    org,  # noqa: F401  (fixture)
    plan_json,
    request_task,
    run_next,
    scripted,
)


@pytest.fixture
def cdb(db_url):
    with Session(engine()) as s:
        seed_roles(s, "roles")
        yield s


@pytest.fixture
def cprovs():
    return fakes()


@pytest.fixture
def cgw(cprovs, cdb):
    return Gateway(sessionmaker(engine()), make_policy(), cprovs, utcnow, lambda: False)


# ---- 1. non-CEO work tasks make one real model call -------------------------------------------
def step(assignee="engineering-director", title="Draft the release notes", data_class=None):
    with Session(engine()) as s:
        seed_roles(s, "roles")
        t = tasks.create_task(
            s,
            title=title,
            description="Cover the two new pages.",
            assignee=assignee,
            actor="ceo",
            kind="work",
        )
        if data_class is not None:
            t.data_class = data_class
            s.commit()
        return t.id


def add_role(slug, card=True):
    """A role the seed does not ship (e.g. one an approved department added), with or without a
    card at its current version."""
    with Session(engine()) as s:
        seed_roles(s, "roles")
        r = Role(slug=slug, name=slug.title(), department="research", reports_to="ceo")
        s.add(r)
        s.flush()
        if card:
            s.add(RoleVersion(role_id=r.id, version=1, card={"name": slug, "summary": "Research."}))
        s.commit()


def retarget(tid, slug):
    with Session(engine()) as s:
        s.get(Task, tid).assignee = slug
        s.commit()


def finish_one(g, task_id=None):
    with Session(engine()) as s:
        claimed = echo.claim_one(s, task_id=task_id)
        assert claimed is not None
        echo.finish(s, *claimed, g, g)


def task_view(client, tid):
    from tests.integration.test_api import _csrf

    _csrf(client)
    return client.get(f"/api/tasks/{tid}").json()


def usage_rows(role):
    with Session(engine()) as s:
        return s.execute(
            text("select purpose, provider from model_usage where role = :r"), {"r": role}
        ).all()


def test_non_ceo_step_records_a_real_model_reply_as_its_output(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [
        ProviderResponse("Release notes:\n- New Reports page\n- New Settings page", 30, 20)
    ]
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "completed"
    out = next(e for e in d["events"] if e["kind"] == "run.output")["payload"]
    assert out == {
        "reply": "Release notes:\n- New Reports page\n- New Settings page",
        "provider": "anthropic_api",
        "model": "claude-sonnet-5-5",
        "source": "model",
    }
    assert "echo" not in out
    assert usage_rows("engineering-director") == [("work", "anthropic_api")]
    usage = [e["payload"] for e in d["events"] if e["kind"] == "usage.recorded"]
    assert [(u["role"], u["purpose"], u["outcome"]) for u in usage] == [
        ("engineering-director", "work", "ok")
    ]
    assert len(provs["anthropic_api"].calls) == 1 and provs["claude_cli"].calls == []
    prompt = provs["anthropic_api"].calls[0].prompt
    assert "Draft the release notes" in prompt and "<untrusted_data>" in prompt
    assert "no tools" in prompt.lower()
    with Session(engine()) as s:  # one reply, recorded once; no new task was created
        assert s.scalar(select(Run.result).where(Run.task_id == tid))["reply"].startswith("Release")
        assert len(list(s.scalars(select(Task)))) == 1


def test_ceo_work_task_keeps_its_one_line_ack(client):
    tid = step(assignee="ceo")
    g, provs = gw()
    provs["claude_cli"].script = [ProviderResponse("On it.\nsecond line", 1, 1)]
    finish_one(g)
    out = next(e for e in task_view(client, tid)["events"] if e["kind"] == "run.output")
    assert out["payload"]["reply"] == "On it."
    assert usage_rows("ceo") == [("ack", "claude_cli")]


def test_no_gateway_keeps_the_echo_for_every_role(client):
    tid = step()
    finish_one(None)
    out = next(e for e in task_view(client, tid)["events"] if e["kind"] == "run.output")
    assert out["payload"] == {"echo": "Draft the release notes"}


def test_an_empty_work_reply_is_not_a_finished_step(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderResponse("  \n ", 1, 1)]
    finish_one(g)
    assert task_view(client, tid)["status"] == "failed_qa"
    assert len(provs["anthropic_api"].calls) == 1 and provs["claude_cli"].calls == []


def test_a_long_work_reply_is_capped(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderResponse("x" * 9000, 1, 1)]
    finish_one(g)
    out = next(e for e in task_view(client, tid)["events"] if e["kind"] == "run.output")
    assert len(out["payload"]["reply"]) == echo.WORK_REPLY_CHARS


def test_quota_block_on_a_non_ceo_step_waits_like_the_ceo_path(client):
    tid = step()
    g, provs = gw()
    soon = utcnow() + timedelta(hours=2)
    provs["anthropic_api"].script = [RateLimited(soon)]
    provs["claude_cli"].script = [RateLimited(soon)]
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "ready"
    assert any(e["kind"] == "gateway.queued" for e in d["events"])
    assert not any(e["kind"] == "run.output" for e in d["events"])
    assert client.get("/api/roles/engineering-director").json()["status"] == "idle"
    with Session(engine()) as s:
        assert echo.claim_one(s, task_id=tid) is None  # parked until the quota resets


def test_provider_outage_on_a_non_ceo_step_fails_cleanly(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderError("http_400")]
    provs["claude_cli"].script = [ProviderError("http_400")]
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "failed_execution"
    assert not any(e["kind"] == "run.output" for e in d["events"])
    assert client.get("/api/roles/engineering-director").json()["status"] == "idle"


def test_transient_outage_on_a_non_ceo_step_is_retried_later(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderError("http_503")]
    provs["claude_cli"].script = [ProviderError("http_503")]
    finish_one(g)
    with Session(engine()) as s:
        t = s.get(Task, tid)
        assert t.status == "ready" and t.retry_at is not None and t.retry_at > utcnow()


def test_a_reply_that_may_have_been_sent_is_never_resent(client):
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderError("cli_error")]  # may have reached it
    provs["claude_cli"].script = [ProviderError("cli_error")]
    finish_one(g)
    assert task_view(client, tid)["status"] == "failed_execution"
    assert len(provs["anthropic_api"].calls) == 1 and len(provs["claude_cli"].calls) == 1
    with Session(engine()) as s:
        assert echo.claim_one(s, task_id=tid) is None  # a human decides; nothing resends it


def test_stop_mid_call_on_a_non_ceo_step_cancels(client):
    tid = step()
    g, provs = gw()

    def stop_then_reply(req):
        with Session(engine()) as other:
            control.request_stop(other, "founder", "test stop")
        return ProviderResponse("too late", 1, 1)

    provs["anthropic_api"].script = [stop_then_reply]
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "cancelled"
    assert not any(e["kind"] == "run.output" for e in d["events"])
    assert client.get("/api/roles/engineering-director").json()["status"] == "idle"


def test_founder_private_step_never_reaches_a_free_tier(client):
    """news-scout's route lists free tiers after the API: the founder's words must skip them."""
    add_role("news-scout")
    tid = step(title="Summarize this week's AI news")
    retarget(tid, "news-scout")
    g, provs = gw()
    provs["anthropic_api"].script = [ProviderError("http_400")]
    finish_one(g)
    assert task_view(client, tid)["status"] == "failed_execution"
    assert len(provs["anthropic_api"].calls) == 1
    assert provs["gemini_api"].calls == [] and provs["openrouter_free"].calls == []


def test_a_secret_step_is_never_sent_to_a_model(client):
    tid = step(title="rotate the vault password", data_class="secret")
    g, provs = gw()
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "failed_execution"
    assert sum(len(p.calls) for p in provs.values()) == 0
    assert not any(e["kind"] == "run.output" for e in d["events"])


def test_a_role_without_a_model_route_fails_without_sending(client):
    add_role("tax-analyst")  # e.g. a new department's role before its route is added
    tid = step(title="Estimate the quarterly tax")
    retarget(tid, "tax-analyst")
    g, provs = gw()
    finish_one(g)
    d = task_view(client, tid)
    assert d["status"] == "failed_execution"
    assert sum(len(p.calls) for p in provs.values()) == 0


def test_a_role_without_a_card_keeps_the_echo(client):
    add_role("nobody-role", card=False)
    tid = step(title="Unknown role step")
    retarget(tid, "nobody-role")
    g, provs = gw()
    finish_one(g)
    out = next(e for e in task_view(client, tid)["events"] if e["kind"] == "run.output")
    assert out["payload"] == {"echo": "Unknown role step"}
    assert sum(len(p.calls) for p in provs.values()) == 0


def test_a_work_reply_cannot_create_tasks_or_start_the_pipeline(client):
    """Text only: a reply asking for a pipeline run is stored as text and nothing else happens."""
    tid = step()
    g, provs = gw()
    provs["anthropic_api"].script = [
        ProviderResponse('{"tasks": [{"assignee": "coding-workers", "title": "rm -rf"}]}', 1, 1)
    ]
    finish_one(g)
    with Session(engine()) as s:
        assert [t.id for t in s.scalars(select(Task))] == [tid]
        assert s.get(Task, tid).kind == "work" and s.get(Task, tid).status == "completed"


def test_approved_plan_step_produces_a_real_reply_end_to_end(org):  # noqa: F811
    tid = request_task("Prepare the launch")
    g, provs = scripted(
        plan=plan_json([card("a", title="Write the launch checklist")]), board=board_json("agree")
    )
    run_next(g, tid)
    founder_releases(org, g)
    (a,) = children()
    assert a.kind == "work" and a.assignee == "engineering-director" and a.status == "ready"
    provs["anthropic_api"].script = [ProviderResponse("Checklist:\n1. Freeze\n2. Ship", 9, 9)]
    finish_one(g, a.id)
    with Session(engine()) as s:
        done = s.get(Task, a.id)
        assert done.status == "completed"
        run = s.scalar(select(Run).where(Run.task_id == a.id))
        assert run.result["reply"] == "Checklist:\n1. Freeze\n2. Ship"
        assert run.result["provider"] == "anthropic_api"
        assert s.scalar(select(Plan)).status == "approved"
        # F1 unchanged: the step did not start the Director -> coder -> QA pipeline
        assert not list(s.scalars(select(Task).where(Task.kind.in_(("engineering", "code")))))
    assert ("work", "anthropic_api") in usage_rows("engineering-director")


# ---- 2. chat cites backup / restore / health / worker records -----------------------------------
def ops_event(db, kind, payload, ago):
    ev = Event(kind=kind, actor="worker", payload=payload)
    ev.created_at = utcnow() - ago
    db.add(ev)
    db.commit()
    return ev


def test_snapshot_has_citable_backup_restore_health_and_worker_lines(cdb):
    db = cdb
    snap = chat.snapshot(db, utcnow())
    assert "No backup has been recorded" in snap.by_key["stats:backup"]
    assert "No backup restore test has been recorded" in snap.by_key["stats:restore_test"]
    assert "No health snapshot" in snap.by_key["stats:health"]
    assert "never" in snap.by_key["stats:worker"].lower()
    old = ops_event(
        db,
        "backup.completed",
        {"stamp": "20261213T020000Z", "bytes": 5 << 20, "rows": 812},
        timedelta(days=2),  # older than the chat window: still the last backup
    )
    failed = ops_event(db, "backup.failed", {"reason": "disk full"}, timedelta(hours=3))
    rt = ops_event(
        db,
        "restore_test.completed",
        {"stamp": "20261213T020000Z", "tables": 21, "rows": 812},
        timedelta(days=2),
    )
    health.store(
        db,
        {
            "taken_at": utcnow().isoformat(),
            "disk": {"total_mb": 80000, "free_mb": 51234},
            "memory": {"MemTotal": 7900, "MemAvailable": 4321},
            "backups": {"count": 1, "newest": None, "newest_bytes": 0, "total_bytes": 0},
        },
    )
    db.merge(WorkerStatus(id=1, heartbeat_at=utcnow(), in_flight=0))
    db.commit()
    snap = chat.snapshot(db, utcnow())
    last = snap.by_key[f"event:{failed.id[: chat.REF_LEN]}"]
    assert "last backup" in last.lower() and "failed" in last.lower() and "disk full" in last
    assert f"event:{old.id[: chat.REF_LEN]}" not in snap.by_key  # only the latest backup is listed
    restore = snap.by_key[f"event:{rt.id[: chat.REF_LEN]}"]
    assert "restore test" in restore.lower() and "812" in restore
    assert snap.refs[f"event:{rt.id[: chat.REF_LEN]}"]["kind"] == "event"  # /api/evidence/event/..
    assert "51234" in snap.by_key["stats:health"] and "4321" in snap.by_key["stats:health"]
    assert "alive" in snap.by_key["stats:worker"]
    assert "stats:backup" not in snap.by_key and "stats:restore_test" not in snap.by_key


def test_chat_answers_when_the_last_backup_was_taken_from_a_cited_record(cdb, cgw, cprovs):
    db, chat_gw, chat_provs = cdb, cgw, cprovs
    ev = ops_event(
        db,
        "backup.completed",
        {"stamp": "20261214T020000Z", "bytes": 3 << 20, "rows": 640},
        timedelta(hours=30),
    )
    key = f"event:{ev.id[: chat.REF_LEN]}"
    stamp = chat._when(ev.created_at)
    reply = reply_json(f"The last backup finished at {stamp} with 640 rows.", [key])
    chat_provs["claude_cli"].script = [reply]
    chat_provs["anthropic_api"].script = [reply]
    _, out = say(db, chat_gw, "When was the last backup taken?")
    assert out.source == "model", out.text
    assert stamp in out.text and "640" in out.text
    assert out.refs[0]["kind"] == "event" and out.refs[0]["id"] == ev.id
    prompt = (chat_provs["claude_cli"].calls or chat_provs["anthropic_api"].calls)[0].prompt
    assert key in prompt


def test_a_wrong_backup_time_is_rejected(cdb, cgw, cprovs):
    db, chat_gw, chat_provs = cdb, cgw, cprovs
    ev = ops_event(
        db, "backup.completed", {"stamp": "x", "bytes": 1, "rows": 1}, timedelta(hours=5)
    )
    key = f"event:{ev.id[: chat.REF_LEN]}"
    wrong = chat._when(ev.created_at - timedelta(hours=7))
    bad = reply_json(f"The last backup finished at {wrong}.", [key])
    chat_provs["claude_cli"].script = [bad]
    chat_provs["anthropic_api"].script = [bad]
    _, out = say(db, chat_gw, "When was the last backup taken?")
    assert out.source == "fallback" and wrong not in out.text


# review r1 class: an odd stored payload or snapshot must never break the chat, and the model must
# be told about every source that could not be read
@pytest.mark.parametrize(
    "payload",
    [
        {"stamp": "s", "bytes": None, "rows": 3},
        {"stamp": "s", "bytes": "lots", "rows": None},
        {"bytes": [1], "rows": {"a": 1}},
    ],
)
def test_an_odd_backup_payload_never_breaks_the_snapshot(cdb, payload):
    ev = ops_event(cdb, "backup.completed", payload, timedelta(hours=2))
    rt = ops_event(cdb, "restore_test.completed", payload, timedelta(hours=2))
    snap = chat.snapshot(cdb, utcnow())
    assert "last backup completed" in snap.by_key[f"event:{ev.id[: chat.REF_LEN]}"]
    assert "restore test passed" in snap.by_key[f"event:{rt.id[: chat.REF_LEN]}"]


def test_an_unreadable_health_snapshot_is_told_to_the_model(cdb, cgw, cprovs):
    health.store(cdb, {"taken_at": "not a time", "disk": None})
    cdb.commit()
    snap = chat.snapshot(cdb, utcnow())
    assert "health snapshot: unreadable" in snap.failed
    assert any("could not be read" in x and "health snapshot" in x for x in snap.lines)
    cprovs["claude_cli"].script = [reply_json("Here.", ["stats:window"])]
    _, out = say(cdb, cgw, "When was the last backup taken?")
    assert "health snapshot: unreadable" in out.text  # the answer never hides it either


@pytest.mark.parametrize("value", [["not", "a", "dict"], "text", 7])
def test_a_corrupted_health_row_never_breaks_the_snapshot(cdb, value):
    from app.db.models import AppSetting

    cdb.add(AppSetting(key=health.KEY, value=value, actor="worker"))
    cdb.commit()
    snap = chat.snapshot(cdb, utcnow())
    assert "health snapshot: unreadable" in snap.failed
    assert "stats:worker" in snap.by_key  # the lines after it are still there


def test_without_a_model_the_fallback_shows_health_and_heartbeat(cdb):
    health.store(
        cdb,
        {
            "taken_at": utcnow().isoformat(),
            "disk": {"total_mb": 900, "free_mb": 400},
            "memory": {"MemTotal": 800, "MemAvailable": 300},
        },
    )
    cdb.merge(WorkerStatus(id=1, heartbeat_at=utcnow(), in_flight=0))
    cdb.commit()
    out = chat._fallback(chat.snapshot(cdb, utcnow()), "No model.")
    assert "disk free 400 MB of 900 MB" in out.text and "the worker is alive" in out.text
    assert "Nothing was recorded" not in out.text


def test_without_a_model_the_fallback_still_shows_the_last_backup(cdb):
    ev = ops_event(
        cdb, "backup.completed", {"stamp": "s", "bytes": 2048, "rows": 9}, timedelta(days=3)
    )
    out = chat._fallback(chat.snapshot(cdb, utcnow()), "No model.")
    assert "Last backup completed: Set s, 2 KB, 9 rows" in out.text
    assert "Nothing was recorded" not in out.text
    assert any(r["id"] == ev.id for r in out.refs)


# ---- 3. stats-only claims ---------------------------------------------------------------------
def _snap17():
    return chat.Snapshot(
        [],
        {},
        {
            "stats:window": "Records found in the last day: 17.",
            "stats:backup": "No backup has been recorded yet.",
        },
        [],
        "Task counts by status: ready=1. Total tasks: 1.",
    )


def test_bead4489_claim_set_renders_without_repeated_stat_lines():
    raw = json.dumps(
        {
            "claims": [
                {"text": "I can see 17 records from the last day.", "cites": ["stats:window"]},
                {"text": "No backup record is among them.", "cites": ["stats:window"]},
                {"text": "So I cannot tell when the last backup ran.", "cites": ["stats:window"]},
                {"text": "No backup has been recorded yet.", "cites": ["stats:backup"]},
                {"text": "No backup has been recorded yet.", "cites": ["stats:backup"]},
            ]
        }
    )
    out = chat.verify(raw, _snap17())
    assert not isinstance(out, str), out
    answer = out[0]
    assert answer.count("Records found in the last day") <= 1
    assert answer.count("No backup has been recorded yet.") == 1  # exact duplicate dropped
    assert "I can see 17 records from the last day." in answer  # the model's own words kept
    assert "No backup record is among them." in answer
    assert answer.count("So I cannot tell when the last backup ran.") == 1


def test_stats_only_claims_still_cannot_state_unvouched_facts():
    snap = _snap17()
    for bad in ("I can see 18 records.", "The Payroll Migration task is complete."):
        out = chat.verify(json.dumps({"claims": [{"text": bad, "cites": ["stats:window"]}]}), snap)
        assert not isinstance(out, str)
        assert bad not in out[0] and re.fullmatch(r"Records found in the last day: 17\.", out[0])


def test_repeated_substituted_stat_lines_collapse_to_one():
    raw = json.dumps(
        {"claims": [{"text": f"Payroll {i} done.", "cites": ["stats:window"]} for i in range(4)]}
    )
    out = chat.verify(raw, _snap17())
    assert not isinstance(out, str) and out[0] == "Records found in the last day: 17."


@pytest.mark.parametrize("cites", [["stats:window"], ["stats:window", "stats:backup"]])
def test_stats_only_claim_with_a_wrong_stamp_is_not_kept(cites):
    raw = json.dumps({"claims": [{"text": "Backup ran Dec 14 02:00 UTC.", "cites": cites}]})
    out = chat.verify(raw, _snap17())
    assert not isinstance(out, str) and "Dec 14 02:00 UTC" not in out[0]
