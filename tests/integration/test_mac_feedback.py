"""Exercise Mac photo settings feedback and the size field's accessible name."""

import subprocess
import unittest

from test_macos_thumbnail import build_fixture


class MacFeedbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = build_fixture(cls, "mac_feedback")

    def check(self, mode):
        result = subprocess.run(
            [str(self.program), mode], capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "passed")

    def test_size_field_name_matches_its_visible_label(self):
        self.check("name")

    def test_correcting_an_entry_clears_its_problem_until_apply(self):
        self.check("photo")


if __name__ == "__main__":
    unittest.main()
