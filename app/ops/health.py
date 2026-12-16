"""Host health snapshot (S13). The worker runs on the host, so it measures; the API (in a container)
only reads the snapshot it stores in `app_settings`."""

import gzip
import ipaddress
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AppSetting, Event
from app.ops.backup import list_sets

KEY = "system_health"
HEARTBEAT_FRESH = timedelta(seconds=10)  # a worker heartbeat older than this means not alive
SNAPSHOT_STALE = timedelta(minutes=5)  # a host snapshot older than this is shown as stale
_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    """MB values for MemTotal, MemAvailable, SwapTotal, SwapFree."""
    out = {}
    for line in path.read_text().splitlines():
        name, _, rest = line.partition(":")
        if name in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            out[name] = int(rest.split()[0]) // 1024
    return out


def _addr(hex_addr: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    raw = bytes.fromhex(hex_addr)
    if len(raw) == 4:
        return ipaddress.IPv4Address(raw[::-1])
    # /proc/net/tcp6: four 32-bit words, each in host (little-endian) byte order
    return ipaddress.IPv6Address(b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4)))


def listeners(
    paths: tuple[Path, ...] = (Path("/proc/net/tcp"), Path("/proc/net/tcp6")),
) -> list[dict[str, Any]]:
    """TCP listeners reachable from outside this host: everything but loopback. `scope` is
    `tailnet` for Tailscale addresses, `any` for wildcard binds, else `lan`."""
    found: dict[tuple[str, int], str] = {}
    for path in paths:
        try:
            lines = path.read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 4 or fields[3] != "0A":  # 0A = LISTEN
                continue
            host, port_hex = fields[1].split(":")
            addr = _addr(host)
            mapped = getattr(addr, "ipv4_mapped", None)
            addr = mapped or addr
            if addr.is_loopback:
                continue
            if addr.is_unspecified:
                scope = "any"
            elif any(addr in net for net in _TAILNET):
                scope = "tailnet"
            else:
                scope = "lan"
            found[(str(addr), int(port_hex, 16))] = scope
    return [
        {"address": a, "port": p, "scope": s}
        for (a, p), s in sorted(found.items(), key=lambda kv: (kv[0][1], kv[0][0]))
    ]


def rotate_logs(log_dir: Path, max_bytes: int, keep: int) -> tuple[list[str], list[str]]:
    """Copy-then-truncate rotation of `*.log` over `max_bytes`: `x.log` -> `x.log.1.gz` (older ones
    shift up, the oldest beyond `keep` is removed). The services append with O_APPEND, so writers
    continue at the new end of the truncated file. Each file is on its own: one that can't be
    rotated (not writable, disk full) leaves no extra copy behind and doesn't stop the others.
    Returns (rotated names, failed names)."""
    rotated: list[str] = []
    failed: list[str] = []
    if not log_dir.is_dir():
        return rotated, failed
    for log in sorted(log_dir.glob("*.log")):
        try:
            if log.is_symlink() or not log.is_file() or log.stat().st_size <= max_bytes:
                continue
            _rotate_one(log, keep)
            rotated.append(log.name)
        except OSError:
            failed.append(log.name)
    return rotated, failed


def _rotate_one(log: Path, keep: int) -> None:
    if not os.access(log, os.W_OK):  # e.g. root-owned: it could be copied but never truncated
        raise PermissionError(log.name)
    tmp = log.with_name(f"{log.name}.1.gz.tmp")
    try:
        with log.open("rb") as src, gzip.open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.truncate(log, 0)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    for n in range(keep, 0, -1):  # only once the copy is safe and the log truncated
        older = log.with_name(f"{log.name}.{n}.gz")
        if older.exists():
            if n == keep:
                older.unlink()
            else:
                older.rename(log.with_name(f"{log.name}.{n + 1}.gz"))
    tmp.rename(log.with_name(f"{log.name}.1.gz"))


def snapshot(
    *,
    backup_dir: Path,
    log_dir: Path,
    now: datetime,
    cli_auth: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    disk = shutil.disk_usage(backup_dir if backup_dir.exists() else Path("/"))
    sets = list_sets(backup_dir)
    logs = []
    if log_dir.is_dir():
        logs = [
            {"name": p.name, "bytes": p.stat().st_size}
            for p in sorted(log_dir.iterdir())
            if p.is_file() and not p.is_symlink()
        ]
    return {
        "cli_auth": cli_auth or [],  # S16: CLI sign-in cards (names, states and dates only)
        "taken_at": now.isoformat(),
        "disk": {"total_mb": disk.total >> 20, "free_mb": disk.free >> 20},
        "memory": meminfo(),
        "load": [round(x, 2) for x in os.getloadavg()],
        "cpus": os.cpu_count() or 1,
        "logs": logs,
        "listeners": listeners(),
        "backups": {
            "count": len(sets),
            "newest": sets[-1].stamp if sets else None,
            "newest_bytes": sets[-1].total_bytes if sets else 0,
            "total_bytes": sum(s.total_bytes for s in sets),
        },
    }


def store(db: Session, snap: dict[str, Any]) -> None:
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=snap, actor="worker"))
    else:
        row.value, row.actor, row.updated_at = (
            snap,
            "worker",
            datetime.fromisoformat(snap["taken_at"]),
        )


def load(db: Session) -> dict[str, Any] | None:
    row = db.get(AppSetting, KEY)
    return dict(row.value) if row else None


def last_event(db: Session, prefix: str) -> Event | None:
    """The latest `<prefix>.completed` or `<prefix>.failed` event (`backup`, `restore_test`)."""
    return db.scalar(
        select(Event)
        .where(Event.kind.in_((f"{prefix}.completed", f"{prefix}.failed")))
        .order_by(Event.created_at.desc())
        .limit(1)
    )


def size_text(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(n, 0) // 1024} KB"


def _num(v: Any) -> int:
    """A stored count as an int; anything odd (None, text, a list) reads as 0, never raises."""
    if isinstance(v, bool):
        return 0
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return 0


def event_detail(ev: Event) -> str:
    """One line for a backup or restore-test event, as the System health page shows it. Total:
    an odd payload gives zeros and `?`, never an exception (the chat snapshot depends on it)."""
    p: dict[str, Any] = ev.payload if isinstance(ev.payload, dict) else {}
    if ev.kind.endswith(".failed"):
        return str(p.get("reason", "failed"))[:300]
    stamp = str(p.get("stamp", "?"))[:40]
    if ev.kind == "backup.completed":
        return f"Set {stamp}, {size_text(_num(p.get('bytes')))}, {_num(p.get('rows'))} rows"
    return f"Set {stamp}: {_num(p.get('tables'))} tables, {_num(p.get('rows'))} rows match"
