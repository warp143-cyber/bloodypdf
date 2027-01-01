"""Guard the cross-platform Stage 4 workloads and timing boundaries."""

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "benchmarks"))
import stage4


class StageFourBenchmarks(unittest.TestCase):
    def test_fixtures_are_frozen_across_hosts(self):
        expected = {
            1: (10_000_000, "e4d8b8c61a172704debb641525c51c99bf63441252ea624ab39917a8589dc9d3"),
            100: (25_712, "1168497338a79b41fdbab516c1d77b458847650695ecd7213de120d471fc6297"),
            1000: (258_124, "5984f27e499cc40e64753fe52d23d0fec2b505794dc173bb9c43fadb835dad11"),
        }
        for pages, (length, digest) in expected.items():
            with self.subTest(pages=pages):
                data = stage4.fixture(pages)
                self.assertEqual(length, len(data))
                self.assertEqual(digest, stage4.digest(data))
                xref = int(data.rsplit(b"startxref", 1)[1].splitlines()[1])
                self.assertEqual(b"xref", data[xref:xref + 4])

    def test_alternates_comparison_order_and_isolates_sampling(self):
        visits = list(stage4.schedule(["a", "b"], warmups=1, runs=10))
        self.assertEqual(visits[:2], [("b", "warmup"), ("a", "warmup")])
        self.assertEqual(visits[2:-2], [(name, "timed") for name in "abba" * 5])
        self.assertEqual(visits[-2:], [("a", "memory"), ("b", "memory")])

    def test_failed_checks_never_improve_timings(self):
        rows = [
            {"phase": "timed", "seconds": 0.01, "error": "wrong label"},
            {"phase": "timed", "error": "timeout"},
            {"phase": "memory", "sampled_peak_rss_bytes": 1024},
            {"phase": "warmup", "seconds": 20},
        ]
        self.assertEqual(stage4.summarize(rows), {"passed": 0, "failures": 2})
        rows.extend({"phase": "timed", "seconds": n} for n in (1, 3))
        self.assertEqual(stage4.summarize(rows), {
            "passed": 2, "failures": 2, "median_s": 2, "min_s": 1, "max_s": 3,
        })

    def test_secrets_pass_as_paths_and_output_is_distinct(self):
        for case in ("sign", "protect", "label"):
            tools = stage4.commands("cli", "python", case, "input.pdf")
            args = tools["bloodypdf"]
            self.assertIn("input.pdf", args)
            self.assertEqual(args[-3:], ["--out", "output.pdf", "--json"])
            if case == "label":
                self.assertEqual(tools["pymupdf"][-2:], ["input.pdf", "output.pdf"])
            else:
                self.assertIn("--password-file", args)

    @unittest.skipUnless(importlib.util.find_spec("pymupdf"), "needs PyMuPDF")
    def test_every_page_number_must_be_visible(self):
        import pymupdf

        for fault in ("visible", "hidden", "covered", "unrelated ink"):
            with self.subTest(fault=fault), pymupdf.open(stream=stage4.fixture(12), filetype="pdf") as doc:
                for i, page in enumerate(doc, 1):
                    number = str(i)
                    x = 594 - pymupdf.get_text_length(number, fontname="helv", fontsize=10)
                    hidden = i == 3 and fault in ("hidden", "unrelated ink")
                    page.insert_text((x, 774), number, fontsize=10, render_mode=3 if hidden else 0)
                    if i == 3 and fault == "unrelated ink":
                        page.draw_rect((552, 752, 556, 756), color=None, fill=(0, 0, 0))
                    if i == 12 and fault == "covered":
                        # The page still has extractable text and one visible digit.
                        page.draw_rect((588.5, 760, 596, 779), color=None, fill=(1, 1, 1))
                if fault == "visible":
                    stage4.check_labels(doc)
                else:
                    with self.assertRaisesRegex(ValueError, "invisible number"):
                        stage4.check_labels(doc)

    @unittest.skipUnless(importlib.util.find_spec("pymupdf"), "needs PyMuPDF")
    def test_wrong_page_number_and_position_are_rejected(self):
        import pymupdf

        for value, x in [("2", 588.44), ("1", 100), ("1", 588.44)]:
            with self.subTest(value=value, x=x), pymupdf.open(stream=stage4.fixture(2), filetype="pdf") as doc:
                doc[0].insert_text((x, 774), value, fontsize=10)
                doc[1].insert_text((588.44, 774), "2", fontsize=10)
                if value == "1" and x == 588.44:
                    stage4.check_labels(doc)
                else:
                    with self.assertRaises(ValueError):
                        stage4.check_labels(doc)


if __name__ == "__main__":
    unittest.main()
