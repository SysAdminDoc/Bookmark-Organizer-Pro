"""Tag persistence and lookup manager."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Dict, List, Optional

from bookmark_organizer_pro.constants import TAGS_FILE
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Tag
from bookmark_organizer_pro.tag_suggestions import rank_tag_suggestions
from bookmark_organizer_pro.utils.runtime import atomic_json_write as _atomic_json_write


class TagManager:
    """
        Manages bookmark tags with persistence.
        
        Handles creating, updating, deleting, and persisting tags.
        Tags are stored in ~/.bookmark_organizer/tags.json.
        
        Attributes:
            tags: Dict mapping tag names to Tag objects
            tags_file: Path to tags storage file
        
        Methods:
            create_tag(name, color, description): Create new tag
            delete_tag(name): Remove a tag
            update_tag(name, **kwargs): Update tag properties
            get_tag(name): Get tag by name
            get_all_tags(): Get all tags as list
            get_popular_tags(limit): Get most-used tags
            search_tags(query): Search tags by name
            suggest_tags(text): AI-powered tag suggestions
        """
    
    def __init__(self, filepath: Path = TAGS_FILE):
        self.filepath = filepath
        self.tags: Dict[str, Tag] = {}
        self._lock = threading.RLock()
        self._load_tags()
    
    def reload(self):
        """Read the tags file again, after a restore replaced it."""
        with self._lock:
            self.tags.clear()
            self._load_tags()

    def _load_tags(self):
        """Load tags from file"""
        if self.filepath.exists():
            try:
                with open(self.filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    tag_items = data.get("tags", [])
                elif isinstance(data, list):
                    tag_items = data
                else:
                    tag_items = []
                for tag_data in tag_items:
                    tag = Tag.from_dict(tag_data)
                    if not tag.name:
                        continue
                    self.tags[tag.full_path] = tag
            except Exception as e:
                log.error(f"Error loading tags: {e}")
    
    def save_tags(self):
        """Save tags to file"""
        data = {
            "version": 1,
            "tags": [tag.to_dict() for tag in self.tags.values()]
        }
        try:
            _atomic_json_write(self.filepath, data)
        except Exception as e:
            log.error(f"Error saving tags: {e}")
    
    def add_tag(self, name: str, color: str = "", parent: str = "") -> Optional[Tag]:
        """Add a new tag (validates name is non-empty).

        Supports ``/``-separated paths (e.g. ``"programming/python"``).
        When *name* contains ``/`` and no explicit *parent* is given, the
        path is split automatically and intermediate parent tags are
        created if they don't already exist.
        """
        if not name or not str(name).strip():
            log.warning("Attempted to add tag with empty name")
            return None
        name = str(name).strip()[:50]
        parent = str(parent or "").strip()

        if "/" in name and not parent:
            parts = [p.strip() for p in name.split("/") if p.strip()]
            if len(parts) >= 2:
                return self._ensure_hierarchy(parts, color)

        tag = Tag(name=name, color=str(color or "").strip(), parent=parent)
        with self._lock:
            if tag.full_path in self.tags:
                return self.tags[tag.full_path]
            self.tags[tag.full_path] = tag
            self.save_tags()
        return tag

    def adopt_tags(self, records) -> int:
        """Bring in tags from one of this app's own exports.

        A tag this library lacks is added with its color, icon and date. One it
        already has only takes a color or icon the user never chose. Returns how
        many tags changed.
        """
        changed = 0
        with self._lock:
            for record in records if isinstance(records, list) else ():
                incoming = Tag.from_dict(record)
                if not incoming.name:
                    continue
                current = self.tags.get(incoming.full_path)
                if current is None:
                    self.tags[incoming.full_path] = incoming
                    changed += 1
                    continue
                before = (current.color, current.icon)
                if current.color == current._generate_color():
                    current.color = incoming.color
                current.icon = current.icon or incoming.icon
                changed += (current.color, current.icon) != before
            if changed:
                self.save_tags()
        return changed

    def _ensure_hierarchy(self, parts: List[str], color: str = "") -> Tag:
        """Create all intermediate parent tags for a ``/``-separated path."""
        with self._lock:
            current_parent = ""
            tag = None
            for part in parts:
                tag = Tag(name=part, color=color, parent=current_parent)
                if tag.full_path not in self.tags:
                    self.tags[tag.full_path] = tag
                else:
                    tag = self.tags[tag.full_path]
                current_parent = tag.full_path
            self.save_tags()
        return tag

    def remove_tag(self, tag_path: str) -> bool:
        """Remove a tag"""
        with self._lock:
            if tag_path in self.tags:
                del self.tags[tag_path]
            else:
                return False
            self.save_tags()
        return True
    
    def get_tag(self, tag_path: str) -> Optional[Tag]:
        """Get a tag by path"""
        return self.tags.get(tag_path)
    
    def get_all_tags(self) -> List[Tag]:
        """Get all tags sorted by name"""
        return sorted(self.tags.values(), key=lambda t: t.full_path.lower())
    
    def get_root_tags(self) -> List[Tag]:
        """Get tags without parents"""
        return [t for t in self.tags.values() if not t.parent]
    
    def get_child_tags(self, parent: str) -> List[Tag]:
        """Get child tags of a parent"""
        return [t for t in self.tags.values() if t.parent == parent]
    
    def search_tags(self, query: str) -> List[Tag]:
        """Search tags by name"""
        query = str(query or "").lower()
        return [t for t in self.tags.values() if query in t.name.lower()]
    
    def update_tag_color(self, tag_path: str, color: str) -> bool:
        """Update tag color"""
        with self._lock:
            if tag_path in self.tags:
                self.tags[tag_path].color = color
                self.save_tags()
                return True
        return False

    def merge_tags(self, source_path: str, target_path: str) -> bool:
        """Merge source tag into target (for bookmark manager to handle)"""
        with self._lock:
            if source_path in self.tags and target_path in self.tags:
                # Just remove the source tag, bookmarks need to be updated separately
                del self.tags[source_path]
                self.save_tags()
                return True
        return False
    
    def get_tag_suggestions(self, partial: str, limit: int = 10) -> List[str]:
        """Get tag suggestions for autocomplete"""
        return rank_tag_suggestions(
            partial,
            [tag.full_path for tag in self.tags.values()],
            limit=limit,
        )
