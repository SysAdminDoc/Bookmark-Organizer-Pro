"""Reader View, the highlight workspaces and the count of highlights that are due."""

from __future__ import annotations

import threading

from bookmark_organizer_pro.i18n import format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.reader_annotations import (
    ReaderAnnotationStore,
    ReaderHighlight,
)
from bookmark_organizer_pro.ui.highlight_review import HighlightReviewDialog
from bookmark_organizer_pro.ui.highlights_workspace import HighlightsWorkspaceDialog
from bookmark_organizer_pro.ui.reader_view import ReaderViewDialog


class HighlightActionsMixin:
    """Read, search and review highlighted passages."""

    _highlights_due_label = None
    _highlights_due_check = 0

    def _show_reader(self, bookmark: Bookmark, highlight_id: str = "") -> None:
        """Open the reader for one bookmark, at a highlight when one is given."""
        self._recount_when_closed(ReaderViewDialog(
            self.root, bookmark,
            on_progress_changed=lambda _bookmark: self._refresh_bookmark_list(),
            highlight_id=highlight_id, library=self.bookmark_manager,
        ))
        self._set_status(format_message("Reader opened for {title}", title=bookmark.title[:60]))

    def _open_highlights_workspace(self) -> None:
        """Open collection-wide highlight search without loading source pages."""
        self._recount_when_closed(HighlightsWorkspaceDialog(self.root, self.bookmark_manager))

    def _review_highlights(self) -> None:
        """Open the highlights that are due, one at a time."""
        HighlightReviewDialog(
            self.root,
            get_bookmarks=self.bookmark_manager.get_all_bookmarks,
            open_reader=self._open_highlight,
            show_bookmark=self._select_bookmark_by_id,
            on_change=self._refresh_highlights_due,
        )

    def _open_highlight(self, highlight: ReaderHighlight) -> None:
        bookmark = self.bookmark_manager.get_bookmark(highlight.bookmark_id)
        if bookmark is None:
            self._toast("Selected bookmark was not found", "info")
            return
        self._show_reader(bookmark, highlight.id)

    def _recount_when_closed(self, dialog) -> None:
        """Highlights can be added or deleted in there, so count them again after."""
        def closed(event) -> None:
            if event.widget is dialog:
                self._refresh_highlights_due()

        dialog.bind("<Destroy>", closed, add="+")

    def _refresh_highlights_due(self) -> None:
        """Count what is due away from the UI thread and show it in the sidebar."""
        self._highlights_due_check += 1
        check = self._highlights_due_check
        library = [bookmark.id for bookmark in self.bookmark_manager.get_all_bookmarks()]

        def show(count: int) -> None:
            if check == self._highlights_due_check and self._highlights_due_label is not None:
                self._highlights_due_label.configure(text=str(count) if count else "")

        def work() -> None:
            try:
                due = ReaderAnnotationStore().due_for_review(bookmark_ids=library)
            except (OSError, AtomicDocumentError) as exc:
                log.warning("Could not count the highlights that are due: %s", exc)
                return
            self._post_to_ui(lambda: show(len(due)))

        threading.Thread(target=work, name="highlights-due", daemon=True).start()


__all__ = ["HighlightActionsMixin"]
