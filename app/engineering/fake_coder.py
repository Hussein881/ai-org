"""Fake mode only (AIORG_FAKE_CODING): a canned coding worker, QA reviewer and Director.

The canned coder adds `toy/slug.py`. Its first attempt is deliberately defective (it forgets to
lower-case), so its own test fails and QA rejects it; the repair round (a prompt that carries QA's
defects) fixes it. It commits inside the sandbox, exactly like a real worker would.
"""

import json

from app.engineering import sandbox
from app.gateway.types import ProviderRequest
from app.org import prompts

_TEST = """import unittest

from toy.slug import slugify


class SlugifyTest(unittest.TestCase):
    def test_slugify(self) -> None:
        self.assertEqual(slugify("Hello World"), "hello-world")


if __name__ == "__main__":
    unittest.main()
"""
_BUGGY = 'def slugify(s: str) -> str:\n    return s.strip().replace(" ", "-")\n'
_FIXED = 'def slugify(s: str) -> str:\n    return s.strip().lower().replace(" ", "-")\n'


def _code(req: ProviderRequest) -> str:
    if req.workspace is None:
        raise ValueError("the canned coder needs a workspace")
    repair = "QA rejected your previous attempt" in req.prompt
    script = (
        "mkdir -p toy tests && "
        f"printf '%s' {_shq(_FIXED if repair else _BUGGY)} > toy/slug.py && "
        f"printf '%s' {_shq(_TEST)} > tests/test_slug.py && "
        "git add -A && git commit -q -m " + _shq("Fix slugify" if repair else "Add slugify")
    )
    code, _, _ = sandbox.run(req.workspace.path, ["sh", "-c", script], timeout_s=60)
    summary = "Committed slugify." if code == 0 else "Could not commit."
    return json.dumps({"status": "done", "summary": summary})


def _shq(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def reply(req: ProviderRequest) -> str | None:
    # QA (S20) also gets a workspace, read-only: only a writable one is the coder's
    if req.workspace is not None and req.workspace.writable:
        return _code(req)
    # matches the built-in default texts (an edited prompt in Settings > Prompts gets None)
    if prompts.DEFAULTS["qa"][:40] in req.prompt:
        return json.dumps({"verdict": "pass", "checked": [], "defects": []})
    if prompts.DEFAULTS["answer"][:40] in req.prompt:
        return "Use the simplest option that meets the task card."
    return None
