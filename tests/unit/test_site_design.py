"""Static checks on the consulting demo design system. They do not build or render the page."""

import json
import math
import re
import unittest
from pathlib import Path

SITE = Path(__file__).parents[2] / "sites/consulting-demo"
CSS = (SITE / "src/index.css").read_text(encoding="utf-8")


def tokens(selector: str) -> dict[str, tuple[float, float, float]]:
    block = re.search(rf"^{re.escape(selector)} \{{(.*?)^\}}", CSS, re.M | re.S).group(1)
    found = re.findall(r"--([\w-]+): oklch\(([\d.]+) ([\d.]+) ([\d.]+)\);", block)
    return {name: (float(light), float(chroma), float(hue)) for name, light, chroma, hue in found}


def luminance(color: tuple[float, float, float]) -> float:
    """WCAG relative luminance of an oklch colour, clipped to sRGB."""
    lightness, chroma, hue = color
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    red = 4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short
    green = -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short
    blue = -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short
    red, green, blue = (min(1.0, max(0.0, channel)) for channel in (red, green, blue))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one: tuple[float, float, float], two: tuple[float, float, float]) -> float:
    low, high = sorted((luminance(one), luminance(two)))
    return (high + 0.05) / (low + 0.05)


class SiteDesignTest(unittest.TestCase):
    def test_both_themes_define_the_same_colors(self):
        self.assertEqual(set(tokens(":root")), set(tokens(".dark")))

    def test_colors_are_readable_in_both_themes(self):
        for theme in (":root", ".dark"):
            color = tokens(theme)
            for text, surface in (
                ("foreground", "background"),
                ("foreground", "muted"),
                ("muted-foreground", "background"),
                ("primary-foreground", "primary"),
            ):
                with self.subTest(theme=theme, text=text, surface=surface):
                    self.assertGreaterEqual(contrast(color[text], color[surface]), 4.5)
            with self.subTest(theme=theme, text="focus ring"):
                self.assertGreaterEqual(contrast(color["ring"], color["background"]), 3)

    def test_type_and_spacing_tokens_exist(self):
        for token in ("--font-sans", "--font-mono", "--text-display", "--text-title",
                      "--spacing-gutter", "--spacing-section", "--container-page"):
            self.assertIn(f"{token}:", CSS)

    def test_smooth_scroll_only_without_a_reduced_motion_preference(self):
        allowed = CSS.split("@media (prefers-reduced-motion: no-preference)", 1)
        self.assertNotIn("scroll-behavior", allowed[0])
        self.assertIn("scroll-behavior: smooth", allowed[1].split("@media", 1)[0])
        self.assertIn("@media (prefers-reduced-motion: reduce)", CSS)

    def test_navigation_follows_the_brief(self):
        sections = (SITE / "src/sections.ts").read_text(encoding="utf-8")
        brief = (SITE / "BRIEF.md").read_text(encoding="utf-8")
        headings = re.findall(r"^### (.+)$", brief, re.M)[1:]  # the hero is not a nav target
        titles = re.findall(r"title: '([^']+)'", sections)
        self.assertEqual(titles, [{"Demo contact": "Request a demo"}.get(h, h) for h in headings])

    def test_header_order_is_brand_links_theme(self):
        header = (SITE / "src/components/SiteHeader.tsx").read_text(encoding="utf-8")
        self.assertNotRegex(header, r"\border-(first|last|\d)")  # CSS must not reorder the row
        brand, links, theme = (
            header.index(part) for part in ('href="#top"', "<nav", "onClick={onToggleTheme}")
        )
        self.assertLess(brand, links)
        self.assertLess(links, theme)

    def test_font_and_icons_are_free_packages(self):
        package = json.loads((SITE / "package.json").read_text(encoding="utf-8"))
        dependencies = package["dependencies"]
        self.assertIn("@fontsource-variable/geist", dependencies)  # OFL-1.1
        self.assertIn("lucide-react", dependencies)  # ISC


if __name__ == "__main__":
    unittest.main()
