"""Tests for non-blocking maintenance and reversible cleanup flows."""

from __future__ import annotations

import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bookmark_organizer_pro.app_mixins.bookmarks import BookmarkViewMixin
from bookmark_organizer_pro.app_mixins.dashboard import DashboardActionsMixin
from bookmark_organizer_pro.app_mixins.filters import FilterActionsMixin
from bookmark_organizer_pro.app_mixins.lifecycle import LifecycleActionsMixin
from bookmark_organizer_pro.app_mixins.selection import SelectionActionsMixin
from bookmark_organizer_pro.app_mixins.tools import ToolsActionsMixin
from bookmark_organizer_pro.core import SQLiteMigration
from bookmark_organizer_pro.models.bookmark import Bookmark
from bookmark_organizer_pro.models.category import Category
from bookmark_organizer_pro.ui.cleanup_review import CleanupApplyResult, CleanupReviewDialog
from bookmark_organizer_pro.ui.management_dialogs import CategoryManagementDialog
from bookmark_organizer_pro.ui.treeview import (
    TABLE_PAGE_SIZE,
    PagedTableMixin,
    build_table_semantic_snapshot,
)


class FakeBookmarkManager:
    def __init__(self, bookmarks):
        self.bookmarks = list(bookmarks)
        self.created_safepoints = []
        self.restored_backups = []
        self.save_count = 0
        self.safepoint_response = None
        self.duplicates = {}

    def create_safepoint(self, label):
        self.created_safepoints.append(label)
        if self.safepoint_response is not None:
            return self.safepoint_response
        return f"safepoints/safepoint_{label}.json"

    def restore_backup(self, name):
        self.restored_backups.append(name)
        return True

    def get_all_bookmarks(self):
        return list(self.bookmarks)

    def get_bookmark(self, bookmark_id):
        return next((bm for bm in self.bookmarks if bm.id == bookmark_id), None)

    def get_bookmarks_by_category(self, category):
        return [bm for bm in self.bookmarks if bm.category == category]

    def update_bookmark(self, bookmark_or_id, **fields):
        if not fields:
            return bookmark_or_id
        bm = self.get_bookmark(bookmark_or_id)
        for name, value in fields.items():
            setattr(bm, name, value)
        self.save_count += 1
        return bm

    def save_bookmarks(self):
        self.save_count += 1

    def find_duplicates(self, **_options):
        return self.duplicates

    def delete_bookmark(self, bookmark_id):
        before = len(self.bookmarks)
        self.bookmarks = [bm for bm in self.bookmarks if bm.id != bookmark_id]
        return len(self.bookmarks) != before


class FakeCategoryManager:
    def __init__(self):
        self.categories = {
            "Dev": Category("Dev", patterns=["github.com"], icon="D"),
            "Uncategorized / Needs Review": Category("Uncategorized / Needs Review", icon="?"),
        }
        self.save_count = 0

    def save_categories(self):
        self.save_count += 1


class MaintenanceHarness(ToolsActionsMixin):
    def __init__(self, bookmarks):
        self.bookmark_manager = FakeBookmarkManager(bookmarks)
        self.category_manager = FakeCategoryManager()
        self.selected_bookmarks = set()
        self.statuses = []
        self.toasts = []
        self.refresh_count = 0
        self.root = object()
        self.review_dialogs = []

    def _set_status(self, message):
        self.statuses.append(message)

    def _show_toast(self, message, style="info"):
        self.toasts.append((style, message))

    def _refresh_all(self):
        self.refresh_count += 1

    def _run_undoable(self, command, message, refresh=None):
        command.execute()
        self.undoable = command
        (refresh or self._refresh_all)()
        self._set_status(message)
        return True

    def _show_cleanup_review_dialog(self, title, intro, groups, on_apply):
        self.review_dialogs.append({
            "title": title,
            "intro": intro,
            "groups": list(groups),
            "on_apply": on_apply,
        })


def _nested_library(tmp):
    """Real category and bookmark stores: Work, with Python under it."""
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager

    categories = CategoryManager(filepath=Path(tmp) / "categories.json")
    categories.add_category("Work")
    categories.add_category("Python", parent="Work")
    manager = BookmarkManager(
        categories,
        TagManager(filepath=Path(tmp) / "tags.json"),
        filepath=Path(tmp) / "bookmarks.json",
        storage_backend="json",
    )
    with manager.batch():
        parent = manager.add_bookmark(Bookmark(id=None, url="https://work.example/", title="W", category="Work"))
        child = manager.add_bookmark(Bookmark(
            id=None, url="https://py.example/", title="P", category="Python", parent_category="Work",
        ))
    return categories, manager, parent.id, child.id


def bookmark(bookmark_id, url, category="Dev", tags=None, ai_tags=None):
    return Bookmark(
        id=bookmark_id,
        url=url,
        title=f"Bookmark {bookmark_id}",
        category=category,
        tags=tags or [],
        ai_tags=ai_tags or [],
    )


class TestMoveToSqlite(unittest.TestCase):
    def _run(self, move):
        app = MaintenanceHarness([bookmark(1, "https://example.com")])
        app.bookmark_manager.storage_backend = "json"
        app.bookmark_manager.move_to_sqlite = move
        posted, reports = queue.Queue(), []
        app._post_to_ui = posted.put
        app._show_nonblocking_report = lambda title, lines, status: reports.append(lines)
        with patch("bookmark_organizer_pro.app_mixins.tools.messagebox.showerror") as error:
            app._migrate_to_sqlite()
            app._migrate_to_sqlite()
            self.assertIn("still running", app.statuses[-1])
            posted.get(timeout=30)()
        self.assertTrue(posted.empty())
        self.assertFalse(app._moving_to_sqlite)
        return app, reports, error

    def test_the_move_runs_once_off_the_ui_thread_and_reports_the_backup(self):
        threads = []

        def move():
            threads.append(threading.current_thread())
            return SQLiteMigration(1, Path("library.sqlite"), "library_replaced.sqlite")

        app, reports, error = self._run(move)

        self.assertEqual(len(threads), 1)
        self.assertIsNot(threads[0], threading.main_thread())
        self.assertEqual(app.refresh_count, 1)
        self.assertEqual(app.toasts[-1], ("success", "Migrated 1 bookmark to SQLite"))
        self.assertIn("library_replaced.sqlite", reports[0][-1])
        error.assert_not_called()

    def test_a_failed_move_says_json_is_still_in_use(self):
        def move():
            raise OSError("disk full")

        app, reports, error = self._run(move)

        self.assertIn("still in use", app.statuses[-1])
        self.assertIn("disk full", error.call_args.args[1])
        self.assertEqual(reports, [])


class TestMaintenanceFlows(unittest.TestCase):
    def test_flatten_all_folders_creates_safepoint_without_confirmation(self):
        app = MaintenanceHarness([
            bookmark(1, "https://example.com", category="Dev"),
            bookmark(2, "https://review.example", category="Uncategorized / Needs Review"),
        ])

        with patch("bookmark_organizer_pro.app_mixins.tools.messagebox.askyesno") as ask:
            app._flatten_all_folders()

        ask.assert_not_called()
        self.assertEqual(["flatten-folders"], app.bookmark_manager.created_safepoints)
        self.assertEqual("Uncategorized / Needs Review", app.bookmark_manager.get_bookmark(1).category)
        self.assertEqual(1, app.bookmark_manager.save_count)
        self.assertEqual(1, app.refresh_count)
        self.assertTrue(app._last_maintenance_safepoint.endswith("flatten-folders.json"))

        safepoint = app._last_maintenance_safepoint
        self.assertTrue(app._restore_last_maintenance_safepoint())
        self.assertEqual([safepoint], app.bookmark_manager.restored_backups)
        self.assertEqual("", app._last_maintenance_safepoint)
        self.assertEqual(2, app.refresh_count)

    def test_first_maintenance_safepoint_is_stable_until_restore_or_new_workflow(self):
        app = MaintenanceHarness([bookmark(1, "https://example.com")])
        app._begin_maintenance_workflow()

        first = app._create_maintenance_safepoint("first")
        repeated = app._create_maintenance_safepoint("second")

        self.assertEqual(first, repeated)
        self.assertEqual(["first"], app.bookmark_manager.created_safepoints)
        self.assertTrue(app._restore_last_maintenance_safepoint())

        app._begin_maintenance_workflow()
        second = app._create_maintenance_safepoint("second")
        self.assertNotEqual(first, second)
        self.assertEqual(["first", "second"], app.bookmark_manager.created_safepoints)

    def test_cleanup_apply_disables_before_callback_and_is_single_use(self):
        class Value:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        class Button:
            def __init__(self):
                self.state = "normal"

            def set_state(self, state):
                self.state = state

        class Status:
            def __init__(self):
                self.value = ""

            def set(self, value):
                self.value = value

        dialog = CleanupReviewDialog.__new__(CleanupReviewDialog)
        dialog._vars = {"one": Value(True)}
        dialog.apply_button = Button()
        dialog.skip_button = Button()
        dialog._status_var = Status()
        dialog._apply_in_progress = False
        dialog._applied = False
        calls = []

        def apply(selected):
            calls.append((selected, dialog.apply_button.state))
            dialog._apply_selected()
            return "Applied once."

        dialog._on_apply = apply
        dialog._apply_selected()
        dialog._apply_selected()

        self.assertEqual([(["one"], "disabled")], calls)
        self.assertTrue(dialog._applied)
        self.assertFalse(dialog._vars["one"].get())
        self.assertEqual("disabled", dialog.apply_button.state)
        self.assertEqual("Applied once.", dialog._status_var.value)

    def test_cleanup_apply_reenables_only_for_explicit_safe_retry(self):
        class Value:
            def __init__(self):
                self.value = True

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        class Control:
            def __init__(self):
                self.value = ""

            def set_state(self, value):
                self.value = value

            def set(self, value):
                self.value = value

        dialog = CleanupReviewDialog.__new__(CleanupReviewDialog)
        dialog._vars = {"one": Value()}
        dialog.apply_button = Control()
        dialog.skip_button = Control()
        dialog._status_var = Control()
        dialog._apply_in_progress = False
        dialog._applied = False
        dialog._on_apply = lambda _selected: CleanupApplyResult("Safepoint unavailable.", retryable=True)

        dialog._apply_selected()

        self.assertFalse(dialog._applied)
        self.assertTrue(dialog._vars["one"].get())
        self.assertEqual("normal", dialog.apply_button.value)

        dialog._on_apply = lambda _selected: (_ for _ in ()).throw(OSError("write failed"))
        dialog._apply_selected()
        dialog._apply_selected()
        self.assertTrue(dialog._applied)
        self.assertEqual("disabled", dialog.apply_button.value)
        self.assertIn("Reopen this workflow", dialog._status_var.value)

    def test_clear_all_tags_aborts_when_safepoint_is_unavailable(self):
        app = MaintenanceHarness([
            bookmark(1, "https://example.com", tags=["python"], ai_tags=["docs"]),
        ])
        app.bookmark_manager.safepoint_response = ""

        app._clear_all_tags()

        bm = app.bookmark_manager.get_bookmark(1)
        self.assertEqual(["python"], bm.tags)
        self.assertEqual(["docs"], bm.ai_tags)
        self.assertEqual(0, app.bookmark_manager.save_count)
        self.assertEqual(0, app.refresh_count)

    def test_find_duplicates_opens_review_then_removes_selected_extras(self):
        first = bookmark(1, "https://example.com")
        duplicate = bookmark(2, "https://example.com")
        app = MaintenanceHarness([first, duplicate])
        app.bookmark_manager.duplicates = {"https://example.com": [first, duplicate]}

        with patch("bookmark_organizer_pro.app_mixins.tools.messagebox.askyesno") as ask:
            app._find_duplicates()

        ask.assert_not_called()
        self.assertEqual(1, len(app.review_dialogs))
        self.assertEqual("Duplicate Review", app.review_dialogs[0]["title"])
        self.assertEqual([1, 2], [bm.id for bm in app.bookmark_manager.bookmarks])
        self.assertEqual([], app.bookmark_manager.created_safepoints)

        group_key = app.review_dialogs[0]["groups"][0].key
        result = app.review_dialogs[0]["on_apply"]([group_key])

        self.assertIn("Removed 1 duplicate", result)
        self.assertEqual(["remove-duplicates"], app.bookmark_manager.created_safepoints)
        self.assertEqual([1], [bm.id for bm in app.bookmark_manager.bookmarks])
        self.assertEqual(1, app.bookmark_manager.save_count)
        self.assertEqual(1, app.refresh_count)

    def test_smart_duplicate_review_applies_selected_groups(self):
        from bookmark_organizer_pro.services.dup_hybrid import DuplicateGroup, DuplicateReport

        first = bookmark(1, "https://example.com/a")
        duplicate = bookmark(2, "https://mirror.example/a")
        app = MaintenanceHarness([first, duplicate])
        report = DuplicateReport(groups=[
            DuplicateGroup(method="simhash", canonical_id=1, bookmark_ids=[1, 2], confidence=0.85)
        ])

        app._show_dup_results(report)

        self.assertEqual(1, len(app.review_dialogs))
        self.assertEqual("Smart Duplicate Review", app.review_dialogs[0]["title"])
        group_key = app.review_dialogs[0]["groups"][0].key
        result = app.review_dialogs[0]["on_apply"]([group_key])

        self.assertIn("Removed 1 duplicate", result)
        self.assertEqual(["smart-duplicates"], app.bookmark_manager.created_safepoints)
        self.assertEqual([1], [bm.id for bm in app.bookmark_manager.bookmarks])
        self.assertEqual(1, app.bookmark_manager.save_count)
        self.assertEqual(1, app.refresh_count)

    def test_clean_tracking_parameters_previews_each_change_then_cleans_picked_sites(self):
        with tempfile.TemporaryDirectory() as tmp:
            _categories, manager, _parent, _child = _nested_library(tmp)
            with manager.batch():
                video = manager.add_bookmark(Bookmark(
                    id=None, url="https://www.youtube.com/watch?v=abc&si=share1", title="Video",
                ))
                item = manager.add_bookmark(Bookmark(
                    id=None, url="https://shop.example/item?id=7&utm_source=mail&flag", title="Item",
                ))
                repo = manager.add_bookmark(Bookmark(
                    id=None, url="https://github.com/o/r?ref=main", title="Repo",
                ))
            app = MaintenanceHarness([])
            app.bookmark_manager = manager

            app._clean_urls()

            [review] = app.review_dialogs
            self.assertEqual(
                [group.key for group in review["groups"]],
                ["tracking:shop.example", "tracking:youtube.com"],
            )
            items = {group.key: group.items for group in review["groups"]}
            self.assertEqual(
                items["tracking:shop.example"],
                (f"#{item.id} https://shop.example/item?id=7&flag (removes utm_source)",),
            )
            self.assertIn("(removes si)", items["tracking:youtube.com"][0])
            # Nothing is written while the preview is open.
            self.assertEqual(manager.get_bookmark(item.id).url, "https://shop.example/item?id=7&utm_source=mail&flag")

            result = review["on_apply"](["tracking:shop.example"])

            self.assertIn("Cleaned 1 link", result)
            self.assertEqual(manager.get_bookmark(item.id).url, "https://shop.example/item?id=7&flag")
            self.assertEqual(manager.get_bookmark(video.id).url, "https://www.youtube.com/watch?v=abc&si=share1")
            self.assertEqual(manager.get_bookmark(repo.id).url, "https://github.com/o/r?ref=main")
            self.assertTrue(app._last_maintenance_safepoint)

    def test_tag_lint_review_applies_selected_merges(self):
        from bookmark_organizer_pro.services.tag_linter import TagLinter

        first = bookmark(1, "https://example.com/a", tags=["Python"])
        second = bookmark(2, "https://example.com/b", tags=["python"])
        app = MaintenanceHarness([first, second])
        report = TagLinter().lint(app.bookmark_manager.get_all_bookmarks())

        app._show_lint_results(report)

        self.assertEqual(1, len(app.review_dialogs))
        self.assertEqual("Tag Cleanup Review", app.review_dialogs[0]["title"])
        group_key = app.review_dialogs[0]["groups"][0].key
        result = app.review_dialogs[0]["on_apply"]([group_key])

        self.assertIn("Applied 1 tag merge", result)
        self.assertEqual(["lint-tags"], app.bookmark_manager.created_safepoints)
        self.assertEqual([["Python"], ["Python"]], [bm.tags for bm in app.bookmark_manager.bookmarks])
        self.assertEqual(1, app.bookmark_manager.save_count)
        self.assertEqual(1, app.refresh_count)

    def test_category_delete_has_inline_restore_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            categories, manager, parent, child = _nested_library(tmp)
            dialog = CategoryManagementDialog.__new__(CategoryManagementDialog)
            dialog.bookmark_manager = manager
            dialog.category_manager = categories
            dialog.on_change = lambda: None
            dialog._last_deleted_category = None
            dialog._set_restore_button_state = lambda _state: None
            statuses = []
            dialog._set_status = statuses.append
            dialog._populate_categories = lambda: None

            with patch("bookmark_organizer_pro.ui.management_dialogs.messagebox.askyesno") as ask:
                dialog._delete_category("Work")

            ask.assert_not_called()
            self.assertNotIn("Work", categories.categories)
            self.assertEqual(
                {"Uncategorized / Needs Review"},
                {bm.category for bm in manager.get_all_bookmarks()},
            )
            self.assertIn("Restore Last Delete", statuses[-1])

            self.assertTrue(dialog._restore_last_deleted_category())
            self.assertIn("Work", categories.categories)
            # Each bookmark goes back where it was, the subcategory one included.
            self.assertEqual(
                ("Work", ("Python", "Work")),
                (manager.get_bookmark(parent).category,
                 (manager.get_bookmark(child).category, manager.get_bookmark(child).parent_category)),
            )
            self.assertIn("Restored", statuses[-1])

    def test_renaming_a_parent_keeps_its_subcategories_in_one_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            categories, manager, parent, child = _nested_library(tmp)

            with patch.object(manager.storage, "save", wraps=manager.storage.save) as saves:
                self.assertEqual((True, ""), manager.rename_category("Work", "Job"))

            self.assertEqual(1, saves.call_count)
            self.assertEqual("Job", manager.get_bookmark(parent).category)
            moved = manager.get_bookmark(child)
            self.assertEqual(("Python", "Job"), (moved.category, moved.parent_category))
            self.assertEqual("Job", categories.categories["Python"].parent)
            self.assertNotIn("Work", categories.categories)

            renamed, reason = manager.rename_category("Job", "Python")
            self.assertFalse(renamed)
            self.assertIn("already exists", reason)
            self.assertEqual("Job", manager.get_bookmark(parent).category)
            self.assertEqual(("Python", "Job"), (manager.get_bookmark(child).category,
                                                 manager.get_bookmark(child).parent_category))
            self.assertIn("Job", categories.categories)

    def test_a_rename_carries_into_rules_searches_and_collections_and_undoes_as_one(self):
        from bookmark_organizer_pro.commands import CommandStack
        from bookmark_organizer_pro.services.category_rename import RenameCategoryCommand
        from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService
        from bookmark_organizer_pro.services.saved_searches import SavedSearchStore
        from bookmark_organizer_pro.services.smart_collections import (
            SmartCollectionFilter, SmartCollectionManager,
        )

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(OrganizationRulesService, "RULES_FILE", Path(tmp) / "rules.json"), \
                patch.object(OrganizationRulesService, "LEGACY_RULES_FILE", Path(tmp) / "legacy.json"):
            categories, manager, parent, child = _nested_library(tmp)
            OrganizationRulesService(manager).add_rule({
                "name": "File docs",
                "conditions": [{"field": "category", "operator": "equals", "value": "work"}],
                "actions": [{"action": "set_category", "value": "Work"}, {"action": "add_tag", "value": "Work"}],
            })
            searches = SavedSearchStore(Path(tmp) / "searches.json")
            searches.add("Job docs", '-cat:Work OR (category:"Work") Workshop category:Workshop')
            searches.add("Other", "category:Play")
            collections = SmartCollectionManager(Path(tmp) / "collections.json")
            shelf = collections.create("Shelf", SmartCollectionFilter(categories=["work", "Play"]))

            stack = CommandStack()
            command = RenameCategoryCommand(
                manager, "Work", "Day Job",
                rules=lambda: OrganizationRulesService(manager),
                searches=lambda: searches, collections=lambda: collections,
            )
            stack.execute(command)

            self.assertEqual({"rules": 1, "searches": 1, "collections": 1}, command.counts)
            self.assertIn("1 rule, 1 saved search and 1 smart collection", command.summary())
            self.assertEqual(("Python", "Day Job"), (manager.get_bookmark(child).category,
                                                     manager.get_bookmark(child).parent_category))
            rule = OrganizationRulesService(manager).list_rules()[0]
            self.assertEqual("Day Job", rule.conditions[0]["value"])
            self.assertEqual(["Day Job", "Work"], [action["value"] for action in rule.actions])
            self.assertEqual(
                '-cat:"Day Job" OR (category:"Day Job") Workshop category:Workshop',
                searches.load().named("Job docs").query,
            )
            self.assertEqual("category:Play", searches.load().named("Other").query)
            self.assertEqual(["Day Job", "Play"], collections.get(shelf.id).filters.categories)

            stack.undo()

            self.assertEqual("Work", manager.get_bookmark(parent).category)
            self.assertEqual("Work", categories.categories["Python"].parent)
            rule = OrganizationRulesService(manager).list_rules()[0]
            self.assertEqual("work", rule.conditions[0]["value"])
            self.assertEqual(["Work", "Work"], [action["value"] for action in rule.actions])
            self.assertEqual(
                '-cat:Work OR (category:"Work") Workshop category:Workshop',
                searches.load().named("Job docs").query,
            )
            self.assertEqual(["work", "Play"], collections.get(shelf.id).filters.categories)

    def test_the_sidebar_delete_goes_through_recovery_and_can_be_undone(self):
        from bookmark_organizer_pro.app_mixins.categories import CategoryActionsMixin

        class Sidebar(CategoryActionsMixin):
            def __init__(self, category_manager, bookmark_manager):
                self.category_manager = category_manager
                self.bookmark_manager = bookmark_manager
                self.toasts, self.statuses = [], []

            def _refresh_category_list(self):
                pass

            _refresh_bookmark_list = _refresh_category_list

            def _show_toast(self, message, style="info"):
                self.toasts.append((style, message))

            def _set_status(self, message):
                self.statuses.append(message)

        class Menu:
            def __init__(self):
                self.labels = []

            def add_separator(self):
                pass

            def add_command(self, label, command):
                self.labels.append(label)

        with tempfile.TemporaryDirectory() as tmp:
            categories, manager, parent, child = _nested_library(tmp)
            sidebar = Sidebar(categories, manager)

            sidebar._delete_category_confirm("Work")
            self.assertNotIn("Work", categories.categories)
            self.assertIn("restore", sidebar.toasts[-1][1])
            menu = Menu()
            sidebar._add_restore_deleted_category_item(menu)
            self.assertEqual(["Restore Deleted Category 'Work'"], menu.labels)

            self.assertTrue(sidebar._restore_deleted_category())
            self.assertIn("Work", categories.categories)
            self.assertEqual("Work", manager.get_bookmark(parent).category)
            self.assertEqual("Python", manager.get_bookmark(child).category)


if __name__ == "__main__":
    unittest.main()


class TestDuplicateScanCoverage(unittest.TestCase):
    """The pairwise passes are capped, so a report must say what it did not compare."""

    def _detector(self, max_pairwise):
        from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector

        return HybridDuplicateDetector(max_pairwise=max_pairwise)

    def _distinct_library(self, count):
        return [bookmark(index, f"https://example-{index}.test/page-{index}") for index in range(1, count + 1)]

    def test_report_flags_the_records_the_cap_left_uncompared(self):
        library = self._distinct_library(10)

        report = self._detector(4).detect(library)

        self.assertTrue(report.truncated)
        self.assertEqual(10, report.library_size)
        self.assertEqual(4, report.pairwise_examined)
        self.assertEqual(6, report.pairwise_skipped)
        self.assertIn("Compared 4 of 10 bookmarks", report.coverage_summary())

    def test_the_same_library_reports_full_coverage_under_a_cap_that_fits(self):
        library = self._distinct_library(10)

        report = self._detector(10).detect(library)

        self.assertFalse(report.truncated)
        self.assertEqual(10, report.pairwise_examined)
        self.assertEqual(0, report.pairwise_skipped)
        self.assertEqual("Compared all 10 bookmarks.", report.coverage_summary())

    def test_url_duplicates_are_never_capped(self):
        library = self._distinct_library(8)
        library.append(bookmark(99, "https://example-1.test/page-1"))

        report = self._detector(1).detect(library)

        self.assertEqual(1, report.method_counts["url"])
        self.assertTrue(report.truncated)

    def test_empty_result_on_a_truncated_scan_does_not_claim_the_library_is_clean(self):
        from bookmark_organizer_pro.services.dup_hybrid import DuplicateReport

        report = DuplicateReport(
            method_counts={"url": 0, "simhash": 0, "embedding": 0},
            library_size=9,
            pairwise_examined=3,
            pairwise_skipped=6,
        )
        app = MaintenanceHarness([])

        app._show_dup_results(report)

        self.assertEqual(1, len(app.toasts))
        self.assertIn("were compared", app.toasts[0][1])
        self.assertIn("6 were not compared", app.statuses[-1])

    def test_empty_result_on_a_complete_scan_still_reads_as_clean(self):
        from bookmark_organizer_pro.services.dup_hybrid import DuplicateReport

        report = DuplicateReport(
            method_counts={"url": 0, "simhash": 0, "embedding": 0},
            library_size=9,
            pairwise_examined=9,
            pairwise_skipped=0,
        )
        app = MaintenanceHarness([])

        app._show_dup_results(report)

        self.assertEqual([("success", "No duplicates found")], app.toasts)
        self.assertIn("Compared all 9 bookmarks", app.statuses[-1])


class CountingBookmarkManager:
    """Counts full-library snapshots so a refresh cannot quietly take four."""

    def __init__(self, bookmarks):
        self._bookmarks = list(bookmarks)
        self.snapshot_calls = 0
        self.category_calls = 0

    def get_all_bookmarks(self):
        self.snapshot_calls += 1
        return list(self._bookmarks)

    def get_bookmarks_by_category(self, category, include_children=True):
        self.category_calls += 1
        return [
            bm for bm in self._bookmarks
            if bm.category == category
            or (include_children and bm.parent_category == category)
        ]


class RefreshHarness(BookmarkViewMixin):
    """Minimal stand-in for the app shell around the bookmark table."""

    def __init__(self, bookmarks):
        self.bookmark_manager = CountingBookmarkManager(bookmarks)
        self.tree = object()
        self.count_label = None
        self.current_category = ""
        self.search_query = ""
        self.quick_filter = None
        self.filter_button_parts = None
        self.populated = None
        self.collection_summaries = []

    def _refresh_filter_counts(self, library=None):
        self.filter_count_library = library

    def _set_collection_summary_visible(self, visible):
        pass

    def _refresh_collection_summary(self, **kwargs):
        self.collection_summaries.append(kwargs)

    def _populate_list_view(self, bookmarks):
        self.populated = list(bookmarks)


class TestBookmarkTableRefresh(unittest.TestCase):
    def _library(self):
        first = bookmark(1, "https://example.com/b", category="Dev")
        first.title = "beta"
        first.created_at = "2026-12-05T09:00:00"
        second = bookmark(2, "https://example.com/a", category="Dev")
        second.title = "Alpha"
        second.created_at = "2026-12-03T09:00:00"
        third = bookmark(3, "https://example.com/c", category="Ops")
        third.title = "charlie"
        third.created_at = "2026-11-01T09:00:00"
        third.is_pinned = True
        return [first, second, third]

    def test_a_refresh_takes_exactly_one_library_snapshot(self):
        app = RefreshHarness(self._library())

        app._refresh_bookmark_list()

        self.assertEqual(1, app.bookmark_manager.snapshot_calls)
        self.assertEqual(0, app.bookmark_manager.category_calls)

    def test_a_category_refresh_still_takes_exactly_one_snapshot(self):
        app = RefreshHarness(self._library())
        app.current_category = "Dev"

        app._refresh_bookmark_list()

        self.assertEqual(1, app.bookmark_manager.snapshot_calls)
        self.assertEqual(0, app.bookmark_manager.category_calls)
        self.assertEqual({"Alpha", "beta"}, {bm.title for bm in app.populated})

    def test_the_category_filter_matches_the_manager_it_replaced(self):
        library = self._library()
        library[0].parent_category = "Ops"
        app = RefreshHarness(library)
        app.current_category = "Ops"

        app._refresh_bookmark_list()

        expected = app.bookmark_manager.get_bookmarks_by_category("Ops")
        self.assertEqual({bm.id for bm in expected}, {bm.id for bm in app.populated})

    def test_filter_counts_reuse_the_snapshot_the_refresh_already_took(self):
        app = RefreshHarness(self._library())

        app._refresh_bookmark_list()

        self.assertEqual(3, len(app.filter_count_library))
        self.assertEqual(1, app.bookmark_manager.snapshot_calls)

    def test_pinned_first_then_newest_saved_first(self):
        app = RefreshHarness(self._library())

        app._refresh_bookmark_list()

        # beta was saved after Alpha, and charlie leads because it's pinned.
        self.assertEqual(["charlie", "beta", "Alpha"], [bm.title for bm in app.populated])

    def test_a_title_sort_orders_names_with_one_key_each(self):
        from bookmark_organizer_pro.app_mixins.bookmarks import _table_sort_value
        from bookmark_organizer_pro.i18n import collation_key
        from bookmark_organizer_pro.ui.treeview import TableRowSource

        shuffled = ["漢字", "Zebra", "Étude", "Strauss", "étude", "Straße", "Etude"]
        ordered = ["Etude", "étude", "Étude", "Straße", "Strauss", "Zebra", "漢字"]
        library = []
        for index, title in enumerate(shuffled, 1):
            library.append(bookmark(index, f"https://example.com/{index}"))
            library[-1].title = title
        source = TableRowSource(
            ((bm.id, bm) for bm in library),
            build_row=lambda _position, bm: bm.title,
            sort_value=_table_sort_value,
        )

        with patch("bookmark_organizer_pro.ui.treeview.collation_key", side_effect=collation_key) as key:
            source.sort("title")
        self.assertEqual(sorted(shuffled), sorted(call.args[0] for call in key.call_args_list))
        self.assertEqual(ordered, source.take(source.total))

    def test_the_sort_button_names_a_reversed_header_sort_by_its_real_order(self):
        """Clicking Saved twice sorts newest first; the button once said Oldest first."""
        from bookmark_organizer_pro.app_mixins.app_shell import AppShellMixin

        shown = []
        app = SimpleNamespace(
            sort_btn=SimpleNamespace(set_text=shown.append),
            LIBRARY_SORTS=AppShellMixin.LIBRARY_SORTS,
            HEADER_SORT_LABELS=AppShellMixin.HEADER_SORT_LABELS,
        )
        for state, expected in (
            (("saved", True), "Sort: Newest first"),
            (("saved", False), "Sort: Oldest first"),
            (("favorite", True), "Sort: Pinned first"),
            ((None, False), "Sort: Recently saved"),
        ):
            app.tree = SimpleNamespace(sort_state=lambda state=state: state)
            AppShellMixin._update_sort_label(app)
            self.assertEqual(expected, shown[-1])


class StandInRoot:
    """Collects after() callbacks so a test runs the Tk side by hand."""

    def __init__(self):
        self.pending = []

    def after(self, _ms, callback, *args):
        self.pending.append((callback, args))
        return f"after#{len(self.pending)}"

    def after_cancel(self, _after_id):
        pass

    def pump(self):
        ready, self.pending = self.pending, []
        for callback, args in ready:
            callback(*args)


class NLSearchHarness(FilterActionsMixin, RefreshHarness):
    """The table refresh plus the search mixin, on a stand-in Tk loop."""

    def __init__(self, bookmarks):
        from bookmark_organizer_pro.ui.infrastructure import NonBlockingTaskRunner, TkEventDispatcher

        super().__init__(bookmarks)
        self.root = StandInRoot()
        self.task_runner = NonBlockingTaskRunner(self.root, dispatcher=TkEventDispatcher(self.root))
        self.ai_config = SimpleNamespace(get_provider=lambda: "openai")
        self._nl_search_mode = True
        self._search_placeholder = "Ask anything about your bookmarks..."
        self.statuses = []

    def _set_status(self, message):
        self.statuses.append(message)

    def run_until(self, done):
        for _ in range(250):
            self.root.pump()
            if done():
                return
            time.sleep(0.02)
        raise AssertionError("the worker never reported back")


class TestNaturalLanguageSearch(unittest.TestCase):
    """R-232: the model runs on a worker on Enter, and a failure says so."""

    def _library(self):
        return [
            bookmark(1, "https://python.org/a"),
            bookmark(2, "https://example.com/b"),
            bookmark(3, "https://docs.python.org/c"),
        ]

    def test_enter_asks_on_a_worker_once_and_typing_never_waits(self):
        release, finished = threading.Event(), threading.Event()
        prompts = []

        class SlowProvider:
            def complete(self, system, prompt, **_kwargs):
                prompts.append(prompt)
                release.wait(5)  # a provider that takes five seconds
                finished.set()
                return '{"domains": ["python.org"]}'

        app = NLSearchHarness(self._library())
        self.addCleanup(app.task_runner.shutdown)
        app.search_query = "pages on python.org"
        with patch("bookmark_organizer_pro.services.nl_query.create_ai_client", return_value=SlowProvider()):
            app._refresh_bookmark_list()  # a keystroke: no model call
            self.assertEqual([], prompts)
            app._submit_nl_search()
            app._refresh_bookmark_list()
            self.assertFalse(finished.is_set(), "Enter waited on the provider")
            self.assertIn("Asking the assistant", app.statuses[-1])
            release.set()
            app.run_until(lambda: len(app.populated) == 2)
            self.assertEqual({1, 3}, {bm.id for bm in app.populated})
            app._submit_nl_search()
            app._refresh_bookmark_list()
        self.assertEqual(1, len(prompts), "the translation was not cached")
        self.assertEqual({1, 3}, {bm.id for bm in app.populated})

    def test_a_provider_error_shows_in_the_status_line_and_no_rows(self):
        class FailingProvider:
            def complete(self, system, prompt, **_kwargs):
                raise RuntimeError("401 invalid key")

        app = NLSearchHarness(self._library())
        self.addCleanup(app.task_runner.shutdown)
        app.search_query = "pages on python.org"
        with patch("bookmark_organizer_pro.services.nl_query.create_ai_client", return_value=FailingProvider()):
            app._submit_nl_search()
            app.run_until(lambda: app.populated == [])
        self.assertTrue(
            any("couldn't read this search" in status and "401 invalid key" in status for status in app.statuses),
            app.statuses,
        )


class StandInWidget:
    """A label, frame or button that remembers its text and whether it is packed."""

    def __init__(self):
        self.text = ""
        self.packed = False

    def configure(self, **options):
        self.text = options.get("text", self.text)

    def pack(self, **_options):
        self.packed = True

    def pack_forget(self):
        self.packed = False

    def winfo_ismapped(self):
        return self.packed


class StandInTable(PagedTableMixin):
    """The real paging contract over plain lists instead of a Tk widget."""

    def __init__(self):
        self.rows = []
        self.selected = ()

    def _logical_columns(self):
        return ("#0", "title", "organization", "saved", "status", "favorite")

    def _replace_rows(self, rows):
        self.rows = list(rows)

    def _append_rows(self, rows):
        self.rows.extend(rows)

    def get_children(self):
        return tuple(row["iid"] for row in self.rows)

    def selection(self):
        return self.selected

    def selection_set(self, items, emit=True):
        self.selected = tuple(items)

    def tag_configure(self, *_args, **_kwargs):
        pass

    def event_generate(self, _sequence):
        pass

    def set_semantic_state(self, state, message=""):
        self.state = state, message

    def semantic_snapshot(self):
        return build_table_semantic_snapshot(
            columns=self._logical_columns(), header_labels={},
            item_ids=self.get_children(),
            cells_by_id={row["iid"]: (row["text"], *row["values"]) for row in self.rows},
            selected_ids=self.selected, sort_column=None, sort_reverse=False,
            state=self.state[0], message=self.state[1], total_rows=self.total_rows(),
        )


class LibraryHarness(
    BookmarkViewMixin, FilterActionsMixin, SelectionActionsMixin,
    DashboardActionsMixin, LifecycleActionsMixin,
):
    """The real refresh path from the snapshot to the status bar."""

    def __init__(self, bookmarks):
        self.bookmark_manager = CountingBookmarkManager(bookmarks)
        self.tree = StandInTable()
        self.favicon_lookups = []
        self.favicon_manager = SimpleNamespace(get_cached=self.favicon_lookups.append)
        self.current_category = None
        self.quick_filter = None
        self.search_query = ""
        self.list_frame = None
        for name in (
            "collection_summary_frame", "count_label", "library_context_label",
            "view_hint_label", "library_footer_label", "load_more_btn",
            "status_label", "status_total_label", "status_selected_label",
        ):
            setattr(self, name, StandInWidget())

    def _update_selection_bar(self):
        pass


class TestBookmarkTablePaging(unittest.TestCase):
    def test_a_large_library_builds_one_page_and_still_counts_everything(self):
        library = [bookmark(index, f"https://site-{index}.example/") for index in range(1, 1001)]
        app = LibraryHarness(library)

        app._refresh_bookmark_list()

        self.assertEqual(1, app.bookmark_manager.snapshot_calls)
        self.assertEqual(TABLE_PAGE_SIZE, len(app.tree.rows))
        self.assertEqual(TABLE_PAGE_SIZE, len(app.favicon_lookups))
        self.assertIn("1000 of 1000 bookmarks", app.library_footer_label.text)
        self.assertIn(f"{TABLE_PAGE_SIZE} loaded", app.library_footer_label.text)
        self.assertTrue(app.load_more_btn.packed)

        app._load_more_bookmarks()
        self.assertEqual(2 * TABLE_PAGE_SIZE, len(app.tree.rows))

        # A refresh of the same view keeps the rows already reached.
        app._refresh_bookmark_list()
        self.assertEqual(2 * TABLE_PAGE_SIZE, len(app.tree.rows))

        # Select All means the whole view, not the rows that happen to be loaded.
        app._select_all_bookmarks()
        self.assertEqual(1000, len(app.selected_bookmarks))
        self.assertFalse(app.load_more_btn.packed)


class TestDuplicateScanCoverageAccounting(unittest.TestCase):
    """A later pass must not launder records the earlier pass never compared."""

    class _Embedder:
        available = True

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    def test_a_pass_that_skipped_records_is_not_cancelled_out_by_a_later_pass(self):
        from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector

        # Five near-identical records group in the simhash pass, so the cap
        # excludes the tail from it. The embedding pass then sees a small
        # enough candidate set to run inside the same cap.
        library = [bookmark(index, f"https://same.example/{index}") for index in range(1, 6)]
        for bm in library:
            bm.title = "identical benchmark title"
        library += [
            bookmark(index, f"https://tail-{index}.example/page")
            for index in range(6, 11)
        ]

        report = HybridDuplicateDetector(self._Embedder(), max_pairwise=5).detect(library)

        self.assertTrue(
            report.truncated,
            "the simhash pass skipped records, so the report cannot claim full coverage",
        )
        self.assertGreater(report.pairwise_skipped, 0)
        self.assertNotIn("Compared all", report.coverage_summary())

    def test_an_uncapped_scan_with_both_passes_still_reports_full_coverage(self):
        from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector

        library = [bookmark(index, f"https://uncapped-{index}.example/page") for index in range(1, 8)]

        report = HybridDuplicateDetector(self._Embedder(), max_pairwise=100).detect(library)

        self.assertFalse(report.truncated)
        self.assertEqual(0, report.pairwise_skipped)
        self.assertEqual("Compared all 7 bookmarks.", report.coverage_summary())


class _QuickAddVar:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _QuickAddFeedback:
    def configure(self, **options):
        self.__dict__.update(options)


class QuickAddStandIn:
    """The parts of QuickAddDialog that a multi-link add touches, without a window."""

    from bookmark_organizer_pro.ui.workflow_quick_add import QuickAddDialog as _Dialog

    _add = _Dialog._add
    _add_many = _Dialog._add_many

    def __init__(self, text, on_add_many):
        self.url_var = _QuickAddVar(text)
        self.category_var = _QuickAddVar("Reading")
        self.url_feedback = _QuickAddFeedback()
        self.on_add_many = on_add_many
        self.link_results = []
        self.shown = ""

    def _show_link_results(self, text):
        self.shown = text

    def _show_url_error(self, message):
        raise AssertionError(message)


class TestQuickAddManyLinks(unittest.TestCase):
    def test_pasted_links_are_listed_with_results_and_added_in_one_save(self):
        from bookmark_organizer_pro.core import CategoryManager
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager
        from bookmark_organizer_pro.ui.quick_add import add_pasted_links

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = BookmarkManager(
                CategoryManager(filepath=root / "categories.json"),
                TagManager(filepath=root / "tags.json"),
                filepath=root / "master_bookmarks.json",
            )
            manager.add_bookmark_result(url="https://b.example.org/", title="Already here")
            saves = []
            real_save = manager.storage.save
            manager.storage.save = lambda *args, **kwargs: saves.append(1) or real_save(*args, **kwargs)
            pasted = (
                "Links from the chat: https://a.example.com/x, and (https://b.example.org/)\n"
                "this one is broken ftp://nope.example and https://a.example.com/x again\n"
                "example.net\n"
            )
            dialog = QuickAddStandIn(
                pasted,
                lambda text, category: add_pasted_links(manager, text, category=category),
            )

            dialog._add()

            self.assertEqual(
                [(item.text, item.status) for item in dialog.link_results],
                [
                    ("https://a.example.com/x", "added"),
                    ("https://b.example.org/", "already_saved"),
                    ("ftp://nope.example", "invalid"),
                    ("example.net", "added"),
                ],
            )
            self.assertEqual(len(saves), 1)
            self.assertIn("Added: https://a.example.com/x", dialog.shown)
            self.assertIn("Already saved: https://b.example.org/", dialog.shown)
            self.assertIn("Invalid: ftp://nope.example", dialog.shown)
            self.assertEqual(dialog.url_feedback.text, "2 added, 1 already saved, 1 invalid.")
            self.assertEqual(dialog.url_var.get(), "ftp://nope.example")
            saved = {bm.url for bm in manager.get_all_bookmarks()}
            self.assertTrue({"https://a.example.com/x", "https://example.net"} <= saved)
            self.assertEqual(
                {bm.category for bm in manager.get_all_bookmarks() if bm.url != "https://b.example.org/"},
                {"Reading"},
            )


def _address_library(tmp, *urls):
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager

    root = Path(tmp)
    manager = BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.json",
    )
    with manager.batch():
        for index, url in enumerate(urls, 1):
            manager.add_bookmark(Bookmark(id=index, url=url, title=f"Site {index}"))
    return manager


class TestBulkAddressRepair(unittest.TestCase):
    def test_host_swap_previews_takes_a_safepoint_and_undoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = _address_library(
                tmp,
                "http://old.example.com/a?x=1",
                "https://old.example.com/b",
                "https://other.example.org/c",
                "https://new.example.com/b",
            )
            app = MaintenanceHarness([])
            app.bookmark_manager = manager

            changes, skipped = manager.plan_address_rewrite("old.example.com", "https://new.example.com/")
            app._review_address_changes("Replace Site Address", "intro", changes, skipped, "replace-address")

            self.assertEqual(changes, [(1, "http://old.example.com/a?x=1", "http://new.example.com/a?x=1")])
            self.assertEqual([item[0] for item in skipped], [2])
            self.assertIn("1 bookmark was left alone", app.review_dialogs[0]["intro"])
            self.assertEqual(manager.get_bookmark(1).url, "http://old.example.com/a?x=1")
            dialog = app.review_dialogs[0]
            result = dialog["on_apply"]([group.key for group in dialog["groups"]])

            self.assertIn("Changed 1 address", result)
            self.assertTrue(app._last_maintenance_safepoint)
            self.assertEqual(manager.get_bookmark(1).url, "http://new.example.com/a?x=1")
            app.undoable.undo()
            self.assertEqual(manager.get_bookmark(1).url, "http://old.example.com/a?x=1")

    def test_an_address_saved_elsewhere_while_the_preview_is_open_is_skipped_at_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = _address_library(
                tmp, "https://old.example.com/a", "https://old.example.com/b",
            )
            app = MaintenanceHarness([])
            app.bookmark_manager = manager
            changes, skipped = manager.plan_address_rewrite("old.example.com", "https://new.example.com/")
            self.assertEqual(len(changes), 2)
            self.assertEqual(skipped, [])
            app._review_address_changes("Replace Site Address", "intro", changes, skipped, "replace-address")

            # Another window saves a bookmark at one of the new addresses.
            other = _address_library(tmp)
            other.add_bookmark(Bookmark(id=50, url="https://new.example.com/a", title="Saved elsewhere"))

            dialog = app.review_dialogs[0]
            result = dialog["on_apply"]([group.key for group in dialog["groups"]])

            self.assertIn("Changed 1 address", result)
            self.assertIn("Skipped 1", result)
            self.assertEqual(manager.get_bookmark(1).url, "https://old.example.com/a")
            self.assertEqual(manager.get_bookmark(2).url, "https://new.example.com/b")
            urls = [bm.url for bm in _address_library(tmp).get_all_bookmarks()]
            self.assertEqual(urls.count("https://new.example.com/a"), 1)

    def test_https_moves_only_links_that_answer_and_duplicates_group_by_final_address(self):
        from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector

        with tempfile.TemporaryDirectory() as tmp:
            manager = _address_library(
                tmp,
                "http://good.example.com/page",
                "http://down.example.com/page",
                "https://moved.example.net/",
            )
            asked = []

            def checker(url):
                asked.append(url)
                return "good" in url

            changes, skipped = manager.plan_https_upgrades(checker=checker)

            self.assertEqual(sorted(asked), ["http://down.example.com/page", "http://good.example.com/page"])
            self.assertEqual(changes, [(1, "http://good.example.com/page", "https://good.example.com/page")])
            self.assertEqual(skipped, [])

            manager.update_bookmark(2, custom_data={"redirect_url": "https://moved.example.net/"})
            self.assertEqual(manager.find_duplicates(), {})
            grouped = manager.find_duplicates(by_final_address=True)
            self.assertEqual([sorted(bm.id for bm in group) for group in grouped.values()], [[2, 3]])
            report = HybridDuplicateDetector(max_pairwise=0, by_final_address=True).detect(
                manager.get_all_bookmarks()
            )
            self.assertEqual([sorted(group.bookmark_ids) for group in report.groups], [[2, 3]])
