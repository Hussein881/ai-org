"""S16 CLI sign-in watch with a real database: alert thresholds and dedup (fake clock), the gateway
ledger as a failure signal, the tick wiring and the System health API card data."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Alert, Event, ModelUsage, Outbox
from app.db.session import engine
from app.ops import cli_auth, health, tick

from .test_ops import _login, _settings, _snap

T0 = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
BEFORE_BACKUP = datetime(2026, 12, 17, 1, 0, tzinfo=UTC)  # the nightly backup is not due yet


@pytest.fixture
def db(db_url):
    with Session(engine()) as s:
        yield s


def _entry(cli: str = "claude_cli", state: str = "ok", expires: datetime | None = None) -> dict:
    label = cli_auth.CLIS[cli][0]
    days = round((expires - T0).total_seconds() / 86400, 1) if expires else None
    return {
        "cli": cli,
        "label": label,
        "state": state,
        "expires_at": expires.isoformat() if expires else None,
        "days_left": days,
        "reason": f"{label} test reason" if state != "ok" else "",
        "checked_at": T0.isoformat(),
    }


def _alerts(db: Session, prefix: str = "ops.cli_auth") -> list[Alert]:
    return list(
        db.scalars(select(Alert).where(Alert.kind.like(f"{prefix}%")).order_by(Alert.created_at))
    )


def test_expiring_alert_once_then_nothing_more(db):
    soon = T0 + timedelta(hours=60)
    e = [_entry(state="expiring", expires=soon)]
    tick.cli_auth_alerts(db, e, [_entry()], T0)
    db.commit()
    first = _alerts(db)
    assert [a.kind for a in first] == ["ops.cli_auth_expiring"] and first[0].severity == "warning"
    assert "2.5 days left" in first[0].body and first[0].link == "/health"
    # the same state on every later tick: no repeat
    for i in range(1, 30):
        tick.cli_auth_alerts(db, e, e, T0 + timedelta(minutes=i))
    db.commit()
    assert len(_alerts(db)) == 1


def test_failure_alerts_at_once_as_critical_and_queues_ntfy(db):
    tick.cli_auth_alerts(db, [_entry("codex_cli", "failed")], [_entry("codex_cli")], T0)
    db.commit()
    (a,) = _alerts(db)
    assert a.kind == "ops.cli_auth_failed" and a.severity == "critical"
    assert "codex login" in a.body
    channels = set(db.scalars(select(Outbox.channel).where(Outbox.alert_id == a.id)))
    assert "notion" in channels  # ntfy only when configured on this host
    ev = db.scalar(select(Event).where(Event.kind == "health.cli_auth"))
    assert ev is not None and set(ev.payload) == {"cli", "state", "expires_at", "days_left"}


def test_state_changes_each_alert_once(db):
    """ok -> expiring -> failed -> failed -> ok -> failed: four alerts, none for the repeats."""
    seq = [
        _entry(),
        _entry(state="expiring", expires=T0 + timedelta(hours=50)),
        _entry(state="failed"),
        _entry(state="failed"),
        _entry(),
        _entry(state="failed"),
    ]
    prev: list[dict[str, Any]] = []
    for i, e in enumerate(seq):
        tick.cli_auth_alerts(db, [e], prev, T0 + timedelta(minutes=i))
        prev = [e]
    db.commit()
    assert [a.kind for a in _alerts(db)] == [
        "ops.cli_auth_expiring",
        "ops.cli_auth_failed",
        "ops.cli_auth_failed",
    ]


def test_a_moving_expiry_date_is_not_a_state_change(db):
    """A short-lived token that renews every few hours must not warn after every renewal."""
    prev: list[dict[str, Any]] = []
    for hours in range(0, 48, 8):
        e = _entry(state="expiring", expires=T0 + timedelta(hours=hours + 8))
        tick.cli_auth_alerts(db, [e], prev, T0 + timedelta(hours=hours))
        prev = [e]
    db.commit()
    assert len(_alerts(db)) == 1
    # after a real recovery (ok) the next warning is a new state change
    tick.cli_auth_alerts(db, [_entry()], prev, T0 + timedelta(days=3))
    tick.cli_auth_alerts(
        db,
        [_entry(state="expiring", expires=T0 + timedelta(days=4))],
        [_entry()],
        T0 + timedelta(days=4),
    )
    db.commit()
    assert len(_alerts(db)) == 2


@pytest.mark.parametrize("state", ["ok", "unknown", "missing"])
def test_quiet_states_raise_nothing(db, state):
    tick.cli_auth_alerts(db, [_entry(state=state)], [], T0)
    db.commit()
    assert _alerts(db) == []


def test_the_two_clis_alert_independently(db):
    both = [_entry("claude_cli", "failed"), _entry("codex_cli", "failed")]
    tick.cli_auth_alerts(db, both, [], T0)
    tick.cli_auth_alerts(db, both, both, T0 + timedelta(minutes=1))
    db.commit()
    assert {a.title for a in _alerts(db)} == {"Claude sign-in failed", "Codex sign-in failed"}


def _usage(db: Session, provider: str, outcome: str, kind: str | None, at: datetime) -> None:
    db.add(
        ModelUsage(
            provider=provider,
            model="m",
            role="ceo",
            pricing_basis="subscription",
            outcome=outcome,
            error_kind=kind,
            finished_at=at,
        )
    )
    db.commit()


def test_ledger_auth_failure_until_a_call_works_again(db):
    assert cli_auth.ledger_auth_failure(db, "claude_cli") is None
    _usage(db, "claude_cli", "error", "cli_error", T0)  # other errors don't count
    _usage(db, "codex_cli", "error", "auth_failed", T0)  # another provider's failure
    assert cli_auth.ledger_auth_failure(db, "claude_cli") is None
    _usage(db, "claude_cli", "error", "auth_failed", T0 + timedelta(minutes=1))
    assert cli_auth.ledger_auth_failure(db, "claude_cli") == T0 + timedelta(minutes=1)
    assert cli_auth.ledger_auth_failure(db, "codex_cli") == T0
    _usage(db, "claude_cli", "ok", None, T0 + timedelta(minutes=5))  # signed in again
    assert cli_auth.ledger_auth_failure(db, "claude_cli") is None


def test_watch_turns_a_ledger_failure_into_a_failed_card(db, monkeypatch):
    monkeypatch.setattr(cli_auth, "probe", lambda cli: {"verdict": "ok", "expires": None})
    _usage(db, "codex_cli", "error", "auth_failed", T0 - timedelta(minutes=1))
    got = {e["cli"]: e["state"] for e in cli_auth.watch(db, {}, T0)}
    assert got == {"claude_cli": "ok", "codex_cli": "failed"}


def test_tick_stores_the_cards_and_alerts_once_across_ticks(db, tmp_path, monkeypatch):
    """Probe -> card on the stored snapshot -> one alert, also across a worker restart."""
    verdict = {"v": "ok", "exp": None}

    def probe(cli: str) -> dict[str, Any]:
        v = verdict["v"] if cli == "claude_cli" else "ok"
        return {"verdict": v, "expires": verdict["exp"] if cli == "claude_cli" else None}

    monkeypatch.setattr(cli_auth, "probe", probe)
    s = _settings(tmp_path)
    state = tick.OpsState(cli_watch=True)
    tick.tick(engine(), s, state, BEFORE_BACKUP)
    snap = health.load(db)
    assert snap is not None
    assert [(c["cli"], c["state"]) for c in snap["cli_auth"]] == [
        ("claude_cli", "ok"),
        ("codex_cli", "ok"),
    ]
    assert _alerts(db) == []
    verdict["v"] = "failed"
    for i in range(1, 6):
        tick.tick(engine(), s, state, BEFORE_BACKUP + timedelta(minutes=i))
    # a restarted worker has an empty in-memory state; the stored snapshot prevents a repeat
    tick.tick(engine(), s, tick.OpsState(cli_watch=True), BEFORE_BACKUP + timedelta(minutes=7))
    db.expire_all()
    (a,) = _alerts(db)
    assert a.kind == "ops.cli_auth_failed" and a.title == "Claude sign-in failed"


def test_a_crashing_watch_never_costs_the_snapshot(db, tmp_path, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("secret=abc")

    monkeypatch.setattr(cli_auth, "watch", broken)
    tick.tick(engine(), _settings(tmp_path), tick.OpsState(cli_watch=True), BEFORE_BACKUP)
    snap = health.load(db)
    assert snap is not None and snap["cli_auth"] == []
    assert _alerts(db, "ops.") == []


def test_a_watch_crash_after_a_restart_keeps_the_last_cards_and_never_re_alerts(
    db, tmp_path, monkeypatch
):
    s = _settings(tmp_path)
    monkeypatch.setattr(cli_auth, "probe", lambda cli: {"verdict": "failed", "expires": None})
    tick.tick(engine(), s, tick.OpsState(cli_watch=True), BEFORE_BACKUP)
    assert len(_alerts(db)) == 2  # both CLIs signed out: one alert each
    real = cli_auth.watch

    def broken(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_auth, "watch", broken)
    restarted = tick.OpsState(cli_watch=True)
    tick.tick(engine(), s, restarted, BEFORE_BACKUP + timedelta(minutes=1))
    db.expire_all()
    snap = health.load(db)
    assert snap is not None and [c["state"] for c in snap["cli_auth"]] == ["failed", "failed"]
    monkeypatch.setattr(cli_auth, "watch", real)  # the watch recovers: still the same state
    tick.tick(engine(), s, restarted, BEFORE_BACKUP + timedelta(minutes=2))
    db.expire_all()
    assert len(_alerts(db)) == 2


def test_watch_is_off_by_default_so_tests_never_spawn_a_cli(db, tmp_path, monkeypatch):
    def forbidden(_cli: str):
        raise AssertionError("a CLI was spawned")

    monkeypatch.setattr(cli_auth, "probe", forbidden)
    tick.tick(engine(), _settings(tmp_path), tick.OpsState(), BEFORE_BACKUP)
    assert health.load(db)["cli_auth"] == []  # type: ignore[index]


def test_api_serves_the_cards_and_old_snapshots_still_load(client):
    _login(client)
    with Session(engine()) as db:
        snap = _snap()  # an old snapshot without cli_auth
        snap["taken_at"] = datetime.now(UTC).isoformat()
        health.store(db, snap)
        db.commit()
    assert client.get("/api/system/health").json()["snapshot"]["cli_auth"] == []
    with Session(engine()) as db:
        snap["cli_auth"] = [_entry("claude_cli", "expiring", T0 + timedelta(hours=40))]
        health.store(db, snap)
        db.commit()
    card = client.get("/api/system/health").json()["snapshot"]["cli_auth"][0]
    assert card["label"] == "Claude" and card["state"] == "expiring" and card["days_left"] == 1.7
    assert set(card) == {"cli", "label", "state", "expires_at", "days_left", "reason", "checked_at"}
