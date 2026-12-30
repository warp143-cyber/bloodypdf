"""End-to-end tests for embedded image extraction.

Set BLOODYPDF_READER to the built executable. A missing or wrong value fails the
suite. Every PDF is generated here and every PNG is decoded with the standard
library, so expected pixels never depend on the reader itself.
"""

import json
import os
import struct
import subprocess
import tempfile
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from pathlib import Path

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
REJECTED = 3
OUTPUT_FAILED = 4
TIMEOUT_SECONDS = 60
CONCURRENT_RUNS = 4
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS_BY_COLOR_TYPE = {2: 3, 6: 4}

# Name to width, height and color seed. The odd width exposes row padding, and
# the large image needs more than 64 KiB of scanlines.
IMAGES = {
    "Small": (3, 2, 10),
    "Large": (160, 140, 90),
    "Masked": (4, 3, 170),
}
NESTED_PAGE, REUSE_PAGE, HIDDEN_PAGE, BLANK_PAGE = range(1, 5)

# Occurrences in paint order, with left, bottom, width and height in points.
NESTED_PLACEMENTS = [
    ("Small", (72, 600, 90, 60)),
    ("Large", (100, 200, 50, 40)),
    ("Small", (100, 300, 60, 40)),
    ("Small", (200, 300, 60, 40)),
    ("Large", (300, 600, 100, 80)),
]
REUSE_PLACEMENTS = [
    ("Large", (72, 100, 200, 90)),
    ("Small", (72, 400, 30, 120)),
]


def rgb_pixels(name):
    width, height, seed = IMAGES[name]
    return bytes(
        channel % 256
        for y in range(height)
        for x in range(width)
        for channel in (seed + 47 * x + 5 * y, 3 * x + 61 * y, 255 - seed + 11 * x)
    )


def draw(name, box):
    left, bottom, width, height = box
    return b"q %d 0 0 %d %d %d cm /%s Do Q\n" % (
        width, height, left, bottom, name.encode("ascii"),
    )


def stream(dictionary, data):
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (dictionary, len(data), data)


def image_object(width, height, data, extra=b"/ColorSpace /DeviceRGB"):
    return stream(
        b"/Type /XObject /Subtype /Image /Width %d /Height %d"
        b" /BitsPerComponent 8 %s" % (width, height, extra),
        data,
    )


def serialize_pdf(objects):
    """Write objects numbered from one, with the catalog first."""
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        output += b"%010d 00000 n \n" % offset
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    output += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(output)


def build_pdf(xobjects, resources, contents):
    """Build one page per content stream. The first XObject is object 3."""
    first_page = 3 + len(xobjects)
    kids = b" ".join(b"%d 0 R" % (first_page + 2 * i) for i in range(len(contents)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(contents), kids),
        *xobjects,
    ]
    for index, content in enumerate(contents):
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d]"
            b" /Resources << /XObject << %s >> >> /Contents %d 0 R >>"
            % (PAGE_WIDTH, PAGE_HEIGHT, resources, first_page + 2 * index + 1)
        )
        objects.append(stream(b"", content))
    return serialize_pdf(objects)


def sample_pdf():
    small_width, small_height, _ = IMAGES["Small"]
    large_width, large_height, _ = IMAGES["Large"]
    masked_width, masked_height, _ = IMAGES["Masked"]
    mask = bytes(20 * i for i in range(masked_width * masked_height))
    inner = draw("Small", (0, 0, 60, 40))
    outer = (
        draw("Large", (0, 0, 50, 40))
        + b"q 1 0 0 1 0 100 cm /Inner Do Q\n"
        + b"q 1 0 0 1 100 100 cm /Inner Do Q\n"
    )
    xobjects = [
        image_object(small_width, small_height, rgb_pixels("Small")),
        image_object(
            large_width,
            large_height,
            zlib.compress(rgb_pixels("Large")),
            b"/ColorSpace /DeviceRGB /Filter /FlateDecode",
        ),
        image_object(masked_width, masked_height, mask, b"/ColorSpace /DeviceGray"),
        image_object(
            masked_width,
            masked_height,
            rgb_pixels("Masked"),
            b"/ColorSpace /DeviceRGB /SMask 5 0 R",
        ),
        stream(
            b"/Type /XObject /Subtype /Form /BBox [0 0 60 40]"
            b" /Resources << /XObject << /Small 3 0 R >> >>",
            inner,
        ),
        stream(
            b"/Type /XObject /Subtype /Form /BBox [0 0 400 400]"
            b" /Matrix [1 0 0 1 100 200]"
            b" /Resources << /XObject << /Large 4 0 R /Inner 7 0 R >> >>",
            outer,
        ),
    ]
    nested = (
        draw(*NESTED_PLACEMENTS[0]) + b"/Outer Do\n" + draw(*NESTED_PLACEMENTS[-1])
    )
    reuse = b"".join(draw(*placement) for placement in REUSE_PLACEMENTS)
    hidden = (
        # The first image is clipped away entirely and has no ordinal.
        b"q 500 20 50 50 re W n\n" + draw("Small", (72, 300, 100, 80)) + b"Q\n"
        # Only one corner of this image is visible.
        + b"q 72 500 20 20 re W n\n" + draw("Large", (72, 500, 100, 80)) + b"Q\n"
        + draw("Masked", (300, 500, 80, 60))
        # A quarter turn must not affect the source pixels.
        + b"q 0 90 -60 0 300 300 cm /Small Do Q\n"
    )
    resources = b"/Small 3 0 R /Large 4 0 R /Masked 6 0 R /Outer 8 0 R"
    return build_pdf(xobjects, resources, [nested, reuse, hidden, b""])


def paeth(left, above, corner):
    estimate = left + above - corner
    return min((left, above, corner), key=lambda value: abs(estimate - value))


def unfilter(kind, line, previous, channels):
    """Reverse one PNG scanline filter."""
    result = bytearray()
    for index, value in enumerate(line):
        left = result[index - channels] if index >= channels else 0
        corner = previous[index - channels] if index >= channels else 0
        above = previous[index]
        if kind == 0:
            predictor = 0
        elif kind == 1:
            predictor = left
        elif kind == 2:
            predictor = above
        elif kind == 3:
            predictor = (left + above) // 2
        elif kind == 4:
            predictor = paeth(left, above, corner)
        else:
            raise AssertionError(f"unknown PNG filter {kind}")
        result.append((value + predictor) % 256)
    return bytes(result)


def png_chunks(data):
    """Return every chunk after checking framing and checksums."""
    if not data.startswith(PNG_SIGNATURE):
        raise AssertionError("missing PNG signature")
    chunks = []
    position = len(PNG_SIGNATURE)
    while position < len(data):
        length, kind = struct.unpack_from(">I4s", data, position)
        end = position + 8 + length
        body = data[position + 8:end]
        (checksum,) = struct.unpack_from(">I", data, end)
        if checksum != zlib.crc32(kind + body):
            raise AssertionError(f"wrong checksum in PNG chunk {kind!r}")
        chunks.append((kind, body))
        position = end + 4
    return chunks


def decode_png(data):
    """Return width, height and RGBA pixels of an 8-bit truecolor PNG."""
    chunks = png_chunks(data)
    kinds = [kind for kind, _ in chunks]
    if kinds[:1] != [b"IHDR"] or kinds[-1:] != [b"IEND"] or kinds.count(b"IEND") != 1:
        raise AssertionError(f"wrong PNG chunk order {kinds}")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    if (depth, compression, filtering, interlace) != (8, 0, 0, 0):
        raise AssertionError("expected a plain 8-bit PNG without interlacing")
    if color not in CHANNELS_BY_COLOR_TYPE:
        raise AssertionError(f"expected truecolor, got PNG color type {color}")

    inflater = zlib.decompressobj()
    raw = inflater.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    if not inflater.eof or inflater.unused_data:
        raise AssertionError("PNG data is not exactly one zlib stream")
    channels = CHANNELS_BY_COLOR_TYPE[color]
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise AssertionError(f"wrong PNG scanline size {len(raw)}")

    previous = bytes(stride)
    pixels = bytearray()
    for start in range(0, len(raw), stride + 1):
        line = raw[start + 1:start + 1 + stride]
        previous = unfilter(raw[start], line, previous, channels)
        pixels += previous
    if channels == 3:
        pixels = add_opaque_alpha(pixels)
    return width, height, bytes(pixels)


def add_opaque_alpha(rgb):
    return b"".join(bytes(rgb[i:i + 3]) + b"\xff" for i in range(0, len(rgb), 3))


def snapshot(root):
    """Record files by content and links by target, including dangling links."""
    entries = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            entries[name] = ("link", os.readlink(path))
        elif path.is_file():
            entries[name] = ("file", path.read_bytes())
        else:
            entries[name] = ("directory", None)
    return entries


class ExtractImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        value = os.environ.get("BLOODYPDF_READER")
        if not value:
            raise AssertionError("BLOODYPDF_READER must name the reader executable")
        cls.reader = Path(value).resolve()
        if not cls.reader.is_file():
            raise AssertionError(f"BLOODYPDF_READER is not a file, got {cls.reader}")
        cls.sample_data = sample_pdf()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.sample = self.add_file("sample images.pdf", self.sample_data)
        self.output = self.root / "result.png"

    def add_file(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def run_reader(self, *args):
        """Keep temporary files in the fixture folder so leftovers are visible."""
        environment = dict(os.environ)
        for name in ("TMPDIR", "TEMP", "TMP"):
            environment[name] = str(self.root)
        return subprocess.run(
            [str(self.reader), *map(str, args)],
            cwd=self.root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def extract_args(self, page=1, image=1, source=None, output=None):
        return [
            "extract-image", source or self.sample,
            "--page", page, "--image", image, "--output", output or self.output,
        ]

    def extract(self, page, image, output):
        """Extract one image and require that only the output file appears."""
        before = snapshot(self.root)
        result = self.run_reader(*self.extract_args(page, image, output=output))
        self.assertEqual(0, result.returncode, result.stderr)
        after = snapshot(self.root)
        created = after.pop(output.relative_to(self.root).as_posix(), None)
        self.assertIsNotNone(created, "the reader reported success without a file")
        self.assertEqual("file", created[0])
        self.assertTrue(before == after, "extraction changed other files")
        return result

    def assert_pixels(self, name, path):
        width, height, _ = IMAGES[name]
        actual_width, actual_height, pixels = decode_png(path.read_bytes())
        self.assertEqual((width, height), (actual_width, actual_height))
        self.assertTrue(
            add_opaque_alpha(rgb_pixels(name)) == pixels, f"wrong pixels for {name}"
        )

    def assert_rejected(self, args, reason=b"", status=REJECTED):
        before = snapshot(self.root)
        result = self.run_reader(*args)
        self.assertEqual(status, result.returncode, result.stderr)
        self.assertEqual(b"", result.stdout)
        self.assertTrue(result.stderr.strip(), "a rejection must give a reason")
        self.assertIn(reason, result.stderr)
        self.assertTrue(before == snapshot(self.root), "a rejection changed files")

    def listed_images(self, page):
        result = self.run_reader("images", self.sample, "--page", page)
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout)["pages"][0]["images"]

    def assert_page_images(self, page, names):
        """Extract every listed occurrence and compare it with its source."""
        listed = self.listed_images(page)
        self.assertEqual(
            list(range(1, len(names) + 1)), [image["ordinal"] for image in listed]
        )
        for ordinal, name in enumerate(names, start=1):
            with self.subTest(page=page, ordinal=ordinal):
                output = self.root / f"page {page} image {ordinal}.png"
                self.extract(page, ordinal, output)
                self.assert_pixels(name, output)
        return listed

    def assert_placements(self, page, placements):
        listed = self.assert_page_images(page, [name for name, _ in placements])
        for (_, box), image in zip(placements, listed):
            left, bottom, width, height = box
            expected = (
                left, PAGE_HEIGHT - bottom - height, left + width, PAGE_HEIGHT - bottom,
            )
            self.assertEqual(4, len(image["bounds"]))
            for wanted, found in zip(expected, image["bounds"]):
                self.assertAlmostEqual(wanted * 1000, found, delta=1000)

    def test_nested_and_repeated_images_keep_exact_pixels(self):
        self.assert_placements(NESTED_PAGE, NESTED_PLACEMENTS)

    def test_images_reused_on_another_page_keep_exact_pixels(self):
        self.assert_placements(REUSE_PAGE, REUSE_PLACEMENTS)

    def test_clip_mask_and_rotation_do_not_change_source_pixels(self):
        self.assert_page_images(HIDDEN_PAGE, ["Large", "Masked", "Small"])

    def test_success_warns_about_hidden_pixels(self):
        result = self.extract(HIDDEN_PAGE, 1, self.output)
        self.assertRegex((result.stdout + result.stderr).lower(), rb"crop|hidden")

    def test_flags_work_in_any_order(self):
        flags = [("--page", REUSE_PAGE), ("--image", 2), ("--output", None)]
        for index, order in enumerate(permutations(flags)):
            output = self.root / f"order {index}.png"
            args = [
                item
                for flag, value in order
                for item in (flag, output if value is None else value)
            ]
            with self.subTest(order=[flag for flag, _ in order]):
                result = self.run_reader("extract-image", self.sample, *args)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assert_pixels("Small", output)

    def test_malformed_arguments_print_usage(self):
        base = ["extract-image", self.sample]
        page, image = ["--page", "1"], ["--image", "1"]
        output = ["--output", self.output]
        cases = [
            ["extract-image"],
            base,
            base + image + output,
            base + page + output,
            base + page + image,
            base + page + image + ["--output"],
            base + page + page + image + output,
            base + page + image + image + output,
            base + page + image + output + ["--output", self.root / "second.png"],
            base + page + image + output + ["--region", "0,0,1,1"],
            base + page + image + output + ["extra"],
        ]
        # The last value wraps to one in unchecked 64-bit arithmetic.
        invalid_numbers = ["", "0", "-1", "1.0", "1x", "18446744073709551617"]
        for value in invalid_numbers + ["10001"]:
            cases.append(base + ["--page", value] + image + output)
        for value in invalid_numbers + ["100001"]:
            cases.append(base + page + ["--image", value] + output)
        for args in cases:
            with self.subTest(args=args[2:]):
                self.assert_rejected(args, b"usage")

    def test_absent_images_and_pages_are_rejected(self):
        cases = [
            (NESTED_PAGE, len(NESTED_PLACEMENTS) + 1, b"image_missing"),
            (NESTED_PAGE, 100000, b"image_missing"),
            (BLANK_PAGE, 1, b"image_missing"),
            (BLANK_PAGE + 1, 1, b"invalid_page"),
            (10000, 1, b"invalid_page"),
        ]
        for page, image, reason in cases:
            with self.subTest(page=page, image=image):
                self.assert_rejected(self.extract_args(page, image), reason)

    def test_invalid_inputs_are_rejected(self):
        inputs = {
            "empty.pdf": b"",
            "plain.pdf": b"This is not a PDF.\n",
            "header only.pdf": b"%PDF-1.4\n",
        }
        for name, data in inputs.items():
            with self.subTest(name=name):
                self.assert_rejected(self.extract_args(source=self.add_file(name, data)))
        with self.subTest(name="missing"):
            self.assert_rejected(self.extract_args(source=self.root / "missing.pdf"))
        with self.subTest(name="directory"):
            self.assert_rejected(self.extract_args(source=self.root))

    def test_image_over_the_pixel_limit_is_rejected(self):
        # The dictionary declares 40,008,000 pixels but the file stays tiny.
        data = build_pdf(
            [image_object(8000, 5001, b"\x00" * 3)],
            b"/Huge 3 0 R",
            [draw("Huge", (72, 72, 400, 400))],
        )
        source = self.add_file("huge.pdf", data)
        self.assert_rejected(self.extract_args(source=source), b"limit_exceeded")

    def test_output_in_working_directory(self):
        result = self.run_reader(*self.extract_args(REUSE_PAGE, 1, output="result.png"))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assert_pixels("Large", self.output)

    def test_symbolic_links_are_kept(self):
        for index, target in enumerate([self.sample, self.root / "missing.png",
                                        self.add_file("file.png", b"preserve")]):
            output = self.root / f"link-{index}.png"
            try:
                output.symlink_to(target)
            except OSError as error:
                if getattr(error, "winerror", None) == 1314:
                    self.skipTest("Windows denied symlink creation")
                raise
            self.assert_rejected(self.extract_args(output=output), status=OUTPUT_FAILED)

    def test_existing_outputs_are_never_replaced(self):
        folder = self.root / "folder.png"
        folder.mkdir()
        target = self.add_file("target.png", b"keep this file")
        conflicts = {
            "file": target,
            "empty file": self.add_file("empty.png", b""),
            "directory": folder,
            "missing parent": self.root / "absent folder" / "result.png",
        }
        for name, output in conflicts.items():
            with self.subTest(name=name):
                self.assert_rejected(self.extract_args(output=output), status=OUTPUT_FAILED)

    def test_output_cannot_alias_the_input(self):
        folder = self.root / "folder"
        folder.mkdir()
        hard = self.root / "hard.png"
        os.link(self.sample, hard)
        aliases = {
            "same path": self.sample,
            "parent segments": folder / ".." / self.sample.name,
            "hard link": hard,
        }
        for name, output in aliases.items():
            with self.subTest(name=name):
                self.assert_rejected(self.extract_args(output=output), status=OUTPUT_FAILED)

    def test_concurrent_runs_publish_once(self):
        before = snapshot(self.root)
        args = self.extract_args(REUSE_PAGE, 1)
        with ThreadPoolExecutor(CONCURRENT_RUNS) as pool:
            runs = [pool.submit(self.run_reader, *args) for _ in range(CONCURRENT_RUNS)]
            results = [run.result() for run in runs]
        self.assertEqual(
            [0] + [OUTPUT_FAILED] * (CONCURRENT_RUNS - 1),
            sorted(result.returncode for result in results),
            [result.stderr for result in results],
        )
        self.assert_pixels("Large", self.output)
        after = snapshot(self.root)
        del after[self.output.name]
        self.assertTrue(before == after, "concurrent runs left other files")


if __name__ == "__main__":
    unittest.main()
