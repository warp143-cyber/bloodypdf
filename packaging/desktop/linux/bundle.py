#!/usr/bin/env python3
"""Stage a Debian package tree for Ubuntu 26.04 x64.

The result is input for `dpkg-deb --build --root-owner-group`. It is not a release.
"""

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import struct
import sys
from pathlib import Path

# Loaded by path because `packaging` is also the name of a common third-party module.
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_archive", Path(__file__).resolve().parents[2] / "cli" / "archive.py"
)
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)

PACKAGE = "bloodypdf-desktop"
VERSION = "0.3.1"
TARGET = "linux-x64"
EXECUTABLE_PATH = f"usr/bin/{PACKAGE}"
CLI_PATH = f"usr/bin/{archive.EXECUTABLES[TARGET]}"
DESKTOP_PATH = "usr/share/applications/org.bloodypdf.desktop.desktop"
DOC_PATH = f"usr/share/doc/{PACKAGE}"
RUNTIME_PATH = f"usr/lib/{PACKAGE}/libpdfium.so"
NOTICES_PATH = f"{DOC_PATH}/THIRD_PARTY_NOTICES.txt"
LOGO = Path(__file__).resolve().parents[3] / "assets" / "bloodypdf.icns"
# Icon sizes in the hicolor theme and the logo entry that holds each one as a PNG.
ICON_ENTRIES = {64: b"ic12", 128: b"ic07", 256: b"ic08", 512: b"ic09"}
# ELF e_type values: ET_EXEC and ET_DYN (position-independent executables).
ELF_EXECUTABLE_TYPES = (b"\x02\x00", b"\x03\x00")
# Both builds target the glibc shipped with Ubuntu 26.04 LTS.
DEPENDS = (
    "libc6 (>= 2.43)",
    "libcairo2",
    "libglib2.0-0t64 | libglib2.0-0",
    "libgtk-3-0t64 | libgtk-3-0",
    "libjpeg-turbo8 | libjpeg8 | libjpeg62-turbo",
    "libgcc-s1",
)
# The Linux x64 PDFium build uses only libc6 and libgcc-s1.
RUNTIME_LIBRARIES = {
    "libpthread.so.0", "libm.so.6", "libgcc_s.so.1", "libc.so.6", "ld-linux-x86-64.so.2"
}
# The GTK adapter binds every one of these functions before opening a document.
RUNTIME_EXPORTS = {
    b"FPDF_InitLibrary",
    b"FPDF_DestroyLibrary",
    b"FPDF_LoadMemDocument64",
    b"FPDF_CloseDocument",
    b"FPDF_GetPageCount",
    b"FPDF_GetPageSizeByIndex",
    b"FPDF_LoadPage",
    b"FPDF_ClosePage",
    b"FPDFBitmap_CreateEx",
    b"FPDFBitmap_Destroy",
    b"FPDF_RenderPageBitmap",
    b"FPDFDOC_InitFormFillEnvironment",
    b"FPDFDOC_ExitFormFillEnvironment",
    b"FORM_OnAfterLoadPage",
    b"FORM_OnBeforeClosePage",
    b"FPDF_FFLDraw",
}
# Verified on Ubuntu 26.04.1. The plugin provides HEIC decoding and is loaded at run time.
CODEC_DEPENDS = ("libheif1 (>= 1.21.2)", "libwebp7 (>= 1.5.0)", "libheif-plugin-libde265")
CODEC_LIBRARIES = {"libheif.so.1", "libwebp.so.7"}
elf = archive.reader(TARGET)
PHOTO_CODECS = ["HEIC", "WebP"]
DESKTOP_ENTRY = f"""\
[Desktop Entry]
Type=Application
Version=1.0
Name=BloodyPDF
Name[en]=BloodyPDF
Exec={PACKAGE}
Icon={PACKAGE}
StartupWMClass={PACKAGE}
Terminal=false
Categories=Office;
"""


def read_input(path, label):
    if not path.is_file():
        raise ValueError(f"{label} is not a regular file: {path}")
    return path.read_bytes()


def read_executable(path, label):
    """Return the bytes of a Linux x64 executable or raise an error naming its role."""
    data = read_input(path, label)
    if not archive.matches_target(data, TARGET) or data[16:18] not in ELF_EXECUTABLE_TYPES:
        raise ValueError(f"{label} is not a {TARGET} executable: {path}")
    return data


def check_exports(data):
    """Check defined PDFium functions in the ELF dynamic symbol table without loading it."""
    # Elf64_Shdr fields: type, offset, size, link and entry size.
    section = struct.Struct("<4xI16xQQI12xQ")
    symbol = struct.Struct("<IBBH16x")
    (table,) = struct.unpack_from("<Q", data, 40)
    size, count = struct.unpack_from("<HH", data, 58)
    if size != section.size:
        raise ValueError("pdfium has invalid section headers")
    sections = list(section.iter_unpack(elf.file_span(data, table, size * count)))
    dynamic = [entry for entry in sections if entry[0] == 11]  # SHT_DYNSYM
    if len(dynamic) != 1:
        raise ValueError("pdfium needs a dynamic symbol table")
    _, offset, length, link, stride = dynamic[0]
    if stride != symbol.size or length % stride or link >= count or sections[link][0] != 3:
        raise ValueError("pdfium has an invalid symbol or string table")
    strings = elf.file_span(data, *sections[link][1:3])
    missing = RUNTIME_EXPORTS.copy()
    symbols = elf.file_span(data, offset, length)
    for name, info, visibility, index in symbol.iter_unpack(symbols):
        # STB_GLOBAL | STT_FUNC, default visibility and a defined section.
        if info == 0x12 and visibility == 0 and 0 < index < count:
            end = strings.find(b"\0", name)
            if end >= 0:
                missing.discard(strings[name:end])
    if missing:
        names = ", ".join(name.decode("ascii") for name in sorted(missing))
        raise ValueError(f"pdfium lacks required PDFium exports: {names}")


def read_runtime(path, expected):
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("pdfium-sha256 must be a 64 digit hex value")
    data = read_input(path, "pdfium")
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected.lower():
        raise ValueError(f"pdfium SHA-256 is {actual}, expected {expected.lower()}")
    # Both PIE programs and shared libraries use ET_DYN. PDFium has no entry point.
    if (
        len(data) < elf.HEADER_SIZE
        or not archive.matches_target(data, TARGET)
        or data[16:18] != b"\x03\x00"
        or data[24:32] != bytes(8)
    ):
        raise ValueError(f"pdfium is not a {TARGET} shared library: {path}")
    needed = elf.needed_libraries(data)
    if not needed or needed - RUNTIME_LIBRARIES:
        raise ValueError(f"pdfium has unexpected dependencies: {sorted(needed)}")
    check_exports(data)
    return data


def read_notices(path):
    data = read_input(path, "notices")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"notices is not UTF-8 text: {path}") from error
    if "\0" in text or "pdfium" not in text.casefold():
        raise ValueError(f"notices must be text naming PDFium: {path}")
    return data


def check_codecs(data, label, with_codecs):
    """Require both photo codec libraries with the flag and neither without it.

    Applying the same rule to each executable also refuses a mixed pair.
    """
    try:
        needed = elf.needed_libraries(data)
    except ValueError as error:
        raise ValueError(f"{label} has malformed ELF data: {error}") from error
    found = {name for name in needed if elf.is_codec(name)}
    listed = ", ".join(sorted(found))
    required = " and ".join(sorted(CODEC_LIBRARIES))
    if found - CODEC_LIBRARIES:
        raise ValueError(f"{label} links unsupported codec libraries: {listed}")
    if found and found != CODEC_LIBRARIES:
        raise ValueError(f"{label} links only {listed}, not both {required}")
    if with_codecs and not found:
        raise ValueError(f"{label} does not link {required}, required by --with-codecs")
    if found and not with_codecs:
        raise ValueError(f"{label} links {required}, which needs --with-codecs")


def control(with_codecs):
    """Return the Debian control file for the lean or the photo codec variant."""
    depends = DEPENDS + CODEC_DEPENDS if with_codecs else DEPENDS
    summary = "Prepare and export PDFs offline on Ubuntu 26.04 x64 only."
    if with_codecs:
        summary = "Prepare PDFs with HEIC and WebP photos on Ubuntu 26.04 x64 only."
    return f"""\
Package: {PACKAGE}
Version: {VERSION.replace("-rc.", "~rc.")}
Section: graphics
Priority: optional
Architecture: amd64
Depends: {", ".join(depends)}
Maintainer: BloodyPDF developers <269982541+warp143-cyber@users.noreply.github.com>
Homepage: https://github.com/warp143-cyber/bloodypdf
Bugs: https://github.com/warp143-cyber/bloodypdf/issues
Description: BloodyPDF desktop and command-line PDF tools
 {summary}
"""


def icon_files():
    """Return (relative path, mode, bytes) for each icon size, copied from the logo."""
    data, entries, offset = LOGO.read_bytes(), {}, 8
    while offset < len(data):
        end = offset + int.from_bytes(data[offset + 4 : offset + 8], "big")
        entries[data[offset : offset + 4]] = data[offset + 8 : end]
        offset = end
    return [
        (f"usr/share/icons/hicolor/{size}x{size}/apps/{PACKAGE}.png", 0o644, entries[kind])
        for size, kind in ICON_ENTRIES.items()
    ]


def staged_files(data, cli, runtime, notices, revision, with_codecs):
    """Return (relative path, mode, bytes) for every file. Paths are fixed constants."""
    metadata = {
        "cli": {"executable": CLI_PATH, "sha256": hashlib.sha256(cli).hexdigest()},
        "executable": EXECUTABLE_PATH,
        "pdfium": {"path": RUNTIME_PATH, "sha256": hashlib.sha256(runtime).hexdigest()},
        "notices": {"path": NOTICES_PATH, "sha256": hashlib.sha256(notices).hexdigest()},
        "revision": revision,
        "sha256": hashlib.sha256(data).hexdigest(),
        "target": TARGET,
        "version": VERSION,
    }
    if with_codecs:
        metadata["photo_codecs"] = PHOTO_CODECS
    encoded = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode()
    return [
        ("DEBIAN/control", 0o644, control(with_codecs).encode()),
        (EXECUTABLE_PATH, 0o755, data),
        (CLI_PATH, 0o755, cli),
        (RUNTIME_PATH, 0o644, runtime),
        (NOTICES_PATH, 0o644, notices),
        (DESKTOP_PATH, 0o644, DESKTOP_ENTRY.encode()),
        *icon_files(),
        (f"{DOC_PATH}/copyright", 0o644, archive.LICENSE.read_bytes()),
        (f"{DOC_PATH}/{archive.METADATA_NAME}", 0o644, encoded),
    ]


def write_tree(files, output):
    """Fill the new output directory with modes that do not depend on the umask."""
    output.chmod(0o755)
    for name, mode, data in files:
        directory = output
        for part in Path(name).parent.parts:
            directory = directory / part
            directory.mkdir(exist_ok=True)
            directory.chmod(0o755)
        path = output / name
        archive.publish(data, path)
        path.chmod(mode)


def build(binary, cli, revision, output, *, pdfium, pdfium_sha256, notices, with_codecs=False):
    """Create the staging directory and return (SHA-256, path) for each executable."""
    if not archive.REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    data = read_executable(binary, "binary")
    cli_data = read_executable(cli, "cli")
    if cli_data == data:
        raise ValueError(f"cli is the same executable as binary: {cli}")
    # The GTK adapter loads its private runtime by name, outside DT_NEEDED.
    if b"libpdfium.so\0" not in data:
        raise ValueError("binary lacks the PDFium adapter; rebuild before staging")
    check_codecs(data, "binary", with_codecs)
    check_codecs(cli_data, "cli", with_codecs)
    runtime = read_runtime(pdfium, pdfium_sha256)
    if runtime in (data, cli_data):
        raise ValueError("pdfium was also supplied as an executable")
    files = staged_files(data, cli_data, runtime, read_notices(notices), revision, with_codecs)
    # mkdir refuses any existing path, so cleanup only ever removes our own directory.
    output.mkdir()
    try:
        write_tree(files, output)
    except BaseException:
        shutil.rmtree(output)
        raise
    return [
        (hashlib.sha256(data).hexdigest(), EXECUTABLE_PATH),
        (hashlib.sha256(cli_data).hexdigest(), CLI_PATH),
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("--binary", "--cli", "--pdfium", "--notices", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--pdfium-sha256", required=True, help="trusted Linux x64 PDFium SHA-256")
    parser.add_argument("--revision", required=True)
    parser.add_argument(
        "--with-codecs",
        action="store_true",
        help="stage executables linked with HEIC and WebP support, for Ubuntu 26.04 only",
    )
    args = parser.parse_args(argv)
    try:
        executables = build(**vars(args))
    except (OSError, ValueError) as error:
        print(f"bundle: {error}", file=sys.stderr)
        return 1
    for digest, path in executables:
        print(f"{digest}  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
