#!/usr/bin/env python3
r"""Time the five-page submission at 2 MB with photo A supplied as HEIC, as a JSON report.

    python3 -B tests/benchmarks/heic.py --cli /path/to/full/bloodypdf \
        --photo /path/to/arrow.heic --revision HASH [--runs 10]

The CLI needs the optional photo decoder. The photo must display upright at 1200x600 with the
same layout as "photo A.jpg" in tests/fixtures/submission.py. This is not a release gate, and
timings from different machines must not be compared.

Exit codes: 0 all measured runs verified, 1 a check failed, 2 the benchmark could not run.
Check the verifier alone, without a CLI or HEIC file:
    python3 -B -m unittest discover -s tests/benchmarks -p heic.py
"""
import argparse
import io
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

import stage_one

TARGET, LIMIT_BYTES = "2MB", 2_000_000
COLOR_TOLERANCE = 60  # Per channel, out of 255. Allows for lossy photo encoding.
HEIC_BRANDS = {b"heic", b"heix"}
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
# Upright page size in points and marker colors by position, one point per source pixel.
LAYOUTS = {
    "photo A.jpg": ((1200, 600), {
        (120, 60): (255, 0, 0), (600, 200): BLACK, (504, 288): BLACK, (600, 420): BLACK,
        (504, 180): WHITE, (504, 438): WHITE, (696, 438): WHITE}),
    "statement.pdf": ((612, 792), {}),
    "B.png": ((400, 300), {(40, 30): (0, 80, 255), (200, 150): WHITE, (300, 150): WHITE}),
    "C.jpg": ((1600, 1200), {(160, 120): (0, 220, 0)}),
}


def reference_code_markers():
    """Return the center of every glyph cell in the R17 label on B.png."""
    from submission import GLYPHS  # stage_one.mixed_workload makes this importable.
    return {(136 + index * 48 + column * 8, 228 + row * 8): BLACK if bit == "1" else WHITE
            for index, character in enumerate("R17")
            for row, bits in enumerate(GLYPHS[character]) for column, bit in enumerate(bits)}


def prepare_inputs(root, photo):
    """Generate the fixtures once. Return CLI inputs, output pages and expected content."""
    arguments, pages = stage_one.mixed_workload(root)
    # Pillow may lack a HEIC decoder, so page 1 is checked by its size and markers only.
    expected = {key: stage_one.expected_content(*key) for key in pages[1:]}
    if photo:
        arguments[0] = root / "A.heic"
        shutil.copyfile(photo, arguments[0])
        header = arguments[0].read_bytes()[:256]
        box = header[:int.from_bytes(header[:4], "big")]
        brands = {box[start:start + 4] for start in (8, *range(16, len(box), 4))}
        if box[4:8] != b"ftyp" or not brands & HEIC_BRANDS:
            raise ValueError("--photo is not a HEIC file")
    return arguments, pages, expected


def layout_errors(page, name):
    size, markers = LAYOUTS[name]
    actual = (page.rect.width, page.rect.height)
    if any(abs(side - wanted) > 0.01 for side, wanted in zip(actual, size)):
        return [f"page size {actual}, expected {size}"]
    pixels = page.get_pixmap(alpha=False)
    if name == "B.png":
        markers = {**markers, **reference_code_markers()}
    colors = [(point, pixels.pixel(*point), wanted) for point, wanted in markers.items()]
    return [f"color at {point} is {color}, expected {wanted}" for point, color, wanted in colors
            if any(abs(a - b) > COLOR_TOLERANCE for a, b in zip(color, wanted))]


def page_errors(output, pages, expected):
    with pymupdf.open(output) as document:
        if len(document) != len(pages):
            return [f"reopened page count {len(document)}, expected {len(pages)}"]
        errors = []
        for number, (page, key) in enumerate(zip(document, pages), 1):
            found = layout_errors(page, key[0].name)
            if key in expected:
                found.append(stage_one.content_error(page, key, expected, False))
            errors += [f"page {number}: {error}" for error in found if error]
    return errors


def measure(command, root, pages, expected):
    """Time one CLI process, then verify its saved copy outside the timed section."""
    sample = {"return_code": None}
    with tempfile.TemporaryDirectory(dir=root) as directory:
        output = Path(directory) / "upload copy.pdf"
        started = time.perf_counter()
        try:
            process = subprocess.run(
                [*command, "--output", str(output), "--json"], cwd=directory, capture_output=True,
                stdin=subprocess.DEVNULL, timeout=stage_one.RUN_TIMEOUT_SECONDS)
            sample["seconds"] = time.perf_counter() - started
            sample.update(return_code=process.returncode,
                          stderr=process.stderr.decode(errors="replace")[-2000:])
            errors = stage_one.result_errors(
                sample, process.stdout, output, len(pages), LIMIT_BYTES)
            if process.returncode == 0 and output.is_file():
                errors += page_errors(output, pages, expected)
        except Exception as error:  # A timeout or malformed PDF is a failed attempt.
            sample.setdefault("seconds", time.perf_counter() - started)
            errors = [f"{type(error).__name__}: {error}"]
    return {**sample, "errors": errors, "ok": not errors}


def benchmark(options, root):
    fixtures = Path(tempfile.mkdtemp(dir=root))
    arguments, pages, expected = prepare_inputs(fixtures, options.photo)
    heic, others = arguments[0], dict.fromkeys(path for path, _ in pages[1:])
    digests = {path: stage_one.sha256(path) for path in (heic, *others)}
    command = [str(options.cli), "prepare", *map(str, arguments), "--target", TARGET]
    report = {
        "case": "five-page HEIC submission", "date": datetime.now(timezone.utc).isoformat(),
        "note": "Not a release gate. Do not compare timings from different machines.",
        "environment": {**stage_one.environment(root, options.cli), "revision": options.revision},
        "inputs": [{"name": heic.name, "bytes": heic.stat().st_size, "sha256": digests[heic],
                    "required_dimensions": LAYOUTS["photo A.jpg"][0]},
                   *map(stage_one.describe, others)],
        "settings": {"runs": options.runs, "warmups": 1, "limit_bytes": LIMIT_BYTES,
                     "timeout_seconds": stage_one.RUN_TIMEOUT_SECONDS, "arguments": command[1:]},
        "warmup": measure(command, root, pages, expected),
        "samples": [measure(command, root, pages, expected) for _ in range(options.runs)]}
    times = [sample["seconds"] for sample in report["samples"] if sample["ok"]]
    report["summary"] = {
        "attempts": options.runs, "successful": len(times), "failed": options.runs - len(times),
        "median_seconds": statistics.median(times) if times else None,
        "range_seconds": [min(times), max(times)] if times else None}
    report["inputs_unchanged"] = all(
        path.is_file() and stage_one.sha256(path) == digest for path, digest in digests.items())
    report["ok"] = report["inputs_unchanged"] and len(times) == options.runs
    return report


class VerifierTests(unittest.TestCase):
    def test_accepts_the_example_and_rejects_wrong_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, pages, expected = prepare_inputs(root, None)
            for label, order, angle, wrong in (
                    ("correct", (0, 1, 2, 3, 4), 0, set()),
                    ("inverted arrow", (0, 1, 2, 3, 4), 180, {"page 1"}),
                    ("swapped statement pages", (0, 3, 2, 1, 4), 0, {"page 2", "page 4"}),
                    ("swapped photos", (4, 1, 2, 3, 0), 0, {"page 1", "page 5"})):
                with self.subTest(label), pymupdf.open() as document:
                    for path, index in (pages[position] for position in order):
                        if index is not None:
                            with pymupdf.open(path) as source:
                                document.insert_pdf(source, from_page=index, to_page=index)
                            continue
                        with Image.open(path) as source:
                            image = ImageOps.exif_transpose(source)
                        image = image.rotate(angle if path.name == "photo A.jpg" else 0)
                        content = io.BytesIO()
                        image.save(content, "PNG")
                        page = document.new_page(width=image.width, height=image.height)
                        page.insert_image(page.rect, stream=content.getvalue())
                    output = root / f"{label}.pdf"
                    document.save(output)
                    errors = page_errors(output, pages, expected)
                    self.assertEqual(wrong, {error.split(":")[0] for error in errors}, errors)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cli", type=Path, required=True, metavar="PATH")
    parser.add_argument("--photo", type=Path, required=True, metavar="PATH")
    parser.add_argument("--revision", required=True, metavar="HASH")
    parser.add_argument("--runs", type=int, default=10)
    options = parser.parse_args()
    options.cli = options.cli.resolve()
    if options.runs < 1 or not options.cli.is_file() or not options.photo.is_file():
        parser.error("need an existing --cli and --photo, and --runs >= 1")
    try:
        with tempfile.TemporaryDirectory(prefix="heic-") as directory:
            report = benchmark(options, Path(directory).resolve())
    except Exception as error:
        print(f"benchmark could not run: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
