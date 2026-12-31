"""Undo/redo command objects for bookmark mutations."""

from __future__ import annotations

import contextlib
import copy
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.models import Bookmark

_MISSING = object()


def _batch(manager):
    """One save for a whole command, and a rollback if that save fails."""
    batch = getattr(manager, "batch", None)
    return batch() if callable(batch) else contextlib.nullcontext()


class UndoIncomplete(RuntimeError):
    """Part of an undo was refused, and the message says what and why.

    A retryable one keeps the step in history for what's left. One that can't
    ever finish (the bookmark was purged) lets the step go.
    """

    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class Command:
    """Base command for undo/redo system"""
    def execute(self): raise NotImplementedError
    def undo(self): raise NotImplementedError
    def description(self) -> str: return "Unknown"
    def can_merge(self, other: 'Command') -> bool: return False
    def merge(self, other: 'Command'): raise NotImplementedError


class CommandStack:
    """
        Manages undo/redo functionality.
        
        Implements command pattern for reversible operations
        with support for command merging.
        
        Attributes:
            undo_stack: List of executed commands
            redo_stack: List of undone commands
            max_size: Maximum stack size (default: 50)
        
        Methods:
            execute(command): Execute and push to undo stack
            undo(): Undo last command
            redo(): Redo last undone command
            can_undo(): Check if undo available
            can_redo(): Check if redo available
            clear(): Clear all history
        
        Supported Commands:
            - MoveBookmarksCommand
            - DeleteBookmarksCommand
            - ChangeUrlsCommand
            - AddBookmarksCommand
            - BulkCategorizeCommand
            - TagBookmarksCommand
            - FieldChangesCommand (edits, pins, cleared tags, flattened folders)
        """
    
    def __init__(self, max_history: int = 100):
        self._undo_stack: List[Command] = []
        self._redo_stack: List[Command] = []
        try:
            self._max_history = max(1, min(1000, int(max_history)))
        except (TypeError, ValueError):
            self._max_history = 100
        self._last_command_time = 0
        self._merge_window_ms = 500
    
    def execute(self, command: Command):
        """Execute a command and add to history"""
        if not isinstance(command, Command):
            raise TypeError("command must be a Command")
        command.execute()
        now = time.time() * 1000
        
        if (self._undo_stack and 
            now - self._last_command_time < self._merge_window_ms and
            self._undo_stack[-1].can_merge(command)):
            self._undo_stack[-1].merge(command)
        else:
            self._undo_stack.append(command)
        
        self._last_command_time = now
        self._redo_stack.clear()
        
        while len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)
    
    def undo(self) -> Optional[str]:
        """Undo the last command.

        The step leaves the stack only once its undo has worked, so a failed
        undo (a save error, say) can be tried again instead of being lost.
        """
        if not self._undo_stack:
            return None
        command = self._undo_stack[-1]
        try:
            command.undo()
        except UndoIncomplete as exc:
            if not exc.retryable:
                self._undo_stack.pop()
                self._redo_stack.append(command)
            raise
        self._undo_stack.pop()
        self._redo_stack.append(command)
        return command.description()

    def redo(self) -> Optional[str]:
        """Redo the last undone command, keeping it on failure like undo."""
        if not self._redo_stack:
            return None
        command = self._redo_stack[-1]
        command.execute()
        self._redo_stack.pop()
        self._undo_stack.append(command)
        return command.description()
    
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0
    
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def last_command(self) -> Optional[Command]:
        """The command the next undo would reverse."""
        return self._undo_stack[-1] if self._undo_stack else None
    
    def clear(self):
        self._undo_stack.clear()
        self._redo_stack.clear()


class MoveBookmarksCommand(Command):
    """Command to move bookmarks to a category"""
    
    def __init__(self, manager, bookmark_ids: List[int], new_category: str):
        self.manager = manager
        self.ids = self._clean_ids(bookmark_ids)
        self.new_category = str(new_category or "").strip() or "Uncategorized / Needs Review"
        self.previous_categories: Dict[int, str] = {}

    @staticmethod
    def _clean_ids(bookmark_ids) -> List[int]:
        ids = []
        for bid in bookmark_ids or []:
            try:
                normalized = int(bid)
            except (TypeError, ValueError):
                continue
            if normalized not in ids:
                ids.append(normalized)
        return ids
    
    def execute(self):
        with _batch(self.manager):
            for bid in self.ids:
                bm = self.manager.bookmarks.get(bid)
                if bm:
                    self.previous_categories[bid] = bm.category
                    bm.category = self.new_category
                    bm.modified_at = datetime.now().isoformat()
            self.manager.save_bookmarks()

    def undo(self):
        # One save for the whole move, and a bookmark moved again since keeps
        # where the user put it.
        with _batch(self.manager):
            for bid, old_cat in self.previous_categories.items():
                bm = self.manager.bookmarks.get(bid)
                if bm and bm.category == self.new_category:
                    bm.category = old_cat
                    bm.modified_at = datetime.now().isoformat()
            self.manager.save_bookmarks()
    
    def description(self) -> str:
        return format_plural(
            "Move {count} bookmark to {category}", "Move {count} bookmarks to {category}",
            len(self.ids), count=len(self.ids), category=self.new_category,
        )
    
    def can_merge(self, other: Command) -> bool:
        return isinstance(other, MoveBookmarksCommand) and other.new_category == self.new_category
    
    def merge(self, other: 'MoveBookmarksCommand'):
        for bid, cat in other.previous_categories.items():
            if bid not in self.previous_categories:
                self.previous_categories[bid] = cat
        self.ids = list(set(self.ids + other.ids))


class DeleteBookmarksCommand(Command):
    """Command to move bookmarks to persistent trash."""
    
    def __init__(self, manager, bookmark_ids: List[int]):
        self.manager = manager
        self.ids = MoveBookmarksCommand._clean_ids(bookmark_ids)
        self.deleted_bookmarks: Dict[int, Bookmark] = {}
    
    def execute(self):
        self.deleted_bookmarks = {}
        with self.manager.batch():
            for bid in self.ids:
                bm = self.manager.get_bookmark(bid)
                if bm and self.manager.move_to_trash(bid):
                    self.deleted_bookmarks[bid] = Bookmark.from_dict(bm.to_dict())

    def undo(self):
        refused: List[str] = []
        waiting: Dict[int, Bookmark] = {}
        restored = 0
        with self.manager.batch():
            for bid, saved in self.deleted_bookmarks.items():
                if self.manager.restore_from_trash(bid):
                    restored += 1
                    continue
                reason, other = self.manager.restore_blocker(bid)
                title = (saved.title or saved.url)[:60]
                if reason == "live":
                    restored += 1
                elif reason == "duplicate":
                    waiting[bid] = saved
                    refused.append(format_message(
                        "{title} can't come back from Trash because {other} has the same address now.",
                        title=title, other=((other.title or other.url)[:60] if other else saved.url),
                    ))
                else:
                    refused.append(format_message(
                        "{title} can't come back because it was removed from Trash for good.",
                        title=title,
                    ))
        if not refused:
            return
        self.deleted_bookmarks = waiting
        parts = refused[:3]
        if len(refused) > 3:
            parts.append(format_plural(
                "{count} more can't come back either.", "{count} more can't come back either.",
                len(refused) - 3, count=len(refused) - 3,
            ))
        if restored:
            parts.append(format_plural(
                "The other {count} bookmark is back.", "The other {count} bookmarks are back.",
                restored, count=restored,
            ))
        if waiting:
            parts.append(_("Undo stays available, so you can try again once that's sorted out."))
        raise UndoIncomplete(" ".join(parts), retryable=bool(waiting))

    def description(self) -> str:
        return format_plural(
            "Move {count} bookmark to Trash", "Move {count} bookmarks to Trash",
            len(self.ids), count=len(self.ids),
        )


class ChangeUrlsCommand(Command):
    """Command to point bookmarks at new addresses."""

    # What a link check wrote about the old address, which says nothing about
    # the new one.
    _CHECK_KEYS = (
        "redirect_url", "redirect_count", "redirect_chain", "redirect_hops", "rate_limited_at",
        "link_failed_since", "link_check_challenge",
    )

    def __init__(self, manager, urls: Dict[int, str]):
        self.manager = manager
        self.urls = {int(bid): str(url) for bid, url in (urls or {}).items()}
        self.previous: Dict[int, dict] = {}

    def execute(self):
        self.previous = {}
        with self.manager.batch():
            for bid, url in self.urls.items():
                bm = self.manager.get_bookmark(bid)
                if bm is None:
                    continue
                self.previous[bid] = {
                    "url": bm.url,
                    "is_valid": bm.is_valid,
                    "http_status": bm.http_status,
                    "last_checked": bm.last_checked,
                    "custom_data": dict(bm.custom_data),
                }
                self.manager.update_bookmark(
                    bid, url=url, is_valid=True, http_status=0, last_checked="",
                    custom_data={
                        key: value for key, value in bm.custom_data.items()
                        if key not in self._CHECK_KEYS
                    },
                )

    def undo(self):
        with self.manager.batch():
            for bid, fields in self.previous.items():
                self.manager.update_bookmark(bid, **fields)

    def description(self) -> str:
        return format_plural(
            "Change the address of {count} bookmark", "Change the address of {count} bookmarks",
            len(self.urls), count=len(self.urls),
        )


class AddBookmarksCommand(Command):
    """Command to add bookmarks"""
    
    def __init__(self, manager, bookmarks: List[Bookmark]):
        self.manager = manager
        self.bookmarks = [bm for bm in (bookmarks or []) if isinstance(bm, Bookmark)]
        self.added_ids: List[int] = []
    
    def execute(self):
        self.added_ids = []
        for bm in self.bookmarks:
            added = self.manager.add_bookmark(bm, save=False)
            self.added_ids.append(added.id)
        self.manager.save_bookmarks()
    
    def undo(self):
        for bid in self.added_ids:
            if bid in self.manager.bookmarks:
                del self.manager.bookmarks[bid]
        self.manager.save_bookmarks()
    
    def description(self) -> str:
        return format_plural(
            "Add {count} bookmark", "Add {count} bookmarks",
            len(self.bookmarks), count=len(self.bookmarks),
        )


class BulkCategorizeCommand(Command):
    """Command for bulk categorization"""
    
    def __init__(self, manager, changes: List[Tuple[int, str, str]]):
        self.manager = manager
        self.changes = []  # (bookmark_id, old_category, new_category)
        for change in changes or []:
            try:
                bid, old_category, new_category = change
                bid = int(bid)
            except (TypeError, ValueError):
                continue
            self.changes.append((
                bid,
                str(old_category or ""),
                str(new_category or "").strip() or "Uncategorized / Needs Review",
            ))
    
    def execute(self):
        with _batch(self.manager):
            for bid, _old_cat, new_cat in self.changes:
                bm = self.manager.bookmarks.get(bid)
                if bm:
                    bm.category = new_cat
                    bm.modified_at = datetime.now().isoformat()
            self.manager.save_bookmarks()

    def undo(self):
        with _batch(self.manager):
            for bid, old_cat, new_cat in self.changes:
                bm = self.manager.bookmarks.get(bid)
                if bm and bm.category == new_cat:
                    bm.category = old_cat
                    bm.modified_at = datetime.now().isoformat()
            self.manager.save_bookmarks()
    
    def description(self) -> str:
        return format_plural(
            "Categorize {count} bookmark", "Categorize {count} bookmarks",
            len(self.changes), count=len(self.changes),
        )


class TagBookmarksCommand(Command):
    """
        Represents a bookmark tag with metadata.
        
        Attributes:
            name: Tag name (unique identifier)
            color: Hex color code for display
            description: Optional tag description
            created_at: ISO timestamp of creation
            usage_count: Number of bookmarks using this tag
        
        Methods:
            to_dict(): Serialize to dictionary
            from_dict(d): Deserialize from dictionary
        """
    
    def __init__(self, manager, bookmark_ids: List[int], 
                 add_tags: List[str] = None, remove_tags: List[str] = None):
        self.manager = manager
        self.ids = MoveBookmarksCommand._clean_ids(bookmark_ids)
        self.add_tags = self._clean_tags(add_tags)
        self.remove_tags = self._clean_tags(remove_tags)
        self.previous_tags: Dict[int, List[str]] = {}
        self.applied_tags: Dict[int, List[str]] = {}

    @staticmethod
    def _clean_tags(tags) -> List[str]:
        cleaned = []
        seen = set()
        for tag in tags or []:
            text = str(tag or "").strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            cleaned.append(text)
            seen.add(key)
        return cleaned
    
    def execute(self):
        with _batch(self.manager):
            for bid in self.ids:
                bm = self.manager.bookmarks.get(bid)
                if bm:
                    self.previous_tags[bid] = bm.tags.copy()
                    for tag in self.remove_tags:
                        remove_key = tag.lower()
                        bm.tags = [existing for existing in bm.tags if str(existing).lower() != remove_key]
                    for tag in self.add_tags:
                        if not any(str(existing).lower() == tag.lower() for existing in bm.tags):
                            bm.tags.append(tag)
                    bm.modified_at = datetime.now().isoformat()
                    self.applied_tags[bid] = list(bm.tags)
            self.manager.save_bookmarks()

    def undo(self):
        with _batch(self.manager):
            for bid, old_tags in self.previous_tags.items():
                bm = self.manager.bookmarks.get(bid)
                if bm and list(bm.tags) == self.applied_tags.get(bid):
                    bm.tags = old_tags
                    bm.modified_at = datetime.now().isoformat()
            self.manager.save_bookmarks()
    
    def description(self) -> str:
        return format_plural(
            "Update tags on {count} bookmark", "Update tags on {count} bookmarks",
            len(self.ids), count=len(self.ids),
        )


class FieldChangesCommand(Command):
    """Set fields on bookmarks in one save and put back only what is still ours.

    ``changes`` maps a bookmark id to the field values to write. Undo restores
    a field only while it still holds the value this command wrote, so an
    edit made afterward survives the undo.
    """

    def __init__(self, manager, changes: Dict[int, Dict[str, object]], label: str = ""):
        self.manager = manager
        self.after: Dict[int, Dict[str, object]] = {}
        for bid, fields in (changes or {}).items():
            try:
                bid = int(bid)
            except (TypeError, ValueError):
                continue
            fields = {name: copy.deepcopy(value) for name, value in dict(fields).items() if name != "id"}
            if fields:
                self.after[bid] = fields
        self.before: Dict[int, Dict[str, object]] = {}
        self.label = str(label or "")

    def execute(self):
        before: Dict[int, Dict[str, object]] = {}
        with _batch(self.manager):
            for bid, fields in self.after.items():
                bm = self.manager.get_bookmark(bid)
                if bm is None:
                    continue
                before[bid] = {name: copy.deepcopy(getattr(bm, name, None)) for name in fields}
                self.manager.update_bookmark(bid, **copy.deepcopy(fields))
        self.before = before

    def undo(self):
        with _batch(self.manager):
            for bid, fields in self.before.items():
                bm = self.manager.get_bookmark(bid)
                if bm is None:
                    continue
                written = self.after.get(bid, {})
                restore = {
                    name: copy.deepcopy(value)
                    for name, value in fields.items()
                    if getattr(bm, name, _MISSING) == written.get(name, _MISSING)
                }
                if restore:
                    self.manager.update_bookmark(bid, **restore)

    def description(self) -> str:
        return self.label or format_plural(
            "Change {count} bookmark", "Change {count} bookmarks",
            len(self.after), count=len(self.after),
        )


class AddressChangesCommand(FieldChangesCommand):
    """Change bookmark addresses, checking each one again as it applies.

    ``changes`` holds (id, old URL, new URL) from a preview. One whose new
    address another bookmark took meanwhile, or whose bookmark changed or
    went, is left out and listed in ``skipped`` with the reason.
    """

    def __init__(self, manager, changes, label: str = ""):
        self.changes = [(int(bid), old, new) for bid, old, new in changes]
        super().__init__(manager, {bid: {"url": new} for bid, _old, new in self.changes}, label)
        self.skipped: list = []

    def execute(self):
        with _batch(self.manager):
            recheck = getattr(self.manager, "recheck_address_changes", None)
            if callable(recheck):
                still, self.skipped = recheck(self.changes)
                self.after = {bid: {"url": new} for bid, _old, new in still}
            super().execute()
