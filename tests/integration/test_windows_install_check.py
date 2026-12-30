"""Install the Windows package and test the checks of both programs that the installer runs once.

Five installers are compiled from a real package: the normal one, one whose pdfium.dll is cut
in half, one whose bin/bloodypdf.exe is cut in half, one whose BloodyPDF.exe never ends, and
one where neither program ends. They can be compiled on any host. They run only on Windows,
in a signed-in desktop session without administrator rights.
    BLOODYPDF_WINDOWS_ZIP     package written by bundle.py
    BLOODYPDF_WINDOWS_CC      compiler command for x86_64 Windows
    BLOODYPDF_MAKENSIS        makensis program, by default the one on PATH
    BLOODYPDF_WINDOWS_SETUPS  folder to keep the installers in, or that already holds them
"""

import ctypes
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "packaging" / "desktop" / "windows"
GOOD, DAMAGED, STUCK, CLI_DAMAGED, BOTH_STUCK = SETUPS = (
    "setup.exe", "setup-damaged.exe", "setup-stuck.exe", "setup-cli-damaged.exe", "setup-both-stuck.exe",
)
PROGRAM, CLI = "BloodyPDF.exe", "bin/bloodypdf.exe"
RUNTIME, PROVENANCE = "pdfium.dll", "provenance.json"
FILES = {PROGRAM, CLI, RUNTIME, PROVENANCE, "Uninstall.exe", "LICENSE", "THIRD_PARTY_NOTICES.txt"}
SECONDS = 120  # Longer than the installer's own limit for the checks.
# The installer, both programs, and the console host that Windows starts for the console program.
STARTED = 4
ACCOUNTING, PROCESS_IDS = 1, 3  # JOBOBJECTINFOCLASS values.


def build_stuck_program(folder, subsystem):
    program = folder / f"stuck-{subsystem}.exe"
    source = ROOT / "tests" / "fixtures" / "windows_stuck.c"
    command = shlex.split(os.environ["BLOODYPDF_WINDOWS_CC"])
    options = ["-O2", "-Wall", "-Wextra", "-Werror", f"-Wl,--subsystem,{subsystem}"]
    subprocess.run([*command, *options, str(source), "-o", str(program)], timeout=180, check=True)
    return program.read_bytes()


def build_setups(package, folder):
    """Compile the installers with the project's own staging and compiler steps."""
    spec = importlib.util.spec_from_file_location("install_check_installer", WINDOWS / "installer.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    makensis = os.environ.get("BLOODYPDF_MAKENSIS", "makensis")
    script = installer.SCRIPT.read_bytes()
    with zipfile.ZipFile(package) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    revision = json.loads(members[PROVENANCE])["revision"]
    with tempfile.TemporaryDirectory() as temporary:
        stuck = build_stuck_program(Path(temporary), "windows")
        stuck_cli = build_stuck_program(Path(temporary), "console")
    changes = {
        GOOD: {},
        DAMAGED: {RUNTIME: members[RUNTIME][: len(members[RUNTIME]) // 2]},
        STUCK: {PROGRAM: stuck},
        CLI_DAMAGED: {CLI: members[CLI][: len(members[CLI]) // 2]},
        BOTH_STUCK: {PROGRAM: stuck, CLI: stuck_cli},
    }
    for name, changed in changes.items():
        rows = [(member, None, data) for member, data in {**members, **changed}.items()]
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary).resolve()
            installer.stage(rows, script, staging)
            (folder / name).write_bytes(installer.compile_installer(staging, revision, makensis))


class Job:
    """Follows a program and every process it starts."""

    def __init__(self, process):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(self.kernel.CreateJobObjectW(None, None))
        self.check(self.kernel.AssignProcessToJobObject(self.handle, ctypes.c_void_p(int(process._handle))))

    @staticmethod
    def check(succeeded):
        if not succeeded:
            raise ctypes.WinError(ctypes.get_last_error())

    def query(self, kind, data):
        self.check(self.kernel.QueryInformationJobObject(self.handle, kind, data, ctypes.sizeof(data), None))
        return data

    def counts(self):
        """Return how many processes were started, ended ones included, and how many still run."""
        # Four 64-bit times, then four 32-bit counters.
        data = self.query(ACCOUNTING, (ctypes.c_uint32 * 12)())
        return data[9], data[10]

    def running(self):
        """Return the ids of the processes that still run."""
        # Two 32-bit counts, then one pointer-sized id per process.
        data = self.query(PROCESS_IDS, (ctypes.c_uint64 * 65)())
        return set(data[1 : 1 + (data[0] >> 32)])

    def close(self):
        self.kernel.TerminateJobObject(self.handle, 1)
        self.kernel.CloseHandle(self.handle)


def visible_windows():
    """Return (process id, title) of each visible top-level window."""
    user = ctypes.WinDLL("user32")
    found = []

    def visit(window, _):
        window = ctypes.c_void_p(window)
        if user.IsWindowVisible(window):
            owner, title = ctypes.c_uint32(), ctypes.create_unicode_buffer(200)
            user.GetWindowThreadProcessId(window, ctypes.byref(owner))
            user.GetWindowTextW(window, title, 200)
            found.append((owner.value, title.value))
        return 1

    visitor = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    user.EnumWindows(visitor(visit), None)
    return found


class WindowsInstallCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        chosen = os.environ.get("BLOODYPDF_WINDOWS_SETUPS")
        package = os.environ.get("BLOODYPDF_WINDOWS_ZIP")
        if not (chosen or package):
            raise unittest.SkipTest("needs BLOODYPDF_WINDOWS_ZIP or BLOODYPDF_WINDOWS_SETUPS")
        if chosen:
            cls.setups = Path(chosen).resolve()
        else:
            temporary = tempfile.TemporaryDirectory()
            cls.addClassCleanup(temporary.cleanup)
            cls.setups = Path(temporary.name).resolve()
        if package:
            build_setups(Path(package), cls.setups)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve() / "Dépôt 東京 --check-install"

    def run_hidden(self, command, **options):
        """Run a program that must end by itself and show no window, nor any process it starts.

        Returns its exit code, how many processes were started and how many still run.
        """
        process = subprocess.Popen(command, **options)
        job = Job(process)
        self.addCleanup(job.close)
        deadline = time.monotonic() + SECONDS
        try:
            while process.poll() is None:
                running = job.running()
                shown = [title for owner, title in visible_windows() if owner in running]
                self.assertEqual(shown, [], "a window appeared")
                # Also reached when Windows waits with a message of its own.
                self.assertLess(time.monotonic(), deadline, "the program did not end")
                time.sleep(0.01)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        return process.returncode, *job.counts()

    def install(self, name):
        # NSIS takes the rest of the command line, without quotes, as the folder.
        return self.run_hidden(f'"{self.setups / name}" /S /D={self.folder}')

    def assert_installed(self):
        paths = [path for path in self.folder.rglob("*") if path.is_file()]
        self.assertEqual({path.relative_to(self.folder).as_posix() for path in paths}, FILES)

    def assert_uninstalls(self):
        subprocess.run([self.folder / "Uninstall.exe", "/S"], timeout=SECONDS, check=True)
        # Uninstall.exe continues from a temporary copy, so wait for the folder to go.
        deadline = time.monotonic() + 20
        while self.folder.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.folder.exists(), "package files remain")

    def test_installers_are_windows_programs(self):
        for name in SETUPS:
            with self.subTest(name=name):
                self.assertEqual((self.setups / name).read_bytes()[:2], b"MZ")

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_installation_runs_both_checks_once_and_can_be_removed_at_once(self):
        started = time.monotonic()
        # Nothing is left running.
        self.assertEqual(self.install(GOOD), (0, STARTED, 0))
        self.assertLess(time.monotonic() - started, 55, "a check was ended at its limit")
        self.assert_installed()
        self.assert_uninstalls()

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_failed_check_keeps_the_installation_and_exit_code(self):
        self.assertEqual(self.install(DAMAGED), (0, STARTED, 0))
        self.assert_installed()
        self.assertNotEqual(self.run_hidden([self.folder / PROGRAM, "--check-install"])[0], 0)
        self.assert_uninstalls()

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_damaged_cli_keeps_the_installation_and_exit_code(self):
        # Windows refuses to start the program, so only the installer and the app were started.
        self.assertEqual(self.install(CLI_DAMAGED), (0, 2, 0))
        self.assert_installed()
        self.assertEqual(self.run_hidden([self.folder / PROGRAM, "--check-install"]), (0, 1, 0))
        with self.assertRaises(OSError):
            subprocess.run([self.folder / CLI, "--version"], timeout=SECONDS)
        self.assert_uninstalls()

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_stuck_checks_are_ended_at_one_limit_and_keep_the_installation(self):
        for name in (STUCK, BOTH_STUCK):
            with self.subTest(name):
                started = time.monotonic()
                self.assertEqual(self.install(name), (0, STARTED, 0))
                elapsed = time.monotonic() - started
                self.assertGreater(elapsed, 55)
                self.assertLess(elapsed, 90)
                self.assert_installed()
                self.assert_uninstalls()

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_check_reports_whether_pdfium_can_be_used(self):
        self.assertEqual(self.install(GOOD)[0], 0)
        command, runtime = [self.folder / PROGRAM, "--check-install"], self.folder / RUNTIME
        original = runtime.read_bytes()
        self.assertEqual(self.run_hidden(command), (0, 1, 0))
        runtime.unlink()
        self.assertEqual(self.run_hidden(command), (1, 1, 0), "missing")
        # The last case is a sound library without the PDFium functions.
        other = Path(os.environ["SYSTEMROOT"], "System32", "version.dll").read_bytes()
        for label, data in (("cut", original[: len(original) // 2]), ("empty", b""), ("other", other)):
            with self.subTest(label):
                runtime.write_bytes(data)
                self.assertEqual(self.run_hidden(command), (1, 1, 0))
        runtime.write_bytes(original)
        self.assertEqual(self.run_hidden(command), (0, 1, 0))

    @unittest.skipUnless(sys.platform == "win32", "the installers run only on Windows")
    def test_only_the_option_itself_starts_the_check(self):
        # The folder name also ends in the option.
        self.assertEqual(self.install(GOOD)[0], 0)
        program = self.folder / PROGRAM
        lines = {
            "no argument": f'"{program}"',
            "file name": f'"{program}" "{self.folder}"',
            "longer word": f'"{program}" --check-installs',
        }
        for label, line in lines.items():
            with self.subTest(label):
                process = subprocess.Popen(line)
                try:
                    deadline = time.monotonic() + 30
                    while process.pid not in dict(visible_windows()) and time.monotonic() < deadline:
                        self.assertIsNone(process.poll(), "the program ended")
                        time.sleep(0.05)
                    self.assertIn(process.pid, dict(visible_windows()), "no window opened")
                finally:
                    process.kill()
                    process.wait()
        for line in (f"{PROGRAM} --check-install", f'"{PROGRAM}" --check-install'):
            with self.subTest(line):
                self.assertEqual(self.run_hidden(line, executable=program), (0, 1, 0))


if __name__ == "__main__":
    unittest.main()
