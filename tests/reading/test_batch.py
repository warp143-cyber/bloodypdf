"""End to end tests for batch with mixed inputs, run one at a time and in parallel.

Each batch is compared with separate prepare runs of the same inputs, so the checks hold for any
valid encoding of the output. BLOODYPDF_CLI must name the executable under test. A missing value
is an error, not a skip.
"""

import json
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_preservation import navigation_pdf
from test_stdio import numbered_pdf
from test_stream_mode import COMPRESS, SOURCES, TEXT, StreamDocument

OUTPUT_DIR = "prepared files"
JOB_COUNTS = ("1", "2", "8")
DAMAGED = b"not a PDF\r\n\0"


class Batch(NamedTuple):
    code: int
    stdout: bytes
    tree: dict


class Expected(NamedTuple):
    code: int
    rows: list
    tree: dict


def png(width, height):
    """Returns an opaque RGB image with a color gradient."""

    def chunk(kind, data):
        checksum = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    rows = b"".join(
        b"\0" + b"".join(bytes((x * 255 // width, y * 255 // height, 128)) for x in range(width))
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def output_path(index):
    return f"{OUTPUT_DIR}/{index:06d}.pdf"


def read_tree(directory):
    """Maps each path below the directory to its content. Directories have no content."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes() if path.is_file() else None
        for path in directory.rglob("*")
    }


class BatchTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, files):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        for name, data in files.items():
            (directory / name).write_bytes(data)
        return directory

    def run_cli(self, directory, *args):
        return subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def prepare_each(self, files, inputs, *options):
        """Returns what a batch must report and leave behind, based on single prepare runs."""
        directory = self.new_directory(files)
        (directory / OUTPUT_DIR).mkdir()
        codes = []
        rows = []
        for index, name in enumerate(inputs, start=1):
            output = str(Path(output_path(index)))
            run = self.run_cli(directory, "prepare", name, *options, "--output", output, "--json")
            self.assertEqual(run.stderr, b"")
            codes.append(run.returncode)
            rows.append(
                {"index": index, "input": name, "output": output, "result": json.loads(run.stdout)}
            )
        return Expected(max(codes), rows, read_tree(directory))

    def run_batch(self, files, inputs, *options):
        """Runs a batch that gets past its global checks, so standard error must stay empty."""
        directory = self.new_directory(files)
        run = self.run_cli(directory, "batch", *inputs, "--output-dir", OUTPUT_DIR, *options)
        self.assertEqual(run.stderr, b"")
        return Batch(run.returncode, run.stdout, read_tree(directory))

    def check_batch(self, batch, expected):
        """Checks the exit code, the JSON Lines report and every file in the directory."""
        self.assertEqual(batch.code, expected.code, batch.stdout)
        text = batch.stdout.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        rows = [json.loads(line) for line in text.removesuffix("\n").split("\n")]
        self.assertEqual(rows, expected.rows)
        # Equal dictionaries may differ in key order, but their serialized forms do not.
        self.assertEqual(json.dumps(rows), json.dumps(expected.rows))

        # The tree includes the sources, so this also finds changed inputs and stray files.
        self.assertEqual(set(batch.tree), set(expected.tree))
        for name, data in expected.tree.items():
            self.assertTrue(batch.tree[name] == data, f"{name} differs")

    def check_outcomes(self, expected, code, outcomes):
        """Checks that the fixtures cause the outcomes that a test is about."""
        self.assertEqual(expected.code, code)
        self.assertEqual([row["result"]["outcome"] for row in expected.rows], outcomes)
        saved = {
            output_path(index)
            for index, outcome in enumerate(outcomes, start=1)
            if outcome == "saved"
        }
        created = {name for name in expected.tree if name.startswith(f"{OUTPUT_DIR}/")}
        self.assertEqual(created, saved)

    def check_job_counts(self, files, inputs, expected, *options):
        """Checks that the default and every job count give the same bytes."""
        default = self.run_batch(files, inputs, *options)
        self.check_batch(default, expected)
        for jobs in JOB_COUNTS:
            with self.subTest(jobs=jobs):
                batch = self.run_batch(files, inputs, *options, "--jobs", jobs)
                self.check_batch(batch, expected)
                self.assertEqual(batch.stdout, default.stdout)

    def test_damaged_input_leaves_a_gap(self):
        files = {
            "first file.pdf": SOURCES["text"],
            "damaged.pdf": DAMAGED,
            "last.pdf": SOURCES["binary"],
        }
        expected = self.prepare_each(files, files)
        self.check_outcomes(expected, 3, ["saved", "invalid_input", "saved"])
        self.check_job_counts(files, files, expected)

    def test_all_good_inputs_succeed(self):
        files = {"one.pdf": SOURCES["text"], "two.pdf": numbered_pdf(2)}
        expected = self.prepare_each(files, files)
        self.check_outcomes(expected, 0, ["saved", "saved"])
        self.check_job_counts(files, files, expected)

    def test_mixed_source_types_keep_input_order(self):
        # The largest job comes first, so parallel jobs are likely to finish out of order.
        files = {
            "large.pdf": numbered_pdf(200),
            "damaged.pdf": DAMAGED,
            "picture.png": png(40, 30),
            "text.pdf": SOURCES["text"],
            "notes.txt": b"plain text",
            "binary.pdf": SOURCES["binary"],
            "UPPER.PNG": png(30, 40),
            "small.pdf": numbered_pdf(1),
        }
        # A missing file and a repeated file are jobs of their own.
        inputs = [*files, "absent.pdf", "text.pdf"]
        expected = self.prepare_each(files, inputs)
        self.check_outcomes(
            expected,
            3,
            [
                "saved",
                "invalid_input",
                "saved",
                "saved",
                "invalid_input",
                "saved",
                "saved",
                "saved",
                "invalid_input",
                "saved",
            ],
        )
        self.assertEqual(expected.rows[8]["result"]["reason"], "file_missing")
        self.check_job_counts(files, inputs, expected)

    def test_target_miss_does_not_stop_the_batch(self):
        small = {"small.pdf": numbered_pdf(1)}
        size = self.prepare_each(small, small).rows[0]["result"]["actual_bytes"]
        target = ("--target", f"{size}B")

        files = {**small, "large.pdf": numbered_pdf(20), "again.pdf": small["small.pdf"]}
        expected = self.prepare_each(files, files, *target)
        self.check_outcomes(expected, 2, ["saved", "limit_missed", "saved"])
        self.assertEqual(expected.rows[1]["result"]["limit_bytes"], size)
        self.check_job_counts(files, files, expected, *target)

        # The highest code wins, even if a lower one comes later.
        files = {"damaged.pdf": DAMAGED, **files}
        expected = self.prepare_each(files, files, *target)
        self.check_outcomes(expected, 3, ["invalid_input", "saved", "limit_missed", "saved"])
        self.check_job_counts(files, files, expected, *target)

    def test_stream_option_applies_to_every_job(self):
        files = {
            "first.pdf": SOURCES["text"],
            "damaged.pdf": DAMAGED,
            "last.pdf": SOURCES["text"],
        }
        expected = self.prepare_each(files, files, *COMPRESS)
        self.check_outcomes(expected, 3, ["saved", "invalid_input", "saved"])
        for index in (1, 3):
            (content,) = StreamDocument(expected.tree[output_path(index)]).contents()
            self.assertEqual(content.filters, ["FlateDecode"])
            self.assertTrue(content.decoded() == TEXT, "the decoded data changed")
        self.check_job_counts(files, files, expected, *COMPRESS)

    def test_warnings_stay_with_their_job(self):
        # A lossy photo followed by a PDF lets us detect warnings leaking across jobs.
        files = {
            "picture.png": png(40, 30),
            "navigation.pdf": navigation_pdf(),
            "last.pdf": SOURCES["text"],
        }
        options = ("--preset", "lossy")
        expected = self.prepare_each(files, files, *options)
        self.check_outcomes(expected, 0, ["saved", "saved", "saved"])
        self.assertIn("Detail may be lost", expected.rows[0]["result"]["warnings"])
        self.assertEqual(expected.rows[-1]["result"]["warnings"], [])
        self.check_job_counts(files, files, expected, *options)

    def test_existing_output_directory_is_protected(self):
        directory = self.new_directory({"input.pdf": SOURCES["text"]})
        (directory / OUTPUT_DIR).mkdir()
        (directory / output_path(1)).write_bytes(b"keep this file")
        before = read_tree(directory)
        for jobs in JOB_COUNTS:
            with self.subTest(jobs=jobs):
                run = self.run_cli(
                    directory, "batch", "input.pdf", "--output-dir", OUTPUT_DIR, "--jobs", jobs
                )
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(run.stdout, b"")
                error = json.loads(run.stderr)
                self.assertIsInstance(error, dict)
                self.assertNotEqual(error["outcome"], "saved")
                self.assertTrue(read_tree(directory) == before, "the directory changed")


if __name__ == "__main__":
    unittest.main()
