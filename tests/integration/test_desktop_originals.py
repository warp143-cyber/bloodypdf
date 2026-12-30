"""Replay edits and saves, then compare the displayed sizes with real byte counts.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_originals.py

"original" is the size on disk of every import still in use, counted once per import.
"estimate" is the size of the prepared copy. "actual" is measured after saving.
These tests cover the status text only. They say nothing about the installed UI.
"""

import re
import unittest

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_desktop_photos as photos
import test_photo_samples as samples
from test_submission import SubmissionCase

SIZE = re.compile(r"\b(original|estimate|actual) ([\d,]+) B\b")
OFF, ALREADY_FITS, TARGET_COPY = 0, 1, 2


class DesktopOriginalsTests(SubmissionCase):
    setUpClass = classmethod(photos.DesktopPhotoTests.setUpClass.__func__)
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    page_label = desktop.DesktopTests.page_label
    labels = desktop.DesktopTests.labels
    add_mixed_sources = desktop.DesktopTests.add_mixed_sources
    assert_saved_order = desktop.DesktopTests.assert_saved_order

    def setUp(self):
        super().setUp()
        for name, content in self.sources.items():
            self.protect(name, content)

    def disk_size(self, *names):
        return sum((self.work / name).stat().st_size for name in names)

    def assert_sizes(self, step, sources, saved=None):
        """Check every displayed size. Only a step that saved a copy shows an actual size."""
        copy = step.after if step.compare_mode == TARGET_COPY else step.preview
        self.assertTrue(copy, step.status)
        expected = [("estimate", len(copy)), ("original", self.disk_size(*sources))]
        if saved:
            self.assertTrue(step.status.startswith("Saved"), step.status)
            expected.append(("actual", self.disk_size(saved)))
        shown = [(name, int(size.replace(",", ""))) for name, size in SIZE.findall(step.status)]
        self.assertEqual(sorted(expected), sorted(shown), step.status)

    def check_script(self, script):
        """Each entry is an action, the imports in use after it and the page count."""
        steps = self.replay(*(action for action, _, _ in script))[1:]
        for number, ((action, sources, pages), step) in enumerate(
            zip(script, steps, strict=True), 1,
        ):
            with self.subTest(step=number, action=action):
                self.assertEqual(pages, step.pages, step.status)
                self.assert_sizes(step, sources, action[1] if action[0] == "save" else None)
        return steps

    def test_original_counts_each_import_until_its_last_page_is_deleted(self):
        both = ("a.pdf", "b.pdf")
        self.check_script((
            (("add", "a.pdf"), ("a.pdf",), 2),
            (("add", "b.pdf"), both, 3),
            (("duplicate", 0), both, 4),
            (("delete", 0), both, 3),
            # The other page of a.pdf still needs the file.
            (("delete", 0), both, 2),
            (("delete", 0), ("b.pdf",), 1),
            (("undo",), both, 2),
            (("redo",), ("b.pdf",), 1),
        ))
        self.assert_new_files()

    def test_importing_one_file_twice_counts_it_twice(self):
        twice = ("b.pdf", "b.pdf")
        self.check_script((
            (("add", "b.pdf"), ("b.pdf",), 1),
            (("add", "b.pdf"), twice, 2),
            (("delete", 1), ("b.pdf",), 1),
            (("undo",), twice, 2),
        ))
        self.assert_new_files()

    def test_two_up_counts_both_halves_once(self):
        pair, every = ("A.png", "C.png"), ("A.png", "C.png", "b.pdf")
        self.check_script((
            (("add", "A.png"), ("A.png",), 1),
            (("add", "C.png"), pair, 2),
            (("add", "b.pdf"), every, 3),
            (photos.TWO_UP, every, 2),
            (("duplicate", 0), every, 3),
            (("delete", 0), every, 2),
            (("delete", 0), ("b.pdf",), 1),
            (("undo",), every, 2),
            (("save", "pair.pdf"), every, 2),
        ))
        self.assert_new_files("pair.pdf")

    def test_a97_saved_size_is_measured_and_cleared_by_the_next_edit(self):
        additions = self.add_mixed_sources()
        names = desktop.MIXED
        script = [(action, names[:count], count) for count, action in enumerate(additions, 1)]
        self.check_script((
            *script,
            (("save", "mixed.pdf"), names, 5),
            (("delete", 0), names[1:], 4),
            (("save", "shorter.pdf"), names[1:], 4),
            (("undo",), names, 5),
        ))
        self.assert_saved_order("mixed.pdf", desktop.MIXED_ORDER)
        self.assert_saved_order("shorter.pdf", desktop.MIXED_ORDER[1:])
        self.assert_new_files("mixed.pdf", "shorter.pdf")

    def test_a94_a97_reopened_copy_uses_its_own_size_on_disk(self):
        saved = self.replay(
            *self.add_mixed_sources(), ("move", 4, 0), ("save", "mixed.pdf"))[-1]
        self.assert_sizes(saved, desktop.MIXED, "mixed.pdf")
        content = (self.work / "mixed.pdf").read_bytes()
        # Rebuilding the reopened copy may change its length, so each size has its own source.
        opened, _ = self.check_script((
            (("add", "mixed.pdf"), ("mixed.pdf",), 5),
            (("save", "again.pdf"), ("mixed.pdf",), 5),
        ))
        self.assertEqual(desktop.C_FIRST, self.labels(opened.preview))
        self.assert_saved_order("again.pdf", desktop.C_FIRST)
        # assertTrue avoids printing PDF data on failure.
        self.assertTrue(content == (self.work / "mixed.pdf").read_bytes(), "source changed")
        self.assert_new_files("mixed.pdf", "again.pdf")

    def test_a58_target_changes_the_estimate_but_not_the_original(self):
        additions = self.add_mixed_sources()
        assembled = len(self.replay(*additions)[-1].preview)
        # Limits come from the assembled size, never from the size of the originals.
        above, below = assembled // 1000 + 2, assembled // 1000 - 1
        steps = self.replay(
            *additions, ("target", f"{above}KB"), ("save", "above.pdf"),
            ("target", f"{below}KB"), ("save", "below.pdf"), ("target", ""),
        )[len(additions) + 1:]
        for step, mode, name in zip(
            steps, (ALREADY_FITS, ALREADY_FITS, TARGET_COPY, TARGET_COPY, OFF),
            (None, "above.pdf", None, "below.pdf", None), strict=True,
        ):
            with self.subTest(mode=mode, saved=name):
                self.assertEqual(mode, step.compare_mode, step.status)
                self.assert_sizes(step, desktop.MIXED, name)
        self.assertLess(len(steps[2].after), len(steps[2].preview))
        self.assertLessEqual(self.disk_size("above.pdf"), above * 1000)
        self.assertLessEqual(self.disk_size("below.pdf"), below * 1000)
        self.assert_new_files("above.pdf", "below.pdf")

    def test_a56_a57_photo_settings_change_only_the_estimate(self):
        source = ("chart-600.png",)
        full = ("photos", *samples.TWO_INCH, *samples.LOSSLESS)
        reduced = (*full, "--dpi", "150")
        _, before, smaller, gray, _, undone = self.check_script((
            (("add", *source), source, 1),
            (full, source, 1),
            (reduced, source, 1),
            ((*reduced, "--grayscale"), source, 1),
            (("save", "gray.pdf"), source, 1),
            (("undo",), source, 1),
        ))
        self.assertNotEqual(len(before.preview), len(smaller.preview), "resolution had no effect")
        self.assertNotEqual(len(smaller.preview), len(gray.preview), "grayscale had no effect")
        self.assertEqual(len(smaller.preview), len(undone.preview), "undo kept the grayscale size")
        self.assert_new_files("gray.pdf")


if __name__ == "__main__":
    unittest.main()
