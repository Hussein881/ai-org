"""Static checks on the consulting demo scaffold. They do not install, build or run it."""

import json
import re
import unittest
from pathlib import Path

SITE = Path(__file__).parents[2] / "sites/consulting-demo"


def read(name: str) -> str:
    return (SITE / name).read_text(encoding="utf-8")


class SiteScaffoldTest(unittest.TestCase):
    def test_dependencies_are_pinned(self):
        package = json.loads(read("package.json"))
        for name, version in {**package["dependencies"], **package["devDependencies"]}.items():
            self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)

    def test_scripts_cover_each_check(self):
        scripts = json.loads(read("package.json"))["scripts"]
        self.assertLessEqual({"lint", "typecheck", "test", "e2e", "lighthouse"}, set(scripts))

    def test_servers_bind_loopback_on_unprivileged_ports(self):
        servers = re.findall(
            r"(server|preview): \{ host: '([^']+)', port: (\d+), strictPort: true \}",
            read("vite.config.ts"),
        )
        self.assertEqual([name for name, _, _ in servers], ["server", "preview"])
        for _, host, port in servers:
            self.assertEqual(host, "127.0.0.1")
            self.assertGreater(int(port), 1023)

    def test_lighthouse_reports_stay_local(self):
        config = json.loads(read("lighthouserc.json"))["ci"]
        self.assertEqual(config["upload"]["target"], "filesystem")


if __name__ == "__main__":
    unittest.main()
