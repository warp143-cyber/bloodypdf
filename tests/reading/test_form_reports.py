"""End to end tests that forms commands never write a report into their own inputs.

Every redirection here appends, because a truncating one would destroy the input before the
CLI starts. BLOODYPDF_CLI must name the executable under test. A missing value is an error,
not a skip.
"""

import errno
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path, page

OUTPUT_FAILURE = 4
SOURCE = "skjema Café 日本 🙂.pdf"
VALUES = "verdier Øvre 日本 🙂.json"
REPORT = "rapport Résumé 日本.txt"
MISSING = "missing file"

INSPECT = ("forms", "inspect", SOURCE)
VALIDATE = ("forms", "validate", SOURCE, "--values", VALUES)
# Each command is paired with the inputs that it names.
COMMANDS = ((INSPECT, (SOURCE,)), (VALIDATE, (SOURCE, VALUES)))

STDOUT = ("stdout",)
STDERR = ("stderr",)
BOTH = ("stdout", "stderr")

DATA = build_pdf(
    [
        "<< /Type /Catalog /Pages 2 0 R /AcroForm 4 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        page("/Annots [5 0 R]"),
        "<< /Fields [5 0 R] /DA (/Helv 12 Tf 0 g) /DR << /Font << /Helv 6 0 R >> >> >>",
        "<< /Type /Annot /Subtype /Widget /FT /Tx /T (a) /Rect [10 20 90 40] /P 3 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
)
VALID_VALUES = b'{"a": "Oslo"}\n'
FIELDS = {
    "fields": [
        {
            "page": 1,
            "name": "a",
            "kind": "text",
            "value": None,
            "bounds": [10, 20, 90, 40],
            "choices": [],
            "read_only": False,
            "required": False,
            "max_length": None,
        }
    ]
}

HARD_LINKS_UNAVAILABLE = {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


@unittest.skipUnless(os.name == "posix", "needs POSIX file redirection")
class FormReportsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, source=DATA, values=VALID_VALUES):
        """Returns a new directory that holds only the source and the values."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(source)
        (directory / VALUES).write_bytes(values)
        return directory

    def hard_link(self, directory, name):
        """Links the report name to an input, or skips where the file system cannot."""
        try:
            os.link(directory / name, directory / REPORT)
        except OSError as error:
            if error.errno not in HARD_LINKS_UNAVAILABLE:
                raise
            self.skipTest(f"cannot create hard links ({error})")

    def snapshot(self, directory):
        return {path.name: path.read_bytes() for path in directory.iterdir()}

    def run_cli(self, directory, args, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
        return subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def run_appending(self, directory, args, target, streams):
        """Appends the named streams to the target and captures any other stream."""
        with (directory / target).open("ab") as report:
            return self.run_cli(directory, args, **dict.fromkeys(streams, report))

    def check_refused(self, directory, args, target, streams):
        before = self.snapshot(directory)
        result = self.run_appending(directory, args, target, streams)
        self.assertTrue(self.snapshot(directory) == before, "the command changed a file")
        self.assertEqual(result.returncode, OUTPUT_FAILURE, (result.stdout, result.stderr))

    def check_inputs_refused(self, args, inputs, streams):
        for name in inputs:
            with self.subTest(args=args, input=name, streams=streams):
                self.check_refused(self.new_directory(), args, name, streams)

    def check_links_refused(self, args, inputs, streams):
        for name in inputs:
            with self.subTest(args=args, linked=name, streams=streams):
                directory = self.new_directory()
                self.hard_link(directory, name)
                self.check_refused(directory, args, REPORT, streams)

    def normal_cases(self):
        """Yields valid calls, whose report goes to standard output."""
        for command, inputs in COMMANDS:
            for flags in ((), ("--json",)):
                for streams in (STDOUT, BOTH):
                    yield (*command, *flags), inputs, streams

    def malformed_cases(self):
        """Yields calls with bad usage.

        Text diagnostics use standard error. The stream for JSON diagnostics is not fixed,
        so those cases redirect both.
        """
        for command, inputs in COMMANDS:
            for extra in (("--unknown",), ("extra.pdf",)):
                yield (*command, *extra), inputs, STDERR
                yield (*command, *extra, "--json"), inputs, BOTH
        yield ("forms", "validate", SOURCE), (SOURCE,), STDERR
        yield ("forms", "validate", SOURCE, "--values"), (SOURCE,), STDERR
        yield ("forms", "validate", "--values", VALUES), (VALUES,), STDERR

    def test_report_is_refused_when_it_is_an_input(self):
        for case in self.normal_cases():
            self.check_inputs_refused(*case)

    def test_report_is_refused_when_it_is_a_hard_link_to_an_input(self):
        for case in self.normal_cases():
            self.check_links_refused(*case)

    def test_usage_diagnostics_are_refused_when_they_would_change_an_input(self):
        for case in self.malformed_cases():
            self.check_inputs_refused(*case)

    def test_usage_diagnostics_are_refused_through_a_hard_link(self):
        for case in self.malformed_cases():
            self.check_links_refused(*case)

    def test_failure_reports_are_refused_when_they_would_change_an_input(self):
        contents = {
            "unknown field": {"values": b'{"absent": "Oslo"}'},
            "truncated values": {"values": b'{"a": '},
            "source is not a PDF": {"source": b"not a pdf"},
        }
        for label, files in contents.items():
            for target in (SOURCE, VALUES):
                for flags in ((), ("--json",)):
                    with self.subTest(label, target=target, flags=flags):
                        directory = self.new_directory(**files)
                        self.check_refused(directory, (*VALIDATE, *flags), target, BOTH)

    def test_a_missing_input_does_not_expose_the_other_one(self):
        cases = {
            SOURCE: ("forms", "validate", SOURCE, "--values", MISSING),
            VALUES: ("forms", "validate", MISSING, "--values", VALUES),
        }
        for target, args in cases.items():
            for flags in ((), ("--json",)):
                with self.subTest(target=target, flags=flags):
                    self.check_refused(self.new_directory(), (*args, *flags), target, BOTH)

    def test_unrelated_file_receives_the_report(self):
        # A copy of an input has the same content but is still a different file.
        for label, existing in {"empty": b"", "copy of the source": DATA}.items():
            for command, _ in COMMANDS:
                with self.subTest(label, command=command):
                    directory = self.new_directory()
                    (directory / REPORT).write_bytes(existing)
                    before = self.snapshot(directory)
                    result = self.run_appending(directory, (*command, "--json"), REPORT, STDOUT)
                    self.assertEqual((result.returncode, result.stderr), (0, b""))

                    after = self.snapshot(directory)
                    report = after.pop(REPORT)
                    before.pop(REPORT)
                    self.assertTrue(after == before, "the command changed an input")
                    self.assertTrue(report.startswith(existing), "earlier content was lost")
                    found = json.loads(report[len(existing) :])
                    if command == INSPECT:
                        self.assertEqual(found, FIELDS)
                    else:
                        self.assertIs(found["valid"], True)

    def test_unrelated_file_receives_usage_diagnostics(self):
        for command, _ in COMMANDS:
            with self.subTest(command=command):
                directory = self.new_directory()
                result = self.run_appending(directory, (*command, "--unknown"), REPORT, STDERR)
                self.assertEqual((result.returncode, result.stdout), (INVALID_INPUT, b""))
                files = self.snapshot(directory)
                self.assertIn(b"Usage:", files.pop(REPORT))
                self.assertTrue(files == {SOURCE: DATA, VALUES: VALID_VALUES})

    def test_broken_stdout_pipe_is_an_output_failure(self):
        for command, _ in COMMANDS:
            for flags in ((), ("--json",)):
                with self.subTest(command=command, flags=flags):
                    directory = self.new_directory()
                    before = self.snapshot(directory)
                    reader, writer = os.pipe()
                    os.close(reader)
                    try:
                        result = self.run_cli(directory, (*command, *flags), stdout=writer)
                    finally:
                        os.close(writer)
                    self.assertEqual(result.returncode, OUTPUT_FAILURE, result.stderr)
                    self.assertTrue(self.snapshot(directory) == before, "a file changed")


if __name__ == "__main__":
    unittest.main()
