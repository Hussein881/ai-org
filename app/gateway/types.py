"""Shared gateway types. Data classes are ordered: public < founder_private < secret."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

DataClass = Literal["public", "founder_private", "secret"]
PartKind = Literal["constitution", "role_card", "policy", "task", "memory", "failure"]
DATA_CLASSES: tuple[DataClass, ...] = ("public", "founder_private", "secret")
Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


def max_class(a: DataClass, b: DataClass) -> DataClass:
    return a if DATA_CLASSES.index(a) >= DATA_CLASSES.index(b) else b


def check_class(value: str) -> DataClass:
    if value not in DATA_CLASSES:
        raise ValueError(f"unknown data_class: {value!r}")
    return value


@dataclass(frozen=True)
class PromptPart:
    kind: PartKind
    text: str
    data_class: DataClass = "public"
    untrusted: bool = False


CODER_ROLE = "coding-workers"  # the only role whose calls may get a writable work directory
QA_ROLE = "qa"  # may get a READ-ONLY work directory (S20: QA checks claims over a checkout)


@dataclass(frozen=True)
class Workspace:
    """A sandboxed work directory and its tool allowlist (S09). `writable=False` mounts it
    read-only and gives no editing tools (QA, S20). `session_id` keeps the CLI session per task
    (S20 warm repair): `resume` continues it; `session_dir` is the host directory the CLI's
    session files live in (bound into the sandbox; never inside the work directory)."""

    path: str
    allowed_tools: tuple[str, ...]
    max_turns: int
    writable: bool = True
    session_id: str | None = None
    resume: bool = False
    session_dir: str | None = None
    # S21: the repository's own CLAUDE.md (trusted bare, default branch, capped and redacted),
    # passed with --append-system-prompt; settings, hooks and permissions are still never loaded
    append_system_prompt: str = ""


@dataclass(frozen=True)
class ProviderRequest:
    model: str
    prompt: str
    schema: dict[str, Any] | None = None
    timeout_s: float = 120.0
    max_output_tokens: int = 1024
    workspace: Workspace | None = None
    # S18: called with a `steps.Step` for each tool use as a CLI streams it (from its reader thread)
    on_step: Callable[[Any], None] | None = None
    # S22: the first N characters of `prompt` are the stable prefix (constitution, role card,
    # policy) a provider with prompt caching may cache; 0 = no prefix
    cache_prefix_len: int = 0


@dataclass(frozen=True)
class ProviderResponse:
    text: str
    input_tokens: int | None = None  # uncached input only when the cache fields are set
    output_tokens: int | None = None
    # tool names the CLI refused under the allowlist (names only, never their inputs; S20)
    denials: tuple[str, ...] = ()
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None


@dataclass(frozen=True)
class Result:
    text: str
    provider: str
    model: str
    usage_id: str
    input_tokens: int | None
    output_tokens: int | None
    # how many secret-looking spans were removed from the reply. A caller that parses the reply
    # must refuse it when this is not 0: redaction may have changed its structure (S08)
    redactions: int = 0
    denials: tuple[str, ...] = ()  # tool names refused under the allowlist (S20)


class GatewayError(Exception):
    pass


class GatewayDisabled(GatewayError):
    """Gateway mode is `off` (or unknown): no provider may be called."""


class RateLimited(GatewayError):
    def __init__(self, reset_at: datetime | None = None) -> None:
        super().__init__("rate limited")
        self.reset_at = reset_at


AUTH_FAILED = "auth_failed"  # a CLI the vendor refused to sign in (S16 watches the ledger for it)


class ProviderError(GatewayError):
    """Provider failed. `kind` is a short code; raw bodies are never kept."""

    def __init__(self, kind: str, not_sent: bool = False) -> None:
        super().__init__(kind)
        self.kind = kind
        self.not_sent = not_sent


class MalformedOutput(ProviderError):
    def __init__(self) -> None:
        super().__init__("malformed_output")


class ProviderDisabled(GatewayError):
    pass


class DataClassRefused(GatewayError):
    pass


class WorkspaceRefused(GatewayError):
    """Tools and a work directory were asked for by a role that may not have them."""


class PromptTooLarge(GatewayError):
    pass


class AllRoutesFailed(GatewayError):
    """`retryable`: every attempt failed in a way that is safe and worth retrying."""

    def __init__(
        self,
        message: str = "all routes failed",
        retryable: bool = False,
        maybe_sent: bool = False,
        malformed: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.maybe_sent = maybe_sent  # an attempt may have reached a provider (e.g. a timeout)
        # a reply ARRIVED but was empty/unparseable: distinct from "no reply, outcome unknown"
        self.malformed = malformed


class Halted(GatewayError):
    """Emergency stop or shutdown. `sent`: a request may already have reached a provider."""

    def __init__(self, sent: bool = False) -> None:
        super().__init__("halted")
        self.sent = sent


class Queued(GatewayError):
    def __init__(self, resets_at: datetime, maybe_sent: bool = False) -> None:
        super().__init__(f"queued until {resets_at.isoformat()}")
        self.resets_at = resets_at
        self.maybe_sent = maybe_sent  # an earlier attempt in this call may have reached a provider
