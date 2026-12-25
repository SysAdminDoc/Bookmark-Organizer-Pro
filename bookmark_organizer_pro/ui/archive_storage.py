"""Workspace that shows what saved page copies use, and frees it on request."""

from __future__ import annotations

import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Callable

from bookmark_organizer_pro.i18n import N_, _, format_date, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.archive_storage import (
    ArchiveReport,
    CleanupPreview,
    CleanupResult,
    measure_archive,
    preview_cleanup,
    recapture_without_media,
    remove_saved_copies,
    restore_archive_package,
)

from .foundation import FONTS, format_size, truncate_middle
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
FAMILIES = {"page": N_("Web page"), "pdf": N_("PDF"), "image": N_("Image")}


class ArchiveStorageDialog(tk.Toplevel):
    """List saved copies by size, preview a cleanup, run it and undo it."""

    def __init__(
        self,
        parent,
        manager,
        *,
        package_dir: Path,
        save_package_dir: Callable[[Path], None],
        post_to_ui: Callable[[Callable[[], None]], object],
        on_change: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self._package_dir = Path(package_dir)
        self._save_package_dir = save_package_dir
        self._post_to_ui = post_to_ui
        self._on_change = on_change
        self._busy = False
        self._open = True
        self._check = 0
        self._removal = self._recapture = CleanupPreview()
        self._last_package = ""
        self._width = prepare_workspace(
            # A 520 minimum still fits a 720-pixel laptop screen at 125%.
            self, parent, _("Archive storage"), 1000, 700, min_width=760, min_height=520,
        ).width
        self._build()
        self.bind("<Destroy>", self._closed, add="+")
        self.tree.focus_set()
        self._measure()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Archive storage"),
            _("See what your saved page copies use and free some of it. A cleanup first puts "
              "the exact files in a recovery package and checks it. If that fails, nothing is "
              "changed."),
        )
        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the table and never the actions under it.
        body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))

        self.totals = self._line(body, FONTS.body(bold=True), theme.text_primary)
        self.breakdown = self._line(body, FONTS.small(), theme.text_secondary)
        self.breakdown.pack_configure(pady=(2, 8))
        self.tree = workspace_table(body, "ArchiveStorage", (
            ("title", _("Bookmark"), 340, True),
            ("size", _("Uses"), 90, False),
            ("versions", _("Versions"), 80, False),
            ("family", _("Type"), 100, False),
            ("backend", _("Saved with"), 120, False),
            ("captured", _("Saved on"), 150, False),
        ), name=_("Saved copies"))
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selection_changed())

        self.preview = self._line(footer, FONTS.body(), theme.text_primary)
        self.folder = self._line(footer, FONTS.small(), theme.text_secondary)
        self.status = self._line(footer, FONTS.small(), theme.text_secondary)
        self.status.pack_configure(pady=(4, 8))
        actions = tk.Frame(footer, bg=theme.bg_primary)
        actions.pack(fill=tk.X)

        def button(text, command, style="default"):
            return ModernButton(actions, text=text, command=command, style=style, padx=10, pady=6)

        self.recapture_button = button(_("Recapture without media"), self._recapture_selected)
        self.remove_button = button(_("Remove saved copies"), self._remove_selected, "danger")
        self.undo_button = button(_("Undo last cleanup"), self._undo)
        self.all_button = button(_("Select all"), self._select_all)
        self.restore_button = button(_("Restore from a package"), self._choose_package)
        self.folder_button = button(_("Change package folder"), self._choose_folder)
        self.close_button = button(_("Close"), self.destroy)
        flow_buttons(actions, (
            self.recapture_button, self.remove_button, self.undo_button, self.all_button,
            self.restore_button, self.folder_button, self.close_button,
        ), self._width - 2 * MARGIN)
        self._show_folder()

    def _line(self, parent, font, color) -> tk.Label:
        label = tk.Label(
            parent, text="", bg=get_theme().bg_primary, fg=color, font=font,
            justify=tk.LEFT, anchor="w",
        )
        label.pack(fill=tk.X)
        wrap_to_width(label)
        return label

    def _show_folder(self) -> None:
        self.folder.configure(text=format_message(
            "Recovery packages go to {folder}. They use space too, so move or delete them "
            "once you are sure.", folder=self._package_dir,
        ))

    def _closed(self, event) -> None:
        if event.widget is self:
            self._open = False

    # ---- work off the UI thread --------------------------------------------
    def _run(self, message: str, work: Callable[[], object], finish: Callable) -> None:
        """Do the slow part on a worker, one at a time, and show how it ended."""
        self._busy = True
        self.status.configure(text=message)
        self._sync_actions()

        def deliver(finish: Callable, value: object) -> None:
            self._busy = False
            # The library changed even when this window was closed part way.
            if isinstance(value, CleanupResult) and value.bookmark_ids:
                self._on_change()
            if self._open:
                finish(value)
                self._sync_actions()

        def worker() -> None:
            try:
                value = work()
            except Exception as exc:
                log.warning("Archive storage could not finish: %s", exc, exc_info=True)
                problem = exc
                self._post_to_ui(lambda: deliver(self._failed, problem))
                return
            self._post_to_ui(lambda: deliver(finish, value))

        threading.Thread(target=worker, name="archive-storage", daemon=True).start()

    def _failed(self, exc: Exception) -> None:
        self.status.configure(text=format_message("Nothing was changed. {error}", error=exc))

    def _sync_actions(self) -> None:
        for button, ready in (
            (self.recapture_button, self._recapture.bookmark_ids),
            (self.remove_button, self._removal.bookmark_ids),
            (self.undo_button, self._last_package),
            (self.all_button, self.tree.get_children("")),
            (self.restore_button, True),
            (self.folder_button, True),
        ):
            button.set_state("normal" if ready and not self._busy else "disabled")

    # ---- the report --------------------------------------------------------
    def _measure(self, message: str = "") -> None:
        self._run(
            message or _("Checking saved copies..."),
            lambda: measure_archive(self.manager),
            lambda report: self._show_report(report, message),
        )

    def _show_report(self, report: ArchiveReport, message: str = "") -> None:
        self.tree.delete(*self.tree.get_children(""))
        for item in report.captures:
            self.tree.insert("", tk.END, iid=str(item.bookmark_id), values=(
                truncate_middle(item.title, 80), format_size(item.total_bytes),
                item.version_count, _(FAMILIES[item.family]), item.backend,
                format_date(
                    datetime.fromisoformat(item.captured_at.replace("Z", "+00:00")).astimezone()
                ),
            ))
        count = len(report.captures)
        self.totals.configure(text=format_plural(
            "{count} saved copy uses {total}. The median is {median} and 95% are at most {p95}.",
            "{count} saved copies use {total}. The median is {median} and 95% are at most {p95}.",
            count, count=count, total=format_size(report.total_bytes),
            median=format_size(report.median_bytes), p95=format_size(report.p95_bytes),
        ) if count else _("No saved copies yet."))
        lines = [
            format_message("By type: {groups}", groups=self._groups(
                (_(FAMILIES[family]), copies, size)
                for family, copies, size in report.grouped("family")
            )),
            format_message("Saved with: {groups}", groups=self._groups(report.grouped("backend"))),
        ] if count else []
        if report.unverified:
            lines.append(format_plural(
                "{count} copy didn't pass its check and isn't counted.",
                "{count} copies didn't pass their check and aren't counted.",
                report.unverified, count=report.unverified,
            ))
        if report.other_bytes:
            lines.append(format_message(
                "Other files in the archive folder use {size}. Most belong to bookmarks in Trash.",
                size=format_size(report.other_bytes),
            ))
        self.breakdown.configure(text="\n".join(lines))
        self.status.configure(text=message)
        self._selection_changed()

    @staticmethod
    def _groups(groups) -> str:
        return ", ".join(
            f"{name} {copies} ({format_size(size)})" for name, copies, size in groups
        )

    # ---- the preview -------------------------------------------------------
    def _selected(self) -> list[int]:
        return [int(item) for item in self.tree.selection()]

    def _select_all(self) -> None:
        self.tree.selection_set(self.tree.get_children(""))
        self._selection_changed()

    def _selection_changed(self) -> None:
        """Work out what each cleanup would free before either one can run."""
        self._check += 1
        check = self._check
        chosen = self._selected()
        self._removal = self._recapture = CleanupPreview()
        self._sync_actions()
        if not chosen:
            self.preview.configure(text=_("Select copies to see what a cleanup would free."))
            return
        self.preview.configure(text=_("Working out what a cleanup would free..."))

        def show(previews=None, problem="") -> None:
            if check != self._check or not self._open:
                return
            if previews is None:
                self.preview.configure(text=format_message(
                    "These copies can't be cleaned up. {error}", error=problem,
                ))
                return
            self._removal, self._recapture = previews
            self.preview.configure(text=self._describe())
            self._sync_actions()

        def worker() -> None:
            try:
                previews = preview_cleanup(self.manager, chosen)
            except (OSError, ValueError) as exc:
                log.warning("Could not preview an archive cleanup: %s", exc)
                problem = str(exc)
                self._post_to_ui(lambda: show(problem=problem))
                return
            self._post_to_ui(lambda: show(previews))

        threading.Thread(target=worker, name="archive-preview", daemon=True).start()

    def _describe(self) -> str:
        count = len(self._removal.bookmark_ids)
        lines = [format_plural(
            "Removing {count} saved copy frees {size}. The bookmark, its text and its transcript "
            "stay.",
            "Removing {count} saved copies frees {size}. The bookmarks, their text and their "
            "transcripts stay.",
            count, count=count, size=format_size(self._removal.freed_bytes),
        )]
        count = len(self._recapture.bookmark_ids)
        lines.append(format_plural(
            "Fetching {count} page again without pictures, sound, video or fonts frees about "
            "{size}. Its older versions go too.",
            "Fetching {count} pages again without pictures, sound, video or fonts frees about "
            "{size}. Their older versions go too.",
            count, count=count, size=format_size(self._recapture.freed_bytes),
        ) if count else _("Recapturing without media would free nothing here."))
        lines.append(format_message(
            "The recovery package needs up to {size}.",
            size=format_size(self._removal.package_bytes),
        ))
        left_out = len(self._selected()) - len(self._removal.bookmark_ids)
        if left_out:
            lines.append(format_plural(
                "{count} selected copy stays. Another bookmark uses it, or it has a file outside "
                "the library folder.",
                "{count} selected copies stay. Another bookmark uses them, or they have files "
                "outside the library folder.",
                left_out, count=left_out,
            ))
        return "\n".join(lines)

    # ---- cleanups ----------------------------------------------------------
    def _remove_selected(self) -> None:
        chosen, folder = self._removal.bookmark_ids, self._package_dir
        self._run(
            _("Making and checking the recovery package..."),
            lambda: remove_saved_copies(self.manager, chosen, folder),
            lambda result: self._cleaned(result, format_plural(
                "Removed {count} saved copy and freed {size}.",
                "Removed {count} saved copies and freed {size}.",
                len(result.bookmark_ids), count=len(result.bookmark_ids),
                size=format_size(result.freed_bytes),
            )),
        )

    def _recapture_selected(self) -> None:
        chosen, folder = self._recapture.bookmark_ids, self._package_dir

        def keep_going(done: int) -> bool:
            text = format_message(
                "Fetching page {number} of {total}. Close this window to stop after it.",
                number=done + 1, total=len(chosen),
            )
            self._post_to_ui(lambda: self.status.configure(text=text) if self._open else None)
            return self._open

        self._run(
            _("Making and checking the recovery package..."),
            lambda: recapture_without_media(
                self.manager, chosen, folder, keep_going=keep_going,
            ),
            lambda result: self._cleaned(result, format_plural(
                "Saved {count} page again without media and freed {size}.",
                "Saved {count} pages again without media and freed {size}.",
                len(result.bookmark_ids), count=len(result.bookmark_ids),
                size=format_size(result.freed_bytes),
            )),
        )

    def _cleaned(self, result: CleanupResult, message: str) -> None:
        if not result.bookmark_ids:
            self._finished(result, _("No saved copy was changed."))
            return
        self._last_package = result.package
        self._finished(result, message + " " + format_message(
            "Recovery package: {path}", path=result.package,
        ))

    def _finished(self, result: CleanupResult, message: str) -> None:
        if result.errors:
            message = format_plural(
                "{message}\n{count} problem: {details}", "{message}\n{count} problems: {details}",
                len(result.errors), count=len(result.errors), message=message,
                details="; ".join(result.errors[:3]),
            )
        self._measure(message)

    # ---- the way back ------------------------------------------------------
    def _undo(self) -> None:
        self._restore(self._last_package)

    def _choose_package(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self, title=_("Restore from a package"), initialdir=str(self._package_dir),
            filetypes=[(_("Recovery package"), "*.zip")],
        )
        if chosen:
            self._restore(chosen)

    def _restore(self, package: str) -> None:
        def finish(result: CleanupResult) -> None:
            if package == self._last_package:
                self._last_package = ""
            self._finished(result, format_plural(
                "Put {count} saved copy back.", "Put {count} saved copies back.",
                len(result.bookmark_ids), count=len(result.bookmark_ids),
            ))

        self._run(
            _("Checking the package and putting its files back..."),
            lambda: restore_archive_package(self.manager, package), finish,
        )

    def _choose_folder(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self, title=_("Change package folder"), initialdir=str(self._package_dir),
        )
        if not chosen:
            return
        try:
            self._save_package_dir(Path(chosen))
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("Could not save the package folder: %s", exc)
            self.status.configure(text=format_message(
                "The folder could not be saved. {error}", error=exc,
            ))
            return
        self._package_dir = Path(chosen)
        self._show_folder()
        self.status.configure(text=_("New recovery packages go to that folder."))


__all__ = ["ArchiveStorageDialog"]
