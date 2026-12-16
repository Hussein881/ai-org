"""S14: the whole organization end to end, then the negative cases the validation doc names.

Founder request -> CEO plan -> Board review -> founder approval -> Engineering Director -> coding
worker -> QA (rejects, then passes) -> Chief of Staff briefing. Providers are faked; the database,
the chain of command, the sandbox and git are real. Each step is asserted from the ledger and the
audit rows, not from what the code printed.

S20 closed the gap this file used to record (F1): the approved plan step is the Director's
`engineering` task, so it starts the coding pipeline itself; no separate founder request."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Approval,
    AuditLog,
    BriefingItem,
    Deliberation,
    Event,
    Message,
    ModelUsage,
    Plan,
    ProviderQuota,
    QaReview,
    Run,
    Task,
)
from app.db.session import engine
from app.engineering import sandbox
from app.gateway.types import ProviderError, ProviderResponse, RateLimited
from app.org import briefing
from app.org.seed import seed_roles
from app.policy import chain
from tests.integration.test_api import _csrf
from tests.integration.test_echo_gateway import gw
from tests.integration.test_engineering import coder, founder_request, qa_reply, scripted
from tests.integration.test_planning import (
    board_json,
    card,
    children,
    claimable_ids,
    decide,
    founder_path,
    founder_releases,
    get,
    plan_json,
    request_task,
    rows,
    run_next,
    the_plan,
)

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap sandbox unavailable")


@pytest.fixture
def org(client, monkeypatch, tmp_path):
    monkeypatch.setenv("AIORG_WORKSPACES_DIR", str(tmp_path / "ws"))
    with Session(engine()) as db:
        seed_roles(db, "roles")
        founder_path(db)  # the scenario walks the founder's approval (autonomy approve_all)
    return client


def script(provs, **by_provider):
    for name, replies in by_provider.items():
        provs[name].script.extend(replies)


def reply(text):
    return ProviderResponse(text=text)


def calls(provs):
    return {n: len(p.calls) for n, p in provs.items() if p.calls}


# ---- the full scenario -----------------------------------------------------------------------


def test_request_to_briefing_is_traceable_end_to_end(org):
    # S19: the CEO, the Board and the coding worker use claude_cli; the Chief of Staff's critique
    # (no points: the draft is stamped as it is) uses codex_cli. S20: QA is claude_cli too.
    g, provs = scripted(
        code=[coder, coder],
        qa=[qa_reply("pass")],
        other=[
            reply(plan_json([card("a", title="Add slugify to toy")])),
            reply(board_json("agree")),
        ],
    )
    script(provs, codex_cli=[reply('{"points": []}')])
    started = time.monotonic()

    # 1. founder request -> CEO plan -> Board review -> founder approval
    tid = request_task("Add slugify to the toy project")
    run_next(g, tid)
    plan = the_plan()
    assert plan.status == "in_review" and get(Task, tid).status == "completed"
    (talk,) = rows(Deliberation)  # S19: the CEO ran its draft by the Chief of Staff (Codex)
    assert (talk.plan_id, talk.status, talk.cos_vendor, talk.changed) == (
        plan.id,
        "reviewed",
        "codex",
        False,
    )
    (step,) = children()
    assert step.status == "draft" and claimable_ids() == [plan.review_task_id]  # nothing runs yet
    founder_releases(org, g)
    assert the_plan().status == "approved"
    (approval,) = rows(Approval)
    assert (approval.kind, approval.status) == ("plan", "approved")

    # 2. the approved step is the Director's engineering task (F1, S20): it dispatches the card
    assert step.kind == "engineering"
    run_next(g, step.id)
    assert get(Task, step.id).status == "completed"
    eid = step.id

    # 3. Director -> coding worker -> cheap checks red -> repair -> QA passes
    (code,) = rows(Task, Task.parent_id == eid)
    run_next(g, code.id)  # round 1: defective change, its own test fails (no QA call)
    run_next(g, code.id)  # round 2: repaired, QA passes
    task = get(Task, code.id)
    reviews = sorted(rows(QaReview, QaReview.task_id == code.id), key=lambda r: r.round)
    assert [r.verdict for r in reviews] == ["fail", "pass"]
    assert [r.reviewer.split(":")[0] for r in reviews] == ["deterministic", "claude_cli"]
    assert task.status == "completed"  # no self-certification: the QA row is the gate
    assert task.check_record == {"kind": "qa", "qa_review_id": reviews[1].id, "passed": True}

    # 4. the Chief of Staff's briefing, written from the same database
    with Session(engine()) as db:
        b = briefing.build(db, datetime.now(UTC) + timedelta(seconds=1), "manual", g)
        assert b is not None and b.status == "written" and b.qa["passed"], b.qa
        assert b.summary and b.summary_usage_id
        items = list(db.scalars(select(BriefingItem).where(BriefingItem.briefing_id == b.id)))
        # every briefing item points at a row that exists (traceability)
        for i in items:
            assert db.get(briefing.EVIDENCE[i.evidence_kind], i.evidence_id) is not None
        # a "Completed:" item -> its event -> the task it reports
        done = {
            db.get(Event, i.evidence_id).task_id
            for i in items
            if i.section == "progress" and i.text.startswith("Completed:")
        }
        assert {tid, step.id, code.id} <= done
        summary_usage = db.get(ModelUsage, b.summary_usage_id)
        assert summary_usage.role == "chief-of-staff" and summary_usage.purpose == "briefing"

    # 5. traceability: item -> task -> message -> run -> gateway call -> QA review -> diff
    with Session(engine()) as db:
        assert db.scalars(select(Message).where(Message.task_id == code.id)).first() is not None
        run = db.scalars(select(Run).where(Run.task_id == code.id)).first()
        assert run is not None
        usage = list(db.scalars(select(ModelUsage).where(ModelUsage.task_id == code.id)))
        assert {u.provider for u in usage} == {"claude_cli"}  # S20: no Codex in QA
        assert all(u.outcome == "ok" and u.pricing_basis == "subscription" for u in usage)
        assert ".lower()" in db.get(QaReview, reviews[1].id).diff

    # 6. the ledger accounts for every model call the fakes saw (numbers trace to rows)
    with Session(engine()) as db:
        ok = list(db.scalars(select(ModelUsage).where(ModelUsage.outcome == "ok")))
    assert len(ok) == sum(calls(provs).values())
    assert {u.role for u in ok} >= {
        "ceo",
        "board-advisor",
        "coding-workers",
        "qa",
        "chief-of-staff",
    }
    # 7. data routing: nothing founder_private reached a free-tier provider
    with Session(engine()) as db:
        used = set(db.scalars(select(ModelUsage.provider)))
    assert used <= {"claude_cli", "codex_cli"}  # no free-tier or API provider in the ledger
    # 8. S20 speed record (slice record): model calls and wall time of this scenario
    print(f"\nS20-SPEED calls={calls(provs)} wall_s={time.monotonic() - started:.2f}")
    assert calls(provs) == {"claude_cli": 6, "codex_cli": 1}


# ---- negative: approval denied ------------------------------------------------------------------


def test_denied_approval_runs_nothing_and_is_visible(org):
    g, provs = gw()
    script(
        provs,
        codex_cli=[reply('{"points": []}')],
        claude_cli=[reply(plan_json([card("a"), card("b", "a")])), reply(board_json("agree"))],
    )
    run_next(g, request_task("Rework the docs"))
    run_next(g, the_plan().review_task_id)
    assert decide(org, "reject", "not now").status_code == 200
    assert the_plan().status == "rejected"
    assert [c.status for c in children()] == ["cancelled", "cancelled"]
    assert claimable_ids() == []
    assert calls(provs) == {"codex_cli": 1, "claude_cli": 2}  # no worker call was ever made
    assert rows(Approval)[0].reason == "not now"
    assert decide(org, "approve").status_code == 409  # a decision is final


# ---- negative: quota exhausted and provider outage -----------------------------------------------


def test_exhausted_quota_queues_the_plan_and_nothing_is_invented(org):
    g, provs = gw()
    script(provs, claude_cli=[RateLimited(datetime.now(UTC) + timedelta(hours=3))])
    # D-055: the paid API is the CEO's overflow (test_s19_deliberation.py); out of reach here
    provs["anthropic_api"].is_available = False
    tid = request_task("Plan the launch")
    run_next(g, tid)
    assert rows(Plan) == [] and children() == []  # no plan from nowhere
    assert get(Task, tid).status == "ready"  # handed back to the queue, not completed, not failed
    (quota,) = rows(ProviderQuota, ProviderQuota.provider == "claude_cli")
    assert quota.blocked_until is not None and quota.blocked_until > datetime.now(UTC)
    assert calls(provs) == {"claude_cli": 1}  # the blocked provider is not hammered
    assert not [u for u in rows(ModelUsage) if u.outcome == "ok"]


def test_provider_outage_fails_safe_and_visible(org):
    g, provs = gw()
    # S19: Opus, then its Sonnet fallback; an outage never reaches the paid API (overflow only)
    script(provs, claude_cli=[ProviderError("timeout"), ProviderError("timeout")])
    tid = request_task("Plan the launch")
    run_next(g, tid)
    assert rows(Plan)[0].error == "outcome unknown" and children() == []
    assert get(Task, tid).status == "failed_qa"  # a visible failed state, with its reason
    assert calls(provs) == {"claude_cli": 2}  # never run again: an attempt may have been sent
    assert not [u for u in rows(ModelUsage) if u.outcome == "ok"]


def test_a_review_outage_hands_the_decision_to_the_founder_not_to_chance(org):
    g, provs = gw()
    script(
        provs,
        codex_cli=[reply('{"points": []}')],
        claude_cli=[reply(plan_json()), ProviderError("timeout")],
    )
    run_next(g, request_task())
    run_next(g, the_plan().review_task_id)
    plan = the_plan()
    assert (plan.status, plan.board_verdict) == ("awaiting_founder", "unavailable")
    assert decide(org, "approve").status_code == 409  # an unreviewed plan cannot be approved
    assert claimable_ids() == []


# ---- negative: chain-of-command violation -------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "recipient", "purpose"),
    [
        ("coding-workers", "founder", "report"),
        ("coding-workers", "ceo", "escalation"),
        ("qa", "founder", "chat"),
        ("ceo", "coding-workers", "work"),
    ],
)
def test_chain_of_command_violations_are_refused_and_audited(org, sender, recipient, purpose):
    before = len(rows(AuditLog))
    with Session(engine()) as db, pytest.raises(chain.ChainOfCommandError):
        chain.send(db, sender, recipient, purpose, "hello")
    assert len(rows(AuditLog)) > before  # the refusal survives the rolled-back transaction
    assert rows(Message, Message.sender == sender, Message.recipient == recipient) == []


def test_a_code_task_cannot_be_completed_without_a_passing_qa_row(org):
    """No self-certification: from `verifying` (the only state that may complete) a task needs a
    check record, and a code task needs one that names a passing QA review of that task."""
    from app.core import tasks
    from app.core.state import InvalidTransitionError

    g, _ = gw()
    eid = founder_request()
    run_next(g, eid)
    (code,) = rows(Task, Task.parent_id == eid)
    with Session(engine()) as db:
        for step in ("running", "verifying"):
            tasks.transition(db, db.get(Task, code.id), step, actor="test")

    def complete(**kw):
        with Session(engine()) as db:
            tasks.transition(db, db.get(Task, code.id), "completed", actor="test", **kw)

    with pytest.raises(InvalidTransitionError, match="check record"):
        complete()
    forged = {"kind": "qa", "qa_review_id": "no-such-review", "passed": True}
    with pytest.raises(InvalidTransitionError):  # a record that names no real QA row
        complete(check_record=forged)
    with pytest.raises(InvalidTransitionError):  # a deterministic record is not enough for code
        complete(check_record={"kind": "deterministic", "check": "x", "passed": True})
    assert get(Task, code.id).status == "verifying"


# ---- the report page's API -----------------------------------------------------------------------


def test_final_report_api_needs_login_and_shows_the_file_as_written(org, monkeypatch, tmp_path):
    assert org.get("/api/system/report").status_code == 401
    _csrf(org)
    monkeypatch.setenv("AIORG_REPORT_PATH", str(tmp_path / "missing.md"))
    assert org.get("/api/system/report").json() == {
        "available": False,
        "text": "",
        "updated_at": None,
    }
    report = tmp_path / "report.md"
    report.write_text("# Report\n\nVerdict: PARTIAL\n", encoding="utf-8")
    monkeypatch.setenv("AIORG_REPORT_PATH", str(report))
    got = org.get("/api/system/report").json()
    assert got["available"] is True and got["text"].startswith("# Report")
    assert got["updated_at"] is not None
    report.write_bytes(b"x" * 400_000)  # bounded: only the first 300 000 bytes are returned
    assert len(org.get("/api/system/report").json()["text"]) == 300_000
