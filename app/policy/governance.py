"""Governance policy (config/governance.yaml): the comm_matrix and the planning thresholds.

The file's sha256 is recorded in each audit row and plan, so a decision can be tied to the exact
policy text it used (diff, author, reason live in git history until DB-versioned policy lands)."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    # the lowest risk each gate applies to; "low" gates every plan (D-044). A misspelling would
    # rank above every risk and switch the gate off, so only the three names load.
    board_review_min_risk: Literal["low", "medium", "high"] = "low"
    founder_min_risk: Literal["low", "medium", "high"] = "low"
    major_needs_founder: bool = True
    escalation_daily_limit: int = 3
    size_floor_tasks: int = 6
    high_keywords: list[str] = []
    medium_keywords: list[str] = []
    # naming one of these is high risk, whatever is to be done with it (spellings: see `_names`)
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


_SPELLED = re.compile(  # M.F.A. / M F A / m-f-a: single characters with separators between
    r"(?<![A-Za-z0-9])(?:[A-Za-z0-9][^A-Za-z0-9\n]{1,3}){2,}[A-Za-z0-9](?![A-Za-z0-9])"
)
_SUFFIX = re.compile(r"(?:es|s|v?\d+)", re.I)  # plural or version: ACLs, tlsv1


def _plain(text: str) -> str:
    """`text` as the topic list can read it: compatibility forms folded (fullwidth letters,
    ligatures), accents and invisible characters dropped, and anything spelled out one character
    at a time also given joined up."""
    out = "".join(
        c
        for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c) not in ("Mn", "Me", "Cf")
        and (c.isspace() or unicodedata.category(c) != "Cc")
    )
    # the gateway's own marker for a removed secret, [REDACTED:kind], is not a plan to change
    # redaction: only that one word goes, the kind stays readable
    out = re.sub(r"\[REDACTED:(?=\w+\])", "[", out)
    joined = [re.sub(r"[^A-Za-z0-9]", "", m.group()) for m in _SPELLED.finditer(out)]
    return "\n".join([out, *joined])


def _unreadable(plain: str) -> bool:
    """Letters or digits outside ASCII are left after `_plain` (another script, look-alikes such as
    a Cyrillic A in MFA, or symbols drawn as letters): the English topic list cannot vouch for
    such text."""
    return any(
        not c.isascii() and (c.isalnum() or "LETTER" in unicodedata.name(c, "")) for c in plain
    )


def _edge(text: str, i: int) -> bool:
    """Can a word start or end at `i`? At either end of a run of letters and digits, where
    letters meet digits (OAuth|2, require|2FA), and at the capitals of an identifier:
    permit|Root|Login, HTTP|Server, TLS|v1 (both sides of the last capital of a run)."""
    if i <= 0 or i >= len(text):
        return True
    a, b = text[i - 1], text[i]
    if not (a.isalnum() and b.isalnum()) or a.isdigit() != b.isdigit():
        return True
    if b.isupper():
        return a.islower() or text[i + 1 : i + 2].islower()
    return a.isupper() and b.islower() and text[max(i - 2, 0) : i - 1].isupper()


@lru_cache(maxsize=1024)
def _topic(topic: str) -> tuple[re.Pattern[str], bool, bool]:
    """(pattern, needs a word start, needs a word end). The words of a phrase may be joined or
    apart (private key, privatekey, private_key, PrivateKey)."""
    words = [w for w in re.split(r"[\W_]+", topic.lower()) if w]
    body = r"[\W_]*".join(map(re.escape, words))
    anywhere, stem = topic.startswith("*"), topic.endswith("*")
    # the lookahead finds every occurrence, overlapping ones included
    return re.compile(f"(?=({body}))", re.I), not anywhere, not (anywhere or stem)


def _names(topic: str, text: str) -> bool:
    """Does `text` (from `_plain`) name the topic? Three spellings in the config:
    `access` is a whole word, also inside an identifier and with a plural or version suffix
    (accessToken, ACCESS_LOG, not "accessibility"); `ssl*` is the start of a word (sslverify, not
    "seamlessly"); `*mfa*` matches anywhere (requiremfa, MFAENABLED)."""
    pattern, at_start, at_end = _topic(topic)
    for m in pattern.finditer(text):
        start, end = m.span(1)
        if at_start and not _edge(text, start):
            continue
        if not at_end or _edge(text, end):
            return True
        suffix = _SUFFIX.match(text, end)
        if suffix is not None and _edge(text, suffix.end()):
            return True
    return False


def floor_risk(
    gov: Governance, *, ceo_risk: str, change: str, texts: list[str], task_count: int
) -> Floor:
    """The backend's risk: never lower than the CEO's own, raised by keywords, size and `major`."""
    p = gov.planning
    risk, reasons = ceo_risk if ceo_risk in RISKS else "high", []
    if ceo_risk not in RISKS:
        reasons.append("unknown CEO risk")
    plain = _plain("\n".join(texts))
    blob = plain.lower()
    if _unreadable(plain):
        risk = max_risk(risk, "high")
        reasons.append("letters outside a-z: not checked against the topic list")
    for kw in p.high_keywords:
        if _mentions(kw, blob):
            risk = max_risk(risk, "high")
            reasons.append(f"keyword: {kw}")
    for topic in p.security_topics:
        if _names(topic, plain):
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
