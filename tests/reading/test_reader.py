"""End-to-end tests for the structured reader executable.

Set BLOODYPDF_READER to the built executable. A missing or wrong value fails the
suite, so a requested run can never pass by skipping. Every PDF is generated here.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
REJECTED = 3
TIMEOUT_SECONDS = 60
MAX_HITS = 20

PROSE = [
    "Café déjà vu près du repère",
    "Un élève naïf rêve à Noël",
    "Le second repère reste ici",
]
TABLE = [
    ["Article", "Stock", "Prix"],
    ["Thé", "12", "340"],
    ["Crème", "25", "415"],
    ["Pain", "38", "120"],
    ["Sucre", "41", "275"],
    ["Farine", "57", "190"],
]
COLUMNS = [72, 250, 430]
MIXED_LINE = "Dernier repère avant image"

PROSE_PAGE, TABLE_PAGE, MIXED_PAGE, SCAN_PAGE, BLANK_PAGE = range(1, 6)

# Left, bottom, width and height in PDF points.
MIXED_IMAGE = (72, 100, 468, 540)
SCAN_IMAGE = (0, 0, PAGE_WIDTH, PAGE_HEIGHT)
FIRST_IMAGE = (72, 300, 100, 80)
SECOND_IMAGE = (300, 300, 120, 90)


def draw_text(x, y, text):
    raw = text.encode("cp1252")
    for special in (b"\\", b"(", b")"):
        raw = raw.replace(special, b"\\" + special)
    return b"BT /F1 12 Tf %d %d Td (%s) Tj ET\n" % (x, y, raw)


def draw_image(box):
    left, bottom, width, height = box
    return b"q %d 0 0 %d %d %d cm /Im1 Do Q\n" % (width, height, left, bottom)


def stream(dictionary, data):
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (dictionary, len(data), data)


def build_pdf(contents):
    """Build a classic xref PDF with one page per content stream."""
    first_page = 5
    kids = b" ".join(b"%d 0 R" % (first_page + 2 * i) for i in range(len(contents)))
    pixels = bytes(
        channel
        for row in range(8)
        for column in range(8)
        for channel in (row * 32, column * 32, 128)
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(contents), kids),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        b" /Encoding /WinAnsiEncoding >>",
        stream(
            b"/Type /XObject /Subtype /Image /Width 8 /Height 8"
            b" /ColorSpace /DeviceRGB /BitsPerComponent 8",
            pixels,
        ),
    ]
    for index, content in enumerate(contents):
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d]"
            b" /Resources << /Font << /F1 3 0 R >> /XObject << /Im1 4 0 R >> >>"
            b" /Contents %d 0 R >>"
            % (PAGE_WIDTH, PAGE_HEIGHT, first_page + 2 * index + 1)
        )
        objects.append(stream(b"", content))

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


def report_pdf():
    prose = b"".join(
        draw_text(72, 720 - 20 * i, line) for i, line in enumerate(PROSE)
    )
    table = b"".join(
        draw_text(x, 720 - 24 * i, cell)
        for i, row in enumerate(TABLE)
        for x, cell in zip(COLUMNS, row)
    )
    mixed = draw_text(72, 720, MIXED_LINE) + draw_image(MIXED_IMAGE)
    return build_pdf([prose, table, mixed, draw_image(SCAN_IMAGE), b""])


def clipping_pdf():
    """Both pages draw the same marks, but page 1 clips the first two away."""
    ghost = draw_text(72, 500, "GHOST") + draw_image(FIRST_IMAGE)
    shown = draw_text(72, 720, "VISIBLE") + draw_image(SECOND_IMAGE)
    clipped = b"q 500 20 50 50 re W* n\n" + ghost + b"Q\n" + shown
    return build_pdf([clipped, ghost + shown])


def expected_bounds(box):
    """Convert a PDF box to thousandths of a point from the top left."""
    left, bottom, width, height = box
    return [
        left * 1000,
        (PAGE_HEIGHT - bottom - height) * 1000,
        (left + width) * 1000,
        (PAGE_HEIGHT - bottom) * 1000,
    ]


def snapshot(root):
    """Record every path below root with its file content."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


class ReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        value = os.environ.get("BLOODYPDF_READER")
        if not value:
            raise AssertionError("BLOODYPDF_READER must name the reader executable")
        cls.reader = Path(value).resolve()
        if not cls.reader.is_file():
            raise AssertionError(f"BLOODYPDF_READER is not a file, got {cls.reader}")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.report = self.add_file("sample report.pdf", report_pdf())
        self.clipping = self.add_file("clipping.pdf", clipping_pdf())

    def add_file(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def run_reader(self, *args):
        """Run in the fixture folder and require that nothing there changes."""
        environment = dict(os.environ)
        for name in ("TMPDIR", "TEMP", "TMP"):
            environment[name] = str(self.root)
        before = snapshot(self.root)
        result = subprocess.run(
            [str(self.reader), *map(str, args)],
            cwd=self.root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(before, snapshot(self.root), "reader changed files")
        return result

    def read_text(self, *args):
        """Return stdout without the single newline that the reader appends."""
        result = self.run_reader(*args)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"", result.stderr)
        self.assertTrue(result.stdout.endswith(b"\n"))
        return result.stdout[:-1].decode("utf-8")

    def read_json(self, *args):
        return json.loads(self.read_text(*args))

    def read_page(self, command, path, page, *args):
        pages = self.read_json(command, path, "--page", page, *args)["pages"]
        self.assertEqual([page], [item["page"] for item in pages])
        return pages[0]

    def assert_rejected(self, args, reason):
        result = self.run_reader(*args)
        self.assertEqual(REJECTED, result.returncode, result.stderr)
        self.assertEqual(b"", result.stdout)
        self.assertTrue(result.stderr.strip(), "a rejection must give a reason")
        if reason == b"usage":
            self.assertIn(reason, result.stderr)
        else:
            self.assertEqual(reason, result.stderr.strip())

    def assert_bounds(self, box, actual):
        self.assertEqual(4, len(actual))
        for wanted, found in zip(expected_bounds(box), actual):
            self.assertAlmostEqual(wanted, found, delta=1000)

    def test_text_keeps_accents_and_page_breaks(self):
        pages = self.read_text("text", self.report).split("\f")
        self.assertEqual(5, len(pages))
        lines = [line for line in pages[PROSE_PAGE - 1].splitlines() if line.strip()]
        self.assertEqual(PROSE, lines)
        for cell in sum(TABLE, []):
            self.assertIn(cell, pages[TABLE_PAGE - 1].split())
        self.assertEqual(MIXED_LINE, pages[MIXED_PAGE - 1].strip())
        self.assertEqual("", pages[SCAN_PAGE - 1])
        self.assertEqual("", pages[BLANK_PAGE - 1])

    def test_markdown_keeps_content_and_skips_blank_pages(self):
        markdown = self.read_text("markdown", self.report)
        for word in " ".join(PROSE + [MIXED_LINE]).split() + sum(TABLE, []):
            self.assertIn(word, markdown)
        self.assertLess(markdown.index("Café"), markdown.index("Article"))
        self.assertLess(markdown.index("Farine"), markdown.index("Dernier"))
        self.assertNotIn("\f", markdown)
        self.assertEqual("", self.read_text("markdown", self.report, "--page", BLANK_PAGE))

    def test_invisible_duplicate_does_not_hide_visible_copy(self):
        hidden = b"BT /F1 24 Tf 72 700 Td 3 Tr (Hello) Tj ET\n"
        visible = b"BT /F1 24 Tf 72 700 Td 0 Tr (Hello) Tj ET\n"
        path = self.add_file(
            "overlap.pdf", build_pdf([hidden + visible, visible + hidden, hidden])
        )
        self.assertEqual(["Hello", "Hello", ""], self.read_text("text", path).split("\f"))
        for page in self.read_json("classify", path)["pages"][:2]:
            self.assertEqual("text", page["kind"])
            self.assertFalse(page["blank_candidate"])

    def test_hyphen_is_a_character_in_the_scalar_output(self):
        data = b"BT /F1 12 Tf 72 700 Td (exam-) Tj 0 -14 Td (ple) Tj ET"
        path = self.add_file("hyphen.pdf", build_pdf([data]))
        chars = self.read_page("chars", path, 1)["chars"]
        self.assertEqual("exam-ple", "".join(chr(c["scalar"]) for c in chars))

    def test_words_have_lines_and_bounds(self):
        page = self.read_page("words", self.report, PROSE_PAGE)
        self.assertEqual(PAGE_WIDTH * 1000, page["width"])
        self.assertEqual(PAGE_HEIGHT * 1000, page["height"])
        lines = {}
        for word in page["words"]:
            lines.setdefault(word["line"], []).append(word["text"])
            left, top, right, bottom = word["bounds"]
            self.assertTrue(0 <= left < right <= page["width"], word)
            self.assertTrue(0 <= top < bottom <= page["height"], word)
        self.assertEqual([line.split() for line in PROSE], list(lines.values()))

        # The first baseline is 72 points from the left and from the top.
        left, top, _, bottom = page["words"][0]["bounds"]
        self.assertAlmostEqual(72000, left, delta=2000)
        self.assertLess(top, 72000)
        self.assertGreater(bottom, 71000)

    def test_position_keeps_form_blanks_with_labels(self):
        rows = ["Name ____ Date ____", "____ Date", "Signature", "____"]
        data = b"".join(draw_text(72, 730 - i * 24, row) for i, row in enumerate(rows))
        path = self.add_file("registration.pdf", build_pdf([data]))
        for order in ("stored", "position"):
            with self.subTest(order=order):
                actual = self.read_text("text", path, "--order", order)
                self.assertEqual(rows, actual.splitlines())
                words = self.read_page("words", path, 1, "--order", order)["words"]
                self.assertEqual([(i, word) for i, row in enumerate(rows, 1) for word in row.split()],
                                 [(word["line"], word["text"]) for word in words])

    def test_region_selects_one_line(self):
        page = self.read_page(
            "words", self.report, PROSE_PAGE, "--region", "0,55000,612000,77000"
        )
        self.assertEqual(PROSE[0].split(), [word["text"] for word in page["words"]])
        empty = self.read_page(
            "words", self.report, PROSE_PAGE, "--region", "0,700000,612000,792000"
        )
        self.assertEqual([], empty["words"])

    def test_chars_report_unicode_scalars(self):
        page = self.read_page("chars", self.report, PROSE_PAGE)
        found = "".join(chr(item["scalar"]) for item in page["chars"])
        self.assertEqual("".join(PROSE).replace(" ", ""), "".join(found.split()))

    def test_tables_keep_aligned_columns(self):
        self.assertEqual(TABLE, self.read_page("tables", self.report, TABLE_PAGE)["rows"])
        self.assertEqual([], self.read_page("tables", self.report, BLANK_PAGE)["rows"])

    def test_classify_separates_text_scans_and_blanks(self):
        pages = self.read_json("classify", self.report)["pages"]
        self.assertEqual([1, 2, 3, 4, 5], [page["page"] for page in pages])
        prose, table, mixed, scan, blank = pages
        self.assertEqual(prose["kind"], table["kind"])
        kinds = {page["kind"] for page in (prose, mixed, scan)}
        self.assertEqual(3, len(kinds), kinds)
        self.assertEqual(
            [False, False, False, False, True],
            [page["blank_candidate"] for page in pages],
        )
        self.assertEqual(["text", "text", "mixed", "scan", "empty"], [p["kind"] for p in pages])
        self.assertEqual(["image_on_text_page"], mixed["ocr_reasons"])
        self.assertEqual(["image_without_text"], scan["ocr_reasons"])
        for page in pages:
            self.assertEqual(len(page["ocr"]), len(page["ocr_reasons"]))
        self.assertEqual([], prose["ocr"])
        self.assertEqual([], table["ocr"])
        for page in (mixed, scan):
            self.assertTrue(page["ocr"], page)
            for left, top, right, bottom in page["ocr"]:
                self.assertLess(left, right)
                self.assertLess(top, bottom)

    def test_images_report_bounds(self):
        pages = self.read_json("images", self.report)["pages"]
        self.assertEqual([0, 0, 1, 1, 0], [len(page["images"]) for page in pages])
        self.assert_bounds(MIXED_IMAGE, pages[MIXED_PAGE - 1]["images"][0]["bounds"])
        self.assert_bounds(SCAN_IMAGE, pages[SCAN_PAGE - 1]["images"][0]["bounds"])

    def test_disjoint_clip_hides_text_and_image(self):
        clipped, control = self.read_text("text", self.clipping).split("\f")
        self.assertEqual(["VISIBLE"], clipped.split())
        self.assertCountEqual(["GHOST", "VISIBLE"], control.split())

        clipped, control = self.read_json("images", self.clipping)["pages"]
        self.assertEqual([1], [image["ordinal"] for image in clipped["images"]])
        self.assert_bounds(SECOND_IMAGE, clipped["images"][0]["bounds"])
        self.assertEqual(2, len(control["images"]))
        self.assert_bounds(FIRST_IMAGE, control["images"][0]["bounds"])
        self.assert_bounds(SECOND_IMAGE, control["images"][1]["bounds"])

        hit = self.read_json("search", self.clipping, "--query", "GHOST")
        self.assertEqual(2, hit["page"])

    def test_literal_double_dash_query(self):
        text = "control --flag --limit --flag"
        path = self.add_file("commands.pdf", build_pdf([draw_text(72, 720, text)]))
        self.assertEqual(text, self.read_text("text", path))
        for query in ("flag", "--flag", "--limit", "--"):
            with self.subTest(query=query):
                hit = self.read_json("search", path, "--query", query, "--limit", len(query))
                start = text.index(query)
                self.assertEqual({"page": 1, "offset": start, "excerpt": query,
                                  "next": f"1:{start + len(query)}"}, hit)
        for args in (["--query"], ["--query", ""], ["--query", "--limit", "5"],
                     ["--query", "--flag", "--query", "flag"], ["--query", "--flag", "--limit", "5"]):
            with self.subTest(args=args):
                self.assert_rejected(["search", path, *args], b"usage")

    def test_search_excerpt_respects_byte_limit(self):
        query = "déjà"
        size = len(query.encode("utf-8"))
        # Consecutive limits also land inside the two-byte accents near the match.
        for limit in range(size, size + 16):
            with self.subTest(limit=limit):
                hit = self.read_json(
                    "search", self.report, "--query", query, "--limit", limit
                )
                self.assertEqual(PROSE_PAGE, hit["page"])
                self.assertIn(query, hit["excerpt"])
                self.assertLessEqual(len(hit["excerpt"].encode("utf-8")), limit)

    def test_search_continues_through_every_match(self):
        query = "repère"
        needle = query.encode("utf-8")
        expected = []
        for number, text in enumerate(self.read_text("text", self.report).split("\f"), 1):
            data = text.encode("utf-8")
            offset = data.find(needle)
            while offset >= 0:
                expected.append((number, offset))
                offset = data.find(needle, offset + len(needle))
        self.assertEqual([PROSE_PAGE, PROSE_PAGE, MIXED_PAGE], [page for page, _ in expected])

        found = []
        cursor = "1:0"
        for _ in range(MAX_HITS):
            hit = self.read_json(
                "search", self.report, "--query", query,
                "--limit", len(needle), "--cursor", cursor,
            )
            if "page" in hit:
                self.assertEqual(query, hit["excerpt"])
                found.append((hit["page"], hit["offset"]))
            cursor = hit["next"]
            if cursor is None:
                break
        self.assertIsNone(cursor, "search did not finish")
        self.assertEqual(expected, found)

    def test_search_without_match_is_exhausted(self):
        self.assertEqual(
            {"next": None}, self.read_json("search", self.report, "--query", "absent")
        )

    def test_help_succeeds(self):
        self.assertIn("bloodypdf-read COMMAND FILE", self.read_text("--help"))

    def test_invalid_arguments_print_usage(self):
        report = self.report
        cases = [
            [],
            ["text"],
            ["unknown", report],
            ["text", report, "--page"],
            ["text", report, "--page", "0"],
            ["text", report, "--page", "1", "--page", "1"],
            ["words", report, "--region", "0,0,0,1"],
            ["classify", report, "--region", "0,0,1,1"],
            ["search", report],
            ["search", report, "--query", "é", "--limit", "1"],
            ["search", report, "--query", "x", "--limit", "65537"],
            ["search", report, "--query", "x", "--cursor", "0:0"],
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assert_rejected(args, b"usage")

    def test_requests_outside_the_document_are_rejected(self):
        text = self.read_text("text", self.report, "--page", PROSE_PAGE).encode("utf-8")
        inside_accent = text.index("é".encode("utf-8")) + 1
        cases = [
            ["text", self.report, "--page", "6"],
            ["search", self.report, "--query", "x", "--cursor", "6:0"],
            ["search", self.report, "--query", "x", "--cursor", f"1:{len(text) + 1}"],
            ["search", self.report, "--query", "x", "--cursor", f"1:{inside_accent}"],
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assert_rejected(args, b"invalid_request_or_output_too_large")

    def test_bad_input_is_rejected(self):
        inputs = {
            "empty.pdf": b"",
            "plain.pdf": b"This is not a PDF.\n",
            "header only.pdf": b"%PDF-1.4\n",
        }
        for name, data in inputs.items():
            with self.subTest(name=name):
                self.assert_rejected(["text", self.add_file(name, data)], b"invalid_document")
        with self.subTest(name="missing"):
            self.assert_rejected(["text", self.root / "missing.pdf"], b"file_missing")
        with self.subTest(name="directory"):
            self.assert_rejected(["text", self.root], b"unreadable_file")


if __name__ == "__main__":
    unittest.main()
