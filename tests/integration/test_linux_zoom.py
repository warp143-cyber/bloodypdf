"""Check the preview zoom of the GTK workspace on a private X display.

Needs the same tools as test_linux_page_edits.py, and the X test extension library. The fixture sends
real keys and pointer events to its display, so the ordinary DISPLAY is never used.
"""

import unittest

from test_linux_page_edits import run_fixture

NO_TEST_EXTENSION = 2


class LinuxZoomTests(unittest.TestCase):
    def test_zoom_controls_position_and_memory(self):
        result = run_fixture("linux_zoom", timeout=600)
        if result.returncode == NO_TEST_EXTENSION:
            self.skipTest("requires the X test extension library")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"\nlinux_zoom: \d+ checks, 0 failed\n$")


if __name__ == "__main__":
    unittest.main()
