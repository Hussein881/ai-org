"""S18: the build runner's start/end lines become `build_runs` rows and `build.*` events.

The runner script is root-installed (it cannot write to the database), so the worker's operations
tick reads its log file. Lines look like
    2026-12-16T01:02:03Z runner: start S18 model=sonnet continuation=0 retries=0
    2026-12-16T01:40:00Z runner: end S18 rc=0 status='SLICE_DONE S18'
Re-reading a line is harmless: a run is identified by (slice, start time)."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BuildRun, Event

ACTOR = "build-runner"
LOG_NAME = "build-runner.log"
FIRST_READ_BYTES = 256 * 1024  # a fresh worker looks back this far
MAX_READ_BYTES = 1024 * 1024
# slice ids are whatever TASKS.md uses (S18, S05b, P1): any word without spaces
_START = re.compile(r"^(\S+) runner: start ([\w.-]{1,16}) model=(\w+)")
_END = re.compile(r"^(\S+) runner: end ([\w.-]{1,16}) rc=(-?\d+) status='([^']*)'")


@dataclass
class LogPosition:
    offset: int = 0
    inode: int = 0


def _ts(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _outcome(status: str, rc: int) -> str:
    word = status.split(" ")[0] if status else ""
    return (word or ("ok" if rc == 0 else f"rc={rc}"))[:48]


def _read(path: Path, pos: LogPosition) -> list[str]:
    """New complete lines since `pos`. A rotated or shorter file restarts from its top."""
    try:
        st = path.stat()
    except OSError:
        return []
    if st.st_ino != pos.inode or st.st_size < pos.offset:
        pos.offset = max(st.st_size - FIRST_READ_BYTES, 0) if pos.inode == 0 else 0
        pos.inode = st.st_ino
    if st.st_size == pos.offset:
        return []
    with path.open("rb") as f:
        f.seek(pos.offset)
        raw = f.read(MAX_READ_BYTES)
    end = raw.rfind(b"\n") + 1  # a half-written last line waits for the next tick
    pos.offset += end
    return raw[:end].decode("utf-8", errors="replace").splitlines()


def sync(db: Session, log_dir: Path, pos: LogPosition) -> int:
    """Apply new log lines; returns how many runs were started or finished. Caller commits."""
    changed = 0
    for line in _read(log_dir / LOG_NAME, pos):
        if (m := _START.match(line)) and (at := _ts(m.group(1))):
            slice_id = m.group(2)
            if db.scalar(
                select(BuildRun.id).where(BuildRun.slice_id == slice_id, BuildRun.started_at == at)
            ):
                continue
            db.add(BuildRun(slice_id=slice_id, model=m.group(3), started_at=at))
            db.add(
                Event(
                    kind="build.started",
                    actor=ACTOR,
                    payload={"slice": slice_id, "model": m.group(3)},
                    created_at=at,
                )
            )
            changed += 1
        elif (m := _END.match(line)) and (at := _ts(m.group(1))):
            slice_id, rc = m.group(2), int(m.group(3))
            if db.scalar(
                select(BuildRun.id).where(BuildRun.slice_id == slice_id, BuildRun.finished_at == at)
            ):
                continue  # a line read twice
            run = db.scalar(
                select(BuildRun)
                .where(BuildRun.slice_id == slice_id, BuildRun.finished_at.is_(None))
                .order_by(BuildRun.started_at.desc())
                .limit(1)
            )
            if run is None:  # the start line was rotated away: record the end alone
                run = BuildRun(slice_id=slice_id, started_at=at)
                db.add(run)
            outcome = _outcome(m.group(4), rc)
            run.finished_at, run.rc, run.outcome = at, rc, outcome
            db.add(
                Event(
                    kind="build.finished",
                    actor=ACTOR,
                    payload={"slice": slice_id, "rc": rc, "outcome": outcome},
                    created_at=at,
                )
            )
            changed += 1
        db.flush()
    return changed
