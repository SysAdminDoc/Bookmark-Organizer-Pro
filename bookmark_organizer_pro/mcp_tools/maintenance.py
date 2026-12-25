"""Maintenance MCP tools: Trash, tag and filing audits, and per-bookmark edits."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.models.bookmark import parse_remind_on
from bookmark_organizer_pro.mcp_tools.common import (
    MCPInputError,
    _bm_to_dict,
    _clamp_limit,
    _clamp_offset,
    _edit,
    _services,
    _tag_list,
    _text,
)


# --- Write tools (R-57) ----------------------------------------------------

def t_delete_bookmark(bookmark_id: int) -> Dict:
    s = _services()
    bm = s.bookmark_manager.get_bookmark(int(bookmark_id))
    if not bm:
        return {"error": "Bookmark not found"}
    s.bookmark_manager.delete_bookmark(int(bookmark_id))
    return {
        "deleted": True,
        "moved_to_trash": True,
        "bookmark_id": bookmark_id,
    }


_MAX_AUDIT_VARIANTS = 50


def _page_of(rows: List[Any], limit: int, offset: int, default: int) -> tuple[List[Any], Dict[str, Any]]:
    """Slice one page and describe where it sits in the full result."""
    limit = _clamp_limit(limit, default)
    offset = _clamp_offset(offset)
    end = offset + limit
    return rows[offset:end], {
        "total": len(rows),
        "offset": offset,
        "limit": limit,
        "next_offset": end if end < len(rows) else None,
    }


def t_audit_tags(limit: int = 20, offset: int = 0) -> Dict[str, Any]:
    from bookmark_organizer_pro.services.tag_linter import TagLinter

    report = TagLinter().lint(_services().bookmark_manager.get_all_bookmarks())
    groups, page = _page_of(report.suggestions, limit, offset, 20)
    return {
        "total_tags": report.total_tags,
        "total_bookmarks": report.total_bookmarks,
        **page,
        "groups": [
            {
                "canonical": group.canonical,
                "variants": [
                    {"tag": tag, "reason": group.variant_reasons[tag]}
                    for tag in group.variants[:_MAX_AUDIT_VARIANTS]
                ],
                "variant_count": len(group.variants),
                "reason": group.reason,
                "bookmark_count": group.bookmark_count,
                "affected_bookmark_count": group.affected_count,
            }
            for group in groups
        ],
    }


def t_suggest_organization(limit: int = 50, offset: int = 0, min_support: int = 3) -> Dict[str, Any]:
    from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService
    from bookmark_organizer_pro.services.rule_suggestions import (
        bookmarks_to_refile,
        suggest_library_rules,
    )

    manager = _services().bookmark_manager
    bookmarks = manager.get_all_bookmarks()
    saved_rules = OrganizationRulesService(manager, save_migrated=False).list_rules()
    rules = suggest_library_rules(
        bookmarks, saved_rules, min_support=_clamp_limit(min_support, 3),
    )
    rows, page = _page_of(bookmarks_to_refile(bookmarks, rules), limit, offset, 50)
    return {
        "rule_count": len(rules),
        **page,
        "suggestions": [row.to_dict() for row in rows],
    }


def t_list_trash(limit: int = 100) -> Dict:
    s = _services()
    try:
        bounded = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        bounded = 100
    trash = s.bookmark_manager.get_trash()
    return {
        "count": len(trash),
        "bookmarks": [_bm_to_dict(bookmark) for bookmark in trash[:bounded]],
    }


def t_restore_from_trash(bookmark_id: int) -> Dict:
    s = _services()
    bookmark_id = int(bookmark_id)
    if not s.bookmark_manager.restore_from_trash(bookmark_id):
        return {"error": "Trashed bookmark not found or URL conflicts"}
    return {"restored": True, "bookmark_id": bookmark_id}


def t_purge_from_trash(bookmark_id: int) -> Dict:
    s = _services()
    result = s.bookmark_manager.purge_trash([int(bookmark_id)])
    return result.to_dict()


#: update_bookmark fields: their limit, and what an explicit null puts back.
_UPDATE_FIELDS = {
    "title": (500, None),
    "category": (200, Bookmark.__dataclass_fields__["category"].default),
    "notes": (5000, ""),
    "description": (2000, ""),
}


def t_update_bookmark(bookmark_id: int, title: Optional[str] = "",
                      category: Optional[str] = "", notes: Optional[str] = "",
                      description: Optional[str] = "",
                      remind_on: Optional[str] = "") -> Optional[Dict]:
    """Change the given fields. An empty string keeps a field, null clears it."""
    requested = {"title": title, "category": category, "notes": notes,
                 "description": description}
    changes: Dict[str, Optional[str]] = {}
    for field, value in requested.items():
        limit, _cleared = _UPDATE_FIELDS[field]
        if value is None:
            changes[field] = None
        elif str(value).strip():
            changes[field] = _text(value, limit, field)
    if remind_on is None:
        changes["remind_on"] = ""
    elif str(remind_on).strip():
        try:
            changes["remind_on"] = parse_remind_on(_text(remind_on, 40, "remind_on"))
        except ValueError as exc:
            raise MCPInputError(str(exc)) from exc

    def change(bm: Bookmark) -> None:
        for field, value in changes.items():
            if value is None:
                # A cleared title shows the address, the way an untitled add does.
                value = bm.url if field == "title" else _UPDATE_FIELDS[field][1]
            setattr(bm, field, value)

    bm = _edit(bookmark_id, change)
    if not bm:
        return {"error": "Bookmark not found"}
    return _bm_to_dict(bm)


def t_toggle_pin(bookmark_id: int) -> Dict:
    def change(bm: Bookmark) -> None:
        bm.is_pinned = not bm.is_pinned

    bm = _edit(bookmark_id, change)
    if not bm:
        return {"error": "Bookmark not found"}
    return {"bookmark_id": bookmark_id, "is_pinned": bm.is_pinned}


def t_mark_read_later(bookmark_id: int, read_later: bool = True) -> Dict:
    def change(bm: Bookmark) -> None:
        bm.read_later = read_later

    bm = _edit(bookmark_id, change)
    if not bm:
        return {"error": "Bookmark not found"}
    return {"bookmark_id": bookmark_id, "read_later": bm.read_later}


def t_add_tags(bookmark_id: int, tags: List[str] = None) -> Dict:
    wanted = _tag_list(tags)

    def change(bm: Bookmark) -> None:
        for tag in wanted:
            bm.add_tag(tag)

    bm = _edit(bookmark_id, change)
    if not bm:
        return {"error": "Bookmark not found"}
    return {"bookmark_id": bookmark_id, "tags": list(bm.tags)}


def t_remove_tags(bookmark_id: int, tags: List[str] = None) -> Dict:
    unwanted = _tag_list(tags)

    def change(bm: Bookmark) -> None:
        for tag in unwanted:
            bm.remove_tag(tag)

    bm = _edit(bookmark_id, change)
    if not bm:
        return {"error": "Bookmark not found"}
    return {"bookmark_id": bookmark_id, "tags": list(bm.tags)}


MAINTENANCE_TOOLS = [
    ("delete_bookmark", t_delete_bookmark,
     "Move a bookmark to persistent Trash by ID.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID to delete"},
         },
         "required": ["bookmark_id"],
     }),
    ("audit_tags", t_audit_tags,
     "Find tags that look like the same tag spelled differently. Each group has the canonical tag "
     "to keep, the variants with a reason (casing, separators, spacing, alias or plural), and how "
     "many bookmarks a merge would change. Changes nothing.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Maximum groups to return", "default": 20},
             "offset": {"type": "integer", "description": "next_offset from the previous page", "default": 0},
         },
     }),
    ("suggest_organization", t_suggest_organization,
     "List bookmarks filed differently from most others on the same site. Each row has the current "
     "and proposed category, the site rule behind it with its counts, and a confidence from 0 to 1 "
     "(the share of that site's filed bookmarks that agree). Changes nothing.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Maximum bookmarks to return", "default": 50},
             "offset": {"type": "integer", "description": "next_offset from the previous page", "default": 0},
             "min_support": {
                 "type": "integer",
                 "description": "Bookmarks that must already agree before a site is considered",
                 "default": 3,
             },
         },
     }),
    ("list_trash", t_list_trash,
     "List bookmarks in persistent Trash, newest deletion first.",
     {
         "type": "object",
         "properties": {
             "limit": {"type": "integer", "description": "Maximum rows to return", "default": 100},
         },
     }),
    ("restore_from_trash", t_restore_from_trash,
     "Restore one bookmark from Trash without changing its archive state.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "Trashed bookmark ID"},
         },
         "required": ["bookmark_id"],
     }),
    ("purge_from_trash", t_purge_from_trash,
     "Permanently purge one trashed bookmark after creating and verifying a recovery bundle.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "Trashed bookmark ID"},
         },
         "required": ["bookmark_id"],
     }),
    ("update_bookmark", t_update_bookmark,
     "Update a bookmark's title, category, notes, description, or remind-on date. Leave a field "
     "out (or empty) to keep it, or send null to clear it. Text over a field's limit is refused, not cut.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID to update"},
             # Limits are in the descriptions, not maxLength: the raw SDK
             # checks the schema first and its refusal neither names the
             # limit nor spares the client its own text echoed back.
             "title": {"type": ["string", "null"],
                       "description": "New title, up to 500 characters; null resets it to the address"},
             "category": {"type": ["string", "null"],
                          "description": "New category, up to 200 characters; null files it as uncategorized"},
             "notes": {"type": ["string", "null"],
                       "description": "New notes, up to 5,000 characters; null clears them"},
             "description": {"type": ["string", "null"],
                             "description": "New description, up to 2,000 characters; null clears it"},
             "remind_on": {"type": ["string", "null"],
                           "description": "Date to be reminded, YYYY-MM-DD or +N for N days from "
                                          "today; null clears it. Due ones match the remind:due search"},
         },
         "required": ["bookmark_id"],
     }),
    ("toggle_pin", t_toggle_pin,
     "Toggle the pinned state of a bookmark.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID to pin/unpin"},
         },
         "required": ["bookmark_id"],
     }),
    ("mark_read_later", t_mark_read_later,
     "Add or remove a bookmark from the read-later queue.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID"},
             "read_later": {"type": "boolean", "description": "True to add to read-later, False to remove", "default": True},
         },
         "required": ["bookmark_id"],
     }),
    ("add_tags", t_add_tags,
     "Add tags to a bookmark. Existing tags are preserved.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID"},
             "tags": {"type": "array", "items": {"type": "string"}, "description": "Tags to add"},
         },
         "required": ["bookmark_id", "tags"],
     }),
    ("remove_tags", t_remove_tags,
     "Remove specific tags from a bookmark.",
     {
         "type": "object",
         "properties": {
             "bookmark_id": {"type": "integer", "description": "The bookmark ID"},
             "tags": {"type": "array", "items": {"type": "string"}, "description": "Tags to remove"},
         },
         "required": ["bookmark_id", "tags"],
     }),
]
