"""Walk a file through its chain of archives, printing each extraction command and its output.

Each step extracts into a fresh directory with the tool for the file's extension, and must
produce exactly one regular file. The walk ends when the starting file's exact bytes come back,
under any name, or a file with the starting name does; it reports whether the bytes match.

The files walked may come from anyone, so tools run without a shell, file names are passed as
``./name`` so none can pass for an option, no tool can stop to ask a question, and every step has a
time limit and a size limit.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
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
    argv: Callable[[str], list[str]]  # input name -> argv
    # A suffix the tool adds to the name it extracts, which the walk takes off again.
    added_suffix: str | None = None


_TOOLS: dict[str, _Tool] = {
    "zip": _Tool("unzip", lambda i: ["unzip", i]),
    "gz": _Tool("gzip", lambda i: ["gzip", "-d", "-k", "-v", i]),
    "7z": _Tool("7zip", lambda i: ["7z", "x", "-bb1", i]),
    "xz": _Tool("xz-utils", lambda i: ["unxz", "-k", "-v", i]),
    "tar": _Tool("tar", lambda i: ["tar", "-xvf", i]),
    "zst": _Tool("zstd", lambda i: ["zstd", "-d", "-k", i]),
    "cpio": _Tool("cpio", lambda i: ["cpio", "-i", "-v", "-F", i]),
    "lz4": _Tool("lz4", lambda i: ["lz4", "-d", "-m", "-v", i]),
    "br": _Tool("brotli", lambda i: ["brotli", "-d", "-v", i]),
    "lzfse": _Tool("lzfse", lambda i: ["lzfse", "-decode", "-v", "-i", i, "-o", i.removesuffix(".lzfse")]),
    "a": _Tool("binutils", lambda i: ["ar", "xv", i]),
    "lzo": _Tool("lzop", lambda i: ["lzop", "-d", "-v", i]),
    "deb": _Tool("dpkg", lambda i: ["dpkg-deb", "-X", i, "."]),
    "lzh": _Tool("lhasa", lambda i: ["lha", "x", i]),
    "arj": _Tool("arj", lambda i: ["arj", "x", "-y", i]),
    "rar": _Tool("unrar", lambda i: ["unrar", "x", i]),
    "cab": _Tool("cabextract", lambda i: ["cabextract", i]),
    "ext2": _Tool("7zip", lambda i: ["7z", "x", "-bb1", i]),
    "pdf": _Tool("poppler-utils", lambda i: ["pdfdetach", "-saveall", i]),
    "squashfs": _Tool("squashfs-tools", lambda i: ["unsquashfs", "-no-progress", i]),
    "erofs": _Tool("erofs-utils", lambda i: ["fsck.erofs", "-d7", "--extract=.", i]),
    "t64": _Tool("cbmconvert", lambda i: ["cbmconvert", "-v2", "-t", i], added_suffix=".prg"),
    "img": _Tool("mtools", lambda i: ["mcopy", "-v", "-i", i, "::*", "."]),
    "zoo": _Tool("unar", lambda i: ["unar", "-D", i]),
    "arc": _Tool("arc", lambda i: ["arc", "x", i]),  # not unar: it can mistake ARC for ARJ
}


class _StepError(Exception):
    pass


def _contains_itself(path: Path) -> bool:
    """Whether a zip holds a member with its own name, which unzip in place would write over it."""
    try:
        with zipfile.ZipFile(path) as zf:
            return path.name in zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return False  # let unzip say what is wrong with it


def _extract(path: Path, workdir: Path, out: TextIO) -> Path:
    """Extract ``path`` in ``workdir`` (a fresh directory holding only ``path``) and return the result."""
    ext = path.name.rsplit(".", 1)[-1] if "." in path.name else ""
    tool = _TOOLS.get(ext)
    if tool is None:
        raise _StepError(f"{path.name}: no extractor for this file type")
    argv = tool.argv(f"./{path.name}")
    if ext == "zip" and _contains_itself(path):
        argv[1:1] = ["-d", "unzipped"]
    if shutil.which(argv[0]) is None:
        raise _StepError(f"{argv[0]} is not installed (Ubuntu package: {tool.package})")
    print(f"$ {' '.join(argv)}", file=out)

    # No stdin: a tool that would stop to ask (unzip before overwriting, say) fails instead.
    proc = subprocess.run(argv, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=STEP_TIMEOUT, check=False)  # fmt: skip
    for line in proc.stdout.decode(errors="replace").replace("\r", "\n").splitlines():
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
    if tool.added_suffix and result.name.endswith(tool.added_suffix) and result.name != tool.added_suffix:
        renamed = result.with_name(result.name.removesuffix(tool.added_suffix))
        if renamed.exists():
            raise _StepError(f"{renamed.name} already exists")
        result = result.rename(renamed)
        print(f"  renamed to {renamed.name}: {argv[0]} adds {tool.added_suffix} to what it extracts", file=out)
    if result.stat().st_size > MAX_FILE_SIZE:
        raise _StepError(f"{result.name} is over {MAX_FILE_SIZE >> 20} MiB; not a cycle")
    return result


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def walk(start: Path, out: TextIO = sys.stdout, max_steps: int = MAX_STEPS) -> int:
    """Walk from ``start`` until it comes back. 0 if the bytes match, 1 otherwise.

    The start comes back when a step produces its exact bytes, whatever the file is called (a
    downloaded ouroboros-common.zip comes back as ouroboros.zip), or a file with its name.
    """
    start = start.resolve()
    original = start.read_bytes()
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
            same = current.read_bytes() == original
            if same or current.name == start.name:
                verdict = "identical to the start" if same else "different from the start"
                back = start.name if current.name == start.name else f"the start as {current.name}"
                print(f"\nback to {back} after {step} steps, sha256 {_sha256(current)}: {verdict}", file=out)
                return 0 if same else 1
        print(f"\nstopped: gave up after {max_steps} steps without getting back to the start", file=out)
        return 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ouroboros-walk",
        description="Extract a file layer by layer, printing each command and its output, "
        "until it comes back: a file with the same bytes, or with the same name (then compared).",
    )
    parser.add_argument("file", type=Path, help="the file to start from, such as ouroboros.zip")
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS, help=f"default {MAX_STEPS}")
    args = parser.parse_args(argv)
    sys.exit(walk(args.file, max_steps=args.max_steps))


if __name__ == "__main__":
    main()
