#!/usr/bin/env python3
"""Create the synthetic 200-page scan for BENCH-2005-01 and report it as JSON.
Exit codes: 0 created and verified, 1 a reopening check failed, 2 could not create the file.
The same Pillow and PyMuPDF builds give the same bytes. This tool measures no timings.
"""
import argparse
import hashlib
import io
import json
import math
import random
import sys
import textwrap
from pathlib import Path

import PIL
import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WORKLOAD, PAGE_COUNT, PIXEL_SIZE = "BENCH-2005-01", 200, (1240, 1754)
PAGE_POINTS = (210 * 72 / 25.4, 297 * 72 / 25.4)
JPEG_QUALITY = 55
INK = (28, 28, 34)
# An L of red and blue with a yellow notch, so any rotation or mirroring is visible.
SWATCH = (((940, 90, 1019, 309), (200, 30, 40)), ((1020, 230, 1139, 309), (30, 70, 180)),
          ((1020, 90, 1059, 129), (240, 190, 20)))
WORDS = ("account agenda annual approved archive balance branch budget clause contract copy "
         "delivery department draft estimate finance forward invoice ledger meeting minutes "
         "notice office order payment policy project receipt record report review").split()
# Older Pillow releases have no separate loader for the built-in bitmap font.
FONT = getattr(ImageFont, "load_default_imagefont", ImageFont.load_default)()


def stamp(image, position, text, scale):
    right, bottom = (math.ceil(value) for value in FONT.getbbox(text)[2:])
    mask = Image.new("L", (right, bottom))
    ImageDraw.Draw(mask).text((0, 0), text, fill=255, font=FONT)
    mask = mask.resize((right * scale, bottom * scale), Image.Resampling.NEAREST)
    image.paste(INK, position, mask)


def paper(rng):
    grain_size = (PIXEL_SIZE[0] // 4, PIXEL_SIZE[1] // 4)
    grain = Image.frombytes("L", grain_size, rng.randbytes(grain_size[0] * grain_size[1]))
    grain = grain.resize(PIXEL_SIZE, Image.Resampling.BICUBIC)
    light = grain.point([246 + value * 3 // 255 for value in range(256)])
    return Image.merge("RGB", (light, light, light.point([max(0, v - 6) for v in range(256)])))


def scan_page(number):
    rng = random.Random(number)
    image = paper(rng)
    draw = ImageDraw.Draw(image)
    stamp(image, (100, 90), WORKLOAD, 4)
    stamp(image, (100, 160), f"PAGE-{number:03}", 12)
    for box, color in SWATCH:
        draw.rectangle(box, fill=color)
    draw.line((100, 340, 1140, 340), fill=INK, width=3)
    top = 390
    for _ in range(4):
        for line in textwrap.wrap(" ".join(rng.choices(WORDS, k=90)), 84)[:6]:
            stamp(image, (100, top), line, 2)
            top += 32
        top += 36
    for row in range(4):
        y = 1340 + row * 60
        stamp(image, (110, y), f"{rng.choice(WORDS)} {rng.randrange(10**6):06}", 2)
        stamp(image, (900, y), f"{rng.randrange(10**4)}.{rng.randrange(100):02}", 2)
        draw.line((100, y + 40, 1140, y + 40), fill=INK, width=2)
    stamp(image, (100, 1640), f"Reference R17    Sheet {number} of {PAGE_COUNT}", 3)
    buffer = io.BytesIO()
    image.filter(ImageFilter.GaussianBlur(0.6)).save(buffer, "JPEG", quality=JPEG_QUALITY)
    return buffer.getvalue()


def create(path):
    """Write a new PDF, never replacing a file, and return each page's JPEG digest."""
    digests, buffer = [], io.BytesIO()
    with pymupdf.open() as document:
        for number in range(1, PAGE_COUNT + 1):
            jpeg = scan_page(number)
            digests.append(hashlib.sha256(jpeg).hexdigest())
            page = document.new_page(width=PAGE_POINTS[0], height=PAGE_POINTS[1])
            page.insert_image(page.rect, stream=jpeg, keep_proportion=False)
        document.save(buffer, no_new_id=True)
    with path.open("xb") as output:
        try:
            output.write(buffer.getbuffer())
            output.flush()
        except BaseException:
            path.unlink()  # Only this run's own partial file can be here.
            raise
    return digests


def reopen(path, digests):
    sizes, found, errors = set(), [], []
    with pymupdf.open(path) as document:
        for number, page in enumerate(document, 1):
            images = page.get_images()
            if len(images) != 1 or page.get_text().strip() or page.rotation:
                errors.append(f"page {number}: expected one upright image and no text")
                continue
            image = document.extract_image(images[0][0])
            sizes.add((image["width"], image["height"]))
            found.append(hashlib.sha256(image["image"]).hexdigest())
        red, green, blue = document[0].get_pixmap(dpi=150, alpha=False).pixel(980, 200)[:3]
    checks = {"page images differ from the generated JPEGs": found == digests,
              "page images are not unique": len(set(found)) == PAGE_COUNT,
              f"pixel sizes are {sorted(sizes)}": sizes == {PIXEL_SIZE},
              "page 1 swatch is misplaced": red > max(green, blue) + 80}
    return sorted(sizes), errors + [message for message, passed in checks.items() if not passed]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, metavar="NEW_FILE.pdf")
    path = parser.parse_args().output
    if path.suffix.lower() != ".pdf" or path.exists() or not path.parent.is_dir():
        parser.error("need a new .pdf path in an existing folder")
    try:
        digests = create(path)
        sizes, errors = reopen(path, digests)
        data = path.read_bytes()
    except Exception as error:
        print(f"scan could not be created: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps({
        "workload": WORKLOAD, "name": path.name, "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "pages": len(digests), "pixel_sizes": sizes, "page_points": PAGE_POINTS,
        "pillow": PIL.__version__, "pymupdf": pymupdf.VersionBind,
        "errors": errors, "ok": not errors}, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
