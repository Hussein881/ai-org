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
        assert health.rotate_logs(tmp_path, 10, keep=2) == ["w.log"]
        assert log.stat().st_size == 0
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["w.log", "w.log.1.gz", "w.log.2.gz"]
    assert gzip.decompress((tmp_path / "w.log.1.gz").read_bytes()) == b"run3" * 10
    assert gzip.decompress((tmp_path / "w.log.2.gz").read_bytes()) == b"run2" * 10
    log.write_bytes(b"small")
    assert health.rotate_logs(tmp_path, 10, keep=2) == []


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
