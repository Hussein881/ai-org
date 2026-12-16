"""S20 warm repair: the coder's CLI session is kept per task in a host-owned directory bound into
the sandbox, and resumed by the same id. Real bubblewrap; a fake `claude` script stands in for the
CLI and does what the real one does with `--session-id` / `--resume`: it writes or appends its
transcript under `~/.claude/projects/<project>/<id>.jsonl`."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.engineering import pipeline, sandbox, workspace
from app.gateway.providers.live import CODER_TOOLS, READ_ONLY_TOOLS, ClaudeCli, _denials
from app.gateway.types import ProviderRequest, Workspace

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap is not installed")
TASK = "0b5c6a3e-2f61-4d7a-9a1b-3c4d5e6f7081"

# the fake CLI: finds the session flag in its argv and writes the transcript where the real CLI
# keeps it; prints which flag it got so the test can check the argv the provider built
FAKE_CLI = r"""#!/bin/sh
mode=none; sid=""
while [ $# -gt 0 ]; do
  case "$1" in
    --session-id) mode=new; sid="$2"; shift ;;
    --resume) mode=resume; sid="$2"; shift ;;
  esac
  shift
done
cat >/dev/null
dir="$HOME/.claude/projects/-work"
mkdir -p "$dir"
if [ "$mode" = resume ] && [ ! -f "$dir/$sid.jsonl" ]; then echo "no session $sid"; exit 1; fi
if [ "$mode" = new ] && [ -f "$dir/$sid.jsonl" ]; then echo "id $sid in use"; exit 1; fi
echo "{\"turn\": \"$mode\"}" >> "$dir/$sid.jsonl"
echo "$mode $sid $(wc -l < "$dir/$sid.jsonl")"
"""


@pytest.fixture
def setup(tmp_path):
    s = SimpleNamespace(workspaces_dir=str(tmp_path / "ws"))
    wd = tmp_path / "ws" / TASK
    wd.mkdir(parents=True)
    (wd / "claude").write_text(FAKE_CLI)
    (wd / "claude").chmod(0o755)
    home = tmp_path / "home"
    (home / ".claude" / "projects" / "other").mkdir(parents=True)
    (home / ".claude" / "projects" / "other" / "t.jsonl").write_text("another session")
    return s, wd, home


def _round(s, wd: Path, home: Path) -> tuple[Workspace, str]:
    """One coder round as `pipeline._code` builds it, run through the fake CLI."""
    sid = pipeline.session_id(TASK)
    warm = workspace.has_session(s, TASK, sid)
    ws = Workspace(
        str(wd),
        pipeline.ALLOWED_TOOLS,
        5,
        session_id=sid,
        resume=warm,
        session_dir=str(workspace.session_dir(s, TASK)),
    )
    argv = ClaudeCli().argv(ProviderRequest(model="sonnet", prompt="p", workspace=ws))
    code, out, err = sandbox.run(
        wd,
        [str(wd / "claude"), *argv[1:]],
        timeout_s=30,
        claude_runtime=True,
        home=home,
        sessions_dir=ws.session_dir,
    )
    assert code == 0, (out, err)
    return ws, out.decode().strip()


def test_resume_uses_the_same_session_id_and_the_session_survives_between_rounds(setup):
    s, wd, home = setup
    ws1, out1 = _round(s, wd, home)
    sid = pipeline.session_id(TASK)
    assert ws1.resume is False and out1 == f"new {sid} 1"  # round 1: --session-id
    stored = Path(s.workspaces_dir) / f"{TASK}.session" / "-work" / f"{sid}.jsonl"
    assert stored.is_file()  # kept on the host, outside the clone
    assert not any(wd.rglob("*.jsonl"))
    ws2, out2 = _round(s, wd, home)
    assert ws2.resume is True and out2 == f"resume {sid} 2"  # round 2: --resume, same id
    assert pipeline.session_id(TASK) == sid  # derived from the task: stable across workers
    workspace.drop_session(s, TASK)
    assert not stored.parent.parent.exists()
    _, out3 = _round(s, wd, home)  # after the task ended (a Retry): a fresh session, same id
    assert out3 == f"new {sid} 1"


def test_other_sessions_stay_hidden_when_the_task_session_is_bound(setup):
    s, wd, home = setup
    sessions = workspace.session_dir(s, TASK)
    code, out, _ = sandbox.run(
        wd,
        ["sh", "-c", f"ls '{home}/.claude/projects'; cat '{home}/.claude/projects/other/t.jsonl'"],
        timeout_s=30,
        claude_runtime=True,
        home=home,
        sessions_dir=sessions,
    )
    assert b"another session" not in out and b"other" not in out


def test_a_session_dir_that_is_a_link_or_inside_the_clone_is_refused(setup, tmp_path):
    s, wd, home = setup
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "key").write_text("top secret")
    link = Path(s.workspaces_dir) / f"{TASK}.session"
    link.symlink_to(secrets)  # what a coder could plant if the dir were reachable from its clone
    for bad in (link, wd / ".git" / "session", wd):
        if bad != link:
            bad.mkdir(parents=True, exist_ok=True)
        with pytest.raises(ValueError):
            sandbox.argv(wd, ["true"], network=False, claude_runtime=True, sessions_dir=bad)
    # a link anywhere in the path is refused too, not only the last component
    (tmp_path / "ws" / "real.session").mkdir()
    via = tmp_path / "via"
    via.symlink_to(tmp_path / "ws")
    with pytest.raises(ValueError, match="not a link"):
        sandbox.argv(
            wd, ["true"], network=False, claude_runtime=True, sessions_dir=via / "real.session"
        )
    ok = sandbox.argv(
        wd,
        ["true"],
        network=False,
        claude_runtime=True,
        sessions_dir=tmp_path / "ws" / "real.session",
    )
    assert str(tmp_path / "ws" / "real.session") in ok  # a real sibling directory is bound
    with pytest.raises(ValueError):  # only the Claude runtime has a session
        sandbox.argv(wd, ["true"], network=False, sessions_dir=tmp_path)
    # the pipeline never treats a link as a session, and dropping it removes only the link
    assert workspace.has_session(s, TASK, pipeline.session_id(TASK)) is False
    workspace.drop_session(s, TASK)
    assert not os.path.lexists(link) and (secrets / "key").read_text() == "top secret"


def test_argv_session_flags_and_read_only_tools():
    base = dict(path="/w", allowed_tools=("Read",), max_turns=3)
    argv = ClaudeCli().argv(ProviderRequest(model="m", prompt="p", workspace=Workspace(**base)))
    assert "--no-session-persistence" in argv and "--resume" not in argv
    assert argv[argv.index("--tools") + 1] == CODER_TOOLS
    new = Workspace(**base, session_id="abc", session_dir="/s")
    argv = ClaudeCli().argv(ProviderRequest(model="m", prompt="p", workspace=new))
    assert argv[argv.index("--session-id") + 1] == "abc"
    assert "--no-session-persistence" not in argv and "--resume" not in argv
    res = Workspace(**base, session_id="abc", resume=True, session_dir="/s")
    argv = ClaudeCli().argv(ProviderRequest(model="m", prompt="p", workspace=res))
    assert argv[argv.index("--resume") + 1] == "abc" and "--session-id" not in argv
    ro = Workspace(**base, writable=False)
    argv = ClaudeCli().argv(ProviderRequest(model="m", prompt="p", workspace=ro))
    assert argv[argv.index("--tools") + 1] == READ_ONLY_TOOLS
    assert "Edit" not in READ_ONLY_TOOLS and "Write" not in READ_ONLY_TOOLS


def test_permission_denials_are_tool_names_only():
    event = {
        "type": "result",
        "result": "done",
        "permission_denials": [
            {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "cat /secret"}},
            {"tool_name": "Write", "tool_input": {"file_path": "/x", "content": "y"}},
            {"no_name": True},
            "junk",
        ],
    }
    assert _denials(event) == ("Bash", "Write")
    assert _denials({"permission_denials": "x"}) == () and _denials({}) == ()


def test_claude_cli_call_reports_denials(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    out = json.dumps(
        {"type": "result", "result": "ok", "permission_denials": [{"tool_name": "WebFetch"}]}
    )
    (tmp_path / "out.json").write_text(out)
    exe = bindir / "claude"
    exe.write_text(f"#!/usr/bin/env bash\ncat >/dev/null\ncat {tmp_path / 'out.json'}\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    r = ClaudeCli().call(ProviderRequest(model="m", prompt="p", timeout_s=10))
    assert r.text == "ok" and r.denials == ("WebFetch",)
