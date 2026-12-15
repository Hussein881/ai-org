"""S13 operations: retention, log rotation, listener parsing, fail-closed data class (no DB)."""

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ops import backup, health
from app.workers import echo

NOW = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)


def _set(dest: Path, when: datetime, *, manifest: bool = True) -> Path:
    stamp = when.strftime(backup.STAMP)
    d = dest / stamp
    d.mkdir(parents=True)
    if manifest:
        (d / backup.MANIFEST).write_text(json.dumps({"stamp": stamp, "files": {}}))
    return d


def test_prune_keeps_recent_sets_and_deletes_old_ones(tmp_path: Path) -> None:
    old = _set(tmp_path, NOW - timedelta(days=15))
    keep = _set(tmp_path, NOW - timedelta(days=13))
    newest = _set(tmp_path, NOW - timedelta(hours=1))
    assert backup.prune(tmp_path, 14, NOW) == [old.name]
    assert keep.exists() and newest.exists() and not old.exists()


def test_prune_never_deletes_the_newest_finished_set(tmp_path: Path) -> None:
    only = _set(tmp_path, NOW - timedelta(days=60))
    incomplete = _set(tmp_path, NOW - timedelta(days=1), manifest=False)  # newer, but no manifest
    assert backup.prune(tmp_path, 14, NOW) == []
    assert only.exists() and incomplete.exists()


def test_prune_touches_only_backup_shaped_names(tmp_path: Path) -> None:
    stray = tmp_path / "notes"
    stray.mkdir()
    (tmp_path / "20200101T000000Z.txt").write_text("x")
    abandoned = tmp_path / f"{(NOW - timedelta(days=2)).strftime(backup.STAMP)}.tmp"
    abandoned.mkdir()
    running = tmp_path / f"{(NOW - timedelta(minutes=5)).strftime(backup.STAMP)}.tmp"
    running.mkdir()
    assert backup.prune(tmp_path, 14, NOW) == [abandoned.name]
    assert stray.exists() and running.exists() and (tmp_path / "20200101T000000Z.txt").exists()


def test_a_symlinked_set_is_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / (NOW - timedelta(days=30)).strftime(backup.STAMP)).symlink_to(outside)
    _set(dest, NOW)
    assert backup.prune(dest, 14, NOW) == []
    assert (outside / "keep.txt").exists()


def test_corrupt_file_fails_verification(tmp_path: Path) -> None:
    d = tmp_path / NOW.strftime(backup.STAMP)
    d.mkdir()
    (d / backup.DUMP).write_bytes(b"dump")
    meta = {"bytes": 4, "sha256": backup._sha256(d / backup.DUMP)}
    s = backup.BackupSet(d, d.name, {"files": {backup.DUMP: meta}})
    backup.verify_files(s)
    (d / backup.DUMP).write_bytes(b"dumq")
    with pytest.raises(backup.BackupError, match="checksum"):
        backup.verify_files(s)


def test_tar_artifacts_lists_unreadable_files(tmp_path: Path) -> None:
    src = tmp_path / "artifacts"
    (src / "logs").mkdir(parents=True)
    (src / "logs" / "a.log").write_text("hello")
    secret = src / "locked.txt"
    secret.write_text("x")
    secret.chmod(0)
    members, skipped = backup._tar_artifacts(src, tmp_path / "out.tar.gz")
    secret.chmod(0o600)
    assert members == 1 and skipped == [str(secret)]
    assert (tmp_path / "out.tar.gz").stat().st_mode & 0o777 == 0o600


def test_rotate_logs_copies_truncates_and_caps(tmp_path: Path) -> None:
    log = tmp_path / "w.log"
    for i in range(4):
        log.write_bytes(f"run{i}".encode() * 10)
        assert health.rotate_logs(tmp_path, 10, keep=2) == (["w.log"], [])
        assert log.stat().st_size == 0
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["w.log", "w.log.1.gz", "w.log.2.gz"]
    assert gzip.decompress((tmp_path / "w.log.1.gz").read_bytes()) == b"run3" * 10
    assert gzip.decompress((tmp_path / "w.log.2.gz").read_bytes()) == b"run2" * 10
    log.write_bytes(b"small")
    assert health.rotate_logs(tmp_path, 10, keep=2) == ([], [])


def test_a_log_that_cannot_be_rotated_leaves_no_copy_and_spares_the_others(tmp_path: Path) -> None:
    stuck, ok = tmp_path / "a.log", tmp_path / "b.log"
    stuck.write_bytes(b"x" * 50)
    (tmp_path / "a.log.1.gz").write_bytes(gzip.compress(b"older"))
    ok.write_bytes(b"y" * 50)
    stuck.chmod(0o444)
    for _ in range(3):
        assert health.rotate_logs(tmp_path, 10, keep=5) == (["b.log"], ["a.log"])
        ok.write_bytes(b"y" * 50)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["a.log", "a.log.1.gz", "b.log", "b.log.1.gz", "b.log.2.gz", "b.log.3.gz"]
    assert gzip.decompress((tmp_path / "a.log.1.gz").read_bytes()) == b"older"  # untouched


def test_disk_full_during_copy_leaves_no_partial_copy(tmp_path: Path, monkeypatch) -> None:
    log = tmp_path / "w.log"
    log.write_bytes(b"x" * 50)

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(health.shutil, "copyfileobj", full)
    assert health.rotate_logs(tmp_path, 10, keep=2) == ([], ["w.log"])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["w.log"]
    assert log.stat().st_size == 50  # nothing lost


def test_artifacts_archive_skips_logs_and_counts_hard_links(tmp_path: Path) -> None:
    src = tmp_path / "artifacts"
    (src / "logs").mkdir(parents=True)
    (src / "logs" / "w.log").write_text("log")
    (src / "r.json").write_text("{}")
    (src / "same.json").hardlink_to(src / "r.json")
    d = tmp_path / NOW.strftime(backup.STAMP)
    d.mkdir()
    members, skipped = backup._tar_artifacts(src, d / backup.ARTIFACTS, exclude=(src / "logs",))
    assert (members, skipped) == (2, [])
    s = backup.BackupSet(d, d.name, {"artifacts": {"members": members}})
    assert backup._verify_artifacts(s) == 2  # a hard link entry is a file too


def test_listeners_skip_loopback_and_classify(tmp_path: Path) -> None:
    head = "  sl  local_address rem_address   st\n"
    tcp = tmp_path / "tcp"
    tcp.write_text(
        head
        + "0: 00000000:0016 00000000:0000 0A\n"  # 0.0.0.0:22
        + "1: 0100007F:1538 00000000:0000 0A\n"  # 127.0.0.1:5432 (skipped)
        + "2: 27CD4264:1F40 00000000:0000 0A\n"  # 100.66.205.39:8000
        + "3: 0A01A8C0:1F90 00000000:0000 0A\n"  # 192.168.1.10:8080
        + "4: 00000000:0050 0101A8C0:1234 01\n"  # established, skipped
    )
    tcp6 = tmp_path / "tcp6"
    tcp6.write_text(
        head
        + "0: 00000000000000000000000000000000:2382 00000000000000000000000000000000:0000 0A\n"
        + "1: 00000000000000000000000001000000:0050 00000000000000000000000000000000:0000 0A\n"
    )
    got = health.listeners((tcp, tcp6))
    assert got == [
        {"address": "0.0.0.0", "port": 22, "scope": "any"},  # noqa: S104 (parsed, not bound)
        {"address": "100.66.205.39", "port": 8000, "scope": "tailnet"},
        {"address": "192.168.1.10", "port": 8080, "scope": "lan"},
        {"address": "::", "port": 9090, "scope": "any"},
    ]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("public", "founder_private"),
        ("founder_private", "founder_private"),
        ("secret", "secret"),
        ("Secret", "secret"),
        ("confidential", "secret"),
        ("", "secret"),
    ],
)
def test_echo_class_fails_closed(given: str, expected: str) -> None:
    assert echo._class(SimpleNamespace(data_class=given)) == expected  # type: ignore[arg-type]


# ---- secrets audit ------------------------------------------------------------------------
FAKE_ANT = "sk-ant-api03-" + "Q7f" * 12  # assembled at runtime: no key-shaped literal in git


@pytest.mark.parametrize(
    ("text", "names"),
    [
        (f"key {FAKE_ANT}", ["anthropic_key"]),
        ("ghp_" + "a1B2" * 9, ["github_token"]),
        ("AKIA" + "ABCDEFGHIJKLMNOP", ["aws_access_key"]),
        ("-----BEGIN OPENSSH PRIVATE KEY-----", ["private_key_block"]),
        ("ANTHROPIC_API_KEY=" + "Zx9Qw4Er7Ty2Ui8Op5", ["key_assignment"]),
        ("postgresql+psycopg://aiorg:" + "Pw7r" * 4 + "@127.0.0.1/aiorg", ["db_url_password"]),
        ("ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}", []),
        ("AIORG_SESSION_SECRET=" + "s" * 40, []),  # test filler, one repeated character
        ("NOTION_TOKEN=your-notion-token-here-please", []),
        ("postgresql://aiorg:${POSTGRES_PASSWORD}@db/aiorg", []),
        ("sk-ant-... (redacted)", []),
        ("plain log line about a task", []),
    ],
)
def test_audit_patterns(text: str, names: list[str]) -> None:
    from app.ops import secrets_audit

    assert list(secrets_audit.scan_text(text)) == names


def test_audit_git_parser_reports_location_never_the_value() -> None:
    from app.ops import secrets_audit

    log = [
        "commit 0123456789abcdef0123",
        "+++ b/app/x.py",
        "@@ -0,0 +10,3 @@",
        "+clean = 1",
        f"+k = '{FAKE_ANT}'",
        "-removed line is not scanned " + FAKE_ANT,
        "+++ b/tests/unit/test_x.py",
        "@@ -1 +5 @@",
        f"+k = '{FAKE_ANT}'",
    ]
    found = list(secrets_audit.scan_git_log(log))
    assert found == [
        secrets_audit.Finding("git", "0123456789ab:app/x.py:11", "anthropic_key", False),
        secrets_audit.Finding("git", "0123456789ab:tests/unit/test_x.py:5", "anthropic_key", True),
    ]
    lines, real, tests = secrets_audit.report(found)
    assert (real, tests) == (1, 1)
    assert not any("Q7f" in line for line in lines)


def test_audit_scans_rotated_logs_and_prints_no_value(tmp_path: Path, capsys) -> None:
    from app.ops import secrets_audit

    (tmp_path / "a.log").write_text("ok\nAuthorization uses " + FAKE_ANT + "\n")
    with gzip.open(tmp_path / "a.log.1.gz", "wt") as fh:
        fh.write("ghp_" + "a1B2" * 9 + "\n")
    found = list(secrets_audit.log_findings(tmp_path))
    assert [(f.location, f.pattern) for f in found] == [
        ("a.log:2", "anthropic_key"),
        ("a.log.1.gz:1", "github_token"),
    ]
    from unittest import mock

    with mock.patch.object(secrets_audit, "log_findings", return_value=iter(found)):
        settings = SimpleNamespace(log_dir=str(tmp_path), database_url="")
        with mock.patch.object(secrets_audit, "get_settings", return_value=settings):
            assert secrets_audit.main(["--no-git", "--no-db"]) == 1
    out = capsys.readouterr().out
    assert "a.log:2\tanthropic_key" in out and "Q7f" not in out and "a1B2" not in out


# ---- deploy rehearsal / rollback (app.ops.rehearse), docker faked ----------------------------
class _FakeDocker:
    def __init__(self, counts: list[tuple[dict[str, int], str]], new_running: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.counts = iter(counts)
        self.new_running = new_running

    def docker(self, args: list[str], **_: object) -> str:
        self.calls.append(args)
        if args[:2] == ["inspect", "-f"]:
            return "true" if self.new_running or "-old-" in args[-1] else "false"
        return ""

    def started(self) -> list[str]:
        return [a[a.index("--name") + 1] for a in self.calls if a[0] == "run"]

    def removed(self) -> list[str]:
        return [a[-1] for a in self.calls if a[:2] in (["rm", "-f"], ["network", "rm"])]


def _rehearse(monkeypatch, fake: _FakeDocker):
    from app.ops import rehearse

    monkeypatch.setattr(rehearse, "_docker", fake.docker)
    monkeypatch.setattr(rehearse, "_wait_ready", lambda name: None)
    monkeypatch.setattr(rehearse, "verify_files", lambda s: None)
    monkeypatch.setattr(rehearse, "restore_into", lambda c, s: None)
    monkeypatch.setattr(rehearse, "counts_in", lambda c, t: next(fake.counts))
    manifest = {"tables": {"a": 2, "b": 1}, "revision": "0005"}
    s = backup.BackupSet(Path("/x"), "20261215T000000Z", manifest)
    return lambda: rehearse.rehearse(s, "new:img", "old:img", "postgres:17-alpine")


BASE = ({"a": 2, "b": 1}, "0005")


def test_rehearsal_deploys_rolls_back_and_cleans_up(monkeypatch) -> None:
    fake = _FakeDocker([BASE, ({"a": 3, "b": 1}, "0010"), BASE])
    steps = _rehearse(monkeypatch, fake)()
    assert [s["step"] for s in steps] == ["restore", "deploy", "rollback"]
    assert steps[1]["revision"] == "0010" and steps[2]["revision"] == "0005"
    assert all(n in fake.removed() for n in fake.started())  # every container removed
    assert any(c[:2] == ["network", "rm"] for c in fake.calls)
    runs = [c for c in fake.calls if c[0] == "run"]
    assert not any("-p" in c or "--publish" in c for c in runs)  # nothing published


@pytest.mark.parametrize(
    ("counts", "running", "match"),
    [
        ([BASE, ({"a": 1, "b": 1}, "0010")], True, "lost rows in: a"),
        ([BASE], False, "exited before"),
        ([BASE, BASE, ({"a": 2, "b": 0}, "0005")], True, "after rollback"),
        ([({"a": 2, "b": 1}, "0004")], True, "differs from the backup manifest"),
    ],
)
def test_rehearsal_fails_loudly_and_always_cleans_up(monkeypatch, counts, running, match) -> None:
    fake = _FakeDocker(counts, new_running=running)
    with pytest.raises(backup.BackupError, match=match):
        _rehearse(monkeypatch, fake)()
    assert fake.started() and all(n in fake.removed() for n in fake.started())
    assert any(c[:2] == ["network", "rm"] for c in fake.calls)
