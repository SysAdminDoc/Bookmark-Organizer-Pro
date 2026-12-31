"""Library data actions for the app coordinator."""

from __future__ import annotations

import json
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from bookmark_organizer_pro.commands import BulkCategorizeCommand, FieldChangesCommand
from bookmark_organizer_pro.constants import DATA_DIR
from bookmark_organizer_pro.core.category_manager import get_category_icon
from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Category
from bookmark_organizer_pro.services.recovery_bundle import (
    create_verified_bundle,
    restore_checkpoints,
    restore_recovery_bundle,
)
from bookmark_organizer_pro.services.settings_store import load_settings, update_settings
from bookmark_organizer_pro.ui.archive_storage import ArchiveStorageDialog
from bookmark_organizer_pro.ui.foundation import FONTS, format_size, readable_text_on
from bookmark_organizer_pro.ui.full_backup import FullRestoreDialog
from bookmark_organizer_pro.ui.organization_rules import OrganizationRulesDialog
from bookmark_organizer_pro.ui.management_dialogs import (
    CategoryManagementDialog,
    CustomFaviconDialog,
)
from bookmark_organizer_pro.ui.trash import TrashDialog
from bookmark_organizer_pro.ui.tk_interactions import make_keyboard_activatable
from bookmark_organizer_pro.ui.widgets import Tooltip, get_theme


class ToolsDataMixin:
    """Trash, saved-copy storage, folder and category cleanup, bulk categorizing,
    category import, favicons, full backup and restore, and the SQLite move."""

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

    def _undo_last_restore(self):
        """Open the newest restore checkpoint in Restore Everything."""
        checkpoints = restore_checkpoints()
        if not checkpoints:
            message = _("There's no restore to undo yet. Each restore saves a checkpoint first.")
            self._set_status(message)
            self._toast(message, "info")
            return None
        return self._restore_everything(str(checkpoints[0]))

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
            on_change=self._refresh_all, rename_category=self._rename_category_everywhere,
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

    def _open_organization_rules(self):
        """Open the previewable organization-rules workspace."""
        OrganizationRulesDialog(self.root, self.bookmark_manager)
