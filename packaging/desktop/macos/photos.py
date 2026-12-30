#!/usr/bin/env python3
"""Wrap macOS programs and explicit HEIC and WebP libraries as a BloodyPDF.app."""

import argparse
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple, Optional

HERE = Path(__file__).resolve().parent
OTOOL = "/usr/bin/otool"
INSTALL_NAME_TOOL = "/usr/bin/install_name_tool"
CODESIGN = "/usr/bin/codesign"
TIMEOUT_SECONDS = 120
FRAMEWORKS = "Contents/Frameworks"
EXECUTABLE_PREFIX = "@executable_path/../Frameworks/"
LIBRARY_PREFIX = "@loader_path/"
RPATH_PREFIX = "@rpath/"
SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")
LIBRARY_NAME = re.compile(
    r"lib(heif|webp|webpdecoder|de265|sharpyuv|aom|x265|vmaf)(?:\.[0-9]+)+\.dylib"
)
WEBP_FAMILIES = {"webp", "webpdecoder"}
PHOTO_CODECS = ["HEIC", "WebP"]
PHOTO_TYPES = (("HEIC image", "public.heic"), ("WebP image", "org.webmproject.webp"))
MH_DYLIB = 6
MACOS_PLATFORMS = {"1", "MACOS"}
LINK_COMMANDS = {
    "LC_LOAD_DYLIB",
    "LC_LOAD_WEAK_DYLIB",
    "LC_REEXPORT_DYLIB",
    "LC_LAZY_LOAD_DYLIB",
    "LC_LOAD_UPWARD_DYLIB",
}
OFFSET_VALUE = re.compile(r"(.+) \(offset [0-9]+\)")
LISTED_LINK = re.compile(r"\t(.+) \(compatibility version .*\)")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){0,2}")


def load(name, path):
    """Load a packaging script by path. These directories are not Python packages."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bundle = load("bloodypdf_macos_photo_bundle", HERE / "bundle.py")


class Image(NamedTuple):
    """The load commands of one Mach-O file that affect relocation."""

    identity: Optional[str]
    links: list
    rpaths: list
    minimum: tuple


def run_tool(*arguments):
    """Run one tool without a shell, return its output and raise with diagnostics."""
    name = Path(arguments[0]).name
    try:
        result = subprocess.run(
            list(arguments),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{name} exceeded {TIMEOUT_SECONDS} seconds") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "no diagnostics").strip()
        raise RuntimeError(f"{name} failed with status {result.returncode}: {detail}")
    return result.stdout


def parse_commands(text):
    """Return one field dictionary per load command, keeping the first of each key."""
    commands = []
    for line in text.splitlines():
        if line.startswith("Load command "):
            commands.append({})
        elif commands:
            key, _, value = line.strip().partition(" ")
            commands[-1].setdefault(key, value.strip())
    return commands


def offset_value(command, key):
    match = OFFSET_VALUE.fullmatch(command.get(key, ""))
    if not match:
        raise ValueError(f"unreadable {command.get('cmd')} load command")
    return match.group(1)


def minimum_system(label, commands):
    """Return the only macOS deployment target as a three-part tuple."""
    versions = []
    for command in commands:
        kind = command.get("cmd")
        if kind == "LC_BUILD_VERSION":
            if command.get("platform") not in MACOS_PLATFORMS:
                raise ValueError(f"{label} targets a platform other than macOS")
            versions.append(command.get("minos", ""))
        elif kind == "LC_VERSION_MIN_MACOSX":
            versions.append(command.get("version", ""))
    if len(versions) != 1 or not VERSION.fullmatch(versions[0]):
        raise ValueError(f"{label} needs exactly one minimum macOS version")
    parts = [int(part) for part in versions[0].split(".")]
    return tuple(parts + [0] * (3 - len(parts)))


def inspect(path):
    """Read links, run paths, identity and minimum macOS version with otool."""
    commands = parse_commands(run_tool(OTOOL, "-l", str(path)))
    links, rpaths, identities = [], [], []
    for command in commands:
        kind = command.get("cmd")
        if kind in LINK_COMMANDS:
            links.append(offset_value(command, "name"))
        elif kind == "LC_RPATH":
            rpaths.append(offset_value(command, "path"))
        elif kind == "LC_ID_DYLIB":
            identities.append(offset_value(command, "name"))
    # Both views must agree, so a link this parser cannot read is never missed.
    listing = run_tool(OTOOL, "-L", str(path)).splitlines()
    listed = {match.group(1) for match in map(LISTED_LINK.fullmatch, listing) if match}
    if listed != {*links, *identities}:
        raise ValueError(f"otool reports inconsistent links for {path.name}")
    identity = identities[0] if identities else None
    return Image(identity, links, rpaths, minimum_system(path.name, commands))


def read_library(path):
    """Return the bytes of a thin arm64 dynamic library."""
    if not path.is_file():
        raise ValueError(f"library is not a regular file: {path}")
    data = path.read_bytes()
    if len(data) >= bundle.MACH_HEADER.size:
        magic, cpu, _, kind, *_ = bundle.MACH_HEADER.unpack_from(data)
        if (magic, cpu, kind) == (bundle.MH_MAGIC_64, bundle.CPU_TYPE_ARM64, MH_DYLIB):
            return data
    raise ValueError(f"library is not a macOS arm64 dynamic library: {path}")


def index_libraries(paths):
    """Map each accepted file name to its real path, refusing ambiguous sets."""
    sources, families = {}, {}
    for path in paths:
        match = LIBRARY_NAME.fullmatch(path.name)
        if not match:
            raise ValueError(f"unrecognized library: {path}")
        if path.name in sources:
            raise ValueError(f"duplicate library: {path.name}")
        source = path.resolve(strict=True)
        if source in sources.values():
            raise ValueError(f"library supplied under two names: {path}")
        family = match.group(1)
        if family in families:
            raise ValueError(
                f"conflicting library versions: {families[family]} and {path.name}"
            )
        sources[path.name] = source
        families[family] = path.name
    return sources


def bundled_name(label, link):
    """Return the library name behind a link, or None for a macOS system library."""
    path = Path(link)
    if link.startswith(SYSTEM_PREFIXES) and ".." not in path.parts:
        return None
    supported = path.is_absolute() or link == RPATH_PREFIX + path.name
    if not supported or not LIBRARY_NAME.fullmatch(path.name):
        raise ValueError(f"{label} has an unrecognized dependency: {link}")
    return path.name


def match_links(label, links, sources):
    """Map every non-system link to the supplied library that satisfies it."""
    matched = {}
    for link in links:
        name = bundled_name(label, link)
        if name is None:
            continue
        if name not in sources:
            raise ValueError(f"{label} needs a library that was not supplied: {link}")
        # An absolute link names one exact file. A same-named file will not do.
        if not link.startswith(RPATH_PREFIX) and Path(link).resolve() != sources[name]:
            raise ValueError(f"{label} links {link}, not the supplied {sources[name]}")
        # Recent macOS loaders can refuse an image that links one library twice.
        if name in matched.values():
            raise ValueError(f"{label} links {name} more than once")
        matched[link] = name
    return matched


def check_usage(executables, libraries):
    """Require both codecs in each program and no library that neither program loads.

    Both arguments map a name to that file's matched links.
    """
    for label, matched in executables.items():
        families = {LIBRARY_NAME.fullmatch(name).group(1) for name in matched.values()}
        if "heif" not in families:
            raise ValueError(f"{label} does not link libheif")
        if not families & WEBP_FAMILIES:
            raise ValueError(f"{label} does not link libwebp or libwebpdecoder")
    pending = [name for matched in executables.values() for name in matched.values()]
    used = set()
    while pending:
        name = pending.pop()
        if name not in used:
            used.add(name)
            pending.extend(libraries[name].values())
    unused = sorted(set(libraries) - used)
    if unused:
        raise ValueError(f"unused libraries: {', '.join(unused)}")


def remove_rpaths(path, rpaths):
    # Reading again after each removal also handles repeated entries.
    remaining = rpaths
    for _ in rpaths:
        if not remaining:
            break
        run_tool(INSTALL_NAME_TOOL, "-delete_rpath", remaining[0], str(path))
        remaining = inspect(path).rpaths


def relocate(path, image, matched, is_library):
    """Rewrite, sign and verify one scratch copy, then return its final bytes."""
    prefix = LIBRARY_PREFIX if is_library else EXECUTABLE_PREFIX
    identity = LIBRARY_PREFIX + path.name if is_library else None
    # Removing run paths first frees header space for longer names.
    remove_rpaths(path, image.rpaths)
    arguments = ["-id", identity] if is_library else []
    for link, name in matched.items():
        arguments += ["-change", link, prefix + name]
    if arguments:
        run_tool(INSTALL_NAME_TOOL, *arguments, str(path))
    run_tool(CODESIGN, "-s", "-", "--force", str(path))
    run_tool(CODESIGN, "--verify", "--strict", str(path))
    links = [prefix + matched[link] if link in matched else link for link in image.links]
    if inspect(path) != Image(identity, links, [], image.minimum):
        raise RuntimeError(f"{path.name} was not relocated as expected")
    return path.read_bytes()


def copy_inputs(binary, cli, revision, sources, work):
    """Validate the inputs and return scratch paths for programs and libraries."""
    # bundle.build refuses codec links, which these programs need.
    data, cli_data = bundle.read_programs(binary, cli, revision)
    programs = (
        ("desktop", bundle.EXECUTABLE, data),
        ("cli", bundle.CLI_EXECUTABLE, cli_data),
    )
    # Sign outside an app folder, where codesign would sign the whole bundle. The
    # program names collide on a case-insensitive volume, so each has its own folder.
    executables = []
    for folder, name, content in programs:
        path = work / folder / Path(name).name
        path.parent.mkdir()
        bundle.write_file(path, 0o755, content)
        executables.append(path)
    folder = work / "libraries"
    folder.mkdir()
    libraries = []
    for name, source in sources.items():
        bundle.write_file(folder / name, 0o755, read_library(source))
        libraries.append(folder / name)
    return executables, libraries


def relocate_all(executables, libraries, sources):
    """Check the whole dependency graph, then return final bytes and minimum macOS."""
    paths = [*executables, *libraries]
    images = {path: inspect(path) for path in paths}
    matched = {
        path: match_links(path.name, image.links, sources)
        for path, image in images.items()
    }
    check_usage(
        {path.name: matched[path] for path in executables},
        {path.name: matched[path] for path in libraries},
    )
    final = {
        path: relocate(path, images[path], matched[path], path in libraries)
        for path in paths
    }
    return final, max(image.minimum for image in images.values())


def photo_info(encoded, minimum):
    """Add photo document types and the minimum macOS version to the lean Info.plist."""
    info = plistlib.loads(encoded)
    types = info["CFBundleDocumentTypes"]
    template = types[0]
    for name, content_type in PHOTO_TYPES:
        types.append(
            {**template, "CFBundleTypeName": name, "LSItemContentTypes": [content_type]}
        )
    parts = minimum if minimum[2] else minimum[:2]
    info["LSMinimumSystemVersion"] = ".".join(str(part) for part in parts)
    return plistlib.dumps(info)


def photo_provenance(encoded, library_files):
    """Record the codecs and the identity of every bundled library."""
    provenance = json.loads(encoded)
    provenance["photo_codecs"] = PHOTO_CODECS
    provenance["libraries"] = [
        {"path": path, "sha256": hashlib.sha256(data).hexdigest()}
        for path, _, data in library_files
    ]
    return (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()


def publish(files, library_files, output):
    """Create output without replacing anything, with the desktop program last."""
    *support, desktop = files
    # The lean publisher creates output exclusively and cleans up its own failures.
    bundle.publish(support, output)
    try:
        frameworks = output / FRAMEWORKS
        frameworks.mkdir()
        frameworks.chmod(0o755)
        for name, mode, data in [*library_files, desktop]:
            bundle.write_file(output / name, mode, data)
    except BaseException:
        shutil.rmtree(output)
        raise


def build(
    binary: Path, cli: Path, revision: str, output: Path, libraries: list[Path]
) -> str:
    """Write the photo bundle and return the SHA-256 of its final desktop program."""
    if output.name != bundle.BUNDLE_NAME:
        raise ValueError(f"output must be named {bundle.BUNDLE_NAME}")
    # Fail early, dangling symlinks included. publish still creates exclusively.
    if os.path.lexists(output):
        raise FileExistsError(f"output already exists: {output}")
    sources = index_libraries(libraries)
    with tempfile.TemporaryDirectory(prefix="bloodypdf-photos-") as folder:
        executables, copies = copy_inputs(binary, cli, revision, sources, Path(folder))
        final, minimum = relocate_all(executables, copies, sources)
    data, cli_data = (final[path] for path in executables)
    library_files = sorted(
        (f"{FRAMEWORKS}/{path.name}", 0o755, final[path]) for path in copies
    )
    files = []
    for name, mode, content in bundle.bundle_files(data, cli_data, revision):
        if name == bundle.INFO:
            content = photo_info(content, minimum)
        elif name == bundle.PROVENANCE:
            content = photo_provenance(content, library_files)
        files.append((name, mode, content))
    publish(files, library_files, output)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--library",
        type=Path,
        action="append",
        required=True,
        help="dynamic library named as the programs link it; repeat for each one",
    )
    args = parser.parse_args(argv)
    try:
        digest = build(args.binary, args.cli, args.revision, args.output, args.library)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"photos: {error}", file=sys.stderr)
        return 1
    print(f"{digest}  {bundle.BUNDLE_NAME}/{bundle.EXECUTABLE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
