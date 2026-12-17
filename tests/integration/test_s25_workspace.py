"""S25: the org chart's role panel. GET /api/roles/{slug}/workspace shows a role's recent work and
outputs, the plans it wrote / reviewed / judged with the Chief of Staff's feedback counts, the files
it created or edited, the code changes behind its tasks and its messages. Login required; text
redacted; a secret task (or a dangling link) shows none of its text, files or diff."""

from sqlalchemy.orm import Session

from app.api.workspace import diff_files
from app.core.tasks import SECRET_TITLE
from app.db.models import Deliberation, Event, Message, Plan, QaReview, Run, Task
from app.db.session import engine
from tests.integration.test_api import login

KEY = "sk-ant-api03-" + "x" * 40
DIFF = (
    "diff --git a/site/index.html b/site/index.html\n"
    "--- a/site/index.html\n+++ b/site/index.html\n"
    "@@ -1,2 +1,3 @@\n-<h1>old</h1>\n+<h1>new</h1>\n+<p>key " + KEY + "</p>\n"
    "diff --git a/site/app.css b/site/app.css\nnew file mode 100644\n"
    "--- /dev/null\n+++ b/site/app.css\n@@ -0,0 +1 @@\n+body{}\n"
)


def _task(db, title, assignee, *, secret=False, **kw):
    t = Task(
        title=title,
        description="",
        assignee=assignee,
        actor=kw.pop("actor", "engineering-director"),
        status=kw.pop("status", "done"),
        data_class="secret" if secret else "public",
        **kw,
    )
    db.add(t)
    db.flush()
    return t


def _step(db, task_id, role, *steps):
    db.add(
        Event(
            kind="run.step",
            actor="worker",
            task_id=task_id,
            payload={
                "role": role,
                "steps": [dict(zip(("tool", "target", "ok"), s, strict=True)) for s in steps],
            },
        )
    )
    db.flush()


def _qa(db, task, diff):
    run = Run(task_id=task.id, status="succeeded", result={"verdict": "pass", "result": "merged"})
    db.add(run)
    db.flush()
    db.add(
        QaReview(
            task_id=task.id,
            run_id=run.id,
            round=1,
            verdict="pass",
            branch="org/x",
            tests_passed=True,
            reviewer="test",
            diff=diff,
            commit_sha="abc12345",
        )
    )
    db.flush()


def test_workspace_needs_a_session_and_a_known_role(client):
    assert client.get("/api/roles/ceo/workspace").status_code == 401
    assert login(client).status_code == 200
    assert client.get("/api/roles/nobody/workspace").status_code == 404


def test_ceo_sees_its_plans_with_the_chief_of_staffs_feedback_and_secret_plans_hidden(client):
    with Session(engine(), expire_on_commit=False) as db:
        req = _task(db, "Build the demo site", "ceo", actor="founder", kind="plan_request")
        p = Plan(
            request_task_id=req.id,
            status="approved",
            summary="One page site. " + KEY,
            body={"tasks": [{"title": "Write the page", "assignee": "engineering-director"}]},
            risk="low",
            board_verdict="agree",
            board_rationale="Fine",
            approval_mode="headless",
        )
        db.add(p)
        db.flush()
        db.add(
            Deliberation(
                request_task_id=req.id,
                plan_id=p.id,
                status="reviewed",
                rounds=1,
                changed=True,
                cos_vendor="codex",
                critique=[{"round": 1, "point": 1}, {"round": 1, "point": 2}],
                marks=[{"point": 1, "mark": "accepted"}, {"point": 2, "mark": "rejected"}],
            )
        )
        sreq = _task(db, "secret plan title", "ceo", secret=True, kind="plan_request")
        db.add(Plan(request_task_id=sreq.id, status="approved", summary="secret words", body={}))
        db.commit()
    assert login(client).status_code == 200
    ceo = client.get("/api/roles/ceo/workspace").json()
    plans = {pl["request_task_id"]: pl for pl in ceo["plans"]}
    mine = plans[req.id]
    assert mine["title"] == "Build the demo site"
    assert "sk-ant" not in mine["summary"] and "One page site" in mine["summary"]
    assert mine["steps"] == [{"title": "Write the page", "assignee": "engineering-director"}]
    assert mine["cos"] == {
        "status": "reviewed",
        "reason": None,
        "rounds": 1,
        "points": 2,
        "accepted": 1,
        "rejected": 1,
        "changed": True,
        "vendor": "codex",
    }
    hidden = plans[sreq.id]
    assert hidden["hidden"] is True and hidden["title"] == SECRET_TITLE
    assert "secret words" not in str(hidden)
    # the Chief of Staff lists only the plans it reviewed; the Board only the ones it judged
    cos = client.get("/api/roles/chief-of-staff/workspace").json()
    assert [pl["request_task_id"] for pl in cos["plans"]] == [req.id]
    board = client.get("/api/roles/board-advisor/workspace").json()
    assert [pl["request_task_id"] for pl in board["plans"]] == [req.id]
    # roles that do not plan get no plans
    assert client.get("/api/roles/qa/workspace").json()["plans"] == []


def test_files_created_and_edited_skip_failed_steps_and_secret_tasks(client):
    with Session(engine(), expire_on_commit=False) as db:
        code = _task(db, "Code the page", "coding-workers", kind="code")
        secret = _task(db, "hush", "coding-workers", kind="code", secret=True)
        _step(db, code.id, "coding-workers", ("Write", "site/index.html", True))
        _step(db, code.id, "coding-workers", ("Read", "site/readme.md", True))
        _step(db, code.id, "coding-workers", ("Edit", "site/index.html", True))
        _step(db, code.id, "coding-workers", ("Edit", "site/broken.css", False))
        _step(db, code.id, "coding-workers", ("Edit", "site/app.css", True))
        _step(db, secret.id, "coding-workers", ("Write", "secret/plan.txt", True))
        _step(db, code.id, "qa", ("Write", "qa-notes.md", True))  # another role's step
        db.commit()
    assert login(client).status_code == 200
    ws = client.get("/api/roles/coding-workers/workspace").json()
    files = {f["path"]: f for f in ws["files"]}
    assert set(files) == {"site/index.html", "site/app.css"}
    assert files["site/index.html"]["action"] == "created"  # written first, edited later
    assert files["site/index.html"]["times"] == 2
    assert files["site/app.css"]["action"] == "edited"
    assert files["site/index.html"]["task_title"] == "Code the page"
    assert ws["hidden_items"] == 1
    assert "secret" not in str(ws["files"])
    qa = client.get("/api/roles/qa/workspace").json()
    assert [f["path"] for f in qa["files"]] == ["qa-notes.md"]


def test_code_changes_show_per_file_counts_redacted_and_never_a_secret_diff(client):
    with Session(engine(), expire_on_commit=False) as db:
        eng = _task(db, "Engineer it", "engineering-director", kind="engineering")
        code = _task(db, "Code the page", "coding-workers", kind="code", parent_id=eng.id)
        _qa(db, code, DIFF)
        hush = _task(db, "hush", "coding-workers", kind="code", secret=True, parent_id=eng.id)
        _qa(db, hush, "diff --git a/s b/s\n+secret line\n")
        db.commit()
    assert login(client).status_code == 200
    for slug in ("coding-workers", "engineering-director", "qa"):
        ws = client.get(f"/api/roles/{slug}/workspace").json()
        assert len(ws["changes"]) == 1, slug
        ch = ws["changes"][0]
        assert ch["task_title"] == "Code the page" and ch["commit_sha"] == "abc12345"
        assert ch["files"] == [
            {"path": "site/index.html", "added": 2, "removed": 1},
            {"path": "site/app.css", "added": 1, "removed": 0},
        ]
        assert "sk-ant" not in ch["diff"] and "secret line" not in str(ws)
    # the code task's output line comes from its latest run
    out = client.get("/api/roles/coding-workers/workspace").json()["tasks"]
    row = next(t for t in out if t["id"] == code.id)
    assert row["output"] == "QA pass · merged"
    secret_row = next(t for t in out if t["id"] == hush.id)
    assert secret_row["title"] == SECRET_TITLE and secret_row["output"] is None


def test_task_outputs_are_redacted_and_messages_follow_the_bubbles_rules(client):
    with Session(engine(), expire_on_commit=False) as db:
        t = _task(db, "Answer the question", "engineering-director", kind="answer")
        db.add(Run(task_id=t.id, status="succeeded", result={"answer": "Use port 4173. " + KEY}))
        secret = _task(db, "hush", "engineering-director", secret=True)
        db.add(Message(sender="ceo", recipient="engineering-director", purpose="task", body="Go"))
        db.add(
            Message(
                sender="engineering-director",
                recipient="ceo",
                purpose="report",
                body="secret report",
                task_id=secret.id,
            )
        )
        db.commit()
    assert login(client).status_code == 200
    ws = client.get("/api/roles/engineering-director/workspace").json()
    row = next(x for x in ws["tasks"] if x["id"] == t.id)
    assert row["output"].startswith("Use port 4173.") and "sk-ant" not in row["output"]
    bodies = {m["body"]: m for m in ws["messages"]}
    assert "Go" in bodies and "secret report" not in bodies
    assert any(m["hidden"] for m in ws["messages"])


def test_a_dangling_task_link_fails_closed(client):
    with Session(engine(), expire_on_commit=False) as db:
        code = _task(db, "Code it", "coding-workers", kind="code")
        db.commit()
        cid = code.id
    with Session(engine(), expire_on_commit=False) as db:  # events.task_id has no FK
        _step(db, "gone-task", "coding-workers", ("Write", "x.txt", True))
        db.commit()
    with Session(engine(), expire_on_commit=False) as db:
        _step(db, cid, "coding-workers", ("Write", "ok.txt", True))
        db.commit()
    assert login(client).status_code == 200
    ws = client.get("/api/roles/coding-workers/workspace").json()
    assert [f["path"] for f in ws["files"]] == ["ok.txt"] and ws["hidden_items"] == 1


def test_activity_role_filter_includes_steps_a_role_ran_on_another_roles_task(client):
    with Session(engine(), expire_on_commit=False) as db:
        code = _task(db, "Code it", "coding-workers", kind="code")
        _step(db, code.id, "qa", ("Read", "a.py", True))
        db.commit()
    assert login(client).status_code == 200
    items = client.get("/api/activity", params={"role": "qa"}).json()["items"]
    assert any(i["kind"] == "run.step" and i["task_id"] == code.id for i in items)


def test_diff_files_counts_lines_per_file():
    rows = [(f.path, f.added, f.removed) for f in diff_files(DIFF)]
    assert rows == [("site/index.html", 2, 1), ("site/app.css", 1, 0)]
    assert diff_files("") == []


def test_diff_files_counts_dash_and_plus_lines_inside_a_hunk_as_content():
    diff = (
        "diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n"
        "--- old comment\n+++ new heading\n context\n"
    )
    assert [(f.path, f.added, f.removed) for f in diff_files(diff)] == [("q.sql", 1, 1)]
