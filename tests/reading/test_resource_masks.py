"""End to end tests for the images and soft masks that prepare shares within one input.

BLOODYPDF_CLI must name the executable under test. The test fails if this variable is missing.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import Document, Ref, require
from test_resource_sharing import IMAGE, dictionary, read_image, resource, stream

SOURCE = "input file.pdf"
OUTPUT = "prepared file.pdf"

# Each payload fills the 16 by 17 gray pixels that IMAGE declares.
PIXELS = "0123456789abcdef" * 17
MASK = "@#" * 136
OTHER_MASK = "#@" * 136


class MaskedImage(NamedTuple):
    """One image with its own soft mask object. All images have the same pixels."""

    settings: tuple = ()
    mask: str = MASK
    mask_settings: tuple = ()


class MaskedUse(NamedTuple):
    """One image as the page uses it."""

    image: Ref
    mask: Ref
    # Entries and encoded data of the image and then the mask, without object numbers.
    content: tuple


def image_object(entries, payload):
    return dictionary([*IMAGE, *entries, f"/Length {len(payload)}"]) + stream(payload)


def masked_pdf(images):
    """Draws every image on one page. Image and mask objects alternate from object 5."""
    names = [f"/Im{index}" for index in range(len(images))]
    content = "\n".join(
        f"q 50 0 0 50 {10 + 60 * index} 10 cm {name} Do Q" for index, name in enumerate(names)
    )
    aliases = [f"{name} {5 + 2 * index} 0 R" for index, name in enumerate(names)]
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        f" /Resources << /XObject {dictionary(aliases)} >> >>",
        dictionary([f"/Length {len(content)}"]) + stream(content),
    ]
    for index, image in enumerate(images):
        soft_mask = f"/SMask {6 + 2 * index} 0 R"
        objects.append(image_object([*image.settings, soft_mask], PIXELS))
        objects.append(image_object(image.mask_settings, image.mask))
    return build_pdf(objects)


def read_uses(data, count):
    """Returns the images of the only page in alias order, with the parsed document."""
    document = Document(data)
    [page] = document.pages
    uses = []
    for index in range(count):
        image = resource(document, page, "XObject", f"Im{index}")
        mask = document.get(image).get("SMask")
        require(isinstance(mask, Ref), f"/Im{index} has no indirect soft mask")
        content = (read_image(data, document, image), read_image(data, document, mask))
        uses.append(MaskedUse(image, mask, content))
    return document, uses


def groups(references):
    """Replaces each reference with the position of its first use."""
    return [references.index(reference) for reference in references]


class ResourceMaskTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def prepare(self, source):
        """Returns the prepared form of one file. The source must not change."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / SOURCE).write_bytes(source)
            result = subprocess.run(
                [str(self.cli), "prepare", SOURCE, "--output", OUTPUT, "--json"],
                cwd=directory,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
            self.assertEqual((directory / SOURCE).read_bytes(), source, "the source changed")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
            return (directory / OUTPUT).read_bytes()

    def check_references(self, document, uses, image_groups, mask_groups):
        """Checks which uses share an object, and that no other image is stored."""
        images = [use.image for use in uses]
        masks = [use.mask for use in uses]
        self.assertEqual(groups(images), image_groups, "shared images")
        self.assertEqual(groups(masks), mask_groups, "shared masks")
        # Masks are images too, so this also notices unused duplicates of either kind.
        self.assertEqual(document.stored("Subtype", "Image"), {*images, *masks})
        self.assertEqual(
            len({*images, *masks}), len(set(image_groups)) + len(set(mask_groups))
        )

    def check_sharing(self, images, image_groups, mask_groups):
        """Compares the references and the contents before and after prepare."""
        source = masked_pdf(images)
        document, before = read_uses(source, len(images))
        separate = list(range(len(images)))
        self.check_references(document, before, separate, separate)

        document, after = read_uses(self.prepare(source), len(images))
        self.assertEqual([use.content for use in after], [use.content for use in before])
        self.check_references(document, after, image_groups, mask_groups)

    def test_images_with_identical_masks_are_shared(self):
        # The first two images only become equal once their masks are the same object.
        # Two images and two masks remain, which makes four stored objects.
        images = [MaskedImage(), MaskedImage(), MaskedImage(mask=OTHER_MASK)]
        self.check_sharing(images, image_groups=[0, 0, 2], mask_groups=[0, 0, 2])

    def test_different_settings_prevent_sharing(self):
        cases = {
            "color key mask": (MaskedImage(settings=("/Mask [0 1]",)), [0, 0]),
            "image decode": (MaskedImage(settings=("/Decode [1 0]",)), [0, 0]),
            # The masks stay separate here, so the images that name them do too.
            "mask decode": (MaskedImage(mask_settings=("/Decode [1 0]",)), [0, 1]),
        }
        for name, (changed, mask_groups) in cases.items():
            with self.subTest(difference=name):
                self.check_sharing(
                    [MaskedImage(), changed], image_groups=[0, 1], mask_groups=mask_groups
                )


if __name__ == "__main__":
    unittest.main()
