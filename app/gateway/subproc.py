"""Run vendor CLIs in a scrubbed environment (the worker holds API keys; the CLIs must not)."""

import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import IO

from app.gateway.procs import REGISTRY
from app.gateway.redact import SECRET_NAME_RE
from app.gateway.types import ProviderError

ENV_ALLOW = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "TERM", "XDG_RUNTIME_DIR")
_DEFAULTS = {"USER": "aiorg", "LOGNAME": "aiorg", "LANG": "C.UTF-8", "TERM": "dumb"}
_SAFE_VALUE = re.compile(r"^[\w./:@+\-]{0,512}$")
_MAX_OUTPUT = 5_000_000
TIMEOUT_KILL_GRACE_S = 5.0


def scrubbed_env() -> dict[str, str]:
    """Allowlist copy of the environment. Names AND values are validated."""
    env: dict[str, str] = {}
    for name in ENV_ALLOW:
        value = os.environ.get(name, _DEFAULTS.get(name))
        if value is None:
            continue
        if name == "PATH":
            ok = all(_SAFE_VALUE.match(p) for p in value.split(":"))
        else:
            ok = bool(_SAFE_VALUE.match(value))
        if not ok:
            raise ProviderError("env_value_rejected")
        env[name] = value
    if any(SECRET_NAME_RE.match(k) for k in env):
        raise ProviderError("env_secret_name")
    return env


def _read_lines(stream: IO[str], buf: list[str], on_line: Callable[[str], None] | None) -> None:
    """Read to EOF; keep at most `_MAX_OUTPUT` characters; hand each line to `on_line`."""
    kept = 0
    try:
        for line in stream:
            if kept < _MAX_OUTPUT:
                buf.append(line[: _MAX_OUTPUT - kept])
                kept += len(line)
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001, S110 (a watcher bug must not break the call)
                    pass
    except (OSError, ValueError):
        pass


def _feed_text(stream: IO[str], data: str) -> None:
    try:
        stream.write(data)
    except OSError:
        pass
    finally:
        with suppress(OSError):
            stream.close()


def _run_streaming(
    argv: Sequence[str],
    stdin: str,
    timeout_s: float,
    env: dict[str, str],
    cwd: str,
    on_line: Callable[[str], None],
) -> tuple[int, str, str]:
    try:
        proc = REGISTRY.spawn(
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=cwd,
            shell=False,
        )
    except FileNotFoundError:
        raise ProviderError("binary_missing") from None
    assert proc.stdin and proc.stdout and proc.stderr  # noqa: S101 (all three are pipes)
    out: list[str] = []
    err: list[str] = []
    threads = [
        threading.Thread(target=_read_lines, args=(proc.stdout, out, on_line), daemon=True),
        threading.Thread(target=_read_lines, args=(proc.stderr, err, None), daemon=True),
        threading.Thread(target=_feed_text, args=(proc.stdin, stdin), daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        REGISTRY.terminate([proc], TIMEOUT_KILL_GRACE_S).join()
        REGISTRY.forget(proc)
        raise ProviderError("timeout") from None
    except BaseException:
        REGISTRY.terminate([proc], 0).join()
        REGISTRY.forget(proc)
        raise
    for t in threads:
        t.join(TIMEOUT_KILL_GRACE_S)
    if REGISTRY.forget(proc):
        raise ProviderError("killed")
    return proc.returncode, "".join(out), "".join(err)


def run_cli(
    argv: Sequence[str],
    stdin: str,
    timeout_s: float,
    on_line: Callable[[str], None] | None = None,
) -> tuple[int, str, str]:
    """No shell; prompt on stdin (never argv); empty temp cwd; killed on timeout. With `on_line`
    each stdout line is passed on as it arrives (S18: live tool steps)."""
    env = scrubbed_env()
    if on_line is not None:
        with tempfile.TemporaryDirectory(prefix="aiorg-cli-") as cwd:
            return _run_streaming(argv, stdin, timeout_s, env, cwd, on_line)
    with tempfile.TemporaryDirectory(prefix="aiorg-cli-") as cwd:
        try:
            proc = REGISTRY.spawn(
                list(argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=cwd,
                shell=False,
            )
        except FileNotFoundError:
            raise ProviderError("binary_missing") from None
        try:
            out, err = proc.communicate(stdin, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            REGISTRY.terminate([proc], TIMEOUT_KILL_GRACE_S).join()
            proc.communicate()
            REGISTRY.forget(proc)
            raise ProviderError("timeout") from None
        except BaseException:
            REGISTRY.terminate([proc], 0).join()
            REGISTRY.forget(proc)
            raise
        if REGISTRY.forget(proc):
            raise ProviderError("killed")
    return proc.returncode, out[:_MAX_OUTPUT], err[:_MAX_OUTPUT]


def env_is_clean() -> bool:
    """Run scripts/check-env-clean.sh under the scrubbed environment (launch-path guard)."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "check-env-clean.sh"
    if not script.exists():
        return False  # fail closed: live CLI calls need the guard script
    code, out, _ = run_cli(["bash", str(script)], "", 10)
    return code == 0 and out.strip() == "ENV_CLEAN"
