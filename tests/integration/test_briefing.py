"""S05: constitution, scheduled briefing, alerts/outbox/Notion. Providers and Notion are faked."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core import tasks
from app.db.models import (
    Alert,
    Briefing,
    BriefingItem,
    ConstitutionVersion,
    Event,
    ModelUsage,
    Outbox,
    Role,
)
from app.db.session import engine
from app.gateway.providers.fake import FakeProvider
from app.gateway.router import Gateway
from app.gateway.types import DataClassRefused, PromptPart
from app.org import alerts, briefing, constitution, delivery, notify
from app.org.channels import ChannelError, NotionInbox
from app.org.seed import seed_roles
from tests.integration.test_gateway_router import make_policy

ROOT = Path(__file__).resolve().parents[2]
DAY1 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


@pytest.fixture
def db(db_url):
    with Session(engine()) as s:
        seed_roles(s, str(ROOT / "roles"))
        yield s


def gateway(provs: dict[str, FakeProvider]) -> Gateway:
    return Gateway(sessionmaker(engine()), make_policy(), provs, lambda: DAY1, lambda: False)


def fakes() -> dict[str, FakeProvider]:
    names = ("fake", "claude_cli", "codex_cli", "anthropic_api", "gemini_api", "openrouter_free")
    return {n: FakeProvider(n) for n in names}


# ---------------- constitution ----------------
def test_constitution_file_import_is_versioned(db, tmp_path):
    f = tmp_path / "c.md"
    f.write_text("## Who I am\nv1\n")
    assert constitution.load_file(db, f).version == 1
    assert constitution.load_file(db, f).version == 1  # unchanged file: no new version
    constitution.save(db, "## Who I am\nedited in Settings\n", "f@x.io")
    assert constitution.load_file(db, f).version == 2  # file unchanged: Settings edit stays
    f.write_text("## Who I am\nv3\n")
    row = constitution.load_file(db, f)
    assert (row.version, row.source) == (3, "file")
    with pytest.raises(constitution.ConstitutionError):
        constitution.save(db, "x" * 13000, "f@x.io")  # over 4,000 tokens
    assert [v.version for v in constitution.versions(db)] == [3, 2, 1]


def test_shipped_constitution_fits(db):
    row = constitution.load_file(db, ROOT / "constitution/founder.md")
    assert row is not None and row.data_class == "founder_private"


def test_constitution_prefixes_every_prompt(db):
    constitution.save(db, "## Who I am\nCONSTITUTION-MARKER\n", "f@x.io")
    provs = fakes()
    gateway(provs).complete("chief-of-staff", None, [PromptPart("task", "hi")], None, "public")
    sent = provs["claude_cli"].calls[0].prompt
    assert sent.startswith("## constitution\n## Who I am\nCONSTITUTION-MARKER")
    assert sent.index("CONSTITUTION-MARKER") < sent.index("## task")


def test_founder_private_never_reaches_free_tier(db):
    """The constitution is founder_private: free-tier routes are refused (checked in the ledger)."""
    constitution.save(db, "## Who I am\nprivate\n", "f@x.io")
    provs = fakes()

    def free_only(d):
        d["routes"]["scout-only"] = ["gemini_api:flash", "openrouter_free:free"]
        d["routes"]["mixed"] = ["gemini_api:flash", "anthropic_api:claude-haiku-5-5"]

    gw = Gateway(sessionmaker(engine()), make_policy(free_only), provs, lambda: DAY1)
    with pytest.raises(DataClassRefused):
        gw.complete("scout-only", None, [PromptPart("task", "public news")], None, "public")
    res = gw.complete("mixed", None, [PromptPart("task", "public news")], None, "public")
    assert res.provider == "anthropic_api"
    used = db.scalars(select(ModelUsage.provider)).all()
    assert "gemini_api" not in used and "openrouter_free" not in used
    assert provs["gemini_api"].calls == [] and provs["openrouter_free"].calls == []


# ---------------- briefing ----------------
def _task(db, title: str, status: str | None = None) -> str:
    t = tasks.create_task(db, title=title, description="", assignee="ceo", actor="founder")
    db.commit()
    if status:
        t.status = status
        tasks.emit(db, "task.status", "ceo", task_id=t.id, payload={"from": "ready", "to": status})
        db.commit()
    return t.id


def test_scheduler_writes_one_briefing_per_morning(db):
    notify.put(db, notify.NotifySettings(briefing_time="06:30", timezone="UTC"), "f@x.io")
    assert briefing.tick(db, DAY1, None) is None  # 06:00: not yet
    b1 = briefing.tick(db, DAY1 + timedelta(minutes=30), None)
    assert b1 is not None and b1.trigger == "scheduler" and b1.day.isoformat() == "2026-12-01"
    assert briefing.tick(db, DAY1 + timedelta(minutes=31), None) is None  # already written today
    b2 = briefing.tick(db, DAY1 + timedelta(days=1, minutes=45), None)  # catches up late
    assert b2 is not None and b2.day.isoformat() == "2026-12-02"
    assert b2.window_start == b1.window_end  # covers exactly the time since the last one
    scheduled = db.scalars(select(Briefing).where(Briefing.trigger == "scheduler")).all()
    assert len(scheduled) == 2


def test_briefing_timezone_is_respected(db):
    notify.put(db, notify.NotifySettings(briefing_time="06:30", timezone="Asia/Dubai"), "f@x.io")
    assert briefing.due(db, datetime(2026, 12, 1, 2, 29, tzinfo=UTC)) is False  # 06:29 Dubai
    assert briefing.due(db, datetime(2026, 12, 1, 2, 30, tzinfo=UTC)) is True


def test_every_item_links_to_evidence(db):
    _task(db, "Ship the report", "completed")
    stuck = _task(db, "Fix the scraper", "blocked")
    _task(db, "Approve budget", "awaiting_approval")
    db.add(
        ModelUsage(provider="claude_cli", model="sonnet", role="ceo", pricing_basis="subscription")
    )
    db.commit()
    b = briefing.build(db, datetime.now(UTC) + timedelta(seconds=1), "manual")
    assert b is not None and b.status == "written" and b.qa["passed"], b.qa
    items = db.scalars(select(BriefingItem).where(BriefingItem.briefing_id == b.id)).all()
    by_section = {i.section for i in items}
    assert {"decisions", "exceptions", "progress", "blocked", "quota"} <= by_section
    keys = [(i.evidence_kind, i.evidence_id) for i in items]
    assert len(keys) == len(set(keys))  # no duplicates
    for i in items:
        assert db.get(briefing.EVIDENCE[i.evidence_kind], i.evidence_id) is not None
        assert b.window_start <= i.occurred_at <= b.window_end
    assert any(i.evidence_id == stuck and i.section == "blocked" for i in items)
    alert = db.scalar(select(Alert).where(Alert.kind == "briefing"))
    assert alert is not None and alert.action_needed and alert.link == f"/briefings/{b.id}"


def test_registered_fixture_section_appears(db):
    ev = Event(kind="fixture.thing", actor="test", payload={})
    db.add(ev)
    db.commit()

    @briefing.register("fixture", "Fixture project", 100)
    def _fixture(s, w):
        return [briefing.Item("Fixture item", "event", ev.id, ev.created_at)]

    try:
        b = briefing.build(db, datetime.now(UTC) + timedelta(seconds=1), "manual")
        items = db.scalars(select(BriefingItem).where(BriefingItem.briefing_id == b.id)).all()
        assert [(i.section, i.text) for i in items if i.section == "fixture"] == [
            ("fixture", "Fixture item")
        ]
        assert b.qa["passed"]
    finally:
        briefing.unregister("fixture")


def test_qa_flags_items_without_evidence_or_outside_window(db):
    @briefing.register("bad", "Bad section", 100)
    def _bad(s, w):
        return [
            briefing.Item("ghost", "task", "no-such-id", w.end),
            briefing.Item("old", "task", "no-such-2", w.start - timedelta(days=3)),
        ]

    try:
        b = briefing.build(db, datetime.now(UTC), "manual")
        assert b.status == "qa_failed"
        problems = " ".join(b.qa["problems"])
        assert "missing evidence task:no-such-id" in problems and "outside the window" in problems
        assert db.scalar(select(Alert.severity).where(Alert.kind == "briefing")) == "warning"
    finally:
        briefing.unregister("bad")


def test_broken_section_does_not_lose_the_briefing(db):
    @briefing.register("boom", "Boom", 100)
    def _boom(s, w):
        raise RuntimeError("section bug")

    try:
        b = briefing.build(db, datetime.now(UTC), "manual")
        assert b is not None and b.qa["overflow"]["boom"] == -1
    finally:
        briefing.unregister("boom")


def test_chief_of_staff_card_lights_up_and_summary_is_written(db):
    constitution.save(db, "## Who I am\nfounder\n", "f@x.io")
    provs = fakes()
    b = briefing.build(db, datetime.now(UTC), "scheduler", gateway(provs))
    assert b.summary and b.summary.startswith("fake:") and b.summary_usage_id
    assert "## constitution" in provs["claude_cli"].calls[0].prompt
    states = [
        e.payload["status"]
        for e in db.scalars(select(Event).where(Event.kind == "role.status").order_by(Event.seq))
        if e.payload.get("slug") == "chief-of-staff"
    ]
    assert states == ["working", "idle"]
    assert db.scalar(select(Role.status).where(Role.slug == "chief-of-staff")) == "idle"


def test_summary_failure_does_not_block_briefing(db):
    provs = fakes()
    for p in provs.values():
        p.is_available = False
    b = briefing.build(db, datetime.now(UTC), "scheduler", gateway(provs))
    assert b is not None and b.summary is None and "summary skipped" in b.qa["summary_note"]


# ---------------- alerts, outbox, Notion ----------------
class Recorder:
    def __init__(self, fail: str | None = None) -> None:
        self.fail, self.sent, self.retries = fail, [], []

    def write(self, alert, base_url, retry):
        self.retries.append(retry)
        if self.fail:
            raise ChannelError(self.fail)
        self.sent.append(alert.id)
        return f"page-{alert.id[:8]}"


def _alert(db, **kw) -> Alert:
    args = {
        "kind": "test",
        "severity": "info",
        "title": "t",
        "link": "/alerts",
        "evidence_kind": "alert",
        "evidence_id": "x",
        "ntfy": False,
    }
    args.update(kw)
    a = alerts.raise_alert(db, **args)
    db.commit()
    return a


def _no_quiet(db):
    notify.put(db, notify.NotifySettings(quiet_enabled=False), "f@x.io")


def test_notion_outage_does_not_block_and_escalates_after_an_hour(db):
    _no_quiet(db)
    b = briefing.build(db, DAY1, "manual")  # writes the briefing alert + outbox row
    assert b is not None
    down = Recorder(fail="http_503")
    now = datetime.now(UTC)
    r = delivery.deliver_due(db, now, {"notion": down}, "")
    assert (r.sent, r.failed) == (0, 1)
    row = db.scalar(select(Outbox))
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "http_503"
    assert row.next_attempt_at == now + timedelta(seconds=60)
    later = now + timedelta(hours=1, minutes=5)
    delivery.deliver_due(db, later, {"notion": down}, "")
    crit = db.scalar(select(Alert).where(Alert.kind == "notion.unreachable"))
    assert crit is not None and crit.severity == "critical"
    delivery.deliver_due(db, later + timedelta(hours=2), {"notion": down}, "")
    assert len(db.scalars(select(Alert).where(Alert.kind == "notion.unreachable")).all()) == 1
    up = Recorder()
    delivery.deliver_due(db, later + timedelta(hours=3), {"notion": up}, "")
    assert db.scalar(select(Outbox).where(Outbox.alert_id == row.alert_id)).status == "sent"
    assert up.retries[0] is True  # a retry first looks for a page written earlier


def test_quiet_hours_defer_but_critical_bypasses(db):
    notify.put(db, notify.NotifySettings(quiet_start="22:00", quiet_end="06:30"), "f@x.io")
    info = _alert(db, title="info")
    crit = _alert(db, title="crit", severity="critical", ntfy=True)
    night = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)
    rec, phone = Recorder(), Recorder()
    delivery.deliver_due(db, night, {"notion": rec, "ntfy": phone}, "")
    assert rec.sent == [crit.id] and phone.sent == [crit.id]
    deferred = db.scalar(select(Outbox).where(Outbox.alert_id == info.id))
    assert deferred.status == "pending"
    assert deferred.next_attempt_at == datetime(2026, 12, 2, 6, 30, tzinfo=UTC)


def test_unconfigured_channel_waits(db):
    _no_quiet(db)
    _alert(db)
    r = delivery.deliver_due(db, datetime.now(UTC), {"notion": None}, "")
    assert r.deferred == 1 and db.scalar(select(Outbox.last_error)) == "not_configured"


def test_dedupe_key_and_redaction(db):
    a = _alert(db, dedupe_key="k1", body="token sk-ant-api03-" + "A" * 40)
    assert _alert(db, dedupe_key="k1") is None
    assert "sk-ant-api03-AAAA" not in a.body


def notion_mock(people=1, existing=None):
    calls: list[tuple[str, str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else {}
        calls.append((req.method, req.url.path, body))
        assert req.headers["Authorization"] == "Bearer tok"
        if req.method == "GET" and req.url.path.endswith("/databases/db1"):
            return httpx.Response(200, json={"properties": {"Title": {"type": "title"}}})
        if req.url.path.endswith("/users"):
            users = [{"id": f"u{i}", "type": "person"} for i in range(people)]
            return httpx.Response(200, json={"results": [*users, {"id": "b", "type": "bot"}]})
        if req.url.path.endswith("/query"):
            return httpx.Response(200, json={"results": [{"id": existing}] if existing else []})
        if req.url.path.endswith("/pages"):
            return httpx.Response(200, json={"id": "page-1"})
        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_notion_inbox_creates_properties_and_mentions_founder(db):
    a = _alert(db, title="Approve X", action_needed=True)
    client, calls = notion_mock()
    inbox = NotionInbox("tok", "db1", http=client)
    assert inbox.write(a, "https://org.tail.ts.net", retry=False) == "page-1"
    patch = next(b for m, _, b in calls if m == "PATCH")
    assert set(patch["properties"]) == {"Type", "Severity", "Status", "Role", "Link", "Record"}
    page = next(b for m, p, b in calls if p.endswith("/pages"))
    assert page["properties"]["Title"]["title"][0]["text"]["content"] == "Approve X"
    assert page["properties"]["Link"]["url"] == "https://org.tail.ts.net/alerts"
    rich = page["children"][0]["paragraph"]["rich_text"]
    assert rich[0]["mention"]["user"]["id"] == "u0"
    # retry finds the page an earlier attempt wrote instead of writing a duplicate
    client2, calls2 = notion_mock(existing="page-old")
    inbox2 = NotionInbox("tok", "db1", "u-set", http=client2)
    assert inbox2.write(a, "", retry=True) == "page-old"
    assert not any(p.endswith("/pages") for _, p, _ in calls2)


def test_notion_errors_are_short_codes(db):
    a = _alert(db)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="x")))
    with pytest.raises(ChannelError) as e:
        NotionInbox("tok", "db1", http=client).write(a, "", retry=False)
    assert e.value.kind == "http_401"


# ---------------- API ----------------
def test_api_constitution_settings_briefings_alerts(client):
    me = client.post(
        "/api/auth/login",
        json={"email": "f@x.io", "password": "pw-correct"},
        headers={"X-Requested-With": "aiorg"},
    ).json()
    h = {"X-CSRF-Token": me["csrf_token"]}
    c = client.get("/api/constitution").json()  # loaded from the file at startup
    assert c["version"] == 1 and c["source"] == "file"
    assert client.put("/api/constitution", json={"text": "## Who I am\nnew"}).status_code == 403
    r = client.put("/api/constitution", json={"text": "## Who I am\nnew"}, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["actor"] == "f@x.io"
    assert [v["version"] for v in client.get("/api/constitution/versions").json()] == [2, 1]
    assert client.get("/api/constitution/versions/1").json()["source"] == "file"
    bad = client.put("/api/settings/notify", json={"briefing_time": "25:99"}, headers=h)
    assert bad.status_code == 422
    ok = client.put(
        "/api/settings/notify",
        json={"briefing_time": "07:15", "timezone": "Europe/Berlin"},
        headers=h,
    )
    assert ok.json()["briefing_time"] == "07:15"
    b = client.post("/api/briefings", headers=h).json()
    detail = client.get(f"/api/briefings/{b['id']}").json()
    assert detail["trigger"] == "manual" and detail["qa_problems"] == []
    assert client.get("/api/briefings").json()[0]["id"] == b["id"]
    t = client.post("/api/alerts/test", headers=h).json()
    listing = client.get("/api/alerts").json()
    assert listing["unread"] == 2 and listing["items"][0]["id"] == t["id"]
    assert listing["items"][0]["delivery"]["notion"].startswith("pending")
    ev = client.get(f"/api/evidence/alert/{t['id']}").json()
    assert ev["fields"]["kind"] == "test"
    assert client.get("/api/evidence/users/x").status_code == 404
    assert client.post("/api/alerts/read", json={"ids": [t["id"]]}, headers=h).status_code == 204
    assert client.get("/api/alerts").json()["unread"] == 1
    client.post("/api/alerts/read", json={}, headers=h)
    assert client.get("/api/alerts").json()["unread"] == 0


def test_constitution_row_is_founder_private(db):
    constitution.save(db, "x", "f@x.io")
    assert db.scalar(select(ConstitutionVersion.data_class)) == "founder_private"
