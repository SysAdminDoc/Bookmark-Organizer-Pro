"""Content ingest pipeline.

At save time: extract main article text, derive reading time, language, and
content type locally (no LLM cost). Trafilatura is preferred when available
(SIGIR 2023 best F1); falls back to BeautifulSoup + heuristics otherwise.

Optional dependencies (lazy):
    trafilatura     primary extractor
    lingua          language detection (most accurate for short text)
    fasttext        fallback language detection
"""

from __future__ import annotations

import importlib
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from bookmark_organizer_pro.constants import EXTRACTED_DIR
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.job_ledger import JobLedger
from bookmark_organizer_pro.services.extraction_templates import (
    STRUCTURED_METADATA_KEY,
    ExtractionTemplate,
    extract_structured_metadata,
    load_extraction_templates,
)
from bookmark_organizer_pro.services.private_files import replace_with_retry
from bookmark_organizer_pro.services.reader_suitability import (
    FAILED,
    READER_SUITABILITY_KEY,
    REFUSED_REASONS,
    ReaderSuitability,
    assess_extraction,
    failed_extraction,
)
from bookmark_organizer_pro.url_utils import URLUtilities
from bookmark_organizer_pro.utils.charset import decode_page


WORDS_PER_MINUTE = 230  # Adult silent-reading consensus
MEDIA_CONTENT_TYPES = {"video", "image", "audio"}
# Where the saved reader text came from when it wasn't the live page. Absent
# means the page itself; {"kind": "wayback", ...} means an archived copy.
TEXT_SOURCE_KEY = "reader_text_source"
WAYBACK_SOURCE = "wayback"
ARCHIVE_NOT_FOUND = "No archived copy was found"
ARCHIVE_UNAVAILABLE = "The archived copy could not be loaded"

CONTENT_TYPE_HINTS = {
    "video": ("youtube.com", "youtu.be", "vimeo.com", "twitch.tv", "tiktok.com"),
    "code": ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "sr.ht"),
    "paper": ("arxiv.org", "ssrn.com", "biorxiv.org", "nature.com", "science.org",
              "acm.org", "ieee.org", "researchgate.net", "scholar.google"),
    "image": ("imgur.com", "flickr.com", "unsplash.com", "pexels.com",
              "deviantart.com", "behance.net"),
    "audio": ("spotify.com", "soundcloud.com", "podcasts.apple.com",
              "anchor.fm", "podbean.com"),
    "discussion": ("reddit.com", "news.ycombinator.com", "lobste.rs",
                   "discord.com", "stackexchange.com", "stackoverflow.com"),
    "social": ("twitter.com", "x.com", "mastodon.social", "bsky.app",
               "linkedin.com", "facebook.com", "instagram.com", "threads.net"),
}


@dataclass
class IngestResult:
    """Output of the ingest pipeline."""
    text: str = ""
    word_count: int = 0
    reading_time: int = 0
    language: str = ""
    content_type: str = ""
    title: str = ""
    description: str = ""
    extracted_path: str = ""
    success: bool = False
    error: str = ""
    structured_metadata: Dict[str, object] = field(default_factory=dict)
    repair_rule: str = ""
    suitability: Optional[ReaderSuitability] = None
    # Set when the text came from somewhere other than the live page.
    source: Dict[str, str] = field(default_factory=dict)

    def apply_to(self, bookmark: Bookmark) -> bool:
        """Apply the ingest result to a Bookmark in place. Returns True if
        any field changed.

        Call it for failed results too: they carry the verdict that tells
        Reader View why there is nothing to read.
        """
        changed = False
        # A capture that stored nothing says nothing about text saved earlier.
        if self.suitability is not None and (self.extracted_path or not bookmark.extracted_text_path):
            known = ReaderSuitability.from_dict(bookmark.custom_data.get(READER_SUITABILITY_KEY))
            if known is None or (known.reason, known.words) != (
                self.suitability.reason, self.suitability.words,
            ):
                bookmark.custom_data[READER_SUITABILITY_KEY] = self.suitability.to_dict()
                changed = True
        if self.word_count and bookmark.word_count != self.word_count:
            bookmark.word_count = self.word_count
            changed = True
        if self.reading_time and bookmark.reading_time != self.reading_time:
            bookmark.reading_time = self.reading_time
            changed = True
        if self.language and not bookmark.language:
            bookmark.language = self.language
            changed = True
        if self.content_type and not bookmark.content_type:
            bookmark.content_type = self.content_type
            changed = True
        if self.title and (not bookmark.title or bookmark.title == bookmark.url):
            bookmark.title = self.title[:500]
            changed = True
        if self.description and not bookmark.description:
            bookmark.description = self.description[:1000]
            changed = True
        if self.extracted_path and (self.source or not bookmark.extracted_text_path):
            # Archived text was asked for by name, so it replaces whatever
            # path was on file instead of waiting behind it.
            if bookmark.extracted_text_path != self.extracted_path:
                bookmark.extracted_text_path = self.extracted_path
                changed = True
        if self.extracted_path:
            # The label follows the text that is now on disk.
            if self.source and bookmark.custom_data.get(TEXT_SOURCE_KEY) != self.source:
                bookmark.custom_data[TEXT_SOURCE_KEY] = dict(self.source)
                changed = True
            elif not self.source and TEXT_SOURCE_KEY in bookmark.custom_data:
                bookmark.custom_data.pop(TEXT_SOURCE_KEY, None)
                changed = True
        if self.structured_metadata:
            existing = bookmark.custom_data.get(STRUCTURED_METADATA_KEY)
            if existing != self.structured_metadata:
                bookmark.custom_data[STRUCTURED_METADATA_KEY] = dict(self.structured_metadata)
                changed = True
        return changed


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


def _detect_content_type_from_url(url: str) -> str:
    domain = ""
    try:
        from urllib.parse import urlparse
        domain = (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""
    for ctype, hosts in CONTENT_TYPE_HINTS.items():
        if any(domain == h or domain.endswith("." + h) for h in hosts):
            return ctype
    return ""


def _detect_content_type_from_text(text: str, word_count: int) -> str:
    if word_count > 500:
        if re.search(r"```|def |function |class |import |#include", text):
            return "tutorial"
        if word_count > 2000:
            return "longform"
        return "article"
    if word_count > 100:
        return "snippet"
    return "link"


_lingua_detector = None


def _get_lingua_detector():
    global _lingua_detector
    if _lingua_detector is not None:
        return _lingua_detector
    lingua = _try_import("lingua")
    if lingua is None:
        return None
    try:
        _lingua_detector = getattr(lingua, "LanguageDetectorBuilder").from_all_languages().build()
        return _lingua_detector
    except Exception:
        return None


def _detect_language(text: str) -> str:
    """Try lingua first, then fasttext, then a fragile heuristic."""
    if not text or len(text) < 20:
        return ""

    detector = _get_lingua_detector()
    if detector is not None:
        try:
            result = detector.detect_language_of(text[:2000])
            if result is not None:
                return getattr(result, "iso_code_639_1").name.lower()
        except Exception as exc:
            log.debug(f"lingua detection failed: {exc}")

    ftld = _try_import("fasttext_langdetect")
    if ftld is not None:
        try:
            return str(ftld.detect(text[:2000])["lang"])
        except Exception:
            pass

    # Heuristic: ASCII ratio
    ascii_count = sum(1 for c in text[:1000] if ord(c) < 128)
    return "en" if ascii_count > 800 else ""


# Class and id words that mark an ad block. A word matches whole or as the part
# before its first hyphen ("ad-slot", "sponsored-content"), so "add-to-cart",
# "header" and "admin" stay. trafilatura 2.3 and later keep these blocks in
# recall mode, so they're taken out before extraction.
_AD_BLOCK_WORDS = frozenset({
    "ad", "ads", "advert", "adverts", "advertisement", "advertising", "sponsored", "promoted",
})
# Never dropped even when marked: a sponsored post's article is still the page.
_AD_BLOCK_KEEP_TAGS = frozenset({"html", "body", "main", "article"})


def _is_ad_block(element) -> bool:
    if not isinstance(element.tag, str) or element.tag.lower() in _AD_BLOCK_KEEP_TAGS:
        return False
    words = f"{element.get('class', '')} {element.get('id', '')}".lower().split()
    if not any(word in _AD_BLOCK_WORDS or word.split("-", 1)[0] in _AD_BLOCK_WORDS for word in words):
        return False
    return not element.xpath(".//h1")


def _drop_ad_blocks(html: str) -> str:
    """Return the page without its ad and sponsored blocks, or unchanged if it can't be parsed."""
    try:
        from lxml import etree
        from lxml import html as lxml_html
        tree = lxml_html.fromstring(html)
    except ImportError:
        return html
    except (ValueError, etree.ParserError):
        return html
    marked = [element for element in tree.iter() if _is_ad_block(element)]
    if not marked:
        return html
    for element in marked:
        if element.getparent() is not None:
            element.drop_tree()
    return lxml_html.tostring(tree, encoding="unicode")


def _trafilatura_extract(html: str, url: str) -> Optional[Dict[str, str]]:
    traf = _try_import("trafilatura")
    if traf is None:
        return None
    try:
        text = traf.extract(_drop_ad_blocks(html), url=url, favor_recall=True,
                            include_comments=False, include_tables=False)
        if not text:
            return None
        meta = traf.extract_metadata(html, default_url=url)
        return {
            "text": text,
            "title": getattr(meta, "title", "") or "",
            "description": getattr(meta, "description", "") or "",
        }
    except Exception as exc:
        log.debug(f"trafilatura extract failed: {exc}")
        return None


def _bs4_fallback(html: str) -> Optional[Dict[str, str]]:
    bs4 = _try_import("bs4")
    if bs4 is None:
        return None
    try:
        soup = bs4.BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
            tag.decompose()
        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else ""
        # The tab title isn't page text: left in, an empty page looks like it has some.
        for tag in soup("title"):
            tag.decompose()
        text = soup.get_text(separator=" ", strip=True)
        text = re.sub(r"\s+", " ", text)
        desc = ""
        meta = soup.find("meta", attrs={"name": "description"})
        if meta and meta.get("content"):
            desc = meta["content"]
        return {"text": text, "title": title, "description": desc}
    except Exception as exc:
        log.debug(f"bs4 fallback failed: {exc}")
        return None


def _fetch_html(url: str, timeout: int = 15) -> Optional[str]:
    if not URLUtilities._is_safe_url(url):
        return None
    from bookmark_organizer_pro.services.egress import public_egress as requests
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (BookmarkOrganizerPro/6.0)"},
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        )
        # Follow redirects manually with SSRF check on each hop. Each Location
        # is relative to the page that sent it, not to the address asked for.
        current = url
        for _ in range(5):
            if resp.status_code not in (301, 302, 303, 307, 308):
                break
            location = resp.headers.get("Location", "")
            resp.close()
            if not location:
                return None
            from urllib.parse import urljoin
            current = urljoin(current, location)
            if not URLUtilities._is_safe_url(current):
                log.debug(f"redirect to unsafe URL blocked: {current}")
                return None
            resp = requests.get(
                current,
                headers={"User-Agent": "Mozilla/5.0 (BookmarkOrganizerPro/6.0)"},
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
    except Exception as exc:
        log.debug(f"fetch failed for {url}: {exc}")
        return None

    if not 200 <= resp.status_code < 300:
        # An error page or a redirect that never ended is not the article.
        log.debug(f"fetch for {url} ended with HTTP {resp.status_code}")
        resp.close()
        return None
    try:
        content_type = resp.headers.get("content-type", "")
        ctype = content_type.split(";", 1)[0].strip().lower()
        if ctype and not (ctype.startswith("text/") or ctype == "application/xhtml+xml"):
            return None
        # Cap at 4MB to bound memory
        chunks = bytearray()
        for chunk in resp.iter_content(chunk_size=16384):
            if chunk:
                chunks.extend(chunk)
                if len(chunks) > 4_000_000:
                    break
        return decode_page(bytes(chunks), content_type)
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _store_extracted(bookmark_id: int, text: str) -> str:
    """Write the text beside a temporary name and swap it in, so a crash or a
    full disk never leaves half a file where the last good text was."""
    path = EXTRACTED_DIR / f"{bookmark_id}.txt"
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(text.encode("utf-8"))
        replace_with_retry(temporary, path)
        return str(path)
    except OSError as exc:
        log.warning(f"Could not write extracted text: {exc}")
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return ""


class ContentIngestor:
    """Coordinates HTML fetch → extract → derive metrics → persist."""

    def __init__(
        self,
        template_path: str | Path | None = None,
        templates: Optional[List[ExtractionTemplate]] = None,
        job_ledger: JobLedger | None = None,
    ):
        self.templates = templates if templates is not None else load_extraction_templates(template_path)
        self.job_ledger = job_ledger or JobLedger()

    def ingest_url(self, url: str, bookmark_id: Optional[int] = None,
                   html: Optional[str] = None,
                   store_text: bool = True) -> IngestResult:
        job = self.job_ledger.start(
            "ingest", bookmark_id=bookmark_id, url_or_domain=url,
            backend="provided-html" if html is not None else "http",
        )
        result = IngestResult()
        if html is None:
            html = _fetch_html(url)
        if not html:
            result.error = "Could not fetch page"
            result.suitability = failed_extraction("fetch_failed")
            job.fail(result.error, retryable=True, verdict=result.suitability.reason)
            return result

        structured = extract_structured_metadata(url, html, templates=self.templates)
        if structured.fields:
            result.structured_metadata = structured.to_bookmark_payload()

        extracted = _trafilatura_extract(html, url) or _bs4_fallback(html)

        # A site the default extractor reads badly can be corrected by a
        # declarative, selector-only repair. It runs on the HTML already in
        # hand, so it cannot fetch anything or execute page script.
        if extracted is not None:
            try:
                from bookmark_organizer_pro.services.extraction_repairs import repair_extraction

                repair = repair_extraction(url, html, extracted.get("text", ""))
                if repair.applied:
                    extracted = dict(extracted)
                    extracted["text"] = repair.text
                    result.repair_rule = repair.rule_name
            except Exception as exc:  # never let a repair break ingestion
                log.warning(f"Extraction repair skipped for {url}: {exc}")
        if not extracted:
            result.suitability = failed_extraction("no_extractor")
            if result.structured_metadata:
                result.content_type = structured.content_type or _detect_content_type_from_url(url)
                result.success = True
                job.succeed(
                    bytes_processed=len(html.encode("utf-8", errors="replace")),
                    backend="structured",
                    verdict=result.suitability.reason,
                )
                return result
            result.error = "No extraction backend available"
            job.fail(
                result.error,
                retryable=False,
                bytes_processed=len(html.encode("utf-8", errors="replace")),
                verdict=result.suitability.reason,
            )
            return result

        text = extracted.get("text", "").strip()
        result.title = extracted.get("title", "").strip()
        result.description = extracted.get("description", "").strip()
        result.text = text
        result.word_count = len(text.split()) if text else 0
        result.reading_time = max(0, result.word_count // WORDS_PER_MINUTE)
        result.language = _detect_language(text)
        result.content_type = (
            _detect_content_type_from_url(url)
            or structured.content_type
            or _detect_content_type_from_text(text, result.word_count)
        )
        result.suitability = assess_extraction(
            text,
            "" if result.repair_rule else html,
            media_page=_detect_content_type_from_url(url) in MEDIA_CONTENT_TYPES,
            title=result.title,
        )
        if not text and not result.structured_metadata:
            result.error = "The page has no readable text"
            job.fail(
                result.error,
                retryable=result.suitability.state == FAILED,
                backend="content-extractor",
                verdict=result.suitability.reason,
            )
            return result
        result.success = True

        if result.suitability.reason in REFUSED_REASONS:
            # A sign-in page, bot check or error page is never kept as the
            # article, its title or its metadata, so whatever an earlier visit
            # saved stays current. Only the verdict saying why comes back.
            result.text = result.title = result.description = result.language = ""
            result.word_count = result.reading_time = 0
            result.content_type = _detect_content_type_from_url(url)
            result.structured_metadata = {}
            text = ""
        if store_text and bookmark_id is not None and text:
            result.extracted_path = _store_extracted(bookmark_id, text)
        job.succeed(
            bytes_processed=len(text.encode("utf-8", errors="replace")),
            backend="content-extractor",
            verdict=result.suitability.reason,
        )
        return result

    def ingest_bookmark(self, bookmark: Bookmark, store_text: bool = True) -> IngestResult:
        return self.ingest_url(bookmark.url, bookmark.id, store_text=store_text)

    def ingest_archived_copy(
        self,
        bookmark: Bookmark,
        *,
        find_snapshot: Optional[Callable[[str], Optional[str]]] = None,
        fetch: Optional[Callable[[str], Optional[str]]] = None,
        store_text: bool = True,
    ) -> IngestResult:
        """Read the Wayback Machine's copy of a page the live site no longer serves.

        Only ever called from an action the user takes. The page itself is
        never fetched here: the text comes from the archived copy alone and
        the result carries a source label saying so.
        """
        from bookmark_organizer_pro.utils.metadata import (
            wayback_check,
            wayback_original_url,
            wayback_timestamp,
        )

        find_snapshot = find_snapshot or wayback_check
        fetch = fetch or _fetch_html
        snapshot = str(find_snapshot(bookmark.url) or "").strip()
        if not snapshot:
            return IngestResult(error=ARCHIVE_NOT_FOUND)
        html = fetch(wayback_original_url(snapshot))
        if not html:
            return IngestResult(error=ARCHIVE_UNAVAILABLE)
        result = self.ingest_url(bookmark.url, bookmark.id, html=html, store_text=store_text)
        if result.extracted_path:
            result.source = {
                "kind": WAYBACK_SOURCE,
                "url": snapshot,
                "captured": wayback_timestamp(snapshot),
            }
        return result
