"""Malformed photo settings are refused by the built CLI without writing a file.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_photo_flags.py
"""

import io
import sys
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_submission import SubmissionCase  # noqa: E402

PHOTO = "marker.png"
PHOTO_SIZE = (40, 20)
WRAPS_TO_150 = str(2**32 + 150)
BAD_DPI = ("", "0", "-1", "9601", "150.5", "abc", WRAPS_TO_150)

VALID = {
    "--paper": ("A4", "A3", "Letter", "120x120mm", "50.8x50.8mm", "5080x5080mm"),
    "--orientation": ("auto", "portrait", "landscape", "declared"),
    "--margin-mm": ("0", "10", "10.25"),
    "--align": (
        "center", "top-left", "top", "top-right", "left", "right",
        "bottom-left", "bottom", "bottom-right",
    ),
    "--fit": ("fit", "fill", "original", "stretch"),
    "--per-sheet": ("1", "2"),
    "--dpi": ("1", "150", "9600"),
    "--source-dpi": ("1", "72", "300"),
    "--preset": ("lossless", "lossy"),
    "--rotate": ("0", "90", "180", "270"),
    "--crop": ("0,0,40,20", "39,19,1,1"),
}
MALFORMED = {
    "--paper": (
        "", "B5", "120x120", "120mm", "x100mm", "100xmm", "120x120in",
        "0x100mm", "100x0mm", "-5x100mm", "120.123x100mm", "5080.01x100mm",
        "100x5081mm", "1e2x100mm", "nanxnanmm", "100x100x100mm",
    ),
    "--orientation": ("", "sideways", "90"),
    "--margin-mm": ("", "-1", "1.234", "2540.01", "2541", "abc", "10mm", "1e1", "nan", "inf"),
    "--align": ("", "middle", "center-left", "top left", "top,left"),
    "--fit": ("", "cover", "stretched"),
    "--per-sheet": ("", "0", "3", "-1", "1.5", "two", str(2**32 + 1)),
    "--dpi": BAD_DPI,
    "--source-dpi": BAD_DPI,
    "--preset": ("", "auto", "best"),
    "--rotate": ("", "1", "45", "360", "-90", "90.0", "right"),
    "--crop": (
        "", "1,2,3", "1,2,3,4,5", "0,0,10,", "0,0,0,10", "0,0,10,0",
        "-1,0,10,10", "0,-1,10,10", "0,0,10.5,10", "a,0,1,1", "0x0x10x10",
    ),
}


class PhotoFlagTests(SubmissionCase):
    def setUp(self):
        super().setUp()
        self.add_photo(PHOTO, PHOTO_SIZE)
        self.saved = []

    def add_photo(self, name, size):
        photo = io.BytesIO()
        Image.linear_gradient("L").resize(size).convert("RGB").save(photo, "PNG")
        self.protect(name, photo.getvalue())

    def accept(self, *arguments):
        """Prove that the same command works when its settings are valid."""
        output = f"saved-{len(self.saved)}.pdf"
        with self.subTest(accepted=arguments):
            value = self.prepare(*arguments, output=output)
            self.saved.append(output)
            self.assertEqual(1, value["page_count"])

    def refuse(self, *arguments, reason, output="refused.pdf"):
        """Check both the outcome and the reason for this refusal."""
        with self.subTest(refused=arguments):
            # Clear any earlier wrong write so that each case reports its own fault.
            destination = self.work / output
            if destination not in self.protected:
                destination.unlink(missing_ok=True)
            value = self.prepare(*arguments, output=output, outcome="invalid_input")
            self.assertEqual(reason, value["reason"])
            self.assert_new_files(*self.saved)

    def refuse_syntax(self, *arguments, output="refused.pdf"):
        self.refuse(*arguments, reason="invalid_arguments", output=output)

    def test_documented_values_are_accepted(self):
        for flag, values in VALID.items():
            for value in values:
                self.accept(PHOTO, flag, value)
        self.accept(PHOTO, "--grayscale")

    def test_malformed_values_are_refused(self):
        self.assertEqual(set(VALID), set(MALFORMED))
        for flag, values in MALFORMED.items():
            for value in values:
                self.refuse_syntax(PHOTO, flag, value)

    def test_missing_final_value_is_refused(self):
        for flag in VALID:
            with self.subTest(flag=flag):
                process = self.start(
                    "prepare", PHOTO, "--output", "refused.pdf", "--json", flag
                )
                value = self.result(process, "invalid_input")
                self.assertEqual("invalid_arguments", value["reason"])
                self.assert_new_files()

    def test_repeated_flags_are_refused(self):
        for flag, values in VALID.items():
            self.refuse_syntax(PHOTO, flag, values[0], flag, values[0])
            self.refuse_syntax(PHOTO, flag, values[0], flag, values[1])
        self.refuse_syntax(PHOTO, "--grayscale", "--grayscale")

    def test_split_refuses_photo_settings(self):
        base = ("split", "a.pdf", "--before", "2", "--output-dir")
        settings = [(flag, values[0]) for flag, values in VALID.items()]
        for index, setting in enumerate([*settings, ("--grayscale",)]):
            directory = f"refused-{index}"
            with self.subTest(setting=setting):
                code, stdout, stderr = self.finish(self.start(*base, directory, *setting))
                self.assertEqual(3, code, stderr)
                self.assertEqual(stdout, b"")
                self.assertIn("Usage:", stderr)
                self.assertFalse((self.work / directory).exists())
                result = self.result(self.start(*base, directory, *setting, "--json"), "invalid_input")
                self.assertEqual("invalid_arguments", result["reason"])
                self.assertFalse((self.work / directory).exists())
        self.assert_new_files()
        # The same split works without the setting.
        code, _, stderr = self.finish(self.start(*base, "parts"))
        self.assertEqual(0, code, stderr)
        self.assert_new_files("parts/part-1.pdf", "parts/part-2.pdf")

    def test_crop_past_image_edge_is_refused(self):
        largest = 2**32 - 1
        for crop in (
            "30,0,11,20", "0,10,40,11", "40,0,1,1", "0,20,1,1", "0,0,41,20",
            f"{largest},0,1,1", f"1,0,{largest},1", f"0,1,1,{largest}",
        ):
            self.refuse(PHOTO, "--crop", crop, reason="invalid_crop")

    def test_crop_bounds_use_rotated_image(self):
        self.accept(PHOTO, "--rotate", "90", "--crop", "0,0,20,40")
        self.refuse(PHOTO, "--rotate", "90", "--crop", "0,0,40,20", reason="invalid_crop")
        self.refuse(PHOTO, "--rotate", "270", "--crop", "20,0,1,1", reason="invalid_crop")
        self.refuse(PHOTO, "--rotate", "180", "--crop", "0,0,20,40", reason="invalid_crop")

    def test_crop_must_fit_every_photo(self):
        self.add_photo("small.png", (10, 10))
        self.refuse(PHOTO, "small.png", "--crop", "0,0,40,20", reason="invalid_crop")
        self.refuse("small.png", PHOTO, "--crop", "0,0,40,20", reason="invalid_crop")

    def test_margins_that_consume_paper_are_refused(self):
        self.accept(PHOTO, "--paper", "50x50mm", "--margin-mm", "24")
        for margin in ("25", "25.01", "30", "2540"):
            self.refuse(PHOTO, "--paper", "50x50mm", "--margin-mm", margin, reason="invalid_layout")
        # Only one axis is consumed, then the default A4 width.
        self.refuse(PHOTO, "--paper", "200x40mm", "--margin-mm", "20", reason="invalid_layout")
        self.refuse(PHOTO, "--margin-mm", "105", reason="invalid_layout")

    def test_bad_settings_keep_occupied_destination(self):
        self.protect("occupied.pdf", b"unrelated content")
        self.refuse_syntax(PHOTO, "--dpi", "0", output="occupied.pdf")
        self.refuse_syntax(PHOTO, "--rotate", "45", output="occupied.pdf")
        self.refuse_syntax(PHOTO, "--grayscale", "--grayscale", output="occupied.pdf")

    def test_valid_settings_keep_occupied_destination(self):
        self.protect("occupied.pdf", b"unrelated content")
        settings = ("--paper", "A4", "--rotate", "90", "--grayscale")
        for output, reason in (("occupied.pdf", "already_exists"), (PHOTO, "source_alias")):
            with self.subTest(output=output):
                value = self.prepare(PHOTO, *settings, output=output, outcome="output_error")
                self.assertEqual(reason, value["reason"])
                self.assert_same_path(output, value["path"])
                self.assert_new_files()


if __name__ == "__main__":
    unittest.main()
