"""Desktop launcher entry point for Bookmark Organizer Pro."""

from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Sequence

from bookmark_organizer_pro.cli import BookmarkCLI, _use_utf8_when_redirected
from bookmark_organizer_pro.constants import IS_WINDOWS, LOG_FILE, ensure_directories
from bookmark_organizer_pro.core import LibraryMovedError, StorageConflictError
from bookmark_organizer_pro.desktop_bootstrap import (
    import_dependencies,
    set_dark_title_bar,
    setup_dpi_awareness,
)
from bookmark_organizer_pro.logging_config import (
    install_crash_handlers,
    log,
    tk_exception_reporter,
)
from bookmark_organizer_pro.services.egress import egress_summary_line
from bookmark_organizer_pro.i18n import _, format_message, format_plural, setup_locale
from bookmark_organizer_pro.ui import check_and_install_dependencies
from bookmark_organizer_pro.ui.style_manager import style_manager
from bookmark_organizer_pro.ui.tk_interactions import make_keyboard_activatable
from bookmark_organizer_pro.ui.widgets import set_widget_window_chrome_provider


def _show_first_run_privacy_notice(root: tk.Tk):
    """Show a one-time privacy banner at the top of the window (non-modal)."""
    from bookmark_organizer_pro.constants import SETTINGS_FILE
    from bookmark_organizer_pro.services.settings_store import SettingsStore
    from bookmark_organizer_pro.ui.foundation import FONTS, readable_text_on
    settings_store = SettingsStore(SETTINGS_FILE)
    try:
        settings_snapshot = settings_store.read()
        if settings_snapshot.get("privacy_notice_shown"):
            return
    except Exception as exc:
        log.warning(f"Could not load privacy-notice preference: {exc}")
        settings_snapshot = None

    def _dismiss_banner():
        banner.destroy()
        try:
            settings_store.set(
                "privacy_notice_shown",
                True,
                base_snapshot=settings_snapshot,
            )
        except Exception as exc:
            log.warning(f"Could not save privacy-notice preference: {exc}")

    try:
        from bookmark_organizer_pro.theme_runtime import get_theme
        theme = get_theme()
        accent = theme.accent_primary
    except Exception:
        accent = "#0f766e"
    accent_fg = readable_text_on(accent)
    banner = tk.Frame(root, bg=accent, height=40)
    banner.pack(fill=tk.X, side=tk.TOP)
    banner.pack_propagate(False)

    tk.Label(
        banner,
        text=egress_summary_line(),
        bg=accent, fg=accent_fg, font=FONTS.small(),
        anchor="w",
    ).pack(side=tk.LEFT, padx=(16, 8), fill=tk.Y)

    dismiss_btn = tk.Label(
        banner, text="Got it", bg=accent, fg=accent_fg,
        font=FONTS.small(bold=True), cursor="hand2", padx=12,
    )
    dismiss_btn.pack(side=tk.RIGHT, padx=(0, 12), fill=tk.Y)
    make_keyboard_activatable(
        dismiss_btn, _dismiss_banner, accessible_name="Dismiss privacy notice"
    )


def tk_scaling_for_dpi(dpi: float) -> float:
    """Tk's scaling is pixels per point, and a point is 1/72 inch."""
    return float(dpi) / 72.0


def _screen_dpi(root: tk.Tk) -> float:
    """The display's DPI, read from the OS where Tk's own figure can't be trusted."""
    if sys.platform == "win32":
        try:
            import ctypes

            dpi = int(ctypes.windll.user32.GetDpiForSystem())
            if dpi > 0:
                return float(dpi)
        except (AttributeError, OSError):
            pass  # GetDpiForSystem needs Windows 10 1607 or later
    # winfo_fpixels follows the current tk scaling, which Tk derives from the
    # screen everywhere else, so this leaves the scaling as Tk set it.
    return float(root.winfo_fpixels("1i"))


def _configure_tk_scaling(root: tk.Tk, dpi: float | None = None):
    """Size points for the real display, so 11-point text is 11 points tall on screen."""
    try:
        dpi = float(dpi) if dpi else _screen_dpi(root)
        scale = tk_scaling_for_dpi(dpi)
        root.tk.call('tk', 'scaling', scale)
        log.debug(f"Set tk scaling to {scale:.3f} (DPI: {dpi:g})")
    except Exception as e:
        log.warning(f"Could not set tk scaling: {e}")


def _open_in_file_manager(path) -> None:
    """Show one file to the user in whatever their platform calls Explorer."""
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(Path(path).parent)])
    except Exception as exc:  # a failed reveal must never mask the crash
        log.warning(f"Could not reveal crash report {path}: {exc}")


def crash_notifier(root: tk.Tk):
    """A ``notify`` callback that offers the crash report without blocking.

    Crashes arrive on whatever thread failed, so the notice is marshalled onto
    the Tk thread. It is a toast rather than a dialog: a modal here would stack
    up behind a repeating failure and make the app unusable on top of broken.
    """

    def notify(path) -> None:
        def present() -> None:
            from bookmark_organizer_pro.ui.feedback import ToastNotification

            ToastNotification.show(
                root,
                _("Something went wrong. A crash report was saved as {name}. "
                  "Click to show it.").format(name=Path(path).name),
                style="error",
                duration=15000,
                action=lambda: _open_in_file_manager(path),
            )

        try:
            root.after(0, present)
        except Exception as exc:
            log.warning(f"Could not show the crash notice: {exc}")

    return notify


def unsaved_edit_message(exc: BaseException) -> str:
    """Say which edit was lost when another program saved the library first."""
    titles = list(getattr(exc, "titles", ()) or ())
    if not titles:
        return _(
            "Another program changed the library at the same time, so your last "
            "change wasn't saved. Try it again."
        )
    names = ", ".join(f'"{title}"' for title in titles)
    more = max(0, int(getattr(exc, "count", len(titles))) - len(titles))
    if more:
        return format_plural(
            "Another program changed the library at the same time, so your change "
            "to {names} and {count} more bookmark wasn't saved. Try it again.",
            "Another program changed the library at the same time, so your change "
            "to {names} and {count} more bookmarks wasn't saved. Try it again.",
            more, names=names, count=more,
        )
    return format_message(
        "Another program changed the library at the same time, so your change "
        "to {names} wasn't saved. Try it again.",
        names=names,
    )


def conflict_notifier(root: tk.Tk):
    """An ``explain`` callback for an edit that lost a race with another program.

    The manager has already retried once on the newer library, so this is the
    end of the line for that edit. It gets a toast naming what was lost and a
    log line, not a crash report: nothing is broken, the user just has to make
    the change again.
    """

    def explain(exc: BaseException) -> bool:
        if not isinstance(exc, StorageConflictError) or isinstance(exc, LibraryMovedError):
            return False
        message = unsaved_edit_message(exc)
        log.warning(f"An edit wasn't saved because another program saved first: {exc}")

        def present() -> None:
            from bookmark_organizer_pro.ui.feedback import ToastNotification

            ToastNotification.show(root, message, style="warning", duration=12000)

        try:
            root.after(0, present)
        except Exception as error:
            log.warning(f"Could not show the unsaved edit notice: {error}")
        return True

    return explain


def main(argv: Sequence[str] | None = None):
    """Run the CLI or desktop GUI with professional error handling."""
    ensure_directories()
    # Before anything else can fail: a crash with no record is a crash nobody
    # can act on, and Tk's default handler prints to a stderr a windowed build
    # throws away.
    install_crash_handlers()
    args = list(sys.argv[1:] if argv is None else argv)
    setup_locale(os.environ.get("BOOKMARK_LOCALE", ""))

    if IS_WINDOWS:
        multiprocessing.freeze_support()
    setup_dpi_awareness()
    set_widget_window_chrome_provider(set_dark_title_bar)

    # CLI mode
    if args:
        # `python main.py add ... > log.txt` takes this path, not cli.main().
        _use_utf8_when_redirected()
        cli = BookmarkCLI()
        rc = cli.run(args)
        raise SystemExit(rc if isinstance(rc, int) else 0)

    # GUI mode with error handling
    try:
        root = tk.Tk()
        root.withdraw()  # Hide while checking dependencies
        # There is a surface to notify on now, so the handlers installed before
        # the window existed are replaced with ones that can offer the report.
        notify_crash = crash_notifier(root)
        explain_conflict = conflict_notifier(root)
        install_crash_handlers(notify=notify_crash, explain=explain_conflict)
        # Tk swallows callback errors into stderr and keeps running. Keep the
        # keep-running part, record the rest.
        root.report_callback_exception = tk_exception_reporter(
            notify=notify_crash, explain=explain_conflict,
        )

        # Configure DPI scaling BEFORE style init so sizes are correct
        _configure_tk_scaling(root)

        # Initialize style manager
        style_manager.initialize(root)

        # Confirm the generated bootstrap contract still resolves before UI construction.
        dep_ok = check_and_install_dependencies(root)
        if not dep_ok:
            log.warning("Dependency repair is required before launch")
            root.destroy()
            return

        # Bind desktop dependencies after the non-importing bootstrap check.
        import_dependencies()

        root.deiconify()  # Show window

        _show_first_run_privacy_notice(root)

        from bookmark_organizer_pro.app import FinalBookmarkOrganizerApp

        FinalBookmarkOrganizerApp(root)
        root.mainloop()

    except Exception as e:
        log.exception("Fatal error in main")
        # Try to show error dialog
        try:
            messagebox.showerror(
                "Fatal Error",
                f"An unexpected error occurred:\n\n{str(e)[:500]}\n\n"
                f"Please check the log file at:\n{LOG_FILE}"
            )
        except Exception:
            print(f"FATAL ERROR: {e}")
        raise
