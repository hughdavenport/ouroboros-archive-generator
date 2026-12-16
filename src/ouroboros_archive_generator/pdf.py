"""A one-page PDF carrying one attached file, stored uncompressed as an embedded-file stream."""

_PDF_STRING_ESCAPES = {ord("\\"): b"\\\\", ord("("): b"\\(", ord(")"): b"\\)"}


def _pdf_string(text: str) -> bytes:
    """A PDF literal string. ASCII is written as is; anything else as UTF-16 with a byte order mark."""
    raw = text.encode("ascii") if text.isascii() else b"\xfe\xff" + text.encode("utf-16-be")
    return b"(" + b"".join(_PDF_STRING_ESCAPES.get(b, bytes([b])) for b in raw) + b")"


def pdf_attachment(name: str, data: bytes) -> bytes:
    """A PDF with a blank page and ``data`` attached as ``name``. PDF has no checksums.

    pdfdetach, and the attachments pane of most PDF viewers, gives the file back. The data
    follows a few hundred bytes of objects, and the cross-reference table comes after it.
    """
    label = _pdf_string(name)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /Names << /EmbeddedFiles << /Names [" + label + b" 4 0 R] >> >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
        b"<< /Type /Filespec /F " + label + b" /UF " + label + b" /EF << /F 5 0 R >> >>",
        b"<< /Type /EmbeddedFile /Length "
        + str(len(data)).encode()
        + b" >>\nstream\n"
        + data
        + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")  # the second line marks the file as binary
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1) + b"0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref_at)
    return bytes(out)
