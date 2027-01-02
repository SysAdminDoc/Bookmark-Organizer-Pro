"""Judge whether extracted page text is worth opening in Reader View.

An extractor always returns something: a list of headlines, the wording around a
password box, a video caption. None of that is a failure, and none of it is an
article either. This module turns local signals into one of four states with a
short reason code, so the app can say what it actually has.

The signals are structural (length, sentences, how much of the text is links,
a password field, a player). Page wording is matched only where it cannot be an
article: a title that is nothing but an error, sign-in, bot-check or cookie
phrase, or a whole page short enough to hold nothing else. Phrases like
"cookies" or "error" appear in ordinary articles.

The same wall patterns decide whether a fetched page may replace a saved page
copy or reader text, so both paths refuse the same error pages and walls.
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
    "bot_check": UNSUITABLE,
    "cookie_wall": UNSUITABLE,
    "media": UNSUITABLE,
    "no_text": FAILED,
    "fetch_failed": FAILED,
    "error_page": FAILED,
    "no_extractor": FAILED,
    "missing_text": FAILED,
}
# A page with one of these verdicts is a wall or an error, never content, so it
# must not replace text or a page copy saved earlier.
REFUSED_REASONS = frozenset({"error_page", "sign_in", "bot_check", "cookie_wall"})

# Pages that are a wall rather than content, as (pattern, label). The labels
# are also the reasons AI tagging gives for skipping a page.
#
# An interstitial's title is essentially nothing but the wall itself, while an
# article ABOUT one of these topics carries real words around the phrase.
# Matching a bare substring cannot tell "403 Forbidden" from "The Forbidden
# City travel guide", so a title match counts only when almost nothing is left
# of it once the matched phrase and site name are removed.
WALL_PATTERNS = (
    (re.compile(r"^\s*(?:error\s+)?(?:40[13489]|429|50[023])\b"), "http-error-page"),
    (re.compile(r"\b(?:http\s+)?error\s+(?:40[13489]|429|50[023])\b"), "http-error-page"),
    (re.compile(r"\b(?:page\s+not\s+found|404\s+not\s+found)\b"), "http-error-page"),
    (re.compile(r"\b(?:40[13]\s+forbidden|access\s+denied|access\s+forbidden)\b"), "http-error-page"),
    (re.compile(r"\b(?:sign\s*in|log\s*in|login)\s+(?:to\s+continue|required)\b"), "login-wall"),
    (re.compile(r"\b(?:please\s+(?:sign|log)\s*in|authentication\s+required)\b"), "login-wall"),
    (re.compile(r"\b(?:just\s+a\s+moment|checking\s+your\s+browser|attention\s+required)\b"), "captcha"),
    (re.compile(r"\b(?:are\s+you\s+(?:a\s+)?(?:human|robot)\??|verify\s+you\s+are\s+(?:a\s+)?human)\b"), "captcha"),
    (re.compile(r"\b(?:enable\s+javascript\s+and\s+cookies|please\s+verify\s+you\s+are\s+human)\b"), "captcha"),
    # Anubis, the proof-of-work wall in front of many wikis and code forges.
    (re.compile(r"\bmaking\s+sure\s+you\W?re\s+not\s+a\s+bot\b"), "captcha"),
    (re.compile(r"\b(?:accept\s+(?:all\s+)?cookies|(?:we\s+use|this\s+site\s+uses)\s+cookies"
                r"(?:\s+to\s+[a-z\s]{0,40})?)"), "cookie-wall"),
)
_WALL_REASONS = {
    "http-error-page": "error_page",
    "login-wall": "sign_in",
    "captcha": "bot_check",
    "cookie-wall": "cookie_wall",
}
# A title still counts as an interstitial if this little survives the match.
WALL_RESIDUE_LIMIT = 12
# Page text longer than this belongs to a real page. Cookie banners and login
# footers appear on plenty of perfectly good articles.
INTERSTITIAL_TEXT_LIMIT = 800
# Site-name tails such as " - Example News" carry no meaning of their own.
_SITE_SUFFIX = re.compile(r"\s*[|\u2013\u2014-]\s*[^|\u2013\u2014-]{1,40}$")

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


def wall_label(text: str, *, require_short_residue: bool = True) -> Optional[str]:
    """The WALL_PATTERNS label this text matches, or None.

    ``require_short_residue`` is for titles, which have to be almost nothing but
    the wall phrase, because articles discuss these topics. A page body short
    enough to be an interstitial needs no such test: there is no article there
    to protect.
    """
    candidate = str(text or "").strip().lower()
    if not candidate:
        return None
    stripped = _SITE_SUFFIX.sub("", candidate) or candidate
    for pattern, label in WALL_PATTERNS:
        match = pattern.search(stripped)
        if not match:
            continue
        if not require_short_residue:
            return label
        residue = (stripped[: match.start()] + " " + stripped[match.end():])
        residue = re.sub(r"[^a-z0-9]+", " ", residue).strip()
        if len(residue) <= WALL_RESIDUE_LIMIT:
            return label
    return None


def page_wall_label(title: Optional[str] = "", text: Optional[str] = None) -> Optional[str]:
    """Why a page is a wall rather than content, as a WALL_PATTERNS label, or None.

    The title is judged on its own, and the page text only counts when there is
    barely any of it.
    """
    label = wall_label(title or "")
    if label:
        return label
    body = str(text or "").strip()
    if body and len(body) <= INTERSTITIAL_TEXT_LIMIT:
        return wall_label(body, require_short_residue=False)
    return None


def assess_extraction(text: str, html: str = "", *, media_page: bool = False,
                      title: str = "") -> ReaderSuitability:
    """Judge extracted text, using the page it came from when that is at hand.

    ``media_page`` says the address already belongs to a video, audio, or image
    site. Leave ``html`` out when a saved repair picked the text: the rest of
    the page says nothing about what the repair chose.
    """
    text = str(text or "")[:MAX_TEXT_CHARS]
    page = _page_signals(html)
    words = count_words(text)
    label = page_wall_label(title, text)
    if label:
        return ReaderSuitability(_WALL_REASONS[label], words, _now())
    return ReaderSuitability(_reason(text, words, page, media_page), words, _now())


def refused_capture(status_code: Optional[int], html: str = "") -> str:
    """Why a fetched page must not replace a saved copy, as a reason, or "".

    A reply outside 2xx is an error page whatever it says. Otherwise the page
    is judged the way Reader View judges extracted text: a wall phrase in its
    title or filling a tiny page, or a password form with little else.
    """
    if status_code is not None and not 200 <= int(status_code) < 300:
        return "error_page"
    if not html:
        return ""
    title, text = _title_and_text(html)
    label = page_wall_label(title, text)
    if label:
        return _WALL_REASONS[label]
    page = _page_signals(html)
    if (
        page.asks_for_password
        and count_words(text) < SHORT_TEXT_WORDS
        and _prose_words(text) < SIGN_IN_PROSE_WORDS
    ):
        return "sign_in"
    return ""


def _title_and_text(html: str) -> Tuple[str, str]:
    """The tab title and visible text of a page, for judging it."""
    try:
        bs4 = importlib.import_module("bs4")
        soup = bs4.BeautifulSoup(html[:MAX_HTML_CHARS], "html.parser")
        title_tag = soup.find("title")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""
        for tag in soup(["script", "style", "noscript", "title", "template"]):
            tag.decompose()
        return title, " ".join(soup.get_text(" ", strip=True).split())[:MAX_TEXT_CHARS]
    except Exception as exc:  # optional parser, untrusted page
        log.debug(f"Could not read a page to judge it: {exc}")
        return "", ""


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
    "REFUSED_REASONS",
    "SUITABLE",
    "UNSUITABLE",
    "WALL_PATTERNS",
    "ReaderSuitability",
    "assess_extraction",
    "bookmark_suitability",
    "count_words",
    "failed_extraction",
    "page_wall_label",
    "refused_capture",
    "wall_label",
]
