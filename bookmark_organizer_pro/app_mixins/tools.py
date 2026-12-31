"""Tools menu actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from bookmark_organizer_pro.i18n import format_message, format_plural

try:
                from bookmark_organizer_pro.services.egress import public_egress as requests
except ImportError:  # pragma: no cover - optional runtime dependency
    requests = None

from bookmark_organizer_pro.i18n import _
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.favicons import (
    FAVICON_PROXY_NONE,
    FAVICON_PROXY_PROVIDERS,
    FaviconPrivacyPolicy,
    save_favicon_policy,
)
from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager
from bookmark_organizer_pro.services.release_notice import (
    release_notice_enabled,
    set_release_notice_enabled,
)
from bookmark_organizer_pro.services.settings_store import load_settings, update_settings
from bookmark_organizer_pro.services.speech import speech_available
from bookmark_organizer_pro.services.snapshot import (
    HIDE_CONSENT_OVERLAYS_SETTING,
    consent_overlays_hidden,
)
from bookmark_organizer_pro.ui.feedback import ToastNotification
from bookmark_organizer_pro.ui.foundation import FONTS, readable_text_on
from bookmark_organizer_pro.ui.dead_links import DeadLinksDialog
from bookmark_organizer_pro.ui.management_dialogs import (
    CredentialSecurityDialog,
)
from bookmark_organizer_pro.ui.tk_interactions import accessible, make_keyboard_activatable
from bookmark_organizer_pro.ui.treeview import (
                accessible_list_mode_enabled,
                save_accessible_list_mode,
)
from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width
from bookmark_organizer_pro.ui.widgets import (
                ModernButton,
                ThemeSelectorDialog,
                Tooltip,
                apply_window_chrome,
                get_theme,
)

from .tools_data import ToolsDataMixin
from .tools_maintenance import ToolsMaintenanceMixin
from .tools_research import ToolsResearchMixin


class ToolsActionsMixin(ToolsDataMixin, ToolsMaintenanceMixin, ToolsResearchMixin):
    """Settings and Tools menus, link checks, and the shared report and toast helpers.

    Data, maintenance and research actions live in their own mixins and reach
    the app through this class, so every caller keeps one name to inherit.
    """

    def _show_settings_menu(self):
        """Show settings dropdown from the gear button."""
        theme = get_theme()
        menu = tk.Menu(self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                       font=FONTS.body(), activebackground=theme.bg_hover,
                       activeforeground=theme.text_primary, bd=0)
        menu.add_command(label=_("Assistant Provider Settings"), command=self._show_ai_settings)
        menu.add_command(label=_("Theme Settings"), command=lambda: ThemeSelectorDialog(self.root, self.theme_manager))
        menu.add_command(label=_("Scheduled Snapshots"), command=self._show_snapshot_settings)
        self._hide_consent_overlays_var = tk.BooleanVar(value=consent_overlays_hidden())
        menu.add_checkbutton(
            label=_("Hide cookie banners in saved pages"),
            variable=self._hide_consent_overlays_var,
            command=self._save_consent_overlay_preference,
        )
        menu.add_command(label=_("Link Checks"), command=self._show_link_check_settings)
        menu.add_command(
            label=_("Access Credentials"),
            command=self._show_credential_security,
        )
        self._browser_api_var = tk.BooleanVar(
            value=bool(getattr(self, "_browser_api_wanted", False)),
        )
        menu.add_checkbutton(
            label=_("Accept saves from the browser"),
            variable=self._browser_api_var,
            command=lambda: self._set_browser_api_enabled(bool(self._browser_api_var.get())),
        )
        menu.add_command(label=self._browser_api_status_text(), state=tk.DISABLED)
        self._accessible_list_var = tk.BooleanVar(value=accessible_list_mode_enabled())
        menu.add_checkbutton(
            label=_("Accessible bookmark table"),
            variable=self._accessible_list_var,
            command=self._save_accessible_list_preference,
        )
        self._favicon_enabled_var = tk.BooleanVar(
            value=self.favicon_manager.enabled
        )
        menu.add_checkbutton(
            label=_("Show and fetch site icons"),
            variable=self._favicon_enabled_var,
            command=self._save_favicon_enabled_preference,
        )
        self._favicon_proxy_var = tk.StringVar(
            value=self.favicon_manager.proxy_provider
        )
        proxy_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            font=FONTS.body(),
            activebackground=theme.bg_hover,
            activeforeground=theme.text_primary,
            bd=0,
        )
        proxy_menu.add_radiobutton(
            label=_("None, same-origin only"),
            variable=self._favicon_proxy_var,
            value=FAVICON_PROXY_NONE,
            command=self._save_favicon_proxy_preference,
        )
        proxy_menu.add_radiobutton(
            label=_("Google, shares missing domains"),
            variable=self._favicon_proxy_var,
            value="google",
            command=self._save_favicon_proxy_preference,
        )
        proxy_menu.add_radiobutton(
            label=_("DuckDuckGo, shares missing domains"),
            variable=self._favicon_proxy_var,
            value="duckduckgo",
            command=self._save_favicon_proxy_preference,
        )
        menu.add_cascade(label=_("Fallback icon proxy"), menu=proxy_menu)
        if speech_available():
            menu.add_command(label=_("Read Aloud Voice and Speed"), command=self._show_speech_settings)
        self._release_notice_var = tk.BooleanVar(value=release_notice_enabled())
        menu.add_checkbutton(
            label=_("Tell me when a new version is out"),
            variable=self._release_notice_var,
            command=self._save_release_notice_preference,
        )
        menu.add_command(label=_("Manage Categories"), command=self._show_category_manager)
        menu.add_separator()
        menu.add_command(label=_("Flatten All Folders"), command=self._flatten_all_folders)
        menu.add_command(label=_("Clear All Tags"), command=self._clear_all_tags)
        menu.add_separator()
        menu.add_command(label=_("Backup Now"), command=self._backup_now)
        menu.add_command(label=_("Back Up Everything…"), command=self._back_up_everything)
        menu.add_command(label=_("Restore Everything…"), command=self._restore_everything)
        menu.add_command(label=_("Undo Last Restore…"), command=self._undo_last_restore)
        menu.add_command(label=_("Restore Last Maintenance Safepoint"), command=self._restore_last_maintenance_safepoint)

        x = self.settings_btn.winfo_rootx()
        y = self.settings_btn.winfo_rooty() + self.settings_btn.winfo_height()
        menu.tk_popup(x, y)

    def _show_credential_security(self):
        """Open the named MCP/REST credential inventory."""
        manager = getattr(self, "_credential_manager", None)
        if manager is None:
            manager = MCPTokenManager()
            self._credential_manager = manager
        CredentialSecurityDialog(self.root, manager)

    def _save_accessible_list_preference(self):
        """Persist the semantic table preference for the next app launch."""
        enabled = bool(self._accessible_list_var.get())
        save_accessible_list_mode(enabled)
        mode = _("enabled") if enabled else _("disabled")
        self._show_toast(
            _("Accessible bookmark table {mode}; applies on next launch").format(mode=mode),
            "success",
        )

    def _show_speech_settings(self):
        """Pick the default voice and speed for reading articles aloud."""
        from bookmark_organizer_pro.ui.speech_settings import SpeechSettingsDialog

        def saved(voice: str) -> None:
            name = voice or _("the Windows default voice")
            self._show_toast(format_message("Reader View will read aloud with {voice}", voice=name), "success")

        try:
            SpeechSettingsDialog(self.root, on_saved=saved)
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not open the read aloud settings: %s", exc)
            self._show_toast(_("The read aloud settings could not be opened"), "error")

    def _save_release_notice_preference(self):
        """Store the new version notice switch; turning it on checks right away."""
        enabled = bool(self._release_notice_var.get())
        try:
            set_release_notice_enabled(enabled)
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not save the new version notice setting: %s", exc)
            self._show_toast(_("The new version notice setting could not be saved"), "error")
            return
        if enabled:
            self._show_toast(_(
                "The app will check GitHub for a new version once a day when it starts"
            ), "success")
            self._start_release_notice_check()
        else:
            self._show_toast(_("New version notices are off"), "success")

    def _save_consent_overlay_preference(self):
        """Store whether new page copies leave out cookie banners."""
        hidden = bool(self._hide_consent_overlays_var.get())
        try:
            update_settings({HIDE_CONSENT_OVERLAYS_SETTING: hidden})
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not save the cookie banner setting", exc_info=True)
            self._hide_consent_overlays_var.set(not hidden)
            self._show_toast(format_message("The setting could not be saved. {error}", error=exc), "error")
            return
        self._show_toast(
            _("New page copies leave out cookie banners") if hidden
            else _("New page copies keep the page as it was, cookie banners included"),
            "success",
        )

    def _save_favicon_enabled_preference(self):
        """Persist display/fetch consent and immediately cancel when disabled."""
        policy = FaviconPrivacyPolicy(
            enabled=bool(self._favicon_enabled_var.get()),
            proxy_provider=self.favicon_manager.proxy_provider,
        )
        policy = save_favicon_policy(policy)
        self.favicon_manager.set_policy(policy)
        self._refresh_bookmark_list()
        if policy.enabled:
            self.favicon_manager.queue_bookmarks(
                self.bookmark_manager.get_all_bookmarks()
            )
            self._show_toast(
                _("Site icons enabled; same-origin sources are tried first"),
                "success",
            )
        else:
            self._show_toast(
                _("Site icons disabled; queued downloads were cancelled"),
                "success",
            )

    def _save_favicon_proxy_preference(self, *, offer_undo: bool = True):
        """Apply the proxy choice at once. Its toast names what is shared and offers Undo."""
        selected = str(self._favicon_proxy_var.get() or FAVICON_PROXY_NONE)
        previous = self.favicon_manager.proxy_provider
        if selected not in FAVICON_PROXY_PROVIDERS:
            selected = FAVICON_PROXY_NONE

        policy = save_favicon_policy(
            FaviconPrivacyPolicy(
                enabled=self.favicon_manager.enabled,
                proxy_provider=selected,
            )
        )
        self.favicon_manager.set_policy(policy)
        if policy.enabled:
            self.favicon_manager.queue_bookmarks(
                self.bookmark_manager.get_all_bookmarks()
            )
        if selected == FAVICON_PROXY_NONE:
            message = _("Site icons now come only from each site. No other service gets your domains.")
        else:
            message = format_message(
                "{provider} now gets the domain of each site whose own icon can't be found. "
                "Titles, paths and queries aren't sent.",
                provider=selected.title(),
            )
        self._set_status(message)
        if not offer_undo or previous == selected:
            self._show_toast(message, "success")
            return

        def undo() -> None:
            self._favicon_proxy_var.set(previous)
            self._save_favicon_proxy_preference(offer_undo=False)

        ToastNotification.show(
            self.root, message, "success", duration=10000,
            action=undo, action_label=_("Undo"),
        )

    def _show_snapshot_settings(self):
        """Edit the persisted scheduled-snapshot preference."""
        theme = get_theme()
        settings = load_settings()
        scheduler = self._ensure_snapshot_scheduler()
        try:
            initial_interval = max(
                1, min(24 * 30, int(settings.get("auto_snapshot_interval_hours", 24) or 24))
            )
        except (TypeError, ValueError):
            initial_interval = 24
        enabled_var = tk.BooleanVar(
            value=bool(settings.get("auto_snapshot_enabled", False)),
        )
        interval_var = tk.IntVar(value=initial_interval)

        dialog = tk.Toplevel(self.root)
        dialog.title(_("Scheduled Snapshots"))
        dialog.configure(bg=theme.bg_primary)
        apply_screen_aware_geometry(dialog, 620, 430)
        dialog.minsize(520, 360)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.focus_set()
        apply_window_chrome(dialog)

        header = tk.Frame(dialog, bg=theme.bg_dark, padx=20, pady=16)
        header.pack(fill=tk.X)
        wrap_to_width(tk.Label(
            header, text=_("Scheduled Snapshots"), bg=theme.bg_dark,
            fg=theme.text_primary, font=FONTS.title(bold=True),
        )).pack(fill=tk.X)
        wrap_to_width(tk.Label(
            header,
            text=_("Re-capture selected bookmarks on a bounded local schedule."),
            bg=theme.bg_dark, fg=theme.text_secondary, font=FONTS.small(),
        )).pack(fill=tk.X, pady=(5, 0))

        # The footer goes in before the body, so a short window shrinks the
        # body and never the Save and Cancel buttons.
        footer = tk.Frame(dialog, bg=theme.bg_secondary, padx=16, pady=12)
        footer.pack(fill=tk.X, side=tk.BOTTOM)
        body = tk.Frame(dialog, bg=theme.bg_primary, padx=20, pady=18)
        body.pack(fill=tk.BOTH, expand=True)
        accessible(ttk.Checkbutton(
            body, text=_("Enable scheduled snapshots"), variable=enabled_var,
        )).pack(anchor="w", pady=(0, 14))

        interval_row = tk.Frame(body, bg=theme.bg_primary)
        interval_row.pack(fill=tk.X, anchor="w")
        tk.Label(
            interval_row, text=_("Capture interval (hours)"),
            bg=theme.bg_primary, fg=theme.text_primary, font=FONTS.body(),
        ).pack(side=tk.LEFT)
        accessible(ttk.Spinbox(
            interval_row, from_=1, to=24 * 30, textvariable=interval_var,
            width=8, wrap=False,
        ), _("Capture interval (hours)")).pack(side=tk.LEFT, padx=(12, 0))

        scheduled_count = len(scheduler.list_scheduled()) if scheduler else 0
        wrap_to_width(tk.Label(
            body,
            text=format_plural(
                "{count} bookmark currently scheduled. Use Tools to add or remove the selected bookmarks.",
                "{count} bookmarks currently scheduled. Use Tools to add or remove the selected bookmarks.",
                scheduled_count,
                count=scheduled_count,
            ),
            bg=theme.bg_primary, fg=theme.text_secondary, font=FONTS.small(),
        )).pack(fill=tk.X, pady=(18, 0))
        wrap_to_width(tk.Label(
            body,
            text=_("Failures remain visible in Snapshot Failure Report and retry with bounded backoff."),
            bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.tiny(),
        )).pack(fill=tk.X, pady=(8, 0))

        def save():
            try:
                interval = int(interval_var.get())
            except (TypeError, ValueError, tk.TclError):
                self._show_toast(_("Enter a valid snapshot interval."), "error")
                return
            if self._set_snapshot_schedule_preferences(bool(enabled_var.get()), interval):
                dialog.destroy()
                state = _("enabled") if enabled_var.get() else _("paused")
                self._set_status(format_message(
                    "Scheduled snapshots {state} ({hours}h interval)",
                    state=state, hours=max(1, min(24 * 30, interval)),
                ))
                self._show_toast(
                    format_message("Scheduled snapshots {state}", state=state),
                    "success",
                )

        ModernButton(
            footer, text=_("Cancel"), command=dialog.destroy,
            padx=16, pady=7,
        ).pack(side=tk.RIGHT, padx=(8, 0))
        ModernButton(
            footer, text=_("Save Settings"), command=save, style="success",
            padx=18, pady=7,
        ).pack(side=tk.RIGHT)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def _show_link_check_settings(self):
        """Edit the link check schedule and the sites a link check never contacts."""
        from bookmark_organizer_pro.services.dead_link_scanner import (
            MAX_SCHEDULE_HOURS,
            excluded_link_domains,
            link_check_schedule_hours,
            save_excluded_link_domains,
        )

        theme = get_theme()
        scheduled_hours = link_check_schedule_hours()
        schedule_var = tk.BooleanVar(value=scheduled_hours > 0)
        hours_var = tk.IntVar(value=scheduled_hours or 24)
        dialog = tk.Toplevel(self.root)
        dialog.title(_("Link Checks"))
        dialog.configure(bg=theme.bg_primary)
        apply_screen_aware_geometry(dialog, 620, 560)
        dialog.minsize(520, 460)
        dialog.transient(self.root)
        dialog.grab_set()
        apply_window_chrome(dialog)

        header = tk.Frame(dialog, bg=theme.bg_dark, padx=20, pady=16)
        header.pack(fill=tk.X)
        wrap_to_width(tk.Label(
            header, text=_("Link Checks"), bg=theme.bg_dark,
            fg=theme.text_primary, font=FONTS.title(bold=True),
        )).pack(fill=tk.X)
        wrap_to_width(tk.Label(
            header,
            text=_("Private, local and intranet addresses are never checked. "
                   "Add any other site a check should leave alone, such as one you "
                   "only reach at work."),
            bg=theme.bg_dark, fg=theme.text_secondary, font=FONTS.small(),
        )).pack(fill=tk.X, pady=(5, 0))

        footer = tk.Frame(dialog, bg=theme.bg_secondary, padx=16, pady=12)
        footer.pack(fill=tk.X, side=tk.BOTTOM)
        body = tk.Frame(dialog, bg=theme.bg_primary, padx=20, pady=18)
        body.pack(fill=tk.BOTH, expand=True)
        accessible(ttk.Checkbutton(
            body, text=_("Check links on a schedule while the app is open"),
            variable=schedule_var,
        )).pack(anchor="w")
        hours_row = tk.Frame(body, bg=theme.bg_primary)
        hours_row.pack(fill=tk.X, anchor="w", pady=(8, 0))
        tk.Label(
            hours_row, text=_("Check every (hours)"),
            bg=theme.bg_primary, fg=theme.text_primary, font=FONTS.body(),
        ).pack(side=tk.LEFT)
        accessible(ttk.Spinbox(
            hours_row, from_=1, to=MAX_SCHEDULE_HOURS, textvariable=hours_var,
            width=8, wrap=False,
        ), _("Check every (hours)")).pack(side=tk.LEFT, padx=(12, 0))
        wrap_to_width(tk.Label(
            body,
            text=_("Off until you turn it on. Each pass checks the links that weren't "
                   "checked within that many hours, and its results are saved to your library."),
            bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.tiny(),
        )).pack(fill=tk.X, pady=(6, 16))
        wrap_to_width(tk.Label(
            body, text=_("Sites to skip, one per line. Each one covers its subdomains too."),
            bg=theme.bg_primary, fg=theme.text_primary, font=FONTS.body(),
        )).pack(fill=tk.X, pady=(0, 8))
        sites = accessible(tk.Text(
            body, height=8, wrap=tk.NONE, bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, relief=tk.FLAT, font=FONTS.body(),
        ), _("Sites to skip"))
        sites.pack(fill=tk.BOTH, expand=True)
        sites.insert("1.0", "\n".join(excluded_link_domains()))
        sites.focus_set()

        def save():
            try:
                hours = int(hours_var.get()) if schedule_var.get() else 0
            except (TypeError, ValueError, tk.TclError):
                self._show_toast(_("Enter how many hours apart link checks run."), "error")
                return
            try:
                saved = save_excluded_link_domains(sites.get("1.0", tk.END).splitlines())
            except (OSError, ValueError, RuntimeError) as exc:
                log.warning("Could not save the sites link checks skip", exc_info=True)
                self._show_toast(format_message(
                    "The list could not be saved. {error}", error=exc,
                ), "error")
                return
            if not self._set_link_check_schedule(hours):
                return
            dialog.destroy()
            skipped = format_plural(
                "Link checks skip {count} site",
                "Link checks skip {count} sites",
                len(saved), count=len(saved),
            )
            hours = max(0, min(MAX_SCHEDULE_HOURS, hours))
            schedule = (
                format_plural(
                    "Links are checked every {hours} hour",
                    "Links are checked every {hours} hours",
                    hours, hours=hours,
                )
                if hours else _("Scheduled link checks are off")
            )
            self._show_toast(f"{skipped}. {schedule}.", "success")

        ModernButton(
            footer, text=_("Cancel"), command=dialog.destroy,
            padx=16, pady=7,
        ).pack(side=tk.RIGHT, padx=(8, 0))
        ModernButton(
            footer, text=_("Save Settings"), command=save, style="success",
            padx=18, pady=7,
        ).pack(side=tk.RIGHT)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def _show_tools_menu(self):
        """Show tools menu"""
        theme = get_theme()
        
        menu = tk.Menu(self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                      font=FONTS.body(), activebackground=theme.bg_hover,
                      activeforeground=theme.text_primary, bd=0)
        
        menu.add_command(label=_("Manage Categories"), command=self._show_category_manager)
        menu.add_command(label=_("Categorize All Bookmarks"), command=self._categorize_all_bookmarks)
        menu.add_command(label=_("Import Categories File"), command=self._import_categories_file)
        menu.add_command(label=_("Set Custom Favicon"), command=self._show_custom_favicon_dialog)
        menu.add_separator()

        menu.add_command(label=_("Flatten All Folders"), command=self._flatten_all_folders)
        menu.add_command(label=_("Clear All Categories"), command=self._clear_all_categories)
        menu.add_command(label=_("Clear All Tags"), command=self._clear_all_tags)
        menu.add_separator()

        menu.add_command(label=_("Check All Links"), command=self._check_all_links)
        menu.add_command(label=_("View Dead Links"), command=self._view_dead_links)
        menu.add_command(label=_("Link Check Settings"), command=self._show_link_check_settings)
        menu.add_command(label=_("Schedule Selected Snapshots"), command=self._schedule_selected_snapshots)
        menu.add_command(label=_("Remove Selected Snapshot Schedules"), command=self._unschedule_selected_snapshots)
        menu.add_command(label=_("Scheduled Snapshot Settings"), command=self._show_snapshot_settings)
        menu.add_command(label=_("Snapshot Failure Report"), command=self._view_snapshot_failures)
        menu.add_command(label=_("Archive storage"), command=self._show_archive_storage)
        menu.add_command(label=_("Find Duplicates"), command=self._find_duplicates)
        menu.add_command(
            label=_("Find Duplicates by Final Address"),
            command=lambda: self._find_duplicates(by_final_address=True),
        )
        menu.add_command(label=_("Smart Duplicate Scan"), command=self._smart_duplicate_scan)
        menu.add_command(label=_("Lint Tags"), command=self._lint_tags_gui)
        menu.add_command(label=_("Clean Tracking Parameters"), command=self._clean_urls)
        menu.add_command(label=_("Replace Site Address..."), command=self._replace_address_part)
        menu.add_command(label=_("Move Links to HTTPS..."), command=self._upgrade_links_to_https)
        menu.add_command(label=_("Library Doctor"), command=self._open_library_doctor)
        menu.add_separator()
        menu.add_command(label=_("Smart Collections"), command=self._show_smart_collections)
        menu.add_command(label=_("Read Later Queue"), command=self._show_read_later_queue)
        menu.add_command(label=_("Reader View"), command=self._open_reader_view)
        menu.add_command(label=_("Highlights workspace"), command=self._open_highlights_workspace)
        menu.add_command(label=_("Review highlights"), command=self._review_highlights)
        menu.add_command(label=_("Organization rules"), command=self._open_organization_rules)
        menu.add_command(label=_("Fetch YouTube Transcript…"), command=self._fetch_youtube_transcripts)
        menu.add_command(label=_("Graph View"), command=self._open_graph_view)
        menu.add_command(label=_("Full Analytics"), command=self._show_analytics)
        menu.add_command(label=_("Migrate to SQLite"), command=self._migrate_to_sqlite)
        menu.add_command(label=_("Backup Now"), command=self._backup_now)
        menu.add_command(label=_("Back Up Everything…"), command=self._back_up_everything)
        menu.add_command(label=_("Restore Everything…"), command=self._restore_everything)
        menu.add_command(label=_("Undo Last Restore…"), command=self._undo_last_restore)
        menu.add_command(label=_("Restore Last Maintenance Safepoint"), command=self._restore_last_maintenance_safepoint)
        menu.add_separator()
        menu.add_command(label=_("Redownload All Favicons"), command=self._redownload_all_favicons)
        menu.add_command(label=_("Redownload Missing Favicons"), command=self._redownload_missing_favicons)
        menu.add_command(label=_("Clear Favicon Cache"), command=self._clear_favicon_cache)
        
        # Position below button
        x = self.tools_btn.winfo_rootx()
        y = self.tools_btn.winfo_rooty() + self.tools_btn.winfo_height()
        menu.tk_popup(x, y)

    def _toast(self, message: str, style: str = "info") -> None:
        if hasattr(self, "_show_toast"):
            self._show_toast(message, style)

    def _show_nonblocking_report(
        self,
        title: str,
        lines,
        status: str,
        toast: str | None = None,
        actions: list[tuple[str, object, str]] | None = None,
    ) -> None:
        text = "\n".join(lines) if isinstance(lines, list) else str(lines)
        self._set_status(status)
        if toast:
            self._toast(toast, "info")

        root = getattr(self, "root", None)
        if root is None or not hasattr(root, "winfo_exists"):
            return

        try:
            theme = get_theme()
            win = tk.Toplevel(root)
            win.title(title)
            win.configure(bg=theme.bg_primary)
            win.geometry("680x430")
            win.minsize(520, 320)
            win.transient(root)
            apply_window_chrome(win)

            tk.Label(
                win, text=title, bg=theme.bg_primary, fg=theme.text_primary,
                font=FONTS.subtitle(bold=True)
            ).pack(anchor="w", padx=18, pady=(16, 6))

            body_frame = tk.Frame(win, bg=theme.bg_primary)
            body_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 12))
            scroll = tk.Scrollbar(body_frame)
            body = accessible(tk.Text(
                body_frame, bg=theme.bg_secondary, fg=theme.text_primary,
                insertbackground=theme.text_primary, font=FONTS.mono(),
                relief=tk.FLAT, wrap=tk.WORD, yscrollcommand=scroll.set,
                padx=12, pady=10, borderwidth=0, highlightthickness=1,
                highlightbackground=theme.border_muted,
            ), title)
            scroll.configure(command=body.yview)
            scroll.pack(side=tk.RIGHT, fill=tk.Y)
            body.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            body.insert("1.0", text)
            body.configure(state=tk.DISABLED)

            footer = tk.Frame(win, bg=theme.bg_primary)
            footer.pack(fill=tk.X, padx=18, pady=(0, 16))
            for label, command, style in actions or []:
                ModernButton(
                    footer,
                    text=label,
                    command=command,
                    style=style,
                    padx=18,
                    pady=8,
                ).pack(side=tk.LEFT, padx=(0, 8))
            ModernButton(footer, text=_("Close"), command=win.destroy, padx=22, pady=8).pack(side=tk.RIGHT)
            win.bind("<Escape>", lambda _event: win.destroy())
        except Exception as exc:
            log.warning("Could not show non-blocking report '%s': %s", title, exc)

    def _check_all_links(self):
        """Check all links - non-blocking with cancel support"""
        if requests is None:
            messagebox.showerror(
                _("Link Check Unavailable"),
                _("The requests package is required before link checks can run."),
                parent=self.root
            )
            self._set_status("Link checking is unavailable")
            return
        
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        
        if not bookmarks:
            self._set_status("Add bookmarks before checking links")
            self._toast("Import or add bookmarks before running a link check", "info")
            return
        
        # Create progress frame with cancel button
        theme = get_theme()
        self._link_check_cancelled = False
        
        progress_frame = tk.Frame(self.status_bar, bg=theme.bg_dark)
        progress_frame.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        
        progress_label = tk.Label(
            progress_frame, text=_("Checking links…"), bg=theme.bg_dark,
            fg=theme.text_muted, font=FONTS.small()
        )
        progress_label.pack(side=tk.LEFT, padx=5)
        
        progress_bar = tk.Frame(progress_frame, bg=theme.bg_tertiary, height=8, width=200)
        progress_bar.pack(side=tk.LEFT, padx=5)
        progress_bar.pack_propagate(False)
        
        progress_fill = tk.Frame(progress_bar, bg=theme.accent_primary, height=8)
        progress_fill.place(x=0, y=0, relheight=1.0, relwidth=0)
        
        cancel_btn = tk.Label(
            progress_frame, text=_("✕ Cancel"), bg=theme.accent_error, fg=readable_text_on(theme.accent_error),
            font=FONTS.small(), padx=8, pady=2, cursor="hand2"
        )
        cancel_btn.pack(side=tk.LEFT, padx=10)
        
        def cancel_check():
            self._link_check_cancelled = True
            cancel_btn.configure(text=_("Cancelling…"), bg=theme.text_muted)

        make_keyboard_activatable(cancel_btn, cancel_check, accessible_name=_("Cancel"))
        Tooltip(cancel_btn, "Cancel Link Check")
        
        self._set_status("Checking links…")
        
        import threading

        from bookmark_organizer_pro.services.dead_link_scanner import (
            CONFIRM_BROKEN_HOURS,
            OFFLINE_HOST_LIMIT,
            DeadLinkScanner,
        )

        total = len(bookmarks)
        # The scanner reports counts; the UI only mirrors its latest snapshot.
        latest = {
            "done": 0, "broken": 0, "rate_limited": 0, "unconfirmed": 0,
            "no_answer": 0, "sign_in": 0, "changed": 0, "skipped": 0, "offline": False,
        }

        def _apply_progress(snapshot):
            latest.update(snapshot)
            done, broken = latest["done"], latest["broken"]
            progress_fill.place(relwidth=(done / total) if total else 1.0)
            progress_label.configure(text=format_message(
                'Checked {value_0}/{value_1} - {value_2} broken',
                value_0=done, value_1=total, value_2=broken,
            ))
            # Checkpoint periodically so a crash mid-scan does not throw away
            # every verdict gathered so far.
            if done and done % 20 == 0:
                self.bookmark_manager.save_bookmarks()

        def _on_progress(progress):
            snapshot = {
                "done": progress.done, "broken": progress.broken,
                "rate_limited": progress.rate_limited, "unconfirmed": progress.unconfirmed,
                "no_answer": progress.no_answer, "sign_in": progress.sign_in,
                "changed": progress.changed,
                "skipped": len(progress.skipped), "offline": progress.offline,
            }
            self._post_to_ui(lambda: _apply_progress(snapshot))

        def _worker():
            # A host that answers 429/503 is rate limiting us, not dead, so the
            # scanner owns this check: it caps per-host concurrency, honours
            # Retry-After, and leaves is_valid alone when a host never answers.
            scanner = DeadLinkScanner(get_bookmarks=lambda: bookmarks)
            try:
                scanner.scan_now(
                    progress_callback=_on_progress,
                    should_cancel=lambda: self._link_check_cancelled,
                )
            except Exception:
                log.warning("Link check failed", exc_info=True)
            self._post_to_ui(_finish)

        def _finish():
            self.bookmark_manager.save_bookmarks()
            progress_frame.destroy()
            if latest["offline"]:
                self._set_status(_("Link check stopped because this PC looks offline"))
                self._refresh_all()
                self._show_toast(format_message(
                    "The first {count} sites didn't answer, so this PC looks offline. "
                    "The check stopped and no links were changed.",
                    count=OFFLINE_HOST_LIMIT,
                ), "warning")
                return
            broken = latest["broken"]
            rate_limited = latest["rate_limited"]
            status = "Cancelled" if self._link_check_cancelled else "Complete"
            self._set_status(format_plural(
                "{status}: Found {broken} broken link",
                "{status}: Found {broken} broken links",
                broken, status=status, broken=broken,
            ))
            self._refresh_all()
            if self._link_check_cancelled:
                return
            checked = format_plural(
                "Checked {checked} link, found {broken} broken",
                "Checked {checked} links, found {broken} broken",
                latest["done"], checked=latest["done"], broken=broken,
            )
            parts = [checked]
            if latest["unconfirmed"]:
                parts.append(format_plural(
                    "{count} failed for the first time and counts as broken only if "
                    "it fails again {hours} hours later",
                    "{count} failed for the first time and count as broken only if "
                    "they fail again {hours} hours later",
                    latest["unconfirmed"], count=latest["unconfirmed"],
                    hours=CONFIRM_BROKEN_HOURS,
                ))
            if latest["no_answer"]:
                parts.append(format_plural(
                    "{count} site didn't answer and was left unchanged",
                    "{count} sites didn't answer and were left unchanged",
                    latest["no_answer"], count=latest["no_answer"],
                ))
            if latest["sign_in"]:
                parts.append(format_plural(
                    "{count} needs you to sign in",
                    "{count} need you to sign in",
                    latest["sign_in"], count=latest["sign_in"],
                ))
            if latest["changed"]:
                parts.append(format_plural(
                    "{count} page has changed since you saved it and is listed for review",
                    "{count} pages have changed since you saved them and are listed for review",
                    latest["changed"], count=latest["changed"],
                ))
            if latest["skipped"]:
                parts.append(format_plural(
                    "{count} private, intranet or skipped site wasn't checked",
                    "{count} private, intranet or skipped sites weren't checked",
                    latest["skipped"], count=latest["skipped"],
                ))
            if rate_limited:
                parts.append(format_plural(
                    "{limited} host rate limited and left unchanged",
                    "{limited} hosts rate limited and left unchanged",
                    rate_limited, limited=rate_limited,
                ))
            trouble = broken or latest["unconfirmed"] or latest["no_answer"] or rate_limited
            self._show_toast("; ".join(parts), "warning" if trouble else "success")

        threading.Thread(target=_worker, daemon=True).start()

    def _view_dead_links(self):
        """Open the workspace for links that failed a check."""
        DeadLinksDialog(
            self.root,
            self.bookmark_manager,
            command_stack=self.command_stack,
            review=self._show_cleanup_review_dialog,
            create_safepoint=self._create_maintenance_safepoint,
            post_to_ui=self._post_to_ui,
            on_change=self._refresh_all,
        )

