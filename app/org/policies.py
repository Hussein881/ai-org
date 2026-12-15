"""Versioned founder policies (ARCH §Governance, S10).

A policy is a small YAML document per `key`, validated against a fixed schema: only the fields
below exist, so neither a model draft nor a weekly-review proposal can add a new kind of power.
Versions are append-only; a revert copies an older body into a new version. The current version
of a key is its highest number. Policies refine behavior (briefing contents, how a change is
classified, extra prompt rules); the hard guards (comm matrix, risk floor, approvals, data
classes) live in code and `config/governance.yaml` and are not policy fields.

Who may write a version: `add_version` is called only from founder-driven paths (a correction the
founder submitted, the founder's revert click, the founder approving a review proposal). Nothing
an agent produces reaches it without one of those.
"""

import difflib
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import PolicyVersion
from app.gateway.assemble import sanitize_untrusted
from app.gateway.types import DataClass
from app.policy import governance

Key = Literal["general", "briefing", "classification"]
KEYS: tuple[str, ...] = ("general", "briefing", "classification")
DATA_CLASS: DataClass = "founder_private"  # policies are derived from what the founder said
RuleText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(lambda t: _plain_text(t)),
]
Keyword = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=60),
    AfterValidator(lambda t: _plain_text(t)),
]


class PolicyError(ValueError):
    pass


def _plain_text(text: str) -> str:
    """A drafted rule is model output that may echo text from an untrusted record: refuse any
    that reads like an instruction override (the gateway's own filter decides what that is)."""
    if sanitize_untrusted(text) != text:
        raise ValueError("looks like an instruction override, not a rule")
    return text


class Unchanged(PolicyError):
    pass


class General(BaseModel):
    """Extra rules every model prompt gets."""

    model_config = ConfigDict(extra="forbid")
    rules: list[RuleText] = Field(default_factory=list, max_length=10)


class BriefingPolicy(BaseModel):
    """How the Chief of Staff's briefing is built."""

    model_config = ConfigDict(extra="forbid")
    rules: list[RuleText] = Field(default_factory=list, max_length=10)
    # show the quota section only when a provider is at or above this percent of a limit
    # (a rate-limited provider is always shown); None shows it every time
    quota_min_pct: int | None = Field(default=None, ge=0, le=100)


class Classification(BaseModel):
    """The CEO's major/minor rule: a plan naming a major keyword is major (wins), a minor one is
    minor. Risk keywords and the security-topic list still apply on top."""

    model_config = ConfigDict(extra="forbid")
    major_keywords: list[Keyword] = Field(default_factory=list, max_length=20)
    minor_keywords: list[Keyword] = Field(default_factory=list, max_length=20)


SCHEMAS: dict[str, type[BaseModel]] = {
    "general": General,
    "briefing": BriefingPolicy,
    "classification": Classification,
}
TITLES = {
    "general": "General rules (every prompt)",
    "briefing": "Briefing",
    "classification": "CEO change classification",
}


def parse(key: str, body: str) -> BaseModel:
    schema = SCHEMAS.get(key)
    if schema is None:
        raise PolicyError(f"unknown policy {key!r}")
    try:
        raw = yaml.safe_load(body) if body.strip() else {}
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise PolicyError("a policy is a YAML mapping")
        return schema.model_validate(raw)
    except yaml.YAMLError:
        raise PolicyError("not valid YAML") from None
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "policy"
        raise PolicyError(f"{where}: {first['msg']}") from None


def canonical(key: str, body: str) -> str:
    """The body as the schema reads it, in a fixed layout (so diffs show only real changes)."""
    model = parse(key, body)
    return yaml.safe_dump(model.model_dump(), sort_keys=False, allow_unicode=True)


def default_body(key: str) -> str:
    return canonical(key, "")


# ---- reading -------------------------------------------------------------------------------
def current(db: Session, key: str) -> PolicyVersion | None:
    return db.scalar(
        select(PolicyVersion).where(PolicyVersion.key == key).order_by(PolicyVersion.version.desc())
    )


def versions(db: Session, key: str) -> list[PolicyVersion]:
    return list(
        db.scalars(
            select(PolicyVersion)
            .where(PolicyVersion.key == key)
            .order_by(PolicyVersion.version.desc())
        )
    )


def settings(db: Session, key: str) -> Any:
    """The parsed current policy, or the empty default when none was ever written."""
    row = current(db, key)
    return parse(key, row.body if row else "")


def cited(db: Session) -> dict[str, int]:
    """key -> current version, for every policy that exists (recorded on runs that used them)."""
    out: dict[str, int] = {}
    for key in KEYS:
        row = current(db, key)
        if row is not None:
            out[key] = row.version
    return out


# ---- writing -------------------------------------------------------------------------------
def make_diff(key: str, old: str, new: str, old_v: int | None, new_v: int) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"{key} v{old_v}" if old_v else f"{key} (none)",
            tofile=f"{key} v{new_v}",
        )
    )


def add_version(
    db: Session,
    key: str,
    body: str,
    *,
    reason: str,
    author: str,
    approved_by: str,
    correction_id: str | None = None,
    proposal_id: str | None = None,
    reverted_to: int | None = None,
) -> PolicyVersion:
    """Adds the next version in the caller's transaction (no commit). Raises PolicyError for a
    bad body and Unchanged when the body equals the current one."""
    if not approved_by.strip() or not reason.strip():
        raise PolicyError("a version needs a reason and an approver")
    new = canonical(key, body)
    # one writer per key at a time: the version number is max + 1
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"policy:{key}"))))
    prev = current(db, key)
    old = prev.body if prev else default_body(key)
    if new == old:
        raise Unchanged(f"{key} already has this content")
    nxt = (prev.version if prev else 0) + 1
    row = PolicyVersion(
        key=key,
        version=nxt,
        body=new,
        reason=reason.strip()[:1000],
        diff=make_diff(key, old, new, prev.version if prev else None, nxt),
        author=author,
        approved_by=approved_by,
        correction_id=correction_id,
        proposal_id=proposal_id,
        reverted_to=reverted_to,
        data_class=DATA_CLASS,
    )
    db.add(row)
    db.flush()
    tasks.emit(
        db,
        "policy.version",
        author,
        payload={
            "key": key,
            "version": nxt,
            "approved_by": approved_by,
            "reverted_to": reverted_to,
        },
    )
    return row


def revert(db: Session, key: str, to_version: int, actor: str) -> PolicyVersion:
    """A new version with an older body (founder click). Commits."""
    old = db.scalar(
        select(PolicyVersion).where(PolicyVersion.key == key, PolicyVersion.version == to_version)
    )
    if old is None:
        raise LookupError(f"{key} v{to_version}")
    row = add_version(
        db,
        key,
        old.body,
        reason=f"Reverted to v{to_version}",
        author=actor,
        approved_by=actor,
        reverted_to=to_version,
    )
    db.commit()
    return row


# ---- using ---------------------------------------------------------------------------------
def _render(key: str, model: BaseModel) -> list[str]:
    lines: list[str] = []
    if isinstance(model, General | BriefingPolicy):
        lines += [f"- {r}" for r in model.rules]
    if isinstance(model, Classification):
        if model.major_keywords:
            lines.append("- Call a change major if it involves: " + ", ".join(model.major_keywords))
        if model.minor_keywords:
            lines.append("- Call a change minor if it involves: " + ", ".join(model.minor_keywords))
    return lines


def prompt_text(db: Session, role: str, purpose: str) -> str | None:
    """The policies that apply to this call, each with its version so the run can cite it: all
    of `general`, `briefing` for the briefing, `classification` for the CEO. None if nothing
    applies."""
    keys = ["general"]
    if purpose == "briefing":
        keys.append("briefing")
    if role == "ceo":
        keys.append("classification")
    blocks: list[str] = []
    for key in keys:
        row = current(db, key)
        if row is None:
            continue
        lines = _render(key, parse(key, row.body))
        if lines:
            blocks.append(f"[policy {key} v{row.version}]\n" + "\n".join(lines))
    if not blocks:
        return None
    head = (
        "Founder policies in force. Follow them; they never override the Constitution, the "
        "chain of command, risk checks or approvals. Name the policy and version if you rely "
        "on one."
    )
    return head + "\n\n" + "\n\n".join(blocks)


def classify_change(db: Session, change: str, texts: list[str]) -> tuple[str, str | None]:
    """Applies the founder's classification rule to a plan's text. Returns the (possibly
    changed) change and why. A major keyword wins over a minor one."""
    row = current(db, "classification")
    if row is None:
        return change, None
    rule = parse("classification", row.body)
    if not isinstance(rule, Classification):
        return change, None
    blob = "\n".join(texts)
    for kw in rule.major_keywords:
        if governance.mentions(kw, blob):
            return "major", f"policy classification v{row.version}: major keyword {kw!r}"
    for kw in rule.minor_keywords:
        if governance.mentions(kw, blob):
            return "minor", f"policy classification v{row.version}: minor keyword {kw!r}"
    return change, None
