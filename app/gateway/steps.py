"""Live tool-use steps (S18): turn a CLI's JSON-lines stream into short `run.step` records.

A step says which tool ran, on what (a file path, or a command's first word and redacted
arguments), how long it took and whether it worked. It never carries file contents, edit text or
a tool's output: only the allowlisted input keys below are ever read, and the reply text of the
stream is never looked at. Everything here is best effort: a malformed line is skipped."""

import json
import logging
import re
import shlex
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.gateway.redact import redact_text

log = logging.getLogger("aiorg.steps")

MAX_TARGET = 120  # characters of a path or command shown
MAX_PENDING = 200  # tool calls waiting for their result
BATCH_SECONDS = 1.0  # at most one `run.step` event per second per call
MAX_PER_CALL = 400  # more than this are counted, not listed

# Claude tool -> the one input key that names what it works on. Content keys (`content`,
# `old_string`, `new_string`, `edits`, ...) are never read.
_CLAUDE_TARGET_KEY = {
    "Read": "file_path",
    "Edit": "file_path",
    "Write": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
    "Glob": "pattern",
    "Grep": "pattern",
    "Bash": "command",
}
_COMMAND_TOOLS = {"Bash"}


@dataclass(frozen=True)
class Step:
    tool: str
    target: str
    ms: int | None  # None: the stream gave no start time or the call never finished
    ok: bool

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "target": self.target, "ms": self.ms, "ok": self.ok}


# Secrets that redact.py's shapes do not see on a command line: a password glued to `-p` (mysql;
# not a port like `-p2222`) and the value of a long secret-named flag, quoted or not.
# a whole shell word: quoted parts and bare parts glued together; an unterminated quote runs on
_VALUE = r"""(?:"[^"]*"?|'[^']*'?|[^\s"'])+"""
_ARG_SECRET = re.compile(
    rf"""(?ix)
    (?<=\s)-p(?!\d+(?:\s|$))(?=\S{{4}}|["']){_VALUE}
    |(?<=\s)(--[\w-]*(?:password|passwd|token|secret|api[-_]?key|access[-_]?key|credential)
             [\w-]*[=\s]+){_VALUE}
    """
)


def command_target(command: str) -> str:
    """First word, then the arguments of the first line only (a heredoc body or a multi-line
    script is not shown), redacted and cut."""
    first = command.strip().splitlines()[0] if command.strip() else ""
    first = _ARG_SECRET.sub(lambda m: (m.group(1) or "-p") + "[REDACTED:arg]", first)
    return redact_text(first)[:MAX_TARGET]


def path_target(path: str, workspace: str | None) -> str:
    if workspace and path.startswith(workspace.rstrip("/") + "/"):
        path = path[len(workspace.rstrip("/")) + 1 :]
    return redact_text(path.splitlines()[0] if path.strip() else "")[:MAX_TARGET]


def _unwrap_shell(command: str) -> str:
    """`/bin/bash -lc "pytest -q"` -> `pytest -q` (codex wraps every command like this)."""
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    if len(words) >= 3 and words[0].rsplit("/", 1)[-1] in ("bash", "sh", "zsh"):
        if words[1] in ("-c", "-lc", "-l", "-ic"):
            return words[-1]
    return command


class StepTracker:
    """Feed it the CLI's stdout lines as they arrive; it calls `on_step` for each finished tool
    use. `clock` is monotonic seconds (injected by tests)."""

    def __init__(
        self,
        on_step: Callable[[Step], None],
        *,
        workspace: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._emit = on_step
        self._ws = workspace
        self._clock = clock
        self._open: dict[str, tuple[str, str, float]] = {}  # id -> tool, target, started

    # ---- entry points --------------------------------------------------------------------
    def feed_claude(self, line: str) -> None:
        ev = _load(line)
        if ev is None:
            return
        msg = ev.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            return
        for block in content:
            if not isinstance(block, dict):
                continue
            if ev.get("type") == "assistant" and block.get("type") == "tool_use":
                self._claude_start(block)
            elif ev.get("type") == "user" and block.get("type") == "tool_result":
                self._finish(str(block.get("tool_use_id", "")), block.get("is_error") is not True)

    def feed_codex(self, line: str) -> None:
        ev = _load(line)
        if ev is None:
            return
        kind, item = ev.get("type"), ev.get("item")
        if not isinstance(item, dict) or kind not in ("item.started", "item.completed"):
            return
        item_type, key = item.get("type"), str(item.get("id", ""))
        if item_type == "command_execution":
            cmd = item.get("command")
            text = _unwrap_shell(cmd) if isinstance(cmd, str) else ""
            tool, target = "Bash", command_target(text)
            ok = item.get("exit_code") in (0, None) and item.get("status") != "failed"
        elif item_type == "file_change":
            changes = item.get("changes")
            paths = [
                c["path"]
                for c in (changes if isinstance(changes, list) else [])
                if isinstance(c, dict) and isinstance(c.get("path"), str)
            ]
            tool = "Edit"
            target = path_target(paths[0], self._ws) if paths else ""
            if len(paths) > 1:
                target = f"{target} (+{len(paths) - 1})"[:MAX_TARGET]
            ok = item.get("status") != "failed"
        elif item_type == "mcp_tool_call":
            tool, target = "mcp", redact_text(str(item.get("tool", "")))[:MAX_TARGET]
            ok = item.get("status") != "failed"
        else:
            return  # messages, reasoning, plans: not tool use
        if kind == "item.started":
            if key:  # without an id its completion could not be matched to it
                self._begin(key, tool, target)
        else:
            self._finish(key, ok, fallback=(tool, target))

    # ---- internals -----------------------------------------------------------------------
    def _claude_start(self, block: dict[str, Any]) -> None:
        tool, call_id = block.get("name"), block.get("id")
        if not isinstance(tool, str) or not isinstance(call_id, str) or not call_id:
            return  # no id: its result could not be matched to it (and calls would collide)
        tool = tool[:40]
        inp = block.get("input")
        target = ""
        field = _CLAUDE_TARGET_KEY.get(tool)
        if field and isinstance(inp, dict) and isinstance(inp.get(field), str):
            raw = inp[field]
            target = command_target(raw) if tool in _COMMAND_TOOLS else path_target(raw, self._ws)
        self._begin(call_id, tool, target)

    def _begin(self, key: str, tool: str, target: str) -> None:
        if len(self._open) < MAX_PENDING:
            self._open[key] = (tool, target, self._clock())

    def _finish(self, key: str, ok: bool, fallback: tuple[str, str] | None = None) -> None:
        started = self._open.pop(key, None)
        if started is not None:
            tool, target, t0 = started
            ms: int | None = max(int((self._clock() - t0) * 1000), 0)
        elif fallback is not None:
            (tool, target), ms = fallback, None  # only the completed event was seen
        else:
            return
        self._emit(Step(tool, target, ms, ok))

    def close(self) -> None:
        """Calls that never returned (the run was stopped or timed out) count as failed."""
        for tool, target, _ in self._open.values():
            self._emit(Step(tool, target, None, False))
        self._open.clear()


def _load(line: str) -> dict[str, Any] | None:
    try:
        ev = json.loads(line)
    except (json.JSONDecodeError, RecursionError):
        return None
    return ev if isinstance(ev, dict) else None


class StepBatcher:
    """Collects steps and hands them to `flush` at most once per `BATCH_SECONDS` (a timer sends
    what is still waiting), so the database is not flooded. Thread safe: the CLI's reader
    thread adds, a timer thread or the caller flushes."""

    def __init__(
        self,
        flush: Callable[[list[dict[str, Any]], int], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        interval: float = BATCH_SECONDS,
    ) -> None:
        self._flush_fn = flush
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._pending: list[dict[str, Any]] = []
        self._dropped = 0  # steps past MAX_PER_CALL
        self._total = 0
        self._last = float("-inf")
        self._timer: threading.Timer | None = None
        self._closed = False

    def add(self, step: Step) -> None:
        with self._lock:
            if self._closed:
                return
            self._total += 1
            if self._total > MAX_PER_CALL:
                self._dropped += 1
            else:
                self._pending.append(step.as_dict())
            due = self._last + self._interval
            now = self._clock()
            if now >= due:
                batch = self._take(now)
            else:
                batch = None
                if self._timer is None and (self._pending or self._dropped):
                    self._timer = threading.Timer(max(due - now, 0.0), self._on_timer)
                    self._timer.daemon = True
                    self._timer.start()
        if batch is not None:
            self._send(*batch)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            batch = self._take(self._clock()) if (self._pending or self._dropped) else None
        if batch is not None:
            self._send(*batch)

    def _on_timer(self) -> None:
        with self._lock:
            self._timer = None
            if self._closed or not (self._pending or self._dropped):
                return
            batch = self._take(self._clock())
        self._send(*batch)

    def _take(self, now: float) -> tuple[list[dict[str, Any]], int]:
        batch, dropped = self._pending, self._dropped
        self._pending, self._dropped, self._last = [], 0, now
        return batch, dropped

    def _send(self, steps: list[dict[str, Any]], dropped: int) -> None:
        try:
            self._flush_fn(steps, dropped)
        except Exception as e:  # noqa: BLE001 (visibility must never break a model call)
            log.warning("could not record run steps: %s", type(e).__name__)
