"""Selection, opening, and context-menu actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from tkinter import simpledialog
import threading
import urllib.parse
import webbrowser
from datetime import date, datetime, timezone

from bookmark_organizer_pro.commands import FieldChangesCommand, MoveBookmarksCommand
from bookmark_organizer_pro.i18n import _, format_date, format_datetime, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.snapshot import open_snapshot_file
from bookmark_organizer_pro.ui.widgets import get_theme
from bookmark_organizer_pro.utils.metadata import (
    WAYBACK_BUSY,
    WAYBACK_FAILED,
    WAYBACK_LIMITED,
    WAYBACK_RECENT,
    WAYBACK_RUNNING,
    WAYBACK_SAVED,
    WaybackSave,
)
from bookmark_organizer_pro.utils.runtime import open_external_url


def _open_external_url(url: str) -> bool:
    """Open external URLs through the shared runtime helper."""
    return open_external_url(url, opener=webbrowser.open)


class SelectionActionsMixin:
    """Selection state, bookmark opening, and row context-menu behavior."""

    def _select_all_bookmarks(self):
        """Select all bookmarks in view, rows not yet loaded included."""
        self.tree.load_all()
        all_items = self.tree.get_children()
        self.tree.selection_set(all_items)
        self.selected_bookmarks = [int(item) for item in all_items]
        self._update_selection_bar()
        if hasattr(self, "_update_right_rail_selection"):
            self._update_right_rail_selection()
        if hasattr(self, "_refresh_table_semantic_status"):
            self._refresh_table_semantic_status()
        self._set_status(format_plural(
            "Selected {count} bookmark", "Selected {count} bookmarks",
            len(all_items), count=len(all_items),
        ))
        return "break"  # Prevent default behavior

    def _on_selection_change(self, event):
        """Handle tree selection change"""
        self.selected_bookmarks = [int(item) for item in self.tree.selection()]
        self._update_status_counts()
        self._update_selection_bar()
        if hasattr(self, "_update_right_rail_selection"):
            self._update_right_rail_selection()
        if hasattr(self, "_refresh_table_semantic_status"):
            self._refresh_table_semantic_status()
        if self.selected_bookmarks:
            self._set_status(format_plural(
                "{count} bookmark selected", "{count} bookmarks selected",
                len(self.selected_bookmarks), count=len(self.selected_bookmarks),
            ))
    
    def _on_item_double_click(self, event):
        """Handle double-click"""
        item = self.tree.identify_row(event.y)
        if item:
            bookmark = self.bookmark_manager.get_bookmark(int(item))
            if bookmark:
                self._open_bookmark(bookmark)

    def _open_bookmark(self, bookmark: Bookmark):
        """Open bookmark in browser"""
        if _open_external_url(bookmark.url):
            bookmark.visit_count += 1
            bookmark.last_visited = datetime.now().isoformat()
            self.bookmark_manager.update_bookmark(bookmark)

    def _open_offline_copy(self, bookmark: Bookmark):
        """Verify and open a selected bookmark's local snapshot."""
        digest = bookmark.snapshot_sha256
        opened, detail = open_snapshot_file(bookmark)
        if bookmark.snapshot_sha256 != digest:
            # Opening verified or sanitized an older copy; keep its new digest.
            self.bookmark_manager.update_bookmark(bookmark)
        if opened:
            self._set_status(
                _("Opened offline copy for {title}").format(
                    title=bookmark.title[:60],
                )
            )
            return
        self._set_status(detail)
        if hasattr(self, "_toast"):
            self._toast(detail, "error")

    def _show_context_menu(self, event=None):
        """Show the row action/sort menu for pointer or keyboard invocation."""
        theme = get_theme()
        item = ""
        if event is not None and getattr(event, "num", None) == 3:
            item = self.tree.identify_row(event.y)
        if not item:
            selected = self.tree.selection()
            item = str(selected[0]) if selected else str(self.tree.focus() or "")
        if not item:
            self._set_status(_("Select a bookmark first."))
            return "break"
        
        # Select item if not already selected
        if item not in self.tree.selection():
            self.tree.selection_set(item)
        
        # Update selected_bookmarks list
        self.selected_bookmarks = [int(i) for i in self.tree.selection()]
        self._update_selection_bar()
        if hasattr(self, "_update_right_rail_selection"):
            self._update_right_rail_selection()
        
        # Get selected bookmark for domain search
        first_bookmark = None
        if self.selected_bookmarks:
            first_bookmark = self.bookmark_manager.get_bookmark(self.selected_bookmarks[0])
        
        menu = tk.Menu(self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                      activebackground=theme.bg_hover, activeforeground=theme.text_primary)
        menu.add_command(label=_("Open in Browser"), command=self._open_selected)
        if first_bookmark and first_bookmark.snapshot_path:
            menu.add_command(
                label=_("Open Offline Copy"),
                command=lambda: self._open_offline_copy(first_bookmark),
            )
        menu.add_command(label=_("Reader View"), command=self._open_reader_view)
        if first_bookmark:
            menu.add_command(
                label=self._wayback_menu_label(first_bookmark),
                command=lambda: self._submit_to_wayback(first_bookmark),
            )
        selected_bookmarks = [
            self.bookmark_manager.get_bookmark(bookmark_id)
            for bookmark_id in self.selected_bookmarks
        ]
        youtube_bookmarks = [
            bookmark
            for bookmark in selected_bookmarks
            if bookmark is not None
            and self._is_youtube_bookmark(bookmark)
        ]
        if youtube_bookmarks:
            menu.add_command(
                label=_("Fetch YouTube Transcript…"),
                command=self._fetch_youtube_transcripts,
            )
        if any(getattr(bookmark, "youtube_transcript_path", "") for bookmark in youtube_bookmarks):
            menu.add_command(
                label=_("Remove YouTube Transcript"),
                command=self._remove_youtube_transcripts,
            )
        menu.add_command(label=_("Edit Bookmark"), command=self._edit_selected)
        menu.add_separator()

        sort_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            activebackground=theme.bg_hover,
            activeforeground=theme.text_primary,
        )
        for label, column in (
            (_("Site"), "#0"),
            (_("Title"), "title"),
            (_("Collection / Tags"), "organization"),
            (_("Saved"), "saved"),
            (_("Status"), "status"),
            (_("Pinned"), "favorite"),
        ):
            sort_menu.add_command(
                label=label,
                command=lambda value=column: self.tree.sort_by_column(value),
            )
        menu.add_cascade(label=_("Sort by"), menu=sort_menu)
        menu.add_separator()
        
        # Search Domain option
        if first_bookmark and first_bookmark.domain:
            menu.add_command(
                label=format_message('Filter by Domain ({value_0})', value_0=first_bookmark.domain),
                command=lambda: self._filter_by_domain(first_bookmark.domain)
            )
        
        # Send To submenu with all categories
        send_to_menu = tk.Menu(menu, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                              activebackground=theme.bg_hover, activeforeground=theme.text_primary)
        
        categories = self.category_manager.get_sorted_categories()
        for cat in categories:
            send_to_menu.add_command(
                label=cat,
                command=lambda c=cat: self._send_to_category(c)
            )
        
        menu.add_cascade(label=_("Move to Category"), menu=send_to_menu)
        menu.add_separator()
        menu.add_command(label=_("Copy URL"), command=self._copy_url)
        menu.add_command(label=_("Toggle Pin"), command=self._toggle_pin)
        menu.add_command(label=_("Set Custom Favicon…"), command=self._show_custom_favicon_dialog)
        menu.add_separator()
        
        # AI Tools submenu
        ai_menu = tk.Menu(menu, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                         activebackground=theme.bg_hover, activeforeground=theme.text_primary)
        ai_menu.add_command(label=_("AI Categorize"), command=self._ai_categorize)
        ai_menu.add_command(label=_("Suggest Tags"), command=self._ai_suggest_tags)
        ai_menu.add_command(label=_("Summarize"), command=self._ai_summarize)
        ai_menu.add_command(label=_("Improve Titles"), command=self._ai_improve_titles)
        menu.add_cascade(label=_("Assistant Tools"), menu=ai_menu)

        menu.add_separator()
        menu.add_command(label=_("Mark as Needs Review"), command=self._mark_as_broken)
        menu.add_command(label=_("Delete"), command=self._delete_selected)

        if event is not None and getattr(event, "num", None) == 3:
            x_root, y_root = event.x_root, event.y_root
        else:
            x_root = self.tree.winfo_rootx() + 48
            y_root = self.tree.winfo_rooty() + 72
        menu.tk_popup(x_root, y_root)
        return "break"

    @staticmethod
    def _wayback_menu_label(bookmark: Bookmark) -> str:
        """Say up front that the copy is public, and that a query string goes with it."""
        if urllib.parse.urlsplit(bookmark.url or "").query:
            return _("Save a public copy to the Wayback Machine (its full address will be public)")
        return _("Save a public copy to the Wayback Machine")

    def _submit_to_wayback(self, bookmark: Bookmark) -> None:
        """Ask the Wayback Machine to archive one page, then say how it went."""
        title = (bookmark.title or bookmark.url)[:60]
        self._set_status(format_message(
            "Asking the Wayback Machine to save a public copy of {title}…", title=title,
        ))

        def worker() -> None:
            try:
                result = self.bookmark_manager.save_to_wayback(bookmark.id)
            except Exception as exc:
                log.warning("Wayback submission failed", exc_info=True)
                result = WaybackSave(WAYBACK_FAILED, reason=type(exc).__name__)
            self._post_to_ui(lambda: self._finish_wayback_submit(title, result))

        threading.Thread(target=worker, name="wayback-save", daemon=True).start()

    def _finish_wayback_submit(self, title: str, result: WaybackSave) -> None:
        style = "error"
        if result.status == WAYBACK_SAVED:
            style = "success"
            message = format_message(
                "The Wayback Machine saved a public copy of {title}. It's at {url}",
                title=title, url=result.snapshot_url,
            )
        elif result.status == WAYBACK_RECENT:
            style = "info"
            message = format_message(
                "The Wayback Machine kept the copy of {title} it made {when} instead of "
                "making a new one. It's at {url}",
                title=title, url=result.snapshot_url,
                when=self._wayback_capture_time(result.timestamp),
            )
        elif result.status == WAYBACK_RUNNING:
            style = "info"
            message = format_message(
                "The Wayback Machine is still saving {title}. Its copy should be on "
                "web.archive.org in a few minutes.",
                title=title,
            )
        elif result.status == WAYBACK_LIMITED:
            style = "warning"
            message = format_message(
                "The Wayback Machine has already copied {title} as often as it allows today, "
                "so try again tomorrow.",
                title=title,
            )
        elif result.status == WAYBACK_BUSY:
            message = format_message(
                "The Wayback Machine is busy and didn't save {title} ({reason}). Try again later.",
                title=title, reason=result.reason,
            )
        else:
            message = format_message(
                "The Wayback Machine didn't save {title}: {reason}.",
                title=title, reason=result.reason,
            )
        self._set_status(message)
        self._toast(message, style)

    @staticmethod
    def _wayback_capture_time(stamp: str) -> str:
        try:
            captured = datetime.strptime(stamp[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return stamp
        return format_datetime(captured.astimezone())

    @staticmethod
    def _is_youtube_bookmark(bookmark: Bookmark) -> bool:
        from bookmark_organizer_pro.services.youtube_transcript import is_youtube_url

        return is_youtube_url(bookmark.url)

    def _youtube_transcript_action(self, *, remove: bool = False) -> None:
        bookmarks = [
            self.bookmark_manager.get_bookmark(bookmark_id)
            for bookmark_id in (getattr(self, "selected_bookmarks", []) or [])
        ]
        if remove:
            targets = [
                bookmark
                for bookmark in bookmarks
                if bookmark is not None and getattr(bookmark, "youtube_transcript_path", "")
            ]
        else:
            targets = [
                bookmark
                for bookmark in bookmarks
                if bookmark is not None and self._is_youtube_bookmark(bookmark)
            ]
        if not targets:
            self._show_toast(
                _("Select an eligible YouTube bookmark first."),
                "info",
            )
            return

        language = "en"
        if not remove:
            language = simpledialog.askstring(
                _("YouTube Transcript"),
                _("Subtitle language (for example, en or pt-BR):"),
                initialvalue="en",
                parent=self.root,
            )
            if language is None:
                return
            language = language.strip()
            if not language:
                self._show_toast(_("Enter a subtitle language."), "error")
                return

        action = _("Removing") if remove else _("Fetching")
        self._set_status(format_plural(
            "{action} {count} YouTube transcript…",
            "{action} {count} YouTube transcripts…",
            len(targets),
            action=action,
            count=len(targets),
        ))

        def worker() -> None:
            from bookmark_organizer_pro.services.youtube_transcript import YouTubeTranscriptService

            service = YouTubeTranscriptService()
            succeeded = 0
            failed = 0
            changed = False
            for bookmark in targets:
                result = (
                    service.remove(bookmark)
                    if remove
                    else service.capture(bookmark, language=language)
                )
                if result.success:
                    if not remove:
                        changed = service.apply(bookmark, result) or changed
                    succeeded += 1
                else:
                    failed += 1
            if changed or (remove and succeeded):
                self.bookmark_manager.save_bookmarks()
            self._post_to_ui(
                lambda: self._finish_youtube_transcripts(
                    succeeded, failed, remove,
                )
            )

        threading.Thread(target=worker, daemon=True).start()

    def _fetch_youtube_transcripts(self) -> None:
        self._youtube_transcript_action(remove=False)

    def _remove_youtube_transcripts(self) -> None:
        self._youtube_transcript_action(remove=True)

    def _finish_youtube_transcripts(self, succeeded: int, failed: int, remove: bool) -> None:
        verb = _("Removed") if remove else _("Fetched")
        message = format_plural(
            "{verb} {count} YouTube transcript",
            "{verb} {count} YouTube transcripts",
            succeeded,
            verb=verb,
            count=succeeded,
        )
        if failed:
            message += " " + format_message("{count} failed.", count=failed)
        self._set_status(message)
        self._toast(message, "error" if failed else "success")
        if succeeded:
            self._refresh_all()
    
    def _send_to_category(self, category: str):
        """Send selected bookmarks to a category"""
        if not self.selected_bookmarks:
            return

        # One save for the whole move, undone from the toast in one save too.
        ids = [
            bm_id for bm_id in self.selected_bookmarks
            if self.bookmark_manager.get_bookmark(bm_id) is not None
        ]
        if not ids:
            return
        self._run_undoable(
            MoveBookmarksCommand(self.bookmark_manager, ids, category),
            format_plural(
                "Moved {count} bookmark to '{category}'",
                "Moved {count} bookmarks to '{category}'",
                len(ids),
                count=len(ids),
                category=category,
            ),
        )

    def _file_into_category(self, bookmark: Bookmark, category: str) -> None:
        """File one bookmark where the detail panel suggested, with Undo in the toast."""
        if not category or category == bookmark.category:
            return
        self._run_undoable(
            MoveBookmarksCommand(self.bookmark_manager, [bookmark.id], category),
            format_message(
                "Filed {title} in '{category}'",
                title=(bookmark.title or bookmark.url)[:60], category=category,
            ),
        )

    _similar_lock = threading.Lock()

    def _similar_store(self):
        """The vector store behind Similar bookmarks, reread when the index changes."""
        from bookmark_organizer_pro.services.embeddings import EmbeddingService
        from bookmark_organizer_pro.services.vector_store import VectorStore

        store = getattr(self, "_similar_vector_store", None)
        if store is None or store.changed_on_disk():
            def source_digest(bookmark_id: int):
                current = self.bookmark_manager.get_bookmark(bookmark_id)
                return EmbeddingService.bookmark_source_digest(current) if current else None

            # The embedder is never loaded here: only stored vectors are compared.
            store = VectorStore(EmbeddingService(), source_digest_resolver=source_digest)
            self._similar_vector_store = store
        return store

    def _request_similar(self, bookmark: Bookmark, deliver) -> None:
        """Find the nearest saved bookmarks off the UI thread, then hand them to the panel."""
        from bookmark_organizer_pro.services.vector_store import similar_report

        bookmark_id = int(bookmark.id)
        request = getattr(self, "_similar_request", 0) + 1
        self._similar_request = request

        def worker() -> None:
            with SelectionActionsMixin._similar_lock:
                # Arrowing down the list asks many times. Only the last one is worked out.
                if request != self._similar_request:
                    return
                try:
                    report = similar_report(
                        self._similar_store(), bookmark_id, self.bookmark_manager.get_bookmark,
                    )
                except Exception:
                    log.warning("Similar bookmarks lookup failed", exc_info=True)
                    report = {
                        "bookmark_id": bookmark_id, "status": "error", "message": "",
                        "similar": [], "categories": [],
                    }
            self._post_to_ui(lambda: deliver(report))

        threading.Thread(target=worker, name="similar-bookmarks", daemon=True).start()

    def _set_reminder(self, bookmark: Bookmark, remind_on: str) -> None:
        """Set or clear one bookmark's remind-on date, with Undo in the toast."""
        if remind_on == bookmark.remind_on:
            return
        if remind_on:
            message = format_message(
                "You'll be reminded about {title} on {date}",
                title=(bookmark.title or bookmark.url)[:60],
                date=format_date(date.fromisoformat(remind_on)),
            )
        else:
            message = format_message(
                "Cleared the reminder for {title}", title=(bookmark.title or bookmark.url)[:60],
            )
        self._run_undoable(
            FieldChangesCommand(self.bookmark_manager, {bookmark.id: {"remind_on": remind_on}}, label=message),
            message,
        )

    def _mark_as_broken(self):
        """Mark selected bookmarks as broken"""
        if not self.selected_bookmarks:
            return

        changes = {}
        for bm_id in self.selected_bookmarks:
            bookmark = self.bookmark_manager.get_bookmark(bm_id)
            if bookmark:
                # The flag is the state. The notes belong to the user.
                changes[bookmark.id] = {"is_valid": False}
        if not changes:
            return
        message = format_plural(
            "Marked {count} bookmark as broken",
            "Marked {count} bookmarks as broken",
            len(changes),
            count=len(changes),
        )
        self._run_undoable(
            FieldChangesCommand(self.bookmark_manager, changes, label=message),
            message, refresh=self._refresh_bookmark_list,
        )
