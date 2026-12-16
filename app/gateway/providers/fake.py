"""Deterministic provider for CI. Responses and failures can be scripted."""

import hashlib
import json
from collections.abc import Callable

from app.gateway.types import ProviderRequest, ProviderResponse


def _canned_planning_reply(prompt: str) -> str | None:
    """Fake mode only: valid plan and review replies, so the CEO/Board flow can be seen and
    tested end to end. "[fake:disagree]" in a request makes the Board strongly disagree."""
    if "Turn the founder's request below into a plan." in prompt:
        cards = [
            {
                "key": key,
                "title": title,
                "description": "",
                "assignee": "engineering-director",
                "depends_on": deps,
            }
            for key, title, deps in (("a", "Scope the request", []), ("b", "Carry it out", ["a"]))
        ]
        summary = "Scope the request, then carry it out."
        return json.dumps(
            {"summary": summary, "risk": "low", "change": "minor", "tasks": cards, "hard_floor": []}
        )
    if "You are the Chief of Staff, the CEO's sparring partner." in prompt:  # S19 critique
        point = {
            "severity": "minor",
            "step": "b",
            "issue": "Step b does not say how we know it is done.",
            "suggestion": "Add a check of the result to step b.",
        }
        return json.dumps({"points": [point]})
    if "Your Chief of Staff critiqued your draft plan." in prompt:  # S19 final plan
        cards = [
            {"key": "a", "title": "Scope the request", "description": "", "depends_on": []},
            {
                "key": "b",
                "title": "Carry it out and check the result",
                "description": "",
                "depends_on": ["a"],
            },
        ]
        for c in cards:
            c["assignee"] = "engineering-director"
        mark = {"point": 1, "mark": "accepted", "reason": "Agreed: b now checks the result."}
        return json.dumps(
            {
                "summary": "Scope the request, then carry it out and check it.",
                "risk": "low",
                "change": "minor",
                "tasks": cards,
                "hard_floor": [],
                "marks": [mark],
            }
        )
    if "Review the CEO's plan independently." in prompt:
        strong = "[fake:disagree]" in prompt
        verdict = "strong_disagreement" if strong else "agree"
        rationale = "This would be a serious mistake." if strong else "The plan is sound."
        alternative = "Try it in a test environment first." if strong else ""
        return json.dumps({"verdict": verdict, "rationale": rationale, "alternative": alternative})
    return None


class FakeProvider:
    supports_workspace = True  # scripts get the request, workspace included

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.calls: list[ProviderRequest] = []
        self.script: list[
            ProviderResponse | Exception | Callable[[ProviderRequest], ProviderResponse]
        ] = []
        self.is_available = True
        self.on_call: Callable[[], None] | None = None
        self.canned_planning = False  # set from AIORG_FAKE_PLANNING, never on by itself
        self.canned_coding = False  # set from AIORG_FAKE_CODING, never on by itself

    def available(self) -> bool:
        return self.is_available

    def call(self, req: ProviderRequest) -> ProviderResponse:
        self.calls.append(req)
        if self.on_call is not None:
            self.on_call()
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            if callable(step):
                return step(req)
            return step
        if self.canned_planning and (canned := _canned_planning_reply(req.prompt)):
            return ProviderResponse(text=canned)
        if self.canned_coding:
            from app.engineering import fake_coder  # deferred: engineering imports the gateway

            if (canned := fake_coder.reply(req)) is not None:
                return ProviderResponse(text=canned)
        digest = hashlib.sha256(req.prompt.encode()).hexdigest()[:8]
        return ProviderResponse(text=f"fake:{digest}")  # tokens unknown -> None
