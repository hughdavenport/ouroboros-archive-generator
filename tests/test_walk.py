import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from ouroboros_archive_generator.cycle import build
from ouroboros_archive_generator.methods import CANONICAL_ORDER
from ouroboros_archive_generator.walk import walk


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_walks_every_method_back_to_an_identical_zip(tmp_path: Path) -> None:
    cycle = build(CANONICAL_ORDER)
    out = io.StringIO()
    assert walk(_write(tmp_path, "ouroboros.zip", cycle.zip), out=out) == 0
    text = out.getvalue()
    for name, _ in cycle.files:
        assert "$ " in text and f"./{name}" in text, name
    for command in ("unzip", "gzip -d -k -v", "7z x -bb1", "unxz -k -v", "tar -xvf", "zstd -d", "lz4 -d",
                    "dpkg-deb -X", "cabextract", "unar -D", "arc x", "brotli -d -v", "mcopy -v",
                    "7z x -bb1 ./ouroboros.ext2", "pdfdetach -saveall",
                    "unsquashfs -no-progress", "lzfse -decode -v -i", "fsck.erofs -d7 --extract=.",
                    "cbmconvert -v2 -t"):  # fmt: skip
        assert f"$ {command}" in text, command
    assert "$ unzip ./ouroboros.zip" in text  # no -d when the member is the next layer
    assert "inflating: ouroboros.arc.gz" in text  # each tool's own output is shown
    # every command names only its input (but lzfse, which needs both); each tool works out its output name
    assert "$ zstd -d -k ./ouroboros.cpio.zst\n" in text
    assert "$ lz4 -d -m -v ./ouroboros.a.lz4\n" in text
    assert text.rstrip().endswith("identical to the start")


def test_names_the_layer_it_cannot_extract(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "not an archive")
    out = io.StringIO()
    assert walk(_write(tmp_path, "plain.zip", buf.getvalue()), out=out) == 1
    assert "notes.txt: no extractor for this file type" in out.getvalue()


def test_rejects_a_layer_that_unpacks_to_several_files(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name in ("a.zip", "b.zip"):
            info = tarfile.TarInfo(name)
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
    out = io.StringIO()
    assert walk(_write(tmp_path, "two.tar", buf.getvalue()), out=out) == 1
    assert "expected one file, got 2" in out.getvalue()


def test_rejects_a_symlink(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo("link.zip")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    out = io.StringIO()
    assert walk(_write(tmp_path, "link.tar", buf.getvalue()), out=out) == 1
    assert "not a regular file" in out.getvalue()


def test_member_names_starting_with_a_dash_are_not_options(tmp_path: Path) -> None:
    payload = b"payload"
    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w") as tf:
        info = tarfile.TarInfo("-rf.zip")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    out = io.StringIO()
    walk(_write(tmp_path, "dash.tar", inner.getvalue()), out=out)
    assert "$ unzip ./-rf.zip" in out.getvalue()


def test_stops_after_max_steps(tmp_path: Path) -> None:
    cycle = build(("gz", "tar"))
    out = io.StringIO()
    assert walk(_write(tmp_path, "ouroboros.zip", cycle.zip), out=out, max_steps=2) == 1
    assert "gave up after 2 steps" in out.getvalue()


@pytest.mark.parametrize("args", [[], ["--max-steps", "40"]])
def test_command_line(tmp_path: Path, args: list[str]) -> None:
    start = _write(tmp_path, "ouroboros.zip", build(("gz", "7z")).zip)
    argv = [sys.executable, "-m", "ouroboros_archive_generator.walk", *args, str(start)]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "$ gzip -d -k -v ./ouroboros.7z.gz" in proc.stdout
    assert proc.stdout.rstrip().endswith("identical to the start")


def test_a_zip_that_contains_itself_is_unzipped_aside(tmp_path: Path) -> None:
    out = io.StringIO()
    assert walk(_write(tmp_path, "ouroboros.zip", build(()).zip), out=out) == 0
    assert "$ unzip -d unzipped ./ouroboros.zip" in out.getvalue()
    assert out.getvalue().rstrip().endswith("identical to the start")


def test_recognises_the_start_by_its_bytes_whatever_it_is_called(tmp_path: Path) -> None:
    cycle = build(("gz", "tar"))
    out = io.StringIO()
    assert walk(_write(tmp_path, "ouroboros-common.zip", cycle.zip), out=out) == 0
    text = out.getvalue()
    assert "back to the start as ouroboros.zip after 3 steps" in text
    assert text.rstrip().endswith("identical to the start")
