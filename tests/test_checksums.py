from ouroboros_archive_generator.checksums import crc16_arc, xxh32


def test_crc16_arc_check_value() -> None:
    assert crc16_arc(b"123456789") == 0xBB3D
    assert crc16_arc(b"") == 0


def test_crc16_arc_is_affine_over_gf2() -> None:
    a, b, c = b"\x01\x02\x03\x04", b"\xf0\x0f\xaa\x55", b"\x9c\x00\x13\x37"
    xor = bytes(x ^ y ^ z for x, y, z in zip(a, b, c, strict=True))
    assert crc16_arc(xor) == crc16_arc(a) ^ crc16_arc(b) ^ crc16_arc(c)


def test_xxh32_reference_values() -> None:
    assert xxh32(b"") == 0x02CC5D05
    assert xxh32(b"abc") == 0x32D153FF
    assert xxh32(b"Nobody inspects the spammish repetition") == 0xE2293B2F
