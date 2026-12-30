"""End to end tests for embedded simple fonts in the form defaults that prepare writes.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
The font programs are mock bytes behind a real signature. They are never parsed or drawn.
"""

import json
import re
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path
from test_merged_attachments import stream_data
from test_preservation import Document, decode_text, require

OUTPUT = "prepared file.pdf"
ALIAS = "F1"
FONT_FILES = {"FontFile", "FontFile2", "FontFile3"}
DESCRIPTOR_TYPE = re.compile(rb"/Type\s*/FontDescriptor\b")

# Every byte value and a final line break show whether stream data is copied exactly.
CFF_PROGRAM = b"\x01\x00\x04\x01Mock CFF\r\n" + bytes(range(256)) + b"\n"
OTHER_CFF_PROGRAM = b"\x01\x00\x04\x01Another mock CFF\n" * 8
TRUETYPE_PROGRAM = b"\x00\x01\x00\x00Mock TrueType\r\n" + bytes(range(255, -1, -1)) + b"\n"
OTHER_TRUETYPE_PROGRAM = b"\x00\x01\x00\x00Another mock TrueType\n" * 8


class EmbeddedFont(NamedTuple):
    subtype: str
    base_font: str
    widths: str
    appearance: str
    program: bytes
    compressed: bool = False

    @property
    def encoded(self):
        return zlib.compress(self.program) if self.compressed else self.program

    @property
    def file_key(self):
        return "FontFile2" if self.subtype == "TrueType" else "FontFile3"

    def objects(self, descriptor):
        """Returns the font, its descriptor and its stream, whose data is a placeholder."""
        size = len(self.encoded)
        kind = f"/Length1 {len(self.program)}" if self.subtype == "TrueType" else "/Subtype /Type1C"
        filter_entry = "/Filter /FlateDecode" if self.compressed else ""
        return [
            f"<< /Type /Font /Subtype /{self.subtype} /BaseFont /{self.base_font}"
            f" /FirstChar 65 /LastChar 66 /Widths [{self.widths}]"
            f" /Encoding /WinAnsiEncoding /FontDescriptor {descriptor} 0 R >>",
            f"<< /Type /FontDescriptor /FontName /{self.base_font} /Flags 32"
            " /FontBBox [0 -200 1000 800] /ItalicAngle 0 /Ascent 800 /Descent -200"
            f" /CapHeight 700 /StemV 80 /{self.file_key} {descriptor + 1} 0 R >>",
            f"<< /Length {size} {kind} {filter_entry} >>\nstream\n{'@' * size}\nendstream",
        ]


# Every font has its own name, widths and appearance, so a mix-up is visible.
CFF = EmbeddedFont("Type1", "MOCKAA+FirstCff", "500 510", "/F1 12 Tf 0 g", CFF_PROGRAM)
OTHER_CFF = EmbeddedFont(
    "Type1", "MOCKAB+OtherCff", "520 530", "/F1 9 Tf 1 0 0 rg", OTHER_CFF_PROGRAM, compressed=True
)
TRUETYPE = EmbeddedFont(
    "TrueType", "MOCKAC+FirstTrueType", "540 550", "/F1 10 Tf 0 0 1 rg", TRUETYPE_PROGRAM
)
OTHER_TRUETYPE = EmbeddedFont(
    "TrueType",
    "MOCKAD+OtherTrueType",
    "560 570",
    "/F1 8 Tf 0 1 0 rg",
    OTHER_TRUETYPE_PROGRAM,
    compressed=True,
)
FONTS = (CFF, OTHER_CFF, TRUETYPE, OTHER_TRUETYPE)


def font_form_pdf(font, field_name="Field"):
    """One page with one text field that gets its style only from the form.

    The page does not use the font, so only the default resources can keep it. Every file
    has the same object numbers, so references that are not renumbered would cross files.
    """
    data = build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] /NeedAppearances true"
            f" /DR << /Font << /{ALIAS} 5 0 R >> >> /DA ({font.appearance}) >> >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            " /Annots [4 0 R] >>",
            "<< /Type /Annot /Subtype /Widget /F 4 /Rect [10 10 90 30] /P 3 0 R"
            f" /FT /Tx /T ({field_name}) /V (AB) >>",
            *font.objects(descriptor=6),
        ]
    )
    # build_pdf only takes ASCII. The equal length keeps every xref offset valid.
    placeholder = b"@" * len(font.encoded)
    require(data.count(placeholder) == 1, "the stream placeholder is not unique")
    return data.replace(placeholder, font.encoded)


class FieldFont(NamedTuple):
    """The default style of one field, without its alias and object numbers."""

    appearance: list
    font: dict
    descriptor: dict
    stream: dict
    encoded: bytes


def resolved(document, body, without=()):
    """Returns the entries of a dictionary with references in values and arrays resolved."""
    entries = {}
    for key in set(body) - set(without):
        value = document.get(body[key])
        entries[key] = [document.get(item) for item in value] if isinstance(value, list) else value
    return entries


def style_levels(document, widget):
    """Returns the widget, the fields above it and the form, from nearest to farthest."""
    path = []
    node = widget
    while node is not None:
        require(node not in path, "the Parent entries form a loop")
        path.append(node)
        node = document.get(node).get("Parent")
    return [document.get(node) for node in (*path, document.catalog["AcroForm"])]


def selected_font(document, widget):
    """Returns the DA tokens after the alias and the font, or None without a DA.

    An alias that no default resources define is an error.
    """
    levels = style_levels(document, widget)
    appearance = next((document.get(level["DA"]) for level in levels if "DA" in level), None)
    if appearance is None:
        return None
    tokens = decode_text(appearance).split()
    require(tokens.count("Tf") == 1 and tokens.index("Tf") == 2, f"unexpected DA {tokens}")
    alias = tokens[0].removeprefix("/")
    for level in levels:
        resources = document.get(level.get("DR")) or {}
        fonts = document.get(resources.get("Font")) or {}
        if alias in fonts:
            return tokens[1:], document.get(fonts[alias])
    raise AssertionError(f"no default resources define /{alias}")


def read_field_fonts(data):
    """Returns the complete default style of each widget in page order."""
    document = Document(data)
    found = []
    for _, widget in document.annotations("Widget"):
        selected = selected_font(document, widget)
        require(selected is not None, "a field has no default appearance")
        appearance, font = selected
        require("FontDescriptor" in font, "a font lost its descriptor")
        descriptor = document.get(font["FontDescriptor"])
        keys = FONT_FILES & set(descriptor)
        require(len(keys) == 1, f"a descriptor has the font files {sorted(keys)}")
        key = keys.pop()
        stream = resolved(document, document.get(descriptor[key]))
        # A filter may be written as a name or as an array with one name.
        if isinstance(stream.get("Filter"), str):
            stream["Filter"] = [stream["Filter"]]
        found.append(
            FieldFont(
                appearance,
                resolved(document, font, without=["FontDescriptor"]),
                {**resolved(document, descriptor, without=[key]), "font file": key},
                stream,
                stream_data(data, document, descriptor[key]),
            )
        )
    return found


class MergedFontsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def prepare(self, *inputs):
        """Prepares the inputs in the given order and returns the output."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            sources = {f"input {index}.pdf": data for index, data in enumerate(inputs, start=1)}
            for name, data in sources.items():
                (directory / name).write_bytes(data)
            result = subprocess.run(
                [str(self.cli), "prepare", *sources, "--output", OUTPUT, "--json"],
                cwd=directory,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
            for name, data in sources.items():
                self.assertEqual((directory / name).read_bytes(), data, "a source changed")
            return (directory / OUTPUT).read_bytes()

    def check_fonts(self, data, *fonts):
        """Checks that each page has one field with the complete style of its source."""
        document = Document(data)
        pages = [page for page, _ in document.annotations("Widget")]
        self.assertEqual(pages, list(range(1, len(fonts) + 1)))
        found = read_field_fonts(data)
        expected = [style for font in fonts for style in read_field_fonts(font_form_pdf(font))]
        self.assertEqual(found, expected)

    def test_fixtures_are_read_back_exactly(self):
        for font in FONTS:
            with self.subTest(font=font.base_font):
                [found] = read_field_fonts(font_form_pdf(font))
                self.assertEqual(found.appearance, font.appearance.split()[1:])
                self.assertEqual(found.font["Subtype"], font.subtype)
                self.assertEqual(found.font["BaseFont"], font.base_font)
                self.assertEqual(found.descriptor["font file"], font.file_key)
                self.assertEqual(found.encoded, font.encoded)
                self.assertEqual("Filter" in found.stream, font.compressed)

    def test_reader_notices_an_undefined_alias(self):
        data = font_form_pdf(CFF._replace(appearance="/F2 12 Tf 0 g"))
        with self.assertRaisesRegex(AssertionError, "no default resources define /F2"):
            read_field_fonts(data)

    def test_single_input_keeps_its_embedded_font(self):
        for font in FONTS:
            with self.subTest(font=font.base_font):
                self.check_fonts(self.prepare(font_form_pdf(font)), font)

    def test_same_alias_keeps_the_font_of_each_form(self):
        pairs = (
            (CFF, TRUETYPE),
            (TRUETYPE, CFF),
            (CFF, OTHER_CFF),
            (TRUETYPE, OTHER_TRUETYPE),
            (OTHER_CFF, OTHER_TRUETYPE),
        )
        for first, second in pairs:
            with self.subTest(first=first.base_font, second=second.base_font):
                data = self.prepare(font_form_pdf(first, "First"), font_form_pdf(second, "Second"))
                self.check_fonts(data, first, second)

    def check_font_objects(self, data, aliases, *fonts):
        """Checks the form aliases and that the file holds each of the fonts exactly once.

        The bytes of the file are counted, so an unused duplicate is noticed too.
        """
        document = Document(data)
        resources = document.get(document.get(document.catalog["AcroForm"])["DR"])
        self.assertEqual(set(document.get(resources["Font"])), aliases)
        self.assertEqual(len(DESCRIPTOR_TYPE.findall(data)), len(fonts))
        for font in fonts:
            self.assertEqual(data.count(font.encoded), 1, font.base_font)

    def test_identical_forms_share_one_font(self):
        for template in FONTS:
            for compressed in (False, True):
                font = template._replace(compressed=compressed)
                first, second = font_form_pdf(font, "First"), font_form_pdf(font, "Second")
                for order, inputs in (("forward", (first, second)), ("reverse", (second, first))):
                    with self.subTest(font=font.base_font, compressed=compressed, order=order):
                        data = self.prepare(*inputs)
                        self.check_fonts(data, font, font)
                        self.check_font_objects(data, {ALIAS}, font)

    def test_different_fonts_are_not_shared(self):
        data = self.prepare(font_form_pdf(CFF, "First"), font_form_pdf(OTHER_CFF, "Second"))
        self.check_font_objects(data, {ALIAS, f"{ALIAS}_2"}, CFF, OTHER_CFF)

    def test_undefined_alias_is_not_written(self):
        data = self.prepare(font_form_pdf(CFF._replace(appearance="/F2 12 Tf 0 g")))
        document = Document(data)
        [(_, widget)] = document.annotations("Widget")
        # This raises if the output has a DA that selects a missing font.
        selected_font(document, widget)


if __name__ == "__main__":
    unittest.main()
