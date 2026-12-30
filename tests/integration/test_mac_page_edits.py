"""Turn and crop pages through the Mac toolbar, menus, shortcuts and crop dialog."""

import subprocess
import sys
import unittest
from pathlib import Path

# The sibling module must be found however this file is run.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_macos_thumbnail import build_fixture  # noqa: E402


class MacPageEditsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = build_fixture(cls, "mac_page_edits")

    def check(self, scenario):
        result = subprocess.run(
            [str(self.program), scenario], capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "passed")

    def test_buttons_send_the_selected_page(self):
        self.check("buttons")

    def test_menu_items_send_the_selected_page(self):
        self.check("menu")

    def test_shortcuts_and_held_keys(self):
        self.check("shortcuts")

    def test_nothing_is_sent_without_a_page_or_during_a_save(self):
        self.check("disabled")

    def test_crop_dialog_names_and_defaults(self):
        self.check("crop-form")

    def test_crop_dialog_sends_what_was_typed(self):
        self.check("crop-values")

    def test_crop_dialog_return_and_escape(self):
        self.check("crop-keys")

    def test_window_gets_focus_back_after_a_dialog(self):
        self.check("focus")

    def test_controls_fit_at_every_window_width(self):
        self.check("layout")

    def test_dark_mode_keeps_the_same_colors(self):
        self.check("appearance")


if __name__ == "__main__":
    unittest.main()
