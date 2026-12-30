"""Run the Rumah Sela upload with BLOODYPDF_OUT pointing to the built CLI tree."""

import os
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from test_submission import SubmissionCase, difference, page_thumbnail, thumbnail

PHOTOS = ("courtyard.jpg", "screen.jpg", "lounge.jpg")
JOB = (
    "courtyard.jpg", "--pages", "2", "handover.pdf", "screen.jpg",
    "--pages", "5", "handover.pdf", "lounge.jpg",
)


class RumahSelaTest(SubmissionCase):
    @classmethod
    def setUpClass(cls):
        # SubmissionCase copies this folder per test and verifies every input hash.
        cls.fixtures = Path(__file__).resolve().parents[2] / "examples" / "rumah-sela"
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name

    def test_five_page_upload_under_two_megabytes(self):
        result = self.prepare(*JOB, "--target", "2MB", output="upload.pdf")
        self.assertEqual(2_000_000, result["limit_bytes"])
        self.assertLessEqual(result["actual_bytes"], result["limit_bytes"])
        self.assertEqual(5, result["page_count"])
        self.assert_new_files("upload.pdf")

        sources = {}
        for name in PHOTOS:
            with Image.open(self.fixtures / name) as image:
                sources[name] = thumbnail(image)
        with (
            pymupdf.open(self.work / "upload.pdf") as upload,
            pymupdf.open(self.fixtures / "handover.pdf") as report,
        ):
            for index, expected in zip((0, 2, 4), PHOTOS):
                with self.subTest(page=index + 1, photo=expected):
                    actual = page_thumbnail(upload[index])
                    errors = {name: difference(actual, image) for name, image in sources.items()}
                    self.assertEqual(expected, min(errors, key=errors.get))
                    self.assertLess(errors[expected] / len(actual), 15)

            for index, original, label in ((1, 1, "RS-02"), (3, 4, "RS-05")):
                with self.subTest(page=index + 1, label=label):
                    page, source = upload[index], report[original]
                    text = page.get_text()
                    self.assertIn(label, text)
                    self.assertTrue(page.search_for(label), f"missing selectable {label}")
                    self.assertEqual(source.get_text().split(), text.split())
                    self.assertEqual(source.rect, page.rect)
                    self.assertTrue(
                        source.get_pixmap().samples == page.get_pixmap().samples,
                        f"render differs from report page {original + 1}",
                    )

    def test_one_kilobyte_leaves_no_copy(self):
        result = self.prepare(
            *JOB, "--target", "1KB", output="missed.pdf", outcome="limit_missed",
        )
        self.assertEqual(1_000, result["limit_bytes"])
        self.assertGreater(result["actual_bytes"], result["limit_bytes"])
        self.assertFalse((self.work / "missed.pdf").exists())
        self.assert_new_files()


if __name__ == "__main__":
    unittest.main()
