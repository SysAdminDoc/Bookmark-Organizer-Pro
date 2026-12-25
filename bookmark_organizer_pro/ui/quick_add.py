"""Quick-add form normalization and validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from bookmark_organizer_pro.utils.validators import validate_url


DEFAULT_CATEGORY = "Uncategorized / Needs Review"
TITLE_PLACEHOLDER = "Title (optional)"
FAVICON_PLACEHOLDER = "Favicon URL or local image path"
SUPPORTED_BOOKMARK_SCHEMES = ("http://", "https://")

LINK_ADDED = "added"
LINK_ALREADY_SAVED = "already_saved"
LINK_INVALID = "invalid"

# Anything with a scheme, or starting with www., counts as a link someone
# meant to paste. A line holding nothing but a domain counts too.
_LINK_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://\S+|(?<![\w@.])www\.\S+")
_BARE_DOMAIN_LINE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?:[/?#]\S*)?$"
)
_LEADING_PUNCTUATION = "(<[{'\"`"
_TRAILING_PUNCTUATION = ".,;:!?)]}>'\"`"
_CLOSERS = {")": "(", "]": "[", "}": "{", ">": "<"}


@dataclass(frozen=True)
class PastedLinkResult:
    """What happened to one link from a multi-link paste."""

    text: str
    status: str
    url: str = ""
    detail: str = ""
    bookmark: Any = None


@dataclass(frozen=True)
class QuickAddPayload:
    """Normalized result from the quick-add form."""

    url: str
    title: str
    category: str
    favicon_input: str = ""

    def to_dict(self, custom_favicon: str = "") -> Dict[str, str]:
        return {
            "url": self.url,
            "title": self.title,
            "category": self.category,
            "custom_favicon": custom_favicon,
        }


def pick_default_category(categories: Sequence[str]) -> str:
    """Pick the safest category default for the quick-add dialog."""
    categories = [str(category).strip() for category in (categories or []) if str(category).strip()]
    if DEFAULT_CATEGORY in categories:
        return DEFAULT_CATEGORY
    return categories[0] if categories else DEFAULT_CATEGORY


def prepare_quick_add_payload(
    *,
    url: str,
    title: str = "",
    category: str = "",
    categories: Optional[Sequence[str]] = None,
    favicon_input: str = "",
    title_placeholder_active: bool = False,
    favicon_placeholder_active: bool = False,
) -> Tuple[Optional[QuickAddPayload], str]:
    """Normalize quick-add fields and return either a payload or an error."""
    normalized_url = normalize_bookmark_url(url)
    if not normalized_url:
        return None, "Enter a bookmark URL before adding it."

    valid, error = validate_url(normalized_url)
    if not valid or not normalized_url.startswith(SUPPORTED_BOOKMARK_SCHEMES):
        return None, error or "Enter an http:// or https:// bookmark URL."

    clean_title = "" if title_placeholder_active else str(title or "").strip()
    if clean_title == TITLE_PLACEHOLDER:
        clean_title = ""

    clean_favicon = "" if favicon_placeholder_active else str(favicon_input or "").strip()
    if clean_favicon == FAVICON_PLACEHOLDER:
        clean_favicon = ""

    return QuickAddPayload(
        url=normalized_url,
        title=clean_title or normalized_url,
        category=str(category or "").strip() or pick_default_category(categories or []),
        favicon_input=clean_favicon,
    ), ""


def normalize_bookmark_url(url: str) -> str:
    """Add a web scheme to bare domains without hiding malformed input."""
    value = str(url or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = f"https://{value}"
    return value


def _trim_link(token: str) -> str:
    """Drop the punctuation that wraps a link in prose, keeping balanced brackets."""
    token = token.lstrip(_LEADING_PUNCTUATION)
    while token and token[-1] in _TRAILING_PUNCTUATION:
        opener = _CLOSERS.get(token[-1])
        if opener and token.count(opener) >= token.count(token[-1]):
            break
        token = token[:-1]
    return token


def find_pasted_links(text: str) -> List[str]:
    """Return every link-like piece of pasted text, in order, once each."""
    found: List[str] = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        tokens = [match.group(0) for match in _LINK_TOKEN.finditer(stripped)]
        if not tokens and _BARE_DOMAIN_LINE.match(_trim_link(stripped)):
            tokens = [stripped]
        for token in tokens:
            link = _trim_link(token)
            if link and link not in found:
                found.append(link)
    return found


def add_pasted_links(
    manager,
    text: str,
    *,
    category: str = "",
    categories: Optional[Sequence[str]] = None,
) -> List[PastedLinkResult]:
    """Add every good link in ``text`` with one save and report each one in paste order."""
    slots: List[Any] = []
    rows: List[Dict[str, str]] = []
    for link in find_pasted_links(text):
        payload, error = prepare_quick_add_payload(
            url=link, category=category, categories=categories,
        )
        if payload is None:
            slots.append(PastedLinkResult(link, LINK_INVALID, detail=error))
            continue
        slots.append((link, payload.url))
        rows.append({"url": payload.url, "title": payload.title, "category": payload.category})
    outcomes = iter(manager.add_bookmark_results(rows) if rows else ())
    results: List[PastedLinkResult] = []
    for slot in slots:
        if isinstance(slot, PastedLinkResult):
            results.append(slot)
            continue
        link, url = slot
        outcome = next(outcomes)
        if outcome.bookmark is None:
            results.append(PastedLinkResult(
                link, LINK_INVALID, url=url, detail="The library refused this address.",
            ))
        elif outcome.created:
            results.append(PastedLinkResult(link, LINK_ADDED, url=url, bookmark=outcome.bookmark))
        else:
            results.append(PastedLinkResult(
                link, LINK_ALREADY_SAVED, url=url, bookmark=outcome.bookmark,
            ))
    return results
