"""Check both public performance tables and the chart against the individual attempts."""
import csv
import math
from pathlib import Path
from statistics import median
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
HOSTS = ["Mac", "Ubuntu", "Windows", "Pi 4"]
CASES = {
    "label_100": "Number 100 pages",
    "label_1000": "Number 1,000 pages",
    "protect_1": "Protect 10 MB",
    "sign_100": "Sign 100 pages",
}


class Results(unittest.TestCase):
    def test_report_includes_all_trials(self):
        with (ROOT / "tests/benchmarks/stage4.csv").open(newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        report = (ROOT / "docs/72-document-tools.md").read_text(encoding="utf-8")
        chart = ET.parse(ROOT / "assets/launch/v0.4.0/timings.svg")
        self.assertEqual(len(rows), 288)
        self.assertIn("Blood 0.0.30", report)
        bars = {}
        for case, name in CASES.items():
            jobs = [r for r in rows if r["case"] == case]
            self.assertEqual(len({r["input_sha256"] for r in jobs}), 1)
            self.assertRegex(jobs[0]["input_sha256"], r"^[0-9a-f]{64}$")
            memory = [name]
            for tool in (["BloodyPDF", "PyMuPDF"] if case.startswith("label") else ["BloodyPDF"]):
                cells = [name + " · " + tool]
                for host in HOSTS:
                    attempts = [r for r in jobs if r["tool"] == tool.lower() and r["host"] == host]
                    self.assertEqual([r["phase"] for r in attempts], ["warmup"] + ["timed"] * 10 + ["memory"])
                    self.assertEqual([r["trial"] for r in attempts], ["", *map(str, range(1, 11)), ""])
                    self.assertFalse(any(r["error"] for r in attempts))
                    self.assertTrue(all(int(r["output_bytes"]) > 0 for r in attempts))
                    times = [float(r["milliseconds"]) for r in attempts if r["phase"] == "timed"]
                    self.assertTrue(all(math.isfinite(t) and t > 0 for t in times))
                    cells.append(f"{median(times):,.1f} ({min(times):,.1f}–{max(times):,.1f})")
                    sample = attempts[-1]
                    count = int(sample["samples"])
                    self.assertGreaterEqual(count, 0)
                    peak = int(sample["sampled_peak_rss_bytes"] or 0)
                    if count:
                        self.assertGreater(peak, 0)
                    else:
                        self.assertEqual(sample["sampled_peak_rss_bytes"], "")
                    if tool == "BloodyPDF":
                        memory.append(f"{peak / 2**20:.1f}" if peak else "No sample")
                        if case in ("protect_1", "sign_100"):
                            key = host.lower().replace(" ", "-") + "-" + case.split("_")[0]
                            bars[key] = median(times)
                self.assertIn("| " + " | ".join(cells) + " |", report)
            self.assertIn("| " + " | ".join(memory) + " |", report)
        maximum = max(bars.values())
        for key, ms in bars.items():
            with self.subTest(bar=key):
                bar = chart.find(f".//*[@id='{key}']")
                label = chart.find(f".//*[@id='{key}-value']")
                self.assertIsNotNone(bar)
                self.assertIsNotNone(label)
                self.assertAlmostEqual(float(bar.get("width")), 680 * ms / maximum, places=2)
                self.assertEqual(label.text, f"{ms / 1000:.2f} s")


if __name__ == "__main__":
    unittest.main()
