"""Verify Linux preview tiles, form appearances, page export and runtime discovery."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_linux_page_edits import ROOT, pdfium_library


def sample(path):
    import pymupdf as pdf

    with pdf.open() as doc:
        for rotated in (False, True):
            page = doc.new_page(width=200, height=120)
            page.draw_rect((0, 0, 100, 60), color=None, fill=(1, 0, 0))
            page.draw_rect((100, 60, 200, 120), color=None, fill=(0, 0, 1))
            if rotated:
                page.set_cropbox(pdf.Rect(10, 10, 190, 110))
                page.set_rotation(90)
            else:
                widget = pdf.Widget()
                widget.field_name = "Green"
                widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
                widget.fill_color = (0, 1, 0)
                widget.rect = pdf.Rect(10, 80, 40, 110)
                page.add_widget(widget)
        doc.new_page(width=10000, height=10000)
        doc.save(path)


@unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux")
class LinuxPdfiumTests(unittest.TestCase):
    def setUp(self):
        self.library = pdfium_library()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.exe = self.root / "build" / "bloodypdf-desktop"
        self.exe.parent.mkdir()
        sample(self.root / "sample.pdf")
        desktop = ROOT / "apps/desktop"
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "cairo", "glib-2.0", "libjpeg"], text=True)
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", desktop,
                        ROOT / "tests/fixtures/linux_pdfium.c", desktop / "linux_pdfium.c",
                        desktop / "linux_export.c", *shlex.split(flags), "-lm", "-ldl",
                        "-o", self.exe], check=True, timeout=60)

    def exercise(self, exe, missing=False):
        result = subprocess.run([exe], cwd=self.root, text=True, capture_output=True,
                                env={**os.environ, "LD_LIBRARY_PATH": str(self.root)}, timeout=30)
        self.assertEqual(result.returncode, int(missing), result.stderr)
        if missing:
            self.assertIn("libpdfium.so", result.stderr)

    def test_preview_and_export(self):
        from PIL import Image

        shutil.copyfile(self.library, self.exe.with_name("libpdfium.so"))
        self.exercise(self.exe)
        for suffix in ("png", "jpg"):
            with self.subTest(suffix=suffix), Image.open(self.root / f"sample.{suffix}") as image:
                self.assertEqual(image.size, (400, 240))
                for pos, expected in [((50, 50), (255, 0, 0)), ((300, 180), (0, 0, 255)),
                                      ((300, 50), (255, 255, 255)), ((50, 190), (0, 255, 0))]:
                    actual = image.convert("RGB").getpixel(pos)
                    self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, expected)), 4)

    def test_loader_uses_only_the_expected_location(self):
        shutil.copyfile(self.library, self.root / "libpdfium.so")
        self.exercise(self.exe, missing=True)
        self.exe.with_name("libpdfium.so").write_bytes(b"broken")
        self.exercise(self.exe, missing=True)
        installed = self.root / "usr/bin/bloodypdf-desktop"
        installed.parent.mkdir(parents=True)
        shutil.copy(self.exe, installed)
        shutil.copyfile(self.library, installed.with_name("libpdfium.so"))
        self.exercise(installed, missing=True)
        directory = self.root / "usr/lib/bloodypdf-desktop"
        directory.mkdir(parents=True)
        shutil.copyfile(self.library, directory / "libpdfium.so")
        self.exercise(installed)
