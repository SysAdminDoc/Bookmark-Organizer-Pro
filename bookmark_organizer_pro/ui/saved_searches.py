"""Workspace for naming, ordering and running saved searches."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.saved_searches import (
    SavedSearch,
    SavedSearchStore,
    SearchMemory,
)

from .foundation import FONTS, truncate_middle
from .widget_controls import ModernButton
from .widgets import get_theme
from .workspace_widgets import (
    flow_buttons,
    labelled_entry,
    prepare_workspace,
    workspace_header,
    workspace_table,
    wrap_to_width,
)

MARGIN = 22


class SavedSearchesDialog(tk.Toplevel):
    """Create, run, rename, reorder and delete saved searches."""

    def __init__(
        self,
        parent,
        store: SavedSearchStore,
        *,
        run: Callable[[str], None],
        draft: str = "",
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._run_search = run
        self._memory = SearchMemory()
        self._deleted: tuple[int, SavedSearch] | None = None
        self._width = prepare_workspace(
            self, parent, _("Saved searches"), 860, 600, min_width=620, min_height=480,
        ).width
        self._build()
        self._refresh()
        if draft:
            self.tree.selection_set(())
            self._selection_changed()
            self.query_var.set(draft)
            self.status.configure(text=_("Give this search a name, then choose Save as new."))
            self.name_entry.focus_set()
        else:
            self.tree.focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Saved searches"),
            _("Keep a search under a name and run it again from here, from Saved in the "
              "search box or from the command palette."),
        )
        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the table and never the actions under it.
        body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        self._build_form(footer)
        self._build_recent(footer)
        self.status = tk.Label(
            footer, text="", bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.status.pack(fill=tk.X, pady=(8, 8))
        wrap_to_width(self.status)
        self._build_actions(footer)

        body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self.tree = workspace_table(body, "SavedSearches", (
            ("name", _("Name"), 240, True),
            ("query", _("Search"), 480, True),
        ), selectmode="browse")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selection_changed())
        self.tree.bind("<Return>", lambda _event: self._run())
        self.tree.bind("<Double-1>", lambda _event: self._run())

    def _build_form(self, parent) -> None:
        self.name_var = tk.StringVar(self)
        self.query_var = tk.StringVar(self)
        form = tk.Frame(parent, bg=get_theme().bg_primary)
        form.pack(fill=tk.X)
        self.name_entry = labelled_entry(form, 0, _("Name"), self.name_var)
        self.query_entry = labelled_entry(form, 1, _("Search"), self.query_var)
        for entry in (self.name_entry, self.query_entry):
            entry.bind("<Return>", lambda _event: self._submit())

    def _build_recent(self, parent) -> None:
        theme = get_theme()
        row = tk.Frame(parent, bg=theme.bg_primary)
        row.pack(fill=tk.X, pady=(6, 0))
        self.remember_var = tk.BooleanVar(self, value=True)
        self.remember_check = tk.Checkbutton(
            row, text=_("Remember recent searches on this computer"),
            variable=self.remember_var, command=self._toggle_remember,
            bg=theme.bg_primary, fg=theme.text_primary, selectcolor=theme.bg_tertiary,
            activebackground=theme.bg_primary, activeforeground=theme.text_primary,
            font=FONTS.small(), anchor="w", highlightthickness=1,
            highlightbackground=theme.bg_primary, highlightcolor=theme.border_active,
        )
        self.remember_check.pack(side=tk.LEFT)
        self.clear_button = ModernButton(
            row, text=_("Clear recent searches"), command=self._clear_recent, padx=10, pady=6,
        )
        self.clear_button.pack(side=tk.RIGHT)

    def _build_actions(self, parent) -> None:
        actions = tk.Frame(parent, bg=get_theme().bg_primary)
        actions.pack(fill=tk.X)

        def button(text, command, *, style="default"):
            return ModernButton(actions, text=text, command=command, style=style, padx=10, pady=6)

        self.run_button = button(_("Run"), self._run, style="primary")
        self.add_button = button(_("Save as new"), self._add)
        self.save_button = button(_("Save changes"), self._save_changes)
        self.up_button = button(_("Move up"), lambda: self._move(-1))
        self.down_button = button(_("Move down"), lambda: self._move(1))
        self.delete_button = button(_("Delete"), self._delete, style="danger")
        self.undo_button = button(_("Undo delete"), self._undo_delete)
        self.start_over_button = button(_("Start a new list"), self._start_over)
        self.close_button = button(_("Close"), self.destroy)
        flow_buttons(actions, (
            self.run_button, self.add_button, self.save_button, self.up_button,
            self.down_button, self.delete_button, self.undo_button, self.start_over_button,
            self.close_button,
        ), self._width - 2 * MARGIN)

    # ---- rows and selection ------------------------------------------------
    def _refresh(self, message: str = "", *, select: str = "") -> None:
        try:
            self._memory = self.store.load()
        except OSError as exc:
            log.warning("Could not read saved searches: %s", exc)
            message = format_message("Saved searches could not be read. {error}", error=exc)
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        chosen = 0
        for index, search in enumerate(self._memory.searches):
            if search.name.casefold() == select.casefold():
                chosen = index
            self.tree.insert("", tk.END, iid=str(index), values=(
                truncate_middle(search.name, 60), truncate_middle(search.query, 120),
            ))
        if self._memory.searches:
            self.tree.selection_set((str(chosen),))
            self.tree.focus(str(chosen))
            self.tree.see(str(chosen))
        self.remember_var.set(self._memory.remember_recent)
        self._selection_changed()
        self.status.configure(text=message or self._summary())

    def _summary(self) -> str:
        status = self.store.storage_status
        if status.recovery_required:
            return format_message(
                "Saved searches could not be read, so nothing will be changed. {error}",
                error=status.error,
            )
        if status.state == "recovered":
            return _("The saved searches file was damaged. The version before it was restored.")
        count = len(self._memory.searches)
        if not count:
            return _("No saved searches yet. Fill in a name and a search, then choose Save as new.")
        return format_plural("{count} saved search.", "{count} saved searches.", count, count=count)

    def _selected(self) -> SavedSearch | None:
        selection = self.tree.selection()
        return self._memory.searches[int(selection[0])] if selection else None

    def _selection_changed(self) -> None:
        search = self._selected()
        self.name_var.set(search.name if search else "")
        self.query_var.set(search.query if search else "")
        self._sync_actions()

    def _sync_actions(self) -> None:
        search = self._selected()
        index = self._memory.searches.index(search) if search else -1
        damaged = self.store.storage_status.recovery_required
        for button, ready in (
            (self.run_button, search),
            (self.add_button, not damaged),
            (self.save_button, search),
            (self.up_button, index > 0),
            (self.down_button, search and index < len(self._memory.searches) - 1),
            (self.delete_button, search),
            (self.undo_button, self._deleted),
            (self.start_over_button, self.store.storage_status.state == "corrupt"),
            (self.clear_button, self._memory.recent),
        ):
            button.set_state("normal" if ready else "disabled")

    # ---- actions -----------------------------------------------------------
    def _change(self, change: Callable[[], object], message: str, *, select: str = "") -> bool:
        """Apply one change, or say why it could not be made and keep the form."""
        try:
            change()
        except ValueError as exc:
            # The reason can quote what was typed, so it stays out of the log.
            self.status.configure(text=str(exc))
            return False
        except (OSError, AtomicDocumentError) as exc:
            log.warning("Could not change the saved searches: %s", exc)
            self.status.configure(
                text=format_message("That could not be saved. {error}", error=exc),
            )
            return False
        self._refresh(message, select=select)
        return True

    def _run(self) -> None:
        search = self._selected()
        if search is not None:
            self.destroy()
            self._run_search(search.query)

    def _add(self) -> None:
        name = self.name_var.get().strip()
        self._change(
            lambda: self.store.add(name, self.query_var.get()),
            format_message("Saved {name}.", name=name), select=name,
        )

    def _submit(self) -> None:
        """Enter in the form saves what is being edited, or a new search."""
        if self._selected() is None:
            self._add()
        else:
            self._save_changes()

    def _save_changes(self) -> None:
        search = self._selected()
        if search is not None:
            name = self.name_var.get().strip()
            self._change(
                lambda: self.store.replace(
                    search.name, new_name=name, query=self.query_var.get(),
                ),
                format_message("Saved {name}.", name=name), select=name,
            )

    def _move(self, offset: int) -> None:
        search = self._selected()
        if search is not None:
            self._change(
                lambda: self.store.move(search.name, offset),
                format_message("Moved {name}.", name=search.name), select=search.name,
            )

    def _delete(self) -> None:
        search = self._selected()
        if search is None:
            return

        def delete():
            self._deleted = self.store.delete(search.name)

        self._change(delete, format_message(
            "Deleted {name}. Undo delete brings it back.", name=search.name,
        ))

    def _undo_delete(self) -> None:
        if self._deleted is None:
            return
        position, search = self._deleted

        def restore():
            self.store.add(search.name, search.query, position=position)
            self._deleted = None

        self._change(
            restore, format_message("Restored {name}.", name=search.name), select=search.name,
        )

    def _toggle_remember(self) -> None:
        enabled = bool(self.remember_var.get())
        if not self._change(
            lambda: self.store.set_remember_recent(enabled),
            _("Recent searches will be remembered.") if enabled
            else _("Recent searches are off and the list is empty."),
        ):
            self.remember_var.set(self._memory.remember_recent)

    def _clear_recent(self) -> None:
        self._change(self.store.clear_recent, _("Recent searches cleared."))

    def _start_over(self) -> None:
        kept = self.store.storage_status.quarantine_path
        self._change(self.store.start_over, format_message(
            "Started a new list. The damaged file is kept at {path}", path=kept,
        ))


__all__ = ["SavedSearchesDialog"]
