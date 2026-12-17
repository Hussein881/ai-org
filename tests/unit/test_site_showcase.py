"""Static checks on the consulting demo showcase. They do not build or render the page."""

import re
import unittest
from pathlib import Path

SRC = Path(__file__).parents[2] / "sites/consulting-demo/src"


def read(name: str) -> str:
    return (SRC / name).read_text(encoding="utf-8")


class SiteShowcaseTest(unittest.TestCase):
    def test_page_renders_demos_and_case_studies(self):
        app = read("App.tsx")
        self.assertIn("<Demos />", app)
        self.assertIn("<CaseStudies />", app)

    def test_no_external_calls_or_keys(self):
        banned = re.compile(
            r"\bfetch\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|https?://|"
            r"import\.meta\.env|process\.env|api[_-]?key",
            re.I,
        )
        for path in SRC.rglob("*.ts*"):
            with self.subTest(path=path.name):
                self.assertIsNone(banned.search(path.read_text(encoding="utf-8")))

    def test_demos_have_loading_empty_and_error_states(self):
        demos = read("demos/Demos.tsx")
        for text in ("Loading sample data", "No runs match these filters",
                     "nothing to draft", 'role="alert"', "Sample data"):
            self.assertIn(text, demos)

    def test_case_studies_are_labeled_on_card_and_dialog(self):
        page = read("case-studies/CaseStudies.tsx")
        self.assertIn("const LABEL = 'Illustrative example'", page)
        self.assertEqual(page.count("{LABEL}"), 2)
        cases = read("case-studies/cases.ts")
        self.assertIsNone(re.search(r"\d\s?%|[$€£]\s?\d|\b\d+x\b", cases))


if __name__ == "__main__":
    unittest.main()
