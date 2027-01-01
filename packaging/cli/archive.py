#!/usr/bin/env python3
"""Package one built bloodypdf executable as a reproducible offline archive."""

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import tarfile
import zipfile
from pathlib import Path

LICENSE = Path(__file__).resolve().parents[2] / "LICENSE"
METADATA_NAME = "metadata.json"
LICENSE_NAME = "LICENSE"
EXECUTABLES = {
    "linux-x64": "bloodypdf",
    "linux-arm64": "bloodypdf",
    "windows-x64": "bloodypdf.exe",
    "macos-arm64": "bloodypdf",
}
# ELF e_machine values: EM_X86_64 and EM_AARCH64.
ELF_MACHINES = {"linux-x64": 62, "linux-arm64": 183}
# Sibling helper that reads each target's executable format.
READERS = {
    "linux-x64": "elf",
    "linux-arm64": "elf",
    "windows-x64": "pe",
    "macos-arm64": "macho",
}
REVISION = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def matches_target(data, target):
    """Check the executable header so one system's build cannot ship as another's."""
    if target in ELF_MACHINES:
        machine = ELF_MACHINES[target].to_bytes(2, "little")
        return data[:6] == b"\x7fELF\x02\x01" and data[18:20] == machine
    if target == "macos-arm64":
        return data[:8] == b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01"
    header = int.from_bytes(data[60:64], "little")
    return data[:2] == b"MZ" and data[header : header + 6] == b"PE\0\0\x64\x86"


def reader(target):
    """Load only the helper for this target's format, by path beside this file."""
    if target not in READERS:
        raise ValueError(f"unknown target: {target}")
    name = READERS[target]
    path = Path(__file__).resolve().with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"bloodypdf_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_lean(data, target, label):
    """Raise ValueError if the executable links a photo codec or decoder library."""
    if target == "macos-arm64":
        reader(target).check_lean(data, label, executable=True)
    else:
        reader(target).check_lean(data, label)


def package_files(data, revision, target):
    """Return (name, mode, bytes) for every member. Names are fixed constants."""
    executable = EXECUTABLES[target]
    metadata = {
        "executable": executable,
        "revision": revision,
        "sha256": hashlib.sha256(data).hexdigest(),
        "target": target,
    }
    encoded = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode()
    return [
        (executable, 0o755, data),
        (METADATA_NAME, 0o644, encoded),
        (LICENSE_NAME, 0o644, LICENSE.read_bytes()),
    ]


def tar_gz(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, mode, data in files:
            info = tarfile.TarInfo(name)
            info.mode = mode
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    # gzip.compress varies its default level and OS byte by Python version.
    # GzipFile always writes OS 255 (unknown), and an empty name adds no name field.
    output = io.BytesIO()
    with gzip.GzipFile(
        filename="", mode="wb", compresslevel=6, fileobj=output, mtime=0
    ) as stream:
        stream.write(buffer.getvalue())
    return output.getvalue()


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, mode, data in files:
            info = zipfile.ZipInfo(name, ZIP_EPOCH)
            info.create_system = 3  # Unix, so extractors restore the executable bit.
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()


def publish(data, output):
    """Create output without replacing anything, and leave nothing after a failure."""
    stream = open(output, "xb")
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        output.unlink()
        raise


def build(binary, revision, target, output):
    """Write the archive and return its SHA-256."""
    suffix = ".tar.gz" if target in ELF_MACHINES else ".zip"
    if not REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    if not output.name.endswith(suffix):
        raise ValueError(f"{target} output must end in {suffix}")
    if not binary.is_file():
        raise ValueError(f"binary is not a regular file: {binary}")
    data = binary.read_bytes()
    if not matches_target(data, target):
        raise ValueError(f"binary is not a {target} executable: {binary}")
    check_lean(data, target, "cli")
    files = package_files(data, revision, target)
    archive = tar_gz(files) if target in ELF_MACHINES else zipped(files)
    publish(archive, output)
    return hashlib.sha256(archive).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--target", choices=sorted(EXECUTABLES), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        digest = build(args.binary, args.revision, args.target, args.output)
    except (OSError, ValueError) as error:
        print(f"archive: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
