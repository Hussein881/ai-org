"""Stuck-task watchdog (S23). A running task whose newest sign of life (run start, its events, its
model calls) is older than twice the timeout of its kind is requeued once; the second time since
the founder's last Retry, or when a model call may have been sent, it is dead-lettered and alerted.

Lock order: control (shared, so a stop serializes with this), task, run, role. Every decision is
re-checked under those locks. The stale worker thread finds its run closed (`_lock_owned` fails)
and writes nothing; the supervisor kills its CLIs because the task is no longer active."""

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core import control, effects, tasks
from app.db.models import Event, ModelUsage, Run, Task
from app.org import org_settings
from app.org.alerts import raise_alert

log = logging.getLogger("aiorg.ops")
ACTOR = "operations"
REASON = "watchdog"
PLANNING_TIMEOUT_S = 300.0
DEFAULT_TIMEOUT_S = 120.0
REQUEUE_DELAY = timedelta(seconds=60)
HUNG_AFTER_S = 120.0  # a thread still holding its task this long after the watchdog closed it


def timeout_s(db: Session, settings: Settings, kind: str) -> float:
    if kind == "code":
        from app.engineering import pipeline  # deferred: the pipeline imports the worker

        return max(
            float(org_settings.budgets(db).coder_timeout_s),
            pipeline.QA_TIMEOUT_S,
            settings.install_timeout_s,
            settings.qa_test_timeout_s,
        )
    if kind in ("plan_request", "board_review"):
        return PLANNING_TIMEOUT_S
    return DEFAULT_TIMEOUT_S


def _last_activity(db: Session, task_id: str, runs: list[Run]) -> datetime:
    marks: list[datetime | None] = [r.started_at for r in runs]
    marks.append(db.scalar(select(func.max(Event.created_at)).where(Event.task_id == task_id)))
    marks.append(
        db.scalar(select(func.max(ModelUsage.created_at)).where(ModelUsage.task_id == task_id))
    )
    marks.append(
        db.scalar(select(func.max(ModelUsage.finished_at)).where(ModelUsage.task_id == task_id))
    )
    return max(m for m in marks if m is not None)


def _requeues_since_retry(db: Session, task_id: str) -> int:
    q = [Event.task_id == task_id, Event.kind == "task.stuck"]
    since = effects.last_retry_at(db, task_id)
    if since is not None:
        q.append(Event.created_at > since)
    return db.scalar(select(func.count()).select_from(Event).where(*q)) or 0


def _unresolved_intent(db: Session, task_id: str) -> bool:
    saved = effects.latest(db, task_id, effects.MODEL_ACK)
    return saved is not None and saved.status in ("intent", "unknown")


def _handle(db: Session, settings: Settings, now: datetime, task_id: str) -> str | None:
    """One task in its own transaction. Returns the action taken, or None. Commits."""
    if control.get(db, "share").stopped:
        db.rollback()
        return None
    task = db.scalar(
        select(Task)
        .where(Task.id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if task is None or task.status not in control.ACTIVE:
        db.rollback()
        return None
    runs = list(
        db.scalars(
            select(Run)
            .where(Run.task_id == task_id, Run.status == "running")
            .order_by(Run.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not runs:
        db.rollback()
        return None
    limit = 2 * timeout_s(db, settings, task.kind)
    silent = (now - _last_activity(db, task_id, runs)).total_seconds()
    if silent <= limit:
        db.rollback()
        return None
    newest = max(runs, key=lambda r: (r.started_at, r.attempt))
    unknown = _unresolved_intent(db, task_id)
    requeue = not unknown and _requeues_since_retry(db, task_id) == 0
    why = "model call outcome unknown" if unknown else ("no activity" if requeue else "stuck again")
    for run in runs:
        # merged, not replaced: a `coded` marker lets the next run resume at QA (pipeline)
        run.result = {**(run.result or {}), "reason": REASON}
        run.status, run.finished_at = ("abandoned" if requeue else "failed"), now
    payload = {"silent_s": int(silent), "limit_s": int(limit), "reason": why}
    kind = "task.stuck" if requeue else "task.dead_lettered"
    tasks.emit(
        db,
        kind,
        ACTOR,
        task_id=task.id,
        run_id=newest.id,
        payload=payload,
        data_class=task.data_class,
    )
    db.flush()
    if requeue:
        task.retry_at = now + REQUEUE_DELAY
        db.flush()  # transition() re-reads the task row
        tasks.transition(db, task, "ready", actor=ACTOR, commit=False, reason="watchdog_requeue")
    elif task.status == "verifying":  # verifying cannot move to failed_execution
        check = {"kind": "deterministic", "check": "the run kept making progress", "passed": False}
        tasks.transition(
            db,
            task,
            "failed_qa",
            actor=ACTOR,
            check_record=check,
            commit=False,
            reason="watchdog_stuck",
        )
    else:
        tasks.transition(
            db, task, "failed_execution", actor=ACTOR, commit=False, reason="watchdog_stuck"
        )
    control.set_idle_if_free(db, task.assignee, task.id)
    if task.kind == "code":
        from app.engineering import pipeline

        control.set_idle_if_free(db, pipeline.QA, task.id)
    if not requeue:
        event_id = db.scalar(
            select(Event.id)
            .where(Event.run_id == newest.id, Event.kind == kind)
            .order_by(Event.seq.desc())
            .limit(1)
        )
        raise_alert(
            db,
            kind="ops.task_stuck",
            severity="warning",
            title=f"Task stopped making progress: {tasks.shown_title(task)}"[:200],
            body=(
                f"No activity for {int(silent)} s (limit {int(limit)} s): {why}. "
                "It is on the dead-letter list; Retry it when ready."
            ),
            link=f"/tasks/{task.id}",
            evidence_kind="event",
            evidence_id=event_id or newest.id,
            action_needed=True,
            dedupe_key=f"task_stuck:{newest.id}",
        )
    db.commit()
    log.warning("watchdog: task %s %s after %d s silent", task.id, kind, int(silent))
    return kind


def sweep(db: Session, settings: Settings, now: datetime) -> list[str]:
    """Requeue or dead-letter every silent running task. Returns the ids acted on. Commits."""
    db.rollback()
    if control.get(db).stopped:
        db.rollback()
        return []
    ids = list(
        db.scalars(
            select(Task.id)
            .join(Run, Run.task_id == Task.id)
            .where(Task.status.in_(control.ACTIVE), Run.status == "running")
            .group_by(Task.id)
            .order_by(Task.id)
        )
    )
    db.rollback()
    acted: list[str] = []
    for task_id in ids:
        try:
            if _handle(db, settings, now, task_id) is not None:
                acted.append(task_id)
        except Exception:  # one task must not block the others
            db.rollback()
            log.exception("watchdog failed on task %s", task_id)
    return acted


def hung(db: Session, active_ids: set[str], now: datetime) -> list[str]:
    """Tasks still held by a worker thread whose latest run the watchdog closed over
    HUNG_AFTER_S ago: the thread did not return after its CLIs were killed."""
    out: list[str] = []
    cutoff = now - timedelta(seconds=HUNG_AFTER_S)
    for task_id in sorted(active_ids):
        run = db.scalar(
            select(Run)
            .where(Run.task_id == task_id)
            .order_by(Run.attempt.desc(), Run.started_at.desc())
            .limit(1)
        )
        if (
            run is not None
            and isinstance(run.result, dict)
            and run.result.get("reason") == REASON
            and run.finished_at is not None
            and run.finished_at < cutoff
        ):
            out.append(task_id)
    db.rollback()
    return out
