"""Per-task work directories and the trusted bare repositories (S09 toy repo; S21 registered
repositories).

Trust boundary: the coder controls everything in its clone, `.git/config` included (git config
can run commands), so after the clone is made no git command runs on it outside the sandbox.
Its HEAD leaves the sandbox as a bundle (data) that the trusted bare repository fetches; diffs and
test checkouts are made from the bare repository.

S21: each registered repository has a cached bare clone (`_repos/<id>.git`) fetched from its
remote by trusted host git; the deploy key is used only there (fetch, push), never in a sandbox.
A task's clone is a single-branch copy of the default branch with no remote: a `git worktree`
would share the bare's refs and config, so other tasks' branches would be reachable.
"""

import fcntl
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

from app.config import Settings
from app.engineering import sandbox
from app.engineering.repos import TOY, RepoError, RepoSpec, check_key_path, remote_kind
from app.gateway.redact import redact_text
from app.gateway.subproc import scrubbed_env
from app.gateway.types import ProviderError

ROOT = Path(__file__).resolve().parents[2]
MAIN = "main"
MAX_BUNDLE = 50_000_000
MAX_TREE = 50_000_000
MAX_DIFF = 200_000
MAX_TEST_OUTPUT = 4000
MAX_CLAUDE_MD = 20_000
GIT_TIMEOUT_S = 60.0
REMOTE_TIMEOUT_S = 300.0
# transports a registered remote may use; everything else (ext::, fd::, git://) is refused by git
ALLOWED_PROTOCOLS = "file:ssh:https"
_IDENTITY = {
    "GIT_AUTHOR_NAME": "AI Org",
    "GIT_AUTHOR_EMAIL": "aiorg@localhost",
    "GIT_COMMITTER_NAME": "AI Org",
    "GIT_COMMITTER_EMAIL": "aiorg@localhost",
}


class WorkspaceError(Exception):
    """A workspace step failed. The message is short and safe to show."""


def _env() -> dict[str, str]:
    return {
        **scrubbed_env(),
        **_IDENTITY,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }


def git(
    args: list[str],
    cwd: Path | None = None,
    stdin: bytes | None = None,
    env: dict[str, str] | None = None,
    timeout: float = GIT_TIMEOUT_S,
) -> bytes:
    """Trusted git (never on a coder's clone). Raises WorkspaceError."""
    try:
        r = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=cwd,
            input=stdin,
            capture_output=True,
            env=env or _env(),
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise WorkspaceError(f"git {args[0]} failed to run") from None
    if r.returncode != 0:
        raise WorkspaceError(f"git {args[0]} failed")
    return r.stdout


def remote_env(repo: RepoSpec, workspaces_dir: str) -> dict[str, str]:
    """Trusted git's environment for talking to the repository's remote. Only the allowed
    transports; SSH uses the repo's own deploy key and nothing else (no agent, no user config).
    The key path is checked again at every use (it may have been moved or loosened since)."""
    if repo.deploy_key_path:
        try:
            check_key_path(repo.deploy_key_path, workspaces_dir)
        except RepoError as e:
            raise WorkspaceError(str(e)) from None
    env = {**_env(), "GIT_ALLOW_PROTOCOL": ALLOWED_PROTOCOLS}
    ssh = [
        "ssh",
        "-F",
        os.devnull,
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if repo.deploy_key_path:
        ssh += ["-i", repo.deploy_key_path]
    env["GIT_SSH_COMMAND"] = shlex.join(ssh)
    return env


def remote_url(repo: RepoSpec) -> str:
    remote_kind(repo.remote_url)  # refuses anything but ssh, https or a local path
    return repo.remote_url


def remote_git(s: Settings, repo: RepoSpec, args: list[str], cwd: Path) -> bytes:
    return git(args, cwd, env=remote_env(repo, s.workspaces_dir), timeout=REMOTE_TIMEOUT_S)


def branch_for(task_id: str) -> str:
    return f"task/{uuid.UUID(task_id).hex[:8]}"


def toy_repo(s: Settings) -> Path:
    return Path(s.workspaces_dir) / "_repos" / "toy.git"


def bare_for(s: Settings, repo: RepoSpec = TOY) -> Path:
    """The trusted bare repository of `repo` (named by its id, never by user text)."""
    if repo.is_toy:
        return toy_repo(s)
    return Path(s.workspaces_dir) / "_repos" / f"{uuid.UUID(str(repo.id))}.git"


@contextmanager
def bare_lock(bare: Path) -> Iterator[None]:
    """Serialise every change to one bare cache (refresh, task-branch export, merge, push,
    rollback) across worker threads and processes. Each call opens its own file, so `flock`
    also excludes threads of one process."""
    bare.parent.mkdir(parents=True, exist_ok=True)
    with open(bare.parent / f"{bare.name}.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def org_branch(repo: RepoSpec) -> str:
    """Where a merge goes in a local remote whose default branch is checked out (ai-org)."""
    return f"org/{repo.default_branch}"


def ensure_bare(s: Settings, repo: RepoSpec = TOY, refresh: bool = True) -> Path:
    """The repository's bare cache, created on first use and (with `refresh`) brought up to date
    with the remote's default branch. Merges the org made and has not published yet are kept;
    a default branch that diverged from the remote is an error, never overwritten."""
    if repo.is_toy:
        return ensure_toy_repo(s)
    with bare_lock(bare_for(s, repo)):
        return _ensure_bare(s, repo, refresh)


def _ensure_bare(s: Settings, repo: RepoSpec, refresh: bool) -> Path:
    bare, b = bare_for(s, repo), repo.default_branch
    if not (bare / "HEAD").is_file():
        bare.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=bare.parent, prefix=".bare-") as tmp:
            staged = Path(tmp) / "r.git"
            git(["init", "-q", "--bare", "-b", b, str(staged)])
            try:
                staged.rename(bare)
            except OSError:  # another worker made it first
                if not (bare / "HEAD").is_file():
                    raise
        refresh = True
    if refresh:
        tracking = f"refs/remotes/origin/{b}"
        remote_git(
            s,
            repo,
            [
                "-c",
                "transfer.fsckObjects=true",
                "fetch",
                "-q",
                "--no-tags",
                "--",
                remote_url(repo),
                f"+refs/heads/{b}:{tracking}",
            ],
            bare,
        )
        theirs = git(["rev-parse", tracking], bare).decode().strip()
        try:
            ours = git(["rev-parse", "--verify", "-q", f"refs/heads/{b}"], bare).decode().strip()
        except WorkspaceError:
            ours = ""
        if not ours or _is_ancestor(bare, ours, theirs):
            # compare-and-swap as well as the lock: never overwrite a main that moved meanwhile
            git(["update-ref", f"refs/heads/{b}", theirs, ours or "0" * 40], bare)
        elif not _is_ancestor(bare, theirs, ours):
            hint = ""
            if remote_kind(repo.remote_url) == "local":
                hint = f": merge branch {org_branch(repo)} into {b} there, or deploy it"
            raise WorkspaceError(f"the org's copy of {b} diverged from the remote{hint}")
    return bare


def _is_ancestor(bare: Path, a: str, b: str) -> bool:
    try:
        git(["merge-base", "--is-ancestor", a, b], bare)
        return True
    except WorkspaceError:
        return False


def claude_md(s: Settings, repo: RepoSpec) -> str:
    """The repository's `CLAUDE.md` on its default branch, read from the trusted bare (capped,
    redacted). Empty when there is none."""
    if repo.is_toy:
        return ""
    try:
        raw = git(["show", f"refs/heads/{repo.default_branch}:CLAUDE.md"], bare_for(s, repo))
    except WorkspaceError:
        return ""
    return redact_text(raw[:MAX_CLAUDE_MD].decode("utf-8", errors="replace"))


def path_for(s: Settings, task_id: str) -> Path:
    """`<workspaces_dir>/<uuid>`: the id is parsed, so it can never name another path."""
    return Path(s.workspaces_dir) / str(uuid.UUID(task_id))


def ensure_toy_repo(s: Settings) -> Path:
    """The bare toy repository, seeded from the fixture on first use (built aside, then renamed)."""
    bare = toy_repo(s)
    if (bare / "HEAD").is_file():
        return bare
    seed = Path(s.toy_repo_seed)
    seed = seed if seed.is_absolute() else ROOT / seed
    bare.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=bare.parent, prefix=".seed-") as tmp:
        work = Path(tmp) / "work"
        shutil.copytree(seed, work)
        git(["init", "-q", "-b", MAIN], work)
        git(["add", "-A"], work)
        git(["commit", "-q", "-m", "Seed toy repository"], work)
        staged = Path(tmp) / "toy.git"
        git(["clone", "-q", "--bare", str(work), str(staged)])
        try:
            staged.rename(bare)
        except OSError:  # another worker seeded it first
            if not (bare / "HEAD").is_file():
                raise
    return bare


def ensure_clone(s: Settings, task_id: str, repo: RepoSpec = TOY) -> Path:
    """The task's clone on its own branch. An existing clone is reused as is (repair rounds)."""
    wd = path_for(s, task_id)
    if wd.is_dir():
        return wd
    bare = ensure_bare(s, repo)
    wd.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=wd.parent, prefix=".clone-") as tmp:
        staged = Path(tmp) / "wd"
        # a fresh copy of the default branch only: no other task's branch or objects are
        # reachable from it (--no-local: objects are copied by the pack protocol, not the files)
        git(
            [
                "clone",
                "-q",
                "--no-local",
                "--no-hardlinks",
                "--single-branch",
                "--no-tags",
                "--branch",
                repo.default_branch,
                f"file://{bare}",
                str(staged),
            ]
        )
        git(["checkout", "-q", "-b", branch_for(task_id)], staged)
        git(["remote", "remove", "origin"], staged)
        git(["config", "user.name", "AI Org coding worker"], staged)
        git(["config", "user.email", "coder@aiorg.local"], staged)
        staged.rename(wd)
    return wd


def export_head(s: Settings, task_id: str, repo: RepoSpec = TOY) -> str:
    """Bundle the clone's HEAD inside the sandbox (read-only, no network) and fetch it into the
    trusted bare repository as the task branch. Returns the commit id."""
    wd, bare, branch = path_for(s, task_id), bare_for(s, repo), branch_for(task_id)
    code, out, _ = sandbox.run(
        wd,
        ["git", "bundle", "create", "-", "HEAD"],
        timeout_s=GIT_TIMEOUT_S,
        writable=False,
        max_output=MAX_BUNDLE,  # capped as it is read: reaching the cap means too large
    )
    if code != 0 or not out or len(out) >= MAX_BUNDLE:
        raise WorkspaceError("the work could not be exported (is anything committed?)")
    with tempfile.NamedTemporaryFile(suffix=".bundle") as f, bare_lock(bare):
        f.write(out)
        f.flush()
        git(
            [
                "-c",
                "transfer.fsckObjects=true",
                "fetch",
                "-q",
                "--no-tags",
                f.name,
                f"+HEAD:refs/heads/{branch}",
            ],
            bare,
        )
    sha = git(["rev-parse", f"refs/heads/{branch}"], bare).decode().strip()
    if tree_size(bare, sha) > MAX_TREE:  # a small bundle can still unpack huge (compression)
        git(["update-ref", "-d", f"refs/heads/{branch}"], bare)
        raise WorkspaceError("the work is too large to review (over 50 MB of files)")
    return sha


def tree_size(bare: Path, sha: str) -> int:
    """Total size of the files in commit `sha`, read from the trusted repository."""
    out = git(["ls-tree", "-r", "-l", "-z", sha], bare)
    total = 0
    for entry in out.split(b"\0"):
        meta = entry.split(b"\t", 1)[0].split()
        if len(meta) == 4 and meta[3].isdigit():  # mode type object size (blobs only)
            total += int(meta[3])
    return total


def ahead_of_main(s: Settings, sha: str, repo: RepoSpec = TOY) -> tuple[bool, int]:
    """(based on the default branch, commits ahead of it)."""
    bare, main = bare_for(s, repo), repo.default_branch
    based = _is_ancestor(bare, main, sha)
    count = int(git(["rev-list", "--count", f"{main}..{sha}"], bare).decode().strip() or 0)
    return based, count


def diff(s: Settings, sha: str, repo: RepoSpec = TOY) -> str:
    out = git(
        ["diff", "--no-color", "--no-ext-diff", "--no-textconv", f"{repo.default_branch}...{sha}"],
        bare_for(s, repo),
    )
    text = redact_text(out.decode("utf-8", errors="replace"))
    if len(text) > MAX_DIFF:
        text = text[:MAX_DIFF] + "\n[diff truncated]\n"
    return text


MAX_COMPILE_FILES = 200


def changed_python(s: Settings, sha: str, repo: RepoSpec = TOY) -> list[str]:
    """Python files added or changed on the branch (paths are untrusted data)."""
    out = git(
        ["diff", "--name-only", "--diff-filter=AMR", "-z", f"{repo.default_branch}...{sha}"],
        bare_for(s, repo),
    )
    names = [n.decode("utf-8", errors="replace") for n in out.split(b"\0") if n]
    return [n for n in names if n.endswith(".py")][:MAX_COMPILE_FILES]


def _shell(cmd: str) -> list[str]:
    """A registered command (founder-set text) runs through sh, inside the sandbox only."""
    return ["/bin/sh", "-c", cmd]


def run_tests(
    s: Settings, sha: str, repo: RepoSpec = TOY, cache_dir: Path | None = None
) -> tuple[bool, str]:
    """The cheap checks (S20) on a fresh checkout of `sha`, in the sandbox: a syntax check of the
    changed Python files, then (S21, registered repos) the install step (package indexes only),
    the lint command and the tests, which have no network. Red output goes back to the coder and
    no QA model call is made."""
    from app.engineering import egress  # deferred: egress imports sandbox only

    archive = git(["archive", "--format=tar", sha], bare_for(s, repo))
    files = changed_python(s, sha, repo)
    with tempfile.TemporaryDirectory(prefix="aiorg-qa-") as tmp:
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            tar.extractall(tmp, filter="data")  # no absolute paths, links out or devices
        steps: list[tuple[str, list[str], bool]] = []
        if files:  # "./" so that no file name can read as an option
            steps.append(
                ("Syntax check", ["python3", "-m", "py_compile", *(f"./{f}" for f in files)], False)
            )
        if repo.install_cmd:
            steps.append(("Install", _shell(repo.install_cmd), True))
        if repo.lint_cmd:
            steps.append(("Lint", _shell(repo.lint_cmd), False))
        steps.append(("Tests", _shell(repo.test_cmd) if repo.test_cmd else ["true"], False))
        for label, cmd, online in steps:
            try:
                if online:
                    code, out, err = egress.run_install(
                        tmp, cmd, timeout_s=s.install_timeout_s, cache_dir=cache_dir
                    )
                else:
                    code, out, err = sandbox.run(tmp, cmd, timeout_s=s.qa_test_timeout_s)
            except ProviderError as e:
                if e.kind != "timeout":  # killed by a stop or cancel, or no sandbox: no verdict
                    raise
                limit = s.install_timeout_s if online else s.qa_test_timeout_s
                return False, f"{label}: timed out after {limit:.0f} s"
            text = (err + out).decode("utf-8", errors="replace")
            if code != 0 or label == "Tests":
                prefix = "" if label == "Tests" else f"{label} failed:\n"
                return code == 0, redact_text(prefix + text[-MAX_TEST_OUTPUT:])
    raise AssertionError("unreachable: the test step always returns")  # pragma: no cover


def install(s: Settings, task_id: str, repo: RepoSpec) -> tuple[bool, str]:
    """The install step in the task's clone, before the coder starts (package indexes only).
    The coder then works offline with the dependencies in place."""
    from app.engineering import egress

    if not repo.install_cmd:
        return True, ""
    try:
        code, out, err = egress.run_install(
            path_for(s, task_id),
            _shell(repo.install_cmd),
            timeout_s=s.install_timeout_s,
            cache_dir=cache_dir(s, task_id),
        )
    except ProviderError as e:
        if e.kind != "timeout":
            raise
        return False, f"Install: timed out after {s.install_timeout_s:.0f} s"
    text = redact_text((err + out).decode("utf-8", errors="replace")[-MAX_TEST_OUTPUT:])
    return code == 0, text


def cache_dir(s: Settings, task_id: str) -> Path:
    """`<workspaces_dir>/<uuid>.cache`: this task's package cache (install steps only)."""
    p = Path(s.workspaces_dir) / f"{uuid.UUID(task_id)}.cache"
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


def drop_cache(s: Settings, task_id: str) -> None:
    """Delete the task's package cache (task end). A link is removed, never followed."""
    p = Path(s.workspaces_dir) / f"{uuid.UUID(task_id)}.cache"
    if p.is_symlink():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p, ignore_errors=True)


def files_at(s: Settings, sha: str, repo: RepoSpec = TOY) -> frozenset[str] | None:
    """Every file path in commit `sha` (trusted repository). None = unknown: callers then treat
    every defect as in scope (fail closed)."""
    try:
        out = git(["ls-tree", "-r", "--name-only", "-z", sha], bare_for(s, repo))
    except WorkspaceError:
        return None
    return frozenset(n.decode("utf-8", errors="replace") for n in out.split(b"\0") if n)


def tree_of(s: Settings, sha: str, repo: RepoSpec = TOY) -> str:
    return git(["rev-parse", f"{sha}^{{tree}}"], bare_for(s, repo)).decode().strip()


def repair_diff(s: Settings, prev_sha: str, sha: str, repo: RepoSpec = TOY) -> str:
    """What changed since the last reviewed commit (verify rounds, S20)."""
    out = git(
        ["diff", "--no-color", "--no-ext-diff", "--no-textconv", prev_sha, sha],
        bare_for(s, repo),
    )
    text = redact_text(out.decode("utf-8", errors="replace"))
    if len(text) > MAX_DIFF:
        text = text[:MAX_DIFF] + "\n[diff truncated]\n"
    return text


_HUNK = re.compile(rb"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
Ranges = dict[str, list[tuple[int, int]]]
WHOLE_FILE = 10**9


def parse_ranges(patch: bytes) -> Ranges | None:
    """File -> new-side line ranges (inclusive) of a `git diff -U0` patch. Hunk bodies are
    consumed by their line counts, so a changed line that looks like a header (`+++ b/x`) can't
    switch files. Returns None when anything can't be parsed (a quoted path, a broken hunk):
    callers then treat every defect as in scope (fail closed)."""
    ranges: Ranges = {}
    current: str | None = None
    old_left = new_left = 0
    for line in patch.split(b"\n"):
        if old_left > 0 or new_left > 0:  # inside a hunk body
            if line.startswith(b"-") and old_left > 0:
                old_left -= 1
            elif line.startswith(b"+") and new_left > 0:
                new_left -= 1
            elif line.startswith(b"\\"):  # "\ No newline at end of file"
                continue
            else:
                return None
            continue
        if line.startswith(b"\\"):
            continue
        if line.startswith(b"diff --git "):
            current = None
        elif line.startswith(b"+++ "):
            path = line[4:].rstrip(b"\t")  # git ends a path that has spaces with a tab
            if path == b"/dev/null":  # a deleted file: nothing on the new side
                current = None
                continue
            if not path.startswith(b"b/"):
                return None  # a quoted (unusual) path: don't guess
            current = path[2:].decode("utf-8", errors="replace")
            ranges.setdefault(current, [])
        elif m := _HUNK.match(line):
            old_left = int(m.group(1) or b"1")
            start, new_left = int(m.group(2)), int(m.group(3) or b"1")
            if current is not None:  # a deletion-only hunk covers the line where text went
                ranges[current].append((start, start + max(new_left, 1) - 1))
    if old_left > 0 or new_left > 0:
        return None  # cut off mid-hunk
    return ranges


def changed_ranges(
    s: Settings, base: str, sha: str, merge_base: bool = True, repo: RepoSpec = TOY
) -> Ranges | None:
    """The lines `sha` changed against `base` (`base...sha` with `merge_base`, else
    `base..sha`), straight from the trusted repository: never the shown diff, which is redacted
    and may be truncated. None = unknown (fail closed)."""
    spec = [f"{base}...{sha}"] if merge_base else [base, sha]
    flags = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames"]
    bare = bare_for(s, repo)
    try:
        names = git(["diff", "--name-only", "-z", "--diff-filter=d", *flags, *spec], bare)
        patch = git(
            [
                "-c",
                "core.quotePath=false",
                "diff",
                "-U0",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                *spec,
            ],
            bare,
        )
    except WorkspaceError:
        return None
    ranges = parse_ranges(patch)
    if ranges is None:
        return None
    # a changed file the patch parse did not place (a binary, an odd header) counts as changed
    # throughout: never let a parser gap move its defects to the backlog
    for raw in names.split(b"\0"):
        name = raw.decode("utf-8", errors="replace")
        if name and not ranges.get(name):
            ranges[name] = [(1, WHOLE_FILE)]
    return ranges


def _session_path(s: Settings, task_id: str) -> Path:
    return Path(s.workspaces_dir) / f"{uuid.UUID(task_id)}.session"


def session_dir(s: Settings, task_id: str) -> Path:
    """`<workspaces_dir>/<uuid>.session`: the coder's CLI session (S20 warm repair). A host-owned
    sibling of the clone, never inside it (the coder controls everything in its clone)."""
    p = _session_path(s, task_id)
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


def has_session(s: Settings, task_id: str, session_id: str) -> bool:
    """The CLI stores a session as `projects/<project>/<session id>.jsonl`."""
    p = _session_path(s, task_id)
    if p.is_symlink() or not p.is_dir():
        return False
    return any(p.glob(f"*/{uuid.UUID(session_id)}.jsonl"))


def drop_session(s: Settings, task_id: str) -> None:
    """Delete the task's session files (task end). A link is removed, never followed."""
    p = _session_path(s, task_id)
    if p.is_symlink():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p, ignore_errors=True)  # rmtree does not follow links inside it


@contextmanager
def review_checkout(s: Settings, task_id: str, sha: str, repo: RepoSpec = TOY) -> Iterator[Path]:
    """A fresh, trusted repository for QA (S20): only the default branch and the task branch,
    fetched from the trusted bare repository. Never the coder's clone, whose `.git/config` can
    run commands. QA reads it read-only in the sandbox; it is deleted afterwards."""
    bare, branch, main = bare_for(s, repo), branch_for(task_id), repo.default_branch
    with tempfile.TemporaryDirectory(prefix="aiorg-review-") as tmp:
        checkout = Path(tmp) / "repo"
        git(["init", "-q", "-b", main, str(checkout)])
        ref = f"refs/heads/{branch}"
        # --update-head-ok: the new repo's (unborn) HEAD names main, which git otherwise guards
        fetch = ["fetch", "-q", "--update-head-ok", "--no-tags", str(bare)]
        git([*fetch, f"{main}:{main}", f"{ref}:{ref}"], checkout)
        git(["checkout", "-q", branch], checkout)
        if git(["rev-parse", "HEAD"], checkout).decode().strip() != sha:
            raise WorkspaceError("the branch moved before its review")
        yield checkout


# ---- S21: the result of a passed task -------------------------------------------------------
def push_branch(s: Settings, task_id: str, repo: RepoSpec) -> str:
    """`pr` repositories: push the task branch to the remote (trusted git, deploy key). The org
    never merges these; the PR is opened separately and left for a person."""
    bare, branch = bare_for(s, repo), branch_for(task_id)
    with bare_lock(bare):
        sha = git(["rev-parse", f"refs/heads/{branch}"], bare).decode().strip()
        push = ["push", "-q", "--", remote_url(repo), f"+{sha}:refs/heads/{branch}"]
        remote_git(s, repo, push, bare)
    return sha


def merge_local(s: Settings, task_id: str, repo: RepoSpec) -> str:
    """`local-merge` repositories: merge the task branch into the default branch of the trusted
    bare (fast-forward when possible, else a merge commit; a conflict is an error), then publish
    it to the remote when the remote accepts it. A local working copy with the default branch
    checked out refuses the push: the commit goes to its `org/<branch>` and the deploy step
    brings it in (ai-org, D-055). Returns the new default-branch commit."""
    with bare_lock(bare_for(s, repo)):
        return _merge_local(s, task_id, repo)


def _merge_local(s: Settings, task_id: str, repo: RepoSpec) -> str:
    bare, branch, main = bare_for(s, repo), branch_for(task_id), repo.default_branch
    tip = git(["rev-parse", f"refs/heads/{branch}"], bare).decode().strip()
    old = git(["rev-parse", f"refs/heads/{main}"], bare).decode().strip()
    if _is_ancestor(bare, old, tip):
        new = tip
    else:
        try:
            tree = git(["merge-tree", "--write-tree", "--no-messages", old, tip], bare)
        except WorkspaceError:
            raise WorkspaceError(f"the branch does not merge cleanly into {main}") from None
        msg = f"Merge {branch} into {main}\n".encode()
        new = (
            git(
                ["commit-tree", tree.decode().split()[0], "-p", old, "-p", tip],
                bare,
                stdin=msg,
            )
            .decode()
            .strip()
        )
    git(["update-ref", f"refs/heads/{main}", new, old], bare)  # refused if main moved meanwhile
    if not repo.is_toy:
        publish(s, repo, bare, new)
    return new


def publish(s: Settings, repo: RepoSpec, bare: Path, sha: str) -> bool:
    """Push the merged default branch to the remote (never forced). False when the remote
    refused it (a local working copy that has the branch checked out): the commit is then
    pushed to the org's own `org/<branch>` there (forced: only the org writes it), so it is
    never only in the cache. The caller holds `bare_lock`."""
    url = remote_url(repo)
    try:
        remote_git(
            s, repo, ["push", "-q", "--", url, f"{sha}:refs/heads/{repo.default_branch}"], bare
        )
    except WorkspaceError:
        if remote_kind(repo.remote_url) != "local":
            raise
        remote_git(
            s, repo, ["push", "-q", "--", url, f"+{sha}:refs/heads/{org_branch(repo)}"], bare
        )
        return False
    return True
