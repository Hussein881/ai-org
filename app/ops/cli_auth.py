"""CLI sign-in watch (S16): is each vendor CLI still signed in, and when does the sign-in end?

Reads only what the CLIs' own status commands print (names and an expiry date at most) and the
gateway ledger. It never opens a credentials file and never keeps raw output: the parser returns a
state and a date. Unknown output is "unknown", not an error."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ModelUsage
from app.gateway.subproc import run_cli
from app.gateway.types import AUTH_FAILED, ProviderError

State = Literal["ok", "expiring", "failed", "unknown", "missing"]
Parsed = Literal["ok", "failed", "unknown"]

# provider name in the gateway ledger -> (label, status command)
CLIS: dict[str, tuple[str, tuple[str, ...]]] = {
    "claude_cli": ("Claude", ("claude", "auth", "status")),
    "codex_cli": ("Codex", ("codex", "login", "status")),
}
WARN_BEFORE = timedelta(hours=72)
PROBE_EVERY = timedelta(minutes=10)  # the status command is spawned this often at most
PROBE_TIMEOUT_S = 15.0

_NOT_SIGNED_IN = re.compile(
    r"(?i)not (?:currently )?(?:logged|signed) ?in|logged out|no (?:stored )?credentials"
    r"|please (?:run )?.{0,30}log ?in|not authenticated|token (?:has )?expired"
)
_SIGNED_IN = re.compile(r"(?i)(?:logged|signed) ?in|authenticated")
_EXPIRY_TEXT = re.compile(
    r"(?i)expir\w*(?: on| at)?[:\s]+"
    r"(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?)"
)
_EXPIRY_KEYS = ("expiresAt", "expires_at", "tokenExpiresAt", "expiry", "expires")


def _as_utc(value: Any) -> datetime | None:
    """An epoch (seconds or milliseconds) or an ISO string as a UTC time; anything else None."""
    when: datetime | None = None
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, int | float):
            secs = value / 1000 if value > 1e11 else value
            when = datetime.fromtimestamp(secs, UTC)
        elif isinstance(value, str):
            when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None
    if when is None or not 2000 <= when.year <= 2100:
        return None
    return when.astimezone(UTC)


def parse(output: str, code: int) -> tuple[Parsed, datetime | None]:
    """(signed-in verdict, expiry) from a status command's output. Total: never raises."""
    text = output[:4000]
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        expiry = next((e for k in _EXPIRY_KEYS if (e := _as_utc(data.get(k)))), None)
        flag = next((data[k] for k in ("loggedIn", "logged_in") if k in data), None)
        if flag is False:
            return "failed", None
        return ("ok" if flag is True and code == 0 else "unknown"), expiry
    expiry = None
    if m := _EXPIRY_TEXT.search(text):
        expiry = _as_utc(m.group(1).replace(" ", "T", 1))
    if _NOT_SIGNED_IN.search(text):
        return "failed", None
    if code == 0 and _SIGNED_IN.search(text):
        return "ok", expiry
    return "unknown", expiry


def probe(cli: str) -> dict[str, Any]:
    """Runs the CLI's status command (scrubbed environment, no prompt, short timeout)."""
    _, argv = CLIS[cli]
    try:
        code, out, err = run_cli(argv, "", PROBE_TIMEOUT_S)
    except ProviderError as e:
        return {"verdict": "missing" if e.kind == "binary_missing" else "unknown", "expires": None}
    verdict, expiry = parse(out + "\n" + err, code)
    return {"verdict": verdict, "expires": expiry.isoformat() if expiry else None}


def ledger_auth_failure(db: Session, cli: str) -> datetime | None:
    """When the newest gateway call of this CLI failed to authenticate, unless a call has worked
    since (a re-login clears it without waiting for the next status probe)."""
    failed_at = db.scalar(
        select(func.max(ModelUsage.finished_at)).where(
            ModelUsage.provider == cli, ModelUsage.error_kind == AUTH_FAILED
        )
    )
    if failed_at is None:
        return None
    worked = db.scalar(
        select(func.max(ModelUsage.finished_at)).where(
            ModelUsage.provider == cli,
            ModelUsage.outcome == "ok",
            ModelUsage.finished_at > failed_at,
        )
    )
    return None if worked else failed_at


def evaluate(
    cli: str, raw: dict[str, Any], failed_at: datetime | None, now: datetime
) -> dict[str, Any]:
    """One health-card entry. `raw` is a probe result; `failed_at` a ledger auth failure."""
    label = CLIS[cli][0]
    expires = _as_utc(raw.get("expires"))
    state: State
    reason = ""
    if raw.get("verdict") == "missing":
        state, reason = "missing", f"{label} CLI is not installed"
    elif failed_at is not None:
        state, reason = "failed", f"{label} refused a call: sign-in failed"
    elif raw.get("verdict") == "failed":
        state, reason = "failed", f"{label} CLI is signed out"
    elif expires is not None and expires <= now:
        state, reason = "failed", f"{label} sign-in expired"
    elif expires is not None and expires - now <= WARN_BEFORE:
        state, reason = "expiring", f"{label} sign-in ends soon"
    elif raw.get("verdict") == "ok":
        state = "ok"
    else:
        state, reason = "unknown", f"{label} status output not recognised"
    days = (
        round((expires - now).total_seconds() / 86400, 1) if expires and state != "failed" else None
    )
    return {
        "cli": cli,
        "label": label,
        "state": state,
        "expires_at": expires.isoformat() if expires else None,
        "days_left": days,
        "reason": reason,
        "checked_at": now.isoformat(),
    }


def watch(db: Session, cached: dict[str, dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Card entries for every CLI. The status command runs at most every PROBE_EVERY (the result
    is kept in `cached`); the ledger is read every call, so an auth failure shows within a tick."""
    out = []
    for cli in CLIS:
        hit = cached.get(cli) or {}
        stamp = _as_utc(hit.get("probed_at"))
        fresh = stamp is not None and stamp <= now and now - stamp < PROBE_EVERY
        if not fresh or hit.get("verdict") == "failed":  # a failed one is re-probed: re-login
            hit = cached[cli] = {**probe(cli), "probed_at": now.isoformat()}
        out.append(evaluate(cli, hit, ledger_auth_failure(db, cli), now))
    return out
