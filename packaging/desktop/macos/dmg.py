#!/usr/bin/env python3
"""Wrap a pristine BloodyPDF.app as an unsigned macOS disk image.

With photo libraries, the app inside is signed ad hoc for local tests only.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HDIUTIL = "/usr/bin/hdiutil"
CODESIGN = "/usr/bin/codesign"
FRAMEWORKS = "Contents/Frameworks/"
SIGNATURE = "Contents/_CodeSignature/"
NOTICES = "Contents/Resources/THIRD_PARTY_NOTICES.txt"
NOTICE_SUBJECTS = ("libheif", "libwebp")
RECEIPT = "receipt.json"
VOLUME_NAME = "BloodyPDF"
IMAGE_FORMAT = "UDZO"
SUFFIX = ".dmg"
TIMEOUT_SECONDS = 600


def load(name, path):
    """Load a packaging script by path. These directories are not Python packages."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bundle = load("bloodypdf_macos_bundle", HERE / "bundle.py")
archive = load("bloodypdf_cli_archive", HERE.parents[1] / "cli" / "archive.py")


def run_tool(label, command):
    """Run one system tool without a shell and raise with its diagnostics."""
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{label} exceeded {TIMEOUT_SECONDS} seconds") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "no diagnostics").strip()
        raise RuntimeError(f"{label} failed with status {result.returncode}: {detail}")


def run_hdiutil(action, *arguments):
    run_tool(f"hdiutil {action}", [HDIUTIL, action, *arguments])


def read_notices(path):
    """Return the exact notice bytes. This checks their form, not license compliance."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"notices is not a regular file: {path}")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"notices is not UTF-8 text: {path}") from error
    if not text.strip() or "\0" in text:
        raise ValueError(f"notices is empty or not text: {path}")
    folded = text.casefold()
    for subject in NOTICE_SUBJECTS:
        if subject not in folded:
            raise ValueError(f"notices does not mention {subject}: {path}")
    return data


def app_digests(app):
    """Map each file in the app to its SHA-256, refusing links and special files."""
    digests = {}
    for path in [app, *sorted(app.rglob("*"))]:
        if path.is_symlink():
            raise ValueError(f"app contains a symlink: {path.name}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"app contains a special file: {path.name}")
        name = path.relative_to(app).as_posix()
        digests[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def check_provenance(provenance, files, revision, digest):
    """Require the embedded record to describe the files built for this revision."""
    if not isinstance(provenance, dict):
        raise ValueError("app provenance is not an object")
    if provenance.get("revision") != revision:
        raise ValueError("app provenance names another revision")
    if (
        provenance.get("executable") != bundle.EXECUTABLE
        or provenance.get("sha256") != digest
        or files.get(bundle.EXECUTABLE) != digest
    ):
        raise ValueError("app provenance does not match the desktop executable")
    cli = {
        "executable": bundle.CLI_EXECUTABLE,
        "sha256": files.get(bundle.CLI_EXECUTABLE),
    }
    if provenance.get("cli") != cli:
        raise ValueError("app provenance does not match the CLI executable")
    libraries = [
        {"path": name, "sha256": value}
        for name, value in files.items()
        if name.startswith(FRAMEWORKS)
    ]
    recorded = provenance.get("libraries") or []
    if (
        not libraries
        or len(recorded) != len(libraries)
        or any(item not in recorded for item in libraries)
    ):
        raise ValueError("app provenance does not match the bundled libraries")


def check_signed(before, after):
    """Allow signing to change only the desktop executable and add its seal."""
    added = after.keys() - before.keys()
    if not added or any(not name.startswith(SIGNATURE) for name in added):
        raise ValueError("signing did not add only a bundle signature")
    for name, digest in before.items():
        if name not in after:
            raise ValueError(f"signing removed {name}")
        if name != bundle.EXECUTABLE and after[name] != digest:
            raise ValueError(f"signing changed {name}")


def seal_app(app, revision, digest):
    """Sign the scratch app ad hoc and return the SHA-256 of every final file."""
    record = app / bundle.PROVENANCE
    files = app_digests(app)
    provenance = json.loads(record.read_bytes())
    check_provenance(provenance, files, revision, digest)
    # Signing rewrites the executable, so its embedded digest can only be the old one.
    provenance["pre_bundle_signing_sha256"] = provenance.pop("sha256")
    encoded = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    record.write_bytes(encoded)
    files[bundle.PROVENANCE] = hashlib.sha256(encoded).hexdigest()
    # The "-" identity is ad hoc. It uses no certificate, keychain or timestamp service.
    run_tool(
        "codesign sign",
        [CODESIGN, "--force", "--sign", "-", "--timestamp=none", str(app)],
    )
    run_tool(
        "codesign verify", [CODESIGN, "--verify", "--deep", "--strict", str(app)]
    )
    signed = app_digests(app)
    check_signed(files, signed)
    return signed


def stage_photo_app(binary, cli, revision, app, libraries, notices=None):
    """Build and seal the app with its libraries, then write the receipt beside it."""
    photos = load("bloodypdf_macos_photos", HERE / "photos.py")
    digest = photos.build(binary, cli, revision, app, libraries)
    if notices is not None:
        # Added before sealing so that the signature and the receipt both cover it.
        bundle.write_file(app / NOTICES, 0o644, notices)
    files = seal_app(app, revision, digest)
    # Final digests stay outside the app because a change inside breaks its seal.
    receipt = {"files": files, "revision": revision, "signing": "ad-hoc"}
    encoded = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    bundle.write_file(app.parent / RECEIPT, 0o644, encoded)


def create_image(binary, cli, revision, work, libraries=None, notices=None):
    """Build the app and its image inside work, then return the verified bytes."""
    # The image stays outside the staged folder, which becomes the volume root.
    root = work / "root"
    root.mkdir()
    root.chmod(0o755)
    app = root / bundle.BUNDLE_NAME
    if libraries:
        stage_photo_app(binary, cli, revision, app, libraries, notices)
    else:
        bundle.build(binary, cli, revision, app)
    image = work / f"image{SUFFIX}"
    run_hdiutil(
        "create",
        "-srcfolder",
        str(root),
        "-format",
        IMAGE_FORMAT,
        "-volname",
        VOLUME_NAME,
        str(image),
    )
    run_hdiutil("verify", str(image))
    return image.read_bytes()


def build(
    binary: Path, cli: Path, revision: str, output: Path, libraries=None, notices=None
) -> str:
    """Write the disk image without replacing anything and return its SHA-256."""
    if output.suffix != SUFFIX:
        raise ValueError(f"output must end in {SUFFIX}")
    # Fail early, dangling symlinks included. publish still creates exclusively.
    if os.path.lexists(output):
        raise FileExistsError(f"output already exists: {output}")
    if notices is not None and not libraries:
        raise ValueError("notices needs at least one photo library")
    # Read once, before any slow step, so the checked bytes are the embedded bytes.
    content = None if notices is None else read_notices(notices)
    with tempfile.TemporaryDirectory(prefix="bloodypdf-dmg-") as work:
        data = create_image(binary, cli, revision, Path(work), libraries, content)
    archive.publish(data, output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--library",
        action="append",
        dest="libraries",
        metavar="PATH",
        type=Path,
        help="bundle this photo library and sign the app ad hoc (repeatable)",
    )
    parser.add_argument(
        "--notices",
        metavar="PATH",
        type=Path,
        help="embed this UTF-8 decoder notice file unchanged (needs --library)",
    )
    args = parser.parse_args(argv)
    try:
        digest = build(
            args.binary,
            args.cli,
            args.revision,
            args.output,
            args.libraries,
            args.notices,
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"dmg: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
