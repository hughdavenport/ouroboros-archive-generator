"""Extract one archive with the real command-line tool for its method."""

import shutil
import subprocess
from pathlib import Path

# Per method, candidate command lines; the first whose tool is installed is used. Native tools
# come first; unar is the fallback for formats Ubuntu has no native extractor for.
EXTRACTORS: dict[str, list[list[str]]] = {
    "zip": [["unzip", "-q", "-d", "unzipped", "{}"]],  # member may itself be ouroboros.zip
    "gz": [["gzip", "-d", "-k", "{}"]],
    "7z": [["7z", "x", "{}"]],
    "xz": [["xz", "-d", "-k", "{}"]],
    "tar": [["tar", "-xf", "{}"]],
    "zst": [["zstd", "-d", "-q", "{}"]],
    "cpio": [["cpio", "-i", "--quiet", "-F", "{}"]],
    "lz4": [["lz4", "-d", "-q", "-m", "{}"]],
    "br": [["brotli", "-d", "{}"]],
    "lzfse": [["lzfse", "-decode", "-i", "{}", "-o", "{stem}"]],
    "erofs": [["fsck.erofs", "--extract=.", "{}"]],
    "t64": [["cbmconvert", "-v0", "-t", "{}"]],
    "ar": [["ar", "x", "{}"]],
    "lzo": [["lzop", "-d", "{}"]],
    "deb": [["dpkg-deb", "-x", "{}", "."]],
    "lha": [["lha", "xq", "{}"]],
    "arj": [["arj", "x", "-y", "{}"]],
    "rar": [["unrar", "x", "-idq", "{}"]],
    "cab": [["cabextract", "-q", "{}"]],
    "ext2": [["7z", "x", "{}"]],
    "pdf": [["pdfdetach", "-saveall", "{}"]],
    "squashfs": [["unsquashfs", "-no-progress", "-quiet", "{}"]],
    "fat": [["mcopy", "-i", "{}", "::*", "."]],
    "zoo": [["unar", "-q", "-D", "{}"]],
    "arc": [["arc", "x", "{}"], ["unar", "-q", "-D", "{}"]],
}

EXTENSION_METHOD = {
    "zip": "zip", "gz": "gz", "7z": "7z", "xz": "xz", "tar": "tar", "zst": "zst", "cpio": "cpio",
    "lz4": "lz4", "a": "ar", "lzo": "lzo", "deb": "deb", "lzh": "lha", "arj": "arj", "rar": "rar",
    "cab": "cab", "zoo": "zoo", "arc": "arc", "br": "br", "img": "fat",
    "ext2": "ext2", "pdf": "pdf", "squashfs": "squashfs", "lzfse": "lzfse", "erofs": "erofs", "t64": "t64",
}  # fmt: skip


# What a tool adds to the name of the file it extracts, taken off again after extracting.
ADDED_SUFFIX = {"t64": ".prg"}  # cbmconvert adds the C64 file type


def command_for(method: str, archive: str) -> list[str]:
    stem = archive.rsplit(".", 1)[0]
    for candidate in EXTRACTORS[method]:
        if shutil.which(candidate[0]):
            return [{"{}": archive, "{stem}": stem}.get(arg, arg) for arg in candidate]
    raise AssertionError(f"no extractor installed for {method}: {EXTRACTORS[method]}")


def extract(method: str, archive: Path) -> Path:
    """Extract ``archive``, alone in its directory, and return the one file it produced.

    Fails on a non-zero exit, on anything written to stderr, and on any warning in stdout.
    """
    cwd = archive.parent
    before = {p for p in cwd.rglob("*")}
    argv = command_for(method, archive.name)
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, f"{argv} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    assert proc.stderr == "", f"{argv} wrote to stderr:\n{proc.stderr}"
    assert "warning" not in proc.stdout.lower(), f"{argv} warned:\n{proc.stdout}"
    produced = [p for p in cwd.rglob("*") if p not in before and p.is_file()]
    assert len(produced) == 1, f"{argv} produced {produced}"
    suffix = ADDED_SUFFIX.get(method)
    if suffix:
        assert produced[0].name.endswith(suffix), produced[0]
        return produced[0].rename(produced[0].with_name(produced[0].name.removesuffix(suffix)))
    return produced[0]


def walk(start: Path, max_steps: int = 32) -> list[Path]:
    """Extract from ``start`` step by step, each step in a fresh directory, until ouroboros.zip returns.

    The method for each step is chosen from the file's extension. Returns every file seen,
    starting with ``start`` and ending with the ouroboros.zip that came back.
    """
    seen = [start]
    current = start
    for step in range(1, max_steps + 1):
        method = EXTENSION_METHOD[current.name.rsplit(".", 1)[-1]]
        d = start.parent.parent / f"step{step:02d}"
        d.mkdir()
        shutil.copy(current, d / current.name)
        current = extract(method, d / current.name)
        seen.append(current)
        if current.name == "ouroboros.zip":
            return seen
    raise AssertionError(f"no ouroboros.zip after {max_steps} steps: {[p.name for p in seen]}")
