"""End to end tests for what split INPUT --before PAGE --output-dir NEW_DIR --json keeps.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import INVENTORY_KEYS, TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import NOTE, SOURCE, Document, decode_text, navigation_pdf
from test_split_bookmarks import marker, page_markers

OUTPUT = "numeric parts"
PAGE_COUNT = 4


def plain_pages(count):
    """Pages that draw only their marker, without any feature that a split could lose."""
    kids = " ".join(f"{3 + 2 * index} 0 R" for index in range(count))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
    ]
    for number in range(1, count + 1):
        content = f"BT /F1 12 Tf 20 100 Td ({marker(number)}) Tj ET"
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font"
            " << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>"
            f" /Contents {2 + 2 * number} 0 R >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    return build_pdf(objects)


def fields(part):
    """Returns the (name, value) pairs of the top level form fields."""
    form = part.get(part.catalog["AcroForm"])
    nodes = [part.get(field) for field in part.get(form["Fields"])]
    return [
        (decode_text(part.get(node["T"])), decode_text(part.get(node["V"]))) for node in nodes
    ]


def notes(part):
    return [
        (number, decode_text(part.get(part.get(note)["Contents"])))
        for number, note in part.annotations("Text")
    ]


class BeforePreservationTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.write_source(navigation_pdf())

    def write_source(self, data):
        self.source = data
        (self.directory / SOURCE).write_bytes(data)

    def run_cli(self, *args):
        return subprocess.run(
            [str(self.cli), *args, "--json"],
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

    def split(self, *mode, output=OUTPUT):
        """Returns the JSON result and the content of both parts in page order."""
        found = self.read_json("split", SOURCE, *mode, "--output-dir", output)
        self.assertEqual((self.directory / SOURCE).read_bytes(), self.source)
        self.assertEqual(found["outcome"], "saved")
        files = [path.read_bytes() for path in (self.directory / output).iterdir()]
        self.assertEqual(len(files), 2)
        return found, sorted(files, key=page_markers)

    def check_pages(self, files, *ranges):
        expected = [[marker(page) for page in pages] for pages in ranges]
        self.assertEqual([page_markers(data) for data in files], expected)

    def test_chapter_boundary_matches_the_bookmark_split(self):
        numeric, numeric_files = self.split("--before", "3")
        bookmarks, bookmark_files = self.split("--bookmarks", output="bookmark parts")
        self.check_pages(numeric_files, (1, 2), (3, 4))
        for number, (data, expected) in enumerate(zip(numeric_files, bookmark_files), start=1):
            with self.subTest(part=number):
                self.assertTrue(data == expected, "the two modes wrote different bytes")
        self.assertEqual(numeric["warnings"], bookmarks["warnings"])
        self.assertIn(
            "removed links with unavailable local destinations (2)", numeric["warnings"]
        )

    def test_json_describes_the_whole_split(self):
        found, files = self.split("--before", "3")
        path = found.pop("path")
        self.assertEqual(
            (self.directory / path).resolve(), (self.directory / OUTPUT).resolve()
        )
        self.assertIsInstance(found.pop("warnings"), list)
        self.assertEqual(
            found,
            {
                "outcome": "saved",
                "page_count": PAGE_COUNT,
                "actual_bytes": sum(map(len, files)),
                "limit_bytes": None,
            },
        )

    def test_split_inside_a_chapter_keeps_local_navigation(self):
        _, files = self.split("--before", "2")
        self.check_pages(files, (1,), (2, 3, 4))
        first, second = map(Document, files)

        self.assertEqual(first.bookmarks(first.catalog["Outlines"]), [("Alpha", 1, [])])
        # Alpha itself stays in the first part, so its child moves up to the top level.
        self.assertEqual(
            second.bookmarks(second.catalog["Outlines"]),
            [("Alpha details", 1, []), ("Beta", 2, [("Beta details", 3, [])])],
        )
        self.assertEqual(first.labels(), ["A-1"])
        self.assertEqual(second.labels(), ["A-2", "B-1", "B-2"])
        self.assertEqual(first.links(), [])
        self.assertEqual(second.links(), [(1, 2), (2, 3), (3, 2)])
        self.assertEqual(fields(first), [("alpha", "Alpha value")])
        self.assertEqual(fields(second), [("beta", "Beta value")])
        self.assertEqual(notes(first), [])
        self.assertEqual(notes(second), [(1, NOTE)])

    def test_split_inside_a_chapter_reports_every_removed_link(self):
        found, _ = self.split("--before", "2")
        # The links from 1 to 2, from 2 to 1 and from 4 to 1 cross the new boundary.
        self.assertIn(
            "removed links with unavailable local destinations (3)", found["warnings"]
        )
        self.assertIn("document metadata is omitted", found["warnings"])

    def test_plain_source_has_no_warnings(self):
        self.write_source(plain_pages(PAGE_COUNT))
        inventory = self.read_json("inspect", SOURCE)["inventory"]
        self.assertEqual(inventory, dict.fromkeys(INVENTORY_KEYS, False))
        found, files = self.split("--before", "3")
        self.check_pages(files, (1, 2), (3, 4))
        self.assertEqual(found["warnings"], [])

    def test_unusable_boundaries_leave_no_output(self):
        for boundary in ("0", "1", str(PAGE_COUNT + 1), "-1", "two", ""):
            with self.subTest(before=boundary):
                result = self.run_cli(
                    "split", SOURCE, "--before", boundary, "--output-dir", OUTPUT
                )
                output = result.stdout + result.stderr
                self.assertGreater(result.returncode, 0, output)
                error = json.loads(result.stdout or result.stderr)
                self.assertNotEqual(error["outcome"], "saved")
                self.assertEqual(
                    [path.name for path in self.directory.iterdir()], [SOURCE]
                )
                self.assertEqual((self.directory / SOURCE).read_bytes(), self.source)


if __name__ == "__main__":
    unittest.main()
