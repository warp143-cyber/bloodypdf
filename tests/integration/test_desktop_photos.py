"""Replay desktop photo settings and undo, then inspect previews and saved PDFs.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_photos.py

Each photos action carries the complete settings. An empty one restores the defaults.
These tests cover document behavior only. They say nothing about the installed UI.
"""

import io
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import ImageChops

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_photo_layout as layout
import test_photo_samples as samples
from test_submission import SubmissionCase

NATIVE = ("photos", "--source-dpi", str(layout.DPI))
ROTATED = (*NATIVE, "--rotate", "90")
CROPPED = (*ROTATED, "--crop", "0,0,400,600")
TWO_UP = ("photos", *layout.TwoUpTests.OPTIONS)
RESET = ("photos", "")
ALL_SETTINGS = (
    *CROPPED, "--paper", "120x120mm", "--orientation", "landscape", "--margin-mm", "10",
    "--align", "top-left", "--fit", "fit", "--per-sheet", "2", "--dpi", "150",
    "--grayscale", "--preset", "lossless",
)
LOSSY_WARNING = "Detail may be lost"

# Example H marker bounds in mm: the arrow points right, then only its tail remains.
ROTATED_MARKS = {
    layout.GREEN: (0, 0, 8, 8), layout.BLUE: (10, 27, 40, 33), layout.RED: (40, 15, 70, 45),
}
CROPPED_MARKS = {**ROTATED_MARKS, layout.RED: None}
UPRIGHT_MARKS = {
    layout.GREEN: (0, 72, 8, 80), layout.BLUE: (27, 40, 33, 70), layout.RED: (15, 10, 45, 40),
}
# Example B order with the arrow as C. Settings apply to every photo, and the B.png of
# example B is too small for the crop, so solid 80x40 mm photos stand in for A and B.
MIXED_ARROW = ("A.png", "s2.pdf", "D.png", "s5.pdf", "arrow.png")


def options_text(action):
    """The settings text that a photos action sends and the host should get back."""
    return "\t".join(map(str, action[1:]))


BAD_SETTINGS = (
    ("--paper", "A9"),
    ("--rotate", "45"),
    ("--rotate", "90", "--rotate", "90"),
    ("--grayscale", "--grayscale"),
    ("--per-sheet", "3"),
    ("--margin-mm", "1.234"),
    ("--crop", "0,0,0,10"),
    ("--dpi", "0"),
    ("--preset",),
    ("--unknown", "1"),
)


class DesktopPhotoTests(SubmissionCase):
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    add_mixed_sources = desktop.DesktopTests.add_mixed_sources
    assert_bounds = layout.PhotoLayoutCase.assert_bounds
    assert_slot = layout.TwoUpTests.assert_slot
    assert_gray = samples.PhotoSamplesTest.assert_gray

    @classmethod
    def setUpClass(cls):
        desktop.DesktopTests.setUpClass.__func__(cls)
        with tempfile.TemporaryDirectory(prefix="bloodypdf-photos-") as holder:
            folder = Path(holder)
            layout.draw_fixtures(folder)
            for size in (600, 120):
                samples.chart((size, size)).save(folder / f"chart-{size}.png")
            names = ("arrow.png", "A.png", "C.png", "D.png", "chart-600.png", "chart-120.png")
            cls.sources = {name: (folder / name).read_bytes() for name in names}

    def setUp(self):
        super().setUp()
        # The inherited teardown checks that protected sources stay unchanged.
        for name, content in self.sources.items():
            self.protect(name, content)

    def open_pdf(self, content):
        document = pymupdf.open(stream=io.BytesIO(content), filetype="pdf")
        self.addCleanup(document.close)
        return document

    def assert_saved_matches(self, name, step):
        """The saved copy has the page sizes and rendered pixels of the preview."""
        path = self.work / name
        self.assertTrue(path.is_file(), f"{name} was not saved: {step.status}")
        saved, preview = self.open_pdf(path.read_bytes()), self.open_pdf(step.preview)
        self.assertEqual(step.pages, preview.page_count, step.status)
        self.assertEqual(step.pages, saved.page_count, name)
        for number, (actual, expected) in enumerate(zip(saved, preview)):
            self.assertEqual(expected.rect, actual.rect, f"{name} page {number}")
            changed = ImageChops.difference(layout.render(expected), layout.render(actual))
            self.assertIsNone(changed.getbbox(), f"{name} page {number} differs")

    def assert_arrow(self, step, size, marks):
        self.assertEqual(1, step.pages, step.status)
        self.assert_marks(self.open_pdf(step.preview)[0], size, marks)

    def assert_marks(self, page, size, marks):
        self.assertEqual(size, layout.page_mm(page))
        image = layout.render(page)
        for color, bounds in marks.items():
            self.assert_bounds(bounds, layout.color_bounds(image, color), f"{color}")

    def assert_imported(self, page, label):
        """The page keeps the size, the selectable label and its place from the source."""
        source = self.open_pdf((self.work / f"{label.lower()}.pdf").read_bytes())[0]
        self.assertEqual(source.rect, page.rect, label)
        [expected], words = source.get_text("words"), page.get_text("words")
        self.assertEqual([label], [word[4] for word in words])
        for wanted, measured in zip(expected[:4], words[0][:4], strict=True):
            self.assertAlmostEqual(wanted, measured, delta=0.01, msg=label)

    def assert_mixed_arrow(self, content, solid, arrow, marks):
        """Check A, S2, B, S5 and C by page content, given the photo sizes in mm."""
        document = self.open_pdf(content)
        self.assertEqual(len(MIXED_ARROW), document.page_count)
        self.assert_marks(document[0], solid, {layout.RED: (0, 0, *solid)})
        self.assert_imported(document[1], "S2")
        self.assert_marks(document[2], solid, {layout.BLUE: (0, 0, *solid)})
        self.assert_imported(document[3], "S5")
        self.assert_marks(document[4], arrow, marks)

    def assert_pairs(self, step, sheets):
        """Every sheet holds A on the left and C on the right."""
        self.assertEqual(sheets, step.pages, step.status)
        document = self.open_pdf(step.preview)
        self.assertEqual(sheets, document.page_count)
        for page in document:
            self.assertEqual((120, 120), layout.page_mm(page))
            self.assertEqual(2, len(layout.placements(page)))
            self.assert_slot(page, layout.RED, 0)
            self.assert_slot(page, layout.GREEN, 1)

    def photo_order(self, step):
        """Name single-photo pages by their center color: A is red and C is green."""
        names = []
        for page in self.open_pdf(step.preview):
            self.assertEqual(1, len(layout.placements(page)))
            shown = page.get_pixmap(alpha=False)
            red, green, _ = shown.pixel(shown.width // 2, shown.height // 2)
            names.append("A" if red > green else "C")
        self.assertEqual(step.pages, len(names), step.status)
        return names

    def decoded_photo(self, step):
        document = self.open_pdf(step.preview)
        images = document[0].get_images(full=True)
        self.assertEqual(1, len(images))
        return samples.decode(document, images[0][0])

    def test_a40_a41_a42_rotate_crop_undo_and_redo(self):
        steps = self.replay(
            ("add", "arrow.png"), NATIVE,
            ROTATED, ("save", "rotated.pdf"),
            CROPPED, ("save", "cropped.pdf"),
            ("undo",), ("save", "undone.pdf"),
            ("redo",), ("save", "redone.pdf"),
        )
        self.assert_arrow(steps[2], (60, 80), {})
        for position, name, size, marks in (
            (3, "rotated.pdf", (80, 60), ROTATED_MARKS),
            (5, "cropped.pdf", (40, 60), CROPPED_MARKS),
            (7, "undone.pdf", (80, 60), ROTATED_MARKS),
            (9, "redone.pdf", (40, 60), CROPPED_MARKS),
        ):
            with self.subTest(step=name):
                self.assert_arrow(steps[position], size, marks)
                self.assert_saved_matches(name, steps[position])
        self.assertTrue(steps[5].flags & desktop.CAN_UNDO)
        self.assertFalse(steps[5].flags & desktop.CAN_REDO)
        # Undoing the crop must leave the rotation available to undo as well.
        self.assertTrue(steps[7].flags & desktop.CAN_UNDO)
        self.assertTrue(steps[7].flags & desktop.CAN_REDO)
        self.assert_new_files("rotated.pdf", "cropped.pdf", "undone.pdf", "redone.pdf")

    def test_a40_a41_a42_a81_arrow_as_c_in_a_mixed_job(self):
        self.add_mixed_sources()
        # Each entry: action, saved copy, expected settings, A and B size, C size, C marks.
        # The cropped copy is exported before the undo.
        rotated = (ROTATED, (40, 80), (80, 60), ROTATED_MARKS)
        script = (
            (NATIVE, "native.pdf", NATIVE, (80, 40), (60, 80), UPRIGHT_MARKS),
            (ROTATED, "rotated.pdf", *rotated),
            (CROPPED, "cropped.pdf", CROPPED, (40, 60), (40, 60), CROPPED_MARKS),
            (("undo",), "undone.pdf", *rotated),
        )
        additions = [("add", name) for name in MIXED_ARROW]
        actions = [step for action, name, *_ in script for step in (action, ("save", name))]
        steps = self.replay(*additions, *actions)
        for number, step in enumerate(steps[1:len(additions) + 1], 1):
            self.assertEqual(number, step.pages, step.status)
        edits = steps[len(additions) + 1:]
        for (action, name, settings, solid, arrow, marks), edited, saved in zip(
            script, edits[::2], edits[1::2], strict=True,
        ):
            with self.subTest(step=name, action=action):
                for step in (edited, saved):
                    self.assertEqual(len(MIXED_ARROW), step.pages, step.status)
                    self.assertEqual(options_text(settings), step.options, step.status)
                    self.assertTrue(step.flags & desktop.CAN_UNDO, step.status)
                    self.assertTrue(step.flags & desktop.CAN_SAVE, step.status)
                    self.assertEqual(action == ("undo",), bool(step.flags & desktop.CAN_REDO))
                self.assertTrue(saved.status.startswith("Saved"), saved.status)
                self.assert_mixed_arrow(edited.preview, solid, arrow, marks)
                self.assert_saved_matches(name, saved)
                content = (self.work / name).read_bytes()
                self.assert_mixed_arrow(content, solid, arrow, marks)
        self.assert_new_files(*(name for _, name, *_ in script))

    def test_host_receives_the_current_settings_on_every_update(self):
        script = (
            (("add", "arrow.png"), RESET),
            (NATIVE, NATIVE),
            (CROPPED, CROPPED),
            (ALL_SETTINGS, ALL_SETTINGS),
            (("select", 0), ALL_SETTINGS),
            (("photos", "--crop", "0,0,0,10"), ALL_SETTINGS),
            (("save", "all.pdf"), ALL_SETTINGS),
            (RESET, RESET),
            (("undo",), ALL_SETTINGS),
            (("undo",), CROPPED),
            (("undo",), NATIVE),
            (("undo",), RESET),
            (("redo",), NATIVE),
            (("redo",), CROPPED),
            (("redo",), ALL_SETTINGS),
            (("redo",), RESET),
        )
        steps = self.replay(*(action for action, _ in script))
        self.assertEqual("", steps[0].options)
        for number, ((action, expected), step) in enumerate(zip(script, steps[1:]), 1):
            with self.subTest(step=number, action=action):
                self.assertEqual(options_text(expected), step.options, step.status)
                self.assertEqual(1, step.pages, step.status)
                self.assertTrue(step.flags & desktop.CAN_SAVE, step.status)
        self.assert_new_files("all.pdf")

    def test_a51_two_up_duplicate_undo_redo_and_reset(self):
        steps = self.replay(
            ("add", "A.png"), ("add", "C.png"), TWO_UP, ("save", "pair.pdf"),
            ("duplicate", 0), ("undo",), ("redo",), ("save", "pairs.pdf"),
            RESET, ("save", "single.pdf"), ("undo",),
        )
        self.assertEqual(["A", "C"], self.photo_order(steps[2]))
        for position, sheets in ((3, 1), (5, 2), (6, 1), (7, 2), (11, 2)):
            with self.subTest(step=position):
                self.assert_pairs(steps[position], sheets)
        self.assertEqual(["A", "C", "A", "C"], self.photo_order(steps[9]))
        self.assert_saved_matches("pair.pdf", steps[3])
        self.assert_saved_matches("pairs.pdf", steps[7])
        self.assert_saved_matches("single.pdf", steps[9])
        self.assert_new_files("pair.pdf", "pairs.pdf", "single.pdf")

    def test_a56_a57_grayscale_and_resolution(self):
        resolution = ("photos", *samples.TWO_INCH, *samples.LOSSLESS, "--dpi", "150")
        for source, expected in ((600, 300), (120, 120)):
            with self.subTest(source=source):
                name = f"photo-{source}.pdf"
                steps = self.replay(
                    ("add", f"chart-{source}.png"), resolution,
                    (*resolution, "--grayscale"), ("save", name), ("undo",), RESET,
                )
                for position in (2, 3, 5):
                    page = self.open_pdf(steps[position].preview)[0]
                    self.assertEqual((50.8, 50.8), layout.page_mm(page))
                    image = self.decoded_photo(steps[position])
                    self.assertEqual((expected, expected), image.size)
                self.assert_gray(self.decoded_photo(steps[3]))
                self.assert_gray(layout.render(self.open_pdf(steps[3].preview)[0]))
                for position in (2, 5, 6):
                    red, _, blue = self.decoded_photo(steps[position]).convert("RGB").split()
                    self.assertIsNotNone(
                        ImageChops.difference(red, blue).getbbox(), "color was not kept")
                self.assertEqual((source, source), self.decoded_photo(steps[6]).size)
                self.assert_saved_matches(name, steps[3])
        self.assert_new_files("photo-600.pdf", "photo-120.pdf")

    def test_a55_lossy_warning_is_visible_before_saving(self):
        steps = self.replay(
            ("add", "chart-600.png"), ("photos", "--preset", "lossy"), ("undo",), ("redo",),
            ("photos", *samples.LOSSLESS),
        )
        for position, warned in ((1, False), (2, True), (3, False), (4, True), (5, False)):
            with self.subTest(step=position):
                self.assertEqual(warned, LOSSY_WARNING in steps[position].status,
                                 steps[position].status)
        self.assertTrue(steps[2].flags & desktop.CAN_SAVE)
        self.assert_new_files()

    def test_bad_settings_keep_the_preview_order_and_history(self):
        steps = self.replay(
            ("add", "A.png"), ("add", "C.png"), TWO_UP,
            *(("photos", *flags) for flags in BAD_SETTINGS), ("undo",),
        )
        before = steps[3]
        self.assert_pairs(before, 1)
        self.assertEqual(options_text(TWO_UP), before.options)
        for flags, step in zip(BAD_SETTINGS, steps[4:-1], strict=True):
            with self.subTest(flags=flags):
                self.assertEqual((1, before.selected), (step.pages, step.selected))
                # assertTrue avoids printing PDF data on failure.
                self.assertTrue(step.preview == before.preview, "preview changed")
                self.assertEqual(before.options, step.options)
                self.assertTrue(step.status.strip(), "refusal was not reported")
                self.assertNotEqual(before.status, step.status)
        # One undo reverts the two-up layout, so no refused setting entered the history.
        self.assertEqual(["A", "C"], self.photo_order(steps[-1]))
        self.assertEqual("", steps[-1].options)
        self.assert_new_files()

    def test_photo_too_small_for_the_crop_is_refused_and_keeps_the_document(self):
        # A.png is 800x400 pixels. It is too short for the upright crop. The rotated
        # crop would fit its stored pixels, but not the 400x800 that rotation gives.
        cases = (
            ("upright", (*NATIVE, "--crop", "0,0,400,600"), (40, 60)),
            ("rotated", (*ROTATED, "--crop", "0,0,800,400"), (80, 40)),
        )
        for label, settings, size in cases:
            with self.subTest(crop=label):
                name = f"kept-{label}.pdf"
                _, _, _, before, refused, saved, undone = self.replay(
                    ("add", "arrow.png"), NATIVE, settings,
                    ("add", "A.png"), ("save", name), ("undo",),
                )
                self.assert_arrow(before, size, {})
                self.assertEqual(
                    1, refused.status.count("Could not open A.png (invalid_crop)"), refused.status)
                self.assertEqual((1, 0), (refused.pages, refused.selected), refused.status)
                self.assertEqual(0, refused.preview_calls, "a refused photo sent a preview")
                self.assertTrue(refused.preview == before.preview, "preview changed")
                self.assertEqual(options_text(settings), refused.options)
                self.assertEqual(before.flags, refused.flags, refused.status)
                self.assertTrue(refused.flags & desktop.CAN_UNDO, refused.status)
                self.assertTrue(refused.flags & desktop.CAN_SAVE, refused.status)
                self.assertTrue(saved.status.startswith("Saved"), saved.status)
                self.assert_saved_matches(name, saved)
                # Undo reverts the crop, which was the last edit before the refused photo.
                self.assert_arrow(undone, (60, 80), UPRIGHT_MARKS)
                self.assertEqual(options_text(NATIVE), undone.options)
                self.assertTrue(undone.flags & desktop.CAN_REDO, undone.status)
        self.assert_new_files("kept-upright.pdf", "kept-rotated.pdf")


if __name__ == "__main__":
    unittest.main()
