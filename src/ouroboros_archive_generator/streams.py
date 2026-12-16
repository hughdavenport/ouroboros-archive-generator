"""Single-stream compressors that can carry their input uncompressed: zstd, lz4, lzop and brotli."""

import struct
import zlib

from ouroboros_archive_generator.checksums import xxh32
from ouroboros_archive_generator.formats import MTIME, Span, check_padding, split_blocks

SKIPPABLE_MIN_PADDING = 8  # magic + frame size, no data
_SKIPPABLE_MAGIC = 0x184D2A50  # shared by zstd and lz4: readers jump over these frames


def _skippable_frame(padding: int) -> bytes:
    check_padding(padding, SKIPPABLE_MIN_PADDING, 0xFFFFFFFF)
    if not padding:
        return b""
    return struct.pack("<II", _SKIPPABLE_MAGIC, padding - 8) + bytes(padding - 8)


_ZSTD_MAX_BLOCK = 128 * 1024


def zstd_raw(data: bytes, padding: int = 0, keep: Span | None = None) -> bytes:
    """A zstd frame of raw (uncompressed) blocks, no content checksum.

    The frame is single-segment with a 4-byte content size, so it needs no window descriptor.
    ``padding`` adds a skippable frame of that many bytes in front.
    """
    header = struct.pack("<IBI", 0xFD2FB528, 0b10_1_00000, len(data))  # FCS 4 bytes, single segment
    blocks = bytearray()
    chunks = split_blocks(data, _ZSTD_MAX_BLOCK, keep) or [b""]
    for i, chunk in enumerate(chunks):
        last = i == len(chunks) - 1
        block_header = len(chunk) << 3 | 0 << 1 | last  # Block_Type 0: raw
        blocks += block_header.to_bytes(3, "little") + chunk
    return _skippable_frame(padding) + header + bytes(blocks)


_LZ4_BLOCK_MAX = 4 * 1024 * 1024


def lz4_uncompressed(data: bytes, padding: int = 0, keep: Span | None = None) -> bytes:
    """An LZ4 frame of uncompressed blocks, with no block or content checksums.

    ``padding`` adds a skippable frame of that many bytes in front.
    """
    descriptor = bytes([0b01_1_0_0_0_0_0, 0b0_111_0000])  # version 1, independent; 4 MiB blocks
    header = struct.pack("<I", 0x184D2204) + descriptor + bytes([xxh32(descriptor) >> 8 & 0xFF])
    blocks = bytearray()
    for chunk in split_blocks(data, _LZ4_BLOCK_MAX, keep):
        blocks += struct.pack("<I", len(chunk) | 0x80000000) + chunk  # high bit: stored
    return _skippable_frame(padding) + header + bytes(blocks) + bytes(4)  # EndMark


_LZOP_MAGIC = b"\x89LZO\x00\r\n\x1a\n"
_LZOP_MAX_BLOCK = 256 * 1024


def lzop_stored(name: str, data: bytes, keep: Span | None = None) -> bytes:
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
    for chunk in split_blocks(data, _LZOP_MAX_BLOCK, keep):
        blocks += struct.pack(">II", len(chunk), len(chunk)) + chunk
    return _LZOP_MAGIC + header + bytes(blocks) + bytes(4)  # end of stream


_BROTLI_MAX_META_BLOCK = 1 << 16  # the most a meta-block with a 4-nibble length holds


def _pack_bits(fields: list[tuple[int, int]]) -> bytes:
    """(value, width) fields packed least significant bit first, zero-padded to a whole byte."""
    acc = width_so_far = 0
    for value, width in fields:
        acc |= value << width_so_far
        width_so_far += width
    return acc.to_bytes((width_so_far + 7) // 8, "little")


def brotli_stored(data: bytes, keep: Span | None = None) -> bytes:
    """A brotli stream of uncompressed meta-blocks, then an empty last one. Brotli has no checksum."""
    out = bytearray()
    lead = [(0, 1)]  # WBITS: a 64 KiB window, which uncompressed meta-blocks never use
    for chunk in split_blocks(data, _BROTLI_MAX_META_BLOCK, keep):
        # ISLAST 0, MNIBBLES 4 (code 0), MLEN - 1 in 16 bits, ISUNCOMPRESSED 1; the data starts on
        # the next byte boundary.
        out += _pack_bits([*lead, (0, 1), (0, 2), (len(chunk) - 1, 16), (1, 1)]) + chunk
        lead = []
    out += _pack_bits([*lead, (1, 1), (1, 1)])  # ISLAST 1, ISLASTEMPTY 1
    return bytes(out)


def lzfse_raw(data: bytes) -> bytes:
    """An lzfse stream holding ``data`` as one raw (uncompressed) block. lzfse has no checksum."""
    if len(data) >= 1 << 32:
        raise ValueError("an lzfse raw block holds less than 4 GiB")
    raw = b"bvx-" + struct.pack("<I", len(data)) + data if data else b""
    return raw + b"bvx$"
