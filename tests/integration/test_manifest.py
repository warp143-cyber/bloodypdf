"""Run real jobs with the packaged CLI, then remove it and compare document hashes."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

from test_submission import submission
import test_archive as support

INPUTS = ("photo A.jpg", "statement.pdf", "B.png", "C.jpg")
JOB = ["prepare", "photo A.jpg", "--pages", "2", "statement.pdf", "B.png"]
JOB += ["--pages", "5", "statement.pdf", "C.jpg"]


def hashes(directory):
    return {
        str(path.relative_to(directory)): support.sha256(path.read_bytes())
        for path in directory.rglob("*")
        if path.is_file()
    }


@unittest.skipUnless(
    support.OUT and support.HOST,
    "needs BLOODYPDF_OUT on macOS arm64, Linux x64 or arm64, or Windows x64",
)
class InstalledPackageTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.folder = root / "Dépôt 東京"
        self.folder.mkdir()
        submission.generate(self.folder)
        self.originals = hashes(self.folder)
        self.assertLessEqual(set(INPUTS), set(self.originals))

        name = support.archive.EXECUTABLES[support.HOST]
        built = Path(support.OUT).resolve() / "cli" / name
        suffix = ".tar.gz" if support.HOST.startswith("linux-") else ".zip"
        package = root / f"package{suffix}"
        digest = support.archive.build(built, support.NEW, support.HOST, package)
        self.assertEqual(digest, support.sha256(package.read_bytes()))
        self.owned = support.install(package, self.folder)
        self.executable = self.folder / name

    def run_cli(self, *arguments):
        environment = {"HOME": str(self.folder), "PATH": ""}
        if os.name == "nt":  # Windows needs this to load system libraries.
            environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        return subprocess.run(
            [str(self.executable), *arguments],
            cwd=self.folder,
            env=environment,
            capture_output=True,
            timeout=60,
        )

    def assert_saved(self, result, name, pages):
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["outcome"], "saved")
        data = (self.folder / name).read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertEqual(len(data), report["actual_bytes"])
        self.assertEqual(pages, report["page_count"])
        return len(data)

    def test_a01_mixed_selections_keep_order_and_repeats(self):
        before = hashes(self.folder)
        selections = ["--pages", "2,1,2", "a.pdf", "--pages", "1", "b.pdf"]
        result = self.run_cli("prepare", *selections, "--output", "repeated.pdf", "--json")
        self.assert_saved(result, "repeated.pdf", 4)
        with pymupdf.open(self.folder / "repeated.pdf") as document:
            labels = [page.get_text().split() for page in document]
        self.assertEqual([["BETA"], ["ALPHA"], ["BETA"], ["GAMMA"]], labels)

        after = hashes(self.folder)
        del after["repeated.pdf"]
        self.assertEqual(before, after)

    def test_jobs_then_removal_keep_documents(self):
        output = ["--output", "upload copy.pdf", "--json"]
        saved = self.run_cli(*JOB, "--target", "2MB", *output)
        self.assertLessEqual(self.assert_saved(saved, "upload copy.pdf", 5), 2_000_000)

        before = hashes(self.folder)
        missed = self.run_cli(*JOB, "--target", "1KB", "--output", "missed.pdf", "--json")
        self.assertEqual(missed.returncode, 2, missed.stderr)
        self.assertEqual(json.loads(missed.stdout)["outcome"], "limit_missed")
        self.assertEqual(hashes(self.folder), before)

        repeated = ["prepare", "--pages", "2,1,2", "statement.pdf"]
        merged = self.run_cli(*repeated, "--output", "merged.pdf", "--json")
        self.assert_saved(merged, "merged.pdf", 3)
        split = self.run_cli("split", "merged.pdf", "--before", "3", "--output-dir", "parts")
        self.assertEqual(split.returncode, 0, split.stderr)
        self.assertEqual(len(list((self.folder / "parts").iterdir())), 2)

        owned = {path.name for path in self.owned}
        kept = {name: value for name, value in hashes(self.folder).items() if name not in owned}
        for path in self.owned:
            path.unlink()
        self.assertFalse(self.executable.exists())
        self.assertEqual(hashes(self.folder), kept)
        self.assertLessEqual(self.originals.items(), kept.items())
