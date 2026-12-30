"""End to end tests for prepare with standard output redirected to a file.

A redirection into the source must be refused before any byte is written. Every redirection
here appends, because a truncating one would destroy the source before the CLI starts.
BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stream_mode import SOURCES

DASH = "-"
SOURCE = "input file.pdf"
HARD_LINK = "linked file.pdf"
OUTPUT = "prepared file.pdf"
REDIRECTED = "redirected file.pdf"
DATA = SOURCES["text"]
SOURCE_ALIAS = {"outcome": "output_error", "reason": "source_alias", "path": DASH}


@unittest.skipUnless(os.name == "posix", "needs POSIX file redirection")
class PipeAliasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self):
        """Returns a new directory that holds only the source."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(DATA)
        return directory

    def prepare(self, directory, name, output, stdout):
        """Runs with the source as standard input if the name is a dash."""
        stdin_path = directory / SOURCE if name == DASH else os.devnull
        with open(stdin_path, "rb") as stdin:
            return subprocess.run(
                [str(self.cli), "prepare", name, "--output", output, "--json"],
                cwd=directory,
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.PIPE,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )

    def prepare_appending(self, directory, name, target):
        with (directory / target).open("ab") as stdout:
            return self.prepare(directory, name, DASH, stdout)

    def reply(self, output):
        """Reads an output that must be exactly one JSON object on one line."""
        text = output.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        return json.loads(text)

    def check_files(self, directory, expected):
        """Checks the names and the exact content of all files."""
        found = {path.name: path.read_bytes() for path in directory.iterdir()}
        self.assertEqual(set(found), set(expected))
        for name, content in expected.items():
            self.assertTrue(found[name] == content, f"{name} has the wrong content")

    def test_source_is_refused_as_redirected_output(self):
        for name in (SOURCE, DASH):
            for target in (SOURCE, HARD_LINK):
                with self.subTest(input=name, target=target):
                    directory = self.new_directory()
                    expected = {SOURCE: DATA}
                    if target == HARD_LINK:
                        os.link(directory / SOURCE, directory / HARD_LINK)
                        expected[HARD_LINK] = DATA
                    result = self.prepare_appending(directory, name, target)
                    self.check_files(directory, expected)
                    self.assertEqual(result.returncode, 4, result.stderr)
                    self.assertEqual(self.reply(result.stderr), SOURCE_ALIAS)

    def test_status_cannot_be_appended_to_an_input(self):
        for name in (SOURCE, DASH):
            for binary in (True, False):
                for prefix in ([], ["missing.pdf"]):
                    with self.subTest(input=name, binary=binary, prefix=prefix):
                        directory = self.new_directory()
                        source = directory / SOURCE
                        target = directory / HARD_LINK
                        os.link(source, target)
                        with source.open("rb") as stdin, target.open("ab") as report:
                            result = subprocess.run(
                                [self.cli, "prepare", *prefix, name, "--output",
                                 DASH if binary else OUTPUT, "--json"],
                                cwd=directory,
                                stdin=stdin,
                                stdout=subprocess.PIPE if binary else report,
                                stderr=report if binary else subprocess.PIPE,
                                timeout=TIMEOUT_SECONDS,
                            )
                        self.assertEqual(result.returncode, 4)
                        self.assertEqual(result.stdout if binary else result.stderr, b"")
                        self.check_files(directory, {SOURCE: DATA, HARD_LINK: DATA})

    def test_report_is_refused_when_a_symlink_input_points_at_it(self):
        directory = self.new_directory()
        (directory / HARD_LINK).symlink_to(SOURCE)
        with (directory / SOURCE).open("ab") as report:
            result = self.prepare(directory, HARD_LINK, OUTPUT, report)
        self.assertEqual(result.returncode, 4)
        self.check_files(directory, {SOURCE: DATA, HARD_LINK: DATA})

    def test_usage_diagnostics_cannot_change_a_possible_source(self):
        for name in (SOURCE, DASH):
            for binary, json_mode in ((True, True), (False, True), (False, False)):
                with self.subTest(input=name, binary=binary, json=json_mode):
                    directory = self.new_directory()
                    source = directory / SOURCE
                    args = [self.cli, "prepare", name, "--output", DASH if binary else OUTPUT,
                            "--misspelled"]
                    if json_mode:
                        args.append("--json")
                    with source.open("rb") as stdin, source.open("ab") as report:
                        use_err = binary or not json_mode
                        result = subprocess.run(
                            args, cwd=directory, stdin=stdin, timeout=TIMEOUT_SECONDS,
                            stdout=subprocess.PIPE if use_err else report,
                            stderr=report if use_err else subprocess.PIPE,
                        )
                    self.assertEqual(result.returncode, 4)
                    self.assertEqual(result.stdout if use_err else result.stderr, b"")
                    self.check_files(directory, {SOURCE: DATA})

    def test_unrelated_file_receives_the_pdf(self):
        directory = self.new_directory()
        regular = self.prepare(directory, SOURCE, OUTPUT, subprocess.PIPE)
        self.assertEqual(regular.returncode, 0, regular.stdout + regular.stderr)
        expected = {**self.reply(regular.stdout), "path": DASH}
        pdf = (directory / OUTPUT).read_bytes()

        # A copy of the source has the same content but is still a different file.
        for label, existing in (("empty", b""), ("copy of the source", DATA)):
            for name in (SOURCE, DASH):
                with self.subTest(label, input=name):
                    directory = self.new_directory()
                    (directory / REDIRECTED).write_bytes(existing)
                    result = self.prepare_appending(directory, name, REDIRECTED)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(self.reply(result.stderr), expected)
                    self.check_files(directory, {SOURCE: DATA, REDIRECTED: existing + pdf})


if __name__ == "__main__":
    unittest.main()
