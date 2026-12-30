"""Generate synthetic Stage 1 inputs. Freeze the encrypted file before cross-host runs.

Usage: python submission.py DESTINATION
DESTINATION must be an existing, empty directory. Existing files are never replaced.

Marker samples, in displayed (upright) pixels with a top-left origin. JPEG samples
need a colour tolerance because the encoding is lossy; PNG samples are exact.

photo A.jpg  1200x600 displayed, 600x1200 stored, EXIF orientation 6
    (120, 60)   red (255, 0, 0), normalized (0.10, 0.10)
    (504, 288)  black, arrow head, normalized (0.42, 0.48)
    (504, 438)  white, beside the shaft, normalized (0.42, 0.73)
    The arrow points up when displayed and left in the stored pixels.
B.png  400x300 RGBA
    (40, 30)    opaque blue (0, 80, 255), normalized (0.10, 0.10)
    (200, 150)  alpha 0, normalized (0.50, 0.50). Its hidden colour is orange, so
                orange in a render means that alpha was dropped.
    (136, 250)  opaque black, left stem of the R17 label
    (300, 150)  opaque white
C.jpg  1600x1200, baseline 4:2:0, no orientation
    (160, 120)  green (0, 220, 0), normalized (0.10, 0.10)

PDF pages carry these selectable labels and no other text:
    a.pdf ALPHA, BETA; b.pdf GAMMA; statement.pdf S1 to S5; locked.pdf LOCKED.
"""

from __future__ import annotations

import hashlib
import io
import random
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

LOCKED_USER_PASSWORD = "synthetic-user"
LOCKED_OWNER_PASSWORD = "synthetic-owner"

TARGET_BYTES = 2_000_000
MIN_ORIGINAL_BYTES = 2_500_000
MAX_RECOMPRESSED_BYTES = 1_800_000
RECOMPRESSION_QUALITIES = (70, 55)

PAGE_SIZE = (612, 792)
DETAILED_LABELS = frozenset({"S2", "S5"})
DETAIL_POINTS = 1500

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
RED = (255, 0, 0)
GREEN = (0, 220, 0)

# Bitmap glyphs avoid depending on an installed font or a FreeType version.
GLYPHS = {
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
}


def _noise(size: tuple[int, int], seed: int) -> Image.Image:
    """Return a seeded mid-tone RGB background that is costly to encode."""
    width, height = size
    data = random.Random(seed).randbytes(width * height * 3)
    channel_lut = [58 + value * 139 // 255 for value in range(256)]
    return Image.frombytes("RGB", size, data).point(channel_lut * 3)


def _jpeg(image: Image.Image, quality: int, orientation: int | None = None) -> bytes:
    """Encode a baseline 4:2:0 JPEG, optionally with an EXIF orientation."""
    options = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif
    output = io.BytesIO()
    image.save(
        output, "JPEG", quality=quality, subsampling=2, progressive=False, **options
    )
    return output.getvalue()


def _photo_a() -> bytes:
    upright = _noise((1200, 600), seed=3001)
    draw = ImageDraw.Draw(upright)
    draw.rectangle((60, 30, 179, 89), fill=RED)
    draw.rectangle((400, 100, 799, 499), fill=WHITE)
    draw.polygon(((600, 140), (480, 300), (720, 300)), fill=BLACK)
    draw.rectangle((560, 300, 640, 460), fill=BLACK)
    # Orientation 6 displays the stored pixels turned 90 degrees clockwise.
    stored = upright.transpose(Image.Transpose.ROTATE_90)
    return _jpeg(stored, quality=100, orientation=6)


def _photo_c() -> bytes:
    image = _noise((1600, 1200), seed=3003)
    ImageDraw.Draw(image).rectangle((80, 60, 239, 179), fill=GREEN)
    return _jpeg(image, quality=100)


def _draw_label(
    draw: ImageDraw.ImageDraw, text: str, origin: tuple[int, int], scale: int
) -> None:
    left, top = origin
    for index, character in enumerate(text):
        glyph_left = left + index * 6 * scale
        for row, bits in enumerate(GLYPHS[character]):
            for column, bit in enumerate(bits):
                if bit == "1":
                    x = glyph_left + column * scale
                    y = top + row * scale
                    box = (x, y, x + scale - 1, y + scale - 1)
                    draw.rectangle(box, fill=(*BLACK, 255))


def _image_b() -> bytes:
    image = Image.new("RGBA", (400, 300), (*WHITE, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 12, 63, 47), fill=(0, 80, 255, 255))
    draw.rectangle((140, 100, 259, 199), fill=(255, 128, 0, 0))
    _draw_label(draw, "R17", (132, 224), scale=8)
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def _draw_detail(page: pymupdf.Page, label: str) -> None:
    """Draw a seeded polyline whose coordinates stay large after compression."""
    rng = random.Random(f"detail-{label}")
    points = [
        pymupdf.Point(round(rng.uniform(60, 552), 2), round(rng.uniform(140, 740), 2))
        for _ in range(DETAIL_POINTS)
    ]
    shape = page.new_shape()
    shape.draw_polyline(points)
    shape.finish(color=(0.6, 0.6, 0.6), width=0.2, closePath=False)
    shape.commit()


def _pdf(labels: tuple[str, ...], *, border: bool = False, locked: bool = False) -> bytes:
    """Build a labelled PDF with a fixed identifier. Encryption adds randomness."""
    options = {}
    if locked:
        # The protected fixture is generated once and shared across target runs.
        options = {
            "encryption": pymupdf.PDF_ENCRYPT_AES_256,
            "user_pw": LOCKED_USER_PASSWORD,
            "owner_pw": LOCKED_OWNER_PASSWORD,
        }
    with pymupdf.open() as document:
        for label in labels:
            page = document.new_page(width=PAGE_SIZE[0], height=PAGE_SIZE[1])
            page.insert_text((72, 100), label, fontsize=28, fontname="helv")
            if border:
                inset = pymupdf.Rect(36, 36, PAGE_SIZE[0] - 36, PAGE_SIZE[1] - 36)
                page.draw_rect(inset, color=(0, 0, 0), width=2)
            if label in DETAILED_LABELS:
                _draw_detail(page, label)
        identity = hashlib.sha256("|".join(labels).encode()).hexdigest()[:32]
        document.xref_set_key(-1, "ID", f"[<{identity}><{identity}>]")
        return document.tobytes(deflate=True, no_new_id=True, **options)


def _check_size_budget(files: dict[str, bytes]) -> None:
    """Prove with Pillow that the 2 MB target needs, and permits, recompression."""
    photos = [files["photo A.jpg"], files["C.jpg"]]
    original = sum(map(len, photos))
    if original <= MIN_ORIGINAL_BYTES:
        raise RuntimeError(f"original photos are too small: {original} bytes")
    fixed = len(files["B.png"]) + len(files["statement.pdf"])
    for quality in RECOMPRESSION_QUALITIES:
        total = fixed
        for photo in photos:
            with Image.open(io.BytesIO(photo)) as image:
                total += len(_jpeg(image.convert("RGB"), quality))
        if total >= MAX_RECOMPRESSED_BYTES:
            raise RuntimeError(
                f"quality {quality} gives {total} bytes, too close to {TARGET_BYTES}"
            )


def _build() -> dict[str, bytes]:
    files = {
        "a.pdf": _pdf(("ALPHA", "BETA")),
        "b.pdf": _pdf(("GAMMA",)),
        "locked.pdf": _pdf(("LOCKED",), locked=True),
        "statement.pdf": _pdf(("S1", "S2", "S3", "S4", "S5"), border=True),
        "photo A.jpg": _photo_a(),
        "B.png": _image_b(),
        "C.jpg": _photo_c(),
        # Each malformed file has a valid signature and a truncated body.
        "broken.pdf": b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R\n",
        "broken.jpg": b"\xff\xd8\xff\xe0\x00\x10JFIF\x00",
        "broken.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00",
    }
    _check_size_budget(files)
    return files


def generate(root: Path) -> None:
    """Write every fixture into an existing empty directory."""
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(f"destination is not an existing directory: {root}")
    if any(root.iterdir()):
        raise FileExistsError(f"destination is not empty: {root}")
    for name, content in _build().items():
        with (root / name).open("xb") as output:
            output.write(content)


def manifest(root: Path) -> dict[str, str]:
    """Map each generated filename to its SHA-256 digest."""
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(root).iterdir())
    }


class SubmissionFixtureTests(unittest.TestCase):
    """Run with: python -m unittest tests/fixtures/submission.py"""

    def test_repeatable_and_refuses_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            generate(Path(first))
            generate(Path(second))
            expected = manifest(Path(first))
            self.assertEqual(len(expected), 10)
            # The encrypted document has fresh random bytes on each generation.
            repeated = manifest(Path(second))
            self.assertEqual(expected.keys(), repeated.keys())
            for name in expected:
                if name != "locked.pdf":
                    self.assertEqual(expected[name], repeated[name], name)
            for directory in (first, second):
                with pymupdf.open(Path(directory) / "locked.pdf") as protected:
                    self.assertTrue(protected.needs_pass)
                    self.assertTrue(protected.authenticate(LOCKED_USER_PASSWORD))
                    self.assertEqual(protected[0].get_text().strip(), "LOCKED")
            with self.assertRaises(FileExistsError):
                generate(Path(first))
            self.assertEqual(expected, manifest(Path(first)))

    def test_statement_detail_exceeds_impossible_target(self) -> None:
        data = _pdf(("S1", "S2", "S3", "S4", "S5"), border=True)
        with pymupdf.open(stream=data, filetype="pdf") as document:
            for index in (1, 4):
                compressed = zlib.compress(document[index].read_contents(), 9)
                self.assertGreater(len(compressed), 1024)


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: submission.py DESTINATION", file=sys.stderr)
        return 2
    try:
        generate(Path(arguments[0]))
    except (OSError, RuntimeError) as error:
        print(f"submission.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
