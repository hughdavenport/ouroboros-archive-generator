"""Single-stream compressors that can carry their input uncompressed: zstd, lz4 and lzop."""

import struct
import zlib

from ouroboros_archive_generator.checksums import xxh32
from ouroboros_archive_generator.formats import MTIME, check_padding

SKIPPABLE_MIN_PADDING = 8  # magic + frame size, no data
_SKIPPABLE_MAGIC = 0x184D2A50  # shared by zstd and lz4: readers jump over these frames


def _skippable_frame(padding: int) -> bytes:
    check_padding(padding, SKIPPABLE_MIN_PADDING, 0xFFFFFFFF)
    if not padding:
        return b""
    return struct.pack("<II", _SKIPPABLE_MAGIC, padding - 8) + bytes(padding - 8)


_ZSTD_MAX_BLOCK = 128 * 1024


def zstd_raw(data: bytes, padding: int = 0) -> bytes:
    """A zstd frame of raw (uncompressed) blocks, no content checksum.

    The frame is single-segment with a 4-byte content size, so it needs no window descriptor.
    ``padding`` adds a skippable frame of that many bytes in front.
    """
    header = struct.pack("<IBI", 0xFD2FB528, 0b10_1_00000, len(data))  # FCS 4 bytes, single segment
    blocks = bytearray()
    chunks = [data[i : i + _ZSTD_MAX_BLOCK] for i in range(0, len(data), _ZSTD_MAX_BLOCK)] or [b""]
    for i, chunk in enumerate(chunks):
        last = i == len(chunks) - 1
        block_header = len(chunk) << 3 | 0 << 1 | last  # Block_Type 0: raw
        blocks += block_header.to_bytes(3, "little") + chunk
    return _skippable_frame(padding) + header + bytes(blocks)


_LZ4_BLOCK_MAX = 4 * 1024 * 1024


def lz4_uncompressed(data: bytes, padding: int = 0) -> bytes:
    """An LZ4 frame of uncompressed blocks, with no block or content checksums.

    ``padding`` adds a skippable frame of that many bytes in front.
    """
    descriptor = bytes([0b01_1_0_0_0_0_0, 0b0_111_0000])  # version 1, independent; 4 MiB blocks
    header = struct.pack("<I", 0x184D2204) + descriptor + bytes([xxh32(descriptor) >> 8 & 0xFF])
    blocks = bytearray()
    for i in range(0, len(data), _LZ4_BLOCK_MAX):
        chunk = data[i : i + _LZ4_BLOCK_MAX]
        blocks += struct.pack("<I", len(chunk) | 0x80000000) + chunk  # high bit: stored
    return _skippable_frame(padding) + header + bytes(blocks) + bytes(4)  # EndMark


_LZOP_MAGIC = b"\x89LZO\x00\r\n\x1a\n"
_LZOP_MAX_BLOCK = 256 * 1024


def lzop_stored(name: str, data: bytes) -> bytes:
    """An lzop file whose blocks are all stored (compressed size equals uncompressed size).

    No block checksums are requested, so the only checksum is the Adler-32 of the header.
    """
    raw_name = name.encode("latin-1")
    if len(raw_name) > 255:
        raise ValueError(f"lzop names are at most 255 bytes, not {len(raw_name)}")
    header = struct.pack(
        ">HHHBBIIIIB",
        0x1040,  # version
        0x20A0,  # LZO library version
        0x0940,  # version needed to extract
        1,  # method: LZO1X-1
        3,  # level
        0x03000000,  # flags: Unix, no checksums
        0o100644,  # mode
        MTIME,
        0,  # mtime high
        len(raw_name),
    )
    header += raw_name
    header += struct.pack(">I", zlib.adler32(header))
    blocks = bytearray()
    for i in range(0, len(data), _LZOP_MAX_BLOCK):
        chunk = data[i : i + _LZOP_MAX_BLOCK]
        blocks += struct.pack(">II", len(chunk), len(chunk)) + chunk
    return _LZOP_MAGIC + header + bytes(blocks) + bytes(4)  # end of stream
