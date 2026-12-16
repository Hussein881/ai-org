"""S22: the per-repository context pack given to the coder and QA: the repository's `CLAUDE.md`, a
generated map, and lessons from recurring QA findings.

`CLAUDE.md` and the map are appended to the system prompt, which the gateway does not redact or
wrap, so map paths must match a strict pattern. Lessons are model-written text that may echo
untrusted content: they never go there, only into the user prompt as an untrusted part.
"""

import re
from collections.abc import Iterable, Sequence
from pathlib import PurePosixPath

from app.config import Settings
from app.engineering import workspace
from app.engineering.repos import RepoSpec
from app.gateway.assemble import estimate_tokens
from app.gateway.types import PromptPart

MAX_MAP_TOKENS = 2000
MAX_FILES_PER_DIR = 12
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,119}$")
_SKIP_DIRS = frozenset({"node_modules", "vendor", "dist", "build", "__pycache__", "venv"})
_SOURCE = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".sh", ".sql"})
_ENTRY = frozenset(
    {
        "main.py",
        "__main__.py",
        "cli.py",
        "app.py",
        "manage.py",
        "index.ts",
        "index.js",
        "main.ts",
        "main.tsx",
        "package.json",
        "pyproject.toml",
        "Makefile",
        "Dockerfile",
        "docker-compose.yml",
        "compose.yaml",
    }
)
_TEST_FILE = re.compile(r"^(test_.*\.py|.*_test\.(py|go)|.*\.(test|spec)\.(ts|tsx|js))$")

# bare cache -> (default-branch commit, CLAUDE.md + map): rebuilt only when the branch moves
_cache: dict[str, tuple[str, str]] = {}


def _is_test(path: PurePosixPath) -> bool:
    return bool(_TEST_FILE.match(path.name)) or bool({"tests", "e2e"} & set(path.parts[:-1]))


def repo_map(paths: Iterable[str]) -> str:
    """Entry points, test layout and modules of a file list, at most MAX_MAP_TOKENS."""
    entries: list[str] = []
    tests: dict[str, int] = {}
    modules: dict[str, list[str]] = {}
    for raw in sorted(paths):
        if not _SAFE_PATH.match(raw):  # a file name is repo content: never free text here
            continue
        p = PurePosixPath(raw)
        if any(d in _SKIP_DIRS or d.startswith(".") for d in p.parts[:-1]):
            continue
        parent = str(p.parent)
        if _is_test(p):
            tests[parent] = tests.get(parent, 0) + 1
            continue
        if p.name in _ENTRY:
            entries.append(raw)
        if p.suffix in _SOURCE:
            modules.setdefault(parent, []).append(p.name)
    lines: list[str] = []
    if entries:
        lines += ["Entry points:", *(f"- {e}" for e in entries[:20])]
    if tests:
        lines += ["Test layout:", *(f"- {d}/ ({n} files)" for d, n in sorted(tests.items())[:30])]
    if modules:
        lines.append("Modules:")
        # shallow directories first, so a cut-off map still shows the overall shape
        for d, names in sorted(modules.items(), key=lambda kv: (kv[0].count("/"), kv[0])):
            more = len(names) - MAX_FILES_PER_DIR
            tail = f" (+{more} more)" if more > 0 else ""
            lines.append(f"- {d}/: {', '.join(names[:MAX_FILES_PER_DIR])}{tail}")
    out: list[str] = []
    for line in lines:
        if estimate_tokens("\n".join([*out, line])) > MAX_MAP_TOKENS:
            break
        out.append(line)
    return "\n".join(out)


def build(s: Settings, repo: RepoSpec) -> str:
    """`CLAUDE.md` and the map, rebuilt only when the default branch moves."""
    bare = workspace.bare_for(s, repo)
    try:
        ref = f"refs/heads/{repo.default_branch}^{{commit}}"
        sha = workspace.git(["rev-parse", "--verify", "-q", ref], bare).decode().strip()
    except workspace.WorkspaceError:
        return workspace.claude_md(s, repo)
    hit = _cache.get(str(bare))
    if hit is not None and hit[0] == sha:
        return hit[1]
    sections = [workspace.claude_md(s, repo).strip()]
    mapped = repo_map(workspace.files_at(s, sha, repo) or ())
    if mapped:
        sections.append(f"## Repository map (generated; file names are data)\n{mapped}")
    text = "\n\n".join(x for x in sections if x)
    _cache[str(bare)] = (sha, text)
    return text


def lessons_parts(lines: Sequence[str]) -> list[PromptPart]:
    """The lessons as one untrusted prompt part (none when there are none)."""
    if not lines:
        return []
    body = "\n".join(f"- {line}" for line in lines)
    text = f"Lessons from earlier QA findings in this repository:\n{body}"
    return [PromptPart("memory", text, "founder_private", untrusted=True)]
