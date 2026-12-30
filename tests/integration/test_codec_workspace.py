"""Check that packaging/photocodec/workspace.py makes an isolated codec workspace."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = "packaging/photocodec/workspace.py"
FULL = "packaging/photocodec/full.blood"
CODEC = "libs/photocodec/package.blood"
SUFFIXES = {".blood", ".c", ".m", ".inc", ".h", ".rc", ".ico"}

SELECTED = (
    "workspace.blood",
    "package.lock",
    "apps/cli/package.blood",
    "apps/cli/src/main.blood",
    "apps/desktop/package.blood",
    "apps/desktop/host.m",
    "apps/desktop/app.rc",
    "libs/bloodypdf/package.blood",
    "libs/output/package.blood",
    "libs/output/output.c",
    "libs/output/output.h",
    "libs/output/table.inc",
    CODEC,
    "libs/photocodec/heif.c",
    "libs/photocodec/webp.c",
    "tests/fixtures/photo_consumer/package.blood",
    "tests/fixtures/photo_consumer/src/main.blood",
    "tests/fixtures/desktop_host.c",
    "tests/fixtures/build_desktop_replay.py",
)
EXCLUDED = (
    ".env",
    ".git/config.blood",
    "README.md",
    "extra.blood",
    "docs/sample.blood",
    "apps/cli/.hidden.blood",
    "apps/cli/.cache/cached.c",
    "apps/cli/notes.md",
    "apps/cli/__pycache__/tool.pyc",
    "libs/output/output.o",
    "libs/photocodec/build.py",
    "tests/fixtures/other.c",
    "tests/fixtures/other.py",
    "tests/fixtures/other_consumer/package.blood",
    "tests/integration/helper.c",
)


def snapshot(folder):
    """Map each path to its bytes, its link target, or None for a folder."""
    found = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[name] = ("link", os.readlink(path))
        else:
            found[name] = path.read_bytes() if path.is_file() else None
    return found


def files(folder):
    return {name: data for name, data in snapshot(folder).items() if data is not None}


class CodecWorkspaceTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-codec-workspace-")
        self.addCleanup(holder.cleanup)
        self.holder = Path(holder.name).resolve()
        self.repo = self.holder / "repo"
        for name in SELECTED + EXCLUDED + (FULL,):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"source of {name}\r\n".encode())
        shutil.copyfile(ROOT / SCRIPT, self.repo / SCRIPT)
        self.output = self.holder / "new workspace"

    def run_script(self, output, repo=None):
        script = (repo or self.repo) / SCRIPT
        return subprocess.run(
            [sys.executable, "-B", str(script), "--output", str(output)],
            cwd=self.holder, capture_output=True, text=True, timeout=60,
        )

    def assert_created(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def assert_rejected(self, output):
        before = snapshot(self.holder)
        result = self.run_script(output)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(snapshot(self.holder), before)

    def link(self, path, target):
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"symlinks unavailable: {error}")

    def assert_not_copied(self, name):
        """The script may refuse an unsafe source or omit it, but never copy it."""
        result = self.run_script(self.output)
        self.assertFalse(os.path.lexists(self.output / name))
        if result.returncode == 0:
            self.assertEqual(set(files(self.output)), set(SELECTED))
        else:
            self.assertTrue(result.stderr.strip())
            self.assertNotIn("Traceback", result.stderr)

    def test_copies_only_selected_files_and_leaves_repository_unchanged(self):
        before = snapshot(self.repo)
        self.assert_created(self.run_script(self.output))
        expected = {name: before[name] for name in SELECTED}
        expected[CODEC] = before[FULL]
        self.assertEqual(files(self.output), expected)
        self.assertEqual(snapshot(self.repo), before)

    def test_real_repository_selects_full_codec_and_every_member(self):
        self.assert_created(self.run_script(self.output, ROOT))
        copied = files(self.output)
        self.assertEqual(copied[CODEC], (ROOT / FULL).read_bytes())
        for name, data in copied.items():
            with self.subTest(name=name):
                if name != CODEC:
                    self.assertEqual(data, (ROOT / name).read_bytes())
                if name not in ("package.lock", "tests/fixtures/build_desktop_replay.py"):
                    self.assertIn(Path(name).suffix, SUFFIXES)
        text = copied["workspace.blood"].decode()
        members = re.search(r"members:\s*\[([^\]]*)\]", text).group(1)
        for member in re.findall(r'"([^"]+)"', members):
            self.assertIn(f"{member}/package.blood", copied)

    def test_rejects_missing_parent(self):
        self.assert_rejected(self.holder / "missing" / "workspace")

    def test_rejects_output_inside_repository(self):
        for output in (self.repo / "new", self.repo / "libs" / "new"):
            with self.subTest(output=output):
                self.assert_rejected(output)

    def test_rejects_linked_parent_inside_repository(self):
        alias = self.holder / "alias"
        self.link(alias, self.repo / "libs")
        self.assert_rejected(alias / "new")

    def test_rejects_existing_output(self):
        empty = self.holder / "empty"
        empty.mkdir()
        used = self.holder / "used"
        used.mkdir()
        (used / "keep.txt").write_text("keep", encoding="utf-8")
        plain = self.holder / "plain"
        plain.write_text("keep", encoding="utf-8")
        for output in (empty, used, plain):
            with self.subTest(output=output):
                self.assert_rejected(output)

    def test_does_not_follow_linked_file(self):
        secret = self.holder / "secret.c"
        secret.write_text("secret", encoding="utf-8")
        self.link(self.repo / "libs/output/linked.c", secret)
        self.assert_not_copied("libs/output/linked.c")

    def test_does_not_follow_linked_folder(self):
        outside = self.holder / "outside"
        outside.mkdir()
        (outside / "secret.c").write_text("secret", encoding="utf-8")
        self.link(self.repo / "libs/output/linked", outside)
        self.assert_not_copied("libs/output/linked/secret.c")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes unavailable")
    def test_does_not_read_named_pipe(self):
        os.mkfifo(self.repo / "libs/output/pipe.c")
        self.assert_not_copied("libs/output/pipe.c")


if __name__ == "__main__":
    unittest.main()
