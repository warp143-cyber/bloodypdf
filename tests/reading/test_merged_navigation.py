"""End to end tests for the links, bookmarks, labels, forms and notes that prepare keeps.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_before_preservation import fields, notes
from test_inspection import TIMEOUT_SECONDS, cli_path
from test_preservation import NOTE, SOURCE, Document, navigation_pdf
from test_split_bookmarks import marker, page_markers

SECOND_SOURCE = "second file.pdf"
OUTPUT = "merged.pdf"
METADATA_WARNING = "document metadata is omitted"
LINK_WARNING = "removed links with unavailable local destinations"

ALPHA = ("alpha", "Alpha value")
BETA = ("beta", "Beta value")


class Case(NamedTuple):
    """The expected result of one page selection. Page numbers count output pages."""

    selection: str | None
    sources: list
    bookmarks: list
    labels: list
    links: list
    fields: list
    notes: list
    loses_links: bool


FULL = Case(
    selection=None,
    sources=[1, 2, 3, 4],
    bookmarks=[
        ("Alpha", 1, [("Alpha details", 2, [])]),
        ("Beta", 3, [("Beta details", 4, [])]),
    ],
    labels=["A-1", "A-2", "B-1", "B-2"],
    links=[(1, 2), (2, 1), (2, 3), (3, 4), (4, 1), (4, 3)],
    fields=[ALPHA, BETA],
    notes=[(2, NOTE)],
    loses_links=False,
)
SUBSET = Case(
    selection="2-3",
    sources=[2, 3],
    # Alpha is dropped with page 1, so its child moves up to the top level.
    bookmarks=[("Alpha details", 1, []), ("Beta", 2, [])],
    labels=["A-2", "B-1"],
    links=[(1, 2)],
    fields=[BETA],
    notes=[(1, NOTE)],
    loses_links=True,
)
REORDERED = Case(
    selection="4,1,3",
    sources=[4, 1, 3],
    # Bookmarks keep their original order even though their pages moved.
    bookmarks=[("Alpha", 2, []), ("Beta", 3, [("Beta details", 1, [])])],
    labels=["B-2", "A-1", "B-1"],
    links=[(1, 2), (1, 3), (3, 1)],
    fields=[ALPHA, BETA],
    notes=[],
    loses_links=True,
)
REPEATED = Case(
    selection="2,1,2",
    sources=[2, 1, 2],
    # Targets on the repeated page lead to its first copy.
    bookmarks=[("Alpha", 2, [("Alpha details", 1, [])])],
    labels=["A-2", "A-1", "A-2"],
    links=[(1, 2), (2, 1), (3, 2)],
    fields=[ALPHA],
    notes=[(1, NOTE), (3, NOTE)],
    loses_links=True,
)


def second_pdf():
    """The navigation fixture with its own markers, titles, labels and field names.

    Replacements keep every length, so the xref offsets stay valid.
    """
    data = navigation_pdf()
    for old, new in (
        (b"marker-0", b"marker-1"),
        (b"Alpha", b"Gamma"),
        (b"alpha", b"gamma"),
        (b"Beta", b"Zeta"),
        (b"beta", b"zeta"),
        (b"(A-)", b"(G-)"),
        (b"(B-)", b"(Z-)"),
    ):
        if old not in data or len(old) != len(new):
            raise AssertionError(f"cannot replace {old!r} in the fixture")
        data = data.replace(old, new)
    return data


def prepare_arguments(inputs, selection):
    """Builds every prepare call, so the command syntax is stated only here."""
    pages = [] if selection is None else ["--pages", selection]
    return ["prepare", *pages, *inputs, "--output", OUTPUT, "--json"]


class MergedNavigationTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.sources = {SOURCE: navigation_pdf(), SECOND_SOURCE: second_pdf()}
        for name, data in self.sources.items():
            (self.directory / name).write_bytes(data)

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
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def check_sources(self):
        for name, data in self.sources.items():
            self.assertEqual((self.directory / name).read_bytes(), data)

    def prepare(self, *inputs, selection=None):
        """Returns the warnings, the output bytes and the strictly parsed output."""
        found = self.read_json(*prepare_arguments(inputs, selection))
        self.check_sources()
        self.assertEqual(found["outcome"], "saved")
        data = (self.directory / OUTPUT).read_bytes()
        document = Document(data)
        inspected = self.read_json("inspect", OUTPUT, "--json")
        self.assertEqual(inspected["page_count"], len(document.pages))
        self.assertEqual((inspected["title"], inspected["author"]), (None, None))
        self.assertIn(METADATA_WARNING, found["warnings"])
        return found["warnings"], data, document

    def check_link_warning(self, warnings, expected):
        reported = any(LINK_WARNING in warning for warning in warnings)
        self.assertEqual(reported, expected, warnings)

    def check_ownership(self, document):
        """Each annotation belongs to one page, and the form knows exactly the shown widgets."""
        shown = []
        for page in document.pages:
            for annotation in document.get(document.get(page).get("Annots")) or []:
                self.assertEqual(document.get(annotation).get("P"), page)
                shown.append(annotation)
        for index, annotation in enumerate(shown):
            self.assertNotIn(annotation, shown[:index], "two pages share an annotation")

        form = document.get(document.catalog["AcroForm"])
        known = [
            widget
            for field in document.get(form["Fields"])
            for widget in document.leaves(field)
        ]
        widgets = [widget for _, widget in document.annotations("Widget")]
        self.assertCountEqual(known, widgets)

    def check_actions(self, document):
        """Stored GoTo actions must lead to a page even when nothing uses them."""
        for action in document.stored("S", "GoTo"):
            document.destination({"A": action})

    def check_case(self, case):
        warnings, data, document = self.prepare(SOURCE, selection=case.selection)
        self.assertEqual(page_markers(data), [marker(page) for page in case.sources])
        self.assertEqual(document.bookmarks(document.catalog["Outlines"]), case.bookmarks)
        self.assertEqual(document.labels(), case.labels)
        self.assertEqual(document.links(), case.links)
        self.assertCountEqual(fields(document), case.fields)
        self.assertEqual(notes(document), case.notes)
        self.check_ownership(document)
        self.check_actions(document)
        self.check_link_warning(warnings, case.loses_links)

    def test_full_document_keeps_all_navigation(self):
        self.check_case(FULL)

    def test_subset_promotes_children_and_drops_links(self):
        self.check_case(SUBSET)

    def test_reordered_pages_move_their_targets(self):
        self.check_case(REORDERED)

    def test_repeated_page_gets_its_own_annotations(self):
        self.check_case(REPEATED)

    def test_two_inputs_keep_their_own_targets(self):
        warnings, data, document = self.prepare(SOURCE, SECOND_SOURCE)
        self.assertEqual(
            page_markers(data),
            [marker(base + page) for base in (0, 1000) for page in FULL.sources],
        )
        self.assertEqual(
            document.bookmarks(document.catalog["Outlines"]),
            [
                *FULL.bookmarks,
                ("Gamma", 5, [("Gamma details", 6, [])]),
                ("Zeta", 7, [("Zeta details", 8, [])]),
            ],
        )
        self.assertEqual(document.labels(), [*FULL.labels, "G-1", "G-2", "Z-1", "Z-2"])
        self.assertEqual(
            document.links(),
            [*FULL.links, *((page + 4, target + 4) for page, target in FULL.links)],
        )
        self.assertCountEqual(
            fields(document),
            [ALPHA, BETA, ("gamma", "Gamma value"), ("zeta", "Zeta value")],
        )
        self.assertEqual(notes(document), [(2, NOTE), (6, NOTE)])
        self.check_ownership(document)
        self.check_actions(document)
        self.check_link_warning(warnings, False)

    def test_unavailable_pages_leave_no_output(self):
        for selection in ("0", "5", "2,5"):
            with self.subTest(selection=selection):
                result = self.run_cli(*prepare_arguments([SOURCE], selection))
                self.assertGreater(result.returncode, 0, result.stdout + result.stderr)
                error = json.loads(result.stdout or result.stderr)
                self.assertNotEqual(error.get("outcome"), "saved")
                self.assertFalse((self.directory / OUTPUT).exists())
                self.check_sources()


if __name__ == "__main__":
    unittest.main()
