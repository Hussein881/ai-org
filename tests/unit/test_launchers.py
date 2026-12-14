"""S08: `AIORG_GATEWAY_MODE=off` must survive both host launchers; unset means live.

Each launcher is copied next to a stub interpreter and a stub env file, so nothing real starts."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

LAUNCHERS = [("run-worker.sh", []), ("gateway-host.sh", ["echo"]), ("gateway-host.sh", ["smoke"])]


@pytest.mark.parametrize(("script", "args"), LAUNCHERS)
@pytest.mark.parametrize(("given", "seen"), [("off", "off"), (None, "live"), ("fake", "fake")])
def test_launchers_keep_the_gateway_mode(tmp_path: Path, script, args, given, seen):
    (tmp_path / "scripts").mkdir()
    shutil.copy(Path("scripts") / script, tmp_path / "scripts" / script)
    (tmp_path / "scripts" / "host-env.sh").write_text("")
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\necho "mode=$AIORG_GATEWAY_MODE"\n')
    python.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    if given:
        env["AIORG_GATEWAY_MODE"] = given
    out = subprocess.run(
        ["bash", str(tmp_path / "scripts" / script), *args],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    ).stdout
    assert f"mode={seen}" in out.splitlines()
