"""Workspace for reviewing the highlights that are due, one at a time."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, TypeVar

from bookmark_organizer_pro.i18n import N_, _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.reader_annotations import (
    ReaderAnnotationStore,
    ReaderHighlight,
    review_interval_days,
    review_pace,
)

from .foundation import FONTS, truncate_middle
from .tk_interactions import accessible
from .widget_controls import ModernButton
from .widgets import get_theme
from .workspace_widgets import flow_buttons, prepare_workspace, workspace_header, wrap_to_width

MARGIN = 22
# The 0 to 5 scale `record_review` takes, in the words of someone rereading a note.
GRADES = (
    (1, N_("Forgot it")),
    (3, N_("Barely remembered")),
    (4, N_("Remembered")),
    (5, N_("Know it well")),
)
PACES = (
    ("soon", N_("Soon, about a week")),
    ("later", N_("Later, about two weeks")),
    ("someday", N_("Someday, about four weeks")),
)
SOURCE_WEIGHTS = ((0.5, N_("More often")), (1.0, N_("As usual")), (2.0, N_("Less often")))

T = TypeVar("T")


class HighlightReviewDialog(tk.Toplevel):
    """Show each due highlight, take an answer and plan when it comes back."""

    def __init__(
        self,
        parent,
        *,
        get_bookmarks: Callable[[], Iterable[Bookmark]],
        open_reader: Callable[[ReaderHighlight], None],
        show_bookmark: Callable[[int], None],
        on_change: Callable[[], None],
        open_store: Callable[[], ReaderAnnotationStore] = ReaderAnnotationStore,
    ) -> None:
        super().__init__(parent)
        # Reader View and the command line write the same file, so each answer
        # opens it again instead of saving over what they added.
        self._open_store = open_store
        self._open_reader = open_reader
        self._show_bookmark = show_bookmark
        self._on_change = on_change
        self._titles = {
            bookmark.id: bookmark.title or bookmark.url for bookmark in get_bookmarks()
        }
        self._queue: list[ReaderHighlight] = []
        self._answered: list[ReaderHighlight] = []  # As they were, newest last.
        self._width = prepare_workspace(
            self, parent, _("Review highlights"), 780, 640, min_width=620, min_height=520,
        ).width
        self._build()
        message = ""
        try:
            store = self._open_store()
            self._queue = store.due_for_review(bookmark_ids=self._titles)
            if store.storage_status.recovery_required:
                message = format_message(
                    "Your highlights could not be read, so nothing will be changed. {error}",
                    error=store.storage_status.error,
                )
        except (OSError, AtomicDocumentError) as exc:
            message = self._failure(exc)
        self._show_card(message)
        (self.quote if self._queue else self.close_button).focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Review highlights"),
            _("Read the passage and say how well you remembered it. The better you know it, "
              "the longer it stays away."),
        )
        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the passage and never the actions under it.
        body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        self._build_passage(body)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))

        self.grade_buttons = self._button_row(footer, [
            (_(label), lambda grade=grade: self._answer(grade), "primary" if grade == 4 else "default")
            for grade, label in GRADES
        ])
        self._build_schedule(footer)
        self.status = self._line(footer, FONTS.small(), theme.text_secondary)
        self.status.pack_configure(pady=(8, 8))
        (
            self.skip_button, self.undo_button, self.library_button, self.reader_button,
            self.close_button,
        ) = self._button_row(footer, (
            (_("Skip for now"), self._skip, "default"),
            (_("Undo last answer"), self._undo, "default"),
            (_("Show in library"), self._show_in_library, "default"),
            (_("Open in Reader View"), self._open_in_reader, "default"),
            (_("Close"), self.destroy, "default"),
        ))

    def _line(self, parent, font, color) -> tk.Label:
        label = tk.Label(
            parent, text="", bg=get_theme().bg_primary, fg=color, font=font,
            justify=tk.LEFT, anchor="w",
        )
        label.pack(fill=tk.X)
        wrap_to_width(label)
        return label

    def _button_row(self, parent, buttons) -> list[ModernButton]:
        row = tk.Frame(parent, bg=get_theme().bg_primary)
        row.pack(fill=tk.X)
        made = [
            ModernButton(row, text=text, command=command, style=style, padx=10, pady=6)
            for text, command, style in buttons
        ]
        flow_buttons(row, made, self._width - 2 * MARGIN)
        return made

    def _build_passage(self, parent) -> None:
        theme = get_theme()
        self.source = self._line(parent, FONTS.body(bold=True), theme.text_primary)
        self.progress = self._line(parent, FONTS.small(), theme.text_secondary)
        self.progress.pack_configure(pady=(2, 8))
        frame = tk.Frame(parent, bg=theme.bg_secondary)
        frame.pack(fill=tk.BOTH, expand=True)
        self.quote = accessible(tk.Text(
            frame, wrap=tk.WORD, height=6, takefocus=1, state=tk.DISABLED, relief=tk.FLAT,
            bg=theme.bg_secondary, fg=theme.text_primary, font=FONTS.body(), padx=14, pady=12,
            selectbackground=theme.selection, selectforeground=theme.text_primary,
            highlightthickness=1, highlightbackground=theme.border_muted,
            highlightcolor=theme.border_active,
        ), _("Highlighted passage"))
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.quote.yview)
        self.quote.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.quote.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        for key, lines in (("<Up>", -1), ("<Down>", 1)):
            self.quote.bind(key, lambda _event, lines=lines: self._scroll(lines))

    def _build_schedule(self, parent) -> None:
        theme = get_theme()
        form = tk.Frame(parent, bg=theme.bg_primary)
        form.pack(fill=tk.X, pady=(6, 0))
        self.pace_var = tk.StringVar(self)
        self.weight_var = tk.StringVar(self)
        combos = []
        for row, (label, variable, choices, command) in enumerate((
            (_("Show this highlight again"), self.pace_var, PACES, self._set_pace),
            (_("Show highlights from this bookmark"), self.weight_var, SOURCE_WEIGHTS,
             self._set_weight),
        )):
            tk.Label(
                form, text=label, bg=theme.bg_primary, fg=theme.text_secondary,
                font=FONTS.small(), anchor="w",
            ).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=3)
            combo = accessible(ttk.Combobox(
                form, textvariable=variable, state="readonly", width=30,
                values=[_(text) for _value, text in choices],
            ), label)
            combo.grid(row=row, column=1, sticky="w", pady=3)
            combo.bind("<<ComboboxSelected>>", lambda _event, command=command: command())
            combos.append(combo)
        self.pace_combo, self.weight_combo = combos

    def _scroll(self, lines: int) -> str:
        self.quote.yview_scroll(lines, "units")
        return "break"

    # ---- the highlight on screen -------------------------------------------
    @property
    def current(self) -> ReaderHighlight | None:
        """The highlight on screen, or None when nothing is left."""
        return self._queue[0] if self._queue else None

    def _show_card(self, message: str = "") -> None:
        card = self.current
        self.source.configure(text=truncate_middle(self._titles.get(card.bookmark_id, ""), 120)
                              if card else _("Nothing left to review"))
        self.progress.configure(text=format_plural(
            "{count} highlight to review", "{count} highlights to review",
            len(self._queue), count=len(self._queue),
        ))
        self.quote.configure(state=tk.NORMAL)
        self.quote.delete("1.0", tk.END)
        self.quote.insert("1.0", self._passage(card))
        self.quote.configure(state=tk.DISABLED)
        self._show_schedule()
        for button in (*self.grade_buttons, self.library_button, self.reader_button):
            button.set_state("normal" if card else "disabled")
        self.skip_button.set_state("normal" if len(self._queue) > 1 else "disabled")
        self.undo_button.set_state("normal" if self._answered else "disabled")
        self.status.configure(text=message)
        if card is None:
            self.close_button.focus_set()

    def _passage(self, card: ReaderHighlight | None) -> str:
        if card is None:
            return _(
                "Highlight a passage in Reader View and it shows up here. Passages you have "
                "answered come back when you are about to forget them."
            )
        if card.note:
            return card.text + "\n\n" + format_message("Your note: {note}", note=card.note)
        return card.text

    def _show_schedule(self) -> None:
        card = self.current
        for combo in (self.pace_combo, self.weight_combo):
            combo.configure(state="readonly" if card else "disabled")
        if card is None:
            self.pace_var.set("")
            self.weight_var.set("")
            return
        days = review_interval_days(card)
        preset = dict(PACES).get(review_pace(card))
        self.pace_var.set(_(preset) if preset else format_plural(
            "About every {count} day", "About every {count} days", days, count=days,
        ))
        # An imported weight can sit between these, so show the side it is on.
        side = (card.sr_weight > 1) - (card.sr_weight < 1)
        self.weight_var.set(_(SOURCE_WEIGHTS[side + 1][1]))

    # ---- actions -----------------------------------------------------------
    @staticmethod
    def _failure(exc: Exception) -> str:
        log.warning("Could not use the highlights file: %s", exc)
        return format_message("Your highlights could not be changed. {error}", error=exc)

    def _change(self, change: Callable[[ReaderAnnotationStore], T]) -> T | None:
        """Run one change against the file as it is now, or say why it failed."""
        try:
            return change(self._open_store())
        except (OSError, AtomicDocumentError) as exc:
            self.status.configure(text=self._failure(exc))
            return None

    def _apply(self, change: Callable[[ReaderAnnotationStore], bool]) -> ReaderHighlight | None:
        """Change the highlight on screen and return it as saved."""
        card = self.current
        if card is None:
            return None
        done = self._change(lambda store: (change(store), store.get(card.id)))
        if done is None:
            return None
        if done[1] is None:
            self._queue.pop(0)
            self._show_card(_("That highlight was deleted somewhere else."))
        else:
            self._on_change()
        return done[1]

    def _answer(self, grade: int) -> None:
        card = self.current
        saved = self._apply(lambda store: store.record_review(card.id, grade))
        if saved is None:
            return
        self._answered.append(card)
        self._queue.pop(0)
        days = review_interval_days(saved)
        self._show_card(format_plural(
            "Saved. That one comes back in about {count} day.",
            "Saved. That one comes back in about {count} days.", days, count=days,
        ))

    def _undo(self) -> None:
        if not self._answered:
            return
        before = self._answered[-1]
        done = self._change(lambda store: (store.undo_review(before), store.get(before.id)))
        if done is None:
            return
        self._answered.pop()
        if done[1] is None:
            self._show_card(_("That highlight was deleted somewhere else."))
            return
        self._queue.insert(0, done[1])
        self._on_change()
        self._show_card(_("Undone. Here it is again."))

    def _skip(self) -> None:
        if len(self._queue) > 1:
            self._queue.append(self._queue.pop(0))
            self._show_card(_("Skipped. It is still due, so it comes round again at the end."))

    @staticmethod
    def _chosen(choices, variable) -> tuple:
        """The (value, label) pair behind the text a list shows."""
        return next(pair for pair in choices if _(pair[1]) == variable.get())

    def _set_pace(self) -> None:
        pace, _label = self._chosen(PACES, self.pace_var)
        card = self.current
        saved = self._apply(lambda store: store.set_review_pace(card.id, pace))
        if saved is not None:
            self._queue[0] = saved
            days = review_interval_days(saved)
            self.status.configure(text=format_plural(
                "This highlight now comes back about every {count} day.",
                "This highlight now comes back about every {count} days.", days, count=days,
            ))
        self._show_schedule()

    def _set_weight(self) -> None:
        weight, label = self._chosen(SOURCE_WEIGHTS, self.weight_var)
        card = self.current
        saved = self._apply(lambda store: store.set_source_weight(card.id, weight))
        if saved is not None:
            for queued in self._queue:
                if queued.bookmark_id == saved.bookmark_id:
                    queued.sr_weight = saved.sr_weight
            self._queue[0] = saved
            self.status.configure(text=format_message(
                "Every highlight from this bookmark is now shown: {choice}", choice=_(label),
            ))
        self._show_schedule()

    def _show_in_library(self) -> None:
        if self.current is not None:
            self._show_bookmark(self.current.bookmark_id)

    def _open_in_reader(self) -> None:
        if self.current is not None:
            self._open_reader(self.current)


__all__ = ["HighlightReviewDialog"]
