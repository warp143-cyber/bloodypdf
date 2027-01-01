"""Read dynamic library links from thin arm64 Mach-O bytes without loading them."""

import re
import struct

HEADER = struct.Struct("<8I")
COMMAND = struct.Struct("<2I")
# dylib_command: cmd, cmdsize, name offset, timestamp, current and compatible versions.
DYLIB_COMMAND = struct.Struct("<6I")
MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
COMMAND_ALIGNMENT = 8
LINK_COMMANDS = {
    0x0000000C,  # LC_LOAD_DYLIB
    0x80000018,  # LC_LOAD_WEAK_DYLIB
    0x8000001F,  # LC_REEXPORT_DYLIB
    0x00000020,  # LC_LAZY_LOAD_DYLIB
    0x80000023,  # LC_LOAD_UPWARD_DYLIB
}
# Matches a whole file name, so versions and suffixes may follow but letters may not.
CODEC_NAME = re.compile(
    r"(?:lib)?(?:heif|webp(?:decoder|demux|mux)?|de265|sharpyuv)(?:[^a-z].*)?",
    re.IGNORECASE | re.DOTALL,
)


def link_name(command):
    """Return the library path stored in one complete dylib load command."""
    if len(command) < DYLIB_COMMAND.size:
        raise ValueError("a library load command is too short")
    offset = DYLIB_COMMAND.unpack_from(command)[2]
    if not DYLIB_COMMAND.size <= offset < len(command):
        raise ValueError("a library name lies outside its load command")
    name, terminator, _ = command[offset:].partition(b"\0")
    if not name or not terminator:
        raise ValueError("a library name is empty or unterminated")
    return name.decode("utf-8", errors="replace")


def linked_libraries(data, *, executable=False):
    """Return every linked library path in load command order."""
    if executable and len(data) < HEADER.size:
        raise ValueError("missing Mach-O executable header")
    if len(data) < HEADER.size:
        return []
    magic, cpu, _, filetype, count, size, _, _ = HEADER.unpack_from(data)
    if (magic, cpu) != (MH_MAGIC_64, CPU_TYPE_ARM64):
        raise ValueError("not a thin arm64 Mach-O file")
    position, end = HEADER.size, HEADER.size + size
    if end > len(data):
        raise ValueError("load commands extend past the end of the file")
    if executable and filetype != 2:  # MH_EXECUTE
        raise ValueError("not a Mach-O executable")
    has_code = False
    links = []
    for _ in range(count):
        if end - position < COMMAND.size:
            raise ValueError("load commands are truncated")
        kind, length = COMMAND.unpack_from(data, position)
        if (
            length < COMMAND.size
            or length % COMMAND_ALIGNMENT
            or length > end - position
        ):
            raise ValueError("a load command has an invalid size")
        if executable and kind == 0x19:  # LC_SEGMENT_64
            if length < 72:
                raise ValueError("incomplete Mach-O segment command")
            offset, size, _, protection = struct.unpack_from("<QQII", data, position + 40)
            if size and offset + size > len(data):
                raise ValueError("truncated Mach-O segment")
            if size and protection & 4:  # VM_PROT_EXECUTE
                has_code = True
        if kind in LINK_COMMANDS:
            links.append(link_name(data[position : position + length]))
        position += length
    if position != end:
        raise ValueError("load command count and size disagree")
    if executable and not has_code:
        raise ValueError("no executable Mach-O segment")
    return links


def check_lean(data, label, *, executable=False):
    """The lean Mac app and CLI can depend only on system libraries."""
    try:
        links = linked_libraries(data, executable=executable)
    except ValueError as error:
        raise ValueError(f"{label} has unreadable library links: {error}") from error
    codecs = [link for link in links if CODEC_NAME.fullmatch(link.rsplit("/", 1)[-1])]
    if codecs:
        names = ", ".join(codecs)
        raise ValueError(f"{label} links photo codecs in a lean package: {names}")
    external = [
        link for link in links
        if not link.startswith(("/usr/lib/", "/System/Library/")) or ".." in link.split("/")
    ]
    if external:
        names = ", ".join(external)
        raise ValueError(f"{label} needs libraries missing from the lean package: {names}")
