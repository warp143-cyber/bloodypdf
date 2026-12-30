"""End to end tests for settings save and for --settings next to other command line options.

Every preset here is written by the executable under test. BLOODYPDF_CLI must name that
executable. A missing value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_batch import OUTPUT_DIR, read_tree
from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import USAGE_ERROR
from test_stream_mode import COMPRESS, SOURCES

SETTINGS = "upload.json"
SOURCE = "input.pdf"
OUTPUT = "prepared.pdf"
EXISTING = b"keep this file"
SIMULTANEOUS_SAVES = 8


def settings_bytes(*options):
    """Returns the exact file that saving these options must create."""
    document = {"version": 1, "options": list(options)}
    return json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"


class SettingsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def new_directory(self, files=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        for name, data in (files or {}).items():
            (directory / name).write_bytes(data)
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

    def reply(self, output):
        """Reads an output that must be exactly one JSON object on one line."""
        text = output.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        found = json.loads(text)
        self.assertIsInstance(found, dict)
        return found

    def save(self, directory, *options):
        """Saves a preset that later steps of a test depend on."""
        run = self.run_cli(directory, "settings", "save", SETTINGS, *options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def preset_directory(self, *options, files=None):
        """Returns a directory with a source file and a saved preset."""
        directory = self.new_directory({SOURCE: SOURCES["text"], **(files or {})})
        self.save(directory, *options)
        return directory


class SettingsSaveTest(SettingsTest):
    def check_saved(self, name, args, options):
        directory = self.new_directory()
        run = self.run_cli(directory, "settings", "save", name, *args)
        self.assertEqual((run.returncode, run.stderr), (0, b""), run.stdout)
        data = settings_bytes(*options)
        self.assertEqual(read_tree(directory), {name: data})
        return run, data

    def test_json_reply_and_exact_file(self):
        options = (*COMPRESS, "--target", "2MB", "--quality-floor", "70")
        for label, args in {
            "json last": (*options, "--json"),
            "json first": ("--json", *options),
        }.items():
            with self.subTest(label):
                run, data = self.check_saved(SETTINGS, args, options)
                wanted = {"outcome": "saved", "path": SETTINGS, "actual_bytes": len(data)}
                self.assertEqual(list(self.reply(run.stdout).items()), list(wanted.items()))

    def test_human_reply(self):
        name = "my upload.json"
        run, _ = self.check_saved(name, COMPRESS, COMPRESS)
        self.assertEqual(run.stdout.decode("utf-8"), f"Saved settings {name}\n")

    def test_options_keep_their_order(self):
        options = ("--target", "2MB", *COMPRESS)
        self.check_saved(SETTINGS, options, options)

    def test_single_photo_options(self):
        for options in (("--preset", "lossy"), ("--max-edge", "1600"), ("--grayscale",)):
            with self.subTest(options=options):
                self.check_saved(SETTINGS, options, options)

    def test_invalid_arguments(self):
        cases = {
            "no arguments": (),
            "flag instead of a file": ("--grayscale", *COMPRESS),
            "dash as file": ("-", *COMPRESS),
            "no options": (SETTINGS,),
            "unknown option": (SETTINGS, *COMPRESS, "--unknown"),
            "missing value": (SETTINGS, "--target"),
            "invalid value": (SETTINGS, "--target", "banana"),
            "repeated streams": (SETTINGS, *COMPRESS, *COMPRESS),
            "repeated target": (SETTINGS, "--target", "2MB", "--target", "3MB"),
            "repeated preset": (SETTINGS, "--preset", "lossy", "--preset", "lossy"),
            "repeated grayscale": (SETTINGS, "--grayscale", "--grayscale"),
            "input path": (SETTINGS, *COMPRESS, SOURCE),
            "standard input": (SETTINGS, *COMPRESS, "-"),
            "page selection": (SETTINGS, *COMPRESS, "--pages", "1"),
            "output": (SETTINGS, *COMPRESS, "--output", OUTPUT),
            "output directory": (SETTINGS, *COMPRESS, "--output-dir", OUTPUT_DIR),
            "jobs": (SETTINGS, *COMPRESS, "--jobs", "2"),
            "nested settings": (SETTINGS, *COMPRESS, "--settings", "other.json"),
        }
        for label, args in cases.items():
            with self.subTest(label):
                directory = self.new_directory({SOURCE: SOURCES["text"]})
                before = read_tree(directory)
                # --json follows the first argument so that a missing value stays missing.
                run = self.run_cli(directory, "settings", "save", *args[:1], "--json", *args[1:])
                self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                self.assertEqual(run.stderr, b"")
                self.assertEqual(self.reply(run.stdout), USAGE_ERROR)

                human = self.run_cli(directory, "settings", "save", *args)
                self.assertEqual((human.returncode, human.stdout), (3, b""))
                self.assertIn(b"Usage:", human.stderr)
                self.assertEqual(read_tree(directory), before)


class SettingsConflictTest(SettingsTest):
    def check_not_saved(self, directory, name):
        """Checks that save refuses a path with the same error as prepare and changes nothing."""
        before = read_tree(directory)
        prepared = self.run_cli(directory, "prepare", SOURCE, "--output", name, "--json")
        self.assertEqual(prepared.returncode, 4, prepared.stdout + prepared.stderr)
        run = self.run_cli(directory, "settings", "save", name, "--json", *COMPRESS)
        self.assertEqual((run.returncode, run.stderr), (4, b""), run.stdout)
        found = self.reply(run.stdout)
        self.assertEqual(found, self.reply(prepared.stdout))
        self.assertEqual((found["outcome"], found["path"]), ("output_error", name))

        human = self.run_cli(directory, "settings", "save", name, *COMPRESS)
        self.assertEqual((human.returncode, human.stdout), (4, b""))
        self.assertNotEqual(human.stderr, b"")
        self.assertEqual(read_tree(directory), before)
        return found

    def symlink(self, link, target):
        try:
            link.symlink_to(target)
        except OSError as error:
            if os.name != "nt":
                raise
            self.skipTest(f"cannot create symlinks ({error})")

    def test_existing_file_is_protected(self):
        directory = self.new_directory({SOURCE: SOURCES["text"], SETTINGS: EXISTING})
        found = self.check_not_saved(directory, SETTINGS)
        self.assertIn("already_exists", found.values())

    def test_saved_preset_is_protected(self):
        directory = self.preset_directory("--target", "2MB")
        found = self.check_not_saved(directory, SETTINGS)
        self.assertIn("already_exists", found.values())
        self.assertEqual((directory / SETTINGS).read_bytes(), settings_bytes("--target", "2MB"))

    def test_symlink_is_not_followed(self):
        for label, files in {"existing target": {"target.json": EXISTING}, "dangling": {}}.items():
            with self.subTest(label):
                directory = self.new_directory({SOURCE: SOURCES["text"], **files})
                link = directory / SETTINGS
                self.symlink(link, "target.json")
                found = self.check_not_saved(directory, SETTINGS)
                self.assertIn("already_exists", found.values())
                self.assertTrue(link.is_symlink(), "the symlink was replaced")
                self.assertEqual(os.readlink(link), "target.json")

    def test_directory_is_protected(self):
        directory = self.new_directory({SOURCE: SOURCES["text"]})
        (directory / SETTINGS).mkdir()
        (directory / SETTINGS / "inside.txt").write_bytes(EXISTING)
        self.check_not_saved(directory, SETTINGS)

    @unittest.skipUnless(os.name == "posix", "uses append redirects and hard links")
    def test_preset_is_never_used_as_its_own_report(self):
        cases = [
            ("settings", "save", SETTINGS, "--grayscale", "--json"),
            ("settings", "save", SETTINGS, "--bad"),
            ("prepare", SOURCE, "--settings", SETTINGS, "--output", OUTPUT, "--json"),
            ("prepare", SOURCE, "--settings", SETTINGS, "--output", "-", "--json"),
            ("batch", SOURCE, "--settings", SETTINGS, "--output-dir", OUTPUT_DIR),
        ]
        for args in cases:
            with self.subTest(args=args):
                directory = self.preset_directory(*COMPRESS)
                report = directory / "linked.json"
                os.link(directory / SETTINGS, report)
                before = read_tree(directory)
                with report.open("ab") as writer:
                    result = subprocess.run(
                        [self.cli, *args], cwd=directory, stdout=writer, stderr=writer,
                        stdin=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS,
                    )
                self.assertEqual(result.returncode, 4)
                self.assertEqual(read_tree(directory), before)

    def test_missing_parent_is_not_created(self):
        directory = self.new_directory({SOURCE: SOURCES["text"]})
        self.check_not_saved(directory, str(Path("absent", SETTINGS)))

    def test_simultaneous_saves_have_one_winner(self):
        directory = self.new_directory()
        # Different options show which process wrote the file.
        presets = [("--target", f"{size}MB") for size in range(1, SIMULTANEOUS_SAVES + 1)]
        processes = []
        for options in presets:
            process = subprocess.Popen(
                [str(self.cli), "settings", "save", SETTINGS, "--json", *options],
                cwd=directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.addCleanup(self.stop, process)
            processes.append(process)

        winners = []
        for options, process in zip(presets, processes):
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
            self.assertEqual(stderr, b"")
            found = self.reply(stdout)
            self.assertEqual(found["path"], SETTINGS)
            if process.returncode == 0:
                self.assertEqual(found["outcome"], "saved")
                winners.append(options)
            else:
                self.assertEqual(process.returncode, 4, stdout)
                self.assertEqual(found["outcome"], "output_error")
                self.assertIn("already_exists", found.values())

        self.assertEqual(len(winners), 1, winners)
        self.assertEqual(read_tree(directory), {SETTINGS: settings_bytes(*winners[0])})

    @staticmethod
    def stop(process):
        """Ends a process that a failed test left behind and closes its pipes."""
        if process.poll() is None:
            process.kill()
        process.wait(timeout=TIMEOUT_SECONDS)
        process.stdout.close()
        process.stderr.close()


class SettingsUseTest(SettingsTest):
    def check_same_result(self, first, second, files=None):
        """Checks that two commands give the same replies and files next to the same preset."""
        results = []
        for args in (first, second):
            directory = self.preset_directory(*COMPRESS, files=files)
            run = self.run_cli(directory, *args)
            self.assertEqual((run.returncode, run.stderr), (0, b""), run.stdout)
            results.append((run.stdout, read_tree(directory)))
        self.assertEqual(results[0][0], results[1][0])
        self.assertTrue(results[0][1] == results[1][1], "the files differ")
        return results[0]

    def test_saved_options_match_direct_options(self):
        saved = ("--settings", SETTINGS)
        target = ("--target", "2MB")
        for command in (
            ("prepare", SOURCE, "--output", OUTPUT, "--json"),
            ("batch", SOURCE, "--output-dir", OUTPUT_DIR),
        ):
            for extra in ((), target):
                with self.subTest(command=command[0], extra=extra):
                    self.check_same_result(
                        (*command, *saved, *extra), (*command, *COMPRESS, *extra)
                    )

    def test_usage_collisions(self):
        saved = ("--settings", SETTINGS)
        cases = {
            "same option after": (*saved, *COMPRESS),
            "same option before": (*COMPRESS, *saved),
            "repeated settings": (*saved, *saved),
            "missing settings value": ("--settings",),
        }
        # Batch and prepare with a PDF on standard output report errors on standard error.
        commands = {
            "prepare to file": (("prepare", "--json", SOURCE, "--output", OUTPUT), False),
            "prepare to stdout": (("prepare", "--json", SOURCE, "--output", "-"), True),
            "batch": (("batch", SOURCE, "--output-dir", OUTPUT_DIR), True),
        }
        for command, (args, on_stderr) in commands.items():
            for label, options in cases.items():
                with self.subTest(command=command, case=label):
                    directory = self.preset_directory(*COMPRESS)
                    before = read_tree(directory)
                    run = self.run_cli(directory, *args, *options)
                    self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                    answer, silent = run.stdout, run.stderr
                    if on_stderr:
                        answer, silent = silent, answer
                    self.assertEqual(silent, b"")
                    self.assertEqual(self.reply(answer), USAGE_ERROR)
                    self.assertTrue(read_tree(directory) == before, "the directory changed")

    def test_settings_after_batch_separator_is_a_file_name(self):
        files = {"--settings": SOURCES["text"]}
        batch = ("batch", "--output-dir", OUTPUT_DIR)
        literal = ("--", "--settings", SOURCE)

        directory = self.preset_directory(*COMPRESS, files=files)
        run = self.run_cli(directory, *batch, *literal)
        self.assertEqual((run.returncode, run.stderr), (0, b""), run.stdout)
        self.check_literal_inputs(run.stdout)

        # The name after the separator does not repeat the option before it.
        stdout, _ = self.check_same_result(
            (*batch, "--settings", SETTINGS, *literal), (*batch, *COMPRESS, *literal), files
        )
        self.check_literal_inputs(stdout)

    def check_literal_inputs(self, stdout):
        rows = [json.loads(line) for line in stdout.decode("utf-8").splitlines()]
        self.assertEqual([row["input"] for row in rows], ["--settings", SOURCE])
        self.assertEqual([row["result"]["outcome"] for row in rows], ["saved", "saved"])


if __name__ == "__main__":
    unittest.main()
