"""Real providers. Raw bodies and stderr are never kept: failures carry a short `kind` only."""

import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.gateway.providers.base import Provider
from app.gateway.steps import StepTracker
from app.gateway.subproc import env_is_clean, run_cli
from app.gateway.types import (
    AUTH_FAILED,
    MalformedOutput,
    ProviderDisabled,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    RateLimited,
)

_LIMIT_TEXT = re.compile(
    r"(?i)usage limit|rate.?limit|limit reached|too many requests|resets? (at|in)"
)
_AUTH_TEXT = re.compile(
    r"(?i)not logged in|please run\W+/?login|invalid (?:api key|credentials)|oauth token"
    r"|authentication[_ ](?:failed|error)|token (?:has )?expired|unauthori[sz]ed|\b401\b"
)


def _auth_failure(*texts: str) -> bool:
    """A failed CLI call whose own error text says the sign-in is gone. Pass only text the CLI
    itself wrote (stderr, its error fields): a model answer or a command's output in a transcript
    is untrusted and may say anything (`401 Unauthorized` in a page the model read)."""
    return any(_AUTH_TEXT.search(t[:2000]) for t in texts)


def _codex_error_text(out: str) -> str:
    """The messages of codex's own `error` / `turn.failed` events; never the items (tool output,
    model text) in the same JSONL stream."""
    found: list[str] = []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or ev.get("type") not in ("error", "turn.failed"):
            continue
        err = ev.get("error")
        for msg in (ev.get("message"), err.get("message") if isinstance(err, dict) else err):
            if isinstance(msg, str):
                found.append(msg[:500])
    return "\n".join(found)


def _int_or_none(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _precheck() -> None:
    """The launch-path guard runs before the prompt exists anywhere outside this process, so any
    failure here (including being killed by a stop) means nothing was sent."""
    try:
        clean = env_is_clean()
    except ProviderError as e:
        raise ProviderError(f"precheck_{e.kind}", not_sent=True) from None
    if not clean:
        raise ProviderError("env_not_clean", not_sent=True)


# Built-in tools a coding worker gets; what each may do is narrowed by its allowlist (S09)
CODER_TOOLS = "Read,Edit,Write,Glob,Grep,Bash"
READ_ONLY_TOOLS = "Read,Glob,Grep,Bash"  # QA (S20): no editing tools; Bash narrowed by allowlist


def _denials(data: dict[str, Any]) -> tuple[str, ...]:
    """Tool names from the result event's `permission_denials` (never their inputs)."""
    raw = data.get("permission_denials")
    names: list[str] = []
    for d in raw if isinstance(raw, list) else []:
        name = d.get("tool_name") if isinstance(d, dict) else None
        if isinstance(name, str) and name:
            names.append(name[:64])
    return tuple(names[:50])


def _claude_result(out: str) -> tuple[dict[str, Any] | None, bool]:
    """The CLI's final answer and whether the output was an event stream. `--output-format
    stream-json` prints one JSON event per line and ends with `{"type": "result", ...}`, whose
    fields are what the single JSON object used to carry. A single object (the old format) is
    accepted too."""
    try:
        whole = json.loads(out)
    except json.JSONDecodeError:
        whole = None
    if isinstance(whole, dict) and whole.get("type") != "result" and "type" in whole:
        whole = None  # a lone event, not an answer
    if isinstance(whole, dict):
        return whole, False
    result: dict[str, Any] | None = None
    stream = False
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict) and "type" in ev:
            stream = True
            if ev["type"] == "result":
                result = ev
    return result, stream


class _FinalResult:
    """A stdout line watcher that keeps the stream's last `{"type": "result"}` event and passes
    every line on to `inner` (the step tracker)."""

    def __init__(self, inner: Callable[[str], None] | None) -> None:
        self._inner = inner
        self.event: dict[str, Any] | None = None

    def __call__(self, line: str) -> None:
        if '"result"' in line and line.lstrip().startswith("{"):
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                ev = None
            if isinstance(ev, dict) and ev.get("type") == "result":
                self.event = ev
        if self._inner is not None:
            self._inner(line)


class ClaudeCli:
    name = "claude_cli"
    supports_workspace = True  # only the gateway's coder role can ask for it

    def available(self) -> bool:
        return shutil.which("claude") is not None

    def argv(self, req: ProviderRequest) -> list[str]:
        ws = req.workspace
        argv = ["claude", "-p", "--model", req.model, "--output-format", "stream-json", "--verbose"]
        if ws is None:
            argv += ["--tools", ""]
        else:
            # deny-by-default: anything outside the allowlist is refused without a prompt; no
            # user/project settings (hooks, plugins, wider permissions) are loaded
            argv += [
                "--tools",
                CODER_TOOLS if ws.writable else READ_ONLY_TOOLS,
                "--allowedTools",
                *ws.allowed_tools,
                "--permission-mode",
                "dontAsk",
                "--permission-prompts",
                "none",
                "--max-turns",
                str(ws.max_turns),
                "--setting-sources",
                "",
            ]
            if ws.append_system_prompt:
                argv += ["--append-system-prompt", ws.append_system_prompt]
        if ws is not None and ws.session_id is not None:
            # S20 warm repair: the session is kept per task (its files live in ws.session_dir)
            argv += ["--resume" if ws.resume else "--session-id", ws.session_id]
        else:
            argv += ["--no-session-persistence"]
        argv += ["--disable-slash-commands", "--strict-mcp-config"]
        if req.schema is not None:
            argv += ["--json-schema", json.dumps(req.schema)]
        return argv

    def call(self, req: ProviderRequest) -> ProviderResponse:
        _precheck()
        ws = req.workspace
        tracker = (
            StepTracker(req.on_step, workspace=ws.path if ws else None) if req.on_step else None
        )
        # The captured stdout is capped, and a long coding session's transcript (every tool result)
        # can fill it before the final result line arrives. That line is kept here as it streams.
        final = _FinalResult(tracker.feed_claude if tracker else None)
        on_line = final
        try:
            if ws is None:
                code, out, err = run_cli(self.argv(req), req.prompt, req.timeout_s, on_line)
            else:
                from app.engineering import sandbox  # deferred: engineering imports gateway modules

                # sandboxed: own clone only, throwaway CLI config, network without host loopback
                bcode, bout, berr = sandbox.run(
                    ws.path,
                    self.argv(req),
                    timeout_s=req.timeout_s,
                    network=True,
                    writable=ws.writable,
                    claude_runtime=True,
                    sessions_dir=ws.session_dir if ws.session_id else None,
                    stdin=req.prompt.encode(),
                    on_line=on_line,
                )
                code = bcode
                out = bout.decode("utf-8", errors="replace")
                err = berr.decode("utf-8", errors="replace")
        finally:
            if tracker is not None:
                tracker.close()
        data, stream = _claude_result(out)
        if final.event is not None:  # the streamed line is complete; `out` may have been cut off
            data, stream = final.event, True
        # a stream's early events (init, rate-limit notices) are not an error message
        diag_src = "" if stream else out[:2000]
        failed_diag = code != 0 and _LIMIT_TEXT.search(diag_src + err[:2000])
        if data is None:
            if failed_diag:
                raise RateLimited(None)
            # plain stdout is the CLI's own message; JSON-shaped text may carry a model reply
            plain = "" if out.lstrip().startswith(("{", "[")) else out
            if code != 0 and _auth_failure(plain, err):
                raise ProviderError(AUTH_FAILED)
            raise MalformedOutput()
        # limit wording only counts in errors: a normal reply may talk about "rate limits"
        if data.get("is_error") or code != 0:
            if failed_diag or _LIMIT_TEXT.search(str(data.get("result", ""))[:2000]):
                raise RateLimited(None)
            # `result` is the CLI's message only when it flags an error; otherwise it's the reply
            cli_text = str(data.get("result", "")) if data.get("is_error") else ""
            if _auth_failure(cli_text, err):
                raise ProviderError(AUTH_FAILED)
            raise ProviderError("cli_error")
        text = data.get("result")
        if code != 0 or not isinstance(text, str) or not text.strip():
            raise MalformedOutput()
        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        return ProviderResponse(
            text,
            _int_or_none(usage.get("input_tokens")),
            _int_or_none(usage.get("output_tokens")),
            _denials(data),
            _int_or_none(usage.get("cache_read_input_tokens")),
            _int_or_none(usage.get("cache_creation_input_tokens")),
        )


class CodexCli:
    name = "codex_cli"

    def available(self) -> bool:
        return shutil.which("codex") is not None

    def call(self, req: ProviderRequest) -> ProviderResponse:
        _precheck()
        argv = [
            "codex",
            "exec",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--json",
            "-",
        ]
        tracker = StepTracker(req.on_step) if req.on_step else None
        try:
            code, out, err = run_cli(
                argv, req.prompt, req.timeout_s, tracker.feed_codex if tracker else None
            )
        finally:
            if tracker is not None:
                tracker.close()
        if code != 0 and _LIMIT_TEXT.search(err[:2000] + out[:2000]):
            raise RateLimited(None)
        if code != 0 and _auth_failure(err, _codex_error_text(out)):
            raise ProviderError(AUTH_FAILED)
        text, tin, tout = "", None, None
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            item = ev.get("item")
            if (
                isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                text = item["text"]
            usage = ev.get("usage")
            if ev.get("type") == "turn.completed" and isinstance(usage, dict):
                tin, tout = (
                    _int_or_none(usage.get("input_tokens")),
                    _int_or_none(usage.get("output_tokens")),
                )
        if code != 0 or not text.strip():
            raise MalformedOutput()
        return ProviderResponse(text, tin, tout)


def _reset_from_headers(h: httpx.Headers, now: datetime) -> datetime | None:
    ra = h.get("retry-after")
    if ra and ra.isdigit():
        return now + timedelta(seconds=int(ra))
    for key, value in h.items():
        if key.lower().endswith("-reset"):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
            except ValueError:
                continue
    return None


class _Http:
    name = ""
    env_key = ""
    url = ""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def available(self) -> bool:
        return bool(os.environ.get(self.env_key))

    def build(self, req: ProviderRequest) -> tuple[str, dict[str, str], dict[str, Any]]:
        raise NotImplementedError

    def parse(self, data: dict[str, Any]) -> ProviderResponse:
        raise NotImplementedError

    def call(self, req: ProviderRequest) -> ProviderResponse:
        key = os.environ.get(self.env_key, "")
        if not key:
            raise ProviderError("key_missing")
        url, headers, body = self.build(req)
        headers = {**headers, **self.auth(key)}
        try:
            with httpx.Client(transport=self.transport, timeout=req.timeout_s) as c:
                r = c.post(url, headers=headers, json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ProviderError("network", not_sent=True) from None
        except httpx.HTTPError:
            raise ProviderError("network") from None
        if r.status_code == 429:
            raise RateLimited(_reset_from_headers(r.headers, datetime.now(UTC)))
        if r.status_code >= 400:
            raise ProviderError(f"http_{r.status_code}")
        try:
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError
            resp = self.parse(data)
        except (ValueError, KeyError, IndexError, TypeError):
            raise MalformedOutput() from None
        if not resp.text.strip():
            raise MalformedOutput()
        return resp

    def auth(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}


class AnthropicApi(_Http):
    name, env_key = "anthropic_api", "ANTHROPIC_API_KEY"

    def auth(self, key: str) -> dict[str, str]:
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}

    def build(self, req: ProviderRequest) -> tuple[str, dict[str, str], dict[str, Any]]:
        content: str | list[dict[str, Any]] = req.prompt
        n = req.cache_prefix_len
        if 0 < n < len(req.prompt):  # S22: cache up to the end of the stable prefix
            content = [
                {"type": "text", "text": req.prompt[:n], "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": req.prompt[n:]},
            ]
        body = {
            "model": req.model,
            "max_tokens": req.max_output_tokens,
            "messages": [{"role": "user", "content": content}],
        }
        return "https://api.anthropic.com/v1/messages", {}, body

    def parse(self, data: dict[str, Any]) -> ProviderResponse:
        text = "".join(b["text"] for b in data["content"] if b.get("type") == "text")
        u = data.get("usage") or {}
        return ProviderResponse(
            text,
            _int_or_none(u.get("input_tokens")),
            _int_or_none(u.get("output_tokens")),
            cache_read_tokens=_int_or_none(u.get("cache_read_input_tokens")),
            cache_write_tokens=_int_or_none(u.get("cache_creation_input_tokens")),
        )


class GeminiApi(_Http):
    name, env_key = "gemini_api", "GEMINI_API_KEY"

    def auth(self, key: str) -> dict[str, str]:
        return {"x-goog-api-key": key}

    def build(self, req: ProviderRequest) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{req.model}:generateContent"
        body = {
            "contents": [{"parts": [{"text": req.prompt}]}],
            "generationConfig": {"maxOutputTokens": req.max_output_tokens},
        }
        return url, {}, body

    def parse(self, data: dict[str, Any]) -> ProviderResponse:
        text = "".join(p["text"] for p in data["candidates"][0]["content"]["parts"] if "text" in p)
        u = data.get("usageMetadata") or {}
        return ProviderResponse(
            text,
            _int_or_none(u.get("promptTokenCount")),
            _int_or_none(u.get("candidatesTokenCount")),
        )


class OpenRouterFree(_Http):
    name, env_key = "openrouter_free", "OPENROUTER_API_KEY"

    def build(self, req: ProviderRequest) -> tuple[str, dict[str, str], dict[str, Any]]:
        body = {
            "model": req.model,
            "max_tokens": req.max_output_tokens,
            "messages": [{"role": "user", "content": req.prompt}],
        }
        return "https://openrouter.ai/api/v1/chat/completions", {}, body

    def parse(self, data: dict[str, Any]) -> ProviderResponse:
        text = data["choices"][0]["message"]["content"]
        if not isinstance(text, str):
            raise TypeError
        u = data.get("usage") or {}
        return ProviderResponse(
            text, _int_or_none(u.get("prompt_tokens")), _int_or_none(u.get("completion_tokens"))
        )


class OpenAiApi:
    """Present but disabled by policy (D-027)."""

    name = "openai_api"

    def available(self) -> bool:
        return False

    def call(self, req: ProviderRequest) -> ProviderResponse:
        raise ProviderDisabled("openai_api is disabled by policy")


def live_providers() -> dict[str, Provider]:
    return {
        "claude_cli": ClaudeCli(),
        "codex_cli": CodexCli(),
        "anthropic_api": AnthropicApi(),
        "gemini_api": GeminiApi(),
        "openrouter_free": OpenRouterFree(),
        "openai_api": OpenAiApi(),
    }
