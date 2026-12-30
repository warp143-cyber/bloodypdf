"""Check GTK page edits and file chooser controls on a private X display.

Needs a C compiler, GTK 3 headers, pkg-config and xvfb-run. Set BLOODYPDF_LINUX_PDFIUM to the
application's libpdfium.so or install pypdfium2. Without xvfb-run, start a private X server and
name it in BLOODYPDF_TEST_DISPLAY. The ordinary DISPLAY is never used, because the fixture
opens windows and takes the focus.
"""

import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RENDERER = ROOT / "apps" / "desktop" / "linux_pdfium.c"
SCREEN = "-screen 0 1440x960x24 -nolisten tcp"


def pdfium_library():
    chosen = os.environ.get("BLOODYPDF_LINUX_PDFIUM")
    if chosen:
        return Path(chosen)
    package = importlib.util.find_spec("pypdfium2_raw")
    if package and package.origin:
        library = Path(package.origin).with_name("libpdfium.so")
        if library.is_file():
            return library
    raise unittest.SkipTest("requires libpdfium.so from BLOODYPDF_LINUX_PDFIUM or pypdfium2_raw")


@contextmanager
def compiled_fixture(name):
    if not sys.platform.startswith("linux"):
        raise unittest.SkipTest("requires Linux")
    for tool in ("cc", "pkg-config"):
        if not shutil.which(tool):
            raise unittest.SkipTest(f"requires {tool}")
    gtk = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "gtk+-3.0"], capture_output=True, text=True, timeout=30,
    )
    if gtk.returncode:
        raise unittest.SkipTest("requires GTK 3 development files")
    with tempfile.TemporaryDirectory() as folder:
        program = Path(folder) / name
        shutil.copyfile(pdfium_library(), program.with_name("libpdfium.so"))
        source = ROOT / "tests" / "fixtures" / f"{name}.c"
        command = ["cc", "-Wall", "-Wextra", source, RENDERER, "-o", program, *shlex.split(gtk.stdout), "-lm", "-ldl"]
        built = subprocess.run(command, capture_output=True, text=True, timeout=180)
        if built.returncode:
            raise AssertionError(f"{name} did not build:\n{built.stderr}")
        yield program


def fixture_environment():
    return {**os.environ, "GDK_BACKEND": "x11", "GSETTINGS_BACKEND": "memory", "NO_AT_BRIDGE": "1"}


def run_fixture(name, timeout):
    display = os.environ.get("BLOODYPDF_TEST_DISPLAY")
    if not display and not shutil.which("xvfb-run"):
        raise unittest.SkipTest("requires xvfb-run or BLOODYPDF_TEST_DISPLAY")
    environment = fixture_environment()
    if display:
        environment["DISPLAY"] = display
    with compiled_fixture(name) as program:
        run = [program] if display else ["xvfb-run", "-a", "-s", SCREEN, program]
        return subprocess.run(run, env=environment, capture_output=True, text=True, timeout=timeout)


class LinuxPageEditTests(unittest.TestCase):
    def test_file_chooser_fits_small_metacity_display(self):
        for tool in ("xvfb-run", "dbus-run-session", "metacity"):
            if not shutil.which(tool):
                self.skipTest(f"requires {tool}")
        # The fixture waits for the window manager. Scale only the GTK client,
        # and always start a private X server so we never replace a user's WM.
        launch = """
            GDK_SCALE=1 GDK_DPI_SCALE=1 metacity --no-composite &
            wm=$!
            trap 'kill "$wm" 2>/dev/null || true' EXIT
            GDK_SCALE=2 GDK_DPI_SCALE=1.5 "$1" 800 450 narrow
        """
        with compiled_fixture("linux_chooser") as program:
            result = subprocess.run(
                ["xvfb-run", "-a", "-s", "-screen 0 1600x900x24 -nolisten tcp",
                 "dbus-run-session", "--", "sh", "-c", launch, "sh", program],
                env=fixture_environment(), capture_output=True, text=True, timeout=90,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"linux_chooser: narrow 800x450: \d+ checks, 0 failed")

    def test_controls_and_shortcuts_send_exact_page_edits(self):
        result = run_fixture("linux_page_edits", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^linux_page_edits: \d+ checks passed\n$")


if __name__ == "__main__":
    unittest.main()
