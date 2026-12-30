#!/usr/bin/env python3
"""Run the Stage 2 desktop and photo tests, one process per module, as a JSON report.

    BLOODYPDF_OUT=/abs/out python3 -B tests/benchmarks/desktop_suite.py [--jobs 1..4]

Add --with-codecs and set BLOODYPDF_CODEC_OUT to include the optional photo decoder tests.
Add --all-integration as well to run every tests/integration/test_*.py, slow modules first.
That mode requires --with-codecs, and any other tools or inputs those tests need must already
be set up. Each module has 600 seconds and a private, empty home directory.
Nothing is built. Skipped, missing and duplicate tests count as failures.

Exit codes: 0 every test passed, 1 a check failed, 2 the suite could not run.
Check this tool alone, without a build:
    python3 -B -m unittest discover -s tests -p test_desktop_suite.py
"""
import argparse
import json
import os
import signal
import site
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

INTEGRATION = Path(__file__).resolve().parents[1] / "integration"
MODULES = ("test_desktop_compare", "test_desktop_limits", "test_desktop",
           "test_desktop_originals", "test_desktop_batch", "test_desktop_photos",
           "test_desktop_sheet_edits", "test_desktop_page_edits",
           "test_exact_limits")
CODEC_MODULES = ("test_codec_limits", "test_webp_pixels")
# Started first in a full run, so that they do not hold up its end.
SLOW_MODULES = ("test_optional_photos", "test_mac_photo_dmg", "test_macos_codecs",
                "test_desktop_compare", "test_desktop_photos")
TIMEOUT_SECONDS = 600  # For each module.
STOP_SECONDS = 4  # For test cleanup after an interrupt, before the module is killed.
SLOW_STOP_SECONDS = {"test_mac_photo_dmg": 30}  # It must detach its disk image.
LOG_CHARACTERS = 4000


class Recorder(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.executed, self.passed = [], []

    def startTest(self, test):
        super().startTest(test)
        self.executed.append(test.id())
        print(test.id(), flush=True)  # Keep the last case in the log if the process crashes.

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def case_ids(suite):
    for item in suite:
        yield from case_ids(item) if isinstance(item, unittest.TestSuite) else [item.id()]


def run_child(module, output):
    """Run one module from the current directory and write its structured result."""
    sys.path.insert(0, os.getcwd())
    suite = unittest.defaultTestLoader.loadTestsFromName(module)
    collected = list(case_ids(suite))  # Read first, because a suite drops cases as it runs.
    recorder = Recorder()
    suite.run(recorder)
    outcomes = (("failure", recorder.failures), ("error", recorder.errors),
                ("expected_failure", recorder.expectedFailures),
                ("unexpected_success", [(test, "") for test in recorder.unexpectedSuccesses]))
    Path(output).write_text(json.dumps({
        "collected": collected, "executed": recorder.executed, "passed": recorder.passed,
        "skips": [{"id": test.id(), "detail": reason} for test, reason in recorder.skipped],
        "failures": [{"id": test.id(), "kind": kind, "detail": detail}
                     for kind, items in outcomes for test, detail in items]}), encoding="utf-8")


class Job:
    """One module in its own process, with private temporary, home and database paths."""

    def __init__(self, module, directory, root):
        self.module = module
        self.output, self.log = root / "result.json", root / "log.txt"
        scratch, home = root / "tmp", root / "home"
        scratch.mkdir(parents=True)
        home.mkdir()
        environment = {
            **os.environ, **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(scratch)),
            "HOME": str(home), "USERPROFILE": str(home), "BLOOD_DB": str(root / "blood.db"),
            # Without this, the private home would hide packages from the user's site directory.
            "PYTHONUSERBASE": site.getuserbase(), "PYTHONDONTWRITEBYTECODE": "1"}
        command = [sys.executable, "-B", str(Path(__file__).resolve()),
                   "--child", module, str(self.output)]
        self.started = time.perf_counter()
        with self.log.open("wb") as log:
            # A new session lets a timeout also stop the programs that a test started.
            self.process = subprocess.Popen(
                command, cwd=directory, env=environment, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def stop(self):
        """Stop the module and its programs, first letting an active test clean up."""
        code = self.process.poll()
        if code != 0:
            if code is None and hasattr(os, "killpg"):
                # Interrupt only Python, so that programs its cleanup needs keep running.
                self.process.send_signal(signal.SIGINT)
                try:
                    self.process.wait(SLOW_STOP_SECONDS.get(self.module, STOP_SECONDS))
                except subprocess.TimeoutExpired:
                    pass
            try:
                # Python may have exited, even with 0, and left programs in its group.
                if hasattr(os, "killpg"):
                    os.killpg(self.process.pid, signal.SIGKILL)
                elif self.process.returncode is None:
                    self.process.kill()
            except (ProcessLookupError, PermissionError):
                pass  # It exited after the poll. macOS denies signals to an exited group.
        self.process.wait()

    def report(self, timeout):
        """Return the judged result, or None while the module is still running."""
        code, seconds = self.process.poll(), time.perf_counter() - self.started
        if code is None and seconds < timeout:
            return None
        self.stop()
        error, data = None, {}
        if code is None:
            error = f"timed out after {timeout} seconds"
        elif code != 0:
            error = f"exit code {code}"
        else:
            try:
                data = json.loads(self.output.read_text(encoding="utf-8"))
            except (OSError, ValueError) as problem:
                error = f"no usable result: {problem}"
        if error:
            tail = self.log.read_text(encoding="utf-8", errors="replace")[-LOG_CHARACTERS:]
            error = f"{error}\n{tail}".rstrip()
        return judge(self.module, seconds, data, error)


def repeated(ids):
    return sorted(name for name, count in Counter(ids).items() if count > 1)


def judge(module, seconds, data, error=None):
    """Accept a module only if each collected test ran and passed exactly once."""
    collected, executed, passed, skips, failures = (
        data.get(key, []) for key in ("collected", "executed", "passed", "skips", "failures"))
    missing = sorted((Counter(collected) - Counter(executed)).elements())
    problems = [error] if error else []
    if not error and not executed:
        problems.append("no tests ran")
    if repeated(collected) or repeated(executed):
        problems.append(f"duplicate tests: {repeated(collected) or repeated(executed)}")
    problems += [f"{len(items)} {label}" for items, label in
                 ((skips, "skipped"), (failures, "failed")) if items]
    if not Counter(collected) == Counter(executed) == Counter(passed):
        problems.append(f"tests that did not pass: {sorted(set(collected) - set(passed))}")
    return {"module": module, "ok": not problems, "executed": len(executed),
            "seconds": seconds, "test_ids": executed, "missing_ids": missing,
            "skips": skips, "failures": failures, "problems": problems}


def run_suite(modules, jobs, directory=INTEGRATION, timeout=TIMEOUT_SECONDS, interrupted=lambda: None):
    started, waiting, running, done = time.perf_counter(), list(modules), [], {}
    with tempfile.TemporaryDirectory(prefix="suite-", ignore_cleanup_errors=True) as holder:
        root = Path(holder).resolve()
        try:
            while waiting or running:
                while waiting and len(running) < jobs:
                    module = waiting.pop(0)
                    interrupted()
                    running.append(Job(module, directory, root / module))
                interrupted()
                time.sleep(0.02)
                for job in list(running):
                    result = job.report(timeout)
                    if result is not None:
                        done[job.module] = result
                        running.remove(job)
        finally:
            for job in running:  # Only left over after an interruption or internal error.
                job.stop()
    interrupted()
    results = [done[module] for module in modules]
    duplicates = repeated(name for result in results for name in result["test_ids"])
    return {"ok": not duplicates and all(result["ok"] for result in results), "jobs": jobs,
            "total_seconds": time.perf_counter() - started,
            "executed": sum(result["executed"] for result in results),
            "duplicate_ids": duplicates, "modules": results}


def resolve_input(variable, programs, parser):
    """Make a build location absolute, because each module runs in another directory."""
    if not os.environ.get(variable):
        parser.error(f"{variable} is not set")
    location = Path(os.environ[variable]).resolve()
    suffix = ".exe" if os.name == "nt" else ""
    for program in programs:
        if not (location / (program + suffix)).is_file():
            parser.error(f"{variable} has no {program}{suffix}: {location}")
    os.environ[variable] = str(location)


def discover_modules(parser, directory=INTEGRATION):
    """List every integration module by filename, without importing any of them."""
    found = sorted(path.stem for path in directory.glob("test_*.py"))
    invalid = [name for name in found if not name.isidentifier()]
    if invalid:
        parser.error(f"invalid Python module names in {directory}: {invalid}")
    absent = sorted({*MODULES, *CODEC_MODULES} - set(found))
    if absent:
        parser.error(f"expected modules are absent from {directory}: {absent}")
    first = [name for name in SLOW_MODULES if name in found]
    return first + [name for name in found if name not in first]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--with-codecs", action="store_true")
    parser.add_argument("--all-integration", action="store_true",
                        help="run every integration module with --with-codecs")
    parser.add_argument("--child", nargs=2, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.child:
        return run_child(*options.child)
    if options.all_integration and not options.with_codecs:
        parser.error("--all-integration requires --with-codecs")
    modules = discover_modules(parser) if options.all_integration else list(MODULES)
    resolve_input("BLOODYPDF_OUT", ("cli/bloodypdf", "desktop/replay"), parser)
    if options.with_codecs:
        if not options.all_integration:
            before_limits, after_limits = CODEC_MODULES
            modules.insert(modules.index("test_exact_limits"), before_limits)
            modules.append(after_limits)
        resolve_input("BLOODYPDF_CODEC_OUT", ("cli/bloodypdf", "desktop/replay", "photo_consumer"), parser)
    else:
        os.environ.pop("BLOODYPDF_CODEC_OUT", None)
    # A signal can arrive after Popen starts but before the job joins the cleanup list.
    # Defer the exit to a point where every started job is registered.
    pending = None

    def interrupt(number, frame):
        nonlocal pending
        pending = number

    def check_interrupt():
        if pending is not None:
            sys.exit(128 + pending)

    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    if hasattr(signal, "SIGHUP") and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, interrupt)
    try:
        report = run_suite(modules, options.jobs, interrupted=check_interrupt)
    except Exception as error:
        print(f"suite could not run: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    for result in report["modules"]:
        details = [f"{item['id']}: {item['detail']}" for item in result["failures"] + result["skips"]]
        for line in [f"{result['module']}: {text}" for text in result["problems"]] + details:
            print(line, file=sys.stderr)
    if report["duplicate_ids"]:
        print(f"duplicate tests: {report['duplicate_ids']}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
