"""Integration: build cycles in-process, then walk them with the real extractors."""

import io
import struct
import zipfile
from pathlib import Path

import pytest

from ouroboros_archive_generator.cycle import build
from ouroboros_archive_generator.formats import DOS_DATE, DOS_TIME
from ouroboros_archive_generator.methods import CANONICAL_ORDER, chain_names, choose_order
from tests.extractors import walk

ORDERS = [
    pytest.param((), id="zip-only"),
    pytest.param(("gz",), id="gz"),
    pytest.param(("gz", "7z", "xz", "tar"), id="original-four"),
    pytest.param(("cpio", "tar", "deb"), id="aligned-layers-inside-a-host"),
    pytest.param(CANONICAL_ORDER, id="canonical"),
    *[pytest.param(choose_order(seed=s), id=f"seed{s}") for s in (1, 2, 3)],
]


@pytest.mark.parametrize("order", ORDERS)
def test_cycle_walks_back_to_identical_zip(order: tuple[str, ...], tmp_path: Path) -> None:
    cycle = build(order)
    assert [name for name, _ in cycle.files] == chain_names(order)

    start = tmp_path / "start" / "ouroboros.zip"
    start.parent.mkdir()
    start.write_bytes(cycle.zip)
    seen = walk(start)

    assert [p.name for p in seen] == [*chain_names(order), "ouroboros.zip"]
    for path, (_, data) in zip(seen, cycle.files, strict=False):
        assert path.read_bytes() == data
    assert seen[-1].read_bytes() == cycle.zip


@pytest.mark.parametrize("order", ORDERS[:3])
def test_zip_validates_with_stdlib(order: tuple[str, ...]) -> None:
    cycle = build(order)
    with zipfile.ZipFile(io.BytesIO(cycle.zip)) as zf:
        assert zf.testzip() is None
        assert zf.namelist() == [chain_names(order)[1] if order else "ouroboros.zip"]


def test_build_is_deterministic() -> None:
    order = choose_order(seed=5)
    assert build(order) == build(order)


def test_build_rejects_unknown_method() -> None:
    with pytest.raises(ValueError):
        build(("gz", "bz2"))


# These orders put a CAB layer around more than 32 KiB, so a block boundary would fall inside
# the copy of ouroboros.zip unless the writer steers around it.
@pytest.mark.parametrize("seed", [4, 6, 7])
def test_builds_when_a_block_boundary_would_cut_the_zip(seed: int) -> None:
    cycle = build(choose_order(seed=seed))
    assert len(cycle.files) == len(choose_order(seed=seed)) + 1


# CRC-16/ARC's polynomial has x + 1 as a factor, so the parity of ARC's CRC is the parity of the
# data it covers. Every byte at or inside the arc layer shows up there twice (itself, and as a
# literal in the quine), so in some orders nothing the solver controls can change that parity,
# and it comes out wrong. These two orders need ARC's timestamp to take up the bit.
@pytest.mark.parametrize(
    "order",
    [
        ("lz4", "tar", "ext2", "gz", "arj", "erofs", "br", "lzo", "squashfs", "zoo", "arc", "ar", "lha",
         "lzfse", "zst", "deb", "xz", "fat", "cpio", "rar", "cab", "t64", "7z", "pdf"),
        ("cab", "fat", "zst", "cpio", "squashfs", "lha", "lzfse", "zoo", "lzo", "ar", "erofs", "rar", "t64",
         "arj", "gz", "lz4", "xz", "br", "tar", "deb", "pdf", "arc", "7z", "ext2"),
    ],
)  # fmt: skip
def test_builds_when_arc_crc_parity_is_fixed(order: tuple[str, ...]) -> None:
    cycle = build(order)
    assert len(cycle.files) == len(order) + 1
    arc = dict(cycle.files)["ouroboros.arc"]
    assert arc[21:23] == struct.pack("<H", DOS_TIME + 1)  # two seconds past midnight


def test_every_method_together_fits_in_one_cab_block() -> None:
    # CAB stores at most 32 KiB in a data block, and ouroboros.zip can't be split across two
    assert len(build(CANONICAL_ORDER).zip) < 32768


def test_arc_timestamp_stays_at_midnight_when_parity_allows() -> None:
    arc = dict(build(["gz", "arc", "7z"]).files)["ouroboros.arc"]
    assert arc[19:23] == struct.pack("<HH", DOS_DATE, DOS_TIME)
