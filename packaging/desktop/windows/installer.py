#!/usr/bin/env python3
"""Compile one bundle.py ZIP into an unsigned BloodyPDF Windows installer."""

import argparse
import hashlib
import importlib.util
import io
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_windows_bundle", HERE / "bundle.py"
)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)

SCRIPT = HERE / "setup.nsi"
SCRIPT_NAME = "setup.nsi"
ICON_NAME = "bloodypdf.ico"  # The icon named in setup.nsi, shared with the desktop.
ICON = HERE.parents[2] / "apps" / "desktop" / ICON_NAME
INSTALLER_NAME = "bloodypdf-setup.exe"  # The OutFile named in setup.nsi.
PAYLOAD = "payload"
COMPILE_SECONDS = 600
DIAGNOSTIC_CHARACTERS = 2000

MIB = 1024 * 1024
ARCHIVE_LIMIT = 512 * MIB
# Every member in bundle.py order: name -> (mode, largest accepted size).
MEMBERS = {
    bundle.EXECUTABLE: (0o755, 256 * MIB),
    bundle.CLI: (0o755, 256 * MIB),
    bundle.RUNTIME: (0o644, 128 * MIB),
    bundle.archive.LICENSE_NAME: (0o644, MIB),
    bundle.NOTICES: (0o644, 16 * MIB),
    bundle.PROVENANCE: (0o644, MIB),
}
KINDS = {bundle.EXECUTABLE: "gui", bundle.CLI: "console", bundle.RUNTIME: "dll"}

# Fixed ZIP record sizes, before the variable name, extra and comment fields.
LOCAL_HEADER_SIZE = 30
CENTRAL_HEADER_SIZE = 46
END_RECORD_SIZE = 22


def read_archive(path):
    """Read the ZIP once, so later checks and staging see the same bytes."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"archive is not a regular file: {path}")
    with open(path, "rb") as stream:
        data = stream.read(ARCHIVE_LIMIT + 1)
    if len(data) > ARCHIVE_LIMIT:
        raise ValueError(f"archive is larger than {ARCHIVE_LIMIT} bytes")
    return data


def check_member(info, name, mode, limit):
    """Accept only the header bundle.py writes. This refuses links and folders."""
    expected = {
        "orig_filename": name,
        "filename": name,
        "create_system": 3,
        "external_attr": (stat.S_IFREG | mode) << 16,
        "compress_type": zipfile.ZIP_DEFLATED,
        "flag_bits": 0,
        "date_time": bundle.archive.ZIP_EPOCH,
        "extra": b"",
        "comment": b"",
    }
    for field, value in expected.items():
        if getattr(info, field) != value:
            raise ValueError(f"archive member {name} has an unexpected {field}")
    if info.file_size > limit:
        raise ValueError(f"archive member {name} is larger than {limit} bytes")


def check_layout(source, size):
    """Require exactly the six members, packed with no gaps, overlaps or extra bytes."""
    infos = source.infolist()
    if [info.orig_filename for info in infos] != list(MEMBERS):
        raise ValueError("archive must hold exactly the six bundle members in order")
    offset = 0
    directory = 0
    for info, (name, (mode, limit)) in zip(infos, MEMBERS.items()):
        check_member(info, name, mode, limit)
        if info.header_offset != offset:
            raise ValueError(f"archive member {name} is not at its expected offset")
        offset += LOCAL_HEADER_SIZE + len(name) + info.compress_size
        directory += CENTRAL_HEADER_SIZE + len(name)
    if source.start_dir != offset or size != offset + directory + END_RECORD_SIZE:
        raise ValueError("archive holds data outside its members")


def read_members(data):
    """Return name -> bytes in memory. Nothing is extracted by archive path."""
    members = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            check_layout(source, len(data))
            for info, name in zip(source.infolist(), MEMBERS):
                with source.open(info) as stream:
                    # Bounded by the declared size, which check_member has capped.
                    members[name] = stream.read(info.file_size + 1)
                if len(members[name]) != info.file_size:
                    raise ValueError(f"archive member {name} has the wrong size")
    except (
        EOFError,
        NotImplementedError,
        struct.error,
        zipfile.BadZipFile,
        zlib.error,
    ) as error:
        raise ValueError(f"archive is not a readable bundle ZIP: {error}") from error
    return members


def verified_files(data, revision):
    """Return bundle.py's own file list once the archive matches it byte for byte."""
    members = read_members(data)
    for name, kind in KINDS.items():
        if bundle.pe_kind(members[name]) != kind:
            raise ValueError(f"archive member {name} is not a Windows x64 {kind} image")
    bundle.check_programs(members[bundle.EXECUTABLE], members[bundle.CLI])
    bundle.check_runtime(members[bundle.RUNTIME])
    files = bundle.package_files(
        members[bundle.EXECUTABLE],
        members[bundle.CLI],
        members[bundle.RUNTIME],
        members[bundle.NOTICES],
        revision,
    )
    # The rebuilt provenance covers the revision, target, channel and every hash.
    for name, _, expected in files:
        if members[name] != expected:
            raise ValueError(
                f"archive member {name} does not match this bundle and revision"
            )
    return files


def stage(files, script, folder):
    """Write the script, icon and verified bytes under fixed names in a fresh folder."""
    payload = folder / PAYLOAD
    for name, _, data in files:
        target = payload / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as stream:
            stream.write(data)
    bundle.read_notices(payload / bundle.NOTICES)
    with open(folder / SCRIPT_NAME, "xb") as stream:
        stream.write(script)
    shutil.copyfile(ICON, folder / ICON_NAME)


def compile_installer(folder, revision, makensis):
    """Run makensis in the staging folder and return the installer bytes."""
    # Resolve first: a relative path would otherwise be looked up in the new cwd.
    found = shutil.which(makensis)
    program = os.path.abspath(found) if found else makensis
    try:
        result = subprocess.run(
            [program, "-NOCONFIG", "-WX", f"-DREVISION={revision}", SCRIPT_NAME],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=COMPILE_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"makensis ran longer than {COMPILE_SECONDS} seconds") from error
    if result.returncode != 0:
        detail = (result.stdout or "").strip()[-DIAGNOSTIC_CHARACTERS:]
        raise ValueError(f"makensis failed with exit {result.returncode}: {detail}")
    return read_installer(folder / INSTALLER_NAME)


def read_installer(path):
    """Read the compiled program. The installer must match the x64 desktop target."""
    if not os.path.lexists(path) or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"makensis did not write a regular {INSTALLER_NAME}")
    data = path.read_bytes()
    if bundle.pe_kind(data) != "gui":
        raise ValueError(f"makensis did not write an x64 GUI executable {INSTALLER_NAME}")
    return data


def build(archive, revision, output, makensis="makensis"):
    """Write the installer and return its SHA-256. The installer is never run."""
    if not bundle.archive.REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    if output.suffix != ".exe":
        raise ValueError("output must end in .exe")
    # Fail before the slow compile. publish() still refuses a late arrival.
    if os.path.lexists(output):
        raise FileExistsError(f"output already exists: {output}")
    files = verified_files(read_archive(archive), revision)
    script = bundle.read_input(SCRIPT_NAME, SCRIPT)
    with tempfile.TemporaryDirectory(prefix="bloodypdf-installer-") as name:
        folder = Path(name).resolve()
        stage(files, script, folder)
        data = compile_installer(folder, revision, makensis)
    bundle.archive.publish(data, output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--makensis", default="makensis")
    args = parser.parse_args(argv)
    try:
        digest = build(**vars(args))
    except (OSError, ValueError) as error:
        print(f"installer: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
