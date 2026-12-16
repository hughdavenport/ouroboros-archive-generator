"""Walk a file through its chain of archives, printing each extraction command and its output.

Each step extracts into a fresh directory with the tool for the file's extension, and must
produce exactly one regular file. The walk ends when a file with the starting name comes back,
and reports whether it is byte for byte the file it started from.

The files walked may come from anyone, so tools run without a shell, file names are passed as
``./name`` so none can pass for an option, and every step has a time limit and a size limit.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

MAX_STEPS = 64
MAX_FILE_SIZE = 64 << 20  # a cycle's layers are tens of kilobytes
STEP_TIMEOUT = 60  # seconds


@dataclass(frozen=True)
class _Tool:
    package: str
    argv: Callable[[str, str], list[str]]  # (input, output) -> argv; output is "" for archives
    stream: bool = False  # output name is the input name minus the extension
    to_stdout: bool = False  # the tool writes the output to stdout


_TOOLS: dict[str, _Tool] = {
    "zip": _Tool("unzip", lambda i, o: ["unzip", "-d", "unzipped", i]),
    "gz": _Tool("gzip", lambda i, o: ["gzip", "-d", "-k", "-v", i], stream=True),
    "7z": _Tool("7zip", lambda i, o: ["7z", "x", "-bb1", i]),
    "xz": _Tool("xz-utils", lambda i, o: ["xz", "-dc", i], stream=True, to_stdout=True),
    "tar": _Tool("tar", lambda i, o: ["tar", "-xvf", i]),
    "zst": _Tool("zstd", lambda i, o: ["zstd", "-d", i, "-o", o], stream=True),
    "cpio": _Tool("cpio", lambda i, o: ["cpio", "-i", "-v", "-F", i]),
    "lz4": _Tool("lz4", lambda i, o: ["lz4", "-d", i, o], stream=True),
    "a": _Tool("binutils", lambda i, o: ["ar", "xv", i]),
    "lzo": _Tool("lzop", lambda i, o: ["lzop", "-d", "-v", i], stream=True),
    "deb": _Tool("dpkg", lambda i, o: ["dpkg-deb", "-X", i, "."]),
    "lzh": _Tool("lhasa", lambda i, o: ["lha", "x", i]),
    "arj": _Tool("arj", lambda i, o: ["arj", "x", "-y", i]),
    "rar": _Tool("unrar", lambda i, o: ["unrar", "x", i]),
    "cab": _Tool("cabextract", lambda i, o: ["cabextract", i]),
    "zoo": _Tool("unar", lambda i, o: ["unar", "-D", i]),
    "arc": _Tool("arc", lambda i, o: ["arc", "x", i]),  # not unar: it can mistake ARC for ARJ
}


class _StepError(Exception):
    pass


def _extract(path: Path, workdir: Path, out: TextIO) -> Path:
    """Extract ``path`` in ``workdir`` (a fresh directory holding only ``path``) and return the result."""
    ext = path.name.rsplit(".", 1)[-1] if "." in path.name else ""
    tool = _TOOLS.get(ext)
    if tool is None:
        raise _StepError(f"{path.name}: no extractor for this file type")
    argv = tool.argv(f"./{path.name}", f"./{path.name[: -len(ext) - 1]}" if tool.stream else "")
    if shutil.which(argv[0]) is None:
        raise _StepError(f"{argv[0]} is not installed (Ubuntu package: {tool.package})")
    shown = " ".join(argv)
    if tool.to_stdout:
        shown += f" > ./{path.name[: -len(ext) - 1]}"
    print(f"$ {shown}", file=out)

    if tool.to_stdout:
        with open(workdir / path.name[: -len(ext) - 1], "xb") as sink:
            proc = subprocess.run(argv, cwd=workdir, stdout=sink, stderr=subprocess.PIPE,
                                  timeout=STEP_TIMEOUT, check=False)  # fmt: skip
        output = proc.stderr
    else:
        proc = subprocess.run(argv, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=STEP_TIMEOUT, check=False)  # fmt: skip
        output = proc.stdout
    for line in output.decode(errors="replace").replace("\r", "\n").splitlines():
        if line.strip():
            print(f"    {line.rstrip()}", file=out)
    if proc.returncode != 0:
        raise _StepError(f"{argv[0]} failed with exit status {proc.returncode}")

    made = [p for p in workdir.rglob("*") if p != workdir / path.name and not p.is_dir()]
    if len(made) != 1:
        raise _StepError(f"expected one file, got {len(made)}: {sorted(p.name for p in made)}")
    result = made[0]
    if result.is_symlink() or not result.is_file():
        raise _StepError(f"{result.name} is not a regular file")
    if result.stat().st_size > MAX_FILE_SIZE:
        raise _StepError(f"{result.name} is over {MAX_FILE_SIZE >> 20} MiB; not a cycle")
    return result


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def walk(start: Path, out: TextIO = sys.stdout, max_steps: int = MAX_STEPS) -> int:
    """Walk from ``start`` until its name comes back. 0 if the bytes match too, 1 otherwise."""
    start = start.resolve()
    with tempfile.TemporaryDirectory(prefix="ouroboros-walk-") as tmp:
        current = start
        for step in range(1, max_steps + 1):
            workdir = Path(tmp) / f"step{step:02d}"
            workdir.mkdir()
            shutil.copyfile(current, workdir / current.name)
            print(f"\nstep {step}: {current.name}", file=out)
            try:
                current = _extract(workdir / current.name, workdir, out)
            except (_StepError, subprocess.TimeoutExpired, OSError) as e:
                print(f"stopped: {e}", file=out)
                return 1
            print(f"  -> {current.name} ({current.stat().st_size:,} bytes)", file=out)
            if current.name == start.name:
                same = current.read_bytes() == start.read_bytes()
                verdict = "identical to the start" if same else "different from the start"
                print(f"\nback to {start.name} after {step} steps, sha256 {_sha256(current)}: {verdict}",
                      file=out)  # fmt: skip
                return 0 if same else 1
        print(f"\nstopped: gave up after {max_steps} steps without getting back to {start.name}", file=out)
        return 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ouroboros-walk",
        description="Extract a file layer by layer, printing each command and its output, "
        "until a file with the same name comes back; then compare the two.",
    )
    parser.add_argument("file", type=Path, help="the file to start from, such as ouroboros.zip")
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS, help=f"default {MAX_STEPS}")
    args = parser.parse_args(argv)
    sys.exit(walk(args.file, max_steps=args.max_steps))


if __name__ == "__main__":
    main()
