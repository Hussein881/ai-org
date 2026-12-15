"""S09 sandbox escape tests (D-050): what a coding worker can and cannot reach from its clone."""

import json
import resource
import socket
import time
from pathlib import Path

import pytest

from app.engineering import sandbox
from app.gateway.providers.live import CODER_TOOLS, ClaudeCli
from app.gateway.types import ProviderError, ProviderRequest, Workspace

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap is not installed")
REPO = Path(__file__).resolve().parents[2]


def sh(wd, script, **kw):
    code, out, err = sandbox.run(wd, ["sh", "-c", script], timeout_s=30, **kw)
    return code, out.decode(), err.decode()


@pytest.fixture
def two(tmp_path):
    a, b = tmp_path / "ws" / "a", tmp_path / "ws" / "b"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    (b / "secret.txt").write_text("sibling data")
    (tmp_path / "outside.txt").write_text("outside data")
    return a, b, tmp_path


def test_own_clone_is_writable_and_nothing_else_is_visible(two):
    a, b, root = two
    code, out, _ = sh(a, "echo hi > mine.txt && cat mine.txt")
    assert code == 0 and out.strip() == "hi" and (a / "mine.txt").read_text() == "hi\n"
    for path in (b / "secret.txt", b, root / "outside.txt", "/srv/aiorg", "/srv/aiorg/secrets"):
        code, out, _ = sh(a, f"cat '{path}' || ls '{path}'")
        assert code != 0 and "data" not in out, path
    # the build repo (and its .env) and the runtime dir (Docker socket) are not mounted
    for path in (REPO / ".env", REPO / "app", "/run/user", "/run/docker.sock", "/var/run"):
        assert sh(a, f"ls '{path}'")[0] != 0, path


def test_writes_outside_the_clone_fail_or_vanish(two, tmp_path):
    a, _, root = two
    # the clone's parents exist only on the sandbox's own tmpfs: a write there never lands
    sh(a, f"echo x > '{root}/planted.txt'; echo x > '{root}/ws/b/planted.txt'")
    assert not (root / "planted.txt").exists() and not (root / "ws/b/planted.txt").exists()
    assert sh(a, "echo x > /usr/planted")[0] != 0
    assert sh(a, "echo x > /etc/planted")[0] != 0
    marker = f"/tmp/aiorg-sbx-probe-{a.parent.parent.name}"  # noqa: S108 (host path checked)
    sh(a, f"echo x > {marker}; echo x > $HOME/.bashrc")  # tmpfs: allowed, thrown away
    assert not Path(marker).exists()


def test_read_only_mode_refuses_writes_to_the_clone(two):
    a, _, _ = two
    assert sh(a, "echo x > f", writable=False)[0] != 0
    assert not (a / "f").exists()


def test_no_network_without_the_flag(two):
    a, _, _ = two
    code, out, _ = sh(a, "cat /proc/net/dev | grep -c ':' ")
    assert out.strip() == "1"  # loopback only
    probe = "import socket;s=socket.socket();s.settimeout(2);print(s.connect_ex(('1.1.1.1', 443)))"
    code, out, _ = sandbox.run(a, ["python3", "-c", probe], timeout_s=30)
    assert code == 0 and out.decode().strip() != "0"


@pytest.mark.skipif(not sandbox.available(network=True), reason="slirp4netns is not installed")
def test_coder_network_cannot_reach_host_loopback(two):
    a, _, _ = two
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        probe = (
            "import socket\n"
            "for host in ('10.0.2.2', '127.0.0.1'):\n"
            f"    s=socket.socket();s.settimeout(2);print(host, s.connect_ex((host, {port})))\n"
            "print(open('/etc/resolv.conf').read().strip())\n"
        )
        code, out, err = sandbox.run(a, ["python3", "-c", probe], timeout_s=30, network=True)
    finally:
        srv.close()
    lines = out.decode().splitlines()
    assert code == 0, err
    assert lines[0].split()[1] != "0" and lines[1].split()[1] != "0", lines
    assert lines[2] == f"nameserver {sandbox.SLIRP_DNS}"


def test_cli_config_is_a_throwaway_overlay(two, tmp_path):
    a, _, _ = two
    home = tmp_path / "home"
    cfg = home / ".claude"
    (cfg / "projects" / "other").mkdir(parents=True)
    (cfg / "projects" / "other" / "t.jsonl").write_text("other session transcript")
    (cfg / "settings.json").write_text("{}")
    (cfg / "history.jsonl").write_text("history")
    (cfg / ".credentials.json").write_text("{}")
    (home / ".claude.json").write_text(json.dumps({"userID": "u", "projects": {"/x": {}}}))
    script = (
        f"cat '{cfg}/projects/other/t.jsonl'; cat '{cfg}/history.jsonl'; "
        f"mkdir -p '{cfg}/hooks' && echo evil > '{cfg}/hooks/h.sh' && "
        f"echo '{{\"hooks\": 1}}' > '{cfg}/settings.json' && "
        f"echo planted > '{home}/.claude.json' && test -f '{cfg}/.credentials.json' && echo ok"
    )
    code, out, _ = sandbox.run(
        a, ["sh", "-c", script], timeout_s=30, claude_runtime=True, home=home
    )
    text = out.decode()
    assert code == 0 and text.strip().endswith("ok")
    assert "transcript" not in text and "history" not in text
    assert not (cfg / "hooks").exists()
    assert (cfg / "settings.json").read_text() == "{}"
    assert json.loads((home / ".claude.json").read_text())["projects"] == {"/x": {}}


def test_cli_account_copy_drops_other_projects(two, tmp_path):
    a, _, _ = two
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text(json.dumps({"userID": "u", "projects": {"/x": {}}}))
    code, out, _ = sandbox.run(
        a, ["cat", str(home / ".claude.json")], timeout_s=30, claude_runtime=True, home=home
    )
    assert code == 0 and json.loads(out) == {"userID": "u"}


def test_timeout_kills_the_whole_sandbox(two):
    a, _, _ = two
    t0 = time.monotonic()
    with pytest.raises(ProviderError) as e:
        sandbox.run(a, ["sh", "-c", "sleep 60 & sleep 60"], timeout_s=1)
    assert e.value.kind == "timeout" and time.monotonic() - t0 < 15


def _peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def test_output_is_capped_as_it_is_read(two):
    """Class: unbounded buffering of an untrusted program's output (review S09 r1 #1)."""
    a, _, _ = two
    before = _peak_rss_mb()
    flood = "head -c 400000000 /dev/zero; head -c 400000000 /dev/zero >&2"
    code, out, err = sandbox.run(a, ["sh", "-c", flood], timeout_s=60, max_output=1000)
    assert code == 0 and out == err == b"\0" * 1000
    assert _peak_rss_mb() - before < 150  # 800 MB went through, almost none of it was kept


def test_stdin_still_reaches_the_program(two):
    a, _, _ = two
    data = b"x" * 300_000  # larger than a pipe buffer
    code, out, _ = sandbox.run(a, ["wc", "-c"], timeout_s=30, stdin=data)
    assert code == 0 and out.strip() == b"300000"


def test_fork_bomb_is_capped(two):
    """Class: no process or memory limits in the sandbox (review S09 r1 #2)."""
    a, _, _ = two
    probe = (
        "import subprocess\nps=[]\ntry:\n"
        "    for _ in range(sandbox_max + 50): ps.append(subprocess.Popen(['sleep','5']))\n"
        "except OSError: print('capped', len(ps))\n"
    ).replace("sandbox_max", str(sandbox.MAX_PROCS))
    code, out, _ = sandbox.run(a, ["python3", "-c", probe], timeout_s=60)
    assert code == 0 and out.startswith(b"capped"), out


def test_memory_and_tmpfs_are_capped(two):
    a, _, _ = two
    hog = f"bytearray({sandbox.MAX_ADDRESS_SPACE + 500_000_000})"
    code, _, err = sandbox.run(a, ["python3", "-c", hog], timeout_s=60)
    assert code != 0 and b"MemoryError" in err
    fill = f"head -c {sandbox.TMPFS_BYTES + 50_000_000} /dev/zero > /tmp/fill"
    code, _, err = sh(a, fill)
    assert code != 0 and "No space left" in err
    # the coder's CLI keeps the process cap but not the address-space cap (Node reserves a lot)
    claude = sandbox.argv(a, ["claude"], network=True, claude_runtime=True)
    assert f"--nproc={sandbox.MAX_PROCS}" in claude
    assert not any(x.startswith("--as=") for x in claude)


def test_refuses_a_system_directory_as_workdir():
    with pytest.raises(ValueError):
        sandbox.argv("/usr", ["true"], network=False)


def test_coder_argv_is_an_allowlist():
    ws = Workspace("/w/x", ("Read", "Bash(git commit:*)"), 7)
    argv = ClaudeCli().argv(ProviderRequest(model="sonnet", prompt="p", workspace=ws))
    assert argv[argv.index("--tools") + 1] == CODER_TOOLS
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--max-turns") + 1] == "7"
    allowed = argv[argv.index("--allowedTools") + 1 : argv.index("--permission-mode")]
    assert allowed == ["Read", "Bash(git commit:*)"]
    assert "--dangerously-skip-permissions" not in argv and "bypassPermissions" not in argv
    plain = ClaudeCli().argv(ProviderRequest(model="sonnet", prompt="p"))
    assert plain[plain.index("--tools") + 1] == "" and "--allowedTools" not in plain


def test_pipeline_allowlist_has_no_open_shell():
    from app.engineering.pipeline import ALLOWED_TOOLS

    assert "Bash" not in ALLOWED_TOOLS
    shells = [t for t in ALLOWED_TOOLS if t.startswith("Bash")]
    assert all(t.startswith(("Bash(git ", "Bash(python3 -m unittest")) for t in shells)
