"""Give HEIC and WebP photos to the CLI, desktop and standalone consumer (A43 to A45, A106).

Run with BLOODYPDF_CODEC_OUT set to the folder that contains cli/bloodypdf, desktop/replay
and photo_consumer, all linked with the optional photo decoder:
    python3 -B -m unittest discover -s tests/integration -p test_optional_photos.py

Set BLOODYPDF_HEIC_FIXTURES to the folder that contains rotated-64x48.heic to include HEIC.
Set BLOODYPDF_HEIC_ARROW to the absolute path of "photo A.jpg" as a HEIC file that stores its
pixels sideways and turns them upright with a rotation property, to check the visible arrow.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

import test_desktop
from test_desktop_photos import LOSSY_WARNING
from test_submission import (
    REPOSITORY, TIMEOUT_SECONDS, SubmissionCase, difference, page_thumbnail, submission,
    thumbnail,
)

sys.path.append(str(REPOSITORY / "tests" / "benchmarks"))

import heic as heic_benchmark  # noqa: E402

CODEC_OUT = os.environ.get("BLOODYPDF_CODEC_OUT")
HEIC_FIXTURES = os.environ.get("BLOODYPDF_HEIC_FIXTURES")
HEIC_ARROW = os.environ.get("BLOODYPDF_HEIC_ARROW")
# The final desktop status lists sizes. assert_saved_status removes expected warnings first.
SAVED_STATUS = r"(?i)^Saved(    (original|estimate|actual) [\d,]+ B)+$"
LOSSY = ("--preset", "lossy")
LOSSY_WARNINGS = (LOSSY_WARNING,)
HEIC_NAME = "rotated-64x48.heic"
HEIC_UPRIGHT = (48, 64)
TARGETS = (None, "2MB")
needs_heic = unittest.skipUnless(HEIC_FIXTURES, "BLOODYPDF_HEIC_FIXTURES is not set")
needs_arrow = unittest.skipUnless(HEIC_ARROW, "BLOODYPDF_HEIC_ARROW is not set")


class PhotoCase(SubmissionCase):
    # Borrow the replay protocol without inheriting and repeating the desktop tests.
    replay = test_desktop.DesktopTests.replay
    parse = test_desktop.DesktopTests.parse
    read_update = test_desktop.DesktopTests.read_update

    @classmethod
    def setUpClass(cls):
        # The inherited setup requires BLOODYPDF_OUT, which holds the core-only build.
        if not CODEC_OUT:
            raise unittest.SkipTest("BLOODYPDF_CODEC_OUT is not set")
        root = Path(CODEC_OUT).resolve()
        extension = ".exe" if os.name == "nt" else ""
        cls.cli = root / "cli" / f"bloodypdf{extension}"
        cls.desktop = root / "desktop" / f"replay{extension}"
        cls.consumer = root / f"photo_consumer{extension}"
        for program in (cls.cli, cls.desktop, cls.consumer):
            if not program.is_file():
                raise FileNotFoundError(program)
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-fixtures-")
        cls.addClassCleanup(holder.cleanup)
        cls.fixtures = Path(holder.name).resolve()
        submission.generate(cls.fixtures)
        cls.add_variants()

    @classmethod
    def add_variants(cls):
        """Write C.webp, A.heic and single-page copies of S2 and S5 beside the fixtures."""
        cls.photos = {}
        for label, name in (("A", "photo A.jpg"), ("B", "B.png"), ("C", "C.jpg")):
            with Image.open(cls.fixtures / name) as image:
                cls.photos[label] = thumbnail(image)
                if label == "C":
                    upright = ImageOps.exif_transpose(image).convert("RGB")
        cls.webp_size = upright.size
        upright.save(cls.fixtures / "C.webp", "WEBP", lossless=True)
        with pymupdf.open(cls.fixtures / "statement.pdf") as statement:
            for name, index in (("s2.pdf", 1), ("s5.pdf", 4)):
                with pymupdf.open() as selected:
                    selected.insert_pdf(statement, from_page=index, to_page=index)
                    (cls.fixtures / name).write_bytes(selected.tobytes())
        if HEIC_FIXTURES:
            content = (Path(HEIC_FIXTURES) / HEIC_NAME).read_bytes()
            (cls.fixtures / "A.heic").write_bytes(content)

    def run_cli(self, *arguments, **options):
        self.executable = self.cli
        return self.prepare(*arguments, **options)

    def run_desktop(self, *actions):
        self.executable = self.desktop
        return self.replay(*actions)

    def run_consumer(self, output, *arguments, code=0, warnings=()):
        """Return the byte count. A successful save writes one stderr line per warning."""
        environment = dict(os.environ)
        environment.update({key: str(self.scratch) for key in ("TMPDIR", "TMP", "TEMP")})
        run = subprocess.run(
            [str(self.consumer), output, *arguments], cwd=self.work, env=environment,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT_SECONDS,
        )
        errors = run.stderr.decode("utf-8", "replace")
        self.assertEqual(code, run.returncode, errors)
        if code == 0:
            expected = "".join(f"{warning}\n" for warning in warnings)
            self.assertEqual(expected, errors.replace("\r\n", "\n"))
        else:
            self.assertNotIn(LOSSY_WARNING, errors)
        return run.stdout.decode("utf-8").strip()

    def assert_status_warnings(self, status, warnings=()):
        """The desktop status ends with each expected warning once and has no lossy extra."""
        suffix = "".join(f"    {warning}" for warning in warnings)
        self.assertTrue(status.endswith(suffix), status)
        self.assertEqual(warnings.count(LOSSY_WARNING), status.count(LOSSY_WARNING), status)
        return status.removesuffix(suffix)

    def assert_saved_status(self, status, warnings=()):
        self.assertRegex(self.assert_status_warnings(status, warnings), SAVED_STATUS)

    def assert_actual_size(self, status, size):
        """The desktop status shows one measured size, equal to the given byte count."""
        self.assertEqual([f"{size:,}"], re.findall(r"\bactual ([\d,]+) B", status), status)

    def assert_page_size(self, page, expected):
        """Without layout flags a page measures one point per upright photo pixel."""
        for actual, wanted in zip((page.rect.width, page.rect.height), expected, strict=True):
            self.assertAlmostEqual(wanted, actual, delta=0.01)

    def assert_photo(self, page, label):
        actual = page_thumbnail(page)
        nearest = min(self.photos, key=lambda name: difference(actual, self.photos[name]))
        self.assertEqual(label, nearest, f"page {page.number + 1}")

    def assert_example(self, name, heic):
        """Check the reopened pages against example B with its replaced photos."""
        with pymupdf.open(self.work / name) as document:
            self.assertEqual(
                ["", "S2", "", "S5", ""], [page.get_text().strip() for page in document],
            )
            if heic:
                self.assert_page_size(document[0], HEIC_UPRIGHT)
                self.assertEqual(1, len(document[0].get_images()))
                self.assertFalse(document[0].get_pixmap(alpha=False).is_unicolor, "blank HEIC")
            else:
                self.assert_photo(document[0], "A")
            self.assert_photo(document[2], "B")
            self.assert_photo(document[4], "C")
            self.assert_page_size(document[4], self.webp_size)

    def compare_callers(self, inputs, actions, heic=False, flags=(), warnings=()):
        """Save example B through every caller and check its pages."""
        def inspect(name):
            self.assert_example(name, heic)
        return self.compare_outputs(inputs, actions, 5, inspect, flags, warnings)

    def compare_outputs(self, inputs, actions, pages, inspect, flags=(), warnings=()):
        """Save one document through every caller and require identical files and warnings."""
        settings = [("photos", *flags)] if flags else []
        observed = []
        created = []
        for target in TARGETS:
            with self.subTest(target=target):
                tag = target or "none"
                names = [f"{tag}-{caller}.pdf" for caller in ("cli", "consumer", "desktop")]
                created += names
                options = (*flags, "--target", target) if target else flags
                value = self.run_cli(*inputs, *options, output=names[0])
                counted = self.run_consumer(names[1], *inputs, *options, warnings=warnings)
                limit = [("target", target)] if target else []
                steps = self.run_desktop(*actions, *settings, *limit, ("save", names[2]))

                self.assertEqual((pages, list(warnings)), (value["page_count"], value["warnings"]))
                self.assertEqual(pages, steps[-1].pages, steps[-1].status)
                self.assert_status_warnings(steps[-2].status, warnings)
                self.assert_saved_status(steps[-1].status, warnings)
                observed.append(steps)
                self.assertEqual(str(value["actual_bytes"]), counted)
                self.assert_actual_size(steps[-1].status, value["actual_bytes"])
                if target:
                    self.assertEqual(2_000_000, value["limit_bytes"])
                    self.assertLessEqual(value["actual_bytes"], 2_000_000)
                inspect(names[0])
                expected = (self.work / names[0]).read_bytes()
                self.assertEqual(len(expected), value["actual_bytes"])
                for name in names[1:]:
                    path = self.work / name
                    self.assertTrue(path.is_file(), f"{name} was not saved")
                    # Compare as a flag. A byte diff of two PDFs is unreadable.
                    self.assertTrue(expected == path.read_bytes(), f"{name} differs from the CLI")
        self.assert_new_files(*created)
        return observed

    def check_example(self, first, heic=False, **settings):
        inputs = (first, "s2.pdf", "B.png", "s5.pdf", "C.jpg" if heic else "C.webp")
        self.compare_callers(inputs, [("add", name) for name in inputs], heic, **settings)

    def protect_arrow(self):
        """Write the real arrow and the same file without its last byte."""
        content = Path(HEIC_ARROW).read_bytes()
        self.protect("arrow.heic", content)
        self.protect("broken.heic", content[:-1])

    def assert_layout(self, name, photos):
        """Check page sizes and markers, given the original photo for each page index."""
        with pymupdf.open(self.work / name) as document:
            for index, photo in photos.items():
                with self.subTest(output=name, photo=photo):
                    self.assertEqual([], heic_benchmark.layout_errors(document[index], photo))

    def assert_example_layout(self):
        # The other callers' files are already known to be identical to these.
        for name in ("none-cli.pdf", "2MB-cli.pdf"):
            self.assert_layout(name, {0: "photo A.jpg", 2: "B.png", 4: "C.jpg"})

    def check_refusal(self, name, reason=None, retry="C.webp", label="C"):
        """Refuse a damaged photo in every caller, then add a valid one in the same window."""
        value = self.run_cli("a.pdf", name, output="refused.pdf", outcome="invalid_input")
        self.assertEqual(name, value["path"])
        if reason:
            self.assertEqual({"outcome": "invalid_input", "reason": reason, "path": name}, value)
        self.assert_new_files()
        self.run_consumer("refused.pdf", "a.pdf", name, code=3)
        self.assert_new_files()
        steps = self.run_desktop(
            ("add", name), ("save", "refused.pdf"), ("add", retry), ("save", "retry.pdf"),
        )
        self.assertIn(name, steps[1].status)
        for step in steps[1:3]:
            self.assertEqual((0, b""), (step.pages, step.preview), step.status)
            self.assertFalse(step.flags & test_desktop.CAN_SAVE, step.status)
        self.assert_new_files("retry.pdf")
        with pymupdf.open(self.work / "retry.pdf") as document:
            self.assertEqual(1, document.page_count)
            self.assert_photo(document[0], label)


class OptionalPhotoTests(PhotoCase):
    @unittest.skipUnless(os.name == "posix", "requires a process file size limit")
    def test_consumer_write_failure_allows_retry(self):
        # Apply the limit only to the child. Ignore SIGXFSZ to exercise its write error path.
        limit = (
            "import os, resource, signal, sys\n"
            "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
            "resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))\n"
            "os.execv(sys.argv[1], sys.argv[1:])"
        )
        output = "retry.pdf"
        source = "photo A.jpg"
        failed = subprocess.run(
            [sys.executable, "-IB", "-c", limit, str(self.consumer), output, source],
            cwd=self.work, capture_output=True, timeout=TIMEOUT_SECONDS,
        )
        self.assertEqual(failed.returncode, 4, failed.stderr)
        self.assertEqual(failed.stdout, b"")
        self.assertEqual(self.files(), set(self.protected))
        size = self.run_consumer(output, source)
        saved = (self.work / output).read_bytes()
        self.assertEqual(int(size), len(saved))
        self.assertGreater(len(saved), 64)
        self.run_consumer(output, source, code=4)
        self.assertEqual((self.work / output).read_bytes(), saved)

    def test_a44_a106_webp_is_identical_across_callers(self):
        self.check_example("photo A.jpg")

    def test_a55_a106_lossy_webp_has_the_same_warning_across_callers(self):
        self.check_example("photo A.jpg", flags=LOSSY, warnings=LOSSY_WARNINGS)

    def test_a55_a106_lossy_warning_survives_a_failed_desktop_save(self):
        self.protect("occupied.pdf", b"unrelated content")
        self.run_cli("C.webp", *LOSSY, output="occupied.pdf", outcome="output_error")
        self.run_consumer("occupied.pdf", "C.webp", *LOSSY, code=4)
        steps = self.run_desktop(
            ("add", "C.webp"), ("photos", *LOSSY), ("save", "occupied.pdf"), ("save", "retry.pdf"),
        )
        self.assert_status_warnings(steps[1].status)
        for step in steps[2:4]:
            self.assert_status_warnings(step.status, LOSSY_WARNINGS)
            self.assertNotRegex(step.status, r"^Saved\b")
        self.assert_saved_status(steps[4].status, LOSSY_WARNINGS)
        self.assert_new_files("retry.pdf")

    def test_a55_a106_lossy_pdf_only_has_no_warning_across_callers(self):
        def inspect(name):
            with pymupdf.open(self.work / name) as document:
                self.assertEqual(["S2", "S5"], [page.get_text().strip() for page in document])
        inputs = ("s2.pdf", "s5.pdf")
        actions = [("add", name) for name in inputs]
        for steps in self.compare_outputs(inputs, actions, 2, inspect, flags=LOSSY):
            for step in steps:
                for status, _ in step.updates:
                    self.assertNotIn(LOSSY_WARNING, status)

    def test_a55_a97_lossy_warning_follows_the_last_visible_photo(self):
        # Each entry: action, page count, whether a photo is visible with the lossy preset.
        script = (
            (("add", "C.webp"), 1, False),
            (("add", "s2.pdf"), 2, False),
            (("photos", *LOSSY), 2, True),
            (("delete", 0), 1, False),
            (("save", "pdf-only.pdf"), 1, False),
            (("undo",), 2, True),
            (("save", "restored.pdf"), 2, True),
            (("redo",), 1, False),
            (("delete", 0), 0, False),
            (("undo",), 1, False),
            (("undo",), 2, True),
            # Deleting one of two copies leaves a visible photo.
            (("duplicate", 0), 3, True),
            (("delete", 0), 2, True),
            (("delete", 0), 1, False),
        )
        steps = self.run_desktop(*(action for action, _, _ in script))
        for number, ((action, pages, warned), step) in enumerate(zip(script, steps[1:]), 1):
            with self.subTest(step=number, action=action):
                self.assertEqual(pages, step.pages, step.status)
                self.assertEqual("\t".join(LOSSY) if number >= 3 else "", step.options)
                self.assertEqual(bool(pages), bool(step.flags & test_desktop.CAN_SAVE))
                warnings = LOSSY_WARNINGS if warned else ()
                self.assert_status_warnings(step.status, warnings)
                if not warned:
                    # Includes the update shown while a save is in progress.
                    for status, _ in step.updates:
                        self.assertNotIn(LOSSY_WARNING, status)
                if not pages:
                    self.assertEqual(("Ready", b""), (step.status, step.preview))
                if action[0] == "save":
                    self.assert_saved_status(step.status, warnings)
                    self.assert_actual_size(step.status, (self.work / action[1]).stat().st_size)
        self.assert_new_files("pdf-only.pdf", "restored.pdf")
        for name, labels in (("pdf-only.pdf", ["S2"]), ("restored.pdf", ["", "S2"])):
            with pymupdf.open(self.work / name) as document:
                self.assertEqual(labels, [page.get_text().strip() for page in document], name)
                if name == "restored.pdf":
                    self.assert_photo(document[0], "C")

    @needs_heic
    def test_a43_a106_rotated_heic_is_identical_across_callers(self):
        self.check_example("A.heic", heic=True)

    @needs_arrow
    def test_a43_a106_only_photo_a_is_replaced_by_heic(self):
        self.protect_arrow()
        inputs = ("arrow.heic", "s2.pdf", "B.png", "s5.pdf", "C.jpg")
        self.compare_callers(inputs, [("add", name) for name in inputs])
        self.assert_example_layout()

    @needs_arrow
    def test_a45_a68_broken_arrow_is_refused_then_valid_arrow_is_upright(self):
        self.protect_arrow()
        self.check_refusal("broken.heic", "decode_failed", retry="arrow.heic", label="A")
        # The refused destination must still be free for the CLI.
        self.run_cli("arrow.heic", output="refused.pdf")
        self.run_consumer("consumer.pdf", "arrow.heic")
        outputs = ("retry.pdf", "refused.pdf", "consumer.pdf")
        self.assert_new_files(*outputs)
        for name in outputs:
            self.assert_layout(name, {0: "photo A.jpg"})

    @needs_arrow
    def test_a43_a44_a68_a106_arrow_is_upright_without_warnings(self):
        self.protect_arrow()
        inputs = ("arrow.heic", "s2.pdf", "B.png", "s5.pdf", "C.webp")
        actions = [("add", name) for name in ("broken.heic", *inputs)]
        for steps in self.compare_callers(inputs, actions):
            self.assertIn("broken.heic", steps[1].status)
            self.assertEqual((0, b""), (steps[1].pages, steps[1].preview))
            self.assertEqual(1, steps[2].pages, steps[2].status)
            self.assertNotIn("broken.heic", steps[2].status)
        self.assert_example_layout()

    def test_a106_page_selection_matches_desktop_deletion(self):
        inputs = (
            "photo A.jpg", "--pages", "2", "statement.pdf", "B.png",
            "--pages", "5", "statement.pdf", "C.webp",
        )
        actions = [
            ("add", "photo A.jpg"), ("add", "statement.pdf"),
            # A S1 S2 S3 S4 S5 becomes A S2.
            ("delete", 1), ("delete", 2), ("delete", 2), ("delete", 2),
            ("add", "B.png"), ("add", "statement.pdf"),
            # A S2 B S1 S2 S3 S4 S5 becomes A S2 B S5.
            ("delete", 3), ("delete", 3), ("delete", 3), ("delete", 3),
            ("add", "C.webp"),
        ]
        self.compare_callers(inputs, actions)

    @needs_heic
    def test_a45_heic_cut_by_one_byte_is_refused(self):
        self.protect("broken.heic", (self.work / "A.heic").read_bytes()[:-1])
        self.check_refusal("broken.heic", "decode_failed")

    def test_truncated_webp_is_refused(self):
        # The assigned contract names a reason only for HEIC.
        content = (self.work / "C.webp").read_bytes()
        self.protect("broken.webp", content[:len(content) // 2])
        self.check_refusal("broken.webp")

    def test_missed_target_and_occupied_output(self):
        inputs = ("statement.pdf", "C.webp")
        missed = (*inputs, "--target", "1KB")
        self.run_cli(*missed, output="missed.pdf", outcome="limit_missed")
        self.run_consumer("missed.pdf", *missed, code=2)
        self.assert_new_files()
        self.protect("occupied.pdf", b"unrelated content")
        value = self.run_cli(*inputs, output="occupied.pdf", outcome="output_error")
        self.assertEqual("already_exists", value["reason"])
        self.run_consumer("occupied.pdf", *inputs, code=4)
        self.assert_new_files()


if __name__ == "__main__":
    unittest.main()
