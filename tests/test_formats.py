import gzip
import io
import lzma
import subprocess
import tarfile
import zipfile
import zlib
from pathlib import Path

import pytest

from ouroboros_archive_generator.formats import gzip_stored, sevenzip_copy, tar_wrap, xz_stored, zip_parts

PAYLOAD = bytes(range(256)) * 40 + b"tail"


def test_tar_wrap_holds_single_named_member() -> None:
    blob = tar_wrap("ouroboros.zip", PAYLOAD)
    assert len(blob) % 512 == 0
    with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
        members = tf.getmembers()
        assert [m.name for m in members] == ["ouroboros.zip"]
        f = tf.extractfile(members[0])
        assert f is not None
        assert f.read() == PAYLOAD


def test_tar_wrap_embeds_payload_verbatim_after_header() -> None:
    assert tar_wrap("x", PAYLOAD)[512 : 512 + len(PAYLOAD)] == PAYLOAD


def test_xz_stored_round_trips_with_no_check() -> None:
    blob = xz_stored(PAYLOAD)
    assert lzma.decompress(blob, format=lzma.FORMAT_XZ) == PAYLOAD
    assert PAYLOAD in blob


def test_xz_stored_handles_multiple_chunks() -> None:
    big = bytes(range(256)) * 600  # > 64 KiB forces several LZMA2 chunks
    assert lzma.decompress(xz_stored(big)) == big


def test_gzip_stored_round_trips() -> None:
    blob = gzip_stored(PAYLOAD, zlib.crc32(PAYLOAD))
    assert gzip.decompress(blob) == PAYLOAD
    assert PAYLOAD in blob


def test_sevenzip_copy_embeds_payload_after_signature_header() -> None:
    blob = sevenzip_copy("ouroboros.tar.xz", PAYLOAD)
    assert blob[:6] == b"7z\xbc\xaf\x27\x1c"
    assert blob[32 : 32 + len(PAYLOAD)] == PAYLOAD


def test_sevenzip_copy_extracts_with_7z_cli(tmp_path: Path) -> None:
    (tmp_path / "a.7z").write_bytes(sevenzip_copy("ouroboros.tar.xz", PAYLOAD))
    for args in (["7z", "t", "a.7z"], ["7z", "x", "a.7z"]):
        proc = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "Warnings" not in proc.stdout
    assert (tmp_path / "ouroboros.tar.xz").read_bytes() == PAYLOAD


def test_zip_parts_wrap_deflate_member() -> None:
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = comp.compress(PAYLOAD) + comp.flush()
    local, central = zip_parts("ouroboros.tar.gz", zlib.crc32(PAYLOAD), len(data), len(PAYLOAD))
    blob = local + data + central
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        assert zf.namelist() == ["ouroboros.tar.gz"]
        assert zf.read("ouroboros.tar.gz") == PAYLOAD
        assert zf.testzip() is None


@pytest.mark.parametrize("padding", [6, 7, 517])
def test_gzip_stored_padding_grows_header_and_still_decompresses(padding: int, tmp_path: Path) -> None:
    plain = gzip_stored(PAYLOAD, zlib.crc32(PAYLOAD))
    padded = gzip_stored(PAYLOAD, zlib.crc32(PAYLOAD), padding=padding)
    assert len(padded) == len(plain) + padding
    assert gzip.decompress(padded) == PAYLOAD
    (tmp_path / "p.gz").write_bytes(padded)
    proc = subprocess.run(["gzip", "-t", "p.gz"], cwd=tmp_path, capture_output=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("padding", [1, 5])
def test_gzip_stored_rejects_padding_too_small_for_a_field(padding: int) -> None:
    with pytest.raises(ValueError):
        gzip_stored(PAYLOAD, 0, padding=padding)
