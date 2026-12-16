"""lzfse streams, EROFS images and C64 T64 tapes, checked against real tools."""

import struct
import subprocess
from pathlib import Path

import pytest

from ouroboros_archive_generator.methods import METHODS, PROFILES, chain_names, choose_order
from ouroboros_archive_generator.retro import t64_tape
from ouroboros_archive_generator.streams import lzfse_raw
from ouroboros_archive_generator.unix import erofs_image

NAMES = ["ouroboros.in", "ouroboros.a.zst.gz.lzo.xz.lz4"]
SIZES = [0, 1, 511, 512, 513, 4096, 5000, 200_000]


def _data(size: int) -> bytes:
    return bytes((i * 29 + 11) % 256 for i in range(size))


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, cwd=cwd, capture_output=True, timeout=60, check=False)


def test_all_three_are_methods() -> None:
    assert METHODS["lzfse"].file_name("ouroboros.tar") == "ouroboros.tar.lzfse"
    assert METHODS["erofs"].file_name("ouroboros.tar") == "ouroboros.erofs"
    assert METHODS["t64"].file_name("ouroboros.tar") == "ouroboros.t64"
    assert "erofs" in PROFILES["unix"]
    assert "t64" in PROFILES["retro"]


def test_lzfse_of_nothing_is_just_the_end_marker() -> None:
    # The lzfse command-line tool fails on empty data, compressing or decompressing, so this one
    # is checked against the format alone. A cycle's payloads always hold the zip.
    assert lzfse_raw(b"") == b"bvx$"


@pytest.mark.parametrize("size", [1, 1000, 200_000])
def test_lzfse_raw_block_decodes(size: int, tmp_path: Path) -> None:
    data = _data(size)
    stream = lzfse_raw(data)
    assert stream == b"bvx-" + struct.pack("<I", size) + data + b"bvx$"
    (tmp_path / "x.lzfse").write_bytes(stream)
    proc = _run(["lzfse", "-decode", "-i", "x.lzfse", "-o", "x"], tmp_path)
    assert proc.returncode == 0 and proc.stderr == b"", proc.stderr.decode()
    assert (tmp_path / "x").read_bytes() == data


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("name", NAMES)
def test_erofs_extracts_with_fsck_erofs(name: str, size: int, tmp_path: Path) -> None:
    data = _data(size)
    image = erofs_image(name, data)
    if size >= 64:
        assert image.count(data) == 1
    (tmp_path / "ouroboros.erofs").write_bytes(image)
    proc = _run(["fsck.erofs", "--extract=out", "ouroboros.erofs"], tmp_path)
    assert proc.returncode == 0 and proc.stderr == b"", proc.stdout.decode() + proc.stderr.decode()
    assert [p.name for p in (tmp_path / "out").iterdir()] == [name]
    assert (tmp_path / "out" / name).read_bytes() == data


def test_erofs_puts_little_in_front_of_the_data() -> None:
    data = _data(5000)
    assert erofs_image("ouroboros.in", data).index(data) <= 2048


@pytest.mark.parametrize("size", [2, 3, 1000, 40_000, 65_537])
@pytest.mark.parametrize("name", ["ouroboros.tar", "ouroboros.7z.lz4"])
def test_t64_extracts_with_cbmconvert(name: str, size: int, tmp_path: Path) -> None:
    data = _data(size)
    tape = t64_tape(name, data)
    assert tape[96:] == data[2:]  # after the tape header and one directory entry
    (tmp_path / "ouroboros.t64").write_bytes(tape)
    out = tmp_path / "out"
    out.mkdir()
    proc = _run(["cbmconvert", "-v1", "-t", "../ouroboros.t64"], out)
    assert proc.returncode == 0 and proc.stderr == b"", proc.stderr.decode()
    # cbmconvert names its output after the C64 file type, and puts the load address back
    assert [p.name for p in out.iterdir()] == [f"{name}.prg"]
    assert (out / f"{name}.prg").read_bytes() == data


def test_t64_names_are_petscii() -> None:
    tape = t64_tape("ouroboros.tar", b"\x01\x08rest")
    assert tape[80:96] == b"OUROBOROS.TAR   "


@pytest.mark.parametrize("size", [0, 1, 65_538])
def test_t64_needs_a_load_address_and_a_16_bit_length(size: int) -> None:
    with pytest.raises(ValueError):
        t64_tape("ouroboros.tar", _data(size))


def test_t64_names_are_at_most_16_characters() -> None:
    with pytest.raises(ValueError):
        t64_tape("x" * 17, b"\x01\x08")
    assert METHODS["t64"].max_member_name == 16


@pytest.mark.parametrize("seed", [None, *range(40)])
def test_t64_never_holds_ouroboros_zip_directly(seed: int | None) -> None:
    # its payload's first two bytes go into the directory entry, so a zip held directly would
    # not be stored verbatim
    order = choose_order(seed=seed)
    assert order[-1] != "t64"
    assert chain_names(order)[-1] != "ouroboros.t64"


def test_t64_alone_is_rejected_with_a_reason() -> None:
    for seed in (None, 5):
        with pytest.raises(ValueError, match="t64"):
            choose_order({"t64"}, seed=seed)
