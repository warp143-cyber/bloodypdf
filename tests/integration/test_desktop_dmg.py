"""Private disk image checks. The hdiutil program is always simulated, never started."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "macos" / "dmg.py"
OLD, NEW = "a" * 40, "b" * 40
MACH_O = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0)
APP = "BloodyPDF.app"
DESKTOP = f"{APP}/Contents/MacOS/BloodyPDF"
CLI = f"{APP}/Contents/Helpers/bloodypdf"
INFO = f"{APP}/Contents/Info.plist"
LICENSE = f"{APP}/Contents/Resources/LICENSE"
ICON = f"{APP}/Contents/Resources/bloodypdf.icns"
PROVENANCE = f"{APP}/Contents/Resources/provenance.json"


def load_script():
    # Match a direct run, where the script's own directory is importable.
    spec = importlib.util.spec_from_file_location("bloodypdf_macos_dmg", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
        spec.loader.exec_module(module)
    return module


dmg = load_script()


class DesktopDmgTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private build"
        self.scratch = self.root / "scratch"
        self.scratch.mkdir(parents=True)
        # Keep all scratch files under root so that tree() exposes any leftovers.
        redirect = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        redirect.start()
        self.addCleanup(redirect.stop)
        self.binary = self.root / "built desktop"
        self.binary.write_bytes(MACH_O + b"candidate")
        self.cli = self.root / "built cli"
        self.cli.write_bytes(MACH_O + b"candidate cli")
        self.document = self.root / "photo A.pdf"
        self.document.write_bytes(b"kept")
        self.output = self.root / "BloodyPDF test.dmg"
        self.hooks, self.commands, self.staged, self.verified = {}, [], {}, None
        self.scratch_modes = []

    def tree(self, root=None):
        root = root or self.root
        found = {}
        for path in root.rglob("*"):
            if path.is_symlink():
                value = ("link", os.readlink(path))
            else:
                value = "directory" if path.is_dir() else path.read_bytes()
            found[path.relative_to(root).as_posix()] = value
        return found

    def simulate(self, command):
        """Return an exit status after acting like hdiutil create or verify."""
        verb, source = command[1], None
        if verb == "create":
            source = command[command.index("-srcfolder") + 1]
        images = [item for item in command[2:] if item.endswith(".dmg") and item != source]
        if len(images) != 1:
            return 1
        image = Path(images[0])
        if image.exists() != (verb == "verify"):
            return 1
        if verb == "create":
            self.scratch_modes = [p.stat().st_mode for p in self.scratch.iterdir()]
            self.staged = self.tree(Path(source))
            image.write_bytes(b"image " + self.staged[PROVENANCE])
        else:
            self.verified = image.read_bytes()
        return self.hooks[verb](image) or 0 if verb in self.hooks else 0

    def fake_run(self, command, **options):
        command = [os.fspath(item) for item in command]
        self.commands.append((command, options, os.path.lexists(self.output)))
        status = self.simulate(command)
        text = any(options.get(key) for key in ("text", "encoding", "universal_newlines"))
        message = "simulated output" if text else b"simulated output"
        if status and options.get("check"):
            raise subprocess.CalledProcessError(status, command, message, message)
        return subprocess.CompletedProcess(command, status, message, message)

    def run_main(self, **changes):
        values = {"binary": self.binary, "cli": self.cli, "revision": NEW}
        values.update({"output": self.output, **changes})
        arguments = [str(item) for key in values for item in (f"--{key}", values[key])]
        self.commands, self.staged, self.verified = [], {}, None
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(subprocess, "run", side_effect=self.fake_run):
            with contextlib.redirect_stdout(self.stdout):
                with contextlib.redirect_stderr(self.stderr):
                    return dmg.main(arguments)

    def assert_refused(self, expected, **changes):
        self.assertTrue(self.run_main(**changes))
        self.assertTrue(self.stderr.getvalue().strip())
        self.assertEqual(self.tree(), expected)

    def assert_published(self, before):
        self.assertIsNotNone(self.verified)
        self.assertEqual(self.tree(), {**before, self.output.name: self.verified})

    def test_import_runs_no_tool(self):
        with mock.patch.object(subprocess, "run") as run:
            load_script()
        run.assert_not_called()

    def test_build_returns_digest_of_verified_image(self):
        before = self.tree()
        with mock.patch.object(subprocess, "run", side_effect=self.fake_run):
            digest = dmg.build(self.binary, self.cli, NEW, self.output)
        self.assert_published(before)
        self.assertEqual(digest, hashlib.sha256(self.output.read_bytes()).hexdigest())

    def test_each_revision_holds_only_its_app_and_removal_keeps_documents(self):
        before = self.tree()
        for revision in (OLD, NEW):
            with self.subTest(revision=revision):
                self.binary.write_bytes(MACH_O + revision.encode())
                before[self.binary.name] = self.binary.read_bytes()
                status = self.run_main(revision=revision)
                self.assertEqual(status, 0, self.stderr.getvalue())
                self.assert_published(before)
                self.assertEqual({name.split("/")[0] for name in self.staged}, {APP})
                files = {name for name, data in self.staged.items() if data != "directory"}
                self.assertEqual(files, {DESKTOP, CLI, INFO, LICENSE, ICON, PROVENANCE})
                self.assertEqual(self.staged[DESKTOP], self.binary.read_bytes())
                self.assertEqual(self.staged[CLI], self.cli.read_bytes())
                provenance = json.loads(self.staged[PROVENANCE])
                self.assertEqual(provenance["revision"], revision)
                self.output.unlink()
                self.assertEqual(self.tree(), before)

    def test_commands_create_then_verify_before_publication(self):
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        digest = hashlib.sha256(self.output.read_bytes()).hexdigest()
        self.assertIn(digest, self.stdout.getvalue())
        self.assertEqual([item[0][1] for item in self.commands], ["create", "verify"])
        for command, options, occupied in self.commands:
            with self.subTest(command=command[1]):
                self.assertEqual(Path(command[0]), Path("/usr/bin/hdiutil"))
                self.assertFalse(options.get("shell"))
                self.assertTrue(options.get("capture_output") or options.get("stderr"))
                self.assertFalse(occupied, "output appeared before verification")
        create = self.commands[0][0]
        self.assertEqual(create[create.index("-format") + 1], "UDZO")
        self.assertEqual(create[create.index("-volname") + 1], "BloodyPDF")
        if os.name == "posix":
            self.assertFalse(any(mode & 0o077 for mode in self.scratch_modes))

    def test_invalid_input_runs_and_writes_nothing(self):
        cases = {
            "wrong suffix": {"output": self.root / "BloodyPDF.zip"},
            "short revision": {"revision": "abc123"},
            "uppercase revision": {"revision": "A" * 40},
            "missing binary": {"binary": self.root / "absent"},
            "missing cli": {"cli": self.root / "absent"},
            "document as cli": {"cli": self.document},
        }
        before = self.tree()
        for label, changes in cases.items():
            with self.subTest(label):
                self.assert_refused(before, **changes)
                self.assertEqual(self.commands, [])

    def occupy(self, kind):
        if kind == "file":
            self.output.write_bytes(b"mine")
        elif kind == "directory":
            self.output.mkdir()
        else:
            self.output.symlink_to(self.root / kind)

    def test_existing_or_racing_output_is_unchanged(self):
        kinds = ["file", "directory"]
        if os.name == "posix":
            kinds += [self.document.name, "absent"]  # Links, the last one dangling.
        for moment in ("before", "create", "verify"):
            for kind in kinds:
                with self.subTest(moment=moment, kind=kind):
                    clear = self.output.rmdir if kind == "directory" else self.output.unlink
                    self.occupy(kind)
                    expected = self.tree()
                    if moment != "before":
                        clear()
                        self.hooks = {moment: lambda _, kind=kind: self.occupy(kind)}
                    self.assert_refused(expected)
                    clear()

    def test_tool_failure_cleans_up_and_can_retry(self):
        missing = mock.Mock(side_effect=FileNotFoundError("hdiutil"))
        cases = {
            "create fails": {"create": lambda _: 1},
            "create writes no image": {"create": lambda image: image.unlink()},
            "create cannot start": {"create": missing},
            "verify fails": {"verify": lambda _: 1},
            "verify cannot start": {"verify": missing},
        }
        before = self.tree()
        for label, self.hooks in cases.items():
            with self.subTest(label):
                self.assert_refused(before)
        self.hooks = {"verify": mock.Mock(side_effect=KeyboardInterrupt)}
        with self.assertRaises(KeyboardInterrupt):
            self.run_main()
        self.assertEqual(self.tree(), before)
        self.hooks = {}
        self.assertEqual(self.run_main(), 0, self.stderr.getvalue())
        self.assert_published(before)


if __name__ == "__main__":
    unittest.main()
