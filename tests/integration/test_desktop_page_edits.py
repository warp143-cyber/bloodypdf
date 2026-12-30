"""Replay page turns and crops in the desktop entry, then inspect the previews and saved copies.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_page_edits.py
"""

import io
import unittest

import pymupdf

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_desktop_photos as photos
from test_submission import SubmissionCase

CAN_UNDO, CAN_REDO = 1, 2


def corners():
    """Two pages of 300 by 400 points with a red block at the top left."""
    with pymupdf.open() as document:
        for _ in range(2):
            page = document.new_page(width=300, height=400)
            page.draw_rect((0, 0, 60, 90), color=None, fill=(1, 0, 0))
        return document.tobytes()


class PageEditTests(SubmissionCase):
    setUpClass = classmethod(photos.DesktopPhotoTests.setUpClass.__func__)
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update

    def setUp(self):
        super().setUp()
        self.protect("corners.pdf", corners())
        for name, content in self.sources.items():
            self.protect(name, content)

    def pages(self, content):
        """Size and red area of every page, as whole points from the top left."""
        found = []
        with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
            for page in document:
                shown = page.get_pixmap(alpha=False)
                red = [(x, y) for y in range(shown.height) for x in range(shown.width)
                       if shown.pixel(x, y) == (255, 0, 0)]
                area = (min(x for x, _ in red), min(y for _, y in red),
                        max(x for x, _ in red) + 1, max(y for _, y in red) + 1) if red else None
                found.append(((shown.width, shown.height), area))
        return found

    def test_turn_changes_one_page_and_can_be_undone(self):
        plain, turned = ((300, 400), (0, 0, 60, 90)), ((400, 300), (310, 0, 400, 60))
        steps = self.replay(("add", "corners.pdf"), ("turn", 1, 1), ("save", "turned.pdf"), ("undo",), ("redo",))
        self.assertEqual([plain, turned], self.pages(steps[2].preview))
        self.assertEqual([plain, turned], self.pages((self.work / "turned.pdf").read_bytes()))
        self.assertEqual(1, steps[2].selected)
        self.assertEqual([plain, plain], self.pages(steps[4].preview))
        self.assertTrue(steps[4].flags & CAN_REDO)
        self.assertEqual([plain, turned], self.pages(steps[5].preview))
        self.assert_new_files("turned.pdf")

    def test_left_turn_and_half_turn(self):
        steps = self.replay(("add", "corners.pdf"), ("turn", 0, 3), ("turn", 1, 2))
        self.assertEqual([((400, 300), (0, 240, 90, 300)), ((300, 400), (240, 310, 300, 400))],
                         self.pages(steps[3].preview))

    def test_crop_then_turn_keeps_the_same_content(self):
        steps = self.replay(
            ("add", "corners.pdf"), ("crop", 0, "10,20,30,40"), ("turn", 0, 1), ("save", "part.pdf"),
            ("crop", 0, ""))
        self.assertEqual(((260, 340), (0, 0, 50, 70)), self.pages(steps[2].preview)[0])
        self.assertEqual(((340, 260), (270, 0, 340, 50)), self.pages(steps[3].preview)[0])
        self.assertIn("still in the file", steps[4].status)
        self.assertEqual(((400, 300), (310, 0, 400, 60)), self.pages(steps[5].preview)[0])
        self.assert_new_files("part.pdf")

    def test_refused_crops_keep_the_page_and_explain(self):
        crops = ("300,0,0,0", "1,2,3", "-1,0,0,0", "x,0,0,0")
        steps = self.replay(("add", "corners.pdf"), *(("crop", 0, text) for text in crops))
        for step in steps[2:]:
            self.assertEqual((2, 0, 0), (step.pages, step.preview_calls, step.flags & CAN_UNDO), step.status)
            self.assertRegex(step.status, "Enter whole points|leaves nothing")

    def test_no_change_and_absent_pages_are_ignored(self):
        steps = self.replay(
            ("turn", 0, 1), ("crop", 0, "1,1,1,1"), ("add", "corners.pdf"),
            ("turn", 5, 1), ("turn", 0, 4), ("crop", 0, "0,0,0,0"), ("crop", 0, ""))
        self.assertEqual([0, 0, 2, 2, 2, 2, 2], [step.pages for step in steps[1:]])
        self.assertEqual([0] * 4, [step.preview_calls for step in steps[4:]])

    def test_a_photo_turns_alone_and_is_cropped_in_photo_settings(self):
        steps = self.replay(("add", "A.png"), ("add", "C.png"), ("turn", 0, 1), ("crop", 0, "1,1,1,1"))
        with pymupdf.open(stream=io.BytesIO(steps[2].preview), filetype="pdf") as before, \
                pymupdf.open(stream=io.BytesIO(steps[3].preview), filetype="pdf") as after:
            self.assertEqual((before[0].rect.width, before[0].rect.height),
                             (after[0].rect.height, after[0].rect.width))
            self.assertEqual(before[1].rect, after[1].rect)
        self.assertIn("Photo settings", steps[4].status)


if __name__ == "__main__":
    unittest.main()
