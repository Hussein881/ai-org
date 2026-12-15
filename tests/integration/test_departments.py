"""S12: department/project registration flow and the skills registry gate."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Approval, AuditLog, Briefing, Department, Event, Role, RoleVersion
from app.db.session import engine
from app.org import briefing, departments, skills
from app.org.seed import seed_roles
from tests.integration.conftest import alembic
from tests.integration.test_api import _csrf

ROOT = Path(__file__).resolve().parents[2]


def fixture_dept(**kw):
    """The fixture department: no real department is added by this slice (D-038)."""
    body = {
        "slug": "fixture-lab",
        "name": "Fixture Lab",
        "purpose": "A test department that watches one fixture feed.",
        "roles": [
            {"name": "Lab Lead", "summary": "Runs the lab.", "responsibilities": ["Triage"]},
            {"name": "Lab Analyst", "summary": "Reads the feed."},
        ],
        "sources": ["https://example.org/feed.xml"],
        "schedule": "daily 07:00 UTC",
        "briefing_title": "Fixture lab",
        "budget_usd_month": 20,
        "backlog_ref": None,
    }
    body.update(kw)
    return body


@pytest.fixture
def org(client):
    with Session(engine()) as s:
        seed_roles(s, str(ROOT / "roles"))
    return client


def propose(c, h, **kw):
    return c.post("/api/departments", json=fixture_dept(**kw), headers=h)


def decide(c, h, approval_id, decision="approve", reason=""):
    return c.post(
        f"/api/approvals/{approval_id}/decision",
        json={"decision": decision, "reason": reason},
        headers=h,
    )


def role_slugs(c):
    return {r["slug"] for r in c.get("/api/roles").json()}


# ---------------- acceptance ----------------
def test_unapproved_department_has_no_org_node_and_cannot_run(org):
    h = _csrf(org)
    r = propose(org, h)
    assert r.status_code == 201, r.text
    dept = r.json()
    assert dept["status"] == "proposed" and dept["active"] is False
    assert dept["build_slice"] is None
    pending = [a for a in org.get("/api/approvals").json() if a["kind"] == "department"]
    assert len(pending) == 1 and pending[0]["department_id"] == dept["id"]
    assert pending[0]["plan"] is None
    # no org node and no work for a proposed department
    assert "fixture-lab-lab-lead" not in role_slugs(org)
    t = org.post("/api/tasks", json={"title": "x", "assignee": "fixture-lab-lab-lead"}, headers=h)
    assert t.status_code == 422
    with Session(engine()) as db, pytest.raises(departments.NotRunnable):
        departments.require_active(db, "fixture-lab")


def test_approval_adds_org_nodes_but_department_stays_inactive(org):
    h = _csrf(org)
    dept = propose(org, h).json()
    done = decide(org, h, dept["approval_id"])
    assert done.status_code == 200 and done.json()["status"] == "approved"
    roles = {r["slug"]: r for r in org.get("/api/roles").json()}
    lead, analyst = roles["fixture-lab-lab-lead"], roles["fixture-lab-lab-analyst"]
    assert lead["reports_to"] == "ceo" and lead["status"] == "inactive"
    assert analyst["reports_to"] == "fixture-lab-lab-lead"
    assert lead["department"] == "fixture-lab"
    got = org.get("/api/departments/fixture-lab").json()
    assert got["status"] == "approved" and got["active"] is False
    assert got["policy"]["enacted"] is False
    assert got["decided_by"] == "f@x.io"
    with Session(engine()) as db:
        card = db.scalar(
            select(RoleVersion.card)
            .join(Role, Role.id == RoleVersion.role_id)
            .where(Role.slug == "fixture-lab-lab-lead")
        )
        assert card["summary"] == "Runs the lab."
        actions = set(db.scalars(select(AuditLog.action)))
        assert {"department.proposed", "department.decided"} <= actions
    # registered but inactive: still no work, from the API or from code
    t = org.post("/api/tasks", json={"title": "x", "assignee": "fixture-lab-lab-lead"}, headers=h)
    assert t.status_code == 422 and "not active" in t.json()["detail"]
    with Session(engine()) as db, pytest.raises(departments.NotRunnable):
        departments.require_active(db, "fixture-lab")


def test_built_in_roles_still_take_work(org):
    h = _csrf(org)
    propose(org, h)
    assert (
        org.post("/api/tasks", json={"title": "x", "assignee": "ceo"}, headers=h).status_code == 201
    )


def test_an_active_department_passes_the_guard(org):
    h = _csrf(org)
    dept = propose(org, h).json()
    decide(org, h, dept["approval_id"])
    with Session(engine()) as db:
        d = db.scalar(select(Department).where(Department.slug == "fixture-lab"))
        d.active = True  # what the department's own build slice will do
        db.commit()
        departments.ensure_runnable(db, "fixture-lab-lab-lead")
        assert departments.require_active(db, "fixture-lab").slug == "fixture-lab"


def test_active_requires_approved_in_the_database(org):
    h = _csrf(org)
    propose(org, h)
    with Session(engine()) as db:
        d = db.scalar(select(Department).where(Department.slug == "fixture-lab"))
        d.active = True
        with pytest.raises(Exception, match="department_active_approved"):
            db.commit()


def test_rejection_needs_a_reason_and_creates_nothing(org):
    h = _csrf(org)
    dept = propose(org, h).json()
    assert decide(org, h, dept["approval_id"], "reject").status_code == 422
    r = decide(org, h, dept["approval_id"], "reject", "not now")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert org.get("/api/departments/fixture-lab").json()["status"] == "rejected"
    assert "fixture-lab-lab-lead" not in role_slugs(org)
    assert decide(org, h, dept["approval_id"]).status_code == 409  # already decided


def test_decision_needs_csrf_and_a_session(org):
    assert org.get("/api/departments").status_code == 401
    h = _csrf(org)
    dept = propose(org, h).json()
    assert (
        org.post(
            f"/api/approvals/{dept['approval_id']}/decision", json={"decision": "approve"}
        ).status_code
        == 403
    )
    assert org.post("/api/departments", json=fixture_dept(slug="other-lab")).status_code == 403


def test_build_slice_is_ready_to_paste(org):
    h = _csrf(org)
    dept = propose(org, h, backlog_ref="P2").json()
    decide(org, h, dept["approval_id"])
    text = org.get("/api/departments/fixture-lab").json()["build_slice"]
    assert text.startswith("### <ID>: Fixture Lab pipeline `[ ]`")
    assert "https://example.org/feed.xml" in text and "daily 07:00 UTC" in text
    assert "ceo→fixture-lab-lab-lead (work)" in text
    assert "backlog entry P2" in text and "$20/month" in text
    assert "**Acceptance:**" in text and "**What you'll see:**" in text


# ---------------- briefing section ----------------
def _briefing(db, created):
    b = Briefing(
        day=created.date(),
        trigger="manual",
        window_start=created,
        window_end=created,
        status="ready",
        qa={},
    )
    b.created_at = created
    db.add(b)
    db.commit()
    return b.id


def test_registered_briefing_section_is_empty_until_the_department_has_output(org):
    h = _csrf(org)
    with Session(engine()) as db:
        before = _briefing(db, datetime(2020, 1, 1, tzinfo=UTC))
        mid = _briefing(db, datetime.now(UTC))
    proposed = propose(org, h).json()
    assert not [
        s for s in org.get(f"/api/briefings/{mid}").json()["sections"] if s["key"] == "fixture_lab"
    ]  # a proposal registers nothing
    decide(org, h, proposed["approval_id"])
    with Session(engine()) as db:
        after = _briefing(db, datetime.now(UTC))
    sec = {s["key"]: s for s in org.get(f"/api/briefings/{after}").json()["sections"]}
    assert sec["fixture_lab"]["title"] == "Fixture lab" and sec["fixture_lab"]["items"] == []
    # an older briefing does not grow the section
    assert "fixture_lab" not in {
        s["key"] for s in org.get(f"/api/briefings/{before}").json()["sections"]
    }


# ---------------- validation ----------------
@pytest.mark.parametrize(
    "patch",
    [
        {"slug": "Bad Name"},
        {"slug": "a"},
        {"slug": "x--y"},
        {"sources": ["http://example.org/feed"]},
        {"sources": ["https://10.0.0.5/feed"]},
        {"sources": ["https://localhost/feed"]},
        {"sources": ["https://user:pw@example.org/feed"]},
        {"sources": ["ftp://example.org/x"]},
        {"schedule": "every minute"},
        {"budget_usd_month": -1},
        {"budget_usd_month": 5000},
        {"roles": []},
        {"roles": [{"name": "A", "summary": "short one here"}]},
        {"backlog_ref": "news"},
        {"purpose": "too short"},
        {"purpose": "Use key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 to fetch"},
        {"unknown_field": 1},
    ],
)
def test_bad_proposals_are_refused_and_store_nothing(org, patch):
    h = _csrf(org)
    assert propose(org, h, **patch).status_code == 422
    assert org.get("/api/departments").json() == []


def test_duplicate_names_and_clashes_are_refused(org):
    h = _csrf(org)
    assert propose(org, h).status_code == 201
    assert propose(org, h).status_code == 422  # same name
    two_same = [{"name": "Lead", "summary": "Runs it."}, {"name": "lead", "summary": "Also."}]
    assert propose(org, h, slug="dup-roles", roles=two_same).status_code == 422
    core = next(s.key for s in briefing.sections())
    assert propose(org, h, slug=core).status_code == 422  # a core briefing section
    assert len(org.get("/api/departments").json()) == 1


def test_role_slug_may_not_take_an_existing_role(org):
    h = _csrf(org)
    with Session(engine()) as db:
        db.add(Role(slug="clash-boss", name="x", department="x", reports_to="ceo"))
        db.commit()
    r = propose(org, h, slug="clash", roles=[{"name": "Boss", "summary": "Runs the clash."}])
    assert r.status_code == 422 and "already exists" in r.json()["detail"]


def test_a_role_created_after_the_proposal_blocks_approval(org):
    h = _csrf(org)
    dept = propose(org, h).json()
    with Session(engine()) as db:
        db.add(Role(slug="fixture-lab-lab-lead", name="x", department="x", reports_to="ceo"))
        db.commit()
    r = decide(org, h, dept["approval_id"])
    assert r.status_code == 422
    with Session(engine()) as db:
        assert db.get(Approval, dept["approval_id"]).status == "pending"
        assert db.scalar(select(Department.status)) == "proposed"


def test_events_do_not_carry_the_purpose(org):
    h = _csrf(org)
    propose(org, h)
    with Session(engine()) as db:
        ev = list(db.scalars(select(Event).where(Event.kind == "department.proposed")))
        assert ev and "watches one fixture feed" not in str(ev[0].payload)


# ---------------- skills registry ----------------
REG = """\
plugins:
  K1: frontend-design
skills:
  - {id: K9, name: good-skill, repo: a/b, commit: %s, installed: 2026-11-24, note: ok}
  - {id: K9, name: unreviewed-skill, repo: a/b, commit: %s, installed: 2026-11-24, note: ok}
  - {id: K9, name: rejected-skill, repo: a/b, commit: %s, installed: 2026-11-24, note: ok}
  - {id: K9, name: unpinned-skill, repo: a/b, commit: main, installed: 2026-11-24, note: ok}
  - {id: K9, name: missing-skill, repo: a/b, commit: %s, installed: 2026-11-24, note: ok}
reviews:
  good-skill: approved
  rejected-skill: rejected
  unpinned-skill: approved
  missing-skill: approved
""" % (("a" * 40,) * 3 + ("b" * 40,))


@pytest.fixture
def reg(tmp_path):
    path = tmp_path / "registry.yaml"
    path.write_text(REG)
    skills_dir = tmp_path / "skills"
    for n in ("good-skill", "unreviewed-skill", "rejected-skill", "unpinned-skill"):
        (skills_dir / n).mkdir(parents=True)
        (skills_dir / n / "SKILL.md").write_text(f"# {n}\n")
    return path, skills_dir


def test_only_an_approved_pinned_installed_skill_loads(reg):
    path, d = reg
    assert skills.load_skill(path, d, "good-skill") == "# good-skill\n"
    for name, why in [
        ("unreviewed-skill", "unreviewed"),
        ("rejected-skill", "rejected"),
        ("unpinned-skill", "pinned"),
        ("missing-skill", "not installed"),
        ("no-such-skill", "unknown"),
    ]:
        with pytest.raises(skills.SkillRefused, match=why):
            skills.load_skill(path, d, name)


@pytest.mark.parametrize("name", ["../good-skill", "good-skill/../x", "/etc/passwd", "", "A b"])
def test_skill_names_cannot_escape_the_skills_dir(reg, name):
    path, d = reg
    with pytest.raises(skills.SkillRefused):
        skills.load_skill(path, d, name)


def test_the_real_registry_is_fully_reviewed_and_pinned():
    rows = skills.entries(ROOT / "skills" / "registry.yaml")
    assert len([e for e in rows if e.kind == "skill"]) >= 20
    for e in rows:
        assert e.review == skills.APPROVED, e.name
        if e.kind == "skill":
            assert len(e.commit) == 40, e.name
            assert skills.get(ROOT / "skills" / "registry.yaml", e.name).name == e.name


def test_skills_page_data_marks_unapproved_as_not_loadable(org, monkeypatch, reg):
    path, _ = reg
    monkeypatch.setenv("AIORG_SKILLS_REGISTRY_PATH", str(path))
    assert org.get("/api/skills").status_code == 401
    _csrf(org)
    rows = {r["name"]: r for r in org.get("/api/skills").json()}
    assert rows["good-skill"]["loadable"] is True
    assert rows["unreviewed-skill"]["review"] == "unreviewed"
    assert rows["unreviewed-skill"]["loadable"] is False
    assert rows["unpinned-skill"]["loadable"] is False
    assert rows["frontend-design"]["kind"] == "plugin"


# ---------------- migration 0010 ----------------
def test_0010_round_trips_when_empty_and_keeps_roles(org):
    alembic("downgrade", "0009")
    alembic("upgrade", "head")
    with Session(engine()) as db:
        assert db.scalar(select(Role.id).where(Role.slug == "ceo")) is not None
        assert db.scalars(select(Department)).all() == []


# ---------------- review round 1 repairs ----------------
@pytest.fixture
def db(org):
    with Session(engine()) as s:
        yield s


def test_chat_ask_of_an_inactive_department_role_creates_nothing_and_says_why(org, db):
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Task
    from app.gateway.router import Gateway
    from app.gateway.types import utcnow
    from tests.integration.test_briefing import fakes
    from tests.integration.test_chat import say
    from tests.integration.test_gateway_router import make_policy

    h = _csrf(org)
    decide(org, h, propose(org, h).json()["approval_id"])
    gw = Gateway(sessionmaker(engine()), make_policy(), fakes(), utcnow, lambda: False)
    _, reply = say(db, gw, "ask Lab Lead to triage the feed")
    assert "can't take work yet" in reply.text and "Nothing was created" in reply.text
    assert db.scalar(select(Task)) is None


def test_department_text_is_founder_private_everywhere_it_is_stored(org, db):
    h = _csrf(org)
    decide(org, h, propose(org, h).json()["approval_id"])
    assert {a.data_class for a in db.scalars(select(Approval))} == {"founder_private"}
    assert {d.data_class for d in db.scalars(select(Department))} == {"founder_private"}
    cards = select(RoleVersion).where(RoleVersion.actor.like("department:%"))
    assert {v.data_class for v in db.scalars(cards)} == {"founder_private"}


def test_a_rejected_name_says_so_and_a_built_in_department_name_is_refused(org):
    h = _csrf(org)
    d = propose(org, h).json()
    decide(org, h, d["approval_id"], "reject", "no")
    again = propose(org, h)
    assert again.status_code == 422 and "rejected department" in again.json()["detail"]
    builtin = propose(org, h, slug="engineering")
    assert builtin.status_code == 422 and "already a department name" in builtin.json()["detail"]


def test_plugins_need_a_review_entry_and_a_malformed_registry_is_a_503(org, tmp_path, monkeypatch):
    reg_file = tmp_path / "r.yaml"
    reg_file.write_text("plugins:\n  K1: new-plugin\nskills: []\nreviews: {}\n")
    monkeypatch.setenv("AIORG_SKILLS_REGISTRY_PATH", str(reg_file))
    _csrf(org)
    rows = org.get("/api/skills").json()
    assert rows[0]["name"] == "new-plugin" and rows[0]["review"] == "unreviewed"
    assert rows[0]["loadable"] is False
    reg_file.write_text("skills:\n  - just-a-string\n")
    assert org.get("/api/skills").status_code == 503
