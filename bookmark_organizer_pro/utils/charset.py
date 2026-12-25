"""Decode fetched pages and feeds by the character set they really use.

``requests`` falls back to ISO-8859-1 for any ``text/*`` reply without a
charset in its header, which turns UTF-8 pages into mojibake ("CafÃ©"). Every
fetch path decodes raw bytes here instead, in the order browsers use: a byte
order mark, the header's charset, a ``<meta>`` or XML declaration near the
top, then UTF-8 when the bytes are valid UTF-8, and Windows-1252 as the last
resort.
"""

from __future__ import annotations

import codecs
import re

PRESCAN_BYTES = 4096

_BOMS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# Browsers read these labels as Windows-1252, which is a superset of them.
_WINDOWS_1252_ALIASES = {
    "ascii", "us-ascii", "iso-8859-1", "iso8859-1", "latin1", "latin-1", "l1", "cp819",
}
_LABEL = r"([A-Za-z0-9_.:-]{1,40})"
_META_CHARSET_RE = re.compile(
    rb"<meta\b[^>]*?charset\s*=\s*[\"']?\s*" + _LABEL.encode("ascii"),
    re.IGNORECASE,
)
_XML_DECLARATION_RE = re.compile(
    rb"^\s*<\?xml\b[^>]*?encoding\s*=\s*[\"']" + _LABEL.encode("ascii"),
    re.IGNORECASE,
)
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?\s*" + _LABEL, re.IGNORECASE)


def _codec(label: str) -> str:
    """The Python codec for a charset label, or "" when there is none."""
    name = str(label or "").strip().strip("\"'").lower()
    if not name:
        return ""
    if name in _WINDOWS_1252_ALIASES:
        return "cp1252"
    try:
        return codecs.lookup(name).name
    except LookupError:
        return ""


def header_charset(content_type: str) -> str:
    """The codec a Content-Type header names, or ""."""
    match = _HEADER_CHARSET_RE.search(str(content_type or ""))
    return _codec(match.group(1)) if match else ""


def declared_charset(raw: bytes) -> str:
    """The codec a page's ``<meta>`` or a feed's XML declaration names, or ""."""
    head = bytes(raw[:PRESCAN_BYTES])
    match = _XML_DECLARATION_RE.search(head) or _META_CHARSET_RE.search(head)
    if not match:
        return ""
    codec = _codec(match.group(1).decode("ascii"))
    # A declaration readable as ASCII can't truly be UTF-16; browsers use UTF-8.
    return "utf-8" if codec.startswith("utf-16") else codec


def _is_utf8(raw: bytes) -> bool:
    # A capped read can end partway through a character, which is fine.
    try:
        codecs.getincrementaldecoder("utf-8")().decode(raw, final=False)
    except UnicodeDecodeError:
        return False
    return True


def detect_charset(raw: bytes, content_type: str = "") -> str:
    """The codec that ``decode_page`` would use for these bytes."""
    for bom, codec in _BOMS:
        if raw.startswith(bom):
            return codec
    return (
        header_charset(content_type)
        or declared_charset(raw)
        or ("utf-8" if _is_utf8(raw) else "cp1252")
    )


def decode_page(raw: bytes, content_type: str = "") -> str:
    """Text of a fetched page or feed, decoded by its real character set."""
    data = bytes(raw or b"")
    codec = detect_charset(data, content_type)
    for bom, bom_codec in _BOMS:
        if codec == bom_codec and data.startswith(bom):
            data = data[len(bom):]
            break
    return data.decode(codec, errors="replace")


__all__ = ["decode_page", "declared_charset", "detect_charset", "header_charset"]
