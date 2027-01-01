"""Model Context Protocol (MCP) server for Bookmark Organizer Pro.

Exposes the local bookmark library as MCP tools so compatible clients can
query and manipulate it directly.

Run as:
    python -m bookmark_organizer_pro.mcp_server   # stdio transport

This module holds the transports, auth and server setup. The tool handlers
and their schemas live in bookmark_organizer_pro/mcp_tools/ by domain.

Tools exposed:
    list_bookmarks(limit, offset, category, tag) -> list
    get_bookmark(bookmark_id) -> dict
    search_bookmarks(query, limit) -> list                  (keyword)
    semantic_search(query, k) -> list                       (vector)
    hybrid_search(query, limit) -> list                     (RRF)
    add_bookmark(url, title, category, tags) -> dict
    list_tags() -> list
    list_categories() -> list
    get_extracted_text(bookmark_id) -> str
    get_extracted_text_page(bookmark_id, cursor, max_chars) -> dict
    list_reader_highlights(bookmark_id, limit, offset, due_only, filters) -> list
    list_due_reader_reviews(limit, offset) -> list
    export_reader_highlights(bookmark_id, filters) -> dict
    update_reader_highlight_note(highlight_id, note) -> dict
    relink_reader_highlight(highlight_id, char_start, char_end) -> dict
    record_reader_review(highlight_id, quality) -> dict
    chat_with_collection(question, restrict_ids) -> dict
    chat_with_collection_stream(question, restrict_ids, chunk_chars) -> dict
    summarize_bookmark(bookmark_id) -> dict                 (cited)
    youtube_transcript(bookmark_id, language, remove, timeout) -> dict
    daily_digest() -> list
    list_dead_links() -> list
    audit_tags(limit, offset) -> dict                       (tag merges to review)
    suggest_organization(limit, offset, min_support) -> dict
    list_flows() -> list
    get_flow(flow_id) -> dict
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import importlib
import json
import os
import sys
import threading
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional

from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.mcp_search_card import (
    MCP_UI_EXTENSION,
    SEARCH_CARD_DESCRIPTION,
    SEARCH_CARD_MIME_TYPE,
    SEARCH_CARD_NAME,
    SEARCH_CARD_RESOURCE_META,
    SEARCH_CARD_TOOL_UI,
    SEARCH_CARD_URI,
    search_card_resource_payload,
)
from bookmark_organizer_pro.services.mcp_auth import (
    MCP_READ_SCOPE,
    MCP_WRITE_SCOPE,
    READ_ONLY_TOOLS,
    MCPTokenManager,
)
from bookmark_organizer_pro.services.reader_annotations import EXTRACTED_TEXT_MAX_CHARS

# Tool specs and handlers live in mcp_tools/, one module per domain, and TOOLS
# below joins their lists in the order clients see. Everything that moved is
# imported back, so callers and tests keep importing it from mcp_server.
from bookmark_organizer_pro.mcp_tools.common import (  # noqa: F401
    _bm_to_dict,
    BookmarkServices,
    _clamp_limit,
    _clamp_offset,
    _edit,
    _items,
    _MAX_MCP_LIMIT,
    _MAX_MCP_OFFSET,
    MCPInputError,
    _search_text,
    _tag_list,
    _text,
)
from bookmark_organizer_pro.mcp_tools.library import (  # noqa: F401
    LIBRARY_TOOLS,
    t_add_bookmark,
    t_get_bookmark,
    t_hybrid_search,
    t_list_bookmarks,
    t_list_categories,
    t_list_tags,
    t_search,
    t_semantic_search,
    t_similar_bookmarks,
)
from bookmark_organizer_pro.mcp_tools.reader import (  # noqa: F401
    _bookmark_brief,
    _collect_workspace_highlights,
    _highlights_workspace,
    _preview_reconciled_reader_highlights,
    _reader_highlight_to_dict,
    READER_TOOLS,
    t_export_reader_highlights,
    t_get_extracted_text,
    t_get_extracted_text_page,
    t_list_due_reader_reviews,
    t_list_reader_highlights,
    t_record_reader_review,
    t_relink_reader_highlight,
    t_update_reader_highlight_note,
    t_youtube_transcript,
)
from bookmark_organizer_pro.mcp_tools.research import (  # noqa: F401
    _call_chat_stream_with_progress,
    CHAT_STREAM_CONTRACT_VERSION,
    CHAT_STREAM_EVENT_TYPES,
    _report_chat_stream_progress,
    RESEARCH_TOOLS,
    _resolve_chat_scope_ids,
    t_append_to_flow,
    t_chat,
    t_chat_stream,
    t_create_flow,
    t_daily_digest,
    t_dead_links,
    t_export_to_obsidian,
    t_export_zip,
    t_get_flow,
    t_list_flows,
    t_list_snapshots,
    t_summarize,
)
from bookmark_organizer_pro.mcp_tools.maintenance import (  # noqa: F401
    MAINTENANCE_TOOLS,
    _MAX_AUDIT_VARIANTS,
    _page_of,
    t_add_tags,
    t_audit_tags,
    t_delete_bookmark,
    t_list_trash,
    t_mark_read_later,
    t_purge_from_trash,
    t_remove_tags,
    t_restore_from_trash,
    t_suggest_organization,
    t_toggle_pin,
    t_update_bookmark,
    _UPDATE_FIELDS,
)


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


SERVICES: Optional[BookmarkServices] = None
AUTH: Optional[MCPTokenManager] = None
_INIT_LOCK = threading.Lock()


def _services() -> BookmarkServices:
    global SERVICES
    if SERVICES is None:
        with _INIT_LOCK:
            if SERVICES is None:
                SERVICES = BookmarkServices()
    # Only the desktop watches the library file. Every tool and resource
    # starts here, so each one sees what another program saved meanwhile.
    manager = getattr(SERVICES, "bookmark_manager", None)
    refresh = getattr(manager, "refresh_if_changed", None)
    if callable(refresh):
        refresh()
    return SERVICES


def _auth() -> MCPTokenManager:
    global AUTH
    if AUTH is None:
        with _INIT_LOCK:
            if AUTH is None:
                AUTH = MCPTokenManager()
    return AUTH


def _check_mcp_auth(token: Optional[str], tool_name: str) -> Optional[str]:
    """Validate MCP auth token. Returns error message or None on success.

    When no tokens are configured, all calls are allowed (open mode).
    """
    mgr = _auth()
    if not mgr.has_credentials("mcp"):
        return None
    if not token:
        return "Authentication required. Create a token with MCPTokenManager."
    if not mgr.validate(token, tool_name):
        return "Invalid token or insufficient permissions for this tool."
    return None


def _authorize_mcp_operation(token: Optional[str], method: str,
                             name: Optional[str] = None) -> tuple[int, Optional[str]]:
    """Authorize an MCP protocol operation using the raw-server token policy."""
    mgr = _auth()
    if not mgr.has_credentials("mcp"):
        return 200, None
    if not token:
        return 401, "Authentication required. Provide a Bearer token."
    if method == "tools/call":
        if not name:
            return 403, "Token scope does not permit this tool."
        required_scope = (
            MCP_READ_SCOPE
            if name in READ_ONLY_TOOLS
            else MCP_WRITE_SCOPE
        )
        operation = f"mcp:{name}"
    elif method in {
        "tools/list", "resources/list", "resources/templates/list",
        "resources/read", "prompts/list", "prompts/get",
    }:
        required_scope = MCP_READ_SCOPE
        operation = f"mcp:{method}"
    else:
        required_scope = MCP_READ_SCOPE
        operation = f"mcp:{method or 'unknown'}"
    result = mgr.authorize(
        token,
        required_scope,
        operation=operation,
        audience="mcp",
    )
    if result.allowed:
        return 200, None
    if result.reason == "insufficient_scope":
        return 403, "Token scope does not permit this operation."
    if result.reason == "credential_store_recovery_required":
        return 503, "Credential store recovery is required."
    return 401, "Invalid, expired, or revoked Bearer token."


MCP_TOOL_LIST_TTL_MS = 300_000
MCP_TOOL_LIST_CACHE_SCOPE = "public"

MCP_READ_ONLY_TOOLS = {
    "list_bookmarks", "get_bookmark", "search_bookmarks",
    "semantic_search", "hybrid_search", "similar_bookmarks", "list_tags", "list_categories",
    "get_extracted_text", "get_extracted_text_page", "daily_digest", "list_dead_links",
    "list_flows", "get_flow", "list_snapshots",
    "list_trash", "audit_tags", "suggest_organization",
    "list_reader_highlights", "list_due_reader_reviews", "export_reader_highlights",
    "chat_with_collection", "chat_with_collection_stream", "summarize_bookmark",
}

#: Tools that change the library, a flow, a highlight or files on disk. Each
#: is one of the two kinds below, so a client can tell an add from an overwrite.
MCP_WRITE_TOOLS = {
    "add_bookmark", "delete_bookmark", "update_bookmark", "restore_from_trash",
    "purge_from_trash", "toggle_pin", "mark_read_later", "add_tags", "remove_tags",
    "create_flow", "append_to_flow", "export_zip", "export_to_obsidian",
    "youtube_transcript", "update_reader_highlight_note", "relink_reader_highlight",
    "record_reader_review",
}

#: Writers that can replace or remove something that was already there.
MCP_DESTRUCTIVE_TOOLS = {
    "delete_bookmark", "purge_from_trash", "update_bookmark", "toggle_pin",
    "mark_read_later", "add_tags", "remove_tags",
    "youtube_transcript", "export_to_obsidian", "update_reader_highlight_note",
    "relink_reader_highlight", "record_reader_review",
}

MCP_OPEN_WORLD_TOOLS = {
    "add_bookmark", "youtube_transcript", "chat_with_collection", "chat_with_collection_stream", "summarize_bookmark",
}

#: Short names a client shows instead of the tool identifier.
MCP_TOOL_TITLES = {
    "list_bookmarks": "List bookmarks",
    "get_bookmark": "Get a bookmark",
    "search_bookmarks": "Search bookmarks",
    "semantic_search": "Search by meaning",
    "hybrid_search": "Search by words and meaning",
    "similar_bookmarks": "Find similar bookmarks",
    "add_bookmark": "Add a bookmark",
    "list_tags": "List tags",
    "list_categories": "List categories",
    "get_extracted_text": "Read a saved page's text",
    "get_extracted_text_page": "Read a saved page's text a page at a time",
    "youtube_transcript": "Fetch or remove a YouTube transcript",
    "list_reader_highlights": "List highlights",
    "list_due_reader_reviews": "List highlights due for review",
    "export_reader_highlights": "Export highlights as Markdown",
    "update_reader_highlight_note": "Change a highlight's note",
    "relink_reader_highlight": "Reattach a highlight",
    "record_reader_review": "Record a highlight review",
    "chat_with_collection": "Ask about your bookmarks",
    "chat_with_collection_stream": "Ask about your bookmarks (streamed)",
    "summarize_bookmark": "Summarize a bookmark",
    "daily_digest": "Daily digest",
    "list_dead_links": "List broken links",
    "list_flows": "List research flows",
    "get_flow": "Get a research flow",
    "create_flow": "Create a research flow",
    "append_to_flow": "Add a bookmark to a flow",
    "export_zip": "Export a bookmark as a ZIP file",
    "export_to_obsidian": "Export to an Obsidian vault",
    "list_snapshots": "List saved page copies",
    "delete_bookmark": "Move a bookmark to Trash",
    "audit_tags": "Find tags spelled several ways",
    "suggest_organization": "Suggest better categories",
    "list_trash": "List Trash",
    "restore_from_trash": "Restore from Trash",
    "purge_from_trash": "Delete from Trash for good",
    "update_bookmark": "Edit a bookmark",
    "toggle_pin": "Pin or unpin a bookmark",
    "mark_read_later": "Add to or remove from Read Later",
    "add_tags": "Add tags",
    "remove_tags": "Remove tags",
}

#: Comma-separated tool names. When set, the server lists and runs only those.
MCP_TOOLS_ENV = "BOOKMARK_MCP_TOOLS"


def _exposed_tool_names() -> set[str]:
    """Tools this server offers: all of them, or the ones the setting names."""
    available = {name for name, _, _, _ in TOOLS}
    raw = os.environ.get(MCP_TOOLS_ENV, "").strip()
    if not raw:
        return available
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    unknown = sorted(wanted - available)
    if unknown:
        log.warning(f"{MCP_TOOLS_ENV} names tools this server doesn't have: {', '.join(unknown)}")
    return wanted & available


def _mcp_protocol_version() -> str:
    types = _try_import("mcp.types")
    if types is not None:
        version = getattr(types, "LATEST_PROTOCOL_VERSION", None)
        if version:
            return str(version)
    return "2025-11-25"


def _tool_annotations(name: str) -> Dict[str, Any]:
    read_only = name in MCP_READ_ONLY_TOOLS
    return {
        "title": MCP_TOOL_TITLES.get(name, name),
        "readOnlyHint": read_only,
        "destructiveHint": name in MCP_DESTRUCTIVE_TOOLS,
        "idempotentHint": read_only,
        "openWorldHint": name in MCP_OPEN_WORLD_TOOLS,
    }


def _tool_meta(name: str) -> Dict[str, Any]:
    meta = {
        "io.modelcontextprotocol/protocolVersion": _mcp_protocol_version(),
        "io.modelcontextprotocol/statelessReady": True,
        "io.modelcontextprotocol/method": "tools/call",
        "io.modelcontextprotocol/name": name,
    }
    if name == "chat_with_collection_stream":
        meta["io.bookmarkorganizer/streamContractVersion"] = CHAT_STREAM_CONTRACT_VERSION
        meta["io.bookmarkorganizer/streamEventTypes"] = list(CHAT_STREAM_EVENT_TYPES)
    if name == "search_bookmarks":
        # Hosts that render MCP Apps show results in the card; others ignore it.
        meta["ui"] = dict(SEARCH_CARD_TOOL_UI)
    return meta


def _list_result_cache_kwargs() -> Dict[str, Any]:
    return {
        "ttlMs": MCP_TOOL_LIST_TTL_MS,
        "cacheScope": MCP_TOOL_LIST_CACHE_SCOPE,
    }


def _mcp_tool_definition(types: Any, name: str, desc: str, schema: Dict[str, Any]) -> Any:
    return types.Tool(
        name=name,
        title=MCP_TOOL_TITLES.get(name, name),
        description=desc,
        inputSchema=schema,
        annotations=_tool_annotations(name),
        _meta=_tool_meta(name),
    )


def _build_mcp_tools_result(types: Any) -> Any:
    exposed = _exposed_tool_names()
    tools = [
        _mcp_tool_definition(types, name, desc, schema)
        for name, _, desc, schema in TOOLS
        if name in exposed
    ]
    return types.ListToolsResult(tools=tools, **_list_result_cache_kwargs())


MCP_RESOURCE_DEFINITIONS = (
    (
        "bookmarks://library",
        "Bookmark library summary",
        "Total bookmarks, categories, tags, broken counts, and recent changes.",
    ),
    (
        "bookmarks://stats",
        "Bookmark statistics",
        "Full collection statistics.",
    ),
    (
        "bookmarks://reader/highlights",
        "Reader highlights summary",
        "Recent reader highlights plus total and due-review counts.",
    ),
    (
        "bookmarks://reader/reviews/due",
        "Due reader reviews",
        "Highlights currently due for review.",
    ),
)


def _mcp_resource_definition(types: Any, uri: str, name: str, desc: str) -> Any:
    return types.Resource(
        name=name,
        title=name,
        uri=uri,
        description=desc,
        mimeType="application/json",
        _meta={
            "io.modelcontextprotocol/protocolVersion": _mcp_protocol_version(),
            "io.modelcontextprotocol/statelessReady": True,
            "io.modelcontextprotocol/method": "resources/read",
            "io.modelcontextprotocol/name": uri,
        },
    )


def _build_mcp_resources_result(types: Any) -> Any:
    resources = [
        _mcp_resource_definition(types, uri, name, desc)
        for uri, name, desc in MCP_RESOURCE_DEFINITIONS
    ]
    resources.append(types.Resource(
        name=SEARCH_CARD_NAME,
        title="Search results card",
        uri=SEARCH_CARD_URI,
        description=SEARCH_CARD_DESCRIPTION,
        mimeType=SEARCH_CARD_MIME_TYPE,
        _meta=SEARCH_CARD_RESOURCE_META,
    ))
    return types.ListResourcesResult(resources=resources)


def _library_resource_payload() -> str:
    svc = _services()
    stats = svc.bookmark_manager.get_statistics()
    recent = sorted(
        svc.bookmark_manager.get_all_bookmarks(),
        key=lambda b: b.modified_at or b.created_at or "",
        reverse=True,
    )[:5]
    return json.dumps({
        "total_bookmarks": stats.get("total_bookmarks", 0),
        "categories": stats.get("total_categories", 0),
        "tags": stats.get("total_tags", 0),
        "broken": stats.get("broken", 0),
        "recent": [
            {"id": bm.id, "title": bm.title, "url": bm.url,
             "modified_at": bm.modified_at}
            for bm in recent
        ],
    }, indent=2)


def _stats_resource_payload() -> str:
    svc = _services()
    return json.dumps(svc.bookmark_manager.get_statistics(), indent=2, default=str)


def _due_review_count() -> int:
    """Highlights due for review, leaving out bookmarks that are in Trash."""
    svc = _services()
    library = [bookmark.id for bookmark in svc.bookmark_manager.get_all_bookmarks()]
    return len(svc.reader_annotations.due_for_review(bookmark_ids=library))


def _reader_highlights_resource_payload() -> str:
    highlights = t_list_reader_highlights(limit=25)
    due = t_list_due_reader_reviews(limit=25)
    return json.dumps({
        "total_highlights": len(_services().reader_annotations.list_all()),
        "due_reviews": _due_review_count(),
        "recent": highlights,
        "due": due,
    }, indent=2, default=str)


def _reader_due_reviews_resource_payload() -> str:
    due = t_list_due_reader_reviews(limit=50)
    return json.dumps({
        "due_reviews": _due_review_count(),
        "highlights": due,
    }, indent=2, default=str)


def _mcp_resource_payload(uri: str) -> Optional[str]:
    normalized = str(uri).rstrip("/")
    handlers = {
        "bookmarks://library": _library_resource_payload,
        "bookmarks://stats": _stats_resource_payload,
        "bookmarks://reader/highlights": _reader_highlights_resource_payload,
        "bookmarks://reader/reviews/due": _reader_due_reviews_resource_payload,
    }
    handler = handlers.get(normalized)
    if handler is None:
        return None
    return handler()


def _build_mcp_resource_read_result(types: Any, uri: str) -> Any:
    if str(uri) == SEARCH_CARD_URI:
        return types.ReadResourceResult(contents=[types.TextResourceContents(
            uri=SEARCH_CARD_URI,
            mimeType=SEARCH_CARD_MIME_TYPE,
            text=search_card_resource_payload(),
            _meta=SEARCH_CARD_RESOURCE_META,
        )])
    payload = _mcp_resource_payload(uri)
    if payload is None:
        raise ValueError(f"Unknown resource: {uri}")
    normalized = str(uri).rstrip("/")
    return types.ReadResourceResult(
        contents=[
            types.TextResourceContents(
                uri=normalized,
                mimeType="application/json",
                text=payload,
            ),
        ],
    )


def _set_fastmcp_tool_list_cache_hint(mcp_app: Any) -> None:
    """Let clients cache tools/list, and only tools/list, for five minutes.

    FastMCP's own ``cache_ttl`` covers every cacheable method, resources/read
    included, which would hand out a stale library summary. The SDK reads its
    per-method hints from the low-level server on each request, so this adds
    the tools/list entry alone.
    """
    caching = _try_import("mcp.server.caching")
    hints = getattr(getattr(mcp_app, "_mcp_server", None), "cache_hints", None)
    if caching is None or not isinstance(hints, dict):
        log.warning("FastMCP server has no per-method cache hints; tools/list goes out uncached")
        return
    hints["tools/list"] = caching.CacheHint(
        ttl_ms=MCP_TOOL_LIST_TTL_MS, scope=MCP_TOOL_LIST_CACHE_SCOPE,
    )


MCP_HTTP_MAX_BODY = 4 * 1024 * 1024
_WILDCARD_BINDS = {"0.0.0.0", "::", "[::]", "*", ""}


class MCPHTTPHeaderValidationMiddleware:
    """Protect Streamable HTTP origin, host, mirrored headers, and auth."""

    NAMED_METHODS = {"tools/call", "resources/read", "prompts/get"}
    HEADER_MISMATCH = -32020

    def __init__(self, app: Any, allowed_hosts: Optional[set[str]] = None):
        self.app = app
        self.allowed_hosts = {
            host.strip("[]").lower() for host in (allowed_hosts or set()) if host
        }

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = self._headers(scope)
        boundary_error = self._validate_request_boundary(headers, scope.get("scheme") or "http")
        if boundary_error:
            await self._send_error(send, boundary_error[0], boundary_error[1])
            return

        if scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return

        declared = headers.get("content-length")
        if declared is not None:
            if not declared.isdigit():
                await self._send_error(send, 400, "Content-Length must be a whole number")
                return
            if int(declared) > MCP_HTTP_MAX_BODY:
                await self._send_error(send, 413, self._too_large)
                return

        buffer = bytearray()
        more_body = True
        while more_body:
            message = await receive()
            buffer += message.get("body", b"")
            if len(buffer) > MCP_HTTP_MAX_BODY:
                await self._send_error(send, 413, self._too_large)
                return
            more_body = bool(message.get("more_body", False))
        body = bytes(buffer)

        error = self._validate(scope, body, headers)
        if error:
            await self._send_error(send, *error)
            return

        sent = False

        async def replay_receive() -> Dict[str, Any]:
            nonlocal sent
            if sent:
                # A streamed reply keeps listening for the client to hang up.
                # Only the real channel waits; an answer made up here would
                # spin that listener and freeze the whole server.
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay_receive, send)

    @staticmethod
    def _headers(scope: Dict[str, Any]) -> Dict[str, str]:
        return {
            key.decode("latin-1").lower(): value.decode("latin-1").strip()
            for key, value in scope.get("headers", [])
        }

    _too_large = f"Request body is over the {MCP_HTTP_MAX_BODY // (1024 * 1024)} MiB limit"
    _DEFAULT_PORTS = {"http": 80, "https": 443}

    @staticmethod
    def _host_name(value: str) -> str:
        try:
            parsed = urlsplit(f"//{value}")
            return (parsed.hostname or "").lower()
        except ValueError:
            return ""

    @classmethod
    def _endpoint(cls, scheme: str, authority: str) -> Optional[tuple[str, str, int]]:
        """Scheme, host and port of an authority, with the scheme's default port filled in."""
        scheme = (scheme or "").lower()
        try:
            parsed = urlsplit(f"//{authority}")
            port = parsed.port
        except ValueError:
            return None
        host = (parsed.hostname or "").lower()
        if not host:
            return None
        port = port if port is not None else cls._DEFAULT_PORTS.get(scheme)
        return (scheme, host, port) if port is not None else None

    def _validate_request_boundary(self, headers: Dict[str, str],
                                   scheme: str = "http") -> Optional[tuple[int, str]]:
        host = self._host_name(headers.get("host", ""))
        if self.allowed_hosts and host not in self.allowed_hosts:
            return 421, "Host header is not allowed for this MCP endpoint"
        origin = headers.get("origin")
        if origin:
            try:
                parsed = urlsplit(origin)
                origin_endpoint = self._endpoint(parsed.scheme, parsed.netloc)
            except ValueError:
                origin_endpoint = None
            request_endpoint = self._endpoint(scheme, headers.get("host", ""))
            if origin_endpoint is None or origin_endpoint != request_endpoint:
                return 403, "Cross-origin MCP requests are not allowed"
        return None

    @staticmethod
    def _bearer_token(headers: Dict[str, str]) -> Optional[str]:
        authorization = headers.get("authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not token.strip():
            return None
        return token.strip()

    def _validate(self, scope: Dict[str, Any], body: bytes,
                  headers: Optional[Dict[str, str]] = None) -> Optional[tuple[int, str]]:
        # The SDK also accepts UTF-16, UTF-32 and a byte order mark, so a body
        # this check cannot read must stop here instead of passing unchecked.
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            return 400, "Request body must be JSON encoded as UTF-8 without a byte order mark"
        if not isinstance(payload, dict):
            return 400, "Request body must be a single JSON-RPC object"

        # Without a usable method there is still a token to check.
        method = payload.get("method")
        if not isinstance(method, str):
            method = ""

        headers = headers or self._headers(scope)
        # The spec's HeaderMismatch error. A plain-text 400 tells a current
        # client to fall back to the old initialize handshake instead.
        mismatch = {"code": self.HEADER_MISMATCH, "id": payload.get("id")}
        header_method = headers.get("mcp-method")
        if header_method is not None and header_method != method:
            return 400, "Mcp-Method header must match JSON-RPC method", mismatch

        expected_name = None
        params = payload.get("params")
        if method in self.NAMED_METHODS and isinstance(params, dict):
            for field in ("name", "uri"):
                value = params.get(field)
                if isinstance(value, str) and value:
                    expected_name = value
                    break
        header_name = self._decoded_header_value(headers.get("mcp-name"))
        if expected_name and header_name is not None and header_name != expected_name:
            return 400, "Mcp-Name header must match JSON-RPC params.name or params.uri", mismatch

        status, auth_error = _authorize_mcp_operation(
            self._bearer_token(headers), method, expected_name,
        )
        return (status, auth_error) if auth_error else None

    @staticmethod
    def _decoded_header_value(value: Optional[str]) -> Optional[str]:
        """A mirrored header value, with the spec's ``=?base64?...?=`` form decoded.

        Clients send a name or URI that isn't plain ASCII in that form. One that
        won't decode comes back as itself, so it can't match the body.
        """
        if value is None or not (value.startswith("=?base64?") and value.endswith("?=")):
            return value
        try:
            return base64.b64decode(value[9:-2], validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return value

    async def _send_error(self, send: Any, status: int, message: str,
                          rpc_error: Optional[Dict[str, Any]] = None) -> None:
        if rpc_error is None:
            body = message.encode("utf-8")
            content_type = b"text/plain; charset=utf-8"
        else:
            body = json.dumps({
                "jsonrpc": "2.0",
                "id": rpc_error.get("id"),
                "error": {"code": rpc_error["code"], "message": message},
            }).encode("utf-8")
            content_type = b"application/json"
        response_headers = [
            (b"content-type", content_type),
            (b"content-length", str(len(body)).encode("ascii")),
        ]
        if status == 401:
            response_headers.append((b"www-authenticate", b"Bearer"))
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": response_headers,
        })
        await send({"type": "http.response.body", "body": body, "more_body": False})


def _mcp_http_middleware(host: str = "127.0.0.1") -> List[Any]:
    from starlette.middleware import Middleware
    allowed_hosts = {host}
    if _is_loopback_bind(host):
        allowed_hosts.update({"127.0.0.1", "::1", "localhost"})
    return [Middleware(
        MCPHTTPHeaderValidationMiddleware,
        allowed_hosts=allowed_hosts,
    )]


# --- MCP integration --------------------------------------------------------

TOOLS = [*LIBRARY_TOOLS, *READER_TOOLS, *RESEARCH_TOOLS, *MAINTENANCE_TOOLS]


def _build_raw_mcp_server(server_module: Any, types: Any) -> Any:
    """The low-level SDK server the stdio fallback runs when FastMCP is absent.

    SDK 2 takes each handler in the ``Server(...)`` constructor as an
    ``(ctx, params)`` coroutine that returns the whole result.
    """

    def _text_result(text: str, is_error: bool = False) -> Any:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], is_error=is_error,
        )

    async def _list_tools(ctx: Any, params: Any = None) -> Any:
        return _build_mcp_tools_result(types)

    async def _list_resources(ctx: Any, params: Any = None) -> Any:
        return _build_mcp_resources_result(types)

    async def _read_resource(ctx: Any, params: Any) -> Any:
        return _build_mcp_resource_read_result(types, str(params.uri))

    async def _call_tool(ctx: Any, params: Any) -> Any:
        name = params.name
        args = dict(params.arguments or {})
        token = args.pop("_auth_token", None)
        auth_err = _check_mcp_auth(token, name)
        if auth_err:
            return _text_result(json.dumps({"error": auth_err}))
        impl = next((fn for tname, fn, _, _ in TOOLS if tname == name), None)
        if impl is None or name not in _exposed_tool_names():
            return _text_result(f"Unknown tool: {name}")
        try:
            result = impl(**args)
        except MCPInputError as exc:
            return _text_result(str(exc), is_error=True)
        except TypeError as exc:
            return _text_result(f"Bad arguments: {exc}")
        except Exception:
            log.exception(f"MCP tool {name} failed")
            return _text_result("Error: internal server error (see logs)")
        return _text_result(json.dumps(result, indent=2, default=str))

    server = server_module.Server(
        "bookmark-organizer-pro",
        version=APP_VERSION,
        on_list_tools=_list_tools,
        on_list_resources=_list_resources,
        on_read_resource=_read_resource,
        on_call_tool=_call_tool,
    )
    # Say the server offers MCP Apps (the search card), as FastMCP does.
    server.extensions[MCP_UI_EXTENSION] = {}
    return server


async def serve_stdio() -> int:
    """Run the MCP server over stdio. Requires `mcp` package."""
    mcp = _try_import("mcp")
    if mcp is None:
        print("error: install `mcp` (pip install mcp) to run the MCP server",
              file=sys.stderr)
        return 1
    server_module = _try_import("mcp.server")
    stdio = _try_import("mcp.server.stdio")
    types = _try_import("mcp.types")
    if server_module is None or stdio is None or types is None:
        print("error: incomplete MCP installation", file=sys.stderr)
        return 1

    server = _build_raw_mcp_server(server_module, types)
    # The SDK's stdio transport moves fd 0 aside while it serves, so a native
    # library that checks the standard handles while it loads can't stall
    # behind the transport's open read on the pipe.
    async with stdio.stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())
    return 0


FASTMCP_FALLBACK_CAPABILITIES = (
    "automatic tool schemas",
    "tool annotations",
    "tool-list cache hints",
)


def fastmcp_transport_status(module=None, *, built=None) -> Dict[str, Any]:
    """Report whether the FastMCP transport can be built, and why not.

    An installed but unusable FastMCP is a defect worth surfacing: the server
    still starts on the raw SDK and silently drops the capabilities below. A
    FastMCP that is simply absent is an expected configuration, not a problem.

    ``built`` is the server object the caller actually built. Passing it makes
    this report describe the transport in use rather than a second, independent
    probe, which could disagree with it in either direction and turn the log
    into a guess.
    """
    fastmcp_mod = module if module is not None else _try_import("fastmcp")
    version = str(getattr(fastmcp_mod, "__version__", "") or "") if fastmcp_mod else ""
    if fastmcp_mod is None:
        return {
            "transport": "raw-sdk",
            "installed": False,
            "version": "",
            "reason": "fastmcp is not installed",
            "degraded": False,
            "lost_capabilities": list(FASTMCP_FALLBACK_CAPABILITIES),
        }
    factory = getattr(fastmcp_mod, "FastMCP", None)
    if factory is None:
        return {
            "transport": "raw-sdk",
            "installed": True,
            "version": version,
            "reason": "fastmcp is installed but exports no FastMCP attribute",
            "degraded": True,
            "lost_capabilities": list(FASTMCP_FALLBACK_CAPABILITIES),
        }
    if built is None:
        try:
            factory("bookmark-organizer-pro-probe")
        except Exception as exc:
            return {
                "transport": "raw-sdk",
                "installed": True,
                "version": version,
                "reason": (
                    "fastmcp.FastMCP could not be constructed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "degraded": True,
                "lost_capabilities": list(FASTMCP_FALLBACK_CAPABILITIES),
            }
    elif built is False:
        return {
            "transport": "raw-sdk",
            "installed": True,
            "version": version,
            "reason": "fastmcp is installed but the server could not be built from it",
            "degraded": True,
            "lost_capabilities": list(FASTMCP_FALLBACK_CAPABILITIES),
        }
    return {
        "transport": "fastmcp",
        "installed": True,
        "version": version,
        "reason": "",
        "degraded": False,
        "lost_capabilities": [],
    }


def _report_transport_status(status: Dict[str, Any]) -> None:
    """Log the transport decision, loudly when a usable FastMCP failed."""
    if status["transport"] == "fastmcp":
        log.info("Using FastMCP transport (auto-schema + ToolAnnotations)")
        return
    lost = ", ".join(status["lost_capabilities"])
    if status["degraded"]:
        log.warning(
            f"FastMCP transport unavailable: {status['reason']}. "
            f"Falling back to the raw MCP SDK without {lost}."
        )
    else:
        log.info(f"FastMCP not available, using raw mcp SDK fallback (no {lost})")


def _build_fastmcp_server():
    """Build an MCP server using FastMCP 4.x if available. Returns None if not installed."""
    fastmcp_mod = _try_import("fastmcp")
    if fastmcp_mod is None:
        return None
    FastMCP = getattr(fastmcp_mod, "FastMCP", None)
    if FastMCP is None:
        return None
    try:
        # Without a version FastMCP reports its own in serverInfo.
        mcp_app = FastMCP("bookmark-organizer-pro", version=APP_VERSION)
    except Exception:
        return None
    Context = getattr(fastmcp_mod, "Context", None)
    if Context is not None:
        globals()["_FastMCPContext"] = Context

    exposed = _exposed_tool_names()

    def tool(name: str, description: str):
        if name not in exposed:
            return lambda fn: fn
        return mcp_app.tool(
            name=name,
            title=MCP_TOOL_TITLES.get(name, name),
            description=description,
            annotations=_tool_annotations(name),
            meta=_tool_meta(name),
        )

    @tool("list_bookmarks", "List bookmarks with optional category/tag/read-later filters, sorted newest first.")
    def list_bookmarks(limit: int = 50, offset: int = 0, category: str | None = None,
                       tag: str | None = None, read_later_only: bool = False) -> list[dict]:
        return t_list_bookmarks(limit, offset, category, tag, read_later_only)

    @tool("get_bookmark", "Get a single bookmark by its numeric ID.")
    def get_bookmark(bookmark_id: int) -> dict | None:
        return t_get_bookmark(bookmark_id)

    @tool("search_bookmarks", "Advanced search across bookmark fields with positional diagnostics.")
    def search_bookmarks(query: str, limit: int = 25) -> list[dict] | dict:
        return t_search(query, limit)

    @tool("semantic_search", "Semantic vector search over ingested bookmark content.")
    def semantic_search(query: str, k: int = 10) -> list[dict]:
        return t_semantic_search(query, k)

    @tool("similar_bookmarks", "Nearest saved bookmarks and category suggestions from the local vector index.")
    def similar_bookmarks(bookmark_id: int, limit: int = 10) -> dict:
        return t_similar_bookmarks(bookmark_id, limit)

    @tool("hybrid_search","Hybrid keyword+semantic search via Reciprocal Rank Fusion.")
    def hybrid_search(query: str, limit: int = 25) -> list[dict]:
        return t_hybrid_search(query, limit)

    @tool("add_bookmark", "Add a new bookmark with auto-categorization and URL cleaning.")
    def add_bookmark(url: str, title: str = "", category: str = "",
                     tags: list[str] | None = None) -> dict | None:
        return t_add_bookmark(url, title, category, tags)

    @tool("list_tags", "List all tags with usage counts.")
    def list_tags(limit: int = 100) -> list[dict]:
        return t_list_tags(limit)

    @tool("list_categories", "List all categories with bookmark counts.")
    def list_categories() -> list[dict]:
        return t_list_categories()

    @tool("get_extracted_text", "Return extracted readable text for a bookmark.")
    def get_extracted_text(bookmark_id: int) -> str:
        return t_get_extracted_text(bookmark_id)

    @tool(
        "get_extracted_text_page",
        "Read one paragraph-aligned page of a bookmark's extracted text.",
    )
    def get_extracted_text_page(bookmark_id: int, cursor: str = "",
                                max_chars: int = EXTRACTED_TEXT_MAX_CHARS) -> dict:
        return t_get_extracted_text_page(bookmark_id, cursor, max_chars)

    @tool("youtube_transcript", "Fetch or remove an opt-in YouTube transcript.")
    def youtube_transcript(bookmark_id: int, language: str = "en",
                           remove: bool = False, timeout: int = 60) -> dict:
        return t_youtube_transcript(bookmark_id, language, remove, timeout)

    @tool("list_reader_highlights", "List saved reader highlights.")
    def list_reader_highlights(bookmark_id: int | None = None, limit: int = 50,
                               offset: int = 0, due_only: bool = False,
                               text: str = "", note: str = "", tag: str = "",
                               color: str = "", review_status: str = "all",
                               anchor_status: str = "all") -> list[dict] | dict:
        return t_list_reader_highlights(
            bookmark_id=bookmark_id,
            limit=limit,
            offset=offset,
            due_only=due_only,
            text=text,
            note=note,
            tag=tag,
            color=color,
            review_status=review_status,
            anchor_status=anchor_status,
        )

    @tool("list_due_reader_reviews", "List reader highlights due for review.")
    def list_due_reader_reviews(limit: int = 50, offset: int = 0) -> list[dict]:
        return t_list_due_reader_reviews(limit, offset)

    @tool("export_reader_highlights", "Return reader highlights as Markdown.")
    def export_reader_highlights(bookmark_id: int | None = None, text: str = "",
                                 note: str = "", tag: str = "", color: str = "",
                                 review_status: str = "all",
                                 anchor_status: str = "all") -> dict:
        return t_export_reader_highlights(
            bookmark_id=bookmark_id,
            text=text,
            note=note,
            tag=tag,
            color=color,
            review_status=review_status,
            anchor_status=anchor_status,
        )

    @tool("update_reader_highlight_note", "Update a saved reader highlight note.")
    def update_reader_highlight_note(highlight_id: str, note: str = "") -> dict:
        return t_update_reader_highlight_note(highlight_id, note)

    @tool("relink_reader_highlight", "Relink an orphaned reader highlight to the current extracted text.")
    def relink_reader_highlight(highlight_id: str, char_start: int, char_end: int) -> dict:
        return t_relink_reader_highlight(highlight_id, char_start, char_end)

    @tool("record_reader_review", "Record a 0-5 reader review quality score.")
    def record_reader_review(highlight_id: str, quality: int) -> dict:
        return t_record_reader_review(highlight_id, quality)

    @tool("chat_with_collection", "Conversational RAG over the bookmark library.")
    def chat_with_collection(question: str, restrict_ids: list[int] | None = None,
                             restrict_tag: str = "", restrict_category: str = "") -> dict:
        return t_chat(question, restrict_ids, restrict_tag, restrict_category)

    if Context is not None:
        @tool("chat_with_collection_stream", "Conversational RAG response events over the bookmark library.")
        async def chat_with_collection_stream(question: str, restrict_ids: list[int] | None = None,
                                              restrict_tag: str = "",
                                              restrict_category: str = "",
                                              chunk_chars: int = 160,
                                              # Set in globals() above, where FastMCP resolves the hint.
                                              ctx: _FastMCPContext = None) -> dict:  # noqa: F821
            return await _call_chat_stream_with_progress(
                ctx,
                question,
                restrict_ids,
                restrict_tag,
                restrict_category,
                chunk_chars,
            )
    else:
        @tool("chat_with_collection_stream", "Conversational RAG response events over the bookmark library.")
        def chat_with_collection_stream(question: str, restrict_ids: list[int] | None = None,
                                        restrict_tag: str = "", restrict_category: str = "",
                                        chunk_chars: int = 160) -> dict:
            return t_chat_stream(question, restrict_ids, restrict_tag, restrict_category, chunk_chars)

    @tool("summarize_bookmark", "AI summary with inline citations back to source spans.")
    def summarize_bookmark(bookmark_id: int) -> dict:
        return t_summarize(bookmark_id)

    @tool("daily_digest", "Daily digest: on-this-day, rediscover, read-later, stale picks.")
    def daily_digest() -> dict:
        return t_daily_digest()

    @tool("list_dead_links", "List bookmarks flagged as broken/redirected by the dead-link scanner.")
    def list_dead_links(include_hidden: bool = False) -> list[dict]:
        return t_dead_links(include_hidden)

    @tool("list_flows", "List all research flows.")
    def list_flows() -> list[dict]:
        return t_list_flows()

    @tool("get_flow", "Get a research flow with its steps and bookmarks.")
    def get_flow(flow_id: str) -> dict | None:
        return t_get_flow(flow_id)

    @tool("create_flow", "Create a new research flow.")
    def create_flow(name: str, description: str = "") -> dict:
        return t_create_flow(name, description)

    @tool("append_to_flow", "Add a bookmark to a research flow.")
    def append_to_flow(flow_id: str, bookmark_id: int, note: str = "") -> dict:
        return t_append_to_flow(flow_id, bookmark_id, note)

    @tool("export_zip", "Export a bookmark as a portable ZIP archive.")
    def export_zip(bookmark_id: int) -> dict:
        return t_export_zip(bookmark_id)

    @tool("export_to_obsidian", "Export bookmarks to an Obsidian vault as Markdown with YAML frontmatter.")
    def export_to_obsidian(vault_path: str, tag_filter: str = "",
                           category_filter: str = "", since: str = "") -> dict:
        return t_export_to_obsidian(vault_path, tag_filter, category_filter, since)

    @tool("list_snapshots", "List verified offline snapshots.")
    def list_snapshots(limit: int = 50) -> list[dict]:
        return t_list_snapshots(limit)

    @tool("delete_bookmark", "Move a bookmark to persistent Trash by ID.")
    def delete_bookmark(bookmark_id: int) -> dict:
        return t_delete_bookmark(bookmark_id)

    @tool("audit_tags", "Find near-duplicate tags with a merge target and reason. Changes nothing.")
    def audit_tags(limit: int = 20, offset: int = 0) -> dict:
        return t_audit_tags(limit, offset)

    @tool("suggest_organization",
          "List bookmarks filed differently from most others on the same site. Changes nothing.")
    def suggest_organization(limit: int = 50, offset: int = 0, min_support: int = 3) -> dict:
        return t_suggest_organization(limit, offset, min_support)

    @tool("list_trash", "List bookmarks in persistent Trash.")
    def list_trash(limit: int = 100) -> dict:
        return t_list_trash(limit)

    @tool("restore_from_trash", "Restore one bookmark from Trash.")
    def restore_from_trash(bookmark_id: int) -> dict:
        return t_restore_from_trash(bookmark_id)

    @tool("purge_from_trash", "Permanently purge one trashed bookmark after verified recovery.")
    def purge_from_trash(bookmark_id: int) -> dict:
        return t_purge_from_trash(bookmark_id)

    @tool("update_bookmark", "Update a bookmark's title, category, notes, description, or "
          "remind-on date (YYYY-MM-DD or +N days). Leave a field out to keep it, or send null to clear it.")
    def update_bookmark(bookmark_id: int, title: str | None = "", category: str | None = "",
                        notes: str | None = "", description: str | None = "",
                        remind_on: str | None = "") -> dict:
        return t_update_bookmark(bookmark_id, title, category, notes, description, remind_on)

    @tool("toggle_pin", "Toggle the pinned state of a bookmark.")
    def toggle_pin(bookmark_id: int) -> dict:
        return t_toggle_pin(bookmark_id)

    @tool("mark_read_later", "Add or remove a bookmark from the read-later queue.")
    def mark_read_later(bookmark_id: int, read_later: bool = True) -> dict:
        return t_mark_read_later(bookmark_id, read_later)

    @tool("add_tags", "Add tags to a bookmark.")
    def add_tags(bookmark_id: int, tags: list[str] | None = None) -> dict:
        return t_add_tags(bookmark_id, tags)

    @tool("remove_tags", "Remove specific tags from a bookmark.")
    def remove_tags(bookmark_id: int, tags: list[str] | None = None) -> dict:
        return t_remove_tags(bookmark_id, tags)

    @mcp_app.resource("bookmarks://library")
    def library_resource() -> str:
        """Library summary: total bookmarks, categories, tags, and recent changes."""
        return _library_resource_payload()

    @mcp_app.resource("bookmarks://stats")
    def stats_resource() -> str:
        """Full collection statistics."""
        return _stats_resource_payload()

    @mcp_app.resource("bookmarks://reader/highlights")
    def reader_highlights_resource() -> str:
        """Recent reader highlights and due-review counts."""
        return _reader_highlights_resource_payload()

    @mcp_app.resource("bookmarks://reader/reviews/due")
    def reader_due_reviews_resource() -> str:
        """Reader highlights currently due for review."""
        return _reader_due_reviews_resource_payload()

    @mcp_app.resource(
        SEARCH_CARD_URI,
        name=SEARCH_CARD_NAME,
        title="Search results card",
        description=SEARCH_CARD_DESCRIPTION,
        mime_type=SEARCH_CARD_MIME_TYPE,
        meta=SEARCH_CARD_RESOURCE_META,
    )
    def search_card_resource() -> str:
        return search_card_resource_payload()

    @mcp_app.prompt()
    def organize_recent(days: int = 7) -> str:
        """Review and organize bookmarks saved in the last N days."""
        return (
            f"Review my bookmarks saved in the last {days} days. "
            "For each uncategorized bookmark, suggest a category from the existing taxonomy. "
            "For bookmarks without tags, suggest 2-3 relevant tags. "
            "List bookmarks that might be duplicates. "
            "Use the list_bookmarks, list_categories, and list_tags tools to gather data, "
            "then use update_bookmark and add_tags to apply improvements."
        )

    @mcp_app.prompt()
    def summarize_collection(category: str = "", tag: str = "") -> str:
        """Summarize a bookmark collection by category or tag."""
        scope = f"in category '{category}'" if category else f"with tag '{tag}'" if tag else "across all categories"
        return (
            f"Summarize my bookmark collection {scope}. "
            "Count bookmarks per category and tag. Identify the most-saved domains. "
            "Highlight any broken links. Suggest bookmarks I might want to revisit. "
            "Use list_bookmarks, list_categories, list_tags, and list_dead_links tools."
        )

    @mcp_app.prompt()
    def find_duplicates() -> str:
        """Find and help resolve duplicate bookmarks."""
        return (
            "Search my bookmark library for duplicates. "
            "Use hybrid_search to find semantically similar bookmarks, then compare URLs and titles. "
            "Group potential duplicates and for each group, recommend which to keep "
            "(prefer the one with more tags, a better title, or earlier save date). "
            "Use delete_bookmark to remove confirmed duplicates after listing them."
        )

    @mcp_app.prompt()
    def reading_plan() -> str:
        """Build a reading plan from the read-later queue."""
        return (
            "Review my read-later queue using list_bookmarks with read_later_only=true. "
            "Estimate reading time for each item based on its content type. "
            "Group them by topic and suggest an order that builds knowledge progressively. "
            "Use the daily_digest tool to also surface forgotten bookmarks worth revisiting."
        )

    _set_fastmcp_tool_list_cache_hint(mcp_app)
    return mcp_app


def _is_loopback_bind(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def serve_http(host: str = "127.0.0.1", port: int = 8766, path: str = "/mcp") -> int:
    """Run the FastMCP Streamable HTTP server on an explicit local endpoint."""
    if host.strip() in _WILDCARD_BINDS:
        print(
            f"error: --host {host or '(empty)'} listens on every network address, and the MCP "
            "server is meant for this PC only.\nUse --host 127.0.0.1 instead.",
            file=sys.stderr,
        )
        return 1
    if not _is_loopback_bind(host) and not _auth().has_credentials("mcp"):
        print(
            "error: binding to a non-loopback address without auth tokens is unsafe.\n"
            "Configure at least one MCP auth token first, or bind to 127.0.0.1.",
            file=sys.stderr,
        )
        return 1
    fastmcp_app = _build_fastmcp_server()
    if fastmcp_app is None:
        print("error: install `fastmcp` to run the MCP HTTP server", file=sys.stderr)
        return 1
    endpoint = path if path.startswith("/") else f"/{path}"
    log.info(f"{APP_NAME} MCP HTTP server v{APP_VERSION} starting at http://{host}:{port}{endpoint}")
    try:
        fastmcp_app.run(
            transport="http",
            host=host,
            port=port,
            path=endpoint,
            stateless_http=True,
            middleware=_mcp_http_middleware(host),
            show_banner=False,
        )
    except KeyboardInterrupt:
        pass
    return 0


def main():
    from bootstrap_dependencies import preflight_or_exit

    preflight_or_exit()
    from bookmark_organizer_pro.constants import ensure_directories
    ensure_directories()
    log.info(f"{APP_NAME} MCP server v{APP_VERSION} starting (stdio)")

    fastmcp_app = _build_fastmcp_server()
    # Report the transport that was actually built, not a second probe that
    # could disagree with it.
    _report_transport_status(fastmcp_transport_status(built=fastmcp_app is not None))
    if fastmcp_app is not None:
        try:
            fastmcp_app.run(transport="stdio", stateless=True, show_banner=False)
        except KeyboardInterrupt:
            pass
        return

    try:
        sys.exit(asyncio.run(serve_stdio()))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
