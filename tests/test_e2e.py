"""End-to-end: run the CLI, then walk its output with the real command-line tools."""

import subprocess
import sys
from pathlib import Path

import pytest

from ouroboros_archive_generator.methods import METHODS
from tests.extractors import walk


def _cli(tmp_path: Path, *args: str) -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    out = tmp_path / "out"
    argv = [sys.executable, "-m", "ouroboros_archive_generator", *args, str(out)]
    proc = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stderr == ""
    return out, proc.stdout


def test_default_run_uses_every_method_and_survives_the_full_cycle(tmp_path: Path) -> None:
    out, stdout = _cli(tmp_path)
    assert "seed " in stdout
    assert sorted(p.name for p in out.iterdir()) == ["ouroboros.zip"]
    seen = walk(out / "ouroboros.zip")
    assert len(seen) == len(METHODS) + 2  # ouroboros.zip, one file per method, ouroboros.zip again
    assert seen[-1].read_bytes() == (out / "ouroboros.zip").read_bytes()


def test_seed_makes_output_reproducible(tmp_path: Path) -> None:
    a, stdout = _cli(tmp_path / "a", "--seed", "42")
    b, _ = _cli(tmp_path / "b", "--seed", "42")
    assert "seed 42" in stdout
    assert (a / "ouroboros.zip").read_bytes() == (b / "ouroboros.zip").read_bytes()


def test_disable_flags_remove_methods_from_the_chain(tmp_path: Path) -> None:
    out, _ = _cli(tmp_path, "--seed", "9", "--disable-gz", "--disable-7z", "--disable-arc")
    seen = walk(out / "ouroboros.zip")
    suffixes = {p.name.rsplit(".", 1)[-1] for p in seen}
    assert not suffixes & {"gz", "7z", "arc"}
    assert len(seen) == len(METHODS) - 3 + 2


def test_disabling_everything_leaves_a_plain_zip_quine(tmp_path: Path) -> None:
    out, _ = _cli(tmp_path, *[f"--disable-{name}" for name in METHODS])
    seen = walk(out / "ouroboros.zip")
    assert [p.name for p in seen] == ["ouroboros.zip", "ouroboros.zip"]
    assert seen[-1].read_bytes() == (out / "ouroboros.zip").read_bytes()


def test_all_layers_writes_one_file_per_layer(tmp_path: Path) -> None:
    out, _ = _cli(tmp_path, "--seed", "1", "--all-layers")
    assert len(list(out.iterdir())) == len(METHODS) + 1


def test_zip_cannot_be_disabled(tmp_path: Path) -> None:
    argv = [sys.executable, "-m", "ouroboros_archive_generator", "--disable-zip", str(tmp_path / "o")]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode != 0


@pytest.mark.parametrize("name", sorted(METHODS))
def test_every_method_has_a_disable_flag(name: str, tmp_path: Path) -> None:
    argv = [sys.executable, "-m", "ouroboros_archive_generator", "--help"]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=True)
    assert f"--disable-{name}" in proc.stdout


def test_profile_limits_the_chain_to_its_methods(tmp_path: Path) -> None:
    out, stdout = _cli(tmp_path, "--profile", "common", "--seed", "4", "--all-layers")
    exts = {p.name.rsplit(".", 1)[-1] for p in out.iterdir()}
    assert exts == {"zip", "gz", "xz", "tar", "zst", "7z", "rar", "pdf"}
    assert "profile common" in stdout


def test_disable_flags_apply_on_top_of_a_profile(tmp_path: Path) -> None:
    out, _ = _cli(tmp_path, "--profile", "common", "--disable-rar", "--all-layers")
    exts = {p.name.rsplit(".", 1)[-1] for p in out.iterdir()}
    assert exts == {"zip", "gz", "xz", "tar", "zst", "7z", "pdf"}


def test_unknown_profile_is_rejected(tmp_path: Path) -> None:
    argv = [sys.executable, "-m", "ouroboros_archive_generator", "--profile", "bogus", str(tmp_path)]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 2
    assert "invalid choice: 'bogus'" in proc.stderr


def test_help_lists_profiles_with_their_methods() -> None:
    argv = [sys.executable, "-m", "ouroboros_archive_generator", "--help"]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    assert "common: 7z, gz, pdf, rar, tar, xz, zst" in " ".join(proc.stdout.split())
