"""End to end tests for form field names and defaults when prepare merges files.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple, Optional

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import Document, decode_text
from test_split_bookmarks import marker, page_markers

OUTPUT = "merged file.pdf"


def prepare_arguments(names):
    return ["prepare", *names, "--output", OUTPUT, "--json"]


class FormDefaults(NamedTuple):
    """The AcroForm entries that apply to every field without entries of its own."""

    font: str
    base_font: str
    appearance: str
    alignment: Optional[int]
    need_appearances: bool

    def catalog(self, field, font):
        """Returns a catalog whose form has one root field and one font resource."""
        alignment = "" if self.alignment is None else f" /Q {self.alignment}"
        needed = "true" if self.need_appearances else "false"
        return (
            f"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [{field} 0 R]"
            f" /DR << /Font << /{self.font} {font} 0 R >> >> /DA ({self.appearance})"
            f"{alignment} /NeedAppearances {needed} >> >>"
        )

    def font_object(self):
        return f"<< /Type /Font /Subtype /Type1 /BaseFont /{self.base_font} >>"


PLAIN = FormDefaults("Helv", "Helvetica", "/Helv 12 Tf 0 g", None, True)
LEFT = FormDefaults("Helv", "Helvetica", "/Helv 12 Tf 0 g", 0, False)
RIGHT = FormDefaults("TiRo", "Times-Roman", "/TiRo 10 Tf 1 0 0 rg", 2, True)


def content_stream(number, font):
    content = f"BT /{font} 12 Tf 20 150 Td ({marker(number)}) Tj ET"
    return f"<< /Length {len(content)} >>\nstream\n{content}\nendstream"


def form_pdf(number, name, value, group=None, defaults=PLAIN, entries=""):
    """One marked page with one text field, which is also its own widget.

    The name and value are the raw content of PDF literal strings. A group adds a parent
    field with that name, and entries are added to the text field. Every file uses the
    same object numbers, so references that are not renumbered would cross between files.
    """
    widget = 6 if group is None else 7
    parent = "" if group is None else "/Parent 6 0 R"
    field = (
        "<< /Type /Annot /Subtype /Widget /F 4 /Rect [10 10 90 30] /P 3 0 R"
        f" /FT /Tx /T ({name}) /V ({value}) {parent} {entries} >>"
    )
    group_name = f"/T ({group}) " if group else ""
    groups = [] if group is None else [f"<< {group_name}/Kids [{widget} 0 R] >>"]
    return build_pdf(
        [
            defaults.catalog(field=6, font=4),
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            f" /Resources << /Font << /{defaults.font} 4 0 R >> >>"
            f" /Contents 5 0 R /Annots [{widget} 0 R] >>",
            defaults.font_object(),
            content_stream(number, defaults.font),
            *groups,
            field,
        ]
    )


def shared_field_pdf(numbers, widgets_per_page, defaults):
    """One marked page per number, where every widget is a kid of one text field."""
    page_objects = []
    pages = []
    kids = []
    for number in numbers:
        page = 5 + len(page_objects)
        widgets = range(page + 2, page + 2 + widgets_per_page)
        annotations = " ".join(f"{widget} 0 R" for widget in widgets)
        pages.append(f"{page} 0 R")
        kids.append(annotations)
        page_objects += [
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            f" /Resources << /Font << /{defaults.font} 3 0 R >> >>"
            f" /Contents {page + 1} 0 R /Annots [{annotations}] >>",
            content_stream(number, defaults.font),
        ]
        for index in range(widgets_per_page):
            bottom = 10 + 30 * index
            page_objects.append(
                f"<< /Type /Annot /Subtype /Widget /F 4 /Rect [10 {bottom} 90 {bottom + 20}]"
                f" /P {page} 0 R /Parent 4 0 R >>"
            )
    return build_pdf(
        [
            defaults.catalog(field=4, font=3),
            f"<< /Type /Pages /Kids [{' '.join(pages)}] /Count {len(pages)} >>",
            defaults.font_object(),
            f"<< /FT /Tx /T (Shared) /V (same) /Kids [{' '.join(kids)}] >>",
            *page_objects,
        ]
    )


class MergedFieldsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def read_json(self, *args):
        result = subprocess.run(
            [str(self.cli), *args],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def terminal_fields(self, document, node, parent=None, names=(), value=None):
        """Yields (widget, full name, value) and checks each Parent against the Kids above it."""
        body = document.get(node)
        self.assertEqual(body.get("Parent"), parent, "Kids and Parent disagree")
        if "T" in body:
            names = (*names, decode_text(document.get(body["T"])))
        value = body.get("V", value)
        kids = document.get(body.get("Kids"))
        if kids is None:
            yield node, ".".join(names), decode_text(document.get(value))
            return
        for kid in kids:
            yield from self.terminal_fields(document, kid, node, names, value)

    def merge(self, sources, order, markers):
        """Merges the sources in the given order and returns the document and CLI result."""
        for name, data in sources.items():
            Document(data)  # Raises if the fixture itself is malformed.
            (self.directory / name).write_bytes(data)
        result = self.read_json(*prepare_arguments(order))
        for name, data in sources.items():
            self.assertEqual((self.directory / name).read_bytes(), data)

        merged = (self.directory / OUTPUT).read_bytes()
        self.assertEqual(page_markers(merged), [marker(number) for number in markers])
        return Document(merged), result

    def form_fields(self, document, pages):
        """Checks the widget on each listed page and returns the widgets and their fields."""
        # No widget is listed twice, and each one links back to its own page.
        annotations = document.annotations("Widget")
        self.assertEqual([page for page, _ in annotations], pages)
        widgets = [widget for _, widget in annotations]
        self.assertEqual(len(set(widgets)), len(widgets), "pages share a widget")
        self.assertEqual(
            [document.get(widget).get("P") for widget in widgets],
            [document.pages[page - 1] for page in pages],
        )

        # The form must know exactly the widgets that are on the pages.
        form = document.get(document.catalog["AcroForm"])
        fields = [
            field
            for root in document.get(form["Fields"])
            for field in self.terminal_fields(document, root)
        ]
        self.assertCountEqual([widget for widget, _, _ in fields], widgets)
        self.assertEqual(document.stored("Subtype", "Widget"), set(widgets))
        return widgets, {widget: (name, value) for widget, name, value in fields}

    def field_path(self, document, widget):
        """Returns the widget and the fields above it, ending at the root.

        Call form_fields first, because it checks that the hierarchy is a tree.
        """
        path = [widget]
        while (parent := document.get(path[-1]).get("Parent")) is not None:
            path.append(parent)
        return path

    def check_defaults(self, document, widget, expected):
        """Checks the DA, Q and DR font that apply to a widget, wherever they are stored."""
        levels = [document.get(node) for node in self.field_path(document, widget)]
        levels.append(document.get(document.catalog["AcroForm"]))

        def inherited(key):
            return next((document.get(level[key]) for level in levels if key in level), None)

        appearance = inherited("DA")
        self.assertIsNotNone(appearance, "the field has no default appearance")
        appearance = decode_text(appearance)
        self.assertEqual(appearance.split(), expected.appearance.split())
        alignment = inherited("Q")
        self.assertEqual(
            0 if alignment is None else alignment,
            0 if expected.alignment is None else expected.alignment,
        )

        selected = re.search(r"/(\S+)\s+\S+\s+Tf", appearance)
        self.assertIsNotNone(selected, appearance)
        name = selected.group(1)
        fonts = []
        for level in levels:
            resources = document.get(level.get("DR")) or {}
            available = document.get(resources.get("Font")) or {}
            if name in available:
                fonts.append(available[name])
        self.assertTrue(fonts, f"no default resources define /{name}")
        self.assertIn(fonts[0], document.stored("BaseFont", expected.base_font))

    def need_appearances(self, document):
        form = document.get(document.catalog["AcroForm"])
        return document.get(form.get("NeedAppearances"))

    def check_merge(self, sources, order, markers, expected, renamed):
        """Merges the sources in the given order and checks one (name, value) pair per page.

        Returns the merged document and its widgets in page order.
        """
        document, result = self.merge(sources, order, markers)
        widgets, found = self.form_fields(document, list(range(1, len(expected) + 1)))
        self.assertEqual([found[widget] for widget in widgets], expected)

        # The CLI must report the same names and values.
        rows = self.read_json("annotations", OUTPUT, "--json")["annotations"]
        self.assertEqual(
            [(row["page"], row["name"], row["value"]) for row in rows],
            [(page, *pair) for page, pair in enumerate(expected, start=1)],
        )

        warnings = [
            warning
            for warning in result["warnings"]
            if "renamed" in warning.lower() and "field" in warning.lower()
        ]
        self.assertEqual(bool(warnings), renamed, result["warnings"])
        return document, widgets

    def check_pair(self, first, second, entries="", expected_first=None):
        """Merges one field per form and checks that each keeps its own defaults.

        The entries belong to the first field, and expected_first says what they result in.
        """
        document, widgets = self.check_merge(
            {
                "a.pdf": form_pdf(1, "First", "one", defaults=first, entries=entries),
                "b.pdf": form_pdf(2, "Second", "two", defaults=second),
            },
            order=["a.pdf", "b.pdf"],
            markers=[1, 2],
            expected=[("First", "one"), ("Second", "two")],
            renamed=False,
        )
        self.check_defaults(document, widgets[0], expected_first or first)
        self.check_defaults(document, widgets[1], second)
        return document

    def check_repeated_shared_field(self, numbers, widgets_per_page):
        """Merges a shared field, a form with other defaults and the shared field again."""
        document, _ = self.merge(
            {
                "shared.pdf": shared_field_pdf(numbers, widgets_per_page, LEFT),
                "other.pdf": form_pdf(9, "Other", "two", defaults=RIGHT),
            },
            order=["shared.pdf", "other.pdf", "shared.pdf"],
            markers=[*numbers, 9, *numbers],
        )
        count = len(numbers)
        first_pages = [page for page in range(1, count + 1) for _ in range(widgets_per_page)]
        last_pages = [page + count + 1 for page in first_pages]
        pages = [*first_pages, count + 1, *last_pages]
        widgets, found = self.form_fields(document, pages)

        size = len(first_pages)
        first, other, last = widgets[:size], widgets[size], widgets[size + 1 :]
        roots = {widget: self.field_path(document, widget)[-1] for widget in widgets}
        first_roots = {roots[widget] for widget in first}
        last_roots = {roots[widget] for widget in last}
        self.assertEqual(first_roots & last_roots, set(), "the copies share a field")
        first_names = {found[widget][0] for widget in first}
        last_names = {found[widget][0] for widget in last}
        self.assertEqual(first_names & last_names, set(), "the copies share a name")
        self.assertEqual(found[other], ("Other", "two"))
        self.assertEqual({found[widget][1] for widget in [*first, *last]}, {"same"})

        # Widgets on the same page still belong to one field.
        for page in set(pages):
            on_page = {roots[widget] for at, widget in zip(pages, widgets) if at == page}
            self.assertEqual(len(on_page), 1, f"page {page} has a divided field")

        for widget in [*first, *last]:
            self.check_defaults(document, widget, LEFT)
        self.check_defaults(document, other, RIGHT)
        self.assertIs(self.need_appearances(document), True)

    def test_new_name_skips_a_name_used_by_a_later_file(self):
        self.check_merge(
            {
                "a.pdf": form_pdf(1, "Code", "first"),
                "b.pdf": form_pdf(2, "Code", "second"),
                "c.pdf": form_pdf(3, r"Code \(2\)", "third"),
            },
            order=["a.pdf", "b.pdf", "c.pdf"],
            markers=[1, 2, 3],
            expected=[("Code", "first"), ("Code (3)", "second"), ("Code (2)", "third")],
            renamed=True,
        )

    def test_unnamed_parent_contributes_no_name_segment(self):
        self.check_merge(
            {
                "a.pdf": form_pdf(1, "Code", "first"),
                "b.pdf": form_pdf(2, "Code", "second", group=""),
            },
            order=["a.pdf", "b.pdf"],
            markers=[1, 2],
            expected=[("Code", "first"), ("Code (2)", "second")],
            renamed=True,
        )

    def test_unnamed_parent_reserves_child_name_in_either_order(self):
        sources = {
            "a.pdf": form_pdf(1, "Code", "first"),
            "b.pdf": form_pdf(2, "Code", "second"),
            "c.pdf": form_pdf(3, r"Code \(2\)", "third", group=""),
        }
        names = list(sources)
        answers = [("Code", "first"), ("Code (3)", "second"), ("Code (2)", "third")]
        for order in ([1, 2, 3], [3, 1, 2]):
            with self.subTest(order=order):
                (self.directory / OUTPUT).unlink(missing_ok=True)
                self.check_merge(
                    sources,
                    order=[names[i - 1] for i in order],
                    markers=order,
                    expected=[answers[i - 1] for i in order],
                    renamed=True,
                )

    def test_direct_widget_cannot_disable_another_form(self):
        from test_field_split import direct_widget_pdf

        files = {"Customer.pdf": form_pdf(1, "Customer", "Alicia"), "Office.pdf": direct_widget_pdf()}
        for name, data in files.items():
            (self.directory / name).write_bytes(data)
        for order in (list(files), list(reversed(files))):
            with self.subTest(order=order):
                result = subprocess.run(
                    [self.cli, "prepare", *order, "--output", "Merged-" + order[0], "--json"],
                    cwd=self.directory, capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
                )
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["reason"], "unsupported_pdf")
                self.assertEqual({p.name: p.read_bytes() for p in self.directory.iterdir()}, files)

    def test_nested_fields_are_renamed_at_the_root(self):
        self.check_merge(
            {
                "a.pdf": form_pdf(1, "Code", "first", group="Customer"),
                "b.pdf": form_pdf(2, "Code", "second", group="Customer"),
            },
            order=["a.pdf", "b.pdf"],
            markers=[1, 2],
            expected=[("Customer.Code", "first"), ("Customer (2).Code", "second")],
            renamed=True,
        )

    def test_repeated_input_gets_its_own_fields(self):
        self.check_merge(
            {"a.pdf": form_pdf(1, "Code", "first", group="Customer")},
            order=["a.pdf", "a.pdf"],
            markers=[1, 1],
            expected=[("Customer.Code", "first"), ("Customer (2).Code", "first")],
            renamed=True,
        )

    def test_distinct_names_are_kept_without_a_warning(self):
        # The nested Code has the full name Customer.Code, so it does not collide.
        self.check_merge(
            {
                "a.pdf": form_pdf(1, "Code", "first"),
                "b.pdf": form_pdf(2, "Code", "second", group="Customer"),
            },
            order=["a.pdf", "b.pdf"],
            markers=[1, 2],
            expected=[("Code", "first"), ("Customer.Code", "second")],
            renamed=False,
        )

    def test_different_defaults_are_kept_when_the_last_form_needs_appearances(self):
        document = self.check_pair(LEFT, RIGHT)
        self.assertIs(self.need_appearances(document), True)

    def test_different_defaults_are_kept_when_the_first_form_needs_appearances(self):
        document = self.check_pair(RIGHT, LEFT)
        self.assertIs(self.need_appearances(document), True)

    def test_appearances_are_not_requested_when_no_form_needs_them(self):
        document = self.check_pair(LEFT, RIGHT._replace(need_appearances=False))
        self.assertIsNot(self.need_appearances(document), True)

    def test_missing_alignment_does_not_become_that_of_another_form(self):
        self.check_pair(RIGHT, LEFT._replace(alignment=None))

    def test_entries_of_a_field_win_over_the_defaults_of_its_form(self):
        own = LEFT._replace(appearance="/Helv 9 Tf 0 0 1 rg", alignment=1)
        self.check_pair(
            LEFT,
            RIGHT,
            entries=f"/DA ({own.appearance}) /Q {own.alignment}",
            expected_first=own,
        )

    def test_repeated_field_with_a_widget_on_each_page(self):
        self.check_repeated_shared_field(numbers=[1, 2], widgets_per_page=1)

    def test_repeated_field_with_two_widgets_on_one_page(self):
        self.check_repeated_shared_field(numbers=[1], widgets_per_page=2)


if __name__ == "__main__":
    unittest.main()
