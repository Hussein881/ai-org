"""Chief of Staff morning status briefing.

Items are collected deterministically from Postgres by a small section registry (a project adds
its own section with `register`, no change here). Every item names one evidence record; a
deterministic QA pass checks evidence exists, no duplicates, and times inside the window. The
model only writes an optional short summary on top, and a failing model never blocks the briefing.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import (
    Alert,
    Briefing,
    BriefingItem,
    Event,
    ModelUsage,
    ProviderQuota,
    Role,
    Task,
)
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, PromptPart
from app.org import alerts, notify, policies
from app.policy import chain

log = logging.getLogger("aiorg.briefing")
ROLE = "chief-of-staff"
SECTION_CAP = 25  # per section; the overflow count is shown, never silently dropped
DECISION_STATES = ("awaiting_approval", "awaiting_info")
STUCK_STATES = ("blocked", "failed_execution", "failed_qa")
EVIDENCE: dict[str, type[Any]] = {
    "event": Event,
    "task": Task,
    "model_usage": ModelUsage,
    "provider_quota": ProviderQuota,
    "alert": Alert,
}


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Item:
    text: str
    evidence_kind: str
    evidence_id: str
    occurred_at: datetime


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    order: int
    collect: Callable[[Session, Window], list[Item]]


_REGISTRY: dict[str, Section] = {}


def register(key: str, title: str, order: int) -> Callable[..., Any]:
    """Decorator: `@register("news", "AI news", 100)` on `def collect(db, window) -> list[Item]`."""

    def deco(
        fn: Callable[[Session, Window], list[Item]],
    ) -> Callable[[Session, Window], list[Item]]:
        _REGISTRY[key] = Section(key, title, order, fn)
        return fn

    return deco


def unregister(key: str) -> None:
    _REGISTRY.pop(key, None)


def sections() -> list[Section]:
    return sorted(_REGISTRY.values(), key=lambda s: (s.order, s.key))


# ---- core sections -------------------------------------------------------------------------
def _in(col: Any, w: Window) -> Any:
    """Half-open [start, end): the next window starts at this one's end, so nothing repeats."""
    return (col >= w.start) & (col < w.end)


def _title(db: Session, task_id: str | None) -> str:
    task = db.get(Task, task_id) if task_id else None
    return tasks.shown_title(task) if task else "a task"


@register("decisions", "Decisions needed", 10)
def _decisions(db: Session, w: Window) -> list[Item]:
    out = [
        Item(
            f"Task waiting for you ({t.status.replace('_', ' ')}): {tasks.shown_title(t)}",
            "task",
            t.id,
            w.end,
        )
        for t in db.scalars(
            select(Task).where(Task.status.in_(DECISION_STATES)).order_by(Task.updated_at)
        )
    ]
    out += [
        Item(f"Alert needs action: {a.title}", "alert", a.id, a.created_at)
        for a in db.scalars(
            select(Alert)
            .where(
                Alert.action_needed,
                Alert.kind != "briefing",
                Alert.read_at.is_(None),
                _in(Alert.created_at, w),
            )
            .order_by(Alert.created_at)
        )
    ]
    return out


@register("exceptions", "Overnight exceptions", 20)
def _exceptions(db: Session, w: Window) -> list[Item]:
    out: list[Item] = []
    for e in db.scalars(
        select(Event)
        .where(_in(Event.created_at, w), Event.kind.in_(("task.status", "control.stopped")))
        .order_by(Event.seq)
    ):
        to = (e.payload or {}).get("to")
        if e.kind == "control.stopped":
            # free-text reason stays on the evidence page, never in briefing/Notion text
            out.append(Item(f"Emergency stop by {e.actor}", "event", e.id, e.created_at))
        elif to in STUCK_STATES:
            title = _title(db, e.task_id)
            out.append(
                Item(f"{title} moved to {str(to).replace('_', ' ')}", "event", e.id, e.created_at)
            )
    out += [
        Item(f"{a.severity.capitalize()} alert: {a.title}", "alert", a.id, a.created_at)
        for a in db.scalars(
            select(Alert)
            .where(
                Alert.severity.in_(("warning", "critical")),
                Alert.kind != "briefing",
                _in(Alert.created_at, w),
            )
            .order_by(Alert.created_at)
        )
    ]
    return out


@register("progress", "Task progress", 30)
def _progress(db: Session, w: Window) -> list[Item]:
    out: list[Item] = []
    for e in db.scalars(
        select(Event)
        .where(_in(Event.created_at, w), Event.kind.in_(("task.created", "task.status")))
        .order_by(Event.seq)
    ):
        title = _title(db, e.task_id)
        if e.kind == "task.created":
            out.append(Item(f"New task: {title}", "event", e.id, e.created_at))
        elif (e.payload or {}).get("to") == "completed":
            out.append(Item(f"Completed: {title}", "event", e.id, e.created_at))
    return out


@register("blocked", "Blocked work", 40)
def _blocked(db: Session, w: Window) -> list[Item]:
    return [
        Item(
            f"{tasks.shown_title(t)} is {t.status.replace('_', ' ')}"
            + (f" ({t.status_reason})" if t.status_reason and not tasks.is_secret(t) else ""),
            "task",
            t.id,
            w.end,
        )
        for t in db.scalars(
            select(Task).where(Task.status.in_(STUCK_STATES)).order_by(Task.updated_at)
        )
    ]


def _provider_pct(db: Session, provider: str, now: datetime) -> float:
    """How full the provider's fullest limit window is, in percent (0 when it has no limits)."""
    from app.config import get_settings
    from app.gateway import ledger
    from app.policy.model_policy import cached_policy

    policy = cached_policy(get_settings().model_policy_path)
    pp = policy.providers.get(provider)
    if pp is None or not pp.limits:
        return 0.0
    pcts = []
    for lim in pp.limits:
        use = ledger.window_usage(db, provider, lim, now, policy)
        pcts.append(100.0 * use.used / use.limit if use.limit else 0.0)
    return max(pcts)


@register("quota", "Quota and spend", 50)
def _quota(db: Session, w: Window) -> list[Item]:
    out: list[Item] = []
    # founder policy "briefing": leave routine quota lines out unless a provider is this full
    min_pct = policies.settings(db, "briefing").quota_min_pct
    rows = db.execute(
        select(
            ModelUsage.provider,
            func.count(),
            func.sum(ModelUsage.cost_usd),
            func.max(ModelUsage.created_at),
        )
        .where(_in(ModelUsage.created_at, w))
        .group_by(ModelUsage.provider)
        .order_by(ModelUsage.provider)
    ).all()
    for provider, calls, cost, last in rows:
        pct = _provider_pct(db, provider, w.end) if min_pct is not None else 0.0
        if min_pct is not None and pct < min_pct:
            continue
        latest = db.scalar(
            select(ModelUsage.id)
            .where(ModelUsage.provider == provider, ModelUsage.created_at == last)
            .limit(1)
        )
        spend = f", ${cost:.2f} spent" if cost else ""
        fill = f", {pct:.0f}% of its limit" if min_pct is not None else ""
        out.append(
            Item(f"{provider}: {calls} call(s){spend}{fill}", "model_usage", str(latest), last)
        )
    for q in db.scalars(select(ProviderQuota).where(ProviderQuota.blocked_until > w.end)):
        out.append(
            Item(
                f"{q.provider} is rate-limited until {q.blocked_until:%H:%M} UTC",
                "provider_quota",
                q.id,
                w.end,
            )
        )
    return out


OPS_FAILED = ("backup.failed", "restore_test.failed")


@register("system", "System", 60)
def _system(db: Session, w: Window) -> list[Item]:
    """S13: a failed backup or restore test in the window, always; on the weekly review day one
    "Backups: n/7 nights OK" line (evidence: the latest backup in the window)."""
    out = [
        Item(
            f"{'Backup' if e.kind.startswith('backup') else 'Backup restore test'} failed: "
            f"{str((e.payload or {}).get('reason', ''))[:160]}",
            "event",
            e.id,
            e.created_at,
        )
        for e in db.scalars(
            select(Event)
            .where(_in(Event.created_at, w), Event.kind.in_(OPS_FAILED))
            .order_by(Event.seq)
        )
    ]
    s = notify.get(db)
    if s.local(w.end).weekday() != s.weekly_review_day:
        return out
    week = list(
        db.scalars(
            select(Event)
            .where(
                Event.kind == "backup.completed",
                Event.created_at >= w.end - timedelta(days=7),
                Event.created_at < w.end,
            )
            .order_by(Event.created_at)
        )
    )
    latest = week[-1] if week else None
    if latest is None or not _in_window(latest.created_at, w) or latest.created_at >= w.end:
        return out  # no backup since the last briefing: the stale/failed alerts say so
    nights = len({e.created_at.date() for e in week})
    p = latest.payload or {}
    size = int(p.get("bytes", 0))
    shown = f"{size / 1_048_576:.1f} MB" if size >= 1_048_576 else f"{size // 1024} KB"
    restore = db.scalar(
        select(Event)
        .where(Event.kind.in_(("restore_test.completed", "restore_test.failed")))
        .order_by(Event.created_at.desc())
        .limit(1)
    )
    tail = (
        f"; last restore test {restore.created_at:%Y-%m-%d} "
        f"{'OK' if restore.kind.endswith('completed') else 'FAILED'}"
        if restore
        else "; no restore test yet"
    )
    out.append(
        Item(
            f"Backups: {min(nights, 7)}/7 nights OK, latest {latest.created_at:%Y-%m-%d %H:%M} UTC "
            f"{shown}{tail}",
            "event",
            latest.id,
            latest.created_at,
        )
    )
    return out


# ---- assembly and QA ----------------------------------------------------------------------
TIMELINE = ("event", "model_usage", "alert")  # records that happened at one moment


def _in_window(t: datetime, w: Window) -> bool:
    return w.start <= t <= w.end  # snapshot items are stamped exactly w.end ("as of")


def qa_check(db: Session, items: list[tuple[str, Item]], w: Window) -> list[str]:
    """Deterministic checks: evidence exists, no duplicates, times (claimed AND, for timeline
    records, the record's own) inside the window. Returns problems (empty = pass). Each problem
    ends with the evidence reference `kind:id`."""
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for section, it in items:
        key = (it.evidence_kind, it.evidence_id)
        ref = f"{it.evidence_kind}:{it.evidence_id}"
        if key in seen:
            problems.append(f"{section}: duplicate evidence {ref}")
        seen.add(key)
        model = EVIDENCE.get(it.evidence_kind)
        row = db.get(model, it.evidence_id) if model is not None else None
        if row is None:
            problems.append(f"{section}: missing evidence {ref}")
        elif it.evidence_kind in TIMELINE and not (w.start <= row.created_at < w.end):
            problems.append(f"{section}: evidence outside the window {ref}")
        timeline = it.evidence_kind in TIMELINE
        if not (_in_window(it.occurred_at, w) and (not timeline or it.occurred_at < w.end)):
            problems.append(f"{section}: time outside the window for {ref}")
    return problems


def collect(db: Session, w: Window) -> tuple[list[tuple[str, Item]], dict[str, int], list[str]]:
    """Runs every registered section; the first item to claim an evidence record keeps it."""
    taken: set[tuple[str, str]] = set()
    picked: list[tuple[str, Item]] = []
    overflow: dict[str, int] = {}
    failed: list[str] = []
    for s in sections():
        try:
            with db.begin_nested():  # a failing section rolls back only itself
                found = s.collect(db, w)
        except Exception:  # one broken section must not lose the whole briefing
            log.exception("briefing section %s failed", s.key)
            overflow[s.key] = -1
            failed.append(f"{s.key}: section failed to load")
            continue
        kept = 0
        for i in found:
            key = (i.evidence_kind, i.evidence_id)
            if key in taken:
                continue
            if kept == SECTION_CAP:
                overflow[s.key] = overflow.get(s.key, 0) + 1
                continue
            taken.add(key)
            picked.append((s.key, i))
            kept += 1
    return picked, overflow, failed


def _summary(
    gateway: Gateway | None, picked: list[tuple[str, Item]]
) -> tuple[str | None, str | None, str | None]:
    if gateway is None:
        return None, None, "no gateway in this process"
    titles = {s.key: s.title for s in sections()}
    lines = [f"[{titles.get(k, k)}] {i.text}" for k, i in picked] or ["(nothing happened)"]
    parts = [
        PromptPart(
            "role_card",
            "You are the Chief of Staff of an AI organization. You write the founder's morning "
            "status briefing: plain, specific, no filler, bad news first.",
        ),
        PromptPart(
            "task",
            "Write a 2-4 sentence summary of these briefing items for the founder. Lead with "
            "decisions he must make and problems, then progress. Use only facts listed.\n\n"
            + "\n".join(lines),
            "founder_private",
            untrusted=True,  # item text includes task titles and reasons
        ),
    ]
    try:
        res = gateway.complete(
            ROLE,
            TaskRef(),
            parts,
            None,
            "founder_private",
            purpose="briefing",
            max_output_tokens=300,
        )
    except GatewayError as e:
        return None, None, f"summary skipped: {type(e).__name__}"
    return res.text.strip()[:2000] or None, res.usage_id, None


def _role_busy(db: Session) -> bool:
    """True if the Chief of Staff is running a real task (its card already shows that)."""
    running = select(Task.id).where(Task.assignee == ROLE, Task.status == "running").limit(1)
    return db.scalar(running) is not None


def build(
    db: Session,
    now: datetime,
    trigger: str,
    gateway: Gateway | None = None,
    window: Window | None = None,
) -> Briefing | None:
    """Writes one briefing. Returns None if a scheduled briefing for that day already exists.
    Items that fail QA are kept out of the briefing (listed under problems instead)."""
    settings = notify.get(db)
    day = settings.local(now).date()
    if window is None:
        last = db.scalar(
            select(Briefing.window_end)
            .where(Briefing.trigger == "scheduler")
            .order_by(Briefing.window_end.desc())
        )
        window = Window(last if last and last < now else now - timedelta(hours=24), now)
    lit = not _role_busy(db)
    if lit:
        tasks.set_role_status(db, ROLE, "working")
    db.commit()
    try:
        picked, overflow, failed = collect(db, window)
        problems = failed + qa_check(db, picked, window)
        bad = {p.rsplit(" ", 1)[-1] for p in problems}
        good = [(k, i) for k, i in picked if f"{i.evidence_kind}:{i.evidence_id}" not in bad]
        db.commit()  # end the read transaction: the model call below may take minutes
        summary, usage_id, summary_note = _summary(gateway, good)
        b = Briefing(
            day=day,
            trigger=trigger,
            window_start=window.start,
            window_end=window.end,
            status="written" if not problems else "qa_failed",
            summary=summary,
            summary_usage_id=usage_id,
            qa={
                "passed": not problems,
                "problems": problems,
                "overflow": overflow,
                "summary_note": summary_note,
                "items": len(good),
                "policies": policies.cited(db),  # the founder policy versions this briefing used
            },
            data_class="founder_private",
        )
        try:
            with db.begin_nested():
                db.add(b)
                db.flush()
        except IntegrityError:  # another tick wrote today's scheduled briefing first
            return None
        for pos, (key, it) in enumerate(good):
            db.add(
                BriefingItem(
                    briefing_id=b.id,
                    section=key,
                    position=pos,
                    text=it.text,
                    evidence_kind=it.evidence_kind,
                    evidence_id=it.evidence_id,
                    occurred_at=it.occurred_at,
                    data_class="founder_private",
                )
            )
        n_decisions = sum(1 for k, _ in good if k == "decisions")
        # S23: the digest is the body's first paragraph: the phone push sends only that
        numbers = next((i.text for k, i in good if k == "digest"), "No digest numbers today.")
        rest = summary or f"{len(good)} item(s). Open the dashboard for the full briefing."
        alerts.raise_alert(
            db,
            kind="briefing",
            severity="warning" if problems else "info",
            title=f"Status briefing {day:%a %d %b}"
            + (f": {n_decisions} decision(s) needed" if n_decisions else ""),
            body=f"{numbers}\n\n{rest}",
            link=f"/briefings/{b.id}",
            evidence_kind="briefing",
            evidence_id=b.id,
            action_needed=n_decisions > 0,
            push=trigger == "scheduler",
        )
        tasks.emit(db, "briefing.written", ROLE, payload={"id": b.id, "trigger": trigger})
        chain.authorize(db, ROLE, "founder", "briefing")
        db.commit()
        return b
    finally:
        db.rollback()  # anything left half-done above
        if lit:
            # lock the role row first (same order as task runs), then look for a running task
            db.execute(select(Role.id).where(Role.slug == ROLE).with_for_update())
            if not _role_busy(db):
                tasks.set_role_status(db, ROLE, "idle")
        db.commit()


def due(db: Session, now: datetime) -> bool:
    s = notify.get(db)
    local = s.local(now)
    hh, mm = (int(x) for x in s.briefing_time.split(":"))
    if (local.hour, local.minute) < (hh, mm):
        return False
    last = db.scalar(
        select(Briefing).where(Briefing.trigger == "scheduler").order_by(Briefing.window_end.desc())
    )
    # compare in the CURRENT timezone: after a timezone change, the last briefing may fall on
    # "today" there even though its stored day differs (no second briefing that morning)
    if last is None:
        return True
    taken = db.scalar(
        select(Briefing.id).where(Briefing.trigger == "scheduler", Briefing.day == local.date())
    )
    return taken is None and last.window_end.astimezone(s.tz).date() < local.date()


def tick(db: Session, now: datetime, gateway: Gateway | None) -> Briefing | None:
    """Called every minute by the scheduler. Catches up if the worker was down at briefing time
    (within the same local day; a fully missed day is covered by the next window, which always
    starts where the last scheduled briefing ended)."""
    if not due(db, now):
        return None
    return build(db, now, "scheduler", gateway)


EVIDENCE["briefing"] = Briefing

from app.org import digest  # noqa: E402, F401 (registers the daily digest section, S23)
