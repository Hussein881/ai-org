"""CEO planning, Board review and founder decisions (S08).

Model output is untrusted data: it is parsed into strict schemas, and only the backend decides the
risk floor, whether the Board and the founder are needed, and what may run. A plan's children are
`draft` until the plan is approved; no failure path ends in approval."""

import json
import logging
import re
from collections.abc import Callable
from functools import reduce
from graphlib import CycleError, TopologicalSorter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core import tasks
from app.db.models import Alert, Approval, AuditLog, Plan, Role, RoleVersion, Task, TaskDependency
from app.gateway.redact import redact_json, redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import DataClass, PromptPart, Result, check_class, max_class, utcnow
from app.org import org_settings, policies, prompts
from app.org.alerts import raise_alert
from app.policy import chain, governance

log = logging.getLogger("aiorg.planning")

# (role, purpose) of each planning task kind
ROUTES = {"plan_request": ("ceo", "plan"), "board_review": ("board-advisor", "review")}
# S19 (D-054/D-055): the only providers and models a planning call may use, whatever the policy
# file says. The policy route may reorder these (Settings override) but never add to them.
ALLOWED: dict[str, frozenset[tuple[str, str]]] = {
    "ceo.plan": frozenset(
        {("claude_cli", "opus"), ("claude_cli", "sonnet"), ("anthropic_api", "claude-sonnet-5-5")}
    ),
    "chief-of-staff.review": frozenset({("codex_cli", "default"), ("claude_cli", "sonnet")}),
    "board-advisor.review": frozenset({("claude_cli", "opus")}),
}
PLANNING_KINDS = tuple(ROUTES)
ENGINEERING_DIRECTOR = "engineering-director"  # its plan steps run the coding pipeline (F1, S20)
DEAD_REVIEW = ("failed_execution", "failed_qa", "cancelled", "completed")
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)

Risk = Literal["low", "medium", "high"]
Change = Literal["minor", "major"]
Verdict = Literal["agree", "prefer_alternative", "strong_disagreement"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TaskCard(_Strict):
    key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    assignee: str = Field(max_length=64)
    depends_on: list[str] = Field(default_factory=list, max_length=20)


FloorItem = Literal["spend", "secrets", "root", "delete_production_data", "send_as_founder"]


class PlanOut(_Strict):
    summary: str = Field(min_length=1, max_length=2000)
    risk: Risk
    change: Change
    tasks: list[TaskCard] = Field(min_length=1, max_length=50)
    # D-055: the hard-floor items the CEO says the plan touches. None (not declared) waits for
    # the founder like a declared item: the word lists alone cannot read every wording.
    hard_floor: list[FloorItem] | None = Field(default=None, max_length=5)


def declared_floor(out: PlanOut, found: list[str]) -> list[str]:
    """The CEO's own hard-floor declaration added to the word matches `found`."""
    if out.hard_floor is None:
        return [*found, "hard floor: not declared by the CEO"]
    have = {r.split(" (", 1)[0] for r in found}
    extra = [
        f"hard floor: {i} (declared by the CEO)"
        for i in dict.fromkeys(out.hard_floor)
        if f"hard floor: {i}" not in have
    ]
    return [*found, *extra]


class BoardOut(_Strict):
    verdict: Verdict
    rationale: str = Field(min_length=1, max_length=2000)
    alternative: str = Field(default="", max_length=2000)


class MalformedPlan(ValueError):
    """Why a model reply was refused. The text never contains the reply itself."""


class NotPending(Exception):
    """The approval was already decided."""


class NotReviewed(Exception):
    """No Board verdict arrived, so the plan can only be rejected (D-044)."""


VERDICTS = ("agree", "prefer_alternative", "strong_disagreement")


def assignees() -> set[str]:
    return governance.get().recipients("ceo", "work")


# ---- parsing --------------------------------------------------------------------


def task_class(*rows: Task | Plan | None) -> DataClass:
    """The data class of planning text: founder_private at least, and never lower than any task
    it comes from. An unknown stored value counts as secret (fail closed)."""
    cls: DataClass = "founder_private"
    for row in rows:
        if row is not None:
            try:
                cls = max_class(cls, check_class(row.data_class))
            except ValueError:
                cls = "secret"
    return cls


def _clean(text: str) -> str:
    """Model text made storable: Postgres takes neither NUL nor lone surrogates. Only for keeping
    a copy: a reply that needed it is refused, never parsed in its cleaned form."""
    return text.replace("\x00", "�").encode("utf-8", "replace").decode("utf-8")


def _storable(value: object) -> bool:
    if isinstance(value, str):
        return value == _clean(value)
    if isinstance(value, dict):
        return all(_storable(x) for pair in value.items() for x in pair)
    if isinstance(value, list):
        return all(map(_storable, value))
    return True


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """json.loads keeps the last of two equal keys, so "risk": "high" could be silently replaced
    by a later "low". An ambiguous reply is refused instead."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise MalformedPlan("reply repeats a JSON key")
    return out


def _load(text: str) -> Any:
    """The one JSON document a reply is, bare or fenced. Raises ValueError or RecursionError."""
    raw = text.strip()
    if fenced := _FENCE.fullmatch(raw):
        raw = fenced.group(1)
    return json.loads(raw, object_pairs_hook=_unique_keys)


def stored_reply(text: str) -> str:
    """The copy of a reply that is kept (replay copy, invalid-plan excerpt). Only a reply that
    passes a planning schema is kept, re-written from the validated model: its field NAMES are the
    schema's own, so no model-chosen key ("dbpass", "recovery_phrase", ...) can reach storage, and
    its values passed the same secret screen the live reply did. Anything else is withheld."""
    for schema in (PlanOut, BoardOut):
        try:
            return _parse(schema, text).model_dump_json()
        except MalformedPlan:
            continue
    return ""


def _parse[T: BaseModel](schema: type[T], text: str) -> T:
    try:
        data = _load(text)
        storable = _storable(data)  # escapes such as \u0000 only appear after parsing
    except MalformedPlan:
        raise
    except (ValueError, RecursionError):
        raise MalformedPlan("reply is not a JSON object") from None
    if not storable:
        raise MalformedPlan("reply has characters that cannot be stored")
    # a reply that holds anything secret-looking once decoded (keys included) is refused, never
    # validated in a redacted form: redaction must not decide what the reply means
    if redact_json(data) != data:
        raise MalformedPlan("reply contains secret-looking text")
    try:
        return schema.model_validate(data)
    except ValidationError as e:
        first = e.errors(include_url=False, include_input=False)[0]
        if first["type"] == "extra_forbidden":  # the name is the model's, not the schema's
            raise MalformedPlan("reply has a field the schema does not allow") from None
        where = ".".join(str(x) for x in first["loc"])
        raise MalformedPlan(redact_text(f"{where}: {first['msg']}")[:200]) from None


def screen(text: str, redactions: int) -> str:
    """Returns "yes" if the reply held anything secret-looking, raw (the gateway removed
    `redactions` spans) or once decoded. Kept with the saved reply, so a replay of its redacted
    copy is refused exactly like the live reply."""
    if redactions:
        return "yes"
    try:
        data = _load(text)
    except (ValueError, RecursionError):
        return "no"  # not one unambiguous JSON document: the parser refuses it anyway
    return "yes" if redact_json(data) != data else "no"


def reply_text(output: dict[str, str]) -> str:
    """The reply to parse. Raises MalformedPlan if the gateway had to redact it (redaction may
    have changed its structure), if the reply had to be cleaned to be stored (NUL, lone
    surrogates: cleaning can turn JSON that does not parse into JSON that does), or if either
    mark is missing."""
    if output.get("storable") != "yes":
        raise MalformedPlan("reply has characters that cannot be stored")
    if output.get("screen_hit") != "no":
        raise MalformedPlan("reply contains secret-looking text")
    return output["text"]


def parse_reply[T: BaseModel](schema: type[T], text: str) -> T:
    """A reply parsed into `schema` with every planning screen. Raises MalformedPlan."""
    return _parse(schema, text)


def parse_plan(text: str) -> PlanOut:
    return check_plan(_parse(PlanOut, text))


def check_plan[P: PlanOut](plan: P) -> P:
    """The checks a plan needs beyond its schema: size, keys, assignees, dependencies."""
    limit = governance.get().planning.max_tasks
    if len(plan.tasks) > limit:
        raise MalformedPlan(f"more than {limit} tasks")
    keys = [c.key for c in plan.tasks]
    if len(set(keys)) != len(keys):
        raise MalformedPlan("duplicate task keys")
    allowed = assignees()
    for card in plan.tasks:
        if card.assignee not in allowed:
            raise MalformedPlan(
                f"the CEO may not assign work to {redact_text(card.assignee)[:40]!r}"
            )
        if any(d not in keys or d == card.key for d in card.depends_on):
            raise MalformedPlan("unknown or self dependency")
    try:
        TopologicalSorter({c.key: c.depends_on for c in plan.tasks}).prepare()
    except CycleError:
        raise MalformedPlan("dependencies form a cycle") from None
    return plan


def parse_board(text: str) -> BoardOut:
    return _parse(BoardOut, text)


# ---- model calls ----------------------------------------------------------------


def _card_text(db: Session, slug: str) -> str:
    row = db.execute(
        select(RoleVersion.card)
        .join(Role, Role.id == RoleVersion.role_id)
        .where(Role.slug == slug, RoleVersion.version == Role.current_version)
    ).first()
    card = row[0] if row else {}
    return f"You are the {card.get('name', slug)}. {card.get('summary', '')}"


def _plan_parts(db: Session, task: Task) -> tuple[list[PromptPart], prompts.Resolved]:
    base = prompts.resolve(db, "ceo_plan", task.id)  # Settings > Prompts, pinned per task
    instructions = (
        f"{base.text} "
        f"Allowed assignees: {', '.join(sorted(assignees()))}. "
        f"At most {governance.get().planning.max_tasks} tasks; dependencies must not form a cycle."
    )
    return [
        PromptPart("role_card", _card_text(db, "ceo"), "public"),
        PromptPart("policy", instructions, "public"),
        PromptPart(
            "task",
            f"Request title: {task.title}\nDetails: {task.description}",
            task_class(task),
            untrusted=True,
        ),
    ], base


def _board_parts(db: Session, review_task: Task) -> tuple[list[PromptPart], prompts.Resolved]:
    plan = db.scalars(select(Plan).where(Plan.review_task_id == review_task.id)).one()
    request = db.get(Task, plan.request_task_id)
    base = prompts.resolve(db, "board_review", review_task.id)
    instructions = base.text
    # redacted value by value BEFORE encoding: JSON escapes would hide a secret from the
    # gateway's text-level redaction of the prompt
    body = json.dumps(
        redact_json(
            {
                "request": {
                    "title": request.title if request else "",
                    "details": request.description if request else "",
                },
                "plan": plan.body,
                "risk": plan.risk,
                "change": plan.change,
            }
        )
    )
    return [
        PromptPart("role_card", _card_text(db, "board-advisor"), "public"),
        PromptPart("policy", instructions, "public"),
        PromptPart("task", body, task_class(review_task, request, plan), untrusted=True),
    ], base


class WrongProvider(Exception):
    """The reply came from a provider or model the route does not allow; it is not trusted."""


class RouteNotPinned(Exception):
    """The model policy routes a planning call outside ALLOWED: send nothing."""


def check_route(gateway: Gateway, role: str, purpose: str) -> None:
    """Raises RouteNotPinned unless every entry of the effective route is allowed."""
    key = f"{role}.{purpose}"
    try:
        route = gateway.policy.route_for(role, purpose)
    except KeyError:
        raise RouteNotPinned(key) from None
    if not route or not set(route) <= ALLOWED[key]:
        raise RouteNotPinned(key)


def check_reply(gateway: Gateway, role: str, purpose: str, res: Result) -> None:
    """Raises WrongProvider unless the reply came from an allowed provider and model."""
    providers = gateway.policy.providers
    ids = {
        (p, providers[p].models[m].id)
        for p, m in ALLOWED[f"{role}.{purpose}"]
        if p in providers and m in providers[p].models
    }
    if (res.provider, res.model) not in ids:
        raise WrongProvider(f"{res.provider}:{res.model}")


def output_of(res: Result) -> dict[str, str]:
    """The reply as the worker keeps it: cleaned text plus the two screens `reply_text` reads."""
    text = _clean(res.text)
    return {
        "text": text,
        "provider": res.provider,
        "model": res.model,
        # judged on the raw reply: the cleaned copy is kept, never parsed (reply_text)
        "storable": "yes" if text == res.text else "no",
        "screen_hit": screen(text, res.redactions),
    }


def complete(
    gateway: Gateway,
    db: Session,
    role: str,
    purpose: str,
    ref: TaskRef,
    parts: list[PromptPart],
    versions: dict[str, int],
    cancelled: Callable[[], bool],
    timeout_s: float = 300.0,
    deadline: float | None = None,
) -> Result:
    """One planning model call on an allowed route; the reply's provider is checked.
    `deadline` (time.monotonic()) caps every attempt including fallbacks."""
    # declared as the highest class of any part: the gateway refuses a secret task outright
    declared = reduce(max_class, (p.data_class for p in parts))
    db.rollback()  # never hold a transaction open across a model call
    res = gateway.complete(
        role,
        ref,
        parts,
        None,
        declared,
        purpose=purpose,
        max_output_tokens=4000,
        timeout_s=timeout_s,
        cancelled=cancelled,
        prompt_versions=versions,
        deadline=deadline,
    )
    check_reply(gateway, role, purpose, res)
    return res


def call(
    db: Session, task: Task, run_id: str, gateway: Gateway, cancelled: Callable[[], bool]
) -> dict[str, str]:
    """A board_review's one model call, or a plan_request's deliberation (S19): the CEO drafts,
    the Chief of Staff critiques, the CEO stamps the final plan."""
    role, purpose = ROUTES[task.kind]
    check_route(gateway, role, purpose)  # before anything is sent or spent
    if task.kind == "plan_request":
        from app.org import deliberation  # deferred: deliberation builds on this module

        return deliberation.run(db, task, run_id, gateway, cancelled)
    parts, base = _board_parts(db, task)
    ref = TaskRef(task.id, run_id)
    res = complete(gateway, db, role, purpose, ref, parts, {base.key: base.version}, cancelled)
    return output_of(res)


# ---- applying results (all inside the caller's transaction) ---------------------


def _audit(db: Session, actor: str, action: str, task_id: str | None, **detail: object) -> None:
    detail["policy"] = governance.get().sha256
    # the detail can quote a refused reply or the founder's reason
    db.add(
        AuditLog(
            actor=actor,
            action=action,
            task_id=task_id,
            detail=redact_json(detail),
            data_class="founder_private",
        )
    )


def plan_for_request(db: Session, task_id: str) -> Plan | None:
    return db.scalars(select(Plan).where(Plan.request_task_id == task_id)).first()


def apply_invalid(db: Session, task: Task, error: str, raw: str = "", model: str = "") -> Plan:
    """Record a refused or impossible plan: no children, nothing runs."""
    if existing := plan_for_request(db, task.id):
        return existing
    plan = Plan(
        request_task_id=task.id,
        status="invalid",
        error=redact_text(error)[:500],
        raw_excerpt=stored_reply(raw)[:2000] or None,
        ceo_model=model or None,
        policy_hash=governance.get().sha256,
        data_class=task_class(task),
    )
    db.add(plan)
    db.flush()
    _audit(db, "ceo", "plan.invalid", task.id, plan=plan.id, error=plan.error)
    return plan


def apply_plan(db: Session, task: Task, out: PlanOut, model: str) -> Plan:
    """Create the plan, its draft children, dependencies and (if needed) the Board review task."""
    if existing := plan_for_request(db, task.id):
        return existing
    gov = governance.get()
    cls = task_class(task)  # everything below is derived from the request
    texts = [task.title, task.description, out.summary]
    for card in out.tasks:
        texts += [card.key, card.title, card.description]
    # the founder's classification policy (S10) can overrule the CEO's major/minor call
    change, change_why = policies.classify_change(db, out.change, texts)
    # the policy decides the recorded call, never the risk floor: if the CEO said major, the
    # floor keeps "major change" whatever the policy relabels it to
    floor = governance.floor_risk(
        gov,
        ceo_risk=out.risk,
        change="major" if "major" in (out.change, change) else "minor",
        texts=texts,
        task_count=len(out.tasks),
    )
    if change_why:
        floor.reasons.append(change_why)
    # D-054/D-055: the founder's autonomy setting, read now; the hard floor waits at every level
    level = org_settings.autonomy(db).level
    blocks = ["\n".join(texts[:3])] + [
        "\n".join([c.key, c.title, c.description]) for c in out.tasks
    ]  # a step's verb and its object may sit in its title and description
    hard = declared_floor(out, governance.hard_floor(gov, texts, blocks))
    to_founder = governance.needs_founder(level, floor.risk, hard)
    summary = redact_text(out.summary)
    cards: list[dict[str, Any]] = [
        {
            "key": c.key,
            "title": redact_text(c.title),
            "description": redact_text(c.description),
            "assignee": c.assignee,
            "depends_on": c.depends_on,
        }
        for c in out.tasks
    ]
    body = {"summary": summary, "tasks": cards}
    plan = Plan(
        request_task_id=task.id,
        status="in_review",
        summary=summary,
        body=body,
        ceo_risk=out.risk,
        risk=floor.risk,
        change=change,
        risk_reasons=(hard + floor.reasons)[:16],
        ceo_model=model,
        policy_hash=gov.sha256,
        data_class=cls,
        approval_mode="founder" if to_founder else level,
    )
    db.add(plan)
    db.flush()
    children: dict[str, Task] = {}
    for item in cards:
        children[item["key"]] = tasks.create_task(
            db,
            title=item["title"][:200],
            description=item["description"],
            assignee=item["assignee"],
            actor="ceo",
            sender="ceo",
            status="draft",
            # F1 (S20): an engineering step becomes the Director's engineering task (Director ->
            # coder -> QA) instead of a text answer; it still waits for approval like any step
            kind="engineering" if item["assignee"] == ENGINEERING_DIRECTOR else None,
            plan_id=plan.id,
            commit=False,
            data_class=cls,  # text derived from the request
            repo_id=task.repo_id,  # S21: the repository the founder picked for the request
        )
    for item in cards:
        for dep in set(item["depends_on"]):
            db.add(TaskDependency(task_id=children[item["key"]].id, depends_on_id=children[dep].id))
    db.flush()
    _audit(
        db,
        "ceo",
        "plan.created",
        task.id,
        plan=plan.id,
        risk=plan.risk,
        change=plan.change,
        ceo_change=out.change,
        policies=policies.cited(db),
        autonomy=level,
        hard_floor=hard,
    )
    if not to_founder:
        # headless, or risk_gated below high risk, and nothing on the hard floor: approved now,
        # with no Board task and no Approval row. Only this branch and `decide` release steps.
        released = _approve(db, plan, f"autonomy:{level}")
        plan.decided_at = utcnow()
        _audit(db, "system", "plan.auto_approved", task.id, plan=plan.id, level=level, n=released)
        tasks.emit(
            db,
            "plan.auto_approved",
            "system",
            task_id=task.id,
            payload={"plan_id": plan.id, "level": level},
        )
        return plan
    # the founder path (approve_all = old D-044, high risk under risk_gated, any hard-floor item):
    # the plan goes to the Board and then to the founder; `decide` releases its steps
    review = tasks.create_task(
        db,
        title=redact_text(f"Board review: {task.title}")[:200],  # redact, then cut
        description="Review the CEO's plan.",
        assignee="board-advisor",
        actor="ceo",
        sender="ceo",
        purpose="review",
        kind="board_review",
        commit=False,
        message_body=plan.summary,
        data_class=cls,
    )
    plan.review_task_id = review.id
    db.flush()
    return plan


def _children(db: Session, plan_id: str) -> list[Task]:
    return list(
        db.scalars(
            select(Task)
            .where(Task.plan_id == plan_id)
            .order_by(Task.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


def _approve(db: Session, plan: Plan, actor: str) -> int:
    """Approve and release the children still `draft` (a cancelled child stays cancelled)."""
    plan.status = "approved"
    db.flush()  # the READY gate reads the plan status
    released = 0
    for child in _children(db, plan.id):
        if child.status == "draft":
            tasks.transition(db, child, "ready", actor=actor, commit=False)
            released += 1
    return released


def _ask_founder(db: Session, plan: Plan) -> Approval:
    """Queue the founder's decision, with an alert. Caller holds the plan."""
    strong = plan.board_verdict == "strong_disagreement"
    plan.status = "awaiting_founder"
    request = db.get(Task, plan.request_task_id)
    cls = task_class(plan, request)
    # the alert leaves the dashboard (Notion, ntfy): nothing of a secret request goes with it
    secret = cls == "secret"
    title = "a secret request" if secret else redact_text(request.title if request else "Plan")
    title = title[:180]  # redact, then cut
    reviewed = plan.board_verdict in VERDICTS
    heading, prefix = "Plan needs your approval", "Approve plan"
    if strong:
        heading, prefix = "CEO and Board disagree", "Decide"
    elif not reviewed:
        heading, prefix = "Board review failed, reject the plan", "Unreviewed plan"
    approval = Approval(
        kind="decision" if strong else "plan",
        plan_id=plan.id,
        title=f"{prefix}: {title}",
        summary=redact_text(plan.summary) if plan.summary else plan.summary,
        risk=plan.risk or "high",
        requested_by="board-advisor" if strong else "ceo",
        data_class=cls,  # carries the request's class
    )
    db.add(approval)
    db.flush()
    raise_alert(
        db,
        kind="decision_needed" if strong else "approval_needed",
        severity="critical" if strong else "warning",
        title=f"{heading}: {title}",
        body="" if secret else (plan.board_rationale if strong else plan.summary) or "",
        role=approval.requested_by,
        link="/approvals",
        evidence_kind="plan",
        evidence_id=plan.id,
        action_needed=True,
        dedupe_key=f"approval:{plan.id}",
    )
    return approval


def _locked_plan_of_review(db: Session, review_task_id: str) -> Plan | None:
    return db.scalars(
        select(Plan)
        .where(Plan.review_task_id == review_task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()


def apply_review(db: Session, review_task: Task, out: BoardOut, model: str) -> None:
    plan = _locked_plan_of_review(db, review_task.id)
    if plan is None or plan.status != "in_review":  # late or repeated verdict: changes nothing
        _audit(db, "board-advisor", "review.ignored", review_task.id, verdict=out.verdict)
        return
    plan.board_verdict = out.verdict
    plan.board_rationale = redact_text(out.rationale)
    plan.board_alternative = redact_text(out.alternative) or None
    plan.board_model = model
    chain.send(
        db,
        "board-advisor",
        "ceo",
        "review_result",
        f"{out.verdict}: {out.rationale}",
        task_id=review_task.id,
        plan_id=plan.id,
    )
    _audit(db, "board-advisor", "plan.reviewed", review_task.id, plan=plan.id, verdict=out.verdict)
    _ask_founder(db, plan)  # written first: a rate-limited message must not undo the decision
    if out.verdict == "strong_disagreement":
        try:
            with db.begin_nested():
                chain.send(
                    db,
                    "board-advisor",
                    "founder",
                    "disagreement",
                    out.rationale,
                    plan_id=plan.id,
                    evidence_refs=[f"plan:{plan.id}"],
                )
        except chain.ChainOfCommandError as e:
            log.warning("disagreement message not sent: %s", e.code)


def fail_review_closed(db: Session, review_task: Task, why: str) -> None:
    """No verdict will come: the founder decides. Idempotent; the caller commits."""
    plan = _locked_plan_of_review(db, review_task.id)
    if plan is None or plan.status != "in_review":
        return
    plan.board_verdict, plan.error = "unavailable", redact_text(why)[:500]
    _audit(db, "board-advisor", "review.unavailable", review_task.id, plan=plan.id, why=plan.error)
    _ask_founder(db, plan)


def sweep_stranded(sessions: sessionmaker[Session]) -> int:
    """Backstop: close any in_review plan whose review task can no longer produce a verdict."""
    closed = 0
    with sessions() as db:
        rows = db.execute(
            select(Plan.id, Task)
            .outerjoin(Task, Task.id == Plan.review_task_id)
            .where(Plan.status == "in_review", Task.id.is_(None) | Task.status.in_(DEAD_REVIEW))
        ).all()
        for plan_id, review in rows:
            plan = db.get(Plan, plan_id, with_for_update=True, populate_existing=True)
            if plan is None or plan.status != "in_review":
                continue
            plan.board_verdict, plan.error = "unavailable", "review did not produce a verdict"
            _audit(
                db, "board-advisor", "review.stranded", review.id if review else None, plan=plan_id
            )
            _ask_founder(db, plan)
            closed += 1
        db.commit()
    return closed


# ---- the founder's decision ------------------------------------------------------


def decide(
    db: Session, approval_id: str, decision: Literal["approve", "reject"], reason: str, actor: str
) -> Approval:
    """Raises LookupError (no such approval), NotPending, NotReviewed (approving a plan the Board
    never reviewed), ValueError (reject without a reason). Commits."""
    reason = redact_text(reason.strip())[:1000]
    if decision == "reject" and not reason:
        raise ValueError("a rejection needs a reason")
    db.rollback()
    found = db.get(Approval, approval_id)
    if found is None:
        raise LookupError(approval_id)
    plan = db.get(Plan, found.plan_id, with_for_update=True, populate_existing=True)
    approval = db.get(Approval, approval_id, with_for_update=True, populate_existing=True)
    if plan is None or approval is None:
        raise LookupError(approval_id)
    if approval.status != "pending" or plan.status != "awaiting_founder":
        db.rollback()
        raise NotPending(approval_id)
    if decision == "approve" and plan.board_verdict not in VERDICTS:
        db.rollback()
        raise NotReviewed(approval_id)
    total = len(_children(db, plan.id))
    if decision == "approve":
        released = _approve(db, plan, actor)
    else:
        released = 0
        plan.status = "rejected"
        db.flush()
        for child in _children(db, plan.id):
            if child.status not in ("completed", "cancelled"):
                tasks.transition(
                    db, child, "cancelled", actor=actor, commit=False, reason="plan rejected"
                )
    now = utcnow()
    approval.status = "approved" if decision == "approve" else "rejected"
    approval.reason, approval.decided_by, approval.decided_at = reason or None, actor, now
    plan.decided_at = now
    db.execute(
        update(Alert)
        .where(Alert.dedupe_key == f"approval:{plan.id}", Alert.read_at.is_(None))
        .values(read_at=now)
    )
    _audit(
        db,
        actor,
        "approval.decided",
        plan.request_task_id,
        plan=plan.id,
        decision=approval.status,
        reason=reason,
        children=total,
        released=released,
    )
    tasks.emit(
        db,
        "approval.decided",
        "founder",
        task_id=plan.request_task_id,
        payload={"plan_id": plan.id, "decision": approval.status},
    )
    db.commit()
    return approval
