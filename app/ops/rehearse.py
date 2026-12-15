"""Deploy rehearsal and rollback on a copy of real data (S13, RUNBOOK §Rollback).

On a private docker network (nothing published, nothing touches the live stack):
1. a throwaway Postgres gets the newest backup set (row counts + revision checked);
2. deploy: the NEW image starts on it (its entrypoint runs `alembic upgrade head`); it must answer
   /api/health and serve the dashboard, and no table from the backup may have lost rows;
3. rollback: the new container is removed, the database dropped and recreated, the PRE-DEPLOY
   backup restored, and the OLD image started; it must be healthy with exactly the backup's row
   counts and revision.
Every container and the network are always removed. Prints one JSON line per step.

CLI: `uv run python -m app.ops.rehearse --new-image TAG --old-image TAG [--set STAMP]`.
"""

import argparse
import json
import secrets
import time
import uuid
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.ops.backup import (
    BackupError,
    BackupSet,
    _docker,
    _pick,
    _wait_ready,
    counts_in,
    restore_into,
    verify_files,
)

HEALTH_TIMEOUT_S = 180.0
_PROBE = (
    "import urllib.request as u, sys\n"
    "h = u.urlopen('http://127.0.0.1:8000/api/health', timeout=3).read()\n"
    "i = u.urlopen('http://127.0.0.1:8000/', timeout=3).read()\n"
    "sys.exit(0 if b'ok' in h and b'<div id=\"root\"' in i else 1)\n"
)


def _running(name: str) -> bool:
    try:
        return _docker(["inspect", "-f", "{{.State.Running}}", name], timeout=30).strip() == "true"
    except BackupError:
        return False


def _start_api(name: str, image: str, net: str, pg: str) -> None:
    _docker(
        [
            "run",
            "-d",
            "--name",
            name,
            "--network",
            net,
            "--memory",
            "256m",
            "-e",
            f"AIORG_DATABASE_URL=postgresql+psycopg://aiorg:unused@{pg}:5432/aiorg",
            "-e",
            f"AIORG_SESSION_SECRET={secrets.token_hex(32)}",  # throwaway; never stored
            "-e",
            "AIORG_FOUNDER_EMAIL=rehearsal@example.test",
            "-e",
            "AIORG_GATEWAY_MODE=fake",
            "-e",
            "AIORG_WORKER_ENABLED=false",
            image,
        ]
    )


def _wait_healthy(name: str) -> float:
    started = time.monotonic()
    while time.monotonic() - started < HEALTH_TIMEOUT_S:
        if not _running(name):  # e.g. a migration failed and the entrypoint exited
            raise BackupError(f"{name} exited before it became healthy")
        try:
            _docker(["exec", name, "python", "-c", _PROBE], timeout=15)
            return round(time.monotonic() - started, 1)
        except BackupError:
            time.sleep(2)
    raise BackupError(f"{name} was not healthy after {HEALTH_TIMEOUT_S:.0f} s")


def _reset_db(pg: str) -> None:
    for sql in ("drop database aiorg with (force)", "create database aiorg owner aiorg"):
        _docker(["exec", pg, "psql", "-U", "aiorg", "-d", "postgres", "-qc", sql])


def rehearse(s: BackupSet, new_image: str, old_image: str, pg_image: str) -> list[dict[str, Any]]:
    verify_files(s)
    expected: dict[str, int] = s.manifest["tables"]
    tables = sorted(expected)
    tag = uuid.uuid4().hex[:10]
    net, pg = f"aiorg-rehearse-{tag}", f"aiorg-rehearse-pg-{tag}"
    new, old = f"aiorg-rehearse-new-{tag}", f"aiorg-rehearse-old-{tag}"
    steps: list[dict[str, Any]] = []

    def step(name: str, **kw: Any) -> None:
        steps.append({"step": name, **kw})
        print(json.dumps(steps[-1]), flush=True)

    _docker(["network", "create", "--internal", net])
    try:
        _docker(
            [
                "run",
                "-d",
                "--name",
                pg,
                "--network",
                net,
                "--memory",
                "512m",
                "--tmpfs",
                "/var/lib/postgresql/data",
                "-e",
                "POSTGRES_USER=aiorg",
                "-e",
                "POSTGRES_DB=aiorg",
                "-e",
                "POSTGRES_HOST_AUTH_METHOD=trust",  # internal network, no published port
                pg_image,
            ]
        )
        _wait_ready(pg)
        restore_into(pg, s)
        got, rev0 = counts_in(pg, tables)
        if got != expected or rev0 != s.manifest["revision"]:
            raise BackupError("the restored copy differs from the backup manifest")
        step("restore", set=s.stamp, revision=rev0, rows=sum(got.values()))

        _start_api(new, new_image, net, pg)
        secs = _wait_healthy(new)
        after, rev1 = counts_in(pg, tables)
        lost = sorted(t for t in tables if after[t] < expected[t])
        if lost:
            raise BackupError(f"the upgrade lost rows in: {', '.join(lost[:5])}")
        step("deploy", image=new_image, revision=rev1, healthy_after_s=secs, data_kept=True)

        _docker(["rm", "-f", new], timeout=60)
        _reset_db(pg)
        restore_into(pg, s)
        _start_api(old, old_image, net, pg)
        secs = _wait_healthy(old)
        back, rev2 = counts_in(pg, tables)
        if back != expected or rev2 != rev0:
            raise BackupError("after rollback the data or revision differs from the backup")
        rows = sum(back.values())
        step("rollback", image=old_image, revision=rev2, healthy_after_s=secs, rows=rows)
    finally:
        for c in (new, old, pg):
            try:
                _docker(["rm", "-f", c], timeout=60)
            except BackupError:
                pass
        try:
            _docker(["network", "rm", net], timeout=60)
        except BackupError:
            pass
    return steps


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.ops.rehearse")
    p.add_argument("--new-image", required=True, help="the image to deploy (from the new code)")
    p.add_argument("--old-image", required=True, help="the image running now (the rollback target)")
    p.add_argument("--set", help="backup set stamp or directory (default: newest)")
    args = p.parse_args(argv)
    settings = get_settings()
    try:
        rehearse(
            _pick(Path(settings.backup_dir), args.set),
            args.new_image,
            args.old_image,
            settings.pg_image,
        )
    except BackupError as e:
        print(f"FAILED: {e}")
        return 1
    print("REHEARSAL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
