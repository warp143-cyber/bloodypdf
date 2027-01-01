"""Extreme page lengths of photo PDFs saved by the packaged CLI.

Boxes and placements are inspected without rendering the huge pages.
Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_photo_bounds.py
"""

import itertools
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
import test_photo_layout as layout
from PIL import Image

MAX_POINTS = 14400
TOLERANCE_POINTS = 0.01
ORIENTATION_TAG = 0x0112
CLOCKWISE = 6  # Display the stored pixels turned 90 degrees clockwise.
SIZES = {"skinny": (16000, 160), "tower": (160, 16000), "normal": (400, 200), "tiny": (4, 4)}
# 23000x23 pixels scale to 14400x14.4 points. The neighbors are controls.
PANORAMA_EDGES = (22999, 23000, 23001)
PANORAMA_SHORT = 23


class PhotoBoundsTests(layout.PhotoLayoutCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, size in SIZES.items():
            Image.new("RGB", size, layout.RED).save(cls.work / f"{name}.png")
        exif = Image.Exif()
        exif[ORIENTATION_TAG] = CLOCKWISE
        photo = Image.new("RGB", SIZES["skinny"], layout.RED)
        photo.save(cls.work / "turned.jpg", exif=exif)

    def run_prepare(self, *arguments):
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-bounds-")
        self.addCleanup(holder.cleanup)
        output = Path(holder.name).resolve() / "output.pdf"
        result = subprocess.run(
            [str(self.executable), "prepare", *arguments, "--output", str(output), "--json"],
            cwd=self.work, stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )
        return result, output

    def saved(self, *arguments, pages=1):
        """Return the reopened document; unlike prepare(), set no source DPI."""
        result, output = self.run_prepare(*arguments)
        detail = (result.stdout + result.stderr).decode("utf-8", "replace")
        self.assertEqual(0, result.returncode, detail)
        self.assertEqual("saved", json.loads(result.stdout)["outcome"])
        document = pymupdf.open(output)
        self.addCleanup(document.close)
        self.assertEqual(pages, document.page_count)
        return document

    def assert_page(self, page, expected):
        """Check the displayed MediaBox and visible page size in points."""
        media = (page.mediabox.width, page.mediabox.height)
        if page.rotation % 180:
            media = media[::-1]
        for actual in (media, (page.rect.width, page.rect.height)):
            for wanted, measured in zip(expected, actual, strict=True):
                self.assertAlmostEqual(wanted, measured, delta=TOLERANCE_POINTS)

    def assert_native(self, page, points, pixels):
        """Check one whole photo covers its page with the expected samples."""
        self.assert_page(page, points)
        [(rect, samples)] = layout.placements(page)
        self.assertEqual(pixels, samples)
        edges = (0, 0, *(value * layout.MM_PER_POINT for value in points))
        self.assert_bounds(edges, rect, "photo")

    def test_long_photos_are_capped_without_losing_samples(self):
        cases = (("skinny", (MAX_POINTS, 144)), ("tower", (144, MAX_POINTS)))
        for options in (("--preset", "lossless"), ("--grayscale",)):
            for name, points in cases:
                with self.subTest(name=name, options=options):
                    page = self.saved(f"{name}.png", *options)[0]
                    self.assert_native(page, points, SIZES[name])

    def test_default_page_preserves_fractional_scaled_edge(self):
        for width, suffix in itertools.product((14400, 28800), ("png", "jpg")):
            with self.subTest(width=width, suffix=suffix):
                pixels = (width, 23)
                name = f"thin-{width}.{suffix}"
                Image.new("RGB", pixels, layout.RED).save(self.work / name)
                expected = (MAX_POINTS, 23 * MAX_POINTS / width)
                for options in (("--preset", "lossless"), ()):
                    page = self.saved(name, *options)[0]
                    self.assert_native(page, expected, pixels)
                    [image] = page.get_image_info()
                    self.assertAlmostEqual(image["bbox"][3], expected[1], delta=TOLERANCE_POINTS)

    def test_subpoint_photos_keep_their_size_on_readable_pages(self):
        for height in (9, 8):
            with self.subTest(height=height):
                image = Image.new("RGB", (640, height), layout.BLUE)
                image.paste(layout.RED, (320, 0, 640, height))
                name = f"strip-{height}.png"
                image.save(self.work / name)
                page = self.saved(name, "--source-dpi", "600")[0]
                physical = height * 72 / 600
                self.assert_page(page, (76.8, max(1, physical)))
                [info] = page.get_image_info()
                self.assertAlmostEqual(info["bbox"][3] - info["bbox"][1], physical, delta=0.001)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(10, 10))
                for x, expected in ((pix.width // 4, layout.BLUE), (3 * pix.width // 4, layout.RED)):
                    self.assertEqual(pix.pixel(x, pix.height // 2), expected)

    def test_subpoint_scaled_side_does_not_stretch(self):
        for pixels, options in itertools.product(((23000, 1), (1, 23000)), ((), ("--preset", "lossless"))):
            with self.subTest(pixels=pixels, options=options):
                name = f"line-{pixels[0]}.png"
                Image.new("RGB", pixels, layout.BLUE).save(self.work / name)
                page = self.saved(name, *options)[0]
                self.assert_page(page, tuple(min(edge, MAX_POINTS) for edge in pixels))
                [info] = page.get_image_info()
                rect = pymupdf.Rect(info["bbox"])
                self.assertAlmostEqual(min(rect.width, rect.height), MAX_POINTS / 23000, delta=0.001)
                self.assertAlmostEqual(max(rect.width, rect.height), MAX_POINTS, delta=TOLERANCE_POINTS)

    def test_grayscale_panoramas_fit_the_cap_in_every_direction(self):
        """Scaling 23000 pixels to the cap must not round past the edge limit."""
        for long_edge, tall, turn in itertools.product(PANORAMA_EDGES, (False, True), (0, 90)):
            with self.subTest(long_edge=long_edge, tall=tall, turn=turn):
                stored = (long_edge, PANORAMA_SHORT)
                points = (MAX_POINTS, PANORAMA_SHORT * MAX_POINTS / long_edge)
                if tall:
                    stored = stored[::-1]
                upright = tall == (turn == 0)
                shown = (PANORAMA_SHORT, long_edge) if upright else (long_edge, PANORAMA_SHORT)
                if upright:
                    points = points[::-1]
                name = f"panorama-{stored[0]}x{stored[1]}.png"
                Image.new("RGB", stored, layout.RED).save(self.work / name)
                page = self.saved(name, "--grayscale", "--rotate", str(turn))[0]
                self.assert_native(page, points, shown)
                self.assertLessEqual(max(page.mediabox.width, page.mediabox.height), MAX_POINTS)
                # The shared 0.25 mm tolerance is too loose for a 14.4 point edge.
                [(rect, _)] = layout.placements(page)
                placed = (rect[2] - rect[0], rect[3] - rect[1])
                for wanted, measured in zip(points, placed, strict=True):
                    self.assertAlmostEqual(
                        wanted, measured / layout.MM_PER_POINT, delta=TOLERANCE_POINTS)

    def test_source_dpi_below_the_cap_sets_the_page_size(self):
        for name, points in (("skinny", (8000, 80)), ("tower", (80, 8000))):
            with self.subTest(name=name):
                options = ("--preset", "lossless", "--source-dpi", "144")
                page = self.saved(f"{name}.png", *options)[0]
                self.assert_native(page, points, SIZES[name])

    def test_exif_orientation_applies_and_the_source_is_unchanged(self):
        source = self.work / "turned.jpg"
        before = source.read_bytes()
        page = self.saved(source.name, "--preset", "lossless")[0]
        self.assert_native(page, (144, MAX_POINTS), SIZES["tower"])
        self.assertEqual(before, source.read_bytes())

    def test_png_exif_precedes_rotation_and_crop(self):
        photo = Image.new("RGB", (160, 80), "white")
        photo.paste("black", (0, 0, 80, 80))
        for orientation in (1, 3, 6):
            exif = Image.Exif()
            exif[ORIENTATION_TAG] = orientation
            source = self.work / f"orientation-{orientation}.png"
            photo.save(source, exif=exif)
            before = source.read_bytes()
            for options in ((), ("--preset", "lossless")):
                with self.subTest(orientation=orientation, options=options):
                    page = self.saved(source.name, *options)[0]
                    self.assert_page(page, (80, 160) if orientation == 6 else (160, 80))
                    expected = 255 if orientation == 3 else 0
                    self.assertEqual(page.get_pixmap().pixel(30, 30), (expected,) * 3)
            with self.subTest(orientation=orientation, crop=True):
                crop = "0,80,80,80" if orientation == 6 else "0,0,60,60"
                page = self.saved(source.name, "--crop", crop)[0]
                expected = 0 if orientation == 1 else 255
                self.assertEqual(page.get_pixmap().pixel(30, 30), (expected,) * 3)
            self.assertEqual(before, source.read_bytes())
        # The rotated case also exercises an adjacent right-hand sheet photo.
        turned = "orientation-6.png"
        pair = self.saved(turned, turned, "--per-sheet", "2", "--crop", "0,80,80,80")[0]
        self.assertEqual(len(layout.placements(pair)), 2)
        # A further clockwise turn puts the white half on the left.
        page = self.saved(turned, "--rotate", "90", "--crop", "0,0,60,60")[0]
        self.assertEqual(page.get_pixmap().pixel(30, 30), (255,) * 3)
        result, output = self.run_prepare(turned, "--crop", "80,0,80,80")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(json.loads(result.stdout or result.stderr)["reason"], "invalid_crop")
        self.assertFalse(output.exists())

    def test_normal_pages_beside_a_capped_photo_keep_their_size(self):
        inputs = ("skinny.png", "between.pdf", "normal.png", "tiny.png")
        document = self.saved(*inputs, "--preset", "lossless", pages=4)
        self.assert_native(document[0], (MAX_POINTS, 144), SIZES["skinny"])
        self.assert_page(document[1], (300, 400))
        self.assertIn("BETWEEN", document[1].get_text())
        self.assert_native(document[2], (400, 200), SIZES["normal"])
        self.assert_native(document[3], (4, 4), SIZES["tiny"])

    def test_largest_custom_paper_is_accepted(self):
        page = self.saved("tiny.png", "--paper", "5080x5080mm", "--preset", "lossless")[0]
        self.assert_page(page, (MAX_POINTS, MAX_POINTS))
        [(_, samples)] = layout.placements(page)
        self.assertEqual(SIZES["tiny"], samples)

    def test_paper_above_the_limit_is_refused(self):
        for paper in ("5080.01x5080mm", "5080x5080.01mm"):
            with self.subTest(paper=paper):
                result, output = self.run_prepare("tiny.png", "--paper", paper)
                self.assertGreater(result.returncode, 0)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
