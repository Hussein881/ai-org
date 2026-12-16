"""S21 live smoke (marked `live`, skipped unless selected with `-m live`): the real Claude CLI
codes and reviews in the real sandbox on a throwaway local repository, and the seeded ai-org
repository's own install/lint/test commands run in the sandbox (install through the package-index
proxy). Uses the founder's CLI subscription and the network; never runs in the normal suite.

    bash scripts/test-db.sh -m live tests/integration/test_s21_live.py -q
"""

import dataclasses
import shutil

import pytest
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AuditLog, QaReview, Task
from app.db.session import engine
from app.engineering import repos, sandbox, workspace
from app.gateway.providers.live import ClaudeCli
from app.ops import deploy
from tests.integration.test_engineering import (  # noqa: F401 (eng is a fixture)
    eng,
    get,
    rows,
    run_next,
    scripted,
)
from tests.integration.test_s21_pipeline import (  # noqa: F401 (remote is a fixture)
    add_repo,
    g,
    last_run,
    remote,
    to_code_task,
)

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not sandbox.available(network=True), reason="sandbox unavailable"),
    pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not installed"),
]


@pytest.fixture(autouse=True)
def _only_when_selected(request):
    if "live" not in (request.config.option.markexpr or ""):
        pytest.skip("live smoke: run with -m live")


def test_live_coder_and_qa_merge_a_change_on_a_throwaway_repo(eng, remote):  # noqa: F811
    from tests.integration.test_engineering import founder_request

    rid = add_repo(remote, name="live-throwaway", merge_mode="local-merge")
    real = ClaudeCli()
    g_, provs = scripted()
    fake = provs["claude_cli"]
    canned = fake.call

    def call(req):  # the coder and QA (calls with a workspace) go to the real CLI
        if req.workspace is None:
            return canned(req)
        fake.calls.append(req)
        resp = real.call(req)
        answered.append(("code" if req.workspace.writable else "qa", resp.output_tokens))
        return resp

    answered: list[tuple[str, int | None]] = []

    fake.call = call
    eid = founder_request(
        title="Add slugify to toy",
        description=(
            "Add toy/slug.py with slugify(s: str) -> str: lower-case the text, replace each run of "
            "non-alphanumeric characters with a single dash, strip leading/trailing dashes. "
            "Add unit tests in tests/test_slug.py (unittest)."
        ),
    )
    with Session(engine()) as db:
        db.get(Task, eid).repo_id = rid
        db.commit()
    code = to_code_task(g_, eid)
    for _ in range(3):  # at most the repair rounds a real task gets
        if get(Task, code.id).status != "ready":
            break
        run_next(g_, code.id)
    assert get(Task, code.id).status == "completed", rows(QaReview, QaReview.task_id == code.id)
    merged = last_run(code.id).result["merged_commit"]
    assert g(remote, "rev-parse", "refs/heads/main") == merged
    assert "def slugify" in g(remote, "show", f"{merged}:toy/slug.py")
    assert "private.txt" not in g(remote, "ls-tree", "-r", "--name-only", merged)
    assert rows(AuditLog, AuditLog.task_id == code.id, AuditLog.action == "repo.merged")
    kinds = [k for k, _ in answered]
    assert "code" in kinds and "qa" in kinds and all(t for _, t in answered), answered
    print("LIVE calls (kind, output tokens):", answered)


def test_live_ai_org_seeded_commands_run_in_the_sandbox(eng):  # noqa: F811
    """The seeded ai-org row: install (uv sync through the proxy), lint and unit tests, on the
    checked-out branch's last commit (main before a merge would test the old code)."""
    with Session(engine()) as db:
        spec = repos.for_task(db, deploy.AI_ORG_ID)
    here = g(spec.remote_url, "rev-parse", "--abbrev-ref", "HEAD")
    spec = dataclasses.replace(spec, default_branch=here)
    s = get_settings()
    bare = workspace.ensure_bare(s, spec)
    sha = workspace.git(["rev-parse", spec.default_branch], bare).decode().strip()
    cache = workspace.cache_dir(s, "00000000-0000-4000-8000-000000000021")
    ok, out = workspace.run_tests(s, sha, spec, cache_dir=cache)
    assert ok, out[-3000:]
