"""Nightly backups and restore tests (S13, ARCH §Recovery).

A backup set is a directory `<dest>/<YYYYMMDDTHHMMSSZ>/` with `db.dump` (pg_dump custom format),
`artifacts.tar.gz` and `manifest.json` (sha256 per file, the row count of every table and the
Alembic revision). The row counts and the dump come from the same exported snapshot, so a restore
test can compare them exactly. A set is written under `<stamp>.tmp/` and renamed only when
complete: a directory without the `.tmp` suffix and with a manifest is a finished set.

pg_dump and pg_restore run inside Postgres containers (`docker exec`), over the container's local
socket: no password is handled here and nothing listens on a new port. The docker CLI gets an
allowlisted environment, never the worker's keys.

CLI: `uv run python -m app.ops.backup run | restore-test [SET_DIR] | prune | list`.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import Engine, create_engine, text

from app.config import Settings, get_settings
from app.gateway.subproc import scrubbed_env
from app.ops.hostenv import database_url

FORMAT = 1
STAMP = "%Y%m%dT%H%M%SZ"
STAMP_RE = re.compile(r"^\d{8}T\d{6}Z$")
TMP_RE = re.compile(r"^\d{8}T\d{6}Z\.tmp$")
DUMP, ARTIFACTS, MANIFEST = "db.dump", "artifacts.tar.gz", "manifest.json"
DUMP_TIMEOUT_S = 1800.0
READY_TIMEOUT_S = 90.0
_CHUNK = 1 << 20
REVISION_SQL = "; select 'alembic:' || version_num from alembic_version"


class BackupError(Exception):
    """A backup or restore test failed. The message is safe to show (no data, no secrets)."""


@dataclass(frozen=True)
class BackupSet:
    path: Path
    stamp: str
    manifest: dict[str, Any]

    @property
    def taken_at(self) -> datetime:
        return datetime.strptime(self.stamp, STAMP).replace(tzinfo=UTC)

    @property
    def total_bytes(self) -> int:
        return sum(int(f["bytes"]) for f in self.manifest["files"].values())


# ---- helpers ------------------------------------------------------------------------------
def docker_env() -> dict[str, str]:
    env = scrubbed_env()
    host = os.environ.get("DOCKER_HOST") or f"unix:///run/user/{os.getuid()}/docker.sock"
    if not re.fullmatch(r"unix:///[\w./\-]+", host):
        raise BackupError("DOCKER_HOST is not a local unix socket")
    env["DOCKER_HOST"] = host
    return env


def _docker(
    args: list[str],
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    timeout: float = 120.0,
) -> str:
    """Runs `docker <args>`; returns stdout as text unless it was redirected. Raises BackupError
    with a short, value-free reason."""
    try:
        proc = subprocess.run(  # noqa: S603
            ["docker", *args],  # noqa: S607 (the rootless docker CLI on PATH)
            stdin=stdin if stdin is not None else subprocess.DEVNULL,
            stdout=stdout if stdout is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=docker_env(),
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise BackupError(f"docker {args[0]} timed out after {timeout:.0f} s") from None
    except OSError as e:
        raise BackupError(f"docker could not run ({e.strerror})") from None
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-1:] or [""]
        raise BackupError(f"docker {args[0]} failed (exit {proc.returncode}): {tail[0][:200]}")
    return "" if stdout is not None else (proc.stdout or b"").decode()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open_private(path: Path) -> BinaryIO:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, "wb")


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _count_sql(tables: list[str]) -> str:
    # names are quoted as identifier and literal (doubling quotes), so any name is inert
    parts = [f"select {_lit(t)}, count(*) from {_ident(t)}" for t in tables]  # noqa: S608
    return " union all ".join(parts)


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


# ---- backup -------------------------------------------------------------------------------
def _tar_artifacts(src: Path, out: Path, exclude: tuple[Path, ...] = ()) -> tuple[int, list[str]]:
    """Every readable regular file and symlink under `src`, except the `exclude` directories (the
    logs: rotated, not part of the record); unreadable ones are listed."""
    members, skipped = 0, []
    skip = {p.resolve() for p in exclude}
    with _open_private(out) as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
        if src.is_dir():
            for root, dirs, files in os.walk(
                src, onerror=lambda e: skipped.append(str(e.filename))
            ):
                dirs[:] = sorted(d for d in dirs if (Path(root) / d).resolve() not in skip)
                for name in sorted(files):
                    path = Path(root) / name
                    if not (path.is_symlink() or path.is_file()):
                        continue
                    try:
                        tar.add(path, arcname=str(Path("artifacts") / path.relative_to(src)))
                        members += 1
                    except OSError:
                        skipped.append(str(path))
    return members, skipped


def run_backup(engine: Engine, settings: Settings, now: datetime | None = None) -> BackupSet:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    dest = Path(settings.backup_dir)
    stamp = now.strftime(STAMP)
    tmp = dest / f"{stamp}.tmp"
    final = dest / stamp
    if final.exists():
        raise BackupError(f"backup set {stamp} already exists")
    tmp.mkdir(mode=0o700)
    try:
        with engine.connect() as conn:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                snapshot = conn.execute(text("select pg_export_snapshot()")).scalar_one()
                user, db = conn.execute(text("select current_user, current_database()")).one()
                tables = sorted(
                    conn.execute(
                        text(
                            "select tablename from pg_tables where schemaname = 'public'"
                            " order by tablename"
                        )
                    ).scalars()
                )
                counts = {t: int(n) for t, n in conn.execute(text(_count_sql(tables)))}
                revision = conn.execute(text("select version_num from alembic_version")).scalar()
                with _open_private(tmp / DUMP) as f:
                    _docker(
                        [
                            "exec",
                            settings.pg_container,
                            "pg_dump",
                            "-U",
                            user,
                            "-d",
                            db,
                            "-Fc",
                            f"--snapshot={snapshot}",
                        ],
                        stdout=f,
                        timeout=DUMP_TIMEOUT_S,
                    )
        members, skipped = _tar_artifacts(
            Path(settings.artifacts_dir), tmp / ARTIFACTS, exclude=(Path(settings.log_dir),)
        )
        files = {}
        for name in (DUMP, ARTIFACTS):
            path = tmp / name
            _fsync(path)
            files[name] = {"bytes": path.stat().st_size, "sha256": _sha256(path)}
        if files[DUMP]["bytes"] == 0:
            raise BackupError("pg_dump wrote nothing")
        manifest = {
            "format": FORMAT,
            "stamp": stamp,
            "created_at": now.isoformat(),
            "revision": revision,
            "tables": counts,
            "files": files,
            "artifacts": {"members": members, "skipped": skipped[:50]},
        }
        with _open_private(tmp / MANIFEST) as f:
            f.write(json.dumps(manifest, indent=2, sort_keys=True).encode())
            f.flush()
            os.fsync(f.fileno())
        tmp.rename(final)
        _fsync(dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return BackupSet(final, stamp, manifest)


# ---- listing and retention ----------------------------------------------------------------
def list_sets(dest: Path) -> list[BackupSet]:
    """Finished sets, oldest first. A directory without a readable manifest is not a set."""
    out: list[BackupSet] = []
    if not dest.is_dir():
        return out
    for child in sorted(dest.iterdir()):
        if not (child.is_dir() and not child.is_symlink() and STAMP_RE.match(child.name)):
            continue
        try:
            manifest = json.loads((child / MANIFEST).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("stamp") == child.name:
            out.append(BackupSet(child, child.name, manifest))
    return out


def prune(dest: Path, keep_days: int, now: datetime | None = None) -> list[str]:
    """Deletes finished sets older than `keep_days` (the newest finished set is always kept) and
    abandoned `.tmp` directories older than a day. Touches nothing else. Returns deleted names."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    sets = list_sets(dest)
    deleted = []
    for s in sets[:-1]:  # never the newest
        if s.taken_at < now - timedelta(days=keep_days):
            shutil.rmtree(s.path)
            deleted.append(s.stamp)
    if dest.is_dir():
        for child in dest.iterdir():
            if child.is_dir() and not child.is_symlink() and TMP_RE.match(child.name):
                taken = datetime.strptime(child.name[:-4], STAMP).replace(tzinfo=UTC)
                if taken < now - timedelta(days=1):
                    shutil.rmtree(child)
                    deleted.append(child.name)
    return deleted


# ---- restore test -------------------------------------------------------------------------
def verify_files(s: BackupSet) -> None:
    for name, meta in s.manifest["files"].items():
        path = s.path / name
        if not path.is_file():
            raise BackupError(f"{name} is missing")
        if path.stat().st_size != int(meta["bytes"]) or _sha256(path) != meta["sha256"]:
            raise BackupError(f"{name} does not match its checksum")


def _verify_artifacts(s: BackupSet) -> int:
    try:
        with tarfile.open(s.path / ARTIFACTS, "r:gz") as tar:
            n = sum(1 for m in tar if m.isfile() or m.issym() or m.islnk())  # islnk: hard links
    except (tarfile.TarError, OSError, EOFError) as e:
        raise BackupError(f"artifacts archive unreadable ({type(e).__name__})") from None
    if n != int(s.manifest["artifacts"]["members"]):
        raise BackupError("artifacts archive has the wrong number of files")
    return n


def _wait_ready(name: str) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        try:  # TCP only answers after the image's init phase has finished and restarted
            _docker(["exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "aiorg"], timeout=10)
            return
        except BackupError:
            time.sleep(1)
    raise BackupError("the restore-test Postgres did not start")


def counts_in(container: str, tables: list[str]) -> tuple[dict[str, int], str | None]:
    """Row count of each table and the Alembic revision, read inside a Postgres container. A
    table that no longer exists makes the query fail (BackupError)."""
    out = _docker(
        [
            "exec",
            container,
            "psql",
            "-U",
            "aiorg",
            "-d",
            "aiorg",
            "-At",
            "-F",
            "|",
            "-c",
            _count_sql(tables) + REVISION_SQL,
        ],
        timeout=600,
    )
    got: dict[str, int] = {}
    revision = None
    for line in out.splitlines():
        if line.startswith("alembic:"):
            revision = line.removeprefix("alembic:")
        elif "|" in line:
            table, n = line.rsplit("|", 1)
            got[table] = int(n)
    return got, revision


def restore_into(container: str, s: BackupSet) -> None:
    with (s.path / DUMP).open("rb") as f:
        _docker(
            [
                "exec",
                "-i",
                container,
                "pg_restore",
                "-U",
                "aiorg",
                "-d",
                "aiorg",
                "--no-owner",
                "--exit-on-error",
            ],
            stdin=f,
            timeout=DUMP_TIMEOUT_S,
        )


def restore_test(s: BackupSet, settings: Settings) -> dict[str, Any]:
    """Restores the set into a fresh, throwaway Postgres container and compares every table's
    row count and the Alembic revision with the manifest. The container is always removed."""
    verify_files(s)
    members = _verify_artifacts(s)
    name = f"aiorg-restore-test-{uuid.uuid4().hex[:10]}"
    started = time.monotonic()
    _docker(
        [
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "--memory",
            "512m",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            "POSTGRES_USER=aiorg",
            "-e",
            "POSTGRES_DB=aiorg",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",  # no published port: only docker exec reaches it
            settings.pg_image,
        ],
    )
    try:
        _wait_ready(name)
        restore_into(name, s)
        expected: dict[str, int] = s.manifest["tables"]
        got, revision = counts_in(name, sorted(expected))
    finally:
        try:
            _docker(["rm", "-f", name], timeout=60)
        except BackupError:
            pass
    wrong = sorted(t for t in expected if got.get(t) != expected[t])
    if wrong:
        raise BackupError(
            f"row counts differ after restore in {len(wrong)} table(s): {', '.join(wrong[:5])}"
        )
    if revision != s.manifest["revision"]:
        raise BackupError("the restored schema revision differs from the manifest")
    return {
        "stamp": s.stamp,
        "tables": len(expected),
        "rows": sum(expected.values()),
        "artifact_files": members,
        "revision": revision,
        "seconds": round(time.monotonic() - started, 1),
    }


# ---- CLI ----------------------------------------------------------------------------------
def _pick(dest: Path, arg: str | None) -> BackupSet:
    sets = list_sets(dest)
    if arg:
        sets = [s for s in sets if s.path.resolve() == Path(arg).resolve() or s.stamp == arg]
    if not sets:
        raise BackupError("no finished backup set found")
    return sets[-1]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.ops.backup")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="take a backup now, then prune")
    rt = sub.add_parser(
        "restore-test", help="restore a set into a throwaway Postgres and verify it"
    )
    rt.add_argument("set", nargs="?", help="set directory or stamp (default: newest)")
    sub.add_parser("prune", help="apply retention")
    sub.add_parser("list", help="list finished sets")
    args = p.parse_args(argv)
    settings = get_settings()
    settings.database_url = database_url() or settings.database_url
    dest = Path(settings.backup_dir)
    try:
        if args.cmd == "run":
            s = run_backup(create_engine(settings.database_url), settings)
            rows = sum(s.manifest["tables"].values())
            print(f"backup {s.stamp}: {s.total_bytes} bytes, {rows} rows")
            print("pruned:", ", ".join(prune(dest, settings.backup_keep_days)) or "nothing")
        elif args.cmd == "restore-test":
            print(json.dumps(restore_test(_pick(dest, args.set), settings)))
        elif args.cmd == "prune":
            print("pruned:", ", ".join(prune(dest, settings.backup_keep_days)) or "nothing")
        else:
            for s in list_sets(dest):
                print(s.stamp, s.total_bytes, s.manifest.get("revision"))
    except BackupError as e:
        print(f"FAILED: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
