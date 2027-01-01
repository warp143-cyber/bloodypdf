"""End to end tests for checkbox, radio, combo and list values set by forms fill.

Saved files are checked through forms inspect and through a small reader that follows the
incremental xref chain without using the CLI. BLOODYPDF_CLI must name the executable under
test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple, Optional

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path, page
from test_preservation import Ref, decode_text, parse, require

INVALID_INPUT = 3

NO_TOGGLE_TO_OFF = 1 << 14
RADIO = 1 << 15
COMBO = 1 << 17

SOURCE = "input form.pdf"
VALUES = "values.json"
OUTPUT = "filled form.pdf"

# Object numbers in selection_pdf.
FORM = 4
FONT = 5
ON_STREAM = 6
OFF_STREAM = 7
CHECKBOX = 8
RADIO_FIELD = 9
RED = 10
BLUE = 11
COMBO_FIELD = 12
LIST_FIELD = 13
TEXT_FIELD = 14
LINK = 15
CHOICE_STREAM = 16

OPTIONS = "/Opt [[(code-no) (Norway)] [(code-se) (Sweden)] [(code-dk) (Denmark)]]"
LABELS = {"code-no": "Norway", "code-se": "Sweden", "code-dk": "Denmark"}
INITIAL = {
    "agree": "Off",
    "color": "red",
    "country": "code-no",
    "region": "code-no",
    "note": "Keep me",
}

XREF_START = re.compile(rb"xref\s+")
XREF_SUBSECTION = re.compile(
    rb"(\d+) (\d+) *\r?\n((?:\d{10} \d{5} [nf](?: \r| \n|\r\n))*)\s*"
)
XREF_ENDING = re.compile(rb"startxref\s+(\d+)\s+%%EOF\s*\Z")
STREAM_START = re.compile(rb"\s*stream\r?\n")
STREAM_END = re.compile(rb"\s*endstream\b")
OBJECT_END = re.compile(rb"\s*endobj\b")
CONTENT_STRING = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>", re.DOTALL)
# The band behind the selected list row, and the baseline and text drawn in white on it.
LIST_BAND = re.compile(rb"\n0 0 0\.5 rg\n\S+ (\S+) \S+ (\S+) re\nf\n")
LIST_SELECTED = re.compile(rb"\n1 g\n\S+ (\S+) Td\n(<[0-9A-F]+>) Tj\n")


def form_stream(content, resources=""):
    return (
        "<< /Type /XObject /Subtype /Form /BBox [0 0 80 20]"
        f" /Resources << {resources} >> /Length {len(content)} >>"
        f"\nstream\n{content}\nendstream"
    )


def widget(bottom, entries, height=20, left=10):
    return (
        "<< /Type /Annot /Subtype /Widget /F 4 /P 3 0 R"
        f" /Rect [{left} {bottom} {left + 80} {bottom + height}] {entries} >>"
    )


def button_states(*names):
    """Returns an appearance entry with one normal stream for each named state."""
    normal = " ".join(
        f"/{name} {OFF_STREAM if name == 'Off' else ON_STREAM} 0 R" for name in names
    )
    return f"/AP << /N << {normal} >> >>"


def checkbox(*names, state="Off"):
    return widget(10, f"/FT /Btn /T (agree) /V /{state} /AS /{state} {button_states(*names)}")


def radio_owner(flags=RADIO):
    return (
        f"<< /FT /Btn /Ff {flags} /T (color) /V /red /Kids [{RED} 0 R {BLUE} 0 R] >>"
    )


def radio_kid(bottom, state, *names):
    return widget(bottom, f"/Parent {RADIO_FIELD} 0 R /AS /{state} {button_states(*names)}")


def selection_pdf(replaced=None):
    """One page with every selection field, a text field and a link.

    Replaced maps object numbers to bodies that differ from the valid form.
    """
    annotations = [CHECKBOX, RED, BLUE, COMBO_FIELD, LIST_FIELD, TEXT_FIELD, LINK]
    fields = [CHECKBOX, RADIO_FIELD, COMBO_FIELD, LIST_FIELD, TEXT_FIELD]
    choice_appearance = f"/AP << /N {CHOICE_STREAM} 0 R >>"

    def references(numbers):
        return " ".join(f"{number} 0 R" for number in numbers)

    bodies = {
        1: f"<< /Type /Catalog /Pages 2 0 R /AcroForm {FORM} 0 R >>",
        2: "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: page(f"/Annots [{references(annotations)}]"),
        FORM: f"<< /Fields [{references(fields)}] /DA (/Helv 12 Tf 0 g)"
        f" /DR << /Font << /Helv {FONT} 0 R >> >> >>",
        FONT: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        " /Encoding /WinAnsiEncoding >>",
        ON_STREAM: form_stream("0 g 4 4 12 12 re f"),
        OFF_STREAM: form_stream("0 G 4 4 12 12 re S"),
        CHECKBOX: checkbox("Yes", "Off"),
        RADIO_FIELD: radio_owner(),
        RED: radio_kid(40, "red", "red", "Off"),
        BLUE: radio_kid(70, "Off", "blue", "Off"),
        COMBO_FIELD: widget(
            100,
            f"/FT /Ch /Ff {COMBO} /T (country) {OPTIONS} /V (code-no)"
            f" /DA (/Helv 12 Tf 0 g) {choice_appearance}",
        ),
        LIST_FIELD: widget(
            130,
            f"/FT /Ch /T (region) {OPTIONS} /V (code-no) /I [0]"
            f" /DA (/Helv 12 Tf 0 g) {choice_appearance}",
        ),
        TEXT_FIELD: widget(160, "/FT /Tx /T (note) /V (Keep me) /DA (/Helv 12 Tf 0 g)"),
        LINK: "<< /Type /Annot /Subtype /Link /Rect [100 10 120 30] /Border [0 0 0] >>",
        CHOICE_STREAM: form_stream(
            "/Tx BMC q BT /Helv 12 Tf 0 g 2 5 Td (Norway) Tj ET Q EMC",
            f"/Font << /Helv {FONT} 0 R >>",
        ),
    }
    changes = replaced or {}
    require(changes.keys() <= bodies.keys(), "a replaced object does not exist")
    bodies.update(changes)
    return build_pdf([bodies[number] for number in range(1, len(bodies) + 1)])


class Body(NamedTuple):
    value: object
    stream: Optional[bytes]


def read_object(data, number, offset):
    """Reads one object. The stream length decides where the stream ends."""
    header = re.compile(rb"%d\s+0\s+obj\b" % number).match(data, offset)
    require(header, f"the xref offset of object {number} is wrong")
    value, at = parse(data, header.end())
    stream = None
    start = STREAM_START.match(data, at)
    if start:
        require(isinstance(value, dict), f"stream {number} has no dictionary")
        length = value.get("Length")
        require(isinstance(length, int) and length >= 0, f"stream {number} has no direct length")
        stream = data[start.end() : start.end() + length]
        end = STREAM_END.match(data, start.end() + length)
        require(end, f"the length of stream {number} is wrong")
        at = end.end()
    require(OBJECT_END.match(data, at), f"object {number} does not end")
    return Body(value, stream)


def read_xref(data, at):
    """Returns the offsets of one classic section and its trailer. Free entries are None."""
    start = XREF_START.match(data, at)
    require(start, "an xref offset does not lead to a classic section")
    at = start.end()
    offsets = {}
    while subsection := XREF_SUBSECTION.match(data, at):
        first, count = int(subsection[1]), int(subsection[2])
        fields = subsection[3].split()
        require(len(fields) == 3 * count, "an xref subsection has the wrong number of entries")
        rows = zip(fields[::3], fields[1::3], fields[2::3])
        for number, (offset, generation, kind) in enumerate(rows, start=first):
            require(number not in offsets, f"one xref section repeats object {number}")
            require(kind == b"f" or generation == b"00000", f"object {number} is not generation 0")
            offsets[number] = int(offset) if kind == b"n" else None
        at = subsection.end()
    require(data.startswith(b"trailer", at), "an xref section has no trailer")
    trailer, _ = parse(data, at + len(b"trailer"))
    return offsets, trailer


def latest_objects(data):
    """Returns the newest body of each object by following Prev from the last section."""
    ending = XREF_ENDING.search(data)
    require(ending, "the file does not end with its xref offset")
    at = int(ending[1])
    offsets = {}
    visited = set()
    size = None
    while at is not None:
        require(at not in visited, "the xref chain is cyclic")
        visited.add(at)
        section, trailer = read_xref(data, at)
        if size is None:
            size = trailer.get("Size")
            require(trailer.get("Root") == Ref(1), "the newest trailer lost the catalog")
        for number, offset in section.items():
            offsets.setdefault(number, offset)
        at = trailer.get("Prev")
    require(size == max(offsets) + 1, "the newest trailer has the wrong size")
    return {
        number: read_object(data, number, offset)
        for number, offset in offsets.items()
        if offset is not None
    }


def stream_content(body):
    """Returns the decoded bytes of a content stream."""
    if "Filter" not in body.value:
        return body.stream
    require(body.value["Filter"] == "FlateDecode", "an appearance has an unexpected filter")
    return zlib.decompress(body.stream)


def shown_text(body):
    """Joins the strings of a content stream."""
    return "".join(
        parse(match[0])[0].decode("cp1252")
        for match in CONTENT_STRING.finditer(stream_content(body))
    )


class FormSelectionTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def contents(self):
        return {path.name: path.read_bytes() for path in self.directory.iterdir()}

    def run_cli(self, *args):
        return subprocess.run(
            [str(self.cli), "forms", *args],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def run_fill(self, source, values):
        """Starts from a directory without output and returns the result and that directory."""
        (self.directory / OUTPUT).unlink(missing_ok=True)
        (self.directory / SOURCE).write_bytes(source)
        (self.directory / VALUES).write_text(json.dumps(values), encoding="utf-8")
        before = self.contents()
        result = self.run_cli("fill", SOURCE, "--values", VALUES, "--out", OUTPUT, "--json")
        return result, before

    def fill(self, source, values):
        """Returns the saved bytes after checking the report and the incremental update."""
        result, before = self.run_fill(source, values)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        after = self.contents()
        self.assertIn(OUTPUT, after)
        saved = after.pop(OUTPUT)
        self.assertEqual(after, before, "the command changed another file")

        report = json.loads(result.stdout)
        self.assertEqual(list(report), ["outcome", "output", "bytes"])
        self.assertEqual(report["outcome"], "saved")
        self.assertEqual(Path(report["output"]).name, OUTPUT)
        self.assertEqual(report["bytes"], len(saved))
        self.assertTrue(saved.startswith(source), "the previous content is not preserved")
        self.assertGreater(len(saved), len(source))
        return saved

    def refuse(self, source, values, field, code="invalid_choice"):
        """Checks that a refused change set leaves no file and does not repeat its values."""
        result, before = self.run_fill(source, values)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, INVALID_INPUT, output)
        self.assertEqual(self.contents(), before, "a refused fill changed its directory")
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout), {
            "valid": False, "errors": [{"name": field, "code": code}],
        })
        return output

    def inspected(self, name=OUTPUT):
        """Maps each field name to the value that all of its widgets report."""
        result = self.run_cli("inspect", name, "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        found = {}
        for field in json.loads(result.stdout)["fields"]:
            value = found.setdefault(field["name"], field["value"])
            self.assertEqual(field["value"], value, "widgets of one field disagree")
        return found

    def assert_values(self, **changes):
        """Compares forms inspect with the initial values and the given changes.

        A button that is off may report Off or no value.
        """
        found = self.inspected()
        for name in ("agree", "color"):
            if found.get(name, "missing") is None:
                found[name] = "Off"
        self.assertEqual(found, {**INITIAL, **changes})

    def assert_only_changed(self, source, saved, numbers, entries):
        """Checks that existing objects differ only in the named entries of the given objects.

        The form dictionary itself is exempt because a writer may update NeedAppearances.
        """
        old, new = latest_objects(source), latest_objects(saved)
        for number, body in old.items():
            if number == FORM:
                self.assertEqual(new[number].value["Fields"], body.value["Fields"])
            elif number not in numbers:
                self.assertEqual(new[number], body, f"object {number} changed")
            else:
                kept = [
                    {key: item for key, item in version[number].value.items() if key not in entries}
                    for version in (old, new)
                ]
                self.assertEqual(kept[1], kept[0], f"object {number} lost unrelated entries")

    def assert_button_value(self, field, expected):
        allowed = (None, "Off") if expected == "Off" else (expected,)
        self.assertIn(field.value.get("V"), allowed)

    def test_source_is_valid(self):
        (self.directory / SOURCE).write_bytes(selection_pdf())
        self.assertEqual(self.inspected(SOURCE), INITIAL)

    def test_checkbox_is_set_and_reset(self):
        source = selection_pdf()
        for state in ("Yes", "Off"):
            with self.subTest(state=state):
                saved = self.fill(source, {"agree": state})
                self.assert_values(agree=state)
                field = latest_objects(saved)[CHECKBOX]
                self.assert_button_value(field, state)
                self.assertEqual(field.value["AS"], state)
                self.assert_only_changed(source, saved, {CHECKBOX}, {"V", "AS"})
            source = saved

    def test_radio_states_follow_the_selected_value(self):
        source = selection_pdf()
        cases = (("blue", "Off", "blue"), ("red", "red", "Off"), ("Off", "Off", "Off"))
        for value, red, blue in cases:
            with self.subTest(value=value):
                saved = self.fill(source, {"color": value})
                self.assert_values(color=value)
                objects = latest_objects(saved)
                self.assert_button_value(objects[RADIO_FIELD], value)
                self.assertEqual(objects[RED].value["AS"], red)
                self.assertEqual(objects[BLUE].value["AS"], blue)
                for kid in (RED, BLUE):
                    self.assertNotIn("V", objects[kid].value, "the value belongs to the owner")
                self.assert_only_changed(source, saved, {RADIO_FIELD, RED, BLUE}, {"V", "AS"})
            source = saved

    def test_radio_that_must_stay_selected(self):
        source = selection_pdf({RADIO_FIELD: radio_owner(RADIO | NO_TOGGLE_TO_OFF)})
        self.fill(source, {"color": "blue"})
        self.assert_values(color="blue")
        self.refuse(source, {"color": "Off"}, "color", "required")

    def test_choices_store_the_export_value_and_show_the_label(self):
        for name, number in (("country", COMBO_FIELD), ("region", LIST_FIELD)):
            source = selection_pdf()
            for index, value in ((1, "code-se"), (2, "code-dk"), (0, "code-no")):
                with self.subTest(field=name, value=value):
                    saved = self.fill(source, {name: value})
                    self.assert_values(**{name: value})
                    objects = latest_objects(saved)
                    field = objects[number].value
                    self.assertEqual(decode_text(field["V"]), value)
                    entries = {"V", "I", "AP"}
                    if number == LIST_FIELD:
                        # A stale index would make viewers highlight the previous option.
                        self.assertEqual(field["I"], [index])
                        # Only one row fits, so the list scrolls to the selection.
                        self.assertEqual(field["TI"], index)
                        entries.add("TI")
                    self.assert_choice_appearance(objects, field, value)
                    self.assert_only_changed(source, saved, {number}, entries)
                source = saved

    def normal_appearance(self, objects, field):
        appearance = field["AP"]
        if isinstance(appearance, Ref):
            appearance = objects[appearance.number].value
        self.assertIsInstance(appearance["N"], Ref)
        normal = objects[appearance["N"].number]
        self.assertIsNotNone(normal.stream)
        self.assertEqual(normal.value.get("Subtype"), "Form")
        self.assertEqual(len(normal.value["BBox"]), 4)
        return normal

    def assert_choice_appearance(self, objects, field, value):
        text = shown_text(self.normal_appearance(objects, field))
        self.assertIn(LABELS[value], text)
        self.assertNotIn(value, text, "the export value is shown instead of the label")

    def assert_list_rows(self, objects, field, rows, value):
        """Checks the drawn labels in order and that only the selected one is highlighted."""
        normal = self.normal_appearance(objects, field)
        self.assertEqual(shown_text(normal), "".join(LABELS[row] for row in rows))
        content = stream_content(normal)
        bands, selected = LIST_BAND.findall(content), LIST_SELECTED.findall(content)
        self.assertEqual((len(bands), len(selected)), (1, 1), content)
        baseline, text = selected[0]
        self.assertEqual(parse(text)[0].decode("cp1252"), LABELS[value])
        bottom, height = map(float, bands[0])
        self.assertGreaterEqual(bottom, 0)
        self.assertLess(bottom, float(baseline))
        self.assertLess(float(baseline), bottom + height)

    def test_lists_scroll_only_as_far_as_needed(self):
        # A row is 14.64 points high at size 12, so the heights fit one, two and all rows.
        values = list(LABELS)
        cases = {20: (0, 1, 2), 30: (0, 0, 1), 60: (0, 0, 0)}
        visible = {20: 1, 30: 2, 60: 3}
        for height, tops in cases.items():
            source = selection_pdf({
                LIST_FIELD: widget(
                    40,
                    f"/FT /Ch /T (region) {OPTIONS} /V (code-no) /I [0] /TI 2",
                    height=height,
                    left=110,
                ),
            })
            for index, (value, top) in enumerate(zip(values, tops)):
                with self.subTest(height=height, value=value):
                    saved = self.fill(source, {"region": value})
                    self.assert_values(region=value)
                    objects = latest_objects(saved)
                    field = objects[LIST_FIELD].value
                    self.assertEqual(field["I"], [index])
                    self.assertEqual(field["TI"], top)
                    rows = values[top : top + visible[height]]
                    self.assert_list_rows(objects, field, rows, value)
                    self.assert_only_changed(source, saved, {LIST_FIELD}, {"V", "I", "TI", "AP"})

    def test_list_widgets_of_one_field_share_the_furthest_scroll(self):
        tall, short = COMBO_FIELD, TEXT_FIELD
        source = selection_pdf({
            3: page(f"/Annots [{tall} 0 R {short} 0 R]"),
            FORM: f"<< /Fields [{LIST_FIELD} 0 R] /DA (/Helv 12 Tf 0 g)"
            f" /DR << /Font << /Helv {FONT} 0 R >> >> >>",
            LIST_FIELD: f"<< /FT /Ch /T (region) {OPTIONS} /V (code-no) /I [0]"
            f" /Kids [{tall} 0 R {short} 0 R] >>",
            tall: widget(100, f"/Parent {LIST_FIELD} 0 R", height=60),
            short: widget(40, f"/Parent {LIST_FIELD} 0 R", height=30),
        })
        saved = self.fill(source, {"region": "code-dk"})
        self.assertEqual(self.inspected(), {"region": "code-dk"})
        objects = latest_objects(saved)
        owner = objects[LIST_FIELD].value
        self.assertEqual((owner["I"], owner["TI"]), ([2], 1))
        for number in (tall, short):
            with self.subTest(widget=number):
                field = objects[number].value
                self.assertTrue(field.keys().isdisjoint({"V", "I", "TI"}))
                self.assert_list_rows(objects, field, ["code-se", "code-dk"], "code-dk")
        self.assert_only_changed(
            source, saved, {LIST_FIELD, tall, short}, {"V", "I", "TI", "AP"}
        )

    def test_all_selections_are_saved_together(self):
        source = selection_pdf()
        values = {"agree": "Yes", "color": "blue", "country": "code-se", "region": "code-dk"}
        saved = self.fill(source, values)
        self.assert_values(**values)
        objects = latest_objects(saved)
        states = [objects[number].value["AS"] for number in (CHECKBOX, RED, BLUE)]
        self.assertEqual(states, ["Yes", "Off", "blue"])
        for number, name in ((COMBO_FIELD, "country"), (LIST_FIELD, "region")):
            self.assert_choice_appearance(objects, objects[number].value, values[name])
        region = objects[LIST_FIELD].value
        self.assertEqual((region["I"], region["TI"]), ([2], 2))
        self.assertNotIn("TI", objects[COMBO_FIELD].value)
        self.assert_only_changed(
            source,
            saved,
            {CHECKBOX, RADIO_FIELD, RED, BLUE, COMBO_FIELD, LIST_FIELD},
            {"V", "AS", "I", "TI", "AP"},
        )

    def test_values_that_are_not_offered_are_rejected(self):
        source = selection_pdf()
        entered = "private-entry"
        for name in ("agree", "color", "country", "region"):
            with self.subTest(field=name):
                self.assertNotIn(entered, self.refuse(source, {name: entered}, name))
        for name in ("country", "region"):
            with self.subTest("label instead of export value", field=name):
                self.refuse(source, {name: "Sweden"}, name)

    def test_one_invalid_value_rejects_the_whole_change_set(self):
        values = {"agree": "Yes", "country": "code-se", "region": "private-entry"}
        self.refuse(selection_pdf(), values, "region")

    def test_absent_off_state_draws_nothing(self):
        import pymupdf

        source = selection_pdf({
            CHECKBOX: checkbox("Yes", state="Yes"),
            RED: radio_kid(40, "red", "red"),
        })
        saved = self.fill(source, {"agree": "Off", "color": "blue"})
        updated = latest_objects(saved)
        self.assertEqual(updated[RED].value["AS"], "Off")
        self.assertEqual(updated[BLUE].value["AS"], "blue")
        self.assertEqual(updated[CHECKBOX].value["AS"], "Off")
        self.assert_values(agree="Off", color="blue")
        with pymupdf.open(stream=saved, filetype="pdf") as document:
            page = document[0]
            widgets = {widget.xref: widget.rect for widget in page.widgets()}
            for number in (CHECKBOX, RED, BLUE):
                pixels = page.get_pixmap(clip=widgets[number], colorspace=pymupdf.csGRAY)
                self.assertEqual(min(pixels.samples) < 128, number == BLUE, number)

    def test_missing_selected_state_appearances_are_refused(self):
        # Without a selectable appearance the requested choice is unavailable.
        cases = {
            "checkbox without Yes": ({CHECKBOX: checkbox("Off")}, {"agree": "Yes"}),
            "selected radio without its state": (
                {BLUE: radio_kid(70, "Off", "Off")},
                {"color": "blue"},
            ),
        }
        for label, (replaced, values) in cases.items():
            with self.subTest(label):
                self.refuse(selection_pdf(replaced), values, next(iter(values)))


class LatestObjectsTest(unittest.TestCase):
    """Shows that the reader prefers new bodies and notices a broken update."""

    def updated(self, length):
        """Replaces the On stream with six bytes that look like the end of an object."""
        source = selection_pdf()
        previous = int(XREF_ENDING.search(source)[1])
        body = b"%d 0 obj\n<< /Length %d >>\nstream\nendobj\nendstream\nendobj\n" % (
            ON_STREAM,
            length,
        )
        xref_at = len(source) + len(body)
        return source + body + (
            b"xref\n%d 1\n%010d 00000 n \n"
            b"trailer\n<< /Size %d /Root 1 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n"
            % (ON_STREAM, len(source), CHOICE_STREAM + 1, previous, xref_at)
        )

    def test_newest_body_wins(self):
        old, new = latest_objects(selection_pdf()), latest_objects(self.updated(6))
        self.assertEqual(new.pop(ON_STREAM), Body({"Length": 6}, b"endobj"))
        old.pop(ON_STREAM)
        self.assertEqual(new, old)

    def test_wrong_stream_length_is_noticed(self):
        with self.assertRaisesRegex(AssertionError, "length of stream"):
            latest_objects(self.updated(3))


if __name__ == "__main__":
    unittest.main()
