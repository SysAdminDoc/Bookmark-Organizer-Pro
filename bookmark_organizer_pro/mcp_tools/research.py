"""Research MCP tools: chat, summaries, the digest, broken links, flows, exports and snapshots."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from bookmark_organizer_pro.services.rag_chat import normalize_stream_chunk_chars
from bookmark_organizer_pro.mcp_tools.common import (
    BookmarkServices,
    _bm_to_dict,
    _items,
    _services,
    _text,
)


CHAT_STREAM_CONTRACT_VERSION = "bop.chat_stream.v1"
CHAT_STREAM_EVENT_TYPES = ("chunk", "complete")


def _resolve_chat_scope_ids(s: BookmarkServices, restrict_ids: Optional[List[int]] = None,
                            restrict_tag: str = "",
                            restrict_category: str = "") -> Optional[List[int]]:
    restrict_tag = _text(restrict_tag, 200, "restrict_tag")
    restrict_category = _text(restrict_category, 200, "restrict_category")
    ids = _items(restrict_ids, 1000, "restrict_ids") if restrict_ids is not None else None
    if restrict_tag or restrict_category:
        bms = s.bookmark_manager.get_all_bookmarks()
        if restrict_tag:
            tag_l = restrict_tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        if restrict_category:
            cat_l = restrict_category.lower()
            bms = [b for b in bms if b.category.lower() == cat_l]
        scope_ids = [b.id for b in bms]
        scope_set = set(scope_ids)
        ids = scope_ids if ids is None else [i for i in ids if i in scope_set]
    return ids


def t_chat(question: str, restrict_ids: Optional[List[int]] = None,
           restrict_tag: str = "", restrict_category: str = "") -> Dict:
    question = _text(question, 5000, "question")
    s = _services()
    ids = _resolve_chat_scope_ids(s, restrict_ids, restrict_tag, restrict_category)
    turn = s.chat.ask(question, restrict_ids=ids)
    return {
        "answer": turn.answer,
        "used_chunks": turn.used_chunks,
        "sources": turn.sources,
    }


def t_chat_stream(question: str, restrict_ids: Optional[List[int]] = None,
                  restrict_tag: str = "", restrict_category: str = "",
                  chunk_chars: int = 160,
                  on_event: Optional[Callable[[Any], None]] = None) -> Dict:
    question = _text(question, 5000, "question")
    s = _services()
    ids = _resolve_chat_scope_ids(s, restrict_ids, restrict_tag, restrict_category)
    chunk_size = normalize_stream_chunk_chars(chunk_chars)
    provider_streaming = False
    if hasattr(s.chat, "stream_answer"):
        stream_result = s.chat.stream_answer(
            question,
            restrict_ids=ids,
            chunk_chars=chunk_size,
            on_event=on_event,
        )
        if hasattr(stream_result, "turn"):
            turn = stream_result.turn
            events = stream_result.events
            provider_streaming = bool(stream_result.provider_streaming)
        else:
            turn, events = stream_result
    else:
        turn = s.chat.ask(question, restrict_ids=ids)
        from bookmark_organizer_pro.services.rag_chat import build_chat_stream_events
        events = build_chat_stream_events(turn, chunk_size)
    event_dicts = [event.to_dict() for event in events]
    chunk_count = sum(1 for event in event_dicts if event.get("type") == "chunk")
    return {
        "answer": turn.answer,
        "mode": "provider_stream_events" if provider_streaming else "chunked_response_events",
        "stream_contract_version": CHAT_STREAM_CONTRACT_VERSION,
        "stream_event_types": list(CHAT_STREAM_EVENT_TYPES),
        "provider_streaming": provider_streaming,
        "chunk_chars": chunk_size,
        "chunk_count": chunk_count,
        "event_count": len(event_dicts),
        "done": True,
        "used_chunks": turn.used_chunks,
        "sources": turn.sources,
        "chunk_provenance": turn.chunk_provenance,
        "events": event_dicts,
    }


async def _call_chat_stream_with_progress(
    ctx: Any,
    question: str,
    restrict_ids: Optional[List[int]] = None,
    restrict_tag: str = "",
    restrict_category: str = "",
    chunk_chars: int = 160,
) -> Dict:
    if ctx is None or not hasattr(ctx, "report_progress"):
        return t_chat_stream(question, restrict_ids, restrict_tag, restrict_category, chunk_chars)

    import queue

    events: queue.Queue[Any] = queue.Queue()
    done = object()

    def on_event(event: Any) -> None:
        if hasattr(event, "to_dict"):
            events.put(event.to_dict())
        else:
            events.put(event)

    def run_tool() -> Dict:
        try:
            return t_chat_stream(
                question,
                restrict_ids,
                restrict_tag,
                restrict_category,
                chunk_chars,
                on_event=on_event,
            )
        finally:
            events.put(done)

    task = asyncio.create_task(asyncio.to_thread(run_tool))
    progress_count = 0
    while True:
        event = await asyncio.to_thread(events.get)
        if event is done:
            break
        if not isinstance(event, dict) or event.get("type") != "chunk":
            continue
        progress_count += 1
        text = str(event.get("text", ""))
        message = text if len(text) <= 200 else f"{text[:197]}..."
        await ctx.report_progress(progress_count, None, message)

    result = await task
    total = result.get("chunk_count") or progress_count or 1
    await ctx.report_progress(total, total, "complete")
    return result


async def _report_chat_stream_progress(ctx: Any, result: Dict) -> None:
    if ctx is None or not hasattr(ctx, "report_progress"):
        return
    chunks = [
        event for event in result.get("events", [])
        if event.get("type") == "chunk"
    ]
    if not chunks:
        await ctx.report_progress(1, 1, "complete")
        return
    total = len(chunks)
    for index, event in enumerate(chunks, start=1):
        text = str(event.get("text", ""))
        message = text if len(text) <= 200 else f"{text[:197]}..."
        await ctx.report_progress(index, total, message)
    await ctx.report_progress(total, total, "complete")


def t_summarize(bookmark_id: int) -> Dict:
    s = _services()
    bm = s.bookmark_manager.get_bookmark(int(bookmark_id))
    if not bm:
        return {"error": "Bookmark not found"}
    summary = s.summarizer.summarize_bookmark(bm)
    return {
        "summary": summary.summary,
        "citations": [
            {
                "chunk_id": c.chunk_id,
                "char_start": c.char_start,
                "char_end": c.char_end,
                "text": c.text,
            }
            for c in summary.citations
        ],
        "model": summary.model,
    }


def t_daily_digest() -> Dict:
    s = _services()
    digest = s.digest.build(s.bookmark_manager.get_all_bookmarks())
    return {
        "generated_at": digest.generated_at,
        "sections": [
            {
                "title": sec.title,
                "description": sec.description,
                "bookmarks": [_bm_to_dict(b) for b in sec.bookmarks],
            }
            for sec in digest.sections
        ],
    }


def t_dead_links(include_hidden: bool = False) -> List[Dict]:
    s = _services()
    return [r.describe() for r in s.dead_links.list_dead_links(include_hidden=bool(include_hidden))]


def t_list_flows() -> List[Dict]:
    return [
        {"id": f.id, "name": f.name, "description": f.description,
         "step_count": len(f.steps)}
        for f in _services().flows.list_flows()
    ]


def t_get_flow(flow_id: str) -> Optional[Dict]:
    flow_id = _text(flow_id, 200, "flow_id")
    flow = _services().flows.get(flow_id)
    if flow is None:
        return None
    s = _services()
    out = flow.to_dict()
    for step in out["steps"]:
        bm = s.bookmark_manager.get_bookmark(step["bookmark_id"])
        if bm:
            step["bookmark"] = _bm_to_dict(bm)
    return out


def t_create_flow(name: str, description: str = "") -> Dict:
    name = _text(name, 200, "name")
    description = _text(description, 2000, "description")
    flow = _services().flows.create(name=name, description=description)
    return flow.to_dict()


def t_append_to_flow(flow_id: str, bookmark_id: int, note: str = "") -> Dict:
    flow_id = _text(flow_id, 200, "flow_id")
    note = _text(note, 5000, "note")
    s = _services()
    ok = s.flows.add_step(flow_id, int(bookmark_id), note=note)
    if not ok:
        return {"error": "Flow not found or bookmark already in flow"}
    flow = s.flows.get(flow_id)
    return flow.to_dict() if flow else {"error": "Flow not found"}


def t_export_zip(bookmark_id: int) -> Dict:
    s = _services()
    bm = s.bookmark_manager.get_bookmark(int(bookmark_id))
    if not bm:
        return {"error": "Bookmark not found"}
    ok, path_or_err = s.zip_exporter.export_one(bm)
    if ok:
        return {"path": path_or_err, "bookmark_id": bm.id}
    return {"error": path_or_err}


def t_export_to_obsidian(vault_path: str, tag_filter: str = "",
                         category_filter: str = "", since: str = "") -> Dict:
    from bookmark_organizer_pro.services.obsidian_export import export_collection
    vault_path = _text(vault_path, 1000, "vault_path")
    tag_filter = _text(tag_filter, 200, "tag_filter")
    category_filter = _text(category_filter, 200, "category_filter")
    since = _text(since, 40, "since")
    s = _services()
    bms = s.bookmark_manager.get_all_bookmarks()
    vault = Path(vault_path).expanduser().resolve()
    home = Path.home().resolve()
    if not vault.is_relative_to(home):
        return {"error": "vault_path must be under the user's home directory"}
    if not vault.is_dir():
        return {"error": "vault_path must be an existing directory"}
    paths = export_collection(bms, vault, tag_filter=tag_filter or None,
                              category_filter=category_filter or None,
                              since=since or None)
    return {"exported": len(paths), "vault": str(vault),
            "files": [p.name for p in paths[:50]]}


def t_list_snapshots(limit: int = 50) -> List[Dict]:
    from dataclasses import asdict
    # Looked up per call, so a reloaded constants module (a new data folder)
    # is seen here the way mcp_server sees it.
    from bookmark_organizer_pro.constants import SNAPSHOTS_DIR
    from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

    try:
        versions = SnapshotHistoryStore(SNAPSHOTS_DIR).list_all_versions(limit=max(1, limit))
        if versions:
            return [asdict(item) for item in versions]
    except (OSError, RuntimeError, ValueError):
        pass
    out = []
    if not SNAPSHOTS_DIR.is_dir():
        return out
    current = [
        path
        for path in SNAPSHOTS_DIR.iterdir()
        if path.is_file()
        and path.suffix.lower() in {".html", ".pdf", ".png", ".jpg", ".gif", ".webp"}
    ]
    for f in sorted(
        current,
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:max(1, limit)]:
        try:
            stat = f.stat()
            out.append({
                "filename": f.name,
                "mime_type": {
                    ".html": "text/html",
                    ".pdf": "application/pdf",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".gif": "image/gif",
                    ".webp": "image/webp",
                }[f.suffix.lower()],
                "size": stat.st_size,
                "modified": stat.st_mtime,
            })
        except OSError:
            continue
    return out


RESEARCH_TOOLS = [
    ("chat_with_collection", t_chat,
     "Ask a question about your bookmark collection using RAG. Can scope to a tag or category.",
     {
         "type": "object",
         "properties": {
             "question": {"type": "string", "description": "Your question about saved bookmarks"},
             "restrict_ids": {"type": "array", "items": {"type": "integer"}, "description": "Optional: limit retrieval to these bookmark IDs"},
             "restrict_tag": {"type": "string", "description": "Optional: scope retrieval to bookmarks with this tag"},
             "restrict_category": {"type": "string", "description": "Optional: scope retrieval to bookmarks in this category"},
         },
         "required": ["question"],
     }),
    ("chat_with_collection_stream", t_chat_stream,
     "Ask about your bookmark collection and return deterministic response events for streaming clients.",
     {
         "type": "object",
         "properties": {
             "question": {"type": "string", "description": "Your question about saved bookmarks"},
             "restrict_ids": {"type": "array", "items": {"type": "integer"}, "description": "Optional: limit retrieval to these bookmark IDs"},
             "restrict_tag": {"type": "string", "description": "Optional: scope retrieval to bookmarks with this tag"},
             "restrict_category": {"type": "string", "description": "Optional: scope retrieval to bookmarks in this category"},
             "chunk_chars": {"type": "integer", "description": "Target characters per response chunk (40-1000)", "default": 160},
         },
         "required": ["question"],
     }),
    ("summarize_bookmark", t_summarize,
     "Generate an AI summary of a bookmark with inline [#cN] citations that link back to specific text spans in the source.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID to summarize"},
         },
         "required": ["bookmark_id"],
     }),
    ("daily_digest", t_daily_digest,
     "Generate a daily digest with sections: on-this-day, this-week-last-year, rediscover (random older saves), read-later queue, and stale-but-loved.",
     {"type": "object", "properties": {}}),
    ("list_dead_links", t_dead_links,
     "List bookmarks the dead-link scanner has flagged as broken or redirected, each with its check history and review state.",
     {
         "type": "object",
         "properties": {
             "include_hidden": {
                 "type": "boolean", "default": False,
                 "description": "Also return links marked good, dismissed, waiting for a retry, or working again",
             },
         },
     }),
    ("list_flows", t_list_flows,
     "List all research flows (ordered, annotated bookmark sequences for research trails).",
     {"type": "object", "properties": {}}),
    ("get_flow", t_get_flow,
     "Get a specific research flow with all its steps and associated bookmarks.",
     {
         "type": "object",
         "properties": {
             "flow_id": {"type": "string", "description": "The flow ID"},
         },
         "required": ["flow_id"],
     }),
    ("create_flow", t_create_flow,
     "Create a new research flow (ordered bookmark sequence for a topic deep-dive).",
     {
         "type": "object",
         "properties": {
             "name": {"type": "string", "description": "Flow name"},
             "description": {"type": "string", "description": "Optional description"},
         },
         "required": ["name"],
     }),
    ("append_to_flow", t_append_to_flow,
     "Add a bookmark to an existing research flow, optionally with a per-step note.",
     {
         "type": "object",
         "properties": {
             "flow_id": {"type": "string", "description": "The flow ID to append to"},
             "bookmark_id": {"type": "integer", "description": "Bookmark ID to add"},
             "note": {"type": "string", "description": "Optional note for this step"},
         },
         "required": ["flow_id", "bookmark_id"],
     }),
    ("export_zip", t_export_zip,
     "Export a bookmark as a portable ZIP archive containing metadata, snapshot, extracted text, and notes.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "Bookmark ID to export"},
         },
         "required": ["bookmark_id"],
     }),
    ("export_to_obsidian", t_export_to_obsidian,
     "Export bookmarks to an Obsidian vault as Markdown files with YAML frontmatter.",
     {
         "type": "object",
         "properties": {
             "vault_path": {"type": "string", "description": "Path to the Obsidian vault directory"},
             "tag_filter": {"type": "string", "description": "Only export bookmarks with this tag"},
             "category_filter": {"type": "string", "description": "Only export bookmarks in this category"},
             "since": {"type": "string", "description": "Only export bookmarks created after this ISO date"},
         },
         "required": ["vault_path"],
     }),
    ("list_snapshots", t_list_snapshots,
     "List verified offline snapshots sorted by most recent first.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Max snapshots to return (default 50)", "default": 50},
         },
     }),
]
