"""Decoded photo samples of PDFs saved by the packaged CLI (A54, A56, A57, A85).

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_photo_samples.py
"""

import io
import json
import os
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageStat

TIMEOUT_SECONDS = 120
# 50.8 mm is exactly 2 inches, or 144 points.
TWO_INCH = ("--paper", "50.8x50.8mm", "--margin-mm", "0", "--fit", "fit")
SHEET_POINTS = 144
LOSSLESS = ("--preset", "lossless")
RED, GREEN, BLUE, YELLOW = (220, 30, 30), (30, 180, 30), (30, 30, 220), (220, 220, 30)
QUADRANTS = {(0, 0): RED, (1, 0): GREEN, (0, 1): BLUE, (1, 1): YELLOW}
EXIF_ORIENTATION = 0x0112
# Upright sizes. The stored JPEG has its width and height swapped.
TURNED = {"turned-portrait.jpg": (300, 600), "turned-landscape.jpg": (600, 300)}


def noise(size, seed):
    pixels = random.Random(seed).randbytes(size[0] * size[1] * 3)
    return Image.frombytes("RGB", size, pixels)


def chart(size):
    """Four distinct colored quadrants with repeatable fine detail."""
    image = Image.new("RGB", size)
    half = (size[0] // 2, size[1] // 2)
    for (column, row), color in QUADRANTS.items():
        # Each quadrant overwrites the area to its right and below.
        image.paste(color, (column * half[0], row * half[1], *size))
    return Image.blend(image, noise(size, 7), 0.15)


def cutout(size):
    """Transparent, half transparent and opaque vertical bands."""
    alpha = Image.new("L", size, 255)
    third = size[0] // 3
    alpha.paste(128, (0, 0, 2 * third, size[1]))
    alpha.paste(0, (0, 0, third, size[1]))
    image = chart(size)
    # Hidden samples are black so that premultiplying cannot alter them.
    image.paste((0, 0, 0), (0, 0, third, size[1]))
    image.putalpha(alpha)
    return image


def write_fixtures(folder):
    chart((600, 600)).save(folder / "large.png")
    chart((600, 600)).save(folder / "large.jpg", quality=92)
    chart((120, 120)).save(folder / "small.png")
    chart((120, 120)).save(folder / "small.jpg", quality=92)
    chart((600, 300)).save(folder / "wide.png")
    chart((600, 301)).save(folder / "tie.png")
    cutout((120, 120)).save(folder / "cutout.png")
    noise((220, 220), 42).save(folder / "noise.png")
    noise((220, 220), 42).save(folder / "noise.jpg", quality=98)
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = 6  # Shown after a clockwise quarter turn.
    for name, size in TURNED.items():
        stored = chart(size).transpose(Image.Transpose.ROTATE_90)  # Counterclockwise.
        stored.save(folder / name, quality=92, exif=exif)


def is_jpeg(document, xref):
    return "DCTDecode" in document.xref_get_key(xref, "Filter")[1]


def decode(document, xref):
    """Decode an embedded image without its mask, page scaling or resampling."""
    if is_jpeg(document, xref):
        # Decode JPEG data with Pillow, as for sources, to avoid decoder differences.
        with Image.open(io.BytesIO(document.xref_stream_raw(xref))) as image:
            return image.copy()
    pixmap = pymupdf.Pixmap(document, xref)
    mode = {1: "L", 3: "RGB"}[pixmap.n]
    return Image.frombytes(mode, (pixmap.width, pixmap.height), pixmap.samples)


def quadrant_color(image, column, row):
    x = round(image.width * (0.25 + 0.5 * column))
    y = round(image.height * (0.25 + 0.5 * row))
    reach = min(image.size) // 8
    patch = image.crop((x - reach, y - reach, x + reach, y + reach))
    return ImageStat.Stat(patch).mean


class PhotoSamplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-samples-")
        cls.addClassCleanup(holder.cleanup)
        cls.inputs = Path(holder.name).resolve() / "inputs"
        cls.inputs.mkdir()
        write_fixtures(cls.inputs)

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-output-")
        self.addCleanup(holder.cleanup)
        self.outputs = Path(holder.name).resolve()
        self.count = 0

    def prepare(self, *arguments, code=0, outcome="saved"):
        """Run one job and return its destination and JSON report."""
        self.count += 1
        output = self.outputs / f"output-{self.count}.pdf"
        result = subprocess.run(
            [str(self.executable), "prepare", *arguments, "--output", str(output), "--json"],
            cwd=self.inputs, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=TIMEOUT_SECONDS,
        )
        detail = result.stderr.decode("utf-8", "replace")
        try:
            report = json.loads(result.stdout)
        except ValueError:
            self.fail(f"exit {result.returncode}, no JSON result: {detail}")
        self.assertEqual((code, outcome), (result.returncode, report["outcome"]), detail)
        self.assertEqual(outcome == "saved", output.exists())
        return output, report

    def reopen(self, *arguments):
        output, _ = self.prepare(*arguments)
        document = pymupdf.open(output)
        self.addCleanup(document.close)
        self.assertEqual(1, document.page_count)
        return document

    def photo(self, document):
        """Return the image and soft mask references of a single-photo page."""
        images = document[0].get_images(full=True)
        self.assertEqual(1, len(images))
        return images[0][:2]

    def source(self, name):
        with Image.open(self.inputs / name) as image:
            return image.copy()

    def assert_same_samples(self, expected, actual):
        self.assertEqual(expected.size, actual.size)
        changed = ImageChops.difference(expected.convert("RGB"), actual.convert("RGB"))
        self.assertIsNone(changed.getbbox(), "decoded color samples changed")

    def assert_pixels(self, document, size):
        """Check the placed photo and that no larger image is embedded anywhere."""
        xref, _ = self.photo(document)
        self.assertEqual(size, decode(document, xref).size)
        for number in range(1, document.xref_length()):
            if document.xref_is_image(number):
                for key, limit in zip(("Width", "Height"), size):
                    value = int(document.xref_get_key(number, key)[1])
                    self.assertLessEqual(value, limit, f"oversized object {number}")

    def assert_fills_sheet(self, document):
        """The sheet and the photo both measure 2 by 2 inches."""
        page = document[0]
        infos = page.get_image_info()
        self.assertEqual(1, len(infos))
        box = pymupdf.Rect(infos[0]["bbox"]) * page.rotation_matrix
        for actual in (page.rect, box):
            for value, expected in zip(actual, (0, 0, SHEET_POINTS, SHEET_POINTS)):
                self.assertAlmostEqual(expected, value, delta=0.01)

    def assert_quadrants(self, image):
        for (column, row), color in QUADRANTS.items():
            actual = quadrant_color(image.convert("RGB"), column, row)
            # The chart blends 15% noise with a mean near 127.5 into each color.
            for value, channel in zip(actual, color):
                self.assertAlmostEqual(channel * 0.85 + 127.5 * 0.15, value, delta=15)

    def assert_gray(self, image):
        red, green, blue = image.convert("RGB").split()
        self.assertIsNone(ImageChops.difference(red, green).getbbox(), "R differs from G")
        self.assertIsNone(ImageChops.difference(green, blue).getbbox(), "G differs from B")

    def test_a54_lossless_changes_no_color_samples(self):
        for name in ("large.png", "large.jpg", "noise.png"):
            for options in ((), TWO_INCH, ("--target", "100MB")):
                with self.subTest(source=name, options=options):
                    document = self.reopen(name, *LOSSLESS, *options)
                    image = decode(document, self.photo(document)[0])
                    self.assert_same_samples(self.source(name), image)

    def test_a54_lossless_misses_target_instead_of_using_lossy_quality(self):
        for name in ("noise.png", "noise.jpg"):
            with self.subTest(source=name):
                options = (*LOSSLESS, "--target", "35000B", "--quality-floor", "55")
                _, report = self.prepare(name, *options, code=2, outcome="limit_missed")
                self.assertEqual(35_000, report["limit_bytes"])
                self.assertGreater(report["actual_bytes"], 35_000)

    def test_lossy_preset_meets_the_target_lossless_missed(self):
        options = ("--preset", "lossy", "--target", "35000B", "--quality-floor", "55")
        output, report = self.prepare("noise.jpg", *options)
        self.assertLessEqual(output.stat().st_size, 35_000)
        self.assertEqual(output.stat().st_size, report["actual_bytes"])

    def test_lossless_resampling_is_not_stored_as_jpeg(self):
        for name in ("large.png", "large.jpg"):
            with self.subTest(source=name):
                document = self.reopen(name, *LOSSLESS, *TWO_INCH, "--dpi", "150")
                self.assert_pixels(document, (300, 300))
                xref, _ = self.photo(document)
                self.assertFalse(is_jpeg(document, xref), "resampled photo stored as JPEG")
                self.assert_quadrants(decode(document, xref))

    def test_lossless_keeps_color_and_alpha_samples(self):
        document = self.reopen("cutout.png", *LOSSLESS)
        xref, mask = self.photo(document)
        self.assertGreater(mask, 0, "transparency was flattened")
        source = self.source("cutout.png")
        self.assert_same_samples(source, decode(document, xref))
        self.assert_same_samples(source.getchannel("A"), decode(document, mask))

    def test_lossy_and_grayscale_never_flatten_alpha(self):
        for options in (("--preset", "lossy"), ("--grayscale",)):
            with self.subTest(options=options):
                document = self.reopen("cutout.png", *options)
                _, mask = self.photo(document)
                self.assertGreater(mask, 0, "transparency was flattened")
                alpha = decode(document, mask).convert("L")
                for share, expected in ((1 / 6, 0), (1 / 2, 128), (5 / 6, 255)):
                    point = (int(alpha.width * share), alpha.height // 2)
                    self.assertAlmostEqual(expected, alpha.getpixel(point), delta=8)

    def test_a56_small_source_is_never_upscaled(self):
        document = self.reopen("small.png", *TWO_INCH, *LOSSLESS, "--dpi", "150")
        self.assert_pixels(document, (120, 120))
        self.assert_fills_sheet(document)
        image = decode(document, self.photo(document)[0])
        self.assert_same_samples(self.source("small.png"), image)

    def test_a56_a85_smallest_ratio_bounds_both_axes(self):
        stretch = (*TWO_INCH[:-1], "stretch")
        cases = (
            ("large.png", TWO_INCH, (300, 300)),
            ("large.jpg", TWO_INCH, (300, 300)),
            ("large.png", (*TWO_INCH, "--max-edge", "200"), (200, 200)),
            ("large.png", (*TWO_INCH, "--max-edge", "450"), (300, 300)),
            ("wide.png", stretch, (300, 150)),
            # Without a layout the page takes the native photo size.
            ("large.png", ("--source-dpi", "300"), (300, 300)),
        )
        for name, options, expected in cases:
            with self.subTest(source=name, options=options):
                document = self.reopen(name, *options, "--dpi", "150")
                self.assert_pixels(document, expected)
                self.assert_fills_sheet(document)
                self.assert_quadrants(decode(document, self.photo(document)[0]))

    def test_sample_count_ties_round_upward(self):
        self.assert_pixels(self.reopen("tie.png", "--max-edge", "300"), (300, 151))

    def test_a57_grayscale_has_equal_channels_for_every_pixel(self):
        for name in ("large.png", "large.jpg"):
            for preset in ((), LOSSLESS):
                with self.subTest(source=name, preset=preset):
                    document = self.reopen(name, "--grayscale", *preset)
                    image = decode(document, self.photo(document)[0])
                    self.assertEqual((600, 600), image.size)
                    self.assert_gray(image)
                    shown = document[0].get_pixmap(colorspace=pymupdf.csRGB, alpha=False)
                    self.assert_gray(Image.open(io.BytesIO(shown.tobytes("png"))))
                    gray = image.convert("L")
                    yellow, blue = quadrant_color(gray, 1, 1), quadrant_color(gray, 0, 1)
                    self.assertGreater(yellow[0] - blue[0], 60, "photo detail was lost")

    def test_layout_only_keeps_original_jpeg_bytes(self):
        original = (self.inputs / "large.jpg").read_bytes()
        for fit in ("fit", "fill", "original", "stretch"):
            with self.subTest(fit=fit):
                document = self.reopen(
                    "large.jpg", "--paper", "A4", "--orientation", "landscape",
                    "--margin-mm", "10", "--align", "top-left", "--fit", fit,
                )
                stream = document.xref_stream_raw(self.photo(document)[0])
                # assertTrue avoids printing image data on failure.
                self.assertTrue(stream == original, "JPEG bytes changed")

    def test_full_crop_keeps_original_jpeg_bytes(self):
        for name, (width, height) in TURNED.items():
            with self.subTest(source=name):
                document = self.reopen(name, "--crop", f"0,0,{width},{height}")
                stream = document.xref_stream_raw(self.photo(document)[0])
                original = (self.inputs / name).read_bytes()
                self.assertTrue(stream == original, "JPEG bytes changed")
                # At 72 DPI each upright pixel measures one point.
                shown = document[0].get_pixmap(colorspace=pymupdf.csRGB, alpha=False)
                self.assertEqual((width, height), (shown.width, shown.height))
                self.assert_quadrants(Image.open(io.BytesIO(shown.tobytes("png"))))

    def test_partial_crop_never_embeds_original_jpeg(self):
        for name, (width, height) in TURNED.items():
            original = (self.inputs / name).read_bytes()
            sizes = ((width // 2, height // 2), (width - 1, height), (width, height - 1))
            for size in sizes:
                with self.subTest(source=name, size=size):
                    document = self.reopen(name, "--crop", f"0,0,{size[0]},{size[1]}")
                    self.assert_pixels(document, size)
                    saved = Path(document.name).read_bytes()
                    self.assertFalse(original in saved, "original JPEG embedded")
                    image = decode(document, self.photo(document)[0]).convert("RGB")
                    expected = chart((width, height)).crop((0, 0, *size))
                    means = ImageStat.Stat(expected).mean, ImageStat.Stat(image).mean
                    for wanted, actual in zip(*means):
                        self.assertAlmostEqual(wanted, actual, delta=5)

    def test_crop_outside_upright_jpeg_is_rejected(self):
        for name, (width, height) in TURNED.items():
            # The stored size does not fit the upright photo.
            for area in ((0, 0, height, width), (1, 0, width, height), (0, 1, width, height)):
                with self.subTest(source=name, area=area):
                    crop = ",".join(map(str, area))
                    _, report = self.prepare(
                        name, "--crop", crop, code=3, outcome="invalid_input")
                    self.assertIn("invalid_crop", json.dumps(report))

    def test_two_up_layout_keeps_both_original_jpegs_in_order(self):
        names = ("large.jpg", "small.jpg")
        document = self.reopen(*names, "--per-sheet", "2")
        page = document[0]
        streams = [document.xref_stream_raw(item[0]) for item in page.get_images(full=True)]
        self.assertEqual(2, len(streams))
        for name in names:
            self.assertTrue((self.inputs / name).read_bytes() in streams, name)
        boxes = [(pymupdf.Rect(item["bbox"]) * page.rotation_matrix, item["width"])
                 for item in page.get_image_info()]
        self.assertEqual([600, 120], [width for _, width in sorted(
            boxes, key=lambda item: item[0].x0)])


if __name__ == "__main__":
    unittest.main()
