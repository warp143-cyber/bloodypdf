"""Replay desktop size targets around a measured PDF. Run like test_desktop.py."""

import re
import unittest

# Import the modules, not their classes, so discovery does not collect those tests twice.
import test_desktop
import test_desktop_photos
from test_submission import SubmissionCase

SOURCE = "statement.pdf"
PAGES = ["S1", "S2", "S3", "S4", "S5"]
ACCEPTED = ("2", "1.9", " 1,9 ", "2MB", " 2 MB ", "2,000 KB", "2000000 B", "1.9 MB", "2 mb", "2 Mb", "2  MB", "1.9 mb", "1,9 MB")
REFUSED = ("0", "oops", "1 B B", "1.0000001 MB", "0 KB", "2.", "1.2.3", "-2")
LOWER_DPI = "Lower photo DPI or raise the limit."
FEWER_PAGES = "Remove pages or raise the limit."
MISSED = re.compile(
    r"Limit exceeded\. Best ([\d,]+) B, limit ([\d,]+) B\. "
    f"({re.escape(LOWER_DPI)}|{re.escape(FEWER_PAGES)})"
)


class DesktopLimitTests(SubmissionCase):
    setUpClass = vars(test_desktop.DesktopTests)["setUpClass"]
    replay = test_desktop.DesktopTests.replay
    parse = test_desktop.DesktopTests.parse
    read_update = test_desktop.DesktopTests.read_update
    page_label = test_desktop.DesktopTests.page_label
    labels = test_desktop.DesktopTests.labels
    assert_saved_order = test_desktop.DesktopTests.assert_saved_order
    add_mixed_sources = test_desktop.DesktopTests.add_mixed_sources

    def disk_size(self, name):
        return (self.work / name).stat().st_size

    def assert_missed(self, step, limit, advice, best=None):
        """Check the complete miss message and return the smallest size it shows."""
        found = MISSED.findall(step.status)
        self.assertEqual(1, len(found), step.status)
        self.assertEqual(1, step.status.count("Limit exceeded"), step.status)
        shown = int(found[0][0].replace(",", ""))
        self.assertEqual((f"{shown:,}", f"{limit:,}", advice), found[0])
        other = FEWER_PAGES if advice == LOWER_DPI else LOWER_DPI
        self.assertNotIn(other, step.status)
        self.assertGreater(shown, limit)
        if best is not None:
            self.assertEqual(best, shown, step.status)
        return shown

    def assert_not_saved(self, step, name):
        self.assertFalse((self.work / name).exists(), f"{name} was published")
        for status, _ in step.updates:
            self.assertFalse(status.startswith("Saved"), status)
            self.assertNotRegex(status, r"\bactual\b")

    def assert_fits(self, step):
        self.assertTrue(step.flags & test_desktop.CAN_SAVE, step.status)
        self.assertNotIn("Limit exceeded", step.status)
        self.assertNotIn("Enter a size", step.status)

    def test_accepted_and_refused_spellings(self):
        targets = ACCEPTED + REFUSED
        steps = self.replay(("add", SOURCE), *(("target", text) for text in targets))
        for text, step in zip(targets, steps[2:]):
            with self.subTest(target=text):
                if text in ACCEPTED:
                    self.assert_fits(step)
                else:
                    self.assertIn("Enter a size", step.status)
                    self.assertFalse(step.flags & test_desktop.CAN_SAVE)

    def test_every_unit_compares_with_the_measured_bytes(self):
        self.replay(("add", SOURCE), ("save", "base.pdf"))
        size = self.disk_size("base.pdf")
        below = size - 1
        fits = (f"{size} B", f"{size:,} B", f"{size / 1e6:.6f}", f"{below // 1000 + 1} KB")
        misses = {
            "0,001 MB": 1000, f"{below} B": below, f"{below:,} B": below,
            f"{below / 1e6:.6f}": below, f"{below // 1000} KB": below // 1000 * 1000,
        }
        targets = (*fits, *misses)
        steps = self.replay(("add", SOURCE), *(("target", text) for text in targets))
        for text, step in zip(targets, steps[2:], strict=True):
            with self.subTest(target=text, size=size):
                if text in fits:
                    self.assert_fits(step)
                else:
                    self.assert_missed(step, misses[text], FEWER_PAGES, size)

    def test_refused_target_blocks_save_until_corrected_or_reset(self):
        for number, (bad, good) in enumerate((("0", "1.9"), ("oops", "2 MB"), ("1.9.2 MB", ""))):
            with self.subTest(refused=bad, corrected=good):
                blocked, saved = f"blocked-{number}.pdf", f"saved-{number}.pdf"
                steps = self.replay(("add", SOURCE), ("target", bad), ("save", blocked),
                                    ("target", good), ("save", saved))
                self.assertFalse(steps[2].flags & test_desktop.CAN_SAVE)
                self.assertFalse((self.work / blocked).exists())
                self.assert_fits(steps[4])
                self.assert_saved_order(saved, PAGES)
        self.assert_new_files("saved-0.pdf", "saved-1.pdf", "saved-2.pdf")

    def test_a63_pdf_miss_stays_visible_and_retry_saves(self):
        self.replay(("add", SOURCE), ("save", "full.pdf"),
                    ("delete", 4), ("save", "shorter.pdf"))
        full, shorter = self.disk_size("full.pdf"), self.disk_size("shorter.pdf")
        steps = self.replay(
            ("add", SOURCE), ("target", "1KB"), ("select", 2), ("save", "missed.pdf"),
            ("add", "missing.pdf"), ("delete", 4), ("undo",),
            ("target", f"{full} B"), ("save", "retry.pdf"),
        )
        for position, best in ((2, full), (3, full), (4, full), (5, full), (6, shorter), (7, full)):
            with self.subTest(step=position):
                self.assert_missed(steps[position], 1000, FEWER_PAGES, best)
        self.assertEqual(2, steps[3].selected)
        self.assertIn("missing.pdf", steps[5].status)
        self.assert_not_saved(steps[4], "missed.pdf")
        self.assert_fits(steps[8])
        self.assertTrue(steps[9].status.startswith("Saved"), steps[9].status)
        self.assertEqual(full, self.disk_size("retry.pdf"))
        self.assert_saved_order("retry.pdf", PAGES)
        self.assert_new_files("full.pdf", "shorter.pdf", "retry.pdf")

    def test_removing_a_page_as_advised_meets_the_limit(self):
        self.replay(("add", SOURCE), ("save", "full.pdf"),
                    ("delete", 4), ("save", "shorter.pdf"))
        full, limit = self.disk_size("full.pdf"), self.disk_size("shorter.pdf")
        steps = self.replay(("add", SOURCE), ("target", f"{limit} B"),
                            ("delete", 4), ("save", "retry.pdf"))
        self.assert_missed(steps[2], limit, FEWER_PAGES, full)
        self.assert_fits(steps[3])
        self.assertLessEqual(self.disk_size("retry.pdf"), limit)
        self.assert_saved_order("retry.pdf", PAGES[:4])
        self.assert_new_files("full.pdf", "shorter.pdf", "retry.pdf")

    def test_edit_that_grows_the_copy_reports_a_miss(self):
        self.replay(("add", SOURCE), ("save", "small.pdf"),
                    ("duplicate", 0), ("save", "large.pdf"))
        limit, best = self.disk_size("small.pdf"), self.disk_size("large.pdf")
        steps = self.replay(("add", SOURCE), ("target", f"{limit} B"),
                            ("duplicate", 0), ("undo",), ("redo",))
        for position in (2, 4):
            self.assert_fits(steps[position])
        for position in (3, 5):
            self.assert_missed(steps[position], limit, FEWER_PAGES, best)
        self.assert_new_files("small.pdf", "large.pdf")

    def test_mixed_miss_shows_the_smallest_attempt_and_retry_saves(self):
        additions = self.add_mixed_sources()
        steps = self.replay(*additions, ("target", "1KB"), ("select", 1), ("save", "missed.pdf"))
        missed = steps[len(additions) + 1:]
        best = self.assert_missed(missed[0], 1000, LOWER_DPI)
        for step in missed[1:]:
            self.assert_missed(step, 1000, LOWER_DPI, best)
        self.assertEqual(1, missed[1].selected)
        self.assert_not_saved(missed[2], "missed.pdf")
        # A limit one byte lower must miss and the exact size must fit, so best is the minimum.
        below, fits, saved = self.replay(
            *additions, ("target", f"{best - 1} B"), ("target", f"{best} B"),
            ("save", "retry.pdf"),
        )[len(additions) + 1:]
        self.assert_missed(below, best - 1, LOWER_DPI, best)
        self.assert_fits(fits)
        self.assertTrue(saved.status.startswith("Saved"), saved.status)
        self.assertEqual(best, self.disk_size("retry.pdf"))
        self.assert_saved_order("retry.pdf", test_desktop.MIXED_ORDER)
        self.assert_new_files("retry.pdf")

    def test_lowering_photo_dpi_as_advised_meets_the_limit(self):
        additions = self.add_mixed_sources()
        best = self.assert_missed(
            self.replay(*additions, ("target", "1KB"))[-1], 1000, LOWER_DPI)
        limit = best - 1
        # Photos default to 72 DPI, so 36 halves the pixels on both sides.
        missed, lowered, _ = self.replay(
            *additions, ("target", f"{limit} B"), ("photos", "--dpi", "36"),
            ("save", "retry.pdf"),
        )[len(additions) + 1:]
        self.assert_missed(missed, limit, LOWER_DPI, best)
        self.assert_fits(lowered)
        self.assertLessEqual(self.disk_size("retry.pdf"), limit)
        self.assert_saved_order("retry.pdf", test_desktop.MIXED_ORDER)
        self.assert_new_files("retry.pdf")

    def test_photo_advice_ends_with_the_last_photo(self):
        additions = self.add_mixed_sources()
        steps = self.replay(
            *additions, ("target", "100 B"), ("delete", 4), ("delete", 2), ("delete", 0),
            ("undo",), ("redo",), ("target", ""), ("save", "pages.pdf"),
        )[len(additions) + 1:]
        size = self.disk_size("pages.pdf")
        expected = ((5, LOWER_DPI), (4, LOWER_DPI), (3, LOWER_DPI), (2, FEWER_PAGES),
                    (3, LOWER_DPI), (2, FEWER_PAGES))
        for number, ((pages, advice), step) in enumerate(zip(expected, steps)):
            with self.subTest(step=number, pages=pages):
                self.assertEqual(pages, step.pages, step.status)
                self.assert_missed(step, 100, advice, size if advice == FEWER_PAGES else None)
        self.assert_saved_order("pages.pdf", ["S2", "S5"])
        self.assert_new_files("pages.pdf")

    def test_minimum_dpi_never_suggests_a_lower_setting(self):
        for option in ("--dpi", "--source-dpi"):
            with self.subTest(option=option):
                steps = self.replay(
                    ("add", "photo A.jpg"), ("target", "100 B"), ("photos", option, "1"),
                    ("save", "missed.pdf"), ("undo",), ("redo",),
                )
                self.assert_missed(steps[2], 100, LOWER_DPI)
                for step in (steps[3], steps[4], steps[6]):
                    self.assert_missed(step, 100, FEWER_PAGES)
                self.assert_not_saved(steps[4], "missed.pdf")
                self.assert_missed(steps[5], 100, LOWER_DPI)
        self.assert_new_files()

    def test_miss_keeps_the_lossy_and_invalid_warnings(self):
        steps = self.replay(
            ("add", "photo A.jpg"), ("photos", "--preset", "lossy"), ("target", "100 B"),
            ("select", 0), ("target", "oops"), ("select", 0),
        )
        for step in steps[3:5]:
            self.assert_missed(step, 100, LOWER_DPI)
            self.assertIn(test_desktop_photos.LOSSY_WARNING, step.status)
        for step in steps[5:]:
            self.assertIn("Enter a size", step.status)
            self.assertNotIn("Limit exceeded", step.status)
            self.assertFalse(step.flags & test_desktop.CAN_SAVE)
        self.assert_new_files()


if __name__ == "__main__":
    unittest.main()
