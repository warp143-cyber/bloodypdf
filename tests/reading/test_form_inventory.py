"""End to end tests for the read-only command forms inspect.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path, page, plain_pdf, utf16

INVALID_INPUT = 3

FIELD_KEYS = [
    "page",
    "name",
    "kind",
    "value",
    "bounds",
    "choices",
    "read_only",
    "required",
    "max_length",
]

READ_ONLY = 1 << 0
REQUIRED = 1 << 1
MULTILINE = 1 << 12
RADIO = 1 << 15
PUSH_BUTTON = 1 << 16
COMBO = 1 << 17

BOUNDS = [10, 20, 90, 40]
RECT = "/Rect [10 20 90 40]"
APPEARANCE = (
    "<< /Type /XObject /Subtype /Form /BBox [0 0 80 20] /Length 0 >>\nstream\n\nendstream"
)
LINK = "<< /Type /Annot /Subtype /Link /Rect [0 0 5 5] /Border [0 0 0] >>"


def widget(entries, rect=RECT):
    return f"<< /Type /Annot /Subtype /Widget {rect} {entries} >>"


def states(names, stream):
    """Returns an appearance entry whose normal states all use the given stream object."""
    normal = " ".join(f"/{name} {stream} 0 R" for name in names)
    return f"/AP << /N << {normal} >> >>"


def references(numbers):
    return " ".join(f"{number} 0 R" for number in numbers)


def form_pdf(roots, annotations, objects):
    """Builds a form with one page per list of annotation numbers.

    Pages start at object 3 and the given objects follow the last page. Roots are the
    object numbers of the top level fields.
    """
    count = len(annotations)
    return build_pdf(
        [
            f"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [{references(roots)}] >> >>",
            f"<< /Type /Pages /Kids [{references(range(3, 3 + count))}] /Count {count} >>",
            *(page(f"/Annots [{references(numbers)}]") for numbers in annotations),
            *objects,
        ]
    )


def single_field_pdf(entries, rect=RECT):
    """One field named a as object 4 and an appearance stream as object 5."""
    return form_pdf([4], [[4]], [widget(f"/T (a) {entries}", rect), APPEARANCE])


def record(**changes):
    """Returns the record of an empty optional text field with the given changes."""
    expected = {
        "page": 1,
        "name": "a",
        "kind": "text",
        "value": None,
        "bounds": BOUNDS,
        "choices": [],
        "read_only": False,
        "required": False,
        "max_length": None,
    }
    unknown = changes.keys() - expected.keys()
    if unknown:
        raise ValueError(f"unknown record keys {sorted(unknown)}")
    return {**expected, **changes}


def choice(value, label=None):
    return {"value": value, "label": value if label is None else label}


class FormInventoryTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, data, name="input form.pdf"):
        (self.directory / name).write_bytes(data)
        return name

    def contents(self):
        return {path.name: path.read_bytes() for path in self.directory.iterdir()}

    def inspect(self, *args):
        """Runs forms inspect and checks that it leaves its directory alone."""
        before = self.contents()
        result = subprocess.run(
            [str(self.cli), "forms", "inspect", *args],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(self.contents(), before, "the command changed its directory")
        return result

    def fields(self, data):
        result = self.inspect(self.write(data), "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(list(report), ["fields"])
        for field in report["fields"]:
            self.assertEqual(list(field), FIELD_KEYS)
        return report["fields"]

    def fail_with(self, status, *args, reason=None):
        """Checks the exit status and that no inventory is reported with a failure."""
        result = self.inspect(*args)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, status, output)
        self.assertNotEqual(output.strip(), "")
        if "--json" in args:
            error = json.loads(result.stdout or result.stderr)
            self.assertIsInstance(error, dict)
            self.assertNotIn("fields", error)
            self.assertIsNotNone(reason)
            self.assertEqual(error["outcome"], "invalid_input")
            self.assertEqual(error["reason"], reason)

    def reject(self, data, reason):
        name = self.write(data)
        self.fail_with(INVALID_INPUT, name)
        self.fail_with(INVALID_INPUT, name, "--json", reason=reason)

    def test_field_types(self):
        yes = states(["Off", "Yes"], stream=5)
        cases = {
            "empty text": ("/FT /Tx", {}),
            "text": ("/FT /Tx /V (Oslo) /MaxLen 12", {"value": "Oslo", "max_length": 12}),
            "unicode text": (f"/FT /Tx /V {utf16('Øvre 日本')}", {"value": "Øvre 日本"}),
            "checked box": (
                f"/FT /Btn /V /Yes /AS /Yes {yes}",
                {"kind": "checkbox", "value": "Yes", "choices": [choice("Yes")]},
            ),
            "box without a value": (
                f"/FT /Btn /AS /Off {yes}",
                {"kind": "checkbox", "choices": [choice("Yes")]},
            ),
            "radio": (
                f"/FT /Btn /Ff {RADIO} /V /Yes /AS /Yes {yes}",
                {"kind": "radio", "value": "Yes", "choices": [choice("Yes")]},
            ),
            "push button": (f"/FT /Btn /Ff {PUSH_BUTTON}", {"kind": "button"}),
            "combo": (
                f"/FT /Ch /Ff {COMBO} /Opt [(x) (y)] /V (y)",
                {"kind": "combo", "value": "y", "choices": [choice("x"), choice("y")]},
            ),
            "list": (
                "/FT /Ch /Opt [(x) (y)]",
                {"kind": "list", "choices": [choice("x"), choice("y")]},
            ),
            "unsigned signature": ("/FT /Sig", {"kind": "signature"}),
            "unrecognized type": ("/FT /Other", {"kind": "unknown"}),
            "missing type": ("", {"kind": "unknown"}),
        }
        for label, (entries, changes) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.fields(single_field_pdf(entries)), [record(**changes)])

    def test_field_flags(self):
        cases = {
            0: {},
            READ_ONLY: {"read_only": True},
            REQUIRED: {"required": True},
            READ_ONLY | REQUIRED: {"read_only": True, "required": True},
            MULTILINE: {},
        }
        for flags, changes in cases.items():
            with self.subTest(flags=flags):
                found = self.fields(single_field_pdf(f"/FT /Tx /Ff {flags}"))
                self.assertEqual(found, [record(**changes)])

    def test_bounds_keep_fractions_and_negative_numbers(self):
        for bounds in ([10.5, 20.25, 90.75, 40.5], [-10, -20, 30, 40]):
            with self.subTest(bounds=bounds):
                rect = f"/Rect [{' '.join(map(str, bounds))}]"
                found = self.fields(single_field_pdf("/FT /Tx", rect))
                self.assertEqual(found, [record(bounds=bounds)])

    def test_options_keep_export_and_display_text(self):
        options = f"/Opt [[(no) (Norway)] (se) [(jp) {utf16('日本')}]]"
        expected = [choice("no", "Norway"), choice("se"), choice("jp", "日本")]
        for kind, flags in (("combo", COMBO), ("list", 0)):
            with self.subTest(kind):
                found = self.fields(single_field_pdf(f"/FT /Ch /Ff {flags} {options} /V (no)"))
                self.assertEqual(found, [record(kind=kind, value="no", choices=expected)])

    def test_names_and_entries_are_inherited(self):
        flags = READ_ONLY | REQUIRED
        found = self.fields(
            form_pdf(
                [4],
                [[6, 7, 8]],
                [
                    f"<< /T (person) /FT /Tx /Ff {flags} /MaxLen 20 /V (shared)"
                    " /Kids [5 0 R 8 0 R] >>",
                    f"<< /T {utf16('Adresse é')} /Parent 4 0 R /Kids [6 0 R 7 0 R] >>",
                    widget("/T (street) /Parent 5 0 R"),
                    widget("/T (city) /Parent 5 0 R /Ff 0 /MaxLen 5 /V (Oslo)"),
                    widget("/Parent 4 0 R"),
                ],
            )
        )
        inherited = record(value="shared", read_only=True, required=True, max_length=20)
        self.assertEqual(
            found,
            [
                {**inherited, "name": "person.Adresse é.street"},
                record(name="person.Adresse é.city", value="Oslo", max_length=5),
                {**inherited, "name": "person"},
            ],
        )

    def test_records_follow_page_and_annotation_order(self):
        # Neither the object numbers nor the form's own field order match the page order.
        found = self.fields(
            form_pdf(
                [5, 6, 7, 8],
                [[8, 9, 6], [7, 5]],
                [*(widget(f"/FT /Tx /T ({name})") for name in "abcd"), LINK],
            )
        )
        self.assertEqual(
            found,
            [
                record(page=1, name="d"),
                record(page=1, name="b"),
                record(page=2, name="c"),
                record(page=2, name="a"),
            ],
        )

    def test_each_radio_widget_reports_its_own_state(self):
        found = self.fields(
            form_pdf(
                [4],
                [[5, 6]],
                [
                    f"<< /T (color) /FT /Btn /Ff {RADIO} /V /blue /Kids [5 0 R 6 0 R] >>",
                    widget(f"/Parent 4 0 R /AS /Off {states(['red', 'Off'], stream=7)}"),
                    widget(
                        f"/Parent 4 0 R /AS /blue {states(['blue', 'Off'], stream=7)}",
                        rect="/Rect [10 60 90 80]",
                    ),
                    APPEARANCE,
                ],
            )
        )
        radio = record(name="color", kind="radio", value="blue")
        self.assertEqual(
            found,
            [
                {**radio, "choices": [choice("red")]},
                {**radio, "choices": [choice("blue")], "bounds": [10, 60, 90, 80]},
            ],
        )

    def test_escaped_button_states_are_decoded(self):
        data = form_pdf(
            [4], [[4]],
            [widget(f"/FT /Btn /T (choice) /V /A#20B {states(['A#20B', 'Off'], stream=5)}"), APPEARANCE],
        )
        found = self.fields(data)
        self.assertEqual(found[0]["choices"], [choice("A B")])
        self.assertEqual(found[0]["value"], "A B")

    def test_documents_without_widgets_have_no_fields(self):
        cases = {
            "no form": plain_pdf(),
            "empty form": form_pdf([], [[]], []),
            "only a link": form_pdf([], [[4]], [LINK]),
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.assertEqual(self.fields(data), [])

    def test_text_report_succeeds(self):
        result = self.inspect(self.write(single_field_pdf("/FT /Tx /V (Oslo)")))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotEqual(result.stdout.strip(), "")

    def test_parent_cycles_are_rejected(self):
        cases = {
            "own parent": single_field_pdf("/FT /Tx /Parent 4 0 R"),
            "two parents": form_pdf(
                [5],
                [[4]],
                [
                    widget("/FT /Tx /T (a) /Parent 5 0 R"),
                    "<< /T (b) /Parent 6 0 R /Kids [4 0 R 6 0 R] >>",
                    "<< /T (c) /Parent 5 0 R /Kids [5 0 R] >>",
                ],
            ),
        }
        for label, data in cases.items():
            with self.subTest(label):
                obj = 4 if label == "own parent" else 5
                self.reject(data, f"reference cycle detected at object {obj}")

    def test_broken_rectangles_are_rejected(self):
        cases = {
            "missing": "",
            "not an array": "/Rect 7",
            "empty": "/Rect []",
            "too short": "/Rect [10 20 90]",
            "too long": "/Rect [10 20 90 40 50]",
            "not a number": "/Rect [10 20 (90) 40]",
        }
        for label, rect in cases.items():
            with self.subTest(label):
                message = {
                    "missing": "a widget has no Rect",
                    "not an array": "a widget Rect is not an array",
                    "not a number": "a widget Rect contains a value that is not a number",
                }.get(label, "a widget Rect does not have four numbers")
                self.reject(single_field_pdf("/FT /Tx", rect), f"invalid page tree: {message}")

    def test_malformed_usage_and_missing_file_are_input_errors(self):
        name = self.write(single_field_pdf("/FT /Tx"))
        self.fail_with(INVALID_INPUT)
        self.fail_with(INVALID_INPUT, name, "--unknown")
        self.fail_with(INVALID_INPUT, "missing.pdf")
        self.fail_with(INVALID_INPUT, "missing.pdf", "--json", reason="unreadable_input")
        self.reject(b"not a pdf", "invalid PDF header")


if __name__ == "__main__":
    unittest.main()
