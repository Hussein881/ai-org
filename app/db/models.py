import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm import Session as OrmSession


def _now() -> datetime:
    return datetime.now(UTC)


def _id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class _Row:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    data_class: Mapped[str] = mapped_column(String(20), default="public")


class User(_Row, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))


class Role(_Row, Base):
    __tablename__ = "roles"
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    department: Mapped[str] = mapped_column(String(64))
    reports_to: Mapped[str] = mapped_column(String(64))
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), default="idle")
    # S12: set for a role created by an approved department; None for the built-in roles
    department_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class RoleVersion(_Row, Base):
    __tablename__ = "role_versions"
    __table_args__ = (UniqueConstraint("role_id", "version"),)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"))
    version: Mapped[int] = mapped_column(Integer)
    card: Mapped[dict[str, Any]] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(64), default="seed")


class Department(_Row, Base):
    """A department or project the founder registered (S12). `proposed` -> `approved` (founder) or
    `rejected`. An approved one is registered but `active` stays False until its own build slice
    ships the pipeline (D-038); nothing may run for it before then."""

    __tablename__ = "departments"
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(Text)
    roles: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # role cards
    sources: Mapped[list[str]] = mapped_column(JSON, default=list)  # allowlisted source URLs
    schedule: Mapped[str] = mapped_column(String(80))
    briefing_key: Mapped[str] = mapped_column(String(32))
    briefing_title: Mapped[str] = mapped_column(String(80))
    budget_usd_month: Mapped[int] = mapped_column(Integer, default=0)
    backlog_ref: Mapped[str | None] = mapped_column(String(16), nullable=True)  # e.g. "P2"
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # set on approval
    build_slice: Mapped[str | None] = mapped_column(Text, nullable=True)  # set on approval
    approval_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    proposed_by: Mapped[str] = mapped_column(String(255))
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Event(_Row, Base):
    """Append-only."""

    __tablename__ = "events"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    kind: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Project(_Row, Base):
    __tablename__ = "projects"
    name: Mapped[str] = mapped_column(String(128), unique=True)


class Task(_Row, Base):
    __tablename__ = "tasks"
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    assignee: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    check_record: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # work|plan_request|board_review|engineering|code|answer
    kind: Mapped[str] = mapped_column(String(16), default="work")
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("plans.id"), nullable=True, index=True)
    # S09: the task that dispatched this one (engineering -> code -> answer)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    # S21: the repository an engineering/code task works on; None = the toy fixture (S09)
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True, index=True)


class Repo(_Row, Base):
    """A registered repository (S21). `deploy_key_path` names a key file on the host; the key
    itself is never stored. `pr` repos are never merged by the org; only a `local-merge` repo
    may have the deploy hook (ai-org, D-055)."""

    __tablename__ = "repos"
    name: Mapped[str] = mapped_column(String(64), unique=True)
    remote_url: Mapped[str] = mapped_column(String(500))
    deploy_key_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    default_branch: Mapped[str] = mapped_column(String(100), default="main")
    install_cmd: Mapped[str] = mapped_column(Text, default="")
    lint_cmd: Mapped[str] = mapped_column(Text, default="")
    test_cmd: Mapped[str] = mapped_column(Text, default="")
    merge_mode: Mapped[str] = mapped_column(String(16), default="pr")
    deploy_hook: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Plan(_Row, Base):
    """A CEO plan (S08). Children are tasks with plan_id; nothing runs until status is approved."""

    __tablename__ = "plans"
    request_task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), unique=True)
    review_task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24)
    )  # invalid|in_review|awaiting_founder|approved|rejected
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ceo_risk: Mapped[str | None] = mapped_column(String(16), nullable=True)
    risk: Mapped[str | None] = mapped_column(String(16), nullable=True)
    change: Mapped[str | None] = mapped_column(String(16), nullable=True)
    risk_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    board_verdict: Mapped[str | None] = mapped_column(String(24), nullable=True)
    board_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    board_alternative: Mapped[str | None] = mapped_column(Text, nullable=True)
    ceo_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    board_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    policy_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # S17: founder (Board + founder decide) | headless | risk_gated (approved without the founder)
    approval_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)


class Deliberation(_Row, Base):
    """The CEO and Chief of Staff exchange behind one plan (S19, D-054). Every text in it comes
    from a validated reply and is redacted; nothing raw is kept."""

    __tablename__ = "deliberations"
    request_task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), unique=True)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("plans.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16))  # reviewed|not_reviewed
    # not_reviewed: quota|timeout|unavailable|unreadable|cancelled
    reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    rounds: Mapped[int] = mapped_column(Integer, default=0)
    changed: Mapped[bool] = mapped_column(Boolean, default=False)
    cos_vendor: Mapped[str | None] = mapped_column(String(16), nullable=True)  # codex|same-vendor
    draft: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    critique: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    final: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    marks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    calls: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    added_ms: Mapped[int] = mapped_column(Integer, default=0)  # CoS and finalise calls
    ratings: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)  # point -> up|down


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    depends_on_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), primary_key=True)


class Approval(_Row, Base):
    """Founder approval queue. One pending row per plan (partial unique index)."""

    __tablename__ = "approvals"
    kind: Mapped[str] = mapped_column(String(16))  # plan|decision|proposal
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    # S10: a weekly-review proposal has no plan; it carries an optional policy change instead
    review_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    proposal: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Message(_Row, Base):
    """Role-to-role traffic that passed the comm_matrix (founder chat stays in chat_messages)."""

    __tablename__ = "messages"
    sender: Mapped[str] = mapped_column(String(64))
    recipient: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(32))
    body: Mapped[str] = mapped_column(Text, default="")
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    plan_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    evidence_refs: Mapped[list[str]] = mapped_column(JSON, default=list)
    escalation: Mapped[bool] = mapped_column(Boolean, default=False)


class Run(_Row, Base):
    __tablename__ = "runs"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class QaReview(_Row, Base):
    """One QA round of a `code` task (S09): deterministic test run + independent review."""

    __tablename__ = "qa_reviews"
    __table_args__ = (UniqueConstraint("task_id", "round", name="uq_qa_reviews_task_round"),)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    round: Mapped[int] = mapped_column(Integer)
    verdict: Mapped[str] = mapped_column(String(8))  # pass|fail (pass needs green tests: DB check)
    commit_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    branch: Mapped[str] = mapped_column(String(64))
    tests_passed: Mapped[bool] = mapped_column(Boolean)
    tests_output: Mapped[str] = mapped_column(Text, default="")
    defects: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    reviewer: Mapped[str] = mapped_column(String(80))
    diff: Mapped[str] = mapped_column(Text, default="")
    # S20: `full` (round 1, the whole diff) or `verify` (listed defects against the repair diff);
    # `checked` = [{id, fixed, note}] for the defects a verify round was asked to check
    mode: Mapped[str] = mapped_column(String(8), default="full", server_default="full")
    checked: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class AuditLog(_Row, Base):
    """Append-only record of state-changing actions."""

    __tablename__ = "audit_log"
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ModelUsage(_Row, Base):
    """One gateway call. Token counts and cost stay NULL when the provider did not report them."""

    __tablename__ = "model_usage"
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(32), default="default")
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), default="reserved")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    reserved_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    pricing_basis: Mapped[str] = mapped_column(String(16))
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # S17: {prompt key: version} of the prompts-as-data texts this call used
    prompt_versions: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)
    # S22: `input_tokens` is the uncached part; {part kind: estimated tokens} of what was sent
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_parts: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)


class PromptVersion(_Row, Base):
    """S17: a versioned instruction text (prompts as data). Version 1 is the built-in default."""

    __tablename__ = "prompts"
    __table_args__ = (UniqueConstraint("key", "version"),)
    key: Mapped[str] = mapped_column(String(48))
    version: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))  # default | founder | reset
    actor: Mapped[str] = mapped_column(String(255))


class BuildRun(_Row, Base):
    """S18: one start..end of a slice in the build runner, read from its log (the runner script is
    root-installed and cannot write to the database itself)."""

    __tablename__ = "build_runs"
    __table_args__ = (UniqueConstraint("slice_id", "started_at"),)
    slice_id: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(16), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rc: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str] = mapped_column(String(48), default="running")  # running | the status


class ProviderQuota(_Row, Base):
    __tablename__ = "provider_quota"
    provider: Mapped[str] = mapped_column(String(32), unique=True)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_rate_limit_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ExternalEffect(_Row, Base):
    """Task-level record of a side effect, written before it starts and after it ends."""

    __tablename__ = "external_effect"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    kind: Mapped[str] = mapped_column(String(32))
    attempt: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="intent")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class WorkerControl(Base):
    """Single row: emergency stop flag/generation and the current executor epoch."""

    __tablename__ = "worker_control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    stopped: Mapped[bool] = mapped_column(Boolean, default=False)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    epoch: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerStatus(Base):
    __tablename__ = "worker_status"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    in_flight: Mapped[int] = mapped_column(Integer, default=0)


class ConstitutionVersion(_Row, Base):
    """Founder-owned. New versions come only from the file (founder edit) or the Settings page."""

    __tablename__ = "constitution_versions"
    version: Mapped[int] = mapped_column(Integer, unique=True)
    text: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(255))


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Briefing(_Row, Base):
    __tablename__ = "briefings"
    day: Mapped[date] = mapped_column(Date)
    trigger: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_usage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    qa: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class BriefingItem(_Row, Base):
    __tablename__ = "briefing_items"
    briefing_id: Mapped[str] = mapped_column(ForeignKey("briefings.id", ondelete="CASCADE"))
    section: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    evidence_kind: Mapped[str] = mapped_column(String(32))
    evidence_id: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Alert(_Row, Base):
    __tablename__ = "alerts"
    kind: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    role: Mapped[str] = mapped_column(String(64))
    action_needed: Mapped[bool] = mapped_column(Boolean, default=False)
    link: Mapped[str] = mapped_column(String(300))
    evidence_kind: Mapped[str] = mapped_column(String(32))
    evidence_id: Mapped[str] = mapped_column(String(64))
    dedupe_key: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Outbox(_Row, Base):
    """One delivery of one alert to one channel. Postgres is the truth; channels are mirrors."""

    __tablename__ = "outbox"
    alert_id: Mapped[str] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatMessage(_Row, Base):
    """Founder chat (ARCH §Channels and chat). A founder message creates a pending reply row that
    the worker fills in; `refs` are the DB records an answer cites, `actions` what it changed."""

    __tablename__ = "chat_messages"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    sender: Mapped[str] = mapped_column(String(64))  # "founder" or a role slug
    recipient: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(255), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="done")  # pending|working|done
    parent_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source: Mapped[str] = mapped_column(
        String(16), default="founder"
    )  # founder|model|fallback|action
    refs: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    actions: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Correction(_Row, Base):
    """A founder correction. The Chief of Staff drafts a policy change from it (S10)."""

    __tablename__ = "corrections"
    text: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(255))
    message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # the chat message
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # what it corrects
    target_kind: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # recorded (S07, legacy) | pending | drafting | applied | no_change | failed
    status: Mapped[str] = mapped_column(String(16), default="pending")
    policy_key: Mapped[str | None] = mapped_column(String(24), nullable=True)
    version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PolicyVersion(_Row, Base):
    """Versioned founder policy (ARCH §Governance). Append-only: a revert is a new version that
    copies an older body. The current version of a key is its highest number."""

    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("key", "version", name="uq_policy_versions_key_version"),)
    key: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)  # YAML, validated against the key's schema
    reason: Mapped[str] = mapped_column(Text)
    diff: Mapped[str] = mapped_column(Text, default="")  # unified diff against the previous body
    author: Mapped[str] = mapped_column(String(255))
    approved_by: Mapped[str] = mapped_column(String(255))
    correction_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reverted_to: Mapped[int | None] = mapped_column(Integer, nullable=True)


class WeeklyReview(_Row, Base):
    """The Chief of Staff's weekly one-pager (S10; replaces the S11 meeting, D-047)."""

    __tablename__ = "weekly_reviews"
    __table_args__ = (
        # one scheduled review per local day (manual runs may repeat)
        Index(
            "uq_weekly_reviews_scheduled_day",
            "week_start",
            unique=True,
            postgresql_where=text("trigger = 'scheduler'"),
        ),
    )
    week_start: Mapped[date] = mapped_column(Date)  # the local date it ran on
    trigger: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="written")
    summary: Mapped[str] = mapped_column(Text, default="")  # the page, Markdown
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---- storable text ------------------------------------------------------------------
# Postgres stores neither NUL nor lone surrogates (in text or JSON). Untrusted strings reach many
# writers (audit, events, messages, plans), so they are made storable once, at flush, for every
# row: no writer can forget it and no rejection audit fails to commit because of one character.


def storable(value: object) -> object:
    if isinstance(value, str):
        return value.replace("\x00", "�").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [storable(v) for v in value]
    return value


@event.listens_for(OrmSession, "before_flush")
def _make_storable(session: OrmSession, _ctx: object, _instances: object) -> None:
    for obj in (*session.new, *session.dirty):
        state = inspect(obj)
        for attr in state.mapper.column_attrs:
            value = state.dict.get(attr.key)  # loaded values only: never triggers a load
            if isinstance(value, str | dict | list):
                clean = storable(value)
                if clean != value:
                    setattr(obj, attr.key, clean)
