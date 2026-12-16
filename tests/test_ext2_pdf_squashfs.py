"""ext2 images, PDFs with an attached file, and squashfs images, checked against real tools."""

import re
import subprocess
from pathlib import Path

import pytest

from ouroboros_archive_generator.methods import METHODS, PROFILES
from ouroboros_archive_generator.pdf import pdf_attachment
from ouroboros_archive_generator.unix import ext2_image, squashfs_image

NAMES = ["ouroboros.in", "ouroboros.a.zst.gz.lzo.xz.lz4"]
# ext2: 12 direct blocks of 1 KiB, then an indirect block. squashfs: 128 KiB data blocks.
SIZES = [0, 1, 1023, 1024, 12 * 1024, 12 * 1024 + 1, 131_072, 131_073, 200_000]


def _data(size: int) -> bytes:
    return bytes((i * 29 + 11) % 256 for i in range(size))


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, cwd=cwd, capture_output=True, timeout=60, check=False)


def test_all_three_are_methods() -> None:
    assert METHODS["ext2"].file_name("ouroboros.tar") == "ouroboros.ext2"
    assert METHODS["pdf"].file_name("ouroboros.tar") == "ouroboros.pdf"
    assert METHODS["squashfs"].file_name("ouroboros.tar") == "ouroboros.squashfs"
    assert {"ext2", "squashfs"} <= PROFILES["unix"]
    assert "pdf" in PROFILES["common"]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("name", NAMES)
def test_ext2_reads_back_with_debugfs_and_passes_e2fsck(name: str, size: int, tmp_path: Path) -> None:
    data = _data(size)
    image = ext2_image(name, data)
    assert len(image) % 1024 == 0
    if size >= 64:
        assert image.count(data) == 1
    (tmp_path / "ouroboros.ext2").write_bytes(image)
    fsck = _run(["e2fsck", "-fn", "ouroboros.ext2"], tmp_path)
    assert fsck.returncode == 0, fsck.stdout.decode() + fsck.stderr.decode()
    listing = _run(["debugfs", "-R", "ls -l /", "ouroboros.ext2"], tmp_path)
    assert name.encode() in listing.stdout
    cat = _run(["debugfs", "-R", f"cat /{name}", "ouroboros.ext2"], tmp_path)
    assert cat.stdout == data


def test_ext2_reads_with_7z(tmp_path: Path) -> None:
    data = _data(30_000)
    (tmp_path / "ouroboros.ext2").write_bytes(ext2_image("ouroboros.tar.br", data))
    proc = _run(["7z", "x", "ouroboros.ext2"], tmp_path)
    assert proc.returncode == 0, proc.stdout.decode()
    assert (tmp_path / "ouroboros.tar.br").read_bytes() == data


def test_ext2_puts_only_the_first_blocks_before_the_data() -> None:
    data = _data(5000)
    # boot block, superblock and group descriptors: the rest follows the data, outside the
    # 32 KiB of headers that can sit in front of ouroboros.zip
    assert ext2_image("ouroboros.in", data).index(data) == 3 * 1024


@pytest.mark.parametrize("size", [0, 1, 50_000])
@pytest.mark.parametrize("name", [*NAMES, "odd (name) \\ here.zip"])
def test_pdf_attachment_extracts_with_pdfdetach(name: str, size: int, tmp_path: Path) -> None:
    data = _data(size)
    pdf = pdf_attachment(name, data)
    assert pdf.startswith(b"%PDF-")
    if size >= 64:
        assert pdf.count(data) == 1
    (tmp_path / "ouroboros.pdf").write_bytes(pdf)
    info = _run(["pdfinfo", "ouroboros.pdf"], tmp_path)
    assert info.returncode == 0 and info.stderr == b"", info.stderr.decode()
    assert re.search(rb"^Pages:\s+1$", info.stdout, re.MULTILINE)
    listing = _run(["pdfdetach", "-list", "ouroboros.pdf"], tmp_path)
    assert listing.returncode == 0 and listing.stderr == b"", listing.stderr.decode()
    assert f"1: {name}".encode() in listing.stdout
    out = tmp_path / "out"
    out.mkdir()
    save = _run(["pdfdetach", "-saveall", "../ouroboros.pdf"], out)
    assert save.returncode == 0 and save.stderr == b"", save.stderr.decode()
    assert (out / name).read_bytes() == data


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("name", NAMES)
def test_squashfs_extracts_with_unsquashfs(name: str, size: int, tmp_path: Path) -> None:
    data = _data(size)
    image = squashfs_image(name, data)
    if size >= 64:
        assert image.count(data) == 1
    (tmp_path / "ouroboros.squashfs").write_bytes(image)
    proc = _run(["unsquashfs", "-no-progress", "-d", "out", "ouroboros.squashfs"], tmp_path)
    assert proc.returncode == 0 and proc.stderr == b"", proc.stdout.decode() + proc.stderr.decode()
    assert [p.name for p in (tmp_path / "out").iterdir()] == [name]
    assert (tmp_path / "out" / name).read_bytes() == data


def test_squashfs_data_starts_right_after_the_superblock() -> None:
    data = _data(5000)
    assert squashfs_image("ouroboros.in", data).index(data) == 96
