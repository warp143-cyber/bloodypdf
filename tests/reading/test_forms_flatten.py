"""End to end tests for forms flatten, which paints filled fields into their pages.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from test_form_inventory import (
    BOUNDS,
    COMBO,
    INVALID_INPUT,
    LINK,
    RADIO,
    form_pdf,
    references,
    states,
    widget,
)
from test_forms_fill import HELVETICA, NORMAL_APPEARANCE, appended_objects, shown_text
from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path

INPUT = "input form.pdf"
VALUES = "new values.json"
FILLED = "filled form.pdf"
OUTPUT = "flat form.pdf"

# Object numbers in the fixture.
CATALOG = 1
FIRST_PAGE, SECOND_PAGE, LAST_PAGE = 3, 4, 5
FORM, FONT = 6, 7
NAME, COMMENT, AGREE = 8, 9, 10
COUNTRY, SIZE = 11, 12
COLOR, RED, BLUE = 13, 14, 15
LINK_ANNOTATION, NOTE_ANNOTATION = 16, 17
FIRST_CONTENT, SECOND_CONTENT = 18, 19
LOGO, AGREE_MARK, RED_MARK, BLUE_MARK, OFF = 20, 21, 22, 23, 24
OBJECT_COUNT = 24

RECTS = {
    NAME: [10, 20, 150, 40],
    COMMENT: [10, 50, 150, 70],
    AGREE: [10, 80, 30, 100],
    COUNTRY: [-10, 40, 130, 60],
    SIZE: [-10, 70, 130, 110],
    RED: [-10, 120, 10, 140],
    BLUE: [20, 120, 40, 140],
}
NEW_VALUES = {
    "name": "Åse (Ny)",
    "agree": "Yes",
    "country": "se",
    "size": "large",
    "color": "red",
}

IDENTITY = (1, 0, 0, 1, 0, 0)
NUMBER = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)")
REFERENCE = re.compile(rb"(\d+)\s+0\s+R\b")
STREAM = re.compile(rb"\bstream\r?\n(.*?)\s*endstream", re.DOTALL)
CONTENTS = re.compile(rb"/Contents\s*(\[[^\]]*\]|\d+\s+0\s+R\b)")
INDIRECT_RESOURCES = re.compile(rb"/Resources\s+(\d+)\s+0\s+R\b")
XOBJECTS = re.compile(rb"/XObject\s*<<(.*?)>>", re.DOTALL)
NAMED_REFERENCE = re.compile(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+0\s+R\b")


def stream_object(entries, content):
    return f"<< {entries} /Length {len(content)} >>\nstream\n{content}\nendstream"


def form_xobject(entries, content):
    return stream_object(f"/Type /XObject /Subtype /Form {entries}", content)


def fixture():
    """Three pages, of which two hold widgets.

    The first page leaves its coordinate system scaled and already uses an escaped form of
    the name BPForm1. The second is offset, rotated and inherits its resources.
    """

    def field(number, page, entries):
        rect = " ".join(map(str, RECTS[number]))
        return widget(f"/F 4 /P {page} 0 R {entries}", f"/Rect [{rect}]")

    # The matrix turns the box, so ignoring it gives the wrong placement.
    mark = form_xobject("/BBox [5 5 15 10] /Matrix [0 1 -1 0 0 0]", "5 5 10 5 re f")
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R /AcroForm {FORM} 0 R >>",
        f"<< /Type /Pages /Kids [{references((FIRST_PAGE, SECOND_PAGE, LAST_PAGE))}] /Count 3"
        f" /MediaBox [0 0 200 300] /Resources << /Font << /Helv {FONT} 0 R >> >> >>",
        f"<< /Type /Page /Parent 2 0 R /Contents {FIRST_CONTENT} 0 R"
        f" /Resources << /XObject << /BPForm#31 {LOGO} 0 R >> >>"
        f" /Annots [{references((NOTE_ANNOTATION, NAME, COMMENT, LINK_ANNOTATION, AGREE))}] >>",
        f"<< /Type /Page /Parent 2 0 R /Contents {SECOND_CONTENT} 0 R"
        " /MediaBox [-20 30 180 330] /Rotate 90"
        f" /Annots [{references((COUNTRY, SIZE, RED, BLUE))}] >>",
        "<< /Type /Page /Parent 2 0 R >>",
        f"<< /Fields [{references((NAME, COMMENT, AGREE, COUNTRY, SIZE, COLOR))}]"
        f" /DR << /Font << /Helv {FONT} 0 R >> >> /DA (/Helv 12 Tf 0 g) >>",
        HELVETICA,
        field(NAME, FIRST_PAGE, "/T (name) /FT /Tx /V (Old)"),
        field(COMMENT, FIRST_PAGE, "/T (comment) /FT /Tx"),
        field(
            AGREE,
            FIRST_PAGE,
            f"/T (agree) /FT /Btn /AS /Off /AP << /N << /Yes {AGREE_MARK} 0 R /Off {OFF} 0 R >> >>",
        ),
        field(
            COUNTRY,
            SECOND_PAGE,
            f"/T (country) /FT /Ch /Ff {COMBO} /V (no) /Opt [[(no) (Norway)] [(se) (Sweden)]]",
        ),
        field(SIZE, SECOND_PAGE, "/T (size) /FT /Ch /V (small) /Opt [(small) (large)]"),
        f"<< /T (color) /FT /Btn /Ff {RADIO} /V /blue /Kids [{references((RED, BLUE))}] >>",
        field(
            RED,
            SECOND_PAGE,
            f"/Parent {COLOR} 0 R /AS /Off"
            f" /AP << /N << /red {RED_MARK} 0 R /Off {OFF} 0 R >> >>",
        ),
        field(
            BLUE,
            SECOND_PAGE,
            f"/Parent {COLOR} 0 R /AS /blue"
            f" /AP << /N << /blue {BLUE_MARK} 0 R /Off {OFF} 0 R >> >>",
        ),
        LINK,
        "<< /Type /Annot /Subtype /Text /Rect [160 10 180 30] /Contents (Keep this) >>",
        stream_object("", "0.5 0 0 0.5 7 7 cm /BPForm1 Do"),
        stream_object("", "BT /Helv 12 Tf (Heading) Tj ET"),
        form_xobject("/BBox [0 0 10 10]", "0 0 10 10 re f"),
        mark,
        mark,
        mark,
        form_xobject("/BBox [0 0 10 10]", ""),
    ]
    if len(objects) != OBJECT_COUNT:
        raise ValueError("the fixture does not match its object numbers")
    return build_pdf(objects)


def latest_objects(data):
    """Maps object numbers to the last body written for each."""
    return appended_objects(b"", data)


def numbers_in(array):
    return tuple(float(number) for number in NUMBER.findall(array))


def multiply(first, second):
    """Combines two PDF matrices so that the first is applied before the second."""
    a, b, c, d, e, f = first
    g, h, i, j, k, m = second
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + m,
    )


def painted_names(content):
    """Yields each XObject name painted by simple page content and its matrix."""
    matrix = IDENTITY
    saved = []
    operands = []
    for token in content.split():
        if token.startswith(b"/") or NUMBER.fullmatch(token):
            operands.append(token)
            continue
        if token == b"q":
            saved.append(matrix)
        elif token == b"Q":
            matrix = saved.pop()
        elif token == b"cm":
            matrix = multiply(tuple(map(float, operands)), matrix)
        elif token == b"Do":
            yield decode_name(operands[-1][1:]), matrix
        operands.clear()


def decode_name(name):
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda match: bytes([int(match[1], 16)]), name)


def page_resources(objects, page):
    """Returns the source that holds the page's own resource dictionary."""
    indirect = INDIRECT_RESOURCES.search(objects[page])
    return objects[int(indirect[1])] if indirect else objects[page]


def painted_bounds(form, matrix):
    """Returns the page rectangle that a form XObject covers when it is painted."""
    left, bottom, right, top = numbers_in(re.search(rb"/BBox\s*\[([^\]]*)\]", form)[1])
    own = re.search(rb"/Matrix\s*\[([^\]]*)\]", form)
    a, b, c, d, e, f = multiply(numbers_in(own[1]) if own else IDENTITY, matrix)
    corners = [(x, y) for x in (left, right) for y in (bottom, top)]
    across = [a * x + c * y + e for x, y in corners]
    up = [b * x + d * y + f for x, y in corners]
    return [round(edge, 2) for edge in (min(across), min(up), max(across), max(up))]


class FormsFlattenTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, name, data):
        (self.directory / name).write_bytes(data)

    def write_values(self, values):
        self.write(VALUES, json.dumps(values, ensure_ascii=False).encode("utf-8"))

    def contents(self):
        return {path.name: path.read_bytes() for path in self.directory.iterdir()}

    def run_cli(self, *args):
        return subprocess.run(
            [str(self.cli), *args],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def succeed(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def read_json(self, *args):
        return json.loads(self.succeed(*args, "--json"))

    def fill(self):
        """Fills the fixture through the CLI and returns the saved bytes."""
        self.write(INPUT, fixture())
        self.write_values(NEW_VALUES)
        self.read_json("forms", "fill", INPUT, "--values", VALUES, "--out", FILLED)
        return (self.directory / FILLED).read_bytes()

    def flatten(self, source, *options):
        """Flattens to a new file and returns its bytes and the printed report."""
        before = self.contents()
        report = self.succeed("forms", "flatten", source, "--out", OUTPUT, *options)
        after = self.contents()
        flat = after.pop(OUTPUT)
        self.assertEqual(after, before, "the command changed another file")
        self.assertTrue(flat.startswith(before[source]), "the original bytes were not kept")
        self.assertGreater(len(flat), len(before[source]))
        return flat, report

    def painted(self, objects, page):
        """Lists the object number and page bounds of each painted form, in order."""
        resources = XOBJECTS.search(page_resources(objects, page))
        self.assertIsNotNone(resources, "the page has no XObject resources")
        entries = NAMED_REFERENCE.findall(resources[1])
        names = {decode_name(name): int(number) for name, number in entries}
        self.assertEqual(len(names), len(entries), "resource names collide")

        contents = CONTENTS.search(objects[page])
        self.assertIsNotNone(contents, "the page has no contents")
        streams = [STREAM.search(objects[int(n)])[1] for n in REFERENCE.findall(contents[1])]
        return [
            (names[name], painted_bounds(objects[names[name]], matrix))
            for name, matrix in painted_names(b"\n".join(streams))
        ]

    def check_no_fields(self, name):
        self.assertEqual(self.read_json("forms", "inspect", name), {"fields": []})
        self.assertIs(self.read_json("inspect", name)["inventory"]["forms"], False)

    def test_filled_form_is_saved_without_fields(self):
        filled = self.fill()
        flat, output = self.flatten(FILLED, "--json")

        report = json.loads(output)
        self.assertEqual(list(report), ["outcome", "output", "bytes"])
        self.assertEqual(report["outcome"], "saved")
        # Joining also accepts an absolute path in the report.
        self.assertEqual(
            (self.directory / report["output"]).resolve(), (self.directory / OUTPUT).resolve()
        )
        self.assertEqual(report["bytes"], len(flat))

        self.check_no_fields(OUTPUT)
        self.assertEqual(self.read_json("inspect", OUTPUT)["page_count"], 3)

        before = self.read_json("annotations", FILLED)["annotations"]
        kept = [row for row in before if row["subtype"] != "Widget"]
        self.assertEqual([row["subtype"] for row in kept], ["Text", "Link"])
        self.assertEqual(self.read_json("annotations", OUTPUT)["annotations"], kept)

        # The update must point back to the revision that still has the fields.
        filled_xref = int(re.findall(rb"startxref\s+(\d+)", filled)[-1])
        previous = re.findall(rb"/Prev\s+(\d+)", flat[len(filled) :])
        self.assertEqual([int(offset) for offset in previous], [filled_xref])

    def test_filled_appearances_are_painted_in_their_rectangles(self):
        filled = self.fill()
        filled_objects = latest_objects(filled)
        appearances = {}
        for number in (NAME, COUNTRY, SIZE):
            reference = NORMAL_APPEARANCE.search(filled_objects[number])
            self.assertIsNotNone(reference, filled_objects[number])
            appearances[number] = int(reference[1])
        self.assertEqual(shown_text(filled_objects[appearances[NAME]]), NEW_VALUES["name"])
        self.assertEqual(shown_text(filled_objects[appearances[COUNTRY]]), "Sweden")

        flat, _ = self.flatten(FILLED, "--json")
        objects = latest_objects(flat)
        expected = {
            FIRST_PAGE: [
                (LOGO, [7, 7, 12, 12]),
                (appearances[NAME], RECTS[NAME]),
                (AGREE_MARK, RECTS[AGREE]),
            ],
            SECOND_PAGE: [
                (appearances[COUNTRY], RECTS[COUNTRY]),
                (appearances[SIZE], RECTS[SIZE]),
                (RED_MARK, RECTS[RED]),
            ],
        }
        for page, forms in expected.items():
            with self.subTest(page=page):
                # An empty Off appearance may be painted or left out.
                found = [form for form in self.painted(objects, page) if form[0] != OFF]
                self.assertEqual(found, forms)

    def test_answers_stay_visible_with_annotations_disabled(self):
        filled = self.fill()
        flat, _ = self.flatten(FILLED)
        checked = set()
        with pymupdf.open(stream=filled) as source, pymupdf.open(stream=flat) as saved:
            for page in source:
                for field in page.widgets():
                    checked.add(field.xref)
                    with self.subTest(page=page.number + 1, field=field.field_name, xref=field.xref):
                        clip = field.rect * page.rotation_matrix
                        before = page.get_pixmap(clip=clip, dpi=144, annots=True)
                        after = saved[page.number].get_pixmap(clip=clip, dpi=144, annots=False)
                        self.assertEqual(min(before.samples) < 128, field.xref not in (COMMENT, BLUE))
                        self.assertTrue(before.samples == after.samples, "field rendering changed")
        self.assertEqual(checked, set(RECTS))

    def test_original_page_objects_are_kept(self):
        filled = self.fill()
        flat, _ = self.flatten(FILLED, "--json")
        added = appended_objects(filled, flat)
        previous_objects = latest_objects(filled)
        rewritten = added.keys() & previous_objects.keys()
        self.assertLessEqual(rewritten, {CATALOG, FIRST_PAGE, SECOND_PAGE})

        objects = latest_objects(flat)
        for page, content in ((FIRST_PAGE, FIRST_CONTENT), (SECOND_PAGE, SECOND_CONTENT)):
            with self.subTest(page=page):
                streams = REFERENCE.findall(CONTENTS.search(objects[page])[1])
                self.assertEqual(streams.count(b"%d" % content), 1)
        self.assertRegex(objects[SECOND_PAGE], rb"/Rotate\s+90\b")
        media_box = re.search(rb"/MediaBox\s*\[([^\]]*)\]", objects[SECOND_PAGE])
        self.assertEqual(numbers_in(media_box[1]), (-20, 30, 180, 330))
        # The heading still needs the font that the page inherited.
        self.assertRegex(page_resources(objects, SECOND_PAGE), rb"/Helv\s+%d\s+0\s+R\b" % FONT)

    def test_text_report_and_page_without_contents(self):
        checked = states(["Yes"], stream=5)
        button = widget(f"/T (a) /FT /Btn /V /Yes /AS /Yes {checked}")
        mark = form_xobject("/BBox [0 0 80 20]", "2 2 10 10 re f")
        self.write(INPUT, form_pdf([4], [[4]], [button, mark]))
        flat, output = self.flatten(INPUT)
        self.assertNotEqual(output.strip(), "")
        self.check_no_fields(OUTPUT)
        self.assertEqual(self.read_json("inspect", OUTPUT)["page_count"], 1)
        self.assertEqual(self.painted(latest_objects(flat), 3), [(5, BOUNDS)])

    def test_flattened_fields_cannot_be_filled_again(self):
        self.fill()
        self.flatten(FILLED, "--json")
        before = self.contents()
        result = self.run_cli(
            "forms", "fill", OUTPUT, "--values", VALUES, "--out", "again.pdf", "--json"
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, INVALID_INPUT, output)
        self.assertIsInstance(json.loads(result.stdout or result.stderr), dict)
        self.assertEqual(self.contents(), before, "a failed command changed its directory")


if __name__ == "__main__":
    unittest.main()
