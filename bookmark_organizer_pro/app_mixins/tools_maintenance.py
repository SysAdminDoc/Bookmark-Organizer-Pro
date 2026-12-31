"""Library maintenance actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk

from bookmark_organizer_pro.commands import AddressChangesCommand, FieldChangesCommand
from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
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
from bookmark_organizer_pro.ui.foundation import FONTS
from bookmark_organizer_pro.ui.tk_interactions import accessible
from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
from bookmark_organizer_pro.ui.widgets import ModernButton, apply_window_chrome, get_theme


class ToolsMaintenanceMixin:
    """Safepoints and the cleanup review, duplicate and tag cleanup, address
    repair, and the library doctor."""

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
            command = AddressChangesCommand(
                self.bookmark_manager,
                chosen,
                label=format_plural(
                    "Changed {count} address", "Changed {count} addresses", len(chosen), count=len(chosen),
                ),
            )

            def outcome() -> str:
                # Known only once the command has checked each change again.
                changed = len(command.after)
                text = format_plural(
                    "Changed {count} address", "Changed {count} addresses", changed, count=changed,
                )
                command.label = text
                for bookmark_id, url, reason in command.skipped:
                    log.info("Address change skipped at apply for bookmark %s (%s): %s", bookmark_id, url, reason)
                if command.skipped:
                    text += ". " + format_plural(
                        "Skipped {count} because its new address was taken or the bookmark "
                        "changed after the preview",
                        "Skipped {count} because their new address was taken or the bookmark "
                        "changed after the preview",
                        len(command.skipped), count=len(command.skipped),
                    )
                return text

            if not self._run_undoable(command, outcome):
                return CleanupApplyResult(
                    _("The addresses weren't changed. The status bar says why."), retryable=True,
                )
            return format_message(
                "{message}. Undo it from the toast, or restore the safepoint from this dialog or Tools.",
                message=outcome(),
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
