"""Replay scripted events through the real desktop entry and inspect its saved PDFs.

Run with BLOODYPDF_OUT set to the folder that contains desktop/replay, which is the
desktop entry linked with tests/fixtures/desktop_host.c instead of the native window:
    python3 -B -m unittest discover -s tests/integration -p test_desktop.py

These tests cover document behavior only. They say nothing about the installed UI.
"""

import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from test_submission import (
    PHOTOS, TIMEOUT_SECONDS, SubmissionCase, difference, page_thumbnail, submission, thumbnail,
)

CAN_UNDO, CAN_REDO, CAN_SAVE = 1, 2, 4
IMPOSSIBLE_TARGET = "1KB"
# Save actions that Escape interrupts, with the script line the host expects first.
CANCEL_LINES = {"cancel-save": "cancel-next", "cancel-staged": "cancel-staged"}

LETTERS = ("a.pdf", "b.pdf")
MIXED = ("photo A.jpg", "s2.pdf", "B.png", "s5.pdf", "C.jpg")
MIXED_ORDER = ["A", "S2", "B", "S5", "C"]
C_FIRST = ["C", "A", "S2", "B", "S5"]
A_DELETED = ["C", "S2", "B", "S5"]
B_DUPLICATED = ["C", "S2", "B", "B", "S5"]


class Step:
    """What the host saw between two requests for an action."""

    def __init__(self, preview=b"", after=b"", compare_mode=0):
        self.preview = preview
        self.preview_calls = 0
        self.after = after
        self.compare_mode = compare_mode
        self.updated = False
        self.pages = self.selected = self.flags = 0
        self.status = ""
        self.updates = []
        self.options = ""

    def read_compare(self, fields):
        """Set the After bytes: none in mode 0, the preview in mode 1, sent in mode 2."""
        mode = int(fields[0])
        if mode not in (0, 1, 2) or len(fields) != (2 if mode == 2 else 1):
            raise AssertionError(f"malformed compare record in mode {mode}")
        self.compare_mode = mode
        if mode == 2:
            self.after = bytes.fromhex(fields[1].decode("ascii"))
        else:
            self.after = self.preview if mode == 1 else b""


class DesktopTests(SubmissionCase):
    @classmethod
    def setUpClass(cls):
        # The inherited setup requires the CLI, which these tests do not use.
        name = "replay.exe" if os.name == "nt" else "replay"
        cls.executable = Path(os.environ["BLOODYPDF_OUT"]).resolve() / "desktop" / name
        if not cls.executable.is_file():
            raise unittest.SkipTest(f"desktop replay is not built: {cls.executable}")
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-fixtures-")
        cls.addClassCleanup(holder.cleanup)
        cls.fixtures = Path(holder.name).resolve()
        submission.generate(cls.fixtures)
        cls.photos = {}
        for photo in PHOTOS:
            with Image.open(cls.fixtures / photo) as image:
                cls.photos[Path(photo).stem[-1]] = thumbnail(image)

    def test_replay_refuses_invalid_positions_and_misplaced_cancellation(self):
        def run(script):
            return subprocess.run(
                [self.executable], input=(script + "\nquit\n").encode(), cwd=self.work,
                capture_output=True, timeout=TIMEOUT_SECONDS,
            )

        for script, reason in (
            ("select\t18446744073709551616", "invalid position"),
            ("move\t0\t18446744073709551616", "invalid position"),
            ("select\t12x", "invalid position"),
            ("cancel-next\nselect\t0", "missing save after a cancel line"),
            ("cancel-staged\nquit", "missing save after a cancel line"),
        ):
            with self.subTest(script=script):
                result = run(script)
                self.assertEqual(result.returncode, 70, result.stderr)
                self.assertEqual(result.stderr.decode().strip(), f"desktop_host: {reason}")
                self.assertEqual(self.files(), set(self.protected))
        result = run("select\t18446744073709551615")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"replay\tclose", result.stdout)

    def replay(self, *actions):
        """Run a script. Item 0 is the state at launch, item N follows action N."""
        lines = []
        for action in (*actions, ("quit",)):
            if action[0] in CANCEL_LINES:
                lines.append(CANCEL_LINES[action[0]])
                action = ("save", *action[1:])
            lines.append("\t".join(map(str, action)))
        environment = dict(os.environ)
        environment.update({key: str(self.scratch) for key in ("TMPDIR", "TMP", "TEMP")})
        run = subprocess.run(
            [str(self.executable)], cwd=self.work, env=environment, capture_output=True,
            input=("\n".join(lines) + "\n").encode("utf-8", "surrogateescape"), timeout=TIMEOUT_SECONDS,
        )
        errors = run.stderr.decode("utf-8", "replace")
        self.assertEqual(0, run.returncode, errors)
        steps = self.parse(run.stdout)
        self.assertEqual(len(actions) + 1, len(steps), errors)
        for action, step in zip(actions, steps[1:]):
            self.assertTrue(step.updated, f"no update after {action}")
        return steps

    def parse(self, output):
        records = [line.split(b"\t")[1:] for line in output.splitlines()
                   if line.startswith(b"replay\t")]
        self.assertTrue(records, "the desktop entry never opened its window")
        self.assertEqual(([b"open"], [b"close"]), (records[0], records[-1]))
        steps = []
        current = Step()
        for kind, *fields in records[1:-1]:
            if kind == b"next":
                steps.append(current)
                current = Step(current.preview, current.after, current.compare_mode)
            elif kind == b"preview":
                self.assertFalse(current.updated, "preview arrived after its update")
                current.preview = bytes.fromhex(fields[0].decode("ascii"))
                current.preview_calls += 1
                current.after, current.compare_mode = b"", 0
            elif kind == b"compare":
                if current.updated:
                    self.assertEqual("Saving", current.status.split("    ")[0])
                    self.assertFalse(current.flags & CAN_SAVE, "Save is active during publication")
                current.read_compare(fields)
            else:
                self.assertEqual(b"update", kind)
                self.read_update(current, fields)
        return steps

    def read_update(self, step, fields):
        step.updated = True
        step.pages, step.selected, step.flags = map(int, fields[:3])
        step.status, step.options = (
            bytes.fromhex(field.decode("ascii")).decode("utf-8") for field in fields[3:]
        )
        step.updates.append((step.status, step.flags))
        self.assertNotIn("\0", step.status)
        if step.pages:
            self.assertLess(step.selected, step.pages, step.status)

    def page_label(self, page):
        text = page.get_text().strip()
        if text:
            return text
        actual = page_thumbnail(page)
        return min(self.photos, key=lambda name: difference(actual, self.photos[name]))

    def labels(self, content):
        with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
            return [self.page_label(page) for page in document]

    def assert_saved_order(self, name, expected):
        path = self.work / name
        self.assertTrue(path.is_file(), f"{name} was not saved")
        self.assertEqual(expected, self.labels(path.read_bytes()), name)

    def add_mixed_sources(self):
        """Write S2 and S5 as separate PDFs and return the example B additions."""
        with pymupdf.open(self.work / "statement.pdf") as statement:
            for name, index in (("s2.pdf", 1), ("s5.pdf", 4)):
                with pymupdf.open() as selected:
                    selected.insert_pdf(statement, from_page=index, to_page=index)
                    self.protect(name, selected.tobytes())
        return [("add", name) for name in MIXED]

    def assert_flags(self, action, step):
        self.assertTrue(step.flags & CAN_SAVE, f"cannot save after {action}")
        if action[0] == "undo":
            self.assertTrue(step.flags & CAN_REDO, f"cannot redo after {action}")
        elif action[0] != "add":
            self.assertTrue(step.flags & CAN_UNDO, f"cannot undo after {action}")
        if action[0] in ("move", "delete", "duplicate"):
            self.assertFalse(step.flags & CAN_REDO, f"stale redo after {action}")

    def check_sequence(self, additions, initial, edits):
        """Save after the additions and after every edit, then compare all orders."""
        actions = list(additions[:-1])
        checks = []
        for number, (action, expected) in enumerate([(additions[-1], initial), *edits]):
            actions.append(action)
            name = f"step-{number}.pdf"
            checks.append((len(actions), action, name, expected))
            actions.append(("save", name))
        steps = self.replay(*actions)
        for position, action, name, expected in checks:
            with self.subTest(step=name, action=action):
                step = steps[position]
                self.assertEqual(len(expected), step.pages, step.status)
                self.assertEqual(expected, self.labels(step.preview), "preview order")
                self.assert_flags(action, step)
                self.assert_saved_order(name, expected)
        self.assert_new_files(*(name for _, _, name, _ in checks))

    def test_a01_move_duplicate_undo_and_redo(self):
        original = ["ALPHA", "BETA", "GAMMA"]
        moved = ["BETA", "ALPHA", "GAMMA"]
        duplicated = ["BETA", "BETA", "ALPHA", "GAMMA"]
        final = ["BETA", "ALPHA", "BETA", "GAMMA"]
        self.check_sequence([("add", name) for name in LETTERS], original, [
            (("move", 1, 0), moved),
            (("duplicate", 0), duplicated),
            (("move", 1, 2), final),
            (("undo",), duplicated),
            (("undo",), moved),
            (("redo",), duplicated),
            (("redo",), final),
        ])

    def test_a36_a37_a38_a39_a60_a94_example_g(self):
        self.check_sequence(self.add_mixed_sources(), MIXED_ORDER, [
            (("move", 4, 0), C_FIRST),
            (("delete", 1), A_DELETED),
            (("duplicate", 2), B_DUPLICATED),
            (("undo",), A_DELETED),
            (("redo",), B_DUPLICATED),
        ])

    def test_a95_undo_deletion_before_duplication(self):
        self.check_sequence(self.add_mixed_sources(), MIXED_ORDER, [
            (("move", 4, 0), C_FIRST),
            (("delete", 1), A_DELETED),
            (("undo",), C_FIRST),
        ])

    def test_selection_never_filters_the_saved_pages(self):
        steps = self.replay(
            ("add", "a.pdf"), ("add", "b.pdf"), ("select", 2), ("select", 0),
            ("save", "all.pdf"),
        )
        self.assertEqual([2, 0], [step.selected for step in steps[3:5]])
        for step in steps[3:5]:
            self.assertEqual((3, 0), (step.pages, step.preview_calls), step.status)
        self.assert_saved_order("all.pdf", ["ALPHA", "BETA", "GAMMA"])
        self.assert_new_files("all.pdf")

    def test_move_across_identical_page_still_advances_the_selection(self):
        steps = self.replay(("add", "a.pdf"), ("duplicate", 0), ("move", 1, 0), ("undo",))
        self.assertEqual(1, steps[2].selected)
        self.assertEqual(0, steps[3].selected)
        self.assertEqual(2, steps[4].pages)

    def test_selection_preserves_invalid_and_missed_target_warnings(self):
        steps = self.replay(
            ("add", "statement.pdf"), ("target", "1KB"), ("select", 1),
            ("target", "oops"), ("select", 2), ("target", "2"),
        )
        self.assertIn("Limit exceeded", steps[3].status)
        self.assertIn("Enter a size", steps[5].status)
        self.assertFalse(steps[5].flags & CAN_SAVE)
        self.assertTrue(steps[6].flags & CAN_SAVE)

    def test_failed_multi_file_import_is_visible_until_next_action(self):
        steps = self.replay(
            ("add-more", "missing.pdf"), ("add-more", "also-missing.pdf"),
            ("add", "a.pdf"), ("add", "b.pdf"),
        )
        self.assertEqual(2, steps[3].pages)
        self.assertIn("missing.pdf", steps[3].status)
        self.assertIn("also-missing.pdf", steps[3].status)
        self.assertNotIn("missing.pdf", steps[4].status)
        self.assertEqual(3, steps[4].pages)

    def test_empty_document_ignores_every_edit_and_save(self):
        steps = self.replay(
            ("undo",), ("redo",), ("delete", 0), ("duplicate", 0), ("move", 0, 0),
            ("select", 0), ("save", "empty.pdf"),
        )
        for step in steps:
            self.assertEqual((0, b""), (step.pages, step.preview), step.status)
            self.assertEqual(0, step.flags, step.status)
        self.assert_new_files()

    def test_repeated_save_keeps_the_first_copy(self):
        self.replay(
            ("add", "a.pdf"), ("add", "b.pdf"), ("save", "copy.pdf"), ("save", "copy.pdf"),
            ("delete", 0), ("save", "copy.pdf"), ("save", "retry.pdf"),
        )
        self.assert_saved_order("copy.pdf", ["ALPHA", "BETA", "GAMMA"])
        self.assert_saved_order("retry.pdf", ["BETA", "GAMMA"])
        self.assert_new_files("copy.pdf", "retry.pdf")

    def test_occupied_and_source_paths_are_kept(self):
        # The inherited teardown compares both files with their original digests.
        self.protect("occupied.pdf", b"unrelated content")
        self.replay(
            ("add", "a.pdf"), ("delete", 0), ("save", "occupied.pdf"), ("save", "a.pdf"),
            ("save", "retry.pdf"),
        )
        self.assert_saved_order("retry.pdf", ["BETA"])
        self.assert_new_files("retry.pdf")

    def test_a63_impossible_target_saves_nothing_until_cleared(self):
        steps = self.replay(
            ("add", "statement.pdf"), ("target", IMPOSSIBLE_TARGET), ("save", "missed.pdf"),
            ("target", ""), ("save", "saved.pdf"),
        )
        self.assertEqual([5] * 5, [step.pages for step in steps[1:]])
        self.assert_saved_order("saved.pdf", ["S1", "S2", "S3", "S4", "S5"])
        self.assert_new_files("saved.pdf")

    def test_cancel_before_publication_leaves_editor_ready_to_retry(self):
        steps = self.replay(
            ("add", "a.pdf"), ("cancel-save", "cancelled.pdf"), ("save", "retry.pdf"),
        )
        self.assertEqual("Ready", steps[2].status)
        self.assertTrue(steps[2].flags & CAN_SAVE)
        self.assert_saved_order("retry.pdf", ["ALPHA", "BETA"])
        self.assert_new_files("retry.pdf")

    def test_failed_import_keeps_the_missed_limit_visible(self):
        steps = self.replay(
            ("add", "statement.pdf"), ("target", IMPOSSIBLE_TARGET),
            ("add", "missing.pdf"),
        )
        self.assertIn("Limit exceeded", steps[2].status)
        self.assertEqual(5, steps[3].pages)
        self.assertIn("missing.pdf", steps[3].status)
        self.assertIn("Limit exceeded", steps[3].status)
        self.assert_new_files()

    def test_unreadable_name_is_reported_once_when_the_batch_completes(self):
        steps = self.replay(
            ("add-more", "a\udcff"), ("add", "a.pdf"), ("select", 1),
        )
        self.assertEqual([0, 2, 2], [step.pages for step in steps[1:]])
        self.assertEqual(1, steps[2].status.count("Invalid filename"), steps[2].status)
        self.assertNotIn("Invalid filename", steps[3].status)
        self.assertEqual(1, steps[3].selected)
        self.assert_new_files()

    def test_a66_cancel_after_staged_write_publishes_nothing(self):
        source = (self.work / "a.pdf").read_bytes()
        steps = self.replay(
            ("add", "a.pdf"), ("cancel-staged", "cancelled.pdf"), ("save", "retry.pdf"),
        )
        self.assertEqual("Ready", steps[2].status)
        self.assertTrue(steps[2].flags & CAN_SAVE)
        self.assertFalse((self.work / "cancelled.pdf").exists(), "cancelled save was published")
        self.assertEqual([], list(self.work.glob(".bloodypdf-*")), "staging was left behind")
        self.assertEqual(source, (self.work / "a.pdf").read_bytes())
        self.assertTrue(steps[3].status.startswith("Saved"), steps[3].status)
        self.assert_saved_order("retry.pdf", ["ALPHA", "BETA"])
        self.assert_new_files("retry.pdf")

    def test_bare_megabytes_invalid_target_and_measured_retry(self):
        steps = self.replay(
            ("add", "statement.pdf"), ("target", "0.001"), ("save", "missed.pdf"),
            ("target", "bogus"), ("save", "invalid.pdf"),
            ("target", "2"), ("save", "saved.pdf"),
        )
        self.assertIn("Limit exceeded", steps[3].status)
        self.assertFalse(steps[4].flags & CAN_SAVE)
        self.assertTrue(steps[6].flags & CAN_SAVE)
        size = (self.work / "saved.pdf").stat().st_size
        self.assertIn(f"estimate {size:,} B", steps[6].status)
        self.assertIn(f"actual {size:,} B", steps[7].status)
        self.assert_saved_order("saved.pdf", ["S1", "S2", "S3", "S4", "S5"])
        self.assert_new_files("saved.pdf")

    def test_met_target_bounds_the_saved_file(self):
        self.replay(*self.add_mixed_sources(), ("target", "2MB"), ("save", "small.pdf"))
        self.assert_saved_order("small.pdf", MIXED_ORDER)
        self.assertLessEqual((self.work / "small.pdf").stat().st_size, 2_000_000)
        self.assert_new_files("small.pdf")

    def test_paths_with_spaces_quote_and_unicode(self):
        source, output = "it's a sourcé.pdf", "it's an üpload copy.pdf"
        self.protect(source, (self.work / "b.pdf").read_bytes())
        self.replay(("add", source), ("save", output))
        self.assert_saved_order(output, ["GAMMA"])
        self.assert_new_files(output)


if __name__ == "__main__":
    unittest.main()
