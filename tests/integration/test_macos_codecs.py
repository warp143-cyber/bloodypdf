"""Photo bundle checks with small programs and libraries built by the real Mac toolchain."""

import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "macos" / "photos.py"
REVISION = "b" * 40
DESKTOP = "Contents/MacOS/BloodyPDF"
CLI = "Contents/Helpers/bloodypdf"
FRAMEWORKS = "Contents/Frameworks"
LEAN_FILES = {
    CLI,
    "Contents/Info.plist",
    DESKTOP,
    "Contents/Resources/LICENSE",
    "Contents/Resources/bloodypdf.icns",
    "Contents/Resources/provenance.json",
}
SYSTEM = ("/usr/lib/", "/System/Library/")
TOOLS = ("clang", "otool", "install_name_tool", "codesign")


def toolchain_available():
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return False
    if shutil.which("xcrun") is None:
        return False
    return all(
        subprocess.run(["xcrun", "--find", tool], capture_output=True).returncode == 0
        for tool in TOOLS
    )


def run(*command):
    """Return standard output, and keep the tool's own message when it fails."""
    arguments = [str(item) for item in command]
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(f"{arguments} failed: {result.stderr}")
    return result.stdout


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root):
    """Describe every entry without following symlinks."""
    entries = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            entries[path] = os.readlink(path)
        else:
            entries[path] = "directory" if path.is_dir() else sha256(path)
    return entries


def symbol(path):
    return path.name.split(".")[0] + "_value"


def compile_c(output, body, libraries, minimum, options=()):
    source = output.with_name(output.name + ".c")
    declarations = [f"int {symbol(library)}(void);" for library in libraries]
    source.write_text("\n".join(["#include <stdio.h>", *declarations, body, ""]))
    command = ["xcrun", "clang", "-arch", "arm64", f"-mmacosx-version-min={minimum}"]
    # Relocated names can be longer than the originals.
    command += ["-Wl,-headerpad_max_install_names", source, *libraries, *options]
    run(*command, "-o", output)
    source.unlink()
    return output


def total(value, libraries):
    return " + ".join([str(value), *(f"{symbol(library)}()" for library in libraries)])


def make_library(output, value, libraries=(), install=None, minimum="12.0"):
    body = f"int {symbol(output)}(void) {{ return {total(value, libraries)}; }}"
    options = ["-dynamiclib", "-install_name", install or output]
    options += ["-Xlinker", "-rpath", "-Xlinker", output.parent]
    return compile_c(output, body, libraries, minimum, options)


def make_program(output, label, libraries, minimum="12.0"):
    result = total(0, libraries)
    body = f'int main(void) {{ printf("{label} %d\\n", {result}); return 0; }}'
    options = []
    for path in (*dict.fromkeys(library.parent for library in libraries), "@loader_path/../lib"):
        options += ["-Xlinker", "-rpath", "-Xlinker", path]
    return compile_c(output, body, libraries, minimum, options)


def nonsystem_links(path):
    """Return linked names, including a library's own identity."""
    lines = run("xcrun", "otool", "-L", path).splitlines()
    names = [line.strip().split(" (compatibility")[0] for line in lines if line[:1].isspace()]
    return {name for name in names if not name.startswith(SYSTEM)}


@unittest.skipUnless(toolchain_available(), "needs Apple silicon and Xcode tools")
class MacCodecsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.fixtures = Path(temporary.name).resolve() / "private inputs"
        cls.originals = cls.fixtures / "original libraries"
        cls.originals.mkdir(parents=True)
        folder = cls.originals
        # One chain uses @rpath names and the other uses absolute paths. The absolute
        # libheif name is a symlink to a longer versioned file, as package managers do.
        cls.sharpyuv = make_library(
            folder / "libsharpyuv.0.dylib", 1, install="@rpath/libsharpyuv.0.dylib"
        )
        cls.webp = make_library(
            folder / "libwebp.7.dylib", 2, [cls.sharpyuv], install="@rpath/libwebp.7.dylib"
        )
        cls.de265 = make_library(folder / "libde265.0.dylib", 4)
        cls.heif = folder / "libheif.1.dylib"
        versioned = folder / "libheif.1.2.3.dylib"
        make_library(versioned, 8, [cls.de265], install=cls.heif, minimum="12.3")
        cls.heif.symlink_to(versioned.name)
        cls.libraries = [cls.webp, cls.heif, cls.sharpyuv, cls.de265]
        linked = [cls.heif, cls.webp]
        cls.binary = make_program(cls.fixtures / "built desktop", "desktop", linked)
        cls.cli = make_program(cls.fixtures / "built cli", "cli", linked)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve() / "private build"
        self.work.mkdir()
        self.output = self.work / "BloodyPDF.app"

    def package(self, binary=None, cli=None, libraries=None, revision=REVISION, output=None):
        command = [sys.executable, "-B", SCRIPT, "--binary", binary or self.binary]
        command += ["--cli", cli or self.cli, "--revision", revision]
        command += ["--output", output or self.output]
        for library in self.libraries if libraries is None else libraries:
            command += ["--library", library]
        arguments = [str(item) for item in command]
        return subprocess.run(arguments, capture_output=True, text=True, timeout=120)

    def assert_packaged(self, **arguments):
        result = self.package(**arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def assert_refused(self, **arguments):
        before = snapshot(self.work), snapshot(self.fixtures)
        result = self.package(**arguments)
        self.assertIn(result.returncode, (1, 2), result.stderr)
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual((snapshot(self.work), snapshot(self.fixtures)), before)

    def read_info(self):
        return plistlib.loads((self.output / "Contents/Info.plist").read_bytes())

    def launch(self, path):
        environment = {
            name: value for name, value in os.environ.items() if not name.startswith("DYLD_")
        }
        return subprocess.run(
            [str(path)], capture_output=True, text=True, timeout=30, env=environment
        )

    def test_copied_programs_run_without_original_libraries(self):
        self.assert_packaged()
        copied = self.work / "another place" / "BloodyPDF.app"
        shutil.copytree(self.output, copied, symlinks=True)
        shutil.rmtree(self.output)
        moved = self.originals.with_name("moved libraries")
        self.originals.rename(moved)
        try:
            # The unpackaged program must fail, or the launches below prove nothing.
            self.assertNotEqual(self.launch(self.binary).returncode, 0)
            for name, label in ((DESKTOP, "desktop"), (CLI, "cli")):
                with self.subTest(label):
                    result = self.launch(copied / name)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, f"{label} 15\n")
        finally:
            moved.rename(self.originals)

    def test_links_are_relocated_and_signatures_verify(self):
        self.assert_packaged()
        program = {
            "@executable_path/../Frameworks/libheif.1.dylib",
            "@executable_path/../Frameworks/libwebp.7.dylib",
        }
        expected = {
            DESKTOP: program,
            CLI: program,
            f"{FRAMEWORKS}/libheif.1.dylib": {
                "@loader_path/libheif.1.dylib",
                "@loader_path/libde265.0.dylib",
            },
            f"{FRAMEWORKS}/libwebp.7.dylib": {
                "@loader_path/libwebp.7.dylib",
                "@loader_path/libsharpyuv.0.dylib",
            },
            f"{FRAMEWORKS}/libde265.0.dylib": {"@loader_path/libde265.0.dylib"},
            f"{FRAMEWORKS}/libsharpyuv.0.dylib": {"@loader_path/libsharpyuv.0.dylib"},
        }
        for name, links in expected.items():
            with self.subTest(name):
                path = self.output / name
                self.assertEqual(nonsystem_links(path), links)
                self.assertNotIn("LC_RPATH", run("xcrun", "otool", "-l", path))
                if name.startswith(FRAMEWORKS):
                    identity = run("xcrun", "otool", "-D", path).splitlines()[-1]
                    self.assertEqual(identity, f"@loader_path/{path.name}")
                # Copy out so codesign checks the file, not the unsigned app around it.
                alone = shutil.copy2(path, self.work / f"alone {path.name}.check")
                run("xcrun", "codesign", "--verify", "--strict", alone)

    def test_metadata_matches_final_files_and_inputs_are_unchanged(self):
        before = snapshot(self.fixtures)
        result = self.assert_packaged()
        self.assertEqual(snapshot(self.fixtures), before)
        self.assertEqual(set(self.work.iterdir()), {self.output})
        names = sorted(f"{FRAMEWORKS}/{library.name}" for library in self.libraries)
        files = {
            path.relative_to(self.output).as_posix()
            for path in self.output.rglob("*")
            if not path.is_dir()
        }
        self.assertEqual(files, LEAN_FILES | set(names))
        self.assertFalse(any(path.is_symlink() for path in self.output.rglob("*")))
        digest = sha256(self.output / DESKTOP)
        self.assertEqual(result.stdout.split()[0], digest)
        resources = self.output / "Contents/Resources"
        self.assertEqual(
            json.loads((resources / "provenance.json").read_text()),
            {
                "channel": "source-candidate",
                "cli": {"executable": CLI, "sha256": sha256(self.output / CLI)},
                "executable": DESKTOP,
                "libraries": [
                    {"path": name, "sha256": sha256(self.output / name)} for name in names
                ],
                "photo_codecs": ["HEIC", "WebP"],
                "revision": REVISION,
                "sha256": digest,
                "target": "macos-arm64",
            },
        )
        self.assertEqual(sha256(resources / "LICENSE"), sha256(ROOT / "LICENSE"))
        icon = resources / "bloodypdf.icns"
        self.assertEqual(sha256(icon), sha256(ROOT / "assets/bloodypdf.icns"))

    def test_info_lists_photo_types_and_library_minimum(self):
        self.assert_packaged()
        info = self.read_info()
        self.assertEqual(info["CFBundleIdentifier"], "org.bloodypdf.desktop")
        self.assertEqual(info["CFBundleIconFile"], "bloodypdf.icns")
        self.assertEqual(info["LSMinimumSystemVersion"], "12.3")
        types = info["CFBundleDocumentTypes"]
        self.assertCountEqual(
            [name for item in types for name in item["LSItemContentTypes"]],
            [
                "public.jpeg",
                "public.png",
                "com.adobe.pdf",
                "public.heic",
                "org.webmproject.webp",
            ],
        )
        for item in types:
            self.assertEqual(item["CFBundleTypeRole"], "Viewer")

    def test_program_minimum_is_compared_by_number(self):
        # As text, 12.10 would sort before the 12.3 that libheif needs.
        cli = make_program(self.work / "newer cli", "cli", [self.heif, self.webp], "12.10")
        self.assert_packaged(cli=cli)
        self.assertEqual(self.read_info()["LSMinimumSystemVersion"], "12.10")

    def test_webp_decoder_library_is_accepted(self):
        name = "libwebpdecoder.3.dylib"
        decoder = make_library(self.work / name, 3, install=f"@rpath/{name}")
        linked = [self.heif, decoder]
        self.assert_packaged(
            binary=make_program(self.work / "decoder desktop", "desktop", linked),
            cli=make_program(self.work / "decoder cli", "cli", linked),
            libraries=[*linked, self.de265],
        )
        self.assertTrue((self.output / FRAMEWORKS / name).is_file())

    def test_missing_duplicate_and_unused_libraries_are_refused(self):
        elsewhere = self.work / "elsewhere"
        elsewhere.mkdir()
        unused = make_library(elsewhere / "libaom.3.dylib", 5)
        rpath_copy = shutil.copy2(self.sharpyuv, elsewhere / self.sharpyuv.name)
        absolute_copy = shutil.copy2(self.de265, elsewhere / self.de265.name)
        cases = {
            "no libraries": [],
            "unused": [*self.libraries, unused],
            "repeated": [*self.libraries, self.webp],
            "same name twice": [*self.libraries, rpath_copy],
            "not the linked absolute path": [self.webp, self.heif, self.sharpyuv, absolute_copy],
        }
        for library in self.libraries:
            remaining = [item for item in self.libraries if item != library]
            cases[f"missing {library.name}"] = remaining
        for label, libraries in cases.items():
            with self.subTest(label):
                self.assert_refused(libraries=libraries)

    def test_unusable_library_files_are_refused(self):
        others = [self.webp, self.heif, self.de265]
        name = self.sharpyuv.name
        for label in ("absent", "directory", "text", "program"):
            (self.work / label).mkdir()
        (self.work / "directory" / name).mkdir()
        (self.work / "text" / name).write_bytes(b"not a library")
        shutil.copy2(self.binary, self.work / "program" / name)
        for label in ("absent", "directory", "text", "program"):
            with self.subTest(label):
                self.assert_refused(libraries=[*others, self.work / label / name])

    def test_unrecognized_dependencies_are_refused(self):
        for name in ("libother.1.dylib", "libaom.beta.dylib"):
            extra = make_library(self.work / name, 6)
            linked = [self.heif, self.webp, extra]
            program = make_program(self.work / f"links {name}", "extra", linked)
            for role in ("binary", "cli"):
                for libraries in (self.libraries, [*self.libraries, extra]):
                    with self.subTest(name=name, role=role, count=len(libraries)):
                        self.assert_refused(libraries=libraries, **{role: program})

    def test_both_programs_must_link_both_codecs(self):
        # The other program still links every library, so none is unused.
        for library in (self.heif, self.webp):
            program = make_program(self.work / f"only {library.name}", "partial", [library])
            for role in ("binary", "cli"):
                with self.subTest(only=library.name, role=role):
                    self.assert_refused(**{role: program})

    def test_invalid_arguments_write_nothing(self):
        text = self.work / "notes.txt"
        text.write_bytes(b"mine")
        cases = {
            "short revision": {"revision": "abc123"},
            "wrong name": {"output": self.work / "Other.app"},
            "missing parent": {"output": self.work / "absent" / "BloodyPDF.app"},
            "missing binary": {"binary": self.work / "absent"},
            "text binary": {"binary": text},
            "library as cli": {"cli": self.webp},
        }
        for label, arguments in cases.items():
            with self.subTest(label):
                self.assert_refused(**arguments)

    def test_existing_output_is_unchanged(self):
        with self.subTest("file"):
            self.output.write_bytes(b"existing")
            self.assert_refused()
        self.output.unlink()
        with self.subTest("directory"):
            self.output.mkdir()
            (self.output / "notes.txt").write_bytes(b"mine")
            self.assert_refused()
        shutil.rmtree(self.output)
        directory = self.work / "elsewhere"
        directory.mkdir()
        for target in (directory, self.binary, self.work / "absent"):
            with self.subTest(symlink=target.name):
                self.output.symlink_to(target)
                self.assert_refused()
                self.output.unlink()


if __name__ == "__main__":
    unittest.main()
