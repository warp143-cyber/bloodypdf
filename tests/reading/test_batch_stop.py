"""End to end tests for cancelling a batch after its first job has been reported.

The first job is small and the rest are expensive, so the signal arrives while most of the work
is still ahead. How many jobs finish before the CLI stops is left open. BLOODYPDF_CLI must name
the executable under test. A missing value is an error, not a skip.
"""

import contextlib
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_batch import OUTPUT_DIR, output_path, read_tree
from test_inspection import TIMEOUT_SECONDS, cli_path
from test_pipe_delivery import LARGE, READ_BYTES
from test_pipe_stop import CANCELLED, STOP_SECONDS
from test_stdio import numbered_pdf
from test_stream_mode import COMPRESS

SMALL_NAME = "small.pdf"
LARGE_NAME = "large.pdf"
FILES = {SMALL_NAME: numbered_pdf(1), LARGE_NAME: LARGE}
ROOT = Path(__file__).resolve().parents[2]
FORMATS = ("jsonl", "json")
SIGNALS = (signal.SIGINT, signal.SIGTERM)
# Enough work that the batch cannot finish between the first row and the signal.
LONG_BATCH = (SMALL_NAME, *[LARGE_NAME] * 30)
SHORT_BATCH = (SMALL_NAME, LARGE_NAME, SMALL_NAME)


def has_row(raw, report_format):
    """Tells whether an unfinished report already holds its first complete row."""
    try:
        text = raw.decode("utf-8").lstrip()
        if report_format == "json":
            text = text.removeprefix("[").lstrip()
        json.JSONDecoder().raw_decode(text)
    except ValueError:
        # The row is still incomplete. The caller fails if the rest never arrives.
        return False
    return True


@unittest.skipUnless(os.name == "posix", "needs POSIX signals and pipes")
class BatchStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        self.expected = {name: self.prepare(name) for name in FILES}

    def test_closing_bracket_survives_a_stop_after_the_last_row(self):
        """The signal lands between a delivered row and the end of its write, which timing cannot hit."""
        compiler = shutil.which("clang") or shutil.which("cc")
        self.assertIsNotNone(compiler, "needs a C compiler")
        program = self.make_directory() / "stream_stop"
        sources = ("libs/output/publish.c", "tests/fixtures/stream_stop.c")
        for command in ([compiler, "-std=c11", "-pthread", *sources, "-o", str(program)], [str(program)]):
            done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def make_directory(self, files=()):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        for name in files:
            (directory / name).write_bytes(FILES[name])
        return directory

    @contextlib.contextmanager
    def launch(self, directory, scratch, *args):
        """Starts the CLI and guarantees that it is killed and reaped afterwards."""
        with subprocess.Popen(
            [str(self.cli), *args],
            cwd=directory,
            env={**os.environ, "TMPDIR": str(scratch)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        ) as process:
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def launch_batch(self, directory, scratch, inputs, report_format):
        return self.launch(
            directory,
            scratch,
            "batch",
            *inputs,
            "--output-dir",
            OUTPUT_DIR,
            "--jobs",
            "1",
            "--format",
            report_format,
            *COMPRESS,
        )

    def prepare(self, name):
        """Returns the complete PDF that a batch job for this input must save."""
        directory = self.make_directory([name])
        output = "single.pdf"
        with self.launch(
            directory, self.make_directory(), "prepare", name, "--output", output, *COMPRESS
        ) as process:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        return (directory / output).read_bytes()

    def read_first_row(self, process, report_format):
        """Returns everything read from stdout up to and including the first complete row."""
        deadline = time.monotonic() + TIMEOUT_SECONDS
        received = b""
        while not has_row(received, report_format):
            remaining = max(0, deadline - time.monotonic())
            if not select.select([process.stdout], [], [], remaining)[0]:
                self.fail(f"no complete row arrived in time, only {received!r}")
            block = process.stdout.read(READ_BYTES)
            if not block:
                self.fail(f"stdout ended before the first row, after {received!r}")
            received += block
        return received

    def parse_report(self, raw, report_format):
        """Parses a finished report, which must be valid even after a cancellation."""
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        body = text.removesuffix("\n")
        self.assertFalse(body.endswith("\n"), text)
        if report_format == "json":
            rows = json.loads(body)
            self.assertIsInstance(rows, list)
            return rows
        return [json.loads(line) for line in body.split("\n")]

    def check_rows(self, rows, inputs):
        """Checks that the rows describe the first jobs, in order and all saved."""
        self.assertEqual(
            [(row["index"], row["input"], row["output"], row["result"]["outcome"]) for row in rows],
            [
                (index, name, output_path(index), "saved")
                for index, name in enumerate(inputs[: len(rows)], start=1)
            ],
        )

    def check_files(self, directory, scratch, inputs, saved):
        """Checks the sources and saved files, and that no staging files are left anywhere."""
        expected = {**FILES, OUTPUT_DIR: None}
        for index, name in enumerate(inputs[:saved], start=1):
            expected[output_path(index)] = self.expected[name]
        tree = read_tree(directory)
        self.assertEqual(set(tree), set(expected))
        for name, data in expected.items():
            self.assertTrue(tree[name] == data, f"{name} differs")
        self.assertEqual(list(scratch.iterdir()), [])

    def check_cancelled(self, returncode, raw):
        """The error must be the only JSON object on stderr and fill exactly one line."""
        self.assertEqual(returncode, CANCELLED, raw)
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        error = json.loads(text)
        self.assertEqual((error["outcome"], error["reason"]), ("output_error", "cancelled"))

    def check_stop(self, report_format, stop_signal):
        directory = self.make_directory(FILES)
        scratch = self.make_directory()
        first = directory / output_path(1)
        with self.launch_batch(directory, scratch, LONG_BATCH, report_format) as process:
            # A reported row proves that the CLI is past its startup and has saved the first file.
            received = self.read_first_row(process, report_format)
            committed = first.read_bytes()
            process.send_signal(stop_signal)
            rest, stderr = process.communicate(timeout=STOP_SECONDS)

        self.check_cancelled(process.returncode, stderr)
        rows = self.parse_report(received + rest, report_format)
        self.assertGreaterEqual(len(rows), 1)
        self.assertLess(len(rows), len(LONG_BATCH), "the batch was not cut short")
        self.check_rows(rows, LONG_BATCH)

        self.assertTrue(first.read_bytes() == committed, "the first saved file changed")
        # The signal can land after a file is published and before its row is written. That one
        # file may exist without a row, but it must be complete like all the others.
        saved = len(rows)
        if (directory / output_path(saved + 1)).exists():
            saved += 1
        self.check_files(directory, scratch, LONG_BATCH, saved)

    def test_signal_between_jobs_stops_the_batch(self):
        for report_format in FORMATS:
            for stop_signal in SIGNALS:
                with self.subTest(format=report_format, signal=stop_signal.name):
                    self.check_stop(report_format, stop_signal)

    def test_batch_without_a_signal_completes(self):
        for report_format in FORMATS:
            with self.subTest(format=report_format):
                directory = self.make_directory(FILES)
                scratch = self.make_directory()
                with self.launch_batch(directory, scratch, SHORT_BATCH, report_format) as process:
                    stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
                self.assertEqual(process.returncode, 0, stderr)
                self.assertEqual(stderr, b"")
                rows = self.parse_report(stdout, report_format)
                self.assertEqual(len(rows), len(SHORT_BATCH))
                self.check_rows(rows, SHORT_BATCH)
                self.check_files(directory, scratch, SHORT_BATCH, len(SHORT_BATCH))


if __name__ == "__main__":
    unittest.main()
