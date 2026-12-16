"""Hand-assembled DEFLATE streams, including a generalised Russ Cox quine.

Two kinds of "op" are used, both of which start and end on a byte boundary:

* ``L(n)``: a non-final stored block header (always 5 bytes) followed by ``n`` literal bytes.
* ``R(n)``: one or more fixed-Huffman blocks that copy the last ``n`` bytes of output again,
  padded (by splitting the copy and adding empty blocks) to an exact byte size.

``quine(P, S)`` assembles a stream Z that inflates to ``P + Z + S``. The layout follows
https://research.swtch.com/zip, with the repeat ops of the prefix and the middle section
widened so that a prefix longer than one DEFLATE match (258 bytes) still works.
"""

from functools import cache

MAX_DISTANCE = 32768
MAX_STORED = 65535

# RFC 1951 section 3.2.5.
_LEN_BASE = (3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115,
             131, 163, 195, 227, 258)  # fmt: skip
_LEN_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0)
_DIST_BASE = (1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537,
              2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577)  # fmt: skip
_DIST_EXTRA = (0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12,
               13, 13)  # fmt: skip

_EMPTY_BLOCK_BITS = 3 + 7  # block header + end-of-block code
MAX_MATCH = 258


class _BitWriter:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def write(self, value: int, nbits: int) -> None:
        """Write an integer field, least significant bit first."""
        self.bits.extend((value >> i) & 1 for i in range(nbits))

    def write_code(self, code: int, nbits: int) -> None:
        """Write a Huffman code, most significant bit first."""
        self.bits.extend((code >> i) & 1 for i in reversed(range(nbits)))

    def to_bytes(self) -> bytes:
        padded = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(sum(padded[i + j] << j for j in range(8)) for i in range(0, len(padded), 8))


def _fixed_litlen(symbol: int) -> tuple[int, int]:
    """(code, length) of a literal/length symbol in the fixed Huffman code."""
    if symbol < 144:
        return 0x30 + symbol, 8
    if symbol < 256:
        return 0x190 + symbol - 144, 9
    if symbol < 280:
        return symbol - 256, 7
    return 0xC0 + symbol - 280, 8


def _length_symbol(length: int) -> tuple[int, int, int]:
    """(symbol, extra bit count, extra value) for a match length."""
    if length == MAX_MATCH:
        return 285, 0, 0
    i = max(i for i, base in enumerate(_LEN_BASE[:-1]) if base <= length)
    return 257 + i, _LEN_EXTRA[i], length - _LEN_BASE[i]


def _distance_code(distance: int) -> tuple[int, int, int]:
    """(code, extra bit count, extra value) for a match distance."""
    i = max(i for i, base in enumerate(_DIST_BASE) if base <= distance)
    return i, _DIST_EXTRA[i], distance - _DIST_BASE[i]


def _encoded_length_bits(length: int) -> int:
    symbol, extra, _ = _length_symbol(length)
    return _fixed_litlen(symbol)[1] + extra


_LENGTH_BITS = (0, 0, 0) + tuple(_encoded_length_bits(n) for n in range(3, MAX_MATCH + 1))


def _length_bits(length: int) -> int:
    return _LENGTH_BITS[length]


def _distance_bits(distance: int) -> int:
    return 5 + _distance_code(distance)[1]


def stored_op(n: int) -> bytes:
    """Header of a non-final stored block of ``n`` bytes, written from a byte boundary."""
    if not 0 <= n <= MAX_STORED:
        raise ValueError(f"stored block length {n} out of range")
    return b"\x00" + n.to_bytes(2, "little") + (n ^ 0xFFFF).to_bytes(2, "little")


def _remainder_costs(n: int) -> tuple[int, ...]:
    """reach[r]: bitset of the bit costs of copying ``r`` bytes from distance ``n`` as matches < 258."""
    return _remainder_costs_for(_distance_bits(n))


@cache
def _remainder_costs_for(dbits: int) -> tuple[int, ...]:
    """As _remainder_costs, for any distance whose code takes ``dbits`` bits."""
    limit = 2 * MAX_MATCH + 2
    reach = [1] + [0] * limit
    for r in range(3, limit + 1):
        acc = 0
        for length in range(3, min(MAX_MATCH - 1, r) + 1):
            if reach[r - length]:
                acc |= reach[r - length] << (_length_bits(length) + dbits)
        reach[r] = acc
    return tuple(reach)


def _plan_copies(n: int, copy_bits: int) -> list[int] | None:
    """Match lengths summing to ``n`` (distance ``n``) whose encoding is exactly ``copy_bits`` long."""
    reach = _remainder_costs(n)
    full_bits = _length_bits(MAX_MATCH) + _distance_bits(n)
    for full in range(n // MAX_MATCH, -1, -1):
        rest = n - full * MAX_MATCH
        want = copy_bits - full * full_bits
        if rest >= len(reach) or want < 0 or not reach[rest] >> want & 1:
            continue
        lengths = [MAX_MATCH] * full
        dbits = _distance_bits(n)
        while rest:
            for length in range(3, min(MAX_MATCH - 1, rest) + 1):
                cost = _length_bits(length) + dbits
                if want >= cost and reach[rest - length] >> (want - cost) & 1:
                    lengths.append(length)
                    rest -= length
                    want -= cost
                    break
        return lengths
    return None


def repeat_op(n: int, size: int, final: bool = False) -> bytes:
    """Fixed-Huffman blocks, exactly ``size`` bytes long, that repeat the previous ``n`` output bytes.

    A non-final op fills its bytes exactly, so the next op starts on a byte boundary. A final op
    may end with up to seven bits of zero padding.
    """
    if not 3 <= n <= MAX_DISTANCE:
        raise ValueError(f"repeat length {n} out of range")
    encoded = _repeat_or_none(n, size, final)
    if encoded is None:
        raise ValueError(f"cannot encode a repeat of {n} bytes in exactly {size} bytes")
    return encoded


@cache
def _repeat_or_none(n: int, size: int, final: bool) -> bytes | None:
    # A single block can never be shorter than its matches at their cheapest.
    if 8 * size < _EMPTY_BLOCK_BITS + _min_copy_bits(n):
        return None
    slack = range(8) if final else range(1)
    for pad in slack:
        total = 8 * size - pad
        for extra_blocks in range(total // _EMPTY_BLOCK_BITS):
            copy_bits = total - _EMPTY_BLOCK_BITS * (1 + extra_blocks)
            lengths = _plan_copies(n, copy_bits)
            if lengths is not None:
                return _encode_repeat(n, lengths, extra_blocks, final)
    return None


def _min_copy_bits(n: int) -> int:
    """Fewest bits that matches totalling ``n`` bytes from distance ``n`` can take."""
    full, rest = divmod(n, MAX_MATCH)
    bits = full * (_length_bits(MAX_MATCH) + _distance_bits(n))
    if rest:
        bits += min(_LENGTH_BITS[3:]) + _distance_bits(n)
    return bits


def _encode_repeat(n: int, lengths: list[int], extra_blocks: int, final: bool) -> bytes:
    w = _BitWriter()
    blocks = 1 + extra_blocks
    for b in range(blocks):
        w.write(int(final and b == blocks - 1), 1)
        w.write(1, 2)  # BTYPE 01: fixed Huffman
        if b == 0:
            dcode, dextra, dvalue = _distance_code(n)
            for length in lengths:
                symbol, extra, value = _length_symbol(length)
                w.write_code(*_fixed_litlen(symbol))
                w.write(value, extra)
                w.write_code(dcode, 5)
                w.write(dvalue, dextra)
        w.write_code(*_fixed_litlen(256))
    return w.to_bytes()


def quine(prefix: bytes, suffix: bytes) -> bytes:
    """A raw DEFLATE stream Z that inflates to ``prefix + Z + suffix``.

    With ``k`` empty stored blocks as padding, the layout closes when the middle repeat is
    ``R(10k)`` in ``5k - 5`` bytes and the prefix repeat is ``R(len(prefix) + 5)`` in
    ``10k - 15`` bytes. The smallest ``k`` for which both repeats can be encoded is used.
    """
    k, rp, rm = _prefix_ops(len(prefix))
    return _assemble(prefix, suffix, k, rp, rm)


@cache
def _prefix_ops(prefix_len: int) -> tuple[int, bytes, bytes]:
    for k in range(2, 256):
        try:
            rp = repeat_op(prefix_len + 5, 10 * k - 15)
            rm = repeat_op(10 * k, 5 * k - 5)
        except ValueError:
            continue
        return k, rp, rm
    raise ValueError(f"no quine layout fits a prefix of {prefix_len} bytes")


def _assemble(prefix: bytes, suffix: bytes, k: int, rp: bytes, rm: bytes) -> bytes:
    lit = stored_op
    lp = lit(len(prefix) + 5)
    lm = lit(10 * k)
    l0 = lit(0)
    rs = _suffix_repeat(len(suffix))
    ls = lit(len(rs) + len(suffix))

    ops = [
        lp, prefix, lp,                 # out: P Lp
        rp,                             # out: P Lp
        lit(len(rp)), rp,               # out: Rp
        lit(5), lit(len(rp)),           # out: L|Rp|
        lm, rp, lit(5), lit(len(rp)), lm,  # out: Rp L5 L|Rp| Lm
        rm,                             # out: Rp L5 L|Rp| Lm
        lm, rm, lm, rm, lm,             # out: Rm Lm Rm Lm
        rm,                             # out: Rm Lm Rm Lm
        lm, rm, *[l0] * k, ls,  # out: Rm L0... Ls
        rm,                             # out: Rm L0... Ls
        *[l0] * k,           # out: nothing
        ls, rs, suffix,                 # out: Rs S
        rs,                             # out: Rs S
    ]  # fmt: skip
    return b"".join(ops)


@cache
def _suffix_repeat(suffix_len: int) -> bytes:
    """The final op: repeats itself plus the suffix, so its count includes its own size."""
    for size in range(_greedy_repeat_size(3 + suffix_len), 4096):
        n = size + suffix_len
        if n > MAX_DISTANCE:
            break
        try:
            return repeat_op(n, size, final=True)
        except ValueError:
            continue
    raise ValueError(f"suffix of {suffix_len} bytes is too long to repeat")


def _greedy_repeat_size(n: int) -> int:
    """A lower bound on the bytes of a single-block repeat of ``n`` bytes: full matches first."""
    full, rest = divmod(n, MAX_MATCH)
    bits = _EMPTY_BLOCK_BITS + full * (_length_bits(MAX_MATCH) + _distance_bits(n))
    if rest:
        bits += _length_bits(max(rest, 3)) + _distance_bits(n)
    return max(1, bits // 8)
