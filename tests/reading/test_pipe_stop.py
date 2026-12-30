"""End to end tests for cancelling prepare while the other side of a pipe stalls.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import contextlib
import json
import os
import select
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_pipe_delivery import FROM_FILE, FROM_STDIN, LARGE, SOURCE, TIMEOUT_SECONDS, cli_path

COPY = "copy.pdf"
CANCELLED = 130
STOP_SECONDS = 5
POLL_SECONDS = 0.01
# The CLI gets this long to enter the blocking call after the pipe has stalled.
SETTLE_SECONDS = 0.2


def open_pipe():
    read_end, write_end = os.pipe()
    return open(read_end, "rb", buffering=0), open(write_end, "wb", buffering=0)


def is_empty(reader):
    """Only valid while a write end is open, because end of file also counts as readable."""
    return not select.select([reader], [], [], 0)[0]


def is_full(writer):
    return not select.select([], [writer], [], 0)[1]


@unittest.skipUnless(os.name == "posix", "needs POSIX signals and pipes")
class PipeStopTest(unittest.TestCase):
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
    def launch(self, *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE):
        """Starts the CLI and guarantees that it is killed and reaped afterwards."""
        with subprocess.Popen(
            [str(self.cli), *args],
            cwd=self.directory,
            env={**os.environ, "TMPDIR": str(self.scratch)},
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            bufsize=0,
        ) as process:
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def wait_for_stall(self, process, stalled):
        """Waits for the pipe to stall and checks that the CLI then stays alive."""
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while not stalled():
            if process.poll() is not None:
                self.fail(f"the CLI exited early with {process.returncode}")
            if time.monotonic() >= deadline:
                self.fail("the pipe did not stall")
            time.sleep(POLL_SECONDS)
        with self.assertRaises(subprocess.TimeoutExpired, msg="the CLI did not block"):
            process.wait(timeout=SETTLE_SECONDS)

    def check_cancelled(self, returncode, raw, path="-"):
        """The reply must be the only JSON object and fill exactly one line."""
        self.assertEqual(returncode, CANCELLED, raw)
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        self.assertEqual(
            json.loads(text), {"outcome": "output_error", "reason": "cancelled", "path": path}
        )

    def check_files(self, *expected):
        """Shows that neither the working nor the temporary directory holds staging files."""
        self.assertEqual({path.name for path in self.directory.iterdir()}, set(expected))
        self.assertEqual(list(self.scratch.iterdir()), [])

    def interrupt_reader(self, *args):
        """Sends SIGINT once the CLI has consumed a prefix and waits for more input."""
        # POSIX lets an empty pipe accept this many bytes without blocking.
        prefix = LARGE[: select.PIPE_BUF]
        reader, writer = open_pipe()
        with reader, writer:
            self.assertEqual(writer.write(prefix), len(prefix))
            with self.launch(*args, stdin=reader) as process:
                self.wait_for_stall(process, lambda: is_empty(reader))
                process.send_signal(signal.SIGINT)
                # The write end stays open, so end of file cannot be what releases the CLI.
                stdout, stderr = process.communicate(timeout=STOP_SECONDS)
        return process.returncode, stdout, stderr

    def test_interrupt_while_reading_for_stdout(self):
        returncode, stdout, stderr = self.interrupt_reader(*FROM_STDIN, "--json")
        self.check_cancelled(returncode, stderr)
        self.assertEqual(stdout, b"")
        self.check_files()

    def test_interrupt_while_reading_for_a_file(self):
        returncode, stdout, stderr = self.interrupt_reader(
            "prepare", "-", "--output", COPY, "--json"
        )
        self.check_cancelled(returncode, stdout, COPY)
        self.assertEqual(stderr, b"")
        self.check_files()

    def prepare_copy(self):
        """Returns the complete PDF, which a cancelled run may deliver only in part."""
        with self.launch("prepare", SOURCE, "--output", COPY, "--json") as process:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        return (self.directory / COPY).read_bytes()

    def test_terminate_while_writing_stdout(self):
        (self.directory / SOURCE).write_bytes(LARGE)
        expected = self.prepare_copy()
        reader, writer = open_pipe()
        with reader, writer, self.launch(*FROM_FILE, "--json", stdout=writer) as process:
            self.wait_for_stall(process, lambda: is_full(writer))
            process.send_signal(signal.SIGTERM)
            # Reading stdout before the exit would release the blocked write and hide a hang.
            process.wait(timeout=STOP_SECONDS)
            _, stderr = process.communicate(timeout=STOP_SECONDS)
            writer.close()
            received = reader.read()
        self.check_cancelled(process.returncode, stderr)
        self.assertTrue(received, "the CLI wrote nothing before the signal")
        self.assertTrue(expected.startswith(received), "stdout is not a prefix of the PDF")
        self.check_files(SOURCE, COPY)


if __name__ == "__main__":
    unittest.main()
