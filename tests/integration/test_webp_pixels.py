"""Check the exact pixels of opaque and transparent WebP photos in saved PDFs.

Run with BLOODYPDF_CODEC_OUT set to the folder that contains cli/bloodypdf, linked with
the optional photo decoder:
    python3 -B -m unittest discover -s tests/integration -p test_webp_pixels.py
"""

import os
import random
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from test_submission import SubmissionCase

CODEC_OUT = os.environ.get("BLOODYPDF_CODEC_OUT")
SIZE = (64, 48)
PIXELS = SIZE[0] * SIZE[1]
# Colors in steps of 15 give whole numbers on white at each of these opacities.
# Rounding therefore cannot explain a difference.
COLORS = range(0, 256, 15)
OPACITIES = (0, 51, 85, 170, 255)


def on_white(colors, opacities):
    """Composite RGB samples on white with one opacity for each pixel."""
    return bytes(
        (color * opacities[index // 3] + 255 * (255 - opacities[index // 3]) + 127) // 255
        for index, color in enumerate(colors)
    )


class WebpPixelTests(SubmissionCase):
    @classmethod
    def setUpClass(cls):
        # The inherited setup requires BLOODYPDF_OUT, which holds the core-only build.
        if not CODEC_OUT:
            raise unittest.SkipTest("BLOODYPDF_CODEC_OUT is not set")
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(CODEC_OUT).resolve() / "cli" / name
        if not cls.executable.is_file():
            raise FileNotFoundError(cls.executable)
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-fixtures-")
        cls.addClassCleanup(holder.cleanup)
        cls.fixtures = Path(holder.name).resolve()
        cls.write_photos()

    @classmethod
    def write_photos(cls):
        """Write lossless WebP noise, which any lossy step would visibly change."""
        source = random.Random(42)
        cls.opaque = source.randbytes(PIXELS * 3)
        photo = Image.frombytes("RGB", SIZE, cls.opaque)
        photo.save(cls.fixtures / "opaque.webp", "WEBP", lossless=True)

        colors = bytes(source.choices(COLORS, k=PIXELS * 3))
        opacities = bytes(OPACITIES[index % len(OPACITIES)] for index in range(PIXELS))
        cls.composed = on_white(colors, opacities)
        photo = Image.frombytes("RGB", SIZE, colors)
        photo.putalpha(Image.frombytes("L", SIZE, opacities))
        # Keep the colors hidden under fully transparent pixels to expose a lost mask.
        photo.save(cls.fixtures / "transparent.webp", "WEBP", lossless=True, exact=True)

    def samples(self, document, xref, channels):
        pixels = pymupdf.Pixmap(document, xref)
        self.assertEqual((*SIZE, channels), (pixels.width, pixels.height, pixels.n))
        return pixels.samples

    def assert_pixels(self, name, expected):
        """Read the stored samples and any soft mask, so no renderer adds rounding."""
        with pymupdf.open(self.work / name) as document:
            self.assertEqual(1, document.page_count)
            images = document[0].get_images()
            self.assertEqual(1, len(images))
            xref, mask = images[0][:2]
            actual = self.samples(document, xref, 3)
            if mask:
                actual = on_white(actual, self.samples(document, mask, 1))
        changed = sum(one != two for one, two in zip(actual, expected, strict=True))
        self.assertEqual(0, changed, f"{name}: changed samples out of {len(expected)}")

    def check_exact(self, photo, expected, *options):
        """Save without a target, then with a target of exactly that size."""
        value = self.prepare(photo, *options, output="default.pdf")
        self.assertIsNone(value["limit_bytes"])
        self.assert_pixels("default.pdf", expected)
        limit = value["actual_bytes"]
        value = self.prepare(photo, *options, "--target", f"{limit}B", output="target.pdf")
        self.assertEqual(limit, value["limit_bytes"])
        self.assertLessEqual(value["actual_bytes"], limit)
        self.assert_pixels("target.pdf", expected)
        self.assert_new_files("default.pdf", "target.pdf")
        return limit

    def test_opaque_webp_keeps_exact_pixels_when_target_is_met(self):
        self.check_exact("opaque.webp", self.opaque)

    def test_transparent_webp_is_exact_on_white(self):
        self.check_exact("transparent.webp", self.composed)

    def test_lossless_webp_misses_target_instead_of_losing_detail(self):
        limit = self.check_exact("opaque.webp", self.opaque, "--preset", "lossless") - 1
        target = ("opaque.webp", "--target", f"{limit}B", "--preset")
        value = self.prepare(*target, "lossless", output="missed.pdf", outcome="limit_missed")
        self.assertEqual(limit, value["limit_bytes"])
        self.assertGreater(value["actual_bytes"], limit)
        self.assert_new_files("default.pdf", "target.pdf")
        # The same target is reachable with loss, so the miss above was a choice.
        self.prepare(*target, "lossy", output="lossy.pdf")
        self.assert_new_files("default.pdf", "target.pdf", "lossy.pdf")


if __name__ == "__main__":
    unittest.main()
