"""S24: the org chart's chat bubble reads the conversation between two roles: login required,
both directions, oldest first, bodies redacted, secret tasks hidden, limit capped."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models import Message, Plan, Task
from app.db.session import engine
from tests.integration.test_api import login

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def _msg(db, sender, recipient, body, minutes, **kw):
    db.add(
        Message(
            sender=sender,
            recipient=recipient,
            purpose="plan",
            body=body,
            created_at=T0 + timedelta(minutes=minutes),
            **kw,
        )
    )


def test_thread_needs_a_session(client):
    assert client.get("/api/messages/thread", params={"a": "ceo", "b": "qa"}).status_code == 401


def test_thread_is_both_ways_oldest_first_redacted_and_hides_secret_tasks(client):
    with Session(engine()) as db:
        secret = Task(
            title="s",
            description="",
            assignee="ceo",
            actor="founder",
            status="queued",
            data_class="secret",
        )
        db.add(secret)
        db.flush()
        _msg(db, "ceo", "chief-of-staff", "Here is the plan", 1)
        _msg(db, "chief-of-staff", "ceo", "Cut step 3. token=sk-ant-api03-" + "x" * 40, 2)
        _msg(db, "ceo", "chief-of-staff", "the secret part", 3, task_id=secret.id)
        _msg(db, "ceo", "qa", "not in this pair", 4)
        db.commit()
    assert login(client).status_code == 200
    r = client.get("/api/messages/thread", params={"a": "chief-of-staff", "b": "ceo"})
    assert r.status_code == 200
    rows = r.json()
    assert [m["sender"] for m in rows] == ["ceo", "chief-of-staff", "ceo"]
    assert rows[0]["body"] == "Here is the plan"
    assert "sk-ant" not in rows[1]["body"] and "REDACTED" in rows[1]["body"]
    assert rows[2]["hidden"] is True and "secret part" not in rows[2]["body"]


def test_thread_limit_is_capped_and_keeps_the_latest(client):
    with Session(engine()) as db:
        for i in range(40):
            _msg(db, "ceo", "qa", f"m{i}", i)
        db.commit()
    assert login(client).status_code == 200
    assert (
        client.get("/api/messages/thread", params={"a": "ceo", "b": "qa", "limit": 31}).status_code
        == 422
    )
    rows = client.get("/api/messages/thread", params={"a": "ceo", "b": "qa", "limit": 5}).json()
    assert [m["body"] for m in rows] == ["m35", "m36", "m37", "m38", "m39"]


def test_plan_only_message_of_a_secret_request_is_hidden(client):
    """Class: secrecy follows every link a message has (task, or plan -> its request task)."""
    with Session(engine()) as db:
        req = Task(
            title="s",
            description="",
            assignee="ceo",
            actor="founder",
            status="queued",
            data_class="secret",
        )
        db.add(req)
        db.flush()
        plan = Plan(request_task_id=req.id, status="in_review")
        db.add(plan)
        db.flush()
        _msg(db, "board-advisor", "founder", "rationale about the SECRETPLAN", 1, plan_id=plan.id)
        _msg(db, "board-advisor", "founder", "an ordinary note", 2)
        db.commit()
    assert login(client).status_code == 200
    rows = client.get("/api/messages/thread", params={"a": "founder", "b": "board-advisor"}).json()
    assert [r["hidden"] for r in rows] == [True, False]
    assert all("SECRETPLAN" not in r["body"] for r in rows)


def test_a_message_linked_to_a_missing_task_or_plan_is_hidden(client):
    """Class: fail closed. A dangling task_id or plan_id hides the body."""
    with Session(engine()) as db:
        db.execute(
            text("SET session_replication_role = replica")
        )  # allow dangling ids for the test
        _msg(db, "ceo", "qa", "orphan task body", 1, task_id="00000000-0000-0000-0000-00000000dead")
        _msg(db, "ceo", "qa", "orphan plan body", 2, plan_id="00000000-0000-0000-0000-00000000beef")
        _msg(db, "ceo", "qa", "plain body", 3)
        db.commit()
    assert login(client).status_code == 200
    rows = client.get("/api/messages/thread", params={"a": "ceo", "b": "qa"}).json()
    assert [r["hidden"] for r in rows] == [True, True, False]
    assert rows[2]["body"] == "plain body"
