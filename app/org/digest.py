"""The daily digest (S23): one briefing section with the day's numbers: done, failed, waiting on
the founder (with the hard-floor items), paid spend, Chief of Staff effectiveness and sign-in days
left. Numbers and item names only, never titles or reasons: it is also pushed to the phone.

The item's evidence is a `digest.computed` event holding the same numbers."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Approval, Event, ModelUsage, Plan
from app.ops import health
from app.org import briefing, deliberation

KEY = "digest"
COS_DAYS = 7  # one day rarely has a plan to judge
FAILED = ("failed_execution", "failed_qa", "blocked")
_FLOOR = "hard floor: "


def _moved_to(db: Session, w: briefing.Window) -> tuple[int, int]:
    """(completed, failed) tasks in the window, each task once, by its last move."""
    last: dict[str, str] = {}
    for e in db.scalars(
        select(Event)
        .where(Event.kind == "task.status", Event.created_at >= w.start, Event.created_at < w.end)
        .order_by(Event.seq)
    ):
        if e.task_id:
            last[e.task_id] = str((e.payload or {}).get("to"))
    states = list(last.values())
    return states.count("completed"), sum(s in FAILED for s in states)


def _waiting(db: Session) -> tuple[int, int, list[str]]:
    """(pending approvals, how many are on the hard floor, which floor items)."""
    rows = db.execute(
        select(Approval.id, Plan.risk_reasons)
        .outerjoin(Plan, Plan.id == Approval.plan_id)
        .where(Approval.status == "pending")
    ).all()
    floor, items = 0, set()
    for _, reasons in rows:
        hit = [r for r in reasons or [] if str(r).startswith(_FLOOR)]
        floor += bool(hit)
        # "hard floor: spend (buy)" -> "spend": the matched words stay in the dashboard
        items |= {str(r).removeprefix(_FLOOR).split(" (")[0] for r in hit}
    return len(rows), floor, sorted(items)


def _spend(db: Session, w: briefing.Window) -> tuple[int, float]:
    """(model calls, dollars on the paid API) in the window."""
    in_window = (ModelUsage.created_at >= w.start, ModelUsage.created_at < w.end)
    calls = db.scalar(select(func.count()).select_from(ModelUsage).where(*in_window)) or 0
    paid = db.scalar(
        select(func.sum(ModelUsage.cost_usd)).where(*in_window, ModelUsage.pricing_basis == "api")
    )
    return calls, float(paid or 0)


def _sign_ins(db: Session, now: datetime) -> list[dict[str, Any]]:
    """Days left per CLI, counted from the stored expiry date (the snapshot may be a tick old)."""
    entries = (health.load(db) or {}).get("cli_auth") or []
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        days = None
        if e.get("expires_at"):
            left = datetime.fromisoformat(str(e["expires_at"])) - now
            days = round(left.total_seconds() / 86400, 1)
        out.append({"label": str(e.get("label")), "state": str(e.get("state")), "days_left": days})
    return out


def numbers(db: Session, w: briefing.Window) -> dict[str, Any]:
    done, failed = _moved_to(db, w)
    waiting, floor, floor_items = _waiting(db)
    calls, paid = _spend(db, w)
    cos = deliberation.effectiveness(db, w.end - timedelta(days=COS_DAYS), w.end)
    return {
        "done": done,
        "failed": failed,
        "waiting": waiting,
        "hard_floor": floor,
        "hard_floor_items": floor_items,
        "calls": calls,
        "paid_usd": round(paid, 4),
        "cos": {k: cos[k] for k in ("plans", "reviewed", "acceptance_pct", "changed_pct")},
        "sign_ins": _sign_ins(db, w.end),
    }


def _sign_in_text(e: dict[str, Any]) -> str:
    if e["state"] in ("failed", "missing", "unknown"):
        return f"{e['label']} {e['state'].upper()}"
    if e["days_left"] is None:
        return f"{e['label']} signed in"
    return f"{e['label']} {max(e['days_left'], 0):g} days left"


def text(n: dict[str, Any]) -> str:
    """One line per number; no blank lines (the phone push takes the body's first paragraph)."""
    floor = f" (hard floor: {n['hard_floor']}"
    floor += f", {', '.join(n['hard_floor_items'])})" if n["hard_floor"] else ")"
    cos = n["cos"]
    if cos["plans"]:
        judged = f"{cos['reviewed']} of {cos['plans']} plan(s) reviewed"
        if cos["acceptance_pct"] is not None:
            judged += f", {cos['acceptance_pct']:g}% of points accepted"
        if cos["changed_pct"] is not None:
            judged += f", {cos['changed_pct']:g}% of plans changed"
    else:
        judged = "no plans to review"
    sign_ins = "; ".join(_sign_in_text(e) for e in n["sign_ins"]) or "not checked yet"
    return "\n".join(
        [
            f"Done: {n['done']} task(s)",
            f"Failed or blocked: {n['failed']} task(s)",
            f"Waiting on you: {n['waiting']} approval(s){floor}",
            f"Spend: ${n['paid_usd']:.2f} on the paid API, {n['calls']} model call(s) in all",
            f"Chief of Staff ({COS_DAYS} days): {judged}",
            f"Sign-in: {sign_ins}",
        ]
    )


@briefing.register(KEY, "Daily digest", 5)
def _digest(db: Session, w: briefing.Window) -> list[briefing.Item]:
    n = numbers(db, w)
    ev = Event(kind="digest.computed", actor=briefing.ROLE, payload=n, data_class="founder_private")
    db.add(ev)
    db.flush()
    return [briefing.Item(text(n), KEY, ev.id, w.end)]


# a snapshot, not a moment in the timeline: its event may be written after the window's end
briefing.EVIDENCE[KEY] = Event
