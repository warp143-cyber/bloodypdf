"""End to end tests for prepare --streams keep|compress.

Streams are read back by their stored length and decoded with zlib, so the checks share no code
with the CLI. BLOODYPDF_CLI must name the executable under test. A missing value is an error,
not a skip.
"""

import base64
import json
import random
import re
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_preservation import XREF_TABLE, Document, parse, require

SOURCE = "input file.pdf"
OUTPUT = "prepared file.pdf"
KEEP = ("--streams", "keep")
COMPRESS = ("--streams", "compress")
MODES = (KEEP, COMPRESS)
TARGET = ("--target", "1MB")
TARGET_BYTES = 1_000_000

STREAM_START = re.compile(rb"\s*stream\r?\n")
STREAM_END = re.compile(rb"(?:\r\n|\r|\n)?endstream\s*endobj\b")

LINE = b"BT /F1 12 Tf 20 150 Td (The same line again) Tj ET\n"
TEXT = LINE * 200
DRAW_IMAGE = b"q 100 0 0 100 20 20 cm /Im0 Do Q"
WIDTH = 64
PIXELS = b"".join(bytes([row]) * WIDTH for row in range(WIDTH))
# Every byte value, a false stream end and a trailing line break that belongs to the data.
BINARY = (bytes(range(256)) * 16)[: WIDTH * WIDTH - 13] + b"\nendstream\r\n\n"
NOISE = random.Random(3).randbytes(WIDTH * WIDTH)
# Each row starts with PNG filter type 0, which stores the row unchanged.
PREDICTED = b"".join(
    b"\0" + PIXELS[start : start + WIDTH] for start in range(0, len(PIXELS), WIDTH)
)
FLATE = "/Filter /FlateDecode"
PREDICTOR = f"/DecodeParms << /Predictor 15 /Colors 1 /BitsPerComponent 8 /Columns {WIDTH} >>"


def stream(payload, entries=""):
    header = f"<< {entries} /Length {len(payload)} >>\nstream\n"
    return header.encode("ascii") + payload + b"\nendstream"


def image(payload, entries=""):
    """Returns a square 8-bit gray image whose encoded data is the payload."""
    return stream(
        payload,
        f"/Type /XObject /Subtype /Image /Width {WIDTH} /Height {WIDTH}"
        f" /ColorSpace /DeviceGray /BitsPerComponent 8 {entries}",
    )


def pdf(contents, images=(), page_count=1):
    """Returns a PDF whose pages all share the given content and image streams."""
    first_page = 4
    first_stream = first_page + page_count
    references = [f"{first_stream + index} 0 R" for index in range(len(contents) + len(images))]
    content = references[: len(contents)]
    drawn = references[len(contents) :]
    content_entry = content[0] if len(content) == 1 else f"[{' '.join(content)}]"
    names = " ".join(f"/Im{index} {reference}" for index, reference in enumerate(drawn))
    page = (
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
        f" /Resources << /Font << /F1 3 0 R >> /XObject << {names} >> >>"
        f" /Contents {content_entry} >>"
    )
    kids = " ".join(f"{first_page + index} 0 R" for index in range(page_count))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *[page.encode("ascii")] * page_count,
        *contents,
        *images,
    ]
    out = bytearray(b"%PDF-1.7\n")
    table = b"0000000000 65535 f \n"
    for number, body in enumerate(objects, start=1):
        table += b"%010d 00000 n \n" % len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref_at = len(out)
    size = len(objects) + 1
    out += b"xref\n0 %d\n%s" % (size, table)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref_at)
    return bytes(out)


class Stream(NamedTuple):
    entries: dict
    filters: list
    raw: bytes

    def attributes(self):
        """Returns the entries that no stream mode may change."""
        return {
            key: value for key, value in self.entries.items() if key not in ("Length", "Filter")
        }

    def decoded(self):
        data = self.raw
        for name in self.filters:
            require(name == "FlateDecode", f"unexpected filter {name}")
            decoder = zlib.decompressobj()
            data = decoder.decompress(data) + decoder.flush()
            require(decoder.eof, "the Flate data is cut short")
            require(not decoder.unused_data, "data follows the Flate stream")
        return data


class StreamDocument(Document):
    """Adds stream data to the strict reader."""

    def __init__(self, data):
        super().__init__(data)
        self.data = data
        xref_at = int(re.search(rb"startxref\s+(\d+)", data)[1])
        self.offsets = [int(item) for item in XREF_TABLE.match(data, xref_at)[2].split()[::3]]

    def stream(self, reference):
        header = self.data.index(b"obj", self.offsets[reference.number])
        entries, at = parse(self.data, header + len(b"obj"))
        opening = STREAM_START.match(self.data, at)
        require(opening, f"{reference} is not a stream")
        end = opening.end() + self.get(entries["Length"])
        require(STREAM_END.match(self.data, end), f"the length of {reference} is wrong")
        filters = self.get(entries.get("Filter")) or []
        if isinstance(filters, str):
            filters = [filters]
        return Stream(entries, filters, self.data[opening.end() : end])

    def contents(self):
        """Returns the content streams of the first page in order."""
        value = self.get(self.pages[0])["Contents"]
        # A reference may lead to an array or directly to the only stream.
        target = self.get(value)
        return [self.stream(item) for item in (target if isinstance(target, list) else [value])]

    def images(self):
        """Returns the images of the first page in name order."""
        resources = self.get(self.get(self.pages[0])["Resources"])
        named = self.get(resources.get("XObject")) or {}
        return [self.stream(named[name]) for name in sorted(named)]

    def streams(self):
        return self.contents() + self.images()


SOURCES = {
    "text": pdf([stream(TEXT)]),
    "contents array": pdf([stream(b"q\n"), stream(TEXT), stream(LINE * 90), stream(b"Q\n")]),
    "raw image": pdf([stream(DRAW_IMAGE)], [image(PIXELS)]),
    "binary": pdf([stream(DRAW_IMAGE)], [image(BINARY)]),
    "noise": pdf([stream(DRAW_IMAGE)], [image(NOISE)]),
    "flate text": pdf([stream(zlib.compress(TEXT, 9), FLATE)]),
    "flate image": pdf(
        [stream(DRAW_IMAGE)], [image(zlib.compress(PREDICTED, 9), f"{FLATE} {PREDICTOR}")]
    ),
}
COMPRESSIBLE = ("text", "contents array", "raw image", "binary")


class StreamModeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_cli(self, source, *args):
        """Runs in a new directory and checks that the source is unchanged."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(source)
        result = subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertTrue((directory / SOURCE).read_bytes() == source, "the source changed")
        return directory, result

    def run_prepare(self, source, *options):
        return self.run_cli(source, "prepare", SOURCE, *options, "--output", OUTPUT, "--json")

    def check_files(self, directory, *expected):
        self.assertEqual({path.name for path in directory.iterdir()}, set(expected))

    def saved(self, directory, result):
        """Returns the content of the output after checking that the run succeeded."""
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
        self.check_files(directory, SOURCE, OUTPUT)
        return (directory / OUTPUT).read_bytes()

    def prepare(self, source, *options):
        return self.saved(*self.run_prepare(source, *options))

    def check_target_refused(self, source, *options):
        """Checks the refusal of a PDF that is accepted without a target.

        A PDF gets a single attempt, so the reported size is that of the output without a target.
        """
        size = len(self.prepare(source, *options))
        self.assertGreater(size, TARGET_BYTES)
        directory, result = self.run_prepare(source, *options, *TARGET)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"outcome": "limit_missed", "actual_bytes": size, "limit_bytes": TARGET_BYTES},
        )
        self.check_files(directory, SOURCE)

    def check_lossless(self, source, data):
        """Checks the data and attributes of every stream and returns (before, after) pairs."""
        before = StreamDocument(source).streams()
        after = StreamDocument(data).streams()
        self.assertEqual(len(after), len(before))
        pairs = list(zip(before, after))
        for index, (old, new) in enumerate(pairs):
            with self.subTest(stream=index):
                self.assertTrue(new.decoded() == old.decoded(), "the decoded data changed")
                self.assertEqual(new.attributes(), old.attributes())
                self.assertLessEqual(len(new.raw), len(old.raw))
        return pairs

    def test_keep_is_the_default_and_preserves_encoded_bytes(self):
        for label, source in SOURCES.items():
            with self.subTest(label):
                data = self.prepare(source, *KEEP)
                self.assertTrue(data == self.prepare(source), "keep differs from the default")
                for old, new in self.check_lossless(source, data):
                    self.assertEqual(new.filters, old.filters)
                    self.assertTrue(new.raw == old.raw, "the encoded data changed")

    def test_compress_shrinks_raw_streams_without_loss(self):
        for label in COMPRESSIBLE:
            with self.subTest(label):
                source = SOURCES[label]
                data = self.prepare(source, *COMPRESS)
                self.assertLess(len(data), len(self.prepare(source, *KEEP)))
                pairs = self.check_lossless(source, data)
                large = [(old, new) for old, new in pairs if len(old.raw) >= len(LINE) * 80]
                self.assertTrue(large, "the fixture has no large stream")
                for old, new in large:
                    self.assertEqual(new.filters, ["FlateDecode"])
                    self.assertLess(len(new.raw), len(old.raw) // 2)

    def test_compress_leaves_incompressible_data_raw(self):
        source = SOURCES["noise"]
        data = self.prepare(source, *COMPRESS)
        self.assertLessEqual(len(data), len(self.prepare(source, *KEEP)))
        self.check_lossless(source, data)
        (found,) = StreamDocument(data).images()
        self.assertEqual(found.filters, [])
        self.assertTrue(found.raw == NOISE, "the stored data changed")

    def test_compress_does_not_wrap_existing_flate_again(self):
        for label in ("flate text", "flate image"):
            with self.subTest(label):
                source = SOURCES[label]
                data = self.prepare(source, *COMPRESS)
                self.assertLessEqual(len(data), len(self.prepare(source, *KEEP)))
                for old, new in self.check_lossless(source, data):
                    if old.filters:
                        self.assertEqual(new.filters, old.filters)

    def test_external_stream_is_treated_alike_in_both_modes(self):
        """The embedded bytes of an external stream are not its data, so no filter may be added.

        Prepare may refuse such a file, but then the stream mode must not change that.
        """
        source = pdf([stream(DRAW_IMAGE)], [image(PIXELS, "/F (outside.bin)")])
        (original,) = StreamDocument(source).images()
        codes = []
        for mode in MODES:
            with self.subTest(mode=mode):
                directory, result = self.run_prepare(source, *mode)
                codes.append(result.returncode)
                if result.returncode:
                    found = json.loads(result.stdout or result.stderr)
                    self.assertNotEqual(found["outcome"], "saved")
                    self.check_files(directory, SOURCE)
                    continue
                (kept,) = StreamDocument(self.saved(directory, result)).images()
                self.assertEqual(kept.attributes(), original.attributes())
                self.assertEqual(kept.filters, [])
                self.assertTrue(kept.raw == original.raw, "the embedded bytes changed")
        self.assertEqual(len(set(codes)), 1, codes)

    def test_both_modes_are_reproducible(self):
        for label, source in SOURCES.items():
            for mode in MODES:
                with self.subTest(label, mode=mode):
                    first = self.prepare(source, *mode)
                    self.assertTrue(first == self.prepare(source, *mode), "two runs differ")

    def test_option_position_does_not_matter(self):
        source = SOURCES["text"]
        expected = self.prepare(source, *COMPRESS)
        orders = (
            (*COMPRESS, SOURCE, "--output", OUTPUT, "--json"),
            (SOURCE, "--output", OUTPUT, "--json", *COMPRESS),
            ("--pages", "1", SOURCE, *COMPRESS, "--json", "--output", OUTPUT),
        )
        for order in orders:
            with self.subTest(order=order):
                data = self.saved(*self.run_cli(source, "prepare", *order))
                self.check_lossless(source, data)
                self.assertEqual(StreamDocument(data).contents()[0].filters, ["FlateDecode"])
        # Without --pages the selection is the same, so the bytes must be too.
        data = self.saved(*self.run_cli(source, "prepare", *orders[0]))
        self.assertTrue(data == expected, "the option position changed the output")

    def test_target_applies_to_the_encoded_size(self):
        source = pdf([stream(LINE * (TARGET_BYTES * 6 // 5 // len(LINE)))])
        self.assertGreater(len(source), TARGET_BYTES)
        data = self.prepare(source, *COMPRESS, *TARGET)
        self.assertLessEqual(len(data), TARGET_BYTES)
        self.check_lossless(source, data)
        # The same input does not fit without compression.
        self.check_target_refused(source, *KEEP)

    def test_target_is_still_enforced_after_compression(self):
        # Base64 text shrinks by about a quarter, which leaves about 1.2 MB.
        noise = base64.b64encode(random.Random(5).randbytes(TARGET_BYTES * 6 // 5))
        source = pdf([stream(b"% " + noise + b"\n")])
        self.check_target_refused(source, *COMPRESS)

    def test_invalid_use_is_refused_without_output(self):
        source = pdf([stream(TEXT)], page_count=2)
        prepare = ("prepare", SOURCE, "--output", OUTPUT)
        split = ("split", SOURCE, "--before", "2", "--output-dir", "parts")
        # The calls are valid without --streams, so only the option can explain a refusal.
        self.saved(*self.run_cli(source, *prepare, "--json"))
        directory, result = self.run_cli(source, *split, "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.check_files(directory, SOURCE, "parts")

        cases = {
            "missing value": (prepare, ("--streams",)),
            "option as value": (prepare, ("--streams", "--json")),
            "empty value": (prepare, ("--streams", "")),
            "unknown value": (prepare, ("--streams", "fast")),
            "wrong case": (prepare, ("--streams", "Compress")),
            "joined value": (prepare, ("--streams=compress",)),
            "repeated value": (prepare, (*KEEP, *KEEP)),
            "conflicting values": (prepare, (*KEEP, *COMPRESS)),
            "split keep": (split, KEEP),
            "split compress": (split, COMPRESS),
        }
        refusal = {"outcome": "invalid_input", "reason": "invalid_arguments", "path": ""}
        for label, (command, options) in cases.items():
            # --json comes first so that a missing value stays missing.
            for args in ((*command, *options), (*command, "--json", *options)):
                with self.subTest(label, args=args):
                    directory, result = self.run_cli(source, *args)
                    self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                    self.check_files(directory, SOURCE)
                    # The CLI honors --json even where it stands in for a value.
                    if "--json" in args:
                        self.assertEqual(json.loads(result.stdout), refusal)
                    else:
                        self.assertEqual(result.stdout, "")
                        self.assertIn("Usage:", result.stderr)


class StreamReaderTest(unittest.TestCase):
    """Shows that the reader accepts the fixtures and notices the faults it exists to find."""

    def test_fixtures_are_read_completely(self):
        expected = {
            "text": [TEXT],
            "contents array": [b"q\n", TEXT, LINE * 90, b"Q\n"],
            "raw image": [DRAW_IMAGE, PIXELS],
            "binary": [DRAW_IMAGE, BINARY],
            "noise": [DRAW_IMAGE, NOISE],
            "flate text": [TEXT],
            "flate image": [DRAW_IMAGE, PREDICTED],
        }
        self.assertEqual(set(expected), set(SOURCES))
        for label, payloads in expected.items():
            with self.subTest(label):
                found = [item.decoded() for item in StreamDocument(SOURCES[label]).streams()]
                self.assertTrue(found == payloads, "the decoded data is wrong")
        self.assertEqual({len(PIXELS), len(BINARY), len(NOISE)}, {WIDTH * WIDTH})

    def test_wrong_length_is_noticed(self):
        length = b"/Length %d " % len(TEXT)
        source = SOURCES["text"]
        self.assertEqual(source.count(length), 1)
        # The equal width keeps every xref offset valid.
        damaged = source.replace(length, b"/Length %d " % (len(TEXT) - 9))
        with self.assertRaisesRegex(AssertionError, "length"):
            StreamDocument(damaged).streams()

    def test_damaged_flate_data_is_noticed(self):
        packed = zlib.compress(TEXT)
        cases = {"cut short": packed[:-1], "data follows": packed + b"\n"}
        for reason, payload in cases.items():
            with self.subTest(reason=reason):
                document = StreamDocument(pdf([stream(payload, FLATE)]))
                with self.assertRaisesRegex(AssertionError, reason):
                    document.contents()[0].decoded()


if __name__ == "__main__":
    unittest.main()
