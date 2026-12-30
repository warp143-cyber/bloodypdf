"""The CLI states one version, and it is the version that packaging writes.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_cli_version.py
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
PACKAGED = [f"packaging/desktop/{target}/bundle.py" for target in ("linux", "macos", "windows")]


class VersionTests(unittest.TestCase):
    def run_cli(self, *arguments):
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        path = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name
        return subprocess.run([str(path), *arguments], capture_output=True, text=True, timeout=30)

    def test_version_prints_one_line(self):
        result = self.run_cli("--version")
        self.assertEqual((0, ""), (result.returncode, result.stderr))
        self.assertRegex(result.stdout, r"\Abloodypdf \d+\.\d+\.\d+\n\Z")

    def test_version_matches_every_package(self):
        shown = self.run_cli("--version").stdout.strip()
        for name in PACKAGED:
            text = (REPOSITORY / name).read_text(encoding="utf-8")
            found = re.findall(r'^VERSION = "([^"]+)"', text, re.MULTILINE)
            self.assertEqual([shown], [f"bloodypdf {version}" for version in found], name)

    def test_version_takes_no_other_argument(self):
        for arguments in (("--version", "x"), ("--version", "--json")):
            self.assertEqual(3, self.run_cli(*arguments).returncode)


if __name__ == "__main__":
    unittest.main()
