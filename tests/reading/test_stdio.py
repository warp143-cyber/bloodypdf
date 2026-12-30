"""End to end tests for prepare with "-" as standard input or standard output.

Most checks compare a piped run with the same job on regular files, so they hold for any valid
encoding of the output. BLOODYPDF_CLI must name the executable under test. A missing value is
an error, not a skip.
"""

import json
import os
import select
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import navigation_pdf
from test_split_bookmarks import marker
from test_stream_mode import BINARY, COMPRESS, SOURCES, TEXT, StreamDocument

DASH = "-"
SOURCE = "input file.pdf"
OUTPUT = "prepared file.pdf"
TO_STDOUT = ("--output", DASH)
TO_FILE = ("--output", OUTPUT)
UNRELATED = b"these bytes are not part of the job"
USAGE_ERROR = {"outcome": "invalid_input", "reason": "invalid_arguments", "path": ""}


class Run(NamedTuple):
    code: int
    stdout: bytes
    stderr: bytes
    created: dict


def numbered_pdf(count):
    """Returns a PDF in which each page shows its own marker."""
    first_page = 4
    first_content = first_page + count
    kids = " ".join(f"{first_page + index} 0 R" for index in range(count))
    texts = [f"BT /F1 12 Tf 20 150 Td ({marker(page)}) Tj ET" for page in range(1, count + 1)]
    return build_pdf(
        [
            "<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            *(
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                " /Resources << /Font << /F1 3 0 R >> >>"
                f" /Contents {first_content + index} 0 R >>"
                for index in range(count)
            ),
            *(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream" for text in texts),
        ],
        "",
    )


def page_contents(data):
    """Returns the decoded content of each page in order."""
    document = StreamDocument(data)
    found = []
    for page in document.pages:
        value = document.get(page)["Contents"]
        target = document.get(value)
        parts = target if isinstance(target, list) else [value]
        found.append(b"\n".join(document.stream(part).decoded() for part in parts))
    return found


class StdioTest(unittest.TestCase):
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

    def run_cli(self, *args, files=None, data=UNRELATED, redirect=None):
        """Runs in a new directory that holds only the given files.

        Standard input is a pipe with the data, or the named file if redirect is set. The given
        files must not change. Everything else in the directory is returned as created.
        """
        files = files or {}
        directory = self.new_directory(files)
        options = {"cwd": directory, "capture_output": True, "timeout": TIMEOUT_SECONDS}
        command = [str(self.cli), *args]
        if redirect is None:
            result = subprocess.run(command, input=data, check=False, **options)
        else:
            with (directory / redirect).open("rb") as source:
                result = subprocess.run(command, stdin=source, check=False, **options)
        after = {
            path.relative_to(directory).as_posix(): path.read_bytes() if path.is_file() else None
            for path in directory.rglob("*")
        }
        for name, content in files.items():
            self.assertTrue(after.pop(name, None) == content, f"{name} changed")
        return Run(result.returncode, result.stdout, result.stderr, after)

    def prepare(self, *args, **options):
        return self.run_cli("prepare", *args, **options)

    def reply(self, output):
        """Reads an output that must be exactly one JSON object on one line."""
        text = output.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        found = json.loads(text)
        self.assertIsInstance(found, dict)
        return found

    def saved_file(self, run):
        """Returns the JSON reply and the content of the only file that a run created."""
        self.assertEqual(run.code, 0, run.stderr)
        self.assertEqual(run.stderr, b"")
        self.assertEqual(set(run.created), {OUTPUT})
        found = self.reply(run.stdout)
        self.assertEqual((found["outcome"], found["path"]), ("saved", OUTPUT))
        data = run.created[OUTPUT]
        self.assertEqual(found["actual_bytes"], len(data))
        return found, data

    def baseline(self, source, *options):
        """Prepares one regular file into another."""
        run = self.prepare(SOURCE, *options, *TO_FILE, "--json", files={SOURCE: source})
        return self.saved_file(run)

    def check_stdout(self, run, data):
        """Checks that a run sent exactly this PDF to standard output and created no file."""
        self.assertEqual(run.code, 0, run.stderr)
        self.assertTrue(run.stdout == data, "standard output is not the expected PDF")
        self.assertEqual(run.created, {})

    def check_stdout_reply(self, run, expected, data):
        """Checks a PDF on standard output and the regular reply, in order, on standard error."""
        self.check_stdout(run, data)
        wanted = {**expected, "path": DASH}
        self.assertEqual(list(self.reply(run.stderr).items()), list(wanted.items()))

    def check_refused(self, run, code, expected, to_stdout=True):
        """Checks a JSON refusal that wrote no PDF anywhere."""
        self.assertEqual(run.code, code, run.stdout + run.stderr)
        answer, silent = (run.stderr, run.stdout) if to_stdout else (run.stdout, run.stderr)
        self.assertEqual(silent, b"")
        self.assertEqual(self.reply(answer), expected)
        self.assertEqual(run.created, {})

    def test_stdin_to_file(self):
        for label in ("text", "binary"):
            with self.subTest(label):
                source = SOURCES[label]
                expected, data = self.baseline(source)
                found, piped = self.saved_file(
                    self.prepare(DASH, *TO_FILE, "--json", data=source)
                )
                self.assertEqual(found, expected)
                self.assertTrue(piped == data, "stdin and file input differ")

                human = self.prepare(DASH, *TO_FILE, data=source)
                self.assertEqual((human.code, human.stderr), (0, b""))
                message = f"Saved {OUTPUT} ({len(data)} bytes)\n"
                self.assertEqual(human.stdout.decode("utf-8"), message)
                self.assertEqual(set(human.created), {OUTPUT})
                self.assertTrue(human.created[OUTPUT] == data, "human and JSON runs differ")

    def test_stdout_from_file_and_stdin(self):
        for label in ("text", "binary"):
            source = SOURCES[label]
            expected, data = self.baseline(source)
            jobs = {
                "file": (SOURCE, {"files": {SOURCE: source}}),
                "stdin": (DASH, {"data": source}),
            }
            for kind, (name, options) in jobs.items():
                with self.subTest(label, input=kind):
                    human = self.prepare(name, *TO_STDOUT, **options)
                    self.check_stdout(human, data)
                    self.assertEqual(human.stderr, b"")
                    run = self.prepare(name, *TO_STDOUT, "--json", **options)
                    self.check_stdout_reply(run, expected, data)

    def test_binary_data_survives_both_pipes(self):
        self.assertIn(b"\0", BINARY)
        self.assertIn(b"\r\n", BINARY)
        run = self.prepare(DASH, *TO_STDOUT, data=SOURCES["binary"])
        self.assertEqual(run.code, 0, run.stderr)
        (found,) = StreamDocument(run.stdout).images()
        self.assertTrue(found.raw == BINARY, "the image data changed")

    def test_redirected_file_is_accepted_as_stdin(self):
        source = SOURCES["text"]
        _, data = self.baseline(source)
        run = self.prepare(DASH, *TO_STDOUT, files={SOURCE: source}, redirect=SOURCE)
        self.check_stdout(run, data)

    def test_option_position_does_not_matter(self):
        source = SOURCES["text"]
        expected, data = self.baseline(source)
        for args in (
            (*TO_STDOUT, "--json", DASH),
            ("--json", DASH, *TO_STDOUT),
            (*TO_STDOUT, DASH, "--json"),
        ):
            with self.subTest(args=args):
                self.check_stdout_reply(self.prepare(*args, data=source), expected, data)

    def test_stdin_selection_among_several_files(self):
        numbered = numbered_pdf(4)
        files = {"first.pdf": SOURCES["text"], "last.pdf": SOURCES["text"]}

        def inputs(name):
            return ("first.pdf", "--pages", "4,2", name, "last.pdf")

        expected, data = self.saved_file(
            self.prepare(
                *inputs(SOURCE), *TO_FILE, "--json", files={**files, SOURCE: numbered}
            )
        )
        found, piped = self.saved_file(
            self.prepare(*inputs(DASH), *TO_FILE, "--json", files=files, data=numbered)
        )
        self.assertEqual(found, expected)
        self.assertEqual(found["page_count"], 4)
        self.assertTrue(piped == data, "stdin and file input differ")

        first, second, third, last = page_contents(piped)
        self.assertTrue(first == last == TEXT, "the regular inputs moved")
        self.assertIn(marker(4).encode("ascii"), second)
        self.assertIn(marker(2).encode("ascii"), third)

        run = self.prepare(*inputs(DASH), *TO_STDOUT, "--json", files=files, data=numbered)
        self.check_stdout_reply(run, expected, data)

    def test_compressed_streams(self):
        source = SOURCES["text"]
        expected, data = self.baseline(source, *COMPRESS)
        run = self.prepare(DASH, *COMPRESS, *TO_STDOUT, "--json", data=source)
        self.check_stdout_reply(run, expected, data)
        self.assertLess(len(run.stdout), len(source))
        (content,) = StreamDocument(run.stdout).contents()
        self.assertEqual(content.filters, ["FlateDecode"])
        self.assertTrue(content.decoded() == TEXT, "the decoded data changed")

    def test_warnings_stay_out_of_the_pdf(self):
        # The selected pages link to a page that is left out.
        source = navigation_pdf()
        selection = ("--pages", "1-2")
        files = {SOURCE: source}
        regular = self.prepare(*selection, SOURCE, *TO_FILE, "--json", files=files)
        expected, data = self.saved_file(regular)
        self.assertTrue(expected["warnings"], "the fixture causes no warning")

        human = self.prepare(*selection, DASH, *TO_STDOUT, data=source)
        self.check_stdout(human, data)
        self.assertEqual(human.stderr.decode("utf-8").splitlines(), expected["warnings"])
        run = self.prepare(*selection, DASH, *TO_STDOUT, "--json", data=source)
        self.check_stdout_reply(run, expected, data)

    def test_target_retry_exact_and_one_byte_short(self):
        source = SOURCES["text"]
        expected, data = self.baseline(source)
        size = len(data)
        short = ("--target", f"{size - 1}B")
        exact = ("--target", f"{size}B")
        miss = {"outcome": "limit_missed", "actual_bytes": size, "limit_bytes": size - 1}

        run = self.prepare(DASH, *short, *TO_STDOUT, "--json", data=source)
        self.check_refused(run, 2, miss)
        run = self.prepare(DASH, *short, *TO_FILE, "--json", data=source)
        self.check_refused(run, 2, miss, to_stdout=False)
        human = self.prepare(DASH, *short, *TO_STDOUT, data=source)
        self.assertEqual((human.code, human.stdout, human.created), (2, b"", {}))
        message = f"Smallest attempt was {size} bytes, above {size - 1} bytes\n"
        self.assertEqual(human.stderr.decode("utf-8"), message)

        run = self.prepare(DASH, *exact, *TO_STDOUT, "--json", data=source)
        self.check_stdout_reply(run, {**expected, "limit_bytes": size}, data)

    def test_bad_stdin_is_reported_like_an_extensionless_file(self):
        # A .pdf extension tells the CLI to try a PDF decoder even without a PDF header.
        plain = "input"
        source = SOURCES["text"]
        cases = {"empty": b"", "malformed": b"not a PDF\r\n\0", "cut short": source[:200]}
        for label, data in cases.items():
            with self.subTest(label):
                regular = self.prepare(plain, *TO_FILE, "--json", files={plain: data})
                expected = self.reply(regular.stdout)
                self.assertEqual(expected["outcome"], "invalid_input")
                self.check_refused(regular, 3, {**expected, "path": plain}, to_stdout=False)

                wanted = {**expected, "path": DASH}
                run = self.prepare(DASH, *TO_STDOUT, "--json", data=data)
                self.check_refused(run, 3, wanted)
                run = self.prepare(DASH, *TO_FILE, "--json", data=data)
                self.check_refused(run, 3, wanted, to_stdout=False)
                human = self.prepare(DASH, *TO_STDOUT, data=data)
                self.assertEqual((human.code, human.stdout, human.created), (3, b"", {}))
                self.assertEqual(human.stderr.decode("utf-8"), f"{expected['reason']} -\n")

    def test_missing_file_sends_no_pdf(self):
        missing = {"outcome": "invalid_input", "reason": "file_missing", "path": "absent.pdf"}
        for inputs in (("absent.pdf",), (DASH, "absent.pdf"), ("absent.pdf", DASH)):
            with self.subTest(inputs=inputs):
                source = SOURCES["text"]
                run = self.prepare(*inputs, *TO_STDOUT, "--json", data=source)
                self.check_refused(run, 3, missing)
                human = self.prepare(*inputs, *TO_STDOUT, data=source)
                self.assertEqual((human.code, human.stdout, human.created), (3, b"", {}))
                self.assertEqual(human.stderr, b"file_missing absent.pdf\n")

    def test_usage_errors(self):
        files = {SOURCE: SOURCES["text"]}
        cases = {
            "two stdin": ((DASH, DASH, *TO_STDOUT), True),
            "two stdin with a selection": ((DASH, "--pages", "1", DASH, *TO_STDOUT), True),
            "two stdin around a file": ((DASH, SOURCE, DASH, *TO_STDOUT), True),
            "stdout is not an input": (TO_STDOUT, True),
            "unknown option": ((DASH, *TO_STDOUT, "--unknown"), True),
            "missing value": ((DASH, *TO_STDOUT, "--target"), True),
            "two stdin to a file": ((DASH, DASH, *TO_FILE), False),
            "no output": ((DASH,), False),
        }
        for label, (args, to_stdout) in cases.items():
            with self.subTest(label):
                # --json comes first so that a missing value stays missing.
                options = {"files": files, "data": SOURCES["text"]}
                run = self.prepare("--json", *args, **options)
                self.check_refused(run, 3, USAGE_ERROR, to_stdout)
                human = self.prepare(*args, **options)
                self.assertEqual((human.code, human.stdout, human.created), (3, b"", {}))
                self.assertIn(b"Usage:", human.stderr)

    def test_split_does_not_read_stdin(self):
        run = self.run_cli(
            "split", DASH, "--before", "2", "--output-dir", "parts", "--json", data=numbered_pdf(2)
        )
        self.assertEqual(run.code, 3, run.stdout + run.stderr)
        self.assertEqual(self.reply(run.stdout)["outcome"], "invalid_input")
        self.assertEqual(run.created, {})

    def test_existing_output_is_protected(self):
        source = SOURCES["text"]
        files = {SOURCE: source, OUTPUT: b"keep this file"}
        # run_cli checks that both files stay unchanged.
        regular = self.prepare(SOURCE, *TO_FILE, "--json", files=files)
        expected = self.reply(regular.stdout)
        self.assertEqual((expected["outcome"], expected["path"]), ("output_error", OUTPUT))
        self.check_refused(regular, 4, expected, to_stdout=False)
        run = self.prepare(DASH, *TO_FILE, "--json", files=files, data=source)
        self.check_refused(run, 4, expected, to_stdout=False)

    def test_redirected_source_is_not_overwritten(self):
        run = self.prepare(
            DASH, "--output", SOURCE, "--json", files={SOURCE: SOURCES["text"]}, redirect=SOURCE
        )
        self.assertEqual(run.code, 4, run.stdout + run.stderr)
        found = self.reply(run.stdout)
        self.assertEqual((found["outcome"], found["path"]), ("output_error", SOURCE))
        self.assertEqual(run.created, {})

    def test_file_named_dash_needs_a_directory(self):
        source = SOURCES["text"]
        _, data = self.baseline(source)
        dash_file = {DASH: source}
        self.check_stdout(self.prepare("./-", *TO_STDOUT, files=dash_file), data)

        # A bare dash means stdin even where a file has that name.
        numbered = numbered_pdf(2)
        _, other = self.baseline(numbered)
        self.assertNotEqual(other, data)
        run = self.prepare(DASH, *TO_STDOUT, files=dash_file, data=numbered)
        self.check_stdout(run, other)
        # The file is a different input, so both may be used together.
        run = self.prepare("./-", DASH, *TO_FILE, "--json", files=dash_file, data=numbered)
        found, _ = self.saved_file(run)
        self.assertEqual(found["page_count"], 3)

        run = self.prepare(DASH, "--output", "./-", "--json", data=source)
        self.assertEqual((run.code, run.stderr), (0, b""))
        self.assertEqual(self.reply(run.stdout)["path"], "./-")
        self.assertEqual(set(run.created), {DASH})
        self.assertTrue(run.created[DASH] == data, "the file named dash is wrong")

    @unittest.skipUnless(hasattr(os, "openpty"), "needs a pseudoterminal")
    def test_terminal_output_is_refused(self):
        directory = self.new_directory({})
        controller, terminal = os.openpty()
        self.addCleanup(os.close, controller)
        self.addCleanup(os.close, terminal)
        result = subprocess.run(
            [str(self.cli), "prepare", DASH, *TO_STDOUT, "--json"],
            cwd=directory,
            input=SOURCES["text"],
            stdout=terminal,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertIn(result.returncode, (3, 4), result.stderr)
        self.assertNotEqual(self.reply(result.stderr)["outcome"], "saved")
        readable, _, _ = select.select([controller], [], [], 0)
        self.assertEqual(readable, [], "the terminal received output")
        self.assertEqual(list(directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
