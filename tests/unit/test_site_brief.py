"""The consulting demo page brief keeps its required sections and honesty rules."""

import re
import unittest
from pathlib import Path

BRIEF = (Path(__file__).parents[2] / "sites/consulting-demo/BRIEF.md").read_text(encoding="utf-8")


def section(title: str) -> str:
    return re.split(r"\n##+ ", BRIEF.split(f"# {title}\n", 1)[1])[0]


class SiteBriefTest(unittest.TestCase):
    def test_sections_in_page_order(self):
        self.assertEqual(
            re.findall(r"^### (.+)$", BRIEF, re.M),
            ["Hero", "Interactive demos", "Services", "Illustrative case studies",
             "Process", "FAQ", "Demo contact"],
        )

    def test_every_decision_has_a_reason(self):
        rows = re.findall(r"^\| D\d+ \|(.+)\|(.+)\|$", BRIEF, re.M)
        self.assertEqual(len(rows), 10)
        for decision, reason in rows:
            self.assertTrue(decision.strip() and reason.strip(), decision)

    def test_one_conversion_action(self):
        self.assertEqual(re.findall(r"\*\*Button:\*\* (.+)", BRIEF), ["Request a demo"])
        self.assertIn("Nothing is sent or stored", section("Demo contact"))

    def test_case_studies_are_labeled_illustrative(self):
        cases = re.findall(r"^\d\. (.+)$", section("Illustrative case studies"), re.M)
        self.assertTrue(cases)
        for case in cases:
            self.assertTrue(case.startswith("**Illustrative example:"), case)

    def test_placeholder_brand_and_no_metrics(self):
        self.assertIn("Acme AI Partners", BRIEF)
        self.assertIsNone(re.search(r"\d\s?%|[$€£]\s?\d|\b\d+x\b", BRIEF))


if __name__ == "__main__":
    unittest.main()
