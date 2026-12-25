"""Tools menu actions for the app coordinator."""

from __future__ import annotations

import json
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from bookmark_organizer_pro.i18n import format_message, format_plural

try:
                from bookmark_organizer_pro.services.egress import public_egress as requests
except ImportError:  # pragma: no cover - optional runtime dependency
    requests = None

from bookmark_organizer_pro.commands import BulkCategorizeCommand, FieldChangesCommand
from bookmark_organizer_pro.constants import DATA_DIR
from bookmark_organizer_pro.core.category_manager import get_category_icon
from bookmark_organizer_pro.i18n import _
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Category
from bookmark_organizer_pro.services.favicons import (
    FAVICON_PROXY_NONE,
    FAVICON_PROXY_PROVIDERS,
    FaviconPrivacyPolicy,
    save_favicon_policy,
)
from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager
from bookmark_organizer_pro.services.recovery_bundle import create_verified_bundle, restore_recovery_bundle
from bookmark_organizer_pro.services.settings_store import load_settings, update_settings
from bookmark_organizer_pro.services.snapshot import (
    HIDE_CONSENT_OVERLAYS_SETTING,
    SnapshotArchiver,
    SnapshotFailureStore,
    consent_overlays_hidden,
)
from bookmark_organizer_pro.ui.archive_storage import ArchiveStorageDialog
from bookmark_organizer_pro.ui.cleanup_review import (
                CleanupApplyResult,
                CleanupReviewDialog,
                build_address_change_review_groups,
                build_hybrid_duplicate_review_groups,
                build_tag_lint_review_groups,
                build_tracking_cleanup_review_groups,
                build_url_duplicate_review_groups,
                tracking_cleanup_group_key,
)
from bookmark_organizer_pro.ui.feedback import ToastNotification
from bookmark_organizer_pro.ui.foundation import FONTS, format_size, readable_text_on
from bookmark_organizer_pro.ui.full_backup import FullRestoreDialog
from bookmark_organizer_pro.ui.graph_view import GraphViewDialog
from bookmark_organizer_pro.ui.dead_links import DeadLinksDialog
from bookmark_organizer_pro.ui.organization_rules import OrganizationRulesDialog
from bookmark_organizer_pro.ui.management_dialogs import (
    CategoryManagementDialog,
    CredentialSecurityDialog,
    CustomFaviconDialog,
)
from bookmark_organizer_pro.ui.read_later_queue import ReadLaterQueueDialog
from bookmark_organizer_pro.ui.trash import TrashDialog
from bookmark_organizer_pro.ui.tk_interactions import accessible, make_keyboard_activatable
from bookmark_organizer_pro.ui.treeview import (
                accessible_list_mode_enabled,
                save_accessible_list_mode,
)
from bookmark_organizer_pro.ui.widget_runtime import _open_external_url
from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width
from bookmark_organizer_pro.ui.widgets import (
                AnalyticsDashboard,
                ModernButton,
                ThemeSelectorDialog,
                Tooltip,
                apply_window_chrome,
                get_theme,
)


class ToolsActionsMixin:
    """Tools menu, maintenance, and utility actions used by the app coordinator."""

    def _show_trash(self):
        """Open the persistent Trash workspace."""
        TrashDialog(
            self.root,
            self.bookmark_manager,
            on_change=self._refresh_all,
        )

    def _show_archive_storage(self):
        """Open the workspace that shows what saved copies use and frees it."""
        chosen = load_settings().get("archive_package_dir")
        ArchiveStorageDialog(
            self.root,
            self.bookmark_manager,
            package_dir=(
                Path(chosen) if isinstance(chosen, str) and chosen
                else self.bookmark_manager.filepath.parent / "backups" / "archive"
            ),
            save_package_dir=lambda folder: update_settings({"archive_package_dir": str(folder)}),
            post_to_ui=self._post_to_ui,
            on_change=self._refresh_all,
        )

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
        menu.add_command(label=_("Manage Categories"), command=self._show_category_manager)
        menu.add_separator()
        menu.add_command(label=_("Flatten All Folders"), command=self._flatten_all_folders)
        menu.add_command(label=_("Clear All Tags"), command=self._clear_all_tags)
        menu.add_separator()
        menu.add_command(label=_("Backup Now"), command=self._backup_now)
        menu.add_command(label=_("Back Up Everything…"), command=self._back_up_everything)
        menu.add_command(label=_("Restore Everything…"), command=self._restore_everything)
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

    def _schedule_selected_snapshots(self):
        """Add the current selection to the persisted snapshot schedule."""
        bookmark_ids = [
            int(bookmark_id)
            for bookmark_id in (getattr(self, "selected_bookmarks", []) or [])
            if bookmark_id is not None
        ]
        if not bookmark_ids:
            self._show_toast(_("Select one or more bookmarks first."), "info")
            return
        scheduler = self._ensure_snapshot_scheduler()
        if scheduler is None:
            self._show_toast(_("Scheduled snapshots could not be initialized."), "error")
            return
        for bookmark_id in bookmark_ids:
            scheduler.add(bookmark_id)
        settings = load_settings()
        try:
            interval = int(
                settings.get("auto_snapshot_interval_hours", scheduler.interval_hours)
                or scheduler.interval_hours
            )
        except (TypeError, ValueError):
            interval = scheduler.interval_hours
        if not self._set_snapshot_schedule_preferences(True, interval):
            return
        self._set_status(format_plural(
            "Scheduled {count} bookmark for automatic snapshots",
            "Scheduled {count} bookmarks for automatic snapshots",
            len(bookmark_ids),
            count=len(bookmark_ids),
        ))
        self._show_toast(
            format_plural(
                "Scheduled {count} bookmark", "Scheduled {count} bookmarks",
                len(bookmark_ids), count=len(bookmark_ids),
            ),
            "success",
        )

    def _unschedule_selected_snapshots(self):
        """Remove the current selection from the persisted snapshot schedule."""
        bookmark_ids = [
            int(bookmark_id)
            for bookmark_id in (getattr(self, "selected_bookmarks", []) or [])
            if bookmark_id is not None
        ]
        if not bookmark_ids:
            self._show_toast(_("Select one or more bookmarks first."), "info")
            return
        scheduler = self._ensure_snapshot_scheduler()
        if scheduler is None:
            self._show_toast(_("Scheduled snapshots could not be initialized."), "error")
            return
        removed = 0
        for bookmark_id in bookmark_ids:
            if scheduler.is_scheduled(bookmark_id):
                removed += 1
            scheduler.remove(bookmark_id)
        if not scheduler.list_scheduled():
            scheduler.stop()
        self._set_status(format_plural(
            "Removed {count} scheduled snapshot",
            "Removed {count} scheduled snapshots",
            removed, count=removed,
        ))
        self._show_toast(
            format_plural(
                "Removed {count} scheduled snapshot",
                "Removed {count} scheduled snapshots",
                removed, count=removed,
            ),
            "success",
        )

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

    def _begin_maintenance_workflow(self) -> None:
        self._last_maintenance_safepoint = ""
        self._maintenance_safepoint_locked = False

    def _create_maintenance_safepoint(self, label: str) -> str | None:
        existing = getattr(self, "_last_maintenance_safepoint", "")
        if existing and getattr(self, "_maintenance_safepoint_locked", False):
            return existing
        try:
            create_safepoint = getattr(self.bookmark_manager, "create_safepoint", None)
            if not create_safepoint:
                raise RuntimeError("bookmark storage does not support safepoints")
            safepoint = create_safepoint(label)
            if not safepoint:
                raise RuntimeError("safepoint was not created")
            self._last_maintenance_safepoint = safepoint
            self._maintenance_safepoint_locked = True
            return safepoint
        except Exception as exc:
            log.warning("Maintenance safepoint failed before %s: %s", label, exc)
            self._set_status(format_message(
                "{label} skipped: recovery safepoint unavailable",
                label=label.replace("-", " ").title(),
            ))
            self._toast("Could not create a recovery safepoint; no changes were made", "error")
            return None

    def _restore_last_maintenance_safepoint(self) -> bool:
        safepoint = getattr(self, "_last_maintenance_safepoint", "")
        if not safepoint:
            self._set_status("No maintenance safepoint is available yet")
            self._toast("No maintenance safepoint is available yet", "info")
            return False

        try:
            if self.bookmark_manager.restore_backup(safepoint):
                self._last_maintenance_safepoint = ""
                self._maintenance_safepoint_locked = False
                self._refresh_all()
                self._set_status("Restored the last maintenance safepoint")
                self._toast("Restored the last maintenance safepoint", "success")
                return True
        except Exception as exc:
            log.exception("Failed to restore maintenance safepoint %s", safepoint)
            self._set_status(format_message(
                "Maintenance safepoint restore failed: {error}", error=exc,
            ))
            self._toast("Maintenance safepoint restore failed; see logs", "error")
            return False

        self._set_status("Maintenance safepoint restore failed")
        self._toast("Maintenance safepoint restore failed; see logs", "error")
        return False

    def _show_cleanup_review_dialog(self, title: str, intro: str, groups, on_apply):
        self._begin_maintenance_workflow()
        return CleanupReviewDialog(
            self.root,
            title=title,
            intro=intro,
            groups=groups,
            on_apply=on_apply,
            on_restore=self._restore_last_maintenance_safepoint,
        )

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

    # ── Bulk cleanup ─────────────────────────────────────────────────

    def _flatten_all_folders(self):
        """Move every bookmark to a flat 'Uncategorized / Needs Review' category."""
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        if not bookmarks:
            self._show_toast("No bookmarks to flatten", "info")
            return

        categorized = [bm for bm in bookmarks if bm.category and bm.category != "Uncategorized / Needs Review"]
        if not categorized:
            self._show_toast("All bookmarks are already uncategorized", "info")
            return

        self._begin_maintenance_workflow()
        if not self._create_maintenance_safepoint("flatten-folders"):
            return

        message = format_plural(
            "Moved {count} bookmark out of folders",
            "Moved {count} bookmarks out of folders",
            len(categorized), count=len(categorized),
        )
        self._run_undoable(
            FieldChangesCommand(
                self.bookmark_manager,
                {
                    bm.id: {"category": "Uncategorized / Needs Review", "parent_category": ""}
                    for bm in categorized
                },
                label=message,
            ),
            message,
        )

    def _clear_all_categories(self):
        """Reset every bookmark's category to 'Uncategorized / Needs Review'."""
        self._flatten_all_folders()

    def _clear_all_tags(self):
        """Strip tags from all bookmarks (or selected, if any are selected)."""
        if self.selected_bookmarks:
            targets = [self.bookmark_manager.get_bookmark(bid) for bid in self.selected_bookmarks]
            targets = [bm for bm in targets if bm]
        else:
            targets = self.bookmark_manager.get_all_bookmarks()

        if not targets:
            self._show_toast("No bookmarks to clear tags from", "info")
            return

        tagged = [bm for bm in targets if bm.tags or bm.ai_tags]
        if not tagged:
            self._show_toast("No tags to clear", "info")
            return

        self._begin_maintenance_workflow()
        if not self._create_maintenance_safepoint("clear-tags"):
            return

        message = format_plural(
            "Cleared tags from {count} bookmark",
            "Cleared tags from {count} bookmarks",
            len(tagged), count=len(tagged),
        )
        self._run_undoable(
            FieldChangesCommand(
                self.bookmark_manager,
                {bm.id: {"tags": [], "ai_tags": []} for bm in tagged},
                label=message,
            ),
            message,
        )

    def _organize_selected(self):
        """Auto-categorize + tag selected bookmarks using the pattern engine."""
        if not self.selected_bookmarks:
            self._show_toast("Select bookmarks first", "info")
            return

        changes = []
        for bm_id in self.selected_bookmarks:
            bm = self.bookmark_manager.get_bookmark(bm_id)
            if not bm:
                continue
            new_cat = self.category_manager.categorize_url(bm.url, bm.title)
            if new_cat != bm.category:
                changes.append((bm.id, bm.category, new_cat))
        total = len(self.selected_bookmarks)
        message = format_plural(
            "Re-categorized {changed} of {total} bookmark",
            "Re-categorized {changed} of {total} bookmarks",
            total, changed=len(changes), total=total,
        )
        if not changes:
            self._set_status(message)
            self._show_toast(message, "info")
            return
        self._run_undoable(BulkCategorizeCommand(self.bookmark_manager, changes), message)

    def _categorize_all_bookmarks(self):
        """Reprocess all bookmarks and categorize them based on category patterns - non-blocking"""
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        
        if not bookmarks:
            self._set_status("Add bookmarks before categorizing")
            self._toast("Import or add bookmarks before running categorization", "info")
            return

        self._begin_maintenance_workflow()
        if not self._create_maintenance_safepoint("categorize-all"):
            return
        
        # Create progress display
        theme = get_theme()
        self._cat_cancelled = False
        
        progress_frame = tk.Frame(self.status_bar, bg=theme.bg_dark)
        progress_frame.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        
        progress_label = tk.Label(
            progress_frame, text=_("Categorizing…"), bg=theme.bg_dark,
            fg=theme.text_primary, font=FONTS.small()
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
        make_keyboard_activatable(cancel_btn, lambda: setattr(self, '_cat_cancelled', True), accessible_name=_("Cancel"))
        Tooltip(cancel_btn, "Cancel Categorization")
        
        # Categorize in batches using after() for UI responsiveness
        self._cat_index = 0
        self._cat_changed = 0
        self._cat_unchanged = 0
        self._cat_bookmarks = bookmarks
        
        def process_batch():
            if self._cat_cancelled or self._cat_index >= len(self._cat_bookmarks):
                # Done or cancelled
                progress_frame.destroy()
                self.bookmark_manager.save_bookmarks()
                self._refresh_all()
                
                if self._cat_cancelled:
                    self._set_status(format_plural(
                        "Cancelled. Changed {count} bookmark.",
                        "Cancelled. Changed {count} bookmarks.",
                        self._cat_changed, count=self._cat_changed,
                    ))
                    self._toast(format_plural(
                        "Categorization cancelled after {count} change",
                        "Categorization cancelled after {count} changes",
                        self._cat_changed, count=self._cat_changed,
                    ), "warning")
                else:
                    self._set_status(format_plural(
                        "Categorized {count} bookmark", "Categorized {count} bookmarks",
                        self._cat_changed, count=self._cat_changed,
                    ))
                    self._toast(format_plural(
                        "Categorized {count} bookmark; {unchanged} unchanged",
                        "Categorized {count} bookmarks; {unchanged} unchanged",
                        self._cat_changed,
                        count=self._cat_changed, unchanged=self._cat_unchanged,
                    ), "success")
                return
            
            # Process batch of 20
            batch_end = min(self._cat_index + 20, len(self._cat_bookmarks))
            for i in range(self._cat_index, batch_end):
                bm = self._cat_bookmarks[i]
                old_cat = bm.category
                new_cat = self.category_manager.categorize_url(bm.url, bm.title)
                
                if new_cat != old_cat:
                    bm.category = new_cat
                    self._cat_changed += 1
                else:
                    self._cat_unchanged += 1
            
            self._cat_index = batch_end
            
            # Update progress
            progress = self._cat_index / len(self._cat_bookmarks)
            progress_fill.place(relwidth=progress)
            progress_label.configure(text=format_message('Categorizing: {value_0}/{value_1} ({value_2} changed)', value_0=self._cat_index, value_1=len(self._cat_bookmarks), value_2=self._cat_changed))
            
            # Schedule next batch
            self.root.after(10, process_batch)
        
        # Start processing
        self.root.after(100, process_batch)

    def _import_categories_file(self):
        """Import categories from a JSON file"""
        filepath = filedialog.askopenfilename(
            title=_("Select Categories JSON File"),
            filetypes=[("JSON Files", "*.json"), ("All Files", "*.*")]
        )
        
        if not filepath:
            return
        
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                categories_data = json.load(f)
            
            if not isinstance(categories_data, dict):
                messagebox.showerror(
                    _("Categories Import Failed"),
                    _("The selected file is not a categories JSON object. Choose a file whose top level contains category names."),
                    parent=self.root
                )
                return
            
            # Merge with existing categories
            imported = 0
            updated = 0
            for cat_name, patterns in categories_data.items():
                patterns_list = patterns if isinstance(patterns, list) else []
                
                if cat_name not in self.category_manager.categories:
                    # Create new Category object
                    new_cat = Category(
                        name=cat_name,
                        patterns=patterns_list,
                        icon=get_category_icon(cat_name)
                    )
                    self.category_manager.categories[cat_name] = new_cat
                    imported += 1
                else:
                    # Merge patterns into existing category
                    existing_cat = self.category_manager.categories[cat_name]
                    if hasattr(existing_cat, 'patterns'):
                        for p in patterns_list:
                            if p not in existing_cat.patterns:
                                existing_cat.patterns.append(p)
                        updated += 1
            
            # Rebuild pattern engine and save
            self.category_manager._rebuild_patterns()
            self.category_manager.save_categories()
            self._refresh_category_list()
            
            self._set_status(format_plural(
                "Imported {imported} category, updated {updated}",
                "Imported {imported} categories, updated {updated}",
                imported, imported=imported, updated=updated,
            ))
            self._toast(format_plural(
                "Imported {imported} category; updated {updated}; total {total}",
                "Imported {imported} categories; updated {updated}; total {total}",
                imported, imported=imported, updated=updated,
                total=len(self.category_manager.categories),
            ), "success")
            
        except json.JSONDecodeError as e:
            messagebox.showerror(
                _("Categories Import Failed"),
                format_message('The selected file is not valid JSON.\n\n{value_0}', value_0=e),
                parent=self.root
            )
        except Exception as e:
            log.warning("Categories import failed", exc_info=True)
            messagebox.showerror(
                _("Categories Import Failed"),
                format_message('Categories could not be imported.\n\n{value_0}', value_0=e),
                parent=self.root
            )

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

    def _find_duplicates(self, by_final_address: bool = False):
        """Find URL duplicates and open an actionable review queue.

        ``by_final_address`` groups links by where they redirect, as the link
        check recorded it, so a moved page's old and new addresses meet.
        """
        dupes = self.bookmark_manager.find_duplicates(by_final_address=by_final_address)

        if not dupes:
            self._show_toast("No duplicate bookmarks found", "success")
            return

        review_groups = build_url_duplicate_review_groups(dupes)
        group_map = {}
        for index, (_canonical_url, bookmarks) in enumerate(sorted(dupes.items()), 1):
            clean = [bm for bm in bookmarks if bm and bm.id is not None]
            if len(clean) > 1:
                group_map[f"url:{index}:{clean[0].id}"] = clean

        def _apply(selected_keys):
            selected = [group_map[key] for key in selected_keys if key in group_map]
            total = sum(max(len(group) - 1, 0) for group in selected)
            if total <= 0:
                return "No duplicate groups selected."
            if not self._create_maintenance_safepoint("remove-duplicates"):
                return CleanupApplyResult(
                    "No changes made because a recovery safepoint could not be created.",
                    retryable=True,
                )
            removed = 0
            for group in selected:
                for bm in list(group)[1:]:
                    if self.bookmark_manager.delete_bookmark(bm.id):
                        removed += 1
            if removed:
                self.bookmark_manager.save_bookmarks()
                self._refresh_all()
            self._set_status(format_plural(
                "Removed {count} duplicate; restore available from Tools",
                "Removed {count} duplicates; restore available from Tools",
                removed, count=removed,
            ))
            self._toast(format_plural(
                "Removed {count} duplicate bookmark; safepoint ready",
                "Removed {count} duplicate bookmarks; safepoint ready",
                removed, count=removed,
            ), "success")
            return format_plural(
                "Removed {count} duplicate bookmark. Restore is available from this dialog or Tools.",
                "Removed {count} duplicate bookmarks. Restore is available from this dialog or Tools.",
                removed, count=removed,
            )

        self._show_cleanup_review_dialog(
            "Duplicate Review",
            _("Select groups of links that end at the same address to remove. The first "
              "bookmark in each group is kept.")
            if by_final_address
            else "Select URL duplicate groups to remove. The first bookmark in each group is kept.",
            review_groups,
            _apply,
        )

    def _smart_duplicate_scan(self):
        """Run the 3-pass hybrid duplicate detector and show grouped results."""
        import threading
        category = getattr(self, "current_category", "") or ""
        if category:
            self._set_status(format_message(
                "Scanning {collection} for duplicates (URL + SimHash + semantic)...",
                collection=category,
            ))
        else:
            self._set_status("Scanning for duplicates (URL + SimHash + semantic)...")

        def _run():
            try:
                from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector
                if category:
                    bms = self.bookmark_manager.get_bookmarks_by_category(category)
                else:
                    bms = self.bookmark_manager.get_all_bookmarks()
                detector = HybridDuplicateDetector()
                report = detector.detect(bms)
                self._post_to_ui(lambda: self._show_dup_results(report))
            except Exception as exc:
                msg = str(exc)
                self._post_to_ui(lambda: self._set_status(format_message(
                    "Duplicate scan failed: {error}", error=msg,
                )))

        threading.Thread(target=_run, daemon=True).start()

    def _show_dup_results(self, report):
        raw_groups = list(getattr(report, "groups", report or []))
        truncated = bool(getattr(report, "truncated", False))
        coverage = getattr(report, "coverage_summary", None)
        coverage_text = coverage() if callable(coverage) else ""
        scope = getattr(self, "current_category", "") or ""
        if not raw_groups:
            if truncated:
                self._show_toast(_("No duplicates among the bookmarks that were compared"), "info")
            else:
                self._show_toast(_("No duplicates found"), "success")
            self._set_status(
                format_message("Smart duplicate scan complete: 0 groups in {scope}. {coverage}",
                               scope=scope or "the whole library",
                               coverage=coverage_text).strip()
                if coverage_text else "Smart duplicate scan complete: 0 groups"
            )
            return

        bookmarks_by_id = {bm.id: bm for bm in self.bookmark_manager.get_all_bookmarks() if bm.id is not None}
        review_groups = build_hybrid_duplicate_review_groups(report, bookmarks_by_id)
        if not review_groups:
            if truncated:
                self._show_toast(_("No actionable duplicates among the bookmarks that were compared"), "info")
            else:
                self._show_toast(_("No actionable duplicates found"), "success")
            self._set_status(
                format_message("Smart duplicate scan complete: 0 actionable groups in {scope}. {coverage}",
                               scope=scope or "the whole library",
                               coverage=coverage_text).strip()
                if coverage_text else "Smart duplicate scan complete: 0 actionable groups"
            )
            return

        review_keys = {group.key for group in review_groups}
        detector_groups_by_key = {}
        for index, group in enumerate(raw_groups, 1):
            ids = [int(bookmark_id) for bookmark_id in getattr(group, "bookmark_ids", [])]
            if len(ids) <= 1:
                continue
            canonical_id = int(getattr(group, "canonical_id", ids[0]))
            key = f"hybrid:{index}:{canonical_id}"
            if key in review_keys:
                detector_groups_by_key[key] = group

        def _apply(selected_keys):
            selected = [detector_groups_by_key[key] for key in selected_keys if key in detector_groups_by_key]
            total = sum(max(len(getattr(group, "bookmark_ids", [])) - 1, 0) for group in selected)
            if total <= 0:
                return "No smart duplicate groups selected."
            if not self._create_maintenance_safepoint("smart-duplicates"):
                return CleanupApplyResult(
                    "No changes made because a recovery safepoint could not be created.",
                    retryable=True,
                )
            removed = 0
            for group in selected:
                ids = [int(bookmark_id) for bookmark_id in getattr(group, "bookmark_ids", [])]
                canonical_id = int(getattr(group, "canonical_id", ids[0]))
                for bookmark_id in ids:
                    if bookmark_id == canonical_id:
                        continue
                    if self.bookmark_manager.delete_bookmark(bookmark_id):
                        removed += 1
            if removed:
                self.bookmark_manager.save_bookmarks()
                self._refresh_all()
            self._set_status(format_message(
                "Smart duplicates: removed {count}; restore available from Tools", count=removed,
            ))
            self._toast(format_plural(
                "Removed {count} smart duplicate bookmark; safepoint ready",
                "Removed {count} smart duplicate bookmarks; safepoint ready",
                removed, count=removed,
            ), "success")
            return format_plural(
                "Removed {count} duplicate bookmark. Restore is available from this dialog or Tools.",
                "Removed {count} duplicate bookmarks. Restore is available from this dialog or Tools.",
                removed, count=removed,
            )

        total = sum(len(getattr(group, "bookmark_ids", [])) - 1 for group in raw_groups)
        self._show_cleanup_review_dialog(
            "Smart Duplicate Review",
            " ".join(part for part in (
                format_message("Scope: {collection}.", collection=scope) if scope else "",
                format_message(
                    "Found {groups} and {extras}.",
                    groups=format_plural(
                        "{count} group", "{count} groups",
                        len(review_groups), count=len(review_groups),
                    ),
                    extras=format_plural(
                        "{count} extra bookmark", "{count} extra bookmarks", total, count=total,
                    ),
                ),
                coverage_text,
                _("Select only the groups you want to apply."),
            ) if part),
            review_groups,
            _apply,
        )

    def _lint_tags_gui(self):
        """Run the tag linter and show suggested merges."""
        import threading
        self._set_status("Linting tags...")

        def _run():
            try:
                from bookmark_organizer_pro.services.tag_linter import TagLinter
                bms = self.bookmark_manager.get_all_bookmarks()
                linter = TagLinter()
                suggestions = linter.lint(bms)
                self._post_to_ui(lambda: self._show_lint_results(suggestions))
            except Exception as exc:
                msg = str(exc)
                self._post_to_ui(lambda: self._set_status(format_message(
                    "Tag lint failed: {error}", error=msg,
                )))

        threading.Thread(target=_run, daemon=True).start()

    def _show_lint_results(self, report):
        suggestions = list(getattr(report, "suggestions", report or []))
        if not suggestions:
            self._show_toast("Tags are clean - no issues found", "success")
            self._set_status("Tag lint complete: 0 issues")
            return

        review_groups = build_tag_lint_review_groups(report)
        if not review_groups:
            self._show_toast("No actionable tag issues found", "success")
            self._set_status("Tag lint complete: 0 actionable issues")
            return

        review_keys = {group.key for group in review_groups}
        suggestion_by_key = {}
        for index, suggestion in enumerate(suggestions, 1):
            if isinstance(suggestion, dict):
                canonical = str(suggestion.get("canonical", "") or "")
            else:
                canonical = str(getattr(suggestion, "canonical", "") or "")
            key = f"tag:{index}:{canonical}"
            if key in review_keys:
                suggestion_by_key[key] = suggestion

        def _apply(selected_keys):
            selected = [suggestion_by_key[key] for key in selected_keys if key in suggestion_by_key]
            if not selected:
                return "No tag lint groups selected."
            if not self._create_maintenance_safepoint("lint-tags"):
                return CleanupApplyResult(
                    "No changes made because a recovery safepoint could not be created.",
                    retryable=True,
                )
            try:
                from bookmark_organizer_pro.services.tag_linter import TagLinter
                bms = self.bookmark_manager.get_all_bookmarks()
                linter = TagLinter()
                applied = linter.apply(bms, selected)
                if applied:
                    self.bookmark_manager.save_bookmarks()
                    self._refresh_all()
                self._set_status(format_plural(
                    "Tag lint: applied {count} merge; restore available from Tools",
                    "Tag lint: applied {count} merges; restore available from Tools",
                    applied, count=applied,
                ))
                self._toast(format_plural(
                    "Applied {count} tag merge; safepoint ready",
                    "Applied {count} tag merges; safepoint ready",
                    applied, count=applied,
                ), "success")
                return format_plural(
                    "Applied {count} tag merge. Restore is available from this dialog or Tools.",
                    "Applied {count} tag merges. Restore is available from this dialog or Tools.",
                    applied, count=applied,
                )
            except Exception as exc:
                detail = format_message("Tag lint apply failed: {error}", error=exc)
                self._set_status(detail)
                return detail

        self._show_cleanup_review_dialog(
            "Tag Cleanup Review",
            format_plural(
                "Found {count} tag issue group. Select the merges to apply.",
                "Found {count} tag issue groups. Select the merges to apply.",
                len(review_groups), count=len(review_groups),
            ),
            review_groups,
            _apply,
        )

    def _show_read_later_queue(self):
        """Open the dedicated Read Later queue workflow."""
        ReadLaterQueueDialog(
            self.root,
            bookmark_manager=self.bookmark_manager,
            on_changed=self._refresh_all,
            on_open_url=_open_external_url,
        )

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

    def _view_snapshot_failures(self):
        """Show recoverable snapshot backend failures."""
        records = SnapshotFailureStore().list_failures()
        if not records:
            self._set_status("No snapshot failures on file")
            self._toast("No snapshot failures on file", "success")
            return

        retryable = sum(1 for record in records if record.retry_eligible)
        lines = [
            format_plural(
                "{count} failed snapshot on file; {retryable} retryable.",
                "{count} failed snapshots on file; {retryable} retryable.",
                len(records), count=len(records), retryable=retryable,
            ) + "\n"
        ]
        for record in records[:20]:
            title = record.title or record.url or "Untitled bookmark"
            lines.append(f"- {title[:70]}")
            lines.append(f"  URL: {record.url[:90]}")
            lines.append(f"  Failed: {record.failed_at or 'unknown'}")
            lines.append(f"  Retry: {'yes' if record.retry_eligible else 'no'}")
            if record.attempts:
                lines.append("  Backend attempts:")
                for attempt in record.attempts:
                    lines.append(f"    - {attempt.backend}: {attempt.message[:120]}")
            else:
                lines.append(f"  Reason: {record.error[:160]}")
            if record.retry_count:
                lines.append(f"  Retry attempt: {record.retry_count}")
            if record.next_retry_at:
                lines.append(f"  Next retry after: {record.next_retry_at}")
            lines.append("")
        if len(records) > 20:
            lines.append(format_plural(
                "... and {count} more failure", "... and {count} more failures",
                len(records) - 20, count=len(records) - 20,
            ))

        self._show_nonblocking_report(
            "Snapshot Failure Report",
            lines,
            format_plural(
                "Snapshot failures: {count} saved record",
                "Snapshot failures: {count} saved records",
                len(records), count=len(records),
            ),
            format_plural(
                "Loaded {count} snapshot failure record",
                "Loaded {count} snapshot failure records",
                len(records), count=len(records),
            ),
            actions=[
                ("Retry Failed", self._retry_snapshot_failures, "primary"),
                ("Clear Reports", self._clear_snapshot_failures, "danger"),
            ],
        )

    def _retry_snapshot_failures(self):
        """Retry retryable snapshot failure reports."""
        store = SnapshotFailureStore()
        records = [record for record in store.list_failures() if record.retry_eligible]
        if not records:
            self._set_status("No retryable snapshot failures")
            self._toast("No retryable snapshot failures", "info")
            return

        bookmarks = self.bookmark_manager.get_all_bookmarks()
        by_id = {bm.id: bm for bm in bookmarks if bm.id is not None}
        by_url = {bm.url: bm for bm in bookmarks if bm.url}
        archiver = SnapshotArchiver(failure_store=store)
        success = 0
        failed = 0
        skipped = 0

        self._set_status(format_plural(
            "Retrying {count} failed snapshot...",
            "Retrying {count} failed snapshots...",
            len(records), count=len(records),
        ))
        for record in records:
            bookmark = by_id.get(record.bookmark_id) if record.bookmark_id is not None else None
            if bookmark is None:
                bookmark = by_url.get(record.url)
            if bookmark is None:
                skipped += 1
                continue
            ok, _msg = archiver.snapshot(bookmark)
            if ok:
                success += 1
            else:
                failed += 1

        if success:
            self.bookmark_manager.save_bookmarks()
            self._refresh_all()
        self._set_status(format_message(
            "Snapshot retry complete: {success} fixed, {failed} still failing, {skipped} missing",
            success=success, failed=failed, skipped=skipped,
        ))
        style = "success" if success and failed == 0 else "info"
        self._toast(format_message(
            "Snapshot retry complete: {success} fixed, {failed} failed, {skipped} skipped",
            success=success, failed=failed, skipped=skipped,
        ), style)

    def _clear_snapshot_failures(self):
        """Clear saved snapshot failure reports."""
        cleared = SnapshotFailureStore().clear_all()
        self._refresh_all()
        cleared_label = format_plural(
            "Cleared {count} snapshot failure report",
            "Cleared {count} snapshot failure reports",
            cleared, count=cleared,
        )
        self._set_status(cleared_label)
        self._toast(cleared_label, "success")

    def _clean_urls(self):
        """Show every address that would change, then clean the sites picked."""
        changes = self.bookmark_manager.preview_tracking_cleanup()
        if not changes:
            self._set_status(_("No tracking parameters to clean"))
            self._toast(_("No tracking parameters to clean"), "success")
            return
        groups = build_tracking_cleanup_review_groups(changes)
        by_group: dict[str, list] = {}
        for change in changes:
            by_group.setdefault(tracking_cleanup_group_key(change[1]), []).append(change)

        def _apply(selected_keys):
            selected = [change for key in selected_keys for change in by_group.get(key, [])]
            if not selected:
                return _("No sites selected.")
            if not self._create_maintenance_safepoint("clean-tracking-params"):
                return CleanupApplyResult(
                    _("No changes made because a recovery safepoint could not be created."),
                    retryable=True,
                )
            count = self.bookmark_manager.clean_tracking_params(selected)
            self._refresh_all()
            self._set_status(format_plural(
                "Cleaned {count} link; restore available from Tools",
                "Cleaned {count} links; restore available from Tools",
                count, count=count,
            ))
            self._toast(format_plural(
                "Cleaned {count} link; safepoint ready",
                "Cleaned {count} links; safepoint ready",
                count, count=count,
            ), "success")
            return format_plural(
                "Cleaned {count} link. Restore is available from this dialog or Tools.",
                "Cleaned {count} links. Restore is available from this dialog or Tools.",
                count, count=count,
            )

        self._show_cleanup_review_dialog(
            _("Clean Tracking Parameters"),
            _("Each address below loses only the parameters named beside it. "
              "Pick the sites to clean. A safepoint is made first."),
            groups,
            _apply,
        )

    # ── Address repair ───────────────────────────────────────────────

    def _review_address_changes(self, title: str, intro: str, changes, skipped, label: str):
        """Show planned address changes for review, then apply the chosen ones."""
        for bookmark_id, url, reason in skipped:
            log.info("Address change skipped for bookmark %s (%s): %s", bookmark_id, url, reason)
        if skipped:
            intro = intro + " " + format_plural(
                "{count} bookmark was left alone because its new address is taken or invalid.",
                "{count} bookmarks were left alone because their new address is taken or invalid.",
                len(skipped), count=len(skipped),
            )
        if not changes:
            message = _("No bookmark addresses need changing.")
            self._set_status(message)
            self._toast(message, "info")
            return
        groups, members = build_address_change_review_groups(changes)

        def _apply(selected_keys):
            chosen = [change for key in selected_keys for change in members.get(key, [])]
            if not chosen:
                return _("No address changes selected.")
            if not self._create_maintenance_safepoint(label):
                return CleanupApplyResult(
                    _("No changes made because a recovery safepoint could not be created."),
                    retryable=True,
                )
            message = format_plural(
                "Changed {count} address", "Changed {count} addresses", len(chosen), count=len(chosen),
            )
            command = FieldChangesCommand(
                self.bookmark_manager,
                {bookmark_id: {"url": new_url} for bookmark_id, _old, new_url in chosen},
                label=message,
            )
            if not self._run_undoable(command, message):
                return CleanupApplyResult(
                    _("The addresses weren't changed. The status bar says why."), retryable=True,
                )
            return format_message(
                "{message}. Undo it from the toast, or restore the safepoint from this dialog or Tools.",
                message=message,
            )

        self._show_cleanup_review_dialog(title, intro, groups, _apply)

    def _replace_address_part(self):
        """Ask for a host or address start to replace, then preview every match."""
        root = getattr(self, "root", None)
        theme = get_theme()
        win = tk.Toplevel(root)
        win.title(_("Replace Site Address"))
        win.configure(bg=theme.bg_primary)
        win.transient(root)
        apply_window_chrome(win)
        apply_screen_aware_geometry(win, 560, 300)

        tk.Label(
            win, text=_("Replace a site's address in every bookmark"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.subtitle(bold=True),
        ).pack(anchor="w", padx=18, pady=(16, 8))
        mode_var = tk.StringVar(value="host")
        modes = tk.Frame(win, bg=theme.bg_primary)
        modes.pack(fill=tk.X, padx=18)
        for value, text in (("host", _("Host name")), ("prefix", _("Start of the address"))):
            accessible(tk.Radiobutton(
                modes, text=text, variable=mode_var, value=value, bg=theme.bg_primary,
                fg=theme.text_primary, selectcolor=theme.bg_secondary,
                activebackground=theme.bg_primary, activeforeground=theme.text_primary,
            ), text).pack(side=tk.LEFT, padx=(0, 14))
        entries = {}
        for key, text in (("find", _("Replace")), ("replace", _("With"))):
            row = tk.Frame(win, bg=theme.bg_primary)
            row.pack(fill=tk.X, padx=18, pady=(10, 0))
            tk.Label(row, text=text, width=10, anchor="w", bg=theme.bg_primary,
                     fg=theme.text_secondary, font=FONTS.small(bold=True)).pack(side=tk.LEFT)
            entry = accessible(tk.Entry(
                row, bg=theme.bg_secondary, fg=theme.text_primary,
                insertbackground=theme.text_primary, bd=0, highlightthickness=1,
                highlightbackground=theme.border_muted, highlightcolor=theme.border_active,
            ), text)
            entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
            entries[key] = entry
        error = tk.Label(win, text="", bg=theme.bg_primary, fg=theme.accent_error,
                         font=FONTS.small(), anchor="w")
        error.pack(fill=tk.X, padx=18, pady=(8, 0))

        def preview(_event=None):
            find = entries["find"].get().strip()
            replace = entries["replace"].get().strip()
            if not find or not replace:
                error.configure(text=_("Fill in both addresses first."))
                return
            prefix = mode_var.get() == "prefix"
            changes, skipped = self.bookmark_manager.plan_address_rewrite(find, replace, prefix=prefix)
            win.destroy()
            self._review_address_changes(
                _("Replace Site Address"),
                format_message("Bookmarks on {find} move to {replace}.", find=find, replace=replace),
                changes, skipped, "replace-address",
            )

        footer = tk.Frame(win, bg=theme.bg_primary)
        footer.pack(fill=tk.X, padx=18, pady=16)
        ModernButton(footer, text=_("Preview"), command=preview, style="primary",
                     padx=18, pady=8).pack(side=tk.LEFT)
        ModernButton(footer, text=_("Close"), command=win.destroy, padx=18, pady=8).pack(side=tk.RIGHT)
        for entry in entries.values():
            entry.bind("<Return>", preview)
        win.bind("<Escape>", lambda _event: win.destroy())
        entries["find"].focus_set()

    def _upgrade_links_to_https(self):
        """Try the https form of every http:// link off the UI thread, then preview."""
        import threading

        plain = [bm for bm in self.bookmark_manager.get_all_bookmarks()
                 if bm.url.lower().startswith("http://")]
        if not plain:
            message = _("Every bookmark already uses https.")
            self._set_status(message)
            self._toast(message, "info")
            return
        self._set_status(format_plural(
            "Trying https for {count} link...", "Trying https for {count} links...",
            len(plain), count=len(plain),
        ))

        def _run():
            try:
                changes, skipped = self.bookmark_manager.plan_https_upgrades()
            except Exception as exc:
                log.exception("The https check failed")
                failure = format_message("The https check failed: {error}", error=exc)
                self._post_to_ui(lambda: (self._set_status(failure), self._toast(failure, "error")))
                return
            self._post_to_ui(lambda: self._review_address_changes(
                _("Move Links to HTTPS"),
                format_plural(
                    "{count} plain http link answers over https. Pick the ones to switch.",
                    "{count} plain http links answer over https. Pick the ones to switch.",
                    len(changes), count=len(changes),
                ),
                changes, skipped, "upgrade-https",
            ))

        threading.Thread(target=_run, name="https-upgrade-check", daemon=True).start()

    # ── Library doctor ───────────────────────────────────────────────

    def _open_library_doctor(self):
        """Check the library's files and records off the UI thread, then show the report."""
        import threading

        from bookmark_organizer_pro.services.library_doctor import examine_library

        self._set_status(_("Checking saved files, dead-link records and backups..."))

        def _run():
            try:
                report = examine_library(self.bookmark_manager)
            except Exception as exc:
                log.exception("Library doctor failed")
                failure = format_message("The library check failed: {error}", error=exc)
                self._post_to_ui(lambda: (self._set_status(failure), self._toast(failure, "error")))
                return
            self._post_to_ui(lambda: self._show_library_doctor(report))

        threading.Thread(target=_run, name="library-doctor", daemon=True).start()

    def _show_library_doctor(self, report):
        status = format_plural(
            "Library check found {count} problem", "Library check found {count} problems",
            report.problem_count, count=report.problem_count,
        )
        actions = []
        if report.problem_count:
            actions.append((_("Fix these"), lambda: self._fix_library_doctor(report), "primary"))
        self._show_nonblocking_report(_("Library Doctor"), report.lines(), status, actions=actions)

    def _fix_library_doctor(self, report):
        """Clear missing paths as one undoable step after a safepoint, then move files aside."""
        import threading

        from bookmark_organizer_pro.services.library_doctor import (
            fix_files_and_records,
            missing_file_changes,
        )

        changes = missing_file_changes(report)
        if changes:
            self._begin_maintenance_workflow()
            if not self._create_maintenance_safepoint("library-doctor"):
                return
            cleared = sum(len(fields) for fields in changes.values())
            message = format_plural(
                "Cleared {count} missing file path", "Cleared {count} missing file paths",
                cleared, count=cleared,
            )
            if not self._run_undoable(FieldChangesCommand(self.bookmark_manager, changes, label=message), message):
                return

        def _run():
            try:
                result = fix_files_and_records(self.bookmark_manager, report)
            except Exception as exc:
                log.exception("Library doctor fix failed")
                failure = format_message("The library fix failed: {error}", error=exc)
                self._post_to_ui(lambda: (self._set_status(failure), self._toast(failure, "error")))
                return
            for error in result.errors:
                log.warning("Library doctor fix: %s", error)
            parts = []
            if result.moved_files:
                parts.append(format_plural(
                    "Moved {count} file into {folder}.", "Moved {count} files into {folder}.",
                    result.moved_files, count=result.moved_files, folder=result.holding_folder,
                ))
            if result.dropped_dead_links:
                parts.append(format_plural(
                    "Dropped {count} old dead-link record after copying the file into {folder}.",
                    "Dropped {count} old dead-link records after copying the file into {folder}.",
                    result.dropped_dead_links, count=result.dropped_dead_links, folder=result.holding_folder,
                ))
            if result.errors:
                parts.append(format_plural(
                    "Couldn't fix {count} item. The log has the details.",
                    "Couldn't fix {count} items. The log has the details.",
                    len(result.errors), count=len(result.errors),
                ))
            summary = " ".join(parts) or _("Library Doctor fix finished.")
            style = "error" if result.errors else "success"
            self._post_to_ui(lambda: (self._set_status(summary), self._toast(summary, style)))

        threading.Thread(target=_run, name="library-doctor-fix", daemon=True).start()

    def _show_analytics(self):
        """Show full analytics"""
        AnalyticsDashboard(self.root, self.bookmark_manager)

    def _backup_now(self):
        """Create backup"""
        backup_dir = DATA_DIR / "backups"
        backup_dir.mkdir(exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filepath = backup_dir / f"backup_{timestamp}.json"
        
        self.bookmark_manager.export_json(str(filepath))
        self._set_status(format_message("Backup saved to {path}", path=filepath.name))

    def _back_up_everything(self, destination: str | None = None):
        """Write a full backup, the same bundle bop recovery-bundle create makes."""
        if destination is None:
            destination = filedialog.asksaveasfilename(
                parent=self.root,
                title=_("Back Up Everything"),
                defaultextension=".zip",
                initialfile=f"bookmark-organizer-backup-{datetime.now():%Y%m%d-%H%M}.zip",
                filetypes=[(_("Backup files"), "*.zip")],
            )
        if not destination:
            return
        self._set_status(_("Backing up everything…"))

        def worker() -> None:
            try:
                created, report = create_verified_bundle(destination)
            except Exception as exc:
                log.warning("Full backup failed", exc_info=True)
                failure = format_message("The backup wasn't made: {error}", error=exc)
                self._post_to_ui(lambda: self._finish_full_backup(failure, False))
                return
            if report.valid:
                message = format_message(
                    "Backed up everything to {name}: {files}, {size}.",
                    name=created.name,
                    files=format_plural("{count} file", "{count} files", report.file_count, count=report.file_count),
                    size=format_size(report.total_bytes),
                )
            else:
                message = format_message(
                    "The backup at {name} didn't check out: {error}",
                    name=created.name, error="; ".join(report.errors),
                )
            self._post_to_ui(lambda: self._finish_full_backup(message, report.valid))

        threading.Thread(target=worker, name="full-backup", daemon=True).start()

    def _finish_full_backup(self, message: str, succeeded: bool) -> None:
        self._set_status(message)
        self._toast(message, "success" if succeeded else "error")

    def _restore_everything(self, bundle_path: str | None = None):
        """Show a full backup's dry run, then restore it if asked."""
        if bundle_path is None:
            bundle_path = filedialog.askopenfilename(
                parent=self.root,
                title=_("Restore Everything"),
                filetypes=[(_("Backup files"), "*.zip"), (_("All files"), "*.*")],
            )
        if not bundle_path:
            return None
        return FullRestoreDialog(
            self.root,
            bundle_path,
            preview=lambda path: restore_recovery_bundle(path, dry_run=True),
            apply=self.bookmark_manager.install_recovery_bundle,
            post_to_ui=self._post_to_ui,
            on_restored=self._after_full_restore,
        )

    def _after_full_restore(self, result) -> None:
        self._refresh_all()
        message = format_plural(
            "Restored {count} bookmark from the backup. Restart the app to load its "
            "settings, flows and rules too.",
            "Restored {count} bookmarks from the backup. Restart the app to load its "
            "settings, flows and rules too.",
            result.restored_count,
            count=result.restored_count,
        )
        self._set_status(message)
        self._toast(message, "success")

    def _clear_favicon_cache(self):
        """Clear favicon cache"""
        self.favicon_manager.clear_cache()
        self._refresh_all()
        self._set_status("Favicon cache cleared")
        self._toast("Favicon cache cleared; icons will refresh as needed", "success")

    def _redownload_all_favicons(self):
        """Redownload all favicons"""
        if not self.favicon_manager.enabled:
            self._set_status(_("Site icon fetching is disabled"))
            self._toast(
                _("Enable Show and fetch site icons in Settings before downloading icons"),
                "info",
            )
            return
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        if not bookmarks:
            self._set_status("Add bookmarks before fetching favicons")
            self._toast("Import or add bookmarks before downloading favicons", "info")
            return

        self._set_status("Redownloading all favicons...")
        self._toast(format_plural(
            "Redownloading favicons for {count} bookmark",
            "Redownloading favicons for {count} bookmarks",
            len(bookmarks), count=len(bookmarks),
        ), "info")
        self.favicon_manager.redownload_all_favicons(bookmarks)

    def _redownload_missing_favicons(self):
        """Redownload only missing favicons"""
        if not self.favicon_manager.enabled:
            self._set_status(_("Site icon fetching is disabled"))
            self._toast(
                _("Enable Show and fetch site icons in Settings before downloading icons"),
                "info",
            )
            return
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        if not bookmarks:
            self._set_status("Add bookmarks before fetching favicons")
            self._toast("Import or add bookmarks before downloading favicons", "info")
            return
        
        # Count missing
        missing_count = sum(1 for bm in bookmarks if not self.favicon_manager.get_cached(bm.domain))
        failed_count = len(self.favicon_manager.get_failed_domains())
        if missing_count == 0 and failed_count == 0:
            self._set_status("Favicons are up to date")
            self._toast("Every bookmark already has a cached favicon", "success")
            return

        self._set_status("Redownloading missing favicons...")
        self._toast(format_message(
            "Retrying {missing} and {failed}",
            missing=format_plural(
                "{count} missing favicon", "{count} missing favicons",
                missing_count, count=missing_count,
            ),
            failed=format_plural(
                "{count} failed domain", "{count} failed domains",
                failed_count, count=failed_count,
            ),
        ), "info")
        self.favicon_manager.redownload_missing_favicons(bookmarks)

    def _show_category_manager(self):
        """Show category management dialog"""
        CategoryManagementDialog(
            self.root, self.category_manager, self.bookmark_manager,
            on_change=self._refresh_all
        )

    def _show_custom_favicon_dialog(self):
        """Show custom favicon dialog for selected bookmark"""
        if not self.selected_bookmarks:
            self._set_status("Select one bookmark to customize its favicon")
            self._toast("Select one bookmark before choosing a custom favicon", "info")
            return
        
        bm_id = list(self.selected_bookmarks)[0]
        bookmark = self.bookmark_manager.get_bookmark(bm_id)
        if bookmark:
            CustomFaviconDialog(
                self.root, bookmark, self.bookmark_manager,
                on_update=self._refresh_all
            )

    def _migrate_to_sqlite(self):
        """Move the library into SQLite in the background and switch to it."""
        import threading

        manager = self.bookmark_manager
        if manager.storage_backend == "sqlite":
            self._set_status("Your library already uses SQLite")
            self._toast("Your library already uses SQLite", "info")
            return
        if getattr(self, "_moving_to_sqlite", False):
            self._set_status("The move to SQLite is still running")
            return
        count = len(manager.get_all_bookmarks())
        if not count:
            self._set_status("Add bookmarks before migrating to SQLite")
            self._toast("Add bookmarks before migrating to SQLite", "info")
            return

        self._moving_to_sqlite = True
        self._set_status("Migrating to SQLite...")
        self._toast(format_plural(
            "Migrating {count} bookmark to SQLite",
            "Migrating {count} bookmarks to SQLite",
            count, count=count,
        ), "info")

        def _worker():
            try:
                result = manager.move_to_sqlite()
            except Exception as exc:
                log.error(f"SQLite migration failed: {exc}", exc_info=True)
                error = exc
                self._post_to_ui(lambda: self._on_sqlite_migrate_error(error))
            else:
                self._post_to_ui(lambda: self._on_sqlite_migrate_done(result))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_sqlite_migrate_done(self, result):
        self._moving_to_sqlite = False
        self._refresh_all()
        migrated = format_plural(
            "Migrated {count} bookmark to SQLite", "Migrated {count} bookmarks to SQLite",
            result.count, count=result.count,
        )
        self._show_toast(migrated, "success")
        lines = [
            format_plural(
                "Checked {count} bookmark in the new file against your JSON library:",
                "Checked {count} bookmarks in the new file against your JSON library:",
                result.count, count=result.count,
            ),
            str(result.path),
            "",
            _("You're using it now, and it opens the next time you start."),
            _("The JSON file is still there as it was before the move. It won't be updated."),
        ]
        if result.replaced_backup:
            lines += [
                "",
                format_message(
                    "A SQLite file was already there. Its backup: {path}",
                    path=result.replaced_backup,
                ),
            ]
        self._show_nonblocking_report("Migration Complete", lines, migrated)

    def _on_sqlite_migrate_error(self, exc):
        self._moving_to_sqlite = False
        self._set_status("SQLite migration failed. Your JSON library is still in use.")
        messagebox.showerror(
            _("Migration Failed"),
            format_message(
                "Your library wasn't moved, and the JSON file is still in use.\n\n{reason}",
                reason=exc,
            ),
            parent=self.root,
        )

    def _open_reader_view(self):
        """Open the extracted-text reader for the first selected bookmark."""
        if not self.selected_bookmarks:
            self._set_status("Select one bookmark to open reader view")
            self._toast("Select one bookmark before opening reader view", "info")
            return
        bm_id = list(self.selected_bookmarks)[0]
        bookmark = self.bookmark_manager.get_bookmark(bm_id)
        if not bookmark:
            self._set_status("Selected bookmark was not found")
            return
        self._show_reader(bookmark)

    def _open_organization_rules(self):
        """Open the previewable organization-rules workspace."""
        OrganizationRulesDialog(self.root, self.bookmark_manager)

    def _open_graph_view(self):
        """Open the bookmark relationship graph."""
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        if not bookmarks:
            self._show_toast("No bookmarks to graph", "info")
            return
        GraphViewDialog(self.root, bookmarks, on_open_bookmark=self._open_bookmark)
        self._set_status(format_plural(
            "Graph opened with {count} bookmark",
            "Graph opened with {count} bookmarks",
            len(bookmarks), count=len(bookmarks),
        ))
