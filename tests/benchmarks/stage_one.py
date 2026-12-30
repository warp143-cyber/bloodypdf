#!/usr/bin/env python3
"""Measure the Stage 1 CLI workloads from docs/70-benchmarks.md as a JSON report.

Exit codes: 0 all measured runs verified, 1 a check failed, 2 the benchmark could not run.
Set BENCH_REVISION to record the revision the binary was built from.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import PIL
import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, ImageStat

MIXED, MERGE, PHOTOS = "BENCH-3001-02", "BENCH-2001-01", "BENCH-1001-01"
RUN_TIMEOUT_SECONDS = 120
PHOTO_SIZE = (4000, 3000)
THUMB_SIZE = (24, 24)
MAX_MEAN_DIFFERENCE = 32  # Per channel, out of 255. Rejects blank or wrong images.


# Workloads return CLI inputs and each output page's (source, page index), None for photos.
def mixed_workload(root):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures"))
    import submission
    submission.generate(root)
    a, statement, b, c = map(root.joinpath, ("photo A.jpg", "statement.pdf", "B.png", "C.jpg"))
    arguments = [a, "--pages", "2", statement, b, "--pages", "5", statement, c]
    return arguments, [(a, None), (statement, 1), (b, None), (statement, 4), (c, None)]


def merge_workload(root):
    paths = [root / f"text-{number:03}.pdf" for number in range(1, 101)]
    for number, path in enumerate(paths, 1):
        rng = random.Random(number)
        lines = [" ".join(f"{rng.randrange(10**6):06}" for _ in range(8)) for _ in range(40)]
        lines.insert(0, f"PAGE-ID-{number:03}")
        with pymupdf.open() as document:
            document.new_page(width=595, height=842).insert_text((50, 60), lines, fontsize=11)
            document.save(path)
    return paths, [(path, 0) for path in paths]


def photo_workload(root):
    paths = [root / f"photo-{number:02}.jpg" for number in range(1, 21)]
    for number, path in enumerate(paths, 1):
        rng = random.Random(number)
        layers = [Image.frombytes("RGB", size, rng.randbytes(size[0] * size[1] * 3))
                  .resize(PHOTO_SIZE, Image.Resampling.BICUBIC) for size in ((8, 6), (800, 600))]
        image = Image.blend(*layers, 0.25)
        ImageDraw.Draw(image).text((200, 200), f"PHOTO-ID-{number:02}", fill="white",
                                   font=ImageFont.load_default(size=320),
                                   stroke_width=16, stroke_fill="black")
        image.save(path, quality=90)
    return paths, [(path, None) for path in paths]


WORKLOADS = {MIXED: mixed_workload, MERGE: merge_workload, PHOTOS: photo_workload}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describe(path):
    with pymupdf.open(path) if path.suffix == ".pdf" else Image.open(path) as source:
        sizes = ([[page.rect.width, page.rect.height] for page in source]
                 if path.suffix == ".pdf" else [list(source.size)])
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": sha256(path),
            "page_count": len(sizes), "dimensions": sizes}


def is_unchanged(path, before):
    try:
        return describe(path) == before
    except Exception:  # A deleted or corrupt input has changed. Keep the collected samples.
        return False


def page_text(page):
    return " ".join(page.get_text().split())


def expected_content(path, index):
    if index is not None:
        with pymupdf.open(path) as document:
            text = page_text(document[index])
        if not text:
            raise ValueError(f"{path.name} page {index + 1} has no text to verify")
        return text
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    white = Image.new("RGBA", image.size, "white")
    return Image.alpha_composite(white, image).convert("RGB").resize(THUMB_SIZE)


def content_error(page, key, expected, full_resolution):
    if key[1] is not None:
        return None if page_text(page) == expected[key] else "text differs from source"
    images = sorted(page.get_image_info(), key=lambda item: abs(pymupdf.Rect(item["bbox"])))
    if not images:
        return "no image on page"
    largest = images[-1]
    if full_resolution and {largest["width"], largest["height"]} != set(PHOTO_SIZE):
        return f"resolution changed to {largest['width']}x{largest['height']}"
    clip = pymupdf.Rect(largest["bbox"]) * page.rotation_matrix & page.rect
    pixels = page.get_pixmap(clip=clip, alpha=False)
    rendered = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
    rendered = rendered.resize(THUMB_SIZE)
    distances = {
        source: statistics.mean(ImageStat.Stat(ImageChops.difference(rendered, thumb)).mean)
        for source, thumb in expected.items() if source[1] is None}
    wrong = distances[key] > min(MAX_MEAN_DIFFERENCE, *distances.values())
    return f"image does not match {key[0].name}" if wrong else None


def page_errors(output, pages, expected, full_resolution):
    with pymupdf.open(output) as document:
        if len(document) != len(pages):
            return [f"reopened page count {len(document)}, expected {len(pages)}"]
        errors = [content_error(page, key, expected, full_resolution)
                  for page, key in zip(document, pages)]
    return [f"page {number}: {error}" for number, error in enumerate(errors, 1) if error]


def result_errors(sample, stdout, output, page_count, limit):
    try:
        result = sample["result"] = json.loads(stdout)
    except ValueError:
        result = None
    if output.is_file():
        sample.update(output_bytes=output.stat().st_size, output_sha256=sha256(output))
    if sample["return_code"] != 0:
        leftover = ["failed run left a file at the destination"] if output.exists() else []
        return [f"exit code {sample['return_code']}, expected 0", *leftover]
    if not isinstance(result, dict) or not output.is_file():
        return ["exit code 0 without one JSON object and an output file"]
    size = sample["output_bytes"]
    wanted = dict(outcome="saved", path=str(output), page_count=page_count, actual_bytes=size,
                  limit_bytes=limit)
    # Compare types too, because 5.0 == 5 and True == 1 in Python.
    errors = [f"JSON {key} is {result.get(key, 'missing')!r}, expected {value!r}"
              for key, value in wanted.items()
              if key not in result or (type(result[key]), result[key]) != (type(value), value)]
    keys, warnings = sorted({*wanted, "warnings"}), result.get("warnings")
    checks = {f"JSON keys are {sorted(result)}, expected {keys}": sorted(result) == keys,
              "JSON warnings is not a list of strings": isinstance(warnings, list)
              and all(isinstance(warning, str) for warning in warnings),
              f"output is over {limit} bytes": limit is None or size <= limit}
    return errors + [message for message, passed in checks.items() if not passed]


def run_once(command, root, pages, expected, limit, full_resolution):
    sample = {"return_code": None}
    with tempfile.TemporaryDirectory(dir=root) as directory:
        output = Path(directory) / "upload copy.pdf"
        arguments = [*command, "--output", str(output), "--json"]
        started = time.perf_counter()
        try:
            process = subprocess.run(arguments, cwd=directory, stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=RUN_TIMEOUT_SECONDS)
            sample["seconds"] = time.perf_counter() - started
            sample.update(return_code=process.returncode,
                          stderr=process.stderr.decode(errors="replace")[-2000:])
            errors = result_errors(sample, process.stdout, output, len(pages), limit)
            if process.returncode == 0 and output.is_file():
                errors += page_errors(output, pages, expected, full_resolution)
        except Exception as error:  # A timeout or malformed PDF is a failed sample.
            sample.setdefault("seconds", time.perf_counter() - started)
            errors = [f"{type(error).__name__}: {error}"]
    return {**sample, "errors": errors, "ok": not errors}


def environment(root, binary):
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10)
    memory = (os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
              if hasattr(os, "sysconf") else None)
    return {"revision": os.environ.get("BENCH_REVISION") or None,
            "binary_version": version.stdout.strip() if version.returncode == 0 else None,
            "binary_sha256": sha256(binary), "os": platform.platform(),
            "cpu": platform.processor() or platform.machine(), "cpu_count": os.cpu_count(),
            "memory_bytes": memory, "free_disk_bytes": shutil.disk_usage(root).free,
            "python": platform.python_version(), "pymupdf": pymupdf.VersionBind,
            "pillow": PIL.__version__, "power_mode": None, "build_flags": None}


def benchmark(options, binary, root, target, limit):
    arguments, pages = WORKLOADS[options.case](Path(tempfile.mkdtemp(dir=root)))
    expected = {key: expected_content(*key) for key in pages}
    sources = list(dict.fromkeys(path for path, _ in pages))
    inputs = [describe(path) for path in sources]
    arguments += ["--target", target] if target else []
    command = [str(binary), "prepare", *map(str, arguments)]
    report = {"case": options.case, "date": datetime.now(timezone.utc).isoformat(),
              "environment": environment(root, binary), "inputs": inputs,
              "settings": {"runs": options.runs, "warmups": options.warmups, "target": target,
                           "limit_bytes": limit, "timeout_seconds": RUN_TIMEOUT_SECONDS,
                           "expected_page_count": len(pages), "arguments": command[1:]}}
    for name, repeats in (("warmups", options.warmups), ("samples", options.runs)):
        report[name] = [run_once(command, root, pages, expected, limit, options.case == PHOTOS)
                        for _ in range(repeats)]
    times = [sample["seconds"] for sample in report["samples"] if sample["ok"]]
    report["summary"] = {
        "attempts": options.runs, "successful": len(times), "failed": options.runs - len(times),
        "median_seconds": statistics.median(times) if times else None,
        "range_seconds": [min(times), max(times)] if times else None}
    report["inputs_unchanged"] = all(map(is_unchanged, sources, inputs))
    report["ok"] = report["inputs_unchanged"] and len(times) == options.runs
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, metavar="PATH")
    parser.add_argument("--case", choices=WORKLOADS, required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--target", default="2MB", help=f"whole KB or MB, only for {MIXED}")
    options = parser.parse_args()
    binary = options.binary.resolve()
    size = re.fullmatch(r"([1-9][0-9]*)(KB|MB)", options.target)
    if options.runs < 1 or options.warmups < 0 or not size or not binary.is_file():
        parser.error("need an existing --binary, --runs >= 1, --warmups >= 0, --target like 2MB")
    limit = int(size[1]) * {"KB": 1000, "MB": 1_000_000}[size[2]]
    target, limit = (options.target, limit) if options.case == MIXED else (None, None)
    try:
        with tempfile.TemporaryDirectory(prefix="stage-one-") as directory:
            report = benchmark(options, binary, Path(directory).resolve(), target, limit)
    except Exception as error:
        print(f"benchmark could not run: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
