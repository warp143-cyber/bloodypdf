"""Replay grouped Add events and check that only the last one refreshes the document.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_batch.py

An "add-more" action promises that another Add from the same selection follows.
The final "add" of a group shows every page that was imported, even if it fails itself.
These tests cover the replayed records only. They say nothing about the installed UI.
"""

import io
import unittest

import pymupdf
from PIL import Image

# Import the modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_desktop_compare as compare
from test_submission import SubmissionCase

MISSING, ALSO_MISSING = "missing.pdf", "also-missing.pdf"
BROKEN_PHOTO = "broken.jpg"
CROP_SIZE = (150, 80)
CROP = ("photos", "--crop", "0,0,150,80")
TOO_SMALL = "narrow.png"
# The second photo fits the crop exactly. The last one is a single pixel too narrow.
CROP_PHOTOS = {
    "large.png": ((200, 100), (255, 0, 0)),
    "exact.png": (CROP_SIZE, (0, 255, 0)),
    TOO_SMALL: ((149, 80), (0, 0, 255)),
}


def group(*names):
    """Return the Add events for files chosen together."""
    return [*(("add-more", name) for name in names[:-1]), ("add", names[-1])]


class DesktopBatchTests(SubmissionCase):
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    page_label = desktop.DesktopTests.page_label
    labels = desktop.DesktopTests.labels
    assert_saved_order = desktop.DesktopTests.assert_saved_order
    add_mixed_sources = desktop.DesktopTests.add_mixed_sources
    assert_same_bytes = compare.DesktopCompareTests.assert_same_bytes
    assert_off = compare.DesktopCompareTests.assert_off
    assert_target_copy = compare.DesktopCompareTests.assert_target_copy

    @classmethod
    def setUpClass(cls):
        desktop.DesktopTests.setUpClass.__func__(cls)

    def assert_pending(self, before, steps):
        """Every intermediate Add keeps the starting view and disables all controls."""
        for number, step in enumerate(steps):
            with self.subTest(intermediate=number):
                self.assertEqual({0}, {flags for _, flags in step.updates}, step.status)
                self.assertEqual((before.pages, before.selected), (step.pages, step.selected))
                self.assertEqual(0, step.preview_calls, "an intermediate Add sent a preview")
                self.assert_same_bytes(before.preview, step.preview, "the preview changed")

    def assert_reported_once(self, step, *names):
        for name in names:
            self.assertEqual(1, step.status.count(f"Could not open {name} "), step.status)

    def rendered(self, content):
        with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
            return [(tuple(page.rect), page.get_pixmap(alpha=False).samples) for page in document]

    def assert_same_pages(self, expected, actual, message):
        # Compare what is drawn, because separate runs need not write identical bytes.
        self.assertTrue(self.rendered(expected) == self.rendered(actual), message)

    def test_mixed_group_matches_individual_additions(self):
        additions = self.add_mixed_sources()
        grouped = self.replay(compare.TARGET, *group(*desktop.MIXED), ("save", "grouped.pdf"))
        single = self.replay(*additions, compare.TARGET, ("save", "single.pdf"))
        self.assert_pending(grouped[1], grouped[2:-2])
        final, expected = grouped[-2], single[-2]
        self.assertEqual(1, final.preview_calls, "the group did not refresh exactly once")
        self.assertEqual((5, 4), (final.pages, final.selected), final.status)
        self.assertEqual((expected.pages, expected.selected), (final.pages, final.selected))
        self.assertTrue(final.flags & desktop.CAN_SAVE, final.status)
        self.assert_target_copy(final, desktop.MIXED_ORDER)
        self.assertIn(f"estimate {len(final.after):,} B", final.status)
        self.assert_same_pages(expected.preview, final.preview, "Before differs")
        self.assert_same_pages(expected.after, final.after, "After differs")
        for name in ("grouped.pdf", "single.pdf"):
            self.assert_saved_order(name, desktop.MIXED_ORDER)
        saved = (self.work / "grouped.pdf").read_bytes()
        self.assert_same_bytes(final.after, saved, "After is not the export")
        self.assert_same_pages((self.work / "single.pdf").read_bytes(), saved, "the exports differ")
        self.assert_new_files("grouped.pdf", "single.pdf")

    def test_failure_at_any_position_keeps_the_successful_files(self):
        order = ["GAMMA", "ALPHA", "BETA", "S1", "S2", "S3", "S4", "S5"]
        groups = {
            "first": (MISSING, "a.pdf", "statement.pdf"),
            "middle": ("a.pdf", MISSING, "statement.pdf"),
            "last": ("a.pdf", "statement.pdf", MISSING),
        }
        for position, names in groups.items():
            with self.subTest(failure=position):
                name = f"{position}.pdf"
                _, _, before, *pending, final, selected, _, _ = self.replay(
                    ("add", "b.pdf"), ("target", desktop.IMPOSSIBLE_TARGET), *group(*names),
                    ("select", 0), ("target", ""), ("save", name),
                )
                self.assertEqual(2, len(pending))
                self.assert_pending(before, pending)
                self.assertEqual(1, final.preview_calls, "the group did not refresh exactly once")
                self.assertEqual(order, self.labels(final.preview))
                # The first page of statement.pdf, the last file that opened.
                self.assertEqual((8, 3), (final.pages, final.selected), final.status)
                self.assertTrue(final.flags & desktop.CAN_SAVE, final.status)
                self.assert_off(final)
                self.assert_reported_once(final, MISSING)
                self.assertIn("Limit exceeded", final.status)
                self.assertNotIn(MISSING, selected.status)
                self.assertIn("Limit exceeded", selected.status)
                self.assert_saved_order(name, order)
        self.assert_new_files(*(f"{position}.pdf" for position in groups))

    def test_failed_group_keeps_the_preview_undo_and_save(self):
        _, _, _, before, pending, final, _, undone = self.replay(
            ("add", "a.pdf"), ("move", 0, 1), ("select", 0), *group(MISSING, ALSO_MISSING),
            ("save", "kept.pdf"), ("undo",),
        )
        self.assert_pending(before, [pending])
        self.assertEqual(0, final.preview_calls, "a failed group sent a preview")
        self.assert_same_bytes(before.preview, final.preview, "a failed group changed the preview")
        self.assertEqual((2, 0), (final.pages, final.selected), final.status)
        self.assertEqual(before.flags, final.flags, final.status)
        for flag in (desktop.CAN_SAVE, desktop.CAN_UNDO):
            self.assertTrue(final.flags & flag, final.status)
        self.assert_reported_once(final, MISSING, ALSO_MISSING)
        self.assert_saved_order("kept.pdf", ["BETA", "ALPHA"])
        self.assertEqual(["ALPHA", "BETA"], self.labels(undone.preview))
        self.assert_new_files("kept.pdf")

    def test_failed_group_in_an_empty_document_allows_another_import(self):
        before, pending, final, recovered = self.replay(
            *group(MISSING, ALSO_MISSING), ("add", "a.pdf"),
        )
        self.assert_pending(before, [pending])
        self.assertEqual((0, 0, b""), (final.pages, final.flags, final.preview), final.status)
        self.assert_reported_once(final, MISSING, ALSO_MISSING)
        self.assertEqual((2, 1), (recovered.pages, recovered.preview_calls), recovered.status)
        self.assertTrue(recovered.flags & desktop.CAN_SAVE, recovered.status)
        self.assertNotIn(MISSING, recovered.status)
        self.assert_new_files()

    def test_first_photo_group_with_a_broken_file_shows_every_valid_photo(self):
        expected = self.replay(("add", "photo A.jpg"), ("add", "C.jpg"))[-1]
        groups = {
            "first": (BROKEN_PHOTO, "photo A.jpg", "C.jpg"),
            "middle": ("photo A.jpg", BROKEN_PHOTO, "C.jpg"),
            "last": ("photo A.jpg", "C.jpg", BROKEN_PHOTO),
        }
        for position, names in groups.items():
            with self.subTest(broken=position):
                name = f"photos-{position}.pdf"
                before, *pending, final, _ = self.replay(*group(*names), ("save", name))
                self.assertEqual(2, len(pending))
                self.assert_pending(before, pending)
                self.assertEqual(1, final.preview_calls, "the group did not refresh exactly once")
                self.assertEqual((2, 1), (final.pages, final.selected), final.status)
                self.assertEqual(["A", "C"], self.labels(final.preview))
                self.assert_same_pages(expected.preview, final.preview, "the photos differ")
                self.assertTrue(final.flags & desktop.CAN_SAVE, final.status)
                self.assertIn(BROKEN_PHOTO, final.status)
                self.assert_saved_order(name, ["A", "C"])
        self.assert_new_files(*(f"photos-{position}.pdf" for position in groups))

    def test_first_photo_after_a_refused_photo_matches_a_fresh_document(self):
        _, refused, retried, _ = self.replay(
            ("add", BROKEN_PHOTO), ("add", "photo A.jpg"), ("save", "retried.pdf"),
        )
        _, fresh, _ = self.replay(("add", "photo A.jpg"), ("save", "fresh.pdf"))
        self.assertEqual((0, 0, b""), (refused.pages, refused.flags, refused.preview))
        self.assertIn(BROKEN_PHOTO, refused.status)
        self.assertNotIn(BROKEN_PHOTO, retried.status)
        self.assertEqual((1, 0, 1), (retried.pages, retried.selected, retried.preview_calls))
        self.assertTrue(retried.flags & desktop.CAN_SAVE, retried.status)
        self.assertEqual((fresh.flags, fresh.options), (retried.flags, retried.options))
        self.assert_same_pages(fresh.preview, retried.preview, "the previews differ")
        for name in ("retried.pdf", "fresh.pdf"):
            self.assert_saved_order(name, ["A"])
        saved = [(self.work / name).read_bytes() for name in ("fresh.pdf", "retried.pdf")]
        self.assert_same_pages(*saved, "the exports differ")
        self.assert_new_files("retried.pdf", "fresh.pdf")

    def cropped_pages(self, content):
        """Name PDF pages by their text and cropped photos by their main color."""
        names = []
        with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
            for page in document:
                text = page.get_text().strip()
                if not text:
                    self.assertEqual(CROP_SIZE, (round(page.rect.width), round(page.rect.height)))
                    shown = page.get_pixmap(alpha=False)
                    center = shown.pixel(shown.width // 2, shown.height // 2)
                    text = ("RED", "GREEN", "BLUE")[center.index(max(center))]
                names.append(text)
        return names

    def test_group_skips_only_the_photo_outside_the_current_crop(self):
        for name, (size, color) in CROP_PHOTOS.items():
            content = io.BytesIO()
            Image.new("RGB", size, color).save(content, "PNG")
            self.protect(name, content.getvalue())
        # The small photo is valid by itself, so only the crop can make it fail.
        self.assertEqual(1, self.replay(("add", TOO_SMALL))[-1].pages)
        order = ["RED", "GREEN", "GAMMA"]
        groups = {
            "first": (TOO_SMALL, "exact.png", "b.pdf"),
            "middle": ("exact.png", TOO_SMALL, "b.pdf"),
            "last": ("exact.png", "b.pdf", TOO_SMALL),
        }
        for position, names in groups.items():
            with self.subTest(too_small=position):
                name = f"cropped-{position}.pdf"
                _, _, before, *pending, final, saved = self.replay(
                    ("add", "large.png"), CROP, *group(*names), ("save", name),
                )
                self.assertEqual(["RED"], self.cropped_pages(before.preview))
                self.assertEqual(2, len(pending))
                self.assert_pending(before, pending)
                self.assertEqual(1, final.preview_calls, "the group did not refresh exactly once")
                self.assertEqual((3, 2), (final.pages, final.selected), final.status)
                self.assertEqual("\t".join(CROP[1:]), final.options, "the crop changed")
                self.assert_reported_once(final, TOO_SMALL)
                self.assertEqual(1, final.status.count("Could not open"), final.status)
                self.assertNotIn("Cannot preview", final.status)
                self.assertTrue(final.flags & desktop.CAN_SAVE, final.status)
                self.assertEqual(order, self.cropped_pages(final.preview))
                self.assertTrue(saved.status.startswith("Saved"), saved.status)
                content = (self.work / name).read_bytes()
                self.assertEqual(order, self.cropped_pages(content))
                self.assert_same_pages(final.preview, content, "the export differs")
        self.assert_new_files(*(f"cropped-{position}.pdf" for position in groups))


if __name__ == "__main__":
    unittest.main()
