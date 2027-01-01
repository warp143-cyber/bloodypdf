"""End to end tests for split INPUT --bookmarks --output-dir NEW_DIR [--json].

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from test_inspection import (
    TIMEOUT_SECONDS,
    bookmark_pdf,
    build_pdf,
    cli_path,
    plain_pdf,
    rich_pdf,
    utf16,
)

MAX_PARTS = 1024
OUTPUT = "new parts"
PAGE_COUNT = 6

# The titles would escape the output folder or collide if they were used as file names.
FIRST = "../escape"
SECOND = "Début / 日本"
THIRD = "../escape"

# Listed out of page order on purpose. Parts must follow the pages.
BOOKMARKS = ((THIRD, 5), (FIRST, 1), (SECOND, 2))
PARTS = [
    {"file": "part-1.pdf", "title": FIRST, "first": 1, "last": 1},
    {"file": "part-2.pdf", "title": SECOND, "first": 2, "last": 4},
    {"file": "part-3.pdf", "title": THIRD, "first": 5, "last": 6},
]


def marker(number):
    return f"marker-{number:04d}"


def chapter_pdf(page_count, bookmarks):
    """Builds pages that each draw their own marker, plus one bookmark per (title, page) pair.

    Page objects are stored in reverse, so object order cannot pass for page order.
    A bookmark whose page is None has no destination.
    """
    first_page = 5
    first_bookmark = first_page + 2 * page_count
    last_bookmark = first_bookmark + len(bookmarks) - 1

    def page_object(number):
        return first_page + 2 * (page_count - number)

    kids = " ".join(f"{page_object(number)} 0 R" for number in range(1, page_count + 1))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R /Outlines 3 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>",
        f"<< /Type /Outlines /First {first_bookmark} 0 R /Last {last_bookmark} 0 R"
        f" /Count {len(bookmarks)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for number in range(page_count, 0, -1):
        content = f"BT /F1 12 Tf 20 100 Td ({marker(number)}) Tj ET"
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            " /Resources << /Font << /F1 4 0 R >> >>"
            f" /Contents {page_object(number) + 1} 0 R >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    for reference, (title, number) in enumerate(bookmarks, start=first_bookmark):
        entries = [f"/Title {utf16(title)} /Parent 3 0 R"]
        if reference > first_bookmark:
            entries.append(f"/Prev {reference - 1} 0 R")
        if reference < last_bookmark:
            entries.append(f"/Next {reference + 1} 0 R")
        if number is not None:
            entries.append(f"/Dest [{page_object(number)} 0 R /Fit]")
        objects.append(f"<< {' '.join(entries)} >>")
    return build_pdf(objects)


def capture(pattern, data):
    """Returns the first group of a pattern that must be present."""
    match = re.search(pattern, data, re.DOTALL)
    if match is None:
        raise AssertionError(f"the PDF has no match for {pattern!r}")
    return match[1]


def page_markers(data):
    """Reads the markers in page tree order.

    This covers the documents built here and parts that keep the page tree outside object
    streams. Page contents may be plain or Flate encoded. Anything else raises an error.
    """
    objects = {
        int(match[1]): match[2]
        for match in re.finditer(rb"\b(\d+) \d+ obj\b(.*?)\bendobj\b", data, re.DOTALL)
    }

    def lookup(reference):
        number = int(reference)
        if number not in objects:
            raise AssertionError(f"object {number} is not stored as a plain object")
        return objects[number]

    def walk(reference, ancestors=()):
        if reference in ancestors:
            raise AssertionError("the page tree is cyclic")
        node = lookup(reference)
        if b"/Kids" not in node:
            yield read_marker(node)
            return
        for kid in re.findall(rb"(\d+) \d+ R", capture(rb"/Kids\s*\[(.*?)\]", node)):
            yield from walk(kid, (*ancestors, reference))

    def read_marker(node):
        stream = lookup(capture(rb"/Contents\s*\[?\s*(\d+) \d+ R", node))
        content = capture(rb"\bstream\r?\n(.*)endstream", stream)
        if b"/FlateDecode" in stream:
            content = zlib.decompressobj().decompress(content)
        return capture(rb"(marker-\d{4})", content).decode("ascii")

    catalog = lookup(capture(rb"/Root\s+(\d+) \d+ R", data))
    return list(walk(capture(rb"/Pages\s+(\d+) \d+ R", catalog)))


class SplitBookmarksTest(unittest.TestCase):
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
        """Maps each relative path to its content. Directories have no content."""
        return {
            path.relative_to(self.directory).as_posix(): (
                path.read_bytes() if path.is_file() else None
            )
            for path in self.directory.rglob("*")
        }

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

    def succeed(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def read_json(self, command, name):
        return json.loads(self.succeed(command, name, "--json").stdout)

    def split(self, name, *options, output=OUTPUT):
        """Splits and returns the result with the new files. Nothing else may change."""
        before = self.snapshot()
        result = self.succeed("split", name, "--bookmarks", "--output-dir", output, *options)
        after = self.snapshot()
        self.assertEqual({path: after.get(path) for path in before}, before)
        added = {path: data for path, data in after.items() if path not in before}
        self.assertIn(output, added)
        self.assertIsNone(added.pop(output), "the output is not a directory")
        return result, added

    def reject(self, *args, status=3):
        """Require the expected exit status and no changes, even on failure."""
        before = self.snapshot()
        result = self.run_cli(*args)
        self.assertEqual(self.snapshot(), before, "a rejected split changed its directory")
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result

    def reject_split(self, name, reason, *, target=None):
        """Check both reports. A target names an output error instead of an input error."""
        if target is None:
            status, outcome, path, output = 3, "invalid_input", name, OUTPUT
        else:
            status, outcome, path, output = 4, "output_error", target, target
        args = ("split", name, "--bookmarks", "--output-dir", output)
        plain = self.reject(*args, status=status)
        self.assertEqual(plain.stdout, "")
        self.assertEqual(plain.stderr, f"{reason} {path}\n")
        report = self.reject(*args, "--json", status=status)
        self.assertEqual(report.stderr, "")
        self.assertEqual(
            json.loads(report.stdout), {"outcome": outcome, "reason": reason, "path": path},
            "wrong split diagnostic",
        )

    def test_split_requires_specific_json_error(self):
        plain = subprocess.CompletedProcess([], 3, "", "file_missing missing.pdf\n")
        for error in ({}, {"outcome": "invalid_input", "reason": "other", "path": "missing.pdf"}):
            report = subprocess.CompletedProcess([], 3, json.dumps(error), "")
            with self.subTest(error=error), patch.object(self, "run_cli", side_effect=[plain, report]):
                with self.assertRaisesRegex(AssertionError, "wrong split diagnostic"):
                    self.reject_split("missing.pdf", "file_missing")

    def check_parts(self, files):
        self.assertEqual(set(files), {f"{OUTPUT}/{part['file']}" for part in PARTS})
        for part in PARTS:
            with self.subTest(part=part["file"]):
                path = f"{OUTPUT}/{part['file']}"
                pages = range(part["first"], part["last"] + 1)
                self.assertEqual(page_markers(files[path]), [marker(page) for page in pages])
                self.assertEqual(self.read_json("inspect", path)["page_count"], len(pages))

    def test_json_split_follows_page_order(self):
        name = self.write(chapter_pdf(PAGE_COUNT, BOOKMARKS))
        result, files = self.split(name, "--json")
        found = json.loads(result.stdout)
        self.assertEqual(set(found), {"outcome", "output", "parts", "warnings"})
        self.assertEqual(found["outcome"], "saved")
        # The contract does not say whether the reported path is relative or absolute.
        self.assertEqual(
            (self.directory / found["output"]).resolve(), (self.directory / OUTPUT).resolve()
        )
        self.assertEqual(found["parts"], PARTS)
        self.check_parts(files)

    def test_plain_split_writes_the_same_parts(self):
        name = self.write(chapter_pdf(PAGE_COUNT, BOOKMARKS))
        result, files = self.split(name)
        self.assertNotEqual(result.stdout.strip(), "")
        self.check_parts(files)

    def test_parts_match_the_chapters_command(self):
        # The first bookmark is on page 2, so page 1 must be kept as front matter.
        name = self.write(rich_pdf())
        chapters = self.read_json("chapters", name)["chapters"]
        result, files = self.split(name, "--json")
        expected = [
            {"file": f"part-{number}.pdf", **chapter}
            for number, chapter in enumerate(chapters, start=1)
        ]
        self.assertEqual(json.loads(result.stdout)["parts"], expected)
        self.assertEqual(expected[0]["title"], "Front matter")
        self.assertEqual(set(files), {f"{OUTPUT}/{part['file']}" for part in expected})
        for part in expected:
            found = self.read_json("inspect", f"{OUTPUT}/{part['file']}")
            self.assertEqual(found["page_count"], part["last"] - part["first"] + 1)

    def test_losses_are_reported_in_both_modes(self):
        name = self.write(rich_pdf())
        result, _ = self.split(name, "--json")
        warnings = json.loads(result.stdout)["warnings"]
        self.assertIsInstance(warnings, list)
        self.assertTrue(warnings, "a split of a form with bookmarks reported no loss")
        plain, _ = self.split(name, output="plain parts")
        for warning in warnings:
            self.assertIsInstance(warning, str)
            self.assertNotEqual(warning.strip(), "")
            self.assertIn(warning, plain.stdout + plain.stderr)

    def test_existing_targets_are_kept(self):
        name = self.write(chapter_pdf(PAGE_COUNT, BOOKMARKS))
        (self.directory / "empty").mkdir()
        (self.directory / "used").mkdir()
        self.write(b"keep this part", "used/part-2.pdf")
        self.write(b"keep this file", "file")
        for target in ("empty", "used", "file", name):
            with self.subTest(target=target):
                reason = "source_alias" if target == name else "already_exists"
                self.reject_split(name, reason, target=target)

    def test_a_second_split_keeps_the_first(self):
        name = self.write(chapter_pdf(PAGE_COUNT, BOOKMARKS))
        self.split(name)
        self.reject_split(name, "already_exists", target=OUTPUT)

    def test_bookmark_destination_requires_live_page_and_valid_view(self):
        name = self.write(bookmark_pdf("/Dest [3 0 R /Fit]"))
        self.assertEqual(self.read_json("chapters", name)["chapters"][0]["first"], 1)
        self.split(name, "--json", output="good")
        for target, reason in (
            ("[3 1 R /Fit]", "bookmark target is not a document page"),
            ("[3 0 R]", "invalid bookmark view"),
            ("[3 0 R /Other]", "invalid bookmark view"),
            ("[3 0 R /XYZ null 0]", "invalid bookmark view"),
            ("[3 0 R /FitR 0 0 null 100]", "invalid bookmark view"),
            ("[3 0 R /FitH (top)]", "invalid bookmark view"),
        ):
            for action in (f"/Dest {target}", f"/A << /S /GoTo /D {target} >>"):
                with self.subTest(action=action):
                    self.write(bookmark_pdf(action))
                    before = self.snapshot()
                    for args in (("chapters", name), ("split", name, "--bookmarks", "--output-dir", OUTPUT)):
                        result = self.run_cli(*args, "--json")
                        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                        report = json.loads(result.stdout or result.stderr)
                        self.assertEqual(report["outcome"], "invalid_input")
                        self.assertEqual(report["reason"], f"unsupported PDF, {reason}")
                        self.assertEqual(self.snapshot(), before)

    def test_unusable_outlines_leave_no_output(self):
        cases = {
            "document has no bookmarks": plain_pdf(),
            "bookmark has no destination": chapter_pdf(3, (("Good", 1), ("Bad", None))),
            "named bookmark destination": bookmark_pdf("/Dest (intro)"),
            "bookmark target is not a document page": bookmark_pdf("/Dest [99 0 R /Fit]"),
        }
        for reason, data in cases.items():
            with self.subTest(reason=reason):
                self.reject_split(self.write(data), f"unsupported PDF, {reason}")

    def test_unusable_input_leaves_no_output(self):
        self.write(b"not a pdf", "garbage.pdf")
        for name, reason in (("missing.pdf", "file_missing"), ("garbage.pdf", "invalid PDF header")):
            with self.subTest(name=name):
                self.reject_split(name, reason)

    def test_too_many_parts_leave_no_output(self):
        count = MAX_PARTS + 1
        bookmarks = [(f"Chapter {number}", number) for number in range(1, count + 1)]
        self.reject_split(self.write(chapter_pdf(count, bookmarks)), "limit exceeded, bookmark parts")

    def test_bad_arguments_leave_no_output(self):
        name = self.write(chapter_pdf(PAGE_COUNT, BOOKMARKS))
        shapes = (
            ["--bookmarks", "--output-dir", OUTPUT],
            [name, "--bookmarks"],
            [name, "--bookmarks", "--output-dir"],
            [name, "--bookmarks", "--output-dir", ""],
            [name, "--bookmarks", "--output-dir", OUTPUT, "--unknown"],
            [name, "--bookmarks", "--before", "2", "--output-dir", OUTPUT],
        )
        for shape in shapes:
            with self.subTest(args=shape):
                result = self.reject("split", *shape)
                self.assertEqual(result.stdout, "")
                self.assertTrue(result.stderr.startswith("Usage: bloodypdf "), result.stderr)


if __name__ == "__main__":
    unittest.main()
