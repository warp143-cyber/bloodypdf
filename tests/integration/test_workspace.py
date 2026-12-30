"""Compare the isolated library consumer and CLI using exactly the same source bytes."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

from test_submission import UPLOAD_INPUTS, submission


class StandaloneTest(unittest.TestCase):
    def test_consumer_and_cli(self):
        out = Path(os.environ["BLOODYPDF_OUT"]).resolve()
        extension = ".exe" if os.name == "nt" else ""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "inputs"
            source.mkdir()
            submission.generate(source)
            expected = submission.manifest(source)
            direct = shutil.copytree(source, source.parent / "direct")
            result = subprocess.run(
                [out / ("consumer" + extension)], cwd=direct, capture_output=True,
                text=True, check=True, timeout=120,
            )
            self.assertEqual(result.stdout.splitlines(), [
                "ok " + name for name in ("merge", "split", "order", "mixed", "original",
                                           "fits", "small", "limit_missed", "page_missing",
                                           "unsupported_pdf")
            ])
            self.compare_outputs(source, direct, out / "cli" / ("bloodypdf" + extension))
            for folder in (source, direct):
                for name, digest in expected.items():
                    self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), digest)

    def compare_outputs(self, source, direct, executable):
        jobs = {
            "merge.pdf": ("a.pdf", "b.pdf"),
            "order.pdf": ("--pages", "2,1,2", "a.pdf"),
            "mixed.pdf": (*UPLOAD_INPUTS, "--target", "2MB"),
            "original.pdf": UPLOAD_INPUTS,
            "fits.pdf": (*UPLOAD_INPUTS, "--target", "10MB"),
            "small.pdf": ("photo A.jpg", "--max-edge", "600"),
        }
        for name, args in jobs.items():
            run = subprocess.run(
                [executable, "prepare", *args, "--output", name, "--json"],
                cwd=source, capture_output=True, check=True, timeout=120,
            )
            output = (source / name).read_bytes()
            self.assertEqual(json.loads(run.stdout)["actual_bytes"], len(output))
            self.assertEqual(hashlib.sha256(output).digest(),
                             hashlib.sha256((direct / name).read_bytes()).digest(), name)
        self.assertLessEqual((direct / "mixed.pdf").stat().st_size, 2_000_000)
        for name, labels in (("one.pdf", ["ALPHA", "BETA"]), ("two.pdf", ["GAMMA"]),
                             ("order.pdf", ["BETA", "ALPHA", "BETA"]),
                             ("mixed.pdf", ["", "S2", "", "S5", ""])):
            with pymupdf.open(direct / name) as doc:
                self.assertEqual([page.get_text().strip() for page in doc], labels)
