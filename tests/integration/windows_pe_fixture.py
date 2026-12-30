"""Synthetic Windows PE fixtures for private package tests. No executable is run."""

import struct

# Characteristics and subsystem for each kind of image.
KINDS = {"gui": (0x0022, 2), "console": (0x0022, 3), "dll": (0x2022, 2)}
FILE_ALIGNMENT = 0x200
TEXT_RVA, TEXT_RAW = 0x1000, 0x200
IDATA_RVA, IDATA_RAW = 0x2000, 0x400
OPTIONAL_SIZE = 240  # PE32+ fields and 16 data directories.


def import_section(names):
    """Lay out descriptors, lookup and address tables, then hint and DLL names."""
    count = len(names)
    lookups = (20 * (count + 1) + 7) // 8 * 8  # Tables of 64-bit entries.
    addresses = lookups + 16 * count
    strings = addresses + 16 * count
    descriptors, entries, text = b"", b"", b""
    for index, name in enumerate(names):
        hint = IDATA_RVA + strings + len(text)
        text += b"\0\0Run\0"
        label = IDATA_RVA + strings + len(text)
        text += name.encode("ascii") + b"\0"
        text += bytes(len(text) % 2)
        lookup = IDATA_RVA + lookups + 16 * index
        address = IDATA_RVA + addresses + 16 * index
        descriptors += struct.pack("<5I", lookup, 0, 0, label, address)
        entries += struct.pack("<2Q", hint, 0)
    directories = {
        1: (IDATA_RVA, 20 * (count + 1)),
        12: (IDATA_RVA + addresses, 16 * count),
    }
    return descriptors.ljust(lookups, b"\0") + entries * 2 + text, directories


def pe(kind, imports, marker=b"", machine=0x8664, magic=0x20B):
    """Build an x64 PE32+ image with .text and .idata at addresses unlike file offsets.

    A DLL marked heif, webp or pdf exports the function that identifies its role.
    """
    flags, subsystem = KINDS[kind]
    idata, directories = import_section(imports)
    symbols = {
        b"heif": b"heif_context_alloc",
        b"webp": b"WebPDecodeRGBAInto",
        b"pdf": b"FPDF_InitLibrary",
    }
    if kind == "dll" and marker in symbols:
        symbol = symbols[marker]
        start = IDATA_RVA + len(idata)
        # IMAGE_EXPORT_DIRECTORY plus one function, one name and one ordinal.
        entry = struct.pack("<16x6I", 1, 1, 1, start + 40, start + 44, start + 48)
        exports = entry + struct.pack("<IIH", TEXT_RVA, start + 50, 0) + symbol + b"\0"
        directories[0] = (start, len(exports))
        idata += exports
    raw_size = -(-len(idata) // FILE_ALIGNMENT) * FILE_ALIGNMENT
    coff = struct.pack(
        "<4s2H3I2H", b"PE\0\0", machine, 2, 0, 0, 0, OPTIONAL_SIZE, flags
    )
    optional = struct.pack(
        "<HBB5IQ2I6H4I2H4Q2I",
        *(magic, 14, 0),
        *(FILE_ALIGNMENT, raw_size, 0, TEXT_RVA, TEXT_RVA),
        *(0x140000000, 0x1000, FILE_ALIGNMENT),
        *(6, 0, 0, 0, 6, 0),
        *(0, 0x3000, TEXT_RAW, 0),
        *(subsystem, 0),
        *(0x100000, 0x1000, 0x100000, 0x1000),
        *(0, 16),
    )
    for index in range(16):
        optional += struct.pack("<2I", *directories.get(index, (0, 0)))
    sections = b""
    for name, size, rva, raw, offset, access in (
        (b".text", FILE_ALIGNMENT, TEXT_RVA, FILE_ALIGNMENT, TEXT_RAW, 0x60000020),
        (b".idata", len(idata), IDATA_RVA, raw_size, IDATA_RAW, 0xC0000040),
    ):
        sections += struct.pack(
            "<8s6I2HI", name, size, rva, raw, offset, 0, 0, 0, 0, access
        )
    headers = b"MZ" + bytes(58) + struct.pack("<I", 64) + coff + optional + sections
    text = (b"\xc3" + marker).ljust(FILE_ALIGNMENT, b"\0")
    return headers.ljust(TEXT_RAW, b"\0") + text + idata.ljust(raw_size, b"\0")
