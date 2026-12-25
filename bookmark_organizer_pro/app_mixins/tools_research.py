"""Reading and research actions for the app coordinator."""

from __future__ import annotations

from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.services.settings_store import load_settings
from bookmark_organizer_pro.services.snapshot import SnapshotArchiver, SnapshotFailureStore
from bookmark_organizer_pro.ui.graph_view import GraphViewDialog
from bookmark_organizer_pro.ui.read_later_queue import ReadLaterQueueDialog
from bookmark_organizer_pro.ui.widget_runtime import _open_external_url
from bookmark_organizer_pro.ui.widgets import AnalyticsDashboard


class ToolsResearchMixin:
    """Scheduled saved copies and their failures, the read-later queue, the
    reader, analytics and the graph view."""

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

    def _show_read_later_queue(self):
        """Open the dedicated Read Later queue workflow."""
        ReadLaterQueueDialog(
            self.root,
            bookmark_manager=self.bookmark_manager,
            on_changed=self._refresh_all,
            on_open_url=_open_external_url,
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

    def _show_analytics(self):
        """Show full analytics"""
        AnalyticsDashboard(self.root, self.bookmark_manager)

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
