"""Optional photo codec staging checks. Synthetic ELF files are parsed, never executed."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import struct
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_codec_bundle", ROOT / "packaging/desktop/linux/bundle.py"
)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)

REVISION = "c" * 40
DESKTOP_PATH = "usr/bin/bloodypdf-desktop"
CLI_PATH = "usr/bin/bloodypdf"
CONTROL_PATH = "DEBIAN/control"
METADATA_PATH = "usr/share/doc/bloodypdf-desktop/metadata.json"
HEIF, WEBP = "libheif.so.1", "libwebp.so.7"
CODECS = ("libc.so.6", HEIF, WEBP)
LEAN = ("libc.so.6", "libgtk-3.so.0")
# Use the functions the Linux adapter actually binds to exercise the packager.
ADAPTER = ROOT / "apps/desktop/linux_pdfium.c"
EXPORTS = re.findall(rb"(?m)^\s*X\([^,]+,\s*(\w+),", ADAPTER.read_bytes())
LEAN_DEPENDS = (
    "libc6 (>= 2.43), libcairo2, libglib2.0-0t64 | libglib2.0-0, "
    "libgtk-3-0t64 | libgtk-3-0, libjpeg-turbo8 | libjpeg8 | libjpeg62-turbo, "
    "libgcc-s1"
)
CODEC_DEPENDS = ["libheif1 (>= 1.21.2)", "libwebp7 (>= 1.5.0)", "libheif-plugin-libde265"]
LEAN_CONTROL = f"""\
Package: bloodypdf-desktop
Version: 0.4.0
Section: graphics
Priority: optional
Architecture: amd64
Depends: {LEAN_DEPENDS}
Maintainer: BloodyPDF developers <269982541+warp143-cyber@users.noreply.github.com>
Homepage: https://github.com/warp143-cyber/bloodypdf
Bugs: https://github.com/warp143-cyber/bloodypdf/issues
Description: BloodyPDF desktop and command-line PDF tools
 Prepare and export PDFs offline on Ubuntu 26.04 x64 only.
"""

# ELF64 layout: file header, three program headers, dynamic table, string table, payload.
PT_LOAD, PT_DYNAMIC = 1, 2
DT_NULL, DT_NEEDED, DT_STRTAB, DT_STRSZ, DT_RUNPATH = 0, 1, 5, 10, 29
HEADER_SIZE, PROGRAM_SIZE = 64, 56
DYNAMIC_HEADER = HEADER_SIZE + 2 * PROGRAM_SIZE
DYNAMIC_OFFSET = HEADER_SIZE + 3 * PROGRAM_SIZE
TEXT_ADDRESS = 0x400000
DATA_ADDRESS = 0x401000 + DYNAMIC_OFFSET
HUGE = 1 << 62


def elf(needed, label, decoys=(), strtab=None, strsz=None):
    """Return an x86_64 PIE image whose data segment address differs from its offset.

    Decoys are named by DT_RUNPATH, after DT_NULL and in the payload, never as needed.
    """
    strings, offsets = b"\0", {}
    for name in (*needed, *decoys):
        offsets[name] = len(strings)
        strings += name.encode() + b"\0"
    entries = [(DT_NEEDED, offsets[name]) for name in needed]
    entries += [(DT_RUNPATH, offsets[name]) for name in decoys]
    after_null = [(DT_NEEDED, offsets[name]) for name in decoys]
    size = 16 * (len(entries) + 3 + len(after_null))
    entries.append((DT_STRTAB, DATA_ADDRESS + size if strtab is None else strtab))
    entries.append((DT_STRSZ, len(strings) if strsz is None else strsz))
    entries += [(DT_NULL, 0), *after_null]
    dynamic = b"".join(struct.pack("<qQ", *entry) for entry in entries)
    data = dynamic + strings + label.encode() + b"\0" + "\0".join(decoys).encode()

    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01",
        3,  # ET_DYN
        62,  # EM_X86_64
        1,
        TEXT_ADDRESS,
        HEADER_SIZE,
        0,  # No section headers, so nothing can rely on section names.
        0,
        HEADER_SIZE,
        PROGRAM_SIZE,
        3,
        0,
        0,
        0,
    )
    segments = (
        (PT_LOAD, 5, 0, TEXT_ADDRESS, DYNAMIC_OFFSET, 0x1000),
        (PT_LOAD, 6, DYNAMIC_OFFSET, DATA_ADDRESS, len(data), 0x1000),
        (PT_DYNAMIC, 6, DYNAMIC_OFFSET, DATA_ADDRESS, len(dynamic), 8),
    )
    for kind, flags, offset, address, length, align in segments:
        header += struct.pack(
            "<IIQQQQQQ", kind, flags, offset, address, address, length, length, align
        )
    return header + data + b"\0libpdfium.so\0"


def prefix(label):
    """Return the 20-byte ELF prefix that lean staging accepts, plus a label."""
    return elf(LEAN, label)[:20] + label.encode() + b"\0libpdfium.so\0"


def patched(data, offset, value):
    """Replace one 64-bit field."""
    return data[:offset] + struct.pack("<Q", value) + data[offset + 8 :]


def runtime(needed=("libc.so.6", "libgcc_s.so.1"), *, entry=0, index=1, omit=None):
    """A synthetic shared object with defined dynamic symbols and a string table."""
    data = patched(elf(needed, "library"), 24, entry)
    names, symbols = b"\0", bytes(24)
    for name in EXPORTS:
        if name != omit:
            symbols += struct.pack("<IBBHQQ", len(names), 0x12, 0, index, TEXT_ADDRESS, 8)
            names += name + b"\0"
    sections = bytes(64) + struct.pack(
        "<IIQQQQIIQQ", 0, 1, 6, TEXT_ADDRESS, 0, len(data), 0, 0, 8, 0
    )
    sections += struct.pack(
        "<IIQQQQIIQQ", 0, 3, 2, 0, len(data), len(names), 0, 0, 1, 0
    )
    sections += struct.pack(
        "<IIQQQQIIQQ", 0, 11, 2, 0, len(data) + len(names), len(symbols), 2, 1, 8, 24
    )
    data = patched(data, 40, len(data) + len(names) + len(symbols))
    return data[:58] + struct.pack("<HH", 64, 4) + data[62:] + names + symbols + sections


def snapshot(output):
    """Map each staged file to its mode and bytes."""
    files = {}
    for path in output.rglob("*"):
        if path.is_file():
            mode = path.stat().st_mode & 0o7777
            files[path.relative_to(output).as_posix()] = (mode, path.read_bytes())
    return files


def control_fields(files):
    lines = files[CONTROL_PATH][1].decode().splitlines()
    return dict(line.split(": ", 1) for line in lines if not line.startswith(" "))


@unittest.skipUnless(os.name == "posix", "Debian staging needs POSIX file modes")
class LinuxCodecsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.binary, self.cli = self.root / "desktop", self.root / "cli"
        self.pdfium, self.notices = self.root / "library", self.root / "notices"
        self.pdfium.write_bytes(runtime())
        self.notices.write_bytes(b"PDFium notices\n")
        self.digest = hashlib.sha256(self.pdfium.read_bytes()).hexdigest()
        self.inputs = dict(pdfium=self.pdfium, pdfium_sha256=self.digest, notices=self.notices)

    def supply(self, binary, cli):
        self.binary.write_bytes(binary)
        self.cli.write_bytes(cli)

    def stage(self, name, **options):
        output = self.root / name
        result = bundle.build(self.binary, self.cli, REVISION, output, **self.inputs, **options)
        return result, snapshot(output)

    def assert_refused(self, binary, cli, with_codecs):
        """Expect a reported error, not a parser crash, before any output exists."""
        self.supply(binary, cli)
        before = set(self.root.iterdir())
        with self.assertRaises(ValueError):
            bundle.build(
                self.binary,
                self.cli,
                REVISION,
                self.root / "refused",
                with_codecs=with_codecs,
                **self.inputs,
            )
        self.assertEqual(set(self.root.iterdir()), before)

    def run_main(self, output, *flags):
        arguments = ["--binary", self.binary, "--cli", self.cli]
        arguments += ["--pdfium", self.pdfium, "--pdfium-sha256", self.digest]
        arguments += ["--notices", self.notices]
        arguments += ["--revision", REVISION, "--output", output, *flags]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = bundle.main([str(argument) for argument in arguments])
        return status, stdout.getvalue(), stderr.getvalue()

    def expected_metadata(self, **extra):
        metadata = {
            "cli": {
                "executable": CLI_PATH,
                "sha256": hashlib.sha256(self.cli.read_bytes()).hexdigest(),
            },
            "executable": DESKTOP_PATH,
            "pdfium": {"path": "usr/lib/bloodypdf-desktop/libpdfium.so", "sha256": self.digest},
            "notices": {
                "path": "usr/share/doc/bloodypdf-desktop/THIRD_PARTY_NOTICES.txt",
                "sha256": hashlib.sha256(self.notices.read_bytes()).hexdigest(),
            },
            "revision": REVISION,
            "sha256": hashlib.sha256(self.binary.read_bytes()).hexdigest(),
            "target": "linux-x64",
            "version": "0.4.0",
            **extra,
        }
        return (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode()

    def test_lean_package_targets_ubuntu_26_04(self):
        pairs = {
            "prefix": (prefix("desktop"), prefix("cli")),
            "dynamic": (elf(LEAN, "desktop"), elf(LEAN, "cli")),
        }
        for label, pair in pairs.items():
            with self.subTest(label):
                self.supply(*pair)
                _, files = self.stage(label)
                self.assertEqual(files[CONTROL_PATH], (0o644, LEAN_CONTROL.encode()))
                self.assertEqual(files[METADATA_PATH], (0o644, self.expected_metadata()))
                _, explicit = self.stage(f"{label} explicit", with_codecs=False)
                self.assertEqual(explicit, files)

    def test_optional_package_declares_codecs(self):
        self.supply(elf(CODECS, "desktop"), elf(CODECS, "cli"))
        digests, files = self.stage("optional", with_codecs=True)
        fields = control_fields(files)
        self.assertEqual(fields["Package"], "bloodypdf-desktop")
        self.assertCountEqual(
            fields["Depends"].split(", "), LEAN_DEPENDS.split(", ") + CODEC_DEPENDS
        )
        description = files[CONTROL_PATH][1].decode().split("\nDescription: ", 1)[1]
        self.assertIn("Ubuntu 26.04 x64 only", description)
        self.assertNotIn("24.04", description)
        self.assertEqual(
            files[METADATA_PATH],
            (0o644, self.expected_metadata(photo_codecs=["HEIC", "WebP"])),
        )
        self.assertEqual(files[DESKTOP_PATH], (0o755, self.binary.read_bytes()))
        self.assertEqual(files[CLI_PATH], (0o755, self.cli.read_bytes()))
        expected = [
            (hashlib.sha256(files[path][1]).hexdigest(), path)
            for path in (DESKTOP_PATH, CLI_PATH)
        ]
        self.assertEqual(digests, expected)
        self.assertEqual(self.stage("again", with_codecs=True), (digests, files))

    def test_optional_package_keeps_lean_paths_and_modes(self):
        self.supply(elf(LEAN, "desktop"), elf(LEAN, "cli"))
        _, lean = self.stage("lean")
        self.supply(elf(CODECS, "desktop"), elf(CODECS, "cli"))
        _, optional = self.stage("optional", with_codecs=True)
        self.assertEqual(
            {name: mode for name, (mode, _) in optional.items()},
            {name: mode for name, (mode, _) in lean.items()},
        )
        changed = {name for name in lean if lean[name] != optional[name]}
        self.assertEqual(changed, {CONTROL_PATH, METADATA_PATH, DESKTOP_PATH, CLI_PATH})

    def test_command_flag_selects_the_optional_package(self):
        self.supply(elf(CODECS, "desktop"), elf(CODECS, "cli"))
        output = self.root / "refused"
        status, stdout, stderr = self.run_main(output)
        self.assertEqual((status, stdout), (1, ""))
        self.assertTrue(stderr.startswith("bundle: "), stderr)
        self.assertFalse(output.exists())

        output = self.root / "optional"
        status, stdout, stderr = self.run_main(output, "--with-codecs")
        self.assertEqual((status, stderr), (0, ""))
        metadata = json.loads((output / METADATA_PATH).read_text())
        self.assertEqual(metadata["photo_codecs"], ["HEIC", "WebP"])
        digest, cli_digest = metadata["sha256"], metadata["cli"]["sha256"]
        self.assertEqual(
            stdout, f"{digest}  {DESKTOP_PATH}\n{cli_digest}  {CLI_PATH}\n"
        )

    def test_flag_must_match_both_executables(self):
        cases = {
            "codecs without flag": (elf(CODECS, "desktop"), elf(CODECS, "cli"), False),
            "lean with flag": (elf(LEAN, "desktop"), elf(LEAN, "cli"), True),
            "prefix with flag": (prefix("desktop"), prefix("cli"), True),
        }
        for label, (binary, cli, with_codecs) in cases.items():
            with self.subTest(label):
                self.assert_refused(binary, cli, with_codecs)

    def test_mixed_pairs_write_nothing(self):
        for with_codecs in (False, True):
            for label, lean in (("dynamic", elf(LEAN, "lean")), ("prefix", prefix("lean"))):
                optional = elf(CODECS, "optional")
                with self.subTest(label, with_codecs=with_codecs, codecs="desktop"):
                    self.assert_refused(optional, lean, with_codecs)
                with self.subTest(label, with_codecs=with_codecs, codecs="cli"):
                    self.assert_refused(lean, optional, with_codecs)

    def test_missing_or_unsupported_libraries_write_nothing(self):
        cases = {
            "HEIF only": (HEIF,),
            "undeclared HEVC": ("libde265.so.0",),
            "undeclared converter": ("libsharpyuv.so.0",),
            "additional direct HEVC": (*CODECS, "libde265.so.0"),
            "absolute decoder link": ("/opt/codecs/libheif.so.1",),
            "mixed case decoder": ("LibWebP.so.7",),
            "WebP only": (WEBP,),
            "newer HEIF": ("libheif.so.2", WEBP),
            "longer HEIF version": ("libheif.so.10", WEBP),
            "older WebP": (HEIF, "libwebp.so.6"),
            "newer WebP": (HEIF, "libwebp.so.8"),
            "both unsupported": ("libheif.so.2", "libwebp.so.8"),
        }
        for label, needed in cases.items():
            damaged = [elf(needed, role) for role in ("desktop", "cli")]
            for with_codecs in (False, True):
                partner = elf(CODECS if with_codecs else LEAN, "partner")
                pairs = {
                    "desktop": (damaged[0], partner),
                    "cli": (partner, damaged[1]),
                    "both": damaged,
                }
                for role, (binary, cli) in pairs.items():
                    with self.subTest(label, role=role, with_codecs=with_codecs):
                        self.assert_refused(binary, cli, with_codecs)

    def test_stale_desktop_without_pdfium_writes_nothing(self):
        for with_codecs, needed in ((False, LEAN), (True, CODECS)):
            stale = elf(needed, "old").removesuffix(b"libpdfium.so\0")
            current = elf(needed, "new")
            self.assert_refused(stale, current, with_codecs)

    def test_unrelated_strings_do_not_activate_codecs(self):
        images = [elf(LEAN, role, decoys=(HEIF, WEBP)) for role in ("desktop", "cli")]
        for image in images:
            self.assertIn(HEIF.encode(), image)
            self.assertIn(WEBP.encode(), image)
        self.assert_refused(*images, with_codecs=True)
        self.supply(*images)
        _, files = self.stage("lean")
        self.assertEqual(files[CONTROL_PATH][1], LEAN_CONTROL.encode())
        self.assertEqual(files[METADATA_PATH][1], self.expected_metadata())

    def test_malformed_optional_executable_writes_nothing(self):
        valid = elf(CODECS, "damaged")
        cases = {
            "truncated header": valid[:40],
            "truncated program headers": valid[: HEADER_SIZE + 10],
            "truncated dynamic table": valid[: DYNAMIC_OFFSET + 8],
            "program headers out of file": patched(valid, 32, HUGE),
            "dynamic table out of file": patched(valid, DYNAMIC_HEADER + 32, HUGE),
            "library name out of table": patched(valid, DYNAMIC_OFFSET + 8, HUGE),
            "string table unmapped": elf(CODECS, "damaged", strtab=HUGE),
            "string table too long": elf(CODECS, "damaged", strsz=HUGE),
            "string table too short": elf(CODECS, "damaged", strsz=1),
        }
        partner = elf(CODECS, "partner")
        for label, damaged in cases.items():
            with self.subTest(label, role="desktop"):
                self.assert_refused(damaged, partner, with_codecs=True)
            with self.subTest(label, role="cli"):
                self.assert_refused(partner, damaged, with_codecs=True)


if __name__ == "__main__":
    unittest.main()
