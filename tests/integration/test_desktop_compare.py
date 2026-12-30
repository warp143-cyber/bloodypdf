"""Replay target changes and inspect the Before and After documents sent to the host.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_compare.py

Step.preview is Before. Step.after and Step.compare_mode hold the comparison in effect.
These tests cover the replayed bytes only. They say nothing about the panes on screen.
"""

import io
import unittest

import pymupdf

# Import the module, not its classes, so that unittest does not collect its tests again.
import test_desktop as desktop
from test_submission import SubmissionCase, submission

OFF, ALREADY_FITS, TARGET_COPY = 0, 1, 2
LIMIT = 2_000_000
TARGET = ("target", "2MB")
REFERENCE = "R17"
ZOOM = pymupdf.Matrix(4, 4)


class DesktopCompareTests(SubmissionCase):
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    page_label = desktop.DesktopTests.page_label
    labels = desktop.DesktopTests.labels
    add_mixed_sources = desktop.DesktopTests.add_mixed_sources

    @classmethod
    def setUpClass(cls):
        desktop.DesktopTests.setUpClass.__func__(cls)

    def replay_mixed(self, *actions):
        """Add example B, then return its last addition and the step after each action."""
        additions = self.add_mixed_sources()
        steps = self.replay(*additions, *actions)
        for step in steps[:len(additions) + 1]:
            self.assert_off(step)
        return steps[len(additions):]

    def open_pdf(self, content):
        document = pymupdf.open(stream=io.BytesIO(content), filetype="pdf")
        self.addCleanup(document.close)
        return document

    def assert_same_bytes(self, expected, actual, message):
        # assertEqual would print whole PDFs on failure.
        self.assertTrue(expected == actual, f"{message}: {len(expected)}, {len(actual)} B")

    def assert_off(self, step):
        self.assertEqual((OFF, 0), (step.compare_mode, len(step.after)), step.status)

    def assert_target_copy(self, step, order):
        """Before is over the limit, After meets it and both hold the same pages."""
        self.assertEqual(TARGET_COPY, step.compare_mode, step.status)
        self.assertGreater(len(step.preview), LIMIT, "example B does not need a smaller copy")
        self.assertLessEqual(len(step.after), LIMIT)
        self.assertEqual(order, self.labels(step.preview), "Before order")
        self.assertEqual(order, self.labels(step.after), "After order")

    def image_boxes(self, page):
        return [[round(side, 2) for side in item["bbox"]] for item in page.get_image_info()]

    def reference_pixels(self, page, area):
        pixels = page.get_pixmap(matrix=ZOOM, clip=area, alpha=False)
        self.assertLess(min(pixels.samples), 128, f"{REFERENCE} is not visible")
        return pixels.irect, pixels.samples

    def test_a58_a60_after_is_the_exported_copy(self):
        before, compared, saved = self.replay_mixed(TARGET, ("save", "small.pdf"))
        self.assert_target_copy(compared, desktop.MIXED_ORDER)
        self.assert_same_bytes(before.preview, compared.preview, "the target changed Before")
        path = self.work / "small.pdf"
        self.assertTrue(path.is_file(), saved.status)
        self.assert_same_bytes(path.read_bytes(), compared.after, "After is not the export")
        size = path.stat().st_size
        self.assertIn(f"estimate {size:,} B", compared.status)
        self.assertIn(f"actual {size:,} B", saved.status)
        self.assert_new_files("small.pdf")

    def test_new_limit_supplied_by_save_prepares_only_during_save(self):
        _, pending, saved = self.replay_mixed(("save-target", "1.9 MB"), ("save", "direct.pdf"))
        self.assert_off(pending)
        self.assertEqual("Saving", saved.updates[0][0])
        self.assertFalse(saved.updates[0][1] & desktop.CAN_SAVE)
        self.assert_target_copy(saved, desktop.MIXED_ORDER)
        self.assert_same_bytes(saved.after, (self.work / "direct.pdf").read_bytes(), "unexpected saved bytes")
        self.assertIn(f"estimate {len(saved.after):,} B", saved.status)
        self.assertIn(f"actual {len(saved.after):,} B", saved.status)

    def test_cancel_with_a_new_limit_clears_stale_comparison_and_allows_retry(self):
        _, old, pending, cancelled, retry = self.replay_mixed(
            ("target", "100 MB"), ("save-target", "1.9 MB"),
            ("cancel-save", "discarded.pdf"), ("save", "retry.pdf"),
        )
        self.assertEqual(ALREADY_FITS, old.compare_mode)
        self.assert_off(pending)
        self.assert_off(cancelled)
        self.assert_target_copy(retry, desktop.MIXED_ORDER)
        self.assert_new_files("retry.pdf")

    def test_a59_reference_and_photos_keep_their_position(self):
        _, step = self.replay_mixed(TARGET)
        self.assert_target_copy(step, desktop.MIXED_ORDER)
        pages = zip(self.open_pdf(step.preview), self.open_pdf(step.after), strict=True)
        for number, (before, after) in enumerate(pages):
            with self.subTest(page=number):
                self.assertEqual(before.rect, after.rect)
                self.assertEqual(self.image_boxes(before), self.image_boxes(after))
                if number != desktop.MIXED_ORDER.index("B"):
                    continue
                # R17 is drawn into B.png, so PDF text search cannot find it.
                area = pymupdf.Rect(128, 220, 272, 284)
                self.assertTrue(
                    self.reference_pixels(before, area) == self.reference_pixels(after, area),
                    "R17 moved or lost detail",
                )
                # Check all three 5 by 7 glyphs against their original bitmaps.
                image = after.get_pixmap(alpha=False)
                for i, letter in enumerate(REFERENCE):
                    for row, bits in enumerate(submission.GLYPHS[letter]):
                        for column, bit in enumerate(bits):
                            x, y = 136 + 48 * i + 8 * column, 228 + 8 * row
                            self.assertEqual(image.pixel(x, y), (0, 0, 0) if bit == "1" else (255, 255, 255))

    def test_selection_before_and_after_the_target_keeps_both_documents(self):
        _, selected, compared, moved = self.replay_mixed(("select", 3), TARGET, ("select", 1))
        self.assert_off(selected)
        self.assert_target_copy(compared, desktop.MIXED_ORDER)
        self.assertEqual([3, 3, 1], [step.selected for step in (selected, compared, moved)])
        self.assertEqual(TARGET_COPY, moved.compare_mode)
        self.assert_same_bytes(compared.preview, moved.preview, "selection changed Before")
        self.assert_same_bytes(compared.after, moved.after, "selection changed After")

    def test_target_changes_replace_or_clear_the_comparison(self):
        changes = (
            ("2MB", TARGET_COPY), ("100MB", ALREADY_FITS), ("2MB", TARGET_COPY), ("", OFF),
            ("2MB", TARGET_COPY), (desktop.IMPOSSIBLE_TARGET, OFF),
            ("2MB", TARGET_COPY), ("oops", OFF), ("100MB", ALREADY_FITS), ("", OFF),
        )
        before, *steps = self.replay_mixed(*(("target", text) for text, _ in changes))
        for number, ((text, mode), step) in enumerate(zip(changes, steps, strict=True)):
            with self.subTest(step=number, target=text):
                self.assert_same_bytes(before.preview, step.preview, "the target changed Before")
                if mode == TARGET_COPY:
                    self.assert_target_copy(step, desktop.MIXED_ORDER)
                elif mode == ALREADY_FITS:
                    self.assertEqual(ALREADY_FITS, step.compare_mode, step.status)
                    self.assert_same_bytes(step.preview, step.after, "After is not the original")
                else:
                    self.assert_off(step)
        self.assertIn("Limit exceeded", steps[5].status)
        self.assertIn("Enter a size", steps[7].status)

    def test_missed_and_invalid_targets_stay_off_after_selection(self):
        steps = self.replay_mixed(
            TARGET, ("target", desktop.IMPOSSIBLE_TARGET), ("select", 1),
            ("target", "oops"), ("select", 2),
        )
        self.assertEqual(TARGET_COPY, steps[1].compare_mode, steps[1].status)
        for step in steps[2:]:
            self.assert_off(step)
            self.assertEqual(desktop.MIXED_ORDER, self.labels(step.preview))

    def test_edit_and_undo_never_show_a_stale_after(self):
        _, first, moved, saved, undone = self.replay_mixed(
            TARGET, ("move", 4, 0), ("save", "moved.pdf"), ("undo",),
        )
        self.assert_target_copy(first, desktop.MIXED_ORDER)
        self.assert_target_copy(moved, desktop.C_FIRST)
        self.assert_target_copy(undone, desktop.MIXED_ORDER)
        path = self.work / "moved.pdf"
        self.assertTrue(path.is_file(), saved.status)
        self.assert_same_bytes(path.read_bytes(), moved.after, "After is not the edited export")
        self.assert_new_files("moved.pdf")


if __name__ == "__main__":
    unittest.main()
