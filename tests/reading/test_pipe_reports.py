"""End to end tests for prepare when its own report cannot be written.

A lost report may stay lost, so no test expects it on the other stream. BLOODYPDF_CLI must name
the executable under test. A missing value is an error, not a skip.
"""

import contextlib
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_pipe_delivery import FROM_STDIN, READ_BYTES, SMALL, TIMEOUT_SECONDS, cli_path
from test_pipe_stop import (
    CANCELLED,
    POLL_SECONDS,
    SETTLE_SECONDS,
    STOP_SECONDS,
    is_empty,
    open_pipe,
)

NEW = "new.pdf"
REFERENCE = "reference.pdf"
WRITE_FAILED = 4
# This fits into an empty pipe, so writing it before the launch cannot block.
INVALID = b"This is not a PDF.\n"


@contextlib.contextmanager
def pipe_without_reader():
    reader, writer = open_pipe()
    reader.close()
    with writer:
        yield writer


def fill(writer):
    """Fills the pipe to its last byte, makes it blocking again and returns the byte count."""
    filled = 0
    os.set_blocking(writer.fileno(), False)
    # Large blocks can leave a gap that only single bytes fill. A full pipe returns None.
    for size in (READ_BYTES, 1):
        while written := writer.write(bytes(size)):
            filled += written
    os.set_blocking(writer.fileno(), True)
    return filled


@unittest.skipUnless(os.name == "posix", "needs POSIX signals and pipes")
class PipeReportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        self.directory = self.make_directory()
        self.scratch = self.make_directory()

    def make_directory(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        return Path(temporary.name)

    @contextlib.contextmanager
    def launch(
        self, *args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ):
        """Starts the CLI and guarantees that it is killed and reaped afterwards.

        Popen restores the default SIGPIPE action, so the CLI itself has to handle the signal.
        """
        with subprocess.Popen(
            [str(self.cli), *args],
            cwd=self.directory,
            env={**os.environ, "TMPDIR": str(self.scratch)},
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            bufsize=0,
        ) as process:
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def check_files(self, *expected):
        """Shows that neither the working nor the temporary directory holds staging files."""
        self.assertEqual({path.name for path in self.directory.iterdir()}, set(expected))
        self.assertEqual(list(self.scratch.iterdir()), [])

    def prepare_reference(self):
        """Returns the PDF of a run whose report is delivered."""
        with self.launch("prepare", "-", "--output", REFERENCE, "--json") as process:
            stdout, stderr = process.communicate(SMALL, timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        return (self.directory / REFERENCE).read_bytes()

    def test_closed_stdout_keeps_the_named_pdf(self):
        expected = self.prepare_reference()
        with (
            pipe_without_reader() as writer,
            self.launch("prepare", "-", "--output", NEW, "--json", stdout=writer) as process,
        ):
            _, stderr = process.communicate(SMALL, timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, WRITE_FAILED, stderr)
        self.check_files(REFERENCE, NEW)
        self.assertEqual((self.directory / NEW).read_bytes(), expected)

    def test_closed_stderr_fails_after_the_pdf_is_sent(self):
        expected = self.prepare_reference()
        with (
            pipe_without_reader() as writer,
            self.launch(*FROM_STDIN, "--json", stderr=writer) as process,
        ):
            stdout, _ = process.communicate(SMALL, timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, WRITE_FAILED)
        self.assertEqual(stdout, expected)
        self.check_files(REFERENCE)

    def wait_until_read(self, process, reader):
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while not is_empty(reader):
            if process.poll() is not None:
                self.fail(f"the CLI exited early with {process.returncode}")
            if time.monotonic() >= deadline:
                self.fail("the CLI did not read its input")
            time.sleep(POLL_SECONDS)

    def test_interrupt_while_reporting_invalid_input(self):
        self.interrupt_with_full_report_pipe(close_input=True)

    def test_interrupt_while_waiting_for_input_and_report_pipe_is_full(self):
        self.interrupt_with_full_report_pipe(close_input=False)

    def interrupt_with_full_report_pipe(self, close_input):
        input_reader, input_writer = open_pipe()
        report_reader, report_writer = open_pipe()
        with input_reader, input_writer, report_reader, report_writer:
            filled = fill(report_writer)
            self.assertEqual(input_writer.write(INVALID), len(INVALID))
            with self.launch(
                *FROM_STDIN, "--json", stdin=input_reader, stderr=report_writer
            ) as process:
                self.wait_until_read(process, input_reader)
                # Leave stdin open to stall the read, or close it to stall the error reply.
                if close_input:
                    input_writer.close()
                with self.assertRaises(subprocess.TimeoutExpired, msg="the CLI did not block"):
                    process.wait(timeout=SETTLE_SECONDS)
                process.send_signal(signal.SIGINT)
                # Reading stderr before the exit would release the blocked write and hide a hang.
                stdout, _ = process.communicate(timeout=STOP_SECONDS)
            report_writer.close()
            report = report_reader.read()
        self.assertEqual(process.returncode, CANCELLED)
        self.assertEqual(stdout, b"")
        self.assertEqual(report, bytes(filled), "the report was not blocked")
        self.check_files()


if __name__ == "__main__":
    unittest.main()
