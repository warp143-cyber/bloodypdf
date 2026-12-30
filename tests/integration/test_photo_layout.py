"""Rendered photo layout of PDFs saved by the packaged CLI (A40, A41, A46 to A53).

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_photo_layout.py
"""

import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageDraw

MM_PER_POINT = 25.4 / 72
# At 254 DPI ten source or rendered pixels are exactly one millimetre.
DPI = 254
PIXELS_PER_MM = 10
TOLERANCE_MM = 0.25
COLOR_TOLERANCE = 40

WHITE = (255, 255, 255)
GRAY = (128, 128, 128)
RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
MAGENTA = (255, 0, 255)
CYAN = (0, 255, 255)

# Marker bounds in millimetres inside the 200x100 mm image.
MARKS = {
    RED: (5, 5, 25, 25),
    GREEN: (175, 5, 195, 25),
    BLUE: (5, 75, 25, 95),
    MAGENTA: (50, 0, 55, 100),
    CYAN: (145, 0, 150, 100),
}
SHEET = ("--paper", "120x120mm", "--margin-mm", "10")
USABLE = (10, 10, 110, 110)
# Top-left offsets of a 40x20 mm image inside the 100x100 mm usable area.
ALIGNMENTS = {
    "top-left": (10, 10), "top": (40, 10), "top-right": (70, 10),
    "left": (10, 50), "center": (40, 50), "right": (70, 50),
    "bottom-left": (10, 90), "bottom": (40, 90), "bottom-right": (70, 90),
}


def draw_fixtures(folder):
    wide = Image.new("RGB", (2000, 1000), GRAY)
    draw = ImageDraw.Draw(wide)
    for color, bounds in MARKS.items():
        left, top, right, bottom = (value * PIXELS_PER_MM for value in bounds)
        draw.rectangle((left, top, right - 1, bottom - 1), fill=color)
    wide.save(folder / "wide.png")

    # 60x80 mm: red head above a blue tail, green in the bottom-left corner.
    arrow = Image.new("RGB", (600, 800), GRAY)
    draw = ImageDraw.Draw(arrow)
    draw.polygon(((300, 100), (150, 399), (450, 399)), fill=RED)
    draw.rectangle((270, 400, 329, 699), fill=BLUE)
    draw.rectangle((0, 720, 79, 799), fill=GREEN)
    arrow.save(folder / "arrow.png")

    for name, size, color in (
        ("tall", (1000, 2000), GRAY), ("small", (400, 200), RED),
        ("A", (800, 400), RED), ("C", (800, 400), GREEN), ("D", (800, 400), BLUE),
    ):
        Image.new("RGB", size, color).save(folder / f"{name}.png")

    with pymupdf.open() as document:
        document.new_page(width=300, height=400).insert_text((50, 50), "BETWEEN")
        document.save(folder / "between.pdf")


def hundredths(value):
    """Round to 0.01 with ties upward, as the layout contract states."""
    return math.floor(value * 100 + 0.5) / 100


def page_mm(page):
    size = (page.rect.width, page.rect.height)
    return tuple(hundredths(value * MM_PER_POINT) for value in size)


def placements(page):
    """Return displayed image rectangles in mm and pixel sizes, left to right."""
    found = []
    for info in page.get_image_info():
        rect = (pymupdf.Rect(info["bbox"]) * page.rotation_matrix).normalize()
        matrix = pymupdf.Matrix(*info["transform"]) * page.rotation_matrix
        pixels = (info["width"], info["height"])
        if abs(matrix.b) > abs(matrix.a):
            pixels = pixels[::-1]
        found.append((tuple(value * MM_PER_POINT for value in rect), pixels))
    return sorted(found)


def render(page):
    pixmap = page.get_pixmap(dpi=DPI, alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def difference(image, color):
    """Return the largest channel difference from a color at every pixel."""
    bands = ImageChops.difference(image, Image.new("RGB", image.size, color)).split()
    return ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])


def bounds_mm(mask):
    box = mask.getbbox()
    return None if box is None else tuple(value / PIXELS_PER_MM for value in box)


def painted_bounds(image):
    mask = difference(image, WHITE).point(lambda value: 255 * (value > COLOR_TOLERANCE))
    return bounds_mm(mask)


def color_bounds(image, color):
    mask = difference(image, color).point(lambda value: 255 * (value <= COLOR_TOLERANCE))
    return bounds_mm(mask)


def center(bounds):
    return (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2


def clipped(bounds, area):
    left, top = max(bounds[0], area[0]), max(bounds[1], area[1])
    right, bottom = min(bounds[2], area[2]), min(bounds[3], area[3])
    return (left, top, right, bottom) if left < right and top < bottom else None


class PhotoLayoutCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-layout-")
        cls.addClassCleanup(holder.cleanup)
        cls.work = Path(holder.name).resolve()
        draw_fixtures(cls.work)

    def prepare(self, *arguments, pages=1):
        """Save to a fresh destination and return the reopened document."""
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-output-")
        self.addCleanup(holder.cleanup)
        output = Path(holder.name).resolve() / "output.pdf"
        result = subprocess.run(
            [str(self.executable), "prepare", *arguments, "--source-dpi", str(DPI),
             "--output", str(output), "--json"],
            cwd=self.work, stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )
        detail = (result.stdout + result.stderr).decode("utf-8", "replace")
        self.assertEqual(0, result.returncode, detail)
        report = json.loads(result.stdout)
        self.assertEqual(("saved", pages), (report["outcome"], report["page_count"]))
        document = pymupdf.open(output)
        self.addCleanup(document.close)
        self.assertEqual(pages, document.page_count)
        return document

    def assert_bounds(self, expected, actual, label=""):
        if expected is None or actual is None:
            self.assertEqual(expected, actual, label)
            return
        for wanted, measured in zip(expected, actual, strict=True):
            self.assertAlmostEqual(
                wanted, measured, delta=TOLERANCE_MM,
                msg=f"{label} expected {expected}, measured {actual}",
            )


class PaperTests(PhotoLayoutCase):
    def test_a46_a47_a48_paper_and_orientation(self):
        cases = (
            ("wide.png", "A4", "declared", (210, 297)),
            ("wide.png", "A3", "declared", (297, 420)),
            ("wide.png", "Letter", "declared", (215.9, 279.4)),  # 612x792 points
            ("tall.png", "200x100mm", "declared", (200, 100)),
            ("wide.png", "50.8x76.25mm", "declared", (50.8, 76.25)),
            ("wide.png", "A4", "auto", (297, 210)),
            ("tall.png", "A4", "auto", (210, 297)),
            ("wide.png", "A4", "portrait", (210, 297)),
            ("tall.png", "A4", "landscape", (297, 210)),
        )
        for source, paper, orientation, expected in cases:
            with self.subTest(source=source, paper=paper, orientation=orientation):
                options = ("--paper", paper, "--orientation", orientation)
                page = self.prepare(source, *options)[0]
                self.assertEqual(expected, page_mm(page))

    def test_any_placement_flag_activates_automatic_a4(self):
        for options in (("--margin-mm", "10"), ("--fit", "fit"), ("--per-sheet", "1")):
            with self.subTest(options=options):
                page = self.prepare("wide.png", *options)[0]
                self.assertEqual((297, 210), page_mm(page))

    def test_without_placement_the_page_is_the_native_photo(self):
        page = self.prepare("wide.png")[0]
        self.assertEqual((200, 100), page_mm(page))
        self.assert_bounds((0, 0, 200, 100), painted_bounds(render(page)))


class PlacementTests(PhotoLayoutCase):
    def assert_placed(self, options, scale, offset, area=USABLE):
        """Check paint, every marker and the image size before clipping."""
        page = self.prepare("wide.png", *options)[0]
        image = render(page)

        def placed(bounds):
            corners = [offset[i % 2] + scale[i % 2] * v for i, v in enumerate(bounds)]
            return clipped(corners, area)

        self.assert_bounds(placed((0, 0, 200, 100)), painted_bounds(image), "photo")
        for color, bounds in MARKS.items():
            self.assert_bounds(placed(bounds), color_bounds(image, color), f"{color}")

        [(rect, pixels)] = placements(page)
        # Scale by the samples kept, so cropped samples and clip paths both pass.
        full = (
            hundredths((rect[2] - rect[0]) * 2000 / pixels[0]),
            hundredths((rect[3] - rect[1]) * 1000 / pixels[1]),
        )
        self.assertEqual((200 * scale[0], 100 * scale[1]), full)
        return rect

    def test_a49_centered_fit_with_margin(self):
        options = (*SHEET, "--align", "center", "--fit", "fit")
        rect = self.assert_placed(options, (0.5, 0.5), (10, 35))
        self.assertEqual((10, 35, 110, 85), tuple(map(hundredths, rect)))

    def test_a50_a52_a53_fit_modes_scale_and_clip(self):
        cases = (
            ("fill", "center", (1, 1), (-40, 10)),
            ("fill", "left", (1, 1), (10, 10)),
            ("fill", "right", (1, 1), (-90, 10)),
            ("original", "center", (1, 1), (-40, 10)),
            ("stretch", "center", (0.5, 1), (10, 10)),
        )
        for fit, align, scale, offset in cases:
            with self.subTest(fit=fit, align=align):
                options = (*SHEET, "--align", align, "--fit", fit)
                self.assert_placed(options, scale, offset)

    def test_a52_original_differs_from_fill_on_a_short_sheet(self):
        sheet = ("--paper", "120x70mm", "--margin-mm", "10", "--align", "center")
        for fit, scale, offset in (("original", 1, (-40, -15)), ("fill", 0.5, (10, 10))):
            with self.subTest(fit=fit):
                options = (*sheet, "--fit", fit)
                self.assert_placed(options, (scale, scale), offset, (10, 10, 110, 60))

    def test_every_alignment_positions_a_small_photo(self):
        for align, (left, top) in ALIGNMENTS.items():
            with self.subTest(align=align):
                options = (*SHEET, "--fit", "original", "--align", align)
                image = render(self.prepare("small.png", *options)[0])
                expected = (left, top, left + 40, top + 20)
                self.assert_bounds(expected, painted_bounds(image))


class TwoUpTests(PhotoLayoutCase):
    OPTIONS = (*SHEET, "--align", "center", "--fit", "fit", "--per-sheet", "2")

    def assert_slot(self, page, color, slot):
        """Check a 2:1 photo is whole, centered vertically and in its half."""
        bounds = color_bounds(render(page), color)
        self.assertIsNotNone(bounds, f"{color} is missing")
        left, right = ((10, 60), (60, 110))[slot]
        self.assertGreaterEqual(bounds[0], left - TOLERANCE_MM)
        self.assertLessEqual(bounds[2], right + TOLERANCE_MM)
        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        self.assertGreater(width, 30)
        self.assertAlmostEqual(width, 2 * height, delta=3 * TOLERANCE_MM)
        self.assertAlmostEqual(60, center(bounds)[1], delta=TOLERANCE_MM)
        return bounds

    def test_a51_two_photos_share_a_sheet_in_order(self):
        for names, colors in ((("A", "C"), (RED, GREEN)), (("C", "A"), (GREEN, RED))):
            with self.subTest(order=names):
                page = self.prepare(*(f"{name}.png" for name in names), *self.OPTIONS)[0]
                self.assertEqual((120, 120), page_mm(page))
                self.assertEqual(2, len(placements(page)))
                for slot, color in enumerate(colors):
                    self.assert_slot(page, color, slot)

    def test_a51_orphan_takes_the_left_slot(self):
        document = self.prepare("A.png", "C.png", "D.png", *self.OPTIONS, pages=2)
        first = self.assert_slot(document[0], RED, 0)
        self.assert_slot(document[0], GREEN, 1)
        orphan = self.assert_slot(document[1], BLUE, 0)
        self.assert_bounds(first, orphan)
        self.assertEqual(1, len(placements(document[1])))
        self.assert_bounds(orphan, painted_bounds(render(document[1])))

    def test_photos_never_pair_across_a_pdf(self):
        document = self.prepare("A.png", "between.pdf", "C.png", *self.OPTIONS, pages=3)
        self.assert_slot(document[0], RED, 0)
        self.assertIn("BETWEEN", document[1].get_text())
        self.assertEqual((300, 400), tuple(document[1].rect.br))
        self.assert_slot(document[2], GREEN, 0)


class GeometryTests(PhotoLayoutCase):
    """Example H: the upward arrow turned clockwise, then cropped."""

    def test_a40_rotation_turns_the_arrow_clockwise(self):
        for turn in (0, 90, 180, 270):
            with self.subTest(turn=turn):
                page = self.prepare("arrow.png", "--rotate", str(turn))[0]
                self.assertEqual((80, 60) if turn % 180 else (60, 80), page_mm(page))
                image = render(page)
                head, tail = (center(color_bounds(image, color)) for color in (RED, BLUE))
                # Bearing from tail to head: 0 is up and 90 is right.
                bearing = math.degrees(math.atan2(head[0] - tail[0], tail[1] - head[1]))
                error = (bearing - turn + 180) % 360 - 180
                self.assertAlmostEqual(0, error, delta=1)

    def test_a41_crop_uses_rotated_coordinates(self):
        # Rotated 800x600: green top left, tail x 100-400, head x 400-700.
        cases = {
            "0,0,400,600": {GREEN: (0, 0, 8, 8), BLUE: (10, 27, 40, 33), RED: None},
            "400,0,400,600": {GREEN: None, BLUE: None, RED: (0, 15, 30, 45)},
        }
        for crop, expected in cases.items():
            with self.subTest(crop=crop):
                page = self.prepare("arrow.png", "--rotate", "90", "--crop", crop)[0]
                self.assertEqual((40, 60), page_mm(page))
                image = render(page)
                for color, bounds in expected.items():
                    self.assert_bounds(bounds, color_bounds(image, color), f"{color}")


if __name__ == "__main__":
    unittest.main()
