"""Split a PDF at several pages with one all-or-nothing folder.

Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_split_many.py
"""

import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_faults import POSIX, FaultCase  # noqa: E402
from test_submission import TIMEOUT_SECONDS  # noqa: E402

if POSIX:
    import resource

PAGES = 6
MAX_POSITIONS = 1023


def book(count, filler=0):
    """Number each page. Filler text gives a page more content."""
    with pymupdf.open() as document:
        for number in range(1, count + 1):
            page = document.new_page(width=200, height=200)
            page.insert_text((20, 40), f"PAGE-{number:04d}")
            if filler:
                lines = [f"filler {number} {line}" for line in range(filler)]
                page.insert_text((20, 50), lines, fontsize=4)
        document.set_page_labels([{"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 1}])
        return document.tobytes()


def positions_to(last):
    return ",".join(str(number) for number in range(2, last + 1))


def limit_file_size(size):
    """Make writes past the limit fail with EFBIG instead of killing the child."""
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))


class SplitManyTests(FaultCase):
    def setUp(self):
        super().setUp()
        self.protect("book.pdf", book(PAGES))

    def split_at(self, positions, source="book.pdf", output="parts"):
        return self.start(
            "split", source, "--before", positions, "--output-dir", output, "--json",
        )

    def refuse(self, positions, reason, source="book.pdf"):
        with self.subTest(positions=positions[:40]):
            before = self.entries()
            value = self.result(self.split_at(positions, source), "invalid_input")
            self.assertEqual(reason, value["reason"])
            self.assert_added(before)

    def part(self, folder, number):
        return self.work / folder / f"part-{number}.pdf"

    def markers(self, path):
        with pymupdf.open(path) as document:
            return [int(page.get_text().split("PAGE-")[1][:4]) for page in document]

    def test_each_position_starts_the_next_part(self):
        for index, (positions, expected) in enumerate({
            "2,4": [[1], [2, 3], [4, 5, 6]],
            "2,3,4,5,6": [[1], [2], [3], [4], [5], [6]],
            "6": [[1, 2, 3, 4, 5], [6]],
        }.items()):
            with self.subTest(positions=positions):
                before = self.entries()
                output = f"parts-{index}"
                value = self.result(self.split_at(positions, output=output), "saved")
                parts = [self.part(output, number + 1) for number in range(len(expected))]
                self.assert_added(before, output, *parts)
                self.assertEqual(expected, [self.markers(part) for part in parts])
                self.assertEqual(PAGES, value["page_count"])
                self.assertIsNone(value["limit_bytes"])
                self.assertEqual([], value["warnings"])
                self.assertEqual(sum(part.stat().st_size for part in parts), value["actual_bytes"])
                with pymupdf.open(parts[-1]) as document:
                    self.assertEqual(str(expected[-1][0]), document[0].get_label())

    def test_outer_parts_equal_those_of_single_splits(self):
        for positions, output in (("2,4", "many"), ("2", "early"), ("4", "late")):
            self.result(self.split_at(positions, output=output), "saved")
        self.assertEqual(self.part("early", 1).read_bytes(), self.part("many", 1).read_bytes())
        self.assertEqual(self.part("late", 2).read_bytes(), self.part("many", 3).read_bytes())

    def test_plain_output_names_the_folder(self):
        process = self.start("split", "book.pdf", "--before", "2,4", "--output-dir", "parts")
        code, stdout, stderr = self.finish(process)
        self.assertEqual((0, ""), (code, stderr))
        self.assertRegex(stdout.decode(), r"\ASaved parts \(\d+ bytes\)\n\Z")

    def test_bad_positions_leave_no_folder(self):
        for positions in ("2,2", "4,2", "2,4,3", "9,8"):
            self.refuse(positions, "invalid_page_selection")
        for positions in ("1", "7", "1,3", "2,7", "7,8"):
            self.refuse(positions, "page_missing")
        for positions in (
            "", "0", "0,2", "2,", ",2", "2,,4", "2-4", "two", "2, 4", "18446744073709551616",
        ):
            self.refuse(positions, "invalid_arguments")

    def test_the_position_count_is_limited(self):
        self.protect("long.pdf", book(MAX_POSITIONS + 3))
        self.refuse(positions_to(MAX_POSITIONS + 2), "invalid_page_selection", "long.pdf")
        process = self.split_at(positions_to(MAX_POSITIONS + 1), "long.pdf", "long")
        value = self.result(process, "saved")
        self.assertEqual(MAX_POSITIONS + 3, value["page_count"])
        self.assertEqual(MAX_POSITIONS + 1, len(list((self.work / "long").iterdir())))

    def test_existing_folders_and_sources_are_kept(self):
        (self.work / "parts").mkdir()
        self.protect("parts/part-3.pdf", b"keep this part")
        before = self.entries()
        self.assert_output_error(self.split_at("2,4"), "already_exists", "parts")
        process = self.split_at("2,4", output="book.pdf")
        self.assert_output_error(process, "source_alias", "book.pdf")
        self.assert_added(before)

    @unittest.skipUnless(POSIX, "needs POSIX resource limits")
    def test_a_write_failure_in_a_later_part_publishes_nothing(self):
        with (
            pymupdf.open(stream=book(2)) as document,
            pymupdf.open(stream=book(1, filler=300)) as last,
        ):
            document.insert_pdf(last)
            self.protect("growing.pdf", document.tobytes())
        self.result(self.split_at("2,3", "growing.pdf", "whole"), "saved")
        sizes = [self.part("whole", number).stat().st_size for number in (1, 2, 3)]
        self.assertGreater(sizes[2], max(sizes[:2]))
        before = self.entries()
        process = subprocess.Popen(
            [str(self.executable), "split", "growing.pdf", "--before", "2,3",
             "--output-dir", "failed", "--json"],
            cwd=self.work, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=lambda: limit_file_size(max(sizes[:2])), restore_signals=False,
        )
        self.addCleanup(self.stop, process)
        self.assert_output_error(process, "write_failed", "failed")
        self.assert_added(before)

    @unittest.skipUnless(POSIX, "needs POSIX signals")
    def test_an_interrupt_publishes_nothing(self):
        count = MAX_POSITIONS + 1
        self.protect("long.pdf", book(count, filler=20))
        durations = []
        for attempt in range(3):
            started = time.monotonic()
            self.result(self.split_at(positions_to(count), "long.pdf", f"whole-{attempt}"), "saved")
            durations.append(time.monotonic() - started)
        # Timing varies between runs, so every interrupt comes well before the fastest end.
        duration = min(durations)
        before = self.entries()
        for fraction in (0.2, 0.4, 0.6):
            with self.subTest(fraction=fraction):
                process = self.split_at(positions_to(count), "long.pdf", "stopped")
                time.sleep(duration * fraction)
                self.assertIsNone(process.poll(), "job ended before the interrupt")
                process.send_signal(signal.SIGINT)
                _, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
                self.assertEqual(130, process.returncode, stderr)
                self.assert_added(before)


if __name__ == "__main__":
    unittest.main()
