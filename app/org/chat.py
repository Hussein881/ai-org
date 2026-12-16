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
    Briefing,
    ChatMessage,
    Correction,
    Role,
    Task,
    WorkerStatus,
)
from app.gateway.redact import redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import GatewayError, Halted, PromptPart, utcnow
from app.ops import health
from app.org import briefing, corrections, departments
from app.policy import chain

log = logging.getLogger("aiorg.chat")
CHIEF, CEO = "chief-of-staff", "ceo"
WINDOW = timedelta(hours=24)
MAX_PENDING = 5  # unanswered founder messages; keeps a stuck worker from queueing up model calls
STALE_WORKING = timedelta(minutes=10)
REF_LEN = 10  # record ids are shown to the model shortened; the full id is kept in `refs`
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "cites": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "cites"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["claims"],
    "additionalProperties": False,
}
MAX_CLAIMS = 12
SECTION_LINES = 10  # records shown per briefing section, so a busy section cannot crowd out others
FALLBACK_PER_SECTION = 3


class TooManyPending(Exception):
    pass


class BadTarget(Exception):
    """`about` is not a reply from the organization."""


# ---- posting -----------------------------------------------------------------------------
_MENTION = re.compile(r"^\s*@(ceo|chief[- ]of[- ]staff|cos)\b[\s,:]*", re.I)


def route(text: str) -> tuple[str, str]:
    """(recipient role, text without the @mention). Default recipient: Chief of Staff."""
    m = _MENTION.match(text)
    if m is None:
        return CHIEF, text.strip()
    who = CEO if m.group(1).lower() == "ceo" else CHIEF
    return who, text[m.end() :].strip() or text.strip()


def post(
    db: Session, text: str, actor: str, about: str | None = None
) -> tuple[ChatMessage, ChatMessage]:
    """Store the founder's message and a pending reply the worker will fill in. `about` is the
    reply the founder is correcting ("Correct this" on that message)."""
    waiting = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(ChatMessage.status.in_(("pending", "working")))
    )
    if (waiting or 0) >= MAX_PENDING:
        raise TooManyPending
    refs: list[dict[str, str]] = []
    if about is not None:
        target = db.get(ChatMessage, about)
        if target is None or target.sender == "founder":
            raise BadTarget
        refs = [{"kind": "chat", "id": target.id, "label": "correcting"}]
    text = redact_text(text.strip())  # stored redacted: tasks and corrections copy it
    recipient = route(text)[0]
    ask = ChatMessage(
        sender="founder",
        recipient=recipient,
        actor=actor,
        text=text,
        status="done",
        refs=refs,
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
    chain.authorize(db, "founder", recipient, "chat")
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
        try:
            task = tasks.create_task(
                db, title=title, description=ask.text, assignee=role.slug, actor=ask.actor
            )
        except departments.NotRunnable as e:  # a registered department that is not built yet
            db.rollback()
            return Outcome(f"{role.name} can't take work yet: {e}. Nothing was created.")
    return Outcome(
        f"Done: I asked {role.name} to “{title}”. It is task {task.id[:8]} on the board "
        f"({task.status}).",
        refs=[_task_ref(task)],
        actions=[{"kind": "task_created", "id": task.id}],
    )


def _approved(task: Task) -> Outcome:
    return Outcome(
        f"Approved “{task.title}” (task {task.id[:8]}). It is ready to run.",
        refs=[_task_ref(task)],
        actions=[{"kind": "task_approved", "id": task.id}],
    )


def _approve(db: Session, ask: ChatMessage, what: str) -> Outcome:
    # A retry after a crash must finish the approval it started, never pick another task: the
    # chosen task is written to the founder's message before anything changes.
    chosen = next((a["id"] for a in ask.actions or [] if a.get("kind") == "approve_target"), None)
    if chosen is not None and (done := db.get(Task, chosen)) is not None:
        if done.status == "awaiting_approval":
            tasks.transition(db, done, "ready", actor=ask.actor, reason="approved in chat")
        return _approved(done)
    waiting = list(
        db.scalars(select(Task).where(Task.status == "awaiting_approval").order_by(Task.created_at))
    )
    if not waiting:
        return Outcome("Nothing is waiting for your approval.")
    q = re.sub(r"^task\s+", "", _norm(what)).replace(" ", "")
    if re.fullmatch(r"[0-9a-f]{4,32}", q):  # q has no hyphens, so compare with stored ids without
        cands = [t for t in waiting if t.id.lower().replace("-", "").startswith(q)]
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
    ask.actions = [{"kind": "approve_target", "id": task.id}]
    db.commit()
    tasks.transition(db, task, "ready", actor=ask.actor, reason="approved in chat")
    return _approved(task)


def _correct(db: Session, ask: ChatMessage, what: str) -> Outcome:
    about = next((r["id"] for r in ask.refs or [] if r.get("kind") == "chat"), None)
    previous = db.get(ChatMessage, about) if about else None  # the reply "Correct this" was on
    if previous is None:
        previous = db.scalar(
            select(ChatMessage)
            .where(
                ChatMessage.sender != "founder",
                ChatMessage.seq < ask.seq,
                ChatMessage.status == "done",
            )
            .order_by(ChatMessage.seq.desc())
            .limit(1)
        )
    row = db.scalar(select(Correction).where(Correction.message_id == ask.id))
    if row is None:
        row = corrections.create(
            db,
            what,
            ask.actor,
            "chat",
            previous.id if previous else None,
            message_id=ask.id,
        )
    return Outcome(
        f"Recorded your correction (#{row.id[:8]}). The Chief of Staff is drafting a policy "
        "change from it; you will get an alert with the diff, and can revert it on the Policies "
        "page.",
        actions=[{"kind": "correction_recorded", "id": row.id}],
    )


def act(db: Session, ask: ChatMessage, body: str) -> Outcome | None:
    """The founder's own words decide actions. None means: this is a question, answer it."""
    if any(r.get("kind") == "chat" for r in ask.refs or []):  # sent with "Correct this"
        m = _CORRECT.match(body)
        return _correct(db, ask, m["what"] if m else body)
    if m := _CORRECT.match(body):
        return _correct(db, ask, m["what"])
    if (m := _APPROVE.match(body)) and not body.rstrip().endswith("?"):  # "approve?" asks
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
    refs: dict[str, dict[str, str]]  # "kind:id10" -> {"kind", "id", "label"}; real records only
    by_key: dict[str, str]  # every citable key (records and stats:*) -> the text it vouches for
    digest: list[tuple[str, str]]  # (section, "text [key]") for the no-model fallback
    counts_line: str
    failed: list[str] = field(default_factory=list)  # record sources that could not be read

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
    by_key: dict[str, str] = {}
    lines: list[str] = []
    digest: list[tuple[str, str]] = []

    def add(kind: str, ident: str, label: str, line: str) -> str:
        key = _key(kind, ident)
        refs.setdefault(key, {"kind": kind, "id": ident, "label": label[:120]})
        by_key[key] = f"{by_key[key]} {line}" if key in by_key else line
        lines.append(f"[{key}] {line}")
        return key

    def stat(key: str, line: str) -> None:
        by_key[key] = line
        lines.append(f"[{key}] {line}")

    counts = dict(db.execute(select(Task.status, func.count()).group_by(Task.status)).all())
    lines.append(f"Now: {_when(now)}. Records below cover the last day unless stated.")
    counts_line = (
        "Task counts by status: "
        + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no tasks yet")
        + f". Total tasks: {sum(counts.values())}."
    )
    stat("stats:tasks", counts_line)
    items, overflow, failed = briefing.collect(
        db, briefing.Window(now - WINDOW, now + timedelta(seconds=1))
    )
    # collect() caps each section and reports the rest separately: the true total includes it
    total = len(items) + sum(n for n in overflow.values() if n > 0)
    stat("stats:window", f"Records found in the last day: {total}.")
    failed = list(failed)
    shown: dict[str, int] = {}
    for section, item in items:
        shown[section] = shown.get(section, 0) + 1
        if shown[section] > SECTION_LINES:
            continue
        key = add(
            item.evidence_kind,
            item.evidence_id,
            item.text,
            f"{_when(item.occurred_at)} {item.text}",
        )
        digest.append((section, f"{item.text} [{key}]"))
    for section in sorted({*shown, *overflow}):
        hidden = max(shown.get(section, 0) - SECTION_LINES, 0) + max(overflow.get(section, 0), 0)
        if hidden:
            lines.append(f"({hidden} more {section} records are not listed here.)")
    open_states = ("completed", "cancelled")
    recent = db.scalars(select(Task).order_by(Task.updated_at.desc()).limit(40))
    for t in recent:
        done = "finished" if t.status in open_states else "open"
        add(
            "task",
            t.id,
            tasks.shown_title(t),
            f"task ({done}) “{tasks.shown_title(t)[:100]}” status={t.status} assignee={t.assignee} "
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
    _system_lines(db, now, add, stat, digest, failed)
    # last, so it also names a system source that could not be read
    if failed:
        lines.append("Some record sources could not be read: " + "; ".join(failed))
    return Snapshot(lines, refs, by_key, digest, counts_line, failed)


_DATA_ERRORS = (KeyError, TypeError, ValueError, AttributeError, OverflowError)


def _system_lines(
    db: Session,
    now: datetime,
    add: Callable[[str, str, str, str], str],
    stat: Callable[[str, str], None],
    digest: list[tuple[str, str]],
    failed: list[str],
) -> None:
    """S15: the last backup and restore test (event records, whatever their age), the latest host
    health snapshot and the worker heartbeat, so system questions have a record to cite. A stored
    value of an odd shape makes its line "could not be read"; it never breaks the chat."""
    for prefix, what, ok_word in (
        ("backup", "last backup", "completed"),
        ("restore_test", "last backup restore test", "passed"),
    ):
        ev = health.last_event(db, prefix)
        if ev is None:
            stat(f"stats:{prefix}", f"No {what.removeprefix('last ')} has been recorded yet.")
            continue
        try:
            state = ok_word if ev.kind.endswith(".completed") else "FAILED"
            text = f"{what} {state}: {health.event_detail(ev)}"
            key = add("event", ev.id, what.capitalize(), f"{_when(ev.created_at)} {text}")
        except _DATA_ERRORS:
            failed.append(f"{what}: unreadable")
            continue
        digest.append(("backups", f"{text[:1].upper()}{text[1:]} ({_when(ev.created_at)}) [{key}]"))
    try:
        raw = health.load(db)  # a corrupted row (not a dict) raises here too
        if raw is None:
            stat("stats:health", "No health snapshot has been recorded yet.")
        else:
            taken = datetime.fromisoformat(raw["taken_at"])
            disk, mem = raw.get("disk") or {}, raw.get("memory") or {}
            stale = " (stale)" if now - taken > health.SNAPSHOT_STALE else ""
            line = (
                f"Latest health snapshot taken {_when(taken)}{stale}: disk free "
                f"{int(disk.get('free_mb', 0))} MB of {int(disk.get('total_mb', 0))} MB; memory "
                f"available {int(mem.get('MemAvailable', 0))} MB of "
                f"{int(mem.get('MemTotal', 0))} MB."
            )
            stat("stats:health", line)
            digest.append(("host", line))
    except _DATA_ERRORS:
        failed.append("health snapshot: unreadable")
    row = db.get(WorkerStatus, 1, populate_existing=True)
    beat = row.heartbeat_at if row is not None else None
    if beat is None:
        stat("stats:worker", "Worker heartbeat: never recorded, so the worker is not known alive.")
    else:
        alive = "alive" if now - beat < health.HEARTBEAT_FRESH else "not responding"
        line = f"Worker heartbeat {_when(beat)}: the worker is {alive}."
        stat("stats:worker", line)
        digest.append(("host", line))


_SYNTH = re.compile(
    r"what happened|summar|overnight|why|how come|compare|explain|status|progress|since|report|"
    r"review|plan|recap|going on|\bwhat('s| is) (new|up)\b",
    re.I,
)


def needs_synthesis(text: str) -> bool:
    return len(text) > 160 or bool(_SYNTH.search(text))


_STAMP = re.compile(r"[A-Z][a-z]{2} \d{1,2} \d{2}:\d{2} UTC")
_INLINE_REF = re.compile(r"\s*\[([^\]\s:]+):([^\]\s]+)\]")  # any [kind:id]: a bogus one can't stay
_QUOTED = re.compile(r"[“\"]([^”\"]{2,})[”\"]")
# 1.2 and 06:30 are one number each. A sign directly before a number that does not follow a digit
# belongs to it (delta-25, -25), so -25 is not 25; in 3-4 or 2026-12-13 it is a separator.
# An exponent is part of the token: 3e3 is not 3.
_NUMBER = re.compile(r"(?:(?<!\d)[-+−])?\d+(?:[.,:]\d+)*(?:[eE][-+]?\d+)?")
_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]+\b")
_SENTENCE_START = re.compile(r"(?:^|[.!?:]\s+)$")
# Capitalised words that are not names when they open a sentence.
_PLAIN_OPENERS = frozenset(
    "a an and all also at both but currently for here however if in it its most no nothing now "
    "on one only overnight recently so some that the there these they this those today two "
    "three yesterday when while".split()
)
# "Working on X" and "Currently the X": an -ing/-ly opener is a verb or adverb only before one of
# these. "Billing task is done" is not: there Billing is a name.
_AFTER_VERB = frozenset("on at in to for with the a an through about from by of".split())


def _numbers(text: str) -> set[str]:
    # leading zeros go only from the start of a token: 06:30 is 6:30, but 0.05 is not 0.5
    return {re.sub(r"^([-+]?)0+(?=\d)", r"\1", n.replace("−", "-")) for n in _NUMBER.findall(text)}


def _in(word: str, low: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", low) is not None


def _invented_names(text: str, vouched: str) -> list[str]:
    """Capitalised words that the cited records never mention, as whole words. Only a plain
    sentence opener ("Overnight", "Working on") is excused; the rest must be in the records."""
    low = vouched.lower()
    bad = []
    for m in _NAME.finditer(text):
        w = m[0].lower()
        if _in(w, low):
            continue
        if _SENTENCE_START.search(text[: m.start()]):
            nxt = re.match(r"\s+([A-Za-z]+)", text[m.end() :])
            if w in _PLAIN_OPENERS or (
                w.endswith(("ing", "ly")) and nxt and nxt[1].lower() in _AFTER_VERB
            ):
                continue
        bad.append(m[0])
    return bad


def _unvouched(text: str, vouched: str) -> str | None:
    """Why `text` states something its cited records do not, or None if they vouch for it all."""
    if any(s not in vouched for s in _STAMP.findall(text)):
        return "timestamp not in the cited records"
    stated = _numbers(_STAMP.sub("", text)) - _numbers(_STAMP.sub("", vouched))
    if stated:
        return f"number {sorted(stated)[0]} is not in the cited records"
    if any(q.lower() not in vouched.lower() for q in _QUOTED.findall(text)):
        return "quoted text is not in the cited records"
    if names := _invented_names(text, vouched):
        return f"name {names[0]} is not in the cited records"
    return None


def verify(raw: str, snap: Snapshot) -> tuple[str, list[dict[str, str]]] | str:
    """The answer and the records it cites, or a short reason the model text was rejected.

    Every claim must cite records, and what a claim states (numbers, timestamps, quoted and
    capitalised names) must appear in the records *it* cites, not merely somewhere in the snapshot.
    A claim that cites only stats lines keeps its own words when those lines vouch for them;
    otherwise it is replaced by the lines, so it cannot carry anything else. An exact repeat of
    an earlier claim is dropped. Whether a claim's meaning matches its record is not
    machine-checked."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    try:
        data = json.loads(body)
    except ValueError:
        return "not JSON"
    claims = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(claims, list) or not 0 < len(claims) <= MAX_CLAIMS:
        return "wrong shape"
    texts: list[str] = []
    seen: list[dict[str, str]] = []
    for c in claims:
        text = c.get("text") if isinstance(c, dict) else None
        cites = c.get("cites") if isinstance(c, dict) else None
        if (
            not isinstance(text, str)
            or not text.strip()
            or not isinstance(cites, list)
            or not cites
        ):
            return "claim without a citation"
        keys = [k.strip().strip("[]").strip() if isinstance(k, str) else "" for k in cites]
        keys += [f"{k}:{i}" for k, i in _INLINE_REF.findall(text)]
        unknown = [k for k in keys if k not in snap.by_key]
        if unknown:
            return f"unknown record {unknown[0]}"
        keys = list(dict.fromkeys(keys))
        text = _INLINE_REF.sub("", text).strip()
        if not text:  # a claim that is only a ref says nothing, whatever the ref is
            return "claim without text"
        if all(k.startswith("stats:") for k in keys):
            # S15: the model's own words stay when the cited stats lines vouch for everything they
            # state; otherwise the stats lines stand in for them, so nothing unvouched is shown
            vouched = " ".join(snap.by_key[k] for k in keys)
            if _unvouched(text, vouched) is not None:
                text = vouched
        else:
            # a real count must not vouch for a made-up metric about a record
            keys = [k for k in keys if not k.startswith("stats:")]
            vouched = " ".join(snap.by_key[k] for k in keys)
            if (why := _unvouched(text, vouched)) is not None:
                return why
        if text not in texts:  # an exact repeat says nothing new (live message bead4489)
            texts.append(text)
        for k in keys:
            if k in snap.refs and snap.refs[k] not in seen:
                seen.append(snap.refs[k])
    if snap.failed:  # a clean-looking answer must not hide a source that could not be read
        texts.append("(Some record sources could not be read: " + "; ".join(snap.failed) + ".)")
    # redacted again: decoding the JSON can reveal a key that was written with escapes
    return redact_text(" ".join(texts))[:3000], seen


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
    head = f"{why} Here is what the records show for the last day:"
    per: dict[str, int] = {}
    picked: list[str] = []
    for section, d in snap.digest:  # a few per section, so no section crowds out the rest
        per[section] = per.get(section, 0) + 1
        if per[section] <= FALLBACK_PER_SECTION:
            picked.append(d)
    body = [f"- {d}" for d in picked]
    if snap.failed:  # an empty digest must not claim that nothing happened
        body.append("- Some record sources could not be read: " + "; ".join(snap.failed))
    if not body:
        body = ["- Nothing was recorded."]
    keys = [k for d in picked for k in re.findall(r"\[([a-z_]+:[^\]]+)\]$", d)]
    return Outcome(
        "\n".join([head, *body, snap.counts_line]),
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
            "Answer the founder's message using ONLY the records in the memory block. Write the "
            "answer as short claims; every claim lists in `cites` the refs (the part in square "
            "brackets at the start of a record line, e.g. task:ab12cd34ef or stats:tasks) of the "
            "records it rests on. A claim may only state numbers, times and names that appear in "
            "the records it cites. If the records do not answer the question, say so in a claim "
            "that cites stats:window. You cannot create tasks, approve or change anything in "
            "this reply; if asked to, tell the founder to write “ask <role> to <what>” or "
            "“approve <task id>”. Reply as JSON: "
            '{"claims": [{"text": string, "cites": [refs]}]}.\n\n'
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
    # a reply the gateway had to redact is not parsed: redaction may have changed its structure
    checked = "secret-looking text in the reply" if res.redactions else verify(res.text, snap)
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
    chain.authorize(db, row.sender, "founder", "chat")
    tasks.emit(db, "chat.reply", row.sender, payload={"message_id": row.id})
    db.commit()
    return True
