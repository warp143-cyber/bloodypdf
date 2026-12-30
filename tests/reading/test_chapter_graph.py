"""End to end tests for splitting chapters that share a form and link to each other.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path, plain_pdf, utf16
from test_preservation import Document, decode_text
from test_split_bookmarks import marker, page_markers

SOURCE = "input file.pdf"
CHAPTERS = ("One", "Two")
APPEARANCE = "/Helv 12 Tf 1 0 0 rg"

# Every name in the fixture is one of these kinds followed by its chapter.
REMOVED = ("SecretDirect", "SecretLink", "SecretAction", "SecretTitle", "SecretUri")
ANNOTATIONS = ("FirstLink", "SecondLink", "Note", "Widget")
KEPT = (*ANNOTATIONS, "Chapter", "Child", "Label")


def forbidden(chapter):
    """Returns the names that must not reach the part of a chapter."""
    others = {kind + name for kind in KEPT for name in CHAPTERS if name != chapter}
    return others | {kind + name for kind in REMOVED for name in CHAPTERS}


def present(data, names):
    """Returns the names stored in the bytes as plain or hex text in ASCII or UTF-16."""
    data = data.lower()
    found = set()
    for name in names:
        encoded = [name.lower().encode("ascii"), name.encode("utf-16-be").lower()]
        encoded += [name.encode(codec).hex().encode("ascii") for codec in ("ascii", "utf-16-be")]
        if any(form in data for form in encoded):
            found.add(name)
    return found


def chapter_objects(name, base, omitted, first_page, sibling):
    """Returns 15 objects numbered from base, starting with the two pages of the chapter."""

    def page(content, entries=""):
        return (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            f" /Resources << /Font << /Helv 3 0 R >> >> /Contents {content} 0 R {entries} >>"
        )

    def content(number):
        text = f"BT /Helv 12 Tf 20 150 Td ({marker(number)}) Tj ET"
        return f"<< /Length {len(text)} >>\nstream\n{text}\nendstream"

    def annotation(subtype, bottom, entries):
        return (
            f"<< /Type /Annot /Subtype /{subtype} /Rect [10 {bottom} 90 {bottom + 15}]"
            f" /P {base} 0 R {entries} >>"
        )

    direct = annotation("Link", 10, f"/Contents (SecretDirect{name}) /Dest [{omitted} 0 R /Fit]")
    indirect = " ".join(f"{base + offset} 0 R" for offset in (8, 10, 11, 13, 14))
    return [
        page(base + 2, f"/Annots {base + 7} 0 R"),
        page(base + 3),
        content(first_page),
        content(first_page + 1),
        f"<< /Title (Chapter{name}) /Parent 4 0 R {sibling} /First {base + 5} 0 R"
        f" /Last {base + 6} 0 R /Count 2 /Dest [{base} 0 R /Fit] >>",
        f"<< /Title (SecretTitle{name}) /Parent {base + 4} 0 R /Next {base + 6} 0 R"
        f" /A << /S /URI /URI (https://example.com/SecretUri{name}) >> >>",
        f"<< /Title (Child{name}) /Parent {base + 4} 0 R /Prev {base + 5} 0 R"
        f" /Dest [{base + 1} 0 R /Fit] >>",
        f"[{direct} {indirect}]",
        annotation("Link", 30, f"/Contents (SecretLink{name}) /A {base + 9} 0 R"),
        f"<< /S /GoTo /D [{omitted} 0 R /Fit] /Marker (SecretAction{name}) >>",
        annotation("Link", 50, f"/NM (FirstLink{name}) /A {base + 12} 0 R"),
        annotation("Link", 70, f"/NM (SecondLink{name}) /A {base + 12} 0 R"),
        f"<< /S /GoTo /D [{base + 1} 0 R /Fit] >>",
        annotation("Text", 90, f"/NM (Note{name}) /Contents (Read twice) /C [1 1 0]"),
        annotation("Widget", 110, f"/NM (Widget{name}) /Parent 7 0 R /F 4"),
    ]


def graph_pdf():
    """Two chapters of two pages with one shared field. No widget has an appearance."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /Outlines 4 0 R /PageLabels 5 0 R /AcroForm 6 0 R >>",
            "<< /Type /Pages /Kids [8 0 R 9 0 R 23 0 R 24 0 R] /Count 4 >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            "<< /Type /Outlines /First 12 0 R /Last 27 0 R /Count 6 >>",
            "<< /Nums [0 << /S /D /P (LabelOne-) >> 2 << /S /D /P (LabelTwo-) >>] >>",
            "<< /Fields [7 0 R] /DR << /Font << /Helv 3 0 R >> >>"
            f" /DA ({APPEARANCE}) /Q 1 /NeedAppearances true >>",
            "<< /FT /Tx /T (shared) /V (Shared value) /Kids [22 0 R 37 0 R] >>",
            *chapter_objects("One", 8, 23, 1, "/Next 27 0 R"),
            *chapter_objects("Two", 23, 8, 3, "/Prev 12 0 R"),
        ]
    )


class ChapterGraphTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.source = graph_pdf()
        (directory / SOURCE).write_bytes(self.source)
        result = subprocess.run(
            [str(cli_path()), "split", SOURCE, "--bookmarks", "--output-dir", "parts", "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
        paths = sorted((directory / "parts").iterdir())
        self.assertEqual([path.name for path in paths], ["part-1.pdf", "part-2.pdf"])
        self.parts = [(name, path.read_bytes()) for name, path in zip(CHAPTERS, paths)]

    def test_removed_content_is_gone_from_the_bytes(self):
        for (name, data), first in zip(self.parts, (1, 3)):
            with self.subTest(chapter=name):
                self.assertEqual(present(data, forbidden(name)), set())
                self.assertEqual(page_markers(data), [marker(first), marker(first + 1)])

    def test_navigation_keeps_only_local_targets(self):
        for name, data in self.parts:
            with self.subTest(chapter=name):
                part = Document(data)
                self.assertEqual(part.links(), [(1, 2), (1, 2)])
                self.assertEqual(part.labels(), [f"Label{name}-1", f"Label{name}-2"])
                expected = [(f"Chapter{name}", 1, [(f"Child{name}", 2, [])])]
                self.assertEqual(part.bookmarks(part.catalog["Outlines"]), expected)

    def test_retained_annotations_keep_order_and_notes_are_untouched(self):
        source = Document(self.source)
        for (name, data), (_, original) in zip(self.parts, source.annotations("Text")):
            with self.subTest(chapter=name):
                part = Document(data)
                array = part.get(part.get(part.pages[0])["Annots"])
                names = [decode_text(part.get(item)["NM"]) for item in array]
                self.assertEqual(names, [kind + name for kind in ANNOTATIONS])
                [(_, note)] = part.annotations("Text")
                self.assertEqual(part.get(note), {**source.get(original), "P": part.pages[0]})

    def test_shared_field_keeps_only_the_local_widget(self):
        for name, data in self.parts:
            with self.subTest(chapter=name):
                part = Document(data)
                form = part.get(part.catalog["AcroForm"])
                [root] = part.get(form["Fields"])
                field = part.get(root)
                [kid] = part.get(field["Kids"])
                self.assertEqual(part.annotations("Widget"), [(1, kid)])
                self.assertEqual(part.stored("Subtype", "Widget"), {kid})
                widget = part.get(kid)
                self.assertEqual(widget["Parent"], root)
                self.assertEqual(decode_text(widget["NM"]), f"Widget{name}")
                self.assertEqual(decode_text(field["V"]), "Shared value")

                # Defaults may stay on the form or move down to the field or widget.
                defaults = {**form, **field, **widget}
                self.assertEqual(decode_text(defaults["DA"]), APPEARANCE)
                self.assertEqual(defaults["Q"], 1)
                font = part.get(part.get(part.get(form["DR"])["Font"])["Helv"])
                self.assertEqual((font["Subtype"], font["BaseFont"]), ("Type1", "Helvetica"))
                self.assertTrue("AP" in widget or form.get("NeedAppearances") is True)


class GraphFixtureTest(unittest.TestCase):
    """Shows that the source holds the content that the parts must lose."""

    def test_source_holds_every_name_and_link(self):
        source = graph_pdf()
        names = forbidden("One") | forbidden("Two")
        self.assertEqual(present(source, names), names)
        document = Document(source)
        targets = [(1, 2), (1, 2), (1, 3), (1, 3), (3, 1), (3, 1), (3, 4), (3, 4)]
        self.assertEqual(document.links(), targets)
        with self.assertRaisesRegex(AssertionError, "no GoTo action"):
            document.bookmarks(document.catalog["Outlines"])

    def test_encoded_name_is_noticed(self):
        data = plain_pdf(extras=["(SecretUriOne)", utf16("SecretLinkOne")])
        self.assertEqual(present(data, forbidden("One")), {"SecretUriOne", "SecretLinkOne"})


if __name__ == "__main__":
    unittest.main()
