"""End to end tests for folder discovery and output safety in the batch command.

Each valid input has its own page count, so a report row can be matched to its source.
BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

from test_inspection import TIMEOUT_SECONDS, cli_path
from test_stdio import numbered_pdf

OUT = "out"
INVALID_INPUT = 3
OUTPUT_ERROR = 4
MAX_JOBS = 10_000
# The contract allows 32 levels but does not say whether the named folder is level 0 or 1.
# These two depths are on the same side of the limit under either reading.
ALLOWED_DEPTH = 30
EXCESSIVE_DEPTH = 34
GARBAGE = b"neither a PDF nor an image"


class Run(NamedTuple):
    code: int
    stdout: bytes
    stderr: bytes
    created: dict


class BatchFoldersTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, name, content):
        """Writes bytes, or a PDF with the given number of pages."""
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(numbered_pdf(content) if isinstance(content, int) else content)

    def link(self, name, target, is_directory=False):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.symlink_to(target, target_is_directory=is_directory)
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"symbolic links are not available ({error})")

    def snapshot(self):
        """Maps each path to its link target, its content, or None for a directory."""
        found = {}
        for root, directories, files in os.walk(self.directory):
            for name in (*directories, *files):
                path = Path(root, name)
                if path.is_symlink():
                    value = ("link", os.readlink(path))
                else:
                    value = path.read_bytes() if path.is_file() else None
                found[path.relative_to(self.directory).as_posix()] = value
        return found

    def batch(self, *args, out=OUT):
        """Runs batch and checks that everything that was there before is unchanged."""
        before = self.snapshot()
        result = subprocess.run(
            [str(self.cli), "batch", *args, "--output-dir", out],
            cwd=self.directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        after = self.snapshot()
        for name, content in before.items():
            self.assertIn(name, after)
            self.assertTrue(after.pop(name) == content, f"{name} changed")
        return Run(result.returncode, result.stdout, result.stderr, after)

    def check_rows(self, run, expected, out=OUT):
        """Checks the JSONL report and the created files against (input, result) pairs.

        A result is the page count of a saved PDF, the reason of an invalid input, or None for
        an invalid input with any reason.
        """
        failed = any(not isinstance(wanted, int) for _, wanted in expected)
        self.assertEqual(run.code, INVALID_INPUT if failed else 0, run.stdout + run.stderr)
        self.assertEqual(run.stderr, b"")
        text = run.stdout.decode("utf-8")
        self.assertTrue(text.endswith("\n"), text)
        rows = [json.loads(line) for line in text[:-1].split("\n")]
        self.assertEqual(
            [Path(row["input"]).as_posix() for row in rows], [name for name, _ in expected]
        )

        created = {out}
        for index, (row, (name, wanted)) in enumerate(zip(rows, expected), start=1):
            with self.subTest(input=name, index=index):
                self.assertEqual(list(row), ["index", "input", "output", "result"])
                output = f"{out}/{index:06d}.pdf"
                self.assertEqual(row["index"], index)
                self.assertEqual(Path(row["output"]).as_posix(), output)
                result = row["result"]
                if isinstance(wanted, int):
                    created.add(output)
                    self.assertEqual((result["outcome"], result["page_count"]), ("saved", wanted))
                    self.assertIn(output, run.created)
                    data = run.created[output]
                    self.assertTrue(data.startswith(b"%PDF-"), "the output is not a PDF")
                    self.assertEqual(result["actual_bytes"], len(data))
                else:
                    self.assertEqual(result["outcome"], "invalid_input")
                    if wanted is not None:
                        self.assertEqual(result["reason"], wanted)
        self.assertEqual(set(run.created), created)

    def check_global_error(self, run, output=None):
        """Checks one JSON error on standard error, no report and no new files."""
        if output is None:
            code = INVALID_INPUT
            expected = {"outcome": "invalid_input", "reason": "discovery_failed", "path": ""}
        else:
            code = OUTPUT_ERROR
            expected = {"outcome": "output_error", "reason": "create_failed", "path": output}
        self.assertEqual(run.code, code, run.stdout + run.stderr)
        self.assertEqual(run.stdout, b"")
        self.assertEqual(json.loads(run.stderr.decode("utf-8")), expected)
        self.assertEqual(run.created, {})

    def test_folder_order_is_depth_first_by_utf8_name(self):
        # Sorting whole paths would put b-1.pdf and b.pdf before the content of folder b.
        # Sorting by UTF-16 would put the emoji before the full width tilde.
        names = [
            "docs/.hidden/y.pdf",
            "docs/.hidden.pdf",
            "docs/10.pdf",
            "docs/2.pdf",
            "docs/Box.pdf",
            "docs/a.pdf",
            "docs/b/c/z.pdf",
            "docs/b/d.pdf",
            "docs/b-1.pdf",
            "docs/b.pdf",
            "docs/～.pdf",
            "docs/\U0001f642.pdf",
        ]
        recursive = [(name, pages) for pages, name in enumerate(names, start=1)]
        for name, pages in reversed(recursive):
            self.write(name, pages)
        shallow = [(name, pages) for name, pages in recursive if name.count("/") == 1]

        cases = {
            "shallow": ((), shallow),
            "recursive": (("--recursive",), recursive),
            "parallel": (("--recursive", "--jobs", "4"), recursive),
        }
        for out, (options, expected) in cases.items():
            with self.subTest(out):
                self.check_rows(self.batch("docs", *options, out=out), expected, out)

    def test_arguments_keep_their_order_and_expand_in_place(self):
        self.write("z.pdf", 1)
        self.write("docs/b.pdf", 2)
        self.write("docs/a.pdf", 3)
        self.write("notes.txt", GARBAGE)
        self.write("a.pdf", 4)
        run = self.batch("z.pdf", "docs", "notes.txt", "absent.pdf", "a.pdf", "z.pdf")
        self.check_rows(
            run,
            [
                ("z.pdf", 1),
                ("docs/a.pdf", 3),
                ("docs/b.pdf", 2),
                ("notes.txt", None),
                ("absent.pdf", "file_missing"),
                ("a.pdf", 4),
                ("z.pdf", 1),
            ],
        )

    def test_duplicate_basenames_get_separate_outputs(self):
        self.write("docs/one/same.pdf", 1)
        self.write("docs/two/same.pdf", 2)
        self.write("same.pdf", 3)
        run = self.batch("docs", "same.pdf", "--recursive")
        self.check_rows(
            run, [("docs/one/same.pdf", 1), ("docs/two/same.pdf", 2), ("same.pdf", 3)]
        )

    def test_folder_expansion_selects_supported_suffixes(self):
        self.write("docs/a.PDF", 1)
        images = ["b.Jpg", "c.JPEG", "d.png", "e.WebP", "f.heic", "g.HEIF"]
        # Damaged images still get a row, which shows that they were selected.
        for name in (*images, "h.txt", "i.pdf.bak", "pdf"):
            self.write(f"docs/{name}", GARBAGE)
        # A folder is never a job, whatever its name is.
        self.write("docs/j.pdf/inner.txt", GARBAGE)
        run = self.batch("docs")
        self.check_rows(run, [("docs/a.PDF", 1), *((f"docs/{name}", None) for name in images)])

    def test_symlinks_inside_folders_are_skipped(self):
        self.write("docs/m.pdf", 1)
        self.write("docs/sub/n.pdf", 2)
        self.write("outside/secret.pdf", 3)
        self.link("docs/a.pdf", Path("..", "outside", "secret.pdf"))
        self.link("docs/b", Path("..", "outside"), is_directory=True)
        self.link("docs/dangling.pdf", "absent.pdf")
        self.link("docs/sub/cycle", "..", is_directory=True)
        run = self.batch("docs", "--recursive")
        self.check_rows(run, [("docs/m.pdf", 1), ("docs/sub/n.pdf", 2)])

    def test_explicit_symlinks_are_invalid_rows(self):
        self.write("docs/a.pdf", 1)
        self.write("good.pdf", 2)
        self.link("file.pdf", "good.pdf")
        self.link("folder", "docs", is_directory=True)
        self.link("dangling.pdf", "absent.pdf")
        run = self.batch("file.pdf", "folder", "dangling.pdf", "good.pdf")
        self.check_rows(
            run,
            [
                ("file.pdf", "symlink_input"),
                ("folder", "symlink_input"),
                ("dangling.pdf", "symlink_input"),
                ("good.pdf", 2),
            ],
        )

    def test_empty_expansion_creates_nothing(self):
        (self.directory / "empty").mkdir()
        self.write("unsupported/notes.txt", GARBAGE)
        self.write("nested/sub/a.pdf", 1)
        # A usage error has the same exit status but says nothing about discovery.
        usage = self.batch("empty", "--bad-option")
        self.assertEqual(usage.code, INVALID_INPUT)
        self.assertEqual(json.loads(usage.stderr)["reason"], "invalid_arguments")
        self.assertEqual(usage.created, {})
        with self.assertRaises(AssertionError):
            self.check_global_error(usage)
        cases = (
            ("empty",),
            ("empty", "--recursive"),
            ("unsupported", "--recursive"),
            ("nested",),
            ("empty", "unsupported"),
        )
        for args in cases:
            with self.subTest(args=args):
                self.check_global_error(self.batch(*args))

    def test_folder_with_only_symlinks_is_empty(self):
        self.write("good.pdf", 1)
        self.link("docs/a.pdf", Path("..", "good.pdf"))
        self.check_global_error(self.batch("docs", "--recursive"))

    def test_folder_depth_is_limited(self):
        self.write("good.pdf", 1)
        for root, depth in (("allowed", ALLOWED_DEPTH), ("excessive", EXCESSIVE_DEPTH)):
            self.write(f"{root}/top.pdf", 2)
            self.write("/".join([root, *["d"] * depth, "deep.pdf"]), 3)

        deep = "/".join(["allowed", *["d"] * ALLOWED_DEPTH, "deep.pdf"])
        run = self.batch("allowed", "--recursive")
        self.check_rows(run, [(deep, 3), ("allowed/top.pdf", 2)])
        # The valid file before the folder must not be processed either.
        self.check_global_error(self.batch("good.pdf", "excessive", "--recursive", out="failed"))
        run = self.batch("good.pdf", "excessive", out="shallow")
        self.check_rows(run, [("good.pdf", 1), ("excessive/top.pdf", 2)], "shallow")

    def test_job_limit_counts_files_and_folder_entries_together(self):
        self.write("docs/a.pdf", 1)
        self.write("docs/b.pdf", 2)
        # Short missing names keep the command line within the limits of every platform.
        self.check_global_error(self.batch("docs", *["x"] * (MAX_JOBS - 1)))

    @unittest.skipUnless(hasattr(os, "geteuid"), "needs POSIX permissions")
    def test_unreadable_folder_stops_the_batch(self):
        if os.geteuid() == 0:
            self.skipTest("root can read every folder")
        self.write("docs/a.pdf", 1)
        locked = self.directory / "docs" / "locked"
        locked.mkdir()
        self.addCleanup(locked.chmod, 0o700)
        locked.chmod(0)
        self.check_global_error(self.batch("docs", "--recursive"))

    @unittest.skipUnless(os.name == "posix", "needs file names made of bytes")
    def test_undecodable_name_stops_the_batch(self):
        self.write("docs/a.pdf", 1)
        name = os.path.join(os.fsencode(self.directory), b"docs", b"\xff.pdf")
        try:
            with open(name, "wb") as target:
                target.write(numbered_pdf(2))
        except OSError as error:
            self.skipTest(f"the file system requires UTF-8 names ({error})")
        self.check_global_error(self.batch("docs"))

    def test_existing_output_path_is_refused(self):
        self.write("docs/a.pdf", 1)
        self.write("taken/000001.pdf", b"keep this file")
        self.write("file", b"keep this file")
        (self.directory / "empty").mkdir()
        # The last two paths are other names for a folder that exists.
        for out in ("taken", "file", "empty", "docs", "docs/../taken", "./docs"):
            with self.subTest(out=out):
                self.check_global_error(self.batch("docs", out=out), output=out)

    def test_symlink_as_output_folder_is_refused(self):
        self.write("docs/a.pdf", 1)
        (self.directory / "empty").mkdir()
        self.link("to-empty", "empty", is_directory=True)
        self.link("to-docs", "docs", is_directory=True)
        self.link("dangling", "absent", is_directory=True)
        for out in ("to-empty", "to-docs", "dangling"):
            with self.subTest(out=out):
                self.check_global_error(self.batch("docs", out=out), output=out)

    def test_output_inside_the_scanned_folder_is_not_an_input(self):
        self.write("docs/a.pdf", 1)
        self.write("docs/z.pdf", 2)
        # The new folder sorts between the inputs, so a late scan would find its files.
        out = "docs/m"
        run = self.batch("docs", "--recursive", out=out)
        self.check_rows(run, [("docs/a.pdf", 1), ("docs/z.pdf", 2)], out)

        # A later batch treats the finished files as ordinary inputs.
        run = self.batch("docs", "--recursive", out="docs/n")
        self.check_rows(
            run,
            [
                ("docs/a.pdf", 1),
                ("docs/m/000001.pdf", 1),
                ("docs/m/000002.pdf", 2),
                ("docs/z.pdf", 2),
            ],
            "docs/n",
        )


if __name__ == "__main__":
    unittest.main()
