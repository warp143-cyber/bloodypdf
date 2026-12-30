"""A16 to A19: decimal limits against real saved PDFs one byte apart.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_exact_limits.py
"""

import io
import unittest

import pymupdf
from test_submission import SubmissionCase, digest

LIMIT_BYTES = 2_000_000
SPELLINGS = ("2MB", "2000KB")
MAX_MEASUREMENTS = 4


def padded_pdf(padding):
    """Build one S2 page whose content stream ends in an uncompressed comment."""
    buffer = io.BytesIO()
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "S2")
        xref = page.get_contents()[-1]
        content = document.xref_stream(xref) + b"\n%" + b"a" * padding + b"\n"
        document.update_stream(xref, content, compress=False)
        document.save(buffer, no_new_id=True)
    return buffer.getvalue()


class ExactLimitTests(SubmissionCase):
    def build_exact(self, wanted):
        """Return a source and its untargeted output of exactly the wanted length."""
        padding = wanted - 1_000
        self.measured = []
        lengths = []
        for attempt in range(MAX_MEASUREMENTS):
            source, output = f"source-{attempt}.pdf", f"measured-{attempt}.pdf"
            self.protect(source, padded_pdf(padding))
            actual = self.prepare(source, output=output)["actual_bytes"]
            self.measured.append(output)
            lengths.append(actual)
            if actual == wanted:
                return source, output
            padding += wanted - actual
            self.assertGreater(padding, 0, f"padding is not preserved: {lengths}")
        self.fail(f"no {wanted}-byte output after {MAX_MEASUREMENTS} runs: {lengths}")

    def assert_s2(self, name):
        with pymupdf.open(self.work / name) as document:
            self.assertEqual(["S2"], [page.get_text().strip() for page in document])

    def assert_fits(self, length):
        source, measured = self.build_exact(length)
        saved = []
        for spelling in SPELLINGS:
            with self.subTest(target=spelling):
                output = f"limit-{spelling}.pdf"
                value = self.prepare(source, "--target", spelling, output=output)
                saved.append(output)
                self.assertEqual(LIMIT_BYTES, value["limit_bytes"])
                self.assertEqual(length, value["actual_bytes"])
                self.assertEqual(length, (self.work / output).stat().st_size)
                self.assertEqual(digest(self.work / measured), digest(self.work / output))
                self.assert_s2(output)
                self.assert_new_files(*self.measured, *saved)

    def test_a16_a17_one_byte_below_limit_fits(self):
        self.assert_fits(LIMIT_BYTES - 1)

    def test_a16_a18_exact_limit_fits(self):
        self.assert_fits(LIMIT_BYTES)

    def test_a16_a19_one_byte_above_limit_is_missed(self):
        length = LIMIT_BYTES + 1
        source, measured = self.build_exact(length)
        self.assert_s2(measured)
        for spelling in SPELLINGS:
            with self.subTest(target=spelling):
                output = f"limit-{spelling}.pdf"
                value = self.prepare(
                    source, "--target", spelling, output=output, outcome="limit_missed"
                )
                self.assertEqual(LIMIT_BYTES, value["limit_bytes"])
                self.assertEqual(length, value["actual_bytes"])
                self.assertFalse((self.work / output).exists())
                self.assert_new_files(*self.measured)


if __name__ == "__main__":
    unittest.main()
