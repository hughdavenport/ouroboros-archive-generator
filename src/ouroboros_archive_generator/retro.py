"""Archivers from the BBS and shareware era: LHA, ARJ, RAR, CAB, ZOO and ARC. All stored, never packed.

Formats that checksum the file data take the checksum as a parameter, written as given, so the
cycle builder can solve for values that hold once the archive contains itself.
"""

import struct
import zlib

from ouroboros_archive_generator.checksums import crc16_arc
from ouroboros_archive_generator.formats import DOS_DATE, DOS_TIME, MTIME, check_padding


def _short_name(name: str, limit: int = 12) -> bytes:
    raw = name.encode("ascii")
    if len(raw) > limit:
        raise ValueError(f"{name!r} is longer than the {limit} characters this format allows")
    return raw


def lha_level2(name: str, data: bytes, crc: int) -> bytes:
    """An LHA archive with one -lh0- (stored) member and a level-2 header. ``crc`` is CRC-16/ARC."""
    extended = [(0x00, b"\x00\x00"), (0x01, name.encode("utf-8"))]  # header CRC, file name
    total = 26 + sum(3 + len(body) for _, body in extended)
    if total & 0xFF == 0:  # a zero low byte would read as the end-of-archive marker
        extended.append((0x3F, b""))  # empty comment
        total += 3
    base = struct.pack("<H5sIIIBBHB", total, b"-lh0-", len(data), len(data), MTIME, 0x20, 2, crc, ord("U"))
    header = bytearray(base)
    for kind, body in extended:
        header += struct.pack("<H", 3 + len(body)) + bytes([kind]) + body
    header += b"\x00\x00"  # no further extended header
    crc_at = 24 + 2 + 1  # the first extended header (type 0x00) carries the header CRC
    header[crc_at : crc_at + 2] = struct.pack("<H", crc16_arc(bytes(header)))
    return bytes(header) + data + b"\x00"


def _arj_header(first: bytes, name: str) -> bytes:
    basic = first + name.encode("latin-1") + b"\x00" + b"\x00"  # name, empty comment
    return (
        b"\x60\xea"
        + struct.pack("<H", len(basic))
        + basic
        + struct.pack("<I", zlib.crc32(basic))
        + b"\x00\x00"  # no extended header
    )


def _arj_fields(method: int, file_type: int, slot1: int, slot2: int, crc: int, mode: int) -> bytes:
    """The fixed part of an ARJ header. The two size slots hold dates in the main header."""
    return struct.pack(
        "<BBBBBBBBIIIIHHBB",
        30,  # first_hdr_size
        11,  # archiver version
        1,  # minimum version to extract
        2,  # host OS: Unix
        0,  # flags
        method,
        file_type,
        0,  # reserved
        MTIME,  # a Unix host stores Unix time, not DOS date and time
        slot1,
        slot2,
        crc,
        0,  # filespec position
        mode,
        0,
        0,
    )


def arj_archive(archive_name: str, name: str, data: bytes, crc: int) -> bytes:
    """An ARJ archive with one stored (method 0) member. ``crc`` is the member's CRC-32."""
    main = _arj_header(_arj_fields(0, 2, MTIME, 0, 0, 0), archive_name)  # modified; size 0
    member = _arj_header(_arj_fields(0, 0, len(data), len(data), crc, 0o100644), name)
    return main + member + data + b"\x60\xea\x00\x00"


def _vint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _rar5_block(kind: int, flags: int, body: bytes, data_size: int | None = None) -> bytes:
    fields = _vint(kind) + _vint(flags) + (_vint(data_size) if data_size is not None else b"") + body
    size = _vint(len(fields))
    return struct.pack("<I", zlib.crc32(size + fields)) + size + fields


def rar5_archive(name: str, data: bytes, crc: int) -> bytes:
    """A RAR 5 archive with one stored member. ``crc`` is the member's CRC-32."""
    raw = name.encode("utf-8")
    main = _rar5_block(1, 0, _vint(0))  # main archive header, no archive flags
    file_body = (
        _vint(0x0002 | 0x0004)  # file flags: Unix mtime present, CRC-32 present
        + _vint(len(data))  # unpacked size
        + _vint(0o644)  # attributes
        + struct.pack("<II", MTIME, crc)
        + _vint(0)  # compression: algorithm 0, method 0 (store)
        + _vint(1)  # host OS: Unix
        + _vint(len(raw))
        + raw
    )
    member = _rar5_block(2, 0x0002, file_body, data_size=len(data))  # header flags: data area
    end = _rar5_block(5, 0, _vint(0))
    return b"Rar!\x1a\x07\x01\x00" + main + member + data + end


CAB_MIN_PADDING = 4  # cbCFHeader, cbCFFolder, cbCFData with no reserved bytes
_CAB_BLOCK = 32768


def cab_stored(name: str, data: bytes, padding: int = 0) -> bytes:
    """A Microsoft Cabinet with one uncompressed folder. Data block checksums are 0 (not checked).

    ``padding`` grows the header by that many bytes using the cabinet's reserved area.
    """
    check_padding(padding, CAB_MIN_PADDING, CAB_MIN_PADDING + 60000)
    reserve = struct.pack("<HBB", padding - 4, 0, 0) + bytes(padding - 4) if padding else b""
    raw = name.encode("latin-1") + b"\x00"
    folder_at = 36 + len(reserve)
    file_at = folder_at + 8
    data_at = file_at + 16 + len(raw)
    chunks = [data[i : i + _CAB_BLOCK] for i in range(0, len(data), _CAB_BLOCK)]
    blocks = b"".join(struct.pack("<IHH", 0, len(c), len(c)) + c for c in chunks)
    header = struct.pack(
        "<4sIIIIIBBHHHHH",
        b"MSCF",
        0,
        data_at + len(blocks),  # cabinet size
        0,
        file_at,
        0,
        3,  # version minor
        1,  # version major
        1,  # folders
        1,  # files
        0x0004 if padding else 0,  # flags: reserved area present
        0,  # set ID
        0,  # cabinet index
    )
    folder = struct.pack("<IHH", data_at, len(chunks), 0)  # no compression
    cffile = struct.pack("<IIHHHH", len(data), 0, 0, DOS_DATE, DOS_TIME, 0x20) + raw
    return header + reserve + folder + cffile + blocks


_ZOO_TAG = 0xFDC4A7DC
_ZOO_HEADER = 34
_ZOO_DIRENT = 51  # a type-1 directory entry
_ZOO_UNIX = 0


def _zoo_dirent(kind: int, next_at: int, data_at: int, crc: int, size: int, short_name: bytes) -> bytes:
    return struct.pack(
        "<IBBIIHHHIIBBBBIH13s",
        _ZOO_TAG,
        kind,
        0,  # no packing
        next_at,
        data_at,
        DOS_DATE,
        DOS_TIME,
        crc,
        size,  # original size
        size,  # stored size
        1 if kind == 1 else 2,  # major version needed
        0,  # minor version needed
        0,  # not deleted
        0,  # no file structure
        0,  # no comment
        0,
        short_name,
    )


def _zoo_long_dirent(next_at: int, data_at: int, crc: int, size: int, name: str) -> bytes:
    """A type-2 directory entry, which carries the full name alongside a 12-character short one."""
    raw = name.encode("utf-8")
    if len(raw) > 255:
        raise ValueError(f"{name!r} is longer than the 255 bytes ZOO allows")
    variable = bytes([len(raw), 0]) + raw + struct.pack("<H", _ZOO_UNIX)  # no directory name
    fixed = _zoo_dirent(2, next_at, data_at, crc, size, raw[:12])
    entry = bytearray(fixed + struct.pack("<HBH", len(variable), 127, 0) + variable)  # 127: no zone
    crc_at = len(fixed) + 3
    entry[crc_at : crc_at + 2] = struct.pack("<H", crc16_arc(bytes(entry)))
    return bytes(entry)


def zoo_archive(name: str, data: bytes, crc: int) -> bytes:
    """A ZOO archive with one unpacked member. ``crc`` is CRC-16/ARC."""
    text = b"ZOO 2.10 Archive.\x1a".ljust(20, b"\x00")
    header = text + struct.pack("<IIiBB", _ZOO_TAG, _ZOO_HEADER, -_ZOO_HEADER, 2, 0)
    entry_len = len(_zoo_long_dirent(0, 0, 0, 0, name))
    data_at = _ZOO_HEADER + entry_len
    entry = _zoo_long_dirent(data_at + len(data), data_at, crc, len(data), name)
    terminator = _zoo_dirent(1, 0, 0, 0, 0, b"")
    return header + entry + data + terminator


def arc_archive(name: str, data: bytes, crc: int) -> bytes:
    """A SEA ARC archive with one stored (method 2) member. ``crc`` is CRC-16/ARC; names 12 max."""
    raw = _short_name(name)
    header = b"\x1a\x02" + raw.ljust(13, b"\x00")
    header += struct.pack("<IHHHI", len(data), DOS_DATE, DOS_TIME, crc, len(data))
    return header + data + b"\x1a\x00"
