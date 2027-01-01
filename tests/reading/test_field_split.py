"""End to end tests for form fields that split --before divides between two parts.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_chapter_graph import present
from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import Document, decode_text
from test_split_bookmarks import marker, page_markers

SOURCE = "input file.pdf"
APPEARANCE = "/Helv 12 Tf 1 0 0 rg"
OPTIONS = ("One", "Two")
WIDGETS = ("WidgetOne", "WidgetTwo")


def stream(text, entries=""):
    return f"<< /Length {len(text)} {entries} >>\nstream\n{text}\nendstream"


def widget(name, page, entries):
    return (
        "<< /Type /Annot /Subtype /Widget /F 4 /Rect [10 10 90 30]"
        f" /NM ({name}) /P {page} 0 R {entries} >>"
    )


def form_pdf(annotations, form, extras):
    """Two pages, objects 3 and 4, with one annotation each. The extras start at object 9.

    The page font is separate, so the pages never supply the form fonts 5 and 6.
    """

    def page(content, annotation):
        return (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font"
            " << /F0 << /Type /Font /Subtype /Type1 /BaseFont /Courier >> >> >>"
            f" /Contents {content} 0 R /Annots [{annotation}] >>"
        )

    first, second = annotations
    return build_pdf(
        [
            f"<< /Type /Catalog /Pages 2 0 R /AcroForm << {form} >> >>",
            "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            page(7, first),
            page(8, second),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
            " /FirstChar 65 /LastChar 67 /Widths [667 667 722] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /ZapfDingbats >>",
            *(stream(f"BT /F0 12 Tf 20 150 Td ({marker(n)}) Tj ET") for n in (1, 2)),
            *extras,
        ]
    )


def button_pdf(field_state="", widget_state=""):
    """One button field whose options match its widgets on pages 1 and 2.

    The states are extra entries for the field and for the widget of page 2.
    """
    return form_pdf(
        ("10 0 R", "11 0 R"),
        "/Fields [9 0 R] /NeedAppearances true",
        [
            "<< /FT /Btn /T (choice) /Opt [(One) (Two)] /Kids [10 0 R 11 0 R]"
            f" {field_state} >>",
            widget("WidgetOne", 3, "/Parent 9 0 R"),
            widget("WidgetTwo", 4, f"/Parent 9 0 R {widget_state}"),
        ],
    )


def delivery_pdf(state, inherited=False, second="Courier"):
    """Two named radio buttons share a field without a positional Opt array.

    `second` is the value of the unselected button on page 2.
    """
    appearance = "/Type /XObject /Subtype /Form /BBox [0 0 80 20] /Resources << >>"
    selected = "Off" if "/V /Off" in state else "Pickup"
    field_type = "/Parent 14 0 R" if inherited else "/FT /Btn"
    parent = ["<< /FT /Btn /T (Order) /Kids [9 0 R] >>"] if inherited else []
    return form_pdf(
        ("10 0 R", "11 0 R"),
        "/Fields [14 0 R]" if inherited else "/Fields [9 0 R]",
        [
            f"<< {field_type} /Ff 32768 /T (Delivery) {state} /Kids [10 0 R 11 0 R] >>",
            widget("WidgetOne", 3, f"/Parent 9 0 R /AS /{selected} /AP << /N << /Off 12 0 R /Pickup 13 0 R >> >>"),
            widget("WidgetTwo", 4, f"/Parent 9 0 R /AS /Off /AP << /N << /Off 12 0 R /{second} 13 0 R >> >>"),
            stream("1 1 14 14 re S", appearance),
            stream("1 1 14 14 re S 4 4 8 8 re f", appearance),
            *parent,
        ],
    )


def marked_pdf(field="", first="/AS /Pickup", second="/AS /Off", groups=False, values=("Pickup", "Pickup"), drawn=(1, 1), own_type=False, entry="", flags=(4, 4), marks=(13, 13), one_stream=False, layer="", kind=32768):
    """Two buttons whose own states decide what a reader sees, whatever the field value says.

    With `groups`, each button hangs below an extra parent without a name. A zero in
    `drawn` leaves that button without an appearance. With `own_type`, only the buttons
    say that they are buttons. `entry` is an extra entry of both and `layer` one of the
    second. `flags` holds the annotation flags, `marks` the stream that each button draws
    when it is on and `kind` the field flags. With `one_stream`, no state chooses it.
    """
    appearance = "/Type /XObject /Subtype /Form /BBox [0 0 80 20] /Resources << >>"
    above = ("14 0 R", "15 0 R") if groups else ("9 0 R", "9 0 R")
    shared, own = ("", f"/FT /Btn /Ff {kind}") if own_type else (f"/FT /Btn /Ff {kind}", "")
    buttons = []
    for i, (name, parent, state) in enumerate(zip(WIDGETS, above, (first, second))):
        states = f"{marks[i]} 0 R" if one_stream else f"<< /Off 12 0 R /{values[i]} {marks[i]} 0 R >>"
        entries = f"/Parent {parent} {state} {own} {entry} {layer * i}" + f" /AP << /N {states} >>" * drawn[i]
        buttons.append(widget(name, 3 + i, entries).replace("/F 4 ", f"/F {flags[i]} "))
    below = "14 0 R 15 0 R" if groups else "10 0 R 11 0 R"
    return form_pdf(
        ("10 0 R", "11 0 R"),
        "/Fields [9 0 R]",
        [
            f"<< {shared} /T (Delivery) {field} /Kids [{below}] >>",
            *buttons,
            stream("1 1 14 14 re S", appearance),
            stream("1 1 14 14 re S 4 4 8 8 re f", appearance),
            "<< /Parent 9 0 R /Kids [10 0 R] >>",
            "<< /Parent 9 0 R /Kids [11 0 R] >>",
            "16 0 R",
            "<< /Type /OCG /Name (Notes) >>",
        ],
    )


def sibling_buttons_pdf():
    """Two separate checkboxes inherit their value and default from a common parent."""
    appearance = "/Type /XObject /Subtype /Form /BBox [0 0 80 20] /Resources << >>"
    states = "/AS /Pickup /AP << /N << /Off 12 0 R /Pickup 13 0 R >> >>"
    return form_pdf(
        ("10 0 R", "11 0 R"),
        "/Fields [14 0 R]",
        [
            "<< /Parent 14 0 R /T (Delivery) /Kids [10 0 R] >>",
            widget("WidgetOne", 3, f"/Parent 9 0 R {states}"),
            widget("WidgetTwo", 4, f"/Parent 15 0 R {states}"),
            stream("1 1 14 14 re S", appearance),
            stream("1 1 14 14 re S 4 4 8 8 re f", appearance),
            "<< /FT /Btn /T (Order) /Kids [9 0 R 15 0 R] /V /Pickup /DV /Pickup >>",
            "<< /Parent 14 0 R /T (Billing) /Kids [11 0 R] >>",
        ],
    )


def direct_widget_pdf():
    """The widget of page 1 is direct. The Kids of its parent list only the one of page 2."""
    return form_pdf(
        (widget("WidgetOne", 3, "/Parent 9 0 R"), "10 0 R"),
        "/Fields [9 0 R] /NeedAppearances true",
        [
            "<< /FT /Tx /T (shared) /V (ABC) /Kids [10 0 R] >>",
            widget("WidgetTwo", 4, "/Parent 9 0 R"),
        ],
    )


def font_pdf():
    """One text field per page. Each appearance stream also names the default font."""
    text = f"/Tx BMC BT {APPEARANCE} 2 5 Td (ABC) Tj ET EMC"
    entries = (
        "/Type /XObject /Subtype /Form /BBox [0 0 80 20]"
        " /Resources << /Font << /Helv 5 0 R >> >>"
    )
    return form_pdf(
        ("9 0 R", "10 0 R"),
        f"/Fields [9 0 R 10 0 R] /DA ({APPEARANCE})"
        " /DR << /Font << /Helv 5 0 R /ZaDb 6 0 R >> >>",
        [
            widget("WidgetOne", 3, "/FT /Tx /T (first) /V (ABC) /AP << /N 11 0 R >>"),
            widget("WidgetTwo", 4, "/FT /Tx /T (second) /V (ABC) /AP << /N 12 0 R >>"),
            stream(text, entries),
            stream(text, entries),
        ],
    )


def font_pdf_without_appearances(appearance=APPEARANCE):
    """The fields and default fonts of font_pdf, with the appearances left to the viewer."""
    return form_pdf(
        ("9 0 R", "10 0 R"),
        f"/Fields [9 0 R 10 0 R] /DA ({appearance}) /NeedAppearances true"
        " /DR << /Font << /Helv 5 0 R /ZaDb 6 0 R >> >>",
        [
            widget("WidgetOne", 3, "/FT /Tx /T (first) /V (ABC)"),
            widget("WidgetTwo", 4, "/FT /Tx /T (second) /V (ABC)"),
        ],
    )


def fonts(document, resources):
    """Resolves the fonts of a resource dictionary and their direct or indirect entries."""
    found = document.get(document.get(resources)["Font"])
    return {
        name: {key: document.get(value) for key, value in document.get(font).items()}
        for name, font in found.items()
    }


class FieldSplitTest(unittest.TestCase):
    maxDiff = None

    def run_split(self, directory, source):
        """Writes the source into the directory and splits it before page 2."""
        self.assertEqual(present(source, WIDGETS), set(WIDGETS))
        (directory / SOURCE).write_bytes(source)
        return subprocess.run(
            [str(cli_path()), "split", SOURCE, "--before", "2"]
            + ["--output-dir", "parts", "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def refuse(self, source):
        """Checks that the split is refused and leaves only the unchanged source behind."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = self.run_split(directory, source)
            self.assertEqual(result.returncode, INVALID_INPUT, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout or result.stderr)["reason"], "unsupported_pdf")
            self.assertEqual([path.name for path in directory.iterdir()], [SOURCE])
            self.assertEqual((directory / SOURCE).read_bytes(), source)

    def split(self, source):
        """Splits before page 2 and checks that each part holds only its page and widget."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = self.run_split(directory, source)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
            parts = [path.read_bytes() for path in sorted((directory / "parts").iterdir())]
        self.assertEqual(len(parts), 2)
        for number, (data, name) in enumerate(zip(parts, WIDGETS), start=1):
            self.assertEqual(page_markers(data), [marker(number)])
            self.assertEqual(present(data, WIDGETS), {name})
        return [Document(data) for data in parts]

    def prepare(self, source, pages):
        """Returns the exit code after checking that only success leaves a copy behind."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / SOURCE).write_bytes(source)
            result = subprocess.run(
                [cli_path(), "prepare", "--pages", pages, SOURCE, "--output", "Delivery.pdf", "--json"],
                cwd=directory, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                timeout=TIMEOUT_SECONDS, check=False,
            )
            report = json.loads(result.stdout or result.stderr)
            if result.returncode:
                self.assertEqual(report["reason"], "unsupported_pdf")
            names = {path.name for path in directory.iterdir()}
            self.assertEqual(names, {SOURCE} if result.returncode else {SOURCE, "Delivery.pdf"})
            self.assertEqual((directory / SOURCE).read_bytes(), source)
            return result.returncode

    def local_widget(self, part):
        [(_, annotation)] = part.annotations("Widget")
        return part.get(annotation)

    def test_button_keeps_only_the_local_option(self):
        for part, option in zip(self.split(button_pdf()), OPTIONS):
            with self.subTest(option=option):
                [root] = part.get(part.get(part.catalog["AcroForm"])["Fields"])
                field = part.get(root)
                self.assertEqual(field["FT"], "Btn")
                self.assertEqual(len(part.get(field["Kids"])), 1)
                self.assertEqual(self.local_widget(part)["Parent"], root)
                options = [decode_text(part.get(item)) for item in part.get(field["Opt"])]
                self.assertEqual(options, [option])

    def test_named_radio_selection_cannot_outlive_its_widget(self):
        for state in ("/V /Pickup", "/V /Off /DV /Pickup"):
            with self.subTest(state=state):
                self.refuse(delivery_pdf(state))
        # Both buttons export Pickup, but only the one on page 1 is selected.
        self.refuse(delivery_pdf("/V /Pickup", second="Pickup"))

    def test_unselected_buttons_with_equal_values_can_be_split(self):
        for part in self.split(delivery_pdf("/V /Off /DV /Pickup", second="Pickup")):
            self.assertEqual(self.local_widget(part)["AS"], "Off")

    def test_marked_button_cannot_disappear_whatever_the_field_says(self):
        both = "/AS /Pickup"
        cases = {
            "no value": {},
            "value Off": {"field": "/V /Off"},
            "another value": {"field": "/V /Pickup", "first": "/AS /Courier", "values": ("Courier", "Pickup")},
            "invalid options": {"field": "/V /Pickup /Opt (test)"},
            "looping options": {"field": "/V /Pickup /Opt 16 0 R"},
            "unnamed groups": {"field": "/V /Pickup", "groups": True},
            "type on the buttons": {"own_type": True},
            "empty list of kids": {"entry": "/Kids []"},
            "list with an empty kid": {"entry": "/Kids [<< >>]"},
            "empty names": {"entry": "/T ()"},
            "no drawn mark left": {"second": both, "values": ("Pickup", "Courier")},
            "no appearance left": {"second": both, "drawn": (1, 0)},
            "no appearances at all": {"drawn": (0, 0)},
            "one stream": {"one_stream": True},
            "one stream for both marks": {"second": both, "one_stream": True, "marks": (13, 12)},
            "hidden button left": {"second": both, "flags": (4, 6)},
            "button left only on paper": {"second": both, "flags": (4, 36)},
            "button left only on screen": {"second": both, "flags": (4, 0)},
            "button left on a layer": {"second": both, "layer": "/OC 17 0 R"},
            "same look in both states": {"second": both, "marks": (13, 12)},
        }
        for name, options in cases.items():
            with self.subTest(name):
                self.refuse(marked_pdf(**options))
                for pages in ("2", "1,2,2"):
                    self.assertEqual(self.prepare(marked_pdf(**options), pages), INVALID_INPUT, pages)
                self.assertEqual(self.prepare(marked_pdf(**options), "1,2"), 0)
        # The same structures save when the other button shows the mark too, or none does.
        for name in ("no value", "value Off", "invalid options", "looping options", "unnamed groups", "type on the buttons", "empty list of kids"):
            for states in ((both, both), ("/AS /Off", "/AS /Off")):
                with self.subTest(name, states=states):
                    options = {**cases[name], "first": states[0], "second": states[1]}
                    parts = self.split(marked_pdf(**options))
                    self.assertEqual(["/AS /" + self.local_widget(part)["AS"] for part in parts], list(states))
        # A visible mark replaces a hidden one. A push button has no answer to lose.
        self.assertEqual(self.prepare(marked_pdf(second=both, flags=(6, 4)), "2"), 0)
        self.assertEqual(self.prepare(marked_pdf(second=both), "1,2,2"), 0)
        self.assertEqual(self.prepare(marked_pdf(second=both, drawn=(0, 0)), "2"), 0)
        for name, options in {
            "both hidden": {"second": both, "flags": (6, 6)},
            "push buttons": {"kind": 65536},
            "push button type on the buttons": {"kind": 65536, "own_type": True},
        }.items():
            with self.subTest(name):
                self.split(marked_pdf(**options))
                self.assertEqual(self.prepare(marked_pdf(**options), "2"), 0)

    def test_checked_copy_must_remain_visible(self):
        """Two widgets hold the same answer. Only a visible one can replace the other."""
        import pymupdf

        appearance = "/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << >>"
        ink = "0 g 1 1 18 18 re f"

        def source(rect, drawing, filters=""):
            # No optional /P on the second widget. Its actual page decides visibility.
            shared = "/Parent 9 0 R /AS /Yes /AP << /N << /Off 12 0 R /Yes"
            second = widget(WIDGETS[1], 4, f"{shared} 14 0 R >> >>")
            return form_pdf(("10 0 R", "11 0 R"), "/Fields [9 0 R]", [
                "<< /FT /Btn /T (Agree) /V /Yes /Kids [10 0 R 11 0 R] >>",
                widget(WIDGETS[0], 3, f"{shared} 13 0 R >> >>"),
                second.replace("[10 10 90 30] /NM", f"[{rect}] /NM").replace("/P 4 0 R", ""),
                stream("q Q", appearance),
                stream(ink, appearance),
                stream(drawing, appearance + filters),
            ])

        def visible(data):
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                result = []
                for page in doc:
                    self.assertEqual(next(page.widgets()).field_value, "Yes")
                    # Exclude the page marker at the top.
                    samples = page.get_pixmap(clip=pymupdf.Rect(0, 100, 200, 200),
                                              colorspace=pymupdf.csGRAY).samples
                    result.append(min(samples) < 120)
                return result

        rect = "10 10 90 30"
        control = source(rect, ink)
        self.assertEqual(visible(control), [True, True])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = self.run_split(folder, control)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual([visible(f.read_bytes()) for f in (folder / "parts").iterdir()],
                             [[True], [True]])
        self.assertEqual(self.prepare(control, "1,2,2"), 0)
        for name, data in (
            ("off page", source("210 10 290 30", ink)),
            ("zero area", source("10 10 10 10", ink)),
            ("same bytes as Off", source(rect, "q Q")),
            ("same decoded bytes as Off", source(rect, "712051>", " /Filter /ASCIIHexDecode")),
        ):
            with self.subTest(name):
                self.assertEqual(visible(data), [True, False])
                self.assertEqual(self.prepare(data, "1"), 0)
                self.assertEqual(self.prepare(data, "1,2"), 0)
                for selection in ("2", "1,2,2"):
                    with self.subTest(selection=selection):
                        self.assertEqual(self.prepare(data, selection), INVALID_INPUT)
                self.refuse(data)

    def test_prepare_cannot_orphan_a_selected_button(self):
        named = delivery_pdf("/V /Pickup")
        nested = delivery_pdf("/V /Pickup", inherited=True)
        equal = delivery_pdf("/V /Pickup", second="Pickup")
        for source, pages, code in [
            (button_pdf(field_state="/V /1"), "1,2", 0),
            (named, "1,2", 0),
            (named, "1", 0),
            (named, "2", INVALID_INPUT),
            (named, "1,2,2", INVALID_INPUT),
            (nested, "1", 0),
            (nested, "2", INVALID_INPUT),
            (nested, "1,2,2", INVALID_INPUT),
            (equal, "1,2", 0),
            (equal, "1", 0),
            (equal, "1,1,2", 0),
            (equal, "2", INVALID_INPUT),
            (equal, "1,2,2", INVALID_INPUT),
            (direct_widget_pdf(), "1,2", INVALID_INPUT),
        ]:
            with self.subTest(pages=pages, nested=source is nested, equal=source is equal), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                (folder / SOURCE).write_bytes(source)
                output = folder / "Delivery.pdf"
                result = subprocess.run(
                    [cli_path(), "prepare", "--pages", pages, SOURCE, "--output", output, "--json"],
                    cwd=folder, capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
                )
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertEqual(output.exists(), code == 0)
                self.assertEqual((folder / SOURCE).read_bytes(), source)

    def test_repeated_pages_keep_sibling_checkbox_values(self):
        source = sibling_buttons_pdf()
        for pages in ("1,2", "1,1,2", "1,2,2"):
            with self.subTest(pages=pages), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                (folder / SOURCE).write_bytes(source)
                output = folder / "Delivery.pdf"
                result = subprocess.run(
                    [cli_path(), "prepare", "--pages", pages, SOURCE, "--output", output, "--json"],
                    cwd=folder, capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
                doc = Document(output.read_bytes())
                roots = doc.get(doc.get(doc.catalog["AcroForm"])["Fields"])
                annotations = doc.annotations("Widget")
                numbers = [int(n) for n in pages.split(",")]
                self.assertEqual(page_markers(output.read_bytes()), [marker(n) for n in numbers])
                self.assertEqual([n for n, _ in annotations], list(range(1, len(numbers) + 1)))
                self.assertEqual(len({doc.get(a)["Parent"] for _, a in annotations}), len(numbers))
                for number, (_, annotation) in zip(numbers, annotations):
                    button = doc.get(annotation)
                    field = doc.get(button["Parent"])
                    self.assertEqual(decode_text(field["T"]), ("Delivery", "Billing")[number - 1])
                    self.assertIn(field["Parent"], roots)
                    parent = doc.get(field["Parent"])
                    self.assertIn(button["Parent"], doc.get(parent["Kids"]))
                    self.assertEqual(doc.get(field["Kids"]), [annotation])
                    self.assertEqual((parent["V"], parent["DV"], button["AS"]), ("Pickup",) * 3)
                    self.assertIn("Pickup", doc.get(doc.get(button["AP"])["N"]))

    def test_numeric_button_state_is_refused(self):
        # The state 1 is an index into Opt and Kids, which a split would renumber.
        # The same field without a state is split in the test above.
        cases = {
            "value": button_pdf(field_state="/V /1"),
            "default value": button_pdf(field_state="/DV /1"),
            "appearance state": button_pdf(widget_state="/AS /1"),
        }
        for label, source in cases.items():
            with self.subTest(state=label):
                Document(source)  # Raises if the fixture itself is malformed.
                self.refuse(source)

    def test_direct_widget_does_not_pull_in_the_omitted_widget(self):
        for part, name in zip(self.split(direct_widget_pdf()), WIDGETS):
            with self.subTest(widget=name):
                self.assertEqual(decode_text(self.local_widget(part)["NM"]), name)

    def test_default_fonts_and_appearance_survive(self):
        source = Document(font_pdf())
        expected = fonts(source, source.catalog["AcroForm"]["DR"])
        for part, name in zip(self.split(font_pdf()), WIDGETS):
            with self.subTest(widget=name):
                form = part.get(part.catalog["AcroForm"])
                self.assertEqual(fonts(part, form["DR"]), expected)

                # The default may stay on the form or move down to the widget.
                local = self.local_widget(part)
                self.assertEqual(decode_text({**form, **local}["DA"]), APPEARANCE)
                normal = part.get(part.get(local["AP"])["N"])
                self.assertEqual(fonts(part, normal["Resources"]), {"Helv": expected["Helv"]})

    def test_equivalent_default_font_tokens_survive_split(self):
        import pymupdf

        for selector in ("/Helv 15", "/H#65lv 15", "/Helv +15", "/Hel#76 +15.0"):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory() as temporary:
                appearance = f"{selector} Tf 1 0 0 rg"
                data = font_pdf_without_appearances(appearance)
                directory = Path(temporary)
                result = self.run_split(directory, data)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((directory / SOURCE).read_bytes(), data)
                copies = sorted((directory / "parts").glob("*.pdf"))
                self.assertEqual(len(copies), 2)
                for path in copies:
                    part = Document(path.read_bytes())
                    form = part.get(part.catalog["AcroForm"])
                    field = {**form, **self.local_widget(part)}
                    self.assertIn("DA", field)
                    self.assertEqual(decode_text(field["DA"]), appearance)
                    with pymupdf.open(path) as pdf:
                        spans = [span for block in pdf[0].get_text("dict")["blocks"]
                                 for line in block.get("lines", []) for span in line["spans"]
                                 if span["text"] == "ABC"]
                        self.assertEqual([(s["size"], s["color"]) for s in spans], [(15, 0xFF0000)])

    def test_default_fonts_survive_without_appearance_streams(self):
        data = font_pdf_without_appearances()
        source = Document(data)
        expected = fonts(source, source.catalog["AcroForm"]["DR"])
        self.assertEqual(set(expected), {"Helv", "ZaDb"})
        self.assertEqual(expected["Helv"]["Widths"], [667, 667, 722])
        for part, name in zip(self.split(data), WIDGETS):
            with self.subTest(widget=name):
                form = part.get(part.catalog["AcroForm"])
                self.assertEqual(fonts(part, form["DR"]), expected)
                local = self.local_widget(part)
                self.assertEqual(decode_text({**form, **local}["DA"]), APPEARANCE)
                self.assertTrue("AP" in local or form.get("NeedAppearances") is True)


if __name__ == "__main__":
    unittest.main()
