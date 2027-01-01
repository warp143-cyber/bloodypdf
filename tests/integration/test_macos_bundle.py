"""Mac bundle checks. Synthetic binaries are only copied and hashed, never launched.

The Document Tools check compiles and launches a small program without a window.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import platform
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "macos" / "bundle.py"
SPEC = importlib.util.spec_from_file_location("bloodypdf_macos_bundle", SCRIPT)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)

OLD, NEW = "a" * 40, "b" * 40
ARM64, X64 = 0x0100000C, 0x01000007
EXECUTE, DYLIB = 2, 6
FILES = {
    "Contents/Helpers/bloodypdf",
    "Contents/Info.plist",
    "Contents/MacOS/BloodyPDF",
    "Contents/Resources/LICENSE",
    "Contents/Resources/bloodypdf.icns",
    "Contents/Resources/provenance.json",
}
# Runs the real Document Tools lookup. Prints errors instead of showing an alert.
TOOLS_PROBE = """
#import <AppKit/AppKit.h>
#include <sys/stat.h>
@interface BPController : NSObject
@property BOOL toolsOpen;
@property BOOL quitting;
@property(strong) NSWindow *window;
- (void)toolsError:(NSString *)message;
- (void)openDocumentTools:(id)sender;
@end
@implementation BPController
- (BOOL)canReceiveFiles { return YES; }
- (BOOL)isStaleMenuClick:(NSEvent *)event { return NO; }
#include "macos_tools.inc"
@end
@interface Probe : BPController
@end
@implementation Probe
- (void)toolsError:(NSString *)message { printf("error: %s", message.UTF8String); }
@end
int main(void) {
    @autoreleasepool {
        Probe *probe = [[Probe alloc] init];
        [probe openDocumentTools:nil];
        while (probe.toolsOpen) CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.05, false);
    }
    return 0;
}
"""


def mach_o(cpu=ARM64, kind=EXECUTE, order="<"):
    return struct.pack(f"{order}8I", 0xFEEDFACF, cpu, 0, kind, 0, 0, 0, 0)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MacBundleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private build"
        self.root.mkdir()
        self.output = self.root / "BloodyPDF.app"
        self.binary = self.write_binary("built desktop", mach_o() + b"candidate")
        self.cli = self.write_binary("built cli", mach_o() + b"candidate cli")

    def write_binary(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def run_main(self, binary=None, cli=None, revision=NEW, output=None):
        arguments = ["--binary", binary or self.binary, "--cli", cli or self.cli]
        arguments += ["--revision", revision, "--output", output or self.output]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout):
            with contextlib.redirect_stderr(self.stderr):
                return bundle.main([str(item) for item in arguments])

    def assert_bundle(self, binary, cli, revision):
        files = {
            path.relative_to(self.output).as_posix()
            for path in self.output.rglob("*")
            if not path.is_dir()
        }
        self.assertEqual(files, FILES)
        executable = self.output / "Contents/MacOS/BloodyPDF"
        self.assertEqual(sha256(executable), sha256(binary))
        helper = self.output / "Contents/Helpers/bloodypdf"
        self.assertEqual(sha256(helper), sha256(cli))
        resources = self.output / "Contents/Resources"
        self.assertEqual(
            json.loads((resources / "provenance.json").read_text()),
            {
                "channel": "source-candidate",
                "cli": {
                    "executable": "Contents/Helpers/bloodypdf",
                    "sha256": sha256(cli),
                },
                "executable": "Contents/MacOS/BloodyPDF",
                "revision": revision,
                "sha256": sha256(binary),
                "target": "macos-arm64",
            },
        )
        self.assertEqual(sha256(resources / "LICENSE"), sha256(ROOT / "LICENSE"))
        icon = resources / "bloodypdf.icns"
        self.assertEqual(sha256(icon), sha256(ROOT / "assets/bloodypdf.icns"))

    def test_command_builds_bundle_in_path_with_spaces(self):
        command = [sys.executable, "-B", str(SCRIPT), "--binary", str(self.binary)]
        command += ["--cli", str(self.cli), "--revision", NEW]
        command += ["--output", str(self.output)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = f"{sha256(self.binary)}  BloodyPDF.app/Contents/MacOS/BloodyPDF\n"
        self.assertEqual(result.stdout, expected)
        self.assert_bundle(self.binary, self.cli, NEW)

    def test_cli_argument_is_required(self):
        before = set(self.root.rglob("*"))
        arguments = ["--binary", str(self.binary), "--revision", NEW]
        arguments += ["--output", str(self.output)]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as caught:
            bundle.main(arguments)
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("--cli", stderr.getvalue())
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_info_plist(self):
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        info = plistlib.loads((self.output / "Contents/Info.plist").read_bytes())
        self.assertEqual(info["CFBundleIdentifier"], "org.bloodypdf.desktop")
        self.assertEqual(info["CFBundleExecutable"], "BloodyPDF")
        self.assertEqual(info["CFBundleIconFile"], "bloodypdf.icns")
        self.assertEqual(info["CFBundlePackageType"], "APPL")
        self.assertEqual(info["CFBundleShortVersionString"], "0.4.0")
        self.assertEqual(info["CFBundleVersion"], "0.4.0")
        self.assertIs(info["NSHighResolutionCapable"], True)
        types = info["CFBundleDocumentTypes"]
        self.assertEqual(
            [item["LSItemContentTypes"] for item in types],
            [["public.jpeg"], ["public.png"], ["com.adobe.pdf"]],
        )
        for item in types:
            self.assertEqual(item["CFBundleTypeRole"], "Viewer")
            self.assertEqual(item["LSHandlerRank"], "Alternate")

    @unittest.skipUnless(sys.platform == "darwin", "needs AppKit")
    def test_system_icon_has_no_grey_outer_tile(self):
        if int(platform.mac_ver()[0].split(".")[0]) < 27:
            self.skipTest("needs macOS 27 or later")
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        # Check the system-rendered app icon. The raw ICNS looks correct even
        # when macOS shrinks it onto a second tile at some resolutions.
        script = """
        ObjC.import('AppKit');
        function run(argv) {
            const icon = $.NSWorkspace.sharedWorkspace.iconForFile(argv[0]);
            return argv.slice(1).map(Number).map(size => {
                const bitmap = $.NSBitmapImageRep.alloc
                    .initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
                        null, size, size, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
                $.NSGraphicsContext.setCurrentContext(
                    $.NSGraphicsContext.graphicsContextWithBitmapImageRep(bitmap));
                icon.drawInRect($.NSMakeRect(0, 0, size, size));
                const red = [];
                for (let x = 0; x < size; x++) {
                    const c = bitmap.colorAtXY(x, size / 2);
                    if (c.alphaComponent > 0.5 && c.redComponent > 2 * Math.max(c.greenComponent, c.blueComponent))
                        red.push(x);
                }
                return red.length ? red[red.length - 1] - red[0] + 1 : 0;
            }).join(' ');
        }
        """
        sizes = (16, 32, 64, 128, 256, 512)
        result = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, self.output, *map(str, sizes)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for size, span in zip(sizes, result.stdout.split(), strict=True):
            with self.subTest(size=size):
                self.assertGreaterEqual(int(span), size * 0.75, "red tile is too small")

    @unittest.skipUnless(
        sys.platform == "darwin" and platform.machine() == "arm64" and shutil.which("clang"),
        "needs clang on an arm64 Mac",
    )
    def test_document_tools_finds_cli(self):
        source = self.write_binary("probe.m", TOOLS_PROBE.encode())
        probe = self.root / "probe"
        command = ["clang", "-arch", "arm64", "-fobjc-arc", "-I", ROOT / "apps/desktop"]
        command += ["-framework", "AppKit", source, "-o", probe]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Stands in for Python: prints the path that follows --cli.
        python = self.write_binary("python", b"#!/bin/sh\nprintf '%s' \"$5\"\n")
        python.chmod(0o755)

        def add_cli(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.cli, path)
            path.chmod(0o755)
            return path

        def check(desktop, expected, override=None):
            environment = {
                key: value for key, value in os.environ.items() if key != "BLOODYPDF_CLI"
            }
            environment["BLOODYPDF_PYTHON"] = str(python)
            if override:
                environment["BLOODYPDF_CLI"] = str(override)
            result = subprocess.run(
                [desktop], env=environment, capture_output=True, text=True, timeout=30
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            if expected is None:
                self.assertIn("error: Set BLOODYPDF_CLI", result.stdout)
            else:
                self.assertEqual(Path(result.stdout).resolve(), expected.resolve())

        self.assertEqual(self.run_main(binary=probe), 0, self.stderr.getvalue())
        packaged = self.output / "Contents/MacOS/BloodyPDF"
        helper = self.output / "Contents/Helpers/bloodypdf"
        override = add_cli(self.root / "override/bloodypdf")
        # Files outside the app, and in the parent of the source build, are never used.
        for name in ("bloodypdf", "cli/bloodypdf", "Helpers/bloodypdf"):
            add_cli(self.root / name)
        built = self.root / "build/BloodyPDF"
        built.parent.mkdir()
        shutil.copy(probe, built)

        with self.subTest("package"):
            check(packaged, helper)
        with self.subTest("package override"):
            check(packaged, override, override)
        with self.subTest("invalid override is not replaced"):
            check(packaged, None, self.root / "absent")
        with self.subTest("override is the desktop"):
            check(packaged, None, packaged)
        with self.subTest("package helper comes before cli"):
            inner = add_cli(packaged.parent / "cli/bloodypdf")
            check(packaged, helper)
            shutil.rmtree(inner.parent)
        with self.subTest("package helper is the desktop"):
            helper.unlink()
            os.link(packaged, helper)
            check(packaged, None)
        with self.subTest("package without helper"):
            helper.unlink()
            check(packaged, None)
        with self.subTest("source build without cli"):
            check(built, None)
        with self.subTest("source build"):
            check(built, add_cli(built.parent / "cli/bloodypdf"))
        with self.subTest("source build override"):
            check(built, override, override)

    @unittest.skipUnless(os.name == "posix", "needs POSIX modes")
    def test_modes_ignore_umask(self):
        previous = os.umask(0o077)
        try:
            self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        finally:
            os.umask(previous)
        for path in (self.output, *self.output.rglob("*")):
            with self.subTest(path=path.name):
                program = path.name in ("BloodyPDF", "bloodypdf")
                expected = 0o755 if path.is_dir() or program else 0o644
                self.assertEqual(path.stat().st_mode & 0o777, expected)

    def test_duplicate_desktop_and_cli_are_refused(self):
        copy = self.write_binary("copy", self.binary.read_bytes())
        for cli in (self.binary, copy):
            with self.subTest(cli=cli.name):
                self.output = self.root / (cli.name + " test") / "BloodyPDF.app"
                self.output.parent.mkdir()
                before = {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
                self.assertEqual(self.run_main(cli=cli), 1)
                self.assertIn("cli is the same executable as binary", self.stderr.getvalue())
                self.assertFalse(self.output.exists())
                self.assertEqual({p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}, before)
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        self.assert_bundle(self.binary, self.cli, NEW)

    def test_invalid_input_writes_nothing(self):
        cases = {
            "short revision": {"revision": "abc123"},
            "uppercase revision": {"revision": "A" * 40},
            "wrong name": {"output": self.root / "Other.app"},
            "missing binary": {"binary": self.root / "absent"},
            "directory binary": {"binary": self.root},
            "missing cli": {"cli": self.root / "absent"},
            "directory cli": {"cli": self.root},
            "missing parent": {"output": self.root / "absent" / "BloodyPDF.app"},
        }
        headers = {
            "x64": mach_o(cpu=X64),
            "library": mach_o(kind=DYLIB),
            "big endian": mach_o(order=">"),
            "truncated": mach_o()[:-1],
            "empty": b"",
            "universal": b"\xca\xfe\xba\xbe" + bytes(28),
            "ELF": b"\x7fELF\x02\x01" + bytes(26),
            "PE": b"MZ" + bytes(30),
        }
        for label, data in headers.items():
            path = self.write_binary(f"bad {label}", data)
            cases[f"{label} binary"] = {"binary": path}
            cases[f"{label} cli"] = {"cli": path}
        before = set(self.root.rglob("*"))
        for label, arguments in cases.items():
            with self.subTest(label):
                self.assertEqual(self.run_main(**arguments), 1)
                prefix = "bundle: cli is not" if "cli" in arguments else "bundle: "
                self.assertTrue(self.stderr.getvalue().startswith(prefix))
                self.assertEqual(set(self.root.rglob("*")), before)

    def test_occupied_file_and_directory_are_unchanged(self):
        self.output.write_bytes(b"existing")
        self.assertEqual(self.run_main(), 1)
        self.assertEqual(self.output.read_bytes(), b"existing")
        self.output.unlink()
        self.output.mkdir()
        self.assertEqual(self.run_main(), 1)
        self.assertEqual(list(self.output.iterdir()), [])
        document = self.output / "notes.txt"
        document.write_bytes(b"mine")
        digest = sha256(document)
        self.assertEqual(self.run_main(), 1)
        self.assertEqual(list(self.output.iterdir()), [document])
        self.assertEqual(sha256(document), digest)

    @unittest.skipUnless(os.name == "posix", "needs unprivileged symlinks")
    def test_occupied_symlinks_are_unchanged(self):
        directory = self.root / "elsewhere"
        directory.mkdir()
        for target in (directory, self.binary, self.root / "absent"):
            with self.subTest(target=target.name):
                self.output.symlink_to(target)
                before = set(self.root.rglob("*"))
                self.assertEqual(self.run_main(), 1)
                self.assertEqual(os.readlink(self.output), str(target))
                self.assertEqual(set(self.root.rglob("*")), before)
                self.output.unlink()

    def test_failed_write_leaves_nothing_and_can_retry(self):
        document = self.write_binary("photo A.pdf", b"kept")
        before = set(self.root.iterdir())
        for completed in range(len(FILES)):
            with self.subTest(completed=completed):
                effects = [None] * completed + [OSError("disk full")]
                with mock.patch.object(bundle.os, "fsync", side_effect=effects):
                    self.assertEqual(self.run_main(), 1)
                self.assertIn("disk full", self.stderr.getvalue())
                self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(document.read_bytes(), b"kept")
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        self.assert_bundle(self.binary, self.cli, NEW)

    def test_replacement_and_removal_preserve_documents(self):
        previous = self.write_binary("previous", mach_o() + b"previous")
        previous_cli = self.write_binary("previous cli", mach_o() + b"previous cli")
        document = self.write_binary("photo A.pdf", b"kept")
        digest = sha256(document)
        before = set(self.root.iterdir())
        builds = ((previous, previous_cli, OLD), (self.binary, self.cli, NEW))
        for binary, cli, revision in builds:
            status = self.run_main(binary, cli, revision)
            self.assertEqual(status, 0, self.stderr.getvalue())
            self.assert_bundle(binary, cli, revision)
            shutil.rmtree(self.output)
            self.assertEqual(set(self.root.iterdir()), before)
            self.assertEqual(sha256(document), digest)


if __name__ == "__main__":
    unittest.main()
