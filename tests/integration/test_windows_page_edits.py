"""Exercise Rotate left, Rotate right, Crop and the Photo settings colours with the native Windows controls.

Set BLOODYPDF_WINDOWS_CC to a compiler command for x86_64 Windows to build the fixtures on
any host. They run only on Windows. There, BLOODYPDF_WINDOWS_FIXTURES can name a folder that
already holds the built programs.
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAMES = ("windows_page_edits", "windows_photo_labels", "windows_shortcut")
LIBRARIES = ("user32", "gdi32", "ole32", "comdlg32", "shell32", "windowscodecs", "uuid", "kernel32")


def success_pattern(name):
    suffix = r", [0-9]+ layouts skipped" if name == "windows_page_edits" else ""
    return rf"(?m)^{name}: [1-9][0-9]* checks passed{suffix}\n?\Z"


class FixtureReportTest(unittest.TestCase):
    def test_zero_checks_are_rejected(self):
        for name in NAMES:
            with self.subTest(name=name):
                suffix = ", 0 layouts skipped" if name == "windows_page_edits" else ""
                pattern = success_pattern(name)
                self.assertRegex(f"{name}: 5 checks passed{suffix}\n", pattern)
                self.assertNotRegex(f"{name}: 0 checks passed{suffix}\n", pattern)
                self.assertNotRegex(f"{name}: 5 checks passed{suffix} but failed\n", pattern)


def compiler():
    chosen = os.environ.get("BLOODYPDF_WINDOWS_CC")
    if chosen:
        return shlex.split(chosen)
    if sys.platform != "win32":
        return None
    found = shutil.which("cc") or shutil.which("gcc")
    return [found] if found else None


class WindowsPageEditsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        built = os.environ.get("BLOODYPDF_WINDOWS_FIXTURES")
        if built and sys.platform == "win32":
            cls.folder = Path(built)
            return
        command = compiler()
        if not command:
            raise unittest.SkipTest("requires a compiler for x86_64 Windows")
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.folder = Path(temporary.name)
        for name in NAMES:
            cls.build(command, name)

    @classmethod
    def build(cls, command, name):
        arguments = [
            *command, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-D_WIN32_WINNT=0x0A00", "-DWINVER=0x0A00",
            str(ROOT / "tests" / "fixtures" / f"{name}.c"),
            str(ROOT / "apps" / "desktop" / "windows_render.c"),
            "-Wl,--subsystem,console", "-Wl,--stack,8388608",
            "-o", str(cls.folder / f"{name}.exe"),
            *(f"-l{library}" for library in LIBRARIES),
        ]
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=180, check=False)
        if result.returncode != 0:
            raise AssertionError(f"{name} did not build:\n{result.stderr}")

    def test_fixtures_are_windows_programs(self):
        for name in NAMES:
            with self.subTest(name=name):
                self.assertEqual((self.folder / f"{name}.exe").read_bytes()[:2], b"MZ")

    @unittest.skipUnless(sys.platform == "win32", "the fixtures run only on Windows")
    def test_native_controls(self):
        for name in NAMES:
            with self.subTest(name=name):
                program = self.folder / f"{name}.exe"
                result = subprocess.run(
                    [str(program)], capture_output=True, text=True, timeout=120, check=False
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, success_pattern(name))


if __name__ == "__main__":
    unittest.main()
