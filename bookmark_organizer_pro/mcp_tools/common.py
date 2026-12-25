"""Argument limits, the bookmark payload and service access every MCP tool shares."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from bookmark_organizer_pro.ai import AIConfigManager
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.search import MAX_SEARCH_QUERY_CHARS, search_input_problem
from bookmark_organizer_pro.services.citation_summarizer import CitationSummarizer
from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner
from bookmark_organizer_pro.services.digest import DailyDigestService
from bookmark_organizer_pro.services.embeddings import EmbeddingService
from bookmark_organizer_pro.services.flows import FlowManager
from bookmark_organizer_pro.services.highlight_workspace import HighlightWorkspaceService
from bookmark_organizer_pro.services.hybrid_search import HybridSearch
from bookmark_organizer_pro.services.rag_chat import CollectionChat
from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
from bookmark_organizer_pro.services.vector_store import VectorStore
from bookmark_organizer_pro.services.zip_export import ZipExporter


def _services():
    """The server's shared services, fetched each time a tool runs.

    mcp_server owns SERVICES, and the CLI and the tests swap it there, so the
    tools look it up through that module at call time instead of importing it
    when they load. That keeps mcp_tools free of any load-time import of the
    server.
    """
    from bookmark_organizer_pro import mcp_server

    return mcp_server._services()


class BookmarkServices:
    """Lazy holder for all the services the MCP server exposes."""

    def __init__(self):
        self.category_manager = CategoryManager()
        self.tag_manager = TagManager()
        self.bookmark_manager = BookmarkManager(self.category_manager, self.tag_manager)
        self.ai_config = AIConfigManager()
        self.embedder = EmbeddingService()
        self.vector_store = VectorStore(
            self.embedder,
            source_digest_resolver=self._source_digest,
        )
        self.hybrid = HybridSearch(self.vector_store)
        self.summarizer = CitationSummarizer(self.ai_config, self.embedder)
        self.chat = CollectionChat(self.ai_config, self.vector_store)
        self.flows = FlowManager()
        self.zip_exporter = ZipExporter()
        self.digest = DailyDigestService()
        self.reader_annotations = ReaderAnnotationStore()
        self.highlights_workspace = HighlightWorkspaceService(
            store=self.reader_annotations,
            bookmark_manager=self.bookmark_manager,
        )
        self.dead_links = DeadLinkScanner(
            get_bookmarks=lambda: self.bookmark_manager.get_all_bookmarks(),
        )

    def _source_digest(self, bookmark_id: int) -> Optional[str]:
        bookmark = self.bookmark_manager.get_bookmark(bookmark_id)
        if bookmark is None:
            return None
        return EmbeddingService.bookmark_source_digest(bookmark)



def _bm_to_dict(bm: Bookmark) -> Dict[str, Any]:
    return {
        "id": bm.id,
        "url": bm.url,
        "title": bm.title,
        "category": bm.full_category_path,
        "tags": list(bm.tags),
        "ai_tags": list(bm.ai_tags),
        "description": bm.description,
        "created_at": bm.created_at,
        "last_visited": bm.last_visited,
        "visit_count": bm.visit_count,
        "read_later": bm.read_later,
        "remind_on": bm.remind_on,
        "content_type": bm.content_type,
        "language": bm.language,
        "reading_time": bm.reading_time,
        "is_pinned": bm.is_pinned,
        "is_archived": bm.is_archived,
        "deleted_at": bm.deleted_at,
        "is_valid": bm.is_valid,
        "snapshot_path": bm.snapshot_path,
        "snapshot_mime_type": bm.snapshot_mime_type,
        "snapshot_sha256": bm.snapshot_sha256,
        "snapshot_backend": bm.snapshot_backend,
        "flow_id": bm.flow_id,
        "reader_progress": {
            "state": getattr(bm, "reader_progress_state", "unread"),
            "position": getattr(bm, "reader_progress_position", 0),
            "source_sha256": getattr(bm, "reader_progress_source_sha256", ""),
            "updated_at": getattr(bm, "reader_progress_updated_at", ""),
        },
        "youtube_transcript": {
            "available": bool(getattr(bm, "youtube_transcript_path", "")),
            "language": getattr(bm, "youtube_transcript_language", ""),
            "sha256": getattr(bm, "youtube_transcript_sha256", ""),
            "fetched_at": getattr(bm, "youtube_transcript_fetched_at", ""),
            "backend": getattr(bm, "youtube_transcript_backend", ""),
            "chars": getattr(bm, "youtube_transcript_chars", 0),
            "truncated": bool(getattr(bm, "youtube_transcript_truncated", False)),
        },
    }


# --- pure tool implementations ---------------------------------------------

_MAX_MCP_LIMIT = 500
_MAX_MCP_OFFSET = 100_000


def _clamp_limit(v: int, default: int = 50) -> int:
    try:
        return max(1, min(int(v), _MAX_MCP_LIMIT))
    except (TypeError, ValueError):
        return default


def _clamp_offset(v: int) -> int:
    try:
        return max(0, min(int(v), _MAX_MCP_OFFSET))
    except (TypeError, ValueError):
        return 0


class MCPInputError(ValueError):
    """An argument the server refuses. The message names the field and the limit."""


def _text(value: Any, max_len: int, field: str) -> str:
    """One string argument, refused rather than cut when it's too long.

    Cutting a note or a description short and reporting success leaves the
    client believing the whole text was saved.
    """
    text = str(value or "").strip()
    if len(text) > max_len:
        raise MCPInputError(
            f"{field} is {len(text)} characters long; the limit is {max_len}."
        )
    return text


def _items(values: Any, max_items: int, field: str) -> list:
    """One list argument, refused when it has too many entries."""
    items = list(values or [])
    if len(items) > max_items:
        raise MCPInputError(f"{field} has {len(items)} entries; the limit is {max_items}.")
    return items


def _search_text(query: Any, field: str = "query") -> str:
    """A search string within the length and term limits every surface shares."""
    text = _text(query, MAX_SEARCH_QUERY_CHARS, field)
    problem = search_input_problem(text)
    if problem:
        raise MCPInputError(problem)
    return text


def _edit(bookmark_id: int, change: Callable[[Bookmark], Any]) -> Optional[Bookmark]:
    """Change the current copy of one bookmark and save it.

    Editing an object read earlier and saving the whole library fails, or
    loses the edit, once another program has saved in between.
    """
    return _services().bookmark_manager.edit_bookmark(int(bookmark_id), change)


def _tag_list(tags: Optional[List[str]]) -> List[str]:
    return [t for t in (_text(tag, 200, "A tag") for tag in _items(tags, 100, "tags")) if t]
