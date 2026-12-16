"""S19 (D-054/D-055): the Claude CEO drafts, the Codex Chief of Staff critiques, the CEO answers
every point and stamps the final plan. Fake providers only: the CEO and its fallbacks answer on
claude_cli, the CoS on codex_cli (its fallback, claude_cli:sonnet, is "same-vendor")."""

import dataclasses
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import (
    AuditLog,
    Correction,
    Deliberation,
    ModelUsage,
    Plan,
    QaReview,
    Run,
    Task,
)
from app.db.session import engine
from app.gateway.types import ProviderError, ProviderResponse, RateLimited
from app.org import deliberation, org_settings, weekly
from app.org.seed import seed_roles
from app.workers import echo
from tests.integration.test_api import _csrf
from tests.integration.test_echo_gateway import gw
from tests.integration.test_planning import (
    card,
    children,
    plan_json,
    request_task,
    rows,
    run_next,
    the_plan,
)


@pytest.fixture
def org(client):
    """Seeded roles; autonomy is the default (headless), so a valid plan is approved at once."""
    with Session(engine()) as db:
        seed_roles(db, "roles")
    return client


def pt(severity="major", step="b", issue="Step b has no check.", suggestion="Add a check."):
    return {"severity": severity, "step": step, "issue": issue, "suggestion": suggestion}


def critique(*points):
    return json.dumps({"points": list(points)})


def mk(point, mark="accepted", reason="Agreed."):
    return {"point": point, "mark": mark, "reason": reason}


def final_json(marks, cards=None, **kw):
    body = json.loads(plan_json(cards, **kw))
    return json.dumps({**body, "marks": marks})


def r(text, tin=None, tout=None):
    return ProviderResponse(text, tin, tout) if isinstance(text, str) else text


def talk(claude=(), codex=(), rounds=1):
    """A gateway whose claude_cli (the CEO, and the CoS fallback) and codex_cli (the CoS) answer
    in order. `rounds` is Settings > Budgets > CoS deliberation rounds."""
    g, provs = gw()
    provs["claude_cli"].script.extend(r(x) for x in claude)
    provs["codex_cli"].script.extend(r(x) for x in codex)
    if rounds != 1:
        with Session(engine()) as db:
            org_settings.put_budgets(db, org_settings.Budgets(cos_rounds=rounds), "test", g.policy)
    return g, provs


def the_talk():
    (d,) = rows(Deliberation)
    return d


def steps(d):
    return [c["step"] for c in d.calls]


def three_cards():
    return [card("a"), card("b", "a"), card("c", "b", title="Check the result")]


# ---- the protocol ------------------------------------------------------------------------------


def test_happy_path_the_ceo_answers_every_point_and_stamps_the_final_plan(org):
    tid = request_task("Improve the docs", "Make the README shorter.")
    g, provs = talk(
        claude=[
            r(plan_json(), 100, 50),
            r(final_json([mk(1), mk(2, "rejected", "Out of scope.")], three_cards()), 120, 60),
        ],
        codex=[r(critique(pt(), pt("minor", "plan", "Too vague.", "")), 80, 30)],
    )
    run_next(g, tid)
    plan = the_plan()
    assert plan.status == "approved" and plan.ceo_model == "claude_cli:opus"
    assert [c.title for c in children()] == ["Check the result", "Step a", "Step b"]
    d = the_talk()
    assert (d.plan_id, d.status, d.reason, d.rounds, d.changed, d.cos_vendor) == (
        plan.id,
        "reviewed",
        None,
        1,
        True,
        "codex",
    )
    assert [t["key"] for t in d.draft["tasks"]] == ["a", "b"]
    assert [t["key"] for t in d.final["tasks"]] == ["a", "b", "c"]
    assert [(p["round"], p["point"], p["severity"]) for p in d.critique] == [
        (1, 1, "major"),
        (1, 2, "minor"),
    ]
    assert [(m["point"], m["mark"], m["reason"]) for m in d.marks] == [
        (1, "accepted", "Agreed."),
        (2, "rejected", "Out of scope."),
    ]
    assert steps(d) == ["draft", "critique", "final"]  # deliberation adds 2 calls
    assert [(c["provider"], c["tokens_in"], c["tokens_out"], c["ok"]) for c in d.calls] == [
        ("claude_cli", 100, 50, True),
        ("codex_cli", 80, 30, True),
        ("claude_cli", 120, 60, True),
    ]
    assert d.added_ms == d.calls[1]["ms"] + d.calls[2]["ms"]
    assert d.data_class == "founder_private"


def test_the_cos_prompt_holds_the_request_and_the_draft_only(org):
    tid = request_task("Improve the docs", "Make the README shorter.")
    g, provs = talk(claude=[plan_json()], codex=[critique()])
    run_next(g, tid)
    (call,) = provs["codex_cli"].calls
    assert "Make the README shorter." in call.prompt and "Step b" in call.prompt
    assert "Allowed assignees" not in call.prompt and "You are the CEO" not in call.prompt
    # what is left of the 120 s budget when the call starts
    assert deliberation.COS_TIMEOUT_S == 120.0 and 110.0 < call.timeout_s <= 120.0


def test_codex_calls_are_in_the_ledger_with_their_prompt_versions(org):
    tid = request_task()
    g, _ = talk(claude=[plan_json(), final_json([mk(1)])], codex=[critique(pt())])
    run_next(g, tid)
    usage = {
        (u.provider, u.role, u.purpose): u for u in rows(ModelUsage, ModelUsage.task_id == tid)
    }
    cos = usage[("codex_cli", "chief-of-staff", "review")]
    assert cos.outcome == "ok" and cos.pricing_basis == "subscription"
    assert cos.prompt_versions == {"cos_review": 1}
    assert len(rows(ModelUsage, ModelUsage.provider == "codex_cli")) == 1
    ceo = [u.prompt_versions for u in rows(ModelUsage, ModelUsage.role == "ceo")]
    assert sorted(ceo, key=str) == [{"ceo_finalise": 1}, {"ceo_plan": 1}]
    assert deliberation.effectiveness(Session(engine()))["codex_calls"] == 1


def test_no_points_stamps_the_draft_without_another_call(org):
    tid = request_task()
    g, provs = talk(claude=[plan_json()], codex=[critique()])
    run_next(g, tid)
    d = the_talk()
    assert (d.status, d.rounds, d.changed, d.critique, d.marks) == ("reviewed", 1, False, [], [])
    assert d.final == d.draft and steps(d) == ["draft", "critique"]
    assert len(provs["claude_cli"].calls) == 1 and the_plan().status == "approved"


def test_an_invalid_draft_spends_no_cos_call(org):
    tid = request_task()
    g, provs = talk(claude=["not a plan"], codex=[critique(pt())])
    run_next(g, tid)
    assert the_plan().status == "invalid" and provs["codex_cli"].calls == []
    assert rows(Deliberation) == []


# ---- the CoS never blocks ----------------------------------------------------------------------


def assert_stamped_alone(reason):
    d, plan = the_talk(), the_plan()
    assert (d.status, d.reason, d.cos_vendor, d.changed) == ("not_reviewed", reason, None, False)
    assert d.final == d.draft and plan.status == "approved" and len(children()) == 2
    return d


def test_cos_timeout_stamps_the_draft_alone(org):
    tid = request_task()
    # Codex times out, then its same-vendor fallback too
    g, _ = talk(claude=[plan_json(), ProviderError("timeout")], codex=[ProviderError("timeout")])
    run_next(g, tid)
    assert_stamped_alone("timeout")
    assert get_task(tid).status == "completed"


def test_the_120_second_budget_covers_the_fallback(org, monkeypatch):
    monkeypatch.setattr(deliberation, "COS_TIMEOUT_S", 0.0)  # the budget is spent at once
    tid = request_task()
    g, provs = talk(claude=[plan_json()], codex=[critique(pt())])
    run_next(g, tid)
    assert_stamped_alone("timeout")
    assert provs["codex_cli"].calls == [] and len(provs["claude_cli"].calls) == 1


def test_the_fallback_gets_only_what_is_left_of_the_budget(org, monkeypatch):
    real, spent = time.monotonic, [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: real() + spent[0])

    def slow_failure(req):  # Codex fails after 100 s, but not with a timeout
        spent[0] += 100.0
        raise ProviderError("cli_error")

    tid = request_task()
    g, provs = talk(claude=[plan_json(), critique(pt()), final_json([mk(1)])], codex=[slow_failure])
    run_next(g, tid)
    assert the_talk().cos_vendor == "same-vendor"
    fallback = provs["claude_cli"].calls[1]
    assert fallback.model == "sonnet" and 0 < fallback.timeout_s <= 20.0


def test_cos_quota_falls_back_to_the_same_vendor_label(org):
    tid = request_task()
    g, provs = talk(
        claude=[plan_json(), critique(pt()), final_json([mk(1)])],
        codex=[RateLimited(datetime.now(UTC) + timedelta(hours=1))],
    )
    run_next(g, tid)
    d = the_talk()
    assert (d.status, d.cos_vendor) == ("reviewed", "same-vendor")
    assert [c["provider"] for c in d.calls] == ["claude_cli", "claude_cli", "claude_cli"]
    assert [c.model for c in provs["claude_cli"].calls] == ["opus", "sonnet", "opus"]
    # the rate-limited Codex row is in the ledger, but Codex never answered: not a Codex call
    assert len(rows(ModelUsage, ModelUsage.provider == "codex_cli")) == 1
    assert deliberation.effectiveness(Session(engine()))["codex_calls"] == 0


def test_cos_quota_everywhere_stamps_the_draft_alone(org):
    tid = request_task()
    later = datetime.now(UTC) + timedelta(hours=1)
    g, provs = talk(claude=[plan_json(), RateLimited(later)], codex=[RateLimited(later)])
    run_next(g, tid)
    assert_stamped_alone("quota")
    assert provs["anthropic_api"].calls == []


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        critique(*[pt()] * 6),  # more than 5 points
        critique(pt(severity="fatal")),
        critique(pt(issue="the key is sk-ant-api03-" + "A" * 40)),  # secret-looking
        json.dumps({"points": [pt()], "extra": 1}),
    ],
)
def test_an_unreadable_cos_reply_stamps_the_draft_alone(org, reply):
    tid = request_task()
    g, _ = talk(claude=[plan_json()], codex=[reply])
    run_next(g, tid)
    d = assert_stamped_alone("unreadable")
    assert d.calls[1]["readable"] is False


def test_a_cos_reply_from_a_provider_the_route_does_not_allow_is_not_used(org, monkeypatch):
    tid = request_task()
    g, _ = talk(claude=[plan_json()], codex=[critique(pt())])
    real = g.complete

    def relabel(role, *a, **k):
        res = real(role, *a, **k)
        return dataclasses.replace(res, provider="gemini_api") if role == "chief-of-staff" else res

    monkeypatch.setattr(g, "complete", relabel)
    run_next(g, tid)
    assert_stamped_alone("unreadable")


def test_a_cos_route_outside_the_allowed_set_sends_nothing(org):
    tid = request_task()
    g, provs = talk(claude=[plan_json()], codex=[critique(pt())])
    g.policy.routes["chief-of-staff.review"] = ["anthropic_api:claude-sonnet-5-5"]
    run_next(g, tid)
    assert_stamped_alone("unavailable")
    assert provs["codex_cli"].calls == [] and provs["anthropic_api"].calls == []


# ---- the stamp must answer every point ----------------------------------------------------------


def test_a_skipped_point_is_refused_once_then_marked_unanswered(org):
    tid = request_task()
    g, provs = talk(
        claude=[plan_json(), final_json([mk(1)]), final_json([mk(1)], three_cards())],
        codex=[critique(pt(), pt("minor"))],
    )
    run_next(g, tid)
    d = the_talk()
    assert steps(d) == ["draft", "critique", "final", "final_retry"]
    assert [(m["point"], m["mark"]) for m in d.marks] == [(1, "accepted"), (2, "unanswered")]
    assert "no mark for point(s) 2" in provs["claude_cli"].calls[2].prompt
    assert [t["key"] for t in d.final["tasks"]] == ["a", "b", "c"]  # the retry's plan
    assert the_plan().status == "approved"


def test_the_retry_can_answer_the_skipped_point(org):
    tid = request_task()
    g, _ = talk(
        claude=[plan_json(), final_json([mk(1)]), final_json([mk(2, "rejected", "No."), mk(1)])],
        codex=[critique(pt(), pt("minor"))],
    )
    run_next(g, tid)
    assert [(m["point"], m["mark"]) for m in the_talk().marks] == [
        (1, "accepted"),
        (2, "rejected"),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        final_json([mk(1), mk(1)]),  # a point marked twice
        final_json([mk(3)]),  # a point that does not exist
        final_json([mk(1)], [card("a", assignee="founder")]),  # not an allowed assignee
        final_json([mk(1)], [card("a", "a")]),  # self dependency
    ],
)
def test_an_invalid_final_twice_keeps_the_draft_with_every_point_unanswered(org, bad):
    tid = request_task()
    g, _ = talk(claude=[plan_json(), bad, bad], codex=[critique(pt())])
    run_next(g, tid)
    d = the_talk()
    assert steps(d) == ["draft", "critique", "final", "final_retry"]
    assert [m["mark"] for m in d.marks] == ["unanswered"] and d.final == d.draft
    assert d.changed is False and the_plan().status == "approved" and len(children()) == 2


def test_a_failing_finalise_call_keeps_the_draft(org):
    tid = request_task()
    g, provs = talk(
        claude=[plan_json(), ProviderError("timeout"), ProviderError("timeout")],
        codex=[critique(pt())],
    )
    run_next(g, tid)
    d = the_talk()
    assert [m["mark"] for m in d.marks] == ["unanswered"] and d.final == d.draft
    assert the_plan().status == "approved" and provs["anthropic_api"].calls == []


@pytest.mark.parametrize("final_floor", [[], None])
def test_the_final_plan_can_never_loosen_what_gates_it(org, final_floor):
    """A critique may talk the CEO into a lower risk, a minor change or dropping a hard-floor
    item; the stamped plan keeps the draft's stricter values, so the founder still decides."""
    tid = request_task()
    draft = plan_json(risk="high", change="major", hard_floor=["secrets"])
    loose = json.loads(final_json([mk(1)], risk="low", change="minor"))
    loose["hard_floor"] = final_floor
    g, _ = talk(claude=[draft, json.dumps(loose)], codex=[critique(pt())])
    run_next(g, tid)
    plan, d = the_plan(), the_talk()
    assert (d.final["risk"], d.final["change"]) == ("high", "major")
    assert d.final["hard_floor"] == (["secrets"] if final_floor == [] else None)
    assert plan.risk == "high" and plan.approval_mode == "founder"  # not auto-approved
    assert plan.status == "in_review" and all(c.status == "draft" for c in children())
    assert any("secrets" in x or "not declared" in x for x in plan.risk_reasons)


def test_stricter_keeps_the_higher_values():
    from app.org.planning import PlanOut

    def p(risk, change, floor):
        return PlanOut.model_validate_json(plan_json(risk=risk, change=change, hard_floor=floor))

    got = deliberation.stricter(p("medium", "minor", ["spend"]), p("low", "major", ["root"]))
    assert (got.risk, got.change, got.hard_floor) == ("medium", "major", ["spend", "root"])
    got = deliberation.stricter(p("low", "minor", []), p("high", "minor", []))
    assert (got.risk, got.hard_floor) == ("high", [])


# ---- a second round -----------------------------------------------------------------------------


def blocker_rejected(rounds):
    return talk(
        claude=[plan_json(), final_json([mk(1, "rejected", "We need it.")]), final_json([])],
        codex=[critique(pt("blocker")), critique()],
        rounds=rounds,
    )


def test_a_rejected_blocker_starts_a_second_round_when_the_budget_allows(org):
    tid = request_task()
    g, provs = blocker_rejected(rounds=2)
    run_next(g, tid)
    d = the_talk()
    assert d.rounds == 2 and steps(d) == ["draft", "critique", "final", "critique"]
    assert len(provs["codex_cli"].calls) == 2
    assert [c["round"] for c in d.calls] == [0, 1, 1, 2]


def test_budget_one_blocks_the_second_round(org):
    tid = request_task()
    g, provs = blocker_rejected(rounds=1)
    run_next(g, tid)
    d = the_talk()
    assert d.rounds == 1 and steps(d) == ["draft", "critique", "final"]
    assert len(provs["codex_cli"].calls) == 1


def test_an_accepted_blocker_needs_no_second_round(org):
    tid = request_task()
    g, provs = talk(
        claude=[plan_json(), final_json([mk(1)], three_cards())],
        codex=[critique(pt("blocker")), critique()],
        rounds=2,
    )
    run_next(g, tid)
    assert the_talk().rounds == 1 and len(provs["codex_cli"].calls) == 1


# ---- crash safety --------------------------------------------------------------------------------


def test_a_failure_while_applying_replays_the_exchange_without_new_calls(org, monkeypatch):
    tid = request_task()
    g, provs = talk(
        claude=[plan_json(), final_json([mk(1)], three_cards())], codex=[critique(pt())]
    )
    real, made = tasks.create_task, []

    def fail_on_second(db, **kw):
        if made:
            raise RuntimeError("boom")
        made.append(1)
        return real(db, **kw)

    monkeypatch.setattr(tasks, "create_task", fail_on_second)
    with pytest.raises(RuntimeError):
        run_next(g, tid)
    assert rows(Plan) == [] and rows(Deliberation) == []
    monkeypatch.setattr(tasks, "create_task", real)
    with Session(engine()) as db:
        echo.reconcile(db)
    run_next(g, tid)
    assert len(children()) == 3 and the_talk().changed is True
    assert sum(len(p.calls) for p in provs.values()) == 3  # nothing sent twice


# ---- D-055: the paid API is overflow only ---------------------------------------------


def test_the_api_plans_only_when_every_subscription_entry_hit_its_quota(org):
    tid = request_task()
    g, provs = talk(
        claude=[RateLimited(datetime.now(UTC) + timedelta(hours=1))], codex=[critique()]
    )
    provs["anthropic_api"].script.append(ProviderResponse(plan_json()))
    run_next(g, tid)
    assert the_plan().ceo_model == "anthropic_api:claude-sonnet-5-5"
    assert the_plan().status == "approved"


def test_an_error_or_a_build_pause_never_reaches_the_api(org):
    g, provs = talk(claude=[ProviderError("http_500"), ProviderError("http_500")])
    run_next(g, request_task())  # a transient error: retried later, never sent to the paid API
    assert provs["anthropic_api"].calls == [] and len(provs["claude_cli"].calls) == 2
    g2, provs2 = talk()
    g2.is_build_active = lambda: True  # claude_cli is paused, not out of quota: queue
    tid = request_task("Second")
    run_next(g2, tid)
    assert provs2["anthropic_api"].calls == [] and get_task(tid).status == "ready"


def test_an_override_cannot_put_the_api_first(org):
    tid = request_task()
    g, provs = talk(claude=[plan_json()], codex=[critique()])
    with Session(engine()) as db:
        org_settings.put_budgets(
            db,
            org_settings.Budgets(route_overrides={"ceo.plan": "anthropic_api:claude-sonnet-5-5"}),
            "test",
            g.policy,
        )
    run_next(g, tid)
    assert provs["anthropic_api"].calls == [] and the_plan().ceo_model == "claude_cli:opus"


# ---- effectiveness -------------------------------------------------------------------------------


def get_task(tid):
    with Session(engine()) as db:
        return db.get(Task, tid)


def seed(db, *, changed, marks, status="reviewed", ms=1000, plan=False, ratings=None):
    req = tasks.create_task(db, title="r", description="", assignee="ceo", actor="t", kind="work")
    plan_id = None
    if plan:
        p = Plan(request_task_id=req.id, status="approved", summary="s", body={})
        db.add(p)
        db.flush()
        plan_id = p.id
    d = Deliberation(
        request_task_id=req.id,
        plan_id=plan_id,
        status=status,
        rounds=1,
        changed=changed,
        cos_vendor="codex" if status == "reviewed" else None,
        critique=[{"round": 1, "point": i + 1} for i in range(len(marks))],
        marks=[{"round": 1, "point": i + 1, "mark": m} for i, m in enumerate(marks)],
        added_ms=ms,
        ratings=ratings or {},
        data_class="founder_private",
    )
    db.add(d)
    db.flush()
    return d, plan_id


def step(db, plan_id, status, qa=None):
    t = tasks.create_task(
        db, title="s", description="", assignee="engineering-director", actor="t", kind="work"
    )
    t.plan_id, t.status = plan_id, status
    if qa:
        run = Run(task_id=t.id, status="succeeded")
        db.add(run)
        db.flush()
        db.add(
            QaReview(
                task_id=t.id,
                run_id=run.id,
                round=1,
                verdict=qa,
                branch="b",
                tests_passed=qa == "pass",
                reviewer="test",
            )
        )
    db.flush()
    return t


def test_metric_queries_on_seeded_rows(org):
    with Session(engine()) as db:
        _, p1 = seed(
            db,
            changed=True,
            marks=["accepted", "rejected"],
            ms=1000,
            plan=True,
            ratings={"1.1": "up", "1.2": "down"},
        )
        _, p2 = seed(
            db, changed=False, marks=["rejected"], ms=3000, plan=True, ratings={"1.1": "up"}
        )
        seed(db, changed=False, marks=[], status="not_reviewed", ms=120000)
        a = step(db, p1, "completed", "pass")
        step(db, p1, "failed_qa", "fail")
        step(db, p2, "failed_execution")
        step(db, p2, "completed", "pass")
        db.add(Correction(text="no", actor="f", target_id=a.id, target_kind="task"))
        db.commit()
        m = deliberation.effectiveness(db)
    assert (m["plans"], m["reviewed"], m["not_reviewed"]) == (3, 2, 1)
    assert (m["points"], m["accepted"], m["acceptance_pct"]) == (3, 1, 33.3)
    assert m["changed_pct"] == 50.0
    assert (m["added_ms_p50"], m["added_ms_p95"]) == (3000, 120000)
    assert (m["thumbs_up"], m["thumbs_down"], m["thumbs_up_pct"]) == (2, 1, 66.7)
    ch, un = m["changed_outcomes"], m["unchanged_outcomes"]
    assert (ch["plans"], ch["steps"], ch["qa_first_pass_pct"], ch["failed_steps_pct"]) == (
        1,
        2,
        50.0,
        50.0,
    )
    assert ch["corrections"] == 1 and un["corrections"] == 0
    assert (un["steps"], un["qa_first_pass_pct"], un["failed_steps_pct"]) == (2, 100.0, 50.0)
    assert m["recommendation"] is None  # too few plans


@pytest.mark.parametrize(
    ("n", "accepted_every", "expected"),
    [(30, 10, True), (29, 10, False), (30, 5, False)],  # 10% / 10% (29 plans) / 20% accepted
)
def test_the_recommendation_rule(org, n, accepted_every, expected):
    with Session(engine()) as db:
        for i in range(n):
            mark = "accepted" if i % accepted_every == 0 else "rejected"
            seed(db, changed=mark == "accepted", marks=[mark])
        db.commit()
        m = deliberation.effectiveness(db)
    assert (m["recommendation"] is not None) is expected
    if expected:
        assert "turning it off" in m["recommendation"]
        assert "Chief of Staff" in weekly._cos_line(m)


def test_a_real_outcome_difference_keeps_the_cos(org):
    with Session(engine()) as db:
        for i in range(30):
            changed = i % 10 == 0
            _, pid = seed(
                db, changed=changed, marks=["accepted" if changed else "rejected"], plan=True
            )
            step(db, pid, "completed" if changed else "failed_qa")
        db.commit()
        m = deliberation.effectiveness(db)
    assert m["acceptance_pct"] == 10.0 and m["recommendation"] is None


def test_the_weekly_review_has_a_chief_of_staff_line(org):
    with Session(engine()) as db:
        seed(db, changed=True, marks=["accepted"])
        db.commit()
        now = datetime.now(UTC)
        m = weekly.metrics(db, now - timedelta(days=7), now + timedelta(seconds=1))
    line = next(x for x in weekly._lines(m) if x.startswith("Chief of Staff"))
    assert "1 of 1 plan(s) reviewed, 1 of 1 point(s) accepted (100%)" in line


# ---- API -----------------------------------------------------------------------------------------


def test_deliberation_api_and_the_founders_rating(org):
    tid = request_task()
    g, _ = talk(claude=[plan_json(), final_json([mk(1)])], codex=[critique(pt())])
    run_next(g, tid)
    h = _csrf(org)
    got = org.get(f"/api/tasks/{tid}/deliberation")
    assert got.status_code == 200 and got.json()["status"] == "reviewed"
    assert got.json()["marks"][0]["mark"] == "accepted"
    did = got.json()["id"]
    url = f"/api/deliberations/{did}/rating"
    assert org.post(url, json={"round": 1, "point": 1, "rating": "up"}).status_code == 403
    r1 = org.post(url, json={"round": 1, "point": 1, "rating": "up"}, headers=h)
    assert r1.status_code == 200 and r1.json()["ratings"] == {"1.1": "up"}
    assert (
        org.post(url, json={"round": 1, "point": 2, "rating": "up"}, headers=h).status_code == 404
    )
    assert (
        org.post(url, json={"round": 1, "point": 1, "rating": "meh"}, headers=h).status_code == 422
    )
    r2 = org.post(url, json={"round": 1, "point": 1, "rating": None}, headers=h)
    assert r2.json()["ratings"] == {}
    audit = rows(AuditLog, AuditLog.action == "deliberation.rated")
    assert [a.detail["rating"] for a in audit] == ["up", None]
    assert org.get("/api/tasks/nope/deliberation").status_code == 404
    # a task with no exchange (yet) is not an error: the task page polls it without console noise
    waiting = org.get(f"/api/tasks/{request_task()}/deliberation")
    assert waiting.status_code == 200 and waiting.json() is None
    eff = org.get("/api/usage/cos").json()
    assert eff["plans"] == 1 and eff["thumbs_up"] == 0 and eff["codex_calls"] == 1


def test_deliberation_api_needs_login(client):
    assert client.get("/api/usage/cos").status_code == 401
    assert client.get("/api/tasks/x/deliberation").status_code == 401


def test_fake_mode_shows_a_full_exchange(org):
    """The e2e stack runs on canned fake replies: they make a real exchange to look at."""
    g, provs = gw()
    for p in provs.values():
        p.canned_planning = True
    tid = request_task()
    run_next(g, tid)
    d = the_talk()
    assert (d.status, d.changed, steps(d)) == ("reviewed", True, ["draft", "critique", "final"])
    assert d.marks[0]["mark"] == "accepted"
    with Session(engine()) as db:
        assert db.scalar(
            select(Task.title).where(Task.plan_id == the_plan().id, Task.title.like("%check%"))
        )
