"""Upgrade and remove real desktop bundles in a scratch folder (A70, A73, A74, A103, A104).

This copies files. It does not run a system installer or open the desktop window.
Opt in with two absolute, already extracted, unmodified bundle folders for this system
(the .app, the folder holding usr/ from the .deb, or the unzipped Windows folder):
    BLOODYPDF_DESKTOP_PREVIOUS, BLOODYPDF_PREVIOUS_REVISION
    BLOODYPDF_DESKTOP_CANDIDATE, BLOODYPDF_CANDIDATE_REVISION
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path, PurePosixPath

import pymupdf

import test_archive as support
from test_manifest import JOB, hashes
from test_submission import submission, unique_object

FOLDERS = ("BLOODYPDF_DESKTOP_PREVIOUS", "BLOODYPDF_DESKTOP_CANDIDATE")
REVISIONS = ("BLOODYPDF_PREVIOUS_REVISION", "BLOODYPDF_CANDIDATE_REVISION")
LINUX_DOC = "usr/share/doc/bloodypdf-desktop"
LINUX_RUNTIME = {
    "pdfium": "usr/lib/bloodypdf-desktop/libpdfium.so",
    "notices": f"{LINUX_DOC}/THIRD_PARTY_NOTICES.txt",
}
# Desktop, CLI, metadata, then every other packaged file. Paths never come from metadata.
LAYOUTS = {
    "macos-arm64": (
        "Contents/MacOS/BloodyPDF",
        "Contents/Helpers/bloodypdf",
        "Contents/Resources/provenance.json",
        "Contents/Info.plist",
        "Contents/Resources/LICENSE",
        "Contents/Resources/bloodypdf.icns",
    ),
    "linux-x64": (
        "usr/bin/bloodypdf-desktop",
        "usr/bin/bloodypdf",
        f"{LINUX_DOC}/{support.archive.METADATA_NAME}",
        f"{LINUX_DOC}/copyright",
        *LINUX_RUNTIME.values(),
        "usr/share/applications/org.bloodypdf.desktop.desktop",
        *(
            f"usr/share/icons/hicolor/{size}x{size}/apps/bloodypdf-desktop.png"
            for size in (64, 128, 256, 512)
        ),
    ),
    "windows-x64": (
        "BloodyPDF.exe",
        "bin/bloodypdf.exe",
        "provenance.json",
        "pdfium.dll",
        support.archive.LICENSE_NAME,
        "THIRD_PARTY_NOTICES.txt",
    ),
}
OUTPUT = "upload copy.pdf"


def digests(tree):
    return {name: support.sha256(data) for name, data in tree.items()}


def package_directories(names):
    parents = {str(path) for name in names for path in PurePosixPath(name).parents}
    return parents - {"."}


@unittest.skipUnless(
    any(os.environ.get(name) for name in FOLDERS), f"needs {' and '.join(FOLDERS)}"
)
class DesktopInstallTest(unittest.TestCase):
    def setUp(self):
        self.assertIn(support.HOST, LAYOUTS, "no desktop bundle exists for this system")
        self.names = LAYOUTS[support.HOST]
        self.desktop, self.cli, self.metadata = self.names[:3]
        self.directories = package_directories(self.names)

        for name in (*FOLDERS, *REVISIONS):
            self.assertTrue(os.environ.get(name), f"{name} is required")
        self.sources = [Path(os.environ[name]) for name in FOLDERS]
        self.revisions = [os.environ[name] for name in REVISIONS]
        for revision in self.revisions:
            self.assertRegex(revision, rf"\A(?:{support.archive.REVISION.pattern})\Z")
        self.assertNotEqual(*self.revisions)

        temporary = tempfile.TemporaryDirectory(prefix="bloodypdf-desktop-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        for source in self.sources:
            self.assertTrue(source.is_absolute(), source)
            self.assertFalse(root.is_relative_to(source.resolve()), "scratch is in a bundle")
        self.prefix = root / "installed" / "BloodyPDF.app"
        self.documents = root / "Dépôt 東京"
        self.scratch = root / "scratch"
        self.empty_path = root / "empty"
        for folder in (self.prefix.parent, self.documents, self.scratch, self.empty_path):
            folder.mkdir()

    def read_tree(self, folder, *, previous=False):
        """Return the bytes of each known file. Refuse links and unknown entries."""
        self.assertFalse(folder.is_symlink(), folder)
        root = folder.resolve(strict=True)
        tree, directories = {}, set()

        def stop(error):
            raise error

        for parent, folders, files in os.walk(root, onerror=stop):
            for entry in (*folders, *files):
                path = Path(parent, entry)
                name = path.relative_to(root).as_posix()
                self.assertIn(name, self.directories | set(self.names), "unknown entry")
                # Also refuses Windows junctions, before the walk enters them.
                self.assertEqual(path, path.resolve(), "links are not allowed")
                if entry in folders:
                    directories.add(name)
                    continue
                self.assertTrue(path.is_file(), f"{name} is not a regular file")
                if os.name != "nt" and name in (self.desktop, self.cli):
                    self.assertTrue(path.stat().st_mode & 0o100, f"{name} cannot run")
                tree[name] = path.read_bytes()
        names = set(self.names)
        if (
            previous
            and support.HOST == "linux-x64"
            and tree.keys().isdisjoint(LINUX_RUNTIME.values())
        ):
            # Only the previous release may predate the bundled runtime and notices.
            names.difference_update(LINUX_RUNTIME.values())
        self.assertEqual(names, set(tree))
        self.assertEqual(package_directories(names), directories)
        return tree

    def assert_identity(self, tree, revision):
        value = json.loads(tree[self.metadata], object_pairs_hook=unique_object)
        actual = digests(tree)
        self.assertEqual(support.HOST, value["target"])
        self.assertEqual(revision, value["revision"])
        self.assertEqual(self.desktop, value["executable"])
        if support.HOST == "windows-x64":
            del actual[self.metadata]
            self.assertEqual(actual, value["files"])
        else:
            self.assertEqual(actual[self.desktop], value["sha256"])
            expected = {"executable": self.cli, "sha256": actual[self.cli]}
            self.assertEqual(expected, value["cli"])
            if support.HOST == "linux-x64":
                for key, path in LINUX_RUNTIME.items():
                    if path in actual:
                        self.assertEqual({"path": path, "sha256": actual[path]}, value[key])
                    else:
                        self.assertNotIn(key, value)

    def install(self, tree):
        """Replace each file whole, so an upgrade never edits an old program in place."""
        for name, data in tree.items():
            path = self.prefix / name
            path.parent.mkdir(parents=True, exist_ok=True)
            staged = path.with_name(f"{path.name}.new")
            with open(staged, "xb") as stream:
                stream.write(data)
            staged.chmod(0o755 if name in (self.desktop, self.cli) else 0o644)
            os.replace(staged, path)

    def remove(self):
        """Remove only packaged names. rmdir fails if anything else was left behind."""
        for name in self.names:
            (self.prefix / name).unlink()
        for name in sorted(self.directories, key=len, reverse=True):
            (self.prefix / name).rmdir()
        self.prefix.rmdir()

    def run_mixed_job(self):
        environment = {"PATH": str(self.empty_path)}
        for name in ("HOME", "USERPROFILE", "TMPDIR", "TMP", "TEMP"):
            environment[name] = str(self.scratch)
        if os.name == "nt":  # Windows needs this to load system libraries.
            environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        command = [str(self.prefix / self.cli), *JOB, "--target", "2MB"]
        result = subprocess.run(
            [*command, "--output", OUTPUT, "--json"], cwd=self.documents, env=environment,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout, object_pairs_hook=unique_object)

    def assert_submission(self, report):
        saved = self.documents / OUTPUT
        self.assertEqual("saved", report["outcome"])
        self.assertEqual(saved, (self.documents / report["path"]).resolve())
        self.assertEqual((5, 2_000_000), (report["page_count"], report["limit_bytes"]))
        self.assertEqual(saved.stat().st_size, report["actual_bytes"])
        self.assertLessEqual(report["actual_bytes"], report["limit_bytes"])
        with pymupdf.open(saved) as document:
            self.assertEqual(5, document.page_count)
            for index, label in ((1, "S2"), (3, "S5")):
                self.assertRegex(document[index].get_text(), rf"\b{label}\b")
            for index in (0, 2, 4):
                self.assertTrue(document[index].get_image_info(), f"page {index + 1}")

    def test_a70_a73_a74_a103_a104_upgrade_run_then_remove(self):
        previous = self.read_tree(self.sources[0], previous=True)
        candidate = self.read_tree(self.sources[1])
        trees = (previous, candidate)
        for tree, revision in zip(trees, self.revisions, strict=True):
            self.assert_identity(tree, revision)
        self.assertNotEqual(digests(previous)[self.desktop], digests(candidate)[self.desktop])
        submission.generate(self.documents)
        originals = hashes(self.documents)

        for tree, revision in zip(trees, self.revisions, strict=True):
            self.install(tree)
            installed = self.read_tree(self.prefix, previous=tree is previous)
            self.assertEqual(digests(tree), digests(installed))
            self.assert_identity(installed, revision)
        self.assertEqual(originals, hashes(self.documents))

        self.assert_submission(self.run_mixed_job())
        self.assertEqual(digests(candidate), digests(self.read_tree(self.prefix)))
        documents = hashes(self.documents)
        self.assertEqual(originals, {k: v for k, v in documents.items() if k != OUTPUT})

        self.remove()
        self.assertEqual([], list(self.prefix.parent.iterdir()), "package files remain")
        self.assertEqual(documents, hashes(self.documents))
        for source, tree in zip(self.sources, trees, strict=True):
            unchanged = self.read_tree(source, previous=tree is previous)
            self.assertEqual(digests(tree), digests(unchanged))
