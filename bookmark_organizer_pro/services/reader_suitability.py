"""Judge whether extracted page text is worth opening in Reader View.

An extractor always returns something: a list of headlines, the wording around a
password box, a video caption. None of that is a failure, and none of it is an
article either. This module turns local signals into one of four states with a
short reason code, so the app can say what it actually has.

The signals are structural (length, sentences, how much of the text is links,
a password field, a player). Page wording is never matched, because phrases like
"cookies" or "error" appear in ordinary articles.
"""

from __future__ import annotations

import importlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark

READER_SUITABILITY_KEY = "reader_suitability"

SUITABLE = "suitable"
MARGINAL = "marginal"
UNSUITABLE = "unsuitable"
FAILED = "failed"

# Every reason belongs to exactly one state, which is what keeps a stored
# verdict bounded: anything outside this table is ignored on load.
REASON_STATES = {
    "readable": SUITABLE,
    "short": MARGINAL,
    "many_links": MARGINAL,
    "little_prose": MARGINAL,
    "too_short": UNSUITABLE,
    "mostly_links": UNSUITABLE,
    "sign_in": UNSUITABLE,
    "media": UNSUITABLE,
    "no_text": FAILED,
    "fetch_failed": FAILED,
    "no_extractor": FAILED,
    "missing_text": FAILED,
}

# Measured in words, or the nearest equivalent for scripts without spaces.
SHORT_TEXT_WORDS = 150
MIN_TEXT_WORDS = 40
MIN_PROSE_WORDS = 100
SIGN_IN_PROSE_WORDS = 80
MIN_SENTENCE_WORDS = 8
MIN_PROSE_SHARE = 0.3
MAX_LINK_SHARE = 0.4

MAX_HTML_CHARS = 2_000_000
MAX_TEXT_CHARS = 200_000
MAX_LINKS = 1_000
MIN_LINK_TEXT_CHARS = 6

_SENTENCE_ENDS = ".!?…。！？؟۔।"
_SEGMENT_RE = re.compile(rf"\n+|(?<=[{_SENTENCE_ENDS}])[\"'”’)\]]*\s+|(?<=[。！？])")
_CLOSERS = "\"'”’)] "
# Thai and Lao, Myanmar, Khmer, kana, Han: scripts written without word spaces.
_UNSPACED_RE = re.compile("[" + "".join(
    f"{chr(first)}-{chr(last)}"
    for first, last in (
        (0x0E00, 0x0EFF), (0x1000, 0x109F), (0x1780, 0x17FF),
        (0x3040, 0x30FF), (0x3400, 0x9FFF), (0xF900, 0xFAFF),
    )
) + "]")
_CHARS_PER_UNSPACED_WORD = 2


@dataclass(frozen=True)
class ReaderSuitability:
    """One bounded verdict about a bookmark's extracted text."""

    reason: str
    words: int = 0
    assessed_at: str = ""

    @property
    def state(self) -> str:
        return REASON_STATES[self.reason]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "words": self.words,
            "assessed_at": self.assessed_at,
        }

    @classmethod
    def from_dict(cls, value: Any) -> Optional["ReaderSuitability"]:
        """Read a stored verdict, or None when it isn't one this version knows."""
        if not isinstance(value, dict) or value.get("reason") not in REASON_STATES:
            return None
        try:
            words = max(0, min(10_000_000, int(value.get("words") or 0)))
        except (TypeError, ValueError):
            words = 0
        return cls(str(value["reason"]), words, str(value.get("assessed_at") or "")[:40])


@dataclass(frozen=True)
class _PageSignals:
    asks_for_password: bool = False
    has_player: bool = False
    links: Tuple[str, ...] = ()


def failed_extraction(reason: str) -> ReaderSuitability:
    return ReaderSuitability(reason, 0, _now())


def assess_extraction(text: str, html: str = "", *, media_page: bool = False) -> ReaderSuitability:
    """Judge extracted text, using the page it came from when that is at hand.

    ``media_page`` says the address already belongs to a video, audio, or image
    site. Leave ``html`` out when a saved repair picked the text: the rest of
    the page says nothing about what the repair chose.
    """
    text = str(text or "")[:MAX_TEXT_CHARS]
    page = _page_signals(html)
    words = count_words(text)
    return ReaderSuitability(_reason(text, words, page, media_page), words, _now())


def _reason(text: str, words: int, page: _PageSignals, media_page: bool) -> str:
    prose = _prose_words(text)
    if words < SHORT_TEXT_WORDS:
        if page.asks_for_password and prose < SIGN_IN_PROSE_WORDS:
            return "sign_in"
        if media_page or page.has_player:
            return "media"
        if not words:
            return "no_text"
        if words < MIN_TEXT_WORDS:
            return "too_short"
    if _link_share(text, page.links) >= MAX_LINK_SHARE:
        return "mostly_links" if prose < MIN_PROSE_WORDS else "many_links"
    if words < SHORT_TEXT_WORDS:
        return "short"
    if prose < words * MIN_PROSE_SHARE:
        return "little_prose"
    return "readable"


def bookmark_suitability(bookmark: Bookmark, text: str) -> Optional[ReaderSuitability]:
    """Return the verdict for the text Reader View is about to show.

    None means the page was never extracted, which is a different thing from an
    extraction that failed.
    """
    stored = ReaderSuitability.from_dict(bookmark.custom_data.get(READER_SUITABILITY_KEY))
    if not text:
        if str(bookmark.extracted_text_path or "").strip():
            return failed_extraction("missing_text")
        return stored
    if not str(bookmark.extracted_text_path or "").strip():
        # A transcript someone asked for. The page verdict isn't about it.
        return ReaderSuitability("readable", count_words(text[:MAX_TEXT_CHARS]))
    return stored or assess_extraction(text)


def count_words(text: str) -> int:
    """Count words, estimating for scripts that don't put spaces between them."""
    spaced = _UNSPACED_RE.sub(" ", text)
    return len(spaced.split()) + len(_UNSPACED_RE.findall(text)) // _CHARS_PER_UNSPACED_WORD


def _prose_words(text: str) -> int:
    """Count the words that sit in real sentences rather than labels or titles."""
    total = 0
    for segment in _SEGMENT_RE.split(text):
        segment = segment.rstrip(_CLOSERS)
        if not segment:
            continue
        # Thai and its neighbors don't end a sentence with a mark.
        unspaced = len(_UNSPACED_RE.findall(segment)) > len(segment) // 2
        if segment[-1] not in _SENTENCE_ENDS and not unspaced:
            continue
        words = count_words(segment)
        if words >= MIN_SENTENCE_WORDS:
            total += words
    return total


def _link_share(text: str, links: Tuple[str, ...]) -> float:
    """Return how much of the extracted text is link text, from 0 to 1."""
    flat = " ".join(text.split())
    if not flat or not links:
        return 0.0
    covered = 0
    for label, count in Counter(links).items():
        covered += len(label) * min(count, flat.count(label))
    return min(1.0, covered / len(flat))


def _page_signals(html: str) -> _PageSignals:
    if not html:
        return _PageSignals()
    try:
        bs4 = importlib.import_module("bs4")
        soup = bs4.BeautifulSoup(html[:MAX_HTML_CHARS], "html.parser")
        # Piece by piece, since a card link holds a headline and a teaser on separate lines.
        labels = (
            " ".join(piece.split())
            for a in soup.find_all("a", limit=MAX_LINKS) for piece in a.stripped_strings
        )
        declared = soup.find("meta", attrs={"property": "og:type"})
        page_type = str(declared.get("content") or "").lower() if declared else ""
        return _PageSignals(
            asks_for_password=soup.find("input", attrs={"type": "password"}) is not None,
            has_player=(
                page_type.startswith(("video", "music"))
                or soup.find(["video", "audio"]) is not None
                or soup.find("iframe", attrs={"allowfullscreen": True}) is not None
            ),
            links=tuple(label for label in labels if len(label) >= MIN_LINK_TEXT_CHARS),
        )
    except Exception as exc:  # optional parser, untrusted page: judge the text alone
        log.debug(f"Could not read page structure for Reader View: {exc}")
        return _PageSignals()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


__all__ = [
    "FAILED",
    "MARGINAL",
    "READER_SUITABILITY_KEY",
    "REASON_STATES",
    "SUITABLE",
    "UNSUITABLE",
    "ReaderSuitability",
    "assess_extraction",
    "bookmark_suitability",
    "count_words",
    "failed_extraction",
]
