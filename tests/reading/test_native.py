"""Native regression test for inherited clipping and nested font scale.

Runs with clang or cc. Windows needs a MinGW-w64 clang. Set BLOODYPDF_READER to the built
executable, whose folder must also hold the PDFium library. A missing requirement
fails the test, so a requested run can never pass by skipping.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
LIBRARY = TESTS.parents[1] / "libs" / "pdfium_text"
SOURCES = [
    TESTS / "native.c",
    *(LIBRARY / name for name in ("facts.c", "runtime.c", "objects.c", "clip.c")),
]
PROGRAM_SUFFIX = ".exe" if os.name == "nt" else ""
SYSTEM_LIBRARIES = () if os.name == "nt" else ("-lm", "-ldl", "-lpthread")
COMPILE_TIMEOUT_SECONDS = 120
RUN_TIMEOUT_SECONDS = 60

DISJOINT_CLIP = b"500 20 50 50 re"
COVERING_CLIP = b"0 0 612 792 re"


def stream(dictionary, data):
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (dictionary, len(data), data)


def form(resources, content):
    return stream(
        b"/Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << %s >>"
        % resources,
        content,
    )


def build_pdf(clip):
    """Build one page that draws A and B, each inside two nested forms.

    A is 16 points at a scale of 1.25. B is 10 points at 1.25 times 2 and sits
    below the given clip, which is set on the page and applies to its outer form.
    The expected sizes and positions are in native.c.
    """
    font = b"/Font << /F1 4 0 R >>"
    page = (
        b"/Outer Do\n"
        b"q %s W n 1.25 0 0 1.25 72 300 cm /GhostOuter Do Q" % clip
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R"
        b" /Resources << /XObject << /Outer 6 0 R /GhostOuter 8 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        b" /Encoding /WinAnsiEncoding >>",
        stream(b"", page),
        form(
            b"/XObject << /Inner 7 0 R >>",
            b"q 1.25 0 0 1.25 72 600 cm /Inner Do Q",
        ),
        form(font, b"BT /F1 16 Tf 40 20 Td (A) Tj ET"),
        form(
            b"/XObject << /GhostInner 9 0 R >>",
            b"q 2 0 0 2 0 0 cm /GhostInner Do Q",
        ),
        form(font, b"BT /F1 10 Tf 20 10 Td (B) Tj ET"),
    ]

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        output += b"%010d 00000 n \n" % offset
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    output += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(output)


def find_compiler():
    compiler = shutil.which("clang") or shutil.which("cc")
    if not compiler:
        raise AssertionError("clang or cc is required")
    return compiler


def find_runtime():
    """Return the PDFium libraries beside the reader under test."""
    value = os.environ.get("BLOODYPDF_READER")
    if not value:
        raise AssertionError("BLOODYPDF_READER must name the reader executable")
    reader = Path(value).resolve()
    if not reader.is_file():
        raise AssertionError(f"BLOODYPDF_READER is not a file, got {reader}")
    libraries = [
        path
        for pattern in ("*pdfium*.dylib", "*pdfium*.so", "*pdfium*.dll")
        for path in sorted(reader.parent.glob(pattern))
        if path.is_file()
    ]
    if not libraries:
        raise AssertionError(f"no PDFium library in {reader.parent}")
    return libraries


class NativeFactsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def run_command(self, arguments, timeout):
        result = subprocess.run(
            [str(argument) for argument in arguments],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_nested_forms_keep_clip_and_font_scale(self):
        # The runtime loader looks for PDFium beside the running executable.
        for library in find_runtime():
            shutil.copy2(library, self.root / library.name)
        clipped = self.root / "clipped.pdf"
        clipped.write_bytes(build_pdf(DISJOINT_CLIP))
        control = self.root / "control.pdf"
        control.write_bytes(build_pdf(COVERING_CLIP))

        harness = self.root / f"native{PROGRAM_SUFFIX}"
        self.run_command(
            [
                find_compiler(), "-std=gnu11", "-O1", "-g", "-Wall", "-Wextra",
                "-I", LIBRARY, *SOURCES, "-o", harness,
                *SYSTEM_LIBRARIES,
            ],
            COMPILE_TIMEOUT_SECONDS,
        )
        self.run_command([harness, clipped, control], RUN_TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
