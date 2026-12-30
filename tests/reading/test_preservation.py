"""End to end tests for the navigation, labels, forms and notes that split --bookmarks keeps.

The parts are checked through the CLI and through a small PDF reader that shares no code with
it. BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_inspection import (
    ANNOTATION_KEYS,
    INVENTORY_KEYS,
    TIMEOUT_SECONDS,
    build_pdf,
    cli_path,
)
from test_split_bookmarks import marker, page_markers

SOURCE = "input file.pdf"
OUTPUT = "first run"
TITLE = "Two chapters"
AUTHOR = "Test author"
NOTE = "Check this page"
READ_ONLY = 1

SPACE = re.compile(rb"(?:[\x00\s]|%[^\r\n]*)*")
TOKEN = re.compile(
    rb"(?P<open><<|\[)"
    rb"|(?P<ref>\d+\s+0\s+R\b)"
    rb"|(?P<real>[+-]?(?:\d+\.\d*|\.\d+))"
    rb"|(?P<integer>[+-]?\d+)"
    rb"|(?P<name>/[^\x00\s()<>\[\]{}/%]*)"
    rb"|(?P<hex><[0-9A-Fa-f\s]*>)"
    rb"|(?P<string>\()"
    rb"|(?P<word>(?:true|false|null)\b)"
)
STRING_PART = re.compile(rb"\\([0-7]{1,3}|\r\n|.)|[()]|[^\\()]+", re.DOTALL)
ESCAPES = {
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"b": b"\b",
    b"f": b"\f",
    b"\n": b"",
    b"\r": b"",
    b"\r\n": b"",
}
WORDS = {b"true": True, b"false": False, b"null": None}
XREF_TABLE = re.compile(
    rb"xref\s+0 (\d+) *\r?\n((?:\d{10} \d{5} [nf](?: \r| \n|\r\n))+)trailer\b"
)


class Chapter(NamedTuple):
    file: str
    title: str
    first: int
    last: int
    labels: list
    field: str
    value: str
    notes: list


CHAPTERS = (
    Chapter("part-1.pdf", "Alpha", 1, 2, ["A-1", "A-2"], "alpha", "Alpha value", [NOTE]),
    Chapter("part-2.pdf", "Beta", 3, 4, ["B-1", "B-2"], "beta", "Beta value", []),
)


def navigation_pdf():
    """Two chapters of two pages.

    The pages of a chapter link to each other, and its second page also links to the other
    chapter. Each first page has a text field. Only page 2 has a note.
    """

    def page(content, annotations):
        return (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            " /Resources << /Font << /Helv 7 0 R >> >>"
            f" /Contents {content} 0 R /Annots [{annotations}] >>"
        )

    def field(name, value, widget):
        return f"<< /FT /Tx /T ({name}) /V ({value}) /Kids [{widget} 0 R] >>"

    def widget(parent, on_page):
        return (
            "<< /Type /Annot /Subtype /Widget /F 4 /Rect [10 10 90 30]"
            f" /Parent {parent} 0 R /P {on_page} 0 R >>"
        )

    def link(on_page, target, bottom):
        return (
            f"<< /Type /Annot /Subtype /Link /Rect [10 {bottom} 90 {bottom + 20}]"
            f" /P {on_page} 0 R /A << /S /GoTo /D [{target} 0 R /Fit] >> >>"
        )

    def content(number):
        text = f"BT /Helv 12 Tf 20 150 Td ({marker(number)}) Tj ET"
        return f"<< /Length {len(text)} >>\nstream\n{text}\nendstream"

    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /Outlines 8 0 R /PageLabels 13 0 R"
            " /AcroForm 14 0 R >>",
            "<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4 >>",
            page(26, "19 0 R 16 0 R"),
            page(27, "21 0 R 20 0 R 25 0 R"),
            page(28, "22 0 R 18 0 R"),
            page(29, "24 0 R 23 0 R"),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            # Objects 8 to 12 are the bookmarks.
            "<< /Type /Outlines /First 9 0 R /Last 10 0 R /Count 4 >>",
            "<< /Title (Alpha) /Parent 8 0 R /Next 10 0 R /First 11 0 R /Last 11 0 R"
            " /Count 1 /Dest [3 0 R /Fit] >>",
            "<< /Title (Beta) /Parent 8 0 R /Prev 9 0 R /First 12 0 R /Last 12 0 R"
            " /Count 1 /Dest [5 0 R /Fit] >>",
            "<< /Title (Alpha details) /Parent 9 0 R /Dest [4 0 R /Fit] >>",
            "<< /Title (Beta details) /Parent 10 0 R /Dest [6 0 R /Fit] >>",
            "<< /Nums [0 << /S /D /P (A-) >> 2 << /S /D /P (B-) >>] >>",
            # Objects 14 to 18 are the form.
            "<< /Fields [15 0 R 17 0 R] /DR << /Font << /Helv 7 0 R >> >>"
            " /DA (/Helv 12 Tf 0 g) /NeedAppearances true >>",
            field("alpha", "Alpha value", 16),
            widget(15, 3),
            field("beta", "Beta value", 18),
            widget(17, 5),
            # Objects 19 to 24 are the links. 21 and 24 lead to the other chapter.
            link(3, 4, 40),
            link(4, 3, 40),
            link(4, 5, 70),
            link(5, 6, 40),
            link(6, 5, 40),
            link(6, 3, 70),
            f"<< /Type /Annot /Subtype /Text /Rect [100 40 120 60] /P 4 0 R"
            f" /Contents ({NOTE}) >>",
            *(content(number) for number in range(1, 5)),
            f"<< /Title ({TITLE}) /Author ({AUTHOR}) >>",
        ],
        "/Info 30 0 R",
    )


class Ref(NamedTuple):
    number: int


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def parse_string(data, at):
    """Reads a literal string whose opening parenthesis is just before the offset."""
    out = bytearray()
    depth = 1
    while depth:
        part = STRING_PART.match(data, at)
        require(part, "a literal string does not end")
        at = part.end()
        escape = part[1]
        if escape is not None:
            octal = escape[:1] in b"01234567"
            out += bytes([int(escape, 8) & 0xFF]) if octal else ESCAPES.get(escape, escape)
            continue
        depth += {b"(": 1, b")": -1}.get(part[0], 0)
        if depth:
            out += part[0]
    return bytes(out), at


def parse(data, at=0):
    """Reads one PDF value and returns it with the offset after it.

    Names become str without the slash, strings become bytes and null becomes None.
    """
    at = SPACE.match(data, at).end()
    token = TOKEN.match(data, at)
    require(token, f"no PDF value at {data[at:at + 20]!r}")
    kind, text, at = token.lastgroup, token[0], token.end()
    if kind == "open":
        return parse_container(data, at, is_array=text == b"[")
    if kind == "string":
        return parse_string(data, at)
    if kind == "hex":
        digits = b"".join(text[1:-1].split()).decode("ascii")
        return bytes.fromhex(digits + "0" * (len(digits) % 2)), at
    if kind == "ref":
        return Ref(int(text.split()[0])), at
    if kind == "name":
        return text[1:].decode("latin-1"), at
    if kind == "integer":
        return int(text), at
    if kind == "real":
        return float(text), at
    return WORDS[text], at


def parse_container(data, at, is_array):
    closer = b"]" if is_array else b">>"
    items = []
    while True:
        at = SPACE.match(data, at).end()
        if data.startswith(closer, at):
            at += len(closer)
            break
        item, at = parse(data, at)
        items.append(item)
    if is_array:
        return items, at
    keys = items[::2]
    require(len(items) % 2 == 0, "a dictionary key has no value")
    require(all(isinstance(key, str) for key in keys), "a dictionary key is not a name")
    require(len(set(keys)) == len(keys), "a dictionary repeats a key")
    return dict(zip(keys, items[1::2])), at


def parse_object(span, number):
    """Reads the only object in a span. Stream contents are skipped."""
    header = re.match(rb"%d\s+0\s+obj\b" % number, span)
    require(header, f"the xref offset of object {number} is wrong")
    value, at = parse(span, header.end())
    rest = span[at:].strip()
    if rest != b"endobj":
        stream = re.fullmatch(rb"stream\r?\n.*endstream\s*endobj", rest, re.DOTALL)
        require(isinstance(value, dict) and stream, f"object {number} has trailing data")
        require(rest.count(b"endobj") == 1, f"object {number} hides an unlisted object")
        require(value.get("Type") != "ObjStm", f"object {number} is an object stream")
    return value


def parse_file(data):
    """Returns the objects and the trailer of a file with one dense classic xref table."""
    for keyword in (b"startxref", b"%%EOF"):
        require(data.count(keyword) == 1, f"the file needs exactly one {keyword!r}")
    ending = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", data)
    require(ending, "the file does not end with its xref offset")
    xref_at = int(ending[1])
    table = XREF_TABLE.match(data, xref_at)
    require(table, "startxref does not lead to one classic xref section from object 0")

    size = int(table[1])
    fields = table[2].split()
    rows = list(zip(fields[::3], fields[1::3], fields[2::3]))
    require(len(rows) == size, "the xref section has the wrong number of entries")
    require(rows[0] == (b"0000000000", b"65535", b"f"), "xref entry 0 is wrong")
    require(all(row[1:] == (b"00000", b"n") for row in rows[1:]), "the xref table has gaps")

    trailer, trailer_end = parse(data, table.end())
    require(not data[trailer_end : ending.start()].strip(), "data follows the trailer")
    require(trailer.get("Size") == size, "the trailer size does not match the xref table")
    require(not {"Prev", "XRefStm"} & trailer.keys(), "the trailer names another xref")

    # Each object must fill the span up to the next one, so unlisted objects cannot hide.
    starts = sorted((int(row[0]), number) for number, row in enumerate(rows[1:], start=1))
    require(starts, "the file has no objects")
    require(b"obj" not in data[: starts[0][0]], "an unlisted object precedes the first one")
    ends = [start for start, _ in starts[1:]] + [xref_at]
    objects = {
        number: parse_object(data[start:end], number)
        for (start, number), end in zip(starts, ends)
    }
    return objects, trailer


def references(value):
    if isinstance(value, Ref):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from references(item)


def decode_text(value):
    require(isinstance(value, bytes), f"{value!r} is not a string")
    if value.startswith(b"\xfe\xff"):
        return value[2:].decode("utf-16-be")
    return value.decode("latin-1")


class Document:
    """Reads a PDF strictly. Any structural fault raises an AssertionError."""

    def __init__(self, data):
        self.objects, trailer = parse_file(data)
        for reference in references([trailer, *self.objects.values()]):
            require(reference.number in self.objects, f"{reference} does not exist")
        self.catalog = self.get(trailer.get("Root"))
        self.pages = list(self.leaves(self.catalog["Pages"]))
        require(self.get(self.catalog["Pages"])["Count"] == len(self.pages), "wrong page count")
        require(len(set(self.pages)) == len(self.pages), "a page is listed twice")
        require(self.stored("Type", "Page") == set(self.pages), "a page is outside the page tree")

    def get(self, value):
        return self.objects[value.number] if isinstance(value, Ref) else value

    def stored(self, key, value):
        """Finds indirect dictionaries by one entry, whether or not anything uses them."""
        return {
            Ref(number)
            for number, body in self.objects.items()
            if isinstance(body, dict) and body.get(key) == value
        }

    def leaves(self, node, ancestors=()):
        """Walks a page, field or number tree in order."""
        require(node not in ancestors, "a tree is cyclic")
        kids = self.get(self.get(node).get("Kids"))
        if kids is None:
            yield node
            return
        for kid in kids:
            yield from self.leaves(kid, (*ancestors, node))

    def destination(self, node):
        """Returns the page number that a bookmark or link leads to."""
        target = self.get(node.get("Dest"))
        if target is None:
            action = self.get(node.get("A"))
            require(isinstance(action, dict) and action.get("S") == "GoTo", "no GoTo action")
            target = self.get(action.get("D"))
        require(isinstance(target, list) and target, f"{target!r} is not a destination")
        require(target[0] in self.pages, f"destination {target!r} is not a page of this file")
        require(target[1:] == ["Fit"], f"destination {target!r} lost its view")
        return self.pages.index(target[0]) + 1

    def bookmarks(self, parent):
        """Returns nested (title, page, children) tuples."""
        found = []
        previous = None
        reference = self.get(parent).get("First")
        while reference is not None:
            node = self.get(reference)
            # These two checks also rule out cycles.
            require(node.get("Parent") == parent, "a bookmark has the wrong parent")
            require(node.get("Prev") == previous, "a bookmark has the wrong predecessor")
            children = self.bookmarks(reference)
            found.append((decode_text(node["Title"]), self.destination(node), children))
            previous, reference = reference, node.get("Next")
        require(self.get(parent).get("Last") == previous, "the last bookmark is wrong")
        return found

    def labels(self):
        """Returns the label of each page. Only decimal labels are supported."""
        rules = {}
        for leaf in self.leaves(self.catalog.get("PageLabels", {})):
            numbers = self.get(self.get(leaf).get("Nums", []))
            rules.update(zip(numbers[::2], numbers[1::2]))
        require(0 in rules, "the first page has no label")
        require(max(rules) < len(self.pages), "a label range starts after the last page")
        found = []
        for index in range(len(self.pages)):
            start = max(key for key in rules if key <= index)
            rule = self.get(rules[start])
            require(rule.get("S") == "D", "a label is not decimal")
            prefix = decode_text(self.get(rule.get("P", b"")))
            found.append(f"{prefix}{rule.get('St', 1) + index - start}")
        return found

    def annotations(self, subtype):
        """Returns (page number, annotation) pairs in page and array order."""
        return [
            (number, annotation)
            for number, page in enumerate(self.pages, start=1)
            for annotation in self.get(self.get(page).get("Annots")) or []
            if self.get(annotation).get("Subtype") == subtype
        ]

    def links(self):
        """Returns sorted (source page, target page) pairs and rejects unused link objects."""
        found = self.annotations("Link")
        on_pages = [annotation for _, annotation in found]
        unused = [link for link in self.stored("Subtype", "Link") if link not in on_pages]
        require(not unused, f"links {unused} are stored but on no page")
        return sorted((number, self.destination(self.get(link))) for number, link in found)


class PreservationTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source = navigation_pdf()
        (self.directory / SOURCE).write_bytes(self.source)

    def read_json(self, *args):
        result = subprocess.run(
            [str(self.cli), *args, "--json"],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def split(self, output=OUTPUT):
        """Returns the JSON result and the content of each part. The source must not change."""
        found = self.read_json("split", SOURCE, "--bookmarks", "--output-dir", output)
        self.assertEqual((self.directory / SOURCE).read_bytes(), self.source)
        self.assertEqual(found["outcome"], "saved")
        files = {path.name: path.read_bytes() for path in (self.directory / output).iterdir()}
        self.assertEqual(set(files), {chapter.file for chapter in CHAPTERS})
        return found, files

    def split_documents(self):
        """Splits once and pairs each chapter with its strictly parsed part."""
        _, files = self.split()
        return [(chapter, Document(files[chapter.file])) for chapter in CHAPTERS]

    def test_split_is_reproducible(self):
        first, first_files = self.split()
        second, second_files = self.split("second run")
        for name, data in first_files.items():
            with self.subTest(part=name):
                self.assertTrue(data == second_files[name], "two runs wrote different bytes")
        for key in ("parts", "warnings"):
            self.assertEqual(first[key], second[key])
        self.assertEqual(
            first["parts"],
            [
                {
                    "file": chapter.file,
                    "title": chapter.title,
                    "first": chapter.first,
                    "last": chapter.last,
                }
                for chapter in CHAPTERS
            ],
        )

    def test_parts_hold_only_their_own_pages(self):
        _, files = self.split()
        for chapter in CHAPTERS:
            with self.subTest(part=chapter.file):
                data = files[chapter.file]
                self.assertEqual(len(Document(data).pages), 2)
                expected = [marker(page) for page in range(chapter.first, chapter.last + 1)]
                self.assertEqual(page_markers(data), expected)

    def test_bookmarks_keep_their_children(self):
        for chapter, part in self.split_documents():
            with self.subTest(part=chapter.file):
                self.assertEqual(
                    part.bookmarks(part.catalog.get("Outlines")),
                    [(chapter.title, 1, [(f"{chapter.title} details", 2, [])])],
                )
                self.assertEqual(
                    self.read_json("chapters", f"{OUTPUT}/{chapter.file}"),
                    {"chapters": [{"title": chapter.title, "first": 1, "last": 2}]},
                )

    def test_page_labels_are_kept(self):
        for chapter, part in self.split_documents():
            with self.subTest(part=chapter.file):
                self.assertEqual(part.labels(), chapter.labels)

    def test_only_local_links_are_kept(self):
        for chapter, part in self.split_documents():
            with self.subTest(part=chapter.file):
                self.assertEqual(part.links(), [(1, 2), (2, 1)])

    def test_form_fields_stay_editable(self):
        for chapter, part in self.split_documents():
            with self.subTest(part=chapter.file):
                form = part.get(part.catalog.get("AcroForm"))
                self.assertIsInstance(form, dict)
                fields = part.get(form["Fields"])
                self.assertEqual(len(fields), 1)
                field = part.get(fields[0])
                self.assertEqual(field.get("FT"), "Tx")
                self.assertEqual(decode_text(part.get(field["T"])), chapter.field)
                self.assertEqual(decode_text(part.get(field["V"])), chapter.value)

                # The widget on the page must be the one that the form knows.
                widgets = list(part.leaves(fields[0]))
                self.assertEqual(
                    part.annotations("Widget"), [(1, widget) for widget in widgets]
                )
                self.assertEqual(len(widgets), 1)
                widget = part.get(widgets[0])
                self.assertEqual(widget.get("Parent"), fields[0])
                for node in (field, widget):
                    self.assertFalse(node.get("Ff", 0) & READ_ONLY, "the field is read-only")

    def test_annotations_are_kept(self):
        self.split()
        for chapter in CHAPTERS:
            with self.subTest(part=chapter.file):
                rows = [
                    (1, "Link", None, None, None),
                    (1, "Widget", None, chapter.field, chapter.value),
                    (2, "Link", None, None, None),
                    *((2, "Text", note, None, None) for note in chapter.notes),
                ]
                self.assertEqual(
                    self.read_json("annotations", f"{OUTPUT}/{chapter.file}"),
                    {"annotations": [dict(zip(ANNOTATION_KEYS, row)) for row in rows]},
                )

    def test_inventory_is_kept(self):
        self.split()
        for chapter in CHAPTERS:
            with self.subTest(part=chapter.file):
                found = self.read_json("inspect", f"{OUTPUT}/{chapter.file}")
                self.assertEqual(found["page_count"], 2)
                inventory = found["inventory"]
                self.assertEqual(list(inventory), INVENTORY_KEYS)
                self.assertFalse(inventory["metadata"])
                self.assertEqual(
                    {name for name, value in inventory.items() if value is True},
                    {"outlines", "labels", "forms", "annotations", "links"},
                )

    def test_source_properties_stay_out_of_parts_and_losses_are_reported(self):
        original = self.read_json("inspect", SOURCE)
        self.assertEqual((original["title"], original["author"]), (TITLE, AUTHOR))
        self.assertTrue(original["inventory"]["metadata"])
        result, files = self.split()
        self.assertIn("document metadata is omitted", result["warnings"])
        self.assertIn("removed links with unavailable local destinations (2)", result["warnings"])
        self.assertFalse(any("page labels" in item for item in result["warnings"]))
        for chapter in CHAPTERS:
            with self.subTest(part=chapter.file):
                found = self.read_json("inspect", f"{OUTPUT}/{chapter.file}")
                self.assertEqual((found["title"], found["author"]), (None, None))
                for marker in (TITLE, AUTHOR):
                    for encoding in ("ascii", "utf-16-be", "utf-16-le"):
                        value = marker.encode(encoding)
                        self.assertNotIn(value, files[chapter.file])
                        self.assertNotIn(value.hex().encode(), files[chapter.file].lower())


class DocumentReaderTest(unittest.TestCase):
    """Shows that the reader accepts the source and notices the faults it exists to find."""

    def setUp(self):
        self.source = navigation_pdf()

    def damage(self, old, new):
        """Replaces text that occurs once without moving any object."""
        self.assertEqual(self.source.count(old), 1)
        self.assertLessEqual(len(new), len(old))
        return self.source.replace(old, new.ljust(len(old)))

    def test_source_is_read_completely(self):
        document = Document(self.source)
        self.assertEqual(document.labels(), ["A-1", "A-2", "B-1", "B-2"])
        self.assertEqual(
            document.links(), [(1, 2), (2, 1), (2, 3), (3, 4), (4, 1), (4, 3)]
        )
        self.assertEqual(
            document.bookmarks(document.catalog["Outlines"]),
            [
                ("Alpha", 1, [("Alpha details", 2, [])]),
                ("Beta", 3, [("Beta details", 4, [])]),
            ],
        )

    def test_null_link_target_is_noticed(self):
        # Page object 6 is the target of only one link.
        document = Document(self.damage(b"/D [6 0 R /Fit]", b"/D [null /Fit]"))
        with self.assertRaisesRegex(AssertionError, "not a page of this file"):
            document.links()

    def test_unused_link_is_noticed(self):
        document = Document(self.damage(b"/Annots [24 0 R 23 0 R]", b"/Annots [23 0 R]"))
        with self.assertRaisesRegex(AssertionError, "on no page"):
            document.links()

    def test_structural_faults_are_noticed(self):
        xref_at = self.source.rindex(b"xref\n0 ")
        cases = {
            "outside the page tree": self.damage(
                b"5 0 R 6 0 R] /Count 4", b"5 0 R] /Count 3"
            ),
            "exactly one": self.source + self.source[xref_at:],
            "names another xref": self.damage(b"/Info 30 0 R", b"/Prev 9"),
            "does not exist": self.damage(b"/Info 30 0 R", b"/Info 99 0 R"),
            "has gaps": self.source.replace(b" 00000 n ", b" 00000 f ", 1),
        }
        for reason, data in cases.items():
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(AssertionError, reason):
                    Document(data)


if __name__ == "__main__":
    unittest.main()
