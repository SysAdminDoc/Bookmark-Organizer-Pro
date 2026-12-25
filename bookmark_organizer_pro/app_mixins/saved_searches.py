"""Saved and recent searches for the search box and command palette."""

from __future__ import annotations

import tkinter as tk

from bookmark_organizer_pro.i18n import _, format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.saved_searches import SavedSearchStore, SearchMemory
from bookmark_organizer_pro.ui.foundation import truncate_middle
from bookmark_organizer_pro.ui.saved_searches import SavedSearchesDialog
from bookmark_organizer_pro.ui.widgets import get_theme

RECENT_IN_MENU = 10


class SavedSearchActionsMixin:
    """Run, keep and manage searches."""

    _saved_search_store = None

    def _saved_searches(self) -> SavedSearchStore:
        if self._saved_search_store is None:
            self._saved_search_store = SavedSearchStore()
        return self._saved_search_store

    def _search_memory(self) -> SearchMemory:
        """The saved searches, or an empty set when the file can't be read."""
        try:
            return self._saved_searches().load()
        except OSError as exc:
            log.warning("Could not read saved searches: %s", exc)
            return SearchMemory()

    def _current_search_text(self) -> str:
        """The structured search in the box. A question for the assistant isn't one."""
        if getattr(self, "_nl_search_mode", False):
            return ""
        return str(getattr(self, "search_query", "") or "").strip()

    def _remember_search(self, _event=None) -> None:
        """Keep a search once it is finished, not every keystroke on the way."""
        query = self._current_search_text()
        if query:
            self._saved_searches().remember(query)

    def _run_search(self, query: str) -> None:
        """Show a saved or recent search in the main table."""
        if getattr(self, "_nl_search_mode", False):
            self._toggle_nl_search()
        self.quick_filter = None
        self.active_filter = None
        self.current_category = None
        for name in self.filter_buttons:
            self._set_filter_visual(name, False)
        self._set_search_silent(query)
        self.search_entry.configure(fg=get_theme().text_primary)
        self.search_query = query
        self._refresh_category_list()
        self._refresh_bookmark_list()

    def _manage_saved_searches(self, draft: str = "") -> None:
        """Open the saved-search workspace, with a search to name if there is one."""
        SavedSearchesDialog(
            self.root, self._saved_searches(), run=self._run_search, draft=draft,
        )

    def _save_current_search(self) -> None:
        self._manage_saved_searches(self._current_search_text())

    def _change_recent_searches(self, change, message: str) -> None:
        try:
            change()
        except (OSError, ValueError, AtomicDocumentError) as exc:
            log.warning("Could not change recent searches: %s", exc)
            self._toast(format_message("That could not be saved. {error}", error=exc), "error")
            return
        self._set_status(message)

    def _set_remember_recent(self, enabled: bool) -> None:
        self._change_recent_searches(
            lambda: self._saved_searches().set_remember_recent(enabled),
            _("Recent searches are remembered") if enabled
            else _("Recent searches are off and the list is empty"),
        )

    def _show_saved_search_menu(self) -> None:
        """List saved and recent searches under the search box."""
        theme = get_theme()
        memory = self._search_memory()
        menu = tk.Menu(
            self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
            activebackground=theme.selection, activeforeground=theme.text_primary,
            borderwidth=0,
        )
        if self._saved_searches().storage_status.recovery_required:
            menu.add_command(
                label=_("Saved searches could not be read"), command=self._manage_saved_searches,
            )
            menu.add_separator()
        for search in memory.searches:
            menu.add_command(
                label=truncate_middle(search.name, 60),
                command=lambda query=search.query: self._run_search(query),
            )
        if memory.recent:
            if memory.searches:
                menu.add_separator()
            menu.add_command(label=_("Recent searches"), state=tk.DISABLED)
            for query in memory.recent[:RECENT_IN_MENU]:
                menu.add_command(
                    label=truncate_middle(query, 60),
                    command=lambda query=query: self._run_search(query),
                )
        if memory.searches or memory.recent:
            menu.add_separator()
        menu.add_command(
            label=_("Save this search…"), command=self._save_current_search,
            state=tk.NORMAL if self._current_search_text() else tk.DISABLED,
        )
        menu.add_command(label=_("Manage saved searches…"), command=self._manage_saved_searches)
        # Kept on the instance: a menu entry loses its tick once the variable
        # behind it is collected.
        self._remember_recent_var = tk.BooleanVar(self.root, value=memory.remember_recent)
        menu.add_checkbutton(
            label=_("Remember recent searches"), variable=self._remember_recent_var,
            command=lambda: self._set_remember_recent(not memory.remember_recent),
        )
        button = self.saved_search_btn
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + 3)

    def _saved_search_commands(self) -> list:
        """Command palette entries: the two actions, then each search by name."""
        return [
            (_("Save This Search"), "", self._save_current_search),
            (_("Manage Saved Searches"), "", self._manage_saved_searches),
            *(
                (
                    format_message("Search: {name}", name=truncate_middle(search.name, 60)), "",
                    lambda query=search.query: self._run_search(query),
                )
                for search in self._search_memory().searches
            ),
        ]
