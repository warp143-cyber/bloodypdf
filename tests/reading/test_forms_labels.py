"""F-5007 and F-5008. Check labels in the visible coordinates of each saved page."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

from test_flatten_failures import signed_pdf
from test_forms_flatten import NEW_VALUES, fixture, stream_object
from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path

SOURCE = "original pages.pdf"
OUTPUT = "labelled pages.pdf"
HEADER = r"Review (A) \ draft"
FOOTER = "Internal"
ROTATIONS = (0, 90, 180, 270)


def cropped_pages():
    """Inherit an offset crop and a font. Leave the graphics state scaled and clipped."""
    content = "BT /F1 14 Tf 125 250 Td (Original) Tj ET 0 0 10 10 re W n 2 0 0 2 0 0 cm"
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4"
            " /MediaBox [-100 -50 500 700] /CropBox [-35 40 365 540]"
            " /Resources << /Font << /F1 7 0 R >> >> >>",
            *(
                f"<< /Type /Page /Parent 2 0 R /Rotate {angle} /Contents 8 0 R >>"
                for angle in ROTATIONS
            ),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
            stream_object("", content),
        ]
    )


class FormsLabelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        (self.directory / SOURCE).write_bytes(cropped_pages())

    def files(self):
        return {p.name: p.read_bytes() for p in self.directory.iterdir()}

    def command(self, *args, status=0, reason=None):
        before = self.files()
        result = subprocess.run(
            [self.cli, "forms", *args, "--json"],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        after = self.files()
        self.assertEqual(result.stderr, b"")
        if status == 0:
            target = args[-1]
            data = after.pop(target)
            self.assertEqual(
                json.loads(result.stdout),
                {"outcome": "saved", "output": target, "bytes": len(data)},
            )
        elif args[0] == "fill":
            self.assertEqual(json.loads(result.stdout), {
                "valid": False, "errors": [{"name": "country", "code": "invalid_choice"}],
            })
        else:
            self.assertIsNotNone(reason)
            path = args[-1] if status == 4 else ("" if reason == "invalid_arguments" else args[1])
            outcome = "output_error" if status == 4 else "invalid_input"
            self.assertEqual(json.loads(result.stdout), {"outcome": outcome, "reason": reason, "path": path})
        self.assertEqual(after, before, "source changed or unexpected files left behind")

    def label(self, *flags, source=SOURCE, target=OUTPUT, status=0, reason=None):
        self.command("label", source, *flags, "--out", target, status=status, reason=reason)

    def check_label(self, page, text, *, top=False, right=False):
        matches = [
            (line["dir"], span)
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line["spans"]
            if span["text"] == text
        ]
        self.assertEqual(len(matches), 1, (text, page.get_text()))
        direction, span = matches[0]
        self.assertAlmostEqual(span["size"], 10)
        # Text coordinates precede page rotation. Translate them to what a reader sees.
        matrix = page.rotation_matrix
        vector = pymupdf.Point(direction) * matrix - pymupdf.Point(0, 0) * matrix
        self.assertAlmostEqual(vector.x, 1)
        self.assertAlmostEqual(vector.y, 0)
        rect = pymupdf.Rect(span["bbox"]) * matrix
        self.assertTrue(page.rect.contains(rect))
        if right:
            self.assertLess(page.rect.width - rect.x1, 40)
        else:
            self.assertAlmostEqual((rect.x0 + rect.x1) / 2, page.rect.width / 2, delta=2)
        self.assertLess(rect.y1 if top else page.rect.height - rect.y0, 45)
        pixels = page.get_pixmap(clip=rect, dpi=144, annots=False)
        self.assertLess(min(pixels.samples), 128, "label text was extracted but is invisible")
        return rect

    def test_dark_and_light_labels_remain_visible(self):
        # A dark pixel alone proves nothing on a black background. Check for
        # changed pixels, visible letters and untouched areas around each label.
        references = {}
        cases = ((1, b""), (0, b""), (0, b"0 0 400 500 re"), (0, b"0 0 5 5 re W"), (0, b"0 0 5 5 re W*"))
        for index, (shade, pending) in enumerate(cases):
            with self.subTest(shade=shade, pending=pending):
                source, target = f"source-{index}.pdf", f"output-{index}.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page(width=400, height=500)
                    page.draw_rect(page.rect, color=None, fill=(shade, shade, shade))
                    if pending:
                        # A trailing unpainted path must never be filled with the backing.
                        stream = page.get_contents()[-1]
                        doc.update_stream(stream, doc.xref_stream(stream) + b"\n" + pending)
                    doc.save(self.directory / source)
                self.label("--header", "Title", "--footer", "Review", "--numbers",
                           source=source, target=target)
                with pymupdf.open(self.directory / source) as old, pymupdf.open(self.directory / target) as new:
                    before, after = old[0], new[0]
                    original = before.get_pixmap(dpi=144)
                    saved = after.get_pixmap(dpi=144)
                    for text in ("Title", "Review", "1"):
                        box = self.check_label(after, text, top=text == "Title", right=text == "1")
                        region = box * pymupdf.Matrix(2, 2)
                        # The same glyphs must appear against both backgrounds.
                        inner = (region + (1, 5, -1, -3)).irect
                        ink = after.get_pixmap(dpi=144, clip=pymupdf.Rect(inner) * 0.5).samples
                        self.assertLess(min(ink), 64)
                        self.assertGreater(max(ink), 192)
                        self.assertTrue(ink == references.setdefault(text, ink), text)
                        self.assertTrue(before.get_pixmap(clip=box, dpi=144).samples !=
                                        after.get_pixmap(clip=box, dpi=144).samples, text)
                        original.clear_with(255, (region + (-4, -4, 4, 4)).irect)
                        saved.clear_with(255, (region + (-4, -4, 4, 4)).irect)
                    self.assertTrue(original.samples == saved.samples, "changed pixels outside the labels")

    def test_headers_footers_and_numbers_follow_the_visible_crop(self):
        self.label("--footer", FOOTER, "--start", "98", "--numbers", "--header", HEADER)
        with pymupdf.open(self.directory / SOURCE) as old, pymupdf.open(self.directory / OUTPUT) as new:
            self.assertEqual(len(new), len(ROTATIONS))
            for index, angle in enumerate(ROTATIONS):
                with self.subTest(rotation=angle):
                    page = new[index]
                    self.assertEqual(page.rotation, angle)
                    self.assertEqual(page.cropbox, old[index].cropbox)
                    self.assertEqual(page.mediabox, old[index].mediabox)
                    self.check_label(page, HEADER, top=True)
                    self.check_label(page, FOOTER)
                    self.check_label(page, str(98 + index), right=True)
                    self.assertIn("Original", page.get_text())
                    body = page.rect + (0, 50, 0, -50)
                    expected = old[index].get_pixmap(clip=body)
                    self.assertEqual(page.get_pixmap(clip=body).samples, expected.samples)

    def test_header_or_footer_alone_does_not_add_numbers(self):
        for flag in ("--header", "--footer"):
            with self.subTest(flag=flag):
                target = flag[2:] + ".pdf"
                self.label(flag, "Only", target=target)
                with pymupdf.open(self.directory / target) as doc:
                    for page in doc:
                        self.assertCountEqual(page.get_text().split(), ["Original", "Only"])
                        self.check_label(page, "Only", top=flag == "--header")

    def test_fill_flatten_and_number_keeps_answers_and_note(self):
        (self.directory / SOURCE).write_bytes(fixture())
        values = self.directory / "answers.json"
        values.write_text(json.dumps({**NEW_VALUES, "country": "invalid"}), encoding="utf-8")
        fill = ("fill", SOURCE, "--values", values.name, "--out", "filled.pdf")
        self.command(*fill, status=3)
        values.write_text(json.dumps(NEW_VALUES), encoding="utf-8")
        self.command(*fill)
        self.command("flatten", "filled.pdf", "--out", "flat.pdf")
        self.label("--numbers", source="flat.pdf")
        with pymupdf.open(self.directory / OUTPUT) as doc:
            self.assertEqual(len(doc), 3)
            self.assertFalse(doc.is_form_pdf)
            self.assertIn(NEW_VALUES["name"], doc[0].get_text())
            self.assertIn("Sweden", doc[1].get_text())
            self.assertEqual([a.info["content"] for a in doc[0].annots()], ["Keep this"])
            for page in doc:
                self.check_label(page, str(page.number + 1), right=True)

    def test_invalid_labels_do_not_write(self):
        for flags in (
            (),
            ("--header", " "),
            ("--footer", "A\nB"),
            ("--header", "日本"),
            ("--numbers", "--numbers"),
            ("--start", "2", "--footer", "Only"),
            ("--numbers", "--start", "0"),
            ("--numbers", "--start", "1000000"),
            ("--numbers", "--start", "1.5"),
        ):
            with self.subTest(flags=flags):
                self.label(*flags, status=3, reason="invalid_arguments")
        self.label("--header", "W" * 80, status=3, reason="unsupported PDF, page label too wide")
        self.label("--footer", "W" * 36, "--numbers", "--start", "123456", status=3,
                   reason="unsupported PDF, footer overlaps page number")

    def test_signed_and_damaged_input_are_refused(self):
        for source, reason in (
            (signed_pdf(), "unsupported PDF, labeling signed documents"),
            (b"%PDF-1.7\ntruncated", "missing or invalid startxref/EOF marker"),
        ):
            with self.subTest(size=len(source)):
                (self.directory / SOURCE).write_bytes(source)
                self.label("--numbers", status=3, reason=reason)

    def test_source_and_occupied_destination_are_protected(self):
        (self.directory / OUTPUT).write_bytes(b"keep this")
        for target in (SOURCE, OUTPUT):
            with self.subTest(target=target):
                self.label("--numbers", target=target, status=4,
                           reason="source_alias" if target == SOURCE else "already_exists")


if __name__ == "__main__":
    unittest.main()
