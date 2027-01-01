"""TEST-3001-01 to TEST-3001-03: exercise the built CLI and its file protections.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_submission.py
"""

import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tests" / "fixtures"))

import submission  # noqa: E402

TIMEOUT_SECONDS = 120
EXIT_CODES = {"saved": 0, "limit_missed": 2, "invalid_input": 3, "output_error": 4}
RESULT_KEYS = {
    "saved": {"outcome", "path", "page_count", "actual_bytes", "limit_bytes", "warnings"},
    "limit_missed": {"outcome", "actual_bytes", "limit_bytes"},
    "invalid_input": {"outcome", "reason", "path"},
    "output_error": {"outcome", "reason", "path"},
}
PHOTOS = ("photo A.jpg", "B.png", "C.jpg")
UPLOAD_INPUTS = (
    "photo A.jpg", "--pages", "2", "statement.pdf", "B.png",
    "--pages", "5", "statement.pdf", "C.jpg",
)
RUNS_UNPRIVILEGED = hasattr(os, "geteuid") and os.geteuid() != 0


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key in JSON result")
    return result


def thumbnail(image):
    """Flatten onto white and shrink so rendered pages and sources compare."""
    upright = ImageOps.exif_transpose(image).convert("RGBA")
    flat = Image.new("RGBA", upright.size, "white")
    flat.alpha_composite(upright)
    return flat.convert("RGB").resize((24, 24)).tobytes()


def page_thumbnail(page):
    """Render only the area covered by the largest image on the page."""
    boxes = [pymupdf.Rect(item["bbox"]) for item in page.get_image_info()]
    if not boxes:
        raise AssertionError(f"page {page.number + 1} contains no image")
    area = max(boxes, key=lambda box: box.width * box.height) * page.rotation_matrix
    pixels = page.get_pixmap(clip=area, alpha=False)
    return thumbnail(Image.open(io.BytesIO(pixels.tobytes("png"))))


def difference(left, right):
    return sum(abs(one - two) for one, two in zip(left, right))


class SubmissionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        name = "bloodypdf.exe" if os.name == "nt" else "bloodypdf"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "cli" / name
        if not cls.executable.is_file():
            raise FileNotFoundError(cls.executable)
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-fixtures-")
        cls.addClassCleanup(holder.cleanup)
        cls.fixtures = Path(holder.name).resolve()
        submission.generate(cls.fixtures)

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-test-")
        self.addCleanup(holder.cleanup)
        root = Path(holder.name).resolve()
        self.work = root / "work"
        self.scratch = root / "scratch"
        self.scratch.mkdir()
        shutil.copytree(self.fixtures, self.work)
        self.protected = {path: digest(path) for path in self.files()}

    def tearDown(self):
        # A32 and A100: every test compares all sources and occupied files.
        for path, expected in self.protected.items():
            self.assertTrue(path.is_file(), f"{path.name} disappeared")
            self.assertEqual(expected, digest(path), f"{path.name} changed")

    def files(self):
        return {path for path in self.work.rglob("*") if path.is_file()}

    def protect(self, name, content):
        path = self.work / name
        path.write_bytes(content)
        self.protected[path] = digest(path)
        return path

    def start(self, *arguments):
        environment = dict(os.environ)
        environment.update({key: str(self.scratch) for key in ("TMPDIR", "TMP", "TEMP")})
        process = subprocess.Popen(
            [str(self.executable), *arguments], cwd=self.work, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def finish(self, process):
        stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        return process.returncode, stdout, stderr.decode("utf-8", "replace")

    def result(self, process, outcome=None):
        """Parse all of stdout as one object and check its section 4.3 contract."""
        code, stdout, stderr = self.finish(process)
        try:
            value = json.loads(stdout.decode("utf-8"), object_pairs_hook=unique_object)
        except ValueError as error:
            self.fail(f"exit {code}, invalid JSON: {error}\n{stdout!r}\n{stderr}")
        self.assertIsInstance(value, dict)
        self.assertIn(value.get("outcome"), EXIT_CODES)
        if outcome is not None:
            self.assertEqual(outcome, value["outcome"], f"{value}\n{stderr}")
        self.assertEqual(EXIT_CODES[value["outcome"]], code, stderr)
        self.assertEqual(RESULT_KEYS[value["outcome"]], set(value))
        return value

    def prepare(self, *arguments, output="output.pdf", outcome="saved"):
        process = self.start("prepare", *arguments, "--output", output, "--json")
        value = self.result(process, outcome)
        if outcome == "saved":
            self.assert_saved(value, output)
        return value

    def assert_saved(self, value, output):
        saved = self.work / output
        self.assert_same_path(output, value["path"])
        self.assertIs(int, type(value["page_count"]))
        self.assertIs(int, type(value["actual_bytes"]))
        self.assertIsInstance(value["warnings"], list)
        self.assertEqual(saved.stat().st_size, value["actual_bytes"])
        with pymupdf.open(saved) as document:
            self.assertEqual(document.page_count, value["page_count"])

    def assert_same_path(self, expected, actual):
        # The contract does not say whether output paths are echoed or absolute.
        self.assertIsInstance(actual, str)
        self.assertEqual((self.work / expected).resolve(), (self.work / actual).resolve())

    def assert_new_files(self, *names):
        expected = {self.work / name for name in names}
        self.assertEqual(expected, self.files() - set(self.protected))
        self.assertEqual([], list(self.scratch.rglob("*")), "temporary files leaked")

    def assert_words(self, name, expected):
        with pymupdf.open(self.work / name) as document:
            texts = [page.get_text() for page in document]
        actual = [re.findall(r"\b(?:ALPHA|BETA|GAMMA)\b", text) for text in texts]
        self.assertEqual([[word] for word in expected], actual)


class UploadTests(SubmissionCase):
    """TEST-3001-01: the mixed upload and its reopened result."""

    def upload(self):
        return self.prepare(*UPLOAD_INPUTS, "--target", "2MB", output="upload copy.pdf")

    def test_a22_a23_a24_a89_upload_result_matches_saved_file(self):
        value = self.upload()
        self.assertEqual(5, value["page_count"])
        self.assertEqual(2_000_000, value["limit_bytes"])
        self.assertIs(int, type(value["limit_bytes"]))
        self.assertLessEqual((self.work / "upload copy.pdf").stat().st_size, 2_000_000)
        self.assert_new_files("upload copy.pdf")

    def test_a88_upload_order_and_statement_text(self):
        self.upload()
        sources = {}
        for name in PHOTOS:
            with Image.open(self.work / name) as image:
                sources[name] = thumbnail(image)
        with pymupdf.open(self.work / "upload copy.pdf") as output:
            self.assertEqual(5, output.page_count)
            for index, expected in zip((0, 2, 4), PHOTOS):
                actual = page_thumbnail(output[index])
                nearest = min(sources, key=lambda name: difference(actual, sources[name]))
                self.assertEqual(expected, nearest, f"page {index + 1}")
            with pymupdf.open(self.work / "statement.pdf") as statement:
                for index, original, label in ((1, 1, "S2"), (3, 4, "S5")):
                    text = output[index].get_text()
                    self.assertRegex(text, rf"\b{label}\b")
                    # Equal text also covers the small-print reference code.
                    self.assertEqual(statement[original].get_text().split(), text.split())

    def test_a90_met_target_keeps_jpeg_bytes(self):
        self.prepare("photo A.jpg", "C.jpg", "--target", "100MB")
        with pymupdf.open(self.work / "output.pdf") as document:
            for page, name in zip(document, ("photo A.jpg", "C.jpg"), strict=True):
                streams = [document.xref_stream_raw(item[0]) for item in page.get_images()]
                self.assertIn((self.work / name).read_bytes(), streams, name)

    def test_a99_max_edge_bounds_photo(self):
        photo = io.BytesIO()
        Image.linear_gradient("L").resize((1200, 600)).convert("RGB").save(photo, "JPEG")
        self.protect("wide.jpg", photo.getvalue())
        self.prepare("wide.jpg", "--max-edge", "600")
        with pymupdf.open(self.work / "output.pdf") as document:
            sizes = [(item["width"], item["height"]) for item in document[0].get_image_info()]
        self.assertEqual([(600, 300)], sizes)

    def test_output_path_with_spaces_quote_and_unicode(self):
        name = "it's an üpload copy.pdf"
        self.prepare("a.pdf", output=name)
        self.assert_new_files(name)


class PageTests(SubmissionCase):
    """TEST-3001-02: merge, extraction and splitting."""

    def test_a05_merge_keeps_source_order_without_limit(self):
        value = self.prepare("a.pdf", "b.pdf", output="merged.pdf")
        self.assertIsNone(value["limit_bytes"])
        self.assert_words("merged.pdf", ["ALPHA", "BETA", "GAMMA"])
        self.assert_new_files("merged.pdf")

    def test_a07_selection_keeps_order_and_repeats(self):
        self.prepare("--pages", "2,1,2", "a.pdf")
        self.assert_words("output.pdf", ["BETA", "ALPHA", "BETA"])

    def test_selection_applies_only_to_next_pdf(self):
        self.prepare("--pages", "2", "a.pdf", "a.pdf")
        self.assert_words("output.pdf", ["BETA", "ALPHA", "BETA"])

    def test_a06_split_before_page_three(self):
        self.prepare("a.pdf", "b.pdf", output="merged.pdf")
        process = self.start("split", "merged.pdf", "--before", "3", "--output-dir", "parts")
        code, _, stderr = self.finish(process)
        self.assertEqual(0, code, stderr)
        self.assert_words("parts/part-1.pdf", ["ALPHA", "BETA"])
        self.assert_words("parts/part-2.pdf", ["GAMMA"])
        self.assert_new_files("merged.pdf", "parts/part-1.pdf", "parts/part-2.pdf")

    def test_split_missing_source_creates_no_directory(self):
        process = self.start("split", "absent.pdf", "--before", "3", "--output-dir", "parts")
        code, _, stderr = self.finish(process)
        self.assertEqual(3, code, stderr)
        self.assertFalse((self.work / "parts").exists())
        self.assert_new_files()

    def test_split_refuses_occupied_directory(self):
        (self.work / "parts").mkdir()
        self.protect("parts/part-1.pdf", b"unrelated content")
        process = self.start("split", "a.pdf", "--before", "2", "--output-dir", "parts")
        code, _, stderr = self.finish(process)
        self.assertEqual(4, code, stderr)
        self.assert_new_files()


class RefusalTests(SubmissionCase):
    """TEST-3001-03: misses, bad input, protected destinations and recovery."""

    def assert_refused(self, value, reason, path):
        self.assertEqual(reason, value["reason"])
        self.assert_same_path(path, value["path"])

    def assert_missed(self, value, limit=1000):
        self.assertIs(int, type(value["actual_bytes"]))
        self.assertIs(int, type(value["limit_bytes"]))
        self.assertEqual(limit, value["limit_bytes"])
        self.assertGreater(value["actual_bytes"], limit)
        self.assert_new_files()

    def test_a25_a28_a78_impossible_statement_target(self):
        value = self.prepare("statement.pdf", "--target", "1KB", outcome="limit_missed")
        self.assert_missed(value)

    def test_quality_floor_miss_publishes_nothing(self):
        options = ("--quality-floor", "70", "--target", "1KB")
        self.assert_missed(self.prepare("photo A.jpg", *options, outcome="limit_missed"))

    def test_a80_quality_floor_miss_then_lower_floor_succeeds(self):
        pixels = random.Random(42).randbytes(220 * 220 * 3)
        photo = io.BytesIO()
        Image.frombytes("RGB", (220, 220), pixels).save(photo, "JPEG", quality=98)
        self.protect("noise.jpg", photo.getvalue())
        options = ("noise.jpg", "--target", "35000B", "--quality-floor")
        self.assert_missed(self.prepare(*options, "85", outcome="limit_missed"), 35_000)
        value = self.prepare(*options, "70")
        self.assertEqual((1, 35_000), (value["page_count"], value["limit_bytes"]))
        self.assertLessEqual(value["actual_bytes"], 35_000)
        self.assert_new_files("output.pdf")

    def test_a08_a09_a26_a77_named_input_errors(self):
        cases = (
            (("--pages", "3", "a.pdf"), "page_missing", "a.pdf"),
            (("--pages", "1,3", "a.pdf"), "page_missing", "a.pdf"),
            (("locked.pdf",), "unsupported_pdf", "locked.pdf"),
            (("absent.pdf",), "file_missing", "absent.pdf"),
            (("a.pdf", "absent.pdf"), "file_missing", "absent.pdf"),
        )
        for arguments, reason, path in cases:
            with self.subTest(arguments=arguments):
                value = self.prepare(*arguments, outcome="invalid_input")
                self.assertEqual((reason, path), (value["reason"], value["path"]))
                self.assert_new_files()

    def test_broken_inputs_are_named(self):
        # The assigned contract names no reason code for damaged files.
        for name in ("broken.jpg", "broken.png", "broken.pdf"):
            with self.subTest(name=name):
                value = self.prepare("a.pdf", name, outcome="invalid_input")
                self.assertEqual(name, value["path"])
                self.assertIsInstance(value["reason"], str)
                self.assertTrue(value["reason"])
                self.assert_new_files()

    def test_a27_a30_a100_existing_file_is_kept(self):
        self.protect("occupied.pdf", b"unrelated content")
        value = self.prepare("a.pdf", output="occupied.pdf", outcome="output_error")
        self.assert_refused(value, "already_exists", "occupied.pdf")
        self.assert_new_files()

    def test_a29_source_alias_is_refused(self):
        linked = self.work / "linked.pdf"
        os.link(self.work / "a.pdf", linked)
        self.protected[linked] = digest(linked)
        names = ["a.pdf", os.path.join(".", "a.pdf"), "linked.pdf"]
        if os.name != "nt":
            symbolic = self.work / "symbolic.pdf"
            symbolic.symlink_to("a.pdf")
            self.protected[symbolic] = digest(symbolic)
            names.append("symbolic.pdf")
        for name in names:
            with self.subTest(output=name):
                value = self.prepare("a.pdf", "b.pdf", output=name, outcome="output_error")
                self.assertEqual("source_alias", value["reason"])
                self.assertTrue(os.path.samefile(self.work / "a.pdf", self.work / value["path"]))
                self.assert_new_files()

    def test_a79_a102_failed_write_then_retry(self):
        # A regular file as parent fails on every platform, even for root.
        self.protect("blocked", b"not a directory")
        output = os.path.join("blocked", "output.pdf")
        value = self.prepare("a.pdf", output=output, outcome="output_error")
        self.assert_refused(value, "write_failed", output)
        self.assert_new_files()
        self.prepare("a.pdf", output="retry.pdf")
        self.assert_words("retry.pdf", ["ALPHA", "BETA"])
        self.assert_new_files("retry.pdf")

    @unittest.skipUnless(RUNS_UNPRIVILEGED, "needs POSIX permissions and a non-root user")
    def test_a79_denied_directory(self):
        denied = self.work / "denied"
        denied.mkdir()
        denied.chmod(0o500)
        self.addCleanup(denied.chmod, 0o700)
        output = os.path.join("denied", "output.pdf")
        value = self.prepare("a.pdf", output=output, outcome="output_error")
        self.assert_refused(value, "write_failed", output)
        self.assert_new_files()

    def test_a33_two_writers_have_one_winner(self):
        winners = []
        sources = (("a.pdf", ["ALPHA", "BETA"]), ("b.pdf", ["GAMMA"]))
        for attempt in range(5):
            output = f"race-{attempt}.pdf"
            options = ("--output", output, "--json")
            processes = [self.start("prepare", source, *options) for source, _ in sources]
            values = [self.result(process) for process in processes]
            outcomes = [value["outcome"] for value in values]
            self.assertEqual(["output_error", "saved"], sorted(outcomes), values)
            winner = outcomes.index("saved")
            self.assert_saved(values[winner], output)
            self.assert_refused(values[1 - winner], "already_exists", output)
            self.assert_words(output, sources[winner][1])
            winners.append(output)
            self.assert_new_files(*winners)

    def test_a32_termination_never_exposes_partial_output(self):
        # A truncated PDF can reopen with all five pages after automatic repair.
        control = self.prepare(*UPLOAD_INPUTS, "--target", "2MB", output="complete.pdf")
        self.assertEqual(control["page_count"], 5)
        expected = digest(self.work / "complete.pdf")
        for delay in (0.0, 0.02, 0.1):
            output = f"stopped-{delay}.pdf"
            options = ("--target", "2MB", "--output", output, "--json")
            process = self.start("prepare", *UPLOAD_INPUTS, *options)
            time.sleep(delay)
            process.kill()
            process.communicate(timeout=TIMEOUT_SECONDS)
            if (self.work / output).exists():
                self.assertEqual(digest(self.work / output), expected, output)
                with pymupdf.open(self.work / output) as document:
                    self.assertEqual(5, document.page_count)
