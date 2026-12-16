import random

import pytest

from ouroboros_archive_generator.deflate import quine, repeat_op, stored_op
from tests.helpers import FINAL_EMPTY_STORED, inflate_raw


def test_stored_op_is_five_bytes_and_emits_literal() -> None:
    lit = stored_op(3)
    assert len(lit) == 5
    assert inflate_raw(lit + b"abc" + FINAL_EMPTY_STORED) == b"abc"


@pytest.mark.parametrize(("n", "size"), [(20, 5), (40, 15), (1141, 25), (300, 12), (4000, 51), (60, 25)])
def test_repeat_op_has_exact_size_and_repeats(n: int, size: int) -> None:
    data = bytes(random.Random(n).randrange(256) for _ in range(n))
    rep = repeat_op(n, size)
    assert len(rep) == size
    assert inflate_raw(stored_op(n) + data + rep + FINAL_EMPTY_STORED) == data + data


def test_final_repeat_op_ends_stream() -> None:
    rep = repeat_op(7, 6, final=True)
    assert len(rep) == 6
    assert inflate_raw(stored_op(7) + b"1234567" + rep) == b"1234567" * 2


def test_repeat_op_rejects_unreachable_size() -> None:
    with pytest.raises(ValueError):
        repeat_op(1141, 5)


@pytest.mark.parametrize(("plen", "slen"), [(30, 80), (1136, 4600), (200, 9000), (600, 0), (3000, 3)])
def test_quine_inflates_to_prefix_self_suffix(plen: int, slen: int) -> None:
    rng = random.Random(plen * 7919 + slen)
    prefix = bytes(rng.randrange(256) for _ in range(plen))
    suffix = bytes(rng.randrange(256) for _ in range(slen))
    z = quine(prefix, suffix)
    assert inflate_raw(z) == prefix + z + suffix
