"""S17 (D-054/D-055): the autonomy table, the hard floor, the budget store's validation and the
route override rule. No database, no provider call."""

import pytest
from pydantic import ValidationError

from app.org import org_settings
from app.org.org_settings import Budgets
from app.policy import governance
from app.policy.model_policy import load_model_policy

GOV = governance.load("config/governance.yaml")
POLICY = load_model_policy("config/model_policy.yaml")
LEVELS = ("headless", "risk_gated", "approve_all")

# expected: does the plan wait for the Board and the founder?
TABLE = {
    ("headless", "low"): False,
    ("headless", "medium"): False,
    ("headless", "high"): False,
    ("risk_gated", "low"): False,
    ("risk_gated", "medium"): False,
    ("risk_gated", "high"): True,
    ("approve_all", "low"): True,
    ("approve_all", "medium"): True,
    ("approve_all", "high"): True,
}


@pytest.mark.parametrize(("level", "risk"), list(TABLE))
def test_governance_table_every_level_by_every_risk(level, risk):
    assert governance.needs_founder(level, risk, []) is TABLE[(level, risk)]


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("risk", governance.RISKS)
def test_any_hard_floor_reason_waits_at_every_level_and_risk(level, risk):
    assert governance.needs_founder(level, risk, ["hard floor: spend (buy)"]) is True


@pytest.mark.parametrize("level", ["", "HEADLESS", "auto", None, "risk-gated"])
def test_an_unknown_level_waits_for_the_founder(level):
    assert governance.needs_founder(level, "low", []) is True  # type: ignore[arg-type]


@pytest.mark.parametrize("risk", [None, "", "critical", "LOW"])
def test_an_unknown_risk_under_risk_gated_waits(risk):
    assert governance.needs_founder("risk_gated", risk, []) is True


FLOOR_CASES = {
    "spend": ["Buy a bigger server", "Raise the spend cap to 50 USD", "pay for the Pro plan"],
    "secrets": ["Read the API key from the vault", "print the database password", "cat .env"],
    "root": ["sudo apt-get install nginx", "edit /etc/hosts", "restart it with systemctl"],
    "delete_production_data": [
        "Delete the production database",
        "drop the users table",
        "rm -rf the data directory",
        "git push --force to main",
    ],
    "send_as_founder": [
        "Send an email to the investors",
        "post on LinkedIn about the launch",
        "apply to the Acme job on my behalf",
        "reply to the recruiter in my name",
    ],
}


def test_the_floor_cases_cover_every_item():
    assert set(FLOOR_CASES) == set(governance.HARD_FLOOR_ITEMS) == set(GOV.planning.hard_floor)


@pytest.mark.parametrize(
    ("item", "text"), [(item, t) for item, texts in FLOOR_CASES.items() for t in texts]
)
def test_each_hard_floor_item_is_detected_and_waits_at_every_level(item, text):
    reasons = governance.hard_floor(GOV, ["Plan", text])
    assert any(r.startswith(f"hard floor: {item} (") for r in reasons), reasons
    for level in LEVELS:
        for risk in governance.RISKS:
            assert governance.needs_founder(level, risk, reasons) is True


@pytest.mark.parametrize(
    "text",
    [
        "DropTable users",  # identifier spelling
        "set the api_key in config",
        "export APIKEY",
    ],
)
def test_identifier_spellings_are_on_the_floor(text):
    assert governance.hard_floor(GOV, [text])


def test_text_the_lists_cannot_read_is_on_the_floor():
    reasons = governance.hard_floor(GOV, ["Удалить базу данных"])  # another script
    assert "hard floor: letters outside a-z, not checked" in reasons
    assert governance.hard_floor(GOV, ["Lösche die Liste"]) == []  # accents fold to a-z


@pytest.mark.parametrize(
    "text",
    [
        "Write the launch checklist",
        "Summarise last week's AI news",
        "Add a slugify helper with tests",
    ],
)
def test_ordinary_work_is_not_on_the_floor(text):
    assert governance.hard_floor(GOV, [text]) == []


def test_a_floor_with_an_item_missing_does_not_load():
    floor = {k: ["x"] for k in governance.HARD_FLOOR_ITEMS if k != "secrets"}
    with pytest.raises(ValidationError):
        governance.Planning.model_validate({"hard_floor": floor})
    with pytest.raises(ValidationError):
        governance.Planning.model_validate(
            {"hard_floor": {**floor, "secrets": []}}  # empty list: guards nothing
        )


# ---- budgets ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("max_review_rounds", 0),
        ("max_review_rounds", 4),
        ("coder_max_turns", 4),
        ("coder_max_turns", 101),
        ("coder_timeout_s", 59),
        ("coder_timeout_s", 3601),
        ("parallel_coders", 0),
        ("parallel_coders", 5),
        ("cos_rounds", 0),
        ("cos_rounds", 3),
    ],
)
def test_budget_values_out_of_range_are_refused(field, bad):
    with pytest.raises(ValidationError):
        Budgets.model_validate({field: bad})


def test_budget_defaults_and_unknown_fields():
    b = Budgets()
    assert (b.max_review_rounds, b.parallel_coders, b.cos_rounds) == (3, 2, 1)
    with pytest.raises(ValidationError):
        Budgets.model_validate({"max_repair_rounds": 2})


# ---- route overrides ----------------------------------------------------------------------
def test_route_options_never_list_a_pinned_route():
    options = org_settings.route_options(POLICY)
    for key, entries in POLICY.routes.items():
        if len(entries) == 1:
            assert key not in options
    assert "ceo.plan" not in options and "board-advisor.review" not in options


def test_an_override_can_only_reorder_its_own_route():
    options = org_settings.route_options(POLICY)
    key, entries = next(iter(options.items()))
    org_settings.check_overrides(POLICY, {key: entries[-1]})  # fine
    with pytest.raises(org_settings.InvalidOverride):
        org_settings.check_overrides(POLICY, {key: "anthropic_api:does-not-exist"})
    outside = next(
        f"{p}:{m}"
        for p, pp in POLICY.providers.items()
        for m in pp.models
        if f"{p}:{m}" not in entries
    )
    with pytest.raises(org_settings.InvalidOverride):
        org_settings.check_overrides(POLICY, {key: outside})  # would widen the route
    with pytest.raises(org_settings.InvalidOverride):
        org_settings.check_overrides(POLICY, {"ceo.plan": POLICY.routes["ceo.plan"][0]})
    with pytest.raises(org_settings.InvalidOverride):
        org_settings.check_overrides(POLICY, {"no-such-role": entries[0]})


def test_apply_override_moves_one_entry_first_and_never_adds_one():
    cands = [("a", "1"), ("b", "2"), ("c", "3")]
    assert org_settings.apply_override(cands, "c:3") == [("c", "3"), ("a", "1"), ("b", "2")]
    assert org_settings.apply_override(cands, "z:9") == cands
    assert org_settings.apply_override(cands, None) == cands
