"""Fake in-process worker (no LLM): proves the task -> run -> events -> completed loop."""

import argparse
import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core import control, deps, effects, tasks
from app.core.state import InvalidTransitionError
from app.db.models import Role, RoleVersion, Run, Task
from app.db.session import engine
from app.gateway.redact import redact_text
from app.gateway.router import Gateway, TaskRef
from app.gateway.types import (
    AllRoutesFailed,
    GatewayDisabled,
    GatewayError,
    Halted,
    PromptPart,
    Queued,
    utcnow,
)
from app.org import deliberation, planning
from app.policy.chain import ChainOfCommandError
from app.workers import crash
from app.workers.lock import ExecutorLock

log = logging.getLogger("aiorg.echo")
ACTOR = "echo-worker"
CRASHED = {"abandoned_by": "restart"}  # marks a run that died with its executor
TRANSIENT_BACKOFF = (timedelta(seconds=10), timedelta(seconds=60))


def _class(task: Task) -> str:
    """The data class of everything a run records about its task: the echoed title, a model's
    reply, a refusal that quotes it. A task holds the founder's words or text derived from them,
    so these records are never public, whatever an older task row says. Fail-closed (S13): any
    class other than the two known lower ones (unknown, misspelt) is treated as secret."""
    return "founder_private" if task.data_class in ("public", "founder_private") else "secret"


def _emit(
    db: Session, kind: str, task: Task, run: Run | None, payload: dict[str, Any] | None = None
) -> None:
    """The only way this module writes an event (a static test guards that)."""
    tasks.emit(
        db,
        kind,
        ACTOR,
        task_id=task.id,
        run_id=run.id if run is not None else None,
        payload=payload,
        data_class=_class(task),
    )


def claim_one(
    db: Session,
    task_id: str | None = None,
    epoch: int | None = None,
    admit: Callable[[], bool] | None = None,
) -> tuple[Task, Run] | None:
    """Atomically take a ready task (the oldest, or `task_id`) and open a run.

    The shared lock on worker_control serializes this with an emergency stop: either the claim
    commits first and the stop cancels it, or the claim sees the stop. `epoch` fences an old
    executor; production entry points always pass it. `admit` (the process-local halt) is checked
    again right before the commit; a halt landing after that is handed back by the caller."""
    state_row = control.get(db, "share")
    if state_row.stopped or (epoch is not None and state_row.epoch != epoch):
        db.rollback()
        return None
    query = (
        select(Task)
        .where(Task.status == "ready")
        .where(or_(Task.retry_at.is_(None), Task.retry_at <= utcnow()))
        .where(deps.claimable())
        .order_by(Task.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if task_id is not None:
        query = query.where(Task.id == task_id)
    task = db.scalar(query)
    if task is None:
        db.rollback()
        return None
    task.retry_at = None
    attempt = (
        db.scalar(select(func.count()).select_from(Run).where(Run.task_id == task.id)) or 0
    ) + 1
    run = Run(task_id=task.id, attempt=attempt, data_class=_class(task))
    db.add(run)
    db.flush()
    _emit(db, "run.started", task, run, {"attempt": attempt})
    tasks.set_role_status(db, task.assignee, "working", task.id)
    if admit is not None and not admit():
        db.rollback()
        return None
    tasks.transition(db, task, "running", actor=ACTOR)
    return task, run


def _abandon(db: Session, task: Task, run: Run, reason: str) -> None:
    """Give up a run we still own. A run that was cancelled or recovered is left alone."""
    if not _lock_owned(db, task, run):
        return
    run.status, run.finished_at = "abandoned", utcnow()
    _emit(db, "run.abandoned", task, run, {"reason": reason})
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def _card(db: Session, slug: str) -> dict[str, Any] | None:
    """The role's card at its current version, or None if the role or that version is missing."""
    role = db.scalar(select(Role).where(Role.slug == slug))
    if role is None:
        return None
    rv = db.scalar(
        select(RoleVersion).where(
            RoleVersion.role_id == role.id, RoleVersion.version == role.current_version
        )
    )
    return rv.card if rv else None


def _card_text(db: Session, slug: str) -> str:
    card = _card(db, slug) or {}
    return f"You are the {card.get('name', slug)}. {card.get('summary', '')}"


WORK_PURPOSE = "work"  # no `<role>.work` route exists: each role's own route applies (S15)
WORK_MAX_TOKENS = 800
WORK_REPLY_CHARS = 4000


def _works(task: Task) -> bool:
    """A non-CEO `work` task gets a real answer; the CEO keeps its one-line acknowledgement."""
    return task.assignee != "ceo"


def _work_refusal(db: Session, task: Task, gateway: Gateway) -> str | None:
    """Why a non-CEO work task cannot be sent, checked before any intent is written."""
    if tasks.is_secret(task):  # its words never go to a model, and an echo is not done work
        return "secret task: not sent to any model"
    policy = getattr(gateway, "policy", None)
    if policy is not None:
        try:
            policy.route_for(task.assignee, WORK_PURPOSE)
        except KeyError:
            return "no_model_route"
    return None


def live_reply(db: Session, task: Task, run: Run, gateway: Gateway) -> dict[str, str]:
    """One model call. The CEO: a one-line acknowledgement. Any other role (S15): the role does
    the task in text: no tools, no new tasks, no pipeline. Malformed output is never re-asked."""
    work = _works(task)
    if work:
        ask = (
            "Do this task as your role and reply with the result as plain text, at most about "
            "300 words. You have no tools: you cannot run code, browse, send anything or start "
            "other work. If the task needs those, say exactly what is needed and give the best "
            "answer you can from what you know."
        )
    else:
        ask = "Acknowledge this task from the founder in one short sentence."
    parts = [
        PromptPart("role_card", _card_text(db, task.assignee), "public"),
        PromptPart(
            "task",
            # a secret task's words never go to a model; the ack says only that it arrived
            (
                f"Task title: {tasks.SECRET_TITLE}\n"
                if tasks.is_secret(task)
                else f"Task title: {task.title}\nDetails: {task.description}\n"
            )
            + ask,
            "founder_private",
            untrusted=True,
        ),
    ]
    bind, run_id = db.get_bind(), run.id

    def run_cancelled() -> bool:
        # the process-wide halt reopens on resume; a run that a stop cancelled must stay quiet
        with Session(bind) as check:
            return check.scalar(select(Run.status).where(Run.id == run_id)) != "running"

    res = gateway.complete(
        task.assignee,
        TaskRef(task.id, run.id),
        parts,
        None,
        "founder_private",
        purpose=WORK_PURPOSE if work else "ack",
        max_output_tokens=WORK_MAX_TOKENS if work else 60,
        cancelled=run_cancelled,
    )
    if work:  # empty stays empty: the non-empty check then fails it instead of faking a result
        reply = res.text.strip()[:WORK_REPLY_CHARS]
        return {"reply": reply, "provider": res.provider, "model": res.model, "source": "model"}
    line = next((x.strip() for x in res.text.splitlines() if x.strip()), "")[:300]
    if not line:
        return {
            "reply": f"Received: {tasks.shown_title(task)}",
            "provider": res.provider,
            "model": res.model,
            "source": "fallback",
        }
    return {"reply": line, "provider": res.provider, "model": res.model, "source": "model"}


def _lock_owned(db: Session, task: Task, run: Run) -> bool:
    """Lock task then run. True if this attempt still owns the run; the locks are held until
    the caller commits, so reconciliation cannot take the run away between check and write."""
    db.rollback()
    db.refresh(task, with_for_update=True)
    db.refresh(run, with_for_update=True)
    if run.status != "running":
        db.rollback()
        return False
    return True


def _cancel_for_stop(db: Session, task: Task, run: Run, reason: str) -> None:
    """An emergency stop is active but its second phase has not cancelled this run (it failed or
    has not run yet). Cancel it here instead of completing, requeueing or dead-lettering it.
    Caller holds the ownership lock."""
    if task.status not in control.ACTIVE:
        _abandon(db, task, run, "task changed while running")
        return
    run.status, run.finished_at = "cancelled", utcnow()
    db.flush()
    tasks.transition(
        db, task, "cancelled", actor=ACTOR, commit=False, reason=f"emergency stop: {reason}"
    )
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def hand_back(db: Session, task: Task, run: Run) -> None:
    """Nothing was sent: return the task to the queue, or cancel it if a stop is active."""
    if not _lock_owned(db, task, run):
        return
    stop = control.stop_reason(db)
    if stop is not None:
        _cancel_for_stop(db, task, run, stop)
    else:
        _requeue(db, task, run, utcnow())


def _requeue(
    db: Session,
    task: Task,
    run: Run,
    resets_at: datetime,
    run_status: str = "abandoned",
    reason: str | None = None,
) -> None:
    """Park this task until `resets_at`; other tasks keep flowing. Caller holds the ownership
    lock (anything else it added to the session commits with this)."""
    if task.status != "running":  # cancelled meanwhile: keep that decision
        _abandon(db, task, run, "task changed while running")
        return
    run.status, run.finished_at = run_status, utcnow()
    task.retry_at = resets_at
    db.flush()  # transition() re-reads the task row; unflushed changes would be lost
    _emit(db, "gateway.queued", task, run, {"resets_at": resets_at.isoformat()})
    tasks.transition(db, task, "ready", actor=ACTOR, commit=False, reason=reason)
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def _fail(db: Session, task: Task, run: Run, reason: str) -> None:
    """Caller holds the ownership lock. failed_execution is the dead-letter list."""
    if task.status != "running":
        _abandon(db, task, run, "task changed while running")
        return
    run.status, run.finished_at = "failed", utcnow()
    _emit(db, "run.failed", task, run, {"reason": reason})
    tasks.transition(db, task, "failed_execution", actor=ACTOR, commit=False, reason=reason)
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def _retry_delay(db: Session, task: Task) -> timedelta | None:
    """Backoff for the next automatic retry, or None when the budget is spent. The budget
    restarts at the founder's last Retry."""
    q = [Run.task_id == task.id, Run.status == "transient"]
    since = effects.last_retry_at(db, task.id)
    if since is not None:
        q.append(Run.started_at > since)
    used = db.scalar(select(func.count()).select_from(Run).where(*q))
    if (used or 0) >= get_settings().transient_retries:
        return None
    return TRANSIENT_BACKOFF[min(used or 0, len(TRANSIENT_BACKOFF) - 1)]


def _planning_failed(db: Session, task: Task, run: Run, reason: str, raw: str = "") -> None:
    """Caller holds the ownership lock. A plan request is recorded as an invalid plan (no retry:
    the founder asks again); a failed review sends its plan to the founder (via `transition`)."""
    if task.kind != "plan_request" or task.status != "running":
        _fail(db, task, run, reason)
        return
    planning.apply_invalid(db, task, reason, raw)
    run.status, run.finished_at = "failed", utcnow()
    _emit(db, "run.failed", task, run, {"reason": reason})
    tasks.transition(db, task, "verifying", actor=ACTOR, commit=False)
    check = {"kind": "deterministic", "check": "the plan is valid", "passed": False}
    tasks.transition(
        db,
        task,
        "failed_qa",
        actor=ACTOR,
        check_record=check,
        commit=False,
        reason=reason,
    )
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()


def _apply_planning(db: Session, task: Task, run: Run, output: dict[str, str]) -> None:
    """Parse the reply and apply it in one transaction. Caller holds the ownership lock."""
    if task.status != "running":
        _abandon(db, task, run, "task changed while running")
        return
    model = f"{output['provider']}:{output['model']}"
    try:
        text = planning.reply_text(output)  # refused if the gateway had to redact it
        if task.kind == "plan_request":
            plan = planning.apply_plan(db, task, planning.parse_plan(text), model)
            deliberation.store(db, task, plan, output.get("deliberation"))  # S19
            reply, check_name = plan.summary, "the plan is valid"
        else:
            verdict = planning.parse_board(text)
            planning.apply_review(db, task, verdict, model)
            reply, check_name = verdict.verdict, "the review is valid"
    except planning.MalformedPlan as e:
        _planning_failed(db, task, run, f"malformed output: {e}", output["text"])
        return
    except ChainOfCommandError as e:  # the policy refused a hand-off: apply nothing
        reason = f"refused by policy: {e.detail}"
        if _lock_owned(db, task, run):
            _planning_failed(db, task, run, reason, output["text"])
        return
    result = {"reply": reply[:2000], "provider": output["provider"], "model": output["model"]}
    _emit(db, "run.output", task, run, dict(result))
    tasks.transition(db, task, "verifying", actor=ACTOR, commit=False)
    run.status, run.result, run.finished_at = "succeeded", dict(result), utcnow()
    check = {"kind": "deterministic", "check": check_name, "passed": True}
    tasks.transition(db, task, "completed", actor=ACTOR, check_record=check, commit=False)
    _emit(db, "run.finished", task, run)
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()
    crash.point("after_complete")


def finish_planning(db: Session, task: Task, run: Run, gateway: Gateway | None) -> None:
    """plan_request / board_review: one pinned model call. A request that may have been sent is
    never sent again, and every failure ends without approval. Caller holds the ownership lock."""
    saved = effects.latest(db, task.id, effects.MODEL_ACK)
    if saved is not None and saved.status == "done" and saved.result:
        _apply_planning(db, task, run, dict(saved.result))  # replay: no second call
        return
    if saved is not None and saved.status in ("intent", "unknown"):
        effects.resolve(db, saved.id, "unknown")
        _planning_failed(db, task, run, "outcome unknown")
        return
    if gateway is None:
        _planning_failed(db, task, run, "planning unavailable")
        return
    crash.point("before_intent")
    effect_id, run_id = effects.begin(db, task.id, run.id, effects.MODEL_ACK).id, run.id
    bind = db.get_bind()
    db.commit()  # the intent is durable before anything is sent

    def run_cancelled() -> bool:
        with Session(bind) as check:
            return check.scalar(select(Run.status).where(Run.id == run_id)) != "running"

    output: dict[str, str] = {}
    queued: Queued | None = None
    halted: Halted | None = None
    failure = ""
    retryable = unknown = False
    try:
        output = planning.call(db, task, run_id, gateway, run_cancelled)
    except Queued as q:
        queued, unknown = q, q.maybe_sent
    except Halted as h:
        halted, unknown = h, h.sent
    except AllRoutesFailed as e:
        retryable, unknown = e.retryable, e.maybe_sent and not e.malformed
        failure = "malformed reply" if e.malformed else "planning unavailable"
    except planning.RouteNotPinned:
        failure = "the planning route is not allowed"
    except planning.WrongProvider:
        failure = "reply came from a provider the route does not allow"
    except GatewayError as e:
        failure = type(e).__name__
    if output:
        db.rollback()
        # saved on its own, so replayable; stored redacted like every other copy of a reply
        stored = {**output, "text": planning.stored_reply(output["text"])}
        effects.resolve(db, effect_id, "done", stored)
        db.commit()
        crash.point("after_effect_done")

    if not _lock_owned(db, task, run):
        return
    if not output:
        effects.resolve(db, effect_id, "unknown" if unknown else "failed")
    stop = control.stop_reason(db)
    if stop is not None:
        _cancel_for_stop(db, task, run, stop)
        return
    if output:
        _apply_planning(db, task, run, output)
    elif unknown:
        _planning_failed(db, task, run, "outcome unknown")
    elif halted is not None:
        _requeue(db, task, run, utcnow())
    elif queued is not None:
        _requeue(db, task, run, queued.resets_at, reason="waiting_quota")
    else:
        delay = _retry_delay(db, task) if retryable else None
        if delay is not None:
            _requeue(
                db, task, run, utcnow() + delay, run_status="transient", reason="retry_transient"
            )
        else:
            _planning_failed(db, task, run, failure)


def finish(
    db: Session,
    task: Task,
    run: Run,
    gateway: Gateway | None = None,
    planning_gateway: Gateway | None = None,
) -> None:
    """Reply (echo, or one real model call for the CEO), run the check, complete.
    Every outcome is written in one transaction under the ownership lock."""
    if not _lock_owned(db, task, run):
        return
    if task.status != "running":  # cancelled before dispatch: send nothing to any model
        _abandon(db, task, run, "task changed before the call")
        return
    stop = control.stop_reason(db)
    if stop is not None:  # a stop whose second phase has not reached this run yet
        _cancel_for_stop(db, task, run, stop)
        return
    if task.kind in planning.PLANNING_KINDS:
        finish_planning(db, task, run, planning_gateway)
        return
    from app.engineering import pipeline  # deferred: the pipeline builds on this module

    if task.kind in pipeline.KINDS:
        pipeline.finish(db, task, run, planning_gateway)
        return
    output: dict[str, str] = {"echo": task.title}
    # S15: every role with a role card answers through the gateway; the CEO keeps its ack
    live = gateway is not None and (task.assignee == "ceo" or _card(db, task.assignee) is not None)
    # looked up even with live replies off: a recovered task must not skip an unresolved call
    saved = effects.latest(db, task.id, effects.MODEL_ACK)
    effect_id: str | None = None
    if saved is not None and saved.status == "done" and saved.result:
        output, live = dict(saved.result), False  # replay: no second call
    elif saved is not None and saved.status in ("intent", "unknown"):
        # an earlier run may have reached the model and we cannot know: a human decides
        effects.resolve(db, saved.id, "unknown")
        _fail(db, task, run, "effect_unknown")
        return
    if live and gateway is not None and _works(task):
        refusal = _work_refusal(db, task, gateway)
        if refusal is not None:  # nothing was sent and no intent was written
            _fail(db, task, run, refusal)
            return
    if live:
        crash.point("before_intent")
        effect_id = effects.begin(db, task.id, run.id, effects.MODEL_ACK).id
        db.commit()  # the intent is durable before anything is sent
    else:
        db.rollback()  # never hold row locks across a model call

    queued_until: datetime | None = None
    failure: str | None = None
    retryable = maybe_sent = queued_sent = False
    halted: Halted | None = None
    if live and gateway is not None:
        try:
            output = {k: redact_text(v) for k, v in live_reply(db, task, run, gateway).items()}
        except Queued as q:
            queued_until, queued_sent = q.resets_at, q.maybe_sent
        except Halted as h:
            halted = h
        except AllRoutesFailed as e:
            failure, retryable, maybe_sent = type(e).__name__, e.retryable, e.maybe_sent
        except GatewayError as e:
            failure = type(e).__name__
        if effect_id and not (queued_until or failure or halted):
            db.rollback()
            effects.resolve(db, effect_id, "done", output)  # saved on its own: replayable
            db.commit()
            crash.point("after_effect_done")

    if not _lock_owned(db, task, run):
        return
    if effect_id and (halted or queued_until or failure):
        unknown = (
            (halted is not None and halted.sent)
            or (failure is not None and maybe_sent)
            or (queued_until is not None and queued_sent)
        )
        effects.resolve(db, effect_id, "unknown" if unknown else "failed")
    stop = control.stop_reason(db)
    if stop is not None:  # never complete, requeue or dead-letter work a stop has not cancelled
        _cancel_for_stop(db, task, run, stop)
        return
    if halted is not None:  # shutdown, or a stop that has since been resumed
        if halted.sent:
            _fail(db, task, run, "effect_unknown")
        else:
            _requeue(db, task, run, utcnow())
        return
    if queued_until is not None:
        if queued_sent:  # an earlier route may have received it (S13, M8): a human decides
            _fail(db, task, run, "call_maybe_sent")
        else:
            _requeue(db, task, run, queued_until, reason="waiting_quota")
        return
    if failure is not None:
        delay = _retry_delay(db, task) if retryable else None
        if maybe_sent:  # e.g. a timeout: the provider may have received it
            _fail(db, task, run, "call_maybe_sent")
        elif delay is not None:
            _requeue(
                db, task, run, utcnow() + delay, run_status="transient", reason="retry_transient"
            )
        else:
            _fail(db, task, run, failure)
        return
    output = {k: redact_text(v) for k, v in output.items()}
    try:
        _emit(db, "run.output", task, run, dict(output))
        tasks.transition(db, task, "verifying", actor=ACTOR, commit=False)
        passed = bool(next(iter(output.values())))
        check = {"kind": "deterministic", "check": "reply is non-empty", "passed": passed}
        run.status, run.result, run.finished_at = "succeeded", dict(output), utcnow()
        tasks.transition(
            db,
            task,
            "completed" if passed else "failed_qa",
            actor=ACTOR,
            check_record=check,
            commit=False,
        )
    except InvalidTransitionError:
        db.rollback()
        _abandon(db, task, run, "task changed while running")
        return
    _emit(db, "run.finished", task, run)
    control.set_idle_if_free(db, task.assignee, task.id)
    db.commit()
    crash.point("after_complete")


def reconcile(db: Session) -> int:
    """Recovery. Only for the holder of the executor lock, before it runs anything: no other
    executor is alive, so every running task and run is abandoned work."""
    db.rollback()
    state_row = control.get(db)
    if state_row.stopped:  # finish an emergency stop that was interrupted
        control.cancel_active(db, ACTOR, state_row.reason or "requested by founder")
        db.commit()
    stuck = list(
        db.scalars(
            select(Task).where(Task.status.in_(control.ACTIVE)).order_by(Task.id).with_for_update()
        )
    )
    cap = get_settings().crash_retry_cap
    for task in stuck:
        for run in db.scalars(select(Run).where(Run.task_id == task.id, Run.status == "running")):
            run.status, run.finished_at, run.result = "abandoned", utcnow(), dict(CRASHED)
        db.flush()
        since = effects.last_retry_at(db, task.id)  # the founder's Retry restarts the count
        counted = [Run.task_id == task.id]
        if since is not None:
            counted.append(Run.started_at > since)
        crashes = sum(r == CRASHED for r in db.scalars(select(Run.result).where(*counted)))
        saved = effects.latest(db, task.id, effects.MODEL_ACK)
        limit = cap * 2 if saved is not None and saved.status == "done" else cap
        _emit(db, "run.abandoned", task, None, {"reason": "restart"})
        if task.status == "running" and crashes >= limit:
            tasks.transition(
                db, task, "failed_execution", actor=ACTOR, commit=False, reason="crash_loop"
            )
        else:
            tasks.transition(db, task, "ready", actor=ACTOR, commit=False)
    # No worker survives a restart, so no run may stay `running` (e.g. a cancelled task's run).
    for run in db.scalars(select(Run).where(Run.status == "running")):
        run.status, run.finished_at = "abandoned", utcnow()
    db.flush()
    # A crash between completion and the idle reset can leave a role stuck on Working.
    for role in db.scalars(select(Role).where(Role.status == "working").order_by(Role.slug)):
        control.set_idle_if_free(db, role.slug)
    db.commit()
    return len(stuck)


async def loop() -> None:
    """In-process echo executor for development. Off in compose: the host worker is the executor.
    It does nothing unless it holds the executor lock, so it can never compete with the host."""
    settings = get_settings()
    delay = settings.echo_seconds
    from app.gateway.factory import build_handles

    gateway, planner = build_handles()
    lock = ExecutorLock(engine())
    try:
        while True:
            try:
                if not lock.alive():
                    lock.release()
                    if not lock.acquire():
                        await asyncio.sleep(2)
                        continue
                    with Session(engine()) as db:
                        epoch = control.bump_epoch(db)
                        reconcile(db)
                planning.sweep_stranded(sessionmaker(engine()))
                with Session(engine()) as db:
                    claimed = claim_one(db, epoch=epoch)
                    if claimed is None:
                        await asyncio.sleep(1)
                        continue
                    await asyncio.sleep(delay)
                    step = asyncio.ensure_future(
                        asyncio.to_thread(finish, db, *claimed, gateway, planner)
                    )
                    try:
                        await asyncio.shield(step)
                    except asyncio.CancelledError:
                        # the thread owns the session until it returns; closing it underneath
                        # raises instead of CancelledError and the loop would carry on
                        await asyncio.wait([step])
                        raise
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("echo worker step failed")
                lock.release()  # recover whatever this step left behind
                await asyncio.sleep(2)
    finally:
        lock.release()


def main() -> None:
    """Host launcher: `--once` claims one ready task, replies via the live gateway, exits."""
    from app.gateway.factory import build_gateway
    from app.gateway.procs import REGISTRY
    from app.gateway.redact import install_log_redaction
    from app.workers.supervisor import ControlWatcher

    install_log_redaction()
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", required=True)
    ap.parse_args()
    try:
        gateway = build_gateway(halted=REGISTRY.halted)
    except GatewayDisabled:
        print("gateway is off")
        raise SystemExit(2) from None
    lock = ExecutorLock(engine())
    if not lock.acquire():
        print("another worker is running; stop aiorg-worker.service first")
        return
    settings = get_settings()
    # same stop handling as the service: a stop halts the gateway and kills a running CLI
    watcher = ControlWatcher(settings.database_url, REGISTRY, settings.stop_grace_s)
    watcher.start()
    try:
        with Session(engine()) as db:
            epoch = control.bump_epoch(db)
            reconcile(db)
            claimed = claim_one(db, epoch=epoch, admit=lambda: not REGISTRY.halted())
            if claimed is None:
                print("no ready task")
                return
            task, run = claimed
            finish(db, task, run, gateway, gateway)
            db.refresh(task)
            print(f"task {task.id} -> {task.status}")
    finally:
        watcher.close()
        lock.release()


if __name__ == "__main__":
    main()
