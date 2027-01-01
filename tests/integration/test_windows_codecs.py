"""Private Windows photo ZIP checks. Runs the real command on synthetic PE images."""

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from windows_pe_fixture import IDATA_RAW, KINDS, pe

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "desktop" / "windows" / "photos.py"
REVISION = "c" * 40
HEIF, WEBP = "libheif.dll", "libwebpdecoder.dll"
APP_IMPORTS = ("KERNEL32.dll", "USER32.dll", HEIF, WEBP)
CODEC_IMPORTS = ("KERNEL32.dll", "ucrtbase.dll", "api-ms-win-crt-heap-l1-1-0.dll")
APPS, CODECS = ("binary", "cli"), ("heif", "webp")
RUNTIMES = ("pdfium", *CODECS)

INPUT_KINDS = {"binary": "gui", "cli": "console", "heif": "dll", "webp": "dll"}
IMPORT_DIRECTORY = 64 + 24 + 112 + 8  # File offset of data directory 1.
OUTSIDE = 0x7FFF0000  # An address no section maps.


def digest(data):
    return hashlib.sha256(data).hexdigest()


def patched(image, offset, *values):
    data = bytearray(image)
    struct.pack_into(f"<{len(values)}I", data, offset, *values)
    return bytes(data)


def without(names, *dropped):
    return tuple(name for name in names if name not in dropped)


class WindowsPhotoPackageTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "photo build"
        self.root.mkdir()
        self.output = self.root / "BloodyPDF photos.zip"
        self.images = {
            "binary": pe("gui", APP_IMPORTS, b"desktop"),
            "cli": pe("console", APP_IMPORTS, b"command line"),
            "pdfium": pe("dll", ("KERNEL32.dll",), b"pdf"),
            "heif": pe("dll", CODEC_IMPORTS, b"heif"),
            "webp": pe("dll", CODEC_IMPORTS, b"webp"),
            "notices": "PDFium, libheif, libde265, libwebp ©\r\n".encode(),
        }
        self.inputs = {
            name: self.write(f"input {name}", data) for name, data in self.images.items()
        }

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def arguments(self, **changes):
        """Name every option. DLL hashes follow the chosen files unless overridden."""
        options = {**self.inputs, "revision": REVISION, "output": self.output, **changes}
        for name in RUNTIMES:
            path = options[name]
            actual = digest(path.read_bytes()) if path.is_file() else "0" * 64
            options.setdefault(f"{name}_sha256", actual)
        return [
            str(part)
            for name, value in options.items()
            for part in ("--" + name.replace("_", "-"), value)
        ]

    def run_command(self, arguments):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *arguments],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=self.root,
        )

    def snapshot(self):
        state = {}
        for path in self.root.rglob("*"):
            if path.is_symlink():
                state[path] = os.readlink(path)
            else:
                state[path] = path.read_bytes() if path.is_file() else None
        return state

    def assert_builds(self, **changes):
        """The command adds only the ZIP and prints its hash."""
        output = changes.get("output", self.output)
        before = self.snapshot()
        result = self.run_command(self.arguments(**changes))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = output.read_bytes()
        self.assertEqual(result.stdout, f"{digest(data)}  {output.name}\n")
        self.assertEqual(self.snapshot(), {**before, output: data})
        return data

    def assert_stops(self, status, arguments):
        """The command explains a failure and changes nothing on disk."""
        before = self.snapshot()
        result = self.run_command(arguments)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def assert_refused(self, **changes):
        self.assert_stops(1, self.arguments(**changes))

    def assert_image_refused(self, option, image):
        self.assert_refused(**{option: self.write("changed image", image)})

    def test_package_has_codecs_beside_both_programs(self):
        self.assert_builds()
        expected = {
            "BloodyPDF.exe": self.images["binary"],
            "bin/bloodypdf.exe": self.images["cli"],
            "pdfium.dll": self.images["pdfium"],
            "LICENSE": (ROOT / "LICENSE").read_bytes(),
            "THIRD_PARTY_NOTICES.txt": self.images["notices"],
        }
        for folder in ("", "bin/"):
            expected[folder + HEIF] = self.images["heif"]
            expected[folder + WEBP] = self.images["webp"]
        programs = {"BloodyPDF.exe", "bin/bloodypdf.exe"}
        with zipfile.ZipFile(self.output) as package:
            self.assertIsNone(package.testzip())
            self.assertEqual(
                sorted(package.namelist()), sorted([*expected, "provenance.json"])
            )
            for name, data in expected.items():
                self.assertEqual(package.read(name), data, name)
            for info in package.infolist():
                mode = 0o755 if info.filename in programs else 0o644
                self.assertEqual(info.external_attr >> 16 & 0o7777, mode, info.filename)
            provenance = json.loads(package.read("provenance.json"))
        self.assertEqual(
            provenance,
            {
                "channel": "source-candidate",
                "executable": "BloodyPDF.exe",
                "files": {name: digest(data) for name, data in expected.items()},
                "photo_codecs": ["HEIC", "WebP"],
                "revision": REVISION,
                "target": "windows-x64",
                "version": "0.3.1",
            },
        )

    def test_same_inputs_give_same_bytes(self):
        first = self.assert_builds()
        moved = self.root / "moved"
        moved.mkdir()
        changes = {"output": moved / "again.zip"}
        for name, data in self.images.items():
            changes[name] = self.write(f"moved/{name}.copy", data)
            os.utime(changes[name], (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.assert_builds(**changes), first)

    def test_import_names_ignore_case(self):
        changes = {}
        for option, kind in INPUT_KINDS.items():
            names = APP_IMPORTS if option in APPS else CODEC_IMPORTS
            for style in (str.upper, str.lower):
                image = pe(kind, [style(name) for name in names], option.encode())
                changes[option] = self.write(f"{style.__name__} {option}", image)
                output = self.root / f"{style.__name__} {option}.zip"
                with self.subTest(option=option, style=style.__name__):
                    self.assert_builds(**changes, output=output)

    def test_every_option_is_required_in_full(self):
        complete = self.arguments()
        for index in range(0, len(complete), 2):
            option = complete[index]
            with self.subTest(missing=option):
                self.assert_stops(2, complete[:index] + complete[index + 2 :])
            if option.endswith("-sha256"):
                shortened = list(complete)
                shortened[index] = option[:-1]
                with self.subTest(shortened=option):
                    self.assert_stops(2, shortened)

    def test_programs_must_import_both_codecs(self):
        cases = {
            "no HEIF": without(APP_IMPORTS, HEIF),
            "no WebP": without(APP_IMPORTS, WEBP),
            "neither": without(APP_IMPORTS, HEIF, WEBP),
        }
        for option in APPS:
            kind = INPUT_KINDS[option]
            for label, imports in cases.items():
                with self.subTest(option=option, case=label):
                    self.assert_image_refused(option, pe(kind, imports))
            with self.subTest(option=option, case="no import directory"):
                image = patched(self.images[option], IMPORT_DIRECTORY, 0, 0)
                self.assert_image_refused(option, image)

    def test_programs_must_not_import_other_codec_builds(self):
        variants = {
            "heif.dll": HEIF,
            "libheif-1.dll": HEIF,
            "libwebp.dll": WEBP,
            "webpdecoder.dll": WEBP,
        }
        for option in APPS:
            kind = INPUT_KINDS[option]
            for variant, selected in variants.items():
                replaced = (*without(APP_IMPORTS, selected), variant)
                with self.subTest(option=option, replaced=variant):
                    self.assert_image_refused(option, pe(kind, replaced))
                with self.subTest(option=option, added=variant):
                    added = pe(kind, (*APP_IMPORTS, variant))
                    self.assert_image_refused(option, added)

    def test_codecs_must_not_need_unbundled_libraries(self):
        extras = (
            "libde265.dll",
            "libsharpyuv.dll",
            "VCRUNTIME140.dll",
            "kernel32-helper.dll",
            "api-ms-win-core-file-l1-1-0.dll",
        )
        for option in CODECS:
            for extra in extras:
                with self.subTest(option=option, extra=extra):
                    image = pe("dll", (*CODEC_IMPORTS, extra), option.encode())
                    self.assert_image_refused(option, image)

    def test_damaged_import_tables_are_refused(self):
        for option in INPUT_KINDS:
            image = self.images[option]
            cases = {
                "directory outside sections": patched(image, IMPORT_DIRECTORY, OUTSIDE),
                "name outside sections": patched(image, IDATA_RAW + 12, OUTSIDE),
                "section past end": image[:IDATA_RAW],
            }
            for label, data in cases.items():
                with self.subTest(option=option, case=label):
                    self.assert_image_refused(option, data)

    def test_wrong_images_are_refused(self):
        for option, kind in INPUT_KINDS.items():
            imports = APP_IMPORTS if option in APPS else CODEC_IMPORTS
            cases = {
                "empty": b"",
                "text": b"not a program",
                "DOS only": b"MZ" + bytes(62),
                "ARM64": pe(kind, imports, machine=0xAA64),
                "PE32": pe(kind, imports, magic=0x10B),
            }
            for other in KINDS:
                if other != kind:
                    cases[f"{other} image"] = pe(other, imports)
            for label, data in cases.items():
                with self.subTest(option=option, case=label):
                    self.assert_image_refused(option, data)

    def test_libraries_must_match_supplied_hashes(self):
        actual = {name: digest(self.images[name]) for name in RUNTIMES}
        for name, value in actual.items():
            for wrong in ("0" * 64, value[:-1], "g" * 64, ""):
                with self.subTest(option=name, value=wrong):
                    self.assert_refused(**{f"{name}_sha256": wrong})
        with self.subTest("hashes exchanged"):
            self.assert_refused(
                heif_sha256=actual["webp"], webp_sha256=actual["heif"]
            )
        # PowerShell's Get-FileHash prints uppercase.
        upper = {f"{name}_sha256": value.upper() for name, value in actual.items()}
        self.assert_builds(**upper)

    def test_cli_cannot_depend_on_the_desktop_runtime(self):
        for name in ("PDFIUM.DLL", "libpdfium.dll"):
            with self.subTest(library=name):
                self.assert_image_refused("cli", pe("console", (*APP_IMPORTS, name)))

    def test_desktop_must_not_import_another_pdfium_name(self):
        # The ZIP holds pdfium.dll, which cannot satisfy any other name.
        for names in (("libpdfium.dll",), ("pdfium.dll", "LibPDFium.DLL")):
            with self.subTest(libraries=names):
                self.assert_image_refused("binary", pe("gui", (*APP_IMPORTS, *names)))

    def test_runtime_must_be_pdfium_even_with_matching_hash(self):
        # Each image differs from the staged decoders, so only its role is wrong.
        for marker in (b"", b"FPDF_InitLibrary", b"heif", b"webp"):
            with self.subTest(marker=marker):
                image = pe("dll", ("KERNEL32.dll",), marker)
                self.assertNotIn(image, self.images.values())
                self.assert_image_refused("pdfium", image)

    def test_missing_notice_names_are_rejected(self):
        for name in (b"PDFium", b"libheif", b"libde265", b"libwebp"):
            with self.subTest(component=name):
                shortened = self.images["notices"].replace(name, b"")
                self.assert_refused(notices=self.write(name.decode() + ".txt", shortened))

    def test_dlls_cannot_trade_roles_even_with_matching_hashes(self):
        self.assert_refused(heif=self.inputs["webp"], webp=self.inputs["heif"])

    def test_libraries_must_be_distinct(self):
        for option, source in (("heif", "webp"), ("heif", "pdfium"), ("webp", "pdfium")):
            with self.subTest(option=option, source=source):
                self.assert_image_refused(option, self.images[source])

    def test_other_invalid_input_writes_nothing(self):
        absent = self.root / "absent"
        cases = {
            "short revision": {"revision": "abc123"},
            "uppercase revision": {"revision": "C" * 40},
            "wrong suffix": {"output": self.root / "photos.tar.gz"},
            "missing parent": {"output": absent / "photos.zip"},
            "blank notices": {"notices": self.write("blank", b" \r\n")},
            "binary notices": {"notices": self.write("binary", b"a\0b")},
        }
        for name in self.inputs:
            cases[f"missing {name}"] = {name: absent}
            cases[f"directory {name}"] = {name: self.root}
        for label, changes in cases.items():
            with self.subTest(label):
                self.assert_refused(**changes)

    def test_occupied_output_is_unchanged(self):
        self.output.write_bytes(b"existing")
        self.assert_refused()
        self.output.unlink()
        self.output.mkdir()
        self.assert_refused()

    @unittest.skipUnless(os.name == "posix", "needs unprivileged symlinks")
    def test_occupied_symlinks_are_unchanged(self):
        document = self.write("photo A.pdf", b"kept")
        for target in (document, self.root / "absent"):
            with self.subTest(target=target.name):
                self.output.symlink_to(target)
                self.assert_refused()
                self.output.unlink()


if __name__ == "__main__":
    unittest.main()
