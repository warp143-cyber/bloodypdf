"""End to end tests for prepare with real pipes and terminals.

They cover chunked standard input, a standard output without a reader and the refusal to write
a PDF to a terminal. BLOODYPDF_CLI must name the executable under test. A missing value is an
error, not a skip.
"""

import contextlib
import errno
import itertools
import json
import os
import random
import select
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import FIRST_EXCEPTION, Future, wait
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stream_mode import DRAW_IMAGE, LINE, StreamDocument, pdf, stream

try:
    import pty
except ImportError:
    pty = None

SOURCE = "input file.pdf"
OUTPUT = "prepared file.pdf"
FROM_STDIN = ("prepare", "-", "--output", "-")
FROM_FILE = ("prepare", SOURCE, "--output", "-")

READ_BYTES = 65_536
# The sizes straddle common buffer sizes and never line up with them.
CHUNK_SIZES = (1, 2, 3, 4_095, 4_097, 65_537)
# A pause after a tiny chunk lets the CLI see it as a short read.
TINY_CHUNK = 3
PAUSE_SECONDS = 0.005
# A killed process and the threads on its pipes get this long to finish.
CLEANUP_SECONDS = 5
# Terminal output can reach the other side shortly after the writer has exited.
TERMINAL_SECONDS = 0.5

# The noise is far larger than a pipe buffer and holds every byte value.
IMAGE_WIDTH = 2_048
IMAGE_HEIGHT = 1_536
NOISE = random.Random(11).randbytes(IMAGE_WIDTH * IMAGE_HEIGHT)
LARGE = pdf(
    [stream(DRAW_IMAGE)],
    [
        stream(
            NOISE,
            f"/Type /XObject /Subtype /Image /Width {IMAGE_WIDTH} /Height {IMAGE_HEIGHT}"
            " /ColorSpace /DeviceGray /BitsPerComponent 8",
        )
    ],
)
# This fits into a terminal buffer, so even a wrong write cannot block the CLI.
SMALL = pdf([stream(LINE)])


class Result(NamedTuple):
    returncode: int
    stdout: bytes
    stderr: bytes
    unsent: int


def chunked(data):
    view = memoryview(data)
    start = 0
    for size in itertools.cycle(CHUNK_SIZES):
        if start >= len(view):
            return
        yield view[start : start + size]
        start += size


def feed(stdin, data):
    """Writes the data in chunks, closes the pipe and returns the number of unsent bytes."""
    unsent = len(data)
    with stdin:
        try:
            for chunk in chunked(data):
                tiny = len(chunk) <= TINY_CHUNK
                while chunk:
                    written = stdin.write(chunk)
                    unsent -= written
                    chunk = chunk[written:]
                if tiny:
                    time.sleep(PAUSE_SECONDS)
        except BrokenPipeError:
            pass
        except OSError as error:
            # Windows can report a pipe without a reader as an invalid argument.
            if os.name != "nt" or error.errno != errno.EINVAL:
                raise
    return unsent


def drain(output):
    received = bytearray()
    while block := output.read(READ_BYTES):
        received += block
    return bytes(received)


def start(work, *args):
    """Runs the work in a daemon thread, so a stuck pipe cannot keep the test run alive."""
    future = Future()

    def run():
        try:
            future.set_result(work(*args))
        except BaseException as error:
            future.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    return future


def exchange(process, data):
    """Feeds the data in chunks while draining both outputs, so neither side can block the other.

    The process needs unbuffered pipes. Bytes that it refused by closing its input are counted
    in the result. Threads are used because Windows cannot select on pipes. After an error the
    process is killed and reaped, which also releases the threads.
    """
    deadline = time.monotonic() + TIMEOUT_SECONDS
    unsent = start(feed, process.stdin, data)
    stdout = start(drain, process.stdout)
    stderr = start(drain, process.stderr)
    futures = (unsent, stdout, stderr)
    try:
        done, pending = wait(futures, timeout=TIMEOUT_SECONDS, return_when=FIRST_EXCEPTION)
        for future in done:
            future.result()
        if pending:
            raise subprocess.TimeoutExpired(process.args, TIMEOUT_SECONDS)
        returncode = process.wait(timeout=max(0, deadline - time.monotonic()))
    except BaseException:
        process.kill()
        process.wait(timeout=CLEANUP_SECONDS)
        wait(futures, timeout=CLEANUP_SECONDS)
        raise
    return Result(returncode, stdout.result(), stderr.result(), unsent.result())


class PipeDeliveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    @contextlib.contextmanager
    def launch(self, *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE):
        """Starts the CLI and guarantees that it is gone afterwards.

        Python ignores SIGPIPE. Restoring the default means that the CLI has to handle it.
        """
        with subprocess.Popen(
            [str(self.cli), *args],
            cwd=self.directory,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            bufsize=0,
            restore_signals=True,
        ) as process:
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def write_source(self, data):
        (self.directory / SOURCE).write_bytes(data)

    def check_files(self, *expected):
        """Also shows that no file named "-" was created."""
        self.assertEqual({path.name for path in self.directory.iterdir()}, set(expected))

    def read_reply(self, raw):
        """Returns the only JSON object, which must fill exactly one line."""
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        return json.loads(text)

    def prepare_file(self, data):
        """Returns the JSON reply and the PDF of a run that uses only regular files."""
        self.write_source(data)
        with self.launch("prepare", SOURCE, "--output", OUTPUT, "--json") as process:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        return self.read_reply(stdout), (self.directory / OUTPUT).read_bytes()

    def run_piped(self, data, *args):
        with self.launch(*args, stdin=subprocess.PIPE) as process:
            return exchange(process, data)

    def check_delivered(self, result, expected):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.unsent, 0, "the CLI did not read all of its input")
        self.assertTrue(result.stdout == expected, "stdout differs from the regular output file")
        self.check_files(SOURCE, OUTPUT)

    def test_chunked_input_is_delivered_unchanged(self):
        reply, expected = self.prepare_file(LARGE)
        result = self.run_piped(LARGE, *FROM_STDIN)
        self.check_delivered(result, expected)
        (found,) = StreamDocument(result.stdout).images()
        self.assertTrue(found.decoded() == NOISE, "the image data changed")
        # Warnings are the only text that a successful run may print.
        self.assertEqual(result.stderr.decode("utf-8").splitlines(), reply["warnings"])

    def test_json_reply_stays_out_of_the_pdf(self):
        reply, expected = self.prepare_file(LARGE)
        self.assertIn(OUTPUT, reply.values())
        result = self.run_piped(LARGE, *FROM_STDIN, "--json")
        self.check_delivered(result, expected)
        self.assertEqual(
            self.read_reply(result.stderr),
            {key: "-" if value == OUTPUT else value for key, value in reply.items()},
        )

    def test_rejected_input_leaves_stdout_empty(self):
        for data in (b"", b"This is not a PDF.\n" * 1_000):
            with self.subTest(size=len(data)):
                result = self.run_piped(data, *FROM_STDIN, "--json")
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(result.stdout, b"")
                reply = self.read_reply(result.stderr)
                self.assertEqual((reply["outcome"], reply["path"]), ("invalid_input", "-"))
                self.check_files()

    def run_without_reader(self, *args):
        """Runs with a standard output whose reader is closed before the launch."""
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            with self.launch(*args, stdout=write_end) as process:
                _, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        finally:
            os.close(write_end)
        return process.returncode, stderr

    def test_closed_output_pipe_is_a_write_error(self):
        self.write_source(LARGE)
        # A negative return code would mean that a signal ended the CLI.
        with self.subTest("human"):
            returncode, stderr = self.run_without_reader(*FROM_FILE)
            self.assertEqual(returncode, 4, stderr)
            self.assertEqual(stderr, b"Could not write stdout\n")
        with self.subTest("json"):
            returncode, stderr = self.run_without_reader(*FROM_FILE, "--json")
            self.assertEqual(returncode, 4, stderr)
            self.assertEqual(
                self.read_reply(stderr),
                {"outcome": "output_error", "reason": "write_failed", "path": "-"},
            )
        self.check_files(SOURCE)

    def run_on_terminal(self, *args):
        """Returns the exit code, the start of the terminal output and stderr."""
        controller, terminal = pty.openpty()
        try:
            with self.launch(*args, stdout=terminal) as process:
                _, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
            # The terminal stays open here because closing it could discard unread output.
            ready, _, _ = select.select([controller], [], [], TERMINAL_SECONDS)
            shown = os.read(controller, READ_BYTES) if ready else b""
        finally:
            os.close(terminal)
            os.close(controller)
        return process.returncode, shown, stderr

    @unittest.skipIf(pty is None, "this platform has no pseudo-terminals")
    def test_terminal_output_is_refused(self):
        self.write_source(SMALL)
        for options in ((), ("--json",)):
            with self.subTest(options=options):
                returncode, shown, stderr = self.run_on_terminal(*FROM_FILE, *options)
                self.assertEqual(returncode, 4, stderr)
                self.assertEqual(shown, b"")
                self.assertTrue(stderr.strip(), "the refusal has no explanation")
                if options:
                    self.assertEqual(
                        self.read_reply(stderr),
                        {"outcome": "output_error", "reason": "terminal_output", "path": "-"},
                    )
                self.check_files(SOURCE)

    @unittest.skipIf(pty is None, "this platform has no pseudo-terminals")
    def test_terminal_does_not_affect_regular_output(self):
        self.write_source(SMALL)
        returncode, shown, stderr = self.run_on_terminal("prepare", SOURCE, "--output", OUTPUT)
        self.assertEqual(returncode, 0, stderr)
        self.assertIn(f"Saved {OUTPUT}".encode("ascii"), shown)
        self.check_files(SOURCE, OUTPUT)


if __name__ == "__main__":
    unittest.main()
