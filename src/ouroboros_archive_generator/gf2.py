"""Linear algebra over GF(2), with bit vectors held in Python ints."""

from collections.abc import Callable


def solve_affine_fixed_point(f: Callable[[int], int], nbits: int, free_bits: int = 0) -> int:
    """Find ``x`` with ``f(x) == x``, where ``f`` is affine over GF(2) on ``nbits``-bit vectors.

    CRC-32 is affine in its input, so a file that contains its own checksum (directly or through
    verbatim containers) defines such an ``f`` over the checksum fields. ``f`` is probed at zero and
    at each unit vector, then ``(M + I) x = f(0)`` is solved by Gaussian elimination.

    With ``free_bits``, ``f`` also reads that many bits above the ``nbits`` it returns: bytes the
    checksums cover but that need not equal anything. The result packs them in the same place, and
    only its low ``nbits`` must come back from ``f``.

    Raises ``ValueError`` if no fixed point exists.
    """
    offset = f(0)
    # basis maps a pivot bit to (reduced vector, the set of unknowns it combines).
    basis: dict[int, tuple[int, int]] = {}
    for i in range(nbits + free_bits):
        vec, combo = f(1 << i) ^ offset ^ (1 << i if i < nbits else 0), 1 << i
        while vec:
            pivot = vec.bit_length() - 1
            if pivot not in basis:
                basis[pivot] = (vec, combo)
                break
            bvec, bcombo = basis[pivot]
            vec, combo = vec ^ bvec, combo ^ bcombo

    target, x = offset, 0
    while target:
        pivot = target.bit_length() - 1
        if pivot not in basis:
            raise ValueError("affine map has no fixed point")
        bvec, bcombo = basis[pivot]
        target, x = target ^ bvec, x ^ bcombo
    return x
