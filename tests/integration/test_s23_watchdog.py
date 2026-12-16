"""S23 stuck-task watchdog: fake-clock tests (an injected `now`, explicit timestamps)."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import control, effects, tasks
from app.db.models import Alert, Event, ModelUsage, Role, Run, Task
from app.db.session import engine
from app.gateway.types import ProviderResponse, utcnow
from app.ops import watchdog
from app.org.seed import seed_roles
from app.workers import crash, echo
from tests.integration.test_api import _csrf
from tests.integration.test_echo_gateway import gw
from tests.integration.test_worker import make_due, status_of, supervisor

LIMIT = 240  # a CEO `work` task: 2 x 120 s
PRIVATE_TITLE = "codename zebra launch"


def new_task(client, title="hello", data_class="founder_private"):
    _csrf(client)
    with Session(engine()) as s:
        seed_roles(s, "roles")
        return tasks.create_task(
            s,
            title=title,
            description="",
            assignee="ceo",
            actor="f@x.io",
            kind="work",
            data_class=data_class,
        ).id


def claim(tid):
    with Session(engine()) as s:
        claimed = echo.claim_one(s, task_id=tid)
        assert claimed is not None
        return claimed[1].id


def last_activity(tid):
    """The newest sign of life the watchdog sees, read from the database."""
    with Session(engine()) as s:
        runs = list(s.scalars(select(Run).where(Run.task_id == tid, Run.status == "running")))
        return watchdog._last_activity(s, tid, runs)


def sweep(now):
    with Session(engine()) as s:
        return watchdog.sweep(s, get_settings(), now)


def events(tid, kind):
    with Session(engine()) as s:
        return list(s.scalars(select(Event).where(Event.task_id == tid, Event.kind == kind)))


def alerts():
    with Session(engine()) as s:
        return list(s.scalars(select(Alert).where(Alert.kind == "ops.task_stuck")))


def run_row(run_id):
    with Session(engine()) as s:
        return s.get(Run, run_id)


def role_status(slug):
    with Session(engine()) as s:
        return s.scalar(select(Role.status).where(Role.slug == slug))


# ---- the clock -----------------------------------------------------------------
def test_timeouts_per_kind(client):
    with Session(engine()) as s:
        st = get_settings()
        assert watchdog.timeout_s(s, st, "code") == 900  # Budgets coder timeout is the longest
        assert watchdog.timeout_s(s, st, "plan_request") == 300
        assert watchdog.timeout_s(s, st, "board_review") == 300
        assert watchdog.timeout_s(s, st, "work") == 120
        assert watchdog.timeout_s(s, st, "engineering") == 120


def test_just_under_the_limit_is_left_alone_then_requeued(client):
    tid = new_task(client)
    run_id = claim(tid)
    last = last_activity(tid)
    assert sweep(last + timedelta(seconds=LIMIT)) == []
    assert status_of(tid)[0] == "running" and run_row(run_id).status == "running"
    now = last + timedelta(seconds=LIMIT + 1)
    assert sweep(now) == [tid]
    assert status_of(tid) == ("ready", "watchdog_requeue")
    run = run_row(run_id)
    assert run.status == "abandoned" and run.result == {"reason": "watchdog"}
    assert run.finished_at == now
    with Session(engine()) as s:
        assert s.get(Task, tid).retry_at == now + timedelta(seconds=60)
    (ev,) = events(tid, "task.stuck")
    assert (ev.actor, ev.run_id, ev.data_class) == ("operations", run_id, "founder_private")
    assert ev.payload == {"silent_s": LIMIT + 1, "limit_s": LIMIT, "reason": "no activity"}
    assert alerts() == [] and role_status("ceo") == "idle"
    assert sweep(now + timedelta(hours=1)) == []  # ready now: not the watchdog's
    with Session(engine()) as s:  # the 60 s delay holds
        assert echo.claim_one(s, task_id=tid) is None


def test_an_event_resets_the_clock(client):
    tid = new_task(client)
    run_id = claim(tid)
    last = last_activity(tid)
    with Session(engine()) as s:
        s.add(
            Event(
                kind="run.progress",
                actor="x",
                task_id=tid,
                run_id=run_id,
                created_at=last + timedelta(seconds=200),
            )
        )
        s.commit()
    assert sweep(last + timedelta(seconds=LIMIT + 1)) == []
    assert sweep(last + timedelta(seconds=200 + LIMIT)) == []
    assert sweep(last + timedelta(seconds=200 + LIMIT + 1)) == [tid]


def test_a_model_call_resets_the_clock(client):
    tid = new_task(client)
    run_id = claim(tid)
    last = last_activity(tid)
    with Session(engine()) as s:
        s.add(
            ModelUsage(
                provider="claude_cli",
                model="m",
                role="ceo",
                task_id=tid,
                run_id=run_id,
                pricing_basis="subscription",
                cost_usd=Decimal(0),
                created_at=last + timedelta(seconds=100),
                finished_at=last + timedelta(seconds=300),
            )
        )
        s.commit()
    assert sweep(last + timedelta(seconds=300 + LIMIT)) == []
    assert sweep(last + timedelta(seconds=300 + LIMIT + 1)) == [tid]


def _stick(tid, extra=0):
    """Claim the task and let it go silent past the limit; returns (run id, now)."""
    run_id = claim(tid)
    now = last_activity(tid) + timedelta(seconds=LIMIT + 1 + extra)
    assert sweep(now) == [tid]
    return run_id, now


# ---- requeue once, then dead-letter --------------------------------------------
def test_requeue_once_then_dead_letter_with_exactly_one_alert(client):
    tid = new_task(client, PRIVATE_TITLE, data_class="secret")
    _stick(tid)
    make_due(tid)
    run_id, now = _stick(tid)
    assert status_of(tid) == ("failed_execution", "watchdog_stuck")
    run = run_row(run_id)
    assert run.status == "failed" and run.result == {"reason": "watchdog"}
    (ev,) = events(tid, "task.dead_lettered")
    assert ev.data_class == "secret" and ev.payload["reason"] == "stuck again"
    assert set(ev.payload) == {"silent_s", "limit_s", "reason"}
    (alert,) = alerts()
    assert alert.severity == "warning" and alert.action_needed
    assert alert.link == f"/tasks/{tid}" and alert.evidence_kind == "event"
    assert alert.evidence_id == ev.id
    assert "zebra" not in alert.title + alert.body and tasks.SECRET_TITLE in alert.title
    assert role_status("ceo") == "idle"
    for e in events(tid, "task.stuck") + events(tid, "task.dead_lettered"):
        assert "zebra" not in str(e.payload)
    assert sweep(now + timedelta(hours=1)) == []  # dead-lettered: left alone, no second alert
    assert len(alerts()) == 1


def test_founder_retry_grants_one_more_requeue(client):
    tid = new_task(client)
    _stick(tid)
    make_due(tid)
    _stick(tid)
    assert status_of(tid)[0] == "failed_execution"
    with Session(engine()) as s:
        effects.founder_retry(s, s.get(Task, tid), "f@x.io")
    _stick(tid)
    assert status_of(tid)[0] == "ready"
    make_due(tid)
    _stick(tid)
    assert status_of(tid)[0] == "failed_execution"
    assert len(events(tid, "task.stuck")) == 2 and len(alerts()) == 2


# ---- what the watchdog must not touch ------------------------------------------
def test_nothing_happens_during_an_emergency_stop(client):
    tid = new_task(client)
    run_id = claim(tid)
    with Session(engine()) as s:  # the stop's fence committed, its cancel phase has not run
        s.execute(text("update worker_control set stopped = true where id = 1"))
        s.commit()
    far = last_activity(tid) + timedelta(days=1)
    assert sweep(far) == []
    assert status_of(tid)[0] == "running" and run_row(run_id).status == "running"
    assert events(tid, "task.stuck") == [] and alerts() == []


def test_stop_landing_after_the_scan_is_seen_under_the_lock(client):
    tid = new_task(client)
    claim(tid)
    far = last_activity(tid) + timedelta(days=1)
    with Session(engine()) as s:
        s.execute(text("update worker_control set stopped = true where id = 1"))
        s.commit()
        assert watchdog._handle(s, get_settings(), far, tid) is None
    assert status_of(tid)[0] == "running"


def test_unresolved_model_intent_is_dead_lettered_not_resent(client):
    tid = new_task(client)
    run_id = claim(tid)
    with Session(engine()) as s:
        effects.begin(s, tid, run_id, effects.MODEL_ACK)
        s.commit()
    now = last_activity(tid) + timedelta(seconds=LIMIT + 1)
    assert sweep(now) == [tid]
    assert status_of(tid) == ("failed_execution", "watchdog_stuck")
    assert events(tid, "task.stuck") == []
    (ev,) = events(tid, "task.dead_lettered")
    assert ev.payload["reason"] == "model call outcome unknown"
    assert len(alerts()) == 1
    with Session(engine()) as s:  # never superseded by the watchdog: only a founder Retry does
        assert effects.latest(s, tid, effects.MODEL_ACK).status == "intent"


def test_non_running_tasks_are_ignored(client):
    cancelled, closed, ready = new_task(client, "a"), new_task(client, "b"), new_task(client, "c")
    claim(cancelled)
    with Session(engine()) as s:
        control.cancel_task(s, s.get(Task, cancelled), "f@x.io")
    run_b = claim(closed)
    run_c = claim(ready)
    with Session(engine()) as s:  # running with no open run; an open run on a ready task
        s.execute(text("update runs set status = 'succeeded' where id = :r"), {"r": run_b})
        s.execute(text("update tasks set status = 'ready' where id = :t"), {"t": ready})
        s.commit()
    assert sweep(utcnow() + timedelta(days=1)) == []
    assert status_of(cancelled)[0] == "cancelled" and status_of(closed)[0] == "running"
    assert run_row(run_c).status == "running"


# ---- the stale worker thread ---------------------------------------------------
def test_a_verifying_task_is_left_to_orphan_recovery(client):
    tid = new_task(client)
    run_id = claim(tid)
    last = last_activity(tid)
    with Session(engine()) as s:
        s.execute(text("update tasks set status = 'verifying' where id = :t"), {"t": tid})
        s.commit()
    assert sweep(last + timedelta(days=1)) == []
    assert status_of(tid)[0] == "verifying" and run_row(run_id).status == "running"
    assert alerts() == []


def test_stale_thread_cannot_complete_after_a_requeue(client, monkeypatch):
    tid = new_task(client)
    g, provs = gw()
    provs["claude_cli"].script = [ProviderResponse("On it.", 1, 1)]
    real_point = crash.point

    def point(name):  # the watchdog fires while the worker is between the call and its write
        if name == "after_effect_done":
            assert sweep(utcnow() + timedelta(seconds=LIMIT + 60)) == [tid]
        real_point(name)

    monkeypatch.setattr(crash, "point", point)
    with Session(engine()) as s:
        task, run = echo.claim_one(s, task_id=tid)
        run_id = run.id
        echo.finish(s, task, run, g)
    assert status_of(tid)[0] == "ready"
    assert events(tid, "run.output") == [] and events(tid, "run.finished") == []
    assert run_row(run_id).status == "abandoned"
    monkeypatch.setattr(crash, "point", real_point)
    make_due(tid)
    with Session(engine()) as s:  # the saved reply is replayed: no second model call
        task, run = echo.claim_one(s, task_id=tid)
        echo.finish(s, task, run, g)
    assert status_of(tid)[0] == "completed" and len(provs["claude_cli"].calls) == 1


def test_stale_thread_cannot_complete_after_a_dead_letter_during_the_call(client):
    tid = new_task(client)
    g, provs = gw()
    provs["claude_cli"].script = [ProviderResponse("On it.", 1, 1)]
    acted = []
    provs["claude_cli"].on_call = lambda: acted.extend(
        sweep(utcnow() + timedelta(seconds=LIMIT + 60))
    )
    with Session(engine()) as s:
        task, run = echo.claim_one(s, task_id=tid)
        run_id = run.id
        echo.finish(s, task, run, g)
    assert acted == [tid]  # an intent was open: straight to the dead-letter list
    assert status_of(tid) == ("failed_execution", "watchdog_stuck")
    assert events(tid, "run.output") == [] and events(tid, "run.finished") == []
    assert run_row(run_id).status == "failed" and len(alerts()) == 1
    assert role_status("ceo") == "idle"


def test_qa_card_is_freed_for_a_code_task(client):
    tid = new_task(client)
    with Session(engine()) as s:
        s.execute(text("update tasks set kind = 'code' where id = :t"), {"t": tid})
        s.commit()
    claim(tid)
    with Session(engine()) as s:
        tasks.set_role_status(s, "qa", "working", tid)
        s.commit()
    assert role_status("qa") == "working"
    now = last_activity(tid) + timedelta(seconds=2 * 900 + 1)
    assert sweep(now - timedelta(seconds=2)) == []  # the code limit, not the default one
    assert sweep(now) == [tid]
    assert role_status("qa") == "idle"


# ---- a thread that never returns -----------------------------------------------
def test_hung_and_supervisor_health(client):
    tid = new_task(client)
    run_id, now = _stick(tid)
    with Session(engine()) as s:
        held = {tid: 3600.0}  # this thread has had the task since before the watchdog closed it
        assert watchdog.hung(s, held, now + timedelta(seconds=120)) == []
        assert watchdog.hung(s, held, now + timedelta(seconds=121)) == [tid]
        assert watchdog.hung(s, {}, now + timedelta(seconds=121)) == []
        # a thread that started after the close (dispatched again, not yet claimed) is not stuck
        assert watchdog.hung(s, {tid: 0.5}, now + timedelta(seconds=121)) == []
    other = new_task(client, "other")  # a normal abandoned run is not the watchdog's
    other_run = claim(other)
    with Session(engine()) as s:
        s.execute(
            text("update runs set status = 'abandoned', finished_at = :t where id = :r"),
            {"t": now - timedelta(hours=1), "r": other_run},
        )
        s.commit()
        assert watchdog.hung(s, {other: 9999.0}, now + timedelta(hours=1)) == []
    sup, _ = supervisor()
    sup.active[tid] = 0
    with Session(engine()) as s:
        assert sup.health(s) == ""  # closed by the watchdog just now (finished_at in the future)
        s.execute(
            text("update runs set finished_at = :t where id = :r"),
            {"t": utcnow() - timedelta(seconds=200), "r": run_id},
        )
        s.commit()
        assert "stuck after the watchdog" in sup.health(s)
