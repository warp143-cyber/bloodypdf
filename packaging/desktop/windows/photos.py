#!/usr/bin/env python3
"""Stage a Windows x64 BloodyPDF ZIP that adds the HEIC and WebP decoders."""

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_windows_bundle", Path(__file__).resolve().with_name("bundle.py")
)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)
archive = bundle.archive
pe = bundle.pe

HEIF = "libheif.dll"  # Statically includes libde265.
WEBP = "libwebpdecoder.dll"
FOLDERS = ("", "bin/")  # Windows looks beside each executable first.
CODECS = ["HEIC", "WebP"]
SYSTEM_LIBRARY = re.compile(r"(kernel32|ucrtbase|api-ms-win-crt-[a-z0-9-]+)\.dll")


def check_program(label, data):
    """Require both packaged decoders, and no other build of them or of PDFium."""
    names = pe.read_imports(label, data)
    pe.check_pdfium_imports(label, names, desktop=label == "binary")
    selected = {HEIF, WEBP}
    missing = selected - names
    if missing:
        raise ValueError(f"{label} does not import {', '.join(sorted(missing))}")
    others = {name for name in names - selected if pe.CODEC_FAMILY.search(name)}
    if others:
        raise ValueError(
            f"{label} imports another decoder: {', '.join(sorted(others))}"
        )


def read_decoder(label, path, expected):
    """Return the DLL bytes only if they are the named, self-contained build."""
    if not bundle.SHA256.fullmatch(expected):
        raise ValueError(f"{label}-sha256 must be a 64 digit hex value")
    data = bundle.read_input(label, path)
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected.lower():
        raise ValueError(f"{label} SHA-256 is {actual}, expected {expected.lower()}")
    if bundle.pe_kind(data) != "dll":
        raise ValueError(f"{label} is not a Windows x64 DLL: {path}")
    symbol = "heif_context_alloc" if label == "heif" else "WebPDecodeRGBAInto"
    pe.require_export(data, symbol)
    names = pe.read_imports(label, data)
    extra = {name for name in names if not SYSTEM_LIBRARY.fullmatch(name)}
    if extra:
        raise ValueError(
            f"{label} has unexpected dependencies: {', '.join(sorted(extra))}"
        )
    return data


def package_files(lean, heif, webp):
    """Add the decoders to the lean members and describe them in the provenance."""
    *files, (name, mode, encoded) = lean
    decoders = [
        (folder + library, 0o644, data)
        for folder in FOLDERS
        for library, data in ((HEIF, heif), (WEBP, webp))
    ]
    provenance = json.loads(encoded)
    provenance["photo_codecs"] = CODECS
    for member, _, data in decoders:
        provenance["files"][member] = hashlib.sha256(data).hexdigest()
    encoded = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    return [*files, *decoders, (name, mode, encoded)]


def build(
    binary,
    cli,
    pdfium,
    pdfium_sha256,
    notices,
    revision,
    output,
    heif,
    heif_sha256,
    webp,
    webp_sha256,
):
    """Write the ZIP and return its SHA-256."""
    if not archive.REVISION.fullmatch(revision):
        raise ValueError("revision must be a full lowercase 40 or 64 digit hex value")
    if output.suffix != ".zip":
        raise ValueError("output must end in .zip")
    desktop = bundle.read_program("binary", binary, "gui")
    console = bundle.read_program("cli", cli, "console")
    check_program("binary", desktop)
    check_program("cli", console)
    runtime = bundle.read_runtime(pdfium, pdfium_sha256)
    heif_data = read_decoder("heif", heif, heif_sha256)
    webp_data = read_decoder("webp", webp, webp_sha256)
    if len({runtime, heif_data, webp_data}) != 3:
        raise ValueError("pdfium, heif and webp must be three different DLLs")
    text = bundle.read_notices(notices)
    # Guard against accidentally supplying the lean package's notices.
    folded = text.decode("utf-8").casefold()
    for component in ("pdfium", "libheif", "libde265", "libwebp"):
        if component not in folded:
            raise ValueError(f"notices do not identify {component}")
    lean = bundle.package_files(desktop, console, runtime, text, revision)
    data = archive.zipped(package_files(lean, heif_data, webp_data))
    archive.publish(data, output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    # Abbreviations stay off so --heif can never stand in for --heif-sha256.
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("binary", "cli", "pdfium", "notices", "output", "heif", "webp"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("pdfium-sha256", "revision", "heif-sha256", "webp-sha256"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args(argv)
    try:
        digest = build(**vars(args))
    except (OSError, ValueError) as error:
        print(f"photos: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {args.output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
