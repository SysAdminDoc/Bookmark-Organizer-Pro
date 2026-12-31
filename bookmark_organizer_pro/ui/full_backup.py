"""Restore everything from a full backup, with the dry run shown first.

The backup is the recovery bundle that ``bop recovery-bundle`` writes, so one
made on the command line restores here and the other way round.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from typing import Any, Callable, Optional

from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log

from .components import ScrollableFrame
from .foundation import FONTS, format_size
from .widget_controls import ModernButton
from .widget_runtime import apply_window_chrome, get_theme
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import wrap_to_width

#: How many planned file changes are listed before the rest are counted.
MAX_LISTED_ACTIONS = 60


def _action_text(action: Any) -> str:
    """One planned change, in the reader's language."""
    kind = str(getattr(action, "kind", ""))
    path = str(getattr(action, "path", ""))
    if kind == "create":
        return format_message("Add {path}", path=path)
    if kind == "update":
        return format_message("Replace {path}", path=path)
    if kind == "delete":
        return format_message("Remove {path}, which the backup doesn't have", path=path)
    if kind == "backend-switch":
        return format_message("Switch the library to {path}", path=path)
    return f"{kind} {path}"


def restore_report_lines(report: Any) -> list[tuple[str, str]]:
    """(tone, text) lines that describe a restore preview, errors first."""
    lines: list[tuple[str, str]] = []
    for error in getattr(report, "errors", ()) or ():
        lines.append(("error", str(error)))
    if getattr(report, "valid", False):
        lines.append(("ok", format_message(
            "This backup checks out: {files}, {size} in all.",
            files=format_plural("{count} file", "{count} files", report.file_count, count=report.file_count),
            size=format_size(int(report.total_bytes or 0)),
        )))
        if report.storage_backend:
            lines.append(("info", format_message(
                "Its library is stored as {backend}.", backend=report.storage_backend.upper(),
            )))
        backup_count = getattr(report, "bookmark_count", None)
        current_count = getattr(report, "current_bookmark_count", None)
        if backup_count is not None and current_count is not None:
            lines.append(("info", format_message(
                "The backup holds {backup}. Your library holds {current} now.",
                backup=format_plural("{count} bookmark", "{count} bookmarks", backup_count, count=backup_count),
                current=format_plural("{count} bookmark", "{count} bookmarks", current_count, count=current_count),
            )))
    for warning in getattr(report, "warnings", ()) or ():
        lines.append(("warning", str(warning)))
    actions = tuple(getattr(report, "actions", ()) or ())
    if getattr(report, "valid", False):
        if actions:
            lines.append(("heading", format_plural(
                "Restoring makes {count} change:", "Restoring makes {count} changes:",
                len(actions), count=len(actions),
            )))
            lines.extend(("info", _action_text(action)) for action in actions[:MAX_LISTED_ACTIONS])
            if len(actions) > MAX_LISTED_ACTIONS:
                rest = len(actions) - MAX_LISTED_ACTIONS
                lines.append(("info", format_plural(
                    "and {count} more", "and {count} more", rest, count=rest,
                )))
        else:
            lines.append(("info", _("Your library already matches this backup, so nothing would change.")))
        rebuild = getattr(report, "rebuild", {}) or {}
        if rebuild.get("embeddings") is True or rebuild.get("full_text_index") is True:
            lines.append(("info", _(
                "Search indexes aren't kept in backups. Run bop embed afterward to rebuild them."
            )))
    return lines


class FullRestoreDialog(tk.Toplevel):
    """Show what restoring a full backup would change, then restore it on request.

    ``preview(path)`` and ``apply(path)`` return a ``RestoreResult``; both run on
    a worker thread and report back through ``post_to_ui``.
    """

    def __init__(
        self,
        parent,
        bundle_path: str | Path,
        *,
        preview: Callable[[Path], Any],
        apply: Callable[[Path], Any],
        post_to_ui: Callable[[Callable[[], None]], Any],
        on_restored: Optional[Callable[[Any], None]] = None,
    ):
        super().__init__(parent)
        self.bundle_path = Path(bundle_path)
        self._preview = preview
        self._apply = apply
        self._post_to_ui = post_to_ui
        self._on_restored = on_restored
        self.result: Any = None
        theme = get_theme()
        self.title(_("Restore Everything"))
        self.configure(bg=theme.bg_primary)
        apply_screen_aware_geometry(self, 640, 520)
        self.minsize(520, 400)
        self.transient(parent)
        apply_window_chrome(self)

        # The footer goes in first so a short window squeezes the report, never
        # the buttons.
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=18, pady=14)
        self.close_button = ModernButton(footer, text=_("Close"), command=self.destroy)
        self.close_button.pack(side=tk.RIGHT, padx=(10, 0))
        self.restore_button = ModernButton(
            footer, text=_("Restore now"), style="primary", command=self._restore,
            state="disabled",
            tooltip=_("Your library as it is now is saved to a restore checkpoint first"),
        )
        self.restore_button.pack(side=tk.RIGHT)
        self.status_label = wrap_to_width(tk.Label(
            footer, text=_("Checking the backup…"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ))
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        wrap_to_width(tk.Label(
            self, text=_("Restore everything from a backup"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.subtitle(bold=True),
        )).pack(fill=tk.X, padx=18, pady=(16, 2))
        wrap_to_width(tk.Label(
            self, text=self.bundle_path.name, bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.small(),
        )).pack(fill=tk.X, padx=18, pady=(0, 8))

        self.report = ScrollableFrame(self, bg=theme.bg_secondary)
        self.report.pack(fill=tk.BOTH, expand=True, padx=18)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.focus_set()
        self._run(self._preview, self._show_preview)

    def _run(self, work: Callable[[Path], Any], done: Callable[[Any], None]) -> None:
        def worker() -> None:
            try:
                outcome = work(self.bundle_path)
            except Exception as exc:
                log.warning("Full restore step failed", exc_info=True)
                message = str(exc) or exc.__class__.__name__
                self._post_to_ui(lambda: self._show_failure(message))
                return
            self._post_to_ui(lambda: done(outcome))

        threading.Thread(target=worker, name="full-restore", daemon=True).start()

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _show_preview(self, result: Any) -> None:
        if not self._alive():
            return
        theme = get_theme()
        colors = {
            "error": theme.accent_error, "warning": theme.accent_warning,
            "ok": theme.accent_success, "heading": theme.text_primary,
        }
        for widget in list(self.report.inner.children.values()):
            widget.destroy()
        for tone, text in restore_report_lines(result.report):
            wrap_to_width(tk.Label(
                self.report.inner, text=text, bg=theme.bg_secondary,
                fg=colors.get(tone, theme.text_secondary),
                font=FONTS.small(bold=tone == "heading"),
            ), scrolled=True).pack(fill=tk.X, padx=10, pady=(6 if tone == "heading" else 1, 1))
        if result.report.valid:
            self.status_label.configure(text=_(
                "Nothing has changed yet. Restore now replaces your library with this backup."
            ), fg=theme.text_secondary)
            self.restore_button.set_state("normal")
        else:
            self.status_label.configure(
                text=_("This backup can't be restored. Nothing was changed."), fg=theme.accent_error,
            )

    def _restore(self) -> None:
        self.restore_button.set_state("disabled")
        self.status_label.configure(
            text=_("Restoring… Your library as it is now is saved to a checkpoint first."),
            fg=get_theme().text_secondary,
        )
        self._run(self._apply, self._finish)

    def _finish(self, result: Any) -> None:
        self.result = result
        if callable(self._on_restored) and getattr(result, "applied", False):
            self._on_restored(result)
        if not self._alive():
            return
        theme = get_theme()
        if getattr(result, "applied", False):
            self.status_label.configure(text=format_message(
                "Restored {count}. What you had before is saved in {name}.",
                count=format_plural(
                    "{count} bookmark", "{count} bookmarks", result.restored_count,
                    count=result.restored_count,
                ),
                name=Path(result.rollback_bundle).name,
            ), fg=theme.accent_success)
        else:
            self.status_label.configure(
                text=_("This backup can't be restored. Nothing was changed."), fg=theme.accent_error,
            )

    def _show_failure(self, message: str) -> None:
        if not self._alive():
            return
        self.status_label.configure(
            text=format_message("That didn't work: {error}", error=message),
            fg=get_theme().accent_error,
        )
