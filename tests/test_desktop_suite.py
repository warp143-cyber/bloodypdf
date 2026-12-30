"""Exercise the parallel desktop suite runner against mock modules in an isolated copy."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path("tests/benchmarks/desktop_suite.py")
SPEC = importlib.util.spec_from_file_location("desktop_suite", ROOT / SCRIPT)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
EXT = ".exe" if os.name == "nt" else ""
PROGRAMS = ("cli/bloodypdf", "desktop/replay")
LEAN = (
    "test_desktop_compare", "test_desktop_limits", "test_desktop", "test_desktop_originals",
    "test_desktop_batch", "test_desktop_photos", "test_desktop_sheet_edits", "test_desktop_page_edits",
    "test_exact_limits",
)
CODECS = ("test_codec_limits", "test_webp_pixels")
BROKEN = "test_desktop_photos"
FULL = ("--jobs", "4", "--with-codecs", "--all-integration")

# Each mock records its environment outside the runner's folders and leaves files behind.
MOCK = '''
import json, os, pathlib, tempfile, time, unittest

RECORDS = pathlib.Path({records!r})

class MockTests(unittest.TestCase):
    def test_mock(self):
        scratch = tempfile.gettempdir()
        record = dict(module={name!r}, pid=os.getpid(), scratch=scratch,
                      tmpdir=os.environ.get("TMPDIR"), db=os.environ.get("BLOOD_DB"))
        pathlib.Path(tempfile.mkdtemp(), "stale.txt").write_text("stale")
        (RECORDS / f"{name}-{{os.getpid()}}.json").write_text(json.dumps(record))
        {body}
'''
# Passes only once a second module has started, so a serial run cannot succeed.
MEET = '''deadline = time.monotonic() + 20
        while len(list(RECORDS.iterdir())) < 2:
            self.assertLess(time.monotonic(), deadline, "no other module started")
            time.sleep(0.01)'''


class DesktopSuiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo, self.records = self.base / "repo", self.base / "records"
        self.scratch = self.base / "scratch"
        self.out, self.codec_out = self.base / "out", self.base / "codec-out"
        self.modules = self.repo / "tests/integration"
        for folder in (self.records, self.scratch, self.modules, (self.repo / SCRIPT).parent):
            folder.mkdir(parents=True)
        shutil.copy2(ROOT / SCRIPT, self.repo / SCRIPT)
        for out in (self.out, self.codec_out):
            programs = PROGRAMS if out == self.out else (*PROGRAMS, "photo_consumer")
            for name in programs:
                binary = out / (name + EXT)
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.write_text("placeholder, never executed\n")
                binary.chmod(0o755)
        for name in (*LEAN, *CODECS, "test_unlisted"):
            self.mock(name)
        self.env = {
            **os.environ, "TMPDIR": str(self.scratch), "BLOOD_DB": str(self.base / "shared-db"),
            "BLOODYPDF_OUT": str(self.out), "BLOODYPDF_CODEC_OUT": str(self.codec_out),
        }

    def mock(self, name, body="pass"):
        source = MOCK.format(records=str(self.records), name=name, body=body)
        (self.modules / f"{name}.py").write_text(source)

    def files(self):
        """List everything the runner could leave behind, apart from bytecode caches."""
        return {path for folder in (self.repo, self.out, self.codec_out, self.scratch)
                for path in folder.rglob("*") if "__pycache__" not in path.parts}

    def run_suite(self, *args):
        before = self.files()
        result = subprocess.run(
            [sys.executable, "-B", str(self.repo / SCRIPT), *args],
            cwd=self.base, env=self.env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(before, self.files(), "the runner left or removed files")
        return result

    def read_records(self):
        return [json.loads(path.read_text()) for path in self.records.iterdir()]

    def assert_passed(self, result, modules):
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        json.loads(result.stdout)
        records = self.read_records()
        self.assertEqual(sorted(modules), sorted(record["module"] for record in records))
        self.assert_isolated(records)

    def assert_isolated(self, records):
        owners = {"tmpdir": {}, "db": {}}
        for record in records:
            self.assertEqual(os.path.realpath(record["tmpdir"]), os.path.realpath(record["scratch"]))
            for key, seen in owners.items():
                path = record[key]
                self.assertNotIn(path, (None, self.env["TMPDIR"], self.env["BLOOD_DB"]))
                self.assertFalse(Path(path).exists(), f"{path} was not removed")
                self.assertEqual(record["pid"], seen.setdefault(path, record["pid"]),
                                 f"two runners shared {path}")

    def assert_refused(self, *args):
        """A bad request ends with a message before any module starts."""
        result = self.run_suite(*args)
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertTrue(result.stderr.strip(), "the refusal has no message")
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual([], self.read_records())
        return result

    def test_lean_run_needs_no_codec_build(self):
        del self.env["BLOODYPDF_CODEC_OUT"]
        self.assert_passed(self.run_suite("--jobs", "1"), LEAN)

    def test_lean_run_ignores_stale_codec_path(self):
        self.env["BLOODYPDF_CODEC_OUT"] = str(self.base / "absent")
        self.assert_passed(self.run_suite(), LEAN)

    def test_parallel_run_overlaps_and_isolates_runners(self):
        for name in (*LEAN, *CODECS):
            self.mock(name, MEET)
        self.assert_passed(self.run_suite("--jobs", "4", "--with-codecs"), (*LEAN, *CODECS))
        self.assertGreater(len({record["pid"] for record in self.read_records()}), 1)

    def test_rejects_job_counts_outside_the_range(self):
        for jobs in ("0", "5"):
            with self.subTest(jobs=jobs):
                self.assert_refused("--jobs", jobs)

    def test_rejects_missing_build_folders(self):
        for name, args in (("BLOODYPDF_OUT", ()), ("BLOODYPDF_CODEC_OUT", ("--with-codecs",))):
            with self.subTest(variable=name):
                value = self.env.pop(name)
                self.assert_refused(*args)
                self.env[name] = value

    def test_rejects_missing_programs(self):
        for out, args in ((self.out, ()), (self.codec_out, ("--with-codecs",))):
            programs = PROGRAMS if out == self.out else (*PROGRAMS, "photo_consumer")
            for name in programs:
                with self.subTest(program=name, build=out):
                    program, moved = out / (name + EXT), self.base / "moved"
                    program.rename(moved)
                    self.assert_refused(*args)
                    moved.rename(program)

    def test_incomplete_modules_fail_the_run(self):
        for case, body in (("failure", 'self.fail("mock failure")'),
                           ("skip", 'self.skipTest("mock skip")'),
                           ("no cases", "pass\n\ndel MockTests")):
            with self.subTest(case=case):
                self.mock(BROKEN, body)
                result = self.run_suite("--jobs", "2")
                self.assertNotEqual(0, result.returncode, result.stdout)
                self.assertIn(BROKEN, result.stdout + result.stderr)

    def test_full_run_requires_explicit_codecs(self):
        result = self.assert_refused("--all-integration")
        self.assertEqual(2, result.returncode)
        # The usage text lists every flag, so check only the final error line.
        self.assertIn("--with-codecs", result.stderr.strip().splitlines()[-1])

    def test_full_run_includes_each_direct_test_module_once(self):
        (self.modules / "nested").mkdir()
        for name in ("helper", "nested/test_nested"):
            self.mock(name, 'self.fail("must not run")')
        (self.modules / "test_notes.txt").write_text("not a module\n")
        result = self.run_suite(*FULL)
        expected = (*LEAN, *CODECS, "test_unlisted")
        self.assert_passed(result, expected)
        reported = [module["module"] for module in json.loads(result.stdout)["modules"]]
        self.assertEqual(sorted(expected), sorted(reported))

    def test_full_run_refuses_invalid_module_names(self):
        self.mock("test_bad-name")
        result = self.assert_refused(*FULL)
        self.assertIn("test_bad-name", result.stderr)

    def test_full_run_fails_when_an_expected_module_is_absent(self):
        for name in (LEAN[0], CODECS[0], CODECS[1]):
            with self.subTest(module=name):
                module, moved = self.modules / f"{name}.py", self.base / "moved.py"
                module.rename(moved)
                result = self.run_suite(*FULL)
                moved.rename(module)
                self.assertNotEqual(0, result.returncode, result.stdout)
                self.assertIn(name, result.stdout + result.stderr)

    def test_full_run_fails_when_an_extra_module_is_incomplete(self):
        for case, body in (("failure", 'self.fail("mock failure")'),
                           ("skip", 'self.skipTest("mock skip")')):
            with self.subTest(case=case):
                self.mock("test_unlisted", body)
                result = self.run_suite(*FULL)
                self.assertEqual(1, result.returncode, result.stdout + result.stderr)
                modules = json.loads(result.stdout)["modules"]
                self.assertEqual(["test_unlisted"],
                                 [module["module"] for module in modules if not module["ok"]])


class SuiteTests(unittest.TestCase):
    CASE = "import time, unittest\nclass T(unittest.TestCase):\n    def test_x(self): "

    def run_sources(self, jobs=2, timeout=60, **sources):
        with tempfile.TemporaryDirectory() as directory:
            for name, source in sources.items():
                Path(directory, f"{name}.py").write_text(source, encoding="utf-8")
            return runner.run_suite([*sources, "suite_absent"], jobs, directory, timeout)

    def test_only_a_fully_passing_module_is_accepted(self):
        report = self.run_sources(
            suite_good=self.CASE + "print('noise')", suite_empty="",
            suite_skip=self.CASE + "self.skipTest('no')", suite_fail=self.CASE + "self.fail()",
            suite_class_skip=self.CASE + "pass\n    @classmethod\n    def setUpClass(cls): "
                                         "raise unittest.SkipTest('no')",
            suite_exit="raise SystemExit(0)")
        results = {result["module"]: result for result in report["modules"]}
        self.assertEqual(["suite_good"], [name for name in results if results[name]["ok"]], report)
        self.assertEqual(["suite_good.T.test_x"], results["suite_good"]["test_ids"])
        self.assertEqual(["suite_class_skip.T.test_x"], results["suite_class_skip"]["missing_ids"])
        self.assertFalse(report["ok"])

    def test_interruption_during_launch_reaps_started_module(self):
        # Interrupt precisely as the constructor returns, before the cleanup list grows.
        started = []

        def register(*args):
            started.append(object())
            return job.return_value

        def check():
            if started:
                raise SystemExit(143)

        with patch.object(runner, "Job", side_effect=register) as job:
            with self.assertRaises(SystemExit) as interrupted:
                runner.run_suite(["first", "second"], 2, interrupted=check)
            self.assertEqual(143, interrupted.exception.code)
            job.assert_called_once()
            job.return_value.stop.assert_called_once_with()

    def test_timeout_and_duplicates_are_rejected(self):
        report = self.run_sources(timeout=1, suite_slow=self.CASE + "time.sleep(60)")
        self.assertIn("timed out", report["modules"][0]["problems"][0])
        self.assertIn("suite_slow.T.test_x", report["modules"][0]["problems"][0])
        twice = dict.fromkeys(("collected", "executed", "passed"), ["m.T.x", "m.T.x"])
        self.assertIn("duplicate tests", runner.judge("m", 0, twice)["problems"][0])

    @unittest.skipUnless(os.name == "posix", "needs POSIX signals")
    def test_timeout_lets_the_child_run_its_finally_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            sentinel = Path(outside, "resource")  # The runner never removes this path itself.
            Path(directory, "suite_cleanup.py").write_text(self.CASE + f'''
        import pathlib
        sentinel = pathlib.Path({str(sentinel)!r})
        try:
            sentinel.touch()
            print("READY", flush=True)
            time.sleep(60)
        finally:
            time.sleep(0.2)  # An immediate kill after the interrupt would leave the file.
            sentinel.unlink()
''', encoding="utf-8")
            job = runner.Job("suite_cleanup", directory, Path(directory, "job"))
            try:
                deadline = time.monotonic() + 20
                while "READY" not in (log := job.log.read_text(encoding="utf-8")).splitlines():
                    self.assertIsNone(job.process.poll(), log)
                    self.assertLess(time.monotonic(), deadline, f"child was never ready: {log}")
                    time.sleep(0.01)
                self.assertTrue(sentinel.exists())
                result = job.report(timeout=0)
                self.assertIsNotNone(job.process.returncode, "the child was not reaped")
            finally:
                if job.process.poll() is None:
                    job.process.kill()
                    job.process.wait()
            self.assertFalse(result["ok"], result)
            self.assertIn("timed out after 0 seconds", result["problems"][0])
            self.assertFalse(sentinel.exists(), "the timeout skipped the child's finally cleanup")


if __name__ == "__main__":
    unittest.main()
