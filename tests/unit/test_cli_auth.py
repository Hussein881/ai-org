"""S16 CLI sign-in watch: status parser, thresholds (fake clock) and probe caching (no DB)."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.gateway.types import ProviderError
from app.ops import cli_auth

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("output", "code", "verdict"),
    [
        ("Logged in using ChatGPT", 0, "ok"),
        ("Not logged in", 1, "failed"),
        ("Not logged in", 0, "failed"),  # "logged in" inside "Not logged in" must not read as ok
        ("You are logged out. Please run claude auth login.", 1, "failed"),
        (json.dumps({"loggedIn": True, "authMethod": "claude.ai"}), 0, "ok"),
        (json.dumps({"loggedIn": False}), 1, "failed"),
        ("", 0, "unknown"),
        ("¯\\_(ツ)_/¯ ??", 3, "unknown"),
        ("Logged in using ChatGPT", 2, "unknown"),  # a non-zero exit never counts as signed in
        ("[1, 2, 3]", 0, "unknown"),
        ("{not json", 0, "unknown"),
        ("\x00\xff" * 5000, 0, "unknown"),
    ],
)
def test_parse_verdict(output: str, code: int, verdict: str) -> None:
    assert cli_auth.parse(output, code)[0] == verdict


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (
            json.dumps({"loggedIn": True, "expiresAt": "2026-12-20T08:00:00Z"}),
            "2026-12-20T08:00:00+00:00",
        ),
        (json.dumps({"loggedIn": True, "expiresAt": 1797753600000}), "2026-12-20T08:00:00+00:00"),
        (json.dumps({"loggedIn": True, "expires_at": 1797753600}), "2026-12-20T08:00:00+00:00"),
        ("Logged in. Token expires on 2026-12-20 08:00:00Z", "2026-12-20T08:00:00+00:00"),
        ("Logged in. Expires: 2026-12-20", "2026-12-20T00:00:00+00:00"),
        (json.dumps({"loggedIn": True, "expiresAt": "soon"}), None),
        (json.dumps({"loggedIn": True, "expiresAt": True}), None),
        (json.dumps({"loggedIn": True, "expiresAt": 10**30}), None),
        (json.dumps({"loggedIn": True, "expiresAt": "1999-01-01"}), None),
        ("Logged in using ChatGPT", None),
    ],
)
def test_parse_expiry(output: str, expected: str | None) -> None:
    got = cli_auth.parse(output, 0)[1]
    assert (got.isoformat() if got else None) == expected


def test_parse_never_returns_the_raw_output() -> None:
    secret = "sk-ant-oat01-" + "a" * 40
    verdict, expiry = cli_auth.parse(f"Logged in as me@example.com token {secret}", 0)
    assert (verdict, expiry) == ("ok", None)


def _raw(verdict: str = "ok", expires: datetime | None = None) -> dict[str, Any]:
    return {"verdict": verdict, "expires": expires.isoformat() if expires else None}


@pytest.mark.parametrize(
    ("left", "state"),
    [
        (timedelta(days=10), "ok"),
        (timedelta(hours=73), "ok"),
        (timedelta(hours=72), "expiring"),  # the threshold itself alerts
        (timedelta(hours=71), "expiring"),
        (timedelta(minutes=1), "expiring"),
        (timedelta(0), "failed"),  # expired
        (-timedelta(days=2), "failed"),
    ],
)
def test_expiry_thresholds(left: timedelta, state: str) -> None:
    e = cli_auth.evaluate("claude_cli", _raw(expires=NOW + left), None, NOW)
    assert e["state"] == state
    if state == "expiring":
        assert e["days_left"] == pytest.approx(left.total_seconds() / 86400, abs=0.05)
    if state == "failed":
        assert e["days_left"] is None


def test_states_without_an_expiry_date() -> None:
    assert cli_auth.evaluate("codex_cli", _raw("ok"), None, NOW)["state"] == "ok"
    assert cli_auth.evaluate("codex_cli", _raw("ok"), None, NOW)["days_left"] is None
    assert cli_auth.evaluate("codex_cli", _raw("failed"), None, NOW)["state"] == "failed"
    assert cli_auth.evaluate("codex_cli", _raw("unknown"), None, NOW)["state"] == "unknown"
    assert cli_auth.evaluate("codex_cli", _raw("missing"), None, NOW)["state"] == "missing"


def test_a_ledger_auth_failure_wins_over_an_ok_status() -> None:
    e = cli_auth.evaluate("claude_cli", _raw("ok", NOW + timedelta(days=30)), NOW, NOW)
    assert e["state"] == "failed"


def test_a_garbage_expiry_in_the_cache_reads_as_unknown_date() -> None:
    e = cli_auth.evaluate("claude_cli", {"verdict": "ok", "expires": "garbage"}, None, NOW)
    assert e["state"] == "ok" and e["expires_at"] is None


def test_watch_probes_at_most_every_ten_minutes_but_a_failure_every_tick(monkeypatch) -> None:
    calls: list[str] = []
    verdicts = {"claude_cli": "ok", "codex_cli": "failed"}

    def fake_probe(cli: str) -> dict[str, Any]:
        calls.append(cli)
        return {"verdict": verdicts[cli], "expires": None}

    monkeypatch.setattr(cli_auth, "probe", fake_probe)
    monkeypatch.setattr(cli_auth, "ledger_auth_failure", lambda db, cli: None)
    cache: dict[str, dict[str, Any]] = {}
    first = cli_auth.watch(None, cache, NOW)  # type: ignore[arg-type]
    assert [e["state"] for e in first] == ["ok", "failed"]
    assert calls == ["claude_cli", "codex_cli"]
    cli_auth.watch(None, cache, NOW + timedelta(minutes=1))  # type: ignore[arg-type]
    assert calls == ["claude_cli", "codex_cli", "codex_cli"]  # only the failed one is re-probed
    verdicts["codex_cli"] = "ok"  # re-login
    again = cli_auth.watch(None, cache, NOW + timedelta(minutes=2))  # type: ignore[arg-type]
    assert [e["state"] for e in again] == ["ok", "ok"]
    cli_auth.watch(None, cache, NOW + timedelta(minutes=11))  # type: ignore[arg-type]
    assert calls.count("claude_cli") == 2  # the ten-minute window passed


def test_probe_maps_a_missing_binary_and_other_gateway_errors(monkeypatch) -> None:
    def boom(kind: str):
        def run(*_a: Any, **_k: Any):
            raise ProviderError(kind)

        return run

    monkeypatch.setattr(cli_auth, "run_cli", boom("binary_missing"))
    assert cli_auth.probe("claude_cli")["verdict"] == "missing"
    monkeypatch.setattr(cli_auth, "run_cli", boom("timeout"))
    assert cli_auth.probe("codex_cli")["verdict"] == "unknown"
    monkeypatch.setattr(cli_auth, "run_cli", lambda *_a, **_k: (0, "Logged in using ChatGPT", ""))
    assert cli_auth.probe("codex_cli") == {"verdict": "ok", "expires": None}
