"""Read linked library names from 64-bit little-endian ELF files without running them."""

import struct

HEADER_SIZE = 64
# Program header fields: type, file offset, virtual address and size in the file.
PROGRAM_HEADER = struct.Struct("<I4xQQ8xQ16x")
DYNAMIC_ENTRY = struct.Struct("<QQ")
PT_LOAD, PT_DYNAMIC, PN_XNUM = 1, 2, 0xFFFF
DT_NULL, DT_NEEDED, DT_STRTAB, DT_STRSZ = 0, 1, 5, 10
# The libwebp prefix also covers libwebpdecoder, libwebpdemux and libwebpmux.
CODEC_PREFIXES = ("libheif", "libwebp", "libde265", "libsharpyuv")


def file_span(data, offset, size):
    """Return exactly size bytes at offset, or refuse a range outside the file."""
    if offset + size > len(data):
        raise ValueError("a table lies outside the file")
    return data[offset : offset + size]


def dynamic_entries(data, offset, size):
    """Return the DT_NEEDED name offsets and the other dynamic tags."""
    if size % DYNAMIC_ENTRY.size:
        raise ValueError("the dynamic table has a partial entry")
    needed, tags = [], {}
    for tag, value in DYNAMIC_ENTRY.iter_unpack(file_span(data, offset, size)):
        if tag == DT_NULL:
            return needed, tags
        if tag == DT_NEEDED:
            needed.append(value)
        else:
            tags[tag] = value
    raise ValueError("the dynamic table has no end marker")


def string_table(data, headers, tags):
    """Map the dynamic string table's virtual address to its bytes in the file."""
    if DT_STRTAB not in tags or DT_STRSZ not in tags:
        raise ValueError("the dynamic string table is missing")
    address, size = tags[DT_STRTAB], tags[DT_STRSZ]
    for kind, offset, start, length in headers:
        if kind == PT_LOAD and start <= address and address + size <= start + length:
            return file_span(data, offset + address - start, size)
    raise ValueError("the dynamic string table is not in a loaded segment")


def needed_libraries(data, *, executable=False):
    """Return direct DT_NEEDED names from a 64-bit little-endian ELF file.

    For standalone archives, also require an executable with intact load segments.
    """
    if executable:
        if len(data) < HEADER_SIZE or data[16:18] not in (b"\x02\0", b"\x03\0"):
            raise ValueError("missing ELF executable header")
        (entry,) = struct.unpack_from("<Q", data, 24)
        if not entry:
            raise ValueError("missing executable entry point")
        (sections,) = struct.unpack_from("<Q", data, 40)
        stride, total = struct.unpack_from("<HH", data, 58)
        if sections and sections + stride * total > len(data):
            raise ValueError("truncated ELF section table")
    if len(data) < HEADER_SIZE:
        return set()
    (table,) = struct.unpack_from("<Q", data, 32)
    entry_size, count = struct.unpack_from("<HH", data, 54)
    if count == 0 and not executable:
        return set()
    if entry_size != PROGRAM_HEADER.size or count == PN_XNUM:
        raise ValueError("the program header format is unsupported")
    headers = list(PROGRAM_HEADER.iter_unpack(file_span(data, table, entry_size * count)))
    if executable:
        mapped = False
        for kind, offset, address, length in headers:
            if length and offset + length > len(data):
                raise ValueError("truncated ELF segment")
            if kind == PT_LOAD and address <= entry < address + length:
                mapped = True
        if not mapped:
            raise ValueError("entry point is outside the load segments")
    dynamic = [header for header in headers if header[0] == PT_DYNAMIC]
    if not dynamic:
        return set()
    if len(dynamic) > 1:
        raise ValueError("there is more than one dynamic table")
    _, offset, _, size = dynamic[0]
    needed, tags = dynamic_entries(data, offset, size)
    if not needed:
        return set()
    strings = string_table(data, headers, tags)
    names = set()
    for start in needed:
        end = strings.find(b"\0", start)
        if end < 0:
            raise ValueError("a library name lies outside the string table")
        names.add(strings[start:end].decode("ascii"))
    return names


def is_codec(name):
    """Match a photo codec library by file name, ignoring case, directory and version."""
    return name.rsplit("/", 1)[-1].lower().startswith(CODEC_PREFIXES)


def check_lean(data, label):
    """Refuse an executable that links a photo codec library."""
    try:
        needed = needed_libraries(data, executable=True)
    except ValueError as error:
        raise ValueError(f"{label} has malformed ELF data: {error}") from error
    found = sorted(name for name in needed if is_codec(name))
    if found:
        raise ValueError(f"{label} links unexpected codec libraries: {', '.join(found)}")
