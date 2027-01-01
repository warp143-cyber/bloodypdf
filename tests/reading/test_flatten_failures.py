"""End to end tests that forms flatten refuses unsafe work without changing any file.

Tests of refused documents first flatten the unmodified form, so that a command which refuses
everything cannot pass them. BLOODYPDF_CLI must name the executable under test. A missing
value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_forms_refusal import FONT, OUTPUT_FAILURE, stream, widget
from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path, page, plain_pdf

SOURCE = "input form.pdf"
OUTPUT = "flat form.pdf"
FLATTEN = ("forms", "flatten", SOURCE, "--out", OUTPUT)

FIELDS = "/Fields [5 0 R 6 0 R]"
ANNOTATIONS = "5 0 R 10 0 R 6 0 R"
BOX = "/BBox [0 0 80 20]"

# Entries of the text field name and the checkbox agree.
FILLED = "/V (Bergen)"
TEXT_APPEARANCE = "/AP << /N 8 0 R >>"
CHECKED = "/V /Yes /AS /Yes"
UNCHECKED = "/V /Off /AS /Off"
STATES = "/AP << /N << /Yes 9 0 R /Off 12 0 R >> >>"
ONLY_YES = "/AP << /N << /Yes 9 0 R >> >>"
ONLY_OFF = "/AP << /N << /Off 12 0 R >> >>"

SIGNATURE = (
    "<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached"
    " /ByteRange [0 0 0 0] /Contents <00> >>"
)


def form_xobject(entries, content):
    return stream(f"/Type /XObject /Subtype /Form {entries}", content)


def flat_pdf(
    *,
    form=FIELDS,
    catalog="/AcroForm 4 0 R",
    annotations=ANNOTATIONS,
    name=f"{FILLED} {TEXT_APPEARANCE}",
    agree=f"{CHECKED} {STATES}",
    geometry=BOX,
    content=None,
    extra=(),
):
    """Builds one page with a filled text field, a checked box and an unrelated link.

    The form is object 4, the fields are 5 and 6, and the link is 10. The geometry entries
    belong to the appearance of the text field, object 8. Extra objects start at 13.
    """
    return build_pdf(
        [
            f"<< /Type /Catalog /Pages 2 0 R {catalog} >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page(f"/Contents 11 0 R /Annots [{annotations}]"),
            f"<< {form} /DA (/Helv 12 Tf 0 g) /DR << /Font << /Helv 7 0 R >> >> >>",
            widget(10, f"/FT /Tx /T (name) {name}"),
            widget(40, f"/FT /Btn /T (agree) {agree}"),
            FONT,
            form_xobject(
                f"{geometry} /Resources << /Font << /Helv 7 0 R >> >>",
                "/Tx BMC q BT /Helv 12 Tf 0 g 2 6 Td (Bergen) Tj ET Q EMC",
            ),
            form_xobject(f"{BOX} /Resources << >>", "0 g 2 2 16 16 re f"),
            "<< /Type /Annot /Subtype /Link /Rect [100 100 120 120] /Border [0 0 0] >>",
            content if content is not None else stream("", "0.5 g 150 150 10 10 re f"),
            form_xobject(f"{BOX} /Resources << >>", ""),
            *extra,
        ]
    )


def content_pdf(content):
    """Builds the form page with one content object, or with a tuple of content streams."""
    if not isinstance(content, tuple):
        return flat_pdf(content=content)
    references = " ".join(f"{13 + index} 0 R" for index in range(len(content)))
    return flat_pdf(content=f"[{references}]", extra=[stream("", part) for part in content])


def signed_pdf(flags=""):
    """Adds a visible signature field that has a value."""
    return flat_pdf(
        form=f"/Fields [5 0 R 6 0 R 13 0 R] {flags}",
        annotations=f"{ANNOTATIONS} 13 0 R",
        extra=[widget(70, "/FT /Sig /T (approval) /V 14 0 R /AP << /N 9 0 R >>"), SIGNATURE],
    )


class FlattenFailuresTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, source=None):
        """Returns a new directory that holds only the source document."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(flat_pdf() if source is None else source)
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

    def run_cli(self, directory, args, stdout=subprocess.PIPE):
        return subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def read_json(self, directory, *args):
        result = self.run_cli(directory, (*args, "--json"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def accept(self, source=None):
        """Flattens a document and checks the report, the source and the reopened output."""
        directory = self.new_directory(source)
        before = self.snapshot(directory)
        report = self.read_json(directory, *FLATTEN)

        after = self.snapshot(directory)
        self.assertIn(OUTPUT, after)
        _, _, data = after.pop(OUTPUT)
        self.assertTrue(after == before, "the command changed its source or left another file")
        self.assertEqual(report, {"outcome": "saved", "output": OUTPUT, "bytes": len(data)})
        original = (directory / SOURCE).read_bytes()
        self.assertTrue(data.startswith(original), "the update does not keep the original bytes")
        self.assertGreater(len(data), len(original))

        self.assertEqual(self.read_json(directory, "inspect", OUTPUT)["page_count"], 1)
        self.assertEqual(self.read_json(directory, "forms", "inspect", OUTPUT), {"fields": []})
        annotations = self.read_json(directory, "annotations", OUTPUT)["annotations"]
        self.assertEqual([row["subtype"] for row in annotations], ["Link"])

    def refuse(self, directory, args=FLATTEN, status=INVALID_INPUT):
        """Checks the status, the diagnostic and that no file appears or changes."""
        before = self.snapshot(directory)
        result = self.run_cli(directory, args)
        output = result.stdout + result.stderr
        self.assertTrue(self.snapshot(directory) == before, "the command changed its directory")
        self.assertEqual(result.returncode, status, output)
        self.assertNotEqual(output.strip(), "")
        return result

    def refuse_both_reports(self, new_directory, reason, args=FLATTEN, status=INVALID_INPUT):
        """Check the same reason and path in the text and JSON reports."""
        path = args[-1] if status == OUTPUT_FAILURE else args[2]
        outcome = "output_error" if status == OUTPUT_FAILURE else "invalid_input"
        text = self.refuse(new_directory(), args, status)
        self.assertEqual(text.stderr.strip(), f"{reason} {path}")
        self.assertEqual(text.stdout, "")
        result = self.refuse(new_directory(), (*args, "--json"), status)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout), {"outcome": outcome, "reason": reason, "path": path})

    def refuse_documents(self, cases):
        """Flatten a valid control, then check each refusal against its intended cause."""
        self.accept()
        for label, (source, reason) in cases.items():
            with self.subTest(label):
                self.refuse_both_reports(lambda source=source: self.new_directory(source), reason)

    def test_stale_text_is_not_flattened(self):
        self.accept()
        source = flat_pdf(name=f"/V (Bob Tan) {TEXT_APPEARANCE}")
        result = self.refuse(self.new_directory(source), (*FLATTEN, "--json"))
        report = json.loads(result.stdout or result.stderr)
        self.assertIn("appearance does not match", report["reason"])

    def dropdown_copy(self, drawing, index=1, child=None, labels=("Room 12", "Room 1 2"),
                      group=False, flags=None, clip=False, visibility=None):
        import pikepdf

        sample = Path(__file__).resolve().parents[2] / "examples" / "onboarding"
        folder = self.new_directory((sample / "onboarding.pdf").read_bytes())
        values = folder / "answers.json"
        values.write_bytes((sample / "values.json").read_bytes())
        self.read_json(folder, "forms", "fill", SOURCE, "--values", values.name, "--out", "base.pdf")
        values.write_text('{"buddy":"Alice Young"}', encoding="utf-8")
        with pikepdf.open(folder / "base.pdf") as pdf:
            fields = pdf.Root.AcroForm.Fields
            pos = next(i for i, f in enumerate(fields) if str(f.T) == "orientation")
            field = fields[pos]
            field.Opt = pikepdf.Array([["x", label] for label in labels])
            field.V = "x"
            field.I = pikepdf.Array([index])
            stream = field.AP.N
            marker = b"<53747564696F20746F7572> Tj"
            data = stream.read_bytes()
            self.assertEqual(data.count(marker), 1)
            if clip:
                self.assertIn(b"BT", data)
                data = data.replace(b"BT", b"0 0 42 27 re W n BT", 1)
            data = data.replace(marker, drawing)
            if visibility == "restored":
                data = (b"q 1 g Q 44 0 194 27 re f\n" + data[data.index(b"/Tx BMC"):]).replace(
                    b"0.0706 0.1804 0.2196 rg", b"0 g")
            elif visibility == "scaled":
                stream.BBox = [0, 0, 23800, 2700]
                data = data.replace(b"238 27 re", b"23800 2700 re")
            elif visibility == "covered":
                data += b"\nq 0.9569 0.9765 0.9725 rg 44 0 194 27 re f Q"
            elif visibility == "edge":
                self.assertIn(b"2 10.26 Td", data)
                data = data.replace(b"2 10.26 Td", b"196 10.26 Td")
            elif visibility == "partial":
                data = data.replace(b"BT", b"0.0706 0.1804 0.2196 rg 44 0 194 27 re f BT")
            elif visibility == "widths":
                font = stream.Resources.Font.F0
                font.FirstChar, font.LastChar = 32, 126
                font.Widths = [3000] * 95
            elif visibility == "compact":
                stream.BBox = [0, 0, 238, 16]
                data = data.replace(b"238 27 re", b"238 16 re").replace(b"2 10.26 Td", b"2 4.76 Td")
            elif visibility == "small":
                data = data.replace(b"12 Tf", b"0.02 Tf")
            elif visibility == "hidden":
                data = data.replace(b"0.0706 0.1804 0.2196 rg", b"0.9569 0.9765 0.9725 rg")
            elif visibility == "skew":
                stream.Matrix = [1, 0, 100, 1, 0, 0]
            elif visibility == "narrow":
                stream.BBox = [0, 0, 44, 27]
            stream.write(data)
            if child is not None:
                owner = pdf.make_indirect(pikepdf.Dictionary(Kids=[field]))
                for key in ("/FT", "/T", "/DA", "/V", "/Ff", "/I", "/Opt", "/DV", "/TU"):
                    if key in field:
                        owner[key] = field[key]
                        del field[key]
                field.Parent = owner
                fields[pos] = owner
                if child:
                    field.Opt = pikepdf.Array(child)
                if flags is not None:
                    field.Ff = flags
                if group:
                    parent = pdf.make_indirect(pikepdf.Dictionary(Kids=[owner], T="group"))
                    fields[pos] = parent
                    owner.Parent = parent
                    for key in ("/FT", "/Ff", "/Opt"):
                        parent[key] = owner[key]
                        del owner[key]
            pdf.save(folder / SOURCE)
        return folder

    def check_dropdown(self, folder, refusal=None, expected="Room 1 2"):
        import pymupdf

        original = (folder / SOURCE).read_bytes()
        validate = ("forms", "validate", SOURCE, "--values", "answers.json")
        fill = ("forms", "fill", SOURCE, "--values", "answers.json", "--out", "copy.pdf")
        if refusal:
            for args in (validate, fill, FLATTEN):
                with self.subTest(operation=args[1]):
                    result = self.refuse(folder, (*args, "--json"))
                    self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                                     "unsupported PDF, " + refusal)
            return
        self.assertTrue(self.read_json(folder, *validate)["valid"])
        self.read_json(folder, *fill)
        self.read_json(folder, "forms", "flatten", "copy.pdf", "--out", OUTPUT)
        self.assertEqual((folder / SOURCE).read_bytes(), original)
        with pymupdf.open(folder / OUTPUT) as doc:
            page = doc[1]
            self.assertIn(expected, page.get_text().splitlines())
            self.assertIn("Alice Young", page.get_text().splitlines())
            rect = page.search_for("Room")[0]
            area = pymupdf.Rect(rect.x0 - 5, rect.y0 - 2, rect.x0 + 105, rect.y0 + 17)
            return page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=area).samples

    def test_shared_code_spacing(self):
        first = self.check_dropdown(self.dropdown_copy(b"(Room 12) Tj", 0), expected="Room 12")
        second = self.check_dropdown(self.dropdown_copy(b"(Room 1 2) Tj"))
        self.assertTrue(first != second, "the two choices rendered identically")
        for drawing in (b"[(Room 1 ) 278 (2)] TJ", b"(Room 1 ) Tj -3.336 0 Td (2) Tj",
                        b"-3.336 Tw (Room 1 2) Tj", b"(Room 1    2) Tj"):
            with self.subTest(drawing=drawing):
                self.check_dropdown(self.dropdown_copy(drawing), "ambiguous dropdown selection")
        self.check_dropdown(self.dropdown_copy(b"(Room 1 2) Tj", labels=("Room 1 2", "Room 1    2")),
                            "ambiguous dropdown selection")

        clipped = self.dropdown_copy(b"(Room 1 2) Tj", labels=("Room 1", "Room 1 2"), clip=True)
        self.check_dropdown(clipped, "ambiguous dropdown selection")

    def test_shared_code_visibility(self):
        labels = ("Room 1", "Room 12")
        short = self.check_dropdown(self.dropdown_copy(b"(Room 1) Tj", 0, labels=labels), expected="Room 1")
        long = self.check_dropdown(self.dropdown_copy(b"(Room 12) Tj", labels=labels), expected="Room 12")
        self.assertFalse(short == long, "the last digit must be visible")
        self.check_dropdown(self.dropdown_copy(b"(Room 12) Tj", labels=labels, visibility="compact"),
                            expected="Room 12")
        for case in ("restored", "scaled", "partial", "widths", "covered", "edge", "narrow", "small", "hidden", "skew"):
            with self.subTest(case=case):
                folder = self.dropdown_copy(b"(Room 12) Tj", labels=labels, visibility=case)
                self.check_dropdown(folder, "ambiguous dropdown selection")

    def test_invisible_standard_text(self):
        from test_flatten_states import text_pdf
        import pymupdf

        good = self.new_directory(text_pdf("1 g 0 g 1 0 0 1 2 6 Tm (Bergen) Tj 1 g"))
        self.read_json(good, *FLATTEN)
        with pymupdf.open(good / OUTPUT) as pdf:
            self.assertIn("Bergen", pdf[0].get_text())
            self.assertLess(min(pdf[0].get_pixmap().samples), 128)
        for show in ("3 Tr (Bergen) Tj", "7 Tr (Bergen) Tj", "59 0 Td (Bergen) Tj",
                     "0 90 Td (Bergen) Tj", "1 g (Bergen) Tj",
                     "1 1 1 rg (Bergen) Tj", "1 g (Bergen) Tj 0 g", "1 0 0 1 150 6 Tm (Bergen) Tj"):
            with self.subTest(show=show):
                folder = self.new_directory(text_pdf(show))
                if show.startswith("1 g"):
                    import pikepdf
                    with pikepdf.open(folder / SOURCE, allow_overwriting_input=True) as pdf:
                        stream = pdf.Root.AcroForm.Fields[0].AP.N
                        stream.write(b"q 1 g 0 0 80 20 re f Q " + stream.read_bytes())
                        pdf.save(folder / SOURCE)
                result = self.refuse(folder, (*FLATTEN, "--json"))
                self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                                 "unsupported PDF, form text may be hidden or clipped")

    def test_dropdown_default_without_appearance(self):
        import pikepdf
        import pymupdf

        for case in ("blank", "empty", "default", "inherited", "index", "saved"):
            with self.subTest(case=case):
                folder = self.dropdown_copy(b"(Room 12) Tj", child=[] if case == "inherited" else None)
                with pikepdf.open(folder / SOURCE, allow_overwriting_input=True) as pdf:
                    field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
                    widget = field.Kids[0] if case == "inherited" else field
                    del widget.AP
                    field.Opt = ["Online introduction", "In person"]
                    for key in ("/I", "/V", "/DV"):
                        if key in field:
                            del field[key]
                    if case in ("default", "inherited"):
                        field.DV = "Online introduction"
                    if case == "empty":
                        field.DV = ""
                    if case == "index":
                        field.I = [1]
                    if case == "saved":
                        field.V = "In person"
                    pdf.save(folder / SOURCE)
                if case in ("blank", "empty"):
                    self.read_json(folder, *FLATTEN)
                    with pymupdf.open(folder / OUTPUT) as doc:
                        self.assertNotIn("Online introduction", doc[1].get_text())
                        self.assertIn("Mei Chen", doc[1].get_text())
                else:
                    result = self.refuse(folder, (*FLATTEN, "--json"))
                    self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                                     "unsupported PDF, flattening form widgets without an appearance")

    def test_dropdown_option_conflicts(self):
        same = [["x", "Room 12"], ["x", "Room 1 2"]]
        for child in ([], same):
            self.check_dropdown(self.dropdown_copy(b"(Room 1 2) Tj", child=child))
        self.check_dropdown(self.dropdown_copy(b"(Room 1 2) Tj", child=same, group=True))
        for child, flags in ((same[::-1], None), ([], 0)):
            self.check_dropdown(self.dropdown_copy(b"(Room 12) Tj", child=child, group=True, flags=flags),
                                "conflicting dropdown options")
        for child in (same[::-1], [["x", "Room 12"]], [["y", "Room 1 2"], ["x", "Room 12"]]):
            with self.subTest(options=child):
                self.check_dropdown(self.dropdown_copy(b"(Room 12) Tj", child=child),
                                    "conflicting dropdown options")

    def test_stale_dropdown_requires_explicit_repair(self):
        import pikepdf
        import pymupdf

        sample = Path(__file__).resolve().parents[2] / "examples" / "onboarding"
        folder = self.new_directory((sample / "onboarding.pdf").read_bytes())
        values = folder / "answers.json"
        values.write_bytes((sample / "values.json").read_bytes())
        fill = ("forms", "fill", SOURCE, "--values", values.name, "--out", "filled.pdf")
        self.read_json(folder, *fill)
        (folder / "filled.pdf").replace(folder / SOURCE)
        values.write_text('{"buddy":"Alice Young"}', encoding="utf-8")

        def check_copy(expected, other, code=None):
            original = (folder / SOURCE).read_bytes()
            self.assertTrue(self.read_json(folder, "forms", "validate", *fill[2:5])["valid"])
            self.read_json(folder, *fill)
            fields = self.read_json(folder, "forms", "inspect", "filled.pdf")["fields"]
            self.assertEqual(next(f["value"] for f in fields if f["name"] == "orientation"), code or expected)
            self.read_json(folder, "forms", "flatten", "filled.pdf", "--out", OUTPUT)
            with pymupdf.open(folder / OUTPUT) as doc:
                lines = doc[1].get_text().splitlines()
                self.assertIn(expected, lines)
                self.assertNotIn(other, lines)
                self.assertIn("Alice Young", lines)
            self.assertEqual((folder / SOURCE).read_bytes(), original)
            (folder / OUTPUT).unlink()
            (folder / "filled.pdf").unlink()

        check_copy("Studio tour", "Harbour walk")
        with pikepdf.open(folder / SOURCE) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.V = "Harbour walk"
            field.I = pikepdf.Array([2])
            pdf.save(folder / "stale.pdf")
        (folder / "stale.pdf").replace(folder / SOURCE)
        for args in (("forms", "validate", *fill[2:5]), fill, FLATTEN):
            with self.subTest(action=args[1]):
                result = self.refuse(folder, (*args, "--json"))
                reason = json.loads(result.stdout or result.stderr)["reason"]
                self.assertEqual(reason, "unsupported PDF, form text appearance does not match its value")
        values.write_text('{"buddy":"Alice Young","orientation":"Harbour walk"}', encoding="utf-8")
        check_copy("Harbour walk", "Studio tour")

        # This drawing still says Studio tour. The same code now identifies two labels.
        values.write_text('{"buddy":"Alice Young"}', encoding="utf-8")
        for index, reason in (([0], None), ([1], "form text appearance does not match its value"),
                              (None, "ambiguous dropdown selection"), ([2], "ambiguous dropdown selection"),
                              ([0, 1], "ambiguous dropdown selection")):
            with pikepdf.open(folder / SOURCE) as pdf:
                field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
                field.Opt = pikepdf.Array([["x", "Studio tour"], ["x", "Harbour walk"], ["y", "Other"]])
                field.V = "x"
                if index is None:
                    del field["/I"]
                else:
                    field.I = pikepdf.Array(index)
                pdf.save(folder / "indexed.pdf")
            (folder / "indexed.pdf").replace(folder / SOURCE)
            if reason is None:
                check_copy("Studio tour", "Harbour walk", "x")
                continue
            for args in (("forms", "validate", *fill[2:5]), fill, FLATTEN):
                with self.subTest(index=index, action=args[1]):
                    result = self.refuse(folder, (*args, "--json"))
                    self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                                     "unsupported PDF, " + reason)

        # A blank first label must not hide a selected visible label with the same code.
        with pikepdf.open(folder / SOURCE) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.Opt = pikepdf.Array([["x", " "], ["x", "Studio tour"]])
            field.V = "x"
            field.I = pikepdf.Array([1])
            del field["/AP"]
            pdf.save(folder / "ambiguous.pdf")
        (folder / "ambiguous.pdf").replace(folder / SOURCE)
        result = self.refuse(folder, (*FLATTEN, "--json"))
        self.assertEqual(json.loads(result.stdout or result.stderr)["reason"],
                         "unsupported PDF, flattening form widgets without an appearance")

    def test_unfinished_content_cannot_hide_new_drawing(self):
        import base64
        import zlib

        import pymupdf

        commands = (
            (FLATTEN, "Bergen"),
            (("forms", "label", SOURCE, "--header", "Review", "--out", OUTPUT), "Review"),
        )
        image = "BI /W 3 /H 1 /BPC 8 /CS /G"
        cases = (
            (stream("", "q 0.5 w [3 2"), "unfinished array"),
            (stream("", "/OC /Layer BDC /Span BMC EMC"), "unfinished marked content"),
            (stream("", "BI /W 13 /H 1 /BPC 8 /CS /G ID a EI 12345678"), "unfinished inline image"),
            (stream("", "(open"), "unfinished string in page content"),
            (stream("", "<41"), "unfinished string in page content"),
            (stream("", "BI /W 1 /H 1 /BPC 8 /CS /G ID x"), "unfinished inline image"),
            (stream("/Filter /LZWDecode", "x"), "stream filter /LZWDecode"),
            (stream("", "BI /W 8 /H 1 /IM true /D [1] ID x EI"), "unfinished inline image"),
            (("BT [(Left)", "(Right)"), "unfinished array"),
            (("BT [(Left)", "q ] TJ ET"), "unfinished array"),
            (("BT [(Left) % note", "(Right)] TJ ET"), "unfinished array"),
            (stream("", f"{image} /F /AHx ID 7120> EI"), "unfinished inline image"),
            (stream("", f"{image} /F /AHx ID 712051 EI"), "unfinished inline image"),
            (stream("", f"{image} /F /A85 ID E?J~> EI"), "unfinished inline image"),
            (stream("", f"{image} /F /A85 ID E?J* EI"), "unfinished inline image"),
        )
        raw = b"q 0.5 w [3 2] 0 d Q"
        controls = (
            stream("", raw.decode()),
            stream("", "BI /W 8 /H 1 /BPC 8 /CS /G ID a EI (xx EI"),
            stream("/Filter /ASCII85Decode", base64.a85encode(raw).decode() + "~>"),
            stream("/Filter [/ASCII85Decode /FlateDecode]", base64.a85encode(zlib.compress(raw)).decode() + "~>"),
            stream("", "BI /W 8 /H 1 /IM true /D [1 0] ID x EI"),
            ("q 0.5 w [3 2", "] 0 d Q"),
            ("BT [(Left) -20", "(Right)] TJ ET"),
            stream("", f"{image} /F /AHx ID 71 20 51> EI"),
            stream("", f"{image} /F [/A85] ID E?J*~> EI"),
        )
        for command, expected in commands:
            for control in controls:
                with self.subTest(command=command[1], control=control):
                    directory = self.new_directory(content_pdf(control))
                    self.assertEqual(self.read_json(directory, *command)["outcome"], "saved")
                    with pymupdf.open(directory / OUTPUT) as doc:
                        matches = doc[0].search_for(expected)
                        self.assertEqual(len(matches), 1)
                        image = doc[0].get_pixmap(clip=matches[0], annots=False, colorspace=pymupdf.csGRAY)
                        self.assertLess(min(image.samples), 128)
            for content, reason in cases:
                with self.subTest(command=command[1], content=content):
                    directory = self.new_directory(content_pdf(content))
                    result = self.refuse(directory, (*command, "--json"))
                    report = json.loads(result.stdout)
                    self.assertEqual(report["outcome"], "invalid_input")
                    self.assertIn(reason, report["reason"])

    def test_supported_forms_are_flattened(self):
        cases = {
            "filled fields": flat_pdf(),
            "appearances are current": flat_pdf(form=f"{FIELDS} /NeedAppearances false"),
            "appearance with a matrix": flat_pdf(geometry=f"{BOX} /Matrix [2 0 0 2 5 5]"),
            "empty text without an appearance": flat_pdf(name=""),
            "cleared box without an Off stream": flat_pdf(agree=f"{UNCHECKED} {ONLY_YES}"),
        }
        for label, source in cases.items():
            with self.subTest(label):
                self.accept(source)

    def test_text_report_succeeds(self):
        directory = self.new_directory()
        result = self.run_cli(directory, FLATTEN)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotEqual(result.stdout.strip(), "")
        self.assertTrue((directory / OUTPUT).is_file())

    def test_documents_without_a_form_are_refused(self):
        self.refuse_documents({
            "plain page": (plain_pdf(), "unsupported PDF, no form widgets to flatten"),
            "widgets without a form": (flat_pdf(catalog=""), "unsupported PDF, flattening documents without a form"),
        })

    def test_missing_appearances_are_refused(self):
        missing = "unsupported PDF, flattening form widgets without an appearance"
        button = "unsupported PDF, a button state without an appearance stream"
        self.refuse_documents({
            "filled text without an appearance": (flat_pdf(name=FILLED), missing),
            "filled text without a normal appearance": (flat_pdf(name=f"{FILLED} /AP << >>"), missing),
            "missing appearance object": (flat_pdf(name=f"{FILLED} /AP << /N 99 0 R >>"), missing),
            "appearance is not a stream": (
                flat_pdf(name=f"{FILLED} /AP << /N 7 0 R >>"),
                "unsupported PDF, a widget appearance that is not a stream",
            ),
            "checked box without an appearance": (flat_pdf(agree=CHECKED), button),
            "checked box without its named state": (flat_pdf(agree=f"{CHECKED} {ONLY_OFF}"), button),
        })

    def test_stale_appearances_are_refused(self):
        self.refuse_documents({
            "appearances need an update": (
                flat_pdf(form=f"{FIELDS} /NeedAppearances true"),
                "unsupported PDF, flattening forms that set NeedAppearances",
            )
        })

    def test_unusable_appearance_geometry_is_refused(self):
        length = "invalid page tree: form appearance geometry has a wrong length"
        numeric = "invalid page tree: form appearance geometry is not numeric"
        empty = "unsupported PDF, empty or tiny form appearance"
        singular = "unsupported PDF, singular form appearance matrix"
        cases = {
            "no box": ("", "invalid page tree: a form appearance has no BBox"),
            "short box": ("/BBox [0 0 80]", length),
            "box with text": ("/BBox [0 0 (80) 20]", numeric),
            "box without width": ("/BBox [0 0 0 20]", empty),
            "box without height": ("/BBox [0 0 80 0]", empty),
            "matrix is not an array": (f"{BOX} /Matrix 7", "invalid page tree: form appearance geometry is not an array"),
            "short matrix": (f"{BOX} /Matrix [1 0 0 1 0]", length),
            "matrix with text": (f"{BOX} /Matrix [1 0 0 (1) 0 0]", numeric),
            "matrix of zeros": (f"{BOX} /Matrix [0 0 0 0 0 0]", singular),
            "matrix without height": (f"{BOX} /Matrix [1 0 0 0 0 0]", singular),
        }
        self.refuse_documents({
            label: (flat_pdf(geometry=geometry), reason)
            for label, (geometry, reason) in cases.items()
        })

    def test_signed_documents_are_refused(self):
        signed = "unsupported PDF, flattening signed documents"
        certified = flat_pdf(
            catalog="/AcroForm 4 0 R /Perms << /DocMDP 13 0 R >>", extra=[SIGNATURE]
        )
        self.refuse_documents({
            "signed": (signed_pdf("/SigFlags 3"), signed),
            "signed without form flags": (signed_pdf(), "unsupported PDF, flattening forms with signature fields"),
            "certified": (certified, signed),
        })

        # The same signature check also runs during fill, which must name its own operation.
        directory = self.new_directory(signed_pdf())
        (directory / "values.json").write_text('{"name":"Bergen"}', encoding="utf-8")
        args = ("forms", "fill", SOURCE, "--values", "values.json", "--out", OUTPUT, "--json")
        result = self.refuse(directory, args)
        self.assertEqual(json.loads(result.stdout)["reason"], "unsupported PDF, filling forms with signature fields")

    def test_unsupported_forms_are_refused(self):
        self.refuse_documents({
            "XFA": (
                flat_pdf(form=f"{FIELDS} /XFA 13 0 R", extra=[stream("", "<xdp></xdp>")]),
                "unsupported PDF, flattening XFA forms",
            ),
            "calculation order": (
                flat_pdf(form=f"{FIELDS} /CO [5 0 R]"),
                "unsupported PDF, flattening forms with calculations",
            ),
            "field action": (
                flat_pdf(name=f"{FILLED} {TEXT_APPEARANCE} /A << /S /ResetForm >>"),
                "unsupported PDF, flattening forms with field actions",
            ),
            "field outside the field list": (
                flat_pdf(form="/Fields [5 0 R]"),
                "invalid page tree: a page widget is missing from the form",
            ),
            "repeated field": (
                flat_pdf(form="/Fields [5 0 R 6 0 R 5 0 R]"),
                "invalid page tree: a form field is listed more than once",
            ),
        })

    def test_unusable_inputs_are_refused(self):
        self.refuse_documents({
            "empty file": (b"", "invalid PDF header"),
            "not a PDF": (b"not a pdf", "invalid PDF header"),
        })
        self.refuse_both_reports(
            self.new_directory, "unreadable_input", ("forms", "flatten", "absent.pdf", "--out", OUTPUT)
        )

    def test_arguments_require_the_exact_order(self):
        out = ("--out", OUTPUT)
        cases = {
            "no arguments": (),
            "no output": (SOURCE,),
            "output without a name": (SOURCE, "--out"),
            "no source": out,
            "source last": (*out, SOURCE),
            "JSON flag first": ("--json", SOURCE, *out),
            "JSON flag before output": (SOURCE, "--json", *out),
            "repeated JSON flag": (SOURCE, *out, "--json", "--json"),
            "repeated output": (SOURCE, *out, *out),
            "extra argument": (SOURCE, *out, "extra.pdf"),
            "values": (SOURCE, "--values", "values.json", *out),
        }
        self.accept()
        for label, args in cases.items():
            with self.subTest(label):
                result = self.refuse(self.new_directory(), ("forms", "flatten", *args))
                if "--json" in args:
                    self.assertEqual(json.loads(result.stdout), {
                        "outcome": "invalid_input", "reason": "invalid_arguments", "path": "",
                    })
                else:
                    self.assertIn("Usage: bloodypdf forms", result.stderr)

    def refuse_output(self, name, reason, prepare=None):
        """Checks that the named output is refused after the directory is prepared."""

        def new_directory():
            directory = self.new_directory()
            if prepare is not None:
                prepare(directory)
            return directory

        self.refuse_both_reports(new_directory, reason, (*FLATTEN[:-1], name), OUTPUT_FAILURE)

    def test_occupied_outputs_are_refused(self):
        cases = {
            "other file": lambda directory: (directory / OUTPUT).write_bytes(b"keep me"),
            "empty file": lambda directory: (directory / OUTPUT).write_bytes(b""),
            "directory": lambda directory: (directory / OUTPUT).mkdir(),
        }
        for label, prepare in cases.items():
            with self.subTest(label):
                self.refuse_output(OUTPUT, "already_exists", prepare)

    def test_source_is_refused_as_output(self):
        for name in (SOURCE, os.path.join(".", SOURCE)):
            with self.subTest(name=name):
                self.refuse_output(name, "source_alias")

    def test_output_in_a_missing_directory_is_refused(self):
        self.refuse_output(os.path.join("absent", OUTPUT), "write_failed")

    @unittest.skipUnless(os.name == "posix", "needs symbolic and hard links")
    def test_links_are_refused_as_outputs(self):
        cases = {
            "symbolic link to the source": lambda directory: (
                (directory / OUTPUT).symlink_to(SOURCE)
            ),
            "dangling symbolic link": lambda directory: (directory / OUTPUT).symlink_to("absent"),
            "hard link to the source": lambda directory: (
                os.link(directory / SOURCE, directory / OUTPUT)
            ),
        }
        for label, prepare in cases.items():
            with self.subTest(label):
                reason = "already_exists" if label == "dangling symbolic link" else "source_alias"
                self.refuse_output(OUTPUT, reason, prepare)

    @unittest.skipUnless(os.name == "posix", "needs POSIX file redirection")
    def test_reports_are_refused_when_they_would_change_the_source(self):
        # Appending is required, because truncation would destroy the source before the CLI starts.
        for args in (FLATTEN, (*FLATTEN, "--json")):
            with self.subTest(args=args):
                directory = self.new_directory()
                before = self.snapshot(directory)
                with (directory / SOURCE).open("ab") as report:
                    result = self.run_cli(directory, args, stdout=report)
                self.assertTrue(self.snapshot(directory) == before, "a file changed")
                self.assertEqual(result.returncode, OUTPUT_FAILURE, result.stderr)


if __name__ == "__main__":
    unittest.main()
