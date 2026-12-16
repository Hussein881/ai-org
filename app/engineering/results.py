"""S21: what happens to a code task's branch after its QA pass, for a registered repository.

`pr` (outside repositories): trusted git pushes the task branch with the repo's deploy key, then
`gh pr create` opens a pull request. The org never merges it. `local-merge` (ai-org): the branch
is merged into the trusted bare's default branch and published to the remote; the deploy hook
(D-055) brings it into the live tree. The toy fixture has no result step.

Runs after the pass is committed, with no row lock held. A failure never undoes the pass: the
caller records it on the run and raises an alert.
"""

import re
import subprocess
import tempfile
from collections.abc import Callable
from typing import Any

from app.config import Settings
from app.engineering import workspace
from app.engineering.repos import RepoSpec

PR_TIMEOUT_S = 120.0
_GITHUB = re.compile(
    r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
_PR_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+$")


class ResultError(Exception):
    """The result step failed (a short, secret-free reason)."""


def github_slug(remote_url: str) -> str:
    """`owner/name` of a GitHub remote; anything else cannot get a PR from `gh`."""
    m = _GITHUB.match(remote_url.strip())
    if m is None:
        raise ResultError("the remote is not a GitHub repository, so no PR can be opened")
    return m.group(1)


def gh_pr_create(repo: RepoSpec, branch: str, title: str, body: str) -> str:
    """Open the PR with the GitHub CLI (its own sign-in). Arguments are argv items, never a shell;
    `--opt=value` so a title that starts with `-` is never read as an option."""
    argv = [
        "gh",
        "pr",
        "create",
        f"--repo={github_slug(repo.remote_url)}",
        f"--head={branch}",
        f"--base={repo.default_branch}",
        f"--title={title}",
        f"--body={body}",
    ]
    with tempfile.TemporaryDirectory(prefix="aiorg-pr-") as tmp:  # never inside a repository
        try:
            done = subprocess.run(  # noqa: S603
                argv, cwd=tmp, capture_output=True, timeout=PR_TIMEOUT_S, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ResultError("gh pr create did not run") from None
    lines = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
    url = lines[-1].strip() if lines else ""
    if done.returncode != 0 or not _PR_URL.match(url):
        raise ResultError(f"gh pr create failed (exit {done.returncode})")
    return url


# injectable: tests replace it with a fake that records the call
PR_OPENER: Callable[[RepoSpec, str, str, str], str] = gh_pr_create


def deliver(s: Settings, task_id: str, title: str, repo: RepoSpec) -> dict[str, Any]:
    """Run the repository's result step for a passed task. Returns what to record on the run."""
    branch = workspace.branch_for(task_id)
    try:
        if repo.merge_mode == "pr":
            sha = workspace.push_branch(s, task_id, repo)
            body = (
                f"Opened by the AI organization after its QA review passed (task {task_id}).\n"
                "Never merged automatically: review and merge it yourself."
            )
            url = PR_OPENER(repo, branch, title[:200], body)
            return {"result": "pr", "pr_url": url, "pushed_commit": sha}
        merged = workspace.merge_local(s, task_id, repo)
        return {"result": "merged", "merged_commit": merged}
    except workspace.WorkspaceError as e:
        raise ResultError(str(e)[:300]) from None
