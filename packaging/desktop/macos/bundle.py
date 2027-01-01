#!/usr/bin/env python3
"""Wrap built macOS arm64 desktop and CLI programs as an unsigned BloodyPDF.app."""

import argparse
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shutil
import sys
from pathlib import Path

# Load by path because the packaging directories are not Python packages.
MACHO_PATH = Path(__file__).resolve().parents[2] / "cli" / "macho.py"
MACHO_SPEC = importlib.util.spec_from_file_location("bloodypdf_macho", MACHO_PATH)
macho = importlib.util.module_from_spec(MACHO_SPEC)
MACHO_SPEC.loader.exec_module(macho)

LICENSE = Path(__file__).resolve().parents[3] / "LICENSE"
ICON = Path(__file__).resolve().parents[3] / "assets" / "bloodypdf.icns"
BUNDLE_NAME = "BloodyPDF.app"
IDENTIFIER = "org.bloodypdf.desktop"
VERSION = "0.4.0"
EXECUTABLE = "Contents/MacOS/BloodyPDF"
# Not in Contents/MacOS, where the names collide on a case-insensitive volume.
CLI_EXECUTABLE = "Contents/Helpers/bloodypdf"
INFO = "Contents/Info.plist"
PROVENANCE = "Contents/Resources/provenance.json"
LICENSE_PATH = "Contents/Resources/LICENSE"
ICON_PATH = "Contents/Resources/bloodypdf.icns"
# Parents come before children because each is created exclusively.
DIRECTORIES = ("Contents", "Contents/Helpers", "Contents/MacOS", "Contents/Resources")
DOCUMENT_TYPES = (
    ("JPEG image", "public.jpeg"),
    ("PNG image", "public.png"),
    ("PDF document", "com.adobe.pdf"),
)
REVISION = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
MACH_HEADER = macho.HEADER
MH_MAGIC_64 = macho.MH_MAGIC_64
CPU_TYPE_ARM64 = macho.CPU_TYPE_ARM64
MH_EXECUTE = 2


def is_arm64_executable(data):
    """Accept a thin arm64 Mach-O program, not a library, object or universal file."""
    if len(data) < MACH_HEADER.size:
        return False
    magic, cpu, _, kind, *_ = MACH_HEADER.unpack_from(data)
    return (magic, cpu, kind) == (MH_MAGIC_64, CPU_TYPE_ARM64, MH_EXECUTE)


def info_plist():
    return {
        "CFBundleDisplayName": "BloodyPDF",
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": name,
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": [content_type],
            }
            for name, content_type in DOCUMENT_TYPES
        ],
        "CFBundleExecutable": Path(EXECUTABLE).name,
        "CFBundleIconFile": Path(ICON_PATH).name,
        "CFBundleIdentifier": IDENTIFIER,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "BloodyPDF",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION.split("-")[0],
        "CFBundleVersion": VERSION.replace("-rc.", "fc"),
        "NSHighResolutionCapable": True,
    }


def bundle_files(data, cli_data, revision):
    """Return (path, mode, bytes) for every file, with the desktop executable last."""
    provenance = {
        "channel": "source-candidate",
        "cli": {
            "executable": CLI_EXECUTABLE,
            "sha256": hashlib.sha256(cli_data).hexdigest(),
        },
        "executable": EXECUTABLE,
        "revision": revision,
        "sha256": hashlib.sha256(data).hexdigest(),
        "target": "macos-arm64",
    }
    encoded = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    return [
        (INFO, 0o644, plistlib.dumps(info_plist())),
        (PROVENANCE, 0o644, encoded),
        (LICENSE_PATH, 0o644, LICENSE.read_bytes()),
        (ICON_PATH, 0o644, ICON.read_bytes()),
        (CLI_EXECUTABLE, 0o755, cli_data),
        (EXECUTABLE, 0o755, data),
    ]


def write_file(path, mode, data):
    with open(path, "xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    path.chmod(mode)


def publish(files, output):
    """Create output without replacing anything, and leave nothing after a failure."""
    # mkdir refuses files, directories and symlinks, dangling ones included. It stays
    # outside the try so that cleanup can only remove a directory created here.
    output.mkdir()
    try:
        output.chmod(0o755)
        for name in DIRECTORIES:
            (output / name).mkdir()
            (output / name).chmod(0o755)
        for name, mode, data in files:
            write_file(output / name, mode, data)
    except BaseException:
        shutil.rmtree(output)
        raise


def read_executable(label, path):
    if not path.is_file():
        raise ValueError(f"{label} is not a regular file: {path}")
    data = path.read_bytes()
    if not is_arm64_executable(data):
        raise ValueError(f"{label} is not a macOS arm64 executable: {path}")
    return data


def read_programs(binary, cli, revision):
    """Return desktop and CLI bytes after the checks lean and photo bundles share."""
    if not REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    data = read_executable("binary", binary)
    cli_data = read_executable("cli", cli)
    if cli_data == data:
        raise ValueError(f"cli is the same executable as binary: {cli}")
    return data, cli_data


def build(binary, cli, revision, output):
    """Write the lean bundle and return the SHA-256 of its desktop executable."""
    if output.name != BUNDLE_NAME:
        raise ValueError(f"output must be named {BUNDLE_NAME}")
    data, cli_data = read_programs(binary, cli, revision)
    macho.check_lean(data, "binary")
    macho.check_lean(cli_data, "cli")
    publish(bundle_files(data, cli_data, revision), output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        digest = build(args.binary, args.cli, args.revision, args.output)
    except (OSError, ValueError) as error:
        print(f"bundle: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {BUNDLE_NAME}/{EXECUTABLE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
