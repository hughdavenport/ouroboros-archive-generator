"""The layer methods a cycle can pass through, and how a chain of them is named and ordered.

A cycle always starts at ouroboros.zip, whose DEFLATE quine carries everything. Each method after
it wraps the next file. Stream methods (gzip, xz, ...) name their output after their input plus an
extension; archive methods are named ``ouroboros.<ext>`` and hold their input as a named member.
"""

import random
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ouroboros_archive_generator.checksums import crc16_arc
from ouroboros_archive_generator.formats import (
    GZIP_MIN_PADDING,
    SEVENZIP_MIN_PADDING,
    Span,
    gzip_stored,
    sevenzip_copy,
    tar_wrap,
    xz_stored,
)
from ouroboros_archive_generator.pdf import pdf_attachment
from ouroboros_archive_generator.retro import (
    CAB_MIN_PADDING,
    arc_archive,
    arj_archive,
    cab_stored,
    fat_image,
    lha_level2,
    rar5_archive,
    t64_tape,
    zoo_archive,
)
from ouroboros_archive_generator.streams import (
    SKIPPABLE_MIN_PADDING,
    brotli_stored,
    lz4_uncompressed,
    lzfse_raw,
    lzop_stored,
    zstd_raw,
)
from ouroboros_archive_generator.unix import (
    ar_archive,
    cpio_newc,
    deb_package,
    erofs_image,
    ext2_image,
    squashfs_image,
)

BASE_NAME = "ouroboros"
ZIP_NAME = f"{BASE_NAME}.zip"

Fields = tuple[int, ...]
# (member name, payload, checksum fields, padding, range of the payload to keep in one block)
Writer = Callable[[str, bytes, Fields, int, Span | None], bytes]


@dataclass(frozen=True)
class Method:
    name: str
    ext: str
    stream: bool
    writer: Writer
    # Checksums over the payload that the format stores. They are written as given, so the cycle
    # builder can solve for the values that hold once every layer contains every other.
    checksum_bits: tuple[int, ...] = ()
    checksums: Callable[[bytes], Fields] = lambda _payload: ()
    # Smallest number of filler bytes this method can add outside its payload, or None.
    min_padding: int | None = None
    max_member_name: int | None = None
    # Bits the writer takes after the checksum fields, as one more field, that may hold any value.
    # The cycle builder sets them only when the checksums have no solution without them.
    free_bits: int = 0
    # False for a format that doesn't store all of its payload verbatim, so that ouroboros.zip
    # must sit at least one layer further in.
    holds_zip: bool = True

    def file_name(self, inner: str) -> str:
        return f"{inner}.{self.ext}" if self.stream else f"{BASE_NAME}.{self.ext}"

    def write(
        self, member: str, payload: bytes, fields: Fields, padding: int = 0, keep: Span | None = None
    ) -> bytes:
        if padding and self.min_padding is None:
            raise ValueError(f"{self.name} cannot hold padding")
        if self.max_member_name is not None and len(member) > self.max_member_name:
            raise ValueError(f"{self.name} member names are at most {self.max_member_name} characters")
        if self.free_bits and len(fields) == len(self.checksum_bits):
            fields = (*fields, 0)  # free bits left out are zero
        return self.writer(member, payload, fields, padding, keep)


def _crc32(payload: bytes) -> Fields:
    return (zlib.crc32(payload),)


def _crc16(payload: bytes) -> Fields:
    return (crc16_arc(payload),)


_ALL = [
    Method("gz", "gz", True, lambda m, p, f, pad, keep: gzip_stored(p, f[0], pad, name=m, keep=keep),
           (32,), _crc32, GZIP_MIN_PADDING),
    # CRC-16/ARC's parity is the parity of the data it covers, and ARC, unlike LHA and ZOO, has no
    # header CRC over its own field to vary it. One bit of timestamp stands in.
    Method("arc", "arc", False, lambda m, p, f, pad, keep: arc_archive(m, p, f[0], f[1]), (16,), _crc16,
           max_member_name=12, free_bits=1),
    Method("7z", "7z", False, lambda m, p, f, pad, keep: sevenzip_copy(m, p, pad),
           min_padding=SEVENZIP_MIN_PADDING),
    Method("xz", "xz", True, lambda m, p, f, pad, keep: xz_stored(p, keep)),
    Method("tar", "tar", False, lambda m, p, f, pad, keep: tar_wrap(m, p)),
    Method("zst", "zst", True, lambda m, p, f, pad, keep: zstd_raw(p, pad, keep),
           min_padding=SKIPPABLE_MIN_PADDING),
    Method("cpio", "cpio", False, lambda m, p, f, pad, keep: cpio_newc(m, p, pad), min_padding=1),
    Method("lz4", "lz4", True, lambda m, p, f, pad, keep: lz4_uncompressed(p, pad, keep),
           min_padding=SKIPPABLE_MIN_PADDING),
    Method("ar", "a", False, lambda m, p, f, pad, keep: ar_archive([(m, p)])),
    Method("lzo", "lzo", True, lambda m, p, f, pad, keep: lzop_stored(m, p, keep)),
    Method("br", "br", True, lambda m, p, f, pad, keep: brotli_stored(p, keep)),
    Method("lzfse", "lzfse", True, lambda m, p, f, pad, keep: lzfse_raw(p)),
    Method("deb", "deb", False, lambda m, p, f, pad, keep: deb_package(m, p)),
    Method("ext2", "ext2", False, lambda m, p, f, pad, keep: ext2_image(m, p)),
    Method("squashfs", "squashfs", False, lambda m, p, f, pad, keep: squashfs_image(m, p)),
    Method("erofs", "erofs", False, lambda m, p, f, pad, keep: erofs_image(m, p)),
    Method("lha", "lzh", False, lambda m, p, f, pad, keep: lha_level2(m, p, f[0]), (16,), _crc16),
    Method("arj", "arj", False, lambda m, p, f, pad, keep: arj_archive(f"{BASE_NAME}.arj", m, p, f[0]),
           (32,), _crc32),
    Method("rar", "rar", False, lambda m, p, f, pad, keep: rar5_archive(m, p, f[0]), (32,), _crc32),
    Method("pdf", "pdf", False, lambda m, p, f, pad, keep: pdf_attachment(m, p)),
    Method("cab", "cab", False, lambda m, p, f, pad, keep: cab_stored(m, p, pad, keep),
           min_padding=CAB_MIN_PADDING),
    Method("fat", "img", False, lambda m, p, f, pad, keep: fat_image(m, p)),
    # A PRG file's first two bytes are its load address, which T64 keeps in the directory entry.
    Method("t64", "t64", False, lambda m, p, f, pad, keep: t64_tape(m, p), max_member_name=16,
           holds_zip=False),
    Method("zoo", "zoo", False, lambda m, p, f, pad, keep: zoo_archive(m, p, f[0]), (16,), _crc16),
]  # fmt: skip

METHODS: dict[str, Method] = {m.name: m for m in _ALL}
CANONICAL_ORDER: tuple[str, ...] = tuple(m.name for m in _ALL)
PADDING_HOSTS = frozenset(name for name, m in METHODS.items() if m.min_padding is not None)

# Named sets of methods to chain. zip is always in the chain, so it is never listed.
PROFILES: dict[str, frozenset[str]] = {
    "all": frozenset(CANONICAL_ORDER),
    # What most people meet: tarballs, 7-Zip and RAR downloads, and PDFs.
    "common": frozenset({"gz", "xz", "tar", "zst", "7z", "rar", "pdf"}),
    # Linux packaging, distro tooling and filesystem images.
    "unix": frozenset(
        {"gz", "xz", "tar", "zst", "lz4", "lzo", "br", "cpio", "ar", "deb", "ext2", "squashfs", "erofs"}
    ),
    # The BBS and shareware era, the floppy disk and the C64 tape. ar (1971) gives ARC a short
    # enough name to wrap.
    "retro": frozenset({"lha", "arj", "zoo", "arc", "cab", "fat", "ar", "t64"}),
}


def chain_names(order: Iterable[str]) -> list[str]:
    """File names round the cycle: ouroboros.zip, then the file each method in ``order`` produces."""
    names: list[str] = []
    inner = ZIP_NAME
    for name in reversed(tuple(order)):
        inner = METHODS[name].file_name(inner)
        names.append(inner)
    return [ZIP_NAME, *reversed(names)]


def _check_known(names: Iterable[str]) -> None:
    unknown = sorted(set(names) - set(METHODS))
    if unknown:
        raise ValueError(f"unknown method(s): {', '.join(unknown)}; known: {', '.join(CANONICAL_ORDER)}")


def _fits_at(order: tuple[str, ...], name: str) -> bool:
    """Whether the method ``name`` can hold the file it wraps in ``order``."""
    i = order.index(name)
    names = chain_names(order)
    member = names[i + 2] if i + 2 < len(names) else ZIP_NAME
    method = METHODS[name]
    if member == ZIP_NAME and i == len(order) - 1 and not method.holds_zip:
        return False
    return method.max_member_name is None or len(member) <= method.max_member_name


def _fits(order: tuple[str, ...]) -> bool:
    return all(_fits_at(order, name) for name in order)


def _limits(name: str) -> str:
    method = METHODS[name]
    limits = []
    if method.max_member_name is not None:
        limits.append(f"holds names of at most {method.max_member_name} characters")
    if not method.holds_zip:
        limits.append(f"can't hold {ZIP_NAME} itself")
    return f"{name} {' and '.join(limits)}"


def _short_name_wrappers(chosen: set[str]) -> list[str]:
    """Methods whose output has a name short enough to sit inside ARC, which allows 12 characters."""
    limit = METHODS["arc"].max_member_name or 0
    return [n for n in CANONICAL_ORDER if n in chosen and len(METHODS[n].file_name(ZIP_NAME)) <= limit]


def _with_limits_met(order: tuple[str, ...]) -> tuple[str, ...]:
    """``order``, with each method whose limits it breaks moved to the first place that meets them.

    arc, for one, moves straight before the first method whose output name it can hold.
    """
    placed: list[str] = []
    for name in (n for n in order if METHODS[n].max_member_name is not None or not METHODS[n].holds_zip):
        if not _fits_at(order, name):
            rest = tuple(n for n in order if n != name)
            for at in range(len(rest) + 1):
                candidate = (*rest[:at], name, *rest[at:])
                if all(_fits_at(candidate, n) for n in (*placed, name)):
                    order = candidate
                    break
        placed.append(name)
    return order


def _with_host_first(order: tuple[str, ...]) -> tuple[str, ...]:
    """``order``, with the first padding host that keeps every name within its limits moved to the front."""
    if not order or order[0] in PADDING_HOSTS:
        return order
    for host in (name for name in order if name in PADDING_HOSTS):
        candidate = (host, *(name for name in order if name != host))
        if _fits(candidate):
            return candidate
    return order


def choose_order(enabled: Iterable[str] | None = None, seed: int | None = None) -> tuple[str, ...]:
    """The methods to chain, in order. Without a seed, canonical order; with one, a shuffle.

    A shuffled order starts with a method that can hold padding (when one is enabled), which the
    cycle builder needs to close the loop on sizes. Either way, every method can hold the file it
    wraps: arc directly wraps a file with a name of at most 12 characters (ouroboros.7z or
    ouroboros.a), and t64 never holds ouroboros.zip itself.
    """
    chosen = set(CANONICAL_ORDER if enabled is None else enabled)
    _check_known(chosen)
    if "arc" in chosen and not _short_name_wrappers(chosen):
        short = [METHODS[n].file_name(ZIP_NAME) for n in CANONICAL_ORDER if n in ("7z", "ar")]
        raise ValueError(
            f"arc stores member names of at most {METHODS['arc'].max_member_name} characters, so it "
            f"must wrap {' or '.join(short)}: enable 7z or ar, or disable arc"
        )
    order = _with_limits_met(tuple(name for name in CANONICAL_ORDER if name in chosen))
    if not _fits(order):
        raise ValueError(
            f"no order of {', '.join(sorted(chosen))} meets every limit: "
            + "; ".join(_limits(name) for name in order if not _fits_at(order, name))
        )
    if seed is None:
        return _with_host_first(order)
    rng = random.Random(seed)
    want_host = bool(chosen & PADDING_HOSTS)
    shuffled = list(order)
    for _ in range(10_000):
        rng.shuffle(shuffled)
        candidate = tuple(shuffled)
        if (not want_host or candidate[0] in PADDING_HOSTS) and _fits(candidate):
            return candidate
    raise ValueError(f"no ordering of {sorted(chosen)} meets every limit")
