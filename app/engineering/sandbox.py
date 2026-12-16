"""Unprivileged filesystem and network sandbox for coding workers and everything that touches their
output (D-050).

bubblewrap with an allowlist of mounts: system files read-only, one work directory, an empty /tmp
and HOME. Nothing under /srv/aiorg (secrets, other workspaces), /run (the Docker socket) or the
founder's home (the build repo and its .env) is mounted. The coder needs the model API, so its run
gets a user-mode network (slirp4netns) with the host's loopback services blocked; test runs and git
exports get no network at all.

The coder's CLI sees its config dir through a throwaway overlay: whatever it writes there (hooks,
settings, credentials) vanishes when the run ends, so it can never plant anything that a later
unsandboxed session would load. It does see the CLI's sign-in (it needs it): documented in D-050.

Anything that reads a coder's directory (git included: its config can run commands) runs in here.
"""

import json
import os
import select
import shutil
import stat
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO

from app.gateway.procs import REGISTRY
from app.gateway.subproc import TIMEOUT_KILL_GRACE_S, scrubbed_env
from app.gateway.types import ProviderError

BWRAP = "/usr/bin/bwrap"
SLIRP = "slirp4netns"
SLIRP_DNS = "10.0.2.3"  # slirp4netns's built-in DNS forwarder
NET_SETUP_TIMEOUT_S = 10.0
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
    "paste-cache",
    "backups",
)
_CLAUDE_HIDDEN_FILES = ("history.jsonl",)
# S21: the toolchain a registered repository's install/lint/test commands use (uv and the Python
# builds it manages; a uv venv links to them by absolute path), bound read-only at the host path
# in every sandbox. Binaries only: no uv config, cache or credentials.
_TOOLCHAIN = (".local/bin/uv", ".local/bin/uvx", ".local/share/uv/python")
IN_SANDBOX_ENV = "AIORG_IN_SANDBOX"
_MAX_OUTPUT = 5_000_000
# Resource caps (a fork bomb or memory hog in the coder's tests must not take the host down).
# The process cap counts only this sandbox's processes (its own user namespace). The memory cap
# can't apply to the Claude CLI (Node reserves far more address space than it uses).
PRLIMIT = "/usr/bin/prlimit"
MAX_PROCS = 256
MAX_ADDRESS_SPACE = 2_000_000_000
TMPFS_BYTES = 256_000_000  # /tmp and HOME are tmpfs: host RAM
_DRAIN_S = 5.0  # after the program ends, how long to wait for the rest of its output


class SandboxUnavailable(ProviderError):
    """bubblewrap (or the sandbox network) is missing or refused to start: nothing runs
    unsandboxed."""

    def __init__(self) -> None:
        super().__init__("sandbox_unavailable", not_sent=True)


def available(network: bool = False) -> bool:
    """False inside a sandbox (S21: a repo's own tests run there and cannot nest one; tests
    that need it skip instead of failing)."""
    if os.environ.get(IN_SANDBOX_ENV) == "1":
        return False
    tools = os.access(BWRAP, os.X_OK) and os.access(PRLIMIT, os.X_OK)
    return tools and (not network or shutil.which(SLIRP) is not None)


def _workdir(path: str | Path) -> Path:
    wd = Path(path).resolve(strict=True)
    if not wd.is_dir() or len(wd.parts) < 3:  # never "/" or a top-level system directory
        raise ValueError(f"not a work directory: {wd}")
    return wd


def _claude_json_copy(home: Path, dest: Path) -> None:
    """A private copy of the CLI's account file, without other projects' records."""
    src = home / ".claude.json"
    if not src.is_file():
        return
    try:
        data = json.loads(src.read_text())
        if isinstance(data, dict):
            data.pop("projects", None)
        text = json.dumps(data)
    except (OSError, ValueError):
        return
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def _sessions_dir(path: str | Path, wd: Path) -> Path:
    """The host directory a task's CLI session lives in (S20). It must be a real directory with
    no symlink anywhere in its path, and outside the work directory: a directory the coder can
    reach could be swapped for a symlink, and the next run's bind would mount whatever it names
    (secrets) into the sandbox."""
    p = Path(os.path.abspath(path))
    try:
        st = os.lstat(p)
        real = p.resolve(strict=True)
    except OSError:
        raise ValueError("the session directory is missing") from None
    if not stat.S_ISDIR(st.st_mode) or real != p:
        raise ValueError("the session directory must be a real directory, not a link")
    if real == wd or wd in real.parents or real in wd.parents:
        raise ValueError("the session directory must be outside the work directory")
    return real


def _claude_runtime(home: Path, sessions: Path | None = None) -> list[str]:
    """The CLI binary (read-only) and its config dir behind a throwaway overlay, with other
    sessions' records covered. `sessions` (S20) is bound as the CLI's `projects` dir, so this
    task's own session survives the run; every other session stays hidden."""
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
        a += ["--overlay-src", str(cfg), "--tmp-overlay", str(cfg)]
        for d in _CLAUDE_HIDDEN_DIRS:
            if (cfg / d).is_dir() and not (sessions is not None and d == "projects"):
                a += ["--tmpfs", str(cfg / d)]
        for f in _CLAUDE_HIDDEN_FILES:
            if (cfg / f).is_file():
                a += ["--ro-bind", "/dev/null", str(cfg / f)]
    if sessions is not None:
        a += ["--bind", str(sessions), str(cfg / "projects")]
    return a


def argv(
    workdir: str | Path,
    inner: list[str],
    *,
    network: bool,
    writable: bool = True,
    claude_runtime: bool = False,
    home: Path | None = None,
    run_dir: Path | None = None,
    sessions_dir: str | Path | None = None,
    egress_dir: str | Path | None = None,
    cache_dir: str | Path | None = None,
    env: dict[str, str] | None = None,
    address_space: int = MAX_ADDRESS_SPACE,
) -> list[str]:
    """The bwrap command line that runs `inner` with `workdir` as its only project directory.

    `network` gives the sandbox its own network namespace for slirp4netns (see `run`); without a
    `run_dir` (made by `run`) HOME is an empty tmpfs and DNS is the host's (unreachable).
    `sessions_dir` (S20, Claude runtime only) keeps the CLI's session files across runs.
    S21 install step (no network of its own): `egress_dir` holds the package-index proxy's
    socket (bound at /egress), `cache_dir` is the task's package cache (bound at /cache), `env`
    names the proxy; `address_space` raises the address-space cap (Node reserves far more than
    it uses), it is never dropped for code from a task."""
    wd = _workdir(workdir)
    home = home or Path.home()
    sessions = None
    if sessions_dir is not None:
        if not claude_runtime:
            raise ValueError("a session directory needs the Claude runtime")
        sessions = _sessions_dir(sessions_dir, wd)
    extra: list[str] = []
    if egress_dir is not None:
        if network or claude_runtime:
            raise ValueError("the egress proxy is for the offline install step only")
        extra += ["--bind", str(_sessions_dir(egress_dir, wd)), "/egress"]
    if cache_dir is not None:
        cache = _sessions_dir(cache_dir, wd)
        extra += ["--bind", str(cache), "/cache"]
        env = {
            **(env or {}),
            "XDG_CACHE_HOME": "/cache",
            "UV_CACHE_DIR": "/cache/uv",
            "PIP_CACHE_DIR": "/cache/pip",
            "npm_config_cache": "/cache/npm",
        }
    setenv: list[str] = []
    for k, v in (env or {}).items():
        setenv += ["--setenv", k, v]
    a = [BWRAP, "--die-with-parent", "--new-session", "--unshare-all"]
    a += ["--ro-bind", "/usr", "/usr"]
    for link, target in _MERGED:
        if os.path.islink(link):
            a += ["--symlink", target, link]
        elif os.path.isdir(link):
            a += ["--ro-bind", link, link]
    a += ["--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev"]
    a += ["--size", str(TMPFS_BYTES), "--tmpfs", SANDBOX_TMP]
    if network and run_dir is not None:
        # /etc/resolv.conf usually points into /run (not mounted): give it slirp's resolver
        a += ["--ro-bind", str(run_dir / "resolv.conf"), os.path.realpath("/etc/resolv.conf")]
    if claude_runtime and run_dir is not None:
        a += ["--bind", str(run_dir / "home"), str(home)]
    else:
        a += ["--size", str(TMPFS_BYTES), "--tmpfs", str(home)]
    if claude_runtime:
        a += _claude_runtime(home, sessions)
    for t in _TOOLCHAIN:
        a += ["--ro-bind-try", str(home / t), str(home / t)]
    a += ["--bind" if writable else "--ro-bind", str(wd), str(wd)]
    a += extra + setenv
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
        "PATH",
        f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "UV_PYTHON_DOWNLOADS",
        "never",
        "--setenv",
        IN_SANDBOX_ENV,
        "1",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--",
        *_limits(claude_runtime, address_space),
        *inner,
    ]
    return a


def _limits(claude_runtime: bool, address_space: int = MAX_ADDRESS_SPACE) -> list[str]:
    caps = [f"--nproc={MAX_PROCS}"]
    if not claude_runtime:
        caps.append(f"--as={address_space}")
    return [PRLIMIT, *caps, "--"]


@contextmanager
def _make_run_dir(network: bool, claude_runtime: bool, home: Path) -> Iterator[Path]:
    """Per-run host files the sandbox gets: a resolver config and a throwaway HOME."""
    run_dir = Path(tempfile.mkdtemp(prefix="aiorg-sbx-"))
    try:
        if network:
            (run_dir / "resolv.conf").write_text(f"nameserver {SLIRP_DNS}\n")
        if claude_runtime:
            (run_dir / "home").mkdir(mode=0o700)
            _claude_json_copy(home, run_dir / "home" / ".claude.json")
        yield run_dir
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def _read_child_pid(fd: int) -> int:
    buf = b""
    while b"}" not in buf:
        chunk = os.read(fd, 4096)
        if not chunk:
            raise SandboxUnavailable()
        buf += chunk
    try:
        return int(json.loads(buf[: buf.index(b"}") + 1])["child-pid"])
    except (ValueError, KeyError):
        raise SandboxUnavailable() from None


def _start_net(pid: int) -> tuple[subprocess.Popen[bytes], int]:
    """slirp4netns into the sandbox's namespaces; host loopback blocked. Returns the process and
    the write end of its exit pipe (closing it, or this process dying, stops slirp4netns)."""
    ready_r, ready_w = os.pipe()
    exit_r, exit_w = os.pipe()
    try:
        slirp = subprocess.Popen(  # noqa: S603
            [
                SLIRP,
                "--configure",
                "--mtu=65520",
                "--disable-host-loopback",
                "--enable-seccomp",
                f"--userns-path=/proc/{pid}/ns/user",
                "--netns-type=path",
                "--ready-fd",
                str(ready_w),
                "--exit-fd",
                str(exit_r),
                f"/proc/{pid}/ns/net",
                "tap0",
            ],
            pass_fds=(ready_w, exit_r),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=scrubbed_env(),
            cwd="/",
        )
    except OSError:
        for fd in (ready_r, ready_w, exit_r, exit_w):
            os.close(fd)
        raise SandboxUnavailable() from None
    os.close(ready_w)
    os.close(exit_r)
    try:
        ok, _, _ = select.select([ready_r], [], [], NET_SETUP_TIMEOUT_S)
        if not ok or os.read(ready_r, 1) != b"1":
            raise SandboxUnavailable()
    except BaseException:
        os.close(exit_w)
        slirp.kill()
        slirp.wait()
        raise
    finally:
        os.close(ready_r)
    return slirp, exit_w


# a longer unfinished line is dropped from the live feed (not from `buf`); as large as the whole
# capture, so a final answer is never lost to this limit
_MAX_LINE = _MAX_OUTPUT


def _keep(
    stream: IO[bytes],
    buf: bytearray,
    limit: int,
    on_line: Callable[[str], None] | None = None,
) -> None:
    """Read `stream` to EOF, keeping its first `limit` bytes and dropping the rest. `on_line`
    (S18) gets each complete line as soon as it arrives; its errors are ignored."""
    fd = stream.fileno()
    parts: list[bytes] = []  # the unfinished line, joined only when its end arrives
    size = 0

    def hand(raw: bytes) -> None:
        if on_line is not None:
            with suppress(Exception):
                on_line(raw.decode("utf-8", errors="replace"))

    try:
        while chunk := os.read(fd, 65536):
            if (room := limit - len(buf)) > 0:
                buf += chunk[:room]
            if on_line is None:
                continue
            if b"\n" not in chunk:
                parts.append(chunk)
                size += len(chunk)
                if size > _MAX_LINE:
                    parts, size = [], 0
                continue
            *lines, rest = b"".join([*parts, chunk]).split(b"\n")
            for raw in lines:
                hand(raw)
            parts, size = ([rest], len(rest)) if rest else ([], 0)
        if parts:
            hand(b"".join(parts))
    except OSError:
        pass
    finally:
        stream.close()


def _feed(stream: IO[bytes], data: bytes) -> None:
    try:
        stream.write(data)
    except OSError:  # the program exited without reading it all
        pass
    finally:
        with suppress(OSError):
            stream.close()


class _Capture:
    """The program's output, read as it comes and capped in memory: an untrusted program that
    prints without end can't fill the worker's memory (`communicate` would buffer it all)."""

    def __init__(
        self,
        proc: subprocess.Popen[bytes],
        stdin: bytes,
        limit: int,
        on_line: Callable[[str], None] | None = None,
    ) -> None:
        assert proc.stdin and proc.stdout and proc.stderr  # noqa: S101 (all three are pipes)
        self.out, self.err = bytearray(), bytearray()
        self._threads = [
            threading.Thread(
                target=_keep, args=(proc.stdout, self.out, limit, on_line), daemon=True
            ),
            threading.Thread(target=_keep, args=(proc.stderr, self.err, limit), daemon=True),
            threading.Thread(target=_feed, args=(proc.stdin, stdin), daemon=True),
        ]
        for t in self._threads:
            t.start()

    def join(self) -> None:
        for t in self._threads:
            t.join(_DRAIN_S)


def run(
    workdir: str | Path,
    inner: list[str],
    *,
    timeout_s: float,
    network: bool = False,
    writable: bool = True,
    claude_runtime: bool = False,
    stdin: bytes = b"",
    home: Path | None = None,
    max_output: int = _MAX_OUTPUT,
    on_line: Callable[[str], None] | None = None,
    sessions_dir: str | Path | None = None,
    egress_dir: str | Path | None = None,
    cache_dir: str | Path | None = None,
    env: dict[str, str] | None = None,
    address_space: int = MAX_ADDRESS_SPACE,
) -> tuple[int, bytes, bytes]:
    """Run `inner` in the sandbox; killed (whole process group) on timeout or a stop. With
    `network`, the program starts only after its user-mode network is up (fails closed). Each
    output stream keeps at most `max_output` bytes (the rest is dropped as it arrives). `on_line`
    receives each complete stdout line as it arrives (S18)."""
    if not available(network):
        raise SandboxUnavailable()
    home = home or Path.home()
    with _make_run_dir(network, claude_runtime, home) as run_dir:
        cmd = argv(
            workdir,
            inner,
            network=network,
            writable=writable,
            claude_runtime=claude_runtime,
            home=home,
            run_dir=run_dir,
            sessions_dir=sessions_dir,
            egress_dir=egress_dir,
            cache_dir=cache_dir,
            env=env,
            address_space=address_space,
        )
        fds: list[int] = []
        info_r = info_w = blk_r = blk_w = -1
        if network:
            info_r, info_w = os.pipe()
            blk_r, blk_w = os.pipe()
            fds = [info_r, info_w, blk_r, blk_w]
            cmd[1:1] = ["--info-fd", str(info_w), "--block-fd", str(blk_r)]
        slirp: subprocess.Popen[bytes] | None = None
        slirp_exit = -1
        try:
            try:
                proc: subprocess.Popen[bytes] = REGISTRY.spawn(  # type: ignore[assignment]
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=scrubbed_env(),
                    cwd="/",
                    shell=False,
                    pass_fds=(info_w, blk_r) if network else (),
                )
            except FileNotFoundError:
                raise SandboxUnavailable() from None
            # bwrap waits on block-fd until the net is up
            cap = _Capture(proc, stdin, max_output, on_line)
            try:
                if network:
                    fds = [info_r, blk_w]
                    os.close(info_w)
                    os.close(blk_r)
                    slirp, slirp_exit = _start_net(_read_child_pid(info_r))
                    os.write(blk_w, b"1")
                    fds = [info_r]
                    os.close(blk_w)
                proc.wait(timeout=timeout_s)
                cap.join()
            except subprocess.TimeoutExpired:
                REGISTRY.terminate([proc], TIMEOUT_KILL_GRACE_S).join()  # type: ignore[list-item]
                cap.join()
                REGISTRY.forget(proc)  # type: ignore[arg-type]
                raise ProviderError("timeout") from None
            except BaseException:
                REGISTRY.terminate([proc], 0).join()  # type: ignore[list-item]
                cap.join()
                REGISTRY.forget(proc)  # type: ignore[arg-type]
                raise
        finally:
            for fd in fds:
                with suppress(OSError):
                    os.close(fd)
            if slirp is not None:
                os.close(slirp_exit)
                try:
                    slirp.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    slirp.kill()
                    slirp.wait()
    if REGISTRY.forget(proc):  # type: ignore[arg-type]
        raise ProviderError("killed")
    return proc.returncode, bytes(cap.out), bytes(cap.err)
