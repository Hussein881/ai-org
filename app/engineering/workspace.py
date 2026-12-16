"""Per-task work directories and the trusted toy repository (S09: one toy repo, D-047).

Trust boundary: the coder controls everything in its clone, `.git/config` included (git config
can run commands), so after the clone is made no git command runs on it outside the sandbox.
Its HEAD leaves the sandbox as a bundle (data) that the trusted bare repository fetches; diffs and
test checkouts are made from the bare repository.
"""

import os
import re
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
from app.gateway.redact import redact_text
from app.gateway.subproc import scrubbed_env
from app.gateway.types import ProviderError

ROOT = Path(__file__).resolve().parents[2]
MAIN = "main"
MAX_BUNDLE = 50_000_000
MAX_TREE = 50_000_000
MAX_DIFF = 200_000
MAX_TEST_OUTPUT = 4000
GIT_TIMEOUT_S = 60.0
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


def git(args: list[str], cwd: Path | None = None, stdin: bytes | None = None) -> bytes:
    """Trusted git (never on a coder's clone). Raises WorkspaceError."""
    try:
        r = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=cwd,
            input=stdin,
            capture_output=True,
            env=_env(),
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise WorkspaceError(f"git {args[0]} failed to run") from None
    if r.returncode != 0:
        raise WorkspaceError(f"git {args[0]} failed")
    return r.stdout


def branch_for(task_id: str) -> str:
    return f"task/{uuid.UUID(task_id).hex[:8]}"


def toy_repo(s: Settings) -> Path:
    return Path(s.workspaces_dir) / "_repos" / "toy.git"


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


def ensure_clone(s: Settings, task_id: str) -> Path:
    """The task's clone on its own branch. An existing clone is reused as is (repair rounds)."""
    wd = path_for(s, task_id)
    if wd.is_dir():
        return wd
    bare = ensure_toy_repo(s)
    wd.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=wd.parent, prefix=".clone-") as tmp:
        staged = Path(tmp) / "wd"
        # a fresh copy of main only: no other task's branch or objects are reachable from it
        git(
            [
                "clone",
                "-q",
                "--no-hardlinks",
                "--single-branch",
                "--branch",
                MAIN,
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


def export_head(s: Settings, task_id: str) -> str:
    """Bundle the clone's HEAD inside the sandbox (read-only, no network) and fetch it into the
    toy repository as the task branch. Returns the commit id."""
    wd, bare, branch = path_for(s, task_id), toy_repo(s), branch_for(task_id)
    code, out, _ = sandbox.run(
        wd,
        ["git", "bundle", "create", "-", "HEAD"],
        timeout_s=GIT_TIMEOUT_S,
        writable=False,
        max_output=MAX_BUNDLE,  # capped as it is read: reaching the cap means too large
    )
    if code != 0 or not out or len(out) >= MAX_BUNDLE:
        raise WorkspaceError("the work could not be exported (is anything committed?)")
    with tempfile.NamedTemporaryFile(suffix=".bundle") as f:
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


def ahead_of_main(s: Settings, sha: str) -> tuple[bool, int]:
    """(based on main, commits ahead of main)."""
    bare = toy_repo(s)
    try:
        git(["merge-base", "--is-ancestor", MAIN, sha], bare)
        based = True
    except WorkspaceError:
        based = False
    count = int(git(["rev-list", "--count", f"{MAIN}..{sha}"], bare).decode().strip() or 0)
    return based, count


def diff(s: Settings, sha: str) -> str:
    out = git(
        ["diff", "--no-color", "--no-ext-diff", "--no-textconv", f"{MAIN}...{sha}"], toy_repo(s)
    )
    text = redact_text(out.decode("utf-8", errors="replace"))
    if len(text) > MAX_DIFF:
        text = text[:MAX_DIFF] + "\n[diff truncated]\n"
    return text


MAX_COMPILE_FILES = 200


def changed_python(s: Settings, sha: str) -> list[str]:
    """Python files added or changed on the branch (paths are untrusted data)."""
    out = git(["diff", "--name-only", "--diff-filter=AMR", "-z", f"{MAIN}...{sha}"], toy_repo(s))
    names = [n.decode("utf-8", errors="replace") for n in out.split(b"\0") if n]
    return [n for n in names if n.endswith(".py")][:MAX_COMPILE_FILES]


def run_tests(s: Settings, sha: str) -> tuple[bool, str]:
    """The cheap checks (S20) on a fresh checkout of `sha`, in the sandbox with no network: a
    syntax check of the changed Python files, then the project's tests. Red output goes back to
    the coder and no QA model call is made."""
    archive = git(["archive", "--format=tar", sha], toy_repo(s))
    files = changed_python(s, sha)
    with tempfile.TemporaryDirectory(prefix="aiorg-qa-") as tmp:
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            tar.extractall(tmp, filter="data")  # no absolute paths, links out or devices
        steps: list[tuple[str, list[str]]] = []
        if files:  # "./" so that no file name can read as an option
            steps.append(
                ("Syntax check", ["python3", "-m", "py_compile", *(f"./{f}" for f in files)])
            )
        steps.append(("Tests", ["python3", "-m", "unittest", "discover", "-s", "tests", "-t", "."]))
        for label, cmd in steps:
            try:
                code, out, err = sandbox.run(tmp, cmd, timeout_s=s.qa_test_timeout_s)
            except ProviderError as e:
                if e.kind != "timeout":  # killed by a stop or cancel, or no sandbox: no verdict
                    raise
                return False, f"{label}: timed out after {s.qa_test_timeout_s:.0f} s"
            text = (err + out).decode("utf-8", errors="replace")
            if code != 0 or label == "Tests":
                prefix = "" if label == "Tests" else f"{label} failed:\n"
                return code == 0, redact_text(prefix + text[-MAX_TEST_OUTPUT:])
    raise AssertionError("unreachable: the test step always returns")  # pragma: no cover


def files_at(s: Settings, sha: str) -> frozenset[str] | None:
    """Every file path in commit `sha` (trusted repository). None = unknown: callers then treat
    every defect as in scope (fail closed)."""
    try:
        out = git(["ls-tree", "-r", "--name-only", "-z", sha], toy_repo(s))
    except WorkspaceError:
        return None
    return frozenset(n.decode("utf-8", errors="replace") for n in out.split(b"\0") if n)


def tree_of(s: Settings, sha: str) -> str:
    return git(["rev-parse", f"{sha}^{{tree}}"], toy_repo(s)).decode().strip()


def repair_diff(s: Settings, prev_sha: str, sha: str) -> str:
    """What changed since the last reviewed commit (verify rounds, S20)."""
    out = git(["diff", "--no-color", "--no-ext-diff", "--no-textconv", prev_sha, sha], toy_repo(s))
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


def changed_ranges(s: Settings, base: str, sha: str, merge_base: bool = True) -> Ranges | None:
    """The lines `sha` changed against `base` (`base...sha` with `merge_base`, else
    `base..sha`), straight from the trusted repository: never the shown diff, which is redacted
    and may be truncated. None = unknown (fail closed)."""
    spec = [f"{base}...{sha}"] if merge_base else [base, sha]
    flags = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames"]
    try:
        names = git(["diff", "--name-only", "-z", "--diff-filter=d", *flags, *spec], toy_repo(s))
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
            toy_repo(s),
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
def review_checkout(s: Settings, task_id: str, sha: str) -> Iterator[Path]:
    """A fresh, trusted repository for QA (S20): only `main` and the task branch, fetched from
    the trusted bare repository. Never the coder's clone, whose `.git/config` can run commands.
    QA reads it read-only in the sandbox; it is deleted afterwards."""
    bare, branch = toy_repo(s), branch_for(task_id)
    with tempfile.TemporaryDirectory(prefix="aiorg-review-") as tmp:
        repo = Path(tmp) / "repo"
        git(["init", "-q", "-b", MAIN, str(repo)])
        ref = f"refs/heads/{branch}"
        # --update-head-ok: the new repo's (unborn) HEAD names main, which git otherwise guards
        fetch = ["fetch", "-q", "--update-head-ok", "--no-tags", str(bare)]
        git([*fetch, f"{MAIN}:{MAIN}", f"{ref}:{ref}"], repo)
        git(["checkout", "-q", branch], repo)
        if git(["rev-parse", "HEAD"], repo).decode().strip() != sha:
            raise WorkspaceError("the branch moved before its review")
        yield repo
