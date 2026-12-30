"""End to end tests for settings save and for --settings in prepare and batch.

Runs with a saved file are compared with the same options given inline, so the checks hold for any
valid encoding of the output. BLOODYPDF_CLI must name the executable under test. A missing value
is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_batch import DAMAGED, OUTPUT_DIR, output_path, png, read_tree
from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import OUTPUT, TO_FILE, TO_STDOUT, USAGE_ERROR
from test_stream_mode import COMPRESS, SOURCES, TEXT, StreamDocument

SETTINGS = "upload.json"
USE_SETTINGS = ("--settings", SETTINGS)
TO_DIRECTORY = ("--output-dir", OUTPUT_DIR)
UPLOAD = (*COMPRESS, "--target", "2MB", "--quality-floor", "70")
PHOTO = ("--grayscale", "--max-edge", "100", "--preset", "lossy")
MAX_BYTES = 65536
PDF = "input file.pdf"
PICTURE = "picture.png"
FILES = {PDF: SOURCES["text"], PICTURE: png(200, 150)}


class Run(NamedTuple):
    code: int
    stdout: bytes
    stderr: bytes
    created: dict


def encode(options, version=1):
    """Returns the exact file content that settings save must write."""
    value = {"version": version, "options": list(options)}
    return json.dumps(value, separators=(",", ":")).encode("utf-8") + b"\n"


INVALID_CONTENT = {
    "empty file": b"",
    "damaged JSON": b'{"version":1,"options":["--streams"',
    "trailing data": encode(COMPRESS) + b"{}",
    "invalid UTF-8": encode(COMPRESS).replace(b"compress", b"compress\xff"),
    "not an object": b'["--streams","compress"]',
    "missing version": b'{"options":["--streams","compress"]}',
    "missing options": b'{"version":1}',
    "unsupported version": encode(COMPRESS, version=2),
    "version is a string": encode(COMPRESS, version="1"),
    "version is a boolean": encode(COMPRESS, version=True),
    "unknown field": b'{"version":1,"options":["--streams","compress"],"name":"x"}',
    "duplicate field": b'{"version":1,"version":1,"options":["--streams","compress"]}',
    "options is a string": b'{"version":1,"options":"--grayscale"}',
    "option is a number": b'{"version":1,"options":["--max-edge",100]}',
    "no options": encode([]),
    "missing value": encode(["--streams"]),
    "invalid value": encode(["--streams", "unknown"]),
    "repeated flag": encode([*COMPRESS, *COMPRESS]),
    "too many tokens": encode(["--grayscale"] * 65),
    "too many bytes": encode(COMPRESS).ljust(MAX_BYTES + 1),
    "input path": encode([PDF, *COMPRESS]),
    "stdin": encode(["-", *COMPRESS]),
    "selection": encode(["--pages", "1", *COMPRESS]),
    "destination": encode([*COMPRESS, *TO_FILE]),
    "batch destination": encode([*COMPRESS, *TO_DIRECTORY]),
    "report flag": encode([*COMPRESS, "--json"]),
    "jobs": encode([*COMPRESS, "--jobs", "2"]),
    "nested settings": encode([*COMPRESS, *USE_SETTINGS]),
    "unknown switch": encode([*COMPRESS, "--unknown"]),
}


class SettingsTest(unittest.TestCase):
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

    def run_in(self, directory, *args, data=b""):
        """Checks that existing files stay unchanged and returns everything new as created."""
        before = read_tree(directory)
        result = subprocess.run(
            [str(self.cli), *args],
            cwd=directory,
            input=data,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        after = read_tree(directory)
        for name, content in before.items():
            self.assertIn(name, after)
            self.assertTrue(after.pop(name) == content, f"{name} changed")
        return Run(result.returncode, result.stdout, result.stderr, after)

    def run_cli(self, *args, files=None, data=b""):
        return self.run_in(self.new_directory(files or {}), *args, data=data)

    def save_settings(self, *options):
        """Saves options with the CLI and returns the content of the new file."""
        run = self.run_cli("settings", "save", SETTINGS, *options)
        self.assertEqual((run.code, run.stderr), (0, b""), run.stdout)
        self.assertEqual(set(run.created), {SETTINGS})
        return run.created[SETTINGS]

    def reply(self, output):
        """Reads an output that must be exactly one JSON object on one line."""
        text = output.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        found = json.loads(text)
        self.assertIsInstance(found, dict)
        return found

    def check_same(self, run, expected):
        """Compares two runs without printing binary data."""
        self.assertEqual(run.code, expected.code, run.stderr)
        self.assertTrue(run.stdout == expected.stdout, "standard output differs")
        self.assertEqual(run.stderr, expected.stderr)
        self.assertEqual(set(run.created), set(expected.created))
        for name, data in expected.created.items():
            self.assertTrue(run.created[name] == data, f"{name} differs")

    def compare(self, before, options, after, code=0, files=FILES, data=b""):
        """Runs a command with inline and with saved options and returns the inline run."""
        inline = self.run_cli(*before, *options, *after, files=files, data=data)
        self.assertEqual(inline.code, code, inline.stderr)
        saved_files = {**files, SETTINGS: self.save_settings(*options)}
        saved = self.run_cli(*before, *USE_SETTINGS, *after, files=saved_files, data=data)
        self.check_same(saved, inline)
        return inline

    def check_refused(self, run, expected, to_stdout=False):
        """Checks a JSON refusal of the arguments or settings that created nothing."""
        self.assertEqual(run.code, 3, run.stdout + run.stderr)
        answer, silent = (run.stderr, run.stdout) if to_stdout else (run.stdout, run.stderr)
        self.assertEqual(silent, b"")
        self.assertEqual(self.reply(answer), expected)
        self.assertEqual(run.created, {})

    def check_both_refuse(self, directory, options, expected):
        """Checks prepare with both kinds of output and batch, which reports on stderr."""
        # The options come last so that a missing value stays missing.
        run = self.run_in(directory, "prepare", PDF, *TO_FILE, "--json", *options)
        self.check_refused(run, expected)
        run = self.run_in(directory, "prepare", PDF, *TO_STDOUT, "--json", *options)
        self.check_refused(run, expected, to_stdout=True)
        run = self.run_in(directory, "batch", PDF, *TO_DIRECTORY, *options)
        self.check_refused(run, expected, to_stdout=True)

    def test_save_writes_exact_json_and_reports_its_size(self):
        for options in (UPLOAD, PHOTO):
            for args in ((*options, "--json"), ("--json", *options)):
                with self.subTest(args=args):
                    run = self.run_cli("settings", "save", SETTINGS, *args)
                    self.assertEqual((run.code, run.stderr), (0, b""), run.stdout)
                    self.assertEqual(run.created, {SETTINGS: encode(options)})
                    self.assertEqual(
                        self.reply(run.stdout),
                        {
                            "outcome": "saved",
                            "path": SETTINGS,
                            "actual_bytes": len(run.created[SETTINGS]),
                        },
                    )

    def test_save_human_message(self):
        run = self.run_cli("settings", "save", SETTINGS, *UPLOAD)
        self.assertEqual((run.code, run.stderr), (0, b""))
        self.assertEqual(run.stdout.decode("utf-8"), f"Saved settings {SETTINGS}\n")
        self.assertEqual(run.created, {SETTINGS: encode(UPLOAD)})

    def test_save_protects_an_existing_file(self):
        # run_in checks that the file stays unchanged.
        files = {SETTINGS: b"keep this file"}
        run = self.run_cli("settings", "save", SETTINGS, *UPLOAD, "--json", files=files)
        self.assertEqual(run.code, 4, run.stdout + run.stderr)
        found = self.reply(run.stdout or run.stderr)
        self.assertEqual((found["outcome"], found["path"]), ("output_error", SETTINGS))
        self.assertIn("already_exists", found.values())
        self.assertEqual(run.created, {})

    def test_save_rejects_bad_arguments(self):
        cases = {
            "no file": (),
            "no options": (SETTINGS,),
            "dash as file": ("-", *COMPRESS),
            "flag as file": COMPRESS,
            "repeated flag": (SETTINGS, *COMPRESS, *COMPRESS),
            "missing value": (SETTINGS, "--target"),
            "invalid value": (SETTINGS, "--streams", "unknown"),
            "input path": (SETTINGS, *COMPRESS, PDF),
            "selection": (SETTINGS, *COMPRESS, "--pages", "1"),
            "destination": (SETTINGS, *COMPRESS, *TO_FILE),
            "jobs": (SETTINGS, *COMPRESS, "--jobs", "2"),
            "nested settings": (SETTINGS, *COMPRESS, "--settings", "other.json"),
            "unknown switch": (SETTINGS, *COMPRESS, "--unknown"),
        }
        for label, args in cases.items():
            with self.subTest(label):
                # A trailing --json could be taken as the missing value.
                position = 1 if args and args[0] == SETTINGS else len(args)
                command = (*args[:position], "--json", *args[position:])
                run = self.run_cli("settings", "save", *command)
                self.assertEqual(run.code, 3, run.stdout + run.stderr)
                found = self.reply(run.stdout or run.stderr)
                self.assertEqual(found["outcome"], "invalid_input")
                self.assertEqual(found["reason"], "invalid_arguments")
                self.assertEqual(run.created, {})

    def test_prepare_matches_inline_options(self):
        cases = {
            "streams": (PDF, COMPRESS),
            "upload": (PDF, UPLOAD),
            "photo": (PICTURE, PHOTO),
        }
        for label, (name, options) in cases.items():
            with self.subTest(label):
                run = self.compare(("prepare", name), options, (*TO_FILE, "--json"))
                self.assertEqual(set(run.created), {OUTPUT})
                found = self.reply(run.stdout)
                self.assertEqual(found["outcome"], "saved")
                self.assertEqual(found["actual_bytes"], len(run.created[OUTPUT]))

    def test_saved_options_take_effect(self):
        run = self.compare(("prepare", PDF), COMPRESS, TO_FILE)
        (content,) = StreamDocument(run.created[OUTPUT]).contents()
        self.assertEqual(content.filters, ["FlateDecode"])
        self.assertTrue(content.decoded() == TEXT, "the decoded data changed")

        plain = self.run_cli("prepare", PICTURE, *TO_FILE, files=FILES)
        self.assertEqual(plain.code, 0, plain.stderr)
        photo = self.compare(("prepare", PICTURE), PHOTO, TO_FILE)
        self.assertNotEqual(len(photo.created[OUTPUT]), len(plain.created[OUTPUT]))

    def test_prepare_matches_inline_options_through_pipes(self):
        for label in ("text", "binary"):
            for report in ((), ("--json",)):
                with self.subTest(label, report=report):
                    run = self.compare(
                        ("prepare", "-"),
                        COMPRESS,
                        (*TO_STDOUT, *report),
                        files={},
                        data=SOURCES[label],
                    )
                    self.assertTrue(run.stdout.startswith(b"%PDF-"))
                    self.assertEqual(run.created, {})
                    if report:
                        found = self.reply(run.stderr)
                        self.assertEqual(found["actual_bytes"], len(run.stdout))

    def test_batch_matches_inline_options(self):
        files = {**FILES, "damaged.pdf": DAMAGED, "last.pdf": SOURCES["binary"]}
        for options in (UPLOAD, PHOTO):
            for jobs in ("1", "8"):
                with self.subTest(options=options, jobs=jobs):
                    run = self.compare(
                        ("batch", *files, *TO_DIRECTORY),
                        options,
                        ("--jobs", jobs),
                        code=3,
                        files=files,
                    )
                    self.assertEqual(run.stderr, b"")
                    rows = [json.loads(line) for line in run.stdout.splitlines()]
                    self.assertEqual([row["input"] for row in rows], list(files))
                    self.assertEqual(
                        [row["result"]["outcome"] for row in rows],
                        ["saved", "saved", "invalid_input", "saved"],
                    )

    def test_batch_separator_keeps_literal_names(self):
        files = {"--settings": SOURCES["text"], "--target": SOURCES["text"]}
        run = self.compare(
            ("batch", *TO_DIRECTORY), COMPRESS, ("--", "--settings", "--target"), files=files
        )
        rows = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([row["input"] for row in rows], ["--settings", "--target"])
        self.assertEqual(set(run.created), {OUTPUT_DIR, output_path(1), output_path(2)})

    def test_target_miss_matches_inline_options(self):
        baseline = self.run_cli("prepare", PDF, *COMPRESS, *TO_FILE, files=FILES)
        self.assertEqual(baseline.code, 0, baseline.stderr)
        size = len(baseline.created[OUTPUT])
        options = (*COMPRESS, "--target", f"{size - 1}B")
        miss = {"outcome": "limit_missed", "actual_bytes": size, "limit_bytes": size - 1}

        run = self.compare(("prepare", PDF), options, (*TO_FILE, "--json"), code=2)
        self.assertEqual(self.reply(run.stdout), miss)
        self.assertEqual(run.created, {})
        run = self.compare(("prepare", PDF), options, (*TO_STDOUT, "--json"), code=2)
        self.assertEqual((run.stdout, self.reply(run.stderr)), (b"", miss))
        for jobs in ("1", "8"):
            with self.subTest(jobs=jobs):
                run = self.compare(
                    ("batch", PDF, *TO_DIRECTORY), options, ("--jobs", jobs), code=2
                )
                self.assertEqual(self.reply(run.stdout)["result"], miss)

    def test_complementary_options_are_combined(self):
        target = ("--target", "2MB")
        run = self.compare(("prepare", PDF, *target), COMPRESS, (*TO_FILE, "--json"))
        self.assertEqual(self.reply(run.stdout)["outcome"], "saved")
        self.compare(("prepare", PDF), COMPRESS, (*target, *TO_FILE, "--json"))
        self.compare(("batch", PDF, *TO_DIRECTORY), COMPRESS, target)

    def test_repeated_and_malformed_options_are_rejected(self):
        cases = {
            "saved flag repeated after": (*USE_SETTINGS, *COMPRESS),
            "saved flag repeated before": (*COMPRESS, *USE_SETTINGS),
            "settings twice": (*USE_SETTINGS, *USE_SETTINGS),
            "settings without a file": ("--settings",),
        }
        directory = self.new_directory({**FILES, SETTINGS: self.save_settings(*COMPRESS)})
        for label, options in cases.items():
            with self.subTest(label):
                self.check_both_refuse(directory, options, USAGE_ERROR)

    def test_invalid_settings_are_rejected(self):
        expected = {"outcome": "invalid_input", "reason": "invalid_settings", "path": SETTINGS}
        for label, content in INVALID_CONTENT.items():
            with self.subTest(label):
                directory = self.new_directory({**FILES, SETTINGS: content})
                self.check_both_refuse(directory, USE_SETTINGS, expected)

        with self.subTest("missing file"):
            self.check_both_refuse(self.new_directory(FILES), USE_SETTINGS, expected)
        # Symlinks and FIFOs are tested separately on supported file systems.

    def test_largest_settings_file_is_accepted(self):
        content = encode(COMPRESS).ljust(MAX_BYTES)
        self.assertEqual(len(content), MAX_BYTES)
        inline = self.run_cli("prepare", PDF, *COMPRESS, *TO_FILE, files=FILES)
        self.assertEqual(inline.code, 0, inline.stderr)
        files = {**FILES, SETTINGS: content}
        self.check_same(
            self.run_cli("prepare", PDF, *USE_SETTINGS, *TO_FILE, files=files), inline
        )

    def test_settings_are_not_loaded_automatically(self):
        plain = self.run_cli("prepare", PDF, *TO_FILE, files=FILES)
        self.assertEqual(plain.code, 0, plain.stderr)
        files = {**FILES, SETTINGS: encode(COMPRESS)}
        self.check_same(self.run_cli("prepare", PDF, *TO_FILE, files=files), plain)


if __name__ == "__main__":
    unittest.main()
