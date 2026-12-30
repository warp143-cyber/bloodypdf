#!/usr/bin/env python3
r"""Compare two desktop replay builds importing several files at once, as a JSON report.

    python3 -B tests/benchmarks/desktop_import.py --before /abs/old/replay \
        --after /abs/new/replay [--sets 1] [--runs 5]

Each binary is the desktop entry linked with tests/fixtures/desktop_host.c. One run sets the
target, adds every file in a single selection, saves a copy and quits. A set is the five pages
A, S2, B, S5, C with 2 MB of target. This is not a release gate, and timings from different
machines must not be compared.

Exit codes: 0 all runs verified, 1 a check failed, 2 the benchmark could not run. Differing
output between the builds is reported under "equality" and does not change the exit code.
Check the verifier alone, without a replay binary:
    python3 -B -m unittest discover -s tests/benchmarks -p desktop_import.py
"""
import argparse
import hashlib
import io
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures"))

import heic
import stage_one
import submission

PATTERN = ("photo A.jpg", "s2.pdf", "B.png", "s5.pdf", "C.jpg")
STATEMENTS = {"s2.pdf": ("S2", 1), "s5.pdf": ("S5", 4)}  # Label and index in statement.pdf.
MEGABYTES_PER_SET, BYTES_PER_MEGABYTE = 2, 1_000_000
OUTPUT_NAME = "saved copy.pdf"
TIMEOUT_SECONDS = 300
VECTOR_TOLERANCE = 8  # Per channel, out of 255. Imported pages must not be re-encoded.
PHOTO_TOLERANCE = 32  # Per thumbnail channel, out of 255. Allows for lossy photo encoding.
CAVEAT = ("Timings cover the whole replay process: launch, import, fitting to the target, save, "
          "and writing every preview as hex to a discarded stdout. A build that sends fewer "
          "previews also saves that serialization, which the installed app does not perform. "
          "Not a release gate. Do not compare timings from different machines.")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_inputs(root):
    """Generate the synthetic files once, so both builds read the same bytes."""
    submission.generate(root)
    with pymupdf.open(root / "statement.pdf") as statement:
        for name, (_, index) in STATEMENTS.items():
            with pymupdf.open() as selected:
                selected.insert_pdf(statement, from_page=index, to_page=index)
                (root / name).write_bytes(selected.tobytes(no_new_id=True))
    return [root / name for name in PATTERN]


def replay_script(inputs, sets):
    """Return host actions that import every file as one selection."""
    files = list(inputs) * sets
    lines = [f"target\t{MEGABYTES_PER_SET * sets}MB",
             *(f"add-more\t{path}" for path in files[:-1]),
             f"add\t{files[-1]}", f"save\t{OUTPUT_NAME}", "quit"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def page_image(page):
    pixels = page.get_pixmap(alpha=False)
    return Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)


def reference_images(root):
    """Return each statement page at full size and each photo as a small thumbnail."""
    images = {}
    for name in PATTERN:
        if name in STATEMENTS:
            with pymupdf.open(root / name) as document:
                images[name] = page_image(document[0])
        else:
            images[name] = stage_one.expected_content(root / name, None)
    return images


def identity_errors(page, image, name, references):
    """Check one page's size, text, photo markers and whole visible content."""
    label = STATEMENTS[name][0] if name in STATEMENTS else ""
    errors = heic.layout_errors(page, "statement.pdf" if label else name)
    text = page.get_text().strip()
    if text != label:
        errors.append(f"text is {text[:80]!r}, expected {label!r}")
    if not errors:
        actual = image if label else image.resize(stage_one.THUMB_SIZE)
        extrema = ImageChops.difference(actual, references[name]).getextrema()
        # The worst pixel, not the mean, so that damage to a small area is not averaged away.
        worst = max(high for _, high in extrema)
        if worst > (VECTOR_TOLERANCE if label else PHOTO_TOLERANCE):
            errors.append(f"{label or name} content differs from its source by {worst}")
    return errors


def inspect_pages(output, sets, references):
    """Return the errors in a saved PDF and one digest of all its rendered pages."""
    names, errors, digest = PATTERN * sets, [], hashlib.sha256()
    with pymupdf.open(output) as document:
        if len(document) != len(names):
            errors.append(f"reopened page count {len(document)}, expected {len(names)}")
        for number, (page, name) in enumerate(zip(document, names), 1):
            image = page_image(page)
            digest.update(f"{image.width}x{image.height}\n".encode())
            digest.update(image.tobytes())
            errors += [f"page {number}: {error}"
                       for error in identity_errors(page, image, name, references)]
    return errors, digest.hexdigest()


def inspect_run(sample, work, sets, references):
    """Record the saved copy in the sample and return everything wrong with the run."""
    errors = []
    if sample["return_code"] != 0:
        errors.append(f"exit code {sample['return_code']}")
    extra = sorted(path.name for path in work.iterdir() if path.name != OUTPUT_NAME)
    if extra:
        errors.append(f"unexpected files: {extra}")
    output = work / OUTPUT_NAME
    if not output.is_file():
        return [*errors, "no saved copy: an import or save failed, or the target was missed"]
    sample.update(output_bytes=output.stat().st_size, output_sha256=sha256(output))
    limit = MEGABYTES_PER_SET * sets * BYTES_PER_MEGABYTE
    if sample["output_bytes"] > limit:
        errors.append(f"saved {sample['output_bytes']} bytes, over the limit of {limit}")
    found, sample["pages_sha256"] = inspect_pages(output, sets, references)
    return errors + found


def measure(executable, root, digests, sets, references):
    """Time one replay process, then verify its saved copy outside the timed section."""
    sample = {"return_code": None}
    script = replay_script(digests, sets)
    with tempfile.TemporaryDirectory(dir=root) as directory:
        work, scratch = Path(directory) / "work", Path(directory) / "scratch"
        work.mkdir()
        scratch.mkdir()
        environment = {**os.environ, **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(scratch))}
        started = time.perf_counter()
        try:
            process = subprocess.run(
                [str(executable)], cwd=work, env=environment, input=script,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS)
            sample["seconds"] = time.perf_counter() - started
            sample.update(return_code=process.returncode,
                          stderr=process.stderr.decode(errors="replace")[-2000:])
            errors = inspect_run(sample, work, sets, references)
        except Exception as error:  # A timeout or malformed PDF is a failed attempt.
            sample.setdefault("seconds", time.perf_counter() - started)
            errors = [f"{type(error).__name__}: {error}"]
    errors += [f"input changed: {path.name}" for path, digest in digests.items()
               if not path.is_file() or sha256(path) != digest]
    return {**sample, "errors": errors, "ok": not errors}


def run_order(runs):
    """Alternate which build goes first, so drift does not favor either one."""
    return [("before", "after") if index % 2 == 0 else ("after", "before")
            for index in range(runs)]


def summarize(samples):
    times = [sample["seconds"] for sample in samples if sample["ok"]]
    return {"attempts": len(samples), "successful": len(times),
            "raw_seconds": [sample["seconds"] for sample in samples],
            "median_seconds": statistics.median(times) if times else None,
            "range_seconds": [min(times), max(times)] if times else None}


def equality(attempts):
    """Compare saved bytes and rendered pages separately, warmups included."""
    result = {}
    for field in ("output_sha256", "pages_sha256"):
        seen = {name: {sample.get(field) for sample in samples}
                for name, samples in attempts.items()}
        stable = {name: len(values) == 1 and None not in values
                  for name, values in seen.items()}
        result[field] = {"before_repeatable": stable["before"],
                         "after_repeatable": stable["after"],
                         "before_equals_after": all(stable.values())
                         and seen["before"] == seen["after"]}
    return result


def benchmark(options, root):
    fixtures = root / "inputs"
    fixtures.mkdir()
    digests = {path: sha256(path) for path in prepare_inputs(fixtures)}
    references = reference_images(fixtures)
    executables = {"before": options.before, "after": options.after}
    hashes = {name: sha256(path) for name, path in executables.items()}

    def attempt(name):
        return measure(executables[name], root, digests, options.sets, references)

    warmups = {name: attempt(name) for name in executables}
    samples = {name: [] for name in executables}
    order = run_order(options.runs)
    for pair in order:
        for name in pair:
            samples[name].append(attempt(name))
    summary = {name: summarize(values) for name, values in samples.items()}
    medians = [summary[name]["median_seconds"] for name in ("before", "after")]
    attempts = {name: [warmups[name], *samples[name]] for name in executables}
    unchanged = all(sha256(path) == hashes[name] for name, path in executables.items())
    return {
        "case": "desktop multi-file import", "date": datetime.now(timezone.utc).isoformat(),
        "caveat": CAVEAT,
        "environment": {"platform": platform.platform(), "machine": platform.machine(),
                        "cpus": os.cpu_count(), "python": platform.python_version(),
                        "pymupdf": pymupdf.VersionBind},
        "flags": {"sets": options.sets, "runs": options.runs},
        "settings": {"warmups": 1, "pages": len(PATTERN) * options.sets, "order": order,
                     "limit_bytes": MEGABYTES_PER_SET * options.sets * BYTES_PER_MEGABYTE,
                     "timeout_seconds": TIMEOUT_SECONDS},
        "executables": {name: {"bytes": path.stat().st_size, "sha256": hashes[name]}
                        for name, path in executables.items()},
        "inputs": [{"name": path.name, "bytes": path.stat().st_size, "sha256": digest}
                   for path, digest in digests.items()],
        "warmup": warmups, "samples": samples, "summary": summary,
        "after_to_before_ratio": medians[1] / medians[0] if all(medians) else None,
        "equality": equality(attempts), "executables_unchanged": unchanged,
        "ok": unchanged and all(sample["ok"] for values in attempts.values()
                                for sample in values)}


class VerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.root = Path(holder.name).resolve()
        cls.fixtures = cls.root / "inputs"
        cls.fixtures.mkdir()
        cls.inputs = prepare_inputs(cls.fixtures)
        cls.references = reference_images(cls.fixtures)

    def save_pages(self, names, damage=None):
        """Save a PDF of the named inputs. "bare S5" is that page without its drawing.

        Damage maps a photo name to the pixel boxes to paint white.
        """
        output = self.root / "candidate.pdf"
        with pymupdf.open() as document:
            for name in names:
                if name == "bare S5":
                    document.new_page(width=612, height=792).insert_text((72, 100), "S5")
                elif name in STATEMENTS:
                    with pymupdf.open(self.fixtures / name) as source:
                        document.insert_pdf(source)
                else:
                    content = io.BytesIO()
                    with Image.open(self.fixtures / name) as source:
                        image = ImageOps.exif_transpose(source)
                        for box in (damage or {}).get(name, ()):
                            image.paste("white", box)
                        image.save(content, "PNG")
                    page = document.new_page(width=image.width, height=image.height)
                    page.insert_image(page.rect, stream=content.getvalue())
            document.save(output)
        return output

    def test_accepts_the_pattern_and_rejects_wrong_pages(self):
        a, s2, b, s5, c = PATTERN
        for label, names, sets, wrong in (
                ("one set", PATTERN, 1, set()),
                ("two sets", PATTERN * 2, 2, set()),
                ("missing page", (a, s2, b, s5), 1, {"reopened page count 4, expected 5"}),
                ("swapped statements",(a, s5, b, s2, c), 1, {"page 2", "page 4"}),
                ("swapped photos", (c, s2, b, s5, a), 1, {"page 1", "page 5"}),
                ("lost drawing", (a, s2, b, "bare S5", c), 1, {"page 4"})):
            with self.subTest(label):
                errors, _ = inspect_pages(self.save_pages(names), sets, self.references)
                self.assertEqual(wrong, {error.split(":")[0] for error in errors}, errors)

    def test_rejects_damaged_photos_that_keep_every_marker(self):
        a, _, _, _, c = PATTERN
        for label, damage, wrong in (
                ("white page with its green corner",
                 {c: [(240, 0, 1600, 1200), (0, 180, 240, 1200)]}, ["page 5"]),
                ("small white patches",
                 {a: [(900, 400, 1100, 550)], c: [(800, 600, 1200, 900)]}, ["page 1", "page 5"])):
            with self.subTest(label):
                output = self.save_pages(PATTERN, damage)
                errors, _ = inspect_pages(output, 1, self.references)
                self.assertEqual(wrong, [error.split(":")[0] for error in errors], errors)
                for error in errors:  # Markers and size passed, so only the content check failed.
                    self.assertIn("content differs from its source", error)

    def test_script_is_one_selection_with_a_scaled_target(self):
        lines = replay_script(self.inputs, 2).decode("utf-8").splitlines()
        self.assertEqual("target\t4MB", lines[0])
        self.assertEqual(["add-more"] * 9 + ["add", "save", "quit"],
                         [line.split("\t")[0] for line in lines[1:]])
        self.assertEqual([str(path) for path in self.inputs * 2],
                         [line.split("\t")[1] for line in lines[1:11]])

    def test_failed_process_is_not_a_verified_run(self):
        # Python stands in for a replay binary and rejects the script on its standard input.
        digests = {path: sha256(path) for path in self.inputs}
        sample = measure(Path(sys.executable), self.root, digests, 1, self.references)
        self.assertFalse(sample["ok"])
        self.assertEqual(1, sample["return_code"], sample)
        self.assertIsNone(summarize([sample])["median_seconds"])

    def test_equality_separates_bytes_from_rendered_pages(self):
        old = {"output_sha256": "one", "pages_sha256": "same"}
        new = {"output_sha256": "two", "pages_sha256": "same"}
        result = equality({"before": [old, old], "after": [new, new]})
        self.assertFalse(result["output_sha256"]["before_equals_after"])
        self.assertTrue(result["pages_sha256"]["before_equals_after"])
        failed = equality({"before": [{}], "after": [{}]})
        self.assertFalse(failed["pages_sha256"]["before_equals_after"])


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", type=Path, required=True, metavar="PATH")
    parser.add_argument("--after", type=Path, required=True, metavar="PATH")
    parser.add_argument("--sets", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--runs", type=int, default=5)
    options = parser.parse_args()
    for path in (options.before, options.after):
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            parser.error(f"need an absolute path to an executable file: {path}")
    if options.runs < 1:
        parser.error("--runs must be at least 1")
    try:
        with tempfile.TemporaryDirectory(prefix="desktop-import-") as directory:
            report = benchmark(options, Path(directory).resolve())
    except Exception as error:
        print(f"benchmark could not run: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
