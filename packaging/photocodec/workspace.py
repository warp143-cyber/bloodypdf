"""Assemble a private source workspace with the optional HEIC and WebP decoders.

    python3 -B packaging/photocodec/workspace.py --output NEW_DIR [--mac-sdk SDK_DIR]

NEW_DIR must not exist, its parent must exist, and it must be outside the project.
Only build sources are copied. Nothing is downloaded, built or installed.

SDK_DIR is an existing local decoder SDK outside the project. Its public headers and
three decoder libraries are copied to libs/photocodec/stage in the new workspace.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FOLDERS = ("apps", "libs", "tests/fixtures/photo_consumer")
SUFFIXES = frozenset((".blood", ".c", ".m", ".inc", ".h", ".rc", ".ico"))
CODEC_MANIFEST = "libs/photocodec/package.blood"

# Destination in the new workspace, then its source in the project.
FILES = {
    "workspace.blood": "workspace.blood",
    "package.lock": "package.lock",
    CODEC_MANIFEST: "packaging/photocodec/full.blood",
    "tests/fixtures/build_desktop_replay.py": "tests/fixtures/build_desktop_replay.py",
    "tests/fixtures/desktop_host.c": "tests/fixtures/desktop_host.c",
}

# Used only with --mac-sdk.
STAGED_MANIFEST = "packaging/photocodec/mac-staged.blood"
STAGE = "libs/photocodec/stage"
# Header folders in the SDK, then the headers each one must provide.
SDK_HEADERS = {
    "include/libheif": ("heif.h",),
    "include/libde265": ("de265.h",),
    "include/webp": ("decode.h", "types.h"),
}
SDK_LIBRARIES = ("libheif.dylib", "libde265.dylib", "libwebpdecoder.dylib")


def is_link(path):
    """Detect symlinks, and Windows junctions where Python can report them."""
    is_junction = getattr(os.path, "isjunction", lambda _: False)
    return path.is_symlink() or is_junction(path)


def is_within(folder, container):
    """Compare file identity so letter case cannot hide a nested path."""
    return any(path.samefile(container) for path in (folder, *folder.parents))


def unlinked_path(root, relative):
    """Return a path under root, refusing links in any part below the root."""
    path = root
    for part in Path(relative).parts:
        path = path / part
        if is_link(path):
            raise ValueError(f"source must not be a link: {path}")
    return path


def source_files(folder):
    """Yield the regular, visible source files directly inside a folder."""
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or path.suffix not in SUFFIXES:
            continue
        if not is_link(path) and path.is_file():
            yield path


def source_tree(folder):
    """Yield source files at every depth, without following links."""
    yield from source_files(folder)
    for path in sorted(folder.iterdir()):
        if not path.name.startswith(".") and not is_link(path) and path.is_dir():
            yield from source_tree(path)


def collect_sources(mapping):
    """Map each relative destination to its source before anything is written."""
    sources = {}
    for target, relative in mapping.items():
        path = unlinked_path(ROOT, relative)
        if not path.is_file():
            raise ValueError(f"required source file is missing: {path}")
        sources[target] = path
    fixtures = source_files(unlinked_path(ROOT, "tests/fixtures"))
    found = [path for path in fixtures if path.suffix == ".h"]
    for name in FOLDERS:
        found.extend(source_tree(unlinked_path(ROOT, name)))
    for path in found:
        # The selected codec manifest above replaces the default one.
        sources.setdefault(path.relative_to(ROOT).as_posix(), path)
    return sources


def sdk_root(value):
    """Return the resolved SDK folder, refusing a link or a project folder."""
    requested = Path(value)
    if is_link(requested) or not requested.is_dir():
        raise ValueError(f"SDK must be an existing folder, not a link: {requested}")
    root = requested.resolve()
    if is_within(root, ROOT):
        raise ValueError(f"SDK must be outside the project: {requested}")
    return root


def sdk_folder(root, relative):
    path = unlinked_path(root, relative)
    if not path.is_dir():
        raise ValueError(f"required SDK folder is missing: {path}")
    return path


def sdk_headers(folder, required):
    """Return the visible regular headers directly inside an SDK folder."""
    headers = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or path.suffix != ".h":
            continue
        if is_link(path):
            raise ValueError(f"SDK header must not be a link: {path}")
        if path.is_file():
            headers.append(path)
    missing = set(required) - {path.name for path in headers}
    if missing:
        raise ValueError(f"required SDK headers are missing from {folder}: {', '.join(sorted(missing))}")
    return headers


def sdk_library(folder, name):
    """Return the regular file behind a library name, which may be a versioned link."""
    path = folder / name
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        # Older Python versions report a link loop as RuntimeError.
        raise ValueError(f"SDK library is missing or has a broken link: {path}") from error
    if not resolved.is_file():
        raise ValueError(f"SDK library must be a regular file: {path}")
    if not is_within(resolved.parent, folder):
        raise ValueError(f"SDK library must not link outside {folder}: {path}")
    return resolved


def collect_sdk(value):
    """Map staged destinations to the few SDK files the decoders need."""
    root = sdk_root(value)
    sources = {}
    for relative, required in SDK_HEADERS.items():
        for path in sdk_headers(sdk_folder(root, relative), required):
            sources[f"{STAGE}/{relative}/{path.name}"] = path
    libraries = sdk_folder(root, "lib")
    for name in SDK_LIBRARIES:
        sources[f"{STAGE}/lib/{name}"] = sdk_library(libraries, name)
    return sources


def select_sources(mac_sdk):
    """Return the default sources, or the staged variant when an SDK is given."""
    if mac_sdk is None:
        return collect_sources(FILES)
    sources = collect_sources({**FILES, CODEC_MANIFEST: STAGED_MANIFEST})
    if any(name.startswith(f"{STAGE}/") for name in sources):
        raise ValueError(f"project already has files in {STAGE}")
    return {**sources, **collect_sdk(mac_sdk)}


def output_path(value):
    """Return the resolved destination, refusing unsafe or existing paths."""
    requested = Path(value)
    if os.path.lexists(requested):
        raise ValueError(f"output already exists: {requested}")
    if not requested.parent.is_dir():
        raise ValueError(f"output parent is not an existing folder: {requested.parent}")
    parent = requested.parent.resolve()
    if is_within(parent, ROOT):
        raise ValueError(f"output must be outside the project: {requested}")
    return parent / requested.name


def copy_sources(sources, output):
    for relative, source in sources.items():
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation turns a name collision into a failure.
        with source.open("rb") as reader, target.open("xb") as writer:
            shutil.copyfileobj(reader, writer)


def remove_partial(output):
    """Remove the folder this run created, without hiding the original failure."""
    try:
        shutil.rmtree(output)
    except OSError as error:
        print(f"could not remove partial output {output}: {error}", file=sys.stderr)


def assemble(value, mac_sdk=None):
    output = output_path(value)
    sources = select_sources(mac_sdk)
    output.mkdir()
    try:
        copy_sources(sources, output)
    except BaseException:
        remove_partial(output)
        raise
    return output


def main():
    parser = argparse.ArgumentParser(
        description="Assemble a private workspace with the optional photo decoders.",
        allow_abbrev=False,
    )
    parser.add_argument("--output", required=True, metavar="NEW_DIR", help="new folder outside the project")
    parser.add_argument("--mac-sdk", metavar="SDK_DIR", help="local macOS decoder SDK to stage, outside the project")
    arguments = parser.parse_args()
    try:
        output = assemble(arguments.output, arguments.mac_sdk)
    except (OSError, ValueError) as error:
        raise SystemExit(f"error: {error}") from error
    print(output)


if __name__ == "__main__":
    main()
