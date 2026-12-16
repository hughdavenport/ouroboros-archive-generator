import zlib


def inflate_raw(stream: bytes) -> bytes:
    """Inflate a raw DEFLATE stream, insisting it ends exactly where the input does."""
    d = zlib.decompressobj(-15)
    out = d.decompress(stream) + d.flush()
    assert d.eof, "stream did not reach a final block"
    assert d.unused_data == b"", "trailing bytes after final block"
    return out


FINAL_EMPTY_STORED = b"\x01\x00\x00\xff\xff"
