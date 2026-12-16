"""Profiles: named sets of methods, such as the formats most people meet day to day."""

from pathlib import Path

import pytest

from ouroboros_archive_generator.cycle import build
from ouroboros_archive_generator.methods import METHODS, PADDING_HOSTS, PROFILES, choose_order
from tests.extractors import walk


def test_all_is_every_method() -> None:
    assert sorted(PROFILES["all"]) == sorted(METHODS)


def test_profiles_hold_only_known_methods() -> None:
    for name, methods in PROFILES.items():
        assert set(methods) <= set(METHODS), name


def test_common_is_what_most_people_meet() -> None:
    assert sorted(PROFILES["common"]) == ["7z", "gz", "pdf", "rar", "tar", "xz", "zst"]


@pytest.mark.parametrize("profile", sorted(PROFILES))
@pytest.mark.parametrize("seed", [None, 1])
def test_every_profile_walks_back_to_an_identical_zip(profile: str, seed: int | None, tmp_path: Path) -> None:
    order = choose_order(PROFILES[profile], seed=seed)
    assert sorted(order) == sorted(PROFILES[profile])
    cycle = build(order)
    start = tmp_path / "start" / "ouroboros.zip"
    start.parent.mkdir()
    start.write_bytes(cycle.zip)
    seen = walk(start)
    assert [p.name for p in seen] == [name for name, _ in cycle.files] + ["ouroboros.zip"]
    assert seen[-1].read_bytes() == cycle.zip


@pytest.mark.parametrize("profile", sorted(PROFILES))
@pytest.mark.parametrize("seed", [None, 1, 2])
def test_order_starts_with_a_padding_host(profile: str, seed: int | None) -> None:
    assert choose_order(PROFILES[profile], seed=seed)[0] in PADDING_HOSTS
