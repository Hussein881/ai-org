"""`aiorgctl import-slices` (S21): every `[ ]` slice in docs/TASKS.md becomes one engineering task
for ai-org, assigned to the Engineering Director. Dependencies named on a slice's `Depends` line
are kept between imported slices (the queue's `claimable` filter holds a task until they complete).
A dependency on a slice that is open in the file but has no org task (`[~]`, `[-]`) keeps the
task a draft and is reported; a done (`[x]`) or unlisted slice counts as satisfied.

Idempotent by slice id: a slice that already has an ai-org task titled "<id>: ..." is skipped.
Tasks are created as drafts by default, so nothing starts coding until the founder moves them to
ready (or the importer is run with `ready=True`).
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import Repo, Task, TaskDependency
from app.engineering.repos import AI_ORG_ID

DIRECTOR = "engineering-director"
_HEAD = re.compile(r"^### (S\d+[a-z]?): (.+?)\s+`\[ \]`", re.M)
_MARK = re.compile(r"^### (S\d+[a-z]?): .+?\s+`\[(.)\]`", re.M)
_ANY_HEAD = re.compile(r"^#{2,3} ", re.M)
_DEPENDS = re.compile(r"\bDepends\b([^\n]*)")
_ID = re.compile(r"\bS\d+[a-z]?\b")
MAX_DESC = 5000


@dataclass(frozen=True)
class Slice:
    id: str
    title: str
    body: str
    depends: tuple[str, ...] = field(default=())

    @property
    def task_title(self) -> str:
        return f"{self.id}: {self.title}"[:200]


def parse(text: str) -> list[Slice]:
    """The open (`[ ]`) slices, in file order. `[x]`, `[~]` and `[-]` slices are skipped."""
    out: list[Slice] = []
    for m in _HEAD.finditer(text):
        rest = text[m.end() :]
        nxt = _ANY_HEAD.search(rest)
        body = rest[: nxt.start()] if nxt else rest
        body = body.split("\n", 1)[1] if "\n" in body else ""  # drop the rest of the heading line
        dep = _DEPENDS.search(body)
        depends = tuple(d for d in _ID.findall(dep.group(1)) if d != m.group(1)) if dep else ()
        title = m.group(2).strip()
        out.append(Slice(id=m.group(1), title=title, body=body.strip(), depends=depends))
    return out


@dataclass
class Report:
    created: list[str] = field(default_factory=list)  # slice ids
    skipped: list[str] = field(default_factory=list)  # already imported
    dependencies: list[tuple[str, str]] = field(default_factory=list)  # (slice, depends on)
    # (slice, open slice it needs that the org has no task for): the task stays a draft
    held: list[tuple[str, str]] = field(default_factory=list)


def marks(text: str) -> dict[str, str]:
    """Every slice heading's status mark: `x` done, `~` in progress, `-` dropped, ` ` open."""
    return {m.group(1): m.group(2) for m in _MARK.finditer(text)}


def _existing(db: Session, slice_id: str) -> Task | None:
    return db.scalar(
        select(Task)
        .where(Task.repo_id == AI_ORG_ID, Task.title.like(f"{slice_id}: %"))
        .order_by(Task.created_at)
        .limit(1)
    )


def import_slices(db: Session, text: str, *, actor: str, ready: bool = False) -> Report:
    """One transaction: all slices and their dependencies, or nothing."""
    repo = db.get(Repo, AI_ORG_ID)
    if repo is None or not repo.enabled:
        raise LookupError("the ai-org repository is missing or disabled")
    slices = parse(text)
    report = Report()
    by_id: dict[str, Task] = {}
    importing, mark = {s.id for s in slices}, marks(text)
    for s in slices:
        found = _existing(db, s.id)
        if found is not None:
            by_id[s.id] = found
            report.skipped.append(s.id)
            continue
        # open in the file but not the org's (in progress or dropped) and no earlier task:
        # nothing to link, so the task must not start on its own
        held = [
            d
            for d in s.depends
            if d not in importing and mark.get(d, "x") != "x" and _existing(db, d) is None
        ]
        report.held += [(s.id, d) for d in held]
        desc = f"Slice {s.id} from docs/TASKS.md (imported).\n\n{s.body}"
        by_id[s.id] = tasks.create_task(
            db,
            title=s.task_title,
            description=desc[:MAX_DESC],
            assignee=DIRECTOR,
            actor=actor,
            status="ready" if ready and not held else "draft",
            kind="engineering",
            commit=False,
            repo_id=AI_ORG_ID,
        )
        report.created.append(s.id)
    new = set(report.created)
    for s in slices:
        if s.id not in new:
            continue  # an existing task keeps the dependencies it already has
        for d in s.depends:
            dep = by_id.get(d) or _existing(db, d)  # imported now, or by an earlier run
            if dep is not None:
                db.add(TaskDependency(task_id=by_id[s.id].id, depends_on_id=dep.id))
                report.dependencies.append((s.id, d))
    db.commit()
    return report


def import_file(db: Session, path: Path, *, actor: str, ready: bool = False) -> Report:
    return import_slices(db, path.read_text(encoding="utf-8"), actor=actor, ready=ready)
