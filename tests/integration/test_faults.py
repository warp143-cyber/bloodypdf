"""TEST-3001-03: failed, cancelled and competing publication by the built CLI.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_faults.py
"""

import json
import os
import signal
import subprocess
import time
import unittest

from test_submission import TIMEOUT_SECONDS, SubmissionCase

POSIX = os.name == "posix"
if POSIX:
    import resource

FILE_LIMIT_BYTES = 512
# Resizing every photo keeps the job busy, and the finished job would be saved.
LARGE_JOB = ("photo A.jpg", "C.jpg") * 5 + ("--max-edge", "600")


def limit_file_size():
    """Make writes past the limit fail with EFBIG instead of killing the child."""
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_LIMIT_BYTES, FILE_LIMIT_BYTES))


class FaultCase(SubmissionCase):
    def entries(self):
        """List work and scratch, including hidden files and empty directories."""
        return set(self.work.parent.rglob("*"))

    def assert_added(self, before, *names):
        self.assertEqual({self.work / name for name in names}, self.entries() - before)
        self.assertEqual(set(), before - self.entries(), "existing entries disappeared")

    def split(self, source, output):
        return self.start("split", source, "--before", "2", "--output-dir", output, "--json")

    def assert_output_error(self, process, reason, output):
        value = self.result(process, "output_error")
        self.assertEqual(reason, value["reason"])
        self.assert_same_path(output, value["path"])


@unittest.skipUnless(POSIX, "needs POSIX resource limits")
class WriteFailureTests(FaultCase):
    """A101 and A102: the operating system refuses a write partway through."""

    def start_limited(self, *arguments):
        environment = dict(os.environ)
        environment.update({key: str(self.scratch) for key in ("TMPDIR", "TMP", "TEMP")})
        process = subprocess.Popen(
            [str(self.executable), *arguments], cwd=self.work, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=limit_file_size, restore_signals=False,
        )
        self.addCleanup(self.stop, process)
        return process

    def test_a101_a102_prepare_fails_mid_write_then_retries(self):
        before = self.entries()
        process = self.start_limited("prepare", "a.pdf", "--output", "failed.pdf", "--json")
        self.assert_output_error(process, "write_failed", "failed.pdf")
        self.assert_added(before)
        value = self.prepare("a.pdf", output="retry.pdf")
        self.assertGreater(value["actual_bytes"], FILE_LIMIT_BYTES, "limit was not crossed")
        self.assert_words("retry.pdf", ["ALPHA", "BETA"])
        self.assert_added(before, "retry.pdf")

    def test_a101_a102_split_fails_mid_write_then_retries(self):
        before = self.entries()
        process = self.start_limited(
            "split", "a.pdf", "--before", "2", "--output-dir", "failed", "--json",
        )
        self.assert_output_error(process, "write_failed", "failed")
        self.assert_added(before)
        self.result(self.split("a.pdf", "retry"), "saved")
        for name, word in (("retry/part-1.pdf", "ALPHA"), ("retry/part-2.pdf", "BETA")):
            self.assertGreater((self.work / name).stat().st_size, FILE_LIMIT_BYTES)
            self.assert_words(name, [word])
        self.assert_added(before, "retry", "retry/part-1.pdf", "retry/part-2.pdf")


@unittest.skipUnless(POSIX, "needs POSIX signals")
class CancellationTests(FaultCase):
    """A31 and A32: SIGINT during a job that would otherwise be saved."""

    def timed_job(self, output):
        started = time.monotonic()
        self.prepare(*LARGE_JOB, output=output)
        return time.monotonic() - started

    def test_a31_interrupt_leaves_nothing_and_allows_retry(self):
        # The faster of two full runs excludes first-launch cost from the timing.
        duration = min(self.timed_job("full-1.pdf"), self.timed_job("full-2.pdf"))
        before = self.entries()
        for fraction in (0.25, 0.5):
            with self.subTest(fraction=fraction):
                process = self.start("prepare", *LARGE_JOB, "--output", "stopped.pdf", "--json")
                time.sleep(duration * fraction)
                self.assertIsNone(process.poll(), "job ended before the interrupt")
                process.send_signal(signal.SIGINT)
                _, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
                self.assertEqual(130, process.returncode, stderr)
                self.assert_added(before)
        self.prepare("a.pdf", output="stopped.pdf")
        self.assert_added(before, "stopped.pdf")


class SplitPublicationTests(FaultCase):
    """A30 and A33 for the directory that split publishes."""

    def test_split_reports_both_parts(self):
        before = self.entries()
        value = self.result(self.split("a.pdf", "parts"), "saved")
        parts = [self.work / "parts" / f"part-{number}.pdf" for number in (1, 2)]
        self.assertEqual(2, value["page_count"])
        self.assertEqual(sum(part.stat().st_size for part in parts), value["actual_bytes"])
        self.assert_added(before, "parts", *parts)

    def test_a30_occupied_split_directory_is_unchanged(self):
        (self.work / "parts").mkdir()
        self.protect("parts/notes.txt", b"unrelated content")
        before = self.entries()
        self.assert_output_error(self.split("a.pdf", "parts"), "already_exists", "parts")
        self.assert_added(before)

    def test_a33_two_splits_have_one_winner(self):
        self.prepare("--pages", "2,1", "a.pdf", output="reversed.pdf")
        sources = (("a.pdf", ("ALPHA", "BETA")), ("reversed.pdf", ("BETA", "ALPHA")))
        for attempt in range(5):
            output = f"race-{attempt}"
            before = self.entries()
            processes = [self.split(source, output) for source, _ in sources]
            values = [self.result(process) for process in processes]
            outcomes = [value["outcome"] for value in values]
            self.assertEqual(["output_error", "saved"], sorted(outcomes), values)
            winner = outcomes.index("saved")
            self.assertEqual("already_exists", values[1 - winner]["reason"])
            names = [f"{output}/part-1.pdf", f"{output}/part-2.pdf"]
            for name, word in zip(names, sources[winner][1]):
                self.assert_words(name, [word])
            self.assert_added(before, output, *names)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(POSIX, "needs POSIX signals")
class MissCancellationTest(FaultCase):
    def test_interrupt_during_size_search_takes_precedence_over_miss(self):
        before = self.entries()
        args = ("C.jpg",) * 5 + ("--target", "1KB", "--output", "miss.pdf", "--json")
        # Exclude first-launch executable verification and establish that this
        # input actually misses the target without a signal.
        started = time.monotonic()
        self.result(self.start("prepare", *args), "limit_missed")
        duration = time.monotonic() - started
        process = self.start("prepare", *args)
        time.sleep(min(duration / 3, 0.2))
        self.assertIsNone(process.poll())
        process.send_signal(signal.SIGINT)
        stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        self.assertEqual(130, process.returncode, (stdout, stderr))
        self.assertEqual({"outcome": "output_error", "reason": "cancelled", "path": "miss.pdf"},
                         json.loads(stdout))
        self.assert_added(before)
