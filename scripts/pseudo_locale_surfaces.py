"""The desktop dialogs the visual smoke opens with expanded strings.

Every surface names the code that builds its window. The tests hold that list
against each modal dialog in the source, so a new one can't be left out.

Import this only after ``BOOKMARK_DATA_DIR`` points at throwaway data.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from bookmark_organizer_pro.app_mixins.import_export import ImportProgressModal
from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner
from bookmark_organizer_pro.ui.about import AboutDialog
from bookmark_organizer_pro.ui.archive_storage import ArchiveStorageDialog
from bookmark_organizer_pro.ui.cleanup_review import CleanupReviewDialog, CleanupReviewGroup
from bookmark_organizer_pro.ui.dead_links import DeadLinksDialog
from bookmark_organizer_pro.services.rule_suggestions import PLAN_FROM_LIBRARY, PlanItem
from bookmark_organizer_pro.ui.dependencies import DependencyCheckDialog
from bookmark_organizer_pro.ui.filing_plan import FilingPlanDialog
from bookmark_organizer_pro.ui.graph_view import GraphViewDialog
from bookmark_organizer_pro.ui.highlight_review import HighlightReviewDialog
from bookmark_organizer_pro.ui.highlights_workspace import HighlightsWorkspaceDialog
from bookmark_organizer_pro.ui.import_center import (
    ImportCenterDialog,
    ImportChoicesDialog,
    build_import_sources,
)
from bookmark_organizer_pro.ui.live_workflow import LiveWorkflowDialog
from bookmark_organizer_pro.ui.management_dialogs import (
    CategoryManagementDialog,
    CredentialSecurityDialog,
    CustomFaviconDialog,
)
from bookmark_organizer_pro.ui.organization_rules import (
    OrganizationRuleEditorDialog,
    OrganizationRulesDialog,
)
from bookmark_organizer_pro.ui.read_later_queue import ReadLaterQueueDialog
from bookmark_organizer_pro.ui.reader_view import ReaderViewDialog
from bookmark_organizer_pro.ui.saved_searches import SavedSearchesDialog
from bookmark_organizer_pro.ui.smart_collections import SmartCollectionsDialog
from bookmark_organizer_pro.ui.trash import TrashDialog
from bookmark_organizer_pro.ui.widget_bookmark_editor import BookmarkEditorDialog
from bookmark_organizer_pro.ui.widget_theme_dialogs import ThemeCreatorDialog, ThemeSelectorDialog
from bookmark_organizer_pro.ui.workflow_bulk_tags import BulkTagEditorDialog
from bookmark_organizer_pro.ui.workflow_emoji_picker import EmojiPicker
from bookmark_organizer_pro.services.recovery_bundle import BundleReport, RestoreAction, RestoreResult
from bookmark_organizer_pro.ui.full_backup import FullRestoreDialog
from bookmark_organizer_pro.ui.workflow_selective_export import RecoveryKeyWindow, SelectiveExportDialog


@dataclass(frozen=True)
class SurfaceFixtures:
    """What the dialogs need to open, all of it from the smoke's throwaway library."""

    root: object
    app: object
    theme_manager: object
    bookmarks: list
    dependencies: object
    credentials: object
    new_credential: object
    library: object
    dead_links_file: Path
    saved_searches: object
    smart_collections: object
    reader_bookmark: object
    reader_store: object


@dataclass(frozen=True)
class Surface:
    name: str
    built_by: str
    open: Callable[[SurfaceFixtures], object]


def _ignore(*_args, **_kwargs) -> None:
    """Stand in for a callback nothing in this phase triggers."""


def _archive_storage(fixtures: SurfaceFixtures) -> None:
    ArchiveStorageDialog(
        fixtures.root,
        fixtures.library,
        package_dir=Path("archive"),
        save_package_dir=_ignore,
        post_to_ui=fixtures.app._post_to_ui,
        on_change=_ignore,
    )


def _cleanup_review(fixtures: SurfaceFixtures) -> None:
    CleanupReviewDialog(
        fixtures.root,
        title="Duplicate Review",
        intro="Select duplicate groups to remove.",
        groups=[CleanupReviewGroup(
            key="pseudo", title="example.com/article", subtitle="1 duplicate",
            items=("Keep #501", "Remove #505"), action_label="Remove 1 duplicate",
        )],
        on_apply=_ignore,
        on_restore=_ignore,
    )


def _dead_links(fixtures: SurfaceFixtures) -> None:
    DeadLinksDialog(
        fixtures.root,
        fixtures.library,
        scanner=DeadLinkScanner(
            get_bookmarks=fixtures.library.get_all_bookmarks,
            results_file=fixtures.dead_links_file,
        ),
        command_stack=fixtures.app.command_stack,
        review=_ignore,
        create_safepoint=_ignore,
        post_to_ui=lambda callback: callback(),
        on_change=_ignore,
    )


def _filing_plan(fixtures: SurfaceFixtures) -> None:
    first = fixtures.bookmarks[0]
    FilingPlanDialog(
        fixtures.root,
        fixtures.library,
        [PlanItem(
            bookmark_id=1, title=first.title, url=first.url, current_category="Imported",
            category="Development", source=PLAN_FROM_LIBRARY, domain="example.com",
            support=4, total=4,
        )],
        command_stack=fixtures.app.command_stack,
        post_to_ui=lambda callback: callback(),
        on_change=_ignore,
        ask_assistant=_ignore,
    )


def _highlight_review(fixtures: SurfaceFixtures) -> None:
    HighlightReviewDialog(
        fixtures.root,
        get_bookmarks=fixtures.library.get_all_bookmarks,
        open_reader=_ignore,
        show_bookmark=_ignore,
        on_change=_ignore,
        open_store=lambda: fixtures.reader_store,
    )


def _smart_collections(fixtures: SurfaceFixtures) -> None:
    SmartCollectionsDialog(
        fixtures.root,
        fixtures.smart_collections,
        get_bookmarks=fixtures.library.get_all_bookmarks,
        post_to_ui=fixtures.app._post_to_ui,
        apply=_ignore,
        on_change=_ignore,
    )


def _restore_everything(fixtures: SurfaceFixtures) -> None:
    # A dry run's result, shown at once on this thread. The dialog's own
    # preview thread hands the same result back later through post_to_ui.
    result = RestoreResult(BundleReport(
        valid=True, file_count=14, total_bytes=845_000, storage_backend="json",
        warnings=("Two saved page copies are missing from the backup.",),
        actions=(
            RestoreAction("update", "master_bookmarks.json"),
            RestoreAction("create", "reader_annotations.json"),
            RestoreAction("delete", "patterns.json"),
        ),
        rebuild={"embeddings": True},
    ))
    dialog = FullRestoreDialog(
        fixtures.root,
        "bookmark-organizer-backup-20261225-1700.zip",
        preview=lambda _path: result,
        apply=lambda _path: result,
        post_to_ui=fixtures.app._post_to_ui,
    )
    dialog._show_preview(result)


def _title_preview(fixtures: SurfaceFixtures) -> None:
    first = fixtures.bookmarks[0]
    fixtures.app._show_title_preview(
        fixtures.bookmarks, [{"url": first.url, "new_title": f"{first.title}, improved"}],
    )


SURFACES = (
    Surface("about", "ui/about.py:AboutDialog", lambda f: AboutDialog(f.root)),
    Surface(
        "support-bundle", "ui/about.py:AboutDialog._export_support_bundle",
        lambda f: AboutDialog(f.root)._export_support_bundle(),
    ),
    Surface("archive-storage", "ui/archive_storage.py:ArchiveStorageDialog", _archive_storage),
    Surface("cleanup-review", "ui/cleanup_review.py:CleanupReviewDialog", _cleanup_review),
    Surface("dead-links", "ui/dead_links.py:DeadLinksDialog", _dead_links),
    Surface(
        "setup-check", "ui/dependencies.py:DependencyCheckDialog",
        lambda f: DependencyCheckDialog(f.root, f.dependencies),
    ),
    Surface("filing-plan", "ui/filing_plan.py:FilingPlanDialog", _filing_plan),
    Surface("graph", "ui/graph_view.py:GraphViewDialog", lambda f: GraphViewDialog(f.root, f.bookmarks)),
    Surface(
        "highlight-review", "ui/highlight_review.py:HighlightReviewDialog", _highlight_review,
    ),
    Surface(
        "highlights", "ui/highlights_workspace.py:HighlightsWorkspaceDialog",
        lambda f: HighlightsWorkspaceDialog(f.root, f.app.bookmark_manager, store=f.reader_store),
    ),
    Surface(
        "import-center", "ui/import_center.py:ImportCenterDialog",
        lambda f: ImportCenterDialog(
            f.root, sources=build_import_sources(("chrome", "firefox")), on_select=_ignore),
    ),
    Surface(
        "import-choices", "ui/import_center.py:ImportChoicesDialog",
        lambda f: ImportChoicesDialog(
            f.root, source_label="bookmarks.html", total=42,
            folders=[("Bookmarks bar", 30), ("Reading list", 12)],
            on_choose=_ignore, on_cancel=_ignore),
    ),
    Surface(
        "live-progress", "ui/live_workflow.py:LiveWorkflowDialog",
        lambda f: LiveWorkflowDialog(f.root, title="AI Categorization", total=3),
    ),
    Surface(
        "categories", "ui/management_dialogs.py:CategoryManagementDialog",
        lambda f: CategoryManagementDialog(
            f.root, f.app.category_manager, f.app.bookmark_manager),
    ),
    Surface(
        "category-rename", "ui/management_dialogs.py:CategoryManagementDialog._edit_category",
        lambda f: CategoryManagementDialog(
            f.root, f.app.category_manager, f.app.bookmark_manager)._edit_category("Development"),
    ),
    Surface(
        "favicon", "ui/management_dialogs.py:CustomFaviconDialog",
        lambda f: CustomFaviconDialog(f.root, f.bookmarks[0], f.app.bookmark_manager),
    ),
    Surface(
        "credentials", "ui/management_dialogs.py:CredentialSecurityDialog",
        lambda f: CredentialSecurityDialog(f.root, f.credentials),
    ),
    Surface(
        "credential-new", "ui/management_dialogs.py:CredentialSecurityDialog._create_credential",
        lambda f: CredentialSecurityDialog(f.root, f.credentials)._create_credential(),
    ),
    Surface(
        "credential-copy", "ui/management_dialogs.py:CredentialSecurityDialog._show_one_time_secret",
        lambda f: CredentialSecurityDialog(f.root, f.credentials)._show_one_time_secret(f.new_credential),
    ),
    Surface(
        "organization-rules", "ui/organization_rules.py:OrganizationRulesDialog",
        lambda f: OrganizationRulesDialog(f.root, f.app.bookmark_manager),
    ),
    Surface(
        "organization-rule-editor", "ui/organization_rules.py:OrganizationRuleEditorDialog",
        lambda f: OrganizationRuleEditorDialog(f.root, on_save=_ignore),
    ),
    Surface(
        "read-later", "ui/read_later_queue.py:ReadLaterQueueDialog",
        lambda f: ReadLaterQueueDialog(
            f.root, bookmark_manager=f.app.bookmark_manager, on_changed=_ignore, on_open_url=_ignore),
    ),
    Surface(
        "reader", "ui/reader_view.py:ReaderViewDialog",
        lambda f: ReaderViewDialog(f.root, f.reader_bookmark, store=f.reader_store),
    ),
    Surface(
        "saved-searches", "ui/saved_searches.py:SavedSearchesDialog",
        lambda f: SavedSearchesDialog(f.root, f.saved_searches, run=_ignore),
    ),
    Surface(
        "command-palette", "ui/shell_widgets.py:CommandPalette",
        lambda f: f.app._show_command_palette(),
    ),
    Surface("smart-collections", "ui/smart_collections.py:SmartCollectionsDialog", _smart_collections),
    Surface("trash", "ui/trash.py:TrashDialog", lambda f: TrashDialog(f.root, f.library, on_change=_ignore)),
    Surface(
        "statistics", "ui/widget_analytics.py:AnalyticsDashboard", lambda f: f.app._show_analytics(),
    ),
    Surface(
        "bookmark-editor", "ui/widget_bookmark_editor.py:BookmarkEditorDialog",
        lambda f: BookmarkEditorDialog(
            f.root, bookmark=f.bookmarks[0], categories=["Development", "Research"]),
    ),
    Surface(
        "theme-creator", "ui/widget_theme_dialogs.py:ThemeCreatorDialog",
        lambda f: ThemeCreatorDialog(f.root, f.theme_manager),
    ),
    Surface(
        "themes", "ui/widget_theme_dialogs.py:ThemeSelectorDialog",
        lambda f: ThemeSelectorDialog(f.root, f.theme_manager),
    ),
    Surface(
        "bulk-tags", "ui/workflow_bulk_tags.py:BulkTagEditorDialog",
        lambda f: BulkTagEditorDialog(f.root, f.bookmarks, ["qa", "desktop", "python"]),
    ),
    Surface("emoji-picker", "ui/workflow_emoji_picker.py:EmojiPicker", lambda f: EmojiPicker(f.root)),
    Surface("quick-add", "ui/workflow_quick_add.py:QuickAddDialog", lambda f: f.app._add_bookmark()),
    Surface(
        "export", "ui/workflow_selective_export.py:SelectiveExportDialog",
        lambda f: SelectiveExportDialog(f.root, f.app.bookmark_manager),
    ),
    Surface(
        "recovery-key", "ui/workflow_selective_export.py:RecoveryKeyWindow",
        lambda f: RecoveryKeyWindow(
            f.root, "K7QX-2MRD-9VTA-4HWE-PZ3N-8CJB", "bookmarks-2026-12-25.bopenc"),
    ),
    Surface("restore-everything", "ui/full_backup.py:FullRestoreDialog", _restore_everything),
    Surface(
        "import-progress", "app_mixins/import_export.py:ImportProgressModal",
        lambda f: ImportProgressModal(f.root, source_label="bookmarks.html"),
    ),
    Surface(
        "ai-statistics", "app_mixins/ai_menu_data.py:AiMenuDataMixin._show_ai_stats",
        lambda f: f.app._show_ai_stats(),
    ),
    Surface(
        "assistant-settings", "app_mixins/ai_settings.py:AiSettingsMixin._show_ai_settings",
        lambda f: f.app._show_ai_settings(),
    ),
    Surface(
        "title-preview", "app_mixins/ai_titles.py:AiTitleImprovementMixin._show_title_preview",
        _title_preview,
    ),
    Surface(
        "search-syntax", "ui/widget_controls.py:show_search_syntax_help",
        lambda f: f.app._show_search_syntax_help(),
    ),
    Surface(
        "keyboard-navigation", "app_mixins/app_shell.py:AppShellMixin._show_keyboard_navigation",
        lambda f: f.app._show_keyboard_navigation(),
    ),
    Surface(
        "collection-new", "app_mixins/categories.py:CategoryActionsMixin._add_new_category_dialog",
        lambda f: f.app._add_new_category_dialog(),
    ),
    Surface(
        "collection-rename", "app_mixins/categories.py:CategoryActionsMixin._rename_category_dialog",
        lambda f: f.app._rename_category_dialog("Development"),
    ),
    Surface(
        "restore-backup", "app_mixins/import_export.py:ImportExportMixin._show_restore_dialog",
        lambda f: f.app._show_restore_dialog(),
    ),
    Surface(
        "browser-profile", "app_mixins/import_export.py:ImportExportMixin._show_browser_profile_picker",
        lambda f: f.app._show_browser_profile_picker(
            "chrome", [("Default", Path("Default")), ("Work", Path("Profile 1"))]),
    ),
    Surface(
        "snapshot-schedule", "app_mixins/tools.py:ToolsActionsMixin._show_snapshot_settings",
        lambda f: f.app._show_snapshot_settings(),
    ),
    Surface(
        "link-checks", "app_mixins/tools.py:ToolsActionsMixin._show_link_check_settings",
        lambda f: f.app._show_link_check_settings(),
    ),
)

# Assistant Settings is the most crowded dialog in the app, and Themes is one
# that lays itself out from the right.
RTL_SURFACES = tuple(
    surface for surface in SURFACES if surface.name in {"assistant-settings", "themes"}
)
