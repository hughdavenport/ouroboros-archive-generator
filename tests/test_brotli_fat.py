"""Brotli streams of uncompressed meta-blocks, and FAT12 disk images, checked against real tools."""

import subprocess
from pathlib import Path

import pytest

from ouroboros_archive_generator.methods import METHODS, PROFILES
from ouroboros_archive_generator.retro import fat_image
from ouroboros_archive_generator.streams import brotli_stored


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=30, check=False)


def test_both_are_methods() -> None:
    assert METHODS["br"].file_name("ouroboros.tar") == "ouroboros.tar.br"
    assert METHODS["fat"].file_name("ouroboros.tar") == "ouroboros.img"
    assert "fat" in PROFILES["retro"]
    assert "br" in PROFILES["unix"]


# 65536 is the most one 4-nibble meta-block holds; 65537 needs a second one.
@pytest.mark.parametrize("size", [0, 1, 4096, 65536, 65537, 200_000])
def test_brotli_round_trips_and_stores_data_verbatim(size: int, tmp_path: Path) -> None:
    data = bytes((i * 7 + 3) % 256 for i in range(size))
    blob = brotli_stored(data)
    if size:
        assert data[: min(size, 65536)] in blob
    (tmp_path / "x.br").write_bytes(blob)
    proc = _run(["brotli", "-d", "x.br"], tmp_path)
    assert proc.returncode == 0 and proc.stderr == "", proc.stderr
    assert (tmp_path / "x").read_bytes() == data


def test_brotli_overhead_is_a_few_bytes_per_meta_block() -> None:
    assert len(brotli_stored(bytes(1000))) == 1000 + 3 + 1


@pytest.mark.parametrize("name", ["ouroboros.in", "ouroboros.a.zst.gz.lzo.xz.lz4"])
@pytest.mark.parametrize("size", [0, 1, 511, 512, 513, 23040])
def test_fat_image_round_trips_through_mtools(name: str, size: int, tmp_path: Path) -> None:
    data = bytes((i * 13 + 5) % 256 for i in range(size))
    image = fat_image(name, data)
    assert len(image) % 512 == 0
    if size >= 64:  # long enough not to turn up anywhere else in the image
        assert image.count(data) == 1
    (tmp_path / "ouroboros.img").write_bytes(image)
    listing = _run(["mdir", "-i", "ouroboros.img", "::"], tmp_path)
    assert listing.returncode == 0 and listing.stderr == "", listing.stderr
    assert name in listing.stdout
    out = tmp_path / "out"
    out.mkdir()
    proc = _run(["mcopy", "-i", "../ouroboros.img", "::*", "."], out)
    assert proc.returncode == 0 and proc.stderr == "", proc.stderr
    assert [p.name for p in out.iterdir()] == [name]
    assert (out / name).read_bytes() == data


def test_fat_image_also_reads_with_7z(tmp_path: Path) -> None:
    data = b"seven-zip reads FAT too" * 100
    (tmp_path / "ouroboros.img").write_bytes(fat_image("ouroboros.tar.br", data))
    proc = _run(["7z", "x", "ouroboros.img"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "WARNING" not in proc.stdout.upper()
    assert (tmp_path / "ouroboros.tar.br").read_bytes() == data


def test_fat_image_passes_fsck(tmp_path: Path) -> None:
    (tmp_path / "ouroboros.img").write_bytes(fat_image("ouroboros.cpio.zst", b"z" * 5000))
    proc = _run(["fsck.fat", "-n", "ouroboros.img"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
