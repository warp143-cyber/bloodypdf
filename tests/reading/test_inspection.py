"""End to end tests for the read-only commands inspect, chapters and annotations.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

COMMANDS = ("inspect", "chapters", "annotations")
INVALID_INPUT = 3
TIMEOUT_SECONDS = 30

TITLE = "Café 日本 🙂"
AUTHOR = "First\nSecond"
INHERITED = "Øvre gate"
NOTE = "Résumé"

PROPERTY_KEYS = [
    "page_count",
    "title",
    "author",
    "subject",
    "keywords",
    "creator",
    "producer",
    "created",
    "modified",
]
INVENTORY_KEYS = [
    "outlines",
    "labels",
    "forms",
    "layers",
    "attachments",
    "annotations",
    "links",
    "signatures",
    "named_destinations",
    "structure",
    "metadata",
]
ANNOTATION_KEYS = ["page", "subtype", "contents", "name", "value"]


def cli_path():
    value = os.environ.get("BLOODYPDF_CLI")
    if not value:
        raise RuntimeError("BLOODYPDF_CLI must name the bloodypdf executable")
    # Commands run in a temporary directory, so a relative path must be resolved first.
    path = Path(value).resolve()
    if not path.is_file():
        raise RuntimeError(f"BLOODYPDF_CLI is not a file ({path})")
    return path


def utf16(text):
    """Encodes text as a PDF hex string in UTF-16BE with a byte order mark."""
    return f"<FEFF{text.encode('utf-16-be').hex().upper()}>"


def build_pdf(objects, trailer=""):
    """Numbers objects from 1 and adds a classic xref table. Object 1 is the catalog."""
    out = bytearray(b"%PDF-1.7\n")
    entries = [b"0000000000 65535 f \n"]
    for number, body in enumerate(objects, start=1):
        entries.append(b"%010d 00000 n \n" % len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("ascii")
    xref_at = len(out)
    size = len(entries)
    out += b"xref\n0 %d\n" % size
    out += b"".join(entries)
    out += f"trailer\n<< /Size {size} /Root 1 0 R {trailer} >>\n".encode("ascii")
    out += b"startxref\n%d\n%%%%EOF\n" % xref_at
    return bytes(out)


def page(entries=""):
    return f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> {entries} >>"


def rich_pdf():
    """Four pages whose bookmarks and annotations are not stored in page or object order."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /Outlines 7 0 R /AcroForm 10 0 R >>",
            "<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4 >>",
            page("/Annots [13 0 R 12 0 R]"),
            page("/Annots [15 0 R 14 0 R]"),
            page(),
            page(),
            "<< /Type /Outlines /First 8 0 R /Last 9 0 R /Count 2 >>",
            "<< /Title (Later) /Parent 7 0 R /Next 9 0 R /Dest [6 0 R /Fit] >>",
            f"<< /Title {utf16('Début')} /Parent 7 0 R /Prev 8 0 R"
            " /A << /S /GoTo /D [4 0 R /Fit] >> >>",
            "<< /Fields [11 0 R] /NeedAppearances true >>",
            f"<< /FT /Tx /T (address) /V {utf16(INHERITED)} /Kids [13 0 R 12 0 R] >>",
            "<< /Type /Annot /Subtype /Widget /Rect [10 10 90 30] /Parent 11 0 R"
            " /T (city) /V (Oslo) >>",
            "<< /Type /Annot /Subtype /Widget /Rect [10 40 90 60] /Parent 11 0 R"
            " /T (street) >>",
            "<< /Type /Annot /Subtype /Link /Rect [10 10 90 30] /Border [0 0 0]"
            " /A << /S /URI /URI (https://example.com/) >> >>",
            f"<< /Type /Annot /Subtype /Text /Rect [10 40 30 60] /Contents {utf16(NOTE)} >>",
            f"<< /Title {utf16(TITLE)} /Author {utf16(AUTHOR)} >>",
        ],
        "/Info 16 0 R",
    )


def plain_pdf(page_entries="", extras=()):
    """One page as object 3. The extras start at object 4."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page(page_entries),
            *extras,
        ]
    )


def bookmark_pdf(target):
    """One page and one bookmark, object 5, that carries the given target entries."""
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R /Outlines 4 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page(),
            "<< /Type /Outlines /First 5 0 R /Last 5 0 R /Count 1 >>",
            f"<< /Title (One) /Parent 4 0 R {target} >>",
        ]
    )


class InspectionTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, data, name="input file.pdf"):
        (self.directory / name).write_bytes(data)
        return name

    def snapshot(self):
        """Maps each path to its modification time and content. Directories have no content."""
        return {
            path.relative_to(self.directory): (
                path.stat().st_mtime_ns,
                path.read_bytes() if path.is_file() else None,
            )
            for path in self.directory.rglob("*")
        }

    def run_cli(self, *args):
        """Runs in the temporary directory and checks that nothing there changes."""
        before = self.snapshot()
        result = subprocess.run(
            [str(self.cli), *args],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(self.snapshot(), before, "the command changed its directory")
        return result

    def succeed(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def succeed_json(self, command, name):
        return json.loads(self.succeed(command, name, "--json"))

    def reject(self, *args):
        """Returns the output of a rejected call. Errors may use either stream."""
        result = self.run_cli(*args)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, INVALID_INPUT, output)
        self.assertNotEqual(output.strip(), "")
        if "--json" in args:
            self.assertIsInstance(json.loads(result.stdout or result.stderr), dict)
        return output

    def test_report_redirection_preserves_inputs(self):
        cases = [
            ("inspect", "source.pdf"), ("chapters", "source.pdf"), ("annotations", "source.pdf"),
            ("inspect", "-"),  # Inspection takes a literal path, even for a file named "-".
            ("split", "source.pdf", "--before", "2", "--output-dir", "pages"),
            ("split", "source.pdf", "--bookmarks", "--output-dir", "chapters"),
        ]
        for args in cases:
            with self.subTest(args=args):
                name = self.write(rich_pdf(), args[1])
                source = self.directory / name
                before = self.snapshot()
                with source.open("ab") as report:
                    result = subprocess.run([self.cli, *args, "--json"], cwd=self.directory,
                                            stdout=report, stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS)
                self.assertEqual(result.returncode, 4, result.stderr)
                self.assertEqual(result.stderr, b"")
                self.assertEqual(before, self.snapshot())
                control = subprocess.run([self.cli, *args, "--json"], cwd=self.directory,
                                         capture_output=True, timeout=TIMEOUT_SECONDS)
                self.assertEqual(control.returncode, 0, control.stdout + control.stderr)
                self.assertTrue(json.loads(control.stdout))
                self.assertEqual(source.read_bytes(), rich_pdf())

    def test_report_redirection_preserves_input_on_usage_errors(self):
        for command in (*COMMANDS, "split"):
            with self.subTest(command=command):
                name = self.write(rich_pdf())
                args = (command, name, "--unknown")
                self.assertIn("Usage", self.reject(*args))
                before = self.snapshot()
                with (self.directory / name).open("ab") as report:
                    result = subprocess.run([self.cli, *args], cwd=self.directory,
                                            stdout=subprocess.PIPE, stderr=report, timeout=TIMEOUT_SECONDS)
                self.assertEqual(result.returncode, 4)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(before, self.snapshot())

    def test_report_write_failure_never_reports_success(self):
        name = self.write(rich_pdf())
        cases = [(cmd, name, "--json") for cmd in COMMANDS] + [("--version",), ("--help",)]
        for args in cases:
            with self.subTest(args=args):
                self.assertTrue(self.succeed(*args))
                with (self.directory / self.write(b"", "empty")).open("rb") as unavailable:
                    failed = subprocess.run([self.cli, *args], cwd=self.directory, stdout=unavailable,
                                            stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS)
                self.assertEqual(failed.returncode, 4, failed.stderr)
                self.assertEqual((self.directory / name).read_bytes(), rich_pdf())

    def test_inspect_json_reports_properties_and_inventory(self):
        found = self.succeed_json("inspect", self.write(rich_pdf()))
        self.assertEqual(list(found), [*PROPERTY_KEYS, "inventory"])
        inventory = found.pop("inventory")
        expected = dict.fromkeys(PROPERTY_KEYS)
        expected.update(page_count=4, title=TITLE, author=AUTHOR)
        self.assertEqual(found, expected)

        self.assertEqual(list(inventory), INVENTORY_KEYS)
        # Whether an Info dictionary alone counts as metadata is not part of this contract.
        self.assertIsInstance(inventory.pop("metadata"), bool)
        present = {name for name, value in inventory.items() if value is True}
        self.assertEqual(present, {"outlines", "forms", "annotations", "links"})

    def test_inspect_json_keeps_every_key_for_a_plain_document(self):
        found = self.succeed_json("inspect", self.write(plain_pdf()))
        expected = dict.fromkeys(PROPERTY_KEYS)
        expected.update(page_count=1, inventory=dict.fromkeys(INVENTORY_KEYS, False))
        self.assertEqual(found, expected)

    def test_inspect_text_escapes_controls(self):
        lines = self.succeed("inspect", self.write(rich_pdf())).splitlines()
        self.assertEqual(
            lines[:9],
            [
                "Pages: 4",
                f"Title: {TITLE}",
                "Author: First\\u000aSecond",
                "Subject: not set",
                "Keywords: not set",
                "Creator: not set",
                "Producer: not set",
                "Created: not set",
                "Modified: not set",
            ],
        )
        self.assertEqual(len(lines), 10)
        self.assertTrue(lines[9].startswith("Contains: outlines, forms, "), lines[9])

    def test_chapters_follow_page_order(self):
        name = self.write(rich_pdf())
        self.assertEqual(
            self.succeed_json("chapters", name),
            {
                "chapters": [
                    {"title": "Front matter", "first": 1, "last": 1},
                    {"title": "Début", "first": 2, "last": 3},
                    {"title": "Later", "first": 4, "last": 4},
                ]
            },
        )
        self.assertEqual(
            self.succeed("chapters", name).splitlines(),
            ["1-1  Front matter", "2-3  Début", "4-4  Later"],
        )

    def test_annotations_json_follows_page_and_array_order(self):
        found = self.succeed_json("annotations", self.write(rich_pdf()))
        rows = [
            (1, "Widget", None, "address.street", INHERITED),
            (1, "Widget", None, "address.city", "Oslo"),
            (2, "Text", NOTE, None, None),
            (2, "Link", None, None, None),
        ]
        expected = [dict(zip(ANNOTATION_KEYS, row)) for row in rows]
        self.assertEqual(found, {"annotations": expected})
        for annotation in found["annotations"]:
            self.assertEqual(list(annotation), ANNOTATION_KEYS)

    def test_annotations_text_lists_fields_in_order(self):
        output = self.succeed("annotations", self.write(rich_pdf()))
        street = output.find("address.street")
        city = output.find("address.city")
        self.assertGreaterEqual(street, 0, output)
        self.assertGreater(city, street, output)

    def test_annotations_of_a_plain_document_are_empty(self):
        found = self.succeed_json("annotations", self.write(plain_pdf()))
        self.assertEqual(found, {"annotations": []})

    def test_bad_arguments_are_rejected(self):
        name = self.write(rich_pdf())
        shapes = (
            [],
            [""],
            [name, name],
            [name, "--unknown"],
            ["--json"],
            ["--json", name],
            [name, "--json", "--json"],
        )
        for command in COMMANDS:
            for shape in shapes:
                with self.subTest(command=command, args=shape):
                    expected = "invalid_arguments" if "--json" in shape else "Usage:"
                    self.assertIn(expected, self.reject(command, *shape))

    def test_unusable_input_is_rejected(self):
        (self.directory / "folder").mkdir()
        self.write(b"", "empty.pdf")
        self.write(b"not a pdf", "garbage.pdf")
        for command in COMMANDS:
            for name in ("missing.pdf", "folder", "empty.pdf", "garbage.pdf"):
                with self.subTest(command=command, name=name):
                    self.reject(command, name)
                    output = self.reject(command, name, "--json")
                    if name in ("missing.pdf", "folder"):
                        self.assertIn("file_missing", output)

    def test_unresolvable_outlines_are_rejected(self):
        cases = {
            "bookmark has no destination": "",
            "named bookmark destination": "/Dest (intro)",
            "bookmark destination is empty": "/Dest []",
            "bookmark target is not a page reference": "/Dest [0 /Fit]",
            "bookmark target is not a document page": "/Dest [99 0 R /Fit]",
            "bookmark action is not GoTo": "/A << /S /URI /URI (https://example.com/) >>",
        }
        for reason, target in cases.items():
            with self.subTest(reason=reason):
                name = self.write(bookmark_pdf(target))
                self.reject("chapters", name)
                self.assertIn(reason, self.reject("chapters", name, "--json"))

    def test_missing_and_cyclic_outlines_are_rejected(self):
        name = self.write(plain_pdf())
        self.assertIn("document has no bookmarks", self.reject("chapters", name, "--json"))
        name = self.write(bookmark_pdf("/Dest [3 0 R /Fit] /Next 5 0 R"))
        self.reject("chapters", name, "--json")

    def test_widget_parent_must_resolve_to_a_dictionary(self):
        widget = "<< /Subtype /Widget /Parent 5 0 R >>"
        page_entry = "/Annots [<< /Subtype /Text /Contents (first) >> 4 0 R]"
        for parent, expected in (("<< /T (field) /V (HELLO) >>", ("field", "HELLO")),
                                 ("null", (None, None)), (None, (None, None))):
            with self.subTest(parent=parent):
                data = plain_pdf(page_entry, [widget] + ([parent] if parent else []))
                _, field = self.succeed_json("annotations", self.write(data))["annotations"]
                self.assertEqual((field["name"], field["value"]), expected)
        for parent in ("7", "[]", "<< /Parent (bad) >>"):
            with self.subTest(parent=parent):
                data = plain_pdf(page_entry, [widget, parent])
                error = json.loads(self.reject("annotations", self.write(data), "--json"))
                self.assertEqual(error["reason"], "invalid page tree: widget field parent is not a dictionary")
                self.assertNotIn("annotations", error)

    def test_malformed_annotations_are_rejected(self):
        cases = {
            "not an array": plain_pdf("/Annots 7"),
            "not a dictionary": plain_pdf("/Annots [7]"),
            "cyclic parent": plain_pdf(
                "/Annots [4 0 R]",
                ["<< /Type /Annot /Subtype /Widget /T (a) /Parent 4 0 R >>"],
            ),
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.reject("annotations", self.write(data), "--json")


if __name__ == "__main__":
    unittest.main()
