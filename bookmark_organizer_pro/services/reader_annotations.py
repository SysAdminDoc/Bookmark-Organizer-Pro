"""Reader highlight and annotation persistence."""

from __future__ import annotations

import csv
from copy import deepcopy
import hashlib
import io
import json
import os
import re
from string import Formatter
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence
from urllib.parse import quote, urlsplit, urlunsplit

from bookmark_organizer_pro import constants as app_constants
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentStore,
    require_list_document,
)
from bookmark_organizer_pro.services.private_files import replace_with_retry
from bookmark_organizer_pro.utils.runtime import csv_safe_cell
from bookmark_organizer_pro.utils.safe import safe_filename_stem


HIGHLIGHT_COLORS = {
    "yellow": "#fff3a3",
    "green": "#bbf7d0",
    "blue": "#bae6fd",
    "pink": "#fbcfe8",
}
DEFAULT_HIGHLIGHT_COLOR = "yellow"
SELECTOR_CONTEXT_CHARS = 64
MAX_ANCHOR_HISTORY = 50
ANCHOR_STATUSES = {"unverified", "anchored", "reanchored", "orphaned"}
MAX_PROVENANCE_CHARS = 20_000


def _migrate_reader_annotations_v0(document):
    """Normalize both historical annotation layouts to the canonical array."""
    if isinstance(document, dict):
        return document.get("highlights", [])
    return document


def _migrate_reader_annotations_v1(document):
    """Add W3C-style quote selectors without inventing unavailable context."""
    if not isinstance(document, list):
        return document
    migrated = []
    for raw in document:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        item.setdefault("source_sha256", "")
        item.setdefault("quote_exact", str(item.get("text") or ""))
        item.setdefault("quote_prefix", "")
        item.setdefault("quote_suffix", "")
        item.setdefault("anchor_status", "unverified")
        item.setdefault("orphan_reason", "")
        item.setdefault("anchor_history", [])
        migrated.append(item)
    return migrated


def _now() -> str:
    return datetime.now().isoformat()


def _clean_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def source_text_sha256(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _selector_context(
    source: str,
    start: int,
    end: int,
) -> tuple[str, str]:
    return (
        source[max(0, start - SELECTOR_CONTEXT_CHARS):start],
        source[end:end + SELECTOR_CONTEXT_CHARS],
    )


def _clean_digest(value: object) -> str:
    digest = str(value or "").strip().lower()
    return digest if re.fullmatch(r"[0-9a-f]{64}", digest) else ""


def _clean_anchor_history(value: object) -> List[dict]:
    if not isinstance(value, list):
        return []
    cleaned: List[dict] = []
    allowed = {
        "at",
        "action",
        "reason",
        "from_start",
        "from_end",
        "from_source_sha256",
        "to_start",
        "to_end",
        "to_source_sha256",
    }
    for raw in value[-MAX_ANCHOR_HISTORY:]:
        if not isinstance(raw, dict):
            continue
        item = {
            str(key): raw[key]
            for key in allowed
            if key in raw
        }
        for key in ("from_start", "from_end", "to_start", "to_end"):
            if key in item:
                item[key] = max(0, _clean_int(item[key]))
        for key in ("from_source_sha256", "to_source_sha256"):
            if key in item:
                item[key] = _clean_digest(item[key])
        for key in ("at", "action", "reason"):
            if key in item:
                item[key] = str(item[key])[:500]
        cleaned.append(item)
    return cleaned


def _clean_provenance(value: object) -> dict:
    """Return the bounded record of where an imported highlight came from."""
    if not isinstance(value, dict) or not value:
        return {}
    try:
        encoded = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return {}
    return deepcopy(value) if len(encoded) <= MAX_PROVENANCE_CHARS else {}


def _validate_reader_annotations(document) -> None:
    require_list_document(document)
    for raw in document:
        if not isinstance(raw, dict):
            raise ValueError("reader annotation entries must be objects")
        digest = str(raw.get("source_sha256") or "")
        if digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("reader annotation source digest is invalid")
        if len(str(raw.get("quote_prefix") or "")) > SELECTOR_CONTEXT_CHARS:
            raise ValueError("reader annotation quote prefix is too long")
        if len(str(raw.get("quote_suffix") or "")) > SELECTOR_CONTEXT_CHARS:
            raise ValueError("reader annotation quote suffix is too long")
        if raw.get("anchor_status") not in ANCHOR_STATUSES:
            raise ValueError("reader annotation anchor status is invalid")
        history = raw.get("anchor_history", [])
        if not isinstance(history, list) or len(history) > MAX_ANCHOR_HISTORY:
            raise ValueError("reader annotation anchor history is invalid")
        if not isinstance(raw.get("provenance", {}), dict):
            raise ValueError("reader annotation provenance is invalid")


def normalize_highlight_color(value: str) -> str:
    """Return one of the supported reader highlight color names."""
    color = str(value or "").strip().lower()
    if color in HIGHLIGHT_COLORS:
        return color
    for name, hex_value in HIGHLIGHT_COLORS.items():
        if color == hex_value:
            return name
    return DEFAULT_HIGHLIGHT_COLOR


# Paging for extracted text.
#
# An article or a transcript can be far larger than a tool response should be,
# and returning it whole leaves a client with no way to resume. Paging needs a
# cursor, and a cursor over text that can be recaptured underneath it needs to
# be refused rather than silently resumed at a meaningless offset.

#: Largest page a caller may ask for, and the default.
EXTRACTED_TEXT_MAX_CHARS = 20_000
#: Above this, the unpaged tool refuses and names the paging tool instead.
EXTRACTED_TEXT_INLINE_LIMIT = 20_000
_CURSOR_PREFIX = "bop.text.v1"


class ExtractedTextCursorError(ValueError):
    """A cursor does not belong to this bookmark or this version of its text."""


@dataclass(frozen=True)
class ExtractedTextPage:
    """One page of extracted text plus what a caller needs to continue."""

    content: str
    next_cursor: Optional[str]
    total_chars: int
    source_sha256: str
    start_char: int
    end_char: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _encode_text_cursor(bookmark_id: int, digest: str, offset: int) -> str:
    return f"{_CURSOR_PREFIX}:{int(bookmark_id)}:{digest[:32]}:{int(offset)}"


def _decode_text_cursor(cursor: str, bookmark_id: int, digest: str, total: int) -> int:
    """Return the offset a cursor points at, or refuse it.

    The digest is part of the cursor because extracted text can be recaptured.
    Resuming an old cursor against new text would return a page from the middle
    of something the caller never saw, with no indication anything changed.
    """
    parts = str(cursor or "").split(":")
    if len(parts) != 4 or parts[0] != _CURSOR_PREFIX:
        raise ExtractedTextCursorError("cursor is not a valid extracted-text cursor")
    _prefix, raw_id, raw_digest, raw_offset = parts
    try:
        cursor_id = int(raw_id)
        offset = int(raw_offset)
    except ValueError as exc:
        raise ExtractedTextCursorError("cursor is malformed") from exc
    if cursor_id != int(bookmark_id):
        raise ExtractedTextCursorError(
            f"cursor belongs to bookmark {cursor_id}, not {int(bookmark_id)}"
        )
    if raw_digest != digest[:32]:
        raise ExtractedTextCursorError(
            "the extracted text changed since this cursor was issued; "
            "start again with no cursor"
        )
    if offset < 0 or offset > total:
        raise ExtractedTextCursorError("cursor is outside the extracted text")
    return offset


def _paragraph_break(text: str, start: int, end: int) -> int:
    """The best place to cut between start and end, snapping to a paragraph.

    Falls back to a line break, then to the hard limit. Without that last
    fallback a single paragraph longer than a page would never advance.
    """
    window = text[start:end]
    for separator in ("\n\n", "\r\n\r\n", "\n"):
        cut = window.rfind(separator)
        if cut > 0:
            return start + cut + len(separator)
    return end


def paginate_extracted_text(
    text: str,
    *,
    bookmark_id: int,
    cursor: str = "",
    max_chars: int = EXTRACTED_TEXT_MAX_CHARS,
) -> ExtractedTextPage:
    """Return one paragraph-aligned page of ``text`` and a cursor for the next."""
    body = str(text or "")
    total = len(body)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    limit = max(1, min(int(max_chars or EXTRACTED_TEXT_MAX_CHARS), EXTRACTED_TEXT_MAX_CHARS))
    start = _decode_text_cursor(cursor, bookmark_id, digest, total) if cursor else 0

    if start >= total:
        return ExtractedTextPage("", None, total, digest, total, total)
    end = min(start + limit, total)
    if end < total:
        end = _paragraph_break(body, start, end)
    return ExtractedTextPage(
        content=body[start:end],
        next_cursor=_encode_text_cursor(bookmark_id, digest, end) if end < total else None,
        total_chars=total,
        source_sha256=digest,
        start_char=start,
        end_char=end,
    )


def read_extracted_text(bookmark: Bookmark) -> str:
    """Read extracted text for a bookmark, returning an empty string on failure."""
    paths = [
        str(bookmark.extracted_text_path or ""),
        str(getattr(bookmark, "youtube_transcript_path", "") or ""),
    ]
    for path_value in paths:
        if not path_value:
            continue
        try:
            text_path = Path(path_value).expanduser().resolve()
            if not text_path.is_relative_to(app_constants.APP_DIR.resolve()):
                log.warning(f"Refusing derived text outside app data for bookmark {bookmark.id}")
                continue
            return text_path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning(f"Could not read derived text for bookmark {bookmark.id}: {exc}")
    return ""


def _safe_filename_stem(value: str) -> str:
    return safe_filename_stem(value, max_length=100)


def _markdown_quote(text: str) -> List[str]:
    lines = str(text or "").splitlines() or [""]
    return [f"> {line}" if line else ">" for line in lines]


# Readwise's Daily Review resurfaces on recall probability rather than card
# grading, because a highlight has no answer to score. Soon/Later/Someday are
# the reader-facing choice; the numbers are the half-lives behind them.
REVIEW_PACES = {"soon": 7.0, "later": 14.0, "someday": 28.0}
DEFAULT_HALF_LIFE_DAYS = REVIEW_PACES["later"]
MIN_HALF_LIFE_DAYS = 1.0
MAX_HALF_LIFE_DAYS = 365.0
RECALL_DUE_THRESHOLD = 0.5


def _clean_half_life(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number <= 0:
        return 0.0
    return max(MIN_HALF_LIFE_DAYS, min(MAX_HALF_LIFE_DAYS, number))


def _clean_weight(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    return max(0.25, min(4.0, number))


def _parse_review_time(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for candidate in (text, text.replace("Z", "+00:00")):
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _last_surfaced_at(highlight: "ReaderHighlight") -> Optional[datetime]:
    """When this highlight was last put in front of the reader, or None.

    None means never, which is always due. A record written by the previous
    SM-2 scheduler has no such timestamp, so it is reconstructed from that
    scheduler's own next-review date and interval and the old cadence carries
    over intact.
    """
    direct = _parse_review_time(getattr(highlight, "sr_last_seen", ""))
    if direct is not None:
        return direct
    legacy_due = _parse_review_time(getattr(highlight, "sr_next_review", ""))
    interval = max(0, int(getattr(highlight, "sr_interval", 0) or 0))
    if legacy_due is not None and interval:
        return legacy_due - timedelta(days=interval)
    return None


def _own_half_life(highlight: "ReaderHighlight") -> float:
    """Half-life in days before the source weight, migrating an SM-2 record.

    Older highlights carry only an SM-2 interval and ease. That interval is
    already an estimate of how long recall lasts, so it seeds the half-life
    directly and no review history is lost.
    """
    return (
        _clean_half_life(highlight.sr_half_life)
        or _clean_half_life(highlight.sr_interval)
        or DEFAULT_HALF_LIFE_DAYS
    )


def _effective_half_life(highlight: "ReaderHighlight") -> float:
    """Half-life in days with the weight of the highlight's source applied."""
    weighted = _own_half_life(highlight) * _clean_weight(highlight.sr_weight)
    return max(MIN_HALF_LIFE_DAYS, min(MAX_HALF_LIFE_DAYS, weighted))


def review_interval_days(highlight: "ReaderHighlight") -> int:
    """Whole days between seeing a highlight and it coming back."""
    return max(1, round(_effective_half_life(highlight)))


def review_pace(highlight: "ReaderHighlight") -> str:
    """The named pace a highlight is on, or nothing when answers have moved it."""
    own = _own_half_life(highlight)
    return next((name for name, days in REVIEW_PACES.items() if days == own), "")


def _keep_next_date(highlight: "ReaderHighlight") -> None:
    """Match the stored interval and next date to the half-life.

    The highlight list and older versions read these two instead of working
    out recall. A highlight nobody has seen yet has no next date.
    """
    seen = _last_surfaced_at(highlight)
    if seen is None:
        return
    highlight.sr_last_seen = highlight.sr_last_seen or seen.isoformat()
    highlight.sr_interval = review_interval_days(highlight)
    highlight.sr_next_review = (
        (seen + timedelta(days=highlight.sr_interval)).date().isoformat()
    )


@dataclass
class ReaderHighlight:
    """A selected text range with optional reader notes."""

    id: str
    bookmark_id: int
    char_start: int
    char_end: int
    text: str
    source_sha256: str = ""
    quote_exact: str = ""
    quote_prefix: str = ""
    quote_suffix: str = ""
    anchor_status: str = "unverified"
    orphan_reason: str = ""
    anchor_history: List[dict] = field(default_factory=list)
    color: str = DEFAULT_HIGHLIGHT_COLOR
    note: str = ""
    tags: List[str] = field(default_factory=list)
    created_at: str = ""
    modified_at: str = ""
    sr_interval: int = 0
    sr_repetitions: int = 0
    sr_ease: float = 2.5
    sr_next_review: str = ""
    # Resurfacing state. Highlights are not flashcards: there is no right
    # answer to grade, so recall decays with time and a highlight comes back
    # when the estimated chance of remembering it falls to half.
    sr_half_life: float = 0.0
    sr_last_seen: str = ""
    sr_weight: float = 1.0
    # What an import carried that this record has no field of its own for.
    provenance: dict = field(default_factory=dict)

    @property
    def color_hex(self) -> str:
        return HIGHLIGHT_COLORS[self.color]

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["color"] = normalize_highlight_color(payload.get("color", ""))
        payload["source_sha256"] = _clean_digest(payload.get("source_sha256"))
        payload["quote_exact"] = str(
            payload.get("quote_exact") or payload.get("text") or ""
        )
        payload["text"] = payload["quote_exact"]
        payload["quote_prefix"] = str(payload.get("quote_prefix") or "")[
            -SELECTOR_CONTEXT_CHARS:
        ]
        payload["quote_suffix"] = str(payload.get("quote_suffix") or "")[
            :SELECTOR_CONTEXT_CHARS
        ]
        if payload.get("anchor_status") not in ANCHOR_STATUSES:
            payload["anchor_status"] = "unverified"
        payload["orphan_reason"] = str(payload.get("orphan_reason") or "")[:500]
        payload["anchor_history"] = _clean_anchor_history(
            payload.get("anchor_history")
        )
        provenance = _clean_provenance(payload.pop("provenance", None))
        if provenance:
            payload["provenance"] = provenance
        return payload

    @classmethod
    def from_dict(cls, data: dict) -> "ReaderHighlight":
        now = _now()
        start = max(0, _clean_int(data.get("char_start")))
        end = max(start, _clean_int(data.get("char_end"), start))
        exact = str(data.get("quote_exact") or data.get("text") or "")
        digest = _clean_digest(data.get("source_sha256"))
        status = str(data.get("anchor_status") or "unverified")
        if status not in ANCHOR_STATUSES or (not digest and status != "orphaned"):
            status = "unverified"
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex),
            bookmark_id=_clean_int(data.get("bookmark_id")),
            char_start=start,
            char_end=end,
            text=exact,
            source_sha256=digest,
            quote_exact=exact,
            quote_prefix=str(data.get("quote_prefix") or "")[
                -SELECTOR_CONTEXT_CHARS:
            ],
            quote_suffix=str(data.get("quote_suffix") or "")[
                :SELECTOR_CONTEXT_CHARS
            ],
            anchor_status=status,
            orphan_reason=str(data.get("orphan_reason") or "")[:500],
            anchor_history=_clean_anchor_history(data.get("anchor_history")),
            color=normalize_highlight_color(str(data.get("color") or "")),
            note=str(data.get("note") or ""),
            tags=[str(tag).strip() for tag in data.get("tags", []) if str(tag).strip()]
            if isinstance(data.get("tags", []), (list, tuple, set))
            else [],
            created_at=str(data.get("created_at") or now),
            modified_at=str(data.get("modified_at") or data.get("created_at") or now),
            sr_interval=_clean_int(data.get("sr_interval")),
            sr_repetitions=_clean_int(data.get("sr_repetitions")),
            sr_ease=float(data.get("sr_ease", 2.5) or 2.5),
            sr_next_review=str(data.get("sr_next_review") or ""),
            sr_half_life=_clean_half_life(data.get("sr_half_life")),
            sr_last_seen=str(data.get("sr_last_seen") or ""),
            sr_weight=_clean_weight(data.get("sr_weight")),
            provenance=_clean_provenance(data.get("provenance")),
        )


def _anchor_event(
    highlight: ReaderHighlight,
    *,
    action: str,
    to_start: int | None = None,
    to_end: int | None = None,
    to_digest: str = "",
    reason: str = "",
) -> dict:
    event = {
        "at": _now(),
        "action": str(action)[:80],
        "from_start": highlight.char_start,
        "from_end": highlight.char_end,
        "from_source_sha256": highlight.source_sha256,
    }
    if to_start is not None:
        event["to_start"] = int(to_start)
    if to_end is not None:
        event["to_end"] = int(to_end)
    if to_digest:
        event["to_source_sha256"] = to_digest
    if reason:
        event["reason"] = str(reason)[:500]
    return event


def _append_anchor_event(highlight: ReaderHighlight, event: dict) -> None:
    highlight.anchor_history = _clean_anchor_history(
        [*highlight.anchor_history, event]
    )


def _orphan_highlight(
    highlight: ReaderHighlight,
    *,
    reason: str,
    current_digest: str = "",
) -> tuple[ReaderHighlight, bool]:
    if (
        highlight.anchor_status == "orphaned"
        and highlight.orphan_reason == reason
    ):
        return highlight, False
    _append_anchor_event(
        highlight,
        _anchor_event(
            highlight,
            action="orphaned",
            to_digest=current_digest,
            reason=reason,
        ),
    )
    highlight.anchor_status = "orphaned"
    highlight.orphan_reason = reason
    highlight.modified_at = _now()
    return highlight, True


def _quote_occurrences(source: str, exact: str, *, limit: int = 1001) -> List[int]:
    offsets: List[int] = []
    cursor = 0
    while len(offsets) < limit:
        found = source.find(exact, cursor)
        if found < 0:
            break
        offsets.append(found)
        cursor = found + 1
    return offsets


def _quote_spans(source: str, exact: str, *, limit: int = 1001) -> List[tuple[int, int]]:
    """Find a quote, letting whitespace differ only when nothing matches exactly.

    A browser puts a blank line between selected paragraphs where extracted
    text has a single newline, so a passage captured there never matches as is.
    """
    offsets = _quote_occurrences(source, exact, limit=limit)
    if offsets:
        return [(start, start + len(exact)) for start in offsets]
    words = exact.split()
    if len(words) < 2:
        return []
    pattern = re.compile(r"\s+".join(re.escape(word) for word in words))
    return [match.span() for match in islice(pattern.finditer(source), limit)]


def _unspaced(text: str) -> str:
    return "".join(str(text or "").split())


def reconcile_highlight_anchor(
    highlight: ReaderHighlight,
    source_text: str,
) -> tuple[ReaderHighlight, bool]:
    """Resolve one quote selector against current source text deterministically."""
    resolved = deepcopy(highlight)
    source = str(source_text or "")
    exact = str(resolved.quote_exact or resolved.text or "")
    resolved.quote_exact = exact
    resolved.text = exact
    if not source:
        if not resolved.source_sha256 and resolved.anchor_status == "unverified":
            # Captured before any text was extracted, so nothing has been lost.
            return resolved, False
        return _orphan_highlight(
            resolved,
            reason="source text is unavailable",
        )
    current_digest = source_text_sha256(source)
    start = resolved.char_start
    end = resolved.char_end
    offsets_match = (
        0 <= start < end <= len(source)
        and source[start:end] == exact
    )
    if resolved.source_sha256 == current_digest:
        if not offsets_match:
            return _orphan_highlight(
                resolved,
                reason="stored offsets do not match the unchanged source",
                current_digest=current_digest,
            )
        was_orphaned = resolved.anchor_status == "orphaned"
        changed = (
            resolved.anchor_status != "anchored"
            or bool(resolved.orphan_reason)
        )
        if was_orphaned:
            _append_anchor_event(
                resolved,
                _anchor_event(
                    resolved,
                    action="anchor-restored",
                    to_start=start,
                    to_end=end,
                    to_digest=current_digest,
                ),
            )
        resolved.anchor_status = "anchored"
        resolved.orphan_reason = ""
        if changed:
            resolved.modified_at = _now()
        return resolved, changed

    if not resolved.source_sha256 and offsets_match:
        prefix, suffix = _selector_context(source, start, end)
        _append_anchor_event(
            resolved,
            _anchor_event(
                resolved,
                action="legacy-anchor-migrated",
                to_start=start,
                to_end=end,
                to_digest=current_digest,
            ),
        )
        resolved.source_sha256 = current_digest
        resolved.quote_prefix = prefix
        resolved.quote_suffix = suffix
        resolved.anchor_status = "anchored"
        resolved.orphan_reason = ""
        resolved.modified_at = _now()
        return resolved, True

    if not exact:
        return _orphan_highlight(
            resolved,
            reason="exact quote selector is empty",
            current_digest=current_digest,
        )
    occurrences = _quote_spans(source, exact)
    if not occurrences:
        return _orphan_highlight(
            resolved,
            reason="exact quote was not found in the current source",
            current_digest=current_digest,
        )
    candidates = occurrences
    if len(candidates) > 1:
        # Spacing around the quote is compared as loosely as the quote itself.
        prefix_key = _unspaced(resolved.quote_prefix)
        suffix_key = _unspaced(resolved.quote_suffix)
        reach = 4 * SELECTOR_CONTEXT_CHARS
        contextual = []
        for candidate_start, candidate_end in candidates:
            before = _unspaced(source[max(0, candidate_start - reach):candidate_start])
            after = _unspaced(source[candidate_end:candidate_end + reach])
            if before.endswith(prefix_key) and after.startswith(suffix_key):
                contextual.append((candidate_start, candidate_end))
        candidates = contextual
    if len(candidates) != 1:
        return _orphan_highlight(
            resolved,
            reason="exact quote has multiple possible matches",
            current_digest=current_digest,
        )

    new_start, new_end = candidates[0]
    resolved.quote_exact = resolved.text = source[new_start:new_end]
    prefix, suffix = _selector_context(source, new_start, new_end)
    _append_anchor_event(
        resolved,
        _anchor_event(
            resolved,
            action="automatic-reanchor",
            to_start=new_start,
            to_end=new_end,
            to_digest=current_digest,
        ),
    )
    resolved.char_start = new_start
    resolved.char_end = new_end
    resolved.source_sha256 = current_digest
    resolved.quote_prefix = prefix
    resolved.quote_suffix = suffix
    resolved.anchor_status = "reanchored"
    resolved.orphan_reason = ""
    resolved.modified_at = _now()
    return resolved, True


class ReaderAnnotationStore:
    """Persisted reader highlight CRUD."""

    def __init__(self, filepath: Path | None = None):
        self.filepath = Path(filepath) if filepath is not None else app_constants.READER_ANNOTATIONS_FILE
        self._lock = threading.RLock()
        self._store = AtomicDocumentStore(
            self.filepath,
            schema="bookmark-organizer-pro/reader-annotations",
            current_version=2,
            default_factory=list,
            migrations={
                0: _migrate_reader_annotations_v0,
                1: _migrate_reader_annotations_v1,
            },
            validator=_validate_reader_annotations,
        )
        self._revision = 0
        self._highlights: Dict[str, ReaderHighlight] = {}
        self._committed_highlights: Dict[str, ReaderHighlight] = {}
        self._load()

    @property
    def storage_status(self):
        return self._store.status

    def _load(self) -> None:
        data = self._store.load()
        self._revision = self._store.revision
        items = data.get("highlights", []) if isinstance(data, dict) else data
        with self._lock:
            self._highlights = {}
            for item in items if isinstance(items, list) else []:
                if not isinstance(item, dict):
                    continue
                try:
                    highlight = ReaderHighlight.from_dict(item)
                    self._highlights[highlight.id] = highlight
                except Exception as exc:
                    log.warning(f"Bad reader annotation entry: {exc}")
            self._committed_highlights = deepcopy(self._highlights)

    def _save(self) -> None:
        with self._lock:
            highlights = sorted(
                self._highlights.values(),
                key=lambda item: (item.bookmark_id, item.char_start, item.created_at),
            )
            payload = [item.to_dict() for item in highlights]
            try:
                revision = self._store.save(payload, expected_revision=self._revision)
            except Exception:
                self._highlights = deepcopy(self._committed_highlights)
                raise
            self._revision = revision
            self._committed_highlights = deepcopy(self._highlights)

    def add_from_text(
        self,
        bookmark_id: int,
        text: str,
        char_start: int,
        char_end: int,
        color: str = DEFAULT_HIGHLIGHT_COLOR,
        note: str = "",
    ) -> ReaderHighlight:
        source = str(text or "")
        start = _clean_int(char_start)
        end = _clean_int(char_end)
        if start < 0 or end <= start or end > len(source):
            raise ValueError("highlight range is outside the extracted text")
        selected = source[start:end]
        if not selected.strip():
            raise ValueError("highlight selection cannot be blank")
        prefix, suffix = _selector_context(source, start, end)
        now = _now()
        with self._lock:
            weights = [
                item.sr_weight for item in self._highlights.values()
                if item.bookmark_id == int(bookmark_id)
            ]
        highlight = ReaderHighlight(
            id=uuid.uuid4().hex,
            bookmark_id=int(bookmark_id),
            char_start=start,
            char_end=end,
            text=selected,
            source_sha256=source_text_sha256(source),
            quote_exact=selected,
            quote_prefix=prefix,
            quote_suffix=suffix,
            anchor_status="anchored",
            color=normalize_highlight_color(color),
            note=str(note or ""),
            created_at=now,
            modified_at=now,
            sr_weight=weights[0] if weights else 1.0,
        )
        with self._lock:
            self._highlights[highlight.id] = highlight
            self._save()
            return deepcopy(highlight)

    def add_for_bookmark(
        self,
        bookmark: Bookmark,
        char_start: int,
        char_end: int,
        color: str = DEFAULT_HIGHLIGHT_COLOR,
        note: str = "",
    ) -> ReaderHighlight:
        text = read_extracted_text(bookmark)
        if not text:
            raise ValueError("bookmark has no extracted text")
        return self.add_from_text(int(bookmark.id), text, char_start, char_end, color=color, note=note)

    def list_for_bookmark(self, bookmark_id: int) -> List[ReaderHighlight]:
        bid = int(bookmark_id)
        with self._lock:
            items = deepcopy([item for item in self._highlights.values() if item.bookmark_id == bid])
        return sorted(items, key=lambda item: (item.char_start, item.created_at))

    def delete_for_bookmark(self, bookmark_id: int) -> int:
        """Delete every highlight owned by one permanently purged bookmark."""
        bid = int(bookmark_id)
        with self._lock:
            removed = [
                highlight_id
                for highlight_id, item in self._highlights.items()
                if item.bookmark_id == bid
            ]
            for highlight_id in removed:
                self._highlights.pop(highlight_id, None)
            if removed:
                self._save()
        return len(removed)

    def reconcile_for_bookmark(
        self,
        bookmark_id: int,
        source_text: str,
        *,
        persist: bool = True,
    ) -> List[ReaderHighlight]:
        """Re-anchor every highlight for one bookmark and persist state changes."""
        bid = int(bookmark_id)
        changed = False
        items: List[ReaderHighlight] = []
        with self._lock:
            for highlight_id, current in list(self._highlights.items()):
                if current.bookmark_id != bid:
                    continue
                resolved, item_changed = reconcile_highlight_anchor(
                    current,
                    source_text,
                )
                if item_changed and persist:
                    self._highlights[highlight_id] = resolved
                    changed = True
                items.append(resolved)
            if changed and persist:
                self._save()
        return sorted(items, key=lambda item: (item.char_start, item.created_at))

    def relink(
        self,
        highlight_id: str,
        source_text: str,
        char_start: int,
        char_end: int,
    ) -> Optional[ReaderHighlight]:
        """Manually relink an orphan while preserving its identity and metadata."""
        source = str(source_text or "")
        start = _clean_int(char_start)
        end = _clean_int(char_end)
        if start < 0 or end <= start or end > len(source):
            raise ValueError("highlight range is outside the extracted text")
        selected = source[start:end]
        if not selected.strip():
            raise ValueError("highlight selection cannot be blank")
        with self._lock:
            highlight = self._highlights.get(str(highlight_id))
            if highlight is None:
                return None
            if highlight.anchor_status != "orphaned":
                raise ValueError("only orphaned highlights can be relinked")
            digest = source_text_sha256(source)
            prefix, suffix = _selector_context(source, start, end)
            _append_anchor_event(
                highlight,
                _anchor_event(
                    highlight,
                    action="manual-relink",
                    to_start=start,
                    to_end=end,
                    to_digest=digest,
                ),
            )
            highlight.char_start = start
            highlight.char_end = end
            highlight.text = selected
            highlight.source_sha256 = digest
            highlight.quote_exact = selected
            highlight.quote_prefix = prefix
            highlight.quote_suffix = suffix
            highlight.anchor_status = "reanchored"
            highlight.orphan_reason = ""
            highlight.modified_at = _now()
            self._save()
            return deepcopy(highlight)

    def list_all(self) -> List[ReaderHighlight]:
        with self._lock:
            items = deepcopy(list(self._highlights.values()))
        return sorted(items, key=lambda item: (item.bookmark_id, item.char_start, item.created_at))

    def get(self, highlight_id: str) -> Optional[ReaderHighlight]:
        with self._lock:
            highlight = self._highlights.get(str(highlight_id))
            return deepcopy(highlight) if highlight is not None else None

    def delete(self, highlight_id: str) -> bool:
        return self.delete_and_return(highlight_id) is not None

    def delete_and_return(self, highlight_id: str) -> Optional[ReaderHighlight]:
        """Delete one highlight and return an exact session-safe copy for undo."""
        with self._lock:
            highlight = self._highlights.pop(str(highlight_id), None)
            if highlight is None:
                return None
            deleted = deepcopy(highlight)
            self._save()
            return deleted

    def restore(self, highlight: ReaderHighlight) -> bool:
        """Restore a previously deleted highlight without changing its identity or metadata."""
        if not isinstance(highlight, ReaderHighlight):
            raise TypeError("highlight must be a ReaderHighlight")
        restored = deepcopy(highlight)
        with self._lock:
            if restored.id in self._highlights:
                return False
            self._highlights[restored.id] = restored
            self._save()
            return True

    def add_many(self, highlights: Iterable[ReaderHighlight]) -> int:
        """Add imported highlights in one save, never replacing an existing ID."""
        with self._lock:
            added = 0
            for highlight in highlights:
                if highlight.id in self._highlights:
                    continue
                self._highlights[highlight.id] = deepcopy(highlight)
                added += 1
            if added:
                self._save()
            return added

    def set_note(self, highlight_id: str, note: str) -> bool:
        with self._lock:
            highlight = self._highlights.get(str(highlight_id))
            if highlight is None:
                return False
            highlight.note = str(note or "")
            highlight.modified_at = _now()
            self._save()
            return True

    def recall_probability(self, highlight: ReaderHighlight, now: Optional[datetime] = None) -> float:
        """Estimated chance the reader still remembers this highlight."""
        now = now or datetime.now()
        seen = _last_surfaced_at(highlight)
        if seen is None:
            # Never surfaced, so there is nothing to have forgotten yet and the
            # highlight is due on its first pass.
            return 0.0
        half_life = _effective_half_life(highlight)
        elapsed_days = max(0.0, (now - seen).total_seconds() / 86400.0)
        return 2.0 ** (-elapsed_days / half_life) if half_life > 0 else 0.0

    def due_for_review(
        self,
        today: Optional[datetime] = None,
        *,
        bookmark_ids: Optional[Iterable[int]] = None,
    ) -> List[ReaderHighlight]:
        """Return highlights whose recall has decayed to even odds or worse.

        A highlight never surfaced before is always due; after that it comes
        back when the estimated chance of recall reaches 50 percent, which is
        what the half-life encodes. ``bookmark_ids`` leaves out highlights of
        any other bookmark, such as one that is in Trash.
        """
        now = today or datetime.now()
        wanted = None if bookmark_ids is None else set(bookmark_ids)
        with self._lock:
            due = [
                h for h in self._highlights.values()
                if (wanted is None or h.bookmark_id in wanted)
                and self.recall_probability(h, now) <= RECALL_DUE_THRESHOLD
            ]
            ranked = sorted(
                deepcopy(due),
                key=lambda h: (self.recall_probability(h, now), h.created_at),
            )
        return ranked

    def set_review_pace(self, highlight_id: str, pace: str) -> bool:
        """Choose how often a highlight resurfaces: soon, later, or someday."""
        key = str(pace or "").strip().lower()
        if key not in REVIEW_PACES:
            raise ValueError(f"Unknown review pace {pace!r}; choose from {', '.join(REVIEW_PACES)}")
        with self._lock:
            highlight = self._highlights.get(str(highlight_id))
            if highlight is None:
                return False
            highlight.sr_half_life = float(REVIEW_PACES[key])
            if not highlight.sr_last_seen:
                highlight.sr_last_seen = _now()
            _keep_next_date(highlight)
            highlight.modified_at = _now()
            self._save()
            return True

    def set_source_weight(self, highlight_id: str, weight: float) -> bool:
        """Up- or down-weight the source of a highlight, as Readwise's review does.

        A weight above 1 stretches the half-life so highlights return less
        often; below 1 brings them back sooner. It covers every highlight on
        the same bookmark, and the ones made there later.
        """
        with self._lock:
            chosen = self._highlights.get(str(highlight_id))
            if chosen is None:
                return False
            for highlight in self._highlights.values():
                if highlight.bookmark_id != chosen.bookmark_id:
                    continue
                # An older record's half-life comes from its interval, which is
                # about to change with the weight, so write it down first.
                highlight.sr_half_life = _own_half_life(highlight)
                highlight.sr_weight = _clean_weight(weight)
                _keep_next_date(highlight)
                highlight.modified_at = _now()
            self._save()
            return True

    def record_review(self, highlight_id: str, quality: int, now: Optional[datetime] = None) -> bool:
        """Record that a highlight was resurfaced. quality: 0-5, kept for compatibility.

        The 0-5 scale predates this scheduler and is still accepted by the CLI
        and MCP tools. It now adjusts the half-life instead of an SM-2 interval:
        a confident recall stretches it, a failed one collapses it.
        """
        quality = max(0, min(5, int(quality)))
        stamp = now or datetime.now()
        with self._lock:
            h = self._highlights.get(str(highlight_id))
            if h is None:
                return False

            half_life = _own_half_life(h)
            if quality < 3:
                half_life = MIN_HALF_LIFE_DAYS
                h.sr_repetitions = 0
            else:
                # 3 holds the pace, 4 and 5 stretch it progressively.
                half_life = min(MAX_HALF_LIFE_DAYS, half_life * (1.0 + 0.5 * (quality - 3)))
                h.sr_repetitions += 1

            h.sr_half_life = max(MIN_HALF_LIFE_DAYS, half_life)
            h.sr_last_seen = stamp.isoformat()
            _keep_next_date(h)
            h.modified_at = _now()
            self._save()
            return True

    def undo_review(self, before: ReaderHighlight) -> bool:
        """Put a highlight's schedule back to the copy taken before a review."""
        with self._lock:
            highlight = self._highlights.get(before.id)
            if highlight is None:
                return False
            highlight.sr_half_life = before.sr_half_life
            highlight.sr_last_seen = before.sr_last_seen
            highlight.sr_repetitions = before.sr_repetitions
            highlight.sr_interval = before.sr_interval
            highlight.sr_next_review = before.sr_next_review
            highlight.modified_at = _now()
            self._save()
            return True


def render_highlights_markdown(bookmark: Bookmark, highlights: Iterable[ReaderHighlight]) -> str:
    """Render bookmark reader highlights as Markdown."""
    lines = [
        f"# Reader highlights: {bookmark.title or bookmark.url}",
        "",
        f"> {bookmark.url}",
        "",
        f"Bookmark ID: {bookmark.id}",
        "",
        "## Highlights",
        "",
    ]
    items = list(highlights)
    if not items:
        lines.append("(none)")
        return "\n".join(lines).rstrip() + "\n"
    for index, item in enumerate(items, start=1):
        lines.extend(
            [
                f"### Highlight {index}",
                "",
                f"- Color: {item.color}",
                f"- Range: {item.char_start}-{item.char_end}",
                f"- Anchor: {item.anchor_status}"
                + (f" ({item.orphan_reason})" if item.orphan_reason else ""),
                f"- Source SHA-256: {item.source_sha256 or 'unverified'}",
                "",
            ]
        )
        lines.extend(_markdown_quote(item.text))
        lines.append("")
        if item.note:
            lines.extend(["Note:", "", item.note, ""])
    return "\n".join(lines).rstrip() + "\n"


def export_bookmark_highlights(
    bookmark: Bookmark,
    highlights: Iterable[ReaderHighlight],
    output_dir: Path | None = None,
) -> Path:
    """Export one bookmark's reader highlights to a Markdown file."""
    out_dir = Path(output_dir) if output_dir is not None else app_constants.EXPORTS_DIR / "reader-highlights"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename_stem(f"{bookmark.id}-{bookmark.title or bookmark.url}-highlights")
    out_path = out_dir / f"{stem}.md"
    out_path.write_text(render_highlights_markdown(bookmark, highlights), encoding="utf-8")
    return out_path


ANNOTATION_EXPORT_SCHEMA = "bookmark-organizer-pro/annotations-v2"
LEGACY_ANNOTATION_EXPORT_SCHEMA = "bookmark-organizer-pro/annotations-v1"
DEFAULT_ANNOTATION_FIELDS = (
    "document_id",
    "document_title",
    "document_url",
    "document_category",
    "document_tags",
    "document_notes",
    "document_created_at",
    "document_modified_at",
    "highlight_id",
    "highlight_start",
    "highlight_end",
    "highlight_text",
    "highlight_color",
    "highlight_tags",
    "highlight_note",
    "highlight_created_at",
    "highlight_modified_at",
    "highlight_anchor_status",
    "highlight_orphan_reason",
    "highlight_source_sha256",
    "highlight_quote_exact",
    "highlight_quote_prefix",
    "highlight_quote_suffix",
    "highlight_anchor_history",
    "highlight_provenance",
    "review_interval",
    "review_repetitions",
    "review_ease",
    "review_next",
    "review_half_life",
    "review_last_seen",
    "review_weight",
    "source_link",
)

# Format name to file extension, shared by the CLI and the export dialogs.
ANNOTATION_EXPORT_FORMATS = {
    "markdown": ".md",
    "csv": ".csv",
    "json": ".json",
    "jsonld": ".jsonld",
}


def annotation_format_for_path(path: str | Path) -> str:
    """Pick the export format a file name asks for; Markdown when it names none."""
    suffix = Path(path).suffix.lower()
    for name, extension in ANNOTATION_EXPORT_FORMATS.items():
        if suffix == extension:
            return name
    return "markdown"


@dataclass(frozen=True)
class AnnotationExportTemplate:
    """Validated, data-only annotation export template.

    Templates are JSON documents; no expressions or code are evaluated. CSV and
    JSON templates select/order fields. Markdown templates additionally support
    ``document_header`` and ``highlight`` format strings using the same fields.
    """

    format: str = "markdown"
    fields: tuple[str, ...] = DEFAULT_ANNOTATION_FIELDS
    document_header: str = "# {document_title}\n\nSource: {document_url}\n"
    highlight: str = (
        "## {highlight_text}\n\n"
        "- Color: {highlight_color}\n"
        "- Tags: {highlight_tags}\n"
        "- Anchor: {highlight_anchor_status} {highlight_orphan_reason}\n"
        "- Review: {review_repetitions} repetitions; next {review_next}\n"
        "- Stable source: {source_link}\n\n"
        "{highlight_note}\n"
    )

    @classmethod
    def load(cls, path: str | Path | None = None, *, output_format: str | None = None):
        payload: dict = {}
        if path is not None:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("annotation export template must be a JSON object")
            payload = raw
        fmt = str(output_format or payload.get("format") or "markdown").strip().lower()
        if fmt not in ANNOTATION_EXPORT_FORMATS:
            raise ValueError(
                "annotation export format must be markdown, csv, json, or jsonld"
            )
        if fmt == "jsonld" and path is not None:
            raise ValueError("JSON-LD exports have a fixed layout and take no template")
        raw_fields = payload.get("fields", DEFAULT_ANNOTATION_FIELDS)
        if not isinstance(raw_fields, list) and raw_fields is not DEFAULT_ANNOTATION_FIELDS:
            raise ValueError("annotation export template fields must be a list")
        fields = tuple(str(item) for item in raw_fields)
        unknown = sorted(set(fields) - set(DEFAULT_ANNOTATION_FIELDS))
        if unknown:
            raise ValueError(f"unknown annotation export fields: {', '.join(unknown)}")
        if not fields:
            raise ValueError("annotation export template must select at least one field")
        document_header = str(payload.get("document_header", cls.document_header))
        highlight = str(payload.get("highlight", cls.highlight))
        for value in (document_header, highlight):
            if len(value) > 20_000:
                raise ValueError("annotation template strings must be at most 20000 characters")
            for _literal, field_name, format_spec, conversion in Formatter().parse(value):
                if field_name and field_name not in DEFAULT_ANNOTATION_FIELDS:
                    raise ValueError(f"unknown or unsafe annotation template field: {field_name}")
                if format_spec or conversion:
                    raise ValueError("annotation template conversions and format specifications are not allowed")
        return cls(
            format=fmt,
            fields=fields,
            document_header=document_header,
            highlight=highlight,
        )


class _BlankFormatDict(dict):
    def __missing__(self, key):
        return ""


def _parse_export_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid changed-since timestamp: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_changed_since(item: ReaderHighlight, cutoff: datetime | None) -> bool:
    if cutoff is None:
        return True
    value = item.modified_at or item.created_at
    try:
        changed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return False
    if changed.tzinfo is None:
        changed = changed.replace(tzinfo=timezone.utc)
    return changed.astimezone(timezone.utc) >= cutoff


def annotation_export_records(
    bookmarks: Iterable[Bookmark],
    highlights: Iterable[ReaderHighlight],
    *,
    changed_since: str | None = None,
) -> List[dict]:
    """Return deterministic, flat records suitable for Markdown/CSV/JSON."""
    bookmark_map = {int(bookmark.id): bookmark for bookmark in bookmarks}
    cutoff = _parse_export_timestamp(changed_since)
    records: List[dict] = []
    ordered = sorted(
        highlights,
        key=lambda item: (item.bookmark_id, item.char_start, item.created_at, item.id),
    )
    for item in ordered:
        bookmark = bookmark_map.get(int(item.bookmark_id))
        if bookmark is None or not _is_changed_since(item, cutoff):
            continue
        parsed_url = urlsplit(bookmark.url)
        source_link = urlunsplit(parsed_url._replace(fragment=f"bop-highlight-{item.id}"))
        records.append(
            {
                "document_id": int(bookmark.id),
                "document_title": bookmark.title or bookmark.url,
                "document_url": bookmark.url,
                "document_category": bookmark.full_category_path,
                "document_tags": list(bookmark.tags),
                "document_notes": bookmark.notes,
                "document_created_at": bookmark.created_at,
                "document_modified_at": bookmark.modified_at,
                "highlight_id": item.id,
                "highlight_start": item.char_start,
                "highlight_end": item.char_end,
                "highlight_text": item.text,
                "highlight_color": item.color,
                "highlight_tags": list(item.tags),
                "highlight_note": item.note,
                "highlight_created_at": item.created_at,
                "highlight_modified_at": item.modified_at,
                "highlight_anchor_status": item.anchor_status,
                "highlight_orphan_reason": item.orphan_reason,
                "highlight_source_sha256": item.source_sha256,
                "highlight_quote_exact": item.quote_exact or item.text,
                "highlight_quote_prefix": item.quote_prefix,
                "highlight_quote_suffix": item.quote_suffix,
                "highlight_anchor_history": deepcopy(item.anchor_history),
                "highlight_provenance": deepcopy(item.provenance),
                "review_interval": item.sr_interval,
                "review_repetitions": item.sr_repetitions,
                "review_ease": item.sr_ease,
                "review_next": item.sr_next_review,
                "review_half_life": item.sr_half_life,
                "review_last_seen": item.sr_last_seen,
                "review_weight": item.sr_weight,
                "source_link": source_link,
            }
        )
    return records


def render_annotation_export(records: Sequence[Mapping], template: AnnotationExportTemplate) -> str:
    """Render records using a validated template, deterministically."""
    if template.format == "jsonld":
        return (
            json.dumps(web_annotation_collection(records), indent=2, ensure_ascii=False)
            + "\n"
        )
    if template.format == "json":
        selected = [{field: record.get(field, "") for field in template.fields} for record in records]
        return (
            json.dumps({"schema": ANNOTATION_EXPORT_SCHEMA, "records": selected}, indent=2, ensure_ascii=False) + "\n"
        )
    if template.format == "csv":
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(template.fields), lineterminator="\n")
        writer.writeheader()
        for record in records:
            row = {}
            for field_name in template.fields:
                value = record.get(field_name, "")
                if isinstance(value, list):
                    rendered = ", ".join(map(str, value))
                elif isinstance(value, dict):
                    rendered = json.dumps(value, ensure_ascii=False) if value else ""
                else:
                    rendered = value
                row[field_name] = csv_safe_cell(rendered)
            writer.writerow(row)
        return stream.getvalue()

    chunks: List[str] = []
    current_document = object()
    for record in records:
        values = _BlankFormatDict(record)
        values["document_tags"] = ", ".join(record.get("document_tags", []))
        values["highlight_tags"] = ", ".join(record.get("highlight_tags", []))
        if record.get("document_id") != current_document:
            current_document = record.get("document_id")
            chunks.append(template.document_header.format_map(values).rstrip())
        chunks.append(template.highlight.format_map(values).rstrip())
    return "\n\n".join(chunk for chunk in chunks if chunk).rstrip() + ("\n" if chunks else "")


def export_annotations(
    bookmarks: Iterable[Bookmark],
    highlights: Iterable[ReaderHighlight],
    output_path: str | Path,
    *,
    output_format: str | None = None,
    template_path: str | Path | None = None,
    changed_since: str | None = None,
) -> Path:
    """Export annotations atomically using a built-in or user JSON template."""
    template = AnnotationExportTemplate.load(template_path, output_format=output_format)
    records = annotation_export_records(bookmarks, highlights, changed_since=changed_since)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    rendered = render_annotation_export(records, template)
    fd, tmp = tempfile.mkstemp(dir=destination.parent, suffix=".tmp", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(rendered)
        replace_with_retry(tmp, destination)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return destination


def parse_annotation_export(
    path: str | Path,
    issues: List[str] | None = None,
) -> List[dict]:
    """Read a CSV, native JSON, or W3C JSON-LD annotation file into flat records.

    ``issues`` collects a readable line for each part of a JSON-LD file that has
    no equivalent here, so a caller can say what was left out.
    """
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix in {".json", ".jsonld"}:
        if source.stat().st_size > MAX_ANNOTATION_IMPORT_BYTES:
            raise ValueError("annotation file is too large to import")
        try:
            payload = json.loads(source.read_text(encoding="utf-8-sig"))
        except RecursionError as exc:
            raise ValueError("annotation file is nested too deeply") from exc
        if _is_web_annotation_document(payload):
            return web_annotation_records(payload, issues)
        if (
            not isinstance(payload, dict)
            or payload.get("schema")
            not in {ANNOTATION_EXPORT_SCHEMA, LEGACY_ANNOTATION_EXPORT_SCHEMA}
        ):
            raise ValueError("unsupported annotation export schema")
        records = payload.get("records", [])
        if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
            raise ValueError("annotation export records must be objects")
        return records
    if suffix == ".csv":
        with source.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    raise ValueError("round-trip parsing supports CSV, JSON, and JSON-LD annotation exports")


# ── W3C Web Annotation interchange ───────────────────────────────────────────
#
# https://www.w3.org/TR/annotation-model/. The native v2 JSON stays the lossless
# format. JSON-LD carries what the standard has a place for: the quote and
# position selectors, the note and tags as textual bodies, the color as a style
# class. Whatever an imported annotation holds beyond that goes into the
# highlight's ``provenance`` and is written back out on the next export.

WEB_ANNOTATION_CONTEXT = "http://www.w3.org/ns/anno.jsonld"
MAX_ANNOTATION_IMPORT_BYTES = 64 * 1024 * 1024
MAX_ANNOTATION_IMPORT_RECORDS = 10_000

_WEB_STYLE_PREFIX = "bop-highlight-"
_WEB_NOTE_PURPOSES = {
    "commenting",
    "describing",
    "editing",
    "questioning",
    "replying",
    "assessing",
}
_WEB_ANNOTATION_KEYS = {
    "@context",
    "id",
    "@id",
    "type",
    "@type",
    "body",
    "bodyValue",
    "target",
    "created",
    "modified",
    "motivation",
    "stylesheet",
}


def _as_list(value: object) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def _node_types(node: Mapping) -> List[str]:
    return [str(item) for item in _as_list(node.get("type", node.get("@type")))]


def _node_id(node: object) -> str:
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        return str(node.get("id") or node.get("@id") or "").strip()
    return ""


def _is_web_annotation_document(payload: object) -> bool:
    if isinstance(payload, list):
        return bool(payload) and all(isinstance(item, dict) for item in payload)
    return isinstance(payload, dict) and bool(
        {"Annotation", "AnnotationPage", "AnnotationCollection"} & set(_node_types(payload))
    )


def _utc_timestamp(value: object) -> str:
    """Return a stored timestamp as the UTC "Z" form the standard requires."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    try:
        parsed = parsed.astimezone(timezone.utc)
    except (OSError, OverflowError, ValueError):
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat().replace("+00:00", "Z")


def _local_timestamp(value: object) -> str:
    """Return an imported timestamp in the local form this store writes."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        return parsed.isoformat()
    try:
        return parsed.astimezone().replace(tzinfo=None).isoformat()
    except (OSError, OverflowError, ValueError):
        return parsed.replace(tzinfo=None).isoformat()


def web_annotation_iri(highlight_id: str, provenance: Mapping | None = None) -> str:
    """Return the one IRI a highlight is known by outside this library.

    An imported annotation keeps the IRI it arrived with. That is what lets the
    same annotation be recognized when it comes back.
    """
    original = str((provenance or {}).get("id") or "")
    if original:
        return original
    try:
        return uuid.UUID(hex=str(highlight_id)).urn
    except ValueError:
        return uuid.uuid5(
            uuid.NAMESPACE_URL, f"bookmark-organizer-pro:highlight:{highlight_id}"
        ).urn


def _highlight_id_for_iri(iri: str) -> str:
    if iri.lower().startswith("urn:uuid:"):
        try:
            return uuid.UUID(iri).hex
        except ValueError:
            pass
    return uuid.uuid5(uuid.NAMESPACE_URL, iri).hex


def _web_bodies(record: Mapping, provenance: Mapping) -> list:
    """Build textual bodies, reusing an imported body while its text still matches."""
    bodies: list = []
    note = str(record.get("highlight_note") or "")
    original_notes = [item for item in _as_list(provenance.get("notes")) if isinstance(item, dict)]
    if note:
        if original_notes and _joined_note(original_notes) == note:
            bodies.extend(deepcopy(original_notes))
        else:
            bodies.append(
                {
                    "type": "TextualBody",
                    "purpose": "commenting",
                    "value": note,
                    "format": "text/plain",
                }
            )
    original_tags = {
        str(item.get("value")).strip(): item
        for item in _as_list(provenance.get("tags"))
        if isinstance(item, dict)
    }
    for tag in record.get("highlight_tags") or []:
        bodies.append(
            deepcopy(original_tags[tag])
            if tag in original_tags
            else {"type": "TextualBody", "purpose": "tagging", "value": str(tag)}
        )
    bodies.extend(deepcopy(_as_list(provenance.get("body"))))
    return bodies


def _joined_note(bodies: Iterable[Mapping]) -> str:
    return "\n\n".join(str(item.get("value") or "") for item in bodies)


def web_annotation(record: Mapping) -> dict:
    """Render one flat export record as a W3C Annotation."""
    provenance = record.get("highlight_provenance") or {}
    exact = str(record.get("highlight_quote_exact") or record.get("highlight_text") or "")
    quote_selector = {"type": "TextQuoteSelector", "exact": exact}
    for key in ("prefix", "suffix"):
        context = str(record.get(f"highlight_quote_{key}") or "")
        if context:
            quote_selector[key] = context
    selectors: list = [quote_selector]
    start = _clean_int(record.get("highlight_start"))
    end = _clean_int(record.get("highlight_end"))
    # An orphan's offsets point at text that is no longer there.
    if end > start and record.get("highlight_anchor_status") != "orphaned":
        selectors.append({"type": "TextPositionSelector", "start": start, "end": end})
    selectors.extend(deepcopy(_as_list(provenance.get("selector"))))

    annotation: dict = deepcopy(provenance.get("annotation") or {})
    target: dict = deepcopy(provenance.get("target") or {})
    url = str(record.get("document_url") or "")
    source = target.pop("source", None)
    target = {
        "type": "SpecificResource",
        "source": {**source, "id": url} if isinstance(source, dict) else url,
        "selector": selectors,
        **target,
    }
    if "stylesheet" not in annotation and "styleClass" not in target:
        color = normalize_highlight_color(str(record.get("highlight_color") or ""))
        style = f"{_WEB_STYLE_PREFIX}{color}"
        target["styleClass"] = style
        annotation["stylesheet"] = {
            "type": "CssStylesheet",
            "value": f".{style} {{ background-color: {HIGHLIGHT_COLORS[color]}; }}",
        }

    bodies = _web_bodies(record, provenance)
    result: dict = {
        "id": web_annotation_iri(str(record.get("highlight_id") or ""), provenance),
        "type": "Annotation",
        "motivation": "commenting" if record.get("highlight_note") else "highlighting",
    }
    for key in ("created", "modified"):
        stamp = _utc_timestamp(record.get(f"highlight_{key}_at"))
        if stamp:
            result[key] = stamp
    if bodies:
        result["body"] = bodies
    extra_targets = deepcopy(_as_list(provenance.get("targets")))
    result["target"] = [target, *extra_targets] if extra_targets else target
    result.update(annotation)
    return result


def web_annotation_collection(records: Sequence[Mapping]) -> dict:
    """Render records as an AnnotationCollection holding one embedded page."""
    items = [web_annotation(record) for record in records]
    identity = hashlib.sha256("\n".join(item["id"] for item in items).encode("utf-8")).hexdigest()
    collection: dict = {
        "@context": WEB_ANNOTATION_CONTEXT,
        "id": uuid.uuid5(uuid.NAMESPACE_URL, f"bookmark-organizer-pro:collection:{identity}").urn,
        "type": "AnnotationCollection",
        "label": "Bookmark Organizer Pro highlights",
        "total": len(items),
    }
    if items:  # A page must hold at least one annotation, so an empty export has none.
        collection["first"] = {
            "id": uuid.uuid5(uuid.NAMESPACE_URL, f"bookmark-organizer-pro:page:{identity}").urn,
            "type": "AnnotationPage",
            "startIndex": 0,
            "items": items,
        }
    return collection


def _iter_web_annotations(payload: object, issues: List[str]):
    """Yield (annotation, context) pairs from any container found in the file."""
    pending: list = [(payload, None)]
    while pending:
        node, context = pending.pop()
        if isinstance(node, list):
            pending.extend((item, context) for item in reversed(node))
            continue
        if not isinstance(node, dict):
            issues.append("An entry that is not an annotation object was skipped.")
            continue
        context = node.get("@context", context)
        types = _node_types(node)
        if "Annotation" in types:
            yield node, context
        elif "AnnotationCollection" in types or "AnnotationPage" in types:
            follow = "first" if "AnnotationCollection" in types else "next"
            linked = node.get(follow)
            if isinstance(linked, dict):
                pending.append((linked, context))
            elif linked:
                issues.append(
                    f"The file continues at {linked}. Only the annotations inside this file were read."
                )
            if "AnnotationPage" in types:
                pending.append((_as_list(node.get("items")), context))
        else:
            issues.append("An entry that is not an annotation object was skipped.")


def _split_web_bodies(annotation: Mapping, provenance: dict) -> tuple[str, List[str]]:
    """Return the note and tags, keeping every body they cannot represent."""
    motivations = [str(item) for item in _as_list(annotation.get("motivation"))]
    notes: list = []
    tags: List[str] = []
    detailed_tags: list = []
    other: list = []
    if isinstance(annotation.get("bodyValue"), str):
        notes.append({"value": annotation["bodyValue"]})
    for body in _as_list(annotation.get("body")):
        value = body.get("value") if isinstance(body, dict) else None
        types = _node_types(body) if isinstance(body, dict) else []
        if not isinstance(value, str) or not value.strip() or (types and "TextualBody" not in types):
            other.append(body)
            continue
        purposes = {str(item) for item in _as_list(body.get("purpose"))}
        details = set(body) - {"type", "@type", "value", "purpose"}
        if body.get("format") == "text/plain":
            details.discard("format")
        if "tagging" in purposes or (not purposes and motivations == ["tagging"]):
            tag = value.strip()
            if tag not in tags:
                tags.append(tag)
                if details:
                    detailed_tags.append(body)
        elif not purposes or purposes & _WEB_NOTE_PURPOSES:
            notes.append(body)
        else:
            other.append(body)
    if len(notes) > 1 or any(
        set(item) - {"type", "@type", "value", "purpose", "format"}
        or item.get("format") not in {None, "text/plain"}
        for item in notes
    ):
        provenance["notes"] = [{"type": "TextualBody", **item} for item in notes]
    if detailed_tags:
        provenance["tags"] = detailed_tags
    if other:
        provenance["body"] = other
    return _joined_note(notes), tags


def _split_web_target(target: object) -> dict | None:
    """Read one target's page and quoted text, or None when it quotes nothing."""
    if not isinstance(target, dict):
        return None
    quote_selector: dict | None = None
    position: dict | None = None
    others: list = []
    for selector in _as_list(target.get("selector")):
        types = _node_types(selector) if isinstance(selector, dict) else []
        if (
            quote_selector is None
            and "TextQuoteSelector" in types
            and str(selector.get("exact") or "").strip()
        ):
            quote_selector = selector
            if set(selector) - {"type", "@type", "exact", "prefix", "suffix"}:
                others.append(selector)
        elif (
            position is None
            and "TextPositionSelector" in types
            and not set(selector) - {"type", "@type", "start", "end"}
        ):
            position = selector
        else:
            others.append(selector)
    url = _node_id(target.get("source")) or _node_id(target)
    if quote_selector is None or not url:
        return None
    extras = {
        key: value
        for key, value in target.items()
        if key not in {"type", "@type", "source", "selector", "styleClass"}
        and not (key in {"id", "@id"} and not target.get("source"))
    }
    if isinstance(target.get("source"), dict) and set(target["source"]) - {"id", "@id"}:
        extras["source"] = target["source"]
    color = ""
    for style in _as_list(target.get("styleClass")):
        name = str(style).removeprefix(_WEB_STYLE_PREFIX)
        if str(style).startswith(_WEB_STYLE_PREFIX) and name in HIGHLIGHT_COLORS:
            color = name
    if target.get("styleClass") and not color:
        extras["styleClass"] = target["styleClass"]
    return {
        "url": url,
        "quote": quote_selector,
        "start": max(0, _clean_int((position or {}).get("start"))),
        "end": max(0, _clean_int((position or {}).get("end"))),
        "selectors": others,
        "extras": extras,
        "color": color,
    }


def _web_annotation_record(
    annotation: Mapping,
    context: object,
    issues: List[str],
) -> dict | None:
    iri = _node_id(annotation)
    label = iri or "An annotation with no ID"
    targets = _as_list(annotation.get("target"))
    parsed = None
    chosen = -1
    for index, target in enumerate(targets):
        parsed = _split_web_target(target)
        if parsed is not None:
            chosen = index
            break
    if parsed is None:
        issues.append(f"{label}: skipped because it quotes no text to highlight.")
        return None

    provenance: dict = {"format": "w3c-web-annotation"}
    note, tags = _split_web_bodies(annotation, provenance)
    if parsed["selectors"]:
        provenance["selector"] = parsed["selectors"]
    if parsed["extras"]:
        provenance["target"] = parsed["extras"]
    other_targets = [item for index, item in enumerate(targets) if index != chosen]
    if other_targets:
        provenance["targets"] = other_targets

    extras = {
        key: value for key, value in annotation.items() if key not in _WEB_ANNOTATION_KEYS
    }
    if _as_list(context) not in ([], [WEB_ANNOTATION_CONTEXT]):
        extras["@context"] = context
    types = _node_types(annotation)
    if types != ["Annotation"]:
        extras["type"] = types
    motivations = _as_list(annotation.get("motivation"))
    if motivations and motivations not in (["commenting"], ["highlighting"]):
        extras["motivation"] = annotation["motivation"]
    stylesheet = annotation.get("stylesheet")
    if stylesheet and not parsed["color"]:
        extras["stylesheet"] = stylesheet
    if extras:
        provenance["annotation"] = extras

    if not iri:
        content = json.dumps(annotation, sort_keys=True, ensure_ascii=False)
        iri = uuid.uuid5(
            uuid.NAMESPACE_URL, f"bookmark-organizer-pro:annotation:{source_text_sha256(content)}"
        ).urn
    highlight_id = _highlight_id_for_iri(iri)
    if web_annotation_iri(highlight_id) != iri:
        provenance["id"] = iri
    if provenance != _clean_provenance(provenance):
        issues.append(f"{label}: its extra fields were too large to keep.")
        provenance = {key: provenance[key] for key in ("format", "id") if key in provenance}

    created = _local_timestamp(annotation.get("created"))
    for key in ("created", "modified"):
        if annotation.get(key) and not _local_timestamp(annotation[key]):
            issues.append(f"{label}: its {key} date could not be read.")
    exact = str(parsed["quote"]["exact"])
    return {
        "document_url": parsed["url"],
        "highlight_id": highlight_id,
        "highlight_start": parsed["start"],
        "highlight_end": parsed["end"],
        "highlight_text": exact,
        "highlight_color": parsed["color"],
        "highlight_tags": tags,
        "highlight_note": note,
        "highlight_created_at": created,
        "highlight_modified_at": _local_timestamp(annotation.get("modified")) or created,
        "highlight_anchor_status": "unverified",
        "highlight_quote_exact": exact,
        "highlight_quote_prefix": str(parsed["quote"].get("prefix") or ""),
        "highlight_quote_suffix": str(parsed["quote"].get("suffix") or ""),
        "highlight_provenance": provenance if len(provenance) > 1 else {},
    }


def web_annotation_records(payload: object, issues: List[str] | None = None) -> List[dict]:
    """Convert W3C annotations to the flat records the native export uses."""
    found = issues if issues is not None else []
    records = []
    for annotation, context in _iter_web_annotations(payload, found):
        record = _web_annotation_record(annotation, context, found)
        if record is not None:
            records.append(record)
    return records


@dataclass(frozen=True)
class AnnotationImportResult:
    """What one annotation import did, and what it could not use."""

    total: int = 0
    imported: int = 0
    already_present: int = 0
    kept_extra_fields: int = 0
    unmatched_urls: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()


def _highlight_from_record(record: Mapping, bookmark_id: int) -> ReaderHighlight | None:
    exact = str(record.get("highlight_quote_exact") or record.get("highlight_text") or "")
    if not exact.strip():
        return None
    start = max(0, _clean_int(record.get("highlight_start")))
    end = max(0, _clean_int(record.get("highlight_end")))
    digest = record.get("highlight_source_sha256")
    if end <= start:
        # Without offsets the digest cannot be checked, so the quote is found
        # again the next time the page text is opened.
        start = end = 0
        digest = ""
    highlight_id = str(record.get("highlight_id") or "").strip()
    if not highlight_id:
        identity = json.dumps(
            [record.get("document_url"), exact, start, end, record.get("highlight_note")]
        )
        highlight_id = uuid.uuid5(
            uuid.NAMESPACE_URL, f"bookmark-organizer-pro:record:{identity}"
        ).hex
    return ReaderHighlight.from_dict(
        {
            "id": highlight_id,
            "bookmark_id": bookmark_id,
            "char_start": start,
            "char_end": end,
            "text": exact,
            "source_sha256": digest,
            "quote_exact": exact,
            "quote_prefix": record.get("highlight_quote_prefix"),
            "quote_suffix": record.get("highlight_quote_suffix"),
            "anchor_status": record.get("highlight_anchor_status"),
            "orphan_reason": record.get("highlight_orphan_reason"),
            "anchor_history": record.get("highlight_anchor_history"),
            "color": record.get("highlight_color"),
            "note": record.get("highlight_note"),
            "tags": record.get("highlight_tags") or [],
            "created_at": record.get("highlight_created_at"),
            "modified_at": record.get("highlight_modified_at"),
            "sr_interval": record.get("review_interval"),
            "sr_repetitions": record.get("review_repetitions"),
            "sr_ease": record.get("review_ease") or 2.5,
            "sr_next_review": record.get("review_next"),
            "sr_half_life": record.get("review_half_life"),
            "sr_last_seen": record.get("review_last_seen"),
            "sr_weight": record.get("review_weight"),
            "provenance": record.get("highlight_provenance"),
        }
    )


def import_annotations(
    path: str | Path,
    store: ReaderAnnotationStore,
    find_bookmark: Callable[[str], Optional[Bookmark]],
) -> AnnotationImportResult:
    """Add the highlights in a native JSON or W3C JSON-LD file to the library.

    Nothing already in the library is changed. A highlight is recognized by its
    annotation IRI, so the same file can be imported twice without a duplicate.
    Annotations on pages with no bookmark are reported, not imported.
    """
    if Path(path).suffix.lower() == ".csv":
        raise ValueError(
            "CSV exports are made for spreadsheets and cannot be imported. "
            "Use a JSON or JSON-LD export."
        )
    issues: List[str] = []
    records = parse_annotation_export(path, issues)
    if len(records) > MAX_ANNOTATION_IMPORT_RECORDS:
        raise ValueError(
            f"annotation import is limited to {MAX_ANNOTATION_IMPORT_RECORDS} highlights"
        )
    known = {web_annotation_iri(item.id, item.provenance) for item in store.list_all()}
    additions: List[ReaderHighlight] = []
    unmatched: Dict[str, None] = {}
    already_present = 0
    for index, record in enumerate(records, start=1):
        url = str(record.get("document_url") or "").strip()
        bookmark = find_bookmark(url) if url else None
        if bookmark is None or bookmark.id is None:
            if url:
                unmatched[url] = None
            else:
                issues.append(f"Record {index}: skipped because it names no page.")
            continue
        try:
            highlight = _highlight_from_record(record, int(bookmark.id))
        except (TypeError, ValueError) as exc:
            issues.append(f"Record {index}: skipped because a value is unusable ({exc}).")
            continue
        if highlight is None:
            issues.append(f"Record {index}: skipped because it has no highlighted text.")
            continue
        iri = web_annotation_iri(highlight.id, highlight.provenance)
        if iri in known:
            already_present += 1
            continue
        known.add(iri)
        additions.append(highlight)
    imported = store.add_many(additions)
    return AnnotationImportResult(
        total=len(records),
        imported=imported,
        already_present=already_present + len(additions) - imported,
        kept_extra_fields=sum(
            1 for item in additions if set(item.provenance) - {"format", "id"}
        ),
        unmatched_urls=tuple(unmatched),
        issues=tuple(issues),
    )


# ── Public links to a passage ────────────────────────────────────────────────

_FRAGMENT_MAX_CHARS = 300
_FRAGMENT_EDGE_WORDS = 6
_FRAGMENT_CONTEXT_WORDS = 4
_LIST_MARKER = re.compile(r"^\s*[-*•]\s+")


def _fragment_term(words: Sequence[str]) -> str:
    # The dash separates parts of a text directive, and quote() leaves it alone.
    return quote(" ".join(words), safe="").replace("-", "%2D")


def text_fragment_link(url: str, highlight: ReaderHighlight) -> str:
    """Return a link that opens the live page scrolled to a highlighted passage.

    Follows https://wicg.github.io/scroll-to-text-fragment/. A long or
    multi-paragraph passage is named by its first and last words. The saved
    context is added when the passage is short or starts or ends inside a word,
    which is when a browser could not find the right spot without it. Returns an
    empty string for anything that is not an HTTP or HTTPS page.
    """
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    exact = str(highlight.quote_exact or highlight.text or "")
    before = str(highlight.quote_prefix or "")
    after = str(highlight.quote_suffix or "")
    raw_lines = [line for line in exact.splitlines() if line.strip()]
    # Extracted text marks list items with a dash the page itself does not have.
    lines = [
        (_LIST_MARKER.sub("", line) if index or not before or before.endswith("\n") else line).split()
        for index, line in enumerate(raw_lines)
    ]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    words = [word for line in lines for word in line]
    if len(lines) == 1 and (
        len(" ".join(words)) <= _FRAGMENT_MAX_CHARS or len(words) <= 2 * _FRAGMENT_EDGE_WORDS
    ):
        parts = [_fragment_term(words)]
    else:
        parts = [
            _fragment_term(lines[0][:_FRAGMENT_EDGE_WORDS]),
            _fragment_term(lines[-1][-_FRAGMENT_EDGE_WORDS:]),
        ]

    cut_start = bool(before) and before[-1].isalnum() and exact[0].isalnum()
    cut_end = bool(after) and after[0].isalnum() and exact[-1].isalnum()
    if cut_start or cut_end or len(words) < _FRAGMENT_EDGE_WORDS:
        # Context only counts inside the same paragraph, and stored context can
        # itself begin or end partway through a word.
        lead = before.rsplit("\n", 1)[-1].split()
        if len(before) >= SELECTOR_CONTEXT_CHARS and "\n" not in before:
            lead = lead[1:]
        trail = after.split("\n", 1)[0].split()
        if len(after) >= SELECTOR_CONTEXT_CHARS and "\n" not in after:
            trail = trail[:-1]
        if lead:
            parts.insert(0, _fragment_term(lead[-_FRAGMENT_CONTEXT_WORDS:]) + "-")
        if trail:
            parts.append("-" + _fragment_term(trail[:_FRAGMENT_CONTEXT_WORDS]))
    page_fragment = parsed.fragment.split(":~:", 1)[0]
    base = urlunsplit(parsed._replace(fragment=""))
    return f"{base}#{page_fragment}:~:text={','.join(parts)}"
