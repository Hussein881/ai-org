"""Unprivileged filesystem sandbox for coding workers and everything that touches their output.

bubblewrap with an allowlist of mounts (D-050): system files read-only, one work directory, empty
/tmp and HOME. Nothing under /srv/aiorg (secrets, other workspaces), /run (the Docker socket) or
the founder's home (the build repo and its .env) is mounted. The coder needs the API, so it keeps
the host network; test runs and git exports never get a network.

Anything that reads a coder's directory (git included: its config can run commands) runs in here.
"""

import os
import subprocess
from pathlib import Path

from app.gateway.procs import REGISTRY
from app.gateway.subproc import TIMEOUT_KILL_GRACE_S, scrubbed_env
from app.gateway.types import ProviderError

BWRAP = "/usr/bin/bwrap"
SANDBOX_TMP = "/tmp"  # noqa: S108 (a fresh tmpfs inside the sandbox, not the host's /tmp)
_MERGED = (("/bin", "usr/bin"), ("/sbin", "usr/sbin"), ("/lib", "usr/lib"), ("/lib64", "usr/lib64"))
# Claude CLI state that other sessions wrote (transcripts, history): hidden from the coder
_CLAUDE_HIDDEN_DIRS = (
    "projects",
    "todos",
    "shell-snapshots",
    "file-history",
    "plans",
    "session-env",
    "sessions",
    "debug",
    "tasks",
)
_CLAUDE_HIDDEN_FILES = ("history.jsonl",)
_MAX_OUTPUT = 5_000_000


class SandboxUnavailable(ProviderError):
    """bubblewrap is missing or refused to start: nothing runs unsandboxed."""

    def __init__(self) -> None:
        super().__init__("sandbox_unavailable", not_sent=True)


def available() -> bool:
    return os.access(BWRAP, os.X_OK)


def _workdir(path: str | Path) -> Path:
    wd = Path(path).resolve(strict=True)
    if not wd.is_dir() or len(wd.parts) < 3:  # never "/" or a top-level system directory
        raise ValueError(f"not a work directory: {wd}")
    return wd


def _claude_runtime(home: Path) -> list[str]:
    """The CLI binary (read-only) and its config dir (read-write: it keeps session state there),
    with other sessions' records covered."""
    a = [
        "--ro-bind-try",
        str(home / ".local/bin"),
        str(home / ".local/bin"),
        "--ro-bind-try",
        str(home / ".local/share/claude"),
        str(home / ".local/share/claude"),
    ]
    cfg = home / ".claude"
    if cfg.is_dir():
        a += ["--bind", str(cfg), str(cfg)]
        for d in _CLAUDE_HIDDEN_DIRS:
            if (cfg / d).is_dir():
                a += ["--tmpfs", str(cfg / d)]
        for f in _CLAUDE_HIDDEN_FILES:
            if (cfg / f).is_file():
                a += ["--ro-bind", "/dev/null", str(cfg / f)]
    if (home / ".claude.json").is_file():
        a += ["--bind", str(home / ".claude.json"), str(home / ".claude.json")]
    return a


def argv(
    workdir: str | Path,
    inner: list[str],
    *,
    network: bool,
    writable: bool = True,
    claude_runtime: bool = False,
    home: Path | None = None,
) -> list[str]:
    """The bwrap command line that runs `inner` with `workdir` as its only project directory."""
    wd = _workdir(workdir)
    home = home or Path.home()
    a = [BWRAP, "--die-with-parent", "--new-session", "--unshare-all"]
    if network:
        a.append("--share-net")
    a += ["--ro-bind", "/usr", "/usr"]
    for link, target in _MERGED:
        if os.path.islink(link):
            a += ["--symlink", target, link]
        elif os.path.isdir(link):
            a += ["--ro-bind", link, link]
    a += ["--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev", "--tmpfs", SANDBOX_TMP]
    if network:  # /etc/resolv.conf points into /run on systemd hosts
        a += ["--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve"]
    a += ["--tmpfs", str(home)]
    if claude_runtime:
        a += _claude_runtime(home)
    a += ["--bind" if writable else "--ro-bind", str(wd), str(wd)]
    a += [
        "--chdir",
        str(wd),
        "--setenv",
        "HOME",
        str(home),
        "--setenv",
        "TMPDIR",
        SANDBOX_TMP,
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--",
        *inner,
    ]
    return a


def run(
    workdir: str | Path,
    inner: list[str],
    *,
    timeout_s: float,
    network: bool = False,
    writable: bool = True,
    stdin: bytes = b"",
) -> tuple[int, bytes, bytes]:
    """Run `inner` in the sandbox; killed (whole process group) on timeout or a stop."""
    if not available():
        raise SandboxUnavailable()
    cmd = argv(workdir, inner, network=network, writable=writable)
    try:
        proc: subprocess.Popen[bytes] = REGISTRY.spawn(  # type: ignore[assignment]
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=scrubbed_env(),
            cwd="/",
            shell=False,
        )
    except FileNotFoundError:
        raise SandboxUnavailable() from None
    try:
        out, err = proc.communicate(stdin, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        REGISTRY.terminate([proc], TIMEOUT_KILL_GRACE_S).join()  # type: ignore[list-item]
        proc.communicate()
        REGISTRY.forget(proc)  # type: ignore[arg-type]
        raise ProviderError("timeout") from None
    except BaseException:
        REGISTRY.terminate([proc], 0).join()  # type: ignore[list-item]
        REGISTRY.forget(proc)  # type: ignore[arg-type]
        raise
    if REGISTRY.forget(proc):  # type: ignore[arg-type]
        raise ProviderError("killed")
    return proc.returncode, out[:_MAX_OUTPUT], err[:_MAX_OUTPUT]
