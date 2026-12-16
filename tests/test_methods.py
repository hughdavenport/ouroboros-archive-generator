"""Every layer method, checked against its real extractor."""

from pathlib import Path

import pytest

from ouroboros_archive_generator.formats import MTIME
from ouroboros_archive_generator.methods import METHODS
from tests.extractors import EXTRACTORS, extract

PAYLOAD = (bytes(range(256)) * 13)[:3001]
INNER = "ouroboros.in"  # 12 characters, as long as ARC allows, and no method's output name
HOSTS = sorted(name for name, m in METHODS.items() if m.min_padding is not None)


def _write(name: str, padding: int = 0, payload: bytes = PAYLOAD) -> bytes:
    m = METHODS[name]
    return m.write(INNER, payload, m.checksums(payload), padding)


def _extract_blob(name: str, blob: bytes, tmp_path: Path) -> Path:
    path = tmp_path / METHODS[name].file_name(INNER)
    path.write_bytes(blob)
    return extract(name, path)


def test_every_method_has_an_extractor() -> None:
    assert set(METHODS) <= set(EXTRACTORS)


@pytest.mark.parametrize("name", sorted(METHODS))
def test_round_trips_through_real_extractor(name: str, tmp_path: Path) -> None:
    out = _extract_blob(name, _write(name), tmp_path)
    assert out.name == INNER
    assert out.read_bytes() == PAYLOAD


@pytest.mark.parametrize("name", sorted(METHODS))
def test_payload_is_stored_verbatim_once(name: str) -> None:
    # A method that can't hold ouroboros.zip keeps the payload's first two bytes elsewhere.
    stored = PAYLOAD if METHODS[name].holds_zip else PAYLOAD[2:]
    assert _write(name).count(stored) == 1


def test_deb_adds_little_around_its_payload() -> None:
    # ouroboros.zip carries a copy of every layer's headers, and CAB can't hold a zip over 32 KiB
    assert len(_write("deb")) - len(PAYLOAD) < 4096


@pytest.mark.parametrize("name", sorted(METHODS))
def test_checksum_fields_match_declared_widths(name: str) -> None:
    m = METHODS[name]
    values = m.checksums(PAYLOAD)
    assert len(values) == len(m.checksum_bits)
    assert all(0 <= v < 1 << bits for v, bits in zip(values, m.checksum_bits, strict=True))


@pytest.mark.parametrize("name", HOSTS)
@pytest.mark.parametrize("extra", [0, 1, 517])
def test_padding_grows_file_exactly_and_still_extracts(name: str, extra: int, tmp_path: Path) -> None:
    padding = METHODS[name].min_padding or 0
    padding += extra
    padded = _write(name, padding)
    assert len(padded) == len(_write(name)) + padding
    assert padded.count(PAYLOAD) == 1
    assert _extract_blob(name, padded, tmp_path).read_bytes() == PAYLOAD


@pytest.mark.parametrize("name", [n for n in HOSTS if (METHODS[n].min_padding or 0) > 1])
def test_padding_below_minimum_is_rejected(name: str) -> None:
    with pytest.raises(ValueError):
        _write(name, (METHODS[name].min_padding or 0) - 1)


@pytest.mark.parametrize("name", sorted(n for n, m in METHODS.items() if m.min_padding is None))
def test_non_hosts_reject_padding(name: str) -> None:
    with pytest.raises(ValueError):
        _write(name, 8)


@pytest.mark.parametrize("name", sorted(n for n, m in METHODS.items() if m.max_member_name))
def test_member_name_limit_is_enforced(name: str) -> None:
    m = METHODS[name]
    limit = m.max_member_name or 0
    with pytest.raises(ValueError):
        m.write("x" * (limit + 1), PAYLOAD, m.checksums(PAYLOAD), 0)


def test_ar_handles_member_names_longer_than_fifteen_characters(tmp_path: Path) -> None:
    m = METHODS["ar"]
    inner = "ouroboros.deb.lzo.lz4.zst"
    path = tmp_path / m.file_name(inner)
    path.write_bytes(m.write(inner, PAYLOAD, m.checksums(PAYLOAD), 0))
    out = extract("ar", path)
    assert out.name == inner
    assert out.read_bytes() == PAYLOAD


@pytest.mark.parametrize("name", sorted(METHODS))
def test_empty_and_large_payloads(name: str, tmp_path: Path) -> None:
    smallest = b"x" if METHODS[name].holds_zip else b"xy"  # a C64 file starts with its load address
    for i, payload in enumerate((smallest, bytes(range(256)) * 90)):
        d = tmp_path / str(i)
        d.mkdir()
        assert _extract_blob(name, _write(name, payload=payload), d).read_bytes() == payload


def test_zoo_stores_long_member_names(tmp_path: Path) -> None:
    m = METHODS["zoo"]
    member = "ouroboros.cpio.zst.gz"
    path = tmp_path / m.file_name(member)
    path.write_bytes(m.write(member, PAYLOAD, m.checksums(PAYLOAD), 0))
    out = extract("zoo", path)
    assert out.name == member
    assert out.read_bytes() == PAYLOAD


def test_arj_timestamp_is_the_fixed_mtime(tmp_path: Path) -> None:
    m = METHODS["arj"]
    path = tmp_path / m.file_name(INNER)
    path.write_bytes(m.write(INNER, PAYLOAD, m.checksums(PAYLOAD), 0))
    out = extract("arj", path)
    assert int(out.stat().st_mtime) == MTIME


# Each span crosses a block boundary of some format: CAB at 32768, gzip/xz/brotli at 64 KiB, zstd at
# 128 KiB. Writers must not split the span, because in a cycle it is the copy of ouroboros.zip.
_BIG = bytes((i * 31 + 7) % 251 for i in range(140_000))


@pytest.mark.parametrize("span", [(30_000, 40_000), (60_000, 70_000), (125_000, 135_000)])
@pytest.mark.parametrize("name", sorted(set(METHODS) - {"t64"}))  # a T64 file holds at most 64 KiB
def test_kept_span_is_never_split_by_a_block_boundary(name: str, span: tuple[int, int]) -> None:
    m = METHODS[name]
    blob = m.write(INNER, _BIG, m.checksums(_BIG), 0, keep=span)
    start, end = span
    assert _BIG[start:end] in blob
