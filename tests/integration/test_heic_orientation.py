"""HEIC orientation checks for the private native photo adapter.

BLOODYPDF_CODEC_LIB        path of the built adapter library.
BLOODYPDF_HEIC_TRANSFORMS  folder holding 1.heic to 8.heic.

Either variable unset skips. Once both are set, a missing file is an error.

Each file stores the same 160x96 image, with four uniform quadrants, and is
encoded with the heif_orientation (same meaning as EXIF) that matches its name.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_photo_codec import CodecAssertions, load_codec  # noqa: E402

TRANSFORMS_VAR = "BLOODYPDF_HEIC_TRANSFORMS"
STORED_SIZE = (160, 96)
TOLERANCE = 16  # Lossy YUV coding shifts saturated colors slightly.
COLORS = {
    "R": (255, 0, 0),
    "G": (0, 255, 0),
    "B": (0, 0, 255),
    "Y": (255, 255, 0),
}
# Displayed quadrants: top left, top right, bottom left, bottom right.
DISPLAYED = {
    1: "RGBY",
    2: "GRYB",
    3: "YBGR",
    4: "BYRG",
    5: "RBGY",
    6: "BRYG",
    7: "YGBR",
    8: "GYRB",
}


class HeicOrientationTest(CodecAssertions, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = load_codec("bp_heif")
        folder = os.environ.get(TRANSFORMS_VAR)
        if not folder:
            raise unittest.SkipTest(f"{TRANSFORMS_VAR} is not set")
        cls.folder = Path(folder)

    def test_every_orientation(self):
        for orientation, quadrants in DISPLAYED.items():
            with self.subTest(orientation=orientation):
                data = (self.folder / f"{orientation}.heic").read_bytes()
                width, height = STORED_SIZE
                if orientation >= 5:
                    width, height = height, width
                self.assertEqual(self.codec.size(data), (width, height))
                status, pixels, intact = self.codec.decode(data, width * height * 4)
                self.assertEqual(status, 1)
                self.assertTrue(intact, "decoder wrote outside its buffer")
                self.assertEqual(set(pixels[3::4]), {255}, "image is not opaque")
                self.assert_quadrants(pixels, width, height, quadrants)

    def assert_quadrants(self, pixels, width, height, quadrants):
        """Sample inside each quadrant, away from blurred chroma edges."""
        for index, name in enumerate(quadrants):
            row, column = divmod(index, 2)
            for across, down in ((1, 1), (3, 1), (2, 2), (1, 3), (3, 3)):
                x = (4 * column + across) * width // 8
                y = (4 * row + down) * height // 8
                start = (y * width + x) * 4
                actual = tuple(pixels[start : start + 3])
                error = max(abs(a - b) for a, b in zip(actual, COLORS[name]))
                self.assertLessEqual(
                    error, TOLERANCE, f"({x}, {y}) is {actual}, expected {name}"
                )


if __name__ == "__main__":
    unittest.main()
