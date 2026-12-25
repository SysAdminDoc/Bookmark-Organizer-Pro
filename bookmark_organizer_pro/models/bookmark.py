"""Bookmark dataclass — the core entity of the application."""

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse

REMIND_ON_HELP = "Use a date like 2027-01-15, or +7 for a week from today."


def parse_remind_on(value, today: Optional[date] = None) -> str:
    """Turn what a person typed into a remind-on date (YYYY-MM-DD).

    Blank clears the reminder. ``+N`` means N days from today. Anything else
    must be an ISO date, or ValueError says what to type instead.
    """
    text = str(value or "").strip().lower()
    if not text:
        return ""
    relative = re.fullmatch(r"\+(\d{1,4})d?", text)
    if relative:
        return ((today or date.today()) + timedelta(days=int(relative.group(1)))).isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            pass
    raise ValueError(f"'{value}' isn't a date. {REMIND_ON_HELP}")


def _stored_remind_on(value) -> str:
    """The date part of a stored reminder, or '' when it can't be read."""
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat() if len(text) == 10 else ""
    except ValueError:
        return ""


def _clean_tag_list(value) -> List[str]:
    """Normalize tag-like input while preserving first-seen casing."""
    if isinstance(value, str):
        raw_values = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        raw_values = value
    else:
        return []

    cleaned = []
    seen = set()
    for item in raw_values:
        text = str(item or "").strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        cleaned.append(text)
        seen.add(key)
    return cleaned


@dataclass
class Bookmark:
    """A single bookmark with all metadata.

    Attributes:
        id: Unique integer identifier (auto-generated via os.urandom)
        url: Bookmark URL
        title: Display title
        category: Category name
        parent_category: Parent category for nesting
        tags: User-applied tags
        ai_tags: AI-suggested tags
        notes: User notes
        description: AI-generated or user description
        created_at / modified_at / last_visited: ISO timestamps
        visit_count: Number of visits
        favicon_path / favicon_url / icon: Favicon storage
        is_valid: Whether URL validation passed
        is_pinned / is_archived: Status flags
        deleted_at: Independent trash timestamp; empty for live bookmarks
        remind_on: Date (YYYY-MM-DD) to come back to this bookmark; empty for none
        custom_data: Free-form metadata (e.g., redirect_url)
    """

    id: Optional[int]
    url: str
    title: str
    category: str = "Uncategorized / Needs Review"
    parent_category: str = ""
    tags: List[str] = field(default_factory=list)
    notes: str = ""
    description: str = ""
    created_at: str = ""
    modified_at: str = ""
    add_date: str = ""
    last_visited: str = ""
    visit_count: int = 0
    favicon_path: str = ""
    favicon_url: str = ""
    icon: str = ""
    screenshot_path: str = ""
    ai_confidence: float = 0.0
    ai_tags: List[str] = field(default_factory=list)
    source_file: str = ""
    last_checked: str = ""
    is_valid: bool = True
    http_status: int = 0
    is_pinned: bool = False
    is_archived: bool = False
    deleted_at: str = ""
    reading_time: int = 0
    word_count: int = 0
    language: str = ""
    # v6.0.0 additions
    read_later: bool = False
    read_later_position: int = 0
    snapshot_path: str = ""
    snapshot_size: int = 0
    snapshot_at: str = ""
    snapshot_mime_type: str = ""
    snapshot_sha256: str = ""
    snapshot_backend: str = ""
    extracted_text_path: str = ""
    youtube_transcript_path: str = ""
    youtube_transcript_language: str = ""
    youtube_transcript_sha256: str = ""
    youtube_transcript_fetched_at: str = ""
    youtube_transcript_backend: str = ""
    youtube_transcript_chars: int = 0
    youtube_transcript_truncated: bool = False
    reader_progress_state: str = "unread"
    reader_progress_position: int = 0
    reader_progress_source_sha256: str = ""
    reader_progress_updated_at: str = ""
    content_type: str = ""
    sentiment: str = ""
    flow_id: str = ""
    flow_position: int = 0
    embedding_model: str = ""
    embedding_dim: int = 0
    remind_on: str = ""
    custom_data: Dict = field(default_factory=dict)

    def __post_init__(self):
        if self.id is None:
            self.id = int.from_bytes(os.urandom(8), 'big')
        self.url = str(self.url or "").strip()
        if not self.url:
            raise ValueError("Bookmark URL is required")
        self.title = str(self.title or self.url)
        self.category = str(self.category or "Uncategorized / Needs Review")
        if not self.created_at:
            self.created_at = datetime.now().isoformat()
        if not self.modified_at:
            self.modified_at = self.created_at
        self.tags = _clean_tag_list(self.tags)
        self.ai_tags = _clean_tag_list(self.ai_tags)
        if self.reader_progress_state not in {"unread", "in_progress", "finished"}:
            self.reader_progress_state = "unread"
        try:
            self.reader_progress_position = max(0, int(self.reader_progress_position or 0))
        except (TypeError, ValueError):
            self.reader_progress_position = 0
        self.reader_progress_source_sha256 = str(self.reader_progress_source_sha256 or "")[:64]
        self.reader_progress_updated_at = str(self.reader_progress_updated_at or "")[:40]
        if not isinstance(self.custom_data, dict):
            self.custom_data = {}
        legacy_deleted_at = str(self.custom_data.pop("_deleted_at", "") or "")
        self.deleted_at = str(self.deleted_at or legacy_deleted_at)[:40]
        self.remind_on = _stored_remind_on(self.remind_on)

    def reminder_due(self, today: Optional[date] = None) -> bool:
        """Whether the remind-on date is today or already past."""
        return bool(self.remind_on) and not self.is_deleted and (
            self.remind_on <= (today or date.today()).isoformat()
        )

    @property
    def domain(self) -> str:
        try:
            hostname = urlparse(self.url).hostname or ""
            return hostname.lower().removeprefix("www.")
        except Exception:
            return ""

    @property
    def display_title(self) -> str:
        return self.title[:100] if self.title else self.url[:50]

    @property
    def is_deleted(self) -> bool:
        """Whether this bookmark is in persistent trash."""
        return bool(self.deleted_at or self.custom_data.get("_deleted_at"))

    @property
    def full_category_path(self) -> str:
        if self.parent_category:
            return f"{self.parent_category} / {self.category}"
        return self.category

    @staticmethod
    def _parse_iso_naive(ts: str) -> Optional[datetime]:
        try:
            dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
            if dt.tzinfo is not None:
                from datetime import timezone
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        except Exception:
            return None

    @property
    def age_days(self) -> int:
        created = self._parse_iso_naive(self.created_at)
        if created is None:
            return 0
        from datetime import timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return max(0, (now - created).days)

    @property
    def is_stale(self) -> bool:
        """True if bookmark hasn't been visited in 90 days."""
        if not self.last_visited:
            return self.age_days > 90
        visited = self._parse_iso_naive(self.last_visited)
        if visited is None:
            return True
        from datetime import timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return (now - visited).days > 90

    def add_tag(self, tag: str):
        tag = str(tag or "").strip()
        if tag and tag.lower() not in {existing.lower() for existing in self.tags}:
            self.tags.append(tag)
            self.modified_at = datetime.now().isoformat()

    def remove_tag(self, tag: str):
        tag_lower = str(tag or "").strip().lower()
        before = len(self.tags)
        self.tags = [t for t in self.tags if t.lower() != tag_lower]
        if len(self.tags) < before:
            self.modified_at = datetime.now().isoformat()

    def record_visit(self):
        self.visit_count += 1
        self.last_visited = datetime.now().isoformat()
        self.modified_at = self.last_visited

    def clean_url(self) -> str:
        """URL with tracking parameters removed, by the shared table."""
        from bookmark_organizer_pro.utils.url import strip_tracking_params

        return strip_tracking_params(self.url)

    def to_dict(self) -> Dict:
        return {
            "id": self.id, "url": self.url, "title": self.title,
            "category": self.category, "parent_category": self.parent_category,
            "tags": list(self.tags), "notes": self.notes, "description": self.description,
            "created_at": self.created_at, "modified_at": self.modified_at,
            "add_date": self.add_date, "last_visited": self.last_visited,
            "visit_count": self.visit_count, "favicon_path": self.favicon_path,
            "favicon_url": self.favicon_url, "icon": self.icon,
            "screenshot_path": self.screenshot_path, "ai_confidence": self.ai_confidence,
            "ai_tags": list(self.ai_tags), "source_file": self.source_file,
            "last_checked": self.last_checked, "is_valid": self.is_valid,
            "http_status": self.http_status, "is_pinned": self.is_pinned,
            "is_archived": self.is_archived, "deleted_at": self.deleted_at,
            "reading_time": self.reading_time,
            "word_count": self.word_count, "language": self.language,
            "read_later": self.read_later,
            "read_later_position": self.read_later_position,
            "snapshot_path": self.snapshot_path,
            "snapshot_size": self.snapshot_size,
            "snapshot_at": self.snapshot_at,
            "snapshot_mime_type": self.snapshot_mime_type,
            "snapshot_sha256": self.snapshot_sha256,
            "snapshot_backend": self.snapshot_backend,
            "extracted_text_path": self.extracted_text_path,
            "youtube_transcript_path": self.youtube_transcript_path,
            "youtube_transcript_language": self.youtube_transcript_language,
            "youtube_transcript_sha256": self.youtube_transcript_sha256,
            "youtube_transcript_fetched_at": self.youtube_transcript_fetched_at,
            "youtube_transcript_backend": self.youtube_transcript_backend,
            "youtube_transcript_chars": self.youtube_transcript_chars,
            "youtube_transcript_truncated": self.youtube_transcript_truncated,
            "reader_progress_state": self.reader_progress_state,
            "reader_progress_position": self.reader_progress_position,
            "reader_progress_source_sha256": self.reader_progress_source_sha256,
            "reader_progress_updated_at": self.reader_progress_updated_at,
            "content_type": self.content_type,
            "sentiment": self.sentiment,
            "flow_id": self.flow_id,
            "flow_position": self.flow_position,
            "embedding_model": self.embedding_model,
            "embedding_dim": self.embedding_dim,
            "remind_on": self.remind_on,
            "custom_data": dict(self.custom_data)
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "Bookmark":
        if not isinstance(d, dict):
            raise ValueError("Bookmark data must be an object")
        raw_url = d.get("url", "")
        if not isinstance(raw_url, str):
            raise ValueError("Bookmark URL must be a string")
        url = raw_url.strip()
        if not url:
            raise ValueError("Bookmark URL is required")

        # Defensive casts for fields that may arrive corrupted from JSON
        def safe_int(v, default=0):
            try:
                return max(0, int(v))
            except (TypeError, ValueError):
                return default

        def safe_float_01(v, default=0.0):
            try:
                return min(1.0, max(0.0, float(v)))
            except (TypeError, ValueError):
                return default

        def safe_optional_int(v):
            if v in (None, ""):
                return None
            try:
                value = int(v)
                return value if value >= 0 else None
            except (TypeError, ValueError):
                return None

        def safe_bool(v, default=False):
            if isinstance(v, bool):
                return v
            if isinstance(v, str):
                normalized = v.strip().lower()
                if normalized in {"true", "1", "yes", "y", "on"}:
                    return True
                if normalized in {"false", "0", "no", "n", "off"}:
                    return False
            if isinstance(v, (int, float)):
                return bool(v)
            return default

        def safe_list(v):
            return _clean_tag_list(v)

        return cls(
            id=safe_optional_int(d.get("id")),
            url=url,
            title=str(d.get("title") or url),
            category=str(d.get("category") or "Uncategorized / Needs Review"),
            parent_category=str(d.get("parent_category") or ""),
            tags=safe_list(d.get("tags", [])),
            notes=str(d.get("notes") or ""),
            description=str(d.get("description") or ""),
            created_at=str(d.get("created_at") or ""),
            modified_at=str(d.get("modified_at") or ""),
            add_date=str(d.get("add_date") or ""),
            last_visited=str(d.get("last_visited") or ""),
            visit_count=safe_int(d.get("visit_count", 0)),
            favicon_path=str(d.get("favicon_path") or ""),
            favicon_url=str(d.get("favicon_url") or ""),
            icon=str(d.get("icon") or ""),
            screenshot_path=str(d.get("screenshot_path") or ""),
            ai_confidence=safe_float_01(d.get("ai_confidence", 0.0)),
            ai_tags=safe_list(d.get("ai_tags", [])),
            source_file=str(d.get("source_file") or ""),
            last_checked=str(d.get("last_checked") or ""),
            is_valid=safe_bool(d.get("is_valid", True), True),
            http_status=safe_int(d.get("http_status", 0)),
            is_pinned=safe_bool(d.get("is_pinned", False)),
            is_archived=safe_bool(d.get("is_archived", False)),
            deleted_at=str(d.get("deleted_at") or "")[:40],
            reading_time=safe_int(d.get("reading_time", 0)),
            word_count=safe_int(d.get("word_count", 0)),
            language=str(d.get("language") or ""),
            read_later=safe_bool(d.get("read_later", False)),
            read_later_position=safe_int(d.get("read_later_position", 0)),
            snapshot_path=str(d.get("snapshot_path") or ""),
            snapshot_size=safe_int(d.get("snapshot_size", 0)),
            snapshot_at=str(d.get("snapshot_at") or ""),
            snapshot_mime_type=str(d.get("snapshot_mime_type") or ""),
            snapshot_sha256=str(d.get("snapshot_sha256") or ""),
            snapshot_backend=str(d.get("snapshot_backend") or ""),
            extracted_text_path=str(d.get("extracted_text_path") or ""),
            youtube_transcript_path=str(d.get("youtube_transcript_path") or ""),
            youtube_transcript_language=str(d.get("youtube_transcript_language") or ""),
            youtube_transcript_sha256=str(d.get("youtube_transcript_sha256") or ""),
            youtube_transcript_fetched_at=str(d.get("youtube_transcript_fetched_at") or ""),
            youtube_transcript_backend=str(d.get("youtube_transcript_backend") or ""),
            youtube_transcript_chars=safe_int(d.get("youtube_transcript_chars", 0)),
            youtube_transcript_truncated=safe_bool(d.get("youtube_transcript_truncated", False)),
            reader_progress_state=str(d.get("reader_progress_state") or "unread"),
            reader_progress_position=safe_int(d.get("reader_progress_position", 0)),
            reader_progress_source_sha256=str(d.get("reader_progress_source_sha256") or ""),
            reader_progress_updated_at=str(d.get("reader_progress_updated_at") or ""),
            content_type=str(d.get("content_type") or ""),
            sentiment=str(d.get("sentiment") or ""),
            flow_id=str(d.get("flow_id") or ""),
            flow_position=safe_int(d.get("flow_position", 0)),
            embedding_model=str(d.get("embedding_model") or ""),
            embedding_dim=safe_int(d.get("embedding_dim", 0)),
            remind_on=_stored_remind_on(d.get("remind_on")),
            custom_data=dict(d.get("custom_data")) if isinstance(d.get("custom_data"), dict) else {},
        )
