"""Department / project registration (S12, ARCH §Governance, D-038).

proposal (the founder's form) -> an approval of kind `department` -> on approval: role cards
(roles + role_versions, status `inactive`), the department's policy record, a ready-to-paste build
slice, and an org chart node. An approved department stays `active=False` until its own build
slice ships the pipeline; `ensure_runnable` refuses work for any role of a department that is not
approved and active. The app never edits the build repo (docs/TASKS.md, config/governance.yaml):
the policy record lists the chain-of-command rows its build slice must add.

Nothing here is model-written: every field is typed by the founder, validated, and redacted-checked
(a secret-looking value is refused, never stored)."""

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import Approval, AuditLog, Department, Role, RoleVersion
from app.gateway.redact import redact_text
from app.gateway.types import utcnow
from app.org import briefing

SLUG = re.compile(r"^[a-z][a-z0-9-]{1,29}[a-z0-9]$")
BACKLOG_REF = re.compile(r"^P\d{1,2}$")
SCHEDULE = re.compile(
    r"^(manual|(daily|weekly (mon|tue|wed|thu|fri|sat|sun)|monthly) ([01]\d|2[0-3]):[0-5]\d UTC)$"
)
MAX_BUDGET_USD = 1000
MAX_ROLES, MAX_SOURCES = 6, 20
LEAD_REPORTS_TO = "ceo"


class RegistrationError(ValueError):
    """The proposal or decision is not acceptable (the message is safe to show the founder)."""


class NotPending(Exception):
    pass


class NotRunnable(LookupError):
    """A role of a department that is not approved and active cannot take work."""


def _clean(value: str, what: str) -> str:
    value = value.strip()
    if redact_text(value) != value:
        raise ValueError(f"{what} looks like it contains a secret; remove it")
    return value


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=60)
    summary: str = Field(min_length=5, max_length=300)
    responsibilities: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("name", "summary")
    @classmethod
    def _text(cls, v: str) -> str:
        return _clean(v, "a role field")

    @field_validator("responsibilities")
    @classmethod
    def _resp(cls, v: list[str]) -> list[str]:
        out = [_clean(x, "a responsibility") for x in v]
        if any(not x or len(x) > 200 for x in out):
            raise ValueError("each responsibility needs 1 to 200 characters")
        return out


class DepartmentIn(BaseModel):
    """What the founder's form sends. The first role is the department lead (reports to the CEO)."""

    model_config = ConfigDict(extra="forbid")
    slug: str
    name: str = Field(min_length=2, max_length=80)
    purpose: str = Field(min_length=10, max_length=1000)
    roles: list[RoleIn] = Field(min_length=1, max_length=MAX_ROLES)
    sources: list[str] = Field(default_factory=list, max_length=MAX_SOURCES)
    schedule: str = "manual"
    briefing_title: str = Field(min_length=2, max_length=80)
    budget_usd_month: int = Field(ge=0, le=MAX_BUDGET_USD)
    backlog_ref: str | None = None

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not SLUG.match(v) or "--" in v:
            raise ValueError(
                "use 3 to 31 lowercase letters, digits or single hyphens, starting with a letter"
            )
        return v

    @field_validator("name", "purpose", "briefing_title")
    @classmethod
    def _text(cls, v: str) -> str:
        return _clean(v, "a field")

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: str) -> str:
        v = v.strip().lower().replace("utc", "UTC")
        if not SCHEDULE.match(v):
            raise ValueError(
                "schedule: 'manual', 'daily 07:00 UTC', 'weekly mon 07:00 UTC' "
                "or 'monthly 07:00 UTC'"
            )
        return v

    @field_validator("backlog_ref")
    @classmethod
    def _ref(cls, v: str | None) -> str | None:
        if v is not None and v != "" and not BACKLOG_REF.match(v):
            raise ValueError("a backlog reference looks like P2")
        return v or None

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            url = _clean(raw, "a source")
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if (
                parts.scheme != "https"
                or not host
                or "." not in host
                or parts.username
                or parts.password
                or len(url) > 300
                or host == "localhost"
                or re.fullmatch(r"[\d.]+", host)  # no raw IP addresses (LAN, metadata services)
            ):
                raise ValueError(
                    f"source {url[:60]!r}: use a public https:// address with a domain name"
                )
            if url not in out:
                out.append(url)
        return out


def _role_slug(dept: str, name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "role"
    slug = f"{dept}-{base}"[:64].rstrip("-")
    if slug in taken:
        raise RegistrationError(f"two roles would both be called {slug!r}; rename one")
    taken.add(slug)
    return slug


def _cards(dept: str, name: str, roles: list[RoleIn]) -> list[dict[str, Any]]:
    taken: set[str] = set()
    cards: list[dict[str, Any]] = []
    lead = ""
    for i, r in enumerate(roles):
        slug = _role_slug(dept, r.name, taken)
        lead = lead or slug
        cards.append(
            {
                "id": slug,
                "name": r.name,
                "department": dept,
                "reports_to": LEAD_REPORTS_TO if i == 0 else lead,
                "model": "none yet (department not built)",
                "provider": "",
                "summary": r.summary,
                "responsibilities": list(r.responsibilities),
            }
        )
    return cards


def _policy(p: DepartmentIn, cards: list[dict[str, Any]]) -> dict[str, Any]:
    lead = cards[0]["id"]
    rules = [
        {"from": "ceo", "to": lead, "purpose": "work"},
        {"from": lead, "to": "ceo", "purpose": "report"},
    ]
    for c in cards[1:]:
        rules += [
            {"from": lead, "to": c["id"], "purpose": "work"},
            {"from": c["id"], "to": lead, "purpose": "report"},
        ]
    return {
        "sources": list(p.sources),
        "schedule": p.schedule,
        "budget_usd_month": p.budget_usd_month,
        "briefing_section": {"key": p.slug.replace("-", "_"), "title": p.briefing_title},
        "enacted": False,  # nothing below is in force until the build slice ships
        "comm_rules_for_build_slice": rules,
    }


def build_slice_text(d: Department) -> str:
    """A ready-to-paste TASKS.md entry. Drafted from the approved proposal; the founder (or a
    Claude session) picks the slice number and adds it to docs/TASKS.md."""
    pol = d.policy
    lines = [
        f"### <ID>: {d.name} pipeline `[ ]`",
        "Tier T1 · Model `sonnet` · Review `reviewer` (Claude, D-048) · Depends S12",
        "Read: ARCH §Pipelines §Gateway §Governance",
        "Skills: K11 K16 · review K2 K20 · finish K18  (IDs in SETUP §3)",
    ]
    if d.backlog_ref:
        lines.append(
            f"Start from backlog entry {d.backlog_ref} in docs/TASKS.md: its task list and "
            "acceptance replace the drafted tasks below; keep the registered values."
        )
    srcs = ", ".join(d.sources) or "none yet (the founder approves sources before any fetch)"
    lines += [
        f"- [ ] Pipeline for: {d.purpose}",
        f"- [ ] Sources (allowlist only): {srcs}",
        f"- [ ] Schedule: {pol.get('schedule', 'manual')} · "
        f"budget cap: ${d.budget_usd_month}/month",
        f"- [ ] Activate the registered department `{d.slug}` (departments.active) "
        "only when its tests pass",
        f"- [ ] Fill the briefing section `{d.briefing_key}` ({d.briefing_title}) with "
        "`briefing.register`; every item has a source link",
        "- [ ] Add these rows to `comm_matrix` in config/governance.yaml: "
        + "; ".join(
            f"{r['from']}→{r['to']} ({r['purpose']})"
            for r in pol.get("comm_rules_for_build_slice", [])
        ),
        "- [ ] Model-policy routes for the new roles (config/model_policy.yaml)",
        "**Acceptance:** fixture-based tests for fetch/parse; nothing runs while the "
        "department is inactive; output appears in the briefing section with source links.",
        f'**What you\'ll see:** the "{d.briefing_title}" section of the briefing filled in.',
    ]
    return "\n".join(lines)


# ---- propose -------------------------------------------------------------------------------
def _core_briefing_keys() -> set[str]:
    return {s.key for s in briefing.sections()}


def propose(db: Session, p: DepartmentIn, actor: str) -> tuple[Department, Approval]:
    """Stores the proposal and puts it in the founder's approval queue. Commits."""
    cards = _cards(p.slug, p.name, p.roles)
    key = p.slug.replace("-", "_")
    if key in _core_briefing_keys():
        raise RegistrationError(
            f"{p.slug!r} is already a briefing section; pick another short name"
        )
    old = db.scalar(select(Department.status).where(Department.slug == p.slug))
    if old is not None:
        raise RegistrationError(
            f"the name {p.slug!r} is already used by a {old} department; pick another short name"
        )
    if db.scalar(select(Role.id).where(Role.department == p.slug).limit(1)) is not None:
        raise RegistrationError(f"{p.slug!r} is already a department name; pick another")
    if db.scalar(select(Department.id).where(Department.briefing_key == key)) is not None:
        raise RegistrationError("another department already has this briefing section")
    taken = set(db.scalars(select(Role.slug).where(Role.slug.in_([c["id"] for c in cards]))))
    if taken:
        raise RegistrationError(f"a role called {sorted(taken)[0]!r} already exists")
    dept = Department(
        slug=p.slug,
        name=p.name,
        purpose=p.purpose,
        roles=cards,
        sources=list(p.sources),
        schedule=p.schedule,
        briefing_key=key,
        briefing_title=p.briefing_title,
        budget_usd_month=p.budget_usd_month,
        backlog_ref=p.backlog_ref,
        policy=_policy(p, cards),
        proposed_by=actor,
        data_class="founder_private",
    )
    db.add(dept)
    db.flush()
    approval = Approval(
        kind="department",
        title=f"Add department: {p.name}"[:200],
        summary=p.purpose[:1000],
        risk="medium",
        requested_by=actor,
        proposal={"department_id": dept.id},
        data_class="founder_private",  # it quotes what the founder typed
    )
    db.add(approval)
    db.flush()
    dept.approval_id = approval.id
    db.add(
        AuditLog(
            actor=actor,
            action="department.proposed",
            detail={"slug": p.slug, "approval": approval.id},
        )
    )
    tasks.emit(db, "department.proposed", actor, payload={"slug": p.slug})
    try:
        db.commit()
    except IntegrityError:  # two proposals for the same name at the same moment
        db.rollback()
        raise RegistrationError(f"the name {p.slug!r} is already used by a department") from None
    return dept, approval


# ---- decide --------------------------------------------------------------------------------
def decide(db: Session, approval_id: str, decision: str, reason: str, actor: str) -> Approval:
    """Approve (creates the role cards: the org chart node appears; the department stays inactive)
    or reject. Commits. Raises LookupError, NotPending, RegistrationError."""
    reason = redact_text(reason.strip())[:1000]
    if decision == "reject" and not reason:
        raise RegistrationError("a rejection needs a reason")
    db.rollback()
    a = db.get(Approval, approval_id, with_for_update=True, populate_existing=True)
    if a is None or a.kind != "department":
        raise LookupError(approval_id)
    if a.status != "pending":
        db.rollback()
        raise NotPending(approval_id)
    dept = db.get(Department, str((a.proposal or {}).get("department_id")), with_for_update=True)
    if dept is None or dept.status != "proposed":
        db.rollback()
        raise LookupError(approval_id)
    now = utcnow()
    if decision == "approve":
        clash = db.scalar(select(Role.slug).where(Role.slug.in_([c["id"] for c in dept.roles])))
        if clash:
            db.rollback()
            raise RegistrationError(
                f"a role called {clash!r} now exists; reject this and propose again"
            )
        for card in dept.roles:
            role = Role(
                slug=card["id"],
                name=card["name"],
                department=dept.slug,
                reports_to=card["reports_to"],
                status="inactive",
                department_id=dept.id,
            )
            db.add(role)
            db.flush()
            db.add(
                RoleVersion(
                    role_id=role.id,
                    version=1,
                    card=card,
                    actor=f"department:{dept.slug}",
                    data_class="founder_private",  # founder-typed summaries and duties
                )
            )
        dept.status = "approved"
        dept.active = False
        dept.build_slice = build_slice_text(dept)
        dept.policy = {**dept.policy, "approved_by": actor, "approved_at": now.isoformat()}
        a.status = "approved"
    else:
        dept.status = "rejected"
        a.status = "rejected"
    dept.decided_by, dept.decided_at = actor, now
    a.reason, a.decided_by, a.decided_at = reason or None, actor, now
    db.add(
        AuditLog(
            actor=actor,
            action="department.decided",
            detail={"slug": dept.slug, "decision": a.status},
        )
    )
    tasks.emit(db, f"department.{a.status}", actor, payload={"slug": dept.slug})
    db.commit()
    return a


# ---- guards and reads ---------------------------------------------------------------------
def ensure_runnable(db: Session, role_slug: str) -> None:
    """Raises NotRunnable for a role of a department that is not approved and active. Built-in
    roles (no department) are unaffected."""
    row = db.execute(
        select(Role.department_id, Department.status, Department.active, Department.slug)
        .select_from(Role)
        .outerjoin(Department, Department.id == Role.department_id)
        .where(Role.slug == role_slug)
    ).first()
    if row is None or row.department_id is None:
        return
    if row.status != "approved" or not row.active:
        raise NotRunnable(f"department {row.slug or '?'} is registered but not active yet")


def require_active(db: Session, slug: str) -> Department:
    """The department by slug if it may run; NotRunnable if unknown, unapproved or inactive."""
    d = db.scalar(select(Department).where(Department.slug == slug))
    if d is None or d.status != "approved" or not d.active:
        raise NotRunnable(f"department {slug!r} is not approved and active")
    return d


def briefing_sections(
    db: Session, approved_before: datetime | None = None
) -> list[tuple[str, str, int]]:
    """(key, title, order) of the sections registered by approved departments (approved before
    `approved_before`, when given: an older briefing does not grow a section). They show in a
    briefing (empty) before the department has output; the pipeline's own `briefing.register`
    call fills them later."""
    query = select(Department.briefing_key, Department.briefing_title).where(
        Department.status == "approved"
    )
    if approved_before is not None:
        query = query.where(Department.decided_at <= approved_before)
    rows = db.execute(query.order_by(Department.created_at, Department.slug)).all()
    return [(k, t, 100 + i) for i, (k, t) in enumerate(rows)]
