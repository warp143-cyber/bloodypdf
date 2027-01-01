"""Standalone archive codec refusal. Synthetic binaries are parsed, never executed."""

import hashlib
import importlib.util
import struct
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


archive = load("bloodypdf_archive_codecs", "packaging/cli/archive.py")
linux = load("bloodypdf_archive_elf", "tests/integration/test_linux_codecs.py")
windows = load("bloodypdf_archive_pe", "tests/integration/windows_pe_fixture.py")

REVISION = "d" * 40
LINUX_CODECS = (
    "libheif.so.1",
    "libheif.so.2",
    "LibHEIF.so",
    "libwebp.so.7",
    "libwebpdecoder.so.3",
    "libde265.so.0",
    "libsharpyuv.so.0",
)
LEAN = {
    "linux-x64": ("libc.so.6", "libm.so.6"),
    "linux-arm64": ("libc.so.6", "libm.so.6"),
    "windows-x64": ("KERNEL32.dll", "ADVAPI32.dll"),
    "macos-arm64": ("/usr/lib/libSystem.B.dylib", "/usr/lib/libz.1.dylib"),
}
CODECS = {
    "linux-x64": LINUX_CODECS,
    "linux-arm64": LINUX_CODECS,
    "windows-x64": (
        "libheif.dll",
        "LIBHEIF-1.DLL",
        "libwebp.dll",
        "libwebp-7.dll",
        "libwebpdecoder-3.dll",
        "libde265-0.dll",
        "libsharpyuv-0.dll",
        "pdfium.dll",
        "PDFium.DLL",
    ),
    "macos-arm64": (
        "/opt/homebrew/opt/libheif/lib/libheif.1.dylib",
        "@rpath/LibHEIF.dylib",
        "@rpath/libwebp.7.dylib",
        "@rpath/libwebpdecoder.3.dylib",
        "@loader_path/libde265.0.dylib",
        "@executable_path/libsharpyuv.0.dylib",
    ),
}

LC_LOAD_DYLIB, LC_RPATH = 0xC, 0x8000001C
OTHER_LOADS = {
    "weak": 0x80000018,
    "re-export": 0x8000001F,
    "lazy": 0x20,
    "upward": 0x80000023,
}
# Offsets of the fields damaged below. The first Mach-O command follows its 32-byte header.
MACHO_COUNT, MACHO_SIZE, MACHO_COMMAND = 16, 20, 32
# PE32+ optional header at 88, data directories at 200, section headers at 328.
PE_OPTIONAL, PE_IMPORTS, PE_SECTIONS = 88, 208, 328
PE_IDATA_POINTER = PE_SECTIONS + 40 + 20
UNMAPPED = 0x7FFFFFF0


def command(kind, fields, text):
    """Return a load command whose string follows its fixed fields."""
    start = 12 + len(fields)
    encoded = text.encode() + b"\0"
    size = (start + len(encoded) + 7) // 8 * 8
    return (struct.pack("<3I", kind, size, start) + fields + encoded).ljust(size, b"\0")


def macho(needed, payload="", kind=LC_LOAD_DYLIB, rpaths=()):
    """Return a thin arm64 executable. Kind applies to the last library only."""
    kinds = [LC_LOAD_DYLIB] * (len(needed) - 1) + [kind]
    versions = struct.pack("<3I", 2, 0x10000, 0x10000)
    commands = [command(LC_RPATH, b"", path) for path in rpaths]
    commands += [command(item, versions, name) for item, name in zip(kinds, needed)]
    # The executable segment covers the header, commands and fixture payload.
    size = 32 + sum(map(len, commands)) + 72 + len(payload.encode())
    commands.append(struct.pack("<II16s4Q4I", 0x19, 72, b"__TEXT", 0, size, 0, size, 7, 5, 0, 0))
    body = b"".join(commands)
    header = struct.pack(
        "<8I", 0xFEEDFACF, 0x0100000C, 0, 2, len(commands), len(body), 0, 0
    )
    return header + body + payload.encode()


def image(target, needed, decoys=()):
    """Return an executable for target. Decoys appear only outside its imports."""
    payload = "\0".join(("payload", *decoys))
    if target == "windows-x64":
        return windows.pe("console", needed, payload.encode())
    if target == "macos-arm64":
        return macho(needed, payload, rpaths=decoys)
    data = linux.elf(needed, "payload", decoys=decoys)
    machine = archive.ELF_MACHINES[target].to_bytes(2, "little")
    return data[:18] + machine + data[20:]


def patched(data, offset, value):
    """Replace one 32-bit field."""
    return data[:offset] + struct.pack("<I", value) + data[offset + 4 :]


def malformed_elf(target):
    valid = image(target, LEAN[target])
    dynamic = linux.DYNAMIC_OFFSET
    return {
        "truncated program headers": valid[: linux.HEADER_SIZE + 10],
        "truncated dynamic table": valid[: dynamic + 8],
        "program headers out of file": linux.patched(valid, 32, linux.HUGE),
        "dynamic table out of file": linux.patched(
            valid, linux.DYNAMIC_HEADER + 32, linux.HUGE
        ),
        "library name out of table": linux.patched(valid, dynamic + 8, linux.HUGE),
    }


def malformed_pe(target):
    valid = image(target, LEAN[target])
    return {
        "truncated optional header": valid[: PE_OPTIONAL + 32],
        "truncated section table": valid[: PE_SECTIONS + 12],
        "truncated import table": valid[: windows.IDATA_RAW + 10],
        "import table unmapped": patched(valid, PE_IMPORTS, UNMAPPED),
        "import section out of file": patched(valid, PE_IDATA_POINTER, UNMAPPED),
        "library name unmapped": patched(valid, windows.IDATA_RAW + 12, UNMAPPED),
    }


def malformed_macho(target):
    valid = image(target, LEAN[target])
    return {
        "truncated commands": valid[: MACHO_COMMAND + 10],
        "commands out of file": patched(valid, MACHO_SIZE, UNMAPPED),
        "more commands than space": patched(valid, MACHO_COUNT, len(LEAN[target]) + 2),
        "empty command": patched(valid, MACHO_COMMAND + 4, 0),
        "command out of table": patched(valid, MACHO_COMMAND + 4, UNMAPPED),
        "library name out of command": patched(valid, MACHO_COMMAND + 8, UNMAPPED),
    }


MALFORMED = {
    "linux-x64": malformed_elf,
    "linux-arm64": malformed_elf,
    "windows-x64": malformed_pe,
    "macos-arm64": malformed_macho,
}


def packaged_executable(output, target):
    name = archive.EXECUTABLES[target]
    if output.name.endswith(".tar.gz"):
        with tarfile.open(output, "r:gz") as package:
            return package.extractfile(name).read()
    with zipfile.ZipFile(output) as package:
        return package.read(name)


class ArchiveCodecsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.binary = self.root / "binary"

    def output(self, target, label="package"):
        suffix = ".tar.gz" if target.startswith("linux-") else ".zip"
        return self.root / f"{target}-{label}{suffix}"

    def assert_packaged(self, data, target, output):
        self.binary.write_bytes(data)
        digest = archive.build(self.binary, REVISION, target, output)
        self.assertEqual(digest, hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(packaged_executable(output, target), data)

    def assert_refused(self, data, target):
        """Expect ValueError and no change to any file, including the input."""
        self.binary.write_bytes(data)
        before = {path: path.read_bytes() for path in self.root.iterdir()}
        with self.assertRaises(ValueError):
            archive.build(self.binary, REVISION, target, self.output(target))
        after = {path: path.read_bytes() for path in self.root.iterdir()}
        self.assertEqual(after, before)

    def test_lean_executables_are_packaged(self):
        for target, needed in LEAN.items():
            with self.subTest(target=target):
                self.assert_packaged(image(target, needed), target, self.output(target))

    def test_codec_strings_outside_imports_are_packaged(self):
        for target, needed in LEAN.items():
            with self.subTest(target=target):
                decoys = CODECS[target]
                data = image(target, needed, decoys)
                for name in decoys:
                    self.assertIn(name.encode(), data)
                self.assert_packaged(data, target, self.output(target))

    def test_windows_cli_refuses_other_program_types(self):
        for role in ("gui", "dll"):
            with self.subTest(role=role):
                data = windows.pe(role, LEAN["windows-x64"], b"payload")
                self.assert_refused(data, "windows-x64")

    def test_mac_cli_only_uses_system_libraries(self):
        target = "macos-arm64"
        framework = "/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit"
        self.assert_packaged(macho([framework]), target, self.output(target, "system"))
        for name in ("@rpath/libzstd.1.dylib", "/opt/homebrew/lib/libexample.dylib",
                     "/usr/lib/../local/lib/libextra.dylib", "/System/LibraryExtra/plugin"):
            with self.subTest(name=name):
                self.assert_refused(macho([name]), target)

    def test_linked_codecs_write_nothing(self):
        for target, names in CODECS.items():
            for name in names:
                with self.subTest(target=target, name=name, position="last"):
                    self.assert_refused(image(target, (*LEAN[target], name)), target)
                with self.subTest(target=target, name=name, position="first"):
                    self.assert_refused(image(target, (name, *LEAN[target])), target)

    def test_other_macos_load_commands_are_checked(self):
        target = "macos-arm64"
        for label, kind in OTHER_LOADS.items():
            with self.subTest(label):
                lean = macho(LEAN[target], kind=kind)
                self.assert_packaged(lean, target, self.output(target, label))
                linked = macho((*LEAN[target], "@rpath/libheif.1.dylib"), kind=kind)
                self.assert_refused(linked, target)

    def test_refusal_preserves_previous_archive(self):
        for target, names in CODECS.items():
            with self.subTest(target=target):
                self.output(target).write_bytes(b"previous archive")
                # ValueError, not FileExistsError, shows the check precedes creation.
                self.assert_refused(image(target, (*LEAN[target], names[0])), target)

    def test_lean_retry_succeeds_after_refusal(self):
        for target, names in CODECS.items():
            with self.subTest(target=target):
                self.assert_refused(image(target, (*LEAN[target], names[0])), target)
                lean = image(target, LEAN[target])
                self.assert_packaged(lean, target, self.output(target))

    def test_malformed_tables_write_nothing(self):
        for target, damage in MALFORMED.items():
            for label, data in damage(target).items():
                with self.subTest(label, target=target):
                    # A header mismatch would also raise and hide a missing table check.
                    self.assertTrue(archive.matches_target(data, target))
                    self.assert_refused(data, target)


if __name__ == "__main__":
    unittest.main()
