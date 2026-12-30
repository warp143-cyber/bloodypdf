"""BENCH-3001-02. Run from a source checkout following docs/71-mixed-submission.md."""

import argparse
import csv
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pymupdf


def assemble(output):
    """Reference for this fixture only. Preserve images and apply A's EXIF rotation."""
    with pymupdf.open("statement.pdf") as source, pymupdf.open() as pdf:
        for name, width, height, rotation, page in [
            ("photo A.jpg", 1200, 600, 270, 1),
            ("B.png", 400, 300, 0, 4),
            ("C.jpg", 1600, 1200, 0, None),
        ]:
            sheet = pdf.new_page(width=width, height=height)
            sheet.insert_image(sheet.rect, filename=name, rotate=rotation)
            if page is not None:
                pdf.insert_pdf(source, from_page=page, to_page=page)
        with Path(output).open("xb") as stream:
            pdf.save(stream, deflate=True, no_new_id=True)


def verify_pages(output):
    from submission import GLYPHS

    with pymupdf.open(output) as pdf:
        if len(pdf) != 5 or [pdf[i].get_text().strip() for i in (1, 3)] != ["S2", "S5"]:
            raise ValueError("Expected five pages with selectable S2 and S5 in order")
        for index, checks in [
            (0, [(120, 60, (255, 0, 0)), (504, 288, (0, 0, 0)), (504, 438, (255, 255, 255))]),
            (2, [(40, 30, (0, 80, 255)), (200, 150, (255, 255, 255))]),
            (4, [(160, 120, (0, 220, 0))]),
        ]:
            pixels = pdf[index].get_pixmap()
            for x, y, color in checks:
                if max(abs(a - b) for a, b in zip(pixels.pixel(x, y), color)) > 48:
                    raise ValueError(f"Wrong marker on page {index + 1} at {x}, {y}")
            if index == 2:
                for i, char in enumerate("R17"):
                    for y, row in enumerate(GLYPHS[char]):
                        for x, bit in enumerate(row):
                            rgb = pixels.pixel(136 + i * 48 + x * 8, 228 + y * 8)
                            if any(abs(c - (0 if bit == "1" else 255)) > 48 for c in rgb):
                                raise ValueError(f"Damaged R17 at {char} cell {x}, {y}")


LIMITS = {"2MB": 2_000_000, "500KB": 500_000, "1MB": 1_000_000,
          "5MB": 5_000_000, "10MB": 10_000_000, "1KB": 1_000}


def measure(binary, folder, arguments, target, trial):
    from stage_one import sha256

    output = folder / f"{target}-{trial}.pdf"
    if target == "assembly":
        command = [sys.executable, "-B", Path(__file__).resolve(), "--assemble", output]
    else:
        command = [binary, "prepare", *arguments, "--target", target, "--output", output, "--json"]
    start = time.perf_counter_ns()
    result = subprocess.run(command, cwd=folder, capture_output=True, timeout=120)
    elapsed = (time.perf_counter_ns() - start) / 1_000_000
    if result.stderr:
        raise ValueError(result.stderr.decode(errors="replace"))
    if target == "assembly":
        result_type = "assembled"
        if result.returncode != 0:
            raise ValueError("Reference assembly failed")
    else:
        report = json.loads(result.stdout)
        limit = LIMITS[target]
        if target in {"1KB", "500KB"}:
            if (result.returncode != 2 or report["outcome"] != "limit_missed" or output.exists()
                    or report["limit_bytes"] != limit or report["actual_bytes"] <= limit):
                raise ValueError(f"Expected a refusal without a file for {target}")
            return trial, target, elapsed, 2, "limit_missed", report["actual_bytes"], ""
        result_type = "saved"
        size = output.stat().st_size
        expected = dict(outcome="saved", path=str(output), page_count=5,
                        actual_bytes=size, limit_bytes=limit, warnings=[])
        if result.returncode != 0 or report != expected or size > limit:
            raise ValueError(f"Wrong result for {target}: {report}")
    verify_pages(output)
    return trial, target, elapsed, result.returncode, result_type, output.stat().st_size, sha256(output)


def main():
    from stage_one import describe, mixed_workload, sha256

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("directory", type=Path, help="new folder for fixtures, outputs and CSV")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    folder = args.directory.resolve()
    folder.mkdir()
    arguments, pages = mixed_workload(folder)
    sources = list(dict.fromkeys(path for path, _ in pages))
    inputs = [describe(path) for path in sources]
    print("Executable SHA-256", sha256(binary))
    print(json.dumps(inputs, indent=2))
    targets = ["assembly", *LIMITS]
    timings = {target: [] for target in targets}
    with (folder / "mixed_submission.csv").open("x", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["trial", "target", "ms", "exit", "outcome", "actual_bytes", "output_sha256"])
        for trial in range(11):
            for target in reversed(targets) if trial % 2 else targets:
                row = measure(binary, folder, arguments, target, trial)
                writer.writerow(row)
                if trial:
                    timings[target].append(row[2])
            if inputs != [describe(path) for path in sources]:
                raise ValueError("A source changed")
    for target, times in timings.items():
        print(target, "ms (median, min, max)", statistics.median(times), min(times), max(times))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--assemble":
        assemble(sys.argv[2])
    else:
        main()
