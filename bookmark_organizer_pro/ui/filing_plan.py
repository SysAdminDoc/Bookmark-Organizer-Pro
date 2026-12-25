"""Workspace for reviewing a fresh import as one filing plan."""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable, Iterable, Optional, Sequence

from bookmark_organizer_pro.commands import (
    Command,
    CommandStack,
    DeleteBookmarksCommand,
    FieldChangesCommand,
)
from bookmark_organizer_pro.i18n import N_, _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.rule_suggestions import (
    PLAN_FROM_ASSISTANT,
    PlanItem,
    plan_changes,
    with_assistant_proposals,
)

from .foundation import FONTS, truncate_middle
from .widget_controls import ModernButton
from .widgets import get_theme
from .workspace_widgets import (
    flow_buttons,
    prepare_workspace,
    workspace_header,
    workspace_table,
    wrap_to_width,
)

MARGIN = 22
FILED = "filed"
KEPT = "kept"
READ_LATER = "read_later"
TRASHED = "trashed"
DECISIONS = {
    FILED: N_("Filed"),
    KEPT: N_("Kept"),
    READ_LATER: N_("Read later"),
    TRASHED: N_("In Trash"),
}


def proposal_text(item: PlanItem) -> str:
    """What the plan would do with one bookmark, in words."""
    changes = item.changes()
    if not changes:
        return _("Leave as it is")
    parts = []
    if "category" in changes:
        parts.append(changes["category"])
    added = [tag for tag in changes.get("tags", ()) if tag not in item.current_tags]
    if added:
        parts.append(format_message("tags: {tags}", tags=", ".join(added)))
    elif "tags" in changes:
        parts.append(format_message("tags: {tags}", tags=", ".join(changes["tags"]) or _("none")))
    return "; ".join(parts)


def reason_text(item: PlanItem) -> str:
    """Why the plan proposes what it does for one bookmark."""
    reasons = []
    if item.rule_names:
        reasons.append(format_message("Your rule {names}", names=", ".join(item.rule_names)))
    if item.domain:
        reasons.append(format_message(
            "{support} of your {total} bookmarks from {domain} are filed there",
            support=item.support, total=item.total, domain=item.domain,
        ))
    if item.source == PLAN_FROM_ASSISTANT:
        reasons.append(format_message(
            "The assistant, {percent}% sure", percent=round(item.confidence * 100),
        ))
    return "; ".join(reasons)


class FilingPlanDialog(tk.Toplevel):
    """One plan for everything an import added: approve all, some or none, or go one at a time."""

    def __init__(
        self,
        parent,
        bookmark_manager,
        items: Sequence[PlanItem],
        *,
        command_stack: CommandStack,
        post_to_ui: Callable[[Callable[[], None]], None],
        on_change: Callable[[], None],
        notify: Callable[..., None] = lambda *_args, **_kwargs: None,
        ask_assistant: Optional[Callable[[list[Bookmark]], Iterable[dict]]] = None,
        min_confidence: float = 0.0,
        ensure_category: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.bookmark_manager = bookmark_manager
        self.items: list[PlanItem] = list(items)
        self._command_stack = command_stack
        self._post_to_ui = post_to_ui
        self._on_change = on_change
        self._notify = notify
        self._ask_assistant = ask_assistant
        self._min_confidence = float(min_confidence or 0.0)
        self._ensure_category = ensure_category
        self.decisions: dict[int, str] = {}
        self._commands: list[tuple[Command, list[int]]] = []
        self._busy = False
        self._closed = threading.Event()
        self._current: Optional[PlanItem] = None

        self._width = prepare_workspace(
            self, parent, _("Filing plan"), 1040, 680, min_width=720, min_height=500,
        ).width
        self._build()
        self._refresh()
        self.tree.focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Filing plan"),
            _("Everything this import added, with the category and tags your rules suggest. "
              "Nothing changes until you approve it, and Undo plan puts it all back."),
        )
        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the table and never the actions under it.
        self.body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        self.status = tk.Label(
            footer, text="", bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.status.pack(fill=tk.X, pady=(0, 8))
        wrap_to_width(self.status)
        self._build_plan_actions(footer)

        self.body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self.tree = workspace_table(self.body, "FilingPlan", (
            ("title", _("Title"), 240, True),
            ("now", _("Now in"), 150, False),
            ("proposed", _("Proposed"), 230, True),
            ("why", _("Why"), 240, True),
            ("decision", _("Decision"), 110, False),
        ), name=_("Filing plan"))
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._sync_actions())
        self._build_card()

    def _button(self, parent, text, command, *, style="default", tooltip=None) -> ModernButton:
        return ModernButton(
            parent, text=text, command=command, style=style, tooltip=tooltip, padx=10, pady=6,
        )

    def _build_plan_actions(self, parent) -> None:
        self.plan_actions = tk.Frame(parent, bg=get_theme().bg_primary)
        self.plan_actions.pack(fill=tk.X)
        self.approve_all_button = self._button(
            self.plan_actions, _("Approve all"), self._approve_all, style="primary",
        )
        self.approve_button = self._button(
            self.plan_actions, _("Approve selected"), self._approve_selected,
        )
        buttons = [self.approve_all_button, self.approve_button]
        self.assistant_button = None
        if self._ask_assistant is not None:
            self.assistant_button = self._button(
                self.plan_actions, _("Ask the assistant"), self._ask_for_the_rest,
                tooltip=_("Sends the titles and addresses of the bookmarks no rule placed "
                          "to your assistant for a suggestion"),
            )
            buttons.append(self.assistant_button)
        self.one_at_a_time_button = self._button(
            self.plan_actions, _("One at a time"), self._start_one_at_a_time,
            tooltip=_("Keep, queue for later or trash each bookmark nothing was decided for"),
        )
        self.undo_button = self._button(self.plan_actions, _("Undo plan"), self._undo_plan)
        self.close_button = self._button(self.plan_actions, _("Close"), self.destroy)
        buttons += [self.one_at_a_time_button, self.undo_button, self.close_button]
        flow_buttons(self.plan_actions, buttons, self._width - 2 * MARGIN)

    def _build_card(self) -> None:
        theme = get_theme()
        self.card = tk.Frame(self, bg=theme.bg_secondary, highlightthickness=1,
                             highlightbackground=theme.border_muted)
        self.card_title = tk.Label(
            self.card, text="", bg=theme.bg_secondary, fg=theme.text_primary,
            font=FONTS.subtitle(bold=True), justify=tk.LEFT, anchor="w",
        )
        self.card_title.pack(fill=tk.X, padx=18, pady=(18, 4))
        wrap_to_width(self.card_title)
        self.card_url = tk.Label(
            self.card, text="", bg=theme.bg_secondary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.card_url.pack(fill=tk.X, padx=18)
        wrap_to_width(self.card_url)
        self.card_detail = tk.Label(
            self.card, text="", bg=theme.bg_secondary, fg=theme.text_secondary,
            font=FONTS.body(), justify=tk.LEFT, anchor="w",
        )
        self.card_detail.pack(fill=tk.X, padx=18, pady=(10, 12))
        wrap_to_width(self.card_detail)
        actions = tk.Frame(self.card, bg=theme.bg_secondary)
        actions.pack(fill=tk.X, padx=18, pady=(0, 18))
        self.keep_button = self._button(actions, _("Keep"), self._keep, style="primary")
        self.read_later_button = self._button(actions, _("Read later"), self._read_later)
        self.trash_button = self._button(actions, _("Move to Trash"), self._trash, style="danger")
        self.back_button = self._button(actions, _("Back to the plan"), self._back_to_plan)
        flow_buttons(actions, (
            self.keep_button, self.read_later_button, self.trash_button, self.back_button,
        ), self._width - 2 * MARGIN - 36)

    def destroy(self) -> None:
        self._closed.set()
        super().destroy()

    # ---- rows --------------------------------------------------------------
    def _refresh(self, message: str = "") -> None:
        previous = list(self.tree.selection())
        for row in list(self.tree.get_children("")):
            self.tree.delete(row)
        for item in self.items:
            decision = self.decisions.get(item.bookmark_id, "")
            self.tree.insert("", tk.END, iid=str(item.bookmark_id), values=(
                truncate_middle(item.title, 60), truncate_middle(item.current_category, 40),
                truncate_middle(proposal_text(item), 70), truncate_middle(reason_text(item), 70),
                _(DECISIONS[decision]) if decision else "",
            ))
        kept = [row for row in previous if self.tree.exists(row)]
        if kept:
            self.tree.selection_set(kept)
        self.status.configure(text=message or self._summary())
        self._sync_actions()

    def _summary(self) -> str:
        if not self.items:
            return _("This import added nothing that's still in the library.")
        proposed = sum(1 for item in self._open_items() if item.changes())
        return format_plural(
            "{count} bookmark in this plan, {proposed} with a change proposed.",
            "{count} bookmarks in this plan, {proposed} with a change proposed.",
            len(self.items), count=len(self.items), proposed=proposed,
        )

    def _open_items(self) -> list[PlanItem]:
        return [item for item in self.items if item.bookmark_id not in self.decisions]

    def _selected_ids(self) -> list[int]:
        return [int(row) for row in self.tree.selection()]

    def _sync_actions(self) -> None:
        def enable(button, condition) -> None:
            if button is not None:
                button.set_state("normal" if condition and not self._busy else "disabled")

        open_items = self._open_items()
        selected = set(self._selected_ids())
        enable(self.approve_all_button, any(item.changes() for item in open_items))
        enable(self.approve_button, any(
            item.changes() for item in open_items if item.bookmark_id in selected
        ))
        enable(self.assistant_button, any(not item.changes() for item in open_items))
        enable(self.one_at_a_time_button, bool(open_items))
        enable(self.undo_button, bool(self._commands))

    # ---- approving the plan ------------------------------------------------
    def _approve_all(self) -> None:
        self._approve([item.bookmark_id for item in self._open_items()])

    def _approve_selected(self) -> None:
        self._approve(self._selected_ids())

    def _approve(self, bookmark_ids: list[int]) -> None:
        if self._busy:
            return
        open_ids = {item.bookmark_id for item in self._open_items()}
        changes = plan_changes(self.items, [bid for bid in bookmark_ids if bid in open_ids])
        if not changes:
            self._refresh(_("Nothing chosen has a change proposed."))
            return
        if self._ensure_category is not None:
            for category in {fields["category"] for fields in changes.values() if "category" in fields}:
                self._ensure_category(category)
        command = FieldChangesCommand(self.bookmark_manager, changes, label=format_plural(
            "File {count} imported bookmark", "File {count} imported bookmarks",
            len(changes), count=len(changes),
        ))
        if self._run(command, list(changes), FILED):
            self._refresh(format_plural(
                "Filed {count} bookmark. Undo plan puts it back.",
                "Filed {count} bookmarks. Undo plan puts them back.",
                len(changes), count=len(changes),
            ))

    def _run(self, command: Command, bookmark_ids: list[int], decision: str) -> bool:
        """Execute an undoable step of the plan and record what it decided."""
        try:
            self._command_stack.execute(command)
        except Exception as exc:
            log.warning("Filing plan change failed", exc_info=True)
            message = format_message("That change wasn't saved. {error}", error=exc)
            self._refresh(message)
            self._notify(message, "error")
            return False
        self._commands.append((command, bookmark_ids))
        for bookmark_id in bookmark_ids:
            self.decisions[bookmark_id] = decision
        self._on_change()
        return True

    def _undo_plan(self) -> None:
        if self._busy or not self._commands:
            return
        while self._commands:
            command, bookmark_ids = self._commands[-1]
            if self._command_stack.last_command is not command:
                self._commands.clear()
                self._refresh(_("Something else changed since. Use Undo in the Edit menu instead."))
                self._on_change()
                return
            try:
                self._command_stack.undo()
            except Exception as exc:
                log.warning("Filing plan undo failed", exc_info=True)
                message = format_message("Undo failed. {error}", error=exc)
                self._refresh(message)
                self._notify(message, "error")
                return
            self._commands.pop()
            for bookmark_id in bookmark_ids:
                self.decisions.pop(bookmark_id, None)
        self._on_change()
        self._back_to_plan()
        self._refresh(_("The whole plan was undone."))

    # ---- the assistant -----------------------------------------------------
    def _ask_for_the_rest(self) -> None:
        if self._busy or self._ask_assistant is None:
            return
        bookmarks = [
            bookmark for bookmark in (
                self.bookmark_manager.get_bookmark(item.bookmark_id)
                for item in self._open_items() if not item.changes()
            ) if bookmark is not None
        ]
        if not bookmarks:
            return
        self._busy = True
        self._refresh(format_plural(
            "Asking the assistant about {count} bookmark…",
            "Asking the assistant about {count} bookmarks…",
            len(bookmarks), count=len(bookmarks),
        ))
        ask = self._ask_assistant

        def work() -> None:
            try:
                answers = list(ask(bookmarks) or ())
            except Exception as exc:
                log.warning("The assistant could not suggest a filing plan", exc_info=True)
                self._post_to_ui(lambda error=exc: self._assistant_done(None, error))
                return
            self._post_to_ui(lambda: self._assistant_done(answers, None))

        threading.Thread(target=work, name="FilingPlanAssistant", daemon=True).start()

    def _assistant_done(self, answers: Optional[list[dict]], error: Optional[Exception]) -> None:
        if self._closed.is_set():
            return
        self._busy = False
        if error is not None:
            message = format_message("The assistant didn't answer. {error}", error=error)
            self._refresh(message)
            self._notify(message, "error")
            return
        before = sum(1 for item in self.items if item.changes())
        self.items = with_assistant_proposals(
            self.items, answers or (), min_confidence=self._min_confidence,
        )
        added = sum(1 for item in self.items if item.changes()) - before
        self._refresh(format_plural(
            "The assistant suggested a place for {count} more bookmark.",
            "The assistant suggested a place for {count} more bookmarks.",
            added, count=added,
        ))

    # ---- one at a time -----------------------------------------------------
    def _start_one_at_a_time(self) -> None:
        if self._busy or not self._open_items():
            return
        self.body.pack_forget()
        self.plan_actions.pack_forget()
        self.card.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self._show_next()

    def _show_next(self) -> None:
        remaining = self._open_items()
        if not remaining:
            self._back_to_plan()
            self._refresh(_("Every bookmark in this import has been decided."))
            return
        self._current = remaining[0]
        self.card_title.configure(text=self._current.title)
        self.card_url.configure(text=self._current.url)
        detail = format_message(
            "Now in {category}. The plan says: {proposal}.",
            category=self._current.current_category or _("no category"),
            proposal=proposal_text(self._current),
        )
        self.card_detail.configure(text=detail)
        self.status.configure(text=format_plural(
            "{count} bookmark left to decide.", "{count} bookmarks left to decide.",
            len(remaining), count=len(remaining),
        ))
        self.keep_button.focus_set()

    def _back_to_plan(self) -> None:
        if self._current is None:
            return
        self._current = None
        self.card.pack_forget()
        self.plan_actions.pack(fill=tk.X)
        self.body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self._refresh()

    def _keep(self) -> None:
        if self._current is None:
            return
        self.decisions[self._current.bookmark_id] = KEPT
        self._show_next()

    def _read_later(self) -> None:
        if self._current is None:
            return
        queued = sum(1 for bookmark in self.bookmark_manager.get_all_bookmarks() if bookmark.read_later)
        command = FieldChangesCommand(
            self.bookmark_manager,
            {self._current.bookmark_id: {"read_later": True, "read_later_position": queued}},
            label=_("Add to Read Later"),
        )
        if self._run(command, [self._current.bookmark_id], READ_LATER):
            self._show_next()

    def _trash(self) -> None:
        if self._current is None:
            return
        command = DeleteBookmarksCommand(self.bookmark_manager, [self._current.bookmark_id])
        if self._run(command, [self._current.bookmark_id], TRASHED):
            self._show_next()


__all__ = ["FilingPlanDialog", "proposal_text", "reason_text"]
