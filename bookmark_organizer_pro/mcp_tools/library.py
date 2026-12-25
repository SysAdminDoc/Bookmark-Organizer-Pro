"""Library MCP tools: browse, search, add, and the tag and category lists."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from bookmark_organizer_pro.search import (
    MAX_SEARCH_QUERY_CHARS,
    MAX_SEARCH_QUERY_TERMS,
)
from bookmark_organizer_pro.mcp_tools.common import (
    _bm_to_dict,
    _clamp_limit,
    _clamp_offset,
    _search_text,
    _services,
    _tag_list,
    _text,
)


def t_list_bookmarks(limit: int = 50, offset: int = 0,
                     category: Optional[str] = None,
                     tag: Optional[str] = None,
                     read_later_only: bool = False) -> List[Dict]:
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    category = _text(category, 200, "category") if category else None
    tag = _text(tag, 200, "tag") if tag else None
    s = _services()
    bms = s.bookmark_manager.get_all_bookmarks()
    if category:
        bms = [b for b in bms if b.category == category or b.parent_category == category]
    if tag:
        tag_l = tag.lower()
        bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
    if read_later_only:
        bms = [b for b in bms if b.read_later]
    bms.sort(key=lambda b: b.created_at, reverse=True)
    return [_bm_to_dict(b) for b in bms[offset: offset + limit]]


def t_get_bookmark(bookmark_id: int) -> Optional[Dict]:
    bm = _services().bookmark_manager.get_bookmark(int(bookmark_id))
    return _bm_to_dict(bm) if bm else None


def t_search(query: str, limit: int = 25) -> List[Dict] | Dict[str, Any]:
    query = _text(query, MAX_SEARCH_QUERY_CHARS, "query")
    limit = _clamp_limit(limit, 25)
    s = _services()
    results, diagnostics = s.bookmark_manager.search_bookmarks_with_diagnostics(query)
    results = results[:limit]
    if diagnostics:
        return {
            "error": "Invalid search query",
            "query": query,
            "diagnostics": [
                diagnostic.to_dict()
                for diagnostic in diagnostics
            ],
        }
    return [_bm_to_dict(b) for b in results]


def t_semantic_search(query: str, k: int = 10) -> List[Dict]:
    query = _search_text(query)
    k = _clamp_limit(k, 10)
    s = _services()
    hits = s.vector_store.search(query, k=k)
    out: List[Dict] = []
    for hit in hits:
        bm = s.bookmark_manager.get_bookmark(hit["bookmark_id"])
        if bm is None:
            continue
        d = _bm_to_dict(bm)
        d["snippet"] = hit["text"][:300]
        d["score"] = hit["score"]
        out.append(d)
    return out


def t_similar_bookmarks(bookmark_id: int, limit: int = 10) -> Dict[str, Any]:
    """Nearest saved bookmarks and category suggestions from stored vectors only."""
    from bookmark_organizer_pro.services.vector_store import similar_report

    limit = min(_clamp_limit(limit, 10), 50)
    s = _services()
    return similar_report(s.vector_store, int(bookmark_id), s.bookmark_manager.get_bookmark, k=limit)


def t_hybrid_search(query: str, limit: int = 25, offset: int = 0) -> List[Dict]:
    query = _search_text(query)
    limit = _clamp_limit(limit, 25)
    offset = _clamp_offset(offset)
    s = _services()
    bms = s.bookmark_manager.get_all_bookmarks()
    out = []
    for r in s.hybrid.search(bms, query, limit=limit, offset=offset):
        d = _bm_to_dict(r.bookmark)
        d["score"] = r.score
        d["snippet"] = r.snippet
        out.append(d)
    return out


def t_add_bookmark(url: str, title: str = "", category: str = "",
                   tags: Optional[List[str]] = None) -> Optional[Dict]:
    from bookmark_organizer_pro.utils import validate_url
    # An MCP client may be relaying untrusted page content, so bound the
    # stored strings the way the REST surface already does.
    title = _text(title, 500, "title")
    category = _text(category, 200, "category")
    tags = _tag_list(tags)
    s = _services()
    # Validate URL before processing (match HTTP API's behavior)
    url = str(url or "").strip()
    is_valid, error = validate_url(url)
    if not is_valid or not url.startswith(("http://", "https://")):
        return {"error": error or "URL must start with http:// or https://"}
    existing = s.bookmark_manager.find_by_url(url)
    if existing:
        d = _bm_to_dict(existing)
        d["already_exists"] = True
        return d
    bm = s.bookmark_manager.add_bookmark_clean(
        url=url, title=title, category=category, tags=tags,
    )
    if bm:
        d = _bm_to_dict(bm)
        d["already_exists"] = False
        return d
    return None


def t_list_tags(limit: int = 100) -> List[Dict]:
    limit = _clamp_limit(limit, 100)
    s = _services()
    counts = s.bookmark_manager.get_tag_counts()
    items = sorted(counts.items(), key=lambda x: -x[1])[:limit]
    return [{"tag": t, "count": c} for t, c in items]


def t_list_categories() -> List[Dict]:
    s = _services()
    counts = s.bookmark_manager.get_category_counts()
    return [{"category": c, "count": n} for c, n in sorted(counts.items())]


LIBRARY_TOOLS = [
    ("list_bookmarks", t_list_bookmarks,
     "List bookmarks with optional category/tag/read-later filters, sorted newest first.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Max bookmarks to return (default 50)", "default": 50},
             "offset": {"type": "integer", "description": "Skip first N bookmarks for pagination", "default": 0},
             "category": {"type": "string", "description": "Filter by category name"},
             "tag": {"type": "string", "description": "Filter by tag (case-insensitive)"},
             "read_later_only": {"type": "boolean", "description": "If true, only return read-later bookmarks", "default": False},
         },
     }),
    ("get_bookmark", t_get_bookmark,
     "Get a single bookmark by its numeric ID.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID"},
         },
         "required": ["bookmark_id"],
     }),
    ("search_bookmarks", t_search,
     "Keyword search across bookmark titles, URLs, tags, and descriptions. Supports boolean operators (AND, OR) and field prefixes (title:, url:, tag:, category:). "
     f"A query is limited to {MAX_SEARCH_QUERY_CHARS} characters and {MAX_SEARCH_QUERY_TERMS} terms.",
     {
         "type": "object",
         "properties": {
             "query": {"type": "string", "description": "Search query string"},
             "limit": {"type": "integer", "description": "Max results (default 25)", "default": 25},
         },
         "required": ["query"],
     }),
    ("semantic_search", t_semantic_search,
     "Semantic vector search over ingested bookmark content. Requires running 'embed' first. Returns bookmarks ranked by meaning similarity.",
     {
         "type": "object",
         "properties": {
             "query": {"type": "string", "description": "Natural language query"},
             "k": {"type": "integer", "description": "Number of results (default 10)", "default": 10},
         },
         "required": ["query"],
     }),
    ("similar_bookmarks", t_similar_bookmarks,
     "List the saved bookmarks most like one bookmark and the top three categories they suggest for it, each with a score. "
     "Compares vectors already stored on this computer, so it never loads a model or goes online. "
     "Returns status 'ready', or 'missing', 'stale', 'not_indexed', 'empty' or 'not_found' with a message saying how to build the index.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark to compare"},
             "limit": {"type": "integer", "description": "How many similar bookmarks (default 10, max 50)", "default": 10},
         },
         "required": ["bookmark_id"],
     }),
    ("hybrid_search", t_hybrid_search,
     "Best-of-both-worlds search: fuses keyword and semantic results via Reciprocal Rank Fusion. Falls back to keyword-only if no embeddings exist.",
     {
         "type": "object",
         "properties": {
             "query": {"type": "string", "description": "Search query"},
             "limit": {"type": "integer", "description": "Max results (default 25)", "default": 25},
         },
         "required": ["query"],
     }),
    ("add_bookmark", t_add_bookmark,
     "Add a new bookmark with automatic categorization via 7,791 pattern rules across 48 categories and URL tracking-param cleaning.",
     {
         "type": "object",
         "properties": {
             "url": {"type": "string", "description": "The URL to bookmark (required)"},
             "title": {"type": "string", "description": "Display title (auto-fetched if blank)"},
             "category": {"type": "string", "description": "Category name (auto-categorized if blank)"},
             "tags": {"type": "array", "items": {"type": "string"}, "description": "Tags to apply"},
         },
         "required": ["url"],
     }),
    ("list_tags", t_list_tags,
     "List all tags with usage counts, sorted by most-used first.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Max tags to return (default 100)", "default": 100},
         },
     }),
    ("list_categories", t_list_categories,
     "List all categories with bookmark counts, sorted alphabetically.",
     {"type": "object", "properties": {}}),
]
