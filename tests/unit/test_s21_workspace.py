"""S21: registered repositories. Workspace isolation, deploy-key reach, the install step's
package-index-only network, merge and PR results against local "remote" fixtures. Real git and
the real sandbox; no database."""

import socket
import subprocess
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.engineering import egress, repos, sandbox, workspace
from app.engineering.repos import RepoError, RepoSpec

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap sandbox unavailable")


def g(cwd, *args):
    return (
        subprocess.run(
            ["git", *args],  # noqa: S607
            cwd=cwd,
            check=True,
            capture_output=True,
            env=workspace._env(),
        )
        .stdout.decode()
        .strip()
    )


def make_remote(tmp_path, bare=False):
    """A local 'remote' with main (README, CLAUDE.md) and an unrelated branch."""
    work = tmp_path / "remote-work"
    work.mkdir()
    g(work, "init", "-q", "-b", "main")
    (work / "README.md").write_text("hello\n")
    (work / "CLAUDE.md").write_text("Always run the tests.\n")
    g(work, "add", "-A")
    g(work, "commit", "-q", "-m", "init")
    g(work, "checkout", "-q", "-b", "secret-feature")
    (work / "secret.txt").write_text("not for tasks\n")
    g(work, "add", "-A")
    g(work, "commit", "-q", "-m", "secret")
    g(work, "checkout", "-q", "main")
    if not bare:
        return work
    remote = tmp_path / "remote.git"
    g(tmp_path, "clone", "-q", "--bare", str(work), str(remote))
    return remote


def spec(url, **kw):
    base = dict(
        id=str(uuid.uuid4()),
        name="demo",
        remote_url=str(url),
        deploy_key_path=None,
        default_branch="main",
        install_cmd="",
        lint_cmd="",
        test_cmd="true",
        merge_mode="local-merge",
        deploy_hook=False,
    )
    return RepoSpec(**{**base, **kw})


@pytest.fixture
def s(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return SimpleNamespace(
        workspaces_dir=str(ws),
        toy_repo_seed="fixtures/toy_repo",
        install_timeout_s=60.0,
        qa_test_timeout_s=60.0,
    )


def in_box(wd, script):
    code, out, err = sandbox.run(wd, ["/bin/sh", "-c", script], timeout_s=30)
    return code, (out + err).decode()


def commit_in_clone(wd, name, text):
    code, out = in_box(wd, f"echo {text} > {name} && git add -A && git commit -q -m {name}")
    assert code == 0, out


# ---- isolation ------------------------------------------------------------------------------
def test_a_task_clone_reaches_only_the_default_branch(s, tmp_path):
    repo = spec(make_remote(tmp_path))
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    wa = workspace.ensure_clone(s, a, repo)
    commit_in_clone(wa, "a.txt", "task-a-work")
    sha_a = workspace.export_head(s, a, repo)
    bare = workspace.bare_for(s, repo)
    assert g(bare, "rev-parse", f"refs/heads/{workspace.branch_for(a)}") == sha_a

    wb = workspace.ensure_clone(s, b, repo)
    code, out = in_box(wb, "git branch -a; git remote; git cat-file -e " + sha_a + " || echo GONE")
    assert "GONE" in out, out  # task A's commit is not in B's object store
    assert workspace.branch_for(a) not in out and "secret-feature" not in out
    assert "origin" not in out  # no remote to fetch anything else through
    assert not (wb / "a.txt").exists() and not (wb / "secret.txt").exists()
    assert (wb / ".git").is_dir()  # a real clone, not a worktree pointing into the bare
    code, out = in_box(wb, f"ls {bare} 2>&1; ls {wa} 2>&1")
    assert "No such file" in out  # neither the bare cache nor A's clone is mounted


def test_the_bare_cache_keeps_unpublished_merges_and_refuses_divergence(s, tmp_path):
    remote = make_remote(tmp_path)
    repo = spec(remote)
    bare = workspace.ensure_bare(s, repo)
    tid = str(uuid.uuid4())
    commit_in_clone(workspace.ensure_clone(s, tid, repo), "x.txt", "x")
    workspace.export_head(s, tid, repo)
    merged = workspace.merge_local(s, tid, repo)  # remote is a checked-out working copy
    workspace.ensure_bare(s, repo)  # refresh: the remote is behind, our merge is kept
    assert g(bare, "rev-parse", "refs/heads/main") == merged
    (remote / "other.txt").write_text("diverge\n")
    g(remote, "add", "-A")
    g(remote, "commit", "-q", "-m", "someone else")
    with pytest.raises(workspace.WorkspaceError, match="diverged"):
        workspace.ensure_bare(s, repo)


def test_a_refresh_never_loses_a_concurrent_merge(s, tmp_path, monkeypatch):
    """R1 #2: a refresh reads main, then moves it; a merge landing in between must survive."""
    remote = make_remote(tmp_path, bare=True)
    repo = spec(remote)
    tid = str(uuid.uuid4())
    commit_in_clone(workspace.ensure_clone(s, tid, repo), "x.txt", "x")
    workspace.export_head(s, tid, repo)
    other = tmp_path / "other"  # someone else moves the remote's main ahead
    g(tmp_path, "clone", "-q", str(remote), str(other))
    (other / "up.txt").write_text("upstream\n")
    g(other, "add", "-A")
    g(other, "-c", "user.name=u", "-c", "user.email=u@x", "commit", "-q", "-m", "up")
    g(other, "push", "-q", "origin", "main")

    real, paused, merged = workspace._is_ancestor, threading.Event(), threading.Event()

    def slow(bare, a, b):
        if threading.current_thread().name == "refresh" and not paused.is_set():
            paused.set()  # the refresh has read main; let the merge try to land now
            merged.wait(timeout=3)
        return real(bare, a, b)

    monkeypatch.setattr(workspace, "_is_ancestor", slow)
    errors: list[Exception] = []

    def refresh():
        try:
            workspace.ensure_bare(s, repo)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=refresh, name="refresh")
    t.start()
    assert paused.wait(timeout=30)
    new = workspace.merge_local(s, tid, repo)
    merged.set()
    t.join(timeout=60)
    assert not errors, errors
    bare = workspace.bare_for(s, repo)
    main = g(bare, "rev-parse", "refs/heads/main")
    names = set(g(bare, "ls-tree", "--name-only", main).split())
    assert {"x.txt", "up.txt"} <= names, (main, new, names)  # neither the merge nor upstream lost


def test_an_unpublishable_merge_is_kept_on_an_org_branch_in_the_live_tree(s, tmp_path):
    """R1 #5: a checked-out local remote refuses the push to main; the merge goes to org/main, and
    the divergence message says how to bring it in."""
    remote = make_remote(tmp_path)
    repo = spec(remote)
    tid = str(uuid.uuid4())
    commit_in_clone(workspace.ensure_clone(s, tid, repo), "x.txt", "x")
    workspace.export_head(s, tid, repo)
    merged = workspace.merge_local(s, tid, repo)
    assert g(remote, "rev-parse", "refs/heads/org/main") == merged
    assert g(remote, "rev-parse", "refs/heads/main") != merged  # the live checkout is untouched
    (remote / "other.txt").write_text("diverge\n")
    g(remote, "add", "-A")
    g(remote, "commit", "-q", "-m", "someone else")
    with pytest.raises(workspace.WorkspaceError, match="org/main"):
        workspace.ensure_bare(s, repo)
    g(remote, "-c", "user.name=u", "-c", "user.email=u@x", "merge", "-q", "--no-edit", "org/main")
    workspace.ensure_bare(s, repo)  # brought in by hand: the refresh works again


# ---- results --------------------------------------------------------------------------------
def test_pr_mode_pushes_the_task_branch_to_the_remote_fixture(s, tmp_path):
    remote = make_remote(tmp_path, bare=True)
    repo = spec(remote, merge_mode="pr")
    tid = str(uuid.uuid4())
    commit_in_clone(workspace.ensure_clone(s, tid, repo), "feature.txt", "f")
    sha = workspace.export_head(s, tid, repo)
    assert workspace.push_branch(s, tid, repo) == sha
    assert g(remote, "rev-parse", f"refs/heads/{workspace.branch_for(tid)}") == sha
    assert g(remote, "rev-parse", "refs/heads/main") != sha  # never merged


def test_local_merge_fast_forwards_then_merges_and_publishes(s, tmp_path):
    remote = make_remote(tmp_path, bare=True)
    repo = spec(remote)
    t1, t2 = str(uuid.uuid4()), str(uuid.uuid4())
    w1 = workspace.ensure_clone(s, t1, repo)
    w2 = workspace.ensure_clone(s, t2, repo)
    commit_in_clone(w1, "one.txt", "1")
    commit_in_clone(w2, "two.txt", "2")
    sha1 = workspace.export_head(s, t1, repo)
    workspace.export_head(s, t2, repo)
    assert workspace.merge_local(s, t1, repo) == sha1  # fast-forward
    merged = workspace.merge_local(s, t2, repo)  # main moved: a merge commit
    assert g(remote, "rev-parse", "refs/heads/main") == merged
    assert set(g(remote, "ls-tree", "--name-only", merged).split()) >= {"one.txt", "two.txt"}


def test_a_conflicting_branch_is_not_merged(s, tmp_path):
    remote = make_remote(tmp_path, bare=True)
    repo = spec(remote)
    t1, t2 = str(uuid.uuid4()), str(uuid.uuid4())
    w1, w2 = workspace.ensure_clone(s, t1, repo), workspace.ensure_clone(s, t2, repo)
    commit_in_clone(w1, "README.md", "one")
    commit_in_clone(w2, "README.md", "two")
    workspace.export_head(s, t1, repo)
    workspace.export_head(s, t2, repo)
    before = workspace.merge_local(s, t1, repo)
    with pytest.raises(workspace.WorkspaceError, match="merge cleanly"):
        workspace.merge_local(s, t2, repo)
    assert g(remote, "rev-parse", "refs/heads/main") == before


def test_repo_claude_md_comes_from_the_trusted_default_branch(s, tmp_path):
    repo = spec(make_remote(tmp_path))
    workspace.ensure_bare(s, repo)
    assert workspace.claude_md(s, repo) == "Always run the tests.\n"
    assert workspace.claude_md(s, repos.TOY) == ""


# ---- remote and key rules -------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    ["ext::sh -c touch% /tmp/pwned", "-uhelp", "fd::3", "git://x/y", "http://x/y", "rel/path"],
)
def test_unsafe_remote_urls_are_refused(url):
    with pytest.raises(RepoError):
        repos.remote_kind(url)


def test_git_is_limited_to_safe_transports_and_the_repos_own_key(tmp_path, s):
    key = tmp_path / "k"
    key.write_text("x")
    key.chmod(0o600)
    repo = spec("git@github.com:o/r.git", deploy_key_path=str(key))
    env = workspace.remote_env(repo, s.workspaces_dir)
    assert env["GIT_ALLOW_PROTOCOL"] == "file:ssh:https"
    for want in ("IdentitiesOnly=yes", "IdentityAgent=none", "BatchMode=yes", str(key)):
        assert want in env["GIT_SSH_COMMAND"]
    key.chmod(0o644)  # loosened after registration: checked again at use, refused
    with pytest.raises(workspace.WorkspaceError, match="mode 600"):
        workspace.remote_env(repo, s.workspaces_dir)


def test_a_key_where_the_coders_cli_runtime_is_bound_is_refused(tmp_path, s, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for rel in (".claude/k", ".local/bin/k", ".local/share/claude/k", ".local/share/uv/python/k"):
        key = tmp_path / "home" / rel
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text("x")
        key.chmod(0o600)
        with pytest.raises(RepoError, match="sandbox can see"):
            repos.check_key_path(str(key), s.workspaces_dir)


def test_a_key_location_under_the_uv_toolchain_is_refused(s):
    with pytest.raises(RepoError, match="sandbox can see"):
        repos.check_key_location("/home/x/.local/share/uv/python/k", s.workspaces_dir)


def test_sandboxes_get_the_uv_toolchain_read_only_and_cannot_nest(tmp_path, monkeypatch):
    a = sandbox.argv(tmp_path, ["true"], network=False, home=Path("/home/h"))
    for rel in (".local/bin/uv", ".local/share/uv/python"):
        i = a.index(f"/home/h/{rel}")
        assert a[i - 1] == "--ro-bind-try" and a[i + 1] == f"/home/h/{rel}"
    assert "/home/h/.local/share/uv" not in a  # no uv config, cache or credentials
    i = a.index("PATH")
    assert a[i - 1] == "--setenv" and a[i + 1].startswith("/home/h/.local/bin:")
    assert a[a.index(sandbox.IN_SANDBOX_ENV) + 1] == "1"
    monkeypatch.setenv(sandbox.IN_SANDBOX_ENV, "1")
    assert not sandbox.available() and not sandbox.available(network=True)


@pytest.mark.skipif(not (Path.home() / ".local/bin/uv").exists(), reason="uv not installed")
def test_uv_runs_in_the_offline_sandbox_and_cannot_write_its_python(tmp_path):
    py = Path.home() / ".local/share/uv/python"
    cmd = f"uv --version && touch {py}/x 2>/dev/null || echo READONLY; echo NEST=$AIORG_IN_SANDBOX"
    code, out, _ = sandbox.run(tmp_path, ["/bin/sh", "-c", cmd], timeout_s=30)
    assert code == 0 and out.startswith(b"uv ") and b"NEST=1" in out, out
    assert b"READONLY" in out or not py.exists()


def test_the_install_step_keeps_a_memory_cap(tmp_path):
    a = sandbox.argv(tmp_path, ["true"], network=False, address_space=egress.INSTALL_ADDRESS_SPACE)
    assert f"--as={egress.INSTALL_ADDRESS_SPACE}" in a
    assert f"--as={sandbox.MAX_ADDRESS_SPACE}" in sandbox.argv(tmp_path, ["true"], network=False)


def test_deploy_key_path_rules(tmp_path, s):
    key = tmp_path / "keys" / "demo"
    key.parent.mkdir()
    key.write_text("PRIVATE")
    key.chmod(0o600)
    assert repos.check_key_path(str(key), s.workspaces_dir) == str(key)
    link = tmp_path / "keys" / "link"
    link.symlink_to(key)
    loose = tmp_path / "keys" / "loose"
    loose.write_text("x")
    loose.chmod(0o644)
    inside = Path(s.workspaces_dir) / "k"
    inside.write_text("x")
    inside.chmod(0o600)
    for bad in (str(link), str(loose), str(inside), "/etc/ssh/ssh_host_rsa_key", "keys/demo"):
        with pytest.raises(RepoError):
            repos.check_key_path(bad, s.workspaces_dir)
    with pytest.raises(RepoError, match="SSH"):
        repos.check_spec(
            name="x",
            remote_url="https://github.com/o/r",
            deploy_key_path=str(key),
            default_branch="main",
            merge_mode="pr",
            deploy_hook=False,
            workspaces_dir=s.workspaces_dir,
        )
    with pytest.raises(RepoError, match="local-merge"):
        repos.check_spec(
            name="x",
            remote_url="git@github.com:o/r.git",
            deploy_key_path=None,
            default_branch="main",
            merge_mode="pr",
            deploy_hook=True,
            workspaces_dir=s.workspaces_dir,
        )


def test_the_deploy_key_is_unreadable_in_every_sandbox(tmp_path, s):
    key = tmp_path / "keys" / "demo"
    key.parent.mkdir()
    key.write_text("PRIVATE-KEY-MATERIAL")
    key.chmod(0o600)
    wd = tmp_path / "work"
    wd.mkdir()
    probe = ["/bin/sh", "-c", f"cat {key} 2>&1; ls {key.parent} 2>&1"]
    _, out, err = sandbox.run(wd, probe, timeout_s=30)  # coder/test sandbox
    assert b"PRIVATE" not in out + err
    _, out, err = egress.run_install(wd, probe, timeout_s=30)  # install step
    assert b"PRIVATE" not in out + err


# ---- install step network -------------------------------------------------------------------
CONNECT_PROBE = r"""
import socket, sys
s = socket.create_connection(("127.0.0.1", 3128), timeout=10)
s.sendall(("CONNECT %s HTTP/1.1\r\nHost: %s\r\n\r\n" % (sys.argv[1], sys.argv[1])).encode())
head = s.recv(200).decode()
print("STATUS", head.split("\r\n")[0])
if " 200 " in head:
    s.sendall(b"ping")
    print("ECHO", s.recv(10).decode())
"""

DIRECT_PROBE = r"""
import socket
for host in (("1.1.1.1", 443), ("10.0.2.2", 22), ("100.66.205.39", 8000)):
    try:
        socket.create_connection(host, timeout=3)
        print("REACHED", host)
    except OSError as e:
        print("BLOCKED", host)
"""


@pytest.fixture
def echo_server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            c.sendall(c.recv(10))
            c.close()

    threading.Thread(target=serve, daemon=True).start()
    yield srv.getsockname()[1]
    srv.close()


def _probe(wd, target, proxy_kw=None):
    code, out, err = egress.run_install(
        wd, ["python3", "-c", CONNECT_PROBE, target], timeout_s=30, proxy_kw=proxy_kw
    )
    return (out + err).decode()


def test_install_step_reaches_an_allowed_host_through_the_proxy(tmp_path, echo_server):
    async def to_loopback(host, port):
        return ["127.0.0.1"]

    kw = {
        "hosts": frozenset({"index.test"}),
        "ports": frozenset({echo_server}),
        "resolve": to_loopback,
        "address_ok": lambda a: True,  # the fixture target is on loopback
    }
    out = _probe(tmp_path, f"index.test:{echo_server}", kw)
    assert "STATUS HTTP/1.1 200" in out and "ECHO ping" in out, out


def test_proxy_tries_each_vetted_address_when_the_first_is_unreachable(tmp_path, echo_server):
    """A host without an IPv6 route lists AAAA answers first: IPv4 is tried first, and an address
    that refuses (127.0.0.2: nothing listens there) falls through to the next vetted one.
    Every address is still vetted (no unvetted fallback)."""
    tried = []

    async def v6_first(host, port):
        return ["::1", "10.9.9.9", "127.0.0.2", "127.0.0.1"]

    def ok(a):
        tried.append(a)
        return a != "10.9.9.9"  # a refused address is never connected to

    kw = {
        "hosts": frozenset({"index.test"}),
        "ports": frozenset({echo_server}),
        "resolve": v6_first,
        "address_ok": ok,
    }
    out = _probe(tmp_path, f"index.test:{echo_server}", kw)  # echo listens on IPv4 only
    assert "STATUS HTTP/1.1 200" in out and "ECHO ping" in out, out
    assert set(tried) == {"::1", "10.9.9.9", "127.0.0.2", "127.0.0.1"}


def test_install_step_caps_parallel_downloads_below_the_proxy_limit():
    assert int(egress.PROXY_ENV["UV_CONCURRENT_DOWNLOADS"]) < egress.MAX_CONNECTIONS
    assert int(egress.PROXY_ENV["npm_config_maxsockets"]) < egress.MAX_CONNECTIONS


def test_install_step_proxy_refuses_other_hosts_ports_and_private_addresses(tmp_path):
    assert "403" in _probe(tmp_path, "example.com:443")
    assert "403" in _probe(tmp_path, "pypi.org:22")

    async def to_lan(host, port):
        return ["192.168.1.10", "100.66.205.39", "127.0.0.1", "169.254.169.254"]

    assert "403" in _probe(tmp_path, "pypi.org:443", {"resolve": to_lan})


def test_install_step_has_no_direct_network(tmp_path):
    _, out, err = egress.run_install(tmp_path, ["python3", "-c", DIRECT_PROBE], timeout_s=30)
    text = (out + err).decode()
    assert "REACHED" not in text and text.count("BLOCKED") == 3, text


def test_public_address_filter():
    for addr in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "100.66.205.39", "169.254.1.1", "::1"):
        assert not egress.public_address(addr)
    assert not egress.public_address("::ffff:127.0.0.1")
    assert egress.public_address("151.101.0.223")


def test_proxy_allowlist_is_the_package_indexes():
    assert egress.ALLOWED_HOSTS == {"pypi.org", "files.pythonhosted.org", "registry.npmjs.org"}
    assert egress.allowed("pypi.org", 443) and not egress.allowed("pypi.org", 80)
    assert not egress.allowed("evil.pypi.org.attacker.net", 443)


# ---- chunk B: coder context, tools, PR opener guards ----------------------------------------
def test_claude_md_goes_in_append_system_prompt_with_no_settings_loaded():
    from app.gateway.providers.live import ClaudeCli
    from app.gateway.types import ProviderRequest, Workspace

    def argv(text):
        ws = Workspace("/w", ("Read",), 5, append_system_prompt=text)
        return ClaudeCli().argv(ProviderRequest(model="opus", prompt="p", workspace=ws))

    a = argv("Run the tests.")
    i = a.index("--append-system-prompt")
    assert a[i + 1] == "Run the tests."
    assert a[a.index("--setting-sources") + 1] == ""  # still no settings, hooks or permissions
    assert "--append-system-prompt" not in argv("")


def test_the_test_command_rule_is_added_only_when_it_is_plain_text():
    from app.engineering import pipeline

    def tools(cmd):
        return pipeline.coder_tools(spec("/x", test_cmd=cmd))

    assert tools("uv run pytest -q")[-1] == "Bash(uv run pytest -q:*)"
    for bad in ("pytest; curl x", "pytest *", "pytest) Bash(rm", "a\nb", "-x", ""):
        assert tools(bad) == pipeline.ALLOWED_TOOLS
    assert pipeline.coder_tools(repos.TOY) == pipeline.ALLOWED_TOOLS


def test_pr_opener_needs_a_github_remote_and_a_pr_url(monkeypatch):
    from app.engineering import results

    assert results.github_slug("git@github.com:acme/demo.git") == "acme/demo"
    assert results.github_slug("https://github.com/acme/demo") == "acme/demo"
    for bad in ("/srv/repo.git", "git@gitlab.com:a/b.git", "https://github.com/a/b/../c"):
        with pytest.raises(results.ResultError):
            results.github_slug(bad)
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return SimpleNamespace(returncode=0, stdout=b"Creating...\nnot a url\n")

    monkeypatch.setattr(results.subprocess, "run", fake_run)
    with pytest.raises(results.ResultError):  # anything but a PR URL is a failure
        results.gh_pr_create(spec("git@github.com:acme/demo.git"), "b", "-t", "body")
    assert "--title=-t" in seen["argv"]  # never read as an option
