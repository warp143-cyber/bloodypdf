"""Keep an oversized WebP import distinct from a damaged or unsupported one (A45, A106).

Set BLOODYPDF_CODEC_OUT to the build with the optional photo decoder and BLOODYPDF_OUT
to the core-only build. Each class skips when its variable is unset:
    python3 -B -m unittest discover -s tests/integration -p test_codec_limits.py
"""

import io
import os
import unittest

from PIL import Image

# Import the module, not its test class, so discovery does not repeat those tests.
import test_optional_photos
from test_submission import SubmissionCase

# One row above the limit of 40,000,000 pixels.
OVERSIZED = (8000, 5001)


def webp(size):
    content = io.BytesIO()
    image = Image.new("RGB", size, (10, 20, 30))
    image.save(content, "WEBP", lossless=True, quality=0, method=0)
    return content.getvalue()


def truncated_webp():
    content = webp((64, 48))
    return content[:len(content) // 2]


class OversizedWebpTests(test_optional_photos.PhotoCase):
    """Exercise the CLI, standalone consumer and desktop with the decoder linked."""

    def test_oversized_webp_is_named_and_desktop_recovers(self):
        self.protect("large photo.webp", webp(OVERSIZED))
        # Covers the JSON reason and name, absent output and a later desktop retry.
        self.check_refusal("large photo.webp", "input_too_large")

    def test_desktop_does_not_describe_oversized_as_truncated(self):
        contents = {"large.webp": webp(OVERSIZED), "broken.webp": truncated_webp()}
        messages = []
        for name, content in contents.items():
            self.protect(name, content)
            status = self.run_desktop(("add", name), ("save", "refused.pdf"))[1].status
            self.assertIn(name, status)
            messages.append(status.replace(name, "photo"))
            self.assert_new_files()
        self.assertNotEqual(*messages)


@unittest.skipUnless(os.environ.get("BLOODYPDF_OUT"), "BLOODYPDF_OUT is not set")
class LeanWebpTests(SubmissionCase):
    """Without the decoder, valid and truncated WebP files both fail to decode."""

    def test_webp_remains_decode_failed(self):
        contents = {"valid.webp": webp((64, 48)), "broken.webp": truncated_webp()}
        for name, content in contents.items():
            with self.subTest(name=name):
                self.protect(name, content)
                value = self.prepare("a.pdf", name, outcome="invalid_input")
                self.assertEqual(("decode_failed", name), (value["reason"], value["path"]))
                self.assert_new_files()


if __name__ == "__main__":
    unittest.main()
