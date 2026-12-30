"""End to end tests for the images and fonts that prepare shares between merged files.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path
from test_merged_attachments import stream_data
from test_merged_fonts import resolved
from test_preservation import Document, Ref, decode_text, require

OUTPUT = "prepared file.pdf"
IMAGE_ALIAS = "Im1"
FONT_ALIAS = "F1"
NOTE = "See 5 0 R and 6 0 R"

# One gray image of 16 by 17 pixels. It has every byte value, text that looks like
# references and final line breaks, so any rewrite of the data is visible.
PIXELS = bytes(range(256)) + b"5 0 R (6 0 R)\r\n\n"
OTHER_PIXELS = PIXELS[::-1]
MASK = b"\x00\xff" * 136
OTHER_MASK = b"\xff\x00" * 136

IMAGE = (
    "/Type /XObject",
    "/Subtype /Image",
    "/Width 16",
    "/Height 17",
    "/ColorSpace /DeviceGray",
    "/BitsPerComponent 8",
)
FONT = (
    "/Type /Font",
    "/Subtype /Type1",
    "/BaseFont /Helvetica",
    "/Encoding /WinAnsiEncoding",
)


class Source(NamedTuple):
    """One page that uses one image and one font, always under the same aliases."""

    label: str
    image: tuple = IMAGE
    pixels: bytes = PIXELS
    font: tuple = FONT
    mask: bytes | None = None
    compressed: bool = False
    # Swaps the object numbers of the font and the image, which are 5 and 6 by default.
    swapped: bool = False

    @property
    def encoded(self):
        return zlib.compress(self.pixels) if self.compressed else self.pixels

    @property
    def content(self):
        return (
            f"q 50 0 0 50 10 10 cm /{IMAGE_ALIAS} Do Q % 6 0 R\n"
            f"BT /{FONT_ALIAS} 12 Tf 20 150 Td ({self.label} 5 0 R) Tj ET"
        )

    def pdf(self):
        font_number, image_number = (6, 5) if self.swapped else (5, 6)
        image = [*self.image, f"/Length {len(self.encoded)}"]
        if self.compressed:
            image.append("/Filter /FlateDecode")
        if self.mask is not None:
            image.append("/SMask 8 0 R")
        font_object = dictionary(self.font)
        image_object = dictionary(image) + stream("@" * len(self.encoded))
        pair = [image_object, font_object] if self.swapped else [font_object, image_object]
        objects = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
            f" /Resources << /Font << /{FONT_ALIAS} {font_number} 0 R >>"
            f" /XObject << /{IMAGE_ALIAS} {image_number} 0 R >> >> /Annots [7 0 R] >>",
            dictionary([f"/Length {len(self.content)}"]) + stream(self.content),
            *pair,
            "<< /Type /Annot /Subtype /Text /Rect [100 40 120 60] /P 3 0 R"
            f" /Contents ({NOTE}) >>",
        ]
        if self.mask is not None:
            mask = dictionary([*IMAGE, f"/Length {len(self.mask)}"])
            objects.append(mask + stream("#" * len(self.mask)))

        # build_pdf only takes ASCII. The equal length keeps every xref offset valid.
        data = fill(build_pdf(objects), b"@", self.encoded)
        return data if self.mask is None else fill(data, b"#", self.mask)


def dictionary(entries):
    return f"<< {' '.join(entries)} >>"


def stream(text):
    return f"\nstream\n{text}\nendstream"


def fill(data, character, payload):
    """Replaces the placeholder of one stream with binary data."""
    placeholder = character * len(payload)
    require(data.count(placeholder) == 1, "the stream placeholder is not unique")
    return data.replace(placeholder, payload)


class PageUse(NamedTuple):
    """Everything one page draws, without object numbers."""

    contents: list
    image: dict
    encoded: bytes
    mask: tuple | None
    font: dict
    notes: list


def resource(document, page, category, alias):
    """Returns the reference that a page has under an alias."""
    resources = document.get(document.get(page).get("Resources"))
    require(isinstance(resources, dict), "a page has no resources of its own")
    reference = document.get(resources[category])[alias]
    require(isinstance(reference, Ref), f"/{alias} is not an indirect object")
    return reference


def resource_references(document, category, alias):
    return [resource(document, page, category, alias) for page in document.pages]


def read_image(data, document, reference):
    """Returns the entries without the soft mask, and the encoded data."""
    entries = resolved(document, document.get(reference), without=["SMask"])
    # A filter may be written as a name or as an array with one name.
    if isinstance(entries.get("Filter"), str):
        entries["Filter"] = [entries["Filter"]]
    return entries, stream_data(data, document, reference)


def read_pages(data):
    """Returns what each page uses, in page order."""
    document = Document(data)
    found = []
    for page in document.pages:
        body = document.get(page)
        contents = body["Contents"]
        parts = contents if isinstance(contents, list) else [contents]
        image = resource(document, page, "XObject", IMAGE_ALIAS)
        mask = document.get(image).get("SMask")
        font = resource(document, page, "Font", FONT_ALIAS)
        notes = [document.get(note) for note in document.get(body["Annots"])]
        found.append(
            PageUse(
                [stream_data(data, document, part) for part in parts],
                *read_image(data, document, image),
                None if mask is None else read_image(data, document, mask),
                resolved(document, document.get(font)),
                [decode_text(document.get(note["Contents"])) for note in notes],
            )
        )
    return found


class ResourceSharingTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_prepare(self, directory, sources):
        """Runs prepare on the sources in the given order. No source may change."""
        inputs = {f"input {index}.pdf": item.pdf() for index, item in enumerate(sources, 1)}
        for name, data in inputs.items():
            (directory / name).write_bytes(data)
        result = subprocess.run(
            [str(self.cli), "prepare", *inputs, "--output", OUTPUT, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        for name, data in inputs.items():
            self.assertEqual((directory / name).read_bytes(), data, "a source changed")
        return result

    def prepare(self, *sources):
        """Returns the output after checking that every page still uses its own content."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = self.run_prepare(directory, sources)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
            data = (directory / OUTPUT).read_bytes()
        expected = [page for source in sources for page in read_pages(source.pdf())]
        self.assertEqual(read_pages(data), expected)
        return data

    def check_objects(self, data, images, fonts):
        """Checks how many images and fonts are stored, and that the pages use all of them.

        Stored objects are counted too, so an unused duplicate is noticed.
        """
        document = Document(data)
        for category, alias, stored, count in (
            ("XObject", IMAGE_ALIAS, document.stored("Subtype", "Image"), images),
            ("Font", FONT_ALIAS, document.stored("Type", "Font"), fonts),
        ):
            used = set(resource_references(document, category, alias))
            self.assertEqual(len(stored), count, f"stored objects for {category}")
            self.assertEqual(used, stored, f"used objects for {category}")

    def test_fixture_is_read_back_exactly(self):
        for compressed in (False, True):
            for swapped in (False, True):
                with self.subTest(compressed=compressed, swapped=swapped):
                    source = Source("One", mask=MASK, compressed=compressed, swapped=swapped)
                    [page] = read_pages(source.pdf())
                    self.assertEqual(page.contents, [source.content.encode("ascii")])
                    self.assertEqual(page.image["Width"], 16)
                    self.assertEqual(page.encoded, source.encoded)
                    self.assertEqual(page.mask[1], MASK)
                    self.assertEqual(page.font["BaseFont"], "Helvetica")
                    self.assertEqual(page.notes, [NOTE])

    def test_identical_resources_are_stored_once(self):
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                sources = [
                    Source(label, compressed=compressed) for label in ("One", "Two", "Three")
                ]
                data = self.prepare(*sources)
                self.check_objects(data, images=1, fonts=1)
                self.assertEqual(data.count(sources[0].encoded), 1)

    def test_key_order_and_object_numbers_do_not_matter(self):
        first = Source("One")
        second = Source("Two", image=IMAGE[::-1], font=FONT[::-1], swapped=True)
        for order, sources in (("forward", (first, second)), ("reverse", (second, first))):
            with self.subTest(order=order):
                self.check_objects(self.prepare(*sources), images=1, fonts=1)

    def test_same_data_with_other_settings_is_not_shared(self):
        # The last case has an ID string that only looks like a reference.
        for setting in ("/Decode [1 0]", "/Interpolate true", "/ID (6 0 R)"):
            with self.subTest(setting=setting):
                data = self.prepare(Source("One"), Source("Two", image=(*IMAGE, setting)))
                self.check_objects(data, images=2, fonts=1)

    def test_strings_that_look_like_references_are_compared_as_text(self):
        # Objects 5 and 6 are the same image, but the two strings are different text.
        first = Source("One", image=(*IMAGE, "/ID (6 0 R)"))
        second = Source("Two", image=(*IMAGE, "/ID (5 0 R)"), swapped=True)
        self.check_objects(self.prepare(first, second), images=2, fonts=1)

    def test_other_data_with_the_same_settings_is_not_shared(self):
        data = self.prepare(Source("One"), Source("Two", pixels=OTHER_PIXELS))
        self.check_objects(data, images=2, fonts=1)

    def test_equal_reference_numbers_do_not_hide_different_masks(self):
        # Both images say /SMask 8 0 R, but object 8 differs between the files.
        data = self.prepare(Source("One", mask=MASK), Source("Two", mask=OTHER_MASK))
        document = Document(data)
        first, second = resource_references(document, "XObject", IMAGE_ALIAS)
        self.assertNotEqual(first, second)
        self.assertNotEqual(document.get(first)["SMask"], document.get(second)["SMask"])

    def test_different_fonts_are_not_shared(self):
        cases = {
            "name": ("/BaseFont /Helvetica", "/BaseFont /Courier"),
            "encoding": ("/Encoding /WinAnsiEncoding", "/Encoding /MacRomanEncoding"),
        }
        for name, (old, new) in cases.items():
            with self.subTest(difference=name):
                font = tuple(new if entry == old else entry for entry in FONT)
                data = self.prepare(Source("One"), Source("Two", font=font))
                self.check_objects(data, images=1, fonts=2)

    def test_output_is_reproducible(self):
        sources = (
            Source("One"),
            Source("Two", image=IMAGE[::-1], font=FONT[::-1], swapped=True),
            Source("Three", image=(*IMAGE, "/Decode [1 0]")),
        )
        first, second = self.prepare(*sources), self.prepare(*sources)
        self.assertTrue(first == second, "two runs wrote different bytes")

    def test_existing_output_is_not_overwritten(self):
        existing = b"An unrelated file"
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / OUTPUT).write_bytes(existing)
            result = self.run_prepare(directory, [Source("One"), Source("Two")])
            self.assertGreater(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((directory / OUTPUT).read_bytes(), existing)
            self.assertEqual(
                {path.name for path in directory.iterdir()},
                {"input 1.pdf", "input 2.pdf", OUTPUT},
            )


if __name__ == "__main__":
    unittest.main()
