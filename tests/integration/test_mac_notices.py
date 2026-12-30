"""Decoder notice checks for private photo disk images, with Apple tools stubbed."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "macos" / "dmg.py"
REVISION = "d" * 40
APP = "BloodyPDF.app/"
DESKTOP = "Contents/MacOS/BloodyPDF"
NOTICES = "Contents/Resources/THIRD_PARTY_NOTICES.txt"
PROVENANCE = "Contents/Resources/provenance.json"
SEAL = "Contents/_CodeSignature/CodeResources"
CODESIGN, HDIUTIL = "/usr/bin/codesign", "/usr/bin/hdiutil"
IMAGE = b"stub disk image"
# Mixed case, CRLF, non-ASCII text and outer blanks expose any rewriting of the input.
NOTICE = "\r\n  LibHEIF © Example\r\n\tLIBWEBP notice\n\nno final newline  ".encode()


def load_script():
    spec = importlib.util.spec_from_file_location("bloodypdf_macos_notices_dmg", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contents(root):
    """Return the bytes of every file below root, by relative POSIX path."""
    files = (path for path in root.rglob("*") if path.is_file())
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in files}


@unittest.skipUnless(os.name == "posix", "needs POSIX links and pipes")
class MacNoticesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.inputs, self.scratch = self.root / "inputs", self.root / "scratch"
        self.inputs.mkdir()
        self.scratch.mkdir()
        self.output = self.root / "notices.dmg"
        self.binary, self.cli = self.inputs / "desktop", self.inputs / "cli"
        self.libraries = [
            self.inputs / name for name in ("libheif.1.dylib", "libwebpdecoder.3.dylib")
        ]
        for path in (self.binary, self.cli, *self.libraries):
            path.write_bytes(f"stub {path.name}".encode())
        self.notices = self.inputs / "notices.txt"
        self.notices.write_bytes(NOTICE)
        self.before = contents(self.inputs)
        self.commands, self.presign, self.volume = [], None, None
        self.tamper = lambda app: None
        self.dmg = load_script()
        self.real_load = self.dmg.load
        for target, name, value in (
            (tempfile, "tempdir", str(self.scratch)),
            (subprocess, "run", self.fake_run),
            (self.dmg, "load", self.fake_load),
            (self.dmg.bundle, "build", self.fake_lean_build),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fake_load(self, name, path):
        """Replace only the photo bundler, which needs Apple's Mach-O tools."""
        if Path(path).name == "photos.py":
            return types.SimpleNamespace(build=self.fake_photo_build)
        return self.real_load(name, path)

    def fake_lean_build(self, binary, cli, revision, output):
        data = binary.read_bytes()
        files = self.dmg.bundle.bundle_files(data, cli.read_bytes(), revision)
        self.dmg.bundle.publish(files, output)
        return hashlib.sha256(data).hexdigest()

    def fake_photo_build(self, binary, cli, revision, output, libraries):
        digest = self.fake_lean_build(binary, cli, revision, output)
        (output / "Contents/Frameworks").mkdir()
        recorded = []
        for library in libraries:
            name, data = f"Contents/Frameworks/{library.name}", library.read_bytes()
            (output / name).write_bytes(data)
            recorded.append({"path": name, "sha256": hashlib.sha256(data).hexdigest()})
        provenance = json.loads((output / PROVENANCE).read_bytes())
        provenance["libraries"] = recorded
        (output / PROVENANCE).write_text(json.dumps(provenance), encoding="utf-8")
        return digest

    def fake_run(self, command, **_options):
        """Imitate the file changes of codesign and hdiutil, and refuse other tools."""
        self.commands.append(command)
        if command[0] == CODESIGN and "--sign" in command:
            app = Path(command[-1])
            self.presign = contents(app)
            with open(app / DESKTOP, "ab") as stream:
                stream.write(b" signed")
            (app / SEAL).parent.mkdir()
            (app / SEAL).write_bytes(b"stub seal")
            self.tamper(app)
        elif command[0] == HDIUTIL and command[1] == "create":
            self.volume = contents(Path(command[command.index("-srcfolder") + 1]))
            Path(command[-1]).write_bytes(IMAGE)
        elif command[0] not in (CODESIGN, HDIUTIL) or "verify" not in command[1]:
            raise AssertionError(f"unexpected tool: {command}")
        return subprocess.CompletedProcess(command, 0, "", "")

    def run_main(self, libraries, notices=None):
        arguments = ["--binary", self.binary, "--cli", self.cli, "--revision", REVISION]
        arguments += ["--output", self.output]
        for library in libraries:
            arguments += ["--library", library]
        if notices is not None:
            arguments += ["--notices", notices]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            return self.dmg.main([str(item) for item in arguments])

    def assert_clean(self):
        self.assertEqual(contents(self.inputs), self.before)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def assert_refused(self, libraries, notices):
        """Require a reported error before any tool runs, with nothing published."""
        self.commands.clear()
        self.assertEqual(self.run_main(libraries, notices), 1)
        self.assertRegex(self.stderr.getvalue(), r"\Admg: \S")
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertEqual(self.commands, [])
        self.assertFalse(os.path.lexists(self.output))
        self.assert_clean()

    def test_notices_are_exact_sealed_and_in_the_receipt(self):
        self.assertEqual(self.run_main(self.libraries, self.notices), 0, self.stderr.getvalue())
        digest = hashlib.sha256(IMAGE).hexdigest()
        self.assertEqual(self.stdout.getvalue(), f"{digest}  {self.output.name}\n")
        self.assertEqual(self.output.read_bytes(), IMAGE)
        self.assertEqual(self.presign.get(NOTICES), NOTICE)
        self.assertEqual(self.volume[APP + NOTICES], NOTICE)
        receipt = json.loads(self.volume.pop("receipt.json"))
        files = {
            name.removeprefix(APP): hashlib.sha256(data).hexdigest()
            for name, data in self.volume.items()
        }
        self.assertIn(SEAL, files)
        self.assertEqual(files[NOTICES], hashlib.sha256(NOTICE).hexdigest())
        expected = {"files": files, "revision": REVISION, "signing": "ad-hoc"}
        self.assertEqual(receipt, expected)
        self.assert_clean()

    def test_notices_change_nothing_else_in_the_app(self):
        volumes = []
        for name, extra in (("plain.dmg", ()), ("noticed.dmg", (self.notices,))):
            output = self.root / name
            digest = self.dmg.build(
                self.binary, self.cli, REVISION, output, self.libraries, *extra
            )
            self.assertEqual(digest, hashlib.sha256(output.read_bytes()).hexdigest())
            self.volume.pop("receipt.json")
            volumes.append(self.volume)
        plain, noticed = volumes
        self.assertEqual(noticed.pop(APP + NOTICES), NOTICE)
        self.assertEqual(noticed, plain)
        self.assert_clean()

    def test_lean_build_works_without_notices(self):
        self.assertEqual(self.run_main([]), 0, self.stderr.getvalue())
        self.assertNotIn(APP + NOTICES, self.volume)
        self.assertNotIn("receipt.json", self.volume)
        self.assertFalse([command for command in self.commands if command[0] == CODESIGN])
        self.assert_clean()

    def test_notices_without_libraries_are_refused(self):
        self.assert_refused([], self.notices)
        for libraries in (None, []):
            with self.subTest(libraries=libraries), self.assertRaises(ValueError):
                self.dmg.build(
                    self.binary,
                    self.cli,
                    REVISION,
                    self.output,
                    libraries=libraries,
                    notices=self.notices,
                )
            self.assertEqual(self.commands, [])
            self.assertFalse(os.path.lexists(self.output))
            self.assert_clean()

    def test_invalid_notice_text_is_refused(self):
        cases = {
            "empty": b"",
            "blank": b" \t\r\n",
            "NUL": NOTICE + b"\0",
            "not UTF-8": NOTICE + b"\xff",
            "libheif missing": b"libwebp notice\n",
            "libwebp missing": b"libheif notice\n",
        }
        path = self.root / "invalid.txt"
        for label, data in cases.items():
            with self.subTest(label):
                path.write_bytes(data)
                self.assert_refused(self.libraries, path)
                self.assertEqual(path.read_bytes(), data)

    def test_invalid_notice_paths_are_refused(self):
        missing = self.root / "missing.txt"
        link, dangling = self.root / "link.txt", self.root / "dangling.txt"
        link.symlink_to(self.notices)
        dangling.symlink_to(missing)
        cases = {
            "missing": missing,
            "directory": self.inputs,
            "symlink to valid notices": link,
            "dangling symlink": dangling,
        }
        for label, path in cases.items():
            with self.subTest(label):
                self.assert_refused(self.libraries, path)

    def test_notice_pipe_is_refused(self):
        pipe = self.root / "pipe.txt"
        os.mkfifo(pipe)

        def feed():
            with contextlib.suppress(BrokenPipeError):
                pipe.write_bytes(NOTICE)

        # Valid text waits in the pipe, so wrongly reading it fails instead of hanging.
        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
        try:
            self.assert_refused(self.libraries, pipe)
        finally:
            writer.join(0.2)
            if writer.is_alive():
                pipe.read_bytes()
                writer.join(5)

    def test_signing_must_not_touch_notices(self):
        cases = {
            "changed": lambda app: (app / NOTICES).write_bytes(NOTICE + b"\n"),
            "removed": lambda app: (app / NOTICES).unlink(),
        }
        for label, tamper in cases.items():
            with self.subTest(label):
                self.tamper = tamper
                self.assertEqual(self.run_main(self.libraries, self.notices), 1)
                self.assertIn(f"signing {label} {NOTICES}", self.stderr.getvalue())
                self.assertIsNone(self.volume)
                self.assertFalse(os.path.lexists(self.output))
                self.assert_clean()


if __name__ == "__main__":
    unittest.main()
