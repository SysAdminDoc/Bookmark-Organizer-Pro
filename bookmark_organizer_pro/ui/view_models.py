"""Pure view-model builders for the desktop UI.

This module keeps view state, count math, and summary copy out of Tkinter
widgets. The functions accept plain bookmark-like objects, making them easy to
unit test and reusable for a future Qt or web frontend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Mapping, Optional, Sequence, Tuple

from bookmark_organizer_pro.i18n import format_message, format_plural

from .foundation import format_compact_count, truncate_middle


@dataclass(frozen=True)
class FilterCountsViewModel:
    """Counts shown in the quick-filter sidebar."""

    all: int = 0
    pinned: int = 0
    read_later: int = 0
    recent: int = 0
    broken: int = 0
    untagged: int = 0
    in_progress: int = 0
    reminders: int = 0

    def as_dict(self) -> Dict[str, int]:
        return {
            "All": self.all,
            "Pinned": self.pinned,
            "Read Later": self.read_later,
            "Recent": self.recent,
            "Broken": self.broken,
            "Untagged": self.untagged,
            "In Progress": self.in_progress,
            "Reminders": self.reminders,
        }


@dataclass(frozen=True)
class CollectionSummaryViewModel:
    """State for the summary strip above the bookmark list."""

    title: str
    detail: str
    metrics: Mapping[str, int]


@dataclass(frozen=True)
class DashboardStatisticsViewModel:
    """Complete, safe statistics state consumed by the dashboard panel."""

    total_bookmarks: int = 0
    total_categories: int = 0
    total_tags: int = 0
    pinned: int = 0
    uncategorized: int = 0
    duplicate_bookmarks: int = 0
    broken: int = 0
    stale: int = 0
    category_counts: Mapping[str, int] = field(default_factory=dict)
    top_domains: Tuple[Tuple[str, int], ...] = ()
    degraded_message: str = ""

    @property
    def is_degraded(self) -> bool:
        return bool(self.degraded_message)


def build_dashboard_statistics(
    stats: Optional[Mapping] = None,
    *,
    degraded_message: str = "",
) -> DashboardStatisticsViewModel:
    """Normalize manager statistics into a complete dashboard contract."""
    if not isinstance(stats, Mapping):
        stats = {}

    raw_categories = stats.get("category_counts", {})
    category_counts = {
        str(name): _safe_int(count)
        for name, count in raw_categories.items()
    } if isinstance(raw_categories, Mapping) else {}

    top_domains = []
    raw_domains = stats.get("top_domains", ())
    if isinstance(raw_domains, (list, tuple)):
        for item in raw_domains:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            domain, count = item
            domain = str(domain or "").strip()
            if domain:
                top_domains.append((domain, _safe_int(count)))

    return DashboardStatisticsViewModel(
        total_bookmarks=_safe_int(stats.get("total_bookmarks", 0)),
        total_categories=_safe_int(stats.get("total_categories", 0)),
        total_tags=_safe_int(stats.get("total_tags", 0)),
        pinned=_safe_int(stats.get("pinned", 0)),
        uncategorized=_safe_int(stats.get("uncategorized", 0)),
        duplicate_bookmarks=_safe_int(stats.get("duplicate_bookmarks", 0)),
        broken=_safe_int(stats.get("broken", 0)),
        stale=_safe_int(stats.get("stale", 0)),
        category_counts=category_counts,
        top_domains=tuple(top_domains),
        degraded_message=str(degraded_message or "").strip(),
    )


def _is_recent(bookmark, cutoff: datetime) -> bool:
    created_at = getattr(bookmark, "created_at", "") or ""
    if not created_at:
        return False
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if created.tzinfo is not None:
            created = created.replace(tzinfo=None)
        return created >= cutoff
    except Exception:
        return str(created_at) >= cutoff.isoformat()


def _is_untagged(bookmark) -> bool:
    return not getattr(bookmark, "tags", None) and not getattr(bookmark, "ai_tags", None)


def build_filter_counts(bookmarks: Sequence, now: Optional[datetime] = None) -> FilterCountsViewModel:
    """Build quick-filter counts from bookmark-like objects."""
    bookmarks = list(bookmarks or [])
    now = now or datetime.now()
    week_ago = now - timedelta(days=7)
    return FilterCountsViewModel(
        all=len(bookmarks),
        pinned=sum(1 for bm in bookmarks if bool(getattr(bm, "is_pinned", False))),
        read_later=sum(1 for bm in bookmarks if bool(getattr(bm, "read_later", False))),
        recent=sum(1 for bm in bookmarks if _is_recent(bm, week_ago)),
        broken=sum(1 for bm in bookmarks if not bool(getattr(bm, "is_valid", True))),
        untagged=sum(1 for bm in bookmarks if _is_untagged(bm)),
        in_progress=sum(
            1
            for bm in bookmarks
            if getattr(bm, "reader_progress_state", "unread") == "in_progress"
        ),
        reminders=sum(1 for bm in bookmarks if _reminder_due(bm, now)),
    )


def _reminder_due(bookmark, now: datetime) -> bool:
    due = getattr(bookmark, "reminder_due", None)
    return bool(due and due(now.date()))


def build_collection_summary(
    *,
    visible_count: int,
    total_count: int,
    stats: Mapping,
    all_bookmarks: Sequence,
    query: str = "",
    quick_filter: str = "",
    current_category: Optional[str] = None,
    smart_collection: str = "",
) -> CollectionSummaryViewModel:
    """Build the summary strip state for the current library view."""
    if not isinstance(stats, Mapping):
        stats = {}
    all_bookmarks = list(all_bookmarks or [])
    visible_count = _safe_int(visible_count)
    total_count = _safe_int(total_count)

    metrics = {
        "visible": visible_count,
        "pinned": _safe_int(stats.get("pinned", 0)),
        "broken": _safe_int(stats.get("broken", 0)),
        "untagged": sum(1 for bm in all_bookmarks if _is_untagged(bm)),
    }

    query = str(query or "").strip()
    quick_filter = str(quick_filter or "").strip()
    current_category = str(current_category or "").strip()

    if total_count == 0:
        title = "No Bookmarks Yet"
        detail = (
            "Start with an import or save a single URL. Your library health, "
            "categories, and domains will appear here."
        )
    elif query:
        title = "Search Results"
        detail = format_plural(
            "Showing {count} bookmark for “{query}” out of {total} total.",
            "Showing {count} bookmarks for “{query}” out of {total} total.",
            visible_count,
            count=visible_count,
            query=truncate_middle(query, 64),
            total=format_compact_count(total_count),
        )
    elif quick_filter:
        title = f"{quick_filter.title()} View"
        detail = format_plural(
            "Showing {count} bookmark in this focused view.",
            "Showing {count} bookmarks in this focused view.",
            visible_count, count=visible_count,
        )
    elif current_category:
        title = current_category
        detail = format_plural(
            "Showing {count} bookmark in this category.",
            "Showing {count} bookmarks in this category.",
            visible_count, count=visible_count,
        )
    elif smart_collection:
        title = smart_collection
        detail = format_plural(
            "Showing {count} bookmark in this smart collection.",
            "Showing {count} bookmarks in this smart collection.",
            visible_count, count=visible_count,
        )
    else:
        category_counts = stats.get("category_counts", {})
        if not isinstance(category_counts, Mapping):
            category_counts = {}
        active_category_count = sum(
            1 for count in category_counts.values()
            if _safe_int(count) > 0
        )
        title = "Library Overview"
        detail = format_message(
            "{bookmarks} organized across {categories}.",
            bookmarks=format_plural(
                "{count} bookmark", "{count} bookmarks", total_count, count=total_count,
            ),
            categories=format_plural(
                "{count} category", "{count} categories",
                active_category_count, count=active_category_count,
            ),
        )

    return CollectionSummaryViewModel(title=title, detail=detail, metrics=metrics)


def _safe_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
