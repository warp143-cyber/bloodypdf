"""Oriented JPEG placement in PDFs saved by the packaged CLI.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_jpeg_placement.py
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageOps

ORIENTATION_TAG = 0x0112
# How to store an upright picture so that each EXIF orientation restores it.
TURN = Image.Transpose
STORE = {
    1: None, 2: TURN.FLIP_LEFT_RIGHT, 3: TURN.ROTATE_180, 4: TURN.FLIP_TOP_BOTTOM,
    5: TURN.TRANSPOSE, 6: TURN.ROTATE_90, 7: TURN.TRANSVERSE, 8: TURN.ROTATE_270,
}
SHAPES = {"landscape": (400, 200), "portrait": (200, 400)}
RED, GREEN, BLUE, YELLOW = (220, 30, 30), (30, 180, 30), (30, 30, 220), (220, 220, 30)

# At 254 DPI ten rendered pixels are exactly one millimetre.
DPI = 254
PIXELS_PER_MM = 10
PIXELS_PER_POINT = DPI / 72
SHEET = ("--paper", "140x120mm", "--orientation", "declared", "--margin-mm", "10")
ALIGNMENTS = {"color": "bottom-right", "gray": "left"}
# Millimetre edges of the fitted photo inside the 120x100 mm usable area.
PLACED = {
    ("landscape", "color"): (10, 50, 130, 110), ("portrait", "color"): (80, 10, 130, 110),
    ("landscape", "gray"): (10, 30, 130, 90), ("portrait", "gray"): (10, 10, 60, 110),
}
# Left and right millimetre limits of the two slots.
SLOTS = ((10, 70), (70, 130))
GRID = (20, 20)
COLOR_TOLERANCE = 16
EDGE_PIXELS = 3


def upright(size):
    """Four quadrants and an off-center black block, unique in every orientation."""
    width, height = size
    image = Image.new("RGB", size, RED)
    image.paste(GREEN, (width // 2, 0, width, height // 2))
    image.paste(BLUE, (0, height // 2, width // 2, height))
    image.paste(YELLOW, (width // 2, height // 2, width, height))
    image.paste((0, 0, 0), (width // 10, height // 10, width * 3 // 10, height // 5))
    return image


def write_fixtures(folder):
    for shape, size in SHAPES.items():
        for orientation, method in STORE.items():
            stored = upright(size)
            if method is not None:
                stored = stored.transpose(method)
            exif = Image.Exif()
            exif[ORIENTATION_TAG] = orientation
            for kind, mode in (("color", "RGB"), ("gray", "L")):
                path = folder / f"{shape}-{kind}-{orientation}.jpg"
                stored.convert(mode).save(path, quality=92, exif=exif)


def render(page):
    pixmap = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def largest_difference(first, second):
    extrema = ImageChops.difference(first, second).getextrema()
    return max(high for _, high in extrema)


class JpegPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-jpeg-")
        cls.addClassCleanup(holder.cleanup)
        cls.inputs = Path(holder.name).resolve()
        write_fixtures(cls.inputs)

    def run_prepare(self, *arguments):
        """Run one job and return its destination, exit code and JSON report."""
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-output-")
        self.addCleanup(holder.cleanup)
        output = Path(holder.name).resolve() / "output.pdf"
        result = subprocess.run(
            [str(self.executable), "prepare", *arguments, "--output", str(output), "--json"],
            cwd=self.inputs, stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )
        self.assertTrue(result.stdout, result.stderr)
        return output, result.returncode, json.loads(result.stdout)

    def open_saved(self, *arguments):
        output, code, report = self.run_prepare(*arguments)
        self.assertEqual((0, "saved"), (code, report["outcome"]), report)
        document = pymupdf.open(output)
        self.addCleanup(document.close)
        self.assertEqual(1, document.page_count)
        return document

    def visible(self, name):
        """Decode a source with Pillow and apply its EXIF orientation once."""
        with Image.open(self.inputs / name) as image:
            return ImageOps.exif_transpose(image).convert("RGB")

    def assert_originals(self, document, names):
        """Every embedded photo is exactly one of the source files."""
        images = document[0].get_images(full=True)
        streams = {document.xref_stream_raw(item[0]) for item in images}
        originals = {(self.inputs / name).read_bytes() for name in names}
        # assertTrue avoids printing image data on failure.
        self.assertTrue(streams == originals, "JPEG bytes changed")

    def assert_shown(self, sheet, expected, box):
        """Compare average colors over a grid of the placed area."""
        shown = sheet.crop(box).resize(GRID, Image.Resampling.BOX)
        wanted = expected.resize(GRID, Image.Resampling.BOX)
        self.assertLessEqual(largest_difference(wanted, shown), COLOR_TOLERANCE)

    def assert_blank_outside(self, sheet, boxes):
        remaining = sheet.copy()
        for left, top, right, bottom in boxes:
            grown = (left - EDGE_PIXELS, top - EDGE_PIXELS,
                     right + EDGE_PIXELS, bottom + EDGE_PIXELS)
            remaining.paste((255, 255, 255), grown)
        white = Image.new("RGB", sheet.size, (255, 255, 255))
        self.assertLessEqual(largest_difference(white, remaining), COLOR_TOLERANCE)

    def assert_single(self, document, expected, shape, kind):
        """Check a fitted photo at the exact offset of its alignment."""
        box = tuple(value * PIXELS_PER_MM for value in PLACED[shape, kind])
        sheet = render(document[0])
        self.assert_shown(sheet, expected, box)
        self.assert_blank_outside(sheet, [box])

    def test_every_orientation_is_upright_and_keeps_the_original(self):
        for shape, size in SHAPES.items():
            for kind, align in ALIGNMENTS.items():
                for orientation in STORE:
                    name = f"{shape}-{kind}-{orientation}.jpg"
                    with self.subTest(source=name):
                        expected = self.visible(name)
                        self.assertEqual(size, expected.size)
                        document = self.open_saved(name, *SHEET, "--fit", "fit", "--align", align)
                        self.assert_single(document, expected, shape, kind)
                        self.assert_originals(document, [name])

    def test_rotation_is_added_to_exif_once(self):
        options = ("--fit", "fit", "--align", ALIGNMENTS["color"], "--rotate", "90")
        for orientation in STORE:
            with self.subTest(orientation=orientation):
                name = f"landscape-color-{orientation}.jpg"
                document = self.open_saved(name, *SHEET, *options)
                # Pillow turns counterclockwise, so 270 is one clockwise turn.
                expected = self.visible(name).transpose(TURN.ROTATE_270)
                self.assert_single(document, expected, "portrait", "color")

    def test_paired_photos_are_upright_and_keep_their_originals(self):
        pairs = (
            ("landscape-color-6.jpg", "portrait-gray-5.jpg"),
            ("portrait-gray-8.jpg", "landscape-color-3.jpg"),
            ("landscape-color-7.jpg", "landscape-color-7.jpg"),
        )
        for names in pairs:
            with self.subTest(sources=names):
                document = self.open_saved(*names, *SHEET, "--fit", "fit", "--per-sheet", "2")
                page = document[0]
                rects = sorted(
                    tuple((pymupdf.Rect(info["bbox"]) * page.rotation_matrix).normalize())
                    for info in page.get_image_info()
                )
                self.assertEqual(2, len(rects))
                sheet = render(page)
                boxes = [tuple(round(v * PIXELS_PER_POINT) for v in rect) for rect in rects]
                for name, box, (left, right) in zip(names, boxes, SLOTS, strict=True):
                    expected = self.visible(name)
                    width, height = box[2] - box[0], box[3] - box[1]
                    self.assertGreater(max(width, height), 45 * PIXELS_PER_MM)
                    ratio = expected.width / expected.height
                    self.assertAlmostEqual(ratio, width / height, delta=0.02)
                    self.assertGreaterEqual(box[0], left * PIXELS_PER_MM - EDGE_PIXELS)
                    self.assertLessEqual(box[2], right * PIXELS_PER_MM + EDGE_PIXELS)
                    self.assert_shown(sheet, expected, box)
                self.assert_blank_outside(sheet, boxes)
                self.assert_originals(document, names)

    def test_crop_beyond_the_visible_photo_is_refused(self):
        # Stored as 200x400 pixels, visible as 400x200.
        name = "landscape-color-6.jpg"
        self.open_saved(name, "--crop", "0,0,400,200")
        for crop in ("0,0,401,200", "1,0,400,200", "400,0,1,1", "0,0,200,400"):
            with self.subTest(crop=crop):
                output, code, report = self.run_prepare(name, "--crop", crop)
                self.assertEqual((3, "invalid_input"), (code, report["outcome"]), report)
                self.assertIn('"invalid_crop"', json.dumps(report))
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
