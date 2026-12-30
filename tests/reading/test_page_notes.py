"""Join page text with form values and comments, which two commands return by page number.

Set BLOODYPDF_CLI and BLOODYPDF_READER to the executables under test.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

TIMEOUT_SECONDS = 60


def form():
    """Page 1 is plain. Page 2 shows a label beside a filled field and a comment."""
    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), "Cover")
        page = document.new_page()
        page.insert_text((50, 50), "Participant")
        field = pymupdf.Widget()
        field.field_name, field.field_type = "name", pymupdf.PDF_WIDGET_TYPE_TEXT
        field.field_value, field.rect = "Morgan Finch", pymupdf.Rect(50, 80, 250, 100)
        page.add_widget(field)
        page.add_text_annot((300, 50), "Bring receipts")
        return document.tobytes()


class PageNotesTest(unittest.TestCase):
    def run_json(self, variable, *arguments):
        done = subprocess.run([os.environ[variable], *map(str, arguments)], capture_output=True,
                              timeout=TIMEOUT_SECONDS, check=False)
        self.assertEqual(0, done.returncode, done.stderr)
        return json.loads(done.stdout)

    def test_each_value_is_found_once_with_its_page(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "form.pdf"
            path.write_bytes(form())
            words = self.run_json("BLOODYPDF_READER", "words", path)["pages"]
            notes = self.run_json("BLOODYPDF_CLI", "annotations", path, "--json")["annotations"]
        joined = [(page["page"], word["text"]) for page in words for word in page["words"]]
        joined += [(note["page"], note[key]) for note in notes for key in ("contents", "value") if note[key]]
        self.assertEqual([(1, "Cover"), (2, "Bring receipts"), (2, "Morgan Finch"), (2, "Participant")],
                         sorted(joined))


if __name__ == "__main__":
    unittest.main()
