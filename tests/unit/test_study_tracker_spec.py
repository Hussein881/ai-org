"""The study tracker spec keeps its data model, rules and worked examples consistent."""

import re
import unittest
from datetime import date
from pathlib import Path

SPEC = (Path(__file__).parents[2] / "sites/study-tracker/SPEC.md").read_text(encoding="utf-8")


def section(title: str) -> str:
    match = re.search(rf"^(#+) {re.escape(title)}[^\n]*\n(.*?)(?=^#{{1,3}} |\Z)", SPEC, re.M | re.S)
    assert match, title
    return match.group(2)


def fields(title: str) -> list[str]:
    return re.findall(r"^\| `(\w+)` \|", section(title), re.M)


class StudyTrackerSpecTest(unittest.TestCase):
    def test_four_fixed_streams(self):
        self.assertEqual(
            re.findall(r"^\| `[\w-]+` \| ([^|]+?) \|", section("Stream (fixed, in code)"), re.M),
            ["CPU Architecture", "Debugging", "C Programming", "IBM Experience"],
        )

    def test_entity_fields(self):
        self.assertEqual(
            fields("Topic"),
            ["id", "streamId", "title", "status", "notes", "links", "archived", "createdAt"],
        )
        self.assertEqual(fields("StudySession"), ["id", "topicId", "date", "minutes", "note"])

    def test_examples_match_the_stated_thresholds(self):
        examples = section("Examples")
        today = date.fromisoformat(re.search(r"today = (\S+?)\)", SPEC).group(1))
        rows = re.findall(
            r"^\| `(\w+)`, last reviewed (\S+) \((\d+) days\) \| (.+?) \|$", examples, re.M
        )
        self.assertEqual(len(rows), 4)
        for status, reviewed, days, result in rows:
            age = (today - date.fromisoformat(reviewed)).days
            self.assertEqual(age, int(days), reviewed)
            due = age > (30 if status == "confident" else 7)
            self.assertEqual(result, "in revisit next" if due else "not in revisit next")

    def test_views_and_deferred_features(self):
        self.assertEqual(
            re.findall(r"^- \*\*(.+?)\*\*", section("Views"), re.M),
            ["Overview", "Stream detail", "Session log", "Settings"],
        )
        for feature in ("Configurable streams", "Advanced filtering", "Reset"):
            self.assertIn(f"- {feature}", section("Deferred (not in v1)"))

    def test_reviewer_is_a_different_vendor_from_coder(self):
        models = dict(
            re.findall(r"^\| (Planning|Coding|Review|Routine)[^|]*\| ([^|]+?) \|", SPEC, re.M)
        )
        self.assertEqual(set(models), {"Planning", "Coding", "Review", "Routine"})
        self.assertIn("Claude", models["Coding"])
        self.assertNotIn("Claude", models["Review"])


if __name__ == "__main__":
    unittest.main()
