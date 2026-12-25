"""Export bookmark collections as EPUB e-books.

Each bookmark becomes a chapter with its extracted text. Table of contents
generated from bookmark titles. Built with manual ZIP construction following
the EPUB 3.0 spec — no external dependency.
"""

from __future__ import annotations

import html
import re
import uuid
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional

from bookmark_organizer_pro.constants import APP_DIR, EXPORTS_DIR
from bookmark_organizer_pro.i18n import active_language
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark

# A BCP 47 tag the way readers use it: a 2-3 letter language, then optional
# script, region or variant subtags ("en", "pt-BR", "zh-Hant").
_LANGUAGE_TAG = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")


def _safe_xhtml(text: str) -> str:
    return html.escape(text or "", quote=True)


def _language_tag(value: object) -> str:
    """The value as a BCP 47 tag, or "" when it isn't one."""
    tag = str(value or "").strip().replace("_", "-")
    return tag if _LANGUAGE_TAG.fullmatch(tag) else ""


def _book_language(bookmarks: Iterable[Bookmark], requested: Optional[str]) -> str:
    """The language asked for, else the pages' most common one, else the app's."""
    tag = _language_tag(requested)
    if tag:
        return tag
    counts = Counter(t for bm in bookmarks if (t := _language_tag(bm.language)))
    if counts:
        return counts.most_common(1)[0][0]
    return _language_tag(active_language()) or "en"


def _chapter_xhtml(bookmark: Bookmark, text: str, book_language: str = "en") -> str:
    language = _language_tag(bookmark.language) or book_language
    safe_title = _safe_xhtml(bookmark.title)
    safe_url = _safe_xhtml(bookmark.url)
    body = ""
    if bookmark.description:
        body += f"<p><em>{_safe_xhtml(bookmark.description)}</em></p>\n"
    if text:
        for para in text.split("\n\n"):
            para = para.strip()
            if para:
                body += f"<p>{_safe_xhtml(para)}</p>\n"
    if not body:
        body = "<p>No extracted text available for this bookmark.</p>\n"

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{language}" lang="{language}">
<head><title>{safe_title}</title></head>
<body>
<h1>{safe_title}</h1>
<p><a href="{safe_url}">{safe_url}</a></p>
{body}
</body>
</html>"""


def export_epub(bookmarks: List[Bookmark], output_path: Optional[Path] = None,
                title: str = "Bookmark Collection",
                include_text: bool = True,
                language: Optional[str] = None) -> Path:
    """Export a list of bookmarks as an EPUB file.

    ``language`` sets the book's language. Without it the book takes the most
    common language detected on its pages, then the app's own language. Each
    chapter is tagged with its page's language when that is known.
    """
    book_language = _book_language(bookmarks, language)
    if output_path is None:
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in title)[:60]
        output_path = EXPORTS_DIR / f"{safe.strip() or 'collection'}.epub"

    book_id = uuid.uuid4().hex
    now = datetime.now().isoformat()

    chapters = []
    for i, bm in enumerate(bookmarks):
        text = ""
        if include_text and bm.extracted_text_path:
            try:
                text_path = Path(bm.extracted_text_path).resolve()
                if text_path.is_relative_to(APP_DIR.resolve()):
                    text = text_path.read_text(encoding="utf-8")[:20000]
            except OSError:
                pass
        chapter_file = f"chapter_{i:04d}.xhtml"
        chapters.append((chapter_file, bm.title or bm.url, _chapter_xhtml(bm, text, book_language)))

    toc_items = "\n".join(
        f'    <li><a href="{fn}">{_safe_xhtml(title)}</a></li>'
        for fn, title, _ in chapters
    )
    spine_items = "\n".join(
        f'    <itemref idref="ch{i}"/>'
        for i in range(len(chapters))
    )
    manifest_items = "\n".join(
        f'    <item id="ch{i}" href="{fn}" media-type="application/xhtml+xml"/>'
        for i, (fn, _, _) in enumerate(chapters)
    )

    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    content_opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:{book_id}</dc:identifier>
    <dc:title>{_safe_xhtml(title)}</dc:title>
    <dc:language>{book_language}</dc:language>
    <dc:date>{now}</dc:date>
    <dc:creator>Bookmark Organizer Pro</dc:creator>
    <meta property="dcterms:modified">{now}</meta>
  </metadata>
  <manifest>
    <item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>
{manifest_items}
  </manifest>
  <spine>
{spine_items}
  </spine>
</package>"""

    toc_xhtml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{book_language}" lang="{book_language}">
<head><title>Table of Contents</title></head>
<body>
<nav epub:type="toc">
  <h1>{_safe_xhtml(title)}</h1>
  <ol>
{toc_items}
  </ol>
</nav>
</body>
</html>"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.infolist()[0].extra = b""
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", content_opf)
        zf.writestr("OEBPS/toc.xhtml", toc_xhtml)
        for fn, _, content in chapters:
            zf.writestr(f"OEBPS/{fn}", content)

    log.info(f"EPUB exported: {output_path} ({len(chapters)} chapters)")
    return output_path
