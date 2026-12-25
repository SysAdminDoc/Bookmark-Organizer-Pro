"""Workspace for building smart collections and showing one in the library."""

from __future__ import annotations

import csv
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence

from bookmark_organizer_pro.i18n import N_, _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.smart_collections import (
    SmartCollection,
    SmartCollectionError,
    SmartCollectionFilter,
    SmartCollectionManager,
    validate_smart_collection_filter,
)

from .foundation import FONTS, truncate_middle
from .widget_controls import ModernButton
from .widgets import get_theme
from .workspace_widgets import (
    flow_buttons,
    labelled_entry,
    prepare_workspace,
    workspace_checkbutton,
    workspace_header,
    workspace_table,
    wrap_to_width,
)
from .tk_interactions import accessible

MARGIN = 22
LIST_FIELDS = (
    ("keywords", N_("Keywords")),
    ("tags", N_("Tags")),
    ("categories", N_("Categories")),
    ("domains", N_("Domains")),
    ("content_types", N_("Content types")),
)
DATE_FIELDS = (("after", N_("Added after")), ("before", N_("Added before")))
SWITCHES = (("read_later_only", N_("Read later only")), ("has_snapshot", N_("Has a saved page")))
READING_STATES = (
    ("", N_("Any")),
    ("unread", N_("Unread")),
    ("in_progress", N_("In progress")),
    ("finished", N_("Finished")),
)
# What to change, by the field the service names. The entry to go to follows it.
PROBLEMS = {
    "name": (N_("Give the collection a name."), "name"),
    "empty": (
        N_("Fill in at least one filter, or the collection would hold your whole library."),
        "keywords",
    ),
    "domains": (N_("Write domains like example.com, without https:// or a path."), "domains"),
    "after": (N_("Write the date in Added after like 2026-01-31."), "after"),
    "before": (N_("Write the date in Added before like 2026-01-31."), "before"),
    "range": (N_("Added after has to be earlier than Added before."), "after"),
    "missing": (N_("That collection was deleted somewhere else."), ""),
}


def split_values(text: str) -> list[str]:
    """Values typed with commas between them. Quotes keep a comma in a value."""
    row = next(csv.reader([" ".join(text.split())], skipinitialspace=True), [])
    return [value.strip() for value in row if value.strip()]


def join_values(values: Sequence[str]) -> str:
    """The text `split_values` turns back into the same values."""
    return ", ".join(
        '"' + value.replace('"', '""') + '"' if "," in value or '"' in value else value
        for value in values
    )


def describe_filters(filters: SmartCollectionFilter) -> str:
    """Every filter a collection uses, on one line."""
    parts = [(label, join_values(getattr(filters, name))) for name, label in LIST_FIELDS]
    parts += [(label, getattr(filters, name)) for name, label in DATE_FIELDS]
    if filters.reader_state:
        parts.append((N_("Reading"), _(dict(READING_STATES)[filters.reader_state])))
    described = [
        format_message("{field}: {value}", field=_(label), value=value)
        for label, value in parts if value
    ]
    described += [_(label) for name, label in SWITCHES if getattr(filters, name)]
    return " · ".join(described) or _("No filters")


class SmartCollectionsDialog(tk.Toplevel):
    """Create, edit, count, delete and apply smart collections."""

    def __init__(
        self,
        parent,
        manager: SmartCollectionManager,
        *,
        get_bookmarks: Callable[[], list[Bookmark]],
        post_to_ui: Callable[[Callable[[], None]], object],
        apply: Callable[[SmartCollection], None],
        on_change: Callable[[], None],
        selected_id: str = "",
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self._get_bookmarks = get_bookmarks
        self._post_to_ui = post_to_ui
        self._apply_collection = apply
        self._on_change = on_change
        self._collections: list[SmartCollection] = []
        self._deleted: tuple[int, SmartCollection] | None = None
        self._draft_count: object = None
        self._width = prepare_workspace(
            # A 520 minimum still fits a 720-pixel laptop screen at 125%.
            self, parent, _("Smart collections"), 1000, 680, min_width=760, min_height=520,
        ).width
        self._build()
        self._refresh(select=selected_id)
        (self.tree if self._collections else self.entries["name"]).focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Smart collections"),
            _("A smart collection fills itself with every bookmark that fits its filters. Put "
              "commas between values. Any value in a field can match, and every field you fill "
              "in has to."),
        )
        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the table and never the actions under it.
        body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        self._build_form(footer)
        self.status = tk.Label(
            footer, text="", bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.status.pack(fill=tk.X, pady=(8, 8))
        wrap_to_width(self.status)
        self._build_actions(footer)

        body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self.tree = workspace_table(body, "SmartCollections", (
            ("name", _("Name"), 220, True),
            ("filters", _("Filters"), 560, True),
            ("matches", _("Bookmarks"), 110, False),
        ), name=_("Smart collections"), selectmode="browse")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selection_changed())
        self.tree.bind("<Return>", lambda _event: self._apply())
        self.tree.bind("<Double-1>", lambda _event: self._apply())

    def _build_form(self, parent) -> None:
        theme = get_theme()
        form = tk.Frame(parent, bg=theme.bg_primary)
        form.pack(fill=tk.X)
        self.values: dict[str, tk.StringVar] = {}
        self.entries: dict[str, ttk.Entry] = {}
        for index, (name, label) in enumerate((("name", N_("Name")), *LIST_FIELDS, *DATE_FIELDS)):
            row, column = divmod(index, 2)
            self.values[name] = tk.StringVar(self)
            entry = labelled_entry(form, row, _(label), self.values[name], column=column)
            entry.bind("<Return>", lambda _event: self._submit())
            self.entries[name] = entry

        options = tk.Frame(parent, bg=theme.bg_primary)
        options.pack(fill=tk.X, pady=(6, 0))
        tk.Label(
            options, text=_("Reading"), bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 10))
        self.reading_var = tk.StringVar(self, value=_(READING_STATES[0][1]))
        self.reading_combo = accessible(ttk.Combobox(
            options, textvariable=self.reading_var, state="readonly",
            values=[_(label) for _state, label in READING_STATES], width=16,
        ), _("Reading"))
        self.reading_combo.pack(side=tk.LEFT, padx=(0, 16))
        self.switches: dict[str, tk.BooleanVar] = {}
        for name, label in SWITCHES:
            self.switches[name] = tk.BooleanVar(self, value=False)
            workspace_checkbutton(
                options, _(label), self.switches[name],
            ).pack(side=tk.LEFT, padx=(0, 16))

    def _build_actions(self, parent) -> None:
        actions = tk.Frame(parent, bg=get_theme().bg_primary)
        actions.pack(fill=tk.X)

        def button(text, command, *, style="default"):
            return ModernButton(actions, text=text, command=command, style=style, padx=10, pady=6)

        self.apply_button = button(_("Show in library"), self._apply, style="primary")
        self.count_button = button(_("Count matches"), self._count_draft)
        self.create_button = button(_("Save as new"), self._create)
        self.save_button = button(_("Save changes"), self._save_changes)
        self.clear_button = button(_("Clear form"), self._clear_form)
        self.delete_button = button(_("Delete"), self._delete, style="danger")
        self.undo_button = button(_("Undo delete"), self._undo_delete)
        self.start_over_button = button(_("Start a new list"), self._start_over)
        self.close_button = button(_("Close"), self.destroy)
        flow_buttons(actions, (
            self.apply_button, self.count_button, self.create_button, self.save_button,
            self.clear_button, self.delete_button, self.undo_button, self.start_over_button,
            self.close_button,
        ), self._width - 2 * MARGIN)

    # ---- rows and selection ------------------------------------------------
    def _refresh(self, message: str = "", *, select: str = "") -> None:
        self._collections = self.manager.list_all()
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        for collection in self._collections:
            self.tree.insert("", tk.END, iid=collection.id, values=(
                truncate_middle(f"{collection.icon} {collection.name}".strip(), 60),
                truncate_middle(describe_filters(collection.filters), 140), "…",
            ))
        if self._collections:
            chosen = select if self.tree.exists(select) and select else self._collections[0].id
            self.tree.selection_set((chosen,))
            self.tree.focus(chosen)
            self.tree.see(chosen)
        self._selection_changed()
        self.status.configure(text=message or self._summary())
        self._count_saved()

    def _summary(self) -> str:
        status = self.manager.storage_status
        if status.recovery_required:
            return format_message(
                "Smart collections could not be read, so nothing will be changed. {error}",
                error=status.error,
            )
        if status.state == "recovered":
            return _("The smart collections file was damaged. The version before it was restored.")
        skipped = len(self.manager.diagnostics)
        if skipped:
            return format_plural(
                "{count} collection has a filter that can't be used. It is kept in the file but "
                "not listed.",
                "{count} collections have filters that can't be used. They are kept in the file "
                "but not listed.",
                skipped, count=skipped,
            )
        count = len(self._collections)
        if not count:
            return _("No smart collections yet. Fill in a name and a filter, then choose Save as "
                     "new.")
        return format_plural(
            "{count} smart collection.", "{count} smart collections.", count, count=count,
        )

    def _selected(self) -> SmartCollection | None:
        selection = self.tree.selection()
        return next((item for item in self._collections if item.id in selection), None)

    def _selection_changed(self) -> None:
        collection = self._selected()
        filters = collection.filters if collection else SmartCollectionFilter()
        self.values["name"].set(collection.name if collection else "")
        for name, _label in LIST_FIELDS:
            self.values[name].set(join_values(getattr(filters, name)))
        for name, _label in DATE_FIELDS:
            self.values[name].set(getattr(filters, name))
        for name, _label in SWITCHES:
            self.switches[name].set(getattr(filters, name))
        self.reading_var.set(_(dict(READING_STATES)[filters.reader_state]))
        self._draft_count = None
        self._sync_actions()

    def _sync_actions(self) -> None:
        collection = self._selected()
        status = self.manager.storage_status
        for button, ready in (
            (self.apply_button, collection),
            (self.create_button, not status.recovery_required),
            (self.save_button, collection),
            (self.delete_button, collection),
            (self.undo_button, self._deleted),
            (self.start_over_button, status.state == "corrupt"),
        ):
            button.set_state("normal" if ready else "disabled")

    def _clear_form(self) -> None:
        self.tree.selection_set(())
        self._selection_changed()
        self.entries["name"].focus_set()

    # ---- the form ----------------------------------------------------------
    def _read_filters(self) -> SmartCollectionFilter:
        """The filters in the form, or a ``SmartCollectionError`` naming the field."""
        states = {_(label): state for state, label in READING_STATES}
        filters = SmartCollectionFilter(
            **{name: split_values(self.values[name].get()) for name, _label in LIST_FIELDS},
            **{name: self.values[name].get().strip() for name, _label in DATE_FIELDS},
            **{name: bool(self.switches[name].get()) for name, _label in SWITCHES},
            reader_state=states[self.reading_var.get()],
        )
        if filters == SmartCollectionFilter():
            raise SmartCollectionError("empty", "at least one filter is required")
        return validate_smart_collection_filter(filters)

    def _explain(self, exc: ValueError) -> None:
        """Say what to correct and put the cursor there. The form keeps its values."""
        message, name = PROBLEMS.get(getattr(exc, "field", ""), ("", ""))
        self.status.configure(text=_(message) if message else str(exc))
        if name:
            self.entries[name].focus_set()

    # ---- counting ----------------------------------------------------------
    def _count(self, collections: Sequence[SmartCollection],
               finish: Callable[[list[int]], None]) -> None:
        """Count on a worker, since a large library takes a moment to go through."""
        def worker():
            try:
                library = self._get_bookmarks()
                counts = [len(collection.evaluate(library)) for collection in collections]
            except Exception as exc:
                log.warning("Could not count smart collection matches: %s", exc, exc_info=True)
                reason = exc
                self._post_to_ui(lambda: self._count_failed(reason))
                return
            self._post_to_ui(lambda: finish(counts) if self._alive() else None)

        threading.Thread(target=worker, name="smart-collection-count", daemon=True).start()

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _count_failed(self, reason: Exception) -> None:
        if self._alive():
            self.status.configure(
                text=format_message("The matches could not be counted. {error}", error=reason),
            )

    def _count_saved(self) -> None:
        counted = self._collections

        def show(counts: list[int]) -> None:
            # The list may have been read again while these were being counted.
            if counted is self._collections:
                for collection, count in zip(counted, counts):
                    self.tree.set(collection.id, "matches", str(count))

        if counted:
            self._count(counted, show)

    def _count_draft(self) -> None:
        """Count what the form would match, without saving it."""
        try:
            draft = SmartCollection(id="", name="", filters=self._read_filters())
        except ValueError as exc:
            self._explain(exc)
            return
        self._draft_count = draft
        self.status.configure(text=_("Counting…"))

        def show(counts: list[int]) -> None:
            if self._draft_count is draft:
                self.status.configure(text=format_plural(
                    "{count} bookmark fits these filters.", "{count} bookmarks fit these filters.",
                    counts[0], count=counts[0],
                ))

        self._count([draft], show)

    # ---- actions -----------------------------------------------------------
    def _change(self, change: Callable[[], str], message: str) -> None:
        """Apply one change and select what it names, or explain why it was refused."""
        try:
            self.manager.reload()
            select = change()
        except ValueError as exc:
            self._explain(exc)
            return
        except (OSError, AtomicDocumentError) as exc:
            log.warning("Could not change smart collections: %s", exc)
            self.status.configure(
                text=format_message("That could not be saved. {error}", error=exc),
            )
            return
        self._refresh(message, select=select)
        self._on_change()

    def _apply(self) -> None:
        collection = self._selected()
        if collection is not None:
            self.destroy()
            self._apply_collection(collection)

    def _submit(self) -> None:
        """Enter in the form saves what is being edited, or a new collection."""
        if self._selected() is None:
            self._create()
        else:
            self._save_changes()

    def _create(self) -> None:
        name = self.values["name"].get().strip()
        self._change(
            lambda: self.manager.create(name, self._read_filters()).id,
            format_message("Saved {name}.", name=name),
        )

    def _save_changes(self) -> None:
        collection = self._selected()
        if collection is None:
            return
        name = self.values["name"].get().strip()

        def save() -> str:
            if self.manager.update(collection.id, name=name, filters=self._read_filters()) is None:
                raise SmartCollectionError("missing", "the collection no longer exists")
            return collection.id

        self._change(save, format_message("Saved {name}.", name=name))

    def _delete(self) -> None:
        collection = self._selected()
        if collection is None:
            return
        position = self._collections.index(collection)

        def delete() -> str:
            if self.manager.delete(collection.id):
                self._deleted = position, collection
            return ""

        self._change(delete, format_message(
            "Deleted {name}. Undo delete brings it back.", name=collection.name,
        ))

    def _undo_delete(self) -> None:
        if self._deleted is None:
            return
        position, collection = self._deleted

        def restore() -> str:
            self.manager.restore(collection, position)
            self._deleted = None
            return collection.id

        self._change(restore, format_message("Restored {name}.", name=collection.name))

    def _start_over(self) -> None:
        kept = self.manager.storage_status.quarantine_path

        def replace() -> str:
            self.manager.start_over()
            return ""

        self._change(replace, format_message(
            "Started a new list. The damaged file is kept at {path}", path=kept,
        ))


__all__ = ["SmartCollectionsDialog", "describe_filters", "join_values", "split_values"]
