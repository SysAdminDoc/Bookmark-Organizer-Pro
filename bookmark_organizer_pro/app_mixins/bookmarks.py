"""Bookmark list rendering and favicon update actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime, timedelta
from typing import Dict, List, Set

from bookmark_organizer_pro.i18n import (
    _,
    format_date,
    format_message,
    format_month_day,
    format_plural,
)
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.ui.drawing import category_color, is_dark_surface
from bookmark_organizer_pro.ui.feedback import ToastNotification
from bookmark_organizer_pro.ui.foundation import (
    DesignTokens,
    display_or_fallback,
    readable_on,
    truncate_middle,
)
from bookmark_organizer_pro.ui.shell_widgets import ViewMode
from bookmark_organizer_pro.ui.treeview import TableRowSource
from bookmark_organizer_pro.ui.widgets import get_theme


def _relative_added(value: str, now: datetime | None = None) -> str:
    """Return a compact date label for the library table."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.replace(tzinfo=None)
    except (TypeError, ValueError):
        return "—"
    now = now or datetime.now()
    delta = max(0, (now.date() - parsed.date()).days)
    if delta == 0:
        return _("Today")
    if delta == 1:
        return _("Yesterday")
    if delta < 7:
        return format_plural("{count} day ago", "{count} days ago", delta, count=delta)
    return format_date(parsed)


def _bookmark_status(bookmark: Bookmark) -> str:
    """Describe a bookmark state without relying on color alone."""
    if not bookmark.is_valid:
        return "● Needs review"
    reader_state = getattr(bookmark, "reader_progress_state", "unread")
    if reader_state == "finished":
        return "● Finished"
    if reader_state == "in_progress":
        return "● In progress"
    if bookmark.read_later:
        return "● Read later"
    if bookmark.visit_count:
        return "● Read"
    return "● Unread"


def _status_color(status: str, theme) -> str | None:
    """Theme color for a status cell; the words still carry the meaning.

    The accent is nudged lighter or darker until the text reaches 4.5:1 on
    both a normal and a selected row, since several themes' accents don't.
    """
    accent = {
        "● Needs review": theme.accent_error,
        "● Finished": theme.accent_success,
        "● Read": theme.accent_success,
        "● In progress": theme.accent_cyan,
        "● Read later": theme.accent_warning,
        # Not status_info: in some themes that is a teal next to the green.
        "● Unread": theme.accent_secondary,
    }.get(status)
    if not accent:
        return accent
    return readable_on(accent, (theme.bg_primary, theme.selection))


def _saved_cell(value: str, now: datetime | None = None) -> str:
    """Return a two-line saved date that stays readable in a dense row."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.replace(tzinfo=None)
    except (TypeError, ValueError):
        return "—"
    now = now or datetime.now()
    age_in_days = max(0, (now.date() - parsed.date()).days)
    if age_in_days < 7:
        return f"{_relative_added(value, now)}\n{format_month_day(parsed)}"
    return f"{format_month_day(parsed)}\n{parsed.year}"


def _saved_short(value: str, now: datetime | None = None) -> str:
    """One short line for the list: recent days by name, this year as a month and day."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.replace(tzinfo=None)
    except (TypeError, ValueError):
        return "—"
    now = now or datetime.now()
    if (now.date() - parsed.date()).days < 7:
        return _relative_added(value, now)
    if parsed.year == now.year:
        return format_month_day(parsed)
    return format_date(parsed)


def _is_unread(bookmark: Bookmark) -> bool:
    """Never opened and never started in the reader."""
    return (
        bookmark.is_valid
        and not bookmark.visit_count
        and getattr(bookmark, "reader_progress_state", "unread") == "unread"
    )


def _status_badge(bookmark: Bookmark) -> tuple[str, str]:
    """The one state worth a word beside the title, or nothing for a plain save."""
    if not bookmark.is_valid:
        return "broken", _("Needs review")
    if bookmark.read_later:
        return "read_later", _("Read later")
    if getattr(bookmark, "reader_progress_state", "unread") == "in_progress":
        return "in_progress", _("In progress")
    return "", ""


def _saved_sort_value(value: str) -> datetime | None:
    """Parse the source timestamp once for typed table ordering."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed


def _status_sort_value(bookmark: Bookmark) -> int:
    """Return the explicit product order for bookmark status groups."""
    if not bookmark.is_valid:
        return 0
    if bookmark.read_later:
        return 1
    if getattr(bookmark, "reader_progress_state", "unread") == "in_progress":
        return 2
    if not bookmark.visit_count:
        return 2
    return 3


def _table_sort_value(bookmark: Bookmark, column: str) -> object:
    """Return the typed value one table column sorts a bookmark by."""
    if column == "#0":
        return bookmark.domain
    if column == "title":
        return bookmark.title
    if column == "organization":
        return bookmark.category
    if column == "saved":
        return _saved_sort_value(bookmark.created_at)
    if column == "status":
        return _status_sort_value(bookmark)
    return bool(bookmark.is_pinned)


class BookmarkViewMixin:
    """Bookmark filtering, list rendering, and favicon UI update behavior."""

    def _refresh_bookmark_list(self):
        """Refresh bookmark display with advanced filtering"""
        if not hasattr(self, 'tree') or not self.tree:
            return
        set_semantic_state = getattr(self.tree, "set_semantic_state", None)
        if set_semantic_state is not None:
            set_semantic_state("loading", _("Loading bookmarks"))
            self._refresh_table_semantic_status()
        
        # One snapshot per refresh. Every call to get_all_bookmarks() copies the
        # whole library, and this method used to take four of them.
        library = self.bookmark_manager.get_all_bookmarks()
        total_bookmarks = len(library)
        collection = getattr(self, "smart_collection", None)

        # Get base bookmarks - always start from all bookmarks for quick filters.
        # The category filter matches BookmarkManager.get_bookmarks_by_category
        # with include_children, applied to the snapshot already in hand.
        if self.current_category:
            category = self.current_category
            bookmarks = [
                bm for bm in library
                if bm.category == category or bm.parent_category == category
            ]
        elif collection is not None:
            bookmarks = collection.evaluate(library)
        else:
            bookmarks = list(library)
        
        query = self.search_query.strip() if hasattr(self, 'search_query') and self.search_query else ""
        search_has_error = False

        # Apply quick filter (takes priority over search)
        quick_filter = getattr(self, 'quick_filter', None)
        if quick_filter:
            if quick_filter == "pinned":
                bookmarks = [bm for bm in bookmarks if bm.is_pinned]
            elif quick_filter == "read_later":
                bookmarks = [bm for bm in bookmarks if bm.read_later]
            elif quick_filter == "broken":
                bookmarks = [bm for bm in bookmarks if not bm.is_valid]
            elif quick_filter == "recent":
                week_ago = (datetime.now() - timedelta(days=7)).isoformat()
                # Handle bookmarks with empty or invalid created_at
                bookmarks = [bm for bm in bookmarks if bm.created_at and bm.created_at >= week_ago]
            elif quick_filter == "untagged":
                bookmarks = [bm for bm in bookmarks if not bm.tags and not bm.ai_tags]
            elif quick_filter == "in_progress":
                bookmarks = [
                    bm for bm in bookmarks
                    if getattr(bm, "reader_progress_state", "unread") == "in_progress"
                ]
            elif quick_filter == "reminders":
                bookmarks = [bm for bm in bookmarks if bm.reminder_due()]
        else:
            # Apply search query only if no quick filter
            if query:
                if getattr(self, '_nl_search_mode', False):
                    # Uses the translation Enter fetched on a worker; typing
                    # never waits on the model.
                    bookmarks = self._nl_search_results(query, bookmarks)
                    search_has_error = bool(getattr(self, "_search_diagnostics", []))
                else:
                    # Search the snapshot already in hand: the manager would
                    # otherwise take a second full copy of the library.
                    bookmarks, diagnostics = self.bookmark_manager.search_bookmarks_with_diagnostics(
                        query, category=self.current_category, candidates=bookmarks
                    )
                    search_has_error = bool(diagnostics)
                    if hasattr(self, "_set_search_validation"):
                        self._set_search_validation(diagnostics)
            elif hasattr(self, "_set_search_validation"):
                self._set_search_validation([])
        
        if not query:
            # Newest first, the way a library of saved links is read. Both
            # sorts are stable, so pinned bookmarks lead in that same order.
            bookmarks.sort(key=lambda b: b.created_at or "", reverse=True)
        bookmarks.sort(key=lambda b: not b.is_pinned)

        if self.count_label and not bookmarks and not total_bookmarks:
            self.count_label.configure(text=_("All bookmarks"))
            if getattr(self, 'library_context_label', None):
                self.library_context_label.configure(text="")
            if getattr(self, 'view_hint_label', None):
                self.view_hint_label.configure(text=_("Local and ready"))

        self._refresh_filter_counts(library)
        self._table_visible_total = len(bookmarks)
        self._table_library_total = total_bookmarks
        self._set_collection_summary_visible(total_bookmarks > 0)
        if total_bookmarks > 0:
            self._refresh_collection_summary(
                visible_count=len(bookmarks),
                total_count=total_bookmarks,
                query=query,
                quick_filter=quick_filter or "",
                library=library,
            )
        if getattr(self, "collection_filter_btn", None):
            self.collection_filter_btn.set_text(
                self.current_category
                or (truncate_middle(collection.name, 28) if collection else "Collection")
            )
        if getattr(self, "tag_filter_btn", None):
            tag_label = "Tags"
            if query.lower().startswith("tag:"):
                tag_label = f"#{query.split(':', 1)[1]}"
            self.tag_filter_btn.set_text(tag_label)
        if getattr(self, "type_filter_btn", None):
            type_labels = {
                "pinned": "Pinned", "read_later": "Read later", "recent": "Inbox",
                "broken": "Needs review", "untagged": "Untagged",
                "in_progress": "In progress", "reminders": "Reminders due",
            }
            self.type_filter_btn.set_text(type_labels.get(quick_filter, "Status"))

        # Toggle empty state vs list view
        if hasattr(self, 'empty_state'):
            is_filtered_view = bool(query or quick_filter or self.current_category or collection)
            self.empty_state.pack_forget()
            if hasattr(self, 'filtered_empty_state'):
                self.filtered_empty_state.pack_forget()

            if len(bookmarks) == 0 and total_bookmarks == 0:
                self.list_frame.pack_forget()
                self.empty_state.pack(fill=tk.BOTH, expand=True)
            elif len(bookmarks) == 0 and is_filtered_view and hasattr(self, 'filtered_empty_state'):
                self.list_frame.pack_forget()
                self.filtered_empty_state.pack(fill=tk.BOTH, expand=True)
            else:
                self.list_frame.pack(
                    fill=tk.BOTH, expand=True,
                    padx=DesignTokens.CONTENT_PAD_X,
                    pady=(0, DesignTokens.CONTENT_PAD_Y)
                )

        if set_semantic_state is not None:
            if search_has_error:
                set_semantic_state(
                    "error",
                    _("Search query has errors; no results are shown."),
                )
            elif not bookmarks:
                set_semantic_state(
                    "empty",
                    (
                        _("No bookmarks match the current view.")
                        if total_bookmarks
                        else _("Your bookmark library is empty.")
                    ),
                )
            else:
                set_semantic_state(
                    "ready",
                    format_plural(
                        "{count} bookmark in the current view.",
                        "{count} bookmarks in the current view.",
                        len(bookmarks), count=len(bookmarks),
                    ),
                )
        self._populate_list_view(bookmarks)

    def _show_toast(self, message: str, style: str = "info"):
        """Show a non-blocking toast notification."""
        ToastNotification.show(self.root, _(message), style)

    def _run_undoable(self, command, message, refresh=None) -> bool:
        """Run an edit through the undo stack and offer Undo in its toast.

        ``message`` may be a callable, read after the edit ran, for a command
        that only knows what it did once it's done.
        """
        refresh = refresh or self._refresh_all
        try:
            self.command_stack.execute(command)
        except Exception as exc:
            log.warning("Edit failed: %s", exc, exc_info=True)
            failure = format_message("That change wasn't saved. {error}", error=exc)
            self._set_status(failure)
            self._show_toast(failure, "error")
            refresh()
            return False
        refresh()
        if callable(message):
            message = message()
        self._set_status(message)
        ToastNotification.show(
            self.root, message, "success", duration=8000,
            action=lambda: self._undo_from_toast(command), action_label=_("Undo"),
        )
        return True

    def _undo_from_toast(self, command) -> None:
        """Undo the toast's own edit, and only while it is still the latest."""
        if self.command_stack.last_command is not command:
            message = _("A later change came after this one. Use Undo in the More menu.")
            self._set_status(message)
            self._show_toast(message, "info")
            return
        self._undo()

    def _populate_list_view(self, bookmarks: List[Bookmark]):
        """Show one view in the table, building rows only as they are needed."""
        theme = get_theme()
        self.tree.tag_configure("oddrow", background=theme.bg_primary, foreground=theme.text_primary)
        self.tree.tag_configure("evenrow", background=theme.bg_secondary, foreground=theme.text_primary)
        self.tree.tag_configure("broken", foreground=theme.accent_error)
        self.tree.tag_configure("archived", foreground=theme.text_muted)
        previous_selection = set(getattr(self, 'selected_bookmarks', []))
        restored = [bm.id for bm in bookmarks if bm.id in previous_selection]

        # A refresh of the same view keeps the rows already scrolled to. A new
        # search, filter or category starts again from the first page.
        view = (
            getattr(self, "search_query", ""),
            getattr(self, "quick_filter", None),
            getattr(self, "current_category", None),
            getattr(getattr(self, "smart_collection", None), "id", None),
        )
        same_view = view == getattr(self, "_table_view", None)
        self._table_view = view
        self._tree_domains: Dict[str, Set[str]] = {}
        self.tree.set_row_source(
            TableRowSource(
                ((bm.id, bm) for bm in bookmarks),
                build_row=self._build_table_row,
                sort_value=_table_sort_value,
            ),
            minimum=self.tree.loaded_rows() if same_view else 0,
            keep=restored,
        )

        if restored:
            restored_items = [str(bookmark_id) for bookmark_id in restored]
            try:
                self.tree.selection_set(restored_items, emit=False)
            except TypeError:
                self.tree.selection_set(restored_items)
        elif hasattr(self.tree, "selection_clear"):
            self.tree.selection_clear()
        self.selected_bookmarks = restored
        self._update_status_counts(getattr(self, "_table_library_total", None))
        self._update_selection_bar()
        if hasattr(self, "_update_right_rail_selection"):
            self._update_right_rail_selection()
        # Refresh after the row model and restored selection are committed so
        # assistive status text describes the current table, not the previous
        # render that was still present during the loading transition.
        if hasattr(self, "_refresh_table_semantic_status"):
            self._refresh_table_semantic_status()

    def _collection_color(self, name: str) -> str:
        """The collection's own color, or a steady hue picked from its name."""
        theme = get_theme()
        if not name:
            return theme.text_muted
        manager = getattr(self, "category_manager", None)
        category = getattr(manager, "categories", {}).get(name)
        color = str(getattr(category, "color", "") or "").strip()
        if len(color) == 7 and color.startswith("#"):
            return color
        return category_color(name, is_dark_surface(theme.bg_primary))

    def _build_table_row(self, position: int, bm: Bookmark) -> dict:
        """Build one calm two-line row with state and pin in their own columns."""
        title_text = display_or_fallback(bm.title, "Untitled bookmark")
        subtitle = truncate_middle(
            display_or_fallback(bm.description or bm.notes, bm.url), 72,
        )

        # Keep rows scan-friendly: show one primary tag plus a count.
        if bm.tags:
            tags_str = f"#{bm.tags[0]}"
            remaining = len(bm.tags) + len(bm.ai_tags) - 1
        elif bm.ai_tags:
            tags_str = f"AI #{bm.ai_tags[0]}"
            remaining = len(bm.ai_tags) - 1
        else:
            tags_str = "—"
            remaining = 0
        if remaining > 0:
            tags_str += f" +{remaining}"
        category = truncate_middle(display_or_fallback(bm.category, "Uncategorized"), 22)

        row_tags = ["evenrow" if position % 2 else "oddrow"]
        if not bm.is_valid:
            row_tags.append("broken")
        elif bm.is_archived:
            row_tags.append("archived")

        item_id = str(bm.id)
        self._tree_domains.setdefault(bm.domain, set()).add(item_id)
        status = _bookmark_status(bm)
        status_kind, status_label = _status_badge(bm)
        collection_name = display_or_fallback(bm.category, _("Uncategorized"))
        return {
            "iid": item_id,
            "text": truncate_middle(display_or_fallback(bm.domain, _("Unknown site")), 14),
            "values": (
                f"{truncate_middle(title_text, 54)}\n{subtitle}",
                f"{category}\n{truncate_middle(tags_str, 28)}",
                _saved_cell(bm.created_at),
                status,
                _("Yes") if bm.is_pinned else _("No"),
            ),
            "tags": tuple(row_tags),
            "favicon": self.favicon_manager.get_cached(bm.domain),
            "display": {
                "title": title_text,
                "subtitle": display_or_fallback(bm.description or bm.notes, ""),
                "domain": display_or_fallback(bm.domain, ""),
                "url": bm.url,
                "letter": display_or_fallback(bm.domain, title_text)[:1],
                "collection": collection_name.rsplit(" / ", 1)[-1],
                "collection_color": self._collection_color(collection_name),
                "tags": [*bm.tags, *bm.ai_tags],
                "saved": _saved_short(bm.created_at),
                "pinned": bool(bm.is_pinned),
                "unread": _is_unread(bm),
                "archived": bool(bm.is_archived),
                "status_kind": status_kind,
                "status_label": status_label,
            },
        }

    def _load_more_bookmarks(self):
        """Bring in the next page of the current view."""
        self.tree.load_more()

    def _refresh_table_semantic_status(self, _event=None):
        """Publish visible row, selection, state, sort, and action context."""
        label = getattr(self, "library_footer_label", None)
        snapshotter = getattr(getattr(self, "tree", None), "semantic_snapshot", None)
        if label is None or snapshotter is None:
            return
        snapshot = snapshotter()
        state = snapshot.get("state", "ready")
        message = str(snapshot.get("message", ""))
        loaded = len(snapshot["rows"])
        visible = int(getattr(self, "_table_visible_total", loaded))
        total = int(getattr(self, "_table_library_total", visible))
        has_more = state == "ready" and loaded < visible
        load_more_button = getattr(self, "load_more_btn", None)
        if load_more_button is not None:
            if has_more:
                load_more_button.pack(side=tk.RIGHT, padx=(0, 6), pady=4, before=label)
            else:
                load_more_button.pack_forget()
        if state != "ready":
            label.configure(text=message)
            return

        parts = [
            format_plural(
                "{visible} of {total} bookmark", "{visible} of {total} bookmarks",
                total, visible=visible, total=total,
            )
        ]
        # The count above covers the whole view, so say when only its first
        # pages are in the table.
        if has_more:
            parts.append(_("{count} loaded").format(count=loaded))
        selected_rows = [row for row in snapshot["rows"] if row["selected"]]
        if len(selected_rows) == 1:
            row = selected_rows[0]
            parts.append(
                _("row {position} of {total} selected").format(
                    position=row["position"],
                    total=row["set_size"],
                )
            )
        elif selected_rows:
            parts.append(
                format_plural(
                    "{count} row selected", "{count} rows selected",
                    len(selected_rows), count=len(selected_rows),
                )
            )

        sorted_header = next(
            (
                header for header in snapshot["headers"]
                if header.get("sort") in {"ascending", "descending"}
            ),
            None,
        )
        if sorted_header is not None:
            direction = (
                _("descending")
                if sorted_header["sort"] == "descending"
                else _("ascending")
            )
            parts.append(
                _("Sorted: {column} {direction}").format(
                    column=sorted_header["label"],
                    direction=direction,
                )
            )
        label.configure(text=" · ".join(parts))
    
    def _on_favicon_progress(self, completed: int, total: int, current: str):
        """Favicon progress callback - thread-safe"""
        self._post_to_ui(lambda: self.favicon_status.update_status(completed, total, current))
    
    def _on_favicon_ready_threadsafe(self, domain: str, filepath: str, bookmark_id: int):
        """Favicon ready callback - schedules UI update on main thread"""
        self._post_to_ui(lambda: self._update_favicon_in_tree(domain, filepath))
    
    def _update_favicon_in_tree(self, domain: str, filepath: str):
        """Update favicon in treeview (runs on main thread)"""
        if hasattr(self, '_tree_domains') and domain in self._tree_domains:
            for item_id in self._tree_domains[domain]:
                try:
                    self.tree.set_favicon(item_id, filepath)
                except Exception:
                    pass
    
    def _set_view_mode(self, mode: ViewMode):
        """View mode - now only list view is supported"""
        self.view_mode = ViewMode.LIST
        self._refresh_bookmark_list()
