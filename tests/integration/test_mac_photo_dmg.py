"""Private photo disk image checks with real Apple tools and synthetic arm64 programs."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import platform
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "macos" / "dmg.py"
REVISION = "c" * 40
APP = "BloodyPDF.app"
DESKTOP = "Contents/MacOS/BloodyPDF"
CLI = "Contents/Helpers/bloodypdf"
INFO = "Contents/Info.plist"
LICENSE = "Contents/Resources/LICENSE"
ICON = "Contents/Resources/bloodypdf.icns"
PROVENANCE = "Contents/Resources/provenance.json"
SEAL = "Contents/_CodeSignature/CodeResources"
LEAN_FILES = {DESKTOP, CLI, INFO, LICENSE, ICON, PROVENANCE}
CODECS = {"libheif.1.dylib": ("heif", 1), "libwebpdecoder.3.dylib": ("webp", 3)}
LIBRARIES = [f"Contents/Frameworks/{name}" for name in sorted(CODECS)]
CODESIGN, HDIUTIL = "/usr/bin/codesign", "/usr/bin/hdiutil"
PROGRAM = """#include <stdio.h>
int heif(void);
int webp(void);
int main(void) { return printf("%s %%d %%d\\n", heif(), webp()) < 0; }
"""


def load_script():
    spec = importlib.util.spec_from_file_location("bloodypdf_macos_photo_dmg", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digests(root):
    """Return the SHA-256 of every file below root, by relative POSIX path."""
    files = (path for path in root.rglob("*") if path.is_file())
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
    }


@unittest.skipUnless(
    sys.platform == "darwin" and platform.machine() == "arm64", "needs macOS arm64"
)
class MacPhotoDmgTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.inputs, self.scratch = self.root / "inputs", self.root / "scratch"
        self.inputs.mkdir()
        self.scratch.mkdir()
        redirect = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        redirect.start()
        self.addCleanup(redirect.stop)
        self.dmg = load_script()
        self.output = self.root / "photo test.dmg"
        self.libraries = [self.inputs / name for name in CODECS]
        for library, (symbol, version) in zip(self.libraries, CODECS.values()):
            source = f"int {symbol}(void) {{ return {version}; }}\n"
            identity = ["-dynamiclib", "-install_name", f"@rpath/{library.name}"]
            versions = ["-compatibility_version", str(version), "-current_version", f"{version}.2"]
            self.compile(source, library, *identity, *versions)
        # No rpath here, so a program can start only after packaging relocates it.
        self.binary, self.cli = self.inputs / "desktop", self.inputs / "cli"
        for program in (self.binary, self.cli):
            self.compile(PROGRAM % program.name, program, *map(str, self.libraries))
        self.before = digests(self.inputs)

    def run_tool(self, *command, **options):
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False, **options
        )
        self.assertEqual(result.returncode, 0, f"{command}: {result.stderr}")
        return result

    def compile(self, code, output, *arguments):
        source = self.root / f"{output.name}.c"
        source.write_text(code, encoding="utf-8")
        clang = ["/usr/bin/xcrun", "clang", "-arch", "arm64"]
        padding = "-Wl,-headerpad_max_install_names"
        self.run_tool(*clang, str(source), *arguments, padding, "-o", str(output))

    def run_main(self, libraries):
        arguments = ["--binary", self.binary, "--cli", self.cli, "--revision", REVISION]
        arguments += ["--output", self.output]
        for library in libraries:
            arguments += ["--library", library]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            return self.dmg.main([str(item) for item in arguments])

    @contextlib.contextmanager
    def mounted(self):
        """Mount only this test's image, and detach it even if the runner sends SIGINT."""
        point = self.root / "mount"
        point.mkdir()
        options = ["-readonly", "-nobrowse", "-noautoopen", "-mountpoint", str(point)]
        # Read the mask first, because a blocking call can raise a pending interrupt.
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, ())
        try:
            try:
                # hdiutil inherits this mask, so SIGINT cannot stop it halfway either.
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
                self.run_tool(HDIUTIL, "attach", *options, str(self.output))
                # A SIGINT held during attach is raised here, before the test body.
                signal.pthread_sigmask(signal.SIG_SETMASK, previous)
                yield point
            finally:
                # If this raises a late interrupt, the outer finally still detaches.
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        finally:
            try:
                self.detach(point)
            finally:
                # A SIGINT held during detach is raised here.
                signal.pthread_sigmask(signal.SIG_SETMASK, previous)

    def detach(self, point):
        for force in ([], ["-force"]):
            if os.path.ismount(point):
                command = [HDIUTIL, "detach", *force, str(point)]
                subprocess.run(command, capture_output=True, timeout=120, check=False)
        self.assertFalse(os.path.ismount(point), "image is still mounted")

    def assert_clean(self):
        self.assertEqual(digests(self.inputs), self.before)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def assert_signed(self, app):
        self.run_tool(CODESIGN, "--verify", "--deep", "--strict", str(app))
        for path in (app, app / CLI, *(app / name for name in LIBRARIES)):
            self.run_tool(CODESIGN, "--verify", "--strict", str(path))
            details = self.run_tool(CODESIGN, "-d", "--verbose=2", str(path)).stderr
            self.assertIn("Signature=adhoc", details)

    def assert_contents(self, volume):
        app = volume / APP
        self.assertFalse([path for path in volume.rglob("*") if path.is_symlink()])
        files = digests(app)
        self.assertEqual(set(files), LEAN_FILES | {SEAL, *LIBRARIES})
        receipt = json.loads((volume / "receipt.json").read_bytes())
        expected = {"revision": REVISION, "files": files, "signing": "ad-hoc"}
        self.assertEqual(receipt, expected)
        provenance = json.loads((app / PROVENANCE).read_bytes())
        unsigned = provenance.pop("pre_bundle_signing_sha256")
        self.assertRegex(unsigned, r"\A[0-9a-f]{64}\Z")
        self.assertNotEqual(unsigned, files[DESKTOP])  # The app seal changes this file.
        provenance["libraries"].sort(key=lambda item: item["path"])
        expected = {
            "channel": "source-candidate",
            "cli": {"executable": CLI, "sha256": files[CLI]},
            "executable": DESKTOP,
            "libraries": [{"path": name, "sha256": files[name]} for name in LIBRARIES],
            "photo_codecs": ["HEIC", "WebP"],
            "revision": REVISION,
            "target": "macos-arm64",
        }
        self.assertEqual(provenance, expected)
        info = plistlib.loads((app / INFO).read_bytes())
        self.assertRegex(info.pop("LSMinimumSystemVersion"), r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")
        expected = self.dmg.bundle.info_plist()
        for title, kind in (("HEIC image", "public.heic"), ("WebP image", "org.webmproject.webp")):
            expected["CFBundleDocumentTypes"].append({
                "CFBundleTypeName": title,
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": [kind],
            })
        self.assertEqual(info, expected)
        self.assertEqual((app / LICENSE).read_bytes(), (ROOT / "LICENSE").read_bytes())
        icon = ROOT / "assets/bloodypdf.icns"
        self.assertEqual((app / ICON).read_bytes(), icon.read_bytes())

    def test_photo_image_is_sealed_and_runs_after_relocation(self):
        self.assertEqual(self.run_main(self.libraries), 0, self.stderr.getvalue())
        digest = hashlib.sha256(self.output.read_bytes()).hexdigest()
        self.assertEqual(self.stdout.getvalue(), f"{digest}  {self.output.name}\n")
        self.assert_clean()
        copied = self.root / "moved copy" / APP
        with self.mounted() as volume:
            self.assert_contents(volume)
            self.assert_signed(volume / APP)
            shutil.copytree(volume / APP, copied)
            self.assertEqual(digests(copied), digests(volume / APP))
        # Hide the build inputs so that only the bundled libraries can load.
        self.inputs.rename(self.root / "hidden inputs")
        self.assert_signed(copied)
        for name, label in ((DESKTOP, "desktop"), (CLI, "cli")):
            result = self.run_tool(str(copied / name), cwd=self.root, env={})
            self.assertEqual(result.stdout, f"{label} 1 3\n")
        with open(copied / LICENSE, "ab") as stream:
            stream.write(b"tampered")
        command = [CODESIGN, "--verify", "--deep", "--strict", str(copied)]
        result = subprocess.run(command, capture_output=True, timeout=120, check=False)
        self.assertNotEqual(result.returncode, 0)

    def test_lean_image_rejects_programs_that_need_missing_codecs(self):
        with self.assertRaisesRegex(ValueError, "links photo codecs"):
            self.dmg.build(self.binary, self.cli, REVISION, self.output)
        self.assertFalse(self.output.exists())
        self.assert_clean()

    def test_lean_image_keeps_exact_programs_and_has_no_receipt(self):
        lean = self.root / "lean"
        lean.mkdir()
        desktop, cli = lean / "desktop", lean / "cli"
        self.compile("int main(void) { return 0; }", desktop)
        self.compile("int main(void) { return 1; }", cli)
        before = digests(lean)
        digest = self.dmg.build(desktop, cli, REVISION, self.output)
        self.assertEqual(digest, hashlib.sha256(self.output.read_bytes()).hexdigest())
        with self.mounted() as volume:
            self.assertFalse((volume / "receipt.json").exists())
            files = digests(volume / APP)
            provenance = json.loads((volume / APP / PROVENANCE).read_bytes())
        self.assertEqual(set(files), LEAN_FILES)
        self.assertEqual(files[DESKTOP], before["desktop"])
        self.assertEqual(files[CLI], before["cli"])
        self.assertEqual(provenance["sha256"], before["desktop"])
        self.assertFalse({"libraries", "photo_codecs"} & set(provenance))
        self.assertEqual(digests(lean), before)
        self.assert_clean()

    def test_bad_library_or_failed_seal_publishes_nothing(self):
        real_run = subprocess.run

        def reject_seal(command, *arguments, **options):
            if str(command[0]) == CODESIGN and "--verify" in command and "--deep" in command:
                command = ["/usr/bin/false"]
            return real_run(command, *arguments, **options)

        document = self.root / "libheif.1.dylib"
        document.write_bytes(b"not a library")
        cases = {
            "missing library": (self.root / "absent" / document.name, real_run),
            "document as library": (document, real_run),
            "seal is rejected": (self.libraries[0], reject_seal),
        }
        for label, (library, run) in cases.items():
            with self.subTest(label), mock.patch.object(subprocess, "run", run):
                self.assertEqual(self.run_main([library, self.libraries[1]]), 1)
                self.assertTrue(self.stderr.getvalue().strip())
                self.assertFalse(os.path.lexists(self.output))
                self.assert_clean()


if __name__ == "__main__":
    unittest.main()
