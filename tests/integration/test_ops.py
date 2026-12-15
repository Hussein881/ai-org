"""S13 operations with a real database and faked docker: nightly backup scheduling, retries and
alerts, the weekly restore test, condition alerts, the System health API and the briefing line."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Alert, Event
from app.db.session import engine
from app.ops import backup, health, tick
from app.org import briefing

ROOT = Path(__file__).resolve().parents[2]
SUNDAY = datetime(2026, 12, 20, 6, 30, tzinfo=UTC)  # default weekly review day (UTC)


@pytest.fixture
def db(db_url):
    with Session(engine()) as s:
        yield s


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        backup_dir=str(tmp_path / "backups"),
        log_dir=str(tmp_path / "logs"),
        artifacts_dir=str(tmp_path / "artifacts"),
        backup_time="03:30",
    )


class Fakes:
    def __init__(self, fail_backup: int = 0, fail_restore: bool = False) -> None:
        self.fail_backup = fail_backup
        self.fail_restore = fail_restore
        self.backups = 0
        self.restores = 0

    def take(self, _engine, settings, now):
        self.backups += 1
        if self.backups <= self.fail_backup:
            raise backup.BackupError("pg_dump failed (exit 1)")
        d = Path(settings.backup_dir) / now.strftime(backup.STAMP)
        return backup.BackupSet(
            d,
            d.name,
            {
                "tables": {"tasks": 3, "events": 7},
                "revision": "0010",
                "files": {backup.DUMP: {"bytes": 140_000, "sha256": "0" * 64}},
            },
        )

    def verify(self, s, _settings):
        self.restores += 1
        if self.fail_restore:
            raise backup.BackupError("row count mismatch in tasks: 2 != 3")
        return {"stamp": s.stamp, "tables": 2, "rows": 10, "artifact_files": 1, "seconds": 1.0}


def _run(db, tmp_path, now, f: Fakes) -> str | None:
    return tick.nightly(db, engine(), _settings(tmp_path), now, take=f.take, verify=f.verify)


def _count(db, kind: str) -> int:
    return db.scalar(select(func.count()).select_from(Event).where(Event.kind == kind)) or 0


def test_backup_runs_once_after_its_time_then_the_weekly_restore_test(db, tmp_path):
    f = Fakes()
    day = datetime(2026, 12, 15, 3, 29, tzinfo=UTC)
    assert _run(db, tmp_path, day, f) is None and f.backups == 0  # before 03:30
    assert _run(db, tmp_path, day + timedelta(minutes=1), f) == "backup, restore test"
    assert _run(db, tmp_path, day + timedelta(hours=2), f) is None  # once per day
    nxt = day + timedelta(days=1, minutes=5)
    assert _run(db, tmp_path, nxt, f) == "backup"  # restore test is weekly
    assert (f.backups, f.restores) == (2, 1)
    ev = db.scalars(select(Event).where(Event.kind == "backup.completed")).first()
    assert ev.payload["rows"] == 10 and ev.payload["revision"] == "0010"
    assert _run(db, tmp_path, day + timedelta(days=7, minutes=2), f) == "backup, restore test"


def test_failed_backup_alerts_once_and_retries_hourly_at_most_three_times(db, tmp_path):
    f = Fakes(fail_backup=5)
    t = datetime(2026, 12, 15, 3, 30, tzinfo=UTC)
    assert _run(db, tmp_path, t, f) == "backup failed"
    assert _run(db, tmp_path, t + timedelta(minutes=30), f) is None  # waits an hour
    assert _run(db, tmp_path, t + timedelta(hours=1), f) == "backup failed"
    assert _run(db, tmp_path, t + timedelta(hours=2), f) == "backup failed"
    assert _run(db, tmp_path, t + timedelta(hours=5), f) is None  # 3 attempts used
    assert _count(db, "backup.failed") == 3 and _count(db, "backup.completed") == 0
    alerts = list(db.scalars(select(Alert).where(Alert.kind == "ops.backup_failed")))
    assert len(alerts) == 1 and "pg_dump failed" in alerts[0].body
    assert alerts[0].link == "/health" and alerts[0].action_needed


def test_failed_restore_test_is_recorded_and_alerted(db, tmp_path):
    f = Fakes(fail_restore=True)
    t = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)
    assert _run(db, tmp_path, t, f) == "backup, restore test failed"
    assert _count(db, "backup.completed") == 1 and _count(db, "restore_test.failed") == 1
    a = db.scalar(select(Alert).where(Alert.kind == "ops.restore_failed"))
    assert a is not None and "row count mismatch" in a.body
    # the next night tries the restore test again (no completed one in the last 7 days)
    assert _run(db, tmp_path, t + timedelta(days=1), f) == "backup, restore test failed"


def test_unexpected_error_is_named_by_type_only(db, tmp_path):
    def boom(*_a):
        raise RuntimeError("password=hunter2 leaked in message")

    t = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)
    tick.nightly(db, engine(), _settings(tmp_path), t, take=boom, verify=Fakes().verify)
    ev = db.scalar(select(Event).where(Event.kind == "backup.failed"))
    assert ev.payload == {"reason": "RuntimeError"}
    assert "hunter2" not in db.scalar(select(Alert.body).where(Alert.kind == "ops.backup_failed"))


def _snap(free_mb=50_000, avail=8_000, newest: str | None = None) -> dict:
    return {
        "taken_at": SUNDAY.isoformat(),
        "disk": {"total_mb": 100_000, "free_mb": free_mb},
        "memory": {"MemTotal": 16_000, "MemAvailable": avail, "SwapTotal": 0, "SwapFree": 0},
        "load": [0.1, 0.1, 0.1],
        "cpus": 4,
        "logs": [],
        "listeners": [],
        "backups": {
            "count": 1 if newest else 0,
            "newest": newest,
            "newest_bytes": 0,
            "total_bytes": 0,
        },
    }


def test_condition_alerts_fire_once_per_day(db, tmp_path):
    s, state = _settings(tmp_path), tick.OpsState()
    old = (SUNDAY - timedelta(hours=40)).strftime(backup.STAMP)
    for i in range(12):
        tick.check(
            db, _snap(free_mb=5_000, avail=500, newest=old), state, s, SUNDAY + timedelta(minutes=i)
        )
    db.commit()
    kinds = sorted(db.scalars(select(Alert.kind)))
    assert kinds == ["ops.backup_stale", "ops.disk_low", "ops.ram_low"]
    assert _count(db, "health.ram_low") == 1 and _count(db, "health.disk_low") == 1
    # memory recovers: the streak resets, so 9 more low ticks the next day do not alert
    tick.check(db, _snap(), state, s, SUNDAY + timedelta(days=1))
    for i in range(9):
        tick.check(db, _snap(avail=500), state, s, SUNDAY + timedelta(days=1, minutes=i + 1))
    assert _count(db, "health.ram_low") == 1


def test_fresh_backup_and_healthy_host_raise_nothing(db, tmp_path):
    s, state = _settings(tmp_path), tick.OpsState()
    fresh = (SUNDAY - timedelta(hours=3)).strftime(backup.STAMP)
    tick.check(db, _snap(newest=fresh), state, s, SUNDAY)
    assert db.scalar(select(func.count()).select_from(Alert)) == 0


def test_tick_stores_a_snapshot_and_rotates_logs(db, tmp_path):
    s = _settings(tmp_path)
    logs = Path(s.log_dir)
    logs.mkdir()
    (logs / "aiorg-worker.log").write_bytes(b"x" * 100)
    s.log_rotate_bytes = 10
    before = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)  # before the backup time: no docker
    tick.tick(engine(), s, tick.OpsState(), before)
    snap = health.load(db)
    assert snap is not None and snap["taken_at"] == before.isoformat()
    assert {x["name"] for x in snap["logs"]} == {"aiorg-worker.log", "aiorg-worker.log.1.gz"}
    assert (logs / "aiorg-worker.log").stat().st_size == 0


def _faked_nightly(monkeypatch, f: Fakes) -> None:
    real = tick.nightly
    monkeypatch.setattr(
        tick, "nightly", lambda db, eng, s, now: real(db, eng, s, now, take=f.take, verify=f.verify)
    )


def test_a_failing_step_never_stops_the_others(db, tmp_path, monkeypatch):
    """S13 review r1: a log that can't be rotated (root-owned, disk full) must not stop the health
    snapshot, the alerts or the nightly backup, and must not pile up copies."""
    s = _settings(tmp_path)
    s.log_rotate_bytes = 10
    logs = Path(s.log_dir)
    logs.mkdir()
    stuck = logs / "aiorg-worker.log"
    stuck.write_bytes(b"x" * 100)
    stuck.chmod(0o444)
    f = Fakes()
    _faked_nightly(monkeypatch, f)
    t = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)
    state = tick.OpsState()
    tick.tick(engine(), s, state, t)
    tick.tick(engine(), s, state, t + timedelta(minutes=1))
    snap = health.load(db)
    assert snap is not None and snap["taken_at"] == (t + timedelta(minutes=1)).isoformat()
    assert f.backups == 1 and _count(db, "backup.completed") == 1
    assert sorted(p.name for p in logs.iterdir()) == ["aiorg-worker.log"]  # no stray copies
    a = list(db.scalars(select(Alert).where(Alert.kind == "ops.log_rotation_failed")))
    assert len(a) == 1 and "aiorg-worker.log" in a[0].body and a[0].link == "/health"


def test_a_failing_health_snapshot_still_takes_the_backup(db, tmp_path, monkeypatch):
    def broken(**_kw):
        raise RuntimeError("secret=abc in /proc parsing")

    monkeypatch.setattr(tick.health, "snapshot", broken)
    f = Fakes()
    _faked_nightly(monkeypatch, f)
    tick.tick(engine(), _settings(tmp_path), tick.OpsState(), datetime(2026, 12, 15, 4, tzinfo=UTC))
    assert f.backups == 1 and _count(db, "backup.completed") == 1
    a = db.scalar(select(Alert).where(Alert.kind == "ops.health_failed"))
    assert a is not None and "RuntimeError" in a.body and "abc" not in a.body
    others = select(func.count()).select_from(Alert).where(Alert.kind != "ops.health_failed")
    assert db.scalar(others) == 0


def test_no_backup_ever_alerts_36_hours_after_the_worker_started(db, tmp_path):
    s = _settings(tmp_path)
    tick.check(db, _snap(), tick.OpsState(started_at=SUNDAY - timedelta(hours=1)), s, SUNDAY)
    assert db.scalar(select(func.count()).select_from(Alert)) == 0
    tick.check(db, _snap(), tick.OpsState(started_at=SUNDAY - timedelta(hours=37)), s, SUNDAY)
    a = db.scalar(select(Alert).where(Alert.kind == "ops.backup_stale"))
    assert a is not None and "No backup set exists" in a.body


def _login(client) -> None:
    client.post(
        "/api/auth/login",
        json={"email": "f@x.io", "password": "pw-correct"},
        headers={"X-Requested-With": "aiorg"},
    )


def test_system_health_api(client, tmp_path):
    assert client.get("/api/system/health").status_code == 401
    _login(client)
    empty = client.get("/api/system/health").json()
    assert empty["snapshot"] is None and empty["last_backup"] is None and empty["alerts"] == []
    with Session(engine()) as db:
        snap = _snap()
        snap["taken_at"] = datetime.now(UTC).isoformat()
        snap["listeners"] = [{"address": "0.0.0.0", "port": 22, "scope": "any"}]  # noqa: S104
        health.store(db, snap)
        db.commit()
        _run(db, tmp_path, datetime(2026, 12, 15, 4, 0, tzinfo=UTC), Fakes(fail_backup=1))
        _run(db, tmp_path, datetime(2026, 12, 15, 5, 0, tzinfo=UTC), Fakes())
    got = client.get("/api/system/health").json()
    assert got["snapshot"]["stale"] is False
    assert got["snapshot"]["memory"]["available_mb"] == 8_000
    assert got["snapshot"]["listeners"][0]["port"] == 22
    assert got["last_backup"]["ok"] is True and "137 KB" not in got["last_backup"]["detail"]
    assert "136 KB, 10 rows" in got["last_backup"]["detail"]
    assert got["last_restore_test"]["ok"] is True
    assert [a["title"] for a in got["alerts"]] == ["Nightly backup failed"]


def test_stale_snapshot_is_flagged(client):
    _login(client)
    with Session(engine()) as db:
        snap = _snap()
        snap["taken_at"] = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
        health.store(db, snap)
        db.commit()
    assert client.get("/api/system/health").json()["snapshot"]["stale"] is True


def _window(end: datetime) -> briefing.Window:
    return briefing.Window(end - timedelta(days=1), end)


def _system_items(db, end: datetime) -> list[str]:
    picked, _, failed = briefing.collect(db, _window(end))
    assert failed == []
    return [i.text for sec, i in picked if sec == "system"]


def _event_at(db, kind: str, at: datetime, payload: dict) -> Event:
    ev = Event(kind=kind, actor="operations", payload=payload, created_at=at)
    db.add(ev)
    db.flush()
    return ev


def test_briefing_weekly_backup_line_on_review_day_only(db):
    for d in range(6, 0, -1):  # six good nights in the week, the newest inside the window
        _event_at(
            db, "backup.completed", SUNDAY - timedelta(days=d - 1, hours=3), {"bytes": 140_000}
        )
    _event_at(db, "restore_test.completed", SUNDAY - timedelta(hours=3), {"stamp": "x"})
    db.commit()
    lines = _system_items(db, SUNDAY)
    assert lines == [
        "Backups: 6/7 nights OK, latest 2026-12-20 03:30 UTC 136 KB; "
        "last restore test 2026-12-20 OK"
    ]
    assert _system_items(db, SUNDAY - timedelta(days=1)) == []  # Saturday: no routine line
    picked, _, _ = briefing.collect(db, _window(SUNDAY))
    assert briefing.qa_check(db, picked, _window(SUNDAY)) == []


def test_briefing_reports_failures_every_day(db):
    tue = datetime(2026, 12, 15, 6, 30, tzinfo=UTC)
    _event_at(db, "backup.failed", tue - timedelta(hours=3), {"reason": "pg_dump failed (exit 1)"})
    _event_at(db, "restore_test.failed", tue - timedelta(hours=2), {"reason": "row count mismatch"})
    _event_at(db, "backup.failed", tue - timedelta(days=2), {"reason": "old, outside window"})
    db.commit()
    assert _system_items(db, tue) == [
        "Backup failed: pg_dump failed (exit 1)",
        "Backup restore test failed: row count mismatch",
    ]


def test_briefing_has_no_weekly_line_without_a_backup_since_the_last_briefing(db):
    _event_at(db, "backup.completed", SUNDAY - timedelta(days=2), {"bytes": 1})
    db.commit()
    assert _system_items(db, SUNDAY) == []
