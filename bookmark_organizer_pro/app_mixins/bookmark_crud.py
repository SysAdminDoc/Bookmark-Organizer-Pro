"""Bookmark add, edit, open, copy, pin, and delete actions."""

from __future__ import annotations

import copy
from typing import Dict

from bookmark_organizer_pro.commands import DeleteBookmarksCommand, FieldChangesCommand
from bookmark_organizer_pro.i18n import format_message, format_plural
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.ui.bookmark_workflows import QuickAddDialog
from bookmark_organizer_pro.ui.quick_add import LINK_ADDED, add_pasted_links
from bookmark_organizer_pro.ui.widgets import BookmarkEditorDialog
from bookmark_organizer_pro.utils.validators import validate_url

# What the bookmark editor can change, kept before it opens for the undo.
EDITOR_FIELDS = (
    "url", "title", "category", "tags", "notes", "is_pinned", "is_archived", "read_later",
)


class BookmarkCrudMixin:
    """Manual bookmark lifecycle actions used by the app coordinator."""

    def _add_bookmark(self):
        """Add new bookmark"""
        QuickAddDialog(
            self.root, self.category_manager.get_sorted_categories(),
            on_add=self._on_bookmark_added,
            on_add_many=self._on_links_pasted,
        )

    def _on_links_pasted(self, text: str, category: str) -> list:
        """Add every good link from a paste in one save and report each one."""
        results = add_pasted_links(
            self.bookmark_manager, text,
            category=category,
            categories=self.category_manager.get_sorted_categories(),
        )
        added = [item for item in results if item.status == LINK_ADDED]
        for item in added:
            self.favicon_manager.download_async(item.bookmark.domain, item.bookmark.id)
        if added:
            self._refresh_all()
        message = format_plural(
            "Added {count} bookmark", "Added {count} bookmarks", len(added), count=len(added),
        )
        self._set_status(message)
        self._show_toast(message, "success" if added else "info")
        return results

    def _on_bookmark_added(self, data: Dict):
        """Handle new bookmark"""
        url = str(data.get("url", "")).strip()
        valid, error = validate_url(url)
        if not valid or not url.startswith(("http://", "https://")):
            self._show_toast(format_message(
                "Bookmark was not added: {error}", error=error or "unsupported URL",
            ), "error")
            return
        
        result = self.bookmark_manager.add_bookmark_result(
            url=url,
            title=str(data.get("title") or url).strip(),
            category=str(data.get("category") or "Uncategorized / Needs Review"),
            favicon_path=str(data.get("custom_favicon") or ""),
        )
        bookmark = result.bookmark
        if bookmark is None:
            self._show_toast("Bookmark was not added", "error")
            self._set_status("Bookmark was not added")
            return

        if result.already_exists:
            # Nothing changed, so nothing is fetched. Show the user the row
            # they already have instead of claiming a new one.
            self._show_toast("Bookmark already saved", "info")
            self._set_status(format_message(
                "Already saved: {title}", title=bookmark.title,
            ))
            self._select_existing_bookmark(bookmark)
            return

        self.favicon_manager.download_async(bookmark.domain, bookmark.id)

        self._refresh_all()
        self._set_status(format_message("Added bookmark: {title}", title=bookmark.title))
        self._show_toast("Bookmark added", "success")

    def _select_existing_bookmark(self, bookmark) -> None:
        """Bring an already-saved bookmark into view without changing it."""
        self.selected_bookmarks = [bookmark.id]
        tree = getattr(self, "tree", None)
        if tree is None:
            return
        item = str(bookmark.id)
        try:
            tree.selection_set(item)
            see = getattr(tree, "see", None)
            if callable(see):
                see(item)
        except Exception:
            # The row may not be in the current filtered view; the status line
            # has already named it, so this is not worth failing an add over.
            pass
        update_bar = getattr(self, "_update_selection_bar", None)
        if callable(update_bar):
            update_bar()
    
    def _edit_selected(self):
        """Edit selected bookmark"""
        if self.selected_bookmarks:
            bookmark = self.bookmark_manager.get_bookmark(self.selected_bookmarks[0])
            if bookmark:
                # The editor writes into the bookmark itself, so keep what it
                # held first for the undo.
                before = {name: copy.deepcopy(getattr(bookmark, name)) for name in EDITOR_FIELDS}
                BookmarkEditorDialog(
                    self.root, bookmark,
                    categories=self.category_manager.get_sorted_categories(),
                    available_tags=self.tag_manager.get_all_tags(),
                    on_save=lambda bm: self._on_bookmark_edited(bm, before)
                )

    def _on_bookmark_edited(self, bookmark: Bookmark, before: Dict | None = None):
        """Save an edit as one undoable step."""
        if before is None:
            self.bookmark_manager.update_bookmark(bookmark)
            self._refresh_all()
            return
        changed = {
            name: copy.deepcopy(getattr(bookmark, name))
            for name, old in before.items()
            if getattr(bookmark, name) != old
        }
        # Put the live record back as it was, then let the command write the
        # edit, so a failed save leaves the old values and undo knows them.
        for name, old in before.items():
            setattr(bookmark, name, copy.deepcopy(old))
        if not changed:
            return
        self._run_undoable(
            FieldChangesCommand(
                self.bookmark_manager, {bookmark.id: changed},
                label=format_message("Edit {title}", title=changed.get("title", bookmark.title)),
            ),
            format_message("Saved changes to {title}", title=changed.get("title", bookmark.title)),
        )
    
    def _open_selected(self):
        """Open selected bookmarks"""
        for bm_id in self.selected_bookmarks:
            bookmark = self.bookmark_manager.get_bookmark(bm_id)
            if bookmark:
                self._open_bookmark(bookmark)
    
    def _copy_url(self):
        """Copy URLs to clipboard"""
        urls = []
        for bm_id in self.selected_bookmarks:
            bookmark = self.bookmark_manager.get_bookmark(bm_id)
            if bookmark:
                urls.append(bookmark.url)
        
        if urls:
            self.root.clipboard_clear()
            self.root.clipboard_append('\n'.join(urls))
            self._set_status(format_plural(
            "Copied {count} URL", "Copied {count} URLs", len(urls), count=len(urls),
        ))
    
    def _toggle_pin(self):
        """Toggle pin status as one undoable step."""
        changes = {}
        for bm_id in self.selected_bookmarks:
            bookmark = self.bookmark_manager.get_bookmark(bm_id)
            if bookmark:
                changes[bookmark.id] = {"is_pinned": not bookmark.is_pinned}
        if not changes:
            return
        message = format_plural(
            "Updated pin state for {count} bookmark",
            "Updated pin state for {count} bookmarks",
            len(changes), count=len(changes),
        )
        self._run_undoable(
            FieldChangesCommand(self.bookmark_manager, changes, label=message),
            message, refresh=self._refresh_bookmark_list,
        )

    def _delete_selected(self):
        """Delete selected bookmarks with undo support"""
        if not self.selected_bookmarks:
            return

        count = len(self.selected_bookmarks)

        # Delete is immediate and recoverable through persistent Trash. The
        # toast's Undo is the faster path for an accidental action.
        cmd = DeleteBookmarksCommand(self.bookmark_manager, list(self.selected_bookmarks))
        if self._run_undoable(cmd, format_plural(
            "Moved {count} bookmark to Trash",
            "Moved {count} bookmarks to Trash",
            count, count=count,
        )):
            self.selected_bookmarks.clear()
            self._update_selection_bar()
