"""Repository registry rules (S21). A `RepoSpec` is a plain, frozen copy of a `repos` row, so the
workspace and result steps never hold a database session while git or a sandbox runs.

The deploy key is a *path* to a key file on the host. It is checked to be a private regular file
outside everything a sandbox mounts (system directories, the workspaces), so only the trusted
host git steps (fetch, push) can read it; the coder, install and test sandboxes never see it.
"""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import Repo

MERGE_MODES = ("pr", "local-merge")
TOY_NAME = "toy"
AI_ORG_ID = "00000000-0000-4000-8000-0000000a1046"  # seeded by migration 0015
# a git ref name a person would type: no leading dash or dot, no "..", no control characters
_BRANCH = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,100}(?<![./])$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SCP = re.compile(r"^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[A-Za-z0-9._/~-]+$")
# directories every sandbox mounts read-only (sandbox.argv): a key there would be readable inside
_SANDBOX_VISIBLE = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/proc", "/dev")
_HOME_VISIBLE = (".claude", ".claude.json", ".local/bin", ".local/share/claude", ".local/share/uv")


class RepoError(ValueError):
    """A registry value is invalid. The message is short and safe to show."""


@dataclass(frozen=True)
class RepoSpec:
    id: str | None  # None = the toy fixture
    name: str
    remote_url: str
    deploy_key_path: str | None
    default_branch: str
    install_cmd: str
    lint_cmd: str
    test_cmd: str
    merge_mode: str
    deploy_hook: bool

    @property
    def is_toy(self) -> bool:
        return self.id is None


TOY = RepoSpec(
    id=None,
    name=TOY_NAME,
    remote_url="",
    deploy_key_path=None,
    default_branch="main",
    install_cmd="",
    lint_cmd="",
    test_cmd="python3 -m unittest discover -s tests -t .",
    merge_mode="local-merge",  # the toy repo's branches stay in its own bare repository
    deploy_hook=False,
)


def spec_of(row: Repo) -> RepoSpec:
    return RepoSpec(
        id=row.id,
        name=row.name,
        remote_url=row.remote_url,
        deploy_key_path=row.deploy_key_path,
        default_branch=row.default_branch,
        install_cmd=row.install_cmd,
        lint_cmd=row.lint_cmd,
        test_cmd=row.test_cmd,
        merge_mode=row.merge_mode,
        deploy_hook=row.deploy_hook,
    )


def for_task(db: Session, repo_id: str | None) -> RepoSpec:
    """The task's repository, or the toy fixture. A disabled or missing repository is an error:
    the task must not silently run against something else."""
    if repo_id is None:
        return TOY
    row = db.get(Repo, repo_id)
    if row is None or not row.enabled:
        raise RepoError("the task's repository is missing or disabled")
    return spec_of(row)


def check_name(name: str) -> str:
    if not _NAME.match(name) or name == TOY_NAME:
        raise RepoError("name: lower-case letters, digits, '.', '_' or '-' (not 'toy')")
    return name


def check_branch(branch: str) -> str:
    if not _BRANCH.match(branch) or branch.endswith(".lock") or "@{" in branch:
        raise RepoError("default branch is not a valid branch name")
    return branch


def remote_kind(url: str) -> str:
    """`ssh`, `https` or `local`. Anything else (ext::, fd::, a leading dash) is refused; git
    is also run with GIT_ALLOW_PROTOCOL so no other transport can be reached through a URL."""
    if url.startswith("-") or any(c in url for c in "\0\n\r \t"):
        raise RepoError("remote URL is not allowed")
    if url.startswith(("ssh://", "https://")):
        # never a credential in the database: https takes no user part, ssh no password
        authority = url.split("://", 1)[1].split("/", 1)[0]
        user = authority.rpartition("@")[0]
        if ":" in user or (user and url.startswith("https://")):
            raise RepoError("remote URL must not contain a user name, password or token")
        return "ssh" if url.startswith("ssh://") else "https"
    if _SCP.match(url):
        return "ssh"
    if url.startswith("file:///") or url.startswith("/"):
        return "local"
    raise RepoError("remote URL must be ssh://, user@host:path, https:// or an absolute path")


def check_key_location(path: str, workspaces_dir: str) -> Path:
    """Rules on the path's text alone (the API runs in a container that cannot see host files;
    the worker runs `check_key_path` at every use): absolute, no '..', not where a sandbox can
    see it. Stricter than the file check: any `.claude*` or `.local/bin|share/claude|share/uv`
    part."""
    if len(path) > 500 or any(c in path for c in "\0\n\r"):
        raise RepoError("deploy key path is not allowed")
    p = Path(path)
    if not p.is_absolute() or ".." in p.parts:
        raise RepoError("deploy key path must be absolute")
    ws = Path(workspaces_dir)
    if p == ws or ws in p.parents:
        raise RepoError("deploy key must not live under the workspaces directory")
    text = p.as_posix() + "/"
    seen = any(part in (".claude", ".claude.json") for part in p.parts) or any(
        s in text for s in ("/.local/bin/", "/.local/share/claude/", "/.local/share/uv/")
    )
    if seen or any(p == Path(t) or Path(t) in p.parents for t in _SANDBOX_VISIBLE):
        raise RepoError("deploy key must not live where a sandbox can see it")
    return p


def check_key_path(path: str, workspaces_dir: str) -> str:
    """The key must be a private regular file (no link), owned by this user, outside every
    directory a sandbox mounts. Only its path is stored."""
    p = check_key_location(path, workspaces_dir)
    real = Path(os.path.realpath(p))
    ws = Path(os.path.realpath(workspaces_dir))
    if real == ws or ws in real.parents:
        raise RepoError("deploy key must not live under the workspaces directory")
    home = Path(os.path.realpath(Path.home()))
    # what the coder's Claude runtime binds from HOME (sandbox._claude_runtime) is visible too
    visible = [Path(t) for t in _SANDBOX_VISIBLE] + [home / h for h in _HOME_VISIBLE]
    for top in visible:
        if real == top or top in real.parents:
            raise RepoError("deploy key must not live where a sandbox can see it")
    try:
        st = os.lstat(p)
    except OSError:
        raise RepoError("deploy key file not found") from None
    if not stat.S_ISREG(st.st_mode) or real != p:
        raise RepoError("deploy key must be a regular file, not a link")
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RepoError("deploy key must be owned by the org user with mode 600")
    return str(p)


def check_spec(
    *,
    name: str,
    remote_url: str,
    deploy_key_path: str | None,
    default_branch: str,
    merge_mode: str,
    deploy_hook: bool,
    workspaces_dir: str,
    key_file: bool = True,  # False in the API container: location rules only (see above)
    repo_id: str | None = None,  # None = a new repository
) -> None:
    check_name(name)
    kind = remote_kind(remote_url)
    check_branch(default_branch)
    if merge_mode not in MERGE_MODES:
        raise RepoError("merge mode must be 'pr' or 'local-merge'")
    # D-055: an outside repository only ever gets a PR; ai-org alone is merged locally
    if (merge_mode == "local-merge") != (repo_id == AI_ORG_ID):
        raise RepoError(
            "ai-org is merged locally"
            if repo_id == AI_ORG_ID
            else "an outside repository gets a PR"
        )
    if deploy_hook and merge_mode != "local-merge":
        raise RepoError("only a local-merge repository can deploy itself")
    if deploy_key_path:
        if kind != "ssh":
            raise RepoError("a deploy key is only used with an SSH remote")
        if key_file:
            check_key_path(deploy_key_path, workspaces_dir)
        else:
            check_key_location(deploy_key_path, workspaces_dir)
