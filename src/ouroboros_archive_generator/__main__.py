"""Write ouroboros.zip (and optionally every layer of its cycle) to a directory."""

import argparse
import secrets
from pathlib import Path

from ouroboros_archive_generator.cycle import build
from ouroboros_archive_generator.methods import CANONICAL_ORDER, PROFILES, ZIP_NAME, choose_order


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ouroboros-archive-generator",
        description=(
            "Build an ouroboros.zip that extracts, layer by layer, back to itself byte for byte. "
            "Every method is on by default, in a random order."
        ),
    )
    parser.add_argument("out_dir", type=Path, help="directory to write into (created if missing)")
    parser.add_argument("--all-layers", action="store_true", help="also write every intermediate file")
    order = parser.add_mutually_exclusive_group()
    order.add_argument("--seed", type=int, help="seed for the random order (default: a fresh one, printed)")
    order.add_argument("--fixed-order", action="store_true", help=f"use {' -> '.join(CANONICAL_ORDER)}")
    profiles = "; ".join(
        f"{name}: {'every method' if name == 'all' else ', '.join(sorted(methods))}"
        for name, methods in PROFILES.items()
    )
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="all",
        help=f"the set of methods to chain (default: all). {profiles}",
    )
    disable = parser.add_argument_group(
        "methods", "zip is always the first layer: it carries the quine. These apply on top of --profile."
    )
    for name in CANONICAL_ORDER:
        disable.add_argument(
            f"--disable-{name}", dest=f"disable_{name}", action="store_true", help=f"leave {name} out"
        )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    profile = PROFILES[args.profile]
    enabled = [name for name in CANONICAL_ORDER if name in profile and not getattr(args, f"disable_{name}")]
    seed = None if args.fixed_order else (args.seed if args.seed is not None else secrets.randbits(32))
    order = choose_order(enabled, seed=seed)
    cycle = build(order)

    print(f"profile {args.profile}")
    if seed is not None:
        print(f"seed {seed}")
    print(" -> ".join([*(name for name, _ in cycle.files), ZIP_NAME]))

    out: Path = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    files = cycle.files if args.all_layers else cycle.files[:1]
    for name, data in files:
        (out / name).write_bytes(data)
        print(f"{out / name}  {len(data)} bytes")


if __name__ == "__main__":
    main()
