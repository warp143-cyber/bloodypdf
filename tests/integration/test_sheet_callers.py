"""Compare photo sheets saved by the CLI, consumer and desktop (A46 to A53, A96, A106).

Run with BLOODYPDF_CODEC_OUT set to the folder that contains cli/bloodypdf, desktop/replay
and photo_consumer, all linked with the optional photo decoder:
    python3 -B -m unittest discover -s tests/integration -p test_sheet_callers.py

test_photo_layout.py measures the geometry in full. Here each scenario checks the page size
and at most one marker, so that callers cannot agree by all ignoring the same flag.
"""

import unittest
from typing import NamedTuple

import pymupdf
from PIL import Image

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_optional_photos as optional
import test_photo_layout as layout

CALLERS = ("cli", "consumer", "desktop")
NATIVE = ("--source-dpi", str(layout.DPI))
SHORT_SHEET = ("--paper", "120x70mm", "--margin-mm", "10")


class Sheet(NamedTuple):
    """Photo flags, the page size in mm and the visible magenta bar of the wide photo."""

    flags: tuple
    size: tuple
    bar: tuple | None = None


def paper(name, orientation, size):
    return Sheet(("--paper", name, "--orientation", orientation), size)


WIDE_PAPERS = (
    paper("A4", "declared", (210, 297)),
    paper("A3", "declared", (297, 420)),
    paper("Letter", "declared", (215.9, 279.4)),  # 612x792 points
    paper("A4", "auto", (297, 210)),
    paper("A4", "portrait", (210, 297)),
)
# A tall photo shows that a declared landscape sheet is not turned to match it.
TALL_PAPERS = (
    paper("200x100mm", "declared", (200, 100)),
    paper("A4", "auto", (210, 297)),
    paper("A4", "landscape", (297, 210)),
)
PLACEMENTS = (
    Sheet((*layout.SHEET, "--align", "center", "--fit", "fit"), (120, 120), (35, 35, 37.5, 85)),
    Sheet((*layout.SHEET, "--align", "top-left", "--fit", "fit"), (120, 120), (35, 10, 37.5, 60)),
    Sheet((*layout.SHEET, "--align", "center", "--fit", "fill"), (120, 120), (10, 10, 15, 110)),
    Sheet((*layout.SHEET, "--align", "center", "--fit", "original"), (120, 120), (10, 10, 15, 110)),
    Sheet((*layout.SHEET, "--align", "center", "--fit", "stretch"),
          (120, 120), (35, 10, 37.5, 110)),
    # Fill and original agree on the square sheet and differ on the short one.
    Sheet((*SHORT_SHEET, "--align", "center", "--fit", "fill"), (120, 70), (35, 10, 37.5, 60)),
    Sheet((*SHORT_SHEET, "--align", "center", "--fit", "original"), (120, 70), (10, 10, 15, 60)),
)
TWO_UP = Sheet(layout.TwoUpTests.OPTIONS, (120, 120))


class SheetCallerTests(optional.PhotoCase):
    assert_bounds = layout.PhotoLayoutCase.assert_bounds
    assert_slot = layout.TwoUpTests.assert_slot

    @classmethod
    def add_variants(cls):
        """Write the layout photos instead of the example B variants."""
        layout.draw_fixtures(cls.fixtures)
        with Image.open(cls.fixtures / "wide.png") as image:
            image.save(cls.fixtures / "wide.webp", "WEBP", lossless=True)

    def assert_sheet(self, name, sheet):
        with pymupdf.open(self.work / name) as document:
            self.assertEqual(1, document.page_count)
            page = document[0]
            self.assertEqual(sheet.size, layout.page_mm(page))
            if sheet.bar:
                bar = layout.color_bounds(layout.render(page), layout.MAGENTA)
                self.assert_bounds(sheet.bar, bar, "magenta bar")

    def compare_sheets(self, inputs, sheets):
        """Save one-page sheets through every caller, require equal files, return CLI names."""
        jobs = [
            (sheet, (*sheet.flags, *NATIVE), [f"sheet-{number}-{caller}.pdf" for caller in CALLERS])
            for number, sheet in enumerate(sheets)
        ]
        # One desktop session saves every sheet, because each photos action replaces all settings.
        actions = [("add", name) for name in inputs]
        for _, flags, names in jobs:
            actions += [("photos", *flags), ("save", names[2])]
        saves = self.run_desktop(*actions)[len(inputs) + 2::2]

        for (sheet, flags, names), step in zip(jobs, saves, strict=True):
            with self.subTest(inputs=inputs, flags=flags):
                value = self.run_cli(*inputs, *flags, output=names[0])
                counted = self.run_consumer(names[1], *inputs, *flags)
                self.assertEqual(str(value["actual_bytes"]), counted)
                self.assertEqual((1, 1), (value["page_count"], step.pages), step.status)
                self.assert_sheet(names[0], sheet)
                expected = (self.work / names[0]).read_bytes()
                for name in names[1:]:
                    path = self.work / name
                    self.assertTrue(path.is_file(), f"{name} was not saved: {step.status}")
                    # Compare as a flag. A byte diff of two PDFs is unreadable.
                    self.assertTrue(expected == path.read_bytes(), f"{name} differs from the CLI")
        self.assert_new_files(*(name for _, _, names in jobs for name in names))
        return [names[0] for _, _, names in jobs]

    def test_a46_a47_a48_paper_and_orientation(self):
        self.compare_sheets(("wide.png",), WIDE_PAPERS)

    def test_a46_custom_landscape_with_a_tall_photo(self):
        self.compare_sheets(("tall.png",), TALL_PAPERS)

    def test_a49_a50_a52_a53_a96_a106_webp_placement(self):
        self.compare_sheets(("wide.webp",), PLACEMENTS)

    def test_a51_two_photos_share_a_sheet_in_order(self):
        [name] = self.compare_sheets(("A.png", "C.png"), (TWO_UP,))
        with pymupdf.open(self.work / name) as document:
            self.assertEqual(2, len(layout.placements(document[0])))
            self.assert_slot(document[0], layout.RED, 0)
            self.assert_slot(document[0], layout.GREEN, 1)


if __name__ == "__main__":
    unittest.main()
