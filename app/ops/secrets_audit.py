"""Secrets audit (S13): pattern scan over git history (every added line on every ref), the log
directory (plain and rotated .gz) and every text/JSON column in the database.

It prints WHERE a pattern matched and WHICH pattern, never the matched value. Findings in test
code are listed separately (fixtures use fake keys on purpose) but still listed.

    uv run python -m app.ops.secrets_audit [--no-git] [--no-logs] [--no-db]
Exit code 0 = nothing outside tests, 1 = findings to look at."""

import argparse
import gzip
import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, inspect, select, table
from sqlalchemy import column as sa_column
from sqlalchemy.types import JSON, String, Text

from app.config import get_settings
from app.ops.hostenv import database_url

PATTERNS: dict[str, re.Pattern[str]] = {
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "openrouter_key": re.compile(r"sk-or-v1-[0-9a-f]{32,}"),
    "openai_key": re.compile(r"\bsk-(?:proj-|svcacct-)?(?!ant-|or-)[A-Za-z0-9_\-]{32,}"),
    "notion_token": re.compile(r"\b(?:secret_|ntn_)[A-Za-z0-9]{30,}"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "slack_token": re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "db_url_password": re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:/\s@]+:([^@\s]{8,})@"),
    "key_assignment": re.compile(
        r"\b[A-Z][A-Z0-9_]*(?:API_KEY|_KEY|TOKEN|SECRET|PASSWORD)\b\s*[=:]\s*['\"]?([^\s'\"`]{16,})"
    ),
}
# values that are clearly not secrets: placeholders, variable references, repeated characters
_PLACEHOLDER = re.compile(
    r"^(?:\$|<|\{|%|\*)|\.\.\.|example|placeholder|changeme|dummy|fake|redacted|your[-_]|xxxx",
    re.IGNORECASE,
)
_TEST_PATH = re.compile(r"(^|/)(tests?|e2e|fixtures?)/|\.test\.|\.spec\.|(^|/)test_[^/]*$")
MAX_LINE = 20_000  # minified bundles: scan the first part only


@dataclass(frozen=True)
class Finding:
    source: str  # git | logs | db
    location: str
    pattern: str
    in_tests: bool = False


def _real(name: str, m: re.Match[str]) -> bool:
    if name not in ("key_assignment", "db_url_password"):
        return True
    value = m.group(1)
    return not (_PLACEHOLDER.search(value) or len(set(value)) <= 3)


def scan_text(text: str) -> Iterator[str]:
    """Names of the patterns that match `text` (each at most once)."""
    text = text[:MAX_LINE]
    for name, rx in PATTERNS.items():
        if any(_real(name, m) for m in rx.finditer(text)):
            yield name


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def scan_git_log(lines: Iterable[str]) -> Iterator[Finding]:
    """Parses `git log -p` output; only added lines are scanned (removals were added earlier)."""
    commit, path, lineno = "?", "?", 0
    for raw in lines:
        if raw.startswith("commit "):
            commit = raw.split()[1][:12]
        elif raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else raw[4:]
        elif m := _HUNK.match(raw):
            lineno = int(m.group(1))
        elif raw.startswith("+"):
            for name in scan_text(raw[1:]):
                yield Finding(
                    "git", f"{commit}:{path}:{lineno}", name, bool(_TEST_PATH.search(path))
                )
            lineno += 1
        elif raw.startswith(" "):
            lineno += 1


def git_findings(repo: Path) -> Iterator[Finding]:
    proc = subprocess.Popen(  # noqa: S603 (fixed argv)
        ["git", "-C", str(repo), "log", "-p", "--all", "--no-color", "--no-ext-diff", "-U0"],  # noqa: S607
        stdout=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    if proc.stdout is None:
        raise RuntimeError("git log has no output pipe")
    yield from scan_git_log(line.rstrip("\n") for line in proc.stdout)
    if proc.wait() != 0:
        raise RuntimeError("git log failed")


def log_findings(log_dir: Path) -> Iterator[Finding]:
    if not log_dir.is_dir():
        return
    for p in sorted(log_dir.iterdir()):
        if p.is_symlink() or not p.is_file():
            continue
        opener = gzip.open if p.suffix == ".gz" else open
        try:
            with opener(p, "rt", errors="replace") as fh:
                for n, line in enumerate(fh, 1):
                    for name in scan_text(line):
                        yield Finding("logs", f"{p.name}:{n}", name)
        except OSError as e:
            yield Finding("logs", f"{p.name}: unreadable ({type(e).__name__})", "not_scanned")


def db_findings(engine: Engine) -> Iterator[Finding]:
    insp = inspect(engine)
    with engine.connect() as conn:
        for tname in sorted(insp.get_table_names()):
            cols = insp.get_columns(tname)
            pks: list[str] = insp.get_pk_constraint(tname).get("constrained_columns") or []
            names = [col["name"] for col in cols if isinstance(col["type"], String | Text | JSON)]
            if not names:
                continue
            key_cols = pks[:1]
            picked = key_cols + [n for n in names if n not in key_cols]
            cols_sel: list[Any] = [sa_column(n) for n in picked]
            query = select(*cols_sel).select_from(table(tname))
            for row in conn.execute(query):
                values = dict(zip(picked, row, strict=True))
                key = str(values[key_cols[0]]) if key_cols else "?"
                for cname in names:
                    if values[cname] is None:
                        continue
                    for name in scan_text(str(values[cname])):
                        yield Finding("db", f"{tname}.{cname} row {key}", name)


def report(findings: Iterable[Finding]) -> tuple[list[str], int, int]:
    lines, real, tests = [], 0, 0
    for f in findings:
        tag = " (test code)" if f.in_tests else ""
        lines.append(f"{f.source}\t{f.location}\t{f.pattern}{tag}")
        tests += f.in_tests
        real += not f.in_tests
    return lines, real, tests


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.ops.secrets_audit")
    p.add_argument("--no-git", action="store_true")
    p.add_argument("--no-logs", action="store_true")
    p.add_argument("--no-db", action="store_true")
    args = p.parse_args(argv)
    settings = get_settings()
    found: list[Finding] = []
    scanned: list[str] = []
    if not args.no_git:
        found += git_findings(Path.cwd())
        scanned.append("git history")
    if not args.no_logs:
        found += log_findings(Path(settings.log_dir))
        scanned.append("logs")
    if not args.no_db:
        found += db_findings(create_engine(database_url() or settings.database_url))
        scanned.append("database")
    lines, real, tests = report(found)
    for line in lines:
        print(line)
    print(f"scanned: {', '.join(scanned)}; findings outside tests: {real}; in test code: {tests}")
    return 1 if real else 0


if __name__ == "__main__":
    raise SystemExit(main())
