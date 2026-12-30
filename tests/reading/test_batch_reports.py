"""End to end tests for the arguments and the reports of batch.

Row results are compared with an ordinary prepare run on the same input. BLOODYPDF_CLI must name
the executable under test. A missing value is an error, not a skip.
"""

import csv
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import numbered_pdf
from test_stream_mode import COMPRESS, SOURCES

OUT = "out"
TO_OUT = ("--output-dir", OUT)
ROW_KEYS = ["index", "input", "output", "result"]
RESULT_COLUMNS = ["outcome", "page_count", "actual_bytes", "limit_bytes", "reason"]
CSV_HEADER = "index,input,output,outcome,page_count,actual_bytes,limit_bytes,reason,warnings"
GLOBAL_CODES = {"invalid_input": 3, "output_error": 4}

GOOD = "été, 日本.pdf"
DAMAGED = "damaged.pdf"
MISSING = "missing.pdf"
LAST = "last.pdf"
MIXED = (GOOD, DAMAGED, MISSING, LAST)
FILES = {GOOD: numbered_pdf(2), DAMAGED: b"not a pdf", LAST: SOURCES["text"]}


class Run(NamedTuple):
    code: int
    stdout: str
    stderr: str
    created: dict


class BatchReportsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_cli(self, *args, files=None, data=b""):
        """Runs in a new directory that holds only the given files, which must not change.

        Every other file or directory that exists afterwards is returned as created.
        """
        files = FILES if files is None else files
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for name, content in files.items():
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            before = set(directory.rglob("*"))
            result = subprocess.run(
                [str(self.cli), *args],
                cwd=directory,
                input=data,
                capture_output=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
            for name, content in files.items():
                self.assertTrue((directory / name).read_bytes() == content, f"{name} changed")
            created = {
                path.relative_to(directory): path.read_bytes() if path.is_file() else None
                for path in directory.rglob("*")
                if path not in before
            }
        stdout = result.stdout.decode("utf-8")
        return Run(result.returncode, stdout, result.stderr.decode("utf-8"), created)

    def batch(self, *args, code=0, **options):
        """Runs a batch that reaches its jobs, so it must not use standard error."""
        run = self.run_cli("batch", *args, **options)
        self.assertEqual((run.code, run.stderr), (code, ""), run.stdout)
        return run

    def prepare(self, name, *options):
        """Returns the reply and the PDF, if any, of an ordinary prepare run."""
        output = "single.pdf"
        run = self.run_cli("prepare", name, *options, "--output", output, "--json")
        return json.loads(run.stdout), run.created.get(Path(output))

    def jsonl_rows(self, text):
        self.assertTrue(text.endswith("\n"), text)
        rows = [json.loads(line) for line in text[:-1].split("\n")]
        self.check_rows(rows)
        return rows

    def json_rows(self, text):
        self.assertTrue(text.endswith("]\n"), text)
        rows = json.loads(text)
        self.assertIsInstance(rows, list)
        self.check_rows(rows)
        return rows

    def check_rows(self, rows):
        """Checks the shape, the numbering and the planned output of JSON rows."""
        for index, row in enumerate(rows, start=1):
            self.assertEqual(list(row), ROW_KEYS)
            self.assertEqual(row["index"], index)
            self.assertEqual(Path(row["output"]).name, f"{index:06}.pdf")

    def csv_rows(self, text):
        """Returns the records below the header as lists of cells."""
        self.assertTrue(text.startswith(CSV_HEADER + "\n"), text)
        self.assertTrue(text.endswith("\n"), text)
        header, *records = csv.reader(io.StringIO(text, newline=""), strict=True)
        for record in records:
            self.assertEqual(len(record), len(header), record)
        return records

    def check_csv(self, text, rows):
        """Checks a CSV report without formula paths or line breaks against JSON rows."""
        records = self.csv_rows(text)
        self.assertNotIn("\r", text)
        self.assertEqual(text.count("\n"), len(rows) + 1)
        self.assertEqual(len(records), len(rows))
        for record, row in zip(records, rows):
            result = row["result"]
            values = [row["index"], row["input"], row["output"]]
            values += [result.get(column) for column in RESULT_COLUMNS]
            self.assertEqual(record[:-1], ["" if value is None else str(value) for value in values])
            self.assertEqual(json.loads(record[-1]), result.get("warnings", []))

    def check_global_error(self, run):
        """Checks an error found before any job. Returns the outcome."""
        self.assertEqual(run.stdout, "")
        self.assertTrue(run.stderr.endswith("\n"), run.stderr)
        self.assertEqual(run.stderr.count("\n"), 1, run.stderr)
        found = json.loads(run.stderr)
        self.assertIn(found["outcome"], GLOBAL_CODES)
        self.assertEqual(run.code, GLOBAL_CODES[found["outcome"]])
        self.assertTrue(found["reason"])
        self.assertEqual(run.created, {})
        return found["outcome"]

    def test_rows_match_ordinary_prepare(self):
        run = self.batch(*MIXED, *TO_OUT, code=3)
        rows = self.jsonl_rows(run.stdout)
        self.assertEqual([row["input"] for row in rows], list(MIXED))
        published = {Path(OUT): None}
        for name, row in zip(MIXED, rows):
            with self.subTest(name=name):
                expected, data = self.prepare(name)
                planned = Path(OUT, f"{row['index']:06}.pdf")
                self.assertEqual(Path(row["output"]), planned)
                if data is not None:
                    expected["path"] = row["output"]
                    published[planned] = data
                self.assertEqual(row["result"], expected)
        outcomes = [row["result"]["outcome"] for row in rows]
        self.assertEqual(outcomes, ["saved", "invalid_input", "invalid_input", "saved"])
        self.assertEqual(rows[0]["result"]["page_count"], 2)
        self.assertIsInstance(rows[0]["result"]["warnings"], list)
        self.assertEqual(rows[2]["result"]["reason"], "file_missing")
        self.assertEqual(set(run.created), set(published))
        self.assertTrue(run.created == published, "batch and prepare wrote different PDFs")

    def test_formats_agree(self):
        default = self.batch(*MIXED, *TO_OUT, code=3).stdout
        rows = self.jsonl_rows(default)

        def report(*options):
            return self.batch(*MIXED, *TO_OUT, *options, code=3).stdout

        self.assertEqual(report("--format", "jsonl"), default)
        array = report("--format", "json")
        self.assertEqual(self.json_rows(array), rows)
        self.assertEqual(report("--json"), array)
        self.check_csv(report("--format", "csv"), rows)

    def test_parallel_jobs_keep_the_report(self):
        expected = self.batch(*MIXED, *TO_OUT, code=3)
        for jobs in ("1", "8"):
            with self.subTest(jobs=jobs):
                run = self.batch(*MIXED, *TO_OUT, "--jobs", jobs, code=3)
                self.assertEqual(run.stdout, expected.stdout)
                self.assertTrue(run.created == expected.created, "the PDFs differ")

    def test_missed_limit_is_reported(self):
        _, data = self.prepare(LAST)
        size = len(data)
        short = ("--target", f"{size - 1}B")
        miss = {"outcome": "limit_missed", "actual_bytes": size, "limit_bytes": size - 1}
        for inputs, code in (((LAST,), 2), ((LAST, MISSING), 3)):
            with self.subTest(inputs=inputs):
                run = self.batch(*inputs, *TO_OUT, *short, code=code)
                rows = self.jsonl_rows(run.stdout)
                self.assertEqual(len(rows), len(inputs))
                self.assertEqual(rows[0]["result"], miss)
                self.assertNotIn(Path(OUT, "000001.pdf"), run.created)
                run = self.batch(*inputs, *TO_OUT, *short, "--format", "csv", code=code)
                self.check_csv(run.stdout, rows)

        exact = ("--target", f"{size}B")
        rows = self.jsonl_rows(self.batch(LAST, *TO_OUT, *exact).stdout)
        self.assertEqual(rows[0]["result"]["limit_bytes"], size)
        self.check_csv(self.batch(LAST, *TO_OUT, *exact, "--format", "csv").stdout, rows)

    def test_common_options_reach_each_job(self):
        expected, data = self.prepare(LAST, *COMPRESS)
        run = self.batch(LAST, LAST, *TO_OUT, *COMPRESS)
        rows = self.jsonl_rows(run.stdout)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["result"], {**expected, "path": row["output"]})
            self.assertTrue(run.created[Path(row["output"])] == data, "the PDFs differ")

    def test_folders_expand_in_place(self):
        source = SOURCES["text"]
        names = ("folder/B.pdf", "folder/a.PDF", "folder/note.txt", "folder/sub/c.pdf", LAST)
        files = dict.fromkeys(names, source)
        cases = {
            (): ["folder/B.pdf", "folder/a.PDF", LAST],
            ("--recursive",): ["folder/B.pdf", "folder/a.PDF", "folder/sub/c.pdf", LAST],
        }
        for options, expected in cases.items():
            with self.subTest(options=options):
                run = self.batch("folder", LAST, *TO_OUT, *options, files=files)
                rows = self.jsonl_rows(run.stdout)
                self.assertEqual([Path(row["input"]) for row in rows], [*map(Path, expected)])

    def test_csv_escapes_paths(self):
        # Missing files keep this portable, because some systems cannot store these names.
        cells = {
            'say "hi", 日本 🙂.pdf': 'say "hi", 日本 🙂.pdf',
            "two\nlines.pdf": "two\nlines.pdf",
            "a=b+c-d@e.pdf": "a=b+c-d@e.pdf",
            " plain.pdf": " plain.pdf",
            '=SUM("a",1).pdf': '\'=SUM("a",1).pdf',
            "+1.pdf": "'+1.pdf",
            "@name.pdf": "'@name.pdf",
            "\ttab.pdf": "'\ttab.pdf",
            "\rreturn.pdf": "'\rreturn.pdf",
            "\nline.pdf": "'\nline.pdf",
            "  =1.pdf": "'  =1.pdf",
            # Without the space this would be an option.
            " -1.pdf": "' -1.pdf",
        }
        run = self.batch(*cells, *TO_OUT, "--format", "csv", code=3, files={})
        records = self.csv_rows(run.stdout)
        self.assertEqual([record[1] for record in records], list(cells.values()))
        for record in records:
            self.assertEqual(record[3], "invalid_input")
            self.assertEqual(json.loads(record[-1]), [])

        # The protection belongs to CSV only.
        run = self.batch(*cells, *TO_OUT, code=3, files={})
        self.assertEqual([row["input"] for row in self.jsonl_rows(run.stdout)], list(cells))

    def test_csv_protects_output_paths(self):
        target = ("--output-dir", "=out, 日本")
        (row,) = self.jsonl_rows(self.batch(LAST, *target).stdout)
        self.assertTrue(row["output"].startswith("=out, 日本"), row["output"])
        run = self.batch(LAST, *target, "--format", "csv")
        (record,) = self.csv_rows(run.stdout)
        self.assertEqual(record[2], "'" + row["output"])
        self.assertIn(Path(row["output"]), run.created)

    def test_bad_arguments_are_rejected(self):
        job = (LAST, *TO_OUT)
        cases = (
            (),
            TO_OUT,
            (LAST,),
            (LAST, "--output-dir"),
            (*job, "--unknown"),
            (*job, "--pages", "1"),
            (*job, "--output", "single.pdf"),
            *((*job, "--jobs", value) for value in ("0", "9", "-1", "1.5", "two", "")),
            (*job, "--jobs"),
            *((*job, "--format", value) for value in ("xml", "")),
            (*job, "--format"),
            (*job, "--target", "large"),
            (*job, "--output-dir", "other"),
            (*job, "--recursive", "--recursive"),
            (*job, "--jobs", "2", "--jobs", "2"),
            (*job, "--format", "csv", "--format", "csv"),
            (*job, "--json", "--json"),
            (*job, "--target", "1MB", "--target", "1MB"),
            (*job, *COMPRESS, *COMPRESS),
            (*job, "--format", "json", "--json"),
            (*job, "--json", "--format", "csv"),
        )
        for args in cases:
            with self.subTest(args=args):
                outcome = self.check_global_error(self.run_cli("batch", *args))
                self.assertEqual(outcome, "invalid_input")

    def test_folder_without_inputs_is_rejected(self):
        files = {"folder/note.txt": b"text", "folder/sub/c.pdf": SOURCES["text"]}
        run = self.run_cli("batch", "folder", *TO_OUT, files=files)
        self.assertEqual(self.check_global_error(run), "invalid_input")

    def test_existing_destination_is_rejected(self):
        # run_cli checks that the existing file stays unchanged.
        files = {LAST: SOURCES["text"], f"{OUT}/000001.pdf": b"keep this file"}
        self.check_global_error(self.run_cli("batch", LAST, *TO_OUT, files=files))

    def test_stdin_is_not_an_input(self):
        # The contract leaves open whether a dash is a usage error or a missing file.
        run = self.run_cli("batch", "-", *TO_OUT, files={}, data=SOURCES["text"])
        self.assertEqual(run.code, 3, run.stdout + run.stderr)
        self.assertEqual([path for path in run.created if path.suffix == ".pdf"], [])


if __name__ == "__main__":
    unittest.main()
