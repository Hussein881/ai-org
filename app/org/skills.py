"""Skills registry (S12): read-only view of skills/registry.yaml and the load gate.

A skill can be loaded only if the registry lists it as `approved` AND pins it to a full commit.
Anything else is refused with `SkillRefused`. The app never edits the registry: the founder
approves a skill by changing the file in the build repo (the Skills Librarian is backlog, D-047)."""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

APPROVED = "approved"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_SKILL_BYTES = 200_000


class SkillRefused(Exception):
    """The skill is unknown, not approved, not pinned, or its files are missing."""


@dataclass(frozen=True)
class SkillEntry:
    id: str
    name: str
    kind: str  # skill | plugin
    repo: str
    commit: str
    installed: str
    review: str  # approved | unreviewed | rejected
    note: str


def _load_raw(path: str | Path) -> dict[str, object]:
    raw = yaml.safe_load(Path(path).read_text())
    if not isinstance(raw, dict):
        raise SkillRefused("the skills registry is not a mapping")
    return raw


def entries(path: str | Path) -> list[SkillEntry]:
    raw = _load_raw(path)
    reviews = raw.get("reviews") or {}
    if not isinstance(reviews, dict):
        raise SkillRefused("the registry `reviews` is not a mapping")
    out: list[SkillEntry] = []
    plugins = raw.get("plugins") or {}
    if isinstance(plugins, dict):
        for pid, name in plugins.items():
            out.append(
                SkillEntry(
                    id=str(pid),
                    name=str(name),
                    kind="plugin",
                    repo="claude-plugins-official",
                    commit="",
                    installed="",
                    review=str(reviews.get(str(name), "unreviewed")),
                    note="plugin (scope: project); pinned by the plugin marketplace",
                )
            )
    listed = raw.get("skills") or []
    if not isinstance(listed, list):
        raise SkillRefused("the registry `skills` is not a list")
    for s in listed:
        if not isinstance(s, dict):
            raise SkillRefused("a registry skill entry is not a mapping")
        name = str(s.get("name", ""))
        out.append(
            SkillEntry(
                id=str(s.get("id", "")),
                name=name,
                kind="skill",
                repo=str(s.get("repo", "")),
                commit=str(s.get("commit", "")),
                installed=str(s.get("installed", "")),
                review=str(reviews.get(name, "unreviewed")),
                note=str(s.get("note", "")),
            )
        )
    return out


def get(path: str | Path, name: str) -> SkillEntry:
    for e in entries(path):
        if e.kind == "skill" and e.name == name:
            return e
    raise SkillRefused(f"unknown skill: {name!r}")


def load_skill(registry_path: str | Path, skills_dir: str | Path, name: str) -> str:
    """The skill's SKILL.md text, or SkillRefused. Checks the name, approval and pin first."""
    if not _NAME.match(name):
        raise SkillRefused("not a valid skill name")
    entry = get(registry_path, name)
    if entry.review != APPROVED:
        raise SkillRefused(f"skill {name!r} is {entry.review}, not approved")
    if not _COMMIT.match(entry.commit):
        raise SkillRefused(f"skill {name!r} is not pinned to a full commit")
    path = Path(skills_dir) / name / "SKILL.md"
    if not path.is_file():
        raise SkillRefused(f"skill {name!r} is approved but not installed")
    if path.stat().st_size > MAX_SKILL_BYTES:
        raise SkillRefused(f"skill {name!r} is too large to load")
    return path.read_text()
