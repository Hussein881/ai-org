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
    Task,
)
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, PromptPart
from app.org import alerts, notify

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
    return col.between(w.start, w.end)


@register("decisions", "Decisions needed", 10)
def _decisions(db: Session, w: Window) -> list[Item]:
    out = [
        Item(f"Task waiting for you ({t.status.replace('_', ' ')}): {t.title}", "task", t.id, w.end)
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
            reason = (e.payload or {}).get("reason") or "no reason given"
            out.append(Item(f"Emergency stop by {e.actor}: {reason}", "event", e.id, e.created_at))
        elif to in STUCK_STATES:
            title = db.scalar(select(Task.title).where(Task.id == e.task_id)) or "a task"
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
        title = db.scalar(select(Task.title).where(Task.id == e.task_id)) or "a task"
        if e.kind == "task.created":
            out.append(Item(f"New task: {title}", "event", e.id, e.created_at))
        elif (e.payload or {}).get("to") == "completed":
            out.append(Item(f"Completed: {title}", "event", e.id, e.created_at))
    return out


@register("blocked", "Blocked work", 40)
def _blocked(db: Session, w: Window) -> list[Item]:
    return [
        Item(
            f"{t.title} is {t.status.replace('_', ' ')}"
            + (f" ({t.status_reason})" if t.status_reason else ""),
            "task",
            t.id,
            w.end,
        )
        for t in db.scalars(
            select(Task).where(Task.status.in_(STUCK_STATES)).order_by(Task.updated_at)
        )
    ]


@register("quota", "Quota and spend", 50)
def _quota(db: Session, w: Window) -> list[Item]:
    out: list[Item] = []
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
        latest = db.scalar(
            select(ModelUsage.id)
            .where(ModelUsage.provider == provider, ModelUsage.created_at == last)
            .limit(1)
        )
        spend = f", ${cost:.2f} spent" if cost else ""
        out.append(Item(f"{provider}: {calls} call(s){spend}", "model_usage", str(latest), last))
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


# ---- assembly and QA ----------------------------------------------------------------------
def qa_check(db: Session, items: list[tuple[str, Item]], w: Window) -> list[str]:
    """Deterministic checks. Returns problems (empty = pass)."""
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for section, it in items:
        key = (it.evidence_kind, it.evidence_id)
        if key in seen:
            problems.append(f"{section}: duplicate evidence {it.evidence_kind}:{it.evidence_id}")
        seen.add(key)
        model = EVIDENCE.get(it.evidence_kind)
        if model is None or db.get(model, it.evidence_id) is None:
            problems.append(f"{section}: missing evidence {it.evidence_kind}:{it.evidence_id}")
        if not (w.start <= it.occurred_at <= w.end):
            problems.append(f"{section}: time outside the window for {it.evidence_id}")
    return problems


def collect(db: Session, w: Window) -> tuple[list[tuple[str, Item]], dict[str, int]]:
    """Runs every registered section; the first section to claim an evidence record keeps it."""
    taken: set[tuple[str, str]] = set()
    picked: list[tuple[str, Item]] = []
    overflow: dict[str, int] = {}
    for s in sections():
        try:
            found = s.collect(db, w)
        except Exception:  # one broken section must not lose the whole briefing
            log.exception("briefing section %s failed", s.key)
            db.rollback()
            overflow[s.key] = -1
            continue
        fresh = [i for i in found if (i.evidence_kind, i.evidence_id) not in taken]
        for i in fresh[:SECTION_CAP]:
            taken.add((i.evidence_kind, i.evidence_id))
            picked.append((s.key, i))
        if len(fresh) > SECTION_CAP:
            overflow[s.key] = len(fresh) - SECTION_CAP
    return picked, overflow


def _summary(
    db: Session, gateway: Gateway | None, picked: list[tuple[str, Item]]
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


def build(
    db: Session,
    now: datetime,
    trigger: str,
    gateway: Gateway | None = None,
    window: Window | None = None,
) -> Briefing | None:
    """Writes one briefing. Returns None if a scheduled briefing for that day already exists."""
    settings = notify.get(db)
    day = settings.local(now).date()
    if window is None:
        last = db.scalar(
            select(Briefing.window_end)
            .where(Briefing.trigger == "scheduler")
            .order_by(Briefing.window_end.desc())
        )
        window = Window(last if last and last < now else now - timedelta(hours=24), now)
    tasks.set_role_status(db, ROLE, "working")
    db.commit()
    try:
        picked, overflow = collect(db, window)
        problems = qa_check(db, picked, window)
        summary, usage_id, summary_note = _summary(db, gateway, picked)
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
                "items": len(picked),
            },
            data_class="founder_private",
        )
        try:
            with db.begin_nested():
                db.add(b)
                db.flush()
        except IntegrityError:  # another tick wrote today's scheduled briefing first
            db.rollback()
            return None
        for pos, (key, it) in enumerate(picked):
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
        n_decisions = sum(1 for k, _ in picked if k == "decisions")
        alerts.raise_alert(
            db,
            kind="briefing",
            severity="warning" if problems else "info",
            title=f"Status briefing {day:%a %d %b}"
            + (f": {n_decisions} decision(s) needed" if n_decisions else ""),
            body=summary or f"{len(picked)} item(s). Open the dashboard for the full briefing.",
            link=f"/briefings/{b.id}",
            evidence_kind="briefing",
            evidence_id=b.id,
            action_needed=n_decisions > 0,
        )
        tasks.emit(db, "briefing.written", ROLE, payload={"id": b.id, "trigger": trigger})
        tasks.emit(db, "message", ROLE, payload={"from": ROLE, "to": "founder"})
        db.commit()
        return b
    finally:
        tasks.set_role_status(db, ROLE, "idle")
        db.commit()


def due(db: Session, now: datetime) -> bool:
    s = notify.get(db)
    local = s.local(now)
    hh, mm = (int(x) for x in s.briefing_time.split(":"))
    if (local.hour, local.minute) < (hh, mm):
        return False
    exists = db.scalar(
        select(Briefing.id).where(Briefing.trigger == "scheduler", Briefing.day == local.date())
    )
    return exists is None


def tick(db: Session, now: datetime, gateway: Gateway | None) -> Briefing | None:
    """Called every minute by the scheduler. Catches up if the worker was down at briefing time."""
    if not due(db, now):
        return None
    return build(db, now, "scheduler", gateway)


EVIDENCE["briefing"] = Briefing
