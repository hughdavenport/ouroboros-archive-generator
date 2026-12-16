import random

import pytest

from ouroboros_archive_generator.gf2 import solve_affine_fixed_point


def _apply(cols: list[int], const: int, x: int) -> int:
    y = const
    for i, col in enumerate(cols):
        if x >> i & 1:
            y ^= col
    return y


def _affine_with_planted_fixed_point(nbits: int, seed: int) -> tuple[list[int], int]:
    """A random linear part, with the constant chosen so that a random x0 is a fixed point."""
    rng = random.Random(seed)
    cols = [rng.getrandbits(nbits) for _ in range(nbits)]
    x0 = rng.getrandbits(nbits)
    return cols, _apply(cols, 0, x0) ^ x0


@pytest.mark.parametrize("seed", range(20))
def test_finds_fixed_point_of_affine_map(seed: int) -> None:
    # Random GF(2) matrices are usually singular, so this also covers non-unique solutions.
    cols, const = _affine_with_planted_fixed_point(64, seed)
    x = solve_affine_fixed_point(lambda v: _apply(cols, const, v), 64)
    assert _apply(cols, const, x) == x


def test_raises_when_no_fixed_point_exists() -> None:
    # f(x) = x ^ 1 has no fixed point.
    with pytest.raises(ValueError):
        solve_affine_fixed_point(lambda v: v ^ 1, 8)


def test_free_bits_give_a_fixed_point_where_there_was_none() -> None:
    # f(x, y) = x ^ 1 ^ y on the 8 fixed bits: no fixed point without y, but y = 1 makes every x one.
    def f(packed: int) -> int:
        return (packed & 0xFF) ^ 1 ^ (packed >> 8)

    packed = solve_affine_fixed_point(f, 8, free_bits=8)
    assert f(packed) == packed & 0xFF
    assert packed >> 8 == 1


@pytest.mark.parametrize("seed", range(10))
def test_free_bits_are_ignored_by_a_map_that_already_has_a_fixed_point(seed: int) -> None:
    cols, const = _affine_with_planted_fixed_point(64, seed)
    packed = solve_affine_fixed_point(lambda v: _apply(cols, const, v & (1 << 64) - 1), 64, free_bits=32)
    assert _apply(cols, const, packed & (1 << 64) - 1) == packed & (1 << 64) - 1
