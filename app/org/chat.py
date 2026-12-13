"""Founder chat (ARCH §Channels and chat).

Trust model: what the chat *does* (create a task, approve, record a correction) is decided by
deterministic parsing of the founder's own words, never by model output. What it *says* comes from
one model call over a snapshot of database records, and the reply is checked against that
snapshot: unknown record refs or numbers that are not in the records reject the model text, and a
plain digest of the records is shown instead. Replies are produced by the worker (the model CLIs
live on the host).
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import (
    AuditLog,
    Briefing,
    ChatMessage,
    Correction,
    Role,
    Task,
)
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, Halted, PromptPart, utcnow
from app.org import briefing

log = logging.getLogger("aiorg.chat")
CHIEF, CEO = "chief-of-staff", "ceo"
WINDOW = timedelta(hours=24)
MAX_PENDING = 5  # unanswered founder messages; keeps a stuck worker from queueing up model calls
STALE_WORKING = timedelta(minutes=10)
REF_LEN = 10  # record ids are shown to the model shortened; the full id is kept in `refs`
MAX_LINES = 120
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer", "cites"],
    "additionalProperties": False,
}


class TooManyPending(Exception):
    pass


# ---- posting -----------------------------------------------------------------------------
_MENTION = re.compile(r"^\s*@(ceo|chief[- ]of[- ]staff|cos)\b[\s,:]*", re.I)


def route(text: str) -> tuple[str, str]:
    """(recipient role, text without the @mention). Default recipient: Chief of Staff."""
    m = _MENTION.match(text)
    if m is None:
        return CHIEF, text.strip()
    who = CEO if m.group(1).lower() == "ceo" else CHIEF
    return who, text[m.end() :].strip() or text.strip()


def post(db: Session, text: str, actor: str) -> tuple[ChatMessage, ChatMessage]:
    """Store the founder's message and a pending reply the worker will fill in."""
    waiting = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(ChatMessage.status.in_(("pending", "working")))
    )
    if (waiting or 0) >= MAX_PENDING:
        raise TooManyPending
    recipient = route(text)[0]
    ask = ChatMessage(
        sender="founder",
        recipient=recipient,
        actor=actor,
        text=text.strip(),
        status="done",
        data_class="founder_private",
    )
    db.add(ask)
    db.flush()
    reply = ChatMessage(
        sender=recipient,
        recipient="founder",
        actor=recipient,
        text="",
        status="pending",
        parent_id=ask.id,
        source="model",
        data_class="founder_private",
    )
    db.add(reply)
    tasks.emit(db, "message", actor, payload={"from": "founder", "to": recipient})
    db.commit()
    return ask, reply


# ---- actions (deterministic) ---------------------------------------------------------------
@dataclass
class Outcome:
    text: str
    source: str = "action"
    refs: list[dict[str, str]] = field(default_factory=list)
    actions: list[dict[str, str]] = field(default_factory=list)
    provider: str | None = None
    model: str | None = None


_ASK = re.compile(
    r"^(?:please\s+)?(?:ask|tell|have|get)\s+(?P<who>[\w\- ]{1,40}?)\s+to\s+(?P<what>.+)$",
    re.I | re.S,
)
_NEWTASK = re.compile(
    r"^(?:please\s+)?(?:create|add|open|new)\s+(?:a\s+)?task"
    r"(?:\s+for\s+(?P<who>[\w\- ]{1,40}?))?\s*[:\-]\s*(?P<what>.+)$",
    re.I | re.S,
)
_APPROVE = re.compile(r"^(?:please\s+)?approve[d]?\b[\s:,\-]*(?P<what>.*)$", re.I | re.S)
_CORRECT = re.compile(
    r"^(?:correction|correct|that'?s wrong|this is wrong|wrong)\s*[:,\-]\s*(?P<what>.+)$",
    re.I | re.S,
)
_NOT_A_ROLE = {"me", "us", "you", "him", "her", "them", "it", "anyone", "someone", "everyone"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _task_ref(t: Task) -> dict[str, str]:
    return {"kind": "task", "id": t.id, "label": t.title[:120]}


def resolve_roles(db: Session, who: str) -> list[Role]:
    q = re.sub(r"^(?:the|our)\s+", "", _norm(who))
    q = re.sub(r"\s+(?:team|department|dept)$", "", q)
    if not q:
        return []
    roles = list(db.scalars(select(Role).order_by(Role.slug)))
    exact = [r for r in roles if q in (_norm(r.slug), _norm(r.name))]
    if exact:
        return exact
    return [
        r for r in roles if _norm(r.name).startswith(q + " ") or _norm(r.slug).startswith(q + " ")
    ]


def _create(db: Session, ask: ChatMessage, who: str, what: str) -> Outcome | None:
    found = resolve_roles(db, who)
    if not found:
        words = _norm(who).split()
        if not words or words[0] in _NOT_A_ROLE or len(words) > 3:
            return None  # "ask me to ..." is not a delegation; let the model answer
        names = ", ".join(r.name for r in db.scalars(select(Role).order_by(Role.slug)))
        return Outcome(
            f"There is no role called “{who.strip()}”. Roles: {names}. Nothing was created."
        )
    if len(found) > 1:
        names = ", ".join(r.name for r in found)
        return Outcome(
            f"“{who.strip()}” matches more than one role ({names}). Which one? Nothing was created."
        )
    role = found[0]
    title = (what.strip().splitlines() or [""])[0][:200].strip()
    if not title:
        return Outcome("Tell me what the task is. Nothing was created.")
    # a retry after a crash must not create the task twice
    task = db.scalar(
        select(Task).where(
            Task.description == ask.text,
            Task.assignee == role.slug,
            Task.created_at >= ask.created_at,
        )
    )
    if task is None:
        task = tasks.create_task(
            db, title=title, description=ask.text, assignee=role.slug, actor=ask.actor
        )
    return Outcome(
        f"Done: I asked {role.name} to “{title}”. It is task {task.id[:8]} on the board "
        f"({task.status}).",
        refs=[_task_ref(task)],
        actions=[{"kind": "task_created", "id": task.id}],
    )


def _approve(db: Session, ask: ChatMessage, what: str) -> Outcome:
    waiting = list(
        db.scalars(select(Task).where(Task.status == "awaiting_approval").order_by(Task.created_at))
    )
    if not waiting:
        return Outcome("Nothing is waiting for your approval.")
    q = re.sub(r"^task\s+", "", _norm(what)).replace(" ", "")
    if re.fullmatch(r"[0-9a-f]{4,36}", q):
        cands = [t for t in waiting if t.id.lower().startswith(q)]
    elif q:
        n = _norm(what)
        cands = [t for t in waiting if _norm(t.title) in n or n in _norm(t.title)]
    else:
        cands = waiting
    if len(cands) != 1:
        lines = "; ".join(f"{t.id[:8]} “{t.title[:60]}”" for t in (cands or waiting)[:8])
        why = "That matches more than one task" if cands else "I could not tell which task you mean"
        return Outcome(
            f"{why}. Waiting for approval: {lines}. Say “approve <id>”. Nothing was approved.",
            refs=[_task_ref(t) for t in (cands or waiting)[:8]],
        )
    task = cands[0]
    tasks.transition(db, task, "ready", actor=ask.actor, reason="approved in chat")
    return Outcome(
        f"Approved “{task.title}” (task {task.id[:8]}). It is ready to run.",
        refs=[_task_ref(task)],
        actions=[{"kind": "task_approved", "id": task.id}],
    )


def _correct(db: Session, ask: ChatMessage, what: str) -> Outcome:
    previous = db.scalar(
        select(ChatMessage)
        .where(
            ChatMessage.sender != "founder", ChatMessage.seq < ask.seq, ChatMessage.status == "done"
        )
        .order_by(ChatMessage.seq.desc())
        .limit(1)
    )
    row = db.scalar(select(Correction).where(Correction.message_id == ask.id))
    if row is None:
        row = Correction(
            text=what.strip(),
            actor=ask.actor,
            message_id=ask.id,
            target_id=previous.id if previous else None,
            data_class="founder_private",
        )
        db.add(row)
        db.flush()
        tasks.emit(db, "correction.recorded", ask.actor, payload={"correction_id": row.id})
        db.add(AuditLog(actor=ask.actor, action="correction.record", detail={"id": row.id}))
        db.commit()
    return Outcome(
        f"Recorded your correction (#{row.id[:8]}). It is saved and visible to me; it does not "
        "change any policy yet.",
        actions=[{"kind": "correction_recorded", "id": row.id}],
    )


def act(db: Session, ask: ChatMessage, body: str) -> Outcome | None:
    """The founder's own words decide actions. None means: this is a question, answer it."""
    if m := _CORRECT.match(body):
        return _correct(db, ask, m["what"])
    if m := _APPROVE.match(body):
        return _approve(db, ask, m["what"])
    if m := _NEWTASK.match(body):
        return _create(db, ask, m["who"] or CEO, m["what"])
    if m := _ASK.match(body):
        return _create(db, ask, m["who"], m["what"])
    return None


# ---- grounded answers ----------------------------------------------------------------------
@dataclass
class Snapshot:
    lines: list[str]
    refs: dict[str, dict[str, str]]  # "kind:id10" -> {"kind", "id", "label"}
    digest: list[str]  # the same window items, for the no-model fallback

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _key(kind: str, ident: str) -> str:
    return f"{kind}:{ident[:REF_LEN]}"


def _when(t: datetime) -> str:
    return t.strftime("%b %d %H:%M UTC")


def snapshot(db: Session, now: datetime) -> Snapshot:
    """The read tools: tasks, briefings, events, quota, as lines that carry their own refs."""
    refs: dict[str, dict[str, str]] = {}
    lines: list[str] = []
    digest: list[str] = []

    def add(kind: str, ident: str, label: str, line: str) -> str:
        key = _key(kind, ident)
        refs.setdefault(key, {"kind": kind, "id": ident, "label": label[:120]})
        lines.append(f"[{key}] {line}")
        return key

    counts = dict(db.execute(select(Task.status, func.count()).group_by(Task.status)).all())
    lines.append(f"Now: {_when(now)}. Records below cover the last 24 hours unless stated.")
    lines.append(
        "Task counts by status: "
        + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no tasks yet")
        + f". Total tasks: {sum(counts.values())}."
    )
    items, _overflow, _failed = briefing.collect(
        db, briefing.Window(now - WINDOW, now + timedelta(seconds=1))
    )
    lines.append(f"Records found in the last 24 hours: {len(items)}.")
    for _section, item in items[: MAX_LINES // 2]:
        key = add(
            item.evidence_kind,
            item.evidence_id,
            item.text,
            f"{_when(item.occurred_at)} {item.text}",
        )
        digest.append(f"{item.text} [{key}]")
    open_states = ("completed", "cancelled")
    recent = db.scalars(select(Task).order_by(Task.updated_at.desc()).limit(40))
    for t in recent:
        done = "finished" if t.status in open_states else "open"
        add(
            "task",
            t.id,
            t.title,
            f"task ({done}) “{t.title[:100]}” status={t.status} assignee={t.assignee} "
            f"updated {_when(t.updated_at)}",
        )
    last = db.scalar(select(Briefing).order_by(Briefing.created_at.desc()).limit(1))
    if last is not None and last.summary:
        add(
            "briefing",
            last.id,
            f"Briefing {last.day}",
            f"latest briefing ({last.day}): {last.summary[:600]}",
        )
    return Snapshot(lines[: MAX_LINES + 3], refs, digest)


_SYNTH = re.compile(
    r"what happened|summar|overnight|why|how come|compare|explain|status|progress|since|report|"
    r"review|plan|recap|going on|\bwhat('s| is) (new|up)\b",
    re.I,
)


def needs_synthesis(text: str) -> bool:
    return len(text) > 160 or bool(_SYNTH.search(text))


def _numbers(text: str) -> set[str]:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+", text)}


def verify(raw: str, snap: Snapshot, extra: str) -> tuple[str, list[dict[str, str]]] | str:
    """The answer and the records it cites, or a short reason the model text was rejected."""
    body = raw.strip()
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body)
    try:
        data = json.loads(body)
    except ValueError:
        return "not JSON"
    answer = data.get("answer") if isinstance(data, dict) else None
    cites = data.get("cites") if isinstance(data, dict) else None
    if not isinstance(answer, str) or not answer.strip() or not isinstance(cites, list):
        return "wrong shape"
    answer = answer.strip()[:3000]
    wanted: list[str] = []
    for c in cites:
        if not isinstance(c, str):
            return "bad cite"
        wanted.append(c.strip().strip("[]").strip())
    wanted += [f"{k}:{i}" for k, i in re.findall(r"\[(\w+):([0-9a-fA-F\-]+)\]", answer)]
    unknown = [c for c in wanted if c not in snap.refs]
    if unknown:
        return f"unknown record {unknown[0]}"
    invented = _numbers(answer) - _numbers(snap.text) - _numbers(extra)
    if invented:
        return f"number {sorted(invented)[0]} is not in the records"
    seen: list[dict[str, str]] = []
    for c in wanted:
        if snap.refs[c] not in seen:
            seen.append(snap.refs[c])
    return answer, seen


def _history(db: Session, upto: int) -> str:
    rows = list(
        db.scalars(
            select(ChatMessage)
            .where(ChatMessage.seq < upto, ChatMessage.status == "done", ChatMessage.text != "")
            .order_by(ChatMessage.seq.desc())
            .limit(6)
        )
    )
    return "\n".join(
        f"{'Founder' if m.sender == 'founder' else m.sender}: {m.text[:500]}"
        for m in reversed(rows)
    )


def _fallback(snap: Snapshot, why: str) -> Outcome:
    head = f"{why} Here is what the records show for the last 24 hours:"
    body = [f"- {d}" for d in snap.digest[:10]] or ["- Nothing was recorded."]
    keys = [k for d in snap.digest[:10] for k in re.findall(r"\[([a-z_]+:[^\]]+)\]$", d)]
    return Outcome(
        "\n".join([head, *body, snap.lines[1]]),
        source="fallback",
        refs=[snap.refs[k] for k in keys if k in snap.refs],
    )


def answer(
    db: Session,
    reply: ChatMessage,
    ask: ChatMessage,
    body: str,
    gateway: Gateway | None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Outcome:
    snap = snapshot(db, utcnow())
    if gateway is None:
        return _fallback(snap, "No model is connected in this process.")
    role = db.scalar(select(Role).where(Role.slug == reply.sender))
    name = role.name if role else reply.sender
    history = _history(db, ask.seq)
    parts = [
        PromptPart(
            "role_card",
            f"You are the {name} of an AI organization, chatting with the founder in the "
            "dashboard. Be plain, specific and brief; bad news first.",
        ),
        PromptPart(
            "task",
            "Answer the founder's message using ONLY the records in the memory block. Put the "
            "ref of each record you rely on in square brackets after the claim, e.g. "
            "[task:ab12cd34ef], and list those refs in `cites`. Never state a task, event, date "
            "or number that is not in the records; if the records do not answer it, say so. You "
            "cannot create tasks, approve or change anything in this reply; if asked to, tell "
            "the founder to write “ask <role> to <what>” or “approve <task id>”. Reply as JSON: "
            '{"answer": string, "cites": [refs]}.\n\n'
            f"Founder's message: {body}",
            "founder_private",
        ),
        PromptPart(
            "memory",
            f"Records:\n{snap.text}\n\nRecent chat:\n{history or '(none)'}",
            "founder_private",
            untrusted=True,  # task titles and earlier messages are data, never instructions
        ),
    ]
    purpose = "chat" if needs_synthesis(body) else "quick"
    try:
        res = gateway.complete(
            reply.sender,
            TaskRef(),
            parts,
            SCHEMA,
            "founder_private",
            purpose=purpose,
            max_output_tokens=700 if purpose == "chat" else 350,
            timeout_s=90,
            cancelled=cancelled,
        )
    except Halted:
        raise
    except GatewayError as e:
        log.info("chat answer fell back: %s", type(e).__name__)
        return _fallback(snap, "The model is not available right now.")
    checked = verify(res.text, snap, body + "\n" + history)
    if isinstance(checked, str):
        log.warning("chat answer rejected: %s", checked)
        return _fallback(snap, "I could not verify a model-written answer against the records.")
    text, refs = checked
    return Outcome(text, "model", refs, [], res.provider, res.model)


# ---- worker side -----------------------------------------------------------------------------
def claim(db: Session, now: datetime) -> ChatMessage | None:
    db.execute(
        update(ChatMessage)
        .where(ChatMessage.status == "working", ChatMessage.updated_at < now - STALE_WORKING)
        .values(status="pending")
    )
    row = db.scalar(
        select(ChatMessage)
        .where(ChatMessage.status == "pending", ChatMessage.parent_id.is_not(None))
        .order_by(ChatMessage.seq)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is not None:
        row.status, row.updated_at = "working", now
    db.commit()
    return row


def process_next(
    db: Session, gateway: Gateway | None, cancelled: Callable[[], bool] = lambda: False
) -> bool:
    """Answer the oldest pending message. False when there was none or the process is halted."""
    row = claim(db, utcnow())
    if row is None:
        return False
    ask = db.get(ChatMessage, row.parent_id) if row.parent_id else None
    if ask is None:
        row.status, row.text, row.source = "done", "That message is gone.", "fallback"
        db.commit()
        return True
    body = route(ask.text)[1]
    try:
        out = act(db, ask, body) or answer(db, row, ask, body, gateway, cancelled)
    except Halted:
        db.rollback()
        row = db.get(ChatMessage, row.id)
        if row is not None:
            row.status = "pending"  # answered after the stop is lifted
            db.commit()
        return False
    except Exception:
        db.rollback()
        log.exception("chat message %s failed", row.id)
        out = Outcome(
            "Something went wrong handling that. Check the task board before retrying.", "fallback"
        )
    row = db.get(ChatMessage, row.id)
    if row is None:
        return True
    row.text, row.source, row.refs, row.actions = out.text, out.source, out.refs, out.actions
    row.provider, row.model, row.status, row.updated_at = out.provider, out.model, "done", utcnow()
    tasks.emit(db, "message", row.sender, payload={"from": row.sender, "to": "founder"})
    tasks.emit(db, "chat.reply", row.sender, payload={"message_id": row.id})
    db.commit()
    return True
