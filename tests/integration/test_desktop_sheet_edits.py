"""Replay edits on two-up sheets, then inspect pairing, selection and saved PDFs.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_sheet_edits.py

A sheet is named by its photos from left to right, so "AC" holds A then C.
These tests cover document behavior only. They say nothing about the installed UI.
"""

import unittest

import pymupdf

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_desktop_photos as photos
import test_photo_layout as layout
from test_submission import SubmissionCase

TWO_UP = photos.TWO_UP
GRAY_TWO_UP = (*TWO_UP, "--grayscale")
# Luma of the solid red, green and blue photos, valid in color and in grayscale.
TONES = {"A": 76, "C": 150, "D": 29}
MOVED = ["D", "AC", "AC"]


def additions(names):
    return [("add", f"{name}.png") for name in names]


class SheetEditTests(SubmissionCase):
    setUpClass = classmethod(photos.DesktopPhotoTests.setUpClass.__func__)
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    add_mixed_sources = desktop.DesktopTests.add_mixed_sources
    open_pdf = photos.DesktopPhotoTests.open_pdf
    assert_saved_matches = photos.DesktopPhotoTests.assert_saved_matches
    assert_imported = photos.DesktopPhotoTests.assert_imported
    assert_gray = photos.DesktopPhotoTests.assert_gray

    def setUp(self):
        super().setUp()
        for name, content in self.sources.items():
            self.protect(name, content)

    def assert_in_slot(self, rect, slot):
        """An uncropped 2:1 photo is centered vertically inside its half."""
        left, top, right, bottom = rect
        start = 10 + 50 * slot
        self.assertGreaterEqual(left, start - layout.TOLERANCE_MM)
        self.assertLessEqual(right, start + 50 + layout.TOLERANCE_MM)
        self.assertGreater(right - left, 30)
        self.assertAlmostEqual(
            right - left, 2 * (bottom - top), delta=3 * layout.TOLERANCE_MM)
        self.assertAlmostEqual(60, (top + bottom) / 2, delta=layout.TOLERANCE_MM)

    def sheet_name(self, page):
        """Check the geometry of a photo sheet and name its photos by their tone."""
        self.assertEqual((120, 120), layout.page_mm(page))
        shown = layout.render(page).convert("L")
        name = ""
        for slot, (rect, _) in enumerate(layout.placements(page)):
            self.assert_in_slot(rect, slot)
            point = tuple(int(value * layout.PIXELS_PER_MM) for value in layout.center(rect))
            tone = shown.getpixel(point)
            photo = min(TONES, key=lambda key: abs(TONES[key] - tone))
            # Allow conversion rounding while keeping all three ranges disjoint.
            self.assertAlmostEqual(tone, TONES[photo], delta=10, msg="unexpected photo tone")
            name += photo
        return name

    def sheets(self, content):
        """Name every page. An imported page is named by its text."""
        names = []
        for page in self.open_pdf(content):
            label = page.get_text().strip()
            if label:
                self.assert_imported(page, label)
            names.append(label or self.sheet_name(page))
        return names

    def assert_sheets(self, expected, step):
        self.assertEqual(len(expected), step.pages, step.status)
        self.assertEqual(expected, self.sheets(step.preview), "preview order")

    def assert_saved_sheets(self, expected, name, step):
        self.assert_saved_matches(name, step)
        self.assertEqual(expected, self.sheets((self.work / name).read_bytes()), name)

    def test_append_and_grayscale_keep_moved_sheets(self):
        self.add_mixed_sources()
        # Separate imports have their own IDs. A duplicated sheet repeats one ID.
        setups = {
            "imported": [*additions("ACACD"), TWO_UP],
            "duplicated": [*additions("ACD"), TWO_UP, ("duplicate", 0)],
        }
        for label, setup in setups.items():
            with self.subTest(setup=label):
                gray, mixed = f"{label}-gray.pdf", f"{label}-mixed.pdf"
                steps = self.replay(
                    *setup, ("move", 2, 0), GRAY_TWO_UP, ("save", gray), ("undo",),
                    ("add", "s2.pdf"), ("save", mixed),
                )
                before, moved, grayed, gray_saved, undone, added, mixed_saved = steps[-7:]
                self.assert_sheets(["AC", "AC", "D"], before)
                self.assert_sheets(MOVED, moved)
                self.assert_sheets(MOVED, grayed)
                self.assertEqual(photos.options_text(GRAY_TWO_UP), grayed.options)
                for page in self.open_pdf(grayed.preview):
                    self.assert_gray(layout.render(page))
                self.assert_saved_sheets(MOVED, gray, gray_saved)
                self.assert_sheets(MOVED, undone)
                self.assert_sheets([*MOVED, "S2"], added)
                self.assertEqual(photos.options_text(TWO_UP), added.options)
                self.assert_saved_sheets([*MOVED, "S2"], mixed, mixed_saved)
        self.assert_new_files(
            *(f"{label}-{kind}.pdf" for label in setups for kind in ("gray", "mixed")))

    def check_selection(self, setup, script):
        """Each script entry is an action with its page count and selected position."""
        steps = self.replay(*setup, *(action for action, _, _ in script))
        for number, ((action, pages, selected), step) in enumerate(
            zip(script, steps[len(setup) + 1:], strict=True), 1,
        ):
            with self.subTest(step=number, action=action):
                self.assertEqual((pages, selected), (step.pages, step.selected), step.status)
        self.assert_new_files()
        return steps[len(setup) + 1:]

    def test_two_up_selects_the_sheet_that_holds_the_selected_photo(self):
        steps = self.check_selection(additions("ACDA"), (
            (("select", 1), 4, 1),
            (TWO_UP, 2, 0),
            # The selected sheet is now the reference, so undo selects its first photo.
            (("undo",), 4, 0),
            (("redo",), 2, 0),
        ))
        self.assert_sheets(["AC", "DA"], steps[1])

    def test_one_up_selects_the_first_photo_of_the_selected_sheet(self):
        steps = self.check_selection([*additions("ACDA"), TWO_UP], (
            (("select", 1), 2, 1),
            (photos.RESET, 4, 2),
            (("undo",), 2, 1),
            (("redo",), 4, 2),
        ))
        self.assert_sheets(["AC", "DA"], steps[2])

    def test_selection_follows_positions_when_sheets_share_an_id(self):
        # The second sheet repeats the IDs of the first. An ID lookup would find position 0.
        steps = self.check_selection([*additions("AC"), TWO_UP, ("duplicate", 0)], (
            (("select", 1), 2, 1),
            (photos.RESET, 4, 2),
            (("undo",), 2, 1),
            (("redo",), 4, 2),
            (("select", 3), 4, 3),
            (TWO_UP, 2, 1),
        ))
        self.assert_sheets(["AC", "AC"], steps[-1])

    def test_undo_and_redo_select_the_edited_copy_of_a_duplicated_sheet(self):
        # Both AC sheets look the same and share an ID, so only the position tells them
        # apart. An ID or content lookup would find position 1 for either of them.
        single = ["DA", "AC", "D"]
        doubled = ["DA", "AC", "AC", "D"]
        moved = ["DA", "AC", "D", "AC"]
        script = (
            # Action, selected position, sheets. None marks the seven one-up pages.
            (("duplicate", 1), 2, doubled),
            (("move", 2, 3), 3, moved),
            (("undo",), 2, doubled),
            (("undo",), 1, single),
            (("redo",), 2, doubled),
            (("redo",), 3, moved),
            # Five photos precede the moved copy.
            (photos.RESET, 5, None),
            (("undo",), 3, moved),
            (("undo",), 2, doubled),
            (("undo",), 1, single),
            (("redo",), 2, doubled),
            (("redo",), 3, moved),
            (("redo",), 5, None),
        )
        steps = self.check_selection([*additions("DAACD"), TWO_UP], [
            (action, len(sheets) if sheets else 7, selected)
            for action, selected, sheets in script
        ])
        for number, ((action, _, sheets), step) in enumerate(zip(script, steps, strict=True), 1):
            if sheets:
                with self.subTest(step=number, action=action, check="order"):
                    self.assert_sheets(sheets, step)


class SheetRenderingTest(unittest.TestCase):
    def test_blank_photos_are_rejected(self):
        checker = SheetEditTests()
        size = 120 / layout.MM_PER_POINT
        slot = pymupdf.Rect(10, 47.5, 60, 72.5) / layout.MM_PER_POINT
        for tone, expected in ((150, "C"), (29, "D"), (76, "A"), (255, None), (0, None)):
            with self.subTest(tone=tone), pymupdf.open() as document:
                page = document.new_page(width=size, height=size)
                image = pymupdf.Pixmap(pymupdf.csRGB, 2, 1, bytes([tone]) * 6, False)
                page.insert_image(slot, pixmap=image)
                if expected:
                    self.assertEqual(checker.sheet_name(page), expected)
                else:
                    with self.assertRaisesRegex(AssertionError, "unexpected photo tone"):
                        checker.sheet_name(page)


if __name__ == "__main__":
    unittest.main()
