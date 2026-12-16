"""S23: the daily digest (from seeded rows) and the nightly push (against a local bare remote)."""

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.activity import severity_of
from app.config import Settings
from app.core import control, tasks
from app.db.models import (
    Alert,
    Approval,
    BriefingItem,
    Deliberation,
    Event,
    ModelUsage,
    Outbox,
    Plan,
)
from app.db.session import engine
from app.ops import health, offsite, tick
from app.org import alerts, briefing, channels, digest, notify
from app.org.seed import seed_roles

NOW = datetime(2026, 12, 16, 6, 30, tzinfo=UTC)
W = briefing.Window(NOW - timedelta(hours=24), NOW)


@pytest.fixture
def db(db_url):
    with Session(engine()) as s:
        seed_roles(s, str(Path(__file__).resolve().parents[2] / "roles"))
        yield s


def _move(db, title: str, to: str, at: datetime) -> str:
    t = tasks.create_task(db, title=title, description="", assignee="ceo", actor="founder")
    db.add(Event(kind="task.status", actor="ceo", task_id=t.id, payload={"to": to}, created_at=at))
    db.commit()
    return t.id


def _approval(db, reasons: list[str], status: str = "pending") -> None:
    t = tasks.create_task(db, title="secret plan", description="", assignee="ceo", actor="founder")
    plan = Plan(request_task_id=t.id, status="awaiting_founder", risk_reasons=reasons)
    db.add(plan)
    db.flush()
    db.add(
        Approval(
            kind="plan",
            plan_id=plan.id,
            title="Approve plan: buy a server",
            risk="high",
            status=status,
            requested_by="ceo",
        )
    )
    db.commit()


def _usage(db, basis: str, cost: str, at: datetime) -> None:
    db.add(
        ModelUsage(
            provider="anthropic_api" if basis == "api" else "claude_cli",
            model="m",
            role="ceo",
            pricing_basis=basis,
            cost_usd=cost,
            created_at=at,
        )
    )
    db.commit()


def _seed(db) -> None:
    inside, before = NOW - timedelta(hours=2), NOW - timedelta(hours=30)
    _move(db, "one", "completed", inside)
    _move(db, "two", "completed", inside)
    _move(db, "old", "completed", before)
    _move(db, "broke", "failed_execution", inside)
    retried = _move(db, "retried", "failed_qa", inside)
    db.add(
        Event(
            kind="task.status",
            actor="ceo",
            task_id=retried,
            payload={"to": "completed"},
            created_at=inside + timedelta(minutes=5),
        )
    )
    _approval(db, ["hard floor: spend (buy)", "hard floor: root (sudo)", "large change"])
    _approval(db, ["high risk"])
    _approval(db, ["hard floor: secrets (token)"], status="approved")
    _usage(db, "api", "0.40", inside)
    _usage(db, "subscription", "3.00", inside)  # a notional cost: not money spent
    _usage(db, "api", "9.00", before)
    req = tasks.create_task(db, title="plan", description="", assignee="ceo", actor="founder")
    db.add(
        Deliberation(
            plan_id=db.scalar(select(Plan.id).limit(1)),
            request_task_id=req.id,
            status="reviewed",
            draft={},
            critique=[{"point": "a"}, {"point": "b"}],
            marks=[{"mark": "accepted"}, {"mark": "rejected"}],
            changed=True,
            added_ms=10,
            created_at=NOW - timedelta(days=3),
        )
    )
    health.store(
        db,
        {
            "taken_at": NOW.isoformat(),
            "cli_auth": [
                {
                    "cli": "claude_cli",
                    "label": "Claude",
                    "state": "expiring",
                    "expires_at": (NOW + timedelta(days=2, hours=12)).isoformat(),
                },
                {"cli": "codex_cli", "label": "Codex", "state": "failed", "expires_at": None},
            ],
        },
    )
    db.commit()


def test_digest_counts_seeded_rows(db):
    _seed(db)
    n = digest.numbers(db, W)
    assert (n["done"], n["failed"]) == (3, 1)  # `retried` counts once, by its last move
    assert (n["waiting"], n["hard_floor"], n["hard_floor_items"]) == (2, 1, ["root", "spend"])
    assert (n["calls"], n["paid_usd"]) == (2, 0.4)
    assert digest.text(n).split("\n") == [
        "Done: 3 task(s)",
        "Failed or blocked: 1 task(s)",
        "Waiting on you: 2 approval(s) (hard floor: 1, root, spend)",
        "Spend: $0.40 on the paid API, 2 model call(s) in all",
        "Chief of Staff (7 days): 1 of 1 plan(s) reviewed, 50% of points accepted, "
        "100% of plans changed",
        "Sign-in: Claude 2.5 days left; Codex FAILED",
    ]


def test_digest_on_an_empty_day(db):
    out = digest.text(digest.numbers(db, W))
    assert "Done: 0 task(s)" in out and "(hard floor: 0)" in out
    assert "no plans to review" in out and "Sign-in: not checked yet" in out


def test_scheduled_briefing_carries_the_digest_and_pushes_only_numbers(db, monkeypatch):
    monkeypatch.setattr(alerts, "ntfy_configured", lambda: True)
    notify.put(db, notify.NotifySettings(briefing_time="06:30", timezone="UTC"), "f@x.io")
    _seed(db)
    b = briefing.tick(db, NOW, None)
    assert b is not None and b.qa["passed"], b.qa
    item = db.scalar(select(BriefingItem).where(BriefingItem.section == "digest"))
    assert item is not None and item.position == 0 and item.text.startswith("Done: ")
    assert db.get(briefing.EVIDENCE[item.evidence_kind], item.evidence_id) is not None
    alert = db.scalar(select(Alert).where(Alert.kind == "briefing"))
    assert alert is not None and alert.body.startswith(item.text + "\n\n")
    queued = set(db.scalars(select(Outbox.channel).where(Outbox.alert_id == alert.id)))
    assert queued == {"notion", "ntfy"}

    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "1"})

    alert.body = item.text + "\n\nSUMMARY naming the secret plan"
    ntfy = channels.Ntfy(
        "https://ntfy.invalid", "t", http=httpx.Client(transport=httpx.MockTransport(handler))
    )
    ntfy.write(alert, "http://dash", False)
    assert sent[0].content.decode() == item.text
    assert "plan:" not in item.text and "secret plan" not in item.text
    assert sent[0].headers["Priority"] == "default"
    alert.severity = "warning"  # a briefing with QA problems is still the routine morning push
    ntfy.write(alert, "http://dash", False)
    assert sent[1].headers["Priority"] == "default"


def test_manual_briefing_does_not_push_to_the_phone(db, monkeypatch):
    monkeypatch.setattr(alerts, "ntfy_configured", lambda: True)
    assert briefing.build(db, NOW, "manual") is not None
    assert set(db.scalars(select(Outbox.channel))) == {"notion"}


# ---- nightly push -----------------------------------------------------------------------------
def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
    }
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, check=True)  # noqa: S607
    return r.stdout.decode().strip()


@pytest.fixture
def repo(tmp_path):
    """A working tree on `main` with one tagged commit, and its local bare `origin`."""
    bare, tree = tmp_path / "origin.git", tmp_path / "tree"
    bare.mkdir()
    tree.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    _git(tree, "init", "-b", "main")
    _git(tree, "remote", "add", "origin", str(bare))
    _commit(tree, "a")
    _git(tree, "tag", "phase-a-done")
    return tree, bare


def _commit(tree: Path, name: str) -> str:
    (tree / name).write_text(name)
    _git(tree, "add", name)
    _git(tree, "commit", "-m", name)
    return _git(tree, "rev-parse", "HEAD")


START = datetime(2026, 12, 16, 3, 30, tzinfo=UTC)


def _night(db, tree: Path, now: datetime, start: datetime | None = START, **kw) -> str | None:
    return offsite.nightly(db, Settings(**kw), now, start, tree)


def test_push_sends_main_and_tags_once_a_night(db, repo):
    tree, bare = repo
    assert _night(db, tree, NOW, start=None) is None  # before tonight's time
    assert _night(db, tree, NOW) == "push"
    assert _git(bare, "rev-parse", "main") == _git(tree, "rev-parse", "main")
    assert _git(bare, "tag") == "phase-a-done"
    _commit(tree, "b")
    assert _night(db, tree, NOW + timedelta(hours=1)) is None
    assert _night(db, tree, NOW + timedelta(days=1), start=START + timedelta(days=1)) == "push"
    assert _git(bare, "rev-parse", "main") == _git(tree, "rev-parse", "main")


def test_push_runs_no_repository_hook_and_leaves_other_branches(db, repo):
    tree, bare = repo
    hook = tree / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\ntouch ran\nexit 1\n")
    hook.chmod(0o755)
    _git(tree, "branch", "slice/x")
    assert _night(db, tree, NOW) == "push"
    assert not (tree / "ran").exists()
    assert _git(bare, "branch", "--format=%(refname:short)") == "main"


def test_a_rejected_push_alerts_once_never_forces_and_waits_a_day(db, repo, tmp_path):
    tree, bare = repo
    assert offsite.push(tree) is None
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(bare), str(other))
    theirs = _commit(other, "theirs")
    _git(other, "push", "origin", "main")
    _commit(tree, "ours")

    assert _night(db, tree, NOW) == "push failed"
    assert _git(bare, "rev-parse", "main") == theirs  # not overwritten
    for minute in range(1, 5):
        assert _night(db, tree, NOW + timedelta(minutes=minute)) is None
    failed = db.scalars(select(Event).where(Event.kind == "push.failed")).all()
    assert len(failed) == 1 and "rejected" in failed[0].payload["reason"]
    assert severity_of("push.failed") == "error"
    alert = db.scalars(select(Alert).where(Alert.kind == "ops.push_failed")).all()
    assert len(alert) == 1 and alert[0].action_needed


def test_no_push_when_switched_off_or_stopped(db, repo):
    tree, bare = repo
    assert _night(db, tree, NOW, git_push_enabled=False) is None
    control.request_stop(db, "founder", "stop")
    assert _night(db, tree, NOW) is None
    assert _git(bare, "branch") == ""


def test_the_tick_pushes_only_for_the_worker(db, repo, tmp_path, monkeypatch):
    tree, bare = repo
    monkeypatch.setattr(tick.deploy, "LIVE_TREE", tree)
    monkeypatch.setattr(tick, "nightly", lambda *a, **k: None)
    s = Settings(
        backup_dir=str(tmp_path / "bk"), log_dir=str(tmp_path / "logs"), backup_time="03:30"
    )
    tick.tick(engine(), s, tick.OpsState(), NOW)
    assert _git(bare, "branch") == ""
    tick.tick(engine(), s, tick.OpsState(git_push=True), NOW)
    assert _git(bare, "branch", "--format=%(refname:short)") == "main"
