"""Unix archive formats: cpio (newc), ar, and Debian packages (ar around tar)."""

import io
import tarfile
import zlib

from ouroboros_archive_generator.formats import MTIME, check_padding, gzip_stored, tar_wrap


def _pad(blob: bytes, align: int, fill: bytes = b"\x00") -> bytes:
    return blob + fill * (-len(blob) % align)


def _cpio_entry(name: str, data: bytes, mode: int, nlink: int) -> bytes:
    raw = name.encode("utf-8") + b"\x00"
    fields = (1, mode, 0, 0, nlink, MTIME, len(data), 0, 0, 0, 0, len(raw), 0)
    header = b"070701" + b"".join(b"%08X" % f for f in fields)
    return _pad(header + raw, 4) + _pad(data, 4)


def cpio_newc(name: str, data: bytes, padding: int = 0) -> bytes:
    """A "newc" cpio archive with one file. ``padding`` bytes follow the trailer, which ends reading."""
    check_padding(padding, 1, 0xFFFFFFFF)
    entry = _cpio_entry(name, data, 0o100644, 1)
    return entry + _cpio_entry("TRAILER!!!", b"", 0, 1) + bytes(padding)


def _ar_member(field: str, data: bytes, file_fields: bool = True) -> bytes:
    """One member: 60-byte header, data, newline padding. The "//" table leaves its file fields blank."""
    mtime, uid, gid, mode = (str(MTIME), "0", "0", "100644") if file_fields else ("", "", "", "")
    header = f"{field:<16}{mtime:<12}{uid:<6}{gid:<6}{mode:<8}{len(data):<10}`\n".encode("ascii")
    if len(header) != 60:
        raise ValueError(f"ar header field overflow for {field!r}")
    return header + _pad(data, 2, b"\n")


def ar_archive(members: list[tuple[str, bytes]]) -> bytes:
    """A GNU ar archive. Names longer than 15 bytes go in the "//" long-name table."""
    table = bytearray()
    fields = []
    for name, _ in members:
        if "/" in name:
            raise ValueError(f"ar member names cannot contain '/': {name!r}")
        if len(name) <= 15:
            fields.append(f"{name}/")
        else:
            fields.append(f"/{len(table)}")
            table += f"{name}/\n".encode()
    out = b"!<arch>\n"
    if table:
        out += _ar_member("//", bytes(table), file_fields=False)
    for field, (_, data) in zip(fields, members, strict=True):
        out += _ar_member(field, data)
    return out


_CONTROL = (
    b"Package: ouroboros-archive-generator-step\n"
    b"Version: 1.0\n"
    b"Architecture: all\n"
    b"Maintainer: ouroboros-archive-generator <ouroboros-archive-generator@example.invalid>\n"
    b"Description: one step of a cycle of archives that ends where it started\n"
)


def _control_tar_gz() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        info = tarfile.TarInfo("./control")
        info.size, info.mtime, info.mode = len(_CONTROL), MTIME, 0o644
        tf.addfile(info, io.BytesIO(_CONTROL))
    tar = buf.getvalue()
    return gzip_stored(tar, zlib.crc32(tar))


def deb_package(name: str, data: bytes) -> bytes:
    """A Debian binary package whose uncompressed data.tar holds one file, ``./name``."""
    return ar_archive(
        [
            ("debian-binary", b"2.0\n"),
            ("control.tar.gz", _control_tar_gz()),
            ("data.tar", tar_wrap(f"./{name}", data)),
        ]
    )
