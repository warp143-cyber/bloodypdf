#!/usr/bin/env python3
"""Stage one built Windows x64 desktop and CLI as an unsigned BloodyPDF ZIP."""

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

PACKAGING = Path(__file__).resolve().parents[2]
# Load by path: "packaging" is also the name of a common third-party module.
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_cli_archive", PACKAGING / "cli" / "archive.py"
)
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)

TARGET = "windows-x64"
VERSION = "0.4.0"
pe = archive.reader(TARGET)
pe_kind = pe.pe_kind

EXECUTABLE = "BloodyPDF.exe"
# In its own folder: Windows ignores case, so beside the desktop the names collide.
CLI = f"bin/{archive.EXECUTABLES[TARGET]}"
RUNTIME = pe.PDFIUM_RUNTIME  # Beside the executable, where Windows looks first.
RUNTIME_EXPORT = "FPDF_InitLibrary"  # The first symbol windows_render.c binds.
NOTICES = "THIRD_PARTY_NOTICES.txt"
PROVENANCE = "provenance.json"
SHA256 = re.compile(r"[0-9a-fA-F]{64}")


def check_programs(executable, cli):
    """Refuse programs that need a library the lean package does not hold."""
    for label, data in (("binary", executable), ("cli", cli)):
        pe.check_lean(data, label)


def check_runtime(data):
    """Refuse a DLL that is not PDFium, even when its digest is the expected one."""
    try:
        pe.require_export(data, RUNTIME_EXPORT)
    except ValueError as error:
        raise ValueError(f"pdfium is not a PDFium runtime: {error}") from error


def read_input(label, path):
    if not path.is_file():
        raise ValueError(f"{label} is not a regular file: {path}")
    return path.read_bytes()


def read_program(label, path, kind):
    data = read_input(label, path)
    if pe_kind(data) != kind:
        raise ValueError(f"{label} is not a Windows x64 {kind} executable: {path}")
    return data


def read_runtime(path, expected):
    """Return the DLL bytes only if they are the build the caller named."""
    if not SHA256.fullmatch(expected):
        raise ValueError("pdfium-sha256 must be a 64 digit hex value")
    data = read_input("pdfium", path)
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected.lower():
        raise ValueError(f"pdfium SHA-256 is {actual}, expected {expected.lower()}")
    if pe_kind(data) != "dll":
        raise ValueError(f"pdfium is not a Windows x64 DLL: {path}")
    check_runtime(data)
    return data


def read_notices(path):
    data = read_input("notices", path)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"notices is not UTF-8 text: {path}") from error
    if not text.strip() or "\0" in text:
        raise ValueError(f"notices is empty or not text: {path}")
    return data


def package_files(executable, cli, runtime, notices, revision):
    """Return (name, mode, bytes) for every member. Names are fixed constants."""
    files = [
        (EXECUTABLE, 0o755, executable),
        (CLI, 0o755, cli),
        (RUNTIME, 0o644, runtime),
        (archive.LICENSE_NAME, 0o644, archive.LICENSE.read_bytes()),
        (NOTICES, 0o644, notices),
    ]
    provenance = {
        "channel": "source-candidate",
        "executable": EXECUTABLE,
        "files": {name: hashlib.sha256(data).hexdigest() for name, _, data in files},
        "revision": revision,
        "target": TARGET,
        "version": VERSION,
    }
    encoded = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    return [*files, (PROVENANCE, 0o644, encoded)]


def build(binary, cli, pdfium, pdfium_sha256, notices, revision, output):
    """Write the ZIP and return its SHA-256."""
    if not archive.REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    if output.suffix != ".zip":
        raise ValueError("output must end in .zip")
    desktop = read_program("binary", binary, "gui")
    console = read_program("cli", cli, "console")
    check_programs(desktop, console)
    files = package_files(
        desktop,
        console,
        read_runtime(pdfium, pdfium_sha256),
        read_notices(notices),
        revision,
    )
    data = archive.zipped(files)
    archive.publish(data, output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    # Abbreviations stay off so --pdfium can never stand in for --pdfium-sha256.
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("--binary", "--cli", "--pdfium", "--notices", "--output"):
        parser.add_argument(name, type=Path, required=True)
    for name in ("--pdfium-sha256", "--revision"):
        parser.add_argument(name, required=True)
    args = parser.parse_args(argv)
    try:
        digest = build(**vars(args))
    except (OSError, ValueError) as error:
        print(f"bundle: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
