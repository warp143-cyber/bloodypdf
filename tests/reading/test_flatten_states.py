"""End to end tests that forms flatten checks field values against what the widgets show.

Each group of refused documents has accepted counterparts, so that a command which refuses
everything cannot pass. BLOODYPDF_CLI must name the executable under test. A missing value is
an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from test_forms_refusal import FONT, stream, widget
from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path, page

SOURCE = "input form.pdf"
OUTPUT = "flat form.pdf"

RADIO = 1 << 15
RADIOS_IN_UNISON = 1 << 25

FORM_XOBJECT = "/Type /XObject /Subtype /Form /BBox [0 0 80 20]"


def form_pdf(annotations, objects, resources=""):
    """Builds one page whose only field is object 5. The given objects start at that field."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /AcroForm 4 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page(f"/Annots [{annotations}]"),
            f"<< /Fields [5 0 R] {resources} >>",
            *objects,
        ]
    )


def text_pdf(show, properties=""):
    """Builds a text field with the value Bergen whose appearance runs the show operators."""
    return form_pdf(
        "5 0 R",
        [
            widget(10, "/FT /Tx /T (name) /DA (/Helv 12 Tf 0 g) /V (Bergen) /AP << /N 7 0 R >>"),
            FONT,
            stream(
                f"{FORM_XOBJECT} /Resources << /Font << /Helv 6 0 R >> {properties} >>",
                f"/Tx BMC q BT /Helv 12 Tf 0 g 2 6 Td\n{show}\nET Q EMC",
            ),
        ],
        resources="/DR << /Font << /Helv 6 0 R >> >>",
    )


def radio_pdf(value, selected, *, offered=("Yes", "Yes"), flags=0):
    """Builds a radio field, separate from its two widgets.

    Each widget offers one on state and Off. The selected names are their current states.
    """
    widgets = [
        widget(
            bottom,
            f"/Parent 5 0 R /AS /{state} /AP << /N << /{on_state} 8 0 R /Off 9 0 R >> >>",
        )
        for bottom, state, on_state in zip((10, 40), selected, offered)
    ]
    return form_pdf(
        "6 0 R 7 0 R",
        [
            f"<< /FT /Btn /Ff {RADIO | flags} /T (choice) /V /{value} /Kids [6 0 R 7 0 R] >>",
            *widgets,
            stream(f"{FORM_XOBJECT} /Resources << >>", "0 g 2 2 16 16 re f"),
            stream(f"{FORM_XOBJECT} /Resources << >>", ""),
        ],
    )


def toggle_pdf(radio, selected, on, off, shared):
    state = "Yes" if selected else "Off"
    flags = RADIO if radio else 0
    normal = f"/Yes 6 0 R /Off {6 if shared else 7} 0 R"
    return form_pdf("5 0 R", [
        widget(10, f"/FT /Btn /Ff {flags} /T (choice) /V /{state} /AS /{state} /AP << /N << {normal} >> >>"),
        stream(f"{FORM_XOBJECT} /Resources << /Font << /F 8 0 R >> >>", on),
        stream(f"{FORM_XOBJECT} /Resources << /Font << /F 8 0 R >> >>", off),
        FONT,
    ])


class FlattenStatesTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_cli(self, directory, *args):
        return subprocess.run(
            [str(self.cli), *args, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def flatten(self, source):
        """Flattens the source in a new directory and checks that the source is unchanged."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(source)
        result = self.run_cli(directory, "forms", "flatten", SOURCE, "--out", OUTPUT)
        self.assertEqual((directory / SOURCE).read_bytes(), source)
        return directory, result

    def accept_documents(self, cases):
        for label, source in cases.items():
            with self.subTest(label):
                directory, result = self.flatten(source)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                data = (directory / OUTPUT).read_bytes()
                self.assertEqual(
                    json.loads(result.stdout),
                    {"outcome": "saved", "output": OUTPUT, "bytes": len(data)},
                )
                inspected = self.run_cli(directory, "forms", "inspect", OUTPUT)
                self.assertEqual(inspected.returncode, 0, inspected.stdout + inspected.stderr)
                self.assertEqual(json.loads(inspected.stdout), {"fields": []})
                with pymupdf.open(directory / SOURCE) as original, pymupdf.open(directory / OUTPUT) as flat:
                    before = original[0].get_pixmap().samples
                    after = flat[0].get_pixmap().samples
                    self.assertTrue(after == before, "flatten changed the displayed answer")
                    if label != "nothing selected":
                        self.assertNotEqual(after.count(b"\xff"), len(after), "missing answer")

    def refuse_documents(self, cases):
        for label, source in cases.items():
            with self.subTest(label):
                directory, result = self.flatten(source)
                self.assertEqual([path.name for path in directory.iterdir()], [SOURCE])
                self.assertEqual(result.returncode, INVALID_INPUT, result.stdout + result.stderr)
                report = json.loads(result.stdout or result.stderr)
                self.assertIsInstance(report, dict)
                self.assertEqual(report["outcome"], "invalid_input")
                reason = {
                    "value that no widget offers": "a button field whose value selects none of its widgets",
                    "two selected without unison": "a radio field with several selected buttons",
                }.get(label, "flattening filled form fields with a blank appearance")
                self.assertEqual(report["reason"], "unsupported PDF, " + reason)

    def test_visible_text_is_flattened(self):
        self.accept_documents(
            {
                "literal string": text_pdf("(Bergen) Tj"),
                "hex string": text_pdf("<42657267656E> Tj"),
                "text after a blank string": text_pdf("( ) Tj (Bergen) Tj"),
                "text after a comment": text_pdf("% ( ) Tj\n(Bergen) Tj"),
            }
        )

    def test_filled_text_with_a_blank_appearance_is_refused(self):
        actual_text = "<< /ActualText (Bergen) >>"
        self.refuse_documents(
            {
                "no show operator": text_pdf(""),
                "empty string": text_pdf("() Tj"),
                "space": text_pdf("( ) Tj"),
                "hex spaces": text_pdf("<20 20> Tj"),
                "array of spaces": text_pdf("[( ) -250 <20>] TJ"),
                "value only in a comment": text_pdf("( ) Tj % (Bergen) Tj"),
                "ActualText around a space": text_pdf(f"/Span {actual_text} BDC ( ) Tj EMC"),
                "unused ActualText resource": text_pdf(
                    "( ) Tj", f"/Properties << /Unused {actual_text} >>"
                ),
            }
        )

    def test_selected_buttons_need_a_distinct_visible_mark(self):
        long_ring = ("0 G 3.8 w 75 10 m 75 12.2 59.25 14 40 14 c 20.75 14 5 12.2 5 10 c "
                     "5 7.8 20.75 6 40 6 c 59.25 6 75 7.8 75 10 c S")
        oval = ("0 G 14 w 70 10 m 70 14.95 56.5 19 40 19 c 23.5 19 10 14.95 10 10 c "
                "10 5.05 23.5 1 40 1 c 56.5 1 70 5.05 70 10 c S")
        mark = "0 g 2 2 16 16 re f"
        frame = "0 G 0 0 80 20 re S"
        ring = "1 10 m 1 21 19 21 19 10 c 19 -1 1 -1 1 10 c"
        dot = "0 g 5 10 m 5 16 15 16 15 10 c 15 4 5 4 5 10 c f"
        outside = "-1 -1 m 81 -1 l 81 21 l -1 21 l h f"
        quarters = ("18.5 10 m 18.5 14.7 14.7 18.5 10 18.5 c 5.3 18.5 1.5 14.7 1.5 10 c "
                    "1.5 5.3 5.3 1.5 10 1.5 c 14.7 1.5 18.5 5.3 18.5 10 c")
        triangle = "1 1 m 30 1 l 10 19 l"
        reverse = "1 1 m 10 19 l 30 1 l"
        cases = (
            ("quarter ring", f"0 G {quarters} S {dot}", f"0 G {quarters} S", False, True),
            ("quarter filled ring", f"1 g 0 G {quarters} B {dot}", f"1 g 0 G {quarters} B", False, True),
            ("flush stroke", mark + " 1 G 8 w 6 6 8 8 re S", "", False, False),
            ("covered tick", "0 G 5 10 m 15 10 l S 1 0 0 RG 10 w 2 10 m 18 10 l S",
             "1 0 0 RG 10 w 2 10 m 18 10 l S", False, False),
            ("covered fill", "1 0 0 rg 0 G 10 w 8 8 4 4 re B", "0 G 10 w 8 8 4 4 re S", False, False),
            ("covered glyph", "0 G 20 w 0 10 m 80 10 l S 0 g BT /F 12 Tf 4 4 Td (4) Tj ET",
             "0 G 20 w 0 10 m 80 10 l S", False, False),
            ("inset glyph", frame + " BT /F 12 Tf 4 4 Td (4) Tj ET", frame, False, True),
            ("reverse fill", f"0 g {triangle} h f", f"0 g {reverse} h f", False, False),
            ("reverse outline", f"0 G {triangle} h S", f"0 G {reverse} s", False, False),
            ("reverse both", f"0 g 0 G {triangle} b", f"0 g 0 G {reverse} b*", False, False),
            ("shift before", "BT /F 12 Tf 3 4 Td [-9000 (4)] TJ ET", "", False, False),
            ("shift between", "BT /F 12 Tf 3 4 Td [( ) -9000 (4)] TJ ET", "", False, False),
            ("no shift", "BT /F 12 Tf 3 4 Td [0 (4)] TJ ET", "", False, True),
            ("repeated text", "BT /F 12 Tf 3 4 Td (4) Tj (4) Tj ET", "", False, False),
            ("split stroke", "0 G 2 10 m 10 10 l 18 10 l S", "0 G 2 10 m 18 10 l S", False, False),
            ("nested subpath", "0 G 10 w 2 10 m 18 10 l 5 10 m 15 10 l S",
             "0 G 10 w 2 10 m 18 10 l S", False, False),
            ("pointed join", "0 g 33 9.8 2 .4 re f 1 0 0 RG 4 w 10 6 m 30 10 l 10 14 l S",
             "1 0 0 RG 4 w 10 6 m 30 10 l 10 14 l S", False, False),
            ("leading spaces", "BT /F 12 Tf 3 4 Td (                              4) Tj ET", "", False, False),
            ("thick oval", oval + " 0 g 54.5 10.95 .5 .3 re f", oval, False, False),
            ("long ring", long_ring + " 0 g 61.5 11.28 .3 .09 re f", long_ring, False, False),
            ("cross at baseline", "BT /F 9 Tf (x) Tj ET", "0 0 9 9 re S", False, True),
            ("empty text inside frame", "BT /F 9 Tf 1 2 Td (x) Tj ET", "0 0 9 9 re S BT () Tj ET", False, True),
            ("blank off", "BT /F 12 Tf 3 4 Td (4) Tj ET", "BT /F 12 Tf 3 4 Td ( ) Tj ET", False, True),
            ("trailing space", "BT /F 12 Tf 3 4 Td (4 ) Tj ET", "", False, True),
            ("filled dot", "2 w 0 g 8 10 m 8 8 12 8 12 10 c 12 12 8 12 8 10 c f", "", False, True),
            ("width at paint", "0 G 0 0 80 20 re 2 10 m 8 4 l 18 18 l 24 w S",
             "0 G 0 0 80 20 re 24 w S", False, False),
            ("restored at paint", "0 G 24 w q 1 w 0 0 80 20 re 2 10 m 8 4 l 18 18 l Q S",
             "0 G 0 0 80 20 re 24 w S", False, False),
            ("thin at paint", "0 G 24 w 0 0 80 20 re 2 10 m 8 4 l 18 18 l 1 w S", frame, False, True),
            ("reversed tick", "0 G 0 0 80 20 re 2 10 m 8 4 l 18 18 l S",
             "0 G 0 0 80 20 re 18 18 m 8 4 l 2 10 l S", False, False),
            ("space then glyph", "BT /F 12 Tf 3 4 Td (                              ) Tj (4) Tj ET", "", False, False),
            ("single leading space", "BT /F 12 Tf 3 4 Td ( 4) Tj ET", "", False, False),
            ("framed tick", "0 G 0 0 80 20 re 2 10 m 8 4 l 18 18 l S", frame, False, True),
            ("nested stroke", "0 G 10 w 2 10 m 18 10 l S 1 w 5 10 m 15 10 l S",
             "0 G 10 w 2 10 m 18 10 l S", False, False),
            ("equivalent polygon", "0 g 2 2 m 18 2 l 18 18 l 2 18 l h f", mark, False, False),
            ("covered curve", "0 G 10 10 m 0 0 20 20 11 10 c S 1 g 1 1 18 18 re f", "", False, False),
            ("covered tick in ring", f"0 G {ring} 6 6 m 14 14 l S 1 g 5 5 10 10 re f",
             f"0 G {ring} S", False, False),
            ("filled ring", f"1 g 0 G {ring} B {dot}", f"1 g 0 G {ring} B", False, True),
            ("filled circle", f"1 g {ring} f {dot}", f"1 g {ring} f", False, True),
            ("filled circle and ring", f"1 g {ring} f 0 G {ring} S {dot}",
             f"1 g {ring} f 0 G {ring} S", False, True),
            ("white at edge", "0 g 0 0 10 20 re f 1 g BT /F 12 Tf 9.9 4 Td (4) Tj ET",
             "0 g 0 0 10 20 re f", False, False),
            ("black at edge", "0 g 5 0 20 20 re f BT /F 12 Tf 4.9 4 Td (4) Tj ET",
             "0 g 5 0 20 20 re f", False, False),
            ("glyph inside background", "0 g 0 0 20 20 re f 1 g BT /F 12 Tf 4 4 Td (4) Tj ET",
             "0 g 0 0 20 20 re f", False, True),
            ("polygon over rectangle", mark + " 1 g 2 2 m 18 2 l 18 18 l 2 18 l h f", "", False, False),
            ("outside polygon", f"0 G 2 2 m 18 18 l S 1 g {outside}", "", False, False),
            ("under outside polygon", f"0 g {outside} 0 G 2 2 m 18 18 l S", f"0 g {outside}", False, False),
            ("reversed segment", "0 G 2 2 m 18 18 l S", "0 G 18 18 m 2 2 l S", False, False),
            ("reversed curve", "0 G 2 2 m 3 10 10 12 18 18 c S", "0 G 18 18 m 10 12 3 10 2 2 c S", False, False),
            ("wide stroke erases mark", mark + " 1 G 20 w 2 10 m 18 10 l S", "", False, False),
            ("wide inset stroke", mark + " 1 G 20 w 3 10 m 17 10 l S", mark, False, False),
            ("two fills erase mark", mark + " 1 g 2 2 8 16 re f 10 2 8 16 re f", "", False, False),
            ("opposite winding", "0 G 3 3 m 17 17 l S" + " 1 g 2 2 m 18 2 l 18 18 l 2 18 l h 30 2 m 30 18 l 46 18 l 46 2 l h f",
             "", False, False),
            ("blank glyph", "BT /F 12 Tf 3 4 Td ( ) Tj ET", "", False, False),
            ("blank hex", "BT /F 12 Tf 3 4 Td <20> Tj ET", "", False, False),
            ("blank array", "BT /F 12 Tf 3 4 Td [( ) -20 <20>] TJ ET", "", False, False),
            ("nonbreaking space", "BT /F 12 Tf 3 4 Td <A0> Tj ET", "", False, False),
            ("white beyond edge", "0 g 0 0 10 20 re f 1 g BT /F 12 Tf 10 4 Td (4) Tj ET",
             "0 g 0 0 10 20 re f", False, False),
            ("path hides line", "0 G 2 2 m 18 18 l S 1 g 0 0 m 80 0 l 80 20 l 0 20 l h f", "", False, False),
            ("line on solid path", "0 g 0 0 m 80 0 l 80 20 l 0 20 l h f 0 G 2 2 m 18 18 l S",
             "0 g 0 0 m 80 0 l 80 20 l 0 20 l h f", False, False),
            ("ring and dot", "0 G 1 10 m 1 21 19 21 19 10 c 19 -1 1 -1 1 10 c S "
             "0 g 5 10 m 5 16 15 16 15 10 c 15 4 5 4 5 10 c f",
             "0 G 1 10 m 1 21 19 21 19 10 c 19 -1 1 -1 1 10 c S", False, True),
            ("outside stroke", "0 G -10 -10 100 40 re S", "", False, False),
            ("outside clip", "q 3 3 12 12 re W n 0 G 1 1 18 18 re S Q", "", False, False),
            ("inside stroke", "0 G 2 2 16 16 re S", "", False, True),
            ("covered stroke", "0 G 2 2 m 18 18 l S 1 g 1 1 78 18 re f", "", False, False),
            ("same-color stroke", "0 g 1 1 78 18 re f 0 G 2 2 m 18 18 l S", "0 g 1 1 78 18 re f", False, False),
            ("visible stroke", "0 g 1 1 78 18 re f 1 G 2 2 m 18 18 l S", "0 g 1 1 78 18 re f", False, True),
            ("unchanged after cutout", mark + " 1 g 6 6 4 4 re f 0 g 12 12 2 2 re f",
             mark + " 1 g 6 6 4 4 re f", False, False),
            ("visible after cutout", mark + " 1 g 6 6 4 4 re f 0 g 7 7 2 2 re f",
             mark + " 1 g 6 6 4 4 re f", False, True),
            ("black", mark, "", False, True),
            ("translated", "q 1 0 0 1 10 10 cm 0 g -5 -5 10 10 re f Q", "", False, True),
            ("outside", "q 1 0 0 1 90 10 cm 0 g -5 -5 10 10 re f Q", "", False, False),
            ("negative sides", "18 18 -16 -16 re f", "", False, True),
            ("black on black", "0 g 0 0 80 20 re f 2 2 16 16 re f", "0 g 0 0 80 20 re f", False, False),
            ("white cutout", mark + " 1 g 6 6 4 4 re f", mark, False, True),
            ("circle", "2 10 m 2 1 18 1 18 10 c 18 19 2 19 2 10 c f", "", False, True),
            ("colored", "1 0 0 rg 2 2 16 16 re f", "0 1 0 rg 2 2 16 16 re f", False, True),
            ("glyph", "q 1 1 18 18 re W n BT /F 12 Tf 3 4 Td (4) Tj ET Q",
             "BT /F 12 Tf 3 4 Td (0) Tj ET", False, True),
            ("text array", "BT /F 12 Tf 3 4 Td [(4)] TJ ET", "", False, True),
            ("clipped", "q 50 1 18 18 re W n 2 2 16 16 re f Q", "", False, False),
            ("clipped glyph", "q 50 1 18 18 re W n BT /F 12 Tf 3 4 Td (4) Tj ET Q", "", False, False),
            ("solid dash reset", "[] 0 d 0 G 4 w 1 10 m 30 10 l S", "", False, True),
            ("closed area", "0 g 1 1 m 30 1 l 10 19 l h f", "", False, True),
            ("zero area", "0 g 1 1 m 30 1 l f", "", False, False),
            ("collinear", "0 g 1 1 m 5 5 l 10 10 l h f", "", False, False),
            ("zero length", "0 G 10 10 m 10 10 l S", "", False, False),
            ("white on white", "1 g 0 0 80 20 re f 1 G 4 w 1 10 m 30 10 l S", "", False, False),
            ("framed", frame + " " + mark, frame, False, True),
            ("same path", "0 G 0 0 80 20 re 2 2 m 18 18 l S", frame, False, True),
            ("repeated paint", mark + " " + mark, mark, False, False),
            ("duplicate black background", "0 g 0 0 80 20 re f 0 g 0 0 80 20 re f", "0 g 0 0 80 20 re f", False, False),
            ("identical reference", mark, mark, True, False),
            ("separate identical streams", mark, mark, False, False),
            ("comment only", "% " + mark, "", False, False),
            ("empty", "", "", False, False),
            ("white", "1 g 2 2 16 16 re f", "", False, False),
            ("white after frame", frame + " 1 1 1 rg 2 2 16 16 re f", frame, False, False),
            ("covered", mark + " 1 g 0 0 80 20 re f", "", False, False),
        )
        for radio in (True, False):
            for label, on, off, shared, valid in cases:
                with self.subTest(radio=radio, label=label), tempfile.TemporaryDirectory() as work:
                    directory = Path(work)
                    source = toggle_pdf(radio, False, on, off, shared)
                    (directory / SOURCE).write_bytes(source)
                    (directory / "values.json").write_bytes(b'{"choice":"Yes"}')
                    args = (SOURCE, "--values", "values.json")
                    check = self.run_cli(directory, "forms", "validate", *args)
                    fill = self.run_cli(directory, "forms", "fill", *args, "--out", "filled.pdf")
                    self.assertEqual((directory / SOURCE).read_bytes(), source)
                    self.assertEqual((directory / "values.json").read_bytes(), b'{"choice":"Yes"}')
                    if valid:
                        self.assertEqual(check.returncode, 0, check.stdout)
                        self.assertEqual(fill.returncode, 0, fill.stdout)
                        flat = self.run_cli(directory, "forms", "flatten", "filled.pdf", "--out", OUTPUT)
                        self.assertEqual(flat.returncode, 0, flat.stdout)
                        def pixels(name):
                            with pymupdf.open(directory / name) as doc:
                                return doc[0].get_pixmap().samples
                        selected = pixels("filled.pdf")
                        self.assertTrue(selected != pixels(SOURCE), "selection is invisible")
                        self.assertTrue(selected == pixels(OUTPUT), "flatten lost the selected mark")
                    else:
                        for call in (check, fill):
                            self.assert_button_refusal(call)
                        self.assertEqual(sorted(p.name for p in directory.iterdir()), [SOURCE, "values.json"])
                        selected = toggle_pdf(radio, True, on, off, shared)
                        output, flat = self.flatten(selected)
                        self.assert_button_refusal(flat)
                        self.assertEqual(list(output.iterdir()), [output / SOURCE])

        # Editing an unrelated text field must leave a hidden checkbox alone.
        hidden = widget(10, "/FT /Btn /T (choice) /V /Yes /AS /Yes /AP << /N << /Yes 8 0 R >> >>")
        source = build_pdf([
            "<< /Type /Catalog /Pages 2 0 R /AcroForm 4 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page("/Annots [5 0 R 6 0 R]"),
            "<< /Fields [5 0 R 6 0 R] /DR << /Font << /Helv 7 0 R >> >> /DA (/Helv 12 Tf 0 g) >>",
            hidden.replace("/F 4", "/F 2"),
            widget(40, "/FT /Tx /T (name)"),
            FONT,
            stream(f"{FORM_XOBJECT} /Resources << >>", mark),
        ])
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            (directory / SOURCE).write_bytes(source)
            (directory / "values.json").write_bytes(b'{"name":"Ava"}')
            args = (SOURCE, "--values", "values.json")
            check = self.run_cli(directory, "forms", "validate", *args)
            fill = self.run_cli(directory, "forms", "fill", *args, "--out", "filled.pdf")
            self.assertEqual((directory / SOURCE).read_bytes(), source)
            self.assertEqual(fill.returncode, 0, fill.stdout)
            self.assertEqual(check.returncode, 0, check.stdout)
            filled = self.run_cli(directory, "forms", "inspect", "filled.pdf")
            fields = json.loads(filled.stdout)["fields"]
            self.assertEqual({f["name"]: f["value"] for f in fields}, {"name": "Ava", "choice": "Yes"})
            flat = self.run_cli(directory, "forms", "flatten", "filled.pdf", "--out", OUTPUT)
            self.assertEqual(flat.returncode, INVALID_INPUT, flat.stdout)
            self.assertEqual(json.loads(flat.stdout)["reason"], "unsupported PDF, flattening hidden form widgets")
            self.assertFalse((directory / OUTPUT).exists())

    def test_shared_mark_is_checked_against_each_off_state(self):
        source = radio_pdf("Yes", ("Yes", "Yes"), flags=RADIOS_IN_UNISON)
        # Both selected siblings reference object 8. Give one sibling the same mark when off.
        self.accept_documents({"shared visible mark": source})
        changed = source.replace(b"/Off 9 0 R", b"/Off 8 0 R", 1)
        # Reverse which sibling is broken without shifting the xref offsets.
        split = source.rindex(b"/Off 9 0 R")
        last = source[:split] + source[split:].replace(b"/Off 9 0 R", b"/Off 8 0 R")
        for name, data in (("first", changed), ("second", last)):
            with self.subTest(widget=name):
                directory, result = self.flatten(data)
                self.assert_button_refusal(result)
                self.assertEqual(list(directory.iterdir()), [directory / SOURCE])

    def assert_button_refusal(self, call):
        self.assertEqual(call.returncode, INVALID_INPUT, call.stdout + call.stderr)
        report = json.loads(call.stdout)
        self.assertEqual(report["outcome"], "invalid_input")
        self.assertEqual(report["reason"], "unsupported PDF, a selected button without a distinct visible mark")

    def test_equal_radio_values_require_unison_for_a_new_selection(self):
        for flags in (0, RADIOS_IN_UNISON):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as work:
                directory = Path(work)
                source = radio_pdf("Off", ("Off", "Off"), flags=flags)
                (directory / SOURCE).write_bytes(source)
                (directory / "values.json").write_text('{"choice":"Yes"}', encoding="utf-8")
                args = (SOURCE, "--values", "values.json")
                valid = self.run_cli(directory, "forms", "validate", *args)
                fill = self.run_cli(directory, "forms", "fill", *args, "--out", "filled.pdf")
                self.assertEqual((directory / SOURCE).read_bytes(), source)
                if not flags:
                    for call in (valid, fill):
                        self.assertEqual(call.returncode, INVALID_INPUT)
                        self.assertEqual(json.loads(call.stdout)["errors"][0]["code"], "invalid_choice")
                    self.assertFalse((directory / "filled.pdf").exists())
                    continue
                self.assertEqual(valid.returncode, 0, valid.stdout)
                self.assertEqual(fill.returncode, 0, fill.stdout)
                result = self.run_cli(directory, "forms", "flatten", "filled.pdf", "--out", OUTPUT)
                self.assertEqual(result.returncode, 0, result.stdout)

    def test_consistent_radio_states_are_flattened(self):
        self.accept_documents(
            {
                "distinct on states": radio_pdf("Yes", ("Yes", "Off"), offered=("Yes", "No")),
                "nothing selected": radio_pdf("Off", ("Off", "Off")),
                "first of two equal on states": radio_pdf("Yes", ("Yes", "Off")),
                "second of two equal on states": radio_pdf("Yes", ("Off", "Yes")),
                "equal on states in unison": radio_pdf(
                    "Yes", ("Yes", "Yes"), flags=RADIOS_IN_UNISON
                ),
            }
        )

    def test_inconsistent_radio_states_are_refused(self):
        self.refuse_documents(
            {
                "value that no widget offers": radio_pdf("Unknown", ("Off", "Off")),
                "two selected without unison": radio_pdf("Yes", ("Yes", "Yes")),
            }
        )


if __name__ == "__main__":
    unittest.main()
