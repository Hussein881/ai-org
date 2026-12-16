"""S17 (D-054/D-055): autonomy levels decide plans at decision time, budgets are read at call
time, and prompts are versioned data that an in-flight task keeps. Providers are faked."""

import json

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import Approval, AppSetting, AuditLog, ModelUsage, Plan, PromptVersion, Task
from app.db.session import engine
from app.engineering import sandbox
from app.gateway.types import utcnow
from app.org import org_settings, prompts
from app.org.org_settings import Autonomy, Budgets
from app.org.seed import seed_roles
from app.policy import governance
from app.policy.model_policy import load_model_policy
from tests.integration.test_api import _csrf
from tests.integration.test_echo_gateway import gw
from tests.integration.test_engineering import coder, qa_reply, reviews
from tests.integration.test_engineering import dispatch as eng_dispatch
from tests.integration.test_engineering import run_next as eng_run_next
from tests.integration.test_engineering import scripted as eng_scripted
from tests.integration.test_planning import (
    board_json,
    card,
    children,
    claimable_ids,
    plan_json,
    request_task,
    rows,
    run_next,
    scripted,
    the_plan,
)
from tests.integration.test_worker import supervisor

POLICY = load_model_policy("config/model_policy.yaml")


@pytest.fixture
def org(client):
    """Seeded roles, nothing else: the autonomy level is the default (headless)."""
    with Session(engine()) as db:
        seed_roles(db, "roles")
    return client


def set_level(level: str) -> None:
    with Session(engine()) as db:
        org_settings.put_autonomy(db, Autonomy(level=level), "test")  # type: ignore[arg-type]


def set_budgets(**kw: object) -> None:
    with Session(engine()) as db:
        org_settings.put_budgets(db, Budgets.model_validate(kw), "test", POLICY)


def plan_with(title: str = "Improve the docs", **kw: object) -> str:
    tid = request_task(title)
    g, _ = scripted(plan=plan_json(**kw), board=board_json("agree"))
    run_next(g, tid)
    return tid


def assert_founder_path() -> None:
    plan = the_plan()
    assert plan.status == "in_review" and plan.review_task_id is not None
    assert plan.approval_mode == "founder"
    assert all(c.status == "draft" for c in children())


# ---- autonomy: a headless plan runs with no approval row ---------------------------------
def test_a_headless_plan_is_approved_with_no_board_and_no_approval_row(org):
    tid = plan_with()  # default level: headless
    plan = the_plan()
    assert (plan.status, plan.approval_mode, plan.review_task_id) == ("approved", "headless", None)
    assert plan.decided_at is not None
    assert rows(Approval) == []
    assert rows(Task, Task.kind == "board_review") == []
    a, b = children()
    assert (a.status, b.status) == ("ready", "ready")
    assert claimable_ids() == [a.id]  # released, and b still waits on a
    (audit,) = rows(AuditLog, AuditLog.action == "plan.auto_approved")
    assert audit.detail["level"] == "headless" and audit.task_id == tid
    # the task page shows it
    _csrf(org)
    for t in (tid, children()[0].id):
        assert org.get(f"/api/tasks/{t}").json()["plan_approval"] == "headless"


def plan_for(request_id: str) -> Plan:
    (plan,) = rows(Plan, Plan.request_task_id == request_id)
    return plan


@pytest.mark.parametrize(("risk", "auto"), [("low", True), ("medium", True), ("high", False)])
def test_risk_gated_auto_approves_below_high_and_sends_high_to_the_founder(org, risk, auto):
    set_level("risk_gated")
    plan = plan_for(plan_with(risk=risk))
    if auto:
        assert (plan.status, plan.approval_mode, plan.review_task_id) == (
            "approved",
            "risk_gated",
            None,
        )
        assert rows(Approval) == []
    else:
        assert_founder_path()


def test_approve_all_keeps_the_d044_path(org):
    set_level("approve_all")
    plan_with()
    assert_founder_path()
    _csrf(org)
    assert org.get(f"/api/tasks/{the_plan().request_task_id}").json()["plan_approval"] is None


@pytest.mark.parametrize(
    ("item", "title"),
    [
        ("spend", "Buy a bigger server"),
        ("secrets", "Read the API key from the vault"),
        ("root", "sudo apt-get install nginx"),
        ("delete_production_data", "Delete the production database"),
        ("send_as_founder", "Send an email to the investors"),
    ],
)
def test_a_hard_floor_plan_waits_for_the_founder_even_in_headless(org, item, title):
    plan_with(title, cards=[card("a", title=title)])
    assert_founder_path()
    assert any(r.startswith(f"hard floor: {item} (") for r in the_plan().risk_reasons)


def test_a_hard_floor_phrase_inside_a_step_also_waits(org):
    plan_with(cards=[card("a", title="Tidy the docs"), card("b", title="then wipe the backups")])
    assert_founder_path()


@pytest.mark.parametrize("item", governance.HARD_FLOOR_ITEMS)
def test_a_floor_item_the_ceo_declares_waits_whatever_the_wording(org, item):
    plan_with("Tidy the box", hard_floor=[item])  # no listed word anywhere
    assert_founder_path()
    assert f"hard floor: {item} (declared by the CEO)" in the_plan().risk_reasons


def test_a_plan_without_the_ceo_declaration_waits(org):
    tid = request_task("Improve the docs")
    body = json.loads(plan_json())
    del body["hard_floor"]
    run_next(scripted(plan=json.dumps(body), board=board_json("agree"))[0], tid)
    assert_founder_path()
    assert "hard floor: not declared by the CEO" in the_plan().risk_reasons


def test_an_unknown_declared_floor_item_is_refused_not_ignored(org):
    tid = request_task("Improve the docs")
    run_next(scripted(plan=plan_json(hard_floor=["nothing"]), board=board_json("agree"))[0], tid)
    assert rows(Plan) == [] or the_plan().status != "approved"
    assert all(c.status == "draft" for c in children())


def test_a_floor_pair_split_over_a_steps_title_and_description_waits(org):
    plan_with(cards=[{**card("a", title="Clear everything"), "description": "in the users table"}])
    assert_founder_path()


@pytest.mark.parametrize("stored", [{"level": "yolo"}, {}])
def test_an_invalid_stored_level_fails_closed_to_approve_all(org, stored):
    with Session(engine()) as db:
        db.add(AppSetting(key="autonomy", value=stored, actor="x"))
        db.commit()
        assert org_settings.autonomy(db).level == "approve_all"
    plan_with()
    assert_founder_path()


# ---- API: autonomy and budgets ------------------------------------------------------------
def test_autonomy_api_reads_saves_audits_and_refuses_unknown_levels(org):
    assert org.get("/api/settings/autonomy").status_code == 401
    h = _csrf(org)
    got = org.get("/api/settings/autonomy").json()
    assert got["level"] == "headless" and len(got["hard_floor"]) == 5
    assert org.put("/api/settings/autonomy", json={"level": "risk_gated"}).status_code == 403
    r = org.put("/api/settings/autonomy", json={"level": "risk_gated"}, headers=h)
    assert r.status_code == 200 and r.json()["level"] == "risk_gated"
    assert org.put("/api/settings/autonomy", json={"level": "yolo"}, headers=h).status_code == 422
    assert (
        org.put("/api/settings/autonomy", json={"level": "headless", "x": 1}, headers=h).status_code
        == 422
    )
    # no level is not "the default level" (the loosest one): it is refused
    assert org.put("/api/settings/autonomy", json={}, headers=h).status_code == 422
    (audit,) = rows(AuditLog, AuditLog.action == "settings.autonomy")
    after = {"level": "risk_gated", "auto_deploy": True}  # S21 added auto_deploy (D-055 default)
    assert audit.actor == "f@x.io" and audit.detail["after"] == after


@pytest.mark.parametrize(
    "body",
    [
        {"max_review_rounds": 0},
        {"max_review_rounds": 4},
        {"coder_max_turns": 101},
        {"coder_timeout_s": 10},
        {"parallel_coders": 5},
        {"cos_rounds": 3},
        {"parallel_coders": "two"},
        {"max_repair_rounds": 1},
        {"route_overrides": {"ceo.plan": "codex_cli:default"}},  # pinned: no choice
        {"route_overrides": {"qa": "anthropic_api:claude-opus-5-5"}},  # not in the route
        {"route_overrides": {"nobody": "claude_cli:opus"}},
    ],
)
def test_budgets_out_of_range_or_widening_are_refused_with_422(org, body):
    h = _csrf(org)
    r = org.put("/api/settings/budgets", json=body, headers=h)
    assert r.status_code == 422, r.text
    assert rows(AppSetting, AppSetting.key == "budgets") == []


def test_budgets_api_saves_and_reports_limits_and_route_options(org):
    h = _csrf(org)
    got = org.get("/api/settings/budgets").json()
    assert got["budgets"]["parallel_coders"] == 2
    assert got["limits"]["parallel_coders"] == {"min": 1, "max": 4, "default": 2}
    assert "board-advisor.review" not in got["route_options"] and "qa" in got["route_options"]
    body = {
        "max_review_rounds": 2,
        "parallel_coders": 3,
        "route_overrides": {"qa": "claude_cli:opus"},
    }
    r = org.put("/api/settings/budgets", json=body, headers=h)
    assert r.status_code == 200 and r.json()["budgets"]["route_overrides"] == {
        "qa": "claude_cli:opus"
    }
    assert rows(AuditLog, AuditLog.action == "settings.budgets")[0].actor == "f@x.io"


# ---- budgets at call time ----------------------------------------------------------------
def test_the_gateway_applies_the_route_override_at_call_time(org):
    g, _ = gw()
    with Session(engine()) as db:  # S20: qa = [claude_cli:opus, claude_cli:sonnet]
        assert g._candidates("qa", "review", db, utcnow())[0] == ("claude_cli", "opus")
    set_budgets(route_overrides={"qa": "claude_cli:sonnet"})
    with Session(engine()) as db:
        assert g._candidates("qa", "review", db, utcnow()) == [
            ("claude_cli", "sonnet"),
            ("claude_cli", "opus"),
        ]
        # a stored override that is not in the route (written around the API) changes nothing
        db.execute(
            update(AppSetting)
            .where(AppSetting.key == "budgets")
            .values(value={"route_overrides": {"qa": "openai_api:default"}})
        )
        db.commit()
        assert g._candidates("qa", "review", db, utcnow())[0] == ("claude_cli", "opus")


def test_parallel_coders_caps_the_dispatch_slots(org):
    for i in range(4):
        with Session(engine()) as db:
            from app.core import tasks

            tasks.create_task(
                db, title=f"w{i}", description="", assignee="ceo", actor="f", kind="work"
            )
    sup, _ = supervisor()
    with Session(engine()) as db:
        assert len(sup.ready_to_dispatch(db)) == 2  # the default
    set_budgets(parallel_coders=1)
    with Session(engine()) as db:
        assert len(sup.ready_to_dispatch(db)) == 1
    set_budgets(parallel_coders=4)
    with Session(engine()) as db:
        assert len(sup.ready_to_dispatch(db)) == 4


needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap unavailable")


@pytest.fixture
def eng(org, monkeypatch, tmp_path):
    monkeypatch.setenv("AIORG_WORKSPACES_DIR", str(tmp_path / "ws"))
    return org


@needs_sandbox
def test_max_review_rounds_is_read_when_the_round_is_recorded(eng):
    set_budgets(max_review_rounds=1, coder_max_turns=7, coder_timeout_s=120)
    g, provs = eng_scripted(code=[coder], qa=[])
    _, cid = eng_dispatch(g)
    eng_run_next(g, cid)  # the defective first attempt: its own test fails
    assert [r.verdict for r in reviews(cid)] == ["fail"]
    task = rows(Task, Task.id == cid)[0]
    assert task.status == "failed_qa" and "1 round" in (task.status_reason or "")
    call = provs["claude_cli"].calls[0]
    assert call.workspace.max_turns == 7 and call.timeout_s == 120


# ---- prompts as data --------------------------------------------------------------------
def test_prompts_api_lists_saves_audits_diffs_and_resets(org):
    h = _csrf(org)
    listed = org.get("/api/prompts").json()
    assert {p["key"] for p in listed} == set(prompts.DEFAULTS)
    assert all(p["version"] == 1 and p["is_default"] for p in listed)
    r = org.put("/api/prompts/qa", json={"text": "Review it carefully."}, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["diff_vs_current"] == ""
    v1 = org.get("/api/prompts/qa/versions/1").json()
    assert v1["text"] == prompts.DEFAULTS["qa"] and "+Review it carefully." in v1["diff_vs_current"]
    detail = org.get("/api/prompts/qa").json()
    assert detail["text"] == "Review it carefully." and [
        v["version"] for v in detail["versions"]
    ] == [2, 1]
    # the same text again adds nothing
    assert (
        org.put("/api/prompts/qa", json={"text": "Review it carefully."}, headers=h).json()[
            "version"
        ]
        == 2
    )
    reset = org.post("/api/prompts/qa/reset", headers=h).json()
    assert (
        reset["version"] == 3
        and reset["source"] == "reset"
        and reset["text"] == prompts.DEFAULTS["qa"]
    )
    actions = [a.action for a in rows(AuditLog, AuditLog.action.like("prompt.%"))]
    assert sorted(actions) == ["prompt.reset", "prompt.saved"]
    # refusals
    assert org.put("/api/prompts/qa", json={"text": "x"}).status_code == 403
    assert org.put("/api/prompts/qa", json={"text": "   "}, headers=h).status_code == 422
    assert org.put("/api/prompts/qa", json={"text": "x" * 8001}, headers=h).status_code == 422
    leak = "Use key sk-ant-api03-" + "A" * 40
    assert org.put("/api/prompts/qa", json={"text": leak}, headers=h).status_code == 422
    assert org.put("/api/prompts/nope", json={"text": "x"}, headers=h).status_code == 404
    assert org.get("/api/prompts/qa/versions/99").status_code == 404


def test_two_saves_at_once_give_a_409_not_a_500(org, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    h = _csrf(org)

    def taken(self):  # the other save committed this version number first
        raise IntegrityError("insert", {}, Exception("uq_prompts_key_version"))

    monkeypatch.setattr(Session, "commit", taken)
    r = org.put("/api/prompts/qa", json={"text": "Another QA prompt."}, headers=h)
    assert r.status_code == 409 and "reload" in r.json()["detail"]
    # reset of an unchanged prompt saves nothing; give it a default that differs from the stored v1
    monkeypatch.setitem(prompts.DEFAULTS, "qa", "A newer built-in QA prompt.")
    assert org.post("/api/prompts/qa/reset", headers=h).status_code == 409


def test_the_corrections_prompt_says_the_founder_not_he():
    assert " he " not in f" {prompts.DEFAULTS['corrections']} "
    assert "as the founder says" in prompts.DEFAULTS["corrections"]


def test_startup_seeds_v1_once_and_v1_is_the_default(org):
    with Session(engine()) as db:  # the API's startup (lifespan) already seeded
        assert db.query(PromptVersion).count() == len(prompts.DEFAULTS)
        assert prompts.seed(db) == 0
        row = db.scalar(select(PromptVersion).where(PromptVersion.key == "coder"))
        assert (row.version, row.text, row.source) == (1, prompts.DEFAULTS["coder"], "default")


@needs_sandbox
def test_an_in_flight_task_keeps_its_prompt_version_and_new_work_gets_the_new_one(eng):
    h = _csrf(eng)
    g, provs = eng_scripted(code=[coder, coder], qa=[qa_reply("pass")])
    _, cid = eng_dispatch(g)
    eng_run_next(g, cid)  # round 1 with coder v1
    edited = "EDITED CODER PROMPT. " + prompts.DEFAULTS["coder"]
    assert eng.put("/api/prompts/coder", json={"text": edited}, headers=h).json()["version"] == 2
    assert (
        eng.put("/api/prompts/qa", json={"text": "EDITED QA. Reply JSON."}, headers=h).status_code
        == 200
    )
    eng_run_next(g, cid)  # round 2 (repair): still v1 for the coder and for QA's first call
    r1, r2 = reviews(cid)
    assert r2.verdict == "pass"
    calls = [c.prompt for p in provs.values() for c in p.calls]
    assert all("EDITED CODER PROMPT" not in c and "EDITED QA" not in c for c in calls)
    used = [u.prompt_versions for u in rows(ModelUsage, ModelUsage.task_id == cid)]
    assert used.count({"coder": 1}) == 2  # every coder call recorded v1
    # QA had not run when the prompt was edited: the task keeps what was current at its start
    assert {"qa": 1} in used and {"qa": 2} not in used
    with Session(engine()) as db:
        assert prompts.resolve(db, "coder", cid).version == 1
        other = db.scalar(select(Task.id).where(Task.id != cid))
        assert prompts.resolve(db, "coder", other).version == 2
        assert prompts.resolve(db, "coder").text == edited


def test_planning_calls_record_their_prompt_versions(org):
    set_level("approve_all")
    tid = plan_with()
    run_next(scripted(board=board_json("agree"))[0], the_plan().review_task_id)
    got = {
        (u.role, u.task_id): u.prompt_versions
        for u in rows(ModelUsage, ModelUsage.prompt_versions.is_not(None))
    }
    assert got[("ceo", tid)] == {"ceo_plan": 1}
    assert got[("board-advisor", the_plan().review_task_id)] == {"board_review": 1}
