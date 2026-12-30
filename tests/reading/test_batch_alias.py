"""End to end tests for batch with its reports redirected to a file.

A redirection into any input must be refused before a byte is written or the output directory
is created. Every redirection here appends, because a truncating one would destroy the input
before the CLI starts. BLOODYPDF_CLI must name the executable under test. A missing value is an
error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_batch import OUTPUT_DIR, read_tree
from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import numbered_pdf
from test_stream_mode import SOURCES

SOURCE = "input file.pdf"
HARD_LINK = "linked file.pdf"
OTHER = "other file.pdf"
MISSING = "missing file.pdf"
REPORT = "report file.txt"
FOLDER = "scans"
CHILD = f"{FOLDER}/first page.pdf"
NESTED = f"{FOLDER}/nested/second page.pdf"
DATA = SOURCES["text"]

# Folder expansion stops at a depth of 32, so this many levels are always too many.
TOO_DEEP = 40

# Each case has a label, the batch arguments and the file that receives the output.
ALIASES = (
    ("regular input", (OTHER, SOURCE), SOURCE),
    ("hard link to an input", (OTHER, SOURCE), HARD_LINK),
    ("input after a missing file", (MISSING, SOURCE), SOURCE),
    ("folder child", (OTHER, FOLDER), CHILD),
    ("nested folder child", (FOLDER, "--recursive"), NESTED),
)
FORMATS = ((), ("--json",), ("--format", "csv"))
INVALID_OPTIONS = (
    ("--misspelled",),
    ("--jobs", "9"),
    ("--json", "--format", "csv"),
)


@unittest.skipUnless(os.name == "posix", "needs POSIX file redirection")
class BatchAliasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / NESTED).parent.mkdir(parents=True)
        (directory / SOURCE).write_bytes(DATA)
        os.link(directory / SOURCE, directory / HARD_LINK)
        (directory / OTHER).write_bytes(numbered_pdf(1))
        (directory / CHILD).write_bytes(numbered_pdf(2))
        (directory / NESTED).write_bytes(numbered_pdf(3))
        (directory / REPORT).write_bytes(b"")
        return directory

    def add_deep_folder(self, directory):
        """Makes a recursive expansion of the folder fail after its first child."""
        (directory / FOLDER / "/".join(["z"] * TOO_DEEP)).mkdir(parents=True)

    def run_batch(self, directory, args, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
        return subprocess.run(
            [str(self.cli), "batch", *args, "--output-dir", OUTPUT_DIR],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def error(self, output):
        """Reads an output that must be exactly one JSON object on one line."""
        text = output.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        error = json.loads(text)
        self.assertIsInstance(error, dict)
        return error

    def check_tree(self, directory, expected):
        """Checks all paths and contents, which also finds a stray output directory."""
        found = read_tree(directory)
        self.assertEqual(set(found), set(expected))
        for name, content in expected.items():
            self.assertTrue(found[name] == content, f"{name} has the wrong content")

    def check_silent_refusal(self, directory, args, target):
        """Checks a run whose standard error would append to an input."""
        before = read_tree(directory)
        with (directory / target).open("ab") as stderr:
            result = self.run_batch(directory, args, stderr=stderr)
        self.check_tree(directory, before)
        self.assertEqual(result.returncode, 4, result.stdout)
        self.assertEqual(result.stdout, b"")

    def test_report_cannot_be_appended_to_an_input(self):
        for label, args, target in ALIASES:
            for options in FORMATS:
                with self.subTest(label, options=options):
                    directory = self.new_directory()
                    before = read_tree(directory)
                    with (directory / target).open("ab") as stdout:
                        result = self.run_batch(directory, (*args, *options), stdout=stdout)
                    self.check_tree(directory, before)
                    self.assertEqual(result.returncode, 4, result.stderr)
                    error = self.error(result.stderr)
                    self.assertEqual(error["outcome"], "output_error")
                    self.assertEqual(error["reason"], "source_alias")

    def test_diagnostics_cannot_be_appended_to_an_input(self):
        for label, args, target in ALIASES:
            with self.subTest(label):
                self.check_silent_refusal(self.new_directory(), args, target)

    def test_both_streams_cannot_be_appended_to_an_input(self):
        for label, args, target in ALIASES:
            with self.subTest(label):
                directory = self.new_directory()
                before = read_tree(directory)
                with (directory / target).open("ab") as output:
                    result = self.run_batch(directory, args, stdout=output, stderr=output)
                self.check_tree(directory, before)
                self.assertEqual(result.returncode, 4)

    def test_usage_error_is_silent_if_it_would_change_an_input(self):
        for options in INVALID_OPTIONS:
            for target in (SOURCE, HARD_LINK):
                with self.subTest(options=options, target=target):
                    args = (OTHER, SOURCE, *options)
                    self.check_silent_refusal(self.new_directory(), args, target)

    def test_discovery_error_is_silent_if_it_would_change_an_input(self):
        # The explicit input follows the folder, so it needs protection before discovery ends.
        for target in (SOURCE, HARD_LINK, CHILD):
            with self.subTest(target=target):
                directory = self.new_directory()
                self.add_deep_folder(directory)
                self.check_silent_refusal(directory, (FOLDER, SOURCE, "--recursive"), target)

    def test_unrelated_file_receives_the_report(self):
        for options in FORMATS:
            args = (SOURCE, FOLDER, "--recursive", *options)
            directory = self.new_directory()
            regular = self.run_batch(directory, args)
            self.assertEqual(regular.returncode, 0, regular.stdout + regular.stderr)
            self.assertEqual(regular.stderr, b"")
            self.assertNotEqual(regular.stdout, b"")
            tree = read_tree(directory)
            self.assertIn(f"{OUTPUT_DIR}/000003.pdf", tree)

            # A copy of an input has the same content but is still a different file.
            for label, existing in (("empty", b""), ("copy of an input", DATA)):
                with self.subTest(label, options=options):
                    directory = self.new_directory()
                    (directory / REPORT).write_bytes(existing)
                    with (directory / REPORT).open("ab") as stdout:
                        result = self.run_batch(directory, args, stdout=stdout)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    self.check_tree(directory, {**tree, REPORT: existing + regular.stdout})

    def test_unrelated_file_receives_global_errors(self):
        # These are the failures from the silent cases, now with a safe place for the error.
        cases = [(SOURCE, *options) for options in INVALID_OPTIONS]
        cases.append((FOLDER, SOURCE, "--recursive"))
        for args in cases:
            with self.subTest(args=args):
                directory = self.new_directory()
                self.add_deep_folder(directory)
                before = read_tree(directory)
                with (directory / REPORT).open("ab") as stderr:
                    result = self.run_batch(directory, args, stderr=stderr)
                self.assertEqual(result.returncode, 3, result.stdout)
                self.assertEqual(result.stdout, b"")
                diagnostic = (directory / REPORT).read_bytes()
                self.assertNotEqual(self.error(diagnostic)["outcome"], "saved")
                self.check_tree(directory, {**before, REPORT: diagnostic})


if __name__ == "__main__":
    unittest.main()
