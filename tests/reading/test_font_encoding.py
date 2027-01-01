"""Check appearance bytes against the form font's effective encoding."""

import unittest

import test_forms_fill as forms


def encoded(entries):
    font = forms.HELVETICA.replace("/WinAnsiEncoding", f"<< /Type /Encoding {entries} >>")
    return forms.fixture(font=font)


class FontEncodingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        forms.FormsFillTest.setUpClass()

    def setUp(self):
        self.form = forms.FormsFillTest()
        self.form.setUp()
        self.addCleanup(self.form.doCleanups)

    def test_standard_type1_with_pdfdoc_differences(self):
        # PDFDocEncoding replaces the two non-ASCII quotes in StandardEncoding.
        data = encoded("/Differences [24 /breve 39 /quotesingle 96 /grave 128 /bullet 160 /Euro]")
        text = "Test'\u0060"
        _, objects = self.form.fill(data, {"person.name": text})
        self.assertIn(text, [forms.shown_text(body) for body in objects.values()])

    def test_matching_high_bytes_and_unused_override(self):
        data = encoded("/Differences [84 /Z 233 /eacute 255 /ydieresis]")
        _, objects = self.form.fill(data, {"person.name": "éÿ"})
        self.assertIn("éÿ", [forms.shown_text(body) for body in objects.values()])

    def test_incompatible_choice_labels(self):
        for name, value, code in (("country", "se", 83), ("size", "large", 108)):
            with self.subTest(name=name):
                self.form.write(forms.INPUT, encoded(f"/Differences [{code} /Z]"))
                self.form.write_values({name: value})
                self.form.refuse_fill([forms.INVALID_INPUT])

    def test_incompatible_or_ambiguous_encoding(self):
        for entries, text in (
            ("/Differences [84 /Z]", "Test"),
            ("/Differences [84 /T] /Differences [84 /Z]", "Test"),
            ("/Differences [84 /Z] /Differences [84 /T]", "Test"),
            ("/Differences [84 /T]", "é"),
            ("/Differences [84 /Z 84 /T]", "Test"),
            ("/Differences [160 /Euro]", "A\u00a0B"),
            ("/Differences [160 /Euro]", "A'B"),
            ("/Differences [255 /ydieresis /A]", "Test"),
            ("/Differences [84]", "Test"),
            ("/BaseEncoding /Symbol /Differences [84 /T]", "Test"),
        ):
            with self.subTest(entries=entries, text=text):
                self.form.write(forms.INPUT, encoded(entries))
                self.form.write_values({"person.name": text})
                self.form.refuse_fill([forms.INVALID_INPUT])


if __name__ == "__main__":
    unittest.main()
