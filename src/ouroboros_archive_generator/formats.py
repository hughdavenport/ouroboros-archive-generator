"""Minimal writers for the container formats in the cycle.

Every writer stores its payload verbatim (no compression), so the payload's bytes appear
unchanged inside the container. That is what lets one DEFLATE quine carry the whole cycle.
"""

import struct
import tarfile
import zlib

# A fixed timestamp keeps the output deterministic: 2026-01-01 00:00:00 UTC.
MTIME = 1767225600
DOS_TIME = 0
DOS_DATE = (2026 - 1980) << 9 | 1 << 5 | 1

_BLOCK = 512


def check_padding(padding: int, minimum: int, maximum: int = 0xFFFF) -> None:
    """Padding is 0 (none) or in ``minimum..maximum``."""
    if padding and not minimum <= padding <= maximum:
        raise ValueError(f"padding must be 0 or {minimum}..{maximum}, not {padding}")


Span = tuple[int, int]


def split_blocks(data: bytes, max_block: int, keep: Span | None = None) -> list[bytes]:
    """``data`` in blocks of at most ``max_block`` bytes, with no boundary inside ``keep``.

    ``keep`` is a [start, end) range that must come out contiguous: in a cycle it is the copy of
    ouroboros.zip, and a block header in the middle of it would break the quine. A block ends
    early, at the start of the range, rather than cut through it.
    """
    start, end = keep or (0, 0)
    if end - start > max_block:
        raise ValueError(f"cannot keep {end - start} bytes together in blocks of {max_block}")
    blocks, at = [], 0
    while at < len(data):
        cut = min(at + max_block, len(data))
        if start < cut < end:
            cut = start if start > at else end
        blocks.append(data[at:cut])
        at = cut
    return blocks


def tar_wrap(name: str, data: bytes) -> bytes:
    """A POSIX ustar archive holding one regular file, ending in the two zero end-of-archive blocks."""
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = MTIME
    info.mode = 0o644
    header = info.tobuf(format=tarfile.USTAR_FORMAT, encoding="utf-8", errors="strict")
    return header + data + bytes(-len(data) % _BLOCK) + bytes(2 * _BLOCK)


GZIP_MIN_PADDING = 6  # XLEN plus one subfield header


def gzip_stored(
    data: bytes, crc: int, padding: int = 0, name: str | None = None, keep: Span | None = None
) -> bytes:
    """A gzip member whose DEFLATE body is stored blocks. ``crc`` is written as given, unchecked.

    ``padding`` grows the header by that many bytes (0, or at least ``GZIP_MIN_PADDING``) with an
    FEXTRA field holding one zero-filled subfield. ``name`` is stored as the original file name.
    """
    check_padding(padding, GZIP_MIN_PADDING)
    flags = (0x04 if padding else 0) | (0x08 if name is not None else 0)  # FEXTRA, FNAME
    header = b"\x1f\x8b\x08" + bytes([flags]) + bytes(4) + b"\x00\x03"  # no mtime, Unix
    if padding:
        body_len = padding - GZIP_MIN_PADDING
        header += struct.pack("<H2sH", padding - 2, b"QP", body_len) + bytes(body_len)
    if name is not None:
        header += name.encode("latin-1") + b"\x00"
    body = bytearray()
    chunks = split_blocks(data, 65535, keep) or [b""]
    for i, chunk in enumerate(chunks):
        final = i == len(chunks) - 1
        n = len(chunk)
        body += bytes([final]) + struct.pack("<HH", n, n ^ 0xFFFF) + chunk
    return header + bytes(body) + struct.pack("<II", crc, len(data) & 0xFFFFFFFF)


def _xz_varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _pad4(blob: bytes) -> bytes:
    return blob + bytes(-len(blob) % 4)


def _lzma2_dict_prop(size: int) -> int:
    """Smallest LZMA2 dictionary-size property whose dictionary holds ``size`` bytes (min 4 KiB)."""
    for prop in range(40):
        if (2 | prop & 1) << (prop // 2 + 11) >= size:
            return prop
    return 40


def xz_stored(data: bytes, keep: Span | None = None) -> bytes:
    """An .xz stream with one LZMA2 block of uncompressed chunks and integrity check type None."""
    flags = b"\x00\x00"  # check type 0: None
    stream_header = b"\xfd7zXZ\x00" + flags + struct.pack("<I", zlib.crc32(flags))

    filters = b"\x00" + _xz_varint(0x21) + _xz_varint(1) + bytes([_lzma2_dict_prop(len(data))])
    body = _pad4(b"\x00" + filters + b"\x00")  # size byte placeholder, flags, filters, padding
    body = bytes([(len(body) + 4) // 4 - 1]) + body[1:]
    block_header = body + struct.pack("<I", zlib.crc32(body))

    chunks = bytearray()
    for i, chunk in enumerate(split_blocks(data, 65536, keep)):
        chunks += (b"\x01" if i == 0 else b"\x02") + struct.pack(">H", len(chunk) - 1) + chunk
    chunks += b"\x00"
    unpadded = len(block_header) + len(chunks)
    block = _pad4(block_header + bytes(chunks))

    index = _pad4(b"\x00" + _xz_varint(1) + _xz_varint(unpadded) + _xz_varint(len(data)))
    index += struct.pack("<I", zlib.crc32(index))

    backward = struct.pack("<I", len(index) // 4 - 1) + flags
    stream_footer = struct.pack("<I", zlib.crc32(backward)) + backward + b"YZ"
    return stream_header + block + index + stream_footer


def _7z_number(value: int) -> bytes:
    """7z's variable-length UINT64: leading 1-bits in the first byte count the extra bytes."""
    for extra in range(8):
        if value < 1 << (8 * extra + 7 - extra):
            mask = (0xFF00 >> extra) & 0xFF
            return bytes([mask | value >> (8 * extra)]) + (value & ((1 << 8 * extra) - 1)).to_bytes(
                extra, "little"
            )
    return b"\xff" + value.to_bytes(8, "little")


SEVENZIP_MIN_PADDING = 3  # property id, two-byte size, no data


def sevenzip_copy(name: str, data: bytes, padding: int = 0) -> bytes:
    """A .7z archive holding one file through the Copy coder, packed stream first, header last.

    ``padding`` grows the header by that many bytes with a kDummy property, the record 7-Zip
    itself uses for alignment. Its size is always written as a two-byte NUMBER so that every
    padding from the minimum up is reachable.
    """
    check_padding(padding, SEVENZIP_MIN_PADDING, SEVENZIP_MIN_PADDING + 0x3FFF)
    n = _7z_number
    dummy = b""
    if padding:
        size = padding - SEVENZIP_MIN_PADDING
        dummy = b"\x19" + bytes([0x80 | size >> 8, size & 0xFF]) + bytes(size)  # kDummy
    header = b"".join(
        [
            b"\x01",  # kHeader
            b"\x04",  # kMainStreamsInfo
            b"\x06", n(0), n(1), b"\x09", n(len(data)), b"\x00",  # kPackInfo: pos 0, 1 stream, size
            b"\x07", b"\x0b", n(1), b"\x00",  # kUnPackInfo, kFolder, 1 folder, not external
            n(1), b"\x01", b"\x00",  # 1 coder, 1-byte id, id 00 = Copy
            b"\x0c", n(len(data)), b"\x00",  # kCodersUnPackSize, kEnd
            b"\x00",  # kEnd (streams info)
            b"\x05", n(1),  # kFilesInfo, 1 file
            b"\x11", n(1 + 2 * (len(name) + 1)), b"\x00", name.encode("utf-16-le") + b"\x00\x00",
            dummy,
            b"\x00",  # kEnd (files info)
            b"\x00",  # kEnd (header)
        ]
    )  # fmt: skip
    tail = struct.pack("<QQI", len(data), len(header), zlib.crc32(header))
    signature = b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(tail)) + tail
    return signature + data + header


def zip_parts(name: str, crc: int, compressed_size: int, uncompressed_size: int) -> tuple[bytes, bytes]:
    """(local header, central directory + end record) for a single DEFLATE member at offset 0."""
    raw = name.encode("ascii")
    local = (
        struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50,
            20,
            0,
            8,
            DOS_TIME,
            DOS_DATE,
            crc,
            compressed_size,
            uncompressed_size,
            len(raw),
            0,
        )
        + raw
    )
    central = (
        struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50,
            3 << 8 | 20,
            20,
            0,
            8,
            DOS_TIME,
            DOS_DATE,
            crc,
            compressed_size,
            uncompressed_size,
            len(raw),
            0,
            0,
            0,
            0,
            0o100644 << 16,
            0,
        )
        + raw
    )
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local) + compressed_size, 0)
    return local, central + end
