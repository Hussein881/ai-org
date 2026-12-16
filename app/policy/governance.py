"""Governance policy (config/governance.yaml): the comm_matrix and the planning thresholds.

The file's sha256 is recorded in each audit row and plan, so a decision can be tied to the exact
policy text it used (diff, author, reason live in git history until DB-versioned policy lands)."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RISKS = ("low", "medium", "high")
HARD_FLOOR_ITEMS = ("spend", "secrets", "root", "delete_production_data", "send_as_founder")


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
    # no approval thresholds: every plan needs the Board and the founder (D-044, org/planning.py)
    escalation_daily_limit: int = 3
    size_floor_tasks: int = 6
    high_keywords: list[str] = []
    medium_keywords: list[str] = []
    # naming one of these is high risk, whatever is to be done with it (spellings: see `_names`)
    security_topics: list[str] = []
    # D-055 hard floor: a plan naming any of these waits for the founder at every autonomy level.
    # category -> entries (see `_floor_hit`). Required: no default, so a policy file without it
    # does not load (a missing floor must never mean "no floor").
    hard_floor: dict[str, list[str]]

    @model_validator(mode="after")
    def _whole_floor(self) -> "Planning":
        """A floor with an item missing or empty would silently stop guarding it."""
        if set(self.hard_floor) != set(HARD_FLOOR_ITEMS) or not all(self.hard_floor.values()):
            raise ValueError(f"hard_floor needs non-empty lists for exactly {HARD_FLOOR_ITEMS}")
        for entries in self.hard_floor.values():
            for e in entries:
                _compile_floor(e)  # a malformed entry refuses to load, never matches nothing
        return self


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


_FLOOR_WORD = re.compile(r"[a-z0-9]+\*?")


@lru_cache(maxsize=1024)
def _compile_floor(
    entry: str,
) -> re.Pattern[str] | tuple[tuple[str, ...], tuple[str, ...]] | str | None:
    """A hard-floor entry: `re:<pattern>` (a regex, case-insensitive), `a|b* + c|d` (a word of
    each group in the same text; words as in `_names`: whole word, `*` = start of a word),
    `=word` (that whole word as `_names` reads it: quota, apiQuota, MAX_QUOTA, not quotation),
    or a phrase (None). Raises ValueError for a malformed entry."""
    if entry.startswith("="):
        if not _FLOOR_WORD.fullmatch(entry[1:].lower()):
            raise ValueError(f"hard_floor entry {entry!r}: want `=word`")
        return entry[1:].lower()
    if entry.startswith("re:"):
        try:
            return re.compile(entry[3:], re.I)
        except re.error as e:
            raise ValueError(f"hard_floor entry {entry!r}: {e}") from None
    if "+" not in entry:
        if not entry.strip():
            raise ValueError("empty hard_floor entry")
        return None
    sides = [tuple(w.strip() for w in side.split("|")) for side in entry.lower().split("+")]
    if len(sides) != 2 or not all(_FLOOR_WORD.fullmatch(w) for side in sides for w in side):
        raise ValueError(f"hard_floor entry {entry!r}: want `word|word* + word|word*`")
    return sides[0], sides[1]


def _floor_hit(entry: str, plain: str, blob: str, parts: list[str]) -> str | None:
    """What a plan matched of `entry` (for the card), or None.
    Phrase: prose (`_mentions`: a few words may sit between) or an identifier spelling of a
    phrase made of plain words (`_names`: DropTable, drop_table, apikey); phrases with
    punctuation (rm -rf, /etc/) match as written only, so "etc." in prose is not "/etc/".
    Regex: anywhere in the plan. Word pair: both groups in one of `parts`."""
    rule = _compile_floor(entry)
    if isinstance(rule, str):
        return rule.rstrip("*") if _names(rule, plain) else None
    if isinstance(rule, re.Pattern):
        m = rule.search(plain)
        return m.group(0).strip()[:40] if m is not None else None
    if isinstance(rule, tuple):
        left, right = rule
        for part in parts:
            a = next((w for w in left if _names(w, part)), None)
            b = next((w for w in right if _names(w, part)), None) if a else None
            if a and b:
                return f"{a.rstrip('*')} + {b.rstrip('*')}"
        return None
    if _mentions(entry, blob):
        return entry
    if re.fullmatch(r"[a-z0-9 ]+", entry.lower()) is not None and _names(entry, plain):
        return entry
    return None


def hard_floor(gov: Governance, texts: list[str], blocks: list[str] | None = None) -> list[str]:
    """D-055: the hard-floor items a plan names ("hard floor: <item> (<entry>)"). Word pairs are
    looked for inside each of `blocks` (the request; each step with its title and description),
    default each text. Fails closed: text the English lists cannot read (letters outside a-z)
    and an item with no entries are on the floor too."""
    plain = _plain("\n".join(texts))
    blob = plain.lower()
    parts = [_plain(t) for t in (texts if blocks is None else [*blocks, *texts])]
    out: list[str] = []
    if _unreadable(plain):
        out.append("hard floor: letters outside a-z, not checked")
    floor = gov.planning.hard_floor
    for item in HARD_FLOOR_ITEMS:
        entries = floor.get(item) or []
        if not entries:
            out.append(f"hard floor: {item} (not configured)")
            continue
        hit = next((h for e in entries if (h := _floor_hit(e, plain, blob, parts))), None)
        if hit is not None:
            out.append(f"hard floor: {item} ({hit})")
    return out


def needs_founder(level: str, risk: str | None, floor: list[str]) -> bool:
    """D-054/D-055: does a plan wait for the Board and the founder? Anything unknown waits."""
    if floor or level not in ("headless", "risk_gated"):
        return True
    if level == "risk_gated":
        return risk_rank(risk) >= risk_rank("high")
    return False


def mentions(keyword: str, text: str) -> bool:
    """`keyword` (a word or phrase, as in the planning lists) named anywhere in `text`."""
    return _mentions(keyword, _plain(text).lower())
