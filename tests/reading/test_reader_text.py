"""How the reader turns scanned, monospaced, turned and right to left text into words and lines,
which ruled lines it finds, and what it leaves out on hidden layers.

Set BLOODYPDF_READER to the built executable, whose folder must also hold the PDFium library.
A missing value fails the suite. Every PDF is generated here.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

from test_native import LIBRARY, PROGRAM_SUFFIX, SYSTEM_LIBRARIES, TESTS, find_compiler, find_runtime

TIMEOUT_SECONDS = 60
WIDTH, HEIGHT = 400, 300
HIDDEN = b"(marked as hidden)"
HEBREW = "אבגדהוזחטיךכלםמןנסעףפץצקרש"
MARK = "\u05b8"
IMAGE = b"q 400 0 0 300 0 0 cm /Im Do Q\n"
# Text matrices for each number of quarter turns clockwise.
TURNS = {0: b"1 0 0 1", 1: b"0 -1 1 0", 2: b"-1 0 0 -1", 3: b"0 1 -1 0"}


def stream(dictionary, data):
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (dictionary, len(data), data)


def unicode_map():
    """Codes a to z carry Hebrew letters, ~ a vowel mark, and the rest themselves."""
    codes = {code: chr(code) for code in range(32, 97)}
    codes.update({ord("a") + i: letter for i, letter in enumerate(HEBREW)})
    codes[ord("~")] = MARK
    lines = b"".join(
        b"<%02x> <%s>\n" % (code, text.encode("utf-16-be").hex().encode())
        for code, text in codes.items()
    )
    return stream(
        b"",
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def"
        b" 1 begincodespacerange <00> <ff> endcodespacerange %d beginbfchar\n%sendbfchar"
        b" endcmap end end" % (len(codes), lines),
    )


def hebrew(text):
    """Translate the codes a to z and ~ of the Hebrew font."""
    return "".join(
        HEBREW[ord(c) - ord("a")] if c.islower() else MARK if c == "~" else c for c in text
    )


def build_pdf(content, rotate=0, form=b"", properties=b"", catalog=b"", other_image=False):
    fonts = [
        b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding %s >>" % pair
        for pair in ((b"Helvetica", b""), (b"Times-Roman", b""), (b"Courier", b""),
                     (b"Courier", b"/ToUnicode 9 0 R"))
    ]
    resources = (
        b"/Font << /H 5 0 R /T 6 0 R /C 7 0 R /R 8 0 R >> /XObject << /Im 10 0 R /Fm 11 0 R >>"
        b" /ExtGState << /Clear << /ca 0 /CA 0 >> >> /Properties << %s >>" % properties
    )
    if other_image:
        resources = resources.replace(b"/Im 10 0 R", b"/Im 10 0 R /Other 13 0 R")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R %s >>" % catalog,
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Rotate %d /Contents 4 0 R"
        b" /Resources << %s >> >>" % (WIDTH, HEIGHT, rotate, resources),
        stream(b"", content),
        *fonts,
        unicode_map(),
        stream(b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
               b" /BitsPerComponent 8", b"\x99"),
        stream(b"/Type /XObject /Subtype /Form /BBox [0 0 %d %d] /Resources <<"
               b" /Font << /H 5 0 R >> /XObject << /Im 10 0 R >> >>" % (WIDTH, HEIGHT), form),
        b"<< /Type /OCG /Name (Notes) >>",
    ]
    if other_image:
        objects.append(stream(
            b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
            b" /BitsPerComponent 8", b"\x33"))
    output = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    return bytes(output + b"startxref\n%d\n%%%%EOF\n" % xref)


def show(text, x, y, font=b"H", size=12, mode=0, turn=0, spacing=0):
    return b"BT /%s %d Tf %d Tr %s Tc %s %d %d Tm (%s) Tj ET\n" % (
        font, size, mode, str(spacing).encode(), TURNS[turn], x, y, text)


def logical(text, x, y=100):
    """One text object that stores Hebrew in reading order and moves the pen back after each
    letter. A number or a phrase of capitals steps right inside its own place."""
    cells, at, i = [], 0, 0
    while i < len(text):
        phrase = re.match(r"[0-9,%]+|[A-Z]+( [A-Z]+)*", text[i:])
        j = i + (phrase.end() if phrase else 1)
        if text[i] == "~":
            at += 6
        at -= 6 * (j - i - 1)
        cells += [(at + 6 * k, text[i + k]) for k in range(j - i)]
        at -= 6
        i = j
    pen, parts = 0, b""
    for place, code in cells:
        escaped = code.replace("(", "\\(").replace(")", "\\)").encode()
        parts += b"%d (%s) " % ((pen - place) * 100, escaped)
        pen = place + 6
    return b"BT /R 10 Tf %d %d Td [%s] TJ ET\n" % (x, y, parts)


class ReaderCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def save(self, *arguments, **options):
        path = self.root / "input.pdf"
        path.write_bytes(build_pdf(*arguments, **options))
        return path

    def run_reader(self, *arguments):
        result = subprocess.run(
            [os.environ["BLOODYPDF_READER"], *map(str, arguments)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr.decode(errors="replace"))
        return result.stdout.decode()

    def text(self, *arguments, **options):
        return self.run_reader("text", self.save(*arguments, **options)).strip()

    def page(self, command, path):
        return json.loads(self.run_reader(command, path))["pages"][0]


class ScannedTextTest(ReaderCase):
    LAYER = show(b"Invoice total 1250", 40, 100, mode=3)

    def test_text_layer_over_a_scan_is_read_and_ocr_is_still_offered(self):
        path = self.save(IMAGE + self.LAYER)
        self.assertEqual("Invoice total 1250", self.run_reader("text", path).strip())
        self.assertIn('"offset":14', self.run_reader("search", path, "--query", "1250"))
        page = self.page("classify", path)
        self.assertEqual("mixed", page["kind"])
        self.assertEqual([[0, 0, WIDTH * 1000, HEIGHT * 1000]], page["ocr"])

    def test_text_layer_is_read_before_the_image_in_forms_and_on_turned_pages(self):
        for name, options in {
            "text first": {"content": self.LAYER + IMAGE},
            "form": {"content": IMAGE + b"/Fm Do", "form": self.LAYER},
            "turned page": {"content": IMAGE + self.LAYER, "rotate": 180},
        }.items():
            with self.subTest(name):
                self.assertEqual("Invoice total 1250", self.text(**options))

    def test_other_invisible_text_stays_hidden(self):
        corner = b"q 50 0 0 50 0 0 cm /Im Do Q\n"
        for name, content in {
            "plain page": self.LAYER,
            "beside the image": corner + self.LAYER,
            "clipped image": b"q 0 0 5 5 re W n " + IMAGE + b"Q " + self.LAYER,
            "clip only": IMAGE + show(b"Invoice", 40, 100, mode=7),
            "clipped text": IMAGE + b"q 0 0 5 5 re W n " + self.LAYER + b"Q",
        }.items():
            with self.subTest(name):
                self.assertEqual("", self.text(content))

    def test_painted_text_hides_the_layer_that_repeats_it(self):
        line = show(b"Invoice total 1250", 40, 100)
        words = show(b"Invoice", 40, 100) + show(b"total", 80, 100) + show(b"1250", 108, 100)
        for name, painted in {"line": line, "words": words}.items():
            for order in (IMAGE + self.LAYER + painted, IMAGE + painted + self.LAYER):
                with self.subTest(name):
                    self.assertEqual("Invoice total 1250", self.text(order))

    def test_painted_text_elsewhere_keeps_the_layer(self):
        text = self.text(IMAGE + self.LAYER + show(b"Received", 40, 250))
        self.assertEqual(["Received", "Invoice total 1250"], sorted(text.splitlines(), reverse=True))

    def test_scan_with_too_much_text_says_what_it_left_out(self):
        # Two sets of text that never meet need 20,000 times 11,000 comparisons.
        painted = b"".join(show(b".", 1 + i % 390, 10 + i % 40, size=1) for i in range(11000))
        # Each layer object costs one image check plus all 11,000 painted boxes.
        # The budget must admit a document-order prefix regardless of allocation order.
        kept = 200_000_000 // 11_001
        layer = b"".join(show(b"A" if i < kept else b"Z", 1 + i % 390, 100 + i % 150,
                              size=1, mode=3) for i in range(20000))
        path = self.root / "two.pdf"
        with pymupdf.open(self.save(IMAGE + painted + layer)) as document:
            document.new_page().insert_text((40, 100), "Second")
            document.save(path)
        warning = b"Warning, the page has too much scanned text to check, so some of it is left out\n"
        # Page 2 is complete, and a list of images leaves no text out.
        for arguments, expected in ((("text",), warning), (("text", "--page", "1"), warning),
                                    (("text", "--page", "2"), b""), (("images",), b"")):
            with self.subTest(arguments):
                command = [os.environ["BLOODYPDF_READER"], arguments[0], path, *arguments[1:]]
                result = subprocess.run(command, capture_output=True, timeout=TIMEOUT_SECONDS, check=False)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(expected, result.stderr)
                if expected == warning:
                    self.assertIn(b"A", result.stdout)
                    self.assertNotIn(b"Z", result.stdout)


class WordGapTest(ReaderCase):
    def test_punctuation_stays_in_its_word(self):
        for font in (b"H", b"T", b"C"):
            for spacing in (0, 0.5, 1):
                with self.subTest(font=font, spacing=spacing):
                    content = show(b"Total 1,250.00 i.e. 1.1", 40, 100, font, spacing=spacing)
                    self.assertEqual("Total 1,250.00 i.e. 1.1", self.text(content))

    def test_words_without_spaces_between_them_are_still_split(self):
        # Each word starts one space width after the one before it ends.
        starts = {b"H": (40, 69.3, 119.4), b"T": (40, 67.6, 113.6), b"C": (40, 83.2, 148)}
        for font, places in starts.items():
            with self.subTest(font=font):
                words = (b"Total", b"1,250.00", b"paid")
                moves = b"".join(
                    b"1 0 0 1 %s 100 Tm (%s) Tj " % (str(x).encode(), word)
                    for x, word in zip(places, words)
                )
                content = b"BT /%s 12 Tf %s ET" % (font, moves)
                self.assertEqual("Total 1,250.00 paid", self.text(content))

    def test_right_aligned_columns_stay_apart(self):
        content = b"".join(
            show(b"%d.50" % value, 100 + 60 * column - 7.2 * len(b"%d.50" % value), 200 - 20 * row,
                 b"C")
            for row, values in enumerate(((5, 1250), (125, 80)))
            for column, value in enumerate(values)
        )
        self.assertEqual("5.50 1250.50\n125.50 80.50", self.text(content))


class TurnedTextTest(ReaderCase):
    LINES = ((b"One", b"two", b"three"), (b"Four", b"5,250.00", b"six"))

    def turned(self, turn, joined):
        """Two lines that start at the top left of the page once it is upright for the turn."""
        content = b""
        for row, words in enumerate(self.LINES):
            cells = [b" ".join(words)] if joined else words
            for column, text in enumerate(cells):
                along, down = 80 * column, 30 * row
                x, y = {0: (50 + along, 200 - down), 1: (200 - down, 280 - along),
                        2: (350 - along, 100 + down), 3: (100 + down, 20 + along)}[turn]
                content += show(text, x, y, turn=turn)
        return content

    def test_every_direction_reads_in_lines(self):
        for turn in range(4):
            for rotate in (0, 90, 180, 270):
                for joined in (True, False):
                    with self.subTest(turn=turn, rotate=rotate, joined=joined):
                        self.assertEqual("One two three\nFour 5,250.00 six",
                                         self.text(self.turned(turn, joined), rotate))

    def test_bounds_stay_in_page_coordinates(self):
        words = self.page("words", self.save(self.turned(3, True)))["words"]
        self.assertEqual(["One", "two", "three", "Four", "5,250.00", "six"],
                         [word["text"] for word in words])
        left, top, right, bottom = words[0]["bounds"]
        # "One" is about 22 points long and 9 high, and starts 20 points above the page end.
        self.assertTrue(90000 <= left < right <= 101000, words[0])
        self.assertTrue(256000 <= top < bottom <= 280000, words[0])
        self.assertGreater(bottom - top, right - left)

    def test_a_change_of_direction_starts_a_line(self):
        content = show(b"Flat", 50, 100) + show(b"Side", 76, 100, turn=3) + show(b"again", 90, 100)
        self.assertCountEqual(["Flat", "Side", "again"], self.text(content).splitlines())


class RightToLeftTest(ReaderCase):
    def test_vowels_stay_with_their_letters(self):
        for name, text in (("hebrew", "שָׁלוֹם אָב"), ("short", "אַב ג"),
                           ("arabic", "مَرْحَبًا"), ("greeting", "مَرْحَبًا بكم")):
            path = self.root / f"{name}.pdf"
            with pymupdf.open() as doc:
                for angle in (0, 90, 180, 270):
                    page = doc.new_page()
                    html = f'<div dir="rtl" style="font: 22px sans-serif">{text}</div>'
                    self.assertGreater(page.insert_htmlbox(pymupdf.Rect(25, 18, 540, 72), html)[0], 0)
                    page.set_rotation(angle)
                doc.save(path)
            for order in ("stored", "position"):
                with self.subTest(language=name, order=order):
                    pages = self.run_reader("text", path, "--order", order).strip().split("\f")
                    self.assertEqual(pages, [text] * 4)
                    words = json.loads(self.run_reader("words", path, "--order", order))["pages"]
                    self.assertEqual([[w["text"] for w in p["words"]] for p in words], [text.split()] * 4)
            with self.subTest(language=name, query=text):
                match = json.loads(self.run_reader("search", path, "--query", text))
                self.assertEqual((match.get("page"), match.get("offset")), (1, 0))

    def test_latin_labels_keep_their_rtl_translation(self):
        for label in (b"Order 50 USD", b"SEE 12 SIGN"):
            content = show(label, 20, 100) + show(b"cba", 150, 100, b"R")
            with self.subTest(label=label):
                self.assertEqual(self.text(content), label.decode() + " אבג")
        lines = ["Chapter 2 שלום", "ABC 123 דוח", "Order 50 USD رقم"]
        path = self.root / "labels.pdf"
        with pymupdf.open() as doc:
            for line in lines:
                page = doc.new_page()
                html = f'<div dir="ltr" style="font: 22px sans-serif">{line}</div>'
                self.assertGreater(page.insert_htmlbox(pymupdf.Rect(25, 18, 540, 72), html)[0], 0)
            doc.save(path)
        self.assertEqual(self.run_reader("text", path).strip().split("\f"), lines)

    def test_references_at_either_end_of_rtl_lines(self):
        refs = ("ABC 123", "123 ABC", "50 USD", "USD 50", "ABC-123", "AB 12 34",
                "ABC 123 DEF 456", "12.50 USD", "USD 12.50", "50 kg", "INV 2026-03", "ABC 12 DEF")
        for name, first, last in (("he", "דוח", "סוף"), ("ar", "رقم", "هنا")):
            for side, pattern in enumerate((first + " {}", "{} " + last)):
                path = self.root / f"{name}-{side}.pdf"
                lines = [pattern.format(ref) for ref in refs]
                with pymupdf.open() as doc:
                    for angle in (0, 90, 180, 270):
                        for line in lines:
                            page = doc.new_page()
                            html = f'<div dir="rtl" style="font: 22px sans-serif">{line}</div>'
                            self.assertGreater(page.insert_htmlbox(pymupdf.Rect(25, 18, 540, 72), html)[0], 0)
                            page.set_rotation(angle)
                    doc.save(path, deflate=True)
                for order in ("stored", "position"):
                    with self.subTest(name=name, side=side, order=order):
                        pages = self.run_reader("text", path, "--order", order).strip().split("\f")
                        self.assertEqual(pages, lines * 4)
                        words = json.loads(self.run_reader("words", path, "--order", order))["pages"]
                        self.assertEqual([[w["text"] for w in p["words"]] for p in words],
                                         [line.split() for line in lines] * 4)
                with self.subTest(name=name, side=side):
                    hit = json.loads(self.run_reader("search", path, "--query", lines[2]))
                    self.assertEqual((hit.get("page"), hit.get("offset")), (3, 0))

    def test_latin_references_keep_their_digits_in_rtl_text(self):
        # The two orders can look identical on an RTL line. Check both
        # so a reader that always puts letters first cannot pass.
        refs = [
            "ABC-123", "AB123", "INV/024", "LOT.42", "ABC_123",
            "ABC 123", "123 ABC", "50 USD", "USD 50",
            "AB 12 34", "AB CD 123", "ABC 123 DEF 456",
        ]
        for language, pattern in (("he", "דוח {} סוף"), ("ar", "رقم {} هنا")):
            path = self.root / f"{language}.pdf"
            lines = [pattern.format(ref) for ref in refs]
            with pymupdf.open() as doc:
                for angle in (0, 90, 180, 270):
                    page = doc.new_page()
                    for i, line in enumerate(lines):
                        box = pymupdf.Rect(25, 18 + i * 65, 540, 72 + i * 65)
                        html = f'<div dir="rtl" style="font: 22px sans-serif">{line}</div>'
                        self.assertGreater(page.insert_htmlbox(box, html)[0], 0)
                    page.set_rotation(angle)
                doc.save(path, deflate=True)
            for order in ("stored", "position"):
                with self.subTest(language=language, order=order):
                    pages = self.run_reader("text", path, "--order", order).strip().split("\f")
                    self.assertEqual([text.splitlines() for text in pages], [lines] * 4)
                    words = json.loads(self.run_reader("words", path, "--order", order))["pages"]
                    self.assertEqual([[w["text"] for w in p["words"]] for p in words],
                                     [" ".join(lines).split()] * 4)
            for ref in refs:
                with self.subTest(language=language, query=ref):
                    result = json.loads(self.run_reader("search", path, "--query", ref))
                    self.assertEqual(result.get("page"), 1)
                    self.assertEqual(result["offset"], "\n".join(lines).encode().index(ref.encode()))

    def test_text_stored_in_reading_order_is_not_reversed(self):
        for stored in ("abc", "abc def ghi", "abc 1,250 def", "abc 12 34 def", "abc 50% def",
                       "abc BIG CAT def ghi", "(abc) def", "abc def.", "a~bc d~e", "a2024 bcd"):
            with self.subTest(stored):
                self.assertEqual(hebrew(stored), self.text(logical(stored, 300)))

    def test_words_that_are_separate_objects_keep_their_order(self):
        content = logical("abc", 300) + logical("def", 270) + logical("ghi", 240)
        self.assertEqual(hebrew("abc def ghi"), self.text(content))

    def test_right_to_left_words_inside_latin_text(self):
        content = (show(b"See that", 20, 100) + logical("abc def", 130)
                   + show(b"and more", 145, 100))
        self.assertEqual("See that %s and more" % hebrew("abc def"), self.text(content))

    def test_text_that_reads_well_already_does_not_change(self):
        for name, content, expected in (
            ("visual", show(b"ihg fed cba", 50, 100, b"R"), "abc def ghi"),
            ("letters", b"".join(show(c, 300 - 8 * i, 100, b"R") for i, c in
                                 enumerate((b"a", b"b", b"c"))), "abc"),
            ("latin", show(b"SEE cba AND fed HERE", 20, 100, b"R"), "SEE abc AND def HERE"),
        ):
            with self.subTest(name):
                self.assertEqual(hebrew(expected), self.text(content))

    def test_number_beside_a_short_line_does_not_swap_its_words(self):
        for name in ("abc", "abc def", "abc def ghi", "abc def ghi jkl"):
            for x, number_first in ((220, True), (60, False)):
                with self.subTest(name=name, x=x):
                    content = logical(name, 190) + show(b"17", x, 100)
                    expected = f"17 {hebrew(name)}" if number_first else f"{hebrew(name)} 17"
                    self.assertEqual(expected, self.text(content))

    def test_table_cells_keep_the_reading_order(self):
        rows = [("abc def ghi", "12"), ("jkl mno", "7"), ("pqr stu", "940")]
        words = b"".join(logical(name, 190, 208 - 30 * i) + show(count.encode(), 220, 208 - 30 * i)
                         for i, (name, count) in enumerate(rows))
        lines = b"".join(b"50 %d m 350 %d l S\n" % (y, y) for y in (140, 170, 200, 230))
        lines += b"".join(b"%d 140 m %d 230 l S\n" % (x, x) for x in (50, 200, 350))
        expected = [[hebrew(name), count] for name, count in rows]
        for name, content in {"ruled": words + lines, "plain": words}.items():
            with self.subTest(name):
                self.assertEqual(expected, self.page("tables", self.save(content))["rows"])
        path = self.save(words)
        self.assertEqual("\n".join(f"{count} {name}" for name, count in expected),
                         self.run_reader("text", path, "--order", "position").strip())

    def test_cells_stored_by_column_keep_the_reading_order(self):
        rows = (("abc def", "ghi jkl"), ("mno pqr", "stu vwx"))
        # The right column is stored first, then the left one.
        content = b"".join(logical(row[column], (300, 150)[column], 200 - 30 * i)
                           for column in range(2) for i, row in enumerate(rows))
        expected = "\n".join(f"{hebrew(left)} {hebrew(right)}" for right, left in rows)
        self.assertEqual(expected, self.run_reader("text", self.save(content), "--order", "position").strip())

    def test_chars_keep_the_order_of_the_source(self):
        chars = self.page("chars", self.save(logical("abc", 300)))["chars"]
        self.assertEqual(hebrew("cba"), "".join(chr(char["scalar"]) for char in chars))


class FactsCase(ReaderCase):
    """Reads the native facts, because no reader command prints them all."""

    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        for library in find_runtime():
            shutil.copy2(library, folder / library.name)
        cls.dump = folder / f"facts_dump{PROGRAM_SUFFIX}"
        sources = [TESTS / "facts_dump.c"]
        sources += [LIBRARY / name for name in ("facts.c", "runtime.c", "objects.c", "clip.c")]
        subprocess.run(
            [find_compiler(), "-std=gnu11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
             "-I", LIBRARY, *sources, "-o", cls.dump, *SYSTEM_LIBRARIES],
            check=True, timeout=120,
        )

    def facts(self, *arguments, hidden="", **options):
        path = self.save(*arguments, **options)
        result = subprocess.run([self.dump, path, hidden], capture_output=True, text=True,
                                timeout=TIMEOUT_SECONDS, check=False)
        self.assertEqual(0, result.returncode, result.stderr)
        words = [int(line) for line in result.stdout.split()]
        self.assertEqual(1, words[0])
        painted, _, glyphs, images, rules, unread = words[3:9]
        self.assertEqual(0, unread)
        first_image = 9 + 11 * glyphs
        first_rule = first_image + 5 * images
        self.assertEqual(len(words), first_rule + 4 * rules)
        return {
            "painted": painted, "glyphs": glyphs, "images": images,
            "rules": [words[i:i + 4] for i in range(first_rule, len(words), 4)],
        }


class RuledLineTest(FactsCase):
    def rules(self, *arguments, **options):
        return self.facts(*arguments, **options)["rules"]

    def test_stroked_and_filled_lines(self):
        side = 500  # Half of a 1 point stroke.
        for name, content, expected in (
            ("horizontal", b"50 200 m 350 200 l S", [[50000, 99500, 350000, 100500]]),
            ("vertical", b"2 w 50 50 m 50 250 l S", [[49000, 50000, 51000, 250000]]),
            ("scaled", b"2 0 0 2 0 0 cm 25 100 m 175 100 l S", [[50000, 99000, 350000, 101000]]),
            ("rectangle", b"50 100 200 100 re S",
             [[50000, 200000 - side, 250000, 200000 + side], [250000 - side, 100000, 250000 + side, 200000],
              [50000, 100000 - side, 250000, 100000 + side], [50000 - side, 100000, 50000 + side, 200000]]),
            ("filled", b"50 200 300 0.5 re f", [[50000, 99500, 350000, 100000]]),
            ("two filled", b"50 200 300 1 re 50 100 1 100 re f",
             [[50000, 99000, 350000, 100000], [50000, 100000, 51000, 200000]]),
            ("both", b"0.2 w 50 200 300 1 re B", [[49900, 98900, 350100, 100100]]),
            ("polyline", b"50 200 m 350 200 l 350 100 l 100 150 l S",
             [[50000, 99500, 350000, 100500], [349500, 100000, 350500, 200000]]),
        ):
            with self.subTest(name):
                self.assertCountEqual(expected, self.rules(content))

    def test_marks_that_are_not_lines(self):
        for name, content in {
            "unpainted": b"50 200 m 350 200 l n 50 100 200 100 re n",
            "clip path": b"50 100 200 100 re W n",
            "diagonal": b"50 50 m 350 250 l S",
            "bar": b"50 200 300 20 re f",
            "thick stroke": b"14 w 50 200 m 350 200 l S",
            "dot": b"50 200 1 1 re f",
            "curve": b"50 200 m 150 201 250 199 350 200 c S",
            "transparent": b"/Clear gs 50 200 m 350 200 l S 50 100 300 1 re f",
            "off the page": b"50 500 m 350 500 l S",
            "clipped away": b"0 0 20 20 re W n 50 200 m 350 200 l S",
        }.items():
            with self.subTest(name):
                self.assertEqual([], self.rules(content))

    def test_clip_form_and_page_turn_apply(self):
        line = b"50 200 m 350 200 l S"
        self.assertEqual([[100000, 99500, 200000, 100500]],
                         self.rules(b"100 0 100 300 re W n " + line))
        self.assertEqual([[60000, 79500, 360000, 80500]],
                         self.rules(b"q 1 0 0 1 10 20 cm /Fm Do Q", form=line))
        self.assertEqual([[199500, 50000, 200500, 350000]], self.rules(line, rotate=90))

    def test_too_many_lines_do_not_fail_the_file(self):
        line = b"50 200 m 350 200 l S\n"
        self.assertEqual(100000, len(self.rules(line * 100001)))
        # One path with far more segments than a ruled table.
        shape = b"0 0 m " + b"0 9 l 9 9 l " * 40000 + b"S\n"
        self.assertEqual(1, len(self.rules(shape + line)))


class HiddenLayerTest(FactsCase):
    """The native code hides a layer whose name is the one that it is given."""

    PROPERTIES = b"/Off << /Type /OCG /Name " + HIDDEN + b" >> /On << /Type /OCG /Name (Notes) >>"
    # The same names as indirect objects, which the reader itself has to mark.
    LAYERS = {"properties": b"/Off 12 0 R",
              "catalog": b"/OCProperties << /OCGs [12 0 R] /D << /OFF [12 0 R] >> >>"}

    def hide(self, content, name=b"Off"):
        return b"/OC /%s BDC %s EMC\n" % (name, content)

    def test_nothing_on_a_hidden_layer_is_found(self):
        marks = show(b"SECRET", 40, 100) + IMAGE + b"50 200 m 350 200 l S 0 0 90 90 re f\n"
        shown = show(b"Shown", 40, 50)
        for name, options in {
            "page": {"content": self.hide(marks) + shown},
            "nested": {"content": self.hide(b"/Span BMC " + marks + b" EMC") + shown},
            "form": {"content": self.hide(b"/Fm Do") + shown, "form": marks},
            "inside a form": {"content": b"/Fm Do " + shown,
                              "form": b"/OC << /Name " + HIDDEN + b" >> BDC " + marks + b" EMC"},
        }.items():
            with self.subTest(name):
                found = self.facts(**options, properties=self.PROPERTIES, hidden=HIDDEN[1:-1])
                self.assertEqual({"painted": 0, "glyphs": 5, "images": 0, "rules": []}, found)

    def test_other_layers_and_names_are_kept(self):
        marks = show(b"Notes", 40, 100) + IMAGE + b"50 200 m 350 200 l S\n"
        close = b"/OC << /Name (marked as hidden too) >> BDC %s EMC" % marks
        other = b"/Span << /Name %s >> BDC %s EMC" % (HIDDEN, marks)
        for content in (self.hide(marks, b"On"), close, other, b"/OC BMC %s EMC" % marks):
            with self.subTest(content[:40]):
                found = self.facts(content, properties=self.PROPERTIES, hidden=HIDDEN[1:-1])
                self.assertEqual((1, 5, 1, 1), (found["painted"], found["glyphs"], found["images"],
                                                len(found["rules"])))

    def test_nothing_is_hidden_without_a_name(self):
        text = self.hide(show(b"Notes", 40, 100))
        self.assertEqual(5, self.facts(text, properties=self.PROPERTIES)["glyphs"])

    def test_hidden_text_does_not_displace_its_visible_copy(self):
        text = show(b"Total", 40, 100)
        self.assertEqual("Total", self.text(self.hide(text) + text, **self.LAYERS))

    def test_hidden_image_makes_no_text_layer_visible(self):
        content = self.hide(IMAGE) + ScannedTextTest.LAYER
        self.assertEqual("", self.text(content, **self.LAYERS))

    def test_image_numbers_and_extraction_agree(self):
        small = b"q 40 0 0 40 20 20 cm /Other Do Q\n"
        path = self.save(self.hide(IMAGE) + small, other_image=True, **self.LAYERS)
        self.assertEqual([{"ordinal": 1, "bounds": [20000, 240000, 60000, 280000]}],
                         self.page("images", path)["images"])
        for number, code in ((1, 0), (2, 3)):
            result = subprocess.run(
                [os.environ["BLOODYPDF_READER"], "extract-image", path, "--page", "1",
                 "--image", str(number), "--output", self.root / f"{number}.png"],
                capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
            )
            self.assertEqual(code, result.returncode, result.stderr)
            target = self.root / f"{number}.png"
            if code == 0:
                self.assertTrue(target.is_file(), "extraction reported success without creating an image")
                picture = pymupdf.Pixmap(target.read_bytes())
                self.assertEqual((picture.width, picture.height), (1, 1))
                self.assertEqual(picture.pixel(0, 0)[:3], (51, 51, 51))
            else:
                self.assertIn(b"image_missing", result.stderr)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
