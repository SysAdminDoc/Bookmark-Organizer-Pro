"""Application lifecycle and status actions for the app coordinator."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from datetime import datetime

from bookmark_organizer_pro.commands import UndoIncomplete
from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION
from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.auto_snapshot import SnapshotScheduler
from bookmark_organizer_pro.services.mcp_auth import MCP_TOKENS_FILE, MCPTokenManager
from bookmark_organizer_pro.services.settings_store import load_settings, update_settings
from bookmark_organizer_pro.services.snapshot import SnapshotArchiver
from bookmark_organizer_pro.ui.feedback import ToastNotification


class LifecycleActionsMixin:
    """Startup data load, status bar, polling, undo/redo, and close handlers."""

    def _load_and_display_data(self):
        """Load bookmarks and display - non-blocking"""
        self._refresh_category_list()
        self._refresh_bookmark_list()
        self._refresh_sidebar_sections()

        recovery_required = self.bookmark_manager.recovery_required
        if not recovery_required:
            # Capture a startup safepoint in the background so the pre-session state
            # is always recoverable (deletes are immediate / unconfirmed by design).
            threading.Thread(
                target=lambda: self.bookmark_manager.create_safepoint("startup"),
                daemon=True,
            ).start()

        # Queue favicon downloads
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        self.favicon_manager.queue_bookmarks(bookmarks)

        if recovery_required:
            self._set_status(self.bookmark_manager.recovery_message)
            if hasattr(self, "_show_toast"):
                self._show_toast(
                    "Library writes are blocked. Use File > Restore from Backup, "
                    "or salvage recoverable records there.",
                    "error",
                )
        elif bookmarks:
            self._set_status(format_plural(
                "Loaded {count} bookmark", "Loaded {count} bookmarks",
                len(bookmarks), count=len(bookmarks),
            ))
        else:
            self._set_status("Library ready")

        self._start_dead_link_scheduler()
        self._start_snapshot_scheduler()
        self._start_release_notice_check()

    def _start_release_notice_check(self):
        """Look for a newer release off the UI thread, if the user turned that on.

        The service does nothing while the setting is off, and fetches at most
        once a day, so this is safe to call at every start.
        """
        from bookmark_organizer_pro.services.release_notice import check_for_new_release

        def work():
            try:
                notice = check_for_new_release()
            except Exception:  # a broken settings file must not break startup
                log.warning("The new version check failed", exc_info=True)
                return
            if notice is not None:
                self._post_to_ui(lambda: self._show_release_notice(notice))

        threading.Thread(target=work, name="release-notice", daemon=True).start()

    def _show_release_notice(self, notice):
        from bookmark_organizer_pro.app_mixins.selection import _open_external_url

        message = format_message(
            "{app} {version} is out. You're on {current}.",
            app=APP_NAME, version=notice.version, current=APP_VERSION,
        )
        self._set_status(message)
        ToastNotification.show(
            self.root, message, "info", duration=15000,
            action=lambda: _open_external_url(notice.url), action_label=_("See what's new"),
        )

    def _post_to_ui(self, callback):
        """Enqueue a callback for the main-thread dispatcher without touching Tk."""
        if getattr(self, "_closing", False):
            return False
        dispatcher = getattr(self, "ui_dispatcher", None)
        return bool(dispatcher and dispatcher.post(callback))

    def _undo(self):
        """Undo the latest edit. A failure keeps the step so it can be retried."""
        self._step_history(self.command_stack.undo, _("Undid: {action}"), _("Nothing to undo"))

    def _redo(self):
        """Redo the latest undone edit."""
        self._step_history(self.command_stack.redo, _("Redid: {action}"), _("Nothing to redo"))

    def _step_history(self, step, done: str, empty: str):
        try:
            description = step()
        except UndoIncomplete as exc:
            # The undo did what it could and says which bookmark is left and why.
            message = str(exc)
            self._set_status(message)
            self._show_toast(message, "warning")
            self._refresh_all()
            return
        except Exception as exc:
            log.warning("Undo or redo failed: %s", exc, exc_info=True)
            message = format_message(
                "That couldn't be undone, and the step is still there to try again. {error}",
                error=exc,
            )
            self._set_status(message)
            self._show_toast(message, "error")
            self._refresh_all()
            return
        if not description:
            self._set_status(empty)
            return
        self._refresh_all()
        self._set_status(done.format(action=description))
    
    def _refresh_all(self):
        """Refresh all displays"""
        self._refresh_category_list()
        self._refresh_bookmark_list()
        self._refresh_sidebar_sections()

    def _refresh_sidebar_sections(self):
        """Fill the parts of the sidebar under the filters and collections."""
        for refresh in (
            self._refresh_read_later_sidebar,
            self._refresh_highlights_due,
            self._refresh_flows_sidebar,
        ):
            try:
                refresh()
            except Exception:
                log.warning("Could not refresh part of the sidebar", exc_info=True)

    def _set_status(self, message: str):
        """Set status message and update counts"""
        if self.status_label:
            try:
                self.status_label.configure(text=_(message))
            except Exception:
                pass
        # Update counts whenever status changes
        self._update_status_counts()
    
    def _show_status_progress(self, show: bool = True):
        """Show or hide progress indicator in status bar"""
        if hasattr(self, 'status_progress'):
            try:
                if show:
                    self.status_progress.pack(side=tk.LEFT, padx=(8, 0))
                    self.status_progress.start(10)
                else:
                    self.status_progress.stop()
                    self.status_progress.pack_forget()
            except Exception:
                pass
    
    def _update_status_counts(self, total=None):
        """Update item counts in the status bar.

        ``total`` lets a refresh pass the count it already has instead of
        copying the whole library again to measure it.
        """
        try:
            if hasattr(self, 'status_total_label') and self.status_total_label:
                if total is None:
                    total = len(self.bookmark_manager.get_all_bookmarks())
                self.status_total_label.configure(text=format_plural(
                    "{count} bookmark", "{count} bookmarks", total, count=total,
                ))
            
            if hasattr(self, 'status_selected_label') and self.status_selected_label:
                selected = len(self.selected_bookmarks) if hasattr(self, 'selected_bookmarks') else 0
                if selected > 0:
                    self.status_selected_label.configure(text=format_message('{value_0} selected', value_0=selected))
                else:
                    self.status_selected_label.configure(text="")
        except Exception:
            pass

    CREDENTIAL_POLL_MS = 15_000
    # A client that keeps failing should not raise a toast every poll.
    CREDENTIAL_NOTICE_GAP_SECONDS = 600

    def _start_credential_watch(self):
        """Watch for refused requests against the local API or MCP server.

        Those servers usually run in their own processes, so the shared
        credential file is the only thing the desktop can learn it from.
        """
        self._credential_notice_at = None
        self._poll_credential_failures()

    def _poll_credential_failures(self):
        """Look for a new burst of refusals off the UI thread, then reschedule."""
        if getattr(self, "_closing", False):
            return
        self.task_runner.run_task(
            "credential-failures",
            self._read_credential_failures,
            on_complete=self._show_credential_failures,
            on_error=lambda exc: log.warning(
                "Credential failure check failed: %s", type(exc).__name__,
            ),
        )
        self._credential_poll_id = self.root.after(
            self.CREDENTIAL_POLL_MS, self._poll_credential_failures,
        )

    def _read_credential_failures(self):
        last_shown = self._credential_notice_at
        if (
            last_shown is not None
            and time.monotonic() - last_shown < self.CREDENTIAL_NOTICE_GAP_SECONDS
        ):
            return None
        manager = getattr(self, "_credential_manager", None)
        if manager is None:
            if not MCP_TOKENS_FILE.exists():
                return None
            manager = self._credential_manager = MCPTokenManager()
        notice = manager.failure_notice()
        if notice is not None:
            manager.acknowledge_failures()
        return notice

    def _show_credential_failures(self, notice):
        """Say how many requests were refused and when the last one was."""
        if not notice or getattr(self, "_closing", False):
            return
        self._credential_notice_at = time.monotonic()
        last_at = datetime.fromisoformat(notice["last_at"]).astimezone()
        message = format_plural(
            "{count} request to the local API or MCP server was refused. "
            "Last attempt: {time}. See Settings > Access Credentials.",
            "{count} requests to the local API or MCP server were refused. "
            "Last attempt: {time}. See Settings > Access Credentials.",
            notice["count"],
            count=notice["count"],
            time=f"{last_at:%b} {last_at.day}, {last_at:%I:%M %p}",
        )
        log.warning(
            "Refused credential use: count=%s last=%s",
            notice["count"], notice["last_at"],
        )
        self._show_toast(message, "warning")
        self._set_status(message)

    def _start_dead_link_scheduler(self):
        """Start the scheduled link check if the user turned it on in Settings.

        It is off by default, so no site is contacted until then. Checks run
        on the scanner's thread and each finished pass is saved on the UI
        thread through the bookmark manager.
        """
        from bookmark_organizer_pro.services.dead_link_scanner import (
            DeadLinkScanner,
            link_check_schedule_hours,
        )

        previous = getattr(self, "_dead_link_scanner", None)
        if previous is not None:
            previous.stop(wait=False)
            self._dead_link_scanner = None
        interval = link_check_schedule_hours()
        if interval <= 0:
            return None
        try:
            scanner = DeadLinkScanner(get_bookmarks=self.bookmark_manager.get_all_bookmarks)
            scanner.start(interval_hours=interval, on_finished=self._on_scheduled_link_check)
        except (OSError, RuntimeError, ValueError):
            log.warning("Failed to start the scheduled link check", exc_info=True)
            self._set_status(_("The scheduled link check could not start. See the log for details."))
            return None
        self._dead_link_scanner = scanner
        log.info(f"Scheduled link check started (every {interval}h)")
        return scanner

    def _set_link_check_schedule(self, interval_hours: int) -> bool:
        """Save the scheduled link check interval (0 is off) and apply it now."""
        from bookmark_organizer_pro.services.dead_link_scanner import save_link_check_schedule

        try:
            save_link_check_schedule(interval_hours)
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not save the link check schedule: %s", exc)
            self._show_toast(_("The link check schedule could not be saved"), "error")
            return False
        self._start_dead_link_scheduler()
        return True

    def _on_scheduled_link_check(self, progress):
        """Runs on the scanner's thread, so the save is handed to the UI thread."""
        offline, broken = bool(progress.offline), int(progress.broken)
        self._post_to_ui(lambda: self._finish_scheduled_link_check(offline, broken))

    def _finish_scheduled_link_check(self, offline: bool, broken: int):
        if offline:
            self._set_status(_(
                "The scheduled link check stopped because this PC looks offline. "
                "No links were changed."
            ))
            return
        try:
            self.bookmark_manager.save_bookmarks()
        except Exception as exc:  # storage errors vary by backend; all are shown
            log.warning("Could not save the scheduled link check", exc_info=True)
            self._set_status(format_message(
                "The scheduled link check could not be saved: {error}", error=str(exc)[:160],
            ))
            self._show_toast(_("The scheduled link check could not be saved"), "error")
            return
        self._refresh_all()
        self._set_status(format_plural(
            "Scheduled link check done: {count} broken link",
            "Scheduled link check done: {count} broken links",
            broken, count=broken,
        ))

    def _start_snapshot_scheduler(self):
        """Restore scheduled snapshots once, after bookmarks are loaded."""
        if getattr(self, "_snapshot_scheduler", None) is not None:
            return self._snapshot_scheduler
        try:
            settings = load_settings()
            interval = int(settings.get("auto_snapshot_interval_hours", 24))
        except Exception:
            settings = {}
            interval = 24

        try:
            archiver = SnapshotArchiver()
            scheduler = SnapshotScheduler(
                self._capture_scheduled_snapshot,
                self.bookmark_manager.get_bookmark,
                interval_hours=interval,
                failure_store=archiver.failure_store,
            )
            enabled = bool(settings.get("auto_snapshot_enabled", False))
            if scheduler.interval_hours != interval:
                scheduler.set_interval(interval)
            if scheduler.enabled != enabled:
                scheduler.set_enabled(enabled)
            self._snapshot_archiver = archiver
            self._snapshot_scheduler = scheduler
            if enabled:
                scheduler.start()
                log.info(
                    "Restored auto-snapshot scheduler (%sh, %s bookmarks)",
                    scheduler.interval_hours,
                    len(scheduler.list_scheduled()),
                )
            return scheduler
        except Exception:
            log.warning("Failed to restore auto-snapshot scheduler", exc_info=True)
            return None

    def _capture_scheduled_snapshot(self, bookmark):
        """Capture one scheduled bookmark and persist the updated bookmark state."""
        archiver = getattr(self, "_snapshot_archiver", None)
        if archiver is None:
            archiver = SnapshotArchiver()
            self._snapshot_archiver = archiver
        ok, detail = archiver.snapshot(bookmark)
        if ok:
            self.bookmark_manager.save_bookmarks()
            self._post_to_ui(self._refresh_all)
        return ok, detail

    def _ensure_snapshot_scheduler(self):
        scheduler = getattr(self, "_snapshot_scheduler", None)
        return scheduler or self._start_snapshot_scheduler()

    def _set_snapshot_schedule_preferences(self, enabled: bool, interval_hours: int) -> bool:
        """Persist scheduler preferences and apply them to the one live instance."""
        try:
            interval = max(1, min(24 * 30, int(interval_hours)))
            update_settings({
                "auto_snapshot_enabled": bool(enabled),
                "auto_snapshot_interval_hours": interval,
            })
            scheduler = self._ensure_snapshot_scheduler()
            if scheduler is None:
                raise RuntimeError("snapshot scheduler could not be initialized")
            scheduler.set_interval(interval)
            scheduler.set_enabled(bool(enabled))
            if enabled:
                scheduler.start()
            else:
                scheduler.stop()
            return True
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not update scheduled snapshot settings: %s", exc)
            self._set_status(format_message(
                "Scheduled snapshots were not updated: {error}", error=str(exc)[:160],
            ))
            self._show_toast(
                "Scheduled snapshot settings could not be saved", "error",
            )
            return False

    # The extension's default port.
    BROWSER_API_PORT = 8765
    BROWSER_API_SETTING = "browser_api_enabled"

    def _browser_api_status_text(self) -> str:
        """One line naming the state of the "Accept saves from the browser" server."""
        state = getattr(self, "_browser_api_state", "stopped")
        port = getattr(self, "_browser_api_port", None) or self.BROWSER_API_PORT
        if state == "running":
            return format_message("Browser saves: running on port {port}", port=port)
        if state == "starting":
            return format_message("Browser saves: starting on port {port}", port=port)
        if state == "port_in_use":
            return format_message(
                "Browser saves: port {port} is in use by another program", port=port,
            )
        if state == "failed":
            return _("Browser saves: could not start. The log has the details.")
        return _("Browser saves: stopped")

    def _report_browser_api_state(self, style: str = "info") -> None:
        message = self._browser_api_status_text()
        self._set_status(message)
        if hasattr(self, "_show_toast"):
            self._show_toast(message, style)

    def _restore_browser_api(self):
        """Start the browser save server at launch when the switch was left on."""
        try:
            enabled = bool(load_settings().get(self.BROWSER_API_SETTING, False))
        except Exception:
            log.warning("Could not read the browser saves setting", exc_info=True)
            enabled = False
        self._browser_api_wanted = enabled
        if enabled:
            self._start_browser_api()

    def _set_browser_api_enabled(self, enabled: bool) -> None:
        """Remember the switch and start or stop the server to match it."""
        self._browser_api_wanted = bool(enabled)
        try:
            update_settings({self.BROWSER_API_SETTING: bool(enabled)})
        except Exception as exc:
            log.warning("Could not save the browser saves setting: %s", exc)
            if hasattr(self, "_show_toast"):
                self._show_toast(
                    _("The browser saves setting could not be saved, so it lasts until you close the app"),
                    "warning",
                )
        if enabled:
            self._start_browser_api()
        else:
            self._stop_browser_api()

    def _start_browser_api(self) -> None:
        """Run the local API in this process, on the library this window shows."""
        if getattr(self, "_browser_api", None) is not None:
            return
        from bookmark_organizer_pro.services.api import BookmarkAPI

        api = BookmarkAPI(
            self.bookmark_manager,
            port=self.BROWSER_API_PORT,
            on_change=self._on_browser_api_change,
        )
        self._browser_api = api
        self._browser_api_state = "starting"
        self._set_status(self._browser_api_status_text())
        # Opening the credential store can wait on the OS keyring.
        self.task_runner.run_task(
            "browser-api-start",
            api.start,
            on_complete=lambda _result: self._browser_api_started(api),
            on_error=lambda exc: self._browser_api_failed(api, exc),
        )

    def _browser_api_started(self, api) -> None:
        if getattr(self, "_browser_api", None) is not api:
            # Switched off while it was starting.
            self._stop_api_quietly(api)
            return
        self._browser_api_port = api.port
        self._browser_api_state = "running"
        self._report_browser_api_state("success")

    def _browser_api_failed(self, api, exc: Exception) -> None:
        from bookmark_organizer_pro.services.api import APIPortBusyError

        if getattr(self, "_browser_api", None) is not api:
            return
        self._browser_api = None
        if isinstance(exc, APIPortBusyError):
            self._browser_api_state = "port_in_use"
            log.warning("Browser saves could not start: %s", exc)
        else:
            self._browser_api_state = "failed"
            log.error("Browser saves could not start", exc_info=exc)
        self._report_browser_api_state("error")

    def _stop_browser_api(self) -> None:
        api = getattr(self, "_browser_api", None)
        self._browser_api = None
        self._browser_api_state = "stopped"
        if api is not None:
            # Shutting the server down waits for its loop, so not on this thread.
            self.task_runner.run_task(
                "browser-api-stop",
                lambda: self._stop_api_quietly(api),
            )
        self._report_browser_api_state()

    @staticmethod
    def _stop_api_quietly(api) -> None:
        try:
            api.stop()
        except Exception:
            log.warning("The browser save server did not stop cleanly", exc_info=True)

    def _on_browser_api_change(self):
        """Runs on a server thread once a request has changed the library."""
        self._post_to_ui(self._refresh_all)

    def _on_close(self):
        """Handle close — stop timers and background work before tearing down."""
        self._closing = True
        save_layout = getattr(self, "_save_window_layout", None)
        if callable(save_layout):
            save_layout()  # logs and carries on if the settings file can't be written

        for attr in ("_credential_poll_id", "_grid_after_id", "_search_after"):
            after_id = getattr(self, attr, None)
            if after_id:
                try:
                    self.root.after_cancel(after_id)
                except Exception:
                    pass

        browser_api = getattr(self, "_browser_api", None)
        if browser_api is not None:
            self._browser_api = None
            self._stop_api_quietly(browser_api)

        scanner = getattr(self, "_dead_link_scanner", None)
        if scanner is not None:
            try:
                scanner.stop()
            except Exception:
                log.debug("Error stopping dead-link scanner", exc_info=True)

        snapshot_scheduler = getattr(self, "_snapshot_scheduler", None)
        if snapshot_scheduler is not None:
            try:
                snapshot_scheduler.stop()
            except Exception:
                log.debug("Error stopping auto-snapshot scheduler", exc_info=True)

        bookmark_manager = getattr(self, "bookmark_manager", None)
        if bookmark_manager is not None:
            bookmark_manager.stop_file_watcher()

        for manager in (getattr(self, "favicon_manager", None),
                        getattr(self, "task_runner", None)):
            if manager is not None:
                try:
                    manager.shutdown()
                except Exception:
                    log.debug("Error during shutdown", exc_info=True)

        dispatcher = getattr(self, "ui_dispatcher", None)
        if dispatcher is not None:
            dispatcher.shutdown()

        callback = getattr(self, "_theme_change_callback", None)
        if callback is not None:
            try:
                self.theme_manager.remove_theme_change_callback(callback)
            except Exception:
                log.debug("Error removing theme callback", exc_info=True)

        try:
            self.root.destroy()
        except Exception:
            pass
