"""Assemble a cycle that starts and ends at ouroboros.zip and passes through any chain of methods.

The zip member is the only compressed layer. Its DEFLATE stream Z is a quine that inflates to
``P + Z + S``, where ``P`` and ``S`` are everything in the zip's member before and after the
zip's own compressed data. Every other layer stores its payload verbatim, so ouroboros.zip appears byte
for byte inside every layer.

Two circular dependencies have to be closed:

* Sizes. Z contains ``S``, which contains padding (tar rounds to 512 bytes, cpio to 4, ar to 2)
  that depends on the size of ouroboros.zip, so the length of Z feeds back into itself. One layer that
  can hold filler bytes (a gzip FEXTRA field, a 7z kDummy record, a skippable zstd/lz4 frame, ...)
  takes up the slack. The search is direct when that layer is the outermost one.
* Checksums. CRC-16 and CRC-32 fields in several layers cover data that contains every field.
  Both CRCs are affine over GF(2), so the fields are found together by solving one linear system.
  Some layers add free bits to that system, which may take any value.
"""

import zlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property

from ouroboros_archive_generator.deflate import quine
from ouroboros_archive_generator.formats import zip_parts
from ouroboros_archive_generator.gf2 import solve_affine_fixed_point
from ouroboros_archive_generator.methods import METHODS, Method, chain_names

_MAX_LAYOUT_ATTEMPTS = 64
# Stands in for ouroboros.zip while measuring the layers around it; its bytes are found, then replaced.
_MARKER_PERIOD = bytes((i * 131 + 7) % 251 for i in range(251))


@dataclass(frozen=True)
class Cycle:
    order: tuple[str, ...]
    files: tuple[tuple[str, bytes], ...]  # (name, contents), starting with ouroboros.zip

    @property
    def zip(self) -> bytes:
        return self.files[0][1]


@dataclass(frozen=True)
class _Layout:
    deflate_len: int
    padding: int


@dataclass(frozen=True)
class _Built:
    cycle: Cycle
    zip_member: bytes  # what ouroboros.zip extracts to
    payloads: tuple[bytes, ...]  # what each layer wraps


class _Chain:
    def __init__(self, order: Sequence[str]) -> None:
        unknown = sorted(set(order) - set(METHODS))
        if unknown:
            raise ValueError(f"unknown method(s): {', '.join(unknown)}")
        self.order = tuple(order)
        self.methods: tuple[Method, ...] = tuple(METHODS[name] for name in self.order)
        self.names = chain_names(self.order)
        self.zip_member_name = self.names[1] if self.order else self.names[0]
        # Layer i holds names[i + 2]; the last layer holds ouroboros.zip.
        self.members = tuple(self.names[i + 2] if i + 2 < len(self.names) else self.names[0]
                             for i in range(len(self.order)))  # fmt: skip
        self.host = next((i for i, m in enumerate(self.methods) if m.min_padding is not None), None)
        self.widths = (32, *(bits for m in self.methods for bits in m.checksum_bits))
        self.nbits = sum(self.widths)
        self.free_bits = sum(m.free_bits for m in self.methods)
        local, central = zip_parts(self.zip_member_name, 0, 0, 0)
        self.local_len, self.central_len = len(local), len(central)

    @cached_property
    def min_padding(self) -> int:
        return 0 if self.host is None else self.methods[self.host].min_padding or 0

    def split_fields(self, packed: int) -> tuple[int, list[tuple[int, ...]]]:
        """Unpack the zip CRC and each layer's fields from one bit vector.

        The checksum fields come first, in ``widths`` order; each layer's free bits follow them all.
        """
        values = []
        for width in self.widths:
            values.append(packed & ((1 << width) - 1))
            packed >>= width
        zip_crc, rest = values[0], values[1:]
        per_layer = []
        for m in self.methods:
            free = packed & ((1 << m.free_bits) - 1)
            packed >>= m.free_bits
            per_layer.append((*rest[: len(m.checksum_bits)], *((free,) if m.free_bits else ())))
            rest = rest[len(m.checksum_bits) :]
        return zip_crc, per_layer

    def pack_fields(self, values: Sequence[int]) -> int:
        packed, shift = 0, 0
        for value, width in zip(values, self.widths, strict=True):
            packed |= value << shift
            shift += width
        return packed

    def wrap(
        self, zip_bytes: bytes, fields: list[tuple[int, ...]], padding: int
    ) -> tuple[list[bytes], list[bytes]]:
        """(file contents per layer, payload per layer), wrapping inside out from ouroboros.zip."""
        data = zip_bytes
        files: list[bytes] = [b""] * len(self.order)
        payloads: list[bytes] = [b""] * len(self.order)
        at = 0  # where the copy of ouroboros.zip sits in ``data``
        for i in reversed(range(len(self.order))):
            payloads[i] = data
            keep = (at, at + len(zip_bytes))  # block boundaries must not cut the zip
            data = self.methods[i].write(
                self.members[i], data, fields[i], padding if i == self.host else 0, keep
            )
            files[i] = data
            at = data.find(zip_bytes)
            if at < 0:
                raise ValueError(f"{self.order[i]} did not store ouroboros.zip verbatim")
        return files, payloads

    def zip_member(self, zip_bytes: bytes, fields: list[tuple[int, ...]], padding: int) -> bytes:
        files, _ = self.wrap(zip_bytes, fields, padding)
        return files[0] if files else zip_bytes

    def assemble(self, layout: _Layout, packed_fields: int) -> _Built:
        zip_crc, fields = self.split_fields(packed_fields)
        zip_len = self.local_len + layout.deflate_len + self.central_len
        marker = (_MARKER_PERIOD * (zip_len // len(_MARKER_PERIOD) + 1))[:zip_len]
        outer = self.zip_member(marker, fields, layout.padding)
        at = outer.find(marker)
        if at < 0 or outer.find(marker, at + 1) >= 0:
            raise ValueError("ouroboros.zip must appear exactly once, verbatim, inside its own member")
        before, after = outer[:at], outer[at + zip_len :]

        local, central = zip_parts(self.zip_member_name, zip_crc, layout.deflate_len, len(outer))
        zip_bytes = local + quine(before + local, central + after) + central
        files, payloads = self.wrap(zip_bytes, fields, layout.padding)
        cycle = Cycle(self.order, tuple(zip(self.names, (zip_bytes, *files), strict=True)))
        return _Built(cycle, files[0] if files else zip_bytes, tuple(payloads))

    def measure(self, deflate_len: int, padding: int) -> int:
        """The length Z actually comes out at when the containers are sized for ``deflate_len``."""
        zip_bytes = self.assemble(_Layout(deflate_len, padding), 0).cycle.zip
        return len(zip_bytes) - self.local_len - self.central_len

    def checksums(self, built: _Built) -> int:
        values = [zlib.crc32(built.zip_member)]
        for m, payload in zip(self.methods, built.payloads, strict=True):
            values.extend(m.checksums(payload))
        return self.pack_fields(values)


def _layouts(chain: _Chain) -> Iterator[_Layout]:
    """Self-consistent layouts, in a deterministic order."""
    minimum = chain.min_padding
    if chain.host == 0:
        # Padding in the outermost layer sits inside no other layer, so it adds to Z nearly one for
        # one: only the quine's own repeat ops can grow by a few bytes as the prefix or suffix
        # grows. Guess the padding from the unpadded length, then correct it a few times.
        z = chain.measure(0, 0)
        for _ in range(_MAX_LAYOUT_ATTEMPTS * 8):
            padding = z - chain.measure(z, 0)
            for _ in range(8):
                if padding < 0:
                    break
                padding = max(padding, minimum) if padding else 0
                got = chain.measure(z, padding)
                if got == z:
                    yield _Layout(z, padding)
                    break
                padding += z - got
            z = max(z + 1, chain.measure(z, 0) + minimum) if padding < 0 else z + 1
        return
    # Otherwise iterate the length to a fixed point, trying paddings from none upward.
    paddings = [0] if chain.host is None else [0, *range(minimum, minimum + 1024)]
    z = 0
    for padding in paddings:
        seen: set[int] = set()
        while z not in seen:
            seen.add(z)
            measured = chain.measure(z, padding)
            if measured == z:
                yield _Layout(z, padding)
                break
            z = measured


def build(order: Sequence[str]) -> Cycle:
    """The cycle ouroboros.zip -> one file per method in ``order`` -> ouroboros.zip, byte for byte."""
    chain = _Chain(order)
    for attempt, layout in enumerate(_layouts(chain)):
        if attempt >= _MAX_LAYOUT_ATTEMPTS:
            break

        def residual(packed: int, layout: _Layout = layout) -> int:
            return chain.checksums(chain.assemble(layout, packed))

        try:
            fields = solve_affine_fixed_point(residual, chain.nbits, chain.free_bits)
        except ValueError:
            continue  # this layout's checksum system is singular; another layout may differ
        built = chain.assemble(layout, fields)
        if chain.checksums(built) != fields & ((1 << chain.nbits) - 1):
            raise AssertionError("checksum fixed point did not hold")
        _verify_quine(chain, built)
        return built.cycle
    hosts = ", ".join(sorted(n for n, m in METHODS.items() if m.min_padding is not None))
    raise ValueError(
        f"no self-consistent cycle for {list(order) or ['zip']}; putting one of {hosts} first usually helps"
    )


def _verify_quine(chain: _Chain, built: _Built) -> None:
    zip_bytes = built.cycle.zip
    deflate = zip_bytes[chain.local_len : len(zip_bytes) - chain.central_len]
    inflate = zlib.decompressobj(-15)
    if inflate.decompress(deflate) != built.zip_member or not inflate.eof:
        raise AssertionError("ouroboros.zip does not inflate to its own member")
