"""The nightly off-machine copy (S23): `git push origin main --tags` from the live tree, with the
server's existing SSH key.

One attempt per night, after the backup time: a failure is recorded and alerted, and the next try
is tomorrow (no retry storm). Never forced, repository hooks off, no key or token in the
environment. Events are the history: `push.completed|failed`."""

import logging
import subprocess
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core import control
from app.db.models import Event
from app.engineering import workspace
from app.gateway.redact import redact_text
from app.gateway.subproc import scrubbed_env
from app.org import alerts

log = logging.getLogger("aiorg.ops")
ACTOR = "operations"
PUSH_TIMEOUT_S = 120.0  # the ops tick waits for it


def _env() -> dict[str, str]:
    """An allowlisted environment (HOME gives ssh the user's key and config), never prompting."""
    return {
        **scrubbed_env(),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": workspace.ALLOWED_PROTOCOLS,
        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new",
    }


def push(tree: Path) -> str | None:
    """Pushes `main` and all tags to `origin`. Returns None, or why it failed (safe to show)."""
    argv = ["git", "-c", f"core.hooksPath={Path('/dev/null')}", "push", "origin", "main", "--tags"]
    try:
        r = subprocess.run(  # noqa: S603
            argv, cwd=tree, env=_env(), capture_output=True, timeout=PUSH_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired:
        return f"timed out after {PUSH_TIMEOUT_S:.0f} s"
    except OSError as e:
        return f"git could not run ({type(e).__name__})"
    if r.returncode == 0:
        return None
    lines = r.stderr.decode(errors="replace").strip().splitlines()
    # git's own verdict lines say more than its trailing hints
    said = [x.strip() for x in lines if x.lstrip().startswith(("!", "fatal:", "error:"))] or lines
    return redact_text("; ".join(said[:3]) or f"exit {r.returncode}")[:300]


def due(db: Session, now: datetime, start: datetime | None) -> bool:
    """`start` is today's backup time once it has passed: one attempt since then."""
    if start is None:
        return False
    tried = select(Event.id).where(
        Event.kind.in_(("push.completed", "push.failed")), Event.created_at >= start
    )
    return db.scalar(tried.limit(1)) is None


def nightly(
    db: Session, settings: Settings, now: datetime, start: datetime | None, tree: Path
) -> str | None:
    """Pushes if tonight's push is due. Nothing leaves the host during an emergency stop."""
    if not settings.git_push_enabled or control.get(db).stopped or not due(db, now, start):
        return None
    db.rollback()  # no open transaction while git talks to the network
    reason = push(tree)
    ev = Event(
        kind="push.failed" if reason else "push.completed",
        actor=ACTOR,
        payload={"reason": reason} if reason else {},
        created_at=now,
        data_class="founder_private",
    )
    db.add(ev)
    db.flush()
    if reason:
        log.warning("nightly push failed: %s", reason)
        alerts.raise_alert(
            db,
            kind="ops.push_failed",
            severity="warning",
            title="Nightly push to origin failed",
            body=f"{reason}. main and the tags are only on this server until a push works; "
            "the next try is tomorrow night.",
            link="/health",
            evidence_kind="event",
            evidence_id=ev.id,
            action_needed=True,
            dedupe_key=f"ops.push_failed:{now.date().isoformat()}",
        )
    db.commit()
    return "push failed" if reason else "push"
