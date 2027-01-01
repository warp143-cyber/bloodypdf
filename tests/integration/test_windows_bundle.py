"""Windows ZIP checks. Synthetic PE images are only copied and hashed, never launched.

The Document Tools check compiles the real lookup against a few fake Windows calls,
so it runs on any host with a C compiler.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "windows" / "bundle.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bundle = load("bloodypdf_windows_bundle", SCRIPT)
# Images with sections, imports and exports. The local pe() builds bare headers.
pe_image = load("bundle_pe_fixture", Path(__file__).with_name("windows_pe_fixture.py")).pe

OLD, NEW = "a" * 40, "b" * 40
X64, ARM64 = 0x8664, 0xAA64
PROGRAM, LIBRARY = 0x0022, 0x2022
NATIVE, GUI, CONSOLE = 1, 2, 3
MEMBERS = [
    "BloodyPDF.exe",
    "bin/bloodypdf.exe",
    "pdfium.dll",
    "LICENSE",
    "THIRD_PARTY_NOTICES.txt",
    "provenance.json",
]
COMPILER = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
# Usage: probe <BLOODYPDF_CLI, or - if unset> [<file ID>=<path>]...
# The desktop is C:\App\BloodyPDF.exe with file ID 1. Prints the command or error.
TOOLS_PROBE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
typedef wchar_t WCHAR;
typedef unsigned int DWORD;
typedef void *HANDLE;
typedef struct { DWORD dwVolumeSerialNumber, nFileIndexHigh, nFileIndexLow; } BY_HANDLE_FILE_INFORMATION;
typedef struct { DWORD cb; } STARTUPINFOW;
typedef struct { HANDLE hProcess, hThread; } PROCESS_INFORMATION;
enum { ZOOM_TIMER = 1, WAIT_TIMEOUT = 258, FILE_READ_ATTRIBUTES = 128, FILE_SHARE_READ = 1,
       FILE_SHARE_WRITE = 2, FILE_SHARE_DELETE = 4, OPEN_EXISTING = 3,
       FILE_ATTRIBUTE_NORMAL = 128, CREATE_NO_WINDOW = 0x08000000, FALSE = 0 };
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define ARRAYSIZE(a) (sizeof(a) / sizeof((a)[0]))
static struct { HANDLE window; } ui;
static char **arguments;

static void print(const WCHAR *text) { while (*text) putchar((char)*text++); }
static void ui_set_status(const WCHAR *text) { printf("error: "); print(text); }
static int same(const WCHAR *wide, const char *text) {
    while (*text && *wide == (WCHAR)*text) wide++, text++;
    return !*text && !*wide;
}
static DWORD copy(const char *text, WCHAR *buffer, DWORD size) {
    DWORD length = (DWORD)strlen(text);
    if (!buffer || size <= length) return length + 1;
    for (DWORD i = 0; i <= length; i++) buffer[i] = (WCHAR)text[i];
    return length;
}
static DWORD GetModuleFileNameW(HANDLE module, WCHAR *buffer, DWORD size) {
    (void)module;
    return copy("C:\\App\\BloodyPDF.exe", buffer, size);
}
static DWORD GetEnvironmentVariableW(const WCHAR *name, WCHAR *buffer, DWORD size) {
    if (same(name, "BLOODYPDF_PYTHON")) return copy("C:\\Python\\python.exe", buffer, size);
    if (!same(name, "BLOODYPDF_CLI") || !strcmp(arguments[1], "-")) return 0;
    return copy(arguments[1], buffer, size);
}
static HANDLE CreateFileW(const WCHAR *path, DWORD access, DWORD share, void *security,
                          DWORD mode, DWORD flags, HANDLE model) {
    (void)access; (void)share; (void)security; (void)mode; (void)flags; (void)model;
    if (same(path, "C:\\App\\BloodyPDF.exe")) return (HANDLE)(intptr_t)1;
    if (same(path, "C:\\Python\\python.exe")) return (HANDLE)(intptr_t)2;
    for (char **file = arguments + 2; *file; file++)
        if (same(path, strchr(*file, '=') + 1)) return (HANDLE)(intptr_t)atoi(*file);
    return INVALID_HANDLE_VALUE;
}
static int GetFileInformationByHandle(HANDLE file, BY_HANDLE_FILE_INFORMATION *info) {
    memset(info, 0, sizeof *info);
    info->nFileIndexLow = (DWORD)(intptr_t)file;
    return 1;
}
static int CreateProcessW(const WCHAR *program, WCHAR *command, void *a, void *b, int inherit,
                          DWORD flags, void *environment, const WCHAR *folder,
                          STARTUPINFOW *startup, PROCESS_INFORMATION *process) {
    (void)program; (void)a; (void)b; (void)inherit; (void)flags; (void)environment;
    (void)folder; (void)startup;
    print(command);
    process->hProcess = process->hThread = (HANDLE)(intptr_t)9;
    return 1;
}
static int CloseHandle(HANDLE handle) { (void)handle; return 1; }
static int SetTimer(HANDLE window, int id, int delay, void *call) {
    (void)window; (void)id; (void)delay; (void)call;
    return 1;
}
static int KillTimer(HANDLE window, int id) { (void)window; (void)id; return 1; }
static DWORD WaitForSingleObject(HANDLE handle, DWORD delay) { (void)handle; (void)delay; return 0; }
static int GetExitCodeProcess(HANDLE handle, DWORD *code) { (void)handle; *code = 0; return 1; }
#include "windows_tools.h"

int main(int count, char **values) {
    if (count < 2) return 2;
    arguments = values;
    tools_open();
    return 0;
}
"""


def pe(flags=PROGRAM, subsystem=GUI, machine=X64, magic=0x20B, size=112):
    dos = b"MZ" + bytes(58) + struct.pack("<I", 64)
    coff = struct.pack("<4s2H3I2H", b"PE\0\0", machine, 0, 0, 0, 0, size, flags)
    optional = bytearray(112)
    struct.pack_into("<H", optional, 0, magic)
    struct.pack_into("<H", optional, 68, subsystem)
    return dos + coff + bytes(optional)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class WindowsBundleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private build"
        self.root.mkdir()
        self.output = self.root / "BloodyPDF windows.zip"
        self.binary = self.write("BloodyPDF.exe", pe() + b"candidate")
        self.cli = self.write("cli.exe", pe(subsystem=CONSOLE) + b"candidate CLI")
        self.pdfium = self.write("pdfium.dll", pe_image("dll", ["KERNEL32.dll"], b"pdf"))
        self.notices = self.write("notices.txt", "PDFium notices ©\r\n".encode())

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def arguments(self, **changes):
        options = {
            "binary": self.binary,
            "cli": self.cli,
            "pdfium": self.pdfium,
            "pdfium-sha256": digest(self.pdfium.read_bytes()),
            "notices": self.notices,
            "revision": NEW,
            "output": self.output,
        }
        options.update(changes)
        return [str(part) for key, value in options.items() for part in (f"--{key}", value)]

    def run_main(self, arguments=None, **changes):
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout):
            with contextlib.redirect_stderr(self.stderr):
                return bundle.main(arguments or self.arguments(**changes))

    def assert_refused(self, message="", **changes):
        """The command fails with a message and changes nothing on disk."""
        def snapshot():
            return {
                path: ("link", os.readlink(path)) if path.is_symlink() else
                ("file", path.read_bytes()) if path.is_file() else ("directory", None)
                for path in self.root.rglob("*")
            }

        before = snapshot()
        self.assertEqual(self.run_main(**changes), 1)
        self.assertTrue(self.stderr.getvalue().startswith("bundle: "))
        self.assertIn(message, self.stderr.getvalue())
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertEqual(snapshot(), before)

    def assert_package(self, binary, revision, output=None, cli=None):
        expected = {
            "BloodyPDF.exe": binary.read_bytes(),
            "bin/bloodypdf.exe": (cli or self.cli).read_bytes(),
            "pdfium.dll": self.pdfium.read_bytes(),
            "LICENSE": (ROOT / "LICENSE").read_bytes(),
            "THIRD_PARTY_NOTICES.txt": self.notices.read_bytes(),
        }
        with zipfile.ZipFile(output or self.output) as package:
            self.assertIsNone(package.testzip())
            self.assertEqual(package.namelist(), MEMBERS)
            for name, data in expected.items():
                self.assertEqual(package.read(name), data, name)
            provenance = json.loads(package.read("provenance.json"))
        self.assertEqual(
            provenance,
            {
                "channel": "source-candidate",
                "executable": "BloodyPDF.exe",
                "files": {name: digest(data) for name, data in expected.items()},
                "revision": revision,
                "target": "windows-x64",
                "version": "0.4.0",
            },
        )

    def test_command_builds_zip_in_path_with_spaces(self):
        command = [sys.executable, "-B", str(SCRIPT), *self.arguments()]
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=30, cwd=self.root
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = f"{digest(self.output.read_bytes())}  {self.output.name}\n"
        self.assertEqual(result.stdout, expected)
        self.assert_package(self.binary, NEW)

    @unittest.skipUnless(COMPILER, "needs a C compiler")
    def test_document_tools_finds_cli(self):
        source = self.write("probe.c", TOOLS_PROBE.encode())
        probe = self.root / "probe.exe"
        command = [COMPILER, "-std=c11", "-I", str(ROOT / "apps/desktop")]
        command += [str(source), "-o", str(probe)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        packaged = "C:\\App\\" + MEMBERS[1].replace("/", "\\")
        built = r"C:\App\cli\bloodypdf.exe"
        other = r"D:\Tools\bloodypdf.exe"
        outside = [r"3=C:\bin\bloodypdf.exe", r"4=C:\cli\bloodypdf.exe"]
        # Each case: BLOODYPDF_CLI, files with their IDs, expected path. ID 1 is the desktop.
        cases = {
            "package": ("-", [f"5={packaged}"], packaged),
            "source build": ("-", [f"5={built}"], built),
            "package comes first": ("-", [f"5={built}", f"6={packaged}"], packaged),
            "package path is the desktop": ("-", [f"1={packaged}"], None),
            "source path is the desktop": ("-", [f"1={built}"], None),
            "only outside files": ("-", [], None),
            "override": (other, [f"5={packaged}", f"6={other}"], other),
            "missing override": (other, [f"5={packaged}"], None),
            "override is the desktop": (other, [f"5={packaged}", f"1={other}"], None),
        }
        for label, (override, files, expected) in cases.items():
            with self.subTest(label):
                result = subprocess.run(
                    [str(probe), override, *files, *outside],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                if expected is None:
                    self.assertTrue(result.stdout.startswith("error: Set BLOODYPDF_CLI"))
                else:
                    launched = r'"C:\Python\python.exe" -I -m bloodypdf_protection.desktop'
                    self.assertEqual(result.stdout, f'{launched} --cli "{expected}"')

    def test_same_inputs_give_same_bytes(self):
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        moved = self.root / "moved"
        moved.mkdir()
        changes = {"output": moved / "again.zip"}
        for key, source in (
            ("binary", self.binary),
            ("cli", self.cli),
            ("pdfium", self.pdfium),
            ("notices", self.notices),
        ):
            changes[key] = self.write(f"moved/other-{key}", source.read_bytes())
            os.utime(changes[key], (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.run_main(**changes), 0, self.stderr.getvalue())
        self.assertEqual(self.output.read_bytes(), changes["output"].read_bytes())

    def test_every_option_is_required(self):
        # pdfium.dll sits beside the executable, yet must still be named explicitly.
        complete = self.arguments()
        before = set(self.root.iterdir())
        for index in range(0, len(complete), 2):
            with self.subTest(option=complete[index]):
                with self.assertRaises(SystemExit) as stopped:
                    self.run_main(complete[:index] + complete[index + 2 :])
                self.assertEqual(stopped.exception.code, 2)
                self.assertEqual(set(self.root.iterdir()), before)

    def test_runtime_must_match_supplied_hash(self):
        actual = digest(self.pdfium.read_bytes())
        cases = {
            "expected": "0" * 64,
            "64 digit": actual[:-1],
            "hex value": "g" * 64,
        }
        for message, value in cases.items():
            with self.subTest(value=value):
                self.assert_refused(message, **{"pdfium-sha256": value})
        # PowerShell's Get-FileHash prints uppercase.
        upper = {"pdfium-sha256": actual.upper()}
        self.assertEqual(self.run_main(**upper), 0, self.stderr.getvalue())
        self.assert_package(self.binary, NEW)

    def test_runtime_must_be_pdfium_even_with_matching_hash(self):
        images = {
            "bare header": pe(LIBRARY),
            "no exports": pe_image("dll", ["KERNEL32.dll"]),
            "name only in code": pe_image("dll", ["KERNEL32.dll"], b"FPDF_InitLibrary"),
            "decoder": pe_image("dll", ["KERNEL32.dll"], b"heif"),
        }
        for label, data in images.items():
            with self.subTest(label):
                changes = {"pdfium": self.write("other.dll", data)}
                changes["pdfium-sha256"] = digest(data)
                self.assert_refused("FPDF_InitLibrary", **changes)

    def test_wrong_images_are_refused(self):
        shared = {
            "arm64": {"machine": ARM64},
            "PE32": {"magic": 0x10B},
            "short optional header": {"size": 111},
            "optional header past end": {"size": 113},
        }
        for option, flags, subsystem in (
            ("binary", PROGRAM, GUI),
            ("cli", PROGRAM, CONSOLE),
            ("pdfium", LIBRARY, GUI),
        ):
            images = {
                name: pe(flags, subsystem, **change) for name, change in shared.items()
            }
            images["object"] = pe(flags & ~0x0002, subsystem)
            images["truncated"] = pe(flags, subsystem)[:-1]
            images["empty"] = b""
            images["DOS only"] = b"MZ" + bytes(62)
            images["offset past end"] = b"MZ" + bytes(58) + b"\xff" * 4 + bytes(200)
            images["ELF"] = b"\x7fELF\x02\x01" + bytes(200)
            if option == "pdfium":
                images["program"] = pe(PROGRAM)
            else:
                images["library"] = pe(LIBRARY, subsystem)
                images["native"] = pe(subsystem=NATIVE)
                # The desktop passed as the CLI, or the CLI as the desktop.
                images["swapped"] = pe(subsystem=GUI if option == "cli" else CONSOLE)
            for label, data in images.items():
                with self.subTest(option=option, image=label):
                    changes = {option: self.write("bad image", data)}
                    if option == "pdfium":
                        changes["pdfium-sha256"] = digest(data)
                    self.assert_refused(f"{option} is not a Windows x64", **changes)

    def test_other_invalid_input_writes_nothing(self):
        absent = self.root / "absent"
        cases = {
            "short revision": {"revision": "abc123"},
            "uppercase revision": {"revision": "A" * 40},
            "wrong suffix": {"output": self.root / "BloodyPDF.tar.gz"},
            "missing parent": {"output": absent / "BloodyPDF.zip"},
        }
        for option in ("binary", "cli", "pdfium", "notices"):
            cases[f"missing {option}"] = {option: absent}
            cases[f"directory {option}"] = {option: self.root}
        notices = {"blank": b" \r\n", "UTF-16": "text".encode("utf-16"), "NUL": b"a\0b"}
        for label, data in notices.items():
            cases[f"{label} notices"] = {"notices": self.write(f"{label}.txt", data)}
        for label, changes in cases.items():
            with self.subTest(label):
                self.assert_refused(**changes)

    def test_occupied_output_is_unchanged(self):
        self.output.write_bytes(b"existing")
        self.assert_refused()
        self.assertEqual(self.output.read_bytes(), b"existing")
        self.output.unlink()
        self.output.mkdir()
        self.assert_refused()

    @unittest.skipUnless(os.name == "posix", "needs unprivileged symlinks")
    def test_occupied_symlinks_are_unchanged(self):
        document = self.write("photo A.pdf", b"kept")
        for target in (document, self.root / "absent"):
            with self.subTest(target=target.name):
                self.output.symlink_to(target)
                self.assert_refused()
                self.assertEqual(os.readlink(self.output), str(target))
                self.output.unlink()
        self.assertEqual(document.read_bytes(), b"kept")

    def test_failed_write_leaves_nothing_and_can_retry(self):
        failure = OSError("disk full")
        with mock.patch.object(bundle.archive.os, "fsync", side_effect=failure):
            self.assert_refused("disk full")
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        self.assert_package(self.binary, NEW)

    def test_replacement_and_removal_preserve_documents(self):
        previous = self.write("previous.exe", pe() + b"previous")
        previous_cli = self.write(
            "previous-cli.exe", pe(subsystem=CONSOLE) + b"previous CLI"
        )
        installed = self.root / "installed"
        (installed / "bin").mkdir(parents=True)
        # One document sits beside each executable.
        documents = {
            self.write("installed/photo A.pdf", b"kept"),
            self.write("installed/bin/upload copy.pdf", b"kept"),
        }
        for binary, cli, revision in (
            (previous, previous_cli, OLD),
            (self.binary, self.cli, NEW),
        ):
            output = self.root / f"{revision}.zip"
            status = self.run_main(
                binary=binary, cli=cli, revision=revision, output=output
            )
            self.assertEqual(status, 0, self.stderr.getvalue())
            self.assert_package(binary, revision, output, cli)
            with zipfile.ZipFile(output) as package:
                package.extractall(installed)
            provenance = json.loads((installed / "provenance.json").read_text())
            self.assertEqual(provenance["revision"], revision)
            for name, source in (("BloodyPDF.exe", binary), ("bin/bloodypdf.exe", cli)):
                executable = (installed / name).read_bytes()
                self.assertEqual(executable, source.read_bytes())
                self.assertEqual(provenance["files"][name], digest(executable))
        for name in MEMBERS:
            (installed / name).unlink()
        remaining = {path for path in installed.rglob("*") if path.is_file()}
        self.assertEqual(remaining, documents)
        for document in documents:
            self.assertEqual(document.read_bytes(), b"kept")


if __name__ == "__main__":
    unittest.main()
