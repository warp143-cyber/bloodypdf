"""End to end tests for settings files that prepare and batch must refuse.

Every refusal is checked on each report route and must leave the directory unchanged.
BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import USAGE_ERROR
from test_stream_mode import SOURCES

SOURCE = "input.pdf"
SETTINGS = "my settings.json"
OUTPUT = "prepared.pdf"
OUTPUT_DIR = "prepared files"
LOAD = ("--settings", SETTINGS)
MAX_BYTES = 65536
VALID = b'{"version":1,"options":["--streams","compress"]}\n'
INVALID_SETTINGS = {"outcome": "invalid_input", "reason": "invalid_settings", "path": SETTINGS}

# Maps each route to its arguments and the stream that carries its JSON report.
TO_FILE = ("prepare", SOURCE, "--output", OUTPUT)
TO_STDOUT = ("prepare", SOURCE, "--output", "-")
BATCH = ("batch", SOURCE, "--output-dir", OUTPUT_DIR)
ROUTES = {
    "prepare to file": ((*TO_FILE, "--json"), "stdout"),
    "prepare to stdout": ((*TO_STDOUT, "--json"), "stderr"),
    "batch": (BATCH, "stderr"),
}


def settings(*options):
    return json.dumps({"version": 1, "options": options}).encode("utf-8")


def snapshot(directory):
    """Maps each path to its mode, modification time and content, without opening a FIFO."""
    found = {}
    for path in directory.rglob("*"):
        status = path.lstat()
        content = path.read_bytes() if path.is_file() else None
        found[path.relative_to(directory)] = (status.st_mode, status.st_mtime_ns, content)
    return found


class InvalidSettingsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, data=None):
        """Returns a directory with a valid source and, if data is given, a settings file."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(SOURCES["text"])
        if data is not None:
            (directory / SETTINGS).write_bytes(data)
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

    def refuse(self, directory, *args):
        """Runs a command that must exit with 3 and change nothing."""
        before = snapshot(directory)
        run = self.run_cli(directory, *args)
        self.assertEqual(run.returncode, 3, run.stdout[:200] + run.stderr)
        self.assertTrue(snapshot(directory) == before, "the directory changed")
        return run

    def check_routes(self, directory, expected=INVALID_SETTINGS, extra=LOAD):
        """Checks that each route reports one JSON line on its own stream and nothing else."""
        for route, (args, stream) in ROUTES.items():
            with self.subTest(route=route):
                run = self.refuse(directory, *args, *extra)
                silent = "stderr" if stream == "stdout" else "stdout"
                self.assertEqual(getattr(run, silent), b"")
                text = getattr(run, stream).decode("utf-8")
                self.assertTrue(text.endswith("\n"), text)
                self.assertEqual(text.count("\n"), 1, text)
                self.assertEqual(json.loads(text), expected)

    def check_contents(self, cases):
        for label, data in cases.items():
            with self.subTest(label):
                self.check_routes(self.new_directory(data))

    def test_valid_settings_are_accepted_up_to_the_size_limit(self):
        # Without this control, a CLI that refuses every settings file would pass.
        for label, data in {"small": VALID, "largest": VALID.ljust(MAX_BYTES)}.items():
            for route, (args, _) in ROUTES.items():
                with self.subTest(label, route=route):
                    run = self.run_cli(self.new_directory(data), *args, *LOAD)
                    self.assertEqual(run.returncode, 0, run.stderr)

    def test_damaged_files(self):
        self.check_contents(
            {
                "empty": b"",
                "not JSON": b"--streams compress\n",
                "cut short": VALID[:-3],
                "trailing data": VALID + b"{}",
                "trailing comma": b'{"version":1,"options":["--streams","compress",]}',
                "bad UTF-8": VALID.replace(b"compress", b"compress\xff"),
                "UTF-16": VALID.decode("ascii").encode("utf-16"),
                "too large": VALID.ljust(MAX_BYTES + 1),
                "deeply nested": b"[" * (MAX_BYTES - 1),
            }
        )

    def test_wrong_fields(self):
        options = b'"options":["--streams","compress"]'
        self.check_contents(
            {
                "not an object": b'["--streams","compress"]',
                "no version": b"{" + options + b"}",
                "no options": b'{"version":1}',
                "unsupported version": b'{"version":2,' + options + b"}",
                "text version": b'{"version":"1",' + options + b"}",
                "boolean version": b'{"version":true,' + options + b"}",
                "unknown field": b'{"version":1,"name":"upload",' + options + b"}",
                "duplicate version": b'{"version":1,"version":1,' + options + b"}",
                "duplicate options": b'{"version":1,' + options + b"," + options + b"}",
                "escaped duplicate": b'{"version":1,"vers\\u0069on":1,' + options + b"}",
                "options are text": b'{"version":1,"options":"--streams compress"}',
                "options are null": b'{"version":1,"options":null}',
                "number in options": settings("--quality-floor", 70),
                "nested options": settings(["--streams", "compress"]),
            }
        )

    def test_disallowed_options(self):
        cases = {
            "none": (),
            "repeated flag": ("--streams", "compress", "--streams", "compress"),
            "missing value": ("--target",),
            "bad value": ("--target", "many"),
            "unknown flag": ("--unknown",),
            "input path": (SOURCE,),
            "stdin": ("-",),
            "separator": ("--",),
            "selection": ("--pages", "1"),
            "output": ("--output", "other.pdf"),
            "output directory": ("--output-dir", "other"),
            "report": ("--json",),
            "jobs": ("--jobs", "2"),
            "nested settings": LOAD,
            # Too many tokens cannot be tested alone, because repeated flags are also invalid.
            "too many tokens": ("--streams", "compress") * 33,
        }
        self.check_contents({label: settings(*options) for label, options in cases.items()})
        # A valid option must not hide a bad one that follows it.
        self.check_contents({"valid then bad": settings("--streams", "compress", "--json")})

    def test_saved_flag_does_not_take_its_value_from_the_command_line(self):
        self.check_routes(self.new_directory(settings("--streams")), extra=(*LOAD, "compress"))

    def test_missing_file_and_directory(self):
        directory = self.new_directory()
        self.check_routes(directory)
        (directory / SETTINGS).mkdir()
        self.check_routes(directory)

    @unittest.skipUnless(os.name == "posix", "needs POSIX file types")
    def test_symlinks_and_fifo(self):
        for label, target in {"valid target": "real.json", "no target": "absent.json"}.items():
            with self.subTest(label):
                directory = self.new_directory()
                (directory / "real.json").write_bytes(VALID)
                (directory / SETTINGS).symlink_to(target)
                self.check_routes(directory)
        with self.subTest("fifo"):
            # Nothing writes to the FIFO, so a blocking open fails on the timeout.
            directory = self.new_directory()
            os.mkfifo(directory / SETTINGS)
            self.check_routes(directory)

    def test_malformed_invocations(self):
        directory = self.new_directory(VALID)
        same_flag = ("--streams", "compress")
        cases = {
            "no file": ("--settings",),
            "repeated switch": (*LOAD, *LOAD),
            "flag repeated after": (*LOAD, *same_flag),
            "flag repeated before": (*same_flag, *LOAD),
        }
        for label, extra in cases.items():
            with self.subTest(label):
                self.check_routes(directory, USAGE_ERROR, extra)

    def test_human_reports_use_stderr(self):
        directory = self.new_directory(b"{}")
        for args in (TO_FILE, TO_STDOUT):
            with self.subTest(args=args):
                run = self.refuse(directory, *args, *LOAD)
                self.assertEqual(run.stdout, b"")
                self.assertEqual(run.stderr.decode("utf-8"), f"invalid_settings {SETTINGS}\n")
                run = self.refuse(directory, *args, "--settings")
                self.assertEqual(run.stdout, b"")
                self.assertIn(b"Usage:", run.stderr)

    def test_batch_separator_makes_settings_a_literal_name(self):
        inputs = [SOURCE, *LOAD]
        directory = self.new_directory(b"{}")
        run = self.run_cli(directory, "batch", "--output-dir", OUTPUT_DIR, "--", *inputs)
        self.assertEqual((run.returncode, run.stderr), (3, b""))
        rows = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([row["input"] for row in rows], inputs)
        self.assertEqual(
            [row["result"]["outcome"] for row in rows],
            ["saved", "invalid_input", "invalid_input"],
        )


if __name__ == "__main__":
    unittest.main()
