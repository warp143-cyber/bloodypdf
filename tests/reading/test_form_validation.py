"""End to end tests for forms validate, which checks new field values without writing them.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_forms_refusal import stream
from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path, page

SOURCE = "input form.pdf"
VALUES = "new values.json"

READ_ONLY = 1 << 0
REQUIRED = 1 << 1
RADIO = 1 << 15
COMBO = 1 << 17


def widget(row, entries):
    """Returns a widget on page object 3. Each row has its own place on the page."""
    bottom = 10 + 20 * row
    return (
        "<< /Type /Annot /Subtype /Widget /F 4 /P 3 0 R"
        f" /Rect [10 {bottom} 90 {bottom + 15}] {entries} >>"
    )


def button_states(name):
    """Returns the entries of a button that is off and can be switched to the named state."""
    return f"/AS /Off /AP << /N << /{name} 16 0 R /Off 5 0 R >> >>"


def form_pdf(extra=""):
    """One page with a field for each rule. Omitted required fields already have a value."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /AcroForm <<"
            f" {extra} /Fields [6 0 R 7 0 R 8 0 R 9 0 R 10 0 R 11 0 R 14 0 R]"
            " /DR << /Font << /Helv 4 0 R >> >> /DA (/Helv 12 Tf 0 g) >> >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page("/Annots [6 0 R 7 0 R 8 0 R 9 0 R 10 0 R 12 0 R 13 0 R 15 0 R]"),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            "<< /Type /XObject /Subtype /Form /BBox [0 0 80 15] /Length 0 >>\n"
            "stream\n\nendstream",
            widget(0, "/FT /Tx /T (code) /V (old) /MaxLen 5"),
            widget(1, f"/FT /Tx /T (email) /V (old@example.com) /Ff {REQUIRED}"),
            widget(2, f"/FT /Tx /T (locked) /V (fixed) /Ff {READ_ONLY}"),
            widget(
                3,
                f"/FT /Ch /T (country) /V (no) /Ff {COMBO}"
                " /Opt [[(no) (Norway)] [(se) (Sweden)]]",
            ),
            widget(4, f"/FT /Btn /T (agree) /V /Off {button_states('Yes')}"),
            f"<< /FT /Btn /T (color) /V /Off /Ff {RADIO} /Kids [12 0 R 13 0 R] >>",
            widget(5, f"/Parent 11 0 R {button_states('Red')}"),
            widget(6, f"/Parent 11 0 R {button_states('Blue')}"),
            "<< /T (customer) /Kids [15 0 R] >>",
            widget(7, "/FT /Tx /T (city) /Parent 14 0 R"),
            stream("/Type /XObject /Subtype /Form /BBox [0 0 80 15]", "2 2 10 10 re f"),
        ]
    )


class FormValidationTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        (self.directory / SOURCE).write_bytes(form_pdf())

    def snapshot(self):
        """Maps each file name to its modification time and content."""
        return {
            path.name: (path.stat().st_mtime_ns, path.read_bytes())
            for path in self.directory.iterdir()
        }

    def validate(self, data, *options):
        """Validates the raw values file and checks that neither input changes."""
        (self.directory / VALUES).write_bytes(data)
        before = self.snapshot()
        result = subprocess.run(
            [str(self.cli), "forms", "validate", SOURCE, "--values", VALUES, *options],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(self.snapshot(), before, "the command changed its directory")
        return result

    def accept(self, values):
        result = self.validate(json.dumps(values).encode(), "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout), {"valid": True, "errors": []})

    def check_not_echoed(self, result, values):
        """Checks both streams for each value, as plain text and with JSON escapes."""
        output = (result.stdout + result.stderr).lower()
        for value in filter(None, values):
            self.assertNotIn(value.lower(), output)
            self.assertNotIn(json.dumps(value)[1:-1].lower(), output)

    def refuse(self, values, expected):
        """Checks the code reported for each name. The order of errors is not specified."""
        result = self.validate(json.dumps(values).encode(), "--json")
        self.assertEqual(result.returncode, INVALID_INPUT, result.stdout + result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(set(found), {"valid", "errors"})
        self.assertIs(found["valid"], False)
        self.assertCountEqual(
            found["errors"],
            [{"name": name, "code": code} for name, code in expected.items()],
        )
        self.check_not_echoed(result, values.values())

    def test_widget_field_restrictions(self):
        # Field rules come from the closest named field or its ancestors.
        cases = [
            ("read only", "", "/Ff 1", "/Ff 0", "new", False),
            ("required", "", "/Ff 2", "/Ff 0", "", False),
            ("length", "", "/MaxLen 2", "/MaxLen 8", "new", False),
            ("group flags", "/Ff 1", "", "/Ff 0", "new", False),
            ("group length", "/MaxLen 2", "", "/MaxLen 8", "new", False),
            ("inherited", "/Ff 2 /MaxLen 3", "", "", "new", True),
            ("repeated", "", "/Ff 2 /MaxLen 3", "/Ff 2 /MaxLen 3", "new", True),
            ("named override", "/Ff 1 /MaxLen 2", "/Ff 0 /MaxLen 3", "", "new", True),
        ]
        for label, group, field, child, answer, valid in cases:
            source = build_pdf([
                "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R]"
                " /DR << /Font << /Helv 4 0 R >> >> /DA (/Helv 10 Tf 0 g) >> >>",
                "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                page("/Annots [7 0 R]"),
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                f"<< /T (group) /FT /Tx /Kids [6 0 R] {group} >>",
                f"<< /T (code) /Parent 5 0 R /Kids [7 0 R] /V (ok) {field} >>",
                widget(0, f"/Parent 6 0 R {child}"),
            ])
            (self.directory / SOURCE).write_bytes(source)
            (self.directory / VALUES).write_text(json.dumps({"group.code": answer}), encoding="utf-8")
            for command in ("validate", "fill"):
                with self.subTest(label=label, command=command):
                    output = self.directory / f"{label}.pdf"
                    before = self.snapshot()
                    args = [self.cli, "forms", command, SOURCE, "--values", VALUES]
                    if command == "fill":
                        args.extend(["--out", output.name])
                    result = subprocess.run(
                        [*args, "--json"], cwd=self.directory, timeout=TIMEOUT_SECONDS,
                        capture_output=True, encoding="utf-8",
                    )
                    if valid and command == "fill":
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        report = subprocess.check_output(
                            [self.cli, "forms", "inspect", output.name, "--json"],
                            cwd=self.directory, timeout=TIMEOUT_SECONDS,
                        )
                        self.assertEqual(json.loads(report)["fields"][0]["value"], answer)
                        output.unlink()
                    self.assertEqual(self.snapshot(), before)
                    if valid:
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    else:
                        self.assertEqual(result.returncode, INVALID_INPUT, result.stdout + result.stderr)
                        self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                                         "unsupported PDF, conflicting form field restrictions")

    def test_writer_refusals_during_validation(self):
        for extra, answer, reason in [
            ("", "new@example.com", "form text space"),
            ("/XFA (packet)", "abc", "XFA"),
            ("/SigFlags 1", "abc", "signed documents"),
        ]:
            with self.subTest(reason=reason):
                (self.directory / SOURCE).write_bytes(form_pdf(extra))
                result = self.validate(json.dumps({"email": answer}).encode(), "--json")
                self.assertEqual(result.returncode, INVALID_INPUT, result.stdout)
                self.assertIn(reason, json.loads(result.stdout)["reason"])
                self.check_not_echoed(result, [answer])

    def test_check_fill_preserves_inspection(self):
        for extra, blocked in [("", False), ("/XFA (packet)", True)]:
            (self.directory / SOURCE).write_bytes(form_pdf(extra))
            before = self.snapshot()
            def inspect(*options):
                return json.loads(subprocess.check_output(
                    [self.cli, "forms", "inspect", SOURCE, *options, "--json"],
                    cwd=self.directory, timeout=TIMEOUT_SECONDS,
                ))
            plain = inspect()
            self.assertNotIn("fill_blocker", plain)
            checked = inspect("--check-fill")
            if blocked:
                self.assertIn("XFA", checked.pop("fill_blocker"))
            self.assertEqual(plain, checked)
            self.assertEqual(before, self.snapshot())

    def test_partial_updates_are_valid(self):
        cases = {
            "text": {"code": "new"},
            "text at its length limit": {"code": "abcde"},
            "empty optional text": {"code": ""},
            "required text": {"email": "a@b.co"},
            "combo export value": {"country": "se"},
            "checkbox state": {"agree": "Yes"},
            "state of the first radio button": {"color": "Red"},
            "state of the last radio button": {"color": "Blue"},
            "nested field": {"customer.city": "Oslo"},
            "several fields": {"country": "no", "code": "new", "customer.city": "Oslo"},
        }
        for label, values in cases.items():
            with self.subTest(label):
                self.accept(values)

    def test_each_rule_reports_its_code(self):
        cases = {
            "missing name": ("missing", "zq-value", "unknown_field"),
            "partial name of a nested field": ("city", "zq-value", "unknown_field"),
            "name in another case": ("Code", "zq-1", "unknown_field"),
            "combo": ("country", "zq-value", "invalid_choice"),
            "checkbox": ("agree", "zq-value", "invalid_choice"),
            "radio": ("color", "zq-value", "invalid_choice"),
            "read only": ("locked", "zq-value", "read_only"),
            "empty required text": ("email", "", "required"),
            "one character too long": ("code", "zq-456", "too_long"),
            "CJK text": ("customer.city", "日本", "unsupported_text"),
        }
        for label, (name, value, code) in cases.items():
            with self.subTest(label):
                self.refuse({name: value}, {name: code})

    def test_all_errors_are_reported_without_the_valid_fields(self):
        self.refuse(
            {
                "agree": "Yes",
                "missing": "zq-unknown",
                "code": "zq-too-long",
                "locked": "zq-locked",
                "country": "zq-country",
                "email": "",
                "customer.city": "東京",
            },
            {
                "missing": "unknown_field",
                "code": "too_long",
                "locked": "read_only",
                "country": "invalid_choice",
                "email": "required",
                "customer.city": "unsupported_text",
            },
        )

    def test_text_output_keeps_the_exit_status_and_hides_values(self):
        result = self.validate(b'{"code": "new"}')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        result = self.validate(b'{"country": "zq-value"}')
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, INVALID_INPUT, output)
        self.assertIn("country", output)
        self.check_not_echoed(result, ["zq-value"])

    def test_extra_or_repeated_options_are_refused(self):
        for args in (("--json", "--json"), ("--values", VALUES), ("extra",), ("--json", "extra")):
            with self.subTest(args=args):
                result = self.validate(b'{"code":"new"}', *args)
                self.assertEqual(result.returncode, INVALID_INPUT)
                self.assertNotIn("new", result.stdout + result.stderr)

    def test_malformed_values_are_rejected(self):
        # The same field and value pass when well formed, so only the JSON can be at fault.
        self.accept({"customer.city": "zq-one"})
        cases = {
            "empty file": b"",
            "truncated object": b'{"customer.city": "zq-one"',
            "trailing comma": b'{"customer.city": "zq-one",}',
            "trailing data": b'{"customer.city": "zq-one"} {}',
            "invalid UTF-8": b'{"customer.city": "zq-one\xff"}',
            "empty object": b"{}",
            "array": b'["zq-one"]',
            "string": b'"zq-one"',
            "number value": b'{"customer.city": 1}',
            "null value": b'{"customer.city": null}',
            "array value": b'{"customer.city": ["zq-one"]}',
            "nested object": b'{"customer": {"city": "zq-one"}}',
            "duplicate name": b'{"customer.city": "zq-one", "customer.city": "zq-two"}',
            "duplicate with same value": b'{"customer.city": "zq-one", "customer.city": "zq-one"}',
            "duplicate after decoding": (
                b'{"customer.city": "zq-one", "customer.\\u0063ity": "zq-two"}'
            ),
        }
        for label, data in cases.items():
            for options in ((), ("--json",)):
                with self.subTest(label, options=options):
                    result = self.validate(data, *options)
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, INVALID_INPUT, output)
                    self.assertNotEqual(output.strip(), "")
                    self.check_not_echoed(result, ["zq-one", "zq-two"])
                    if options:
                        # Only field errors have a specified shape and stream.
                        found = json.loads(result.stdout or result.stderr)
                        self.assertIsInstance(found, dict)
                        self.assertIsNot(found.get("valid"), True)


if __name__ == "__main__":
    unittest.main()
