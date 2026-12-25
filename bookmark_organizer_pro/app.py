"""Tk application coordinator for Bookmark Organizer Pro."""

from __future__ import annotations

import tkinter as tk
from typing import List, Optional

from bookmark_organizer_pro.ai import AIConfigManager
from bookmark_organizer_pro.app_mixins import (
    AiActionsMixin,
    AppShellMixin,
    BookmarkCrudMixin,
    BookmarkViewMixin,
    CategoryActionsMixin,
    CommandPaletteActionsMixin,
    DashboardActionsMixin,
    FilterActionsMixin,
    HighlightActionsMixin,
    ImportExportMixin,
    LifecycleActionsMixin,
    SavedSearchActionsMixin,
    SelectionActionsMixin,
    SmartCollectionActionsMixin,
    ThemeActionsMixin,
    ToolsActionsMixin,
    ZoomActionsMixin,
)
from bookmark_organizer_pro.commands import CommandStack
from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.services import HighSpeedFaviconManager, load_favicon_policy
from bookmark_organizer_pro.theme_runtime import get_theme, get_theme_manager
from bookmark_organizer_pro.ui.infrastructure import NonBlockingTaskRunner, TkEventDispatcher
from bookmark_organizer_pro.ui.shell_widgets import ViewMode
from bookmark_organizer_pro.ui.style_manager import style_manager
from bookmark_organizer_pro.ui.widgets import ThemedWidget, apply_window_chrome
from bookmark_organizer_pro.ui.window_geometry import load_window_layout, restore_window_geometry


# =============================================================================
# FINAL ENHANCED BOOKMARK ORGANIZER APP
# =============================================================================


class FinalBookmarkOrganizerApp(
    CategoryActionsMixin,
    FilterActionsMixin,
    BookmarkViewMixin,
    SavedSearchActionsMixin,
    SelectionActionsMixin,
    BookmarkCrudMixin,
    ImportExportMixin,
    ToolsActionsMixin,
    ZoomActionsMixin,
    SmartCollectionActionsMixin,
    HighlightActionsMixin,
    ThemeActionsMixin,
    LifecycleActionsMixin,
    AiActionsMixin,
    DashboardActionsMixin,
    CommandPaletteActionsMixin,
    AppShellMixin,
    ThemedWidget,
):
    """
        Main application class with full feature set.
        
        The primary application window containing all UI components
        and coordinating all application functionality.
        
        Layout:
            - Header: Logo, search bar, toolbar buttons
            - Left Sidebar: Categories, quick filters
            - Main Content: Bookmark list (the only view mode)
            - Right Sidebar: Details of the selected bookmark, or the assistant
            - Status Bar: Status, counts, progress
        
        Attributes:
            root: Tk root window
            theme_manager: ThemeManager instance
            bookmark_manager: BookmarkManager instance
            category_manager: CategoryManager instance
            tag_manager: TagManager instance
            ai_config: AIConfigManager instance
            favicon_manager: FaviconManager instance
            command_stack: CommandStack for undo/redo
        
        Key Methods:
            _add_bookmark(): Add new bookmark
            _edit_bookmark(id): Edit existing bookmark
            _delete_selected(): Delete selected bookmarks
            _import_bookmarks(): Import from file
            _show_export_dialog(): Export to file
            _refresh_bookmark_list(): Refresh display
            _search(query): Perform search
            _show_settings(): Open settings dialog
        
        Keyboard:
            Only Tab, Enter, Escape and the arrow keys. Escape clears the
            search; every other action sits on a button or a menu.
        """
    
    def __init__(self, root: tk.Tk):
        self.root = root
        # The launcher initializes ttk before constructing the app, but tests,
        # embedded callers, and the visual smoke harness may instantiate the
        # app directly. Keep those paths on the same themed widget contract.
        style_manager.initialize(root)
        self.theme_manager = get_theme_manager()
        self._theme_change_callback = (
            lambda theme_info: self._on_theme_change(theme_info.display_name)
        )
        self.theme_manager.add_theme_change_callback(self._theme_change_callback)
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        # Size, zoom, sort and column widths come back from the last session,
        # kept on a screen that is actually there now (a 1366x768 laptop, or a
        # monitor that has since been unplugged).
        self._window_layout = load_window_layout()
        restore_window_geometry(self.root, self._window_layout.get("geometry"), 1540, 980)
        self.root.minsize(
            min(1180, max(320, self.root.winfo_screenwidth() - 48)),
            min(680, max(280, self.root.winfo_screenheight() - 96)),
        )
        if self._window_layout.get("state") == "zoomed":
            try:
                self.root.state("zoomed")
            except tk.TclError:
                pass  # not every window manager has a zoomed state
        
        theme = get_theme()
        self.root.configure(bg=theme.bg_primary)
        
        apply_window_chrome(self.root)
        
        # Initialize managers
        self.category_manager = CategoryManager()
        self.tag_manager = TagManager()
        self.bookmark_manager = BookmarkManager(self.category_manager, self.tag_manager)
        favicon_policy = load_favicon_policy()
        self.favicon_manager = HighSpeedFaviconManager(
            max_workers=15,
            enabled=favicon_policy.enabled,
            proxy_provider=favicon_policy.proxy_provider,
        )
        self.ui_dispatcher = TkEventDispatcher(root)
        self.task_runner = NonBlockingTaskRunner(root, dispatcher=self.ui_dispatcher)
        self.command_stack = CommandStack()
        self.ai_config = AIConfigManager()  # AI settings
        
        # State
        self.view_mode = ViewMode.LIST
        self.current_category: Optional[str] = None
        self.search_query: str = ""
        self.selected_bookmarks: List[int] = []
        
        # Placeholder attributes (set before UI is built to prevent errors)
        self.status_label = None
        self.categories_frame = None
        self.tree = None
        self.grid_canvas = None
        self.grid_inner = None
        self.grid_frame = None
        self.main_container = None
        self.filter_buttons = {}
        self.filter_button_parts = {}
        self.count_label = None
        self.collection_summary_frame = None
        self.summary_metric_labels = {}
        self.summary_title_label = None
        self.summary_detail_label = None
        self.selection_bar = None
        self.selection_count_label = None
        self.zoom_label = None
        self.zoom_min = 75
        self.zoom_max = 200
        saved_zoom = self._window_layout.get("zoom", 100)
        self.zoom_level = (
            max(self.zoom_min, min(self.zoom_max, int(saved_zoom)))
            if isinstance(saved_zoom, (int, float)) and not isinstance(saved_zoom, bool) else 100
        )
        self.search_var = None
        self.search_entry = None
        self._search_after = None
        self.active_filter = "All"
        self.quick_filter = None  # "pinned", "recent", "broken", "untagged" or None
        self._suppress_search_callback = False  # Flag to prevent search callback during programmatic changes
        
        # Setup favicon callbacks
        self.favicon_manager.set_progress_callback(self._on_favicon_progress)
        self.favicon_manager.set_favicon_ready_callback(self._on_favicon_ready_threadsafe)
        
        # Build UI
        self._create_menu()
        self._create_main_layout()
        self._create_status_bar()
        
        # Apply initial zoom (scales all fonts for readability)
        self._apply_zoom()
        self._restore_table_layout(self._window_layout)

        # Load data
        self._load_and_display_data()
        self.bookmark_manager.start_file_watcher(
            on_reload=self._refresh_all,
            callback_scheduler=self.ui_dispatcher.post,
        )
        
        # The only window-wide key is Escape. A root binding fires in every
        # child, the search box included, so Ctrl+A then Delete there used to
        # trash every visible bookmark. Each action has a button or menu item.
        self.root.bind("<Escape>", lambda e: self._clear_search())

        # Window events
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Surface durable import work left pending by cancellation or a prior crash.
        self.root.after(500, self._reopen_incomplete_import_sessions)

        # Say once when a retired default model was moved to its replacement.
        self.root.after(700, self._announce_model_notice)

        # Say so when a local client keeps being refused.
        self._start_credential_watch()

        # Accept browser saves again if the Settings switch was left on.
        self._restore_browser_api()
