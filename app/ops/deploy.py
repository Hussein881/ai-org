"""ai-org deploys itself after a local merge (S21, D-055; RUNBOOK §4 deploy, §5 rollback).

Flow: a passed ai-org task is merged into the trusted bare's default branch (`results.deliver`),
and `request()` records that a deploy is owed. The worker's ops tick (`tick()`) starts it only
when Settings > Autonomy `auto_deploy` is on, no task is active or queued, and the live working
tree is on the default branch and clean. While a deploy runs, the supervisor dispatches nothing
(`blocks_dispatch`). The deploy itself runs as a child process (`python -m app.ops.deploy run`):

  backup -> tag the running image as pre-deploy -> build the new image from the merged commit ->
  rehearsal on a copy of the backup (nothing live touched) -> fast-forward the live tree -> tag the
  new image -> compose up -> health check -> record -> restart the worker (the last step; it ends
  this process, which belongs to the worker's unit).

A failure before the live tree is touched only records `failed`. A failure after it rolls back:
stop the API, reset the live tree to the old commit, restore the pre-deploy backup, re-tag the old
image, compose up, health check, record `rolled_back` (or `failed` with a critical alert when the
rollback itself fails), restart the worker. After `failed`/`rolled_back` further deploys are held
until the founder saves Settings > Autonomy again (the broken commit would otherwise loop).

Every command goes through an injectable `Runner`, so tests drive the whole flow without docker.
State: the `deploy` row in `app_settings` (current/last deploy); history: `deploy.*` events.
"""

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core import control
from app.db.models import AppSetting, AuditLog, Event, Task
from app.engineering import repos, workspace
from app.gateway.redact import redact_text
from app.ops.hostenv import database_url
from app.org import org_settings
from app.org.alerts import raise_alert

log = logging.getLogger("aiorg.deploy")
KEY = "deploy"
ACTOR = "operations"
LINK = "/health"
AI_ORG_ID = repos.AI_ORG_ID
FINAL = ("deployed", "rolled_back", "failed")
HOLDING = ("rolled_back", "failed")  # a new request waits for the founder after these
LIVE_TREE = Path(__file__).resolve().parents[2]  # the worker runs from this working tree
PRE = "pre-deploy"
PROBE = (
    "import urllib.request as u, sys\n"
    "h = u.urlopen('http://127.0.0.1:8000/api/health', timeout=5).read()\n"
    "i = u.urlopen('http://127.0.0.1:8000/', timeout=5).read()\n"
    "sys.exit(0 if b'ok' in h and b'<div id=\"root\"' in i else 1)\n"
)
_STAMP = re.compile(r"^backup (\d{8}T\d{6}Z):", re.M)
RESTART = ["sudo", "-n", "systemctl", "restart", "aiorg-worker.service"]  # D-036 allowlist


class DeployError(Exception):
    """A step failed. The message names the step; it is safe to show."""


class Runner(Protocol):
    def __call__(
        self, argv: list[str], cwd: Path, timeout: float, stdin: Path | None = None
    ) -> tuple[int, str]: ...


def default_runner(
    argv: list[str], cwd: Path, timeout: float, stdin: Path | None = None
) -> tuple[int, str]:
    """Runs on the host with the worker's own environment. Returns (exit code, output tail)."""
    fin = stdin.open("rb") if stdin is not None else subprocess.DEVNULL
    try:
        r = subprocess.run(  # noqa: S603
            argv, cwd=cwd, stdin=fin, capture_output=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {int(timeout)} s"
    except OSError as e:
        return 127, type(e).__name__
    finally:
        if stdin is not None and not isinstance(fin, int):
            fin.close()
    out = (r.stdout + r.stderr).decode(errors="replace")
    return r.returncode, out[-4000:]


# ---- state ---------------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(UTC)


def load(db: Session) -> dict[str, Any] | None:
    row = db.get(AppSetting, KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else None


def _save(db: Session, value: dict[str, Any]) -> None:
    row = db.get(AppSetting, KEY, with_for_update=True)
    if row is None:
        db.add(AppSetting(key=KEY, value=value, actor=ACTOR))
    else:
        row.value, row.actor, row.updated_at = value, ACTOR, _now()


def blocks_dispatch(db: Session) -> bool:
    """True while a deploy runs: the supervisor starts no task (the API and DB may restart)."""
    cur = load(db)
    return cur is not None and cur.get("state") == "running"


def busy(db: Session) -> bool:
    """A task is active or a task job is queued or running."""
    q = select(func.count()).select_from(Task).where(Task.status.in_(control.ACTIVE))
    active = db.scalar(q)
    jobs = db.execute(
        text(
            "select count(*) from procrastinate_jobs "
            "where queue_name = 'agent' and status in ('todo', 'doing')"
        )
    ).scalar_one()
    return bool(active) or bool(jobs)


def request(db: Session, task_id: str, commit: str) -> None:
    """A merge into ai-org's default branch owes a deploy. Joins the caller's transaction."""
    cur = load(db) or {}
    at = _now().isoformat()
    if cur.get("state") == "running":  # this commit came after the running deploy picked its own
        _save(db, {**cur, "again": {"task_id": task_id, "commit": commit, "at": at}})
    else:  # `last` stays: the hold rule and the Health card read it
        keep = {"last": cur["last"]} if "last" in cur else {}
        new = {"state": "requested", "task_id": task_id, "commit": commit, "requested_at": at}
        _save(db, {**new, **keep})
    payload = {"commit": commit, "task_id": task_id}
    db.add(Event(kind="deploy.requested", actor=ACTOR, payload=payload))


def held(db: Session, cur: dict[str, Any]) -> bool:
    """After a failed or rolled-back deploy, wait until the founder saves Settings > Autonomy.
    (Also read by the Health API so the Autonomy page can offer the save that releases it.)"""
    last = cur.get("last")
    if not isinstance(last, dict) or last.get("state") not in HOLDING:
        return False
    row = db.get(AppSetting, org_settings.AUTONOMY_KEY)
    finished = datetime.fromisoformat(str(last.get("finished_at")))
    return row is None or row.updated_at <= finished


def live_problem(live: Path, branch: str) -> str | None:
    """Why the live tree can't be fast-forwarded now (None = it can)."""
    try:
        head = workspace.git(["symbolic-ref", "--short", "-q", "HEAD"], live).decode().strip()
        dirty = workspace.git(["status", "--porcelain", "--untracked-files=no"], live).strip()
    except workspace.WorkspaceError:
        return "the live tree is not a readable git checkout"
    if head != branch:
        return f"the live tree is on {head or 'a detached HEAD'}, not {branch}"
    if dirty:
        return "the live tree has uncommitted changes"
    return None


def _wait(db: Session, cur: dict[str, Any], why: str) -> None:
    if cur.get("waiting") != why:
        _save(db, {**cur, "waiting": why})
        db.commit()


Spawn = Callable[[Settings], subprocess.Popen[bytes]]


def spawn(settings: Settings) -> subprocess.Popen[bytes]:
    log_dir = Path(settings.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "deploy.log").open("ab") as out:
        return subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "app.ops.deploy", "run"],
            cwd=LIVE_TREE,
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )


def tick(
    db: Session,
    settings: Settings,
    proc: subprocess.Popen[bytes] | None,
    live: Path = LIVE_TREE,
    start: Spawn = spawn,
) -> subprocess.Popen[bytes] | None:
    """Called each ops tick. Returns the deploy child process this worker is watching, if any."""
    cur = load(db)
    if cur is None:
        return None
    if cur.get("state") == "running":
        code = None if proc is None else proc.poll()
        if proc is not None and code is None:
            return proc
        why = (
            "the deploy process ended without a result (the worker restarted during it)"
            if proc is None
            else f"the deploy process ended with exit code {code} without a result"
        )
        finish(db, cur, "failed", why, touched=None)
        return None
    if cur.get("state") != "requested":
        return None
    if not org_settings.autonomy(db).auto_deploy:
        _wait(db, cur, "auto-deploy is off in Settings > Autonomy")
        return None
    if held(db, cur):
        _wait(db, cur, "held after the last deploy failed: save Settings > Autonomy to resume")
        return None
    if control.get(db).stopped:
        _wait(db, cur, "emergency stop")
        return None
    if busy(db):
        _wait(db, cur, "waiting for running tasks to finish")
        return None
    branch = _ai_org(db).default_branch
    problem = live_problem(live, branch)
    if problem is not None:
        if cur.get("waiting") != problem:
            raise_alert(
                db,
                kind="deploy_waiting",
                severity="warning",
                title="ai-org deploy is waiting",
                body=f"{problem}. It starts by itself once the live tree is on {branch} and clean.",
                role=ACTOR,
                link=LINK,
                evidence_kind="setting",
                evidence_id=KEY,
                dedupe_key=f"deploy_waiting:{cur.get('requested_at')}:{problem}"[:200],
            )
        _wait(db, cur, problem)
        return None
    cur = {k: v for k, v in cur.items() if k != "waiting"}
    _save(db, {**cur, "state": "running", "started_at": _now().isoformat()})
    db.add(Event(kind="deploy.started", actor=ACTOR, payload={"commit": cur.get("commit")}))
    db.commit()
    return start(settings)


def _ai_org(db: Session) -> repos.RepoSpec:
    return repos.for_task(db, AI_ORG_ID)


def finish(
    db: Session,
    cur: dict[str, Any],
    state: str,
    note: str,
    touched: bool | None,
    steps: list[dict[str, Any]] | None = None,
) -> None:
    """Record the outcome (state row, event, audit, alert). A later request turns into the next
    `requested`; the outcome is kept under `last` for the hold rule and the Health card."""
    at = _now().isoformat()
    fresh = load(db) or cur  # a rollback restored an older row: the caller's copy is the truth
    again = fresh.get("again") or cur.get("again")
    last = {
        "state": state,
        "note": note[:500],
        "commit": cur.get("commit"),
        "deployed_commit": cur.get("deployed_commit"),
        "started_at": cur.get("started_at"),
        "finished_at": at,
        "touched_live": touched,
        "steps": (steps or [])[-20:],
    }
    nxt: dict[str, Any] = {"state": state}
    if isinstance(again, dict):
        nxt = {"state": "requested", "task_id": again.get("task_id"), "commit": again.get("commit")}
        nxt["requested_at"] = again.get("at")
    _save(db, {**nxt, "last": last})
    db.add(Event(kind=f"deploy.{state}", actor=ACTOR, payload={k: v for k, v in last.items()}))
    db.add(AuditLog(actor=ACTOR, action=f"deploy.{state}", task_id=None, detail=last))
    if state != "deployed":
        # touched None: the process died and nobody knows how far it got
        critical = state == "failed" and touched is not False
        raise_alert(
            db,
            kind="deploy_failed",
            severity="critical" if critical else "warning",
            title=(
                "ai-org deploy failed after it touched the live system: check RUNBOOK §5"
                if critical
                else f"ai-org deploy {state.replace('_', ' ')}"
            ),
            body=note[:500],
            role=ACTOR,
            link=LINK,
            evidence_kind="setting",
            evidence_id=KEY,
            action_needed=True,
            dedupe_key=f"deploy:{at}",
        )
    db.commit()


# ---- the deploy itself ---------------------------------------------------------------------
class Deploy:
    def __init__(self, settings: Settings, runner: Runner, live: Path, bare: Path, branch: str):
        self.s, self.run, self.live, self.bare, self.branch = settings, runner, live, bare, branch
        self.steps: list[dict[str, Any]] = []
        self.api = settings.api_image

    def step(
        self,
        name: str,
        argv: list[str],
        timeout: float = 600.0,
        cwd: Path | None = None,
        stdin: Path | None = None,
        expect: str | None = None,
    ) -> str:
        t0 = time.monotonic()
        code, out = self.run(argv, cwd or self.live, timeout, stdin)
        ok = code == 0 and (expect is None or expect in out)
        self.steps.append({"step": name, "ok": ok, "secs": round(time.monotonic() - t0, 1)})
        if not ok:
            # the line goes to the note, events, audit, alert and Health: redacted first
            tail = redact_text(out).strip().splitlines()[-1:] or [""]
            raise DeployError(f"{name} failed (exit {code}): {tail[0][:200]}")
        return out

    def health(self, name: str) -> None:
        self.step(name, ["docker", "compose", "exec", "-T", "api", "python", "-c", PROBE], 60.0)

    def up(self, name: str) -> None:
        argv = ["docker", "compose", "up", "-d", "--no-build", "--wait", "--wait-timeout", "180"]
        self.step(name, [*argv, "api"], 300.0)

    def prepare(self, target: str) -> tuple[str, str]:
        """Backup, pre-deploy tag, build, rehearsal; nothing live changes. -> (stamp, image)"""
        out = self.step("backup", ["uv", "run", "python", "-m", "app.ops.backup", "run"], 2400.0)
        m = _STAMP.search(out)
        if m is None:
            raise DeployError("backup printed no set stamp")
        stamp = m.group(1)
        self.step("tag_pre_deploy", ["docker", "tag", self.api, f"{self.api}:{PRE}"], 60.0)
        image = f"aiorg-deploy:{target[:12]}"
        src = Path(self.s.workspaces_dir) / "_deploy" / target[:12]
        shutil.rmtree(src, ignore_errors=True)
        src.parent.mkdir(parents=True, exist_ok=True)
        try:
            clone = ["git", "clone", "-q", "--no-hardlinks", str(self.bare), str(src)]
            self.step("checkout", clone)
            self.step("checkout", ["git", "checkout", "-q", "--detach", target], cwd=src)
            build = ["docker", "build", "--network", "host", "-t", image, str(src)]
            self.step("build", build, 1800.0)
        finally:
            shutil.rmtree(src, ignore_errors=True)
        rehearse = ["uv", "run", "python", "-m", "app.ops.rehearse", "--new-image", image]
        rehearse += ["--old-image", f"{self.api}:{PRE}", "--set", stamp]
        self.step("rehearsal", rehearse, 1800.0, expect="REHEARSAL OK")
        return stamp, image

    def go_live(self, target: str, image: str) -> None:
        self.step("fetch", ["git", "fetch", "-q", str(self.bare), f"refs/heads/{self.branch}"])
        self.step("fast_forward", ["git", "merge", "--ff-only", "-q", target], 120.0)
        self.step("tag_new", ["docker", "tag", image, self.api], 60.0)
        self.up("compose_up")
        self.health("health_check")

    def rollback(self, old_head: str, stamp: str) -> None:
        dump = Path(self.s.backup_dir) / stamp / "db.dump"
        psql = ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "aiorg", "-d"]
        psql += ["postgres", "-v", "ON_ERROR_STOP=1", "-c", "drop database aiorg with (force)"]
        psql += ["-c", "create database aiorg owner aiorg"]
        restore = ["docker", "compose", "exec", "-T", "postgres", "pg_restore", "-U", "aiorg"]
        restore += ["-d", "aiorg", "--no-owner", "--exit-on-error"]
        self.step("rollback_stop_api", ["docker", "compose", "stop", "api"], 120.0)
        self.step("rollback_tree", ["git", "reset", "-q", "--hard", old_head], 120.0)
        self.step("rollback_drop_db", psql, 300.0)
        self.step("rollback_restore_db", restore, 1800.0, stdin=dump)
        self.step("rollback_tag_old", ["docker", "tag", f"{self.api}:{PRE}", self.api], 60.0)
        self.up("rollback_compose_up")
        self.health("rollback_health_check")

    def unmerge(self, target: str, old_head: str) -> bool:
        """After a rollback, take the broken merge off the bare's default branch so no later
        deploy ships it again (the task branch keeps the work). Only when nothing merged on top
        of it meanwhile (compare-and-swap under the bare lock); False otherwise."""
        with workspace.bare_lock(self.bare):
            try:
                ref = f"refs/heads/{self.branch}"
                workspace.git(["update-ref", ref, old_head, target], self.bare)
            except workspace.WorkspaceError:
                return False
        return True


def _commit(bare: Path, sha: str, branch: str) -> str:
    """The full id of `sha` when it is a commit on `branch` of the trusted bare."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise DeployError("the deploy request names no merged commit")
    tip = workspace.git(["rev-parse", f"refs/heads/{branch}"], bare).decode().strip()
    if not workspace._is_ancestor(bare, sha, tip):  # noqa: SLF001
        raise DeployError(f"commit {sha[:12]} is not on {branch}")
    return sha


def run(
    engine: Engine,
    settings: Settings,
    runner: Runner = default_runner,
    live: Path = LIVE_TREE,
    settle_s: float = 5.0,
) -> str:
    """The child process body. Returns the final state."""
    with Session(engine) as db:
        cur = load(db)
        if cur is None or cur.get("state") != "running":
            return "not_running"
        repo = _ai_org(db)
    bare = workspace.bare_for(settings, repo)
    d = Deploy(settings, runner, live, bare, repo.default_branch)
    state, note, touched = "failed", "", False
    try:
        # exactly the merged commit recorded by request(), never the branch tip (a later merge
        # has its own request); it must be on the bare's default branch
        target_sha = _commit(bare, str(cur.get("commit") or ""), repo.default_branch)
        old_head = workspace.git(["rev-parse", "HEAD"], live).decode().strip()
        cur["previous_commit"] = old_head
        if target_sha == old_head:
            state, note = "deployed", "the merged commit was already live"
        else:
            if not workspace._is_ancestor(bare, old_head, target_sha):  # noqa: SLF001
                raise DeployError("the merged commit does not fast-forward the live tree")
            stamp, image = d.prepare(target_sha)
            time.sleep(settle_s)  # a dispatch that read the old state has deferred its job by now
            with Session(engine) as db:
                if busy(db):  # a task slipped in: nothing live has changed, try again later
                    fresh = load(db) or cur
                    _save(db, {**fresh, "state": "requested", "waiting": "a task started"})
                    db.commit()
                    return "requested"
                why = live_problem(live, repo.default_branch)
            if why is not None:
                raise DeployError(why)
            touched = True
            try:
                d.go_live(target_sha, image)
                state, note = "deployed", f"deployed {target_sha[:12]}"
                cur["deployed_commit"] = target_sha
            except DeployError as e:
                note = f"{e}; rolled back to {old_head[:12]} and backup {stamp}"
                try:
                    d.rollback(old_head, stamp)
                    state = "rolled_back"
                    if d.unmerge(target_sha, old_head):
                        note += f"; {target_sha[:12]} taken off {repo.default_branch}"
                    else:
                        note += f"; later merges keep {target_sha[:12]} on {repo.default_branch}"
                except DeployError as e2:
                    note = f"{e}; ROLLBACK FAILED: {e2}"
    except (DeployError, workspace.WorkspaceError, repos.RepoError) as e:
        note = note or str(e)
    with Session(engine) as db:
        finish(db, cur, state, note, touched, d.steps)
    if touched:  # the worker runs the live tree: restart it on the code now there (ends us)
        d.run(RESTART, live, 60.0, None)
    return state


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.ops.deploy")
    p.add_argument("cmd", choices=["run"])
    p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s deploy %(message)s")
    settings = get_settings()
    settings.database_url = database_url() or settings.database_url
    state = run(create_engine(settings.database_url, pool_pre_ping=True), settings)
    print(f"deploy {state}", flush=True)
    return 0 if state in ("deployed", "requested") else 1


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
