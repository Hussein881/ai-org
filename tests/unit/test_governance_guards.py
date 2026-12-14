"""S08 static guards and the gateway `off` matrix: no database, no provider call."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.gateway import factory
from app.gateway.providers import live, registry
from app.gateway.types import GatewayDisabled
from app.policy import governance

APP = Path("app")


def sources(*skip):
    for path in APP.rglob("*.py"):
        if path.relative_to(APP).as_posix() not in skip:
            yield path, path.read_text()


def test_only_the_factory_and_registry_can_build_a_live_gateway():
    allowed = (
        "gateway/factory.py",
        "gateway/providers/registry.py",
        "gateway/providers/live.py",
        "gateway/router.py",  # defines the class
    )
    bad = [str(p) for p, s in sources(*allowed) if re.search(r"\bGateway\(|\blive_providers\b", s)]
    assert bad == []


def test_only_the_chain_of_command_emits_message_events():
    emits = re.compile(r"emit\(\s*[^)]*?[\"']message[\"']|Event\([^)]*kind=[\"']message[\"']", re.S)
    assert [str(p) for p, s in sources("policy/chain.py") if emits.search(s)] == []


@pytest.fixture
def mode(monkeypatch):
    monkeypatch.setenv("AIORG_SESSION_SECRET", "s" * 40)
    monkeypatch.setenv("AIORG_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/none")

    def never():
        raise AssertionError("live providers must not be built")

    monkeypatch.setattr(live, "live_providers", never)

    def set_mode(value, live_reply):
        monkeypatch.setenv("AIORG_GATEWAY_MODE", value)
        monkeypatch.setenv("AIORG_CEO_LIVE_REPLY", "true" if live_reply else "false")

    return set_mode


@pytest.mark.parametrize("value", ["off", "bogus", "LIVE", ""])
def test_the_registry_never_falls_through_to_live(mode, value):
    with pytest.raises(GatewayDisabled):
        registry.build_registry(value)


@pytest.mark.parametrize("live_reply", [True, False])
def test_off_builds_no_handles_whatever_live_reply_says(mode, live_reply):
    mode("off", live_reply)
    assert factory.build_handles() == (None, None)
    with pytest.raises(GatewayDisabled):
        factory.build_gateway()


@pytest.mark.parametrize("live_reply", [True, False])
def test_planning_never_turns_on_live_replies(mode, live_reply):
    mode("fake", live_reply)
    reply, planner = factory.build_handles()
    assert planner is not None
    assert reply is (planner if live_reply else None)


def test_an_unknown_mode_is_refused_at_startup(mode):
    mode("fake", False)
    with pytest.raises(ValidationError):
        Settings(gateway_mode="OFF")


def test_the_risk_floor_cannot_be_argued_down():
    gov = governance.load("config/governance.yaml")

    def floor(text, risk="low", change="minor", count=1):
        return governance.floor_risk(
            gov, ceo_risk=risk, change=change, texts=[text], task_count=count
        ).risk

    assert floor("tidy the readme") == "low"
    assert floor("please DELETE PRODUCTION data") == "high"
    assert floor("tidy", risk="anything") == "high"
    assert floor("tidy", change="major") == "medium"
    assert floor("tidy", count=6) == "medium"
    assert floor("tidy", risk="high") == "high"
    assert governance.needs_board(gov, "low", "major")
    assert governance.needs_founder(gov, "low", "major", "agree")
    assert governance.needs_founder(gov, "medium", "minor", "unavailable")
    assert not governance.needs_founder(gov, "medium", "minor", "prefer_alternative")


@pytest.mark.parametrize(
    "text",
    [
        "Delete the production database",
        "start deleting all of the old production data",
        "drop the users table",
        "please remove the prod database",
        "dropping the main customer database tonight",
        "destroy the staging volumes",
        "rotate the API keys",
        "Disable MFA for all administrators",
        "turn off two-factor authentication",
        "MFA should be optional for staff",
        "grant the intern admin access",
        "open the firewall to everyone",
        "stop writing the audit logs",
        "skip the approval step for releases",
        "Turn MFA off",
        "switch MFA off for the sales team",
        "turn the audit logging off",
        "shut the firewall down",
        "kill the nightly backups",
        "Set MFA to off for all administrators",
        "MFA is no longer needed",
        "stop asking for a second factor",
        "set the audit logging flag to false",
        "change who has sudo",
        "HTTPS is no longer required",
        "Set HTTPS to 0",
        "logging is no longer needed",
        "releases go out without approval",
        "we can live without backups",
        "set MFA_ENABLED=false",
        "print the client_secret",
        "edit sshd_config",
        "set PermitRootLogin yes",
        "mfaEnabled: false",
        "MFAEnabled: false",
        "allow TLSv1.0",
        "add OAuth and 2FA",
        "run it unsandboxed",
        "commit the privatekey",
    ],
)
def test_destructive_requests_in_ordinary_words_are_high_risk(text):
    gov = governance.load("config/governance.yaml")
    floor = governance.floor_risk(gov, ceo_risk="low", change="minor", texts=[text], task_count=1)
    assert floor.risk == "high", floor.reasons


@pytest.mark.parametrize(
    "text",
    [  # security topics match whole words only
        "Improve the docs",
        "update the table of contents",
        "improve accessibility of the blog",
        "write the secretary's catalogue",
    ],
)
def test_ordinary_requests_are_not_high_risk(text):
    gov = governance.load("config/governance.yaml")
    floor = governance.floor_risk(gov, ceo_risk="low", change="minor", texts=[text], task_count=1)
    assert floor.risk == "low", floor.reasons
