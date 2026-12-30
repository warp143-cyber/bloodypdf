"""Image fidelity and measured byte limits of PDFs saved by the packaged CLI."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import pymupdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageOps, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures"))
import submission  # noqa: E402

MIXED = (
    "photo A.jpg", "--pages", "2", "statement.pdf", "B.png",
    "--pages", "5", "statement.pdf", "C.jpg",
)
# Name: (inputs, options, limit in bytes, page count)
VARIANTS = {
    "untargeted": (MIXED, (), None, 5),
    "targeted": (MIXED, ("--target", "2MB"), 2_000_000, 5),
    "fitting": (MIXED, ("--target", "100MB"), 100_000_000, 5),
    "bounded": (("photo A.jpg",), ("--max-edge", "600"), None, 1),
}
MIXED_VARIANTS = ("untargeted", "targeted", "fitting")
# Zero-based output page: (source file, dominant channel of its top-left marker)
PHOTOS = {0: ("photo A.jpg", 0), 2: ("B.png", 2), 4: ("C.jpg", 1)}
STATEMENTS = {1: (1, "S2"), 3: (4, "S5")}
MARKER = (0.10, 0.10)
CENTER = (0.50, 0.50)
WHITE = (255, 255, 255)
BLUE = (0, 0, 255)
RENDER_EDGE = 1200
MAX_MEAN_ERROR = 15


def run(command, cwd):
    return subprocess.run(
        [str(part) for part in command], cwd=cwd, capture_output=True, timeout=120,
    )


def cli_path():
    name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
    return Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name


def source_image(path, backing=WHITE):
    """Decode a source photo upright, composited over a solid backing."""
    with Image.open(path) as image:
        upright = ImageOps.exif_transpose(image).convert("RGBA")
    return over(upright, backing)


def over(image, backing):
    base = Image.new("RGBA", image.size, (*backing, 255))
    return Image.alpha_composite(base, image.convert("RGBA")).convert("RGB")


def placement(page):
    """Return the displayed image rectangle and its upright pixel dimensions."""
    images = page.get_image_info()
    if len(images) != 1:
        raise AssertionError(f"expected one image on the photo page, got {len(images)}")
    info = images[0]
    # Image coordinates ignore /Rotate, so apply it to get what a reader sees.
    rect = (pymupdf.Rect(info["bbox"]) * page.rotation_matrix).normalize()
    matrix = pymupdf.Matrix(*info["transform"]) * page.rotation_matrix
    pixels = (info["width"], info["height"])
    if abs(matrix.b) > abs(matrix.a):
        pixels = pixels[::-1]
    return rect, pixels


def crop_to_image(rendered, page):
    rect, _ = placement(page)
    across = rendered.width / page.rect.width
    down = rendered.height / page.rect.height
    return rendered.crop((
        round(rect.x0 * across), round(rect.y0 * down),
        round(rect.x1 * across), round(rect.y1 * down),
    ))


def render(page, backing=WHITE):
    """Render the photo area, showing the backing wherever nothing is painted."""
    zoom = RENDER_EDGE / max(page.rect.width, page.rect.height)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
    image = Image.frombytes(
        "RGBa", (pixmap.width, pixmap.height), pixmap.samples
    ).convert("RGBA")
    return crop_to_image(over(image, backing), page)


def pdfium_photo(page):
    """Locate and render the single photo using PDFium's own page coordinates."""
    photo, = page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])
    left, bottom, right, top = photo.get_bounds()
    scale = RENDER_EDGE / max(page.get_size())
    with closing(page.render(scale=scale)) as bitmap:
        coords = bitmap.get_posconv(page)
        x0, y0 = coords.to_bitmap(left, bottom)
        x1, y1 = coords.to_bitmap(right, top)
        box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        return bitmap.to_pil().crop(box).convert("RGB")


def color_at(image, point):
    x, y = round(point[0] * image.width), round(point[1] * image.height)
    patch = image.crop((x - 2, y - 2, x + 3, y + 3))
    return tuple(ImageStat.Stat(patch).mean)


def mean_error(actual, expected):
    size = (64, max(1, round(64 * expected.height / expected.width)))
    pair = [item.resize(size, Image.Resampling.BOX) for item in (actual, expected)]
    return sum(ImageStat.Stat(ImageChops.difference(*pair)).mean) / 3


def jpeg_stream(document, page_number):
    """Return the compressed bytes of the only image on a photo page."""
    images = document[page_number].get_images(full=True)
    if len(images) != 1:
        raise AssertionError(f"expected one image resource, got {len(images)}")
    return document.xref_stream_raw(images[0][0])


class FidelityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.inputs = Path(temporary.name) / "inputs"
        cls.outputs = Path(temporary.name) / "outputs"
        cls.inputs.mkdir()
        cls.outputs.mkdir()
        submission.generate(cls.inputs)
        cls.saved = {}

    def prepare(self, inputs, options, output):
        result = run(
            [cli_path(), "prepare", *inputs, *options, "--output", output, "--json"],
            self.inputs,
        )
        detail = result.stderr.decode("utf-8", "replace")
        try:
            return result.returncode, json.loads(result.stdout), detail
        except ValueError:
            self.fail(f"exit {result.returncode}, no JSON result: {detail}")

    def save(self, name):
        """Save a variant once and return its path and report."""
        if name not in self.saved:
            inputs, options, limit, count = VARIANTS[name]
            path = self.outputs / f"{name} copy.pdf"
            code, report, detail = self.prepare(inputs, options, path)
            self.assertEqual((code, report["outcome"]), (0, "saved"), detail)
            self.assertEqual(report["page_count"], count)
            self.assertEqual(report["limit_bytes"], limit)
            self.saved[name] = (path, report)
        return self.saved[name]

    def reopen(self, name):
        path, _ = self.save(name)
        document = pymupdf.open(path)
        self.addCleanup(document.close)
        self.assertEqual(document.page_count, VARIANTS[name][3])
        return document

    def assert_channel(self, color, channel):
        others = [value for index, value in enumerate(color) if index != channel]
        self.assertGreater(color[channel] - max(others), 60, f"marker color {color}")

    def assert_upright(self, actual, source_name, channel):
        expected = source_image(self.inputs / source_name)
        self.assertAlmostEqual(
            actual.width / actual.height, expected.width / expected.height, delta=0.03
        )
        self.assert_channel(color_at(actual, MARKER), channel)
        upright = mean_error(actual, expected)
        self.assertLess(upright, MAX_MEAN_ERROR)
        for transpose in Image.Transpose:
            if transpose is Image.Transpose.TRANSPOSE:
                continue  # Keeps the marker corner; the aspect check catches it for A.
            turned = expected.transpose(transpose).resize(expected.size)
            self.assertLess(upright, mean_error(actual, turned), transpose.name)

    def test_photos_keep_order_and_orientation(self):
        for name in MIXED_VARIANTS:
            document = self.reopen(name)
            for number, (source, channel) in PHOTOS.items():
                with self.subTest(variant=name, page=number + 1):
                    self.assert_upright(render(document[number]), source, channel)

    def test_statement_pages_keep_text_and_vector_border(self):
        original = pymupdf.open(self.inputs / "statement.pdf")
        self.addCleanup(original.close)

        def shapes(page):
            return [
                (tuple(round(value, 1) for value in drawing["rect"]),
                 [item[0] for item in drawing["items"]])
                for drawing in page.get_drawings()
            ]

        for name in MIXED_VARIANTS:
            document = self.reopen(name)
            for number, (source_number, label) in STATEMENTS.items():
                with self.subTest(variant=name, page=number + 1):
                    page, source = document[number], original[source_number]
                    self.assertIn(label, page.get_text())
                    self.assertEqual(page.get_text(), source.get_text())
                    self.assertEqual(shapes(page), shapes(source))
            with self.subTest(variant=name, check="border"):
                kinds = [kind for _, items in shapes(document[1]) for kind in items]
                # A rectangle is either one "re" operator or four line segments.
                self.assertTrue("re" in kinds or kinds.count("l") >= 4, kinds)

    def test_transparent_cutout_shows_the_backing(self):
        for name in MIXED_VARIANTS:
            with self.subTest(variant=name):
                page = self.reopen(name)[2]
                self.assertGreater(min(color_at(render(page), CENTER)), 235)
                on_blue = render(page, BLUE)
                self.assert_channel(color_at(on_blue, CENTER), 2)
                expected = source_image(self.inputs / "B.png", BLUE)
                self.assertLess(mean_error(on_blue, expected), MAX_MEAN_ERROR)

    def test_jpeg_streams_are_unchanged_when_no_reduction_is_needed(self):
        for name in ("untargeted", "fitting"):
            document = self.reopen(name)
            for number in (0, 4):
                source = PHOTOS[number][0]
                with self.subTest(variant=name, source=source):
                    # assertTrue avoids printing megabytes of image data on failure.
                    self.assertTrue(
                        jpeg_stream(document, number)
                        == (self.inputs / source).read_bytes(),
                        "compressed JPEG bytes changed",
                    )

    def test_reported_length_is_the_saved_length(self):
        for name, (_, _, limit, _) in VARIANTS.items():
            with self.subTest(variant=name):
                path, report = self.save(name)
                self.assertEqual(report["actual_bytes"], path.stat().st_size)
                if limit is not None:
                    self.assertLessEqual(path.stat().st_size, limit)

    def test_two_megabyte_target_required_a_reduction(self):
        path, _ = self.save("untargeted")
        self.assertGreater(
            path.stat().st_size, 2_000_000, "fixtures already fit the 2 MB target"
        )
        document = self.reopen("targeted")
        self.assertTrue(any(
            jpeg_stream(document, number)
            != (self.inputs / PHOTOS[number][0]).read_bytes()
            for number in (0, 4)
        ), "no JPEG was recompressed")

    def test_impossible_target_reports_an_achievable_length(self):
        missed = self.outputs / "missed.pdf"
        code, report, detail = self.prepare(MIXED, ("--target", "1KB"), missed)
        self.assertEqual((code, report["outcome"]), (2, "limit_missed"), detail)
        self.assertEqual(report["limit_bytes"], 1_000)
        self.assertIs(type(report["actual_bytes"]), int)
        self.assertGreater(report["actual_bytes"], 1_000)
        self.assertFalse(missed.exists())

        # A measured candidate must fit once the limit is rounded up past it.
        kilobytes = -(-report["actual_bytes"] // 1_000)
        retry = self.outputs / "retry.pdf"
        code, saved, detail = self.prepare(
            MIXED, ("--target", f"{kilobytes}KB"), retry
        )
        self.assertEqual((code, saved["outcome"]), (0, "saved"), detail)
        self.assertEqual(saved["actual_bytes"], retry.stat().st_size)
        self.assertLessEqual(retry.stat().st_size, kilobytes * 1_000)

    def test_dimension_bound_resizes_and_keeps_photo_upright(self):
        document = self.reopen("bounded")
        _, pixels = placement(document[0])
        self.assertEqual(pixels, (600, 300))
        self.assertTrue(
            jpeg_stream(document, 0) != (self.inputs / "photo A.jpg").read_bytes()
        )
        self.assert_upright(render(document[0]), *PHOTOS[0])

    def test_pdfium_agrees_on_text_and_order(self):
        for name in MIXED_VARIANTS:
            path, _ = self.save(name)
            with pdfium.PdfDocument(path) as pdf:
                self.assertEqual(len(pdf), VARIANTS[name][3])
                for number, page in enumerate(pdf):
                    with self.subTest(variant=name, page=number + 1):
                        text = page.get_textpage().get_text_range()
                        if number in STATEMENTS:
                            self.assertIn(STATEMENTS[number][1], text)
                        else:
                            self.assertEqual(text.strip(), "")
                            self.assert_upright(pdfium_photo(page), *PHOTOS[number])


if __name__ == "__main__":
    unittest.main()
