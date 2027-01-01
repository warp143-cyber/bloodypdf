"""Read x64 PE headers and import tables as plain bytes. Nothing is loaded or run."""

import re
import struct

DOS_HEADER_SIZE = 64
# Signature, then the COFF header: machine, sections, timestamp, symbol table,
# symbol count, optional header size, characteristics.
PE_HEADER = struct.Struct("<4s2H3I2H")
MACHINE_AMD64 = 0x8664
FLAG_EXECUTABLE_IMAGE = 0x0002
FLAG_DLL = 0x2000
PE32_PLUS = 0x20B
OPTIONAL_HEADER_MINIMUM = 112  # PE32+ fields before the data directories.
SUBSYSTEM_OFFSET = 68
SUBSYSTEMS = {2: "gui", 3: "console"}

DIRECTORY_COUNT_OFFSET = 108
DIRECTORY = struct.Struct("<2I")  # Address, size.
DIRECTORY_LIMIT = 16
# Name, virtual size, virtual address, raw size, raw offset, then unused fields.
SECTION = struct.Struct("<8s4I16x")
# Data directory index, descriptor layout, position of the library name address.
IMPORT_TABLES = (
    (1, struct.Struct("<5I"), 3),  # Loaded at startup.
    (13, struct.Struct("<8I"), 1),  # Loaded on first use.
)

LIBRARY_NAME = re.compile(rb"[!-~]+")
# Matched against lowercase import names, so versioned names are covered too.
CODEC_FAMILY = re.compile(r"heif|webp|de265|sharpyuv")
PDFIUM_FAMILY = re.compile(r"pdfium")
PDFIUM_RUNTIME = "pdfium.dll"  # The only PDFium build name the desktop may import.

EXPORT_DIRECTORY_SIZE = 40
# Name count, function table address (skipped), name table address.
EXPORT_NAMES = struct.Struct("<I4xI")
EXPORT_NAMES_OFFSET = 24


def pe_kind(data):
    """Return "gui", "console", "dll" or "other" for an x64 PE image, else None."""
    if len(data) < DOS_HEADER_SIZE or data[:2] != b"MZ":
        return None
    start = int.from_bytes(data[60:64], "little")
    optional = start + PE_HEADER.size
    if len(data) < optional + OPTIONAL_HEADER_MINIMUM:
        return None
    signature, machine, *_, size, flags = PE_HEADER.unpack_from(data, start)
    if (signature, machine) != (b"PE\0\0", MACHINE_AMD64):
        return None
    if size < OPTIONAL_HEADER_MINIMUM or len(data) < optional + size:
        return None
    (magic,) = struct.unpack_from("<H", data, optional)
    if magic != PE32_PLUS or not flags & FLAG_EXECUTABLE_IMAGE:
        return None
    if flags & FLAG_DLL:
        return "dll"
    (subsystem,) = struct.unpack_from("<H", data, optional + SUBSYSTEM_OFFSET)
    return SUBSYSTEMS.get(subsystem, "other")


def locate(data, sections, address):
    """Return the file offset of a virtual address and the end of its section."""
    for _, _, start, size, offset in sections:
        if start <= address < start + size:
            end = offset + size
            if end > len(data):
                break
            return offset + address - start, end
    raise ValueError("import address is outside the file")


def library_name(data, sections, address):
    start, end = locate(data, sections, address)
    stop = data.find(b"\0", start, end)
    if stop < 0 or not LIBRARY_NAME.fullmatch(data, start, stop):
        raise ValueError("import name is not valid")
    return data[start:stop].decode("ascii").lower()


def table_names(data, sections, address, layout, name_field):
    """Read descriptors up to the empty one that ends the table."""
    names = set()
    position, end = locate(data, sections, address)
    while position + layout.size <= end:
        fields = layout.unpack_from(data, position)
        if not any(fields):
            return names
        names.add(library_name(data, sections, fields[name_field]))
        position += layout.size
    raise ValueError("import table has no end")


def pe_tables(data):
    """Locate the sections and data directories of an x64 image with a PE32+ header."""
    start = int.from_bytes(data[60:64], "little")
    header = PE_HEADER.unpack_from(data, start)
    section_count, optional_size = header[2], header[6]
    optional = start + PE_HEADER.size
    table = optional + optional_size
    if optional_size < OPTIONAL_HEADER_MINIMUM:
        raise ValueError("optional header is too short")
    if table + section_count * SECTION.size > len(data):
        raise ValueError("section table is outside the file")
    sections = [
        SECTION.unpack_from(data, table + index * SECTION.size)
        for index in range(section_count)
    ]
    (count,) = struct.unpack_from("<I", data, optional + DIRECTORY_COUNT_OFFSET)
    count = min(count, DIRECTORY_LIMIT)
    if OPTIONAL_HEADER_MINIMUM + count * DIRECTORY.size > optional_size:
        raise ValueError("data directories are outside the header")
    return sections, optional + OPTIONAL_HEADER_MINIMUM, count


def pe_imports(data):
    """Return the lowercase names of all startup and delay-loaded libraries."""
    sections, base, count = pe_tables(data)
    names = set()
    for index, layout, name_field in IMPORT_TABLES:
        if index >= count:
            continue
        entry = base + index * DIRECTORY.size
        address, _ = DIRECTORY.unpack_from(data, entry)
        if address:
            names |= table_names(data, sections, address, layout, name_field)
    return names


def read_imports(label, data):
    try:
        return pe_imports(data)
    except ValueError as error:
        raise ValueError(f"{label} has invalid imports: {error}") from error


def require_export(data, symbol):
    """Check a DLL's role by an exported name, separately from its digest."""
    sections, base, count = pe_tables(data)
    address = DIRECTORY.unpack_from(data, base)[0] if count else 0
    if not address:
        raise ValueError(f"missing export table for {symbol}")
    start, end = locate(data, sections, address)
    if end - start < EXPORT_DIRECTORY_SIZE:
        raise ValueError("incomplete export directory")
    total, table = EXPORT_NAMES.unpack_from(data, start + EXPORT_NAMES_OFFSET)
    if not total:
        raise ValueError(f"DLL does not export {symbol}")
    position, end = locate(data, sections, table)
    if total * 4 > end - position:
        raise ValueError("incomplete export names")
    needed = symbol.encode("ascii") + b"\0"
    for index in range(total):
        (name,) = struct.unpack_from("<I", data, position + 4 * index)
        offset, limit = locate(data, sections, name)
        if data.startswith(needed, offset, limit):
            return
    raise ValueError(f"DLL does not export {symbol}")


def check_pdfium_imports(label, names, desktop):
    """Allow only the packaged PDFium name for the desktop, and none for a CLI."""
    runtimes = {name for name in names if PDFIUM_FAMILY.search(name)}
    if desktop:
        runtimes.discard(PDFIUM_RUNTIME)
    if not runtimes:
        return
    found = ", ".join(sorted(runtimes))
    if desktop:
        raise ValueError(f"{label} can import only {PDFIUM_RUNTIME}, not {found}")
    raise ValueError(f"{label} is a standalone CLI and cannot import {found}")


def has_optional_header(data):
    """Tell a PE32+ image from a bare signature, which has no import directory."""
    optional = int.from_bytes(data[60:64], "little") + PE_HEADER.size
    return data[optional : optional + 2] == PE32_PLUS.to_bytes(2, "little")


def check_sections(label, data):
    """Refuse a truncated image even when its import table is still intact."""
    for _, _, _, size, offset in pe_tables(data)[0]:
        # Offset 0 marks uninitialized data, which occupies no file bytes.
        if offset and offset + size > len(data):
            raise ValueError(f"{label} has a section outside the file")


def check_lean(data, label):
    """Refuse optional decoders, and any PDFium import the program may not use."""
    if not has_optional_header(data):
        raise ValueError(f"{label} has no PE32+ optional header")
    if label == "cli" and pe_kind(data) != "console":
        raise ValueError(f"{label} must be a Windows x64 console executable")
    names = read_imports(label, data)
    check_sections(label, data)
    codecs = sorted(name for name in names if CODEC_FAMILY.search(name))
    if codecs:
        raise ValueError(
            f"{label} imports optional photo decoders: {', '.join(codecs)}"
        )
    desktop = label == "binary" and pe_kind(data) == "gui"
    check_pdfium_imports(label, names, desktop)
