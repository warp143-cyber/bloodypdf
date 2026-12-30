"""Check that workspace.py --mac-sdk stages only the allowed decoder SDK files.

Every SDK here is a folder of placeholder files. No native tool is run.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_codec_workspace import CODEC, FULL, ROOT, SCRIPT, SELECTED, files, snapshot

STAGED = "packaging/photocodec/mac-staged.blood"
STAGE = "libs/photocodec/stage"
REQUIRED_HEADERS = (
    "include/libheif/heif.h",
    "include/libde265/de265.h",
    "include/webp/decode.h",
    "include/webp/types.h",
)
LIBRARIES = ("lib/libheif.dylib", "lib/libde265.dylib", "lib/libwebpdecoder.dylib")
SDK_FILES = REQUIRED_HEADERS + ("include/libheif/heif_version.h",) + LIBRARIES
IGNORED = (
    "README.md",
    "bin/heif-info",
    "include/top.h",
    "include/other/other.h",
    "include/libheif/.hidden.h",
    "include/libheif/notes.txt",
    "include/libheif/heif_cxx.hpp",
    "include/webp/nested/inner.h",
    "lib/.hidden.dylib",
    "lib/libheif.a",
    "lib/libheif.9.dylib",
    "lib/libwebp.dylib",
    "lib/pkgconfig/libheif.pc",
)
MANIFEST_CHANGES = (
    ('libs: ["heif", "webp"]', 'libs: ["heif", "webpdecoder"]'),
    ('c_flags: ["-I/opt/homebrew/include"]', 'c_flags: ["-Istage/include"]'),
    ('ld_flags: ["-L/opt/homebrew/lib"]', 'ld_flags: ["-Lstage/lib"]'),
)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


class MacSdkWorkspaceTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="bloodypdf-mac-sdk-")
        self.addCleanup(holder.cleanup)
        self.holder = Path(holder.name).resolve()
        self.repo = self.holder / "repo"
        for name in SELECTED + (FULL, STAGED):
            write(self.repo / name, f"source of {name}\r\n")
        shutil.copyfile(ROOT / SCRIPT, self.repo / SCRIPT)
        self.output = self.holder / "new workspace"

    def make_sdk(self, name="mac sdk", names=SDK_FILES):
        sdk = self.holder / name
        for item in names:
            write(sdk / item, f"sdk {item}\r\n")
        return sdk

    def link(self, path, target):
        """Replace a file or folder with a link, keeping the target text as given."""
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
        try:
            path.symlink_to(target, target_is_directory=(path.parent / target).is_dir())
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"symlinks unavailable: {error}")

    def run_script(self, sdk=None, output=None, repo=None):
        command = [sys.executable, "-B", str((repo or self.repo) / SCRIPT)]
        command += ["--output", str(output or self.output)]
        if sdk is not None:
            command += ["--mac-sdk", str(sdk)]
        return subprocess.run(
            command, cwd=self.holder, capture_output=True, text=True, timeout=60,
        )

    def expected(self, names=SDK_FILES):
        """Return the full generated tree, with placeholder SDK contents."""
        tree = {name: (self.repo / name).read_bytes() for name in SELECTED}
        tree[CODEC] = (self.repo / STAGED).read_bytes()
        tree.update({f"{STAGE}/{name}": f"sdk {name}\r\n".encode() for name in names})
        return tree

    def assert_clean_failure(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        # An unknown flag also fails cleanly, but proves nothing about the SDK.
        self.assertNotIn("unrecognized arguments", result.stderr)

    def assert_rejected(self, sdk, output=None):
        """The run must fail and leave every file, link and folder as it was."""
        before = snapshot(self.holder)
        self.assert_clean_failure(self.run_script(sdk, output))
        self.assertEqual(snapshot(self.holder), before)

    def assert_staged(self, sdk, expected):
        """Links appear as tuples in files(), so equality also rules them out."""
        before = snapshot(self.holder)
        result = self.run_script(sdk)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(files(self.output), expected)
        shutil.rmtree(self.output)
        self.assertEqual(snapshot(self.holder), before)

    def test_stages_only_allowed_files(self):
        sdk = self.make_sdk("sdk with spaces", SDK_FILES + IGNORED)
        for path in (sdk, sdk.relative_to(self.holder)):
            with self.subTest(path=path):
                self.assert_staged(path, self.expected())

    def test_default_output_does_not_need_the_mac_manifest(self):
        (self.repo / STAGED).unlink()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        copied = files(self.output)
        self.assertEqual(set(copied), set(SELECTED))
        self.assertEqual(copied[CODEC], (self.repo / FULL).read_bytes())

    def test_real_manifest_changes_only_the_link_settings(self):
        text = (ROOT / FULL).read_text(encoding="utf-8")
        for old, new in MANIFEST_CHANGES:
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        staged = (ROOT / STAGED).read_text(encoding="utf-8")
        self.assertEqual(staged.split(), text.split())

    def test_real_repository_uses_the_mac_manifest(self):
        default = self.holder / "default"
        result = self.run_script(output=default, repo=ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = files(default)
        expected[CODEC] = (ROOT / STAGED).read_bytes()
        for name in SDK_FILES:
            expected[f"{STAGE}/{name}"] = f"sdk {name}\r\n".encode()
        result = self.run_script(self.make_sdk(), repo=ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(files(self.output), expected)

    def test_copies_versioned_library_links_as_regular_files(self):
        for kind in ("direct", "chained", "absolute"):
            with self.subTest(kind=kind):
                sdk = self.make_sdk(f"{kind} sdk")
                expected = self.expected()
                for name in LIBRARIES:
                    path = sdk / name
                    versioned = path.with_name(f"{path.stem}.1.2.3.dylib")
                    write(versioned, f"versioned {name}")
                    target = versioned if kind == "absolute" else Path(versioned.name)
                    if kind == "chained":
                        middle = path.with_name(f"{path.stem}.1.dylib")
                        self.link(middle, target)
                        target = Path(middle.name)
                    self.link(path, target)
                    expected[f"{STAGE}/{name}"] = f"versioned {name}".encode()
                self.assert_staged(sdk, expected)

    def test_rejects_missing_or_irregular_required_files(self):
        for index, name in enumerate(REQUIRED_HEADERS + LIBRARIES):
            sdk = self.make_sdk(f"sdk {index}")
            (sdk / name).unlink()
            with self.subTest(name=name, state="missing"):
                self.assert_rejected(sdk)
            (sdk / name).mkdir()
            with self.subTest(name=name, state="folder"):
                self.assert_rejected(sdk)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes unavailable")
    def test_does_not_read_named_pipes(self):
        for index, name in enumerate((REQUIRED_HEADERS[0], LIBRARIES[0])):
            with self.subTest(name=name):
                sdk = self.make_sdk(f"sdk {index}")
                (sdk / name).unlink()
                os.mkfifo(sdk / name)
                self.assert_rejected(sdk)

    def test_rejects_unsafe_library_links(self):
        outside = self.holder / "outside"
        write(outside / "real.dylib", "outside")
        targets = {
            "absolute outside": outside / "real.dylib",
            "relative outside": Path("../../outside/real.dylib"),
            "beside lib": Path("../other/real.dylib"),
            "shared name prefix": Path("../lib-old/real.dylib"),
            "through linked folder": Path("versions/real.dylib"),
            "chain outside": Path("middle.dylib"),
            "folder": Path("folder"),
            "dangling": Path("missing.dylib"),
        }
        for index, name in enumerate(LIBRARIES):
            sdk = self.make_sdk(f"sdk {index}")
            write(sdk / "other/real.dylib", "beside")
            write(sdk / "lib-old/real.dylib", "old")
            (sdk / "lib/folder").mkdir()
            self.link(sdk / "lib/versions", outside)
            self.link(sdk / "lib/middle.dylib", outside / "real.dylib")
            loop = Path(Path(name).name)
            for kind, target in {**targets, "loop": loop}.items():
                with self.subTest(name=name, kind=kind):
                    self.link(sdk / name, target)
                    self.assert_rejected(sdk)

    def test_rejects_linked_folders(self):
        folders = ("include", "include/libheif", "include/libde265", "include/webp", "lib")
        for index, name in enumerate(folders):
            for place in ("inside", "outside"):
                with self.subTest(name=name, place=place):
                    sdk = self.make_sdk(f"{place} {index}")
                    parent = sdk if place == "inside" else self.holder
                    real = parent / f"real {index}"
                    shutil.copytree(sdk / name, real)
                    self.link(sdk / name, real)
                    self.assert_rejected(sdk)

    def test_rejects_linked_required_headers(self):
        for index, name in enumerate(REQUIRED_HEADERS):
            with self.subTest(name=name):
                sdk = self.make_sdk(f"sdk {index}")
                real = (sdk / name).with_name("real.h")
                write(real, "real")
                self.link(sdk / name, Path(real.name))
                self.assert_rejected(sdk)

    def test_never_copies_linked_optional_header(self):
        """The script may refuse or omit an extra linked header."""
        sdk = self.make_sdk()
        outside = self.holder / "outside.h"
        write(outside, "outside")
        self.link(sdk / "include/webp/extra.h", outside)
        result = self.run_script(sdk)
        if result.returncode == 0:
            self.assertEqual(files(self.output), self.expected())
        else:
            self.assert_clean_failure(result)
            self.assertFalse(os.path.lexists(self.output))

    def test_rejects_invalid_sdk_roots(self):
        plain = self.holder / "plain"
        write(plain, "plain")
        alias = self.holder / "alias"
        self.link(alias, self.make_sdk())
        inside = self.make_sdk("repo/vendor sdk")
        repo_alias = self.holder / "repo alias"
        self.link(repo_alias, self.repo)
        roots = {
            "missing": self.holder / "missing",
            "file": plain,
            "link": alias,
            "inside project": inside,
            "inside project through link": repo_alias / "vendor sdk",
        }
        for kind, sdk in roots.items():
            with self.subTest(kind=kind):
                self.assert_rejected(sdk)

    def test_rejects_missing_or_linked_mac_manifest(self):
        sdk = self.make_sdk()
        manifest = self.repo / STAGED
        manifest.unlink()
        with self.subTest(state="missing"):
            self.assert_rejected(sdk)
        with self.subTest(state="link"):
            self.link(manifest, self.repo / FULL)
            self.assert_rejected(sdk)

    def test_preserves_occupied_output(self):
        sdk = self.make_sdk()
        empty = self.holder / "empty"
        empty.mkdir()
        used = self.holder / "used"
        write(used / "keep.txt", "keep")
        plain = self.holder / "plain"
        write(plain, "keep")
        for output in (empty, used, plain):
            with self.subTest(output=output.name):
                self.assert_rejected(sdk, output)
        with self.subTest(output="dangling link"):
            dangling = self.holder / "dangling"
            self.link(dangling, self.holder / "absent")
            self.assert_rejected(sdk, dangling)

    @unittest.skipUnless(
        hasattr(os, "geteuid") and os.geteuid() != 0, "needs enforced file permissions",
    )
    def test_removes_partial_output_when_a_copy_fails(self):
        sdk = self.make_sdk()
        for name in (REQUIRED_HEADERS[0], LIBRARIES[-1]):
            with self.subTest(name=name):
                before = snapshot(self.holder)
                path = sdk / name
                mode = path.stat().st_mode
                path.chmod(0)
                try:
                    result = self.run_script(sdk)
                finally:
                    path.chmod(mode)
                self.assert_clean_failure(result)
                self.assertEqual(snapshot(self.holder), before)


if __name__ == "__main__":
    unittest.main()
