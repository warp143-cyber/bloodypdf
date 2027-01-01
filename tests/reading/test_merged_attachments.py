"""End to end tests for the document attachments that prepare keeps when it merges whole inputs.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path, page, utf16
from test_preservation import XREF_TABLE, Document, decode_text, parse, require

FIRST = "first input.pdf"
SECOND = "second input.pdf"
THIRD = "third input.pdf"
OUTPUT = "prepared file.pdf"
PARTS = "attachment parts"
ALL_PAGES = "1,2"

# Every byte value and a final line break show whether stream data is copied exactly.
RAW_PAYLOAD = b"Raw example\r\n" + bytes(range(256)) + b"\n"
FLATE_PAYLOAD = b"Compressed example\n" * 20
OTHER_PAYLOAD = b"Another example with the same name\n"


class Attachment(NamedTuple):
    key: str
    file: str
    unicode_file: str
    encoded: bytes
    compressed: bool = False

    @property
    def payload(self):
        return zlib.decompress(self.encoded) if self.compressed else self.encoded


# The name tree key, /F and /UF all differ, so a mix-up between them is visible.
NOTE = Attachment("note.txt", "note-plain.txt", "nøte 日本.txt", RAW_PAYLOAD)
ZEBRA = Attachment(
    "zebra.txt", "zebra-plain.txt", "zébra.txt", zlib.compress(FLATE_PAYLOAD), compressed=True
)
ALPHA = Attachment("alpha.txt", "alpha-plain.txt", "älpha.txt", b"Alpha example\n")
OTHER_NOTE = Attachment(
    "note.txt", "other-plain.txt", "øther.txt", zlib.compress(OTHER_PAYLOAD), compressed=True
)
NUMBERED_NOTE = Attachment("note.txt (2)", "two-plain.txt", "twø.txt", b"Numbered example\n")

# Most real files use one name for the key, /F and /UF.
REPORT = Attachment("report.pdf", "report.pdf", "report.pdf", b"First report\n")
OTHER_REPORT = Attachment("report.pdf", "report.pdf", "report.pdf", b"Second report\n")
NUMBERED_REPORT = Attachment(
    "report (2).pdf", "report (2).pdf", "report (2).pdf", b"Reserved report\n"
)


def attached_pdf(*attachments):
    """Two blank pages with document attachments, which must be given in key order."""
    names = []
    objects = []
    streams = {}
    for index, item in enumerate(attachments):
        spec = 5 + 2 * index
        names.append(f"({item.key}) {spec} 0 R")
        objects.append(
            f"<< /Type /Filespec /F ({item.file}) /UF {utf16(item.unicode_file)}"
            f" /EF << /F {spec + 1} 0 R /UF {spec + 1} 0 R >> >>"
        )
        size = len(item.encoded)
        placeholder = f"@{index}".ljust(size, "@")
        streams[placeholder.encode("ascii")] = item.encoded
        filter_entry = "/Filter /FlateDecode" if item.compressed else ""
        objects.append(
            f"<< /Type /EmbeddedFile /Length {size} {filter_entry}"
            f" /Params << /Size {len(item.payload)} >> >>\n"
            f"stream\n{placeholder}\nendstream"
        )
    data = build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R"
            f" /Names << /EmbeddedFiles << /Names [{' '.join(names)}] >> >> >>",
            "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            page(),
            page(),
            *objects,
        ]
    )
    # build_pdf only takes ASCII. The equal length keeps every xref offset valid.
    for placeholder, encoded in streams.items():
        require(data.count(placeholder) == 1, "a stream placeholder is not unique")
        data = data.replace(placeholder, encoded)
    return data


def stream_data(data, document, reference):
    """Returns the encoded bytes of a stream in a file that Document has accepted."""
    xref_at = int(re.search(rb"startxref\s+(\d+)", data)[1])
    offsets = XREF_TABLE.match(data, xref_at)[2].split()[::3]
    start = int(offsets[reference.number])
    header = re.compile(rb"\d+\s+0\s+obj\b").match(data, start)
    body, end = parse(data, header.end())
    opening = re.compile(rb"\s*stream\r?\n").match(data, end)
    require(opening, f"{reference} is not a stream")
    stop = opening.end() + document.get(body["Length"])
    require(re.compile(rb"\s*endstream\b").match(data, stop), f"{reference} has a wrong length")
    return data[opening.end() : stop]


def read_attachment(data, document, key, reference):
    spec = document.get(reference)
    require(spec.get("Type") == "Filespec", f"{key!r} is not a file specification")
    embedded = document.get(spec["EF"])
    require(set(embedded) == {"F", "UF"}, f"{key!r} lost an embedded file entry")
    require(embedded["F"] == embedded["UF"], f"{key!r} has two different streams")
    filters = document.get(document.get(embedded["F"]).get("Filter")) or []
    if isinstance(filters, str):
        filters = [filters]
    require(filters in ([], ["FlateDecode"]), f"{key!r} has unexpected filters {filters}")
    return Attachment(
        decode_text(key),
        decode_text(document.get(spec["F"])),
        decode_text(document.get(spec["UF"])),
        stream_data(data, document, embedded["F"]),
        compressed=bool(filters),
    )


def read_attachments(data):
    """Returns the attachments in name tree order and checks that the keys are sorted."""
    document = Document(data)
    names = document.get(document.catalog.get("Names")) or {}
    if "EmbeddedFiles" not in names:
        return []
    entries = []
    for leaf in document.leaves(names["EmbeddedFiles"]):
        pairs = document.get(document.get(leaf)["Names"])
        entries.extend(zip(map(document.get, pairs[::2]), pairs[1::2]))
    keys = [key for key, _ in entries]
    # A strict order also rules out repeated keys.
    require(all(a < b for a, b in zip(keys, keys[1:])), f"the keys {keys} are not in order")
    return [read_attachment(data, document, key, reference) for key, reference in entries]


class MergedAttachmentsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_cli(self, sources, *args):
        """Runs in a new directory and returns it with the warnings.

        Sources map file names to content, which must not change.
        """
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        for name, data in sources.items():
            (directory / name).write_bytes(data)
        result = subprocess.run(
            [str(self.cli), *args, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        for name, data in sources.items():
            self.assertEqual((directory / name).read_bytes(), data, "a source changed")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found["outcome"], "saved")
        return directory, found["warnings"]

    def prepare(self, sources, pages=ALL_PAGES):
        """Takes the same pages from each source and returns the warnings and the output."""
        inputs = [arg for name in sources for arg in ("--pages", pages, name)]
        directory, warnings = self.run_cli(sources, "prepare", *inputs, "--output", OUTPUT)
        return warnings, (directory / OUTPUT).read_bytes()

    def check_renaming(self, warnings, expected):
        """Checks whether one warning reports renamed attachments."""
        found = any("attachment" in item and "renamed" in item for item in warnings)
        self.assertEqual(found, expected, warnings)

    def check_no_attachments(self, data, attachments):
        """Checks that neither the name tree nor any stored object holds an attachment."""
        self.assertEqual(read_attachments(data), [])
        document = Document(data)
        for kind in ("Filespec", "EmbeddedFile"):
            self.assertEqual(document.stored("Type", kind), set())
        for item in attachments:
            for content in (item.encoded, item.payload):
                self.assertNotIn(content, data)

    def test_file_and_unicode_streams_keep_their_own_bytes(self):
        original = attached_pdf(NOTE, ZEBRA)
        for separate in (False, True):
            with self.subTest(separate=separate):
                data = original
                if separate:
                    # The first file has a raw /F and a compressed /UF.
                    data = data.replace(b"/UF 6 0 R", b"/UF 8 0 R")
                    self.assertNotEqual(data, original)
                warnings, prepared = self.prepare({FIRST: data})
                self.assertEqual(warnings, [])
                doc = Document(prepared)
                names = doc.get(doc.catalog["Names"])
                leaf, = doc.leaves(names["EmbeddedFiles"])
                pairs = doc.get(doc.get(leaf)["Names"])
                self.assertEqual(len(pairs), 4)
                spec = doc.get(pairs[1])
                streams = doc.get(spec["EF"])
                self.assertEqual(stream_data(prepared, doc, streams["F"]), RAW_PAYLOAD)
                other = stream_data(prepared, doc, streams["UF"])
                if separate:
                    self.assertEqual(other, ZEBRA.encoded)
                    self.assertEqual(doc.get(streams["UF"]).get("Filter"), "FlateDecode")
                    self.assertEqual(zlib.decompress(other), FLATE_PAYLOAD)
                else:
                    self.assertEqual(streams["UF"], streams["F"])
                    self.assertEqual(other, RAW_PAYLOAD)

        # A secondary version that cannot be copied must not be replaced with the first.
        bad = original.replace(b"/UF 6 0 R", b"/UF 8 0 R").replace(b"/FlateDecode", b"/BogusDecode")
        warnings, prepared = self.prepare({FIRST: bad})
        self.assertIn("some document attachments are omitted", warnings)
        self.check_no_attachments(prepared, [NOTE, ZEBRA])

    def test_page_associated_file_is_reported_without_annotations(self):
        for entry in ("", "/AF []", "/AF [5 0 R]"):
            with self.subTest(entry=entry):
                data = build_pdf([
                    "<< /Type /Catalog /Pages 2 0 R >>",
                    "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
                    page(entry), page(),
                    "<< /Type /Filespec /F (note.txt) /AFRelationship /Data /EF << /F 6 0 R >> >>",
                    "<< /Type /EmbeddedFile /Length 4 >>\nstream\nNote\nendstream",
                ]).replace(b"%PDF-1.7", b"%PDF-2.0")
                directory, _ = self.run_cli({FIRST: data}, "prepare", FIRST, "--output", OUTPUT)
                for name in (FIRST, OUTPUT):
                    result = subprocess.run(
                        [self.cli, "inspect", name, "--json"], cwd=directory,
                        timeout=TIMEOUT_SECONDS, capture_output=True, check=True,
                    )
                    inventory = json.loads(result.stdout)["inventory"]
                    self.assertFalse(inventory["annotations"])
                    self.assertEqual(inventory["attachments"], entry == "/AF [5 0 R]")

    def test_fixture_is_read_back_exactly(self):
        attachments = [NOTE, ZEBRA]
        self.assertEqual(read_attachments(attached_pdf(*attachments)), attachments)

    def test_reader_notices_unsorted_names(self):
        with self.assertRaisesRegex(AssertionError, "not in order"):
            read_attachments(attached_pdf(ZEBRA, NOTE))

    def test_merge_keeps_names_and_data_in_sorted_order(self):
        sources = {FIRST: attached_pdf(NOTE, ZEBRA), SECOND: attached_pdf(ALPHA)}
        warnings, data = self.prepare(sources)
        self.check_renaming(warnings, False)
        self.assertEqual(len(Document(data).pages), 4)
        # This compares the keys, /F, /UF, the filters and the encoded bytes.
        found = read_attachments(data)
        self.assertEqual(found, [ALPHA, NOTE, ZEBRA])
        self.assertEqual(
            [item.payload for item in found], [ALPHA.payload, RAW_PAYLOAD, FLATE_PAYLOAD]
        )

    def test_duplicate_name_is_numbered_and_reported(self):
        sources = {FIRST: attached_pdf(NOTE, ZEBRA), SECOND: attached_pdf(ALPHA, OTHER_NOTE)}
        warnings, data = self.prepare(sources)
        self.check_renaming(warnings, True)
        self.assertEqual(
            [(item.key, item.payload) for item in read_attachments(data)],
            [
                ("alpha.txt", ALPHA.payload),
                ("note.txt", RAW_PAYLOAD),
                ("note.txt (2)", OTHER_PAYLOAD),
                ("zebra.txt", FLATE_PAYLOAD),
            ],
        )

    def test_renaming_never_replaces_an_existing_attachment(self):
        sources = {FIRST: attached_pdf(NOTE), SECOND: attached_pdf(OTHER_NOTE, NUMBERED_NOTE)}
        warnings, data = self.prepare(sources)
        self.check_renaming(warnings, True)
        # The reader rejects repeated keys, so three payloads also mean three names.
        self.assertCountEqual(
            [item.payload for item in read_attachments(data)],
            [RAW_PAYLOAD, OTHER_PAYLOAD, NUMBERED_NOTE.payload],
        )

    def test_renamed_files_keep_their_extension_and_avoid_reserved_names(self):
        # The reserved name comes last, so it must be known before any file is renamed.
        sources = {
            FIRST: attached_pdf(REPORT),
            SECOND: attached_pdf(OTHER_REPORT),
            THIRD: attached_pdf(NUMBERED_REPORT),
        }
        warnings, data = self.prepare(sources)
        self.check_renaming(warnings, True)
        renamed = OTHER_REPORT._replace(
            key="report.pdf (2)", file="report (3).pdf", unicode_file="report (3).pdf"
        )
        self.assertEqual(read_attachments(data), [NUMBERED_REPORT, REPORT, renamed])

    def test_renaming_keeps_file_names_that_differ_from_the_key(self):
        cases = (
            ("only /F matches", {"unicode_file": "Übersicht.pdf"}, {"file": "report (3).pdf"}),
            ("only /UF matches", {"file": "summary.pdf"}, {"unicode_file": "report (3).pdf"}),
            ("neither matches", {"file": "summary.pdf", "unicode_file": "Übersicht.pdf"}, {}),
        )
        for label, different, renamed in cases:
            with self.subTest(label):
                duplicate = OTHER_REPORT._replace(**different)
                sources = {
                    FIRST: attached_pdf(REPORT),
                    SECOND: attached_pdf(duplicate),
                    THIRD: attached_pdf(NUMBERED_REPORT),
                }
                warnings, data = self.prepare(sources)
                self.check_renaming(warnings, True)
                expected = duplicate._replace(key="report.pdf (2)", **renamed)
                self.assertEqual(read_attachments(data), [NUMBERED_REPORT, REPORT, expected])

    def test_numbered_file_name_alone_is_not_renamed(self):
        sources = {FIRST: attached_pdf(REPORT), SECOND: attached_pdf(NUMBERED_REPORT)}
        warnings, data = self.prepare(sources)
        self.check_renaming(warnings, False)
        self.assertEqual(read_attachments(data), [NUMBERED_REPORT, REPORT])

    def test_partial_input_omits_attachments_with_a_warning(self):
        attachments = (NOTE, ZEBRA)
        warnings, data = self.prepare({FIRST: attached_pdf(*attachments)}, pages="1")
        self.assertTrue(any("attachment" in item for item in warnings), warnings)
        self.assertEqual(len(Document(data).pages), 1)
        self.check_no_attachments(data, attachments)

    def test_split_parts_have_no_attachments(self):
        attachments = (NOTE, ZEBRA)
        directory, _ = self.run_cli(
            {FIRST: attached_pdf(*attachments)},
            "split", FIRST, "--before", "2", "--output-dir", PARTS,
        )
        parts = sorted((directory / PARTS).iterdir())
        self.assertEqual(len(parts), 2)
        for path in parts:
            with self.subTest(part=path.name):
                data = path.read_bytes()
                self.assertEqual(len(Document(data).pages), 1)
                self.check_no_attachments(data, attachments)


if __name__ == "__main__":
    unittest.main()
