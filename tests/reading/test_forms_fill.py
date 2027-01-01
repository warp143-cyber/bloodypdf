"""End to end tests for forms fill, which saves field values as an incremental update.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_form_inventory import (
    APPEARANCE,
    COMBO,
    INVALID_INPUT,
    LINK,
    RADIO,
    READ_ONLY,
    references,
    widget,
)
from test_forms_refusal import stream
from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path, page

UNSAFE_OUTPUT = 4

INPUT = "input form.pdf"
VALUES = "new values.json"
OUTPUT = "filled form.pdf"

# Object numbers in the fixture.
FORM = 4
NAME = 7
COUNTRY = 9
SIZE = 10
AGREE = 11
COLOR, RED, BLUE = 12, 13, 14
NOTE, NOTE_WIDGET = 17, 18
CODE = 19
OBJECT_COUNT = 20

ROOTS = (6, COUNTRY, SIZE, AGREE, COLOR, NOTE, CODE)
HELVETICA = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"

ORIGINAL = {
    "person.name": "Old",
    "person.city": "Oslo",
    "country": "no",
    "size": "small",
    "agree": None,
    "color": "blue",
    "note": "before",
    "code": "fixed",
}
ACCENTED = "Åse (Ny) \\ é"

OBJECT = re.compile(rb"(?<!\d)(\d+) 0 obj\b(.*?)\bendobj", re.DOTALL)
NORMAL_APPEARANCE = re.compile(rb"/AP\s*<<\s*/N\s+(\d+)\s+0\s+R")
SHOWN_TEXT = re.compile(
    rb"\(((?:\\.|[^\\()])*)\)\s*Tj|<([0-9A-Fa-f\s]*)>\s*Tj",
    re.DOTALL,
)


def fixture(roots=ROOTS, font=HELVETICA, form_entries="", name_entries="", catalog_entries=""):
    """One page with nested, combined and separate fields and an unrelated link."""

    def row(number, entries):
        bottom = 10 + 22 * number
        return widget(f"/F 4 /P 3 0 R {entries}", f"/Rect [10 {bottom} 150 {bottom + 20}]")

    annotations = [NAME, 8, COUNTRY, SIZE, AGREE, RED, BLUE, 15, NOTE_WIDGET, CODE]
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R /AcroForm {FORM} 0 R {catalog_entries} >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        page(f"/Annots [{references(annotations)}]").replace("200 200", "200 300"),
        f"<< /Fields [{references(roots)}] /DR << /Font << /Helv 5 0 R >> >>"
        f" /DA (/Helv 12 Tf 0 g) {form_entries} >>",
        font,
        f"<< /T (person) /FT /Tx /Kids [{NAME} 0 R 8 0 R] >>",
        row(0, f"/Parent 6 0 R /T (name) /V (Old) {name_entries}"),
        row(1, "/Parent 6 0 R /T (city) /V (Oslo) /MaxLen 10"),
        row(2, f"/T (country) /FT /Ch /Ff {COMBO} /V (no)"
               " /Opt [[(no) (Norway)] [(se) (Sweden)]]"),
        row(3, "/T (size) /FT /Ch /V (small) /Opt [(small) (large)]"),
        row(4, "/T (agree) /FT /Btn /AS /Off /AP << /N << /Yes 20 0 R /Off 16 0 R >> >>"),
        f"<< /T (color) /FT /Btn /Ff {RADIO} /V /blue /Kids [{RED} 0 R {BLUE} 0 R] >>",
        row(5, f"/Parent {COLOR} 0 R /AS /Off /AP << /N << /red 20 0 R /Off 16 0 R >> >>"),
        row(6, f"/Parent {COLOR} 0 R /AS /blue /AP << /N << /blue 20 0 R /Off 16 0 R >> >>"),
        LINK,
        APPEARANCE,
        f"<< /T (note) /FT /Tx /V (before) /Kids [{NOTE_WIDGET} 0 R] >>",
        row(7, f"/Parent {NOTE} 0 R"),
        row(8, f"/T (code) /FT /Tx /Ff {READ_ONLY} /V (fixed)"),
        stream("/Type /XObject /Subtype /Form /BBox [0 0 80 20]", "2 2 10 10 re f"),
    ]
    if len(objects) != OBJECT_COUNT:
        raise ValueError("the fixture does not match its object numbers")
    return build_pdf(objects)


def appended_objects(before, after):
    """Maps object numbers to the bodies written after the original bytes."""
    return {int(number): body for number, body in OBJECT.findall(after[len(before) :])}


def unescape(literal):
    """Decodes the octal and single character escapes of a printable literal string."""

    def decode(match):
        escape = match.group(1)
        return bytes([int(escape, 8)]) if escape.isdigit() else escape

    return re.sub(rb"\\([0-7]{1,3}|.)", decode, literal, flags=re.DOTALL)


def shown_text(stream):
    """Returns the WinAnsi text that an uncompressed appearance shows with Tj."""
    parts = [
        bytes.fromhex(match.group(2).decode("ascii"))
        if match.group(1) is None
        else unescape(match.group(1))
        for match in SHOWN_TEXT.finditer(stream)
    ]
    return b"".join(parts).decode("cp1252")


class FormsFillTest(unittest.TestCase):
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

    def read_json(self, *args):
        result = self.run_cli(*args, "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def field_values(self, name):
        """Reopens a file with forms inspect. Widgets of one field must agree."""
        found = {}
        for field in self.read_json("forms", "inspect", name)["fields"]:
            value = found.setdefault(field["name"], field["value"])
            self.assertEqual(field["value"], value, field["name"])
        return found

    def fill(self, data, values, source=INPUT, output=OUTPUT):
        """Fills a new file and returns its bytes and the objects added by the update."""
        self.write(source, data)
        self.write_values(values)
        before = self.contents()
        report = self.read_json("forms", "fill", source, "--values", VALUES, "--out", output)

        after = self.contents()
        filled = after.pop(output)
        self.assertEqual(after, before, "the command changed another file")
        self.assertEqual(list(report), ["outcome", "output", "bytes"])
        self.assertEqual(report["outcome"], "saved")
        # Joining also accepts an absolute path in the report.
        self.assertEqual(
            (self.directory / report["output"]).resolve(), (self.directory / output).resolve()
        )
        self.assertEqual(report["bytes"], len(filled))
        self.assertTrue(filled.startswith(data), "the original bytes were not kept")
        return filled, appended_objects(data, filled)

    def refuse(self, statuses, *args, private=(), issue=None):
        """Checks a failed call, which must leave no file and repeat no entered text."""
        before = self.contents()
        for arguments in (args, (*args, "--json")):
            result = self.run_cli(*arguments)
            output = result.stdout + result.stderr
            self.assertIn(result.returncode, statuses, output)
            self.assertNotEqual(output.strip(), "")
            for text in private:
                self.assertNotIn(text, output)
            self.assertEqual(self.contents(), before, "a failed command changed its directory")
            if issue and arguments == args:
                name, code = issue
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr.splitlines(), ["Values are not valid", f"{code}  {name}"])
        error = json.loads(result.stdout or result.stderr)
        self.assertIsInstance(error, dict)
        self.assertNotEqual(error.get("outcome"), "saved")
        if issue:
            name, code = issue
            self.assertEqual(result.stderr, "")
            self.assertEqual(error, {"valid": False, "errors": [{"name": name, "code": code}]})

    def refuse_fill(self, statuses, output=OUTPUT, private=(), issue=None):
        self.refuse(
            statuses, "forms", "fill", INPUT, "--values", VALUES, "--out", output,
            private=private, issue=issue,
        )

    def check_appearance(self, objects, number, text, previous_max=OBJECT_COUNT):
        """Checks that a widget uses a newly added stream that shows the given text."""
        self.assertIn(number, objects)
        reference = NORMAL_APPEARANCE.search(objects[number])
        self.assertIsNotNone(reference, objects[number])
        stream = int(reference.group(1))
        self.assertGreater(stream, previous_max, "the appearance is not a new object")
        self.assertIn(stream, objects)
        self.assertRegex(objects[stream], rb"/Subtype\s*/Form\b")
        self.assertRegex(objects[stream], rb"\bstream\r?\n")
        self.assertEqual(shown_text(objects[stream]), text)

    def check_state(self, objects, number, state):
        self.assertIn(number, objects)
        self.assertRegex(objects[number], rb"/AS\s*/%s\b" % state.encode("ascii"))

    def single_line(self, foreground="0 g", background="1", flags=2):
        """One text widget. The field inherits its text color from the form."""
        return build_pdf([
            "<< /Type /Catalog /Pages 2 0 R /AcroForm 4 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page("/Annots [6 0 R]"),
            f"<< /Fields [6 0 R] /DA (/Helv 12 Tf {foreground}) /DR << /Font << /Helv 5 0 R >> >> >>",
            HELVETICA,
            widget(f"/T (name) /FT /Tx /Ff {flags} /F 4 /P 3 0 R /MK << /BG [{background}] >>",
                   "/Rect [10 10 140 30]"),
        ])

    def refused_answer(self, answer, expected):
        (self.directory / OUTPUT).unlink(missing_ok=True)
        self.write_values({"name": answer})
        before = self.contents()
        for verb, options in (("validate", ()), ("fill", ("--out", OUTPUT))):
            with self.subTest(verb=verb):
                result = self.run_cli("forms", verb, INPUT, "--values", VALUES, *options, "--json")
                self.assertEqual(result.returncode, INVALID_INPUT, result.stdout + result.stderr)
                error = json.loads(result.stdout or result.stderr)
                if expected == "required":
                    self.assertEqual(error["errors"], [{"name": "name", "code": "required"}])
                else:
                    self.assertEqual(error["reason"], expected)
                self.assertEqual(self.contents(), before)

    def test_required_text_needs_visible_characters(self):
        self.write(INPUT, self.single_line())
        for blank in ("", "  ", "\u00a0", " \u00a0 "):
            with self.subTest(blank=blank):
                self.refused_answer(blank, "required")
        self.fill(self.single_line(), {"name": " Ada Lovelace "}, output="valid.pdf")
        self.assertEqual(self.field_values("valid.pdf")["name"], " Ada Lovelace ")
        self.fill(self.single_line(flags=0), {"name": ""}, output="cleared.pdf")
        self.assertEqual(self.field_values("cleared.pdf")["name"], "")

    def test_fill_refuses_indistinguishable_text_colors(self):
        import pymupdf

        for foreground, background in (("1 g", "1"), ("1 1 1 rg", "1"), ("0 g", "0 0 0"),
                                       ("0.3 0.4 0.5 rg", "0.3 0.4 0.5"), ("0 0 0 1 k", "0"),
                                       ("0.999 g", "1")):
            with self.subTest(foreground=foreground, background=background):
                self.write(INPUT, self.single_line(foreground, background))
                self.refused_answer("Bergen", "unsupported PDF, form text indistinguishable from its background")
        for index, (foreground, background) in enumerate((("0 g", "1"), ("1 g", "0"), ("0 0 1 rg", "1"))):
            output = f"good-{index}.pdf"
            self.fill(self.single_line(foreground, background), {"name": "Bergen"}, output=output)
            self.assertEqual(self.field_values(output)["name"], "Bergen")
            with pymupdf.open(self.directory / output) as pdf:
                pix = pdf[0].get_pixmap(clip=pymupdf.Rect(12, 171, 60, 189), colorspace=pymupdf.csGRAY)
                self.assertGreater(max(pix.samples) - min(pix.samples), 100)

    def test_every_supported_kind_is_filled_and_reopened(self):
        values = {
            "person.name": ACCENTED,
            "country": "se",
            "size": "large",
            "agree": "Yes",
            "color": "red",
            "note": "after",
        }
        data = fixture()
        self.write(INPUT, data)
        self.assertEqual(self.field_values(INPUT), ORIGINAL)

        _, objects = self.fill(data, values)
        self.assertEqual(self.field_values(OUTPUT), {**ORIGINAL, **values})
        self.check_appearance(objects, NAME, ACCENTED)
        # The value is the export text, but the page shows the label.
        self.check_appearance(objects, COUNTRY, "Sweden")
        self.check_appearance(objects, NOTE_WIDGET, "after")
        self.assertIn(NOTE, objects, "the value of a separate parent was not updated")
        self.check_state(objects, AGREE, "Yes")
        self.check_state(objects, RED, "red")
        self.check_state(objects, BLUE, "Off")

    def test_omitted_fields_and_other_annotations_are_untouched(self):
        data = fixture()
        filled, objects = self.fill(data, {"person.name": "New"})
        rewritten = {number for number in objects if number <= OBJECT_COUNT}
        self.assertIn(NAME, rewritten)
        self.assertLessEqual(rewritten, {NAME, FORM})
        self.assertEqual(self.field_values(OUTPUT), {**ORIGINAL, "person.name": "New"})

        before = self.read_json("annotations", INPUT)["annotations"]
        after = self.read_json("annotations", OUTPUT)["annotations"]
        self.assertEqual([row["subtype"] for row in before].count("Link"), 1)
        for row in before:
            if row["name"] == "person.name":
                row["value"] = "New"
        self.assertEqual(after, before)

        # The update must point back to the original cross-reference table.
        original_xref = int(re.findall(rb"startxref\s+(\d+)", data)[-1])
        previous = re.findall(rb"/Prev\s+(\d+)", filled[len(data) :])
        self.assertEqual([int(offset) for offset in previous], [original_xref])

    def test_repeated_fill_without_form_resources(self):
        data = build_pdf([
            "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] >> >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page("/Annots [4 0 R]"),
            widget("/T (name) /FT /Tx /DA (/Helv 11 Tf 1 0 0 rg) /AP << /N 5 0 R >>"),
            "<< /Type /XObject /Subtype /Form /BBox [0 0 80 20] /Length 0 "
            "/Resources << /Font << /Helv 6 0 R >> >> >>\nstream\n\nendstream",
            HELVETICA,
        ])
        filled, _ = self.fill(data, {"name": "André"})
        _, objects = self.fill(filled, {"name": "Renée"}, source=OUTPUT, output="again.pdf")
        self.check_appearance(objects, 4, "Renée", previous_max=7)
        self.assertIn(b"1 0 0 rg", objects[int(NORMAL_APPEARANCE.search(objects[4])[1])])

    def test_second_edit_extends_the_first(self):
        first, _ = self.fill(fixture(), {"person.name": "One", "agree": "Yes"})
        second, objects = self.fill(
            first,
            {"person.name": "Two", "agree": "Off", "country": "se"},
            source=OUTPUT,
            output="second.pdf",
        )
        self.assertGreater(len(second), len(first))
        self.check_appearance(objects, NAME, "Two")
        self.check_state(objects, AGREE, "Off")
        found = self.field_values("second.pdf")
        # Reports of a cleared box may give either no value or the Off state.
        self.assertIn(found.pop("agree"), (None, "Off"))
        expected = {**ORIGINAL, "person.name": "Two", "country": "se"}
        del expected["agree"]
        self.assertEqual(found, expected)

    def test_text_report_succeeds(self):
        self.write(INPUT, fixture())
        self.write_values({"person.name": "New"})
        result = self.run_cli("forms", "fill", INPUT, "--values", VALUES, "--out", OUTPUT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotEqual(result.stdout.strip(), "")
        self.assertEqual(self.field_values(OUTPUT)["person.name"], "New")

    def test_one_invalid_value_rejects_the_whole_change_set(self):
        cases = {
            "unknown field": ("missing", "private-7", "unknown_field"),
            "parent of other fields": ("person", "private-7", "unknown_field"),
            "read only field": ("code", "private-7", "read_only"),
            "text beyond its limit": ("person.city", "private-7-too-long", "too_long"),
            "line break": ("note", "private-7\nprivate-8", "unsupported_text"),
            "text outside the font": ("note", "private-7 日本", "unsupported_text"),
            "unknown combo choice": ("country", "private-7", "invalid_choice"),
            "unknown list choice": ("size", "private-7", "invalid_choice"),
            "unknown checkbox state": ("agree", "private-7", "invalid_choice"),
            "unknown radio state": ("color", "private-7", "invalid_choice"),
        }
        self.write(INPUT, fixture())
        for label, (name, value, code) in cases.items():
            with self.subTest(label):
                self.write_values({"person.name": "hidden-9", name: value})
                self.refuse_fill(
                    [INVALID_INPUT], private=["private-7", "hidden-9"], issue=(name, code)
                )
        # The same change on its own must save.
        self.fill(fixture(), {"person.name": "hidden-9"})
        self.assertEqual(self.field_values(OUTPUT), {**ORIGINAL, "person.name": "hidden-9"})

    def test_malformed_values_are_rejected(self):
        cases = {
            "empty file": b"",
            "broken JSON": b'{"person.name": "private-7"',
            "array": b'["private-7"]',
            "number as a value": b'{"note": "private-7", "person.name": 7}',
            "nested object": b'{"person": {"name": "private-7"}}',
            "invalid UTF-8": b'{"person.name": "private-7\xff"}',
        }
        self.write(INPUT, fixture())
        for label, data in cases.items():
            with self.subTest(label):
                self.write(VALUES, data)
                self.refuse_fill([INVALID_INPUT], private=["private-7"])

    def test_unsafe_documents_are_refused(self):
        script = "<< /S /JavaScript /JS (0) >>"
        signature = "<< /Type /Sig /Filter /Adobe.PPKLite /ByteRange [0 0 0 0] /Contents <00> >>"
        cases = {
            "signature flags": fixture(form_entries="/SigFlags 3"),
            "certification": fixture(catalog_entries=f"/Perms << /DocMDP {signature} >>"),
            "XFA": fixture(form_entries="/XFA (data)"),
            "calculation order": fixture(form_entries=f"/CO [{NAME} 0 R]"),
            "calculation action": fixture(name_entries=f"/AA << /C {script} >>"),
            "widget outside the form": fixture(roots=ROOTS[1:]),
            "field listed twice": fixture(roots=(*ROOTS, NOTE)),
            "unsupported font": fixture(
                font="<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1 1]"
                " /FontMatrix [1 0 0 1 0 0] /CharProcs << >> /Encoding << /Differences [] >>"
                " /FirstChar 0 /LastChar 0 /Widths [0] >>"
            ),
        }
        self.write_values({"person.name": "private-7"})
        for label, data in cases.items():
            with self.subTest(label):
                self.write(INPUT, data)
                self.refuse_fill([INVALID_INPUT], private=["private-7"])

    def test_existing_and_unreachable_outputs_are_refused(self):
        self.write(INPUT, fixture())
        self.write_values({"person.name": "private-7"})
        self.write("existing.pdf", b"keep me")
        for output in ("existing.pdf", INPUT, VALUES, "missing/new.pdf"):
            with self.subTest(output=output):
                self.refuse_fill([UNSAFE_OUTPUT], output=output, private=["private-7"])

    def test_arguments_need_the_documented_order(self):
        self.write(INPUT, fixture())
        self.write_values({"person.name": "New"})
        shapes = (
            [],
            [INPUT],
            [INPUT, "--values", VALUES],
            [INPUT, "--out", OUTPUT],
            [INPUT, "--out", OUTPUT, "--values", VALUES],
            ["--values", VALUES, "--out", OUTPUT, INPUT],
            [INPUT, "--values", VALUES, "--out", OUTPUT, "--flatten"],
        )
        for shape in shapes:
            with self.subTest(args=shape):
                self.refuse([INVALID_INPUT], "forms", "fill", *shape)

    def test_unusable_inputs_are_rejected(self):
        self.write(INPUT, b"not a pdf")
        self.write_values({"person.name": "private-7"})
        self.refuse_fill([INVALID_INPUT], private=["private-7"])
        self.write(INPUT, fixture())
        for source, values in (("missing.pdf", VALUES), (INPUT, "missing.json")):
            with self.subTest(source=source, values=values):
                self.refuse(
                    [INVALID_INPUT],
                    "forms", "fill", source, "--values", values, "--out", OUTPUT,
                )


if __name__ == "__main__":
    unittest.main()
