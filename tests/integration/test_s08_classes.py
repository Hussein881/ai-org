"""S08 Codex r13: one test per defect CLASS (not per quoted line).

1. data class of planning text includes the plan row itself
2. a secret task's title never reaches a model, a briefing or Notion
3. a field NAMED like a credential loses its value, whatever the value looks like
4. any row is storable: NUL / lone surrogates never stop a commit (rejection audit included)
"""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import tasks
from app.db.models import AuditLog, BriefingItem, Event, ModelUsage, Plan, Task
from app.db.session import engine
from app.gateway.redact import is_secret_key, redact_json
from app.org import briefing, chat, planning
from app.policy import chain
from tests.integration.test_briefing import fakes, gateway
from tests.integration.test_planning import (  # noqa: F401 (fixtures)
    board_json,
    org,
    plan_json,
    request_task,
    run_next,
    scripted,
    the_plan,
)

SECRET = "Merge the Zanzibar acquisition"  # noqa: S105 (a secret task title, not a credential)
pytestmark = pytest.mark.usefixtures("org")


# ---- 3. structured secrets ------------------------------------------------------------
@pytest.mark.parametrize(
    "key",
    [
        "password",
        "apiKey",
        "api_key",
        "db-token",
        "Client_Secret",
        "PASSWORD2",
        "pwd",
        # r14: plurals, short forms and any compound "...key" (deny by default)
        "passwords",
        "secrets",
        "api_keys",
        "pass",
        "encryption_key",
        "jwt",
        "pw",
        "ssh_key",
        "signing_key",
        "master_key",
        "credentials",
        "privateKeys",
        # r15: pairs anywhere in the name, one-word compounds, counter-looking suffixes
        "aws_access_key_id",
        "access_key_id",
        "api_key_value",
        "private_key_pem",
        "auth_key_data",
        "session_id",
        "sessionId",
        "sshkey",
        "encryptionkey",
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "api_key_used",
        "total_access_token",
        "secret_count",
        "tokens",
        # r16: short credential words inside longer names
        "db_pass",
        "smtp_pass",
        "pass_hash",
        "admin_pw",
        "pw_hash",
        "user_pin",
        "pin_code",
        "otp_code",
        "aws_creds",
        "sentry_dsn",
        "database_dsn",
        "wallet_seed",
        "seed_phrase",
        "auth_header",
        "priv_key_pem",
        "sshkey_pub",
        "csrf",
        "dbPass",
        "adminPw",
    ],
)
@pytest.mark.parametrize("value", ["unrecognizedCredential123", 12345678, ["a", "b"], {"x": "y"}])
def test_a_credential_named_field_loses_its_value(key, value):
    out = redact_json({"outer": {key: value}, "title": "fine"})
    assert out == {"outer": {key: "[REDACTED:field]"}, "title": "fine"}


@pytest.mark.parametrize(
    "key", ["author", "title", "key", "risk", "dedupe_key", "summary", "depends_on", "screen_hit"]
)
def test_ordinary_field_names_are_not_credentials(key):
    assert not is_secret_key(key)


def test_usage_counters_keep_numbers_only():
    out = redact_json({"input_tokens": 5, "output_tokens": 7, "max_tokens": "abcdefgh123"})
    assert out == {"input_tokens": 5, "output_tokens": 7, "max_tokens": "[REDACTED:field]"}


@pytest.mark.parametrize("field", ["password", "passwords", "api_keys", "encryption_key"])
def test_a_reply_with_a_credential_field_is_refused_and_never_stored_raw(field):
    tid = request_task()
    reply = plan_json(**{field: ["unrecognizedCredential123"]})
    g, _ = scripted(plan=reply)
    run_next(g, tid)
    with Session(engine()) as db:
        plans = db.scalars(select(Plan)).all()
        texts = [f"{p.raw_excerpt} {p.body} {p.error}" for p in plans]
        texts += [str(e.payload) for e in db.scalars(select(Event))]
    assert all("unrecognizedCredential123" not in t for t in texts)
    assert the_plan().status == "invalid"


# ---- 4. storable rows ----------------------------------------------------------------
@pytest.mark.parametrize("field", ["sender", "recipient", "purpose"])
def test_a_rejection_with_nul_or_surrogate_is_still_audited(field):
    args = {"sender": "intruder", "recipient": "founder", "purpose": "chat"}
    args[field] = args[field] + "\x00\ud800"
    with Session(engine()) as db:
        with pytest.raises(chain.ChainOfCommandError):
            chain.send(db, args["sender"], args["recipient"], args["purpose"], "hi")
        db.rollback()
    with Session(engine()) as db:
        (audit,) = db.scalars(select(AuditLog).where(AuditLog.action == "message.rejected"))
        assert "\x00" not in f"{audit.actor}{audit.detail}"
        assert db.scalars(select(Event).where(Event.kind == "message.rejected")).one()


# ---- 1. plan class --------------------------------------------------------------------
def test_the_board_prompt_carries_the_plan_rows_class():
    tid = request_task()
    g, provs = scripted(plan=plan_json(), board=board_json())
    run_next(g, tid)
    with Session(engine()) as db:
        db.execute(update(Plan).values(data_class="secret"))
        db.commit()
        review = db.get(Task, the_plan().review_task_id)
        parts, _ = planning._board_parts(db, review)
    assert max(p.data_class for p in parts if p.kind == "task") == "secret"
    before = len(provs["claude_cli"].calls)  # the CEO drafts on claude_cli too (S19)
    run_next(g, the_plan().review_task_id)
    # the gateway refuses a secret part: the Board model never saw the plan
    assert len(provs["claude_cli"].calls) == before
    with Session(engine()) as db:
        board = select(ModelUsage).where(ModelUsage.role == "board-advisor")
        assert db.scalars(board).all() == []


# ---- 2. secret task titles ------------------------------------------------------------
def secret_task(db, status=None):
    t = tasks.create_task(
        db, title=SECRET, description="", assignee="ceo", actor="founder", data_class="secret"
    )
    db.commit()
    if status:
        t.status, t.status_reason = status, f"waiting on {SECRET}"
        tasks.emit(db, "task.status", "ceo", task_id=t.id, payload={"from": "ready", "to": status})
        db.commit()
    return t


def test_chat_context_never_lists_a_secret_title():
    with Session(engine()) as db:
        secret_task(db, "blocked")
        snap = chat.snapshot(db, datetime.now(UTC))
    text = "\n".join(snap.lines) + str(snap.by_key) + str(snap.digest)
    assert SECRET not in text and tasks.SECRET_TITLE in text


@pytest.mark.parametrize("status", [None, "blocked", "awaiting_approval"])
def test_briefing_never_quotes_a_secret_title(status):
    with Session(engine()) as db:
        secret_task(db, status)
        provs = fakes()
        b = briefing.build(db, datetime.now(UTC), "scheduler", gateway(provs))
        items = db.scalars(select(BriefingItem).where(BriefingItem.briefing_id == b.id)).all()
    shown = " ".join(i.text for i in items) + " ".join(
        c.prompt for p in provs.values() for c in p.calls
    )
    assert SECRET not in shown


def test_unknown_stored_class_counts_as_secret():
    with Session(engine()) as db:
        t = secret_task(db)
        t.data_class = "weird"
        assert tasks.shown_title(t) == tasks.SECRET_TITLE


# ---- 3b. r17: model-chosen field names never reach storage at all -------------------
@pytest.mark.parametrize("field", ["dbpass", "recovery_phrase", "backup_codes", "bindpw", "x"])
def test_only_schema_fields_of_a_reply_are_ever_kept(field):
    bad = plan_json(**{field: "abandon ability able about above absent"})
    assert planning.stored_reply(bad) == ""  # extra field: not a valid plan, nothing kept
    good = planning.stored_reply(plan_json())
    assert set(json.loads(good)) <= set(planning.PlanOut.model_fields)
    assert planning.stored_reply("```\nnot json dbpass=Hunter2!x\n```") == ""
    with pytest.raises(planning.MalformedPlan) as e:
        planning.parse_plan(bad)
    assert field not in str(e.value)  # not even the model-chosen NAME is kept
