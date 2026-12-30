"""Replay a first PDF or photo import and compare its preview with the copy that Save writes.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay:
    python3 -B -m unittest discover -s tests/integration -p test_desktop_initial.py

The first file may reach the preview by a shorter path than later changes. These tests
pin what both paths must show. They say nothing about speed or the installed UI.
"""

import io
import os
import unittest

import pymupdf

# Import the modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_desktop_batch as batch
import test_desktop_compare as compare
from test_submission import SubmissionCase

STATEMENT = ["S1", "S2", "S3", "S4", "S5"]
S5_FIRST = ["S5", "S1", "S2", "S3", "S4"]
LETTERS = ["ALPHA", "BETA", "GAMMA"]
FIRST_PHOTOS = (("photo A.jpg", "A"), ("B.png", "B"))


class DesktopInitialTests(SubmissionCase):
    replay = desktop.DesktopTests.replay
    parse = desktop.DesktopTests.parse
    read_update = desktop.DesktopTests.read_update
    page_label = desktop.DesktopTests.page_label
    labels = desktop.DesktopTests.labels
    assert_same_bytes = compare.DesktopCompareTests.assert_same_bytes
    assert_off = compare.DesktopCompareTests.assert_off
    assert_pending = batch.DesktopBatchTests.assert_pending
    rendered = batch.DesktopBatchTests.rendered
    assert_same_pages = batch.DesktopBatchTests.assert_same_pages

    @classmethod
    def setUpClass(cls):
        desktop.DesktopTests.setUpClass.__func__(cls)

    def assert_shown(self, step, order, selected):
        """The step sent one preview with these pages and can be saved."""
        self.assertEqual(1, step.preview_calls, step.status)
        self.assertEqual((len(order), selected), (step.pages, step.selected), step.status)
        self.assertEqual(order, self.labels(step.preview), "preview order")
        self.assertTrue(step.flags & desktop.CAN_SAVE, step.status)

    def assert_exported(self, shown, saved, name):
        """The saved file holds the previewed bytes and the status gives its size."""
        path = self.work / name
        self.assertTrue(path.is_file(), saved.status)
        content = path.read_bytes()
        self.assert_same_bytes(shown.preview, content, f"{name} is not the preview")
        self.assertIn(f"actual {len(content):,} B", saved.status)

    def test_first_pdf_preview_is_the_untargeted_export(self):
        for source, order in (("statement.pdf", STATEMENT), ("b.pdf", ["GAMMA"])):
            with self.subTest(source=source):
                name = f"copy of {source}"
                _, first, saved = self.replay(("add", source), ("save", name))
                self.assert_shown(first, order, 0)
                self.assert_off(first)
                self.assert_exported(first, saved, name)
                original = (self.work / source).read_bytes()
                self.assert_same_pages(original, first.preview, "the pages differ from the source")
        self.assert_new_files("copy of statement.pdf", "copy of b.pdf")

    def test_limit_set_before_the_first_pdf_applies_to_it(self):
        _, _, first, saved = self.replay(
            ("target", "100MB"), ("add", "statement.pdf"), ("save", "limited.pdf"),
        )
        self.assert_shown(first, STATEMENT, 0)
        self.assertEqual(compare.ALREADY_FITS, first.compare_mode, first.status)
        self.assert_same_bytes(first.preview, first.after, "After is not the original")
        self.assertIn(f"estimate {len(first.preview):,} B", first.status)
        self.assert_exported(first, saved, "limited.pdf")
        self.assert_new_files("limited.pdf")

    def test_impossible_limit_before_the_first_pdf_saves_nothing_until_cleared(self):
        _, _, first, missed, cleared, saved = self.replay(
            ("target", desktop.IMPOSSIBLE_TARGET), ("add", "statement.pdf"),
            ("save", "missed.pdf"), ("target", ""), ("save", "saved.pdf"),
        )
        self.assert_shown(first, STATEMENT, 0)
        self.assert_off(first)
        self.assertIn("Limit exceeded", first.status)
        self.assertIn("Limit exceeded", missed.status)
        self.assertNotIn("Limit exceeded", cleared.status)
        self.assert_same_bytes(first.preview, cleared.preview, "the limit changed Before")
        self.assert_exported(first, saved, "saved.pdf")
        self.assert_new_files("saved.pdf")

    def test_reorder_and_undo_replace_the_first_preview(self):
        _, first, moved, moved_save, undone, undone_save = self.replay(
            ("add", "statement.pdf"), ("move", 4, 0), ("save", "moved.pdf"),
            ("undo",), ("save", "undone.pdf"),
        )
        self.assert_shown(first, STATEMENT, 0)
        self.assert_shown(moved, S5_FIRST, 0)
        self.assert_exported(moved, moved_save, "moved.pdf")
        self.assertEqual(STATEMENT, self.labels(undone.preview))
        self.assertTrue(undone.flags & desktop.CAN_REDO, undone.status)
        self.assert_same_pages(first.preview, undone.preview, "undo did not restore the pages")
        self.assert_exported(undone, undone_save, "undone.pdf")
        self.assert_new_files("moved.pdf", "undone.pdf")

    def test_undo_and_redo_select_the_affected_page(self):
        # Each case has the page to select, its edit, the edited order and the selection
        # after the edit. Undo must select the original page, redo the edited selection.
        cases = (
            (4, ("move", 4, 0), S5_FIRST, 0),
            (2, ("duplicate", 2), ["S1", "S2", "S3", "S3", "S4", "S5"], 3),
            (4, ("delete", 4), STATEMENT[:4], 3),
        )
        for original, edit, order, selected in cases:
            _, _, focused, *steps = self.replay(
                ("add", "statement.pdf"), ("select", original), edit, ("undo",), ("redo",),
            )
            self.assertEqual((5, original), (focused.pages, focused.selected), focused.status)
            expected = ((order, selected), (STATEMENT, original), (order, selected))
            for name, step, shown in zip(("edit", "undo", "redo"), steps, expected, strict=True):
                with self.subTest(edit=edit, step=name):
                    self.assert_shown(step, *shown)
        self.assert_new_files()

    def test_second_add_replaces_the_first_preview(self):
        _, first, second, saved = self.replay(
            ("add", "a.pdf"), ("add", "b.pdf"), ("save", "both.pdf"),
        )
        self.assert_shown(first, LETTERS[:2], 0)
        self.assert_shown(second, LETTERS, 2)
        self.assert_exported(second, saved, "both.pdf")
        self.assert_new_files("both.pdf")

    def test_group_that_starts_with_a_pdf_shows_every_file(self):
        before, pending, final, saved = self.replay(
            *batch.group("a.pdf", "b.pdf"), ("save", "group.pdf"),
        )
        self.assert_pending(before, [pending])
        self.assert_shown(final, LETTERS, 2)
        self.assert_exported(final, saved, "group.pdf")
        self.assert_new_files("group.pdf")

    def test_first_pdf_after_a_refused_file_is_previewed(self):
        _, refused, first, saved = self.replay(
            ("add", "broken.pdf"), ("add", "a.pdf"), ("save", "recovered.pdf"),
        )
        self.assertEqual((0, 0, b""), (refused.pages, refused.flags, refused.preview))
        self.assertIn("broken.pdf", refused.status)
        self.assert_shown(first, LETTERS[:2], 0)
        self.assertNotIn("broken.pdf", first.status)
        self.assert_exported(first, saved, "recovered.pdf")
        self.assert_new_files("recovered.pdf")

    def assert_photo_kept(self, content, source):
        """The only page embeds the exact JPEG, or a PNG with its transparency mask."""
        with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
            self.assertEqual(1, document.page_count, source)
            [image] = document[0].get_images(full=True)
            if source.endswith(".jpg"):
                original = (self.work / source).read_bytes()
                self.assert_same_bytes(original, document.xref_stream_raw(image[0]), source)
            else:
                self.assertGreater(image[1], 0, f"{source} lost its transparency")

    def test_first_photo_preview_is_the_export_and_survives_edit_and_undo(self):
        for source, label in FIRST_PHOTOS:
            with self.subTest(source=source):
                names = [f"{label}-{state}.pdf" for state in ("first", "edited", "undone")]
                _, first, saved, selected, edited, edited_save, undone, undone_save = self.replay(
                    ("add", source), ("save", names[0]), ("select", 0),
                    ("duplicate", 0), ("save", names[1]), ("undo",), ("save", names[2]),
                )
                self.assert_shown(first, [label], 0)
                self.assert_off(first)
                self.assertEqual("", first.options)
                self.assert_photo_kept(first.preview, source)
                self.assert_exported(first, saved, names[0])
                self.assertEqual((1, 0, 0), (selected.pages, selected.selected, selected.preview_calls))
                self.assert_same_bytes(first.preview, selected.preview, "selection changed the preview")
                self.assert_shown(edited, [label, label], 1)
                self.assert_exported(edited, edited_save, names[1])
                self.assertTrue(undone.flags & desktop.CAN_REDO, undone.status)
                self.assert_photo_kept(undone.preview, source)
                self.assert_same_pages(first.preview, undone.preview, "undo did not restore the photo")
                self.assert_exported(undone, undone_save, names[2])
        self.assert_new_files(*(f"{label}-{state}.pdf" for _, label in FIRST_PHOTOS
                                for state in ("first", "edited", "undone")))

    def test_first_photo_preview_matches_the_command_line(self):
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        command = self.executable.parents[1] / "cli" / name
        if not command.is_file():
            self.skipTest(f"CLI is not built: {command}")
        previews = [self.replay(("add", source))[1].preview for source, _ in FIRST_PHOTOS]
        # The inherited prepare helper runs self.executable, which is the replay until here.
        self.executable = command
        for (source, label), preview in zip(FIRST_PHOTOS, previews, strict=True):
            with self.subTest(source=source):
                output = f"{label}-cli.pdf"
                self.prepare(source, output=output)
                content = (self.work / output).read_bytes()
                self.assert_photo_kept(content, source)
                self.assert_same_pages(content, preview, "the desktop differs from the CLI")
        self.assert_new_files(*(f"{label}-cli.pdf" for _, label in FIRST_PHOTOS))


if __name__ == "__main__":
    unittest.main()
