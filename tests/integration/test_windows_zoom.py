"""Exercise the zoom and position of the preview with the native Windows controls and PDFium.

Set BLOODYPDF_WINDOWS_CC to a compiler command for x86_64 Windows to build the fixture on
any host. It runs only on Windows, in a signed-in desktop session, and needs the pdfium.dll
of the application. BLOODYPDF_WINDOWS_PDFIUM names that file. BLOODYPDF_WINDOWS_FIXTURES can
name a folder that already holds the built program and pdfium.dll.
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
NAME = "windows_zoom"
LIBRARIES = (
    "user32", "gdi32", "ole32", "comdlg32", "shell32", "windowscodecs", "uuid", "kernel32",
    "oleacc", "oleaut32",
)
TIME_LIMIT = 400  # The program takes about two minutes.


SUCCESS = rf"(?m)^{NAME}: [1-9][0-9]* checks passed\n?\Z"


class FixtureReportTest(unittest.TestCase):
    def test_zero_checks_are_rejected(self):
        self.assertRegex(f"Memory at 96 DPI\n{NAME}: 5 checks passed\n", SUCCESS)
        self.assertNotRegex(f"{NAME}: 0 checks passed\n", SUCCESS)
        self.assertNotRegex(f"{NAME}: 5 checks passed but failed\n", SUCCESS)


def compiler():
    chosen = os.environ.get("BLOODYPDF_WINDOWS_CC")
    if chosen:
        return shlex.split(chosen)
    if sys.platform != "win32":
        return None
    found = shutil.which("cc") or shutil.which("gcc")
    return [found] if found else None


class WindowsZoomTest(unittest.TestCase):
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
        cls.build(command)
        pdfium = os.environ.get("BLOODYPDF_WINDOWS_PDFIUM")
        if pdfium:
            shutil.copyfile(pdfium, cls.folder / "pdfium.dll")

    @classmethod
    def build(cls, command):
        arguments = [
            *command, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-D_WIN32_WINNT=0x0A00", "-DWINVER=0x0A00",
            str(ROOT / "tests" / "fixtures" / f"{NAME}.c"),
            str(ROOT / "apps" / "desktop" / "windows_render.c"),
            "-Wl,--subsystem,console", "-Wl,--stack,8388608",
            "-o", str(cls.folder / f"{NAME}.exe"),
            *(f"-l{library}" for library in LIBRARIES),
        ]
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=180, check=False)
        if result.returncode != 0:
            raise AssertionError(f"{NAME} did not build:\n{result.stderr}")

    def test_fixture_is_a_windows_program(self):
        self.assertEqual((self.folder / f"{NAME}.exe").read_bytes()[:2], b"MZ")

    @unittest.skipUnless(sys.platform == "win32", "the fixture runs only on Windows")
    def test_native_zoom(self):
        self.assertTrue(
            (self.folder / "pdfium.dll").is_file(),
            "set BLOODYPDF_WINDOWS_PDFIUM to the pdfium.dll of the application",
        )
        result = subprocess.run(
            [str(self.folder / f"{NAME}.exe")],
            capture_output=True, text=True, timeout=TIME_LIMIT, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, SUCCESS)


if __name__ == "__main__":
    unittest.main()
