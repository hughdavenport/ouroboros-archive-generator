"""Checksums the container formats need beyond zlib's CRC-32 and Adler-32."""

import array
import sys

_MASK = 0xFFFFFFFF


def _crc16_table() -> tuple[int, ...]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return tuple(table)


_CRC16_TABLE = _crc16_table()


def _crc16_bytewise(data: bytes, crc: int = 0) -> int:
    for byte in data:
        crc = (crc >> 8) ^ _CRC16_TABLE[(crc ^ byte) & 0xFF]
    return crc


# The register is 16 bits wide, so two input bytes replace it entirely: one lookup per pair.
_CRC16_PAIRS = tuple(_crc16_bytewise(word.to_bytes(2, "little")) for word in range(1 << 16))


def crc16_arc(data: bytes) -> int:
    """CRC-16/ARC (reflected polynomial 0x8005, initial value 0), as used by ARC, LHA and ZOO."""
    crc = 0
    even = len(data) & ~1
    words = array.array("H", data[:even])
    if sys.byteorder == "big":
        words.byteswap()  # pairs are little-endian: first byte in the low half
    table = _CRC16_PAIRS
    for word in words:
        crc = table[crc ^ word]
    return _crc16_bytewise(data[even:], crc)


_P1, _P2, _P3, _P4, _P5 = 2654435761, 2246822519, 3266489917, 668265263, 374761393


def _rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (32 - r))) & _MASK


def xxh32(data: bytes, seed: int = 0) -> int:
    """XXH32, which the LZ4 frame format uses for its header checksum."""
    n, i = len(data), 0

    def word(at: int) -> int:
        return int.from_bytes(data[at : at + 4], "little")

    if n >= 16:
        lanes = [(seed + _P1 + _P2) & _MASK, (seed + _P2) & _MASK, seed, (seed - _P1) & _MASK]
        while i + 16 <= n:
            for lane in range(4):
                lanes[lane] = _rotl((lanes[lane] + word(i) * _P2) & _MASK, 13) * _P1 & _MASK
                i += 4
        h = _rotl(lanes[0], 1) + _rotl(lanes[1], 7) + _rotl(lanes[2], 12) + _rotl(lanes[3], 18)
    else:
        h = seed + _P5
    h = (h + n) & _MASK
    while i + 4 <= n:
        h = _rotl((h + word(i) * _P3) & _MASK, 17) * _P4 & _MASK
        i += 4
    while i < n:
        h = _rotl((h + data[i] * _P5) & _MASK, 11) * _P1 & _MASK
        i += 1
    h ^= h >> 15
    h = h * _P2 & _MASK
    h ^= h >> 13
    h = h * _P3 & _MASK
    return h ^ (h >> 16)
