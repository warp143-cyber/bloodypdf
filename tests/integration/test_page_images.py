"""A61 and A62: export one selected page through the real macOS PDFKit helper.

Needs macOS with clang. Compiles the helper into a private temporary folder:
    python3 -B -m unittest discover -s tests/integration -p test_page_images.py
"""

import ctypes
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageOps

REPOSITORY = Path(__file__).resolve().parents[2]
SOURCE = REPOSITORY / "apps" / "desktop" / "macos_export.m"
FRAMEWORKS = ("Foundation", "AppKit", "PDFKit", "CoreGraphics")
COMPILE_SECONDS = 120

JPEG, PNG = 1, 2
FORMATS = {JPEG: "JPEG", PNG: "PNG"}
PIXELS_PER_POINT = 2
MAX_ENCODED_BYTES = 10_000_000

# Two fully saturated levels per channel survive JPEG loss and colour matching.
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
YELLOW, MAGENTA = (255, 255, 0), (255, 0, 255)
CYAN = (0, 255, 255)
COLOURS = (RED, GREEN, BLUE, YELLOW, MAGENTA, CYAN)

# All pages share one size, so only their content can reveal a wrong page.
PAGE_SIZE = (240, 160)
# Top left, top right and bottom left. The empty corner exposes turns and flips.
MARKERS = ((10, 10, 50, 40), (190, 10, 230, 40), (10, 120, 50, 150))
PAGES = (
    ("S1", (YELLOW, YELLOW, YELLOW)),
    ("S2", (RED, GREEN, BLUE)),
    ("S3", (MAGENTA, CYAN, MAGENTA)),
)
SELECTED = 1

SIZE_TOLERANCE = 1
LABEL_TOLERANCE = 6
COLOUR_TOLERANCE = 0.005
PIXEL_TOLERANCE = 0.02


def build_pdf(crop=None, rotation=0):
    """Build S1 to S3, optionally cropping and then turning only S2."""
    with pymupdf.open() as document:
        for label, colours in PAGES:
            page = document.new_page(width=PAGE_SIZE[0], height=PAGE_SIZE[1])
            for box, colour in zip(MARKERS, colours, strict=True):
                fill = [channel / 255 for channel in colour]
                page.draw_rect(pymupdf.Rect(box), color=None, fill=fill)
            page.insert_text((84, 95), label, fontsize=48, fontname="helv")
        selected = document[SELECTED]
        if crop is not None:
            selected.set_cropbox(pymupdf.Rect(crop))
        selected.set_rotation(rotation)
        return document.tobytes()


def reference_page(data):
    """Rasterize S2 with MuPDF and return it with its label area in pixels."""
    scale = pymupdf.Matrix(PIXELS_PER_POINT, PIXELS_PER_POINT)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[SELECTED]
        pixels = page.get_pixmap(matrix=scale, colorspace=pymupdf.csRGB, alpha=False)
        image = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
        (found,) = page.search_for("S2")
        label = (found * page.rotation_matrix + (-4, -4, 4, 4)) * scale
        return image, tuple(label.irect)


def levels(image):
    """Reduce each channel to 0 or 255 so different renderers can be compared."""
    return image.point(lambda value: 255 if value >= 128 else 0)


def colour_counts(image):
    return {colour: count for count, colour in image.getcolors(maxcolors=8)}


def ink_bounds(image, area):
    """Return the bounds of everything that is not white inside an area."""
    return ImageChops.invert(image.crop(area)).getbbox()


@unittest.skipUnless(sys.platform == "darwin", "needs macOS PDFKit")
class PageImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not SOURCE.is_file():
            raise FileNotFoundError(SOURCE)
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-export-")
        cls.addClassCleanup(holder.cleanup)
        library = Path(holder.name).resolve() / "libbloodypdf_export.dylib"
        command = ["clang", "-dynamiclib", "-fobjc-arc"]
        for framework in FRAMEWORKS:
            command += ["-framework", framework]
        command += [str(SOURCE), "-o", str(library)]
        built = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=COMPILE_SECONDS, check=False,
        )
        if built.returncode != 0:
            raise RuntimeError(f"clang exited {built.returncode}:\n{built.stderr}")
        cls.helper = ctypes.CDLL(str(library))
        cls.helper.bp_image_start.argtypes = (
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64, ctypes.c_uint64,
        )
        cls.helper.bp_image_start.restype = ctypes.c_uint64
        cls.helper.bp_image_copy.argtypes = (ctypes.c_void_p, ctypes.c_size_t)
        cls.helper.bp_image_copy.restype = None

    def start(self, data, index, image_format):
        length = 0 if data is None else len(data)
        return self.helper.bp_image_start(data, length, index, image_format)

    def export(self, data, image_format):
        """Export S2 and decode it as an upright, opaque RGB image."""
        size = self.start(data, SELECTED, image_format)
        self.assertGreater(size, 0, "the helper rejected a valid page")
        self.assertLess(size, MAX_ENCODED_BYTES)
        buffer = (ctypes.c_uint8 * size)()
        self.helper.bp_image_copy(buffer, size)
        with Image.open(io.BytesIO(bytes(buffer))) as image:
            self.assertEqual(FORMATS[image_format], image.format)
            image.load()
            upright = ImageOps.exif_transpose(image).convert("RGBA")
        self.assertEqual((255, 255), upright.getextrema()[3], "page is not opaque")
        return upright.convert("RGB")

    def assert_depicts_selected_page(self, data, image_format, markers):
        expected, label = reference_page(data)
        actual = self.export(data, image_format)
        for one, two in zip(expected.size, actual.size, strict=True):
            self.assertAlmostEqual(one, two, delta=SIZE_TOLERANCE)
        common = (0, 0, *map(min, expected.size, actual.size))
        expected = levels(expected.crop(common))
        actual = levels(actual.crop(common))
        total = common[2] * common[3]

        wanted, found = colour_counts(expected), colour_counts(actual)
        self.assertEqual(set(markers), set(COLOURS) & set(wanted), "bad reference")
        for colour in COLOURS:
            self.assertAlmostEqual(
                wanted.get(colour, 0), found.get(colour, 0),
                delta=total * COLOUR_TOLERANCE, msg=f"pixels of colour {colour}",
            )

        # The fonts may differ slightly, but the label must sit in the same place.
        wanted_ink, found_ink = ink_bounds(expected, label), ink_bounds(actual, label)
        self.assertIsNotNone(wanted_ink, "bad reference label")
        self.assertIsNotNone(found_ink, "the label is missing")
        for one, two in zip(wanted_ink, found_ink, strict=True):
            self.assertAlmostEqual(one, two, delta=LABEL_TOLERANCE, msg="label bounds")

        changed = ImageChops.difference(expected, actual)
        same = colour_counts(changed).get((0, 0, 0), 0)
        self.assertLessEqual(total - same, total * PIXEL_TOLERANCE, "content moved")

    def test_a61_jpeg_depicts_only_selected_page(self):
        self.assert_depicts_selected_page(build_pdf(), JPEG, (RED, GREEN, BLUE))

    def test_a62_png_depicts_only_selected_page(self):
        self.assert_depicts_selected_page(build_pdf(), PNG, (RED, GREEN, BLUE))

    def test_rotated_page_exports_as_displayed(self):
        for rotation in (90, 180, 270):
            data = build_pdf(rotation=rotation)
            for image_format, name in FORMATS.items():
                with self.subTest(rotation=rotation, format=name):
                    self.assert_depicts_selected_page(
                        data, image_format, (RED, GREEN, BLUE)
                    )

    def test_cropped_and_rotated_page_exports_visible_area(self):
        # The crop starts away from the origin and hides both left markers.
        data = build_pdf(crop=(60, 0, 240, 160), rotation=90)
        for image_format, name in FORMATS.items():
            with self.subTest(format=name):
                self.assert_depicts_selected_page(data, image_format, (GREEN,))

    def test_invalid_calls_return_zero_and_allow_retry(self):
        valid = build_pdf()
        cases = (
            ("null", None, SELECTED, PNG),
            ("empty", b"", SELECTED, PNG),
            ("not a PDF", b"not a PDF", SELECTED, PNG),
            ("truncated", b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog", 0, JPEG),
            ("page after last", valid, len(PAGES), JPEG),
            ("largest index", valid, 2**64 - 1, PNG),
            ("format zero", valid, SELECTED, 0),
            ("unknown format", valid, SELECTED, 3),
        )
        for name, data, index, image_format in cases:
            with self.subTest(name):
                self.assertEqual(0, self.start(data, index, image_format))
        self.assert_depicts_selected_page(valid, PNG, (RED, GREEN, BLUE))


if __name__ == "__main__":
    unittest.main()
