"""End-to-end tests for ruled tables and position order in the structured reader.

Set BLOODYPDF_READER to the built executable. A missing or wrong value fails the
suite, so a requested run can never pass by skipping. Every PDF is generated here.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_reader import PAGE_HEIGHT, REJECTED, TIMEOUT_SECONDS, build_pdf, draw_text

FRUIT = [["Item", "Count"], ["Apples", "27"]]
PHRASES = [
    ["Name of item", "Place it lives", "Who owns it"],
    ["Blue ink pen", "On the desk", "The front office"],
    ["Red note book", "In the drawer", "The back office"],
]
WORDS = [(55, 740, "Quarterly"), (55, 700, "update"), (320, 740, "Market"), (320, 700, "summary")]


def draw_line(x1, y1, x2, y2):
    return b"%d %d m %d %d l S\n" % (x1, y1, x2, y2)


def draw_grid(columns, rows):
    """Stroke one full line for every column and row position."""
    flat = [draw_line(columns[0], y, columns[-1], y) for y in rows]
    tall = [draw_line(x, rows[0], x, rows[-1]) for x in columns]
    return b"".join(flat + tall)


def ruled_page(cells, height, columns):
    """Draw lines around cells whose text starts near the top of each row."""
    rows = [720 - height * i for i in range(len(cells) + 1)]
    text = b"".join(
        draw_text(columns[c] + 6, rows[r] - 15, cell)
        for r, row in enumerate(cells)
        for c, cell in enumerate(row)
        if cell
    )
    return draw_grid(columns, rows) + text


def prose(x, top, lines):
    return b"".join(draw_text(x, top - 16 * i, "some plain words here") for i in range(lines))


class ReaderTableTest(unittest.TestCase):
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
        self.path = Path(temporary.name).resolve() / "tables.pdf"

    def run_reader(self, command, *args):
        return subprocess.run(
            [str(self.reader), command, str(self.path), *map(str, args)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def read_text(self, command, *args):
        result = self.run_reader(command, *args)
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout[:-1].decode("utf-8")

    def rows(self, content, *args):
        self.path.write_bytes(build_pdf([content]))
        return json.loads(self.read_text("tables", *args))["pages"][0]["rows"]

    def test_two_by_two_ruled_table(self):
        content = ruled_page(FRUIT, 30, [50, 210, 370])
        self.assertEqual(FRUIT, self.rows(content))
        self.assertEqual(
            "| Item | Count |\n| --- | --- |\n| Apples | 27 |\n", self.read_text("markdown")
        )

    def test_tall_ruled_rows(self):
        cells = [["Item", "Qty", "Price"], ["Pen", "2", "3.00"], ["Book", "1", "12.00"]]
        self.assertEqual(cells, self.rows(ruled_page(cells, 70, [60, 220, 380, 480])))

    def test_three_words_in_every_ruled_cell(self):
        self.assertEqual(PHRASES, self.rows(ruled_page(PHRASES, 24, [60, 220, 380, 540])))

    def test_wrapped_ruled_cells(self):
        content = ruled_page([["Item", "Place"], ["Blue ink", "On the"]], 40, [50, 210, 370])
        content += draw_text(56, 651, "pen") + draw_text(216, 651, "desk")
        expected = [["Item", "Place"], ["Blue ink pen", "On the desk"]]
        self.assertEqual(expected, self.rows(content))

    def test_sparse_and_numbered_ruled_rows(self):
        cells = [["1.", "Open", ""], ["2.", "", "yes"], ["3.", "", ""]]
        self.assertEqual(cells, self.rows(ruled_page(cells, 24, [60, 120, 300, 480])))

    def test_boxes_and_filled_bars(self):
        text = draw_text(56, 705, "Item") + draw_text(216, 705, "Count")
        text += draw_text(56, 675, "Apples") + draw_text(216, 675, "27")
        boxes = b"".join(
            b"%d %d 160 30 re S\n" % (x, y) for x in (50, 210) for y in (690, 660)
        )
        bars = b"".join(b"50 %d 320 1 re f\n" % y for y in (660, 690, 720))
        bars += b"".join(b"%d 660 1 60 re f\n" % x for x in (50, 210, 369))
        for name, lines in (("boxes", boxes), ("bars", bars)):
            with self.subTest(name):
                self.assertEqual(FRUIT, self.rows(lines + text))

    def test_section_heading_stays_between_ruled_rows(self):
        cells = [["Item", "Count"], ["Pear", "3"], ["Dry goods", ""], ["Rice", "4"], ["Oats", "5"]]
        rows = [720 - 24 * i for i in range(6)]
        content = b"".join(draw_line(50, y, 370, y) for y in rows)
        for x in (50, 210, 370):
            content += draw_line(x, rows[0], x, rows[2]) + draw_line(x, rows[3], x, rows[5])
        for y, row in zip(rows, cells):
            for x, cell in zip((56, 216), row):
                if cell:
                    content += draw_text(x, y - 15, cell)
        self.assertEqual(cells, self.rows(content))

    def test_region_limits_the_rows_of_a_ruled_table(self):
        content = ruled_page(PHRASES, 24, [60, 220, 380, 540])
        top = (PAGE_HEIGHT - 720 + 24) * 1000
        self.assertEqual(PHRASES[1:], self.rows(content, "--region", f"0,{top + 1000},612000,792000"))

    def test_lines_around_other_content_are_not_tables(self):
        columns = prose(60, 700, 6) + prose(320, 700, 6)
        shapes = {
            "framed page": draw_grid([30, 582], [30, 762]),
            "divided prose": draw_line(300, 740, 300, 600),
            "divided frame": draw_grid([50, 300, 560], [740, 600]),
            "underline": draw_line(60, 698, 160, 698) + draw_line(320, 698, 420, 698),
            "chart frame": draw_grid([50, 560], [600, 640, 680, 720]),
        }
        for name, lines in shapes.items():
            with self.subTest(name):
                self.assertEqual([], self.rows(lines + columns))
        letters = b"".join(
            b"%d 700 26 20 re S\n" % (50 + 30 * i) + draw_text(56 + 30 * i, 705, "A")
            for i in range(8)
        )
        self.assertEqual([], self.rows(letters))

    def test_plain_two_by_two_text_is_still_not_a_table(self):
        content = b"".join(
            draw_text(x, 705 - 30 * r, cell)
            for r, row in enumerate(FRUIT)
            for x, cell in zip((56, 216), row)
        )
        self.assertEqual([], self.rows(content))

    def write_same_look(self):
        """Draw the same four words down the columns and then across the rows."""
        across = [WORDS[0], WORDS[2], WORDS[1], WORDS[3]]
        pages = [b"".join(draw_text(*word) for word in words) for words in (WORDS, across)]
        self.path.write_bytes(build_pdf(pages))

    def test_position_order_reads_equal_pages_alike(self):
        self.write_same_look()
        for command in ("text", "markdown"):
            with self.subTest(command):
                pages = [
                    self.read_text(command, "--page", page, "--order", "position")
                    for page in (1, 2)
                ]
                self.assertEqual(["Quarterly Market\nupdate summary"] * 2, pages)

    def test_position_order_numbers_words_again(self):
        self.write_same_look()
        pages = json.loads(self.read_text("words", "--order", "position"))["pages"]
        for page in pages:
            found = [(word["text"], word["line"]) for word in page["words"]]
            wanted = [("Quarterly", 1), ("Market", 1), ("update", 2), ("summary", 2)]
            self.assertEqual(wanted, found)
        self.assertEqual(pages[0]["words"], pages[1]["words"])

    def test_stored_order_stays_the_default(self):
        self.write_same_look()
        for command in ("text", "markdown", "words"):
            with self.subTest(command):
                default = self.read_text(command)
                self.assertEqual(default, self.read_text(command, "--order", "stored"))
        first, second = self.read_text("text").split("\f")
        self.assertEqual(["Quarterly", "update", "Market", "summary"], first.split())
        self.assertEqual(["Quarterly", "Market", "update", "summary"], second.split())

    def test_order_is_refused_elsewhere(self):
        self.write_same_look()
        requests = [
            (command, "--order", "position") for command in ("chars", "tables", "classify", "images")
        ]
        requests += [
            ("search", "--query", "x", "--order", "position"),
            ("text", "--order", "top"),
            ("text", "--order", ""),
            ("text", "--order"),
            ("words", "--order", "stored", "--order", "position"),
        ]
        for command, *args in requests:
            with self.subTest(command=command, args=args):
                result = self.run_reader(command, *args)
                self.assertEqual(REJECTED, result.returncode)
                self.assertEqual(b"", result.stdout)
                self.assertTrue(result.stderr.startswith(b"usage"))


if __name__ == "__main__":
    unittest.main()
