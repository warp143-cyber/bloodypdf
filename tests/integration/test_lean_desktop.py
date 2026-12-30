"""Lean desktop packages refuse decoder builds. Synthetic programs are never launched."""

import hashlib
import importlib.util
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

DESKTOP = Path(__file__).resolve().parents[2] / "packaging" / "desktop"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


macos = load("lean_macos_bundle", DESKTOP / "macos" / "bundle.py")
installer = load("lean_windows_installer", DESKTOP / "windows" / "installer.py")
windows = installer.bundle
pe = load("lean_pe_fixture", Path(__file__).with_name("windows_pe_fixture.py")).pe

REVISION = "b" * 40
NOTICES = b"PDFium notices\n"
SYSTEM_DLL, PDFIUM = "KERNEL32.dll", "pdfium.dll"
WINDOWS_DECODERS = (
    "libheif.dll",
    "LIBHEIF-1.DLL",
    "libwebp.dll",
    "libwebp-7.dll",
    "libwebpdecoder.dll",
    "libde265-0.dll",
    "libsharpyuv.dll",
)
SYSTEM_DYLIB = "/usr/lib/libSystem.B.dylib"
MAC_DECODERS = (
    "@rpath/libheif.1.dylib",
    "@rpath/LibHEIF.dylib",
    "/opt/homebrew/opt/webp/lib/libwebp.7.dylib",
    "@rpath/libwebpdecoder.3.dylib",
    "@rpath/libde265.0.dylib",
    "@rpath/libsharpyuv.0.dylib",
)
LC_SYMTAB, LC_LOAD_DYLIB, LC_SEGMENT_64 = 0x2, 0xC, 0x19
LC_LOAD_WEAK_DYLIB = 0x80000018
PAGE = 0x4000
IMAGE_BASE = 0x100000000


def segment(name, address, offset, size, access):
    values = (address, PAGE, offset, size, access, access, 0, 0)
    return struct.pack("<2I16s4Q4I", LC_SEGMENT_64, 72, name, *values)


def dylib(name, command=LC_LOAD_DYLIB):
    text = name.encode("ascii") + b"\0"
    text = text.ljust(-(-len(text) // 8) * 8, b"\0")
    return struct.pack("<6I", command, 24 + len(text), 24, 0, 0x10000, 0x10000) + text


def mach_o(imports=(), marker=b"", command=LC_LOAD_DYLIB):
    """Build an arm64 program with real load commands and one undefined symbol."""
    strings = b"\0_exit\0\0"
    symbol = struct.pack("<I2BHQ", 1, 1, 0, 0x100, 0)
    linkedit = symbol + strings
    commands = [
        segment(b"__TEXT", IMAGE_BASE, 0, PAGE, 5),
        segment(b"__LINKEDIT", IMAGE_BASE + PAGE, PAGE, len(linkedit), 1),
        struct.pack(
            "<6I", LC_SYMTAB, 24, PAGE, 1, PAGE + len(symbol), len(strings)
        ),
        dylib(SYSTEM_DYLIB),
        *(dylib(name, command) for name in imports),
    ]
    body = b"".join(commands)
    header = struct.pack(
        "<8I", 0xFEEDFACF, 0x0100000C, 0, 2, len(commands), len(body), 0x85, 0
    )
    # The marker sits in the text segment, well after the load commands.
    text = (header + body).ljust(PAGE // 2, b"\0") + marker
    return text.ljust(PAGE, b"\0") + linkedit


class LeanDesktopTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private build"
        self.root.mkdir()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def snapshot(self):
        paths = self.root.rglob("*")
        return {path: path.read_bytes() if path.is_file() else None for path in paths}

    def assert_refused(self, build, *arguments):
        """The build raises the contract's error and changes no file."""
        before = self.snapshot()
        with self.assertRaises(ValueError):
            build(*arguments)
        self.assertEqual(self.snapshot(), before)

    def mac_arguments(self, desktop, cli):
        binary, helper = self.write("desktop", desktop), self.write("cli", cli)
        return binary, helper, REVISION, self.root / "BloodyPDF.app"

    def windows_programs(self, gui=(), console=(), marker=b""):
        """The desktop always links PDFium. The CLI links only what the case names."""
        return (
            pe("gui", [SYSTEM_DLL, PDFIUM, *gui], marker),
            pe("console", [SYSTEM_DLL, *console], marker),
            pe("dll", [SYSTEM_DLL], b"pdf"),
        )

    def zip_arguments(self, programs):
        names = ("desktop.exe", "cli.exe", PDFIUM)
        paths = [self.write(*item) for item in zip(names, programs)]
        digest = hashlib.sha256(programs[2]).hexdigest()
        notices = self.write("notices.txt", NOTICES)
        return *paths, digest, notices, REVISION, self.root / "private.zip"

    def installer_arguments(self, programs):
        """Zip programs directly, as an earlier bundle.py without the guard would."""
        files = windows.package_files(*programs, NOTICES, REVISION)
        archive = self.write("previous.zip", windows.archive.zipped(files))
        return archive, REVISION, self.root / "setup.exe"

    def refused_windows_programs(self):
        """Yield every program set that a lean Windows package must refuse."""
        for name in WINDOWS_DECODERS:
            yield f"desktop {name}", self.windows_programs(gui=[name])
            yield f"cli {name}", self.windows_programs(console=[name])
        for name in (PDFIUM, "PDFium.DLL", "libpdfium.dll"):
            yield f"cli {name}", self.windows_programs(console=[name])
        # The package holds pdfium.dll, which cannot satisfy any other name.
        _, cli, runtime = self.windows_programs()
        for name in ("libpdfium.dll", "LibPDFium.DLL"):
            yield f"desktop added {name}", self.windows_programs(gui=[name])
            yield f"desktop only {name}", (pe("gui", [SYSTEM_DLL, name]), cli, runtime)

    def test_mac_bundle_accepts_lean_programs(self):
        # Names in program data are not linked libraries.
        marker = b"libheif.1.dylib\0libwebp.7.dylib\0"
        desktop, cli = mach_o(marker=marker + b"desktop"), mach_o(marker=marker)
        arguments = self.mac_arguments(desktop, cli)
        macos.build(*arguments)
        output = arguments[-1]
        self.assertEqual((output / macos.EXECUTABLE).read_bytes(), desktop)
        self.assertEqual((output / macos.CLI_EXECUTABLE).read_bytes(), cli)

    def test_mac_bundle_refuses_decoder_programs(self):
        lean = mach_o()
        cases = [(name, mach_o([name])) for name in MAC_DECODERS]
        weak = mach_o([MAC_DECODERS[0]], command=LC_LOAD_WEAK_DYLIB)
        for name, decoder in [*cases, ("weak link", weak)]:
            for label, programs in (("desktop", (decoder, lean)), ("cli", (lean, decoder))):
                with self.subTest(program=label, library=name):
                    self.assert_refused(macos.build, *self.mac_arguments(*programs))

    def test_windows_zip_accepts_lean_programs(self):
        programs = self.windows_programs(marker=b"libheif.dll\0libwebp.dll\0pdfium.dll\0")
        arguments = self.zip_arguments(programs)
        windows.build(*arguments)
        with zipfile.ZipFile(arguments[-1]) as package:
            names = (windows.EXECUTABLE, windows.CLI, windows.RUNTIME)
            self.assertEqual(tuple(map(package.read, names)), programs)

    def test_windows_zip_refuses_decoders_and_wrong_pdfium_links(self):
        for label, programs in self.refused_windows_programs():
            with self.subTest(label):
                self.assert_refused(windows.build, *self.zip_arguments(programs))

    def test_installer_accepts_lean_archive(self):
        setup = pe("gui", [SYSTEM_DLL])

        def compile_setup(command, **options):
            (Path(options["cwd"]) / installer.INSTALLER_NAME).write_bytes(setup)
            return subprocess.CompletedProcess(command, 0, "", "")

        arguments = self.installer_arguments(self.windows_programs())
        with mock.patch("subprocess.run", side_effect=compile_setup) as run:
            installer.build(*arguments)
        run.assert_called_once()
        self.assertEqual(arguments[-1].read_bytes(), setup)

    def test_installer_refuses_previous_archive_with_missing_codecs(self):
        # Member names, modes and hashes are all valid. Only the imports are wrong.
        for label, programs in self.refused_windows_programs():
            with self.subTest(label), mock.patch("subprocess.run") as run:
                self.assert_refused(installer.build, *self.installer_arguments(programs))
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
