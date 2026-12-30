"""Exercise the Mac controller with native menus, shortcuts and PDFKit thumbnail drags."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
FRAMEWORKS = ("Foundation", "AppKit", "PDFKit", "CoreGraphics", "UniformTypeIdentifiers")


def missing_toolchain():
    """Return why the fixture cannot be built here, or None."""
    if sys.platform != "darwin":
        return "requires macOS"
    # Without developer tools, /usr/bin/clang only opens an install prompt. Ask xcode-select first.
    selector = shutil.which("xcode-select")
    if not selector or not shutil.which("clang"):
        return "requires clang"
    found = subprocess.run([selector, "-p"], capture_output=True, timeout=30, check=False)
    return None if found.returncode == 0 else "requires the Xcode command line tools"


def build_fixture(case, name):
    reason = missing_toolchain()
    if reason:
        raise unittest.SkipTest(reason)
    folder = tempfile.TemporaryDirectory()
    case.addClassCleanup(folder.cleanup)
    program = Path(folder.name) / name
    command = ["clang", "-fobjc-arc", str(FIXTURES / (name + ".m")), "-o", str(program)]
    for framework in FRAMEWORKS:
        command += ["-framework", framework]
    built = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
    if built.returncode != 0:
        raise AssertionError(f"The fixture did not build:\n{built.stderr}")
    return program


class MacShortcutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = build_fixture(cls, "mac_shortcut")

    def test_shortcut_repeats_and_layout_during_a_save(self):
        result = subprocess.run([str(self.program)], capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "68 checks passed")


class MacThumbnailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = build_fixture(cls, "mac_thumbnail")

    def drag(self, pages, selected, move, mode="plain"):
        """Drag a page and return the events queued for the caller."""
        arguments = [str(value) for value in (pages, selected, *move)]
        result = subprocess.run(
            [str(self.program), *arguments, mode],
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def check_moves(self, cases, mode="plain"):
        for pages, selected, move in cases:
            with self.subTest(pages=pages, selected=selected, move=move):
                expected = ["Move {} {}".format(*move)]
                self.assertEqual(self.drag(pages, selected, move, mode), expected)

    def test_adjacent_move_follows_the_selected_page(self):
        # Both directions give the same order, so only the selection tells them apart.
        self.check_moves([
            (2, 0, (0, 1)),
            (2, 1, (1, 0)),
            (3, 0, (0, 1)),
            (3, 1, (1, 0)),
            (3, 1, (1, 2)),
            (3, 2, (2, 1)),
        ])

    def test_longer_move_follows_the_page_order(self):
        # The last two cases have an outdated selection, which must not change the result.
        self.check_moves([
            (3, 0, (0, 2)),
            (3, 2, (2, 0)),
            (3, 2, (0, 2)),
            (3, 0, (2, 0)),
        ])

    def test_inserted_copy_moves_the_original(self):
        # The copy names its original, so an outdated selection must not change the result.
        self.check_moves([
            (5, 4, (4, 0)),
            (5, 0, (0, 4)),
            (5, 1, (1, 3)),
            (3, 1, (1, 0)),
            (3, 1, (1, 2)),
            (3, 0, (2, 1)),
        ], "copy")

    def test_copy_dropped_in_place_requests_nothing(self):
        self.assertEqual(self.drag(3, 1, (1, 1), "copy"), [])

    def test_page_from_another_file_requests_nothing(self):
        self.assertEqual(self.drag(3, 1, (0, 1), "foreign"), [])

    def test_repeated_notifications_request_one_move(self):
        self.assertEqual(self.drag(2, 0, (0, 1), "twice"), ["Move 0 1"])

    def test_move_replaces_a_waiting_selection(self):
        self.assertEqual(self.drag(2, 0, (0, 1), "select"), ["Move 0 1"])
        self.assertEqual(self.drag(2, 1, (1, 0), "select"), ["Move 1 0"])

    def test_undo_after_a_drag_follows_the_move(self):
        self.assertEqual(self.drag(3, 2, (2, 0), "undo"), ["Move 2 0", "Undo 0 0"])

    def test_waiting_save_discards_the_drag(self):
        self.assertEqual(self.drag(2, 0, (0, 1), "save"), ["Save 0 0"])

    def test_unchanged_order_requests_nothing(self):
        self.assertEqual(self.drag(2, 0, (0, 0)), [])
        self.assertEqual(self.drag(2, 0, (0, 0), "twice"), [])


if __name__ == "__main__":
    unittest.main()
