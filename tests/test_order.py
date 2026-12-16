import pytest

from ouroboros_archive_generator.methods import CANONICAL_ORDER, METHODS, chain_names, choose_order


def test_canonical_order_covers_every_method_once() -> None:
    assert sorted(CANONICAL_ORDER) == sorted(METHODS)


def test_no_seed_gives_canonical_order() -> None:
    assert choose_order() == CANONICAL_ORDER


def test_all_methods_enabled_by_default() -> None:
    assert sorted(choose_order(seed=1)) == sorted(METHODS)


def test_same_seed_same_order_and_seeds_differ() -> None:
    assert choose_order(seed=7) == choose_order(seed=7)
    assert len({choose_order(seed=s) for s in range(10)}) > 1


def test_disabled_methods_are_left_out() -> None:
    enabled = set(METHODS) - {"gz", "7z", "rar"}
    for seed in (None, 3):
        order = choose_order(enabled, seed=seed)
        assert sorted(order) == sorted(enabled)


def test_unknown_method_is_rejected() -> None:
    with pytest.raises(ValueError):
        choose_order({"gz", "bz2"})


@pytest.mark.parametrize("seed", range(40))
def test_shuffled_order_starts_with_a_padding_host(seed: int) -> None:
    assert METHODS[choose_order(seed=seed)[0]].min_padding is not None


@pytest.mark.parametrize("seed", [None, *range(40)])
def test_member_names_fit_every_format(seed: int | None) -> None:
    order = choose_order(seed=seed)
    names = chain_names(order)
    for i, name in enumerate(order):
        limit = METHODS[name].max_member_name
        member = names[i + 2] if i + 2 < len(names) else "ouroboros.zip"
        assert limit is None or len(member) <= limit, (name, member)


def test_chain_names_for_canonical_order() -> None:
    assert chain_names(("gz", "7z", "xz", "tar")) == [
        "ouroboros.zip",
        "ouroboros.7z.gz",
        "ouroboros.7z",
        "ouroboros.tar.xz",
        "ouroboros.tar",
    ]


def test_chain_names_with_nothing_but_zip() -> None:
    assert chain_names(()) == ["ouroboros.zip"]


@pytest.mark.parametrize("seed", [None, *range(40)])
def test_arc_directly_wraps_a_short_named_archive(seed: int | None) -> None:
    order = choose_order(seed=seed)
    after_arc = order[order.index("arc") + 1 :][:1]
    assert after_arc in (("7z",), ("ar",))


def test_arc_without_7z_or_ar_is_rejected_with_a_reason() -> None:
    enabled = set(METHODS) - {"7z", "ar"}
    for seed in (None, 5):
        with pytest.raises(ValueError, match="arc"):
            choose_order(enabled, seed=seed)
