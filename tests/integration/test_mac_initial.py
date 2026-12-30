"""Check that the Mac workspace creates its PDFKit views with the first usable PDF."""

import subprocess
import sys
import unittest
from pathlib import Path

# The sibling module must be found however this file is run.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_macos_thumbnail import build_fixture  # noqa: E402


class MacInitialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = build_fixture(cls, "mac_initial")

    def check(self, scenario):
        result = subprocess.run(
            [str(self.program), scenario], capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "passed")

    def test_launch_has_the_workspace_without_pdfkit_views(self):
        self.check("launch")

    def test_failed_document_creates_no_pdfkit_views(self):
        self.check("failed")

    def test_first_document_connects_and_aligns_the_views(self):
        self.check("load")

    def test_reload_and_navigation_keep_the_same_views(self):
        self.check("reload")

    def test_clear_and_reopen(self):
        self.check("clear")

    def test_comparison_after_deferred_creation(self):
        self.check("compare")

    def test_view_menu_controls_the_deferred_preview(self):
        self.check("zoom")

    def test_thumbnail_drag_after_deferred_creation(self):
        self.check("drag")

    def test_view_prepares_its_panes_once(self):
        self.check("view")


if __name__ == "__main__":
    unittest.main()
