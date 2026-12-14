"""Governance policy (config/governance.yaml): the comm_matrix and the planning thresholds.

The file's sha256 is recorded in each audit row and plan, so a decision can be tied to the exact
policy text it used (diff, author, reason live in git history until DB-versioned policy lands)."""

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

RISKS = ("low", "medium", "high")


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    sender: str = Field(alias="from")
    recipient: str = Field(alias="to")
    purpose: str
    api: bool = False
    escalation: bool = False


class Planning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_tasks: int = 10
    board_review_min_risk: str = "medium"
    founder_min_risk: str = "high"
    major_needs_founder: bool = True
    escalation_daily_limit: int = 3
    size_floor_tasks: int = 6
    high_keywords: list[str] = []
    medium_keywords: list[str] = []
    # naming one of these as a whole word is high risk, whatever is to be done with it
    security_topics: list[str] = []


class Governance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comm_matrix: list[Rule]
    planning: Planning
    sha256: str = ""

    def rule(self, sender: str, recipient: str, purpose: str) -> Rule | None:
        for r in self.comm_matrix:
            if (r.sender, r.recipient, r.purpose) == (sender, recipient, purpose):
                return r
        return None

    def allowed(self, sender: str, recipient: str, purpose: str) -> bool:
        return self.rule(sender, recipient, purpose) is not None

    def recipients(self, sender: str, purpose: str) -> set[str]:
        return {
            r.recipient for r in self.comm_matrix if r.sender == sender and r.purpose == purpose
        }


def risk_rank(risk: str | None) -> int:
    return RISKS.index(risk) if risk in RISKS else len(RISKS)  # unknown sorts as highest


def max_risk(a: str, b: str) -> str:
    return a if risk_rank(a) >= risk_rank(b) else b


def load(path: str | Path) -> Governance:
    raw = Path(path).read_bytes()
    gov = Governance.model_validate(yaml.safe_load(raw))
    gov.sha256 = hashlib.sha256(raw).hexdigest()
    return gov


@lru_cache
def cached(path: str) -> Governance:
    return load(path)


def get() -> Governance:
    from app.config import get_settings

    return cached(get_settings().governance_path)


@dataclass(frozen=True)
class Floor:
    risk: str
    reasons: list[str]


def _word(word: str) -> str:
    """The word with any ending; a final `e` may give way to `ing` (delete, deleting)."""
    if len(word) > 3 and word.endswith("e"):
        return re.escape(word[:-1]) + r"(?:e|ing)\w*"
    return re.escape(word) + r"\w*"


def _mentions(keyword: str, blob: str) -> bool:
    """A plain substring, or for a phrase its words in order with a few others between, so that
    "delete the production database" counts as "delete production". Over-matching only costs the
    founder a click."""
    kw = keyword.lower()
    if kw in blob:
        return True
    words = kw.split()
    if len(words) < 2:
        return False
    return re.search(r"\b" + r"(?:\W+\w+){0,4}?\W+".join(map(_word, words)), blob) is not None


def _spellings(text: str) -> str:
    """`text` as plain words, twice: as written, and with camel case split, so that MFA_ENABLED,
    client_secret, sshd_config and PermitRootLogin all show their words (and OAuth, 2FA survive)."""
    split = re.sub(r"([a-z0-9])([A-Z])|([A-Z])([A-Z][a-z])", r"\1\3 \2\4", text)
    return "\n".join(re.sub(r"[\W_]+", " ", t).lower() for t in (text, split))


def _names(topic: str, words: str) -> bool:
    """The topic as whole words ("access", not "accessibility"), with a plural or version suffix;
    the words of a phrase may be joined or apart (private key, privatekey, private_key)."""
    phrase = " ?".join(map(re.escape, re.split(r"[\W_]+", topic.lower())))
    return re.search(rf"\b{phrase}(?:es|s|v?\d+)?\b", words) is not None


def floor_risk(
    gov: Governance, *, ceo_risk: str, change: str, texts: list[str], task_count: int
) -> Floor:
    """The backend's risk: never lower than the CEO's own, raised by keywords, size and `major`."""
    p = gov.planning
    risk, reasons = ceo_risk if ceo_risk in RISKS else "high", []
    if ceo_risk not in RISKS:
        reasons.append("unknown CEO risk")
    blob = "\n".join(texts).lower()
    words = _spellings("\n".join(texts))
    for kw in p.high_keywords:
        if _mentions(kw, blob):
            risk = max_risk(risk, "high")
            reasons.append(f"keyword: {kw}")
    for topic in p.security_topics:
        if _names(topic, words):
            risk = max_risk(risk, "high")
            reasons.append(f"security control: {topic}")
    for kw in p.medium_keywords:
        if _mentions(kw, blob):
            risk = max_risk(risk, "medium")
            reasons.append(f"keyword: {kw}")
    if task_count >= p.size_floor_tasks:
        risk = max_risk(risk, "medium")
        reasons.append(f"{task_count} tasks")
    if change == "major":
        risk = max_risk(risk, "medium")
        reasons.append("major change")
    return Floor(risk, reasons[:12])


def needs_board(gov: Governance, risk: str, change: str) -> bool:
    return risk_rank(risk) >= risk_rank(gov.planning.board_review_min_risk) or change == "major"


def needs_founder(gov: Governance, risk: str, change: str, verdict: str | None) -> bool:
    p = gov.planning
    return (
        risk_rank(risk) >= risk_rank(p.founder_min_risk)
        or (change == "major" and p.major_needs_founder)
        or verdict in ("strong_disagreement", "unavailable")
    )
