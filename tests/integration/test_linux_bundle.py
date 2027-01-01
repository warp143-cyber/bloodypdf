"""Debian staging checks. Synthetic binaries are staged and hashed, never executed."""

import configparser
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_linux_codecs import EXPORTS, runtime

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_linux_bundle", ROOT / "packaging" / "desktop" / "linux" / "bundle.py"
)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)

OLD, NEW = "a" * 40, "b" * 40
EXECUTABLE = "usr/bin/bloodypdf-desktop"
CLI = "usr/bin/bloodypdf"
PDFIUM = "usr/lib/bloodypdf-desktop/libpdfium.so"
NOTICES = "usr/share/doc/bloodypdf-desktop/THIRD_PARTY_NOTICES.txt"
DESKTOP = "usr/share/applications/org.bloodypdf.desktop.desktop"
LICENSE = "usr/share/doc/bloodypdf-desktop/copyright"
METADATA = "usr/share/doc/bloodypdf-desktop/metadata.json"
ICONS = {
    f"usr/share/icons/hicolor/{size}x{size}/apps/bloodypdf-desktop.png": size
    for size in (64, 128, 256, 512)
}
MODES = {
    **dict.fromkeys(ICONS, 0o644),
    "DEBIAN/control": 0o644,
    EXECUTABLE: 0o755,
    CLI: 0o755,
    PDFIUM: 0o644,
    NOTICES: 0o644,
    DESKTOP: 0o644,
    LICENSE: 0o644,
    METADATA: 0o644,
}


def elf(kind=3, machine=62, bits=2, order=1):
    """Return a minimal ELF header prefix. Defaults describe an x86_64 PIE."""
    identity = b"\x7fELF" + bytes([bits, order]) + bytes(10)
    return identity + kind.to_bytes(2, "little") + machine.to_bytes(2, "little")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_paths(staging):
    """Return the installed paths a staged tree owns, without its control files."""
    names = (path.relative_to(staging) for path in staging.rglob("*") if path.is_file())
    return {name for name in names if name.parts[0] != "DEBIAN"}


def unpack(staging, prefix):
    """Copy package files over a synthetic root, as an install or upgrade would."""
    for name in package_paths(staging):
        (prefix / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staging / name, prefix / name)


@unittest.skipUnless(os.name == "posix", "Debian staging needs POSIX file modes")
class LinuxBundleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.output = self.root / "staging area"
        self.binary = self.write("desktop", elf() + b"candidate\0libpdfium.so\0")
        self.cli = self.write("cli", elf() + b"candidate cli")
        self.pdfium = self.write("libpdfium.so", runtime())
        self.notices = self.write("notices", "PDFium notices ©\n".encode())

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def stage(self, binary=None, cli=None, revision=NEW, output=None, digest=None):
        arguments = ["--binary", binary or self.binary, "--cli", cli or self.cli]
        arguments += ["--pdfium", self.pdfium, "--notices", self.notices]
        arguments += ["--pdfium-sha256", digest if digest is not None else sha256(self.pdfium)]
        arguments += ["--revision", revision, "--output", output or self.output]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout):
            with contextlib.redirect_stderr(self.stderr):
                return bundle.main([str(item) for item in arguments])

    def assert_staged(self, **arguments):
        self.assertEqual(self.stage(**arguments), 0, self.stderr.getvalue())

    def assert_refused(self, **arguments):
        self.assertEqual(self.stage(**arguments), 1)
        self.assertTrue(self.stderr.getvalue().startswith("bundle: "))
        self.assertEqual(self.stdout.getvalue(), "")

    def test_layout_and_modes_ignore_umask(self):
        for umask in (0o077, 0o002):
            with self.subTest(umask=oct(umask)):
                output = self.root / f"staging-{umask}"
                previous = os.umask(umask)
                try:
                    self.assert_staged(output=output)
                finally:
                    os.umask(previous)
                files = {}
                for path in [output, *output.rglob("*")]:
                    self.assertFalse(path.is_symlink())
                    mode = path.stat().st_mode & 0o7777
                    if path.is_dir():
                        self.assertEqual(mode, 0o755, path)
                    else:
                        files[path.relative_to(output).as_posix()] = mode
                self.assertEqual(files, MODES)
                self.assertEqual(
                    (output / EXECUTABLE).read_bytes(), self.binary.read_bytes()
                )
                self.assertEqual((output / CLI).read_bytes(), self.cli.read_bytes())
                self.assertEqual((output / PDFIUM).read_bytes(), self.pdfium.read_bytes())
                self.assertEqual((output / NOTICES).read_bytes(), self.notices.read_bytes())
                self.assertEqual(
                    (output / LICENSE).read_bytes(), (ROOT / "LICENSE").read_bytes()
                )
                for name, size in ICONS.items():
                    header = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + size.to_bytes(4, "big") * 2
                    self.assertEqual((output / name).read_bytes()[:24], header, name)

    def test_control_describes_the_desktop_and_cli(self):
        self.assert_staged()
        text = (self.output / "DEBIAN/control").read_text()
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\n\n", text)
        fields = dict(
            line.split(": ", 1) for line in text.splitlines() if not line.startswith(" ")
        )
        self.assertEqual(fields["Package"], "bloodypdf-desktop")
        self.assertEqual(fields["Version"], "0.3.1")
        self.assertEqual(fields["Architecture"], "amd64")
        self.assertIn("BloodyPDF desktop and command-line PDF tools", fields["Description"])
        self.assertIn("Maintainer", fields)
        depends = fields["Depends"].split(", ")
        self.assertIn("libgtk-3-0t64 | libgtk-3-0", depends)
        self.assertIn("libgcc-s1", depends)

    def test_desktop_entry_launches_without_associations(self):
        self.assert_staged()
        parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        parser.optionxform = str
        parser.read_string((self.output / DESKTOP).read_text())
        self.assertEqual(parser.sections(), ["Desktop Entry"])
        entry = parser["Desktop Entry"]
        self.assertEqual(entry["Type"], "Application")
        self.assertEqual(entry["Name"], "BloodyPDF")
        self.assertEqual(entry["Name[en]"], "BloodyPDF")
        # No %f or %u field code: the application does not accept files or URLs here.
        self.assertEqual(entry["Exec"], "bloodypdf-desktop")
        self.assertNotIn("MimeType", entry)
        self.assertEqual(entry["Icon"], "bloodypdf-desktop")
        # The window class GTK takes from the program name.
        self.assertEqual(entry["StartupWMClass"], "bloodypdf-desktop")

    def test_identity_follows_each_candidate(self):
        previous = self.write("previous", elf(kind=2) + b"previous\0libpdfium.so\0")
        previous_cli = self.write("previous cli", elf(kind=2) + b"previous cli")
        digests = set()
        candidates = ((previous, previous_cli, OLD), (self.binary, self.cli, NEW))
        for binary, cli, revision in candidates:
            output = self.root / revision
            self.assert_staged(binary=binary, cli=cli, revision=revision, output=output)
            digest, cli_digest = sha256(output / EXECUTABLE), sha256(output / CLI)
            self.assertEqual((digest, cli_digest), (sha256(binary), sha256(cli)))
            self.assertEqual(
                self.stdout.getvalue(), f"{digest}  {EXECUTABLE}\n{cli_digest}  {CLI}\n"
            )
            expected = {"executable": EXECUTABLE, "revision": revision, "sha256": digest}
            expected.update(target="linux-x64", version="0.3.1")
            expected["cli"] = {"executable": CLI, "sha256": cli_digest}
            expected["pdfium"] = {"path": PDFIUM, "sha256": sha256(self.pdfium)}
            expected["notices"] = {"path": NOTICES, "sha256": sha256(self.notices)}
            self.assertEqual(json.loads((output / METADATA).read_text()), expected)
            digests |= {digest, cli_digest}
        self.assertEqual(len(digests), 4)

    def test_upgrade_replaces_both_and_removal_keeps_documents(self):
        """Model unpack and removal by file list. This does not exercise dpkg itself."""
        old, new = self.root / "old", self.root / "new"
        previous = self.write("previous", elf() + b"previous\0libpdfium.so\0")
        previous_cli = self.write("previous cli", elf() + b"previous cli")
        self.assert_staged(binary=previous, cli=previous_cli, revision=OLD, output=old)
        # Model the earlier package layout, before the runtime was bundled.
        metadata = json.loads((old / METADATA).read_text())
        for key, name in (("pdfium", PDFIUM), ("notices", NOTICES)):
            del metadata[key]
            (old / name).unlink()
        (old / METADATA).write_text(json.dumps(metadata))
        self.assert_staged(output=new)
        prefix = self.root / "installed"
        kept = {}
        for name in ("home/user/upload copy.pdf", "home/user/bloodypdf", "usr/bin/other"):
            path = prefix / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            kept[path] = sha256(path)

        for staging, binary, cli, revision in (
            (old, previous, previous_cli, OLD),
            (new, self.binary, self.cli, NEW),
        ):
            unpack(staging, prefix)
            metadata = json.loads((prefix / METADATA).read_text())
            self.assertEqual(metadata["revision"], revision)
            for name in (PDFIUM, NOTICES):
                self.assertEqual((prefix / name).exists(), revision == NEW)
            for source, record in ((binary, metadata), (cli, metadata["cli"])):
                installed = prefix / record["executable"]
                self.assertEqual(sha256(installed), sha256(source))
                self.assertEqual(sha256(installed), record["sha256"])
                self.assertTrue(os.access(installed, os.X_OK))

        self.assertEqual(package_paths(old) | {Path(PDFIUM), Path(NOTICES)}, package_paths(new))
        for name in package_paths(new):
            (prefix / name).unlink()
        remaining = {path: sha256(path) for path in prefix.rglob("*") if path.is_file()}
        self.assertEqual(remaining, kept)

    def test_cli_and_runtime_arguments_are_required(self):
        arguments = ["--binary", self.binary, "--revision", NEW, "--output", self.output]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            bundle.main([str(item) for item in arguments])
        self.assertEqual(raised.exception.code, 2)
        for flag in ("--cli", "--pdfium", "--pdfium-sha256", "--notices"):
            self.assertIn(flag, stderr.getvalue().splitlines()[-1])
        self.assertFalse(self.output.exists())

    def test_bad_runtime_digest_writes_nothing(self):
        for value in ("", "F" * 63, "g" * 64, "0" * 64, sha256(self.pdfium) + "\n"):
            with self.subTest(value=value):
                self.assert_refused(digest=value)
                self.assertFalse(self.output.exists())
        self.assert_staged(digest=sha256(self.pdfium).upper())

    def test_wrong_runtime_with_matching_digest_writes_nothing(self):
        self.assert_refused(binary=self.pdfium)
        self.assert_refused(cli=self.pdfium)
        valid = runtime()
        cases = {
            "short": elf(),
            "wrong arch": elf(machine=183) + valid[20:],
            "executable": elf(kind=2) + valid[20:],
            "PIE": runtime(entry=0x400000),
            "undefined symbols": runtime(index=0),
            "truncated": valid[:-1],
            "extra dependency": runtime(("libc.so.6", "libother.so.1")),
            "decoy": valid.replace(b"FPDF_InitLibrary", b"FPDF_StubLibrary") + b"FPDF_InitLibrary\0",
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.pdfium.write_bytes(data)
                self.assert_refused()
                self.assertFalse(self.output.exists())

    def test_missing_adapter_export_writes_nothing(self):
        self.assertIn(b"FPDF_FFLDraw", EXPORTS)
        for name in EXPORTS:
            with self.subTest(export=name):
                self.pdfium.write_bytes(runtime(omit=name))
                self.assert_refused()
                self.assertIn(name.decode(), self.stderr.getvalue())
                self.assertFalse(self.output.exists())

    def test_invalid_notices_write_nothing(self):
        for text in (b"", b" \n", b"unrelated", b"PDFium\0", b"PDFium\xff"):
            with self.subTest(text=text):
                self.notices.write_bytes(text)
                self.assert_refused()
                self.assertFalse(self.output.exists())

    def test_desktop_passed_as_cli_writes_nothing(self):
        duplicate = self.write("duplicate", self.binary.read_bytes())
        for cli in (self.binary, duplicate):
            with self.subTest(cli=cli.name):
                self.assert_refused(cli=cli)
                self.assertIn("same executable", self.stderr.getvalue())
                self.assertFalse(self.output.exists())

    def test_invalid_executable_writes_nothing(self):
        cases = {
            "empty": b"",
            "truncated": elf()[:17],
            "script": b"#!/bin/sh\nexit 0\n",
            "arm64": elf(machine=183),
            "32-bit": elf(bits=1),
            "big endian": elf(order=2),
            "object file": elf(kind=1),
            "macOS": b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01" + bytes(16),
        }
        paths = {label: self.write(label, data) for label, data in cases.items()}
        paths.update(missing=self.root / "absent", directory=self.root)
        for role in ("binary", "cli"):
            for label, path in paths.items():
                with self.subTest(label, role=role):
                    self.assert_refused(**{role: path})
                    self.assertIn(f"bundle: {role} is not a", self.stderr.getvalue())
                    self.assertFalse(self.output.exists())

    def test_invalid_revision_writes_nothing(self):
        for revision in ("abc123", "A" * 40, "a" * 41, "../" + "a" * 37, NEW + "\n"):
            with self.subTest(revision=revision):
                self.assert_refused(revision=revision)
                self.assertFalse(self.output.exists())

    def test_occupied_output_is_unchanged(self):
        directory = self.root / "occupied"
        directory.mkdir()
        document = directory / "photo A.pdf"
        document.write_bytes(b"kept")
        empty = self.root / "empty"
        empty.mkdir()
        file = self.write("file", b"existing")
        link = self.root / "link"
        link.symlink_to(self.root / "nowhere")
        for output in (directory, empty, file, link):
            with self.subTest(output=output.name):
                self.assert_refused(output=output)
        self.assertEqual(list(directory.iterdir()), [document])
        self.assertEqual(document.read_bytes(), b"kept")
        self.assertEqual(list(empty.iterdir()), [])
        self.assertEqual(file.read_bytes(), b"existing")
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.root / "nowhere").exists())

    def test_missing_parent_is_not_created(self):
        self.assert_refused(output=self.root / "absent" / "staging")
        self.assertFalse((self.root / "absent").exists())

    def test_failed_write_removes_tree_and_can_retry(self):
        before = set(self.root.iterdir())
        effects = [None, None, OSError("disk full")]
        with mock.patch.object(bundle.archive.os, "fsync", side_effect=effects) as fsync:
            self.assert_refused()
        self.assertEqual(fsync.call_count, 3)
        self.assertIn("disk full", self.stderr.getvalue())
        self.assertEqual(set(self.root.iterdir()), before)
        self.assert_staged()

    def test_interruption_removes_tree(self):
        with mock.patch.object(bundle.archive.os, "fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.stage()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
