"""Require identical image settings from the CLI, photo consumer and desktop (A54 to A57, A85, A98).

Run with BLOODYPDF_CODEC_OUT set to the folder that contains cli/bloodypdf, desktop/replay
and photo_consumer, all linked with the optional photo decoder:
    python3 -B -m unittest discover -s tests/integration -p test_sample_callers.py

test_photo_samples.py measures the same charts in more depth through the CLI alone.
"""

import unittest

import pymupdf
from PIL import Image, ImageChops, ImageStat

# Import modules, not their classes, so that unittest does not collect their tests again.
import test_desktop as desktop
import test_optional_photos as optional
import test_photo_samples as samples

CALLERS = ("cli", "consumer", "desktop")
LARGE, SMALL = "chart-600.png", "chart-120.png"
GRAY_JPEG, COLOR_JPEG = "chart-gray.jpg", "chart-color.jpg"
RESOLUTION = (*samples.TWO_INCH, *samples.LOSSLESS, "--dpi", "150")
LOSSLESS_GRAY = ("--grayscale", *samples.LOSSLESS)
# Quadrants from darkest to brightest once color is removed: blue, red, green, yellow.
BY_BRIGHTNESS = ((0, 1), (0, 0), (1, 0), (1, 1))


class SampleCallerTests(optional.PhotoCase):
    photo = samples.PhotoSamplesTest.photo
    assert_pixels = samples.PhotoSamplesTest.assert_pixels
    assert_fills_sheet = samples.PhotoSamplesTest.assert_fills_sheet
    assert_same_samples = samples.PhotoSamplesTest.assert_same_samples
    assert_quadrants = samples.PhotoSamplesTest.assert_quadrants
    assert_gray = samples.PhotoSamplesTest.assert_gray

    @classmethod
    def add_variants(cls):
        """Write PNG and JPEG charts instead of the HEIC and WebP variants."""
        for name, side in ((LARGE, 600), (SMALL, 120)):
            samples.chart((side, side)).save(cls.fixtures / name)
        color = samples.chart((600, 600))
        color.save(cls.fixtures / COLOR_JPEG, quality=92)
        color.convert("L").save(cls.fixtures / GRAY_JPEG, quality=92)

    def save_everywhere(self, source, flags, warnings=()):
        """Save through every caller, require identical files and warnings, reopen the CLI copy."""
        names = [f"{caller}.pdf" for caller in CALLERS]
        value = self.run_cli(source, *flags, output=names[0])
        counted = self.run_consumer(names[1], source, *flags, warnings=warnings)
        steps = self.run_desktop(("add", source), ("photos", *flags), ("save", names[2]))

        # Step 2 is what the user sees after choosing the settings and before Save.
        ready = steps[2]
        self.assertTrue(ready.flags & desktop.CAN_SAVE, ready.status)
        self.assert_status_warnings(ready.status, warnings)
        self.assert_saved_status(steps[3].status, warnings)
        self.assertEqual(list(warnings), value["warnings"])

        self.assert_new_files(*names)
        contents = [(self.work / name).read_bytes() for name in names]
        self.assertEqual(1, value["page_count"])
        self.assertEqual(len(contents[0]), value["actual_bytes"])
        self.assertEqual(str(len(contents[0])), counted)
        self.assert_actual_size(steps[3].status, value["actual_bytes"])
        for name, content in zip(names[1:], contents[1:]):
            # Compare as a flag. A byte diff of two PDFs is unreadable.
            self.assertTrue(contents[0] == content, f"{name} differs from the CLI")

        document = pymupdf.open(stream=contents[0], filetype="pdf")
        self.addCleanup(document.close)
        self.assertEqual(1, document.page_count)
        return document

    def decoded(self, document):
        return samples.decode(document, self.photo(document)[0])

    def source_image(self, name):
        with Image.open(self.work / name) as image:
            return image.convert("RGB")

    def assert_source_mode(self, name, mode):
        with Image.open(self.work / name) as image:
            self.assertEqual(("JPEG", mode, (600, 600)), (image.format, image.mode, image.size))

    def assert_rendered_gray_detail(self, document, source):
        """Render the page at one pixel per photo sample and check tones and fine detail."""
        shown = document[0].get_pixmap(colorspace=pymupdf.csRGB, alpha=False)
        self.assertEqual((600, 600), (shown.width, shown.height))
        rendered = Image.frombytes("RGB", (shown.width, shown.height), shown.samples)
        self.assert_gray(rendered)
        gray = rendered.convert("L")
        # The order holds for any usual luma weights, so no exact formula is assumed.
        tones = [samples.quadrant_color(gray, *place)[0] for place in BY_BRIGHTNESS]
        for darker, brighter in zip(tones, tones[1:]):
            self.assertGreater(brighter - darker, 10, f"quadrant tones {tones}")
        # Flat quadrants would pass the tone check. The chart's noise must survive too.
        inside = (75, 75, 225, 225)
        original = self.source_image(source).convert("L")
        expected, actual = (
            ImageStat.Stat(image.crop(inside)).stddev[0] for image in (original, gray)
        )
        self.assertGreater(actual, expected / 2, "fine photo detail was lost")

    def test_a54_a57_lossless_grayscale_keeps_a_single_channel_jpeg(self):
        self.assert_source_mode(GRAY_JPEG, "L")
        document = self.save_everywhere(GRAY_JPEG, LOSSLESS_GRAY)
        xref = self.photo(document)[0]
        self.assertTrue(samples.is_jpeg(document, xref), "photo is no longer a JPEG")
        # Compare as a flag to avoid printing image data on failure.
        original = (self.work / GRAY_JPEG).read_bytes()
        self.assertTrue(document.xref_stream_raw(xref) == original, "JPEG bytes changed")
        self.assert_rendered_gray_detail(document, GRAY_JPEG)

    def test_a54_a57_lossless_grayscale_converts_a_color_jpeg(self):
        self.assert_source_mode(COLOR_JPEG, "RGB")
        document = self.save_everywhere(COLOR_JPEG, LOSSLESS_GRAY)
        self.assert_pixels(document, (600, 600))
        xref = self.photo(document)[0]
        # A new JPEG would be a lossy step, and the original one still holds color.
        self.assertFalse(samples.is_jpeg(document, xref), "converted photo stored as JPEG")
        # Check the stored samples too. A gray page alone could hide a color image.
        self.assert_gray(self.decoded(document))
        self.assert_rendered_gray_detail(document, COLOR_JPEG)

    def test_a54_lossless_keeps_every_sample(self):
        document = self.save_everywhere(LARGE, samples.LOSSLESS)
        self.assert_same_samples(self.source_image(LARGE), self.decoded(document))

    def test_a55_lossy_warns_before_save_and_changes_samples(self):
        document = self.save_everywhere(LARGE, optional.LOSSY, optional.LOSSY_WARNINGS)
        self.assert_pixels(document, (600, 600))
        image = self.decoded(document).convert("RGB")
        self.assert_quadrants(image)
        changed = ImageChops.difference(self.source_image(LARGE), image)
        self.assertIsNotNone(changed.getbbox(), "the lossy preset was ignored")

    def test_a56_a85_large_photo_is_reduced_to_the_chosen_dpi(self):
        document = self.save_everywhere(LARGE, RESOLUTION)
        self.assert_pixels(document, (300, 300))
        self.assert_fills_sheet(document)
        self.assert_quadrants(self.decoded(document))

    def test_a98_small_photo_is_never_upscaled(self):
        document = self.save_everywhere(SMALL, RESOLUTION)
        self.assert_pixels(document, (120, 120))
        self.assert_fills_sheet(document)
        self.assert_same_samples(self.source_image(SMALL), self.decoded(document))

    def test_a57_grayscale_has_equal_channels(self):
        document = self.save_everywhere(LARGE, ("--grayscale",))
        self.assert_pixels(document, (600, 600))
        image = self.decoded(document)
        self.assert_gray(image)
        # Blank output would also have equal channels.
        yellow = samples.quadrant_color(image.convert("L"), 1, 1)[0]
        blue = samples.quadrant_color(image.convert("L"), 0, 1)[0]
        self.assertGreater(yellow - blue, 60, "photo detail was lost")


if __name__ == "__main__":
    unittest.main()
