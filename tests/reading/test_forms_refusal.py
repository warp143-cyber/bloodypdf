"""End to end tests that forms fill refuses unsafe work without changing any file.

Tests of refused documents first fill the unmodified form, so that a command which refuses
everything cannot pass them. BLOODYPDF_CLI must name the executable under test. A missing
value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path, page

OUTPUT_FAILURE = 4

SOURCE = "input form.pdf"
VALUES = "new values.json"
OUTPUT = "filled form.pdf"
FILL = ("forms", "fill", SOURCE, "--values", VALUES, "--out", OUTPUT)

READ_ONLY = 1 << 0
REQUIRED = 1 << 1
MULTILINE = 1 << 12
PASSWORD = 1 << 13
COMB = 1 << 24

FIELDS = "/Fields [5 0 R 6 0 R]"
DEFAULT_APPEARANCE = "/DA (/Helv 12 Tf 0 g)"
RESOURCES = "/DR << /Font << /Helv 7 0 R >> >>"
FORM = f"{FIELDS} {DEFAULT_APPEARANCE} {RESOURCES}"
FONT = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
SCRIPT = "<< /S /JavaScript /JS (event.value = 1) >>"

ENTERED = "zq-one"
VALID_VALUES = {"name": ENTERED}


def stream(entries, content):
    return f"<< {entries} /Length {len(content)} >>\nstream\n{content}\nendstream"


def widget(bottom, entries):
    return (
        "<< /Type /Annot /Subtype /Widget /F 4 /P 3 0 R"
        f" /Rect [10 {bottom} 90 {bottom + 20}] {entries} >>"
    )


def form_pdf(*, form=FORM, annotations="5 0 R 6 0 R", name="", city="", font=FONT, extra=()):
    """Builds a form with the text fields name and city.

    The form is object 4, the fields are 5 and 6, and the font is 7. Extra objects start at 9.
    """
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /AcroForm 4 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page(f"/Annots [{annotations}]"),
            f"<< {form} >>",
            widget(10, f"/FT /Tx /T (name) /MaxLen 12 {name}"),
            widget(40, f"/FT /Tx /T (city) /V (Bergen) /AP << /N 8 0 R >> {city}"),
            font,
            stream(
                "/Type /XObject /Subtype /Form /BBox [0 0 80 20]"
                " /Resources << /Font << /Helv 7 0 R >> >>",
                "/Tx BMC q BT /Helv 12 Tf 0 g 2 6 Td (Bergen) Tj ET Q EMC",
            ),
            *extra,
        ]
    )


def signed_pdf(flags=""):
    """Adds a signature field that has a value."""
    return form_pdf(
        form=f"/Fields [5 0 R 6 0 R 9 0 R] {DEFAULT_APPEARANCE} {RESOURCES} {flags}",
        annotations="5 0 R 6 0 R 9 0 R",
        extra=[
            widget(70, "/FT /Sig /T (approval) /V 10 0 R"),
            "<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached"
            " /ByteRange [0 0 0 0] /Contents <00> >>",
        ],
    )


class FormsRefusalTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, source=None, values=VALID_VALUES):
        """Returns a new directory with only the inputs. Values may be raw bytes."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        if not isinstance(values, bytes):
            values = json.dumps(values).encode()
        (directory / SOURCE).write_bytes(form_pdf() if source is None else source)
        (directory / VALUES).write_bytes(values)
        return directory

    def snapshot(self, directory):
        """Maps each path to its kind, modification time and content or link target."""
        found = {}
        for path in directory.rglob("*"):
            status = path.lstat()
            if path.is_symlink():
                content = os.readlink(path)
            elif path.is_dir():
                content = None
            else:
                content = path.read_bytes()
            name = str(path.relative_to(directory))
            found[name] = (status.st_mode, status.st_mtime_ns, content)
        return found

    def run_cli(self, directory, args, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
        return subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def check_not_echoed(self, result, values):
        """Checks both streams for each value, as plain text and with JSON escapes."""
        output = (result.stdout + result.stderr).lower()
        for value in filter(None, values):
            self.assertNotIn(value.lower(), output)
            self.assertNotIn(json.dumps(value)[1:-1].lower(), output)

    def refuse(self, directory, args=FILL, statuses=(INVALID_INPUT,), entered=(ENTERED,)):
        """Checks the status, the diagnostic and that no file appears or changes."""
        before = self.snapshot(directory)
        result = self.run_cli(directory, args)
        output = result.stdout + result.stderr
        self.assertTrue(self.snapshot(directory) == before, "the command changed its directory")
        self.assertIn(result.returncode, statuses, output)
        self.assertNotEqual(output.strip(), "")
        self.check_not_echoed(result, entered)
        return result

    def refuse_both_reports(self, new_directory, args=FILL, **expected):
        """Checks the text and the JSON report, each in its own directory."""
        self.refuse(new_directory(), args, **expected)
        result = self.refuse(new_directory(), (*args, "--json"), **expected)
        report = json.loads(result.stdout or result.stderr)
        self.assertIsInstance(report, dict)
        self.assertNotEqual(report.get("outcome"), "saved")

    def refuse_document(self, source, values=VALID_VALUES):
        self.refuse_both_reports(
            lambda: self.new_directory(source, values),
            statuses=(INVALID_INPUT,),
            entered=tuple(values.values()),
        )

    def accept(self, source=None):
        """Fills the name field and checks the report, the inputs and the other field."""
        directory = self.new_directory(source)
        before = self.snapshot(directory)
        result = self.run_cli(directory, (*FILL, "--json"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

        after = self.snapshot(directory)
        self.assertIn(OUTPUT, after)
        _, _, data = after.pop(OUTPUT)
        self.assertTrue(after == before, "the command changed an input")
        self.assertEqual(
            json.loads(result.stdout),
            {"outcome": "saved", "output": OUTPUT, "bytes": len(data)},
        )
        original = (directory / SOURCE).read_bytes()
        self.assertTrue(data.startswith(original), "the update does not keep the original bytes")
        self.assertGreater(len(data), len(original))

        inspected = self.run_cli(directory, ("forms", "inspect", OUTPUT, "--json"))
        self.assertEqual(inspected.returncode, 0, inspected.stdout + inspected.stderr)
        found = {
            field["name"]: field["value"] for field in json.loads(inspected.stdout)["fields"]
        }
        self.assertEqual(found, {"name": ENTERED, "city": "Bergen"})

    def test_supported_form_is_filled(self):
        self.accept()

    def test_malformed_values_are_refused(self):
        cases = {
            "empty file": b"",
            "truncated object": b'{"name": "zq-one"',
            "trailing data": b'{"name": "zq-one"} {}',
            "invalid UTF-8": b'{"name": "zq-one\xff"}',
            "empty object": b"{}",
            "array": b'["zq-one"]',
            "number value": b'{"name": 1}',
            "null value": b'{"name": null}',
            "duplicate name": b'{"name": "zq-one", "name": "zq-one"}',
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.refuse_both_reports(lambda data=data: self.new_directory(values=data))

    def test_one_invalid_field_prevents_the_whole_fill(self):
        cases = {
            "unknown field": ({}, {"name": ENTERED, "absent": "zq-two"}, "absent", "unknown_field"),
            "too long": ({}, {"city": "zq-two", "name": "zq-34567890123"}, "name", "too_long"),
            "read only": (
                {"city": f"/Ff {READ_ONLY}"},
                {"name": ENTERED, "city": "zq-two"},
                "city",
                "read_only",
            ),
            "required": (
                {"city": f"/Ff {REQUIRED}"},
                {"name": ENTERED, "city": ""},
                "city",
                "required",
            ),
            "CJK text": ({}, {"name": ENTERED, "city": "日本"}, "city", "unsupported_text"),
        }
        for label, (changes, values, name, code) in cases.items():
            with self.subTest(label):
                source = form_pdf(**changes)
                entered = tuple(values.values())
                text = self.refuse(self.new_directory(source, values), entered=entered)
                self.assertIn(name, text.stdout + text.stderr)

                result = self.refuse(
                    self.new_directory(source, values), (*FILL, "--json"), entered=entered
                )
                self.assertEqual(
                    json.loads(result.stdout),
                    {"valid": False, "errors": [{"name": name, "code": code}]},
                )

    def test_unsupported_scripts_are_refused(self):
        self.accept()
        for text in ("Привет", "שלום", "مرحبا", "日本", "🙂"):
            with self.subTest(text=text):
                self.refuse_document(form_pdf(), {"name": text})

    def test_unusable_fonts_are_refused(self):
        self.accept()
        cases = {
            "no default appearance": {"form": f"{FIELDS} {RESOURCES}"},
            "no resources": {"form": f"{FIELDS} {DEFAULT_APPEARANCE}"},
            "name not in the resources": {"form": f"{FIELDS} /DA (/Other 12 Tf 0 g) {RESOURCES}"},
            "missing font object": {
                "form": f"{FIELDS} {DEFAULT_APPEARANCE} /DR << /Font << /Helv 99 0 R >> >>"
            },
            "direct font": {
                "form": f"{FIELDS} {DEFAULT_APPEARANCE} /DR << /Font << /Helv {FONT} >> >>"
            },
            "unknown base font": {"font": FONT.replace("/Helvetica", "/UnknownFace")},
            "composite font": {
                "font": "<< /Type /Font /Subtype /Type0 /BaseFont /Helvetica"
                " /Encoding /Identity-H /DescendantFonts [9 0 R] >>",
                "extra": [
                    "<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Helvetica"
                    " /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>"
                ],
            },
        }
        for label, changes in cases.items():
            with self.subTest(label):
                self.refuse_document(form_pdf(**changes))

    def test_unsupported_text_modes_are_refused(self):
        self.accept()
        for label, flag in {"multiline": MULTILINE, "password": PASSWORD, "comb": COMB}.items():
            with self.subTest(label):
                self.refuse_document(form_pdf(name=f"/Ff {flag}"))

    def test_unsupported_documents_are_refused(self):
        self.accept()
        packet = stream("", "<xdp></xdp>")
        cases = {
            "XFA stream": form_pdf(form=f"{FORM} /XFA 9 0 R", extra=[packet]),
            "XFA array": form_pdf(form=f"{FORM} /XFA [(template) 9 0 R]", extra=[packet]),
            "signed": signed_pdf("/SigFlags 3"),
            "signed without form flags": signed_pdf(),
            "calculation order": form_pdf(
                form=f"{FORM} /CO [6 0 R]", city=f"/AA << /C {SCRIPT} >>"
            ),
            "calculation action": form_pdf(city=f"/AA << /C {SCRIPT} >>"),
            "missing field list": form_pdf(form=f"{DEFAULT_APPEARANCE} {RESOURCES}"),
            "field outside the field list": form_pdf(
                form=f"/Fields [6 0 R] {DEFAULT_APPEARANCE} {RESOURCES}"
            ),
            "repeated field": form_pdf(
                form=f"/Fields [5 0 R 6 0 R 5 0 R] {DEFAULT_APPEARANCE} {RESOURCES}"
            ),
            "not a PDF": b"not a pdf",
        }
        for label, source in cases.items():
            with self.subTest(label):
                self.refuse_document(source)

    def test_stale_appearances_are_refused(self):
        self.accept(form_pdf(form=f"{FORM} /NeedAppearances false"))
        self.refuse_document(form_pdf(form=f"{FORM} /NeedAppearances true"))

    def test_arguments_require_the_exact_order(self):
        values = ("--values", VALUES)
        out = ("--out", OUTPUT)
        cases = {
            "no arguments": (),
            "no values": (SOURCE, *out),
            "no output": (SOURCE, *values),
            "output without a name": (SOURCE, *values, "--out"),
            "output before values": (SOURCE, *out, *values),
            "source last": (*values, *out, SOURCE),
            "JSON flag first": ("--json", SOURCE, *values, *out),
            "JSON flag before output": (SOURCE, *values, "--json", *out),
            "repeated JSON flag": (SOURCE, *values, *out, "--json", "--json"),
            "repeated output": (SOURCE, *values, *out, *out),
            "extra argument": (SOURCE, *values, *out, "extra.pdf"),
            "unsupported flattening": (SOURCE, *values, *out, "--flatten"),
        }
        for label, args in cases.items():
            with self.subTest(label):
                self.refuse(self.new_directory(), ("forms", "fill", *args))

    def test_missing_inputs_are_refused(self):
        cases = {
            "source": ("forms", "fill", "absent", "--values", VALUES, "--out", OUTPUT),
            "values": ("forms", "fill", SOURCE, "--values", "absent", "--out", OUTPUT),
        }
        for label, args in cases.items():
            with self.subTest(label):
                self.refuse_both_reports(self.new_directory, args)

    def refuse_output(self, name, prepare=None):
        """Checks that the named output is refused after the directory is prepared."""

        def new_directory():
            directory = self.new_directory()
            if prepare is not None:
                prepare(directory)
            return directory

        self.refuse_both_reports(new_directory, (*FILL[:-1], name), statuses=(OUTPUT_FAILURE,))

    def test_existing_outputs_are_refused(self):
        cases = {
            "other file": lambda directory: (directory / OUTPUT).write_bytes(b"keep me"),
            "empty file": lambda directory: (directory / OUTPUT).write_bytes(b""),
            "directory": lambda directory: (directory / OUTPUT).mkdir(),
        }
        for label, prepare in cases.items():
            with self.subTest(label):
                self.refuse_output(OUTPUT, prepare)

    def test_inputs_are_refused_as_outputs(self):
        for name in (SOURCE, VALUES, os.path.join(".", SOURCE)):
            with self.subTest(name=name):
                self.refuse_output(name)

    def test_output_in_a_missing_directory_is_refused(self):
        self.refuse_output(os.path.join("absent", OUTPUT))

    @unittest.skipUnless(os.name == "posix", "needs symbolic links")
    def test_symbolic_links_are_refused_as_outputs(self):
        for target in (SOURCE, VALUES, "absent"):
            with self.subTest(target=target):
                self.refuse_output(
                    OUTPUT, lambda directory, target=target: (directory / OUTPUT).symlink_to(target)
                )

    @unittest.skipUnless(os.name == "posix", "needs POSIX file redirection")
    def test_reports_are_refused_when_they_would_change_an_input(self):
        # Appending is required, because truncation would destroy the input before the CLI starts.
        cases = {
            "saved": (VALID_VALUES, FILL, ("stdout",)),
            "saved JSON": (VALID_VALUES, (*FILL, "--json"), ("stdout",)),
            "saved with both streams": (VALID_VALUES, FILL, ("stdout", "stderr")),
            "invalid field": ({"absent": ENTERED}, (*FILL, "--json"), ("stdout", "stderr")),
            "bad usage": (VALID_VALUES, (*FILL, "--unknown"), ("stderr",)),
        }
        for label, (values, args, streams) in cases.items():
            for target in (SOURCE, VALUES):
                with self.subTest(label, target=target):
                    directory = self.new_directory(values=values)
                    before = self.snapshot(directory)
                    with (directory / target).open("ab") as report:
                        result = self.run_cli(directory, args, **dict.fromkeys(streams, report))
                    self.assertTrue(self.snapshot(directory) == before, "a file changed")
                    self.assertEqual(
                        result.returncode, OUTPUT_FAILURE, (result.stdout, result.stderr)
                    )


if __name__ == "__main__":
    unittest.main()
