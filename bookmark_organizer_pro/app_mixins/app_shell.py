"""Main application shell construction for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace
from tkinter import ttk

from bookmark_organizer_pro.app_mixins.bookmarks import _status_color
from bookmark_organizer_pro.constants import APP_NAME
from bookmark_organizer_pro.i18n import N_, _, collation_key, format_message, pgettext
from bookmark_organizer_pro.services.ai_operation import (
    AIBudgetExceeded,
    AICancellationToken,
    AIOperationCancelled,
)
from bookmark_organizer_pro.services.processing_timeline import (
    ProcessingTimelineEvent,
    ProcessingTimelineService,
    sanitize_processing_error,
)
from bookmark_organizer_pro.services.reader_suitability import MARGINAL, SUITABLE
from bookmark_organizer_pro.ui.components import DragDropImportArea, ScrollableFrame
from bookmark_organizer_pro.ui.drawing import circle_image
from bookmark_organizer_pro.ui.feedback import EmptyState, FilteredEmptyState
from bookmark_organizer_pro.ui.foundation import (
    FONTS,
    DesignTokens,
    readable_text_on,
    scaled_px,
    truncate_middle,
)
from bookmark_organizer_pro.ui.icons import icon_label
from bookmark_organizer_pro.ui.reader_view import suitability_message
from bookmark_organizer_pro.ui.shell_widgets import (
    StyledDropdownMenu,
    native_menus_wanted,
    popup_menu,
)
from bookmark_organizer_pro.ui.tk_interactions import (
    accessible,
    make_keyboard_activatable,
    route_pointer_to_control,
)
from bookmark_organizer_pro.ui.treeview import BookmarkListWidget
from bookmark_organizer_pro.ui.widget_chat_panel import ChatPanel
from bookmark_organizer_pro.ui.workflow_detail_panel import BookmarkDetailPanel
from bookmark_organizer_pro.ui.widgets import ModernButton, Tooltip, get_theme
from bookmark_organizer_pro.ui.window_geometry import center_over
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width


def _brand_mark_image(master, size: int):
    """The app icon at ``size`` pixels for the sidebar, or None without Pillow."""
    try:
        from io import BytesIO

        from PIL import Image, ImageTk

        from bookmark_organizer_pro.desktop_bootstrap import ASSETS_DIR, get_embedded_icon

        data = get_embedded_icon()
        source = Image.open(BytesIO(data)) if data else Image.open(ASSETS_DIR / "bookmark_organizer.png")
        with source:
            icon = source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(icon, master=master)
    except Exception:
        return None


class AppShellMixin:
    """Search focus, menu, style, and primary layout construction."""

    def _focus_search(self, event=None):
        """Focus the search entry and select all text"""
        if hasattr(self, 'search_entry') and self.search_entry:
            self.search_entry.focus_set()
            self.search_entry.select_range(0, tk.END)
        return "break"

    def _show_search_syntax_help(self):
        from bookmark_organizer_pro.ui.widget_controls import show_search_syntax_help
        return show_search_syntax_help(self.root)

    def _show_keyboard_navigation(self):
        # The app has no shortcut keys. These are the only keys it answers to,
        # and every action they don't reach sits on a button or a menu.
        keys = [
            ("Tab", N_("Move to the next control")),
            ("Shift+Tab", N_("Move to the previous control")),
            ("↑ ↓ ← →", N_("Move through lists and menus")),
            ("Enter", N_("Open the selected bookmark or press the focused button")),
            ("Space", N_("Pin or unpin the selected bookmark")),
            ("Escape", N_("Clear the search, or close a window")),
        ]
        win = tk.Toplevel(self.root)
        win.title(_("Keyboard Navigation"))
        win.transient(self.root)
        win.grab_set()
        win.focus_set()
        win.bind("<Escape>", lambda e: win.destroy())
        theme = get_theme()
        win.configure(bg=theme.bg_primary, padx=16, pady=10)
        # One grid, sized by its content: the descriptions wrap at a width that
        # grows with the display instead of running past a fixed window.
        for row, (key, desc) in enumerate(keys):
            tk.Label(win, text=key, font=FONTS.body(bold=True), anchor="w",
                     bg=theme.bg_primary, fg=theme.accent_primary).grid(
                row=row, column=0, sticky="nw", padx=(0, 16), pady=3)
            tk.Label(win, text=_(desc), font=FONTS.body(), anchor="w", justify=tk.LEFT,
                     wraplength=scaled_px(win, 380),
                     bg=theme.bg_primary, fg=theme.text_primary).grid(
                row=row, column=1, sticky="w", pady=3)
        center_over(win, self.root)

    def _show_about_dialog(self):
        from bookmark_organizer_pro.ui.about import AboutDialog
        AboutDialog(self.root)

    def _create_accessible_menu_bar(self):
        """A native menu bar in accessible mode, the one place a screen reader finds every command."""
        menu_bar = tk.Menu(self.root, tearoff=0)
        cascades = (
            (_("File"), (
                (_("New Bookmark"), self._add_bookmark),
                (_("Import…"), self._show_import_dialog),
                (_("Export bookmarks…"), self._show_export_dialog),
                (None, None),
                (_("Restore from Backup…"), self._show_restore_dialog),
                (_("Trash…"), self._show_trash),
                (None, None),
                (_("Exit"), self._on_close),
            )),
            (_("Edit"), (
                (_("Undo"), self._undo),
                (_("Redo"), self._redo),
                (None, None),
                (_("Select All"), self._select_all_bookmarks),
            )),
            (_("View"), (
                (_("Refresh"), self._refresh_all),
                (_("Command Palette"), self._show_command_palette),
                (_("Show or hide the details panel"), self._toggle_right_rail),
            )),
            (_("Tools"), (
                (_("Ask your library"), self._show_right_rail_assistant),
                (_("Assistant tools…"), self._show_ai_menu),
                (_("Library tools"), self._show_tools_menu),
                (_("Settings"), self._show_settings_menu),
            )),
            (_("Help"), (
                (_("Search Syntax"), self._show_search_syntax_help),
                (_("Keyboard Navigation"), self._show_keyboard_navigation),
                (_("About"), self._show_about_dialog),
            )),
        )
        for title, items in cascades:
            cascade = tk.Menu(menu_bar, tearoff=0)
            for label, command in items:
                if label is None:
                    cascade.add_separator()
                else:
                    cascade.add_command(label=label, command=command)
            menu_bar.add_cascade(label=title, menu=cascade)
        self.root.config(menu=menu_bar)
        return menu_bar

    def _create_main_layout(self):
        """Build the shell: a full-height sidebar, then the library and its inspector."""
        theme = get_theme()
        if native_menus_wanted():
            self._create_accessible_menu_bar()

        self.main_container = tk.Frame(self.root, bg=theme.bg_primary)
        self.main_container.pack(fill=tk.BOTH, expand=True)

        # ----- LEFT SIDEBAR -----
        left_sidebar = tk.Frame(
            self.main_container, bg=theme.bg_dark,
            width=scaled_px(self.main_container, DesignTokens.SIDEBAR_WIDTH),
        )
        left_sidebar.pack(side=tk.LEFT, fill=tk.Y)
        left_sidebar.pack_propagate(False)
        self._left_sidebar = left_sidebar
        tk.Frame(self.main_container, bg=theme.border_muted, width=1).pack(side=tk.LEFT, fill=tk.Y)

        self._create_sidebar_brand(left_sidebar)

        # A persistent local-save footer keeps the privacy state visible even
        # while the status bar reports a transient operation.
        sidebar_footer = tk.Frame(left_sidebar, bg=theme.bg_dark)
        sidebar_footer.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(sidebar_footer, bg=theme.border_muted, height=1).pack(fill=tk.X)
        footer_row = tk.Frame(sidebar_footer, bg=theme.bg_dark)
        footer_row.pack(fill=tk.X, padx=(scaled_px(footer_row, 14), scaled_px(footer_row, 8)))
        sidebar_settings = icon_label(
            footer_row, "settings", size=FONTS.size_body + 1, fg=theme.text_secondary,
            bg=theme.bg_dark, cursor="hand2", padx=scaled_px(footer_row, 8),
            pady=scaled_px(footer_row, 8),
        )
        # Packed ahead of the status label so a narrow sidebar squeezes the
        # text, not the settings button.
        sidebar_settings.pack(side=tk.RIGHT)
        make_keyboard_activatable(sidebar_settings, self._show_settings_menu, accessible_name=_("Open settings"))
        Tooltip(sidebar_settings, _("Open settings"))
        self._sidebar_status_dot = tk.Label(footer_row, bg=theme.bg_dark)
        dot_image = circle_image(footer_row, scaled_px(footer_row, 7), theme.accent_success)
        if dot_image is not None:
            self._sidebar_status_dot.configure(image=dot_image)
            self._sidebar_status_dot.image = dot_image
        else:
            self._sidebar_status_dot.configure(text=_("●"), fg=theme.accent_success, font=FONTS.tiny())
        self._sidebar_status_dot.pack(side=tk.LEFT, padx=(0, scaled_px(footer_row, 8)))
        self.sidebar_status_label = tk.Label(
            footer_row, text=_("Saved locally"), bg=theme.bg_dark,
            fg=theme.text_secondary, font=FONTS.small(), anchor="w",
        )
        self.sidebar_status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        # The real file name is too long for the sidebar, so it lives in the
        # tooltip. A fixed "Library.db" label named a file that never exists.
        Tooltip(
            self.sidebar_status_label,
            format_message("Library file: {path}", path=self.bookmark_manager.filepath),
        )

        self.left_scroll = ScrollableFrame(
            left_sidebar, bg=theme.bg_dark, scrollbar_style="Sidebar.Vertical.TScrollbar",
        )
        self.left_scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        inner = self.left_scroll.inner
        inset = scaled_px(left_sidebar, 8)

        # Keep the drop target available to callers without giving it permanent
        # visual priority over the library navigation.
        self.import_area = DragDropImportArea(
            inner,
            on_files_dropped=self._on_files_dropped,
            on_open_import_center=self._show_import_dialog,
        )
        self.import_area.set_compact(True)

        filters_frame = tk.Frame(inner, bg=theme.bg_dark)
        filters_frame.pack(fill=tk.X, padx=inset, pady=(scaled_px(inner, 4), scaled_px(inner, 14)))

        self.filter_buttons = {}
        self.filter_button_parts = {}
        self.filter_markers = {}
        self.filter_nav_parts = {}
        self.active_filter = "All"

        filter_tooltips = {
            "All": _("Show all bookmarks"),
            "Pinned": _("Show only pinned bookmarks"),
            "Recent": _("Show bookmarks added in the last 7 days"),
            "Read Later": _("Show bookmarks queued to read later"),
            "Broken": _("Show bookmarks with broken links"),
            "Untagged": _("Show bookmarks without any tags"),
            "In Progress": _("Show bookmarks currently in progress"),
            "Reminders": _("Show bookmarks whose remind-on date is today or past"),
        }
        for filter_name, label, icon in (
            ("All", _("All bookmarks"), "library"),
            ("Pinned", _("Pinned"), "pin"),
            ("Recent", _("Inbox"), "download"),
            # The queue's name, not an instruction to read something later.
            ("Read Later", pgettext("read-later", "Read later"), "clock"),
            ("Broken", _("Needs review"), "flag"),
            ("Untagged", _("Untagged"), "tag"),
            ("In Progress", _("In progress"), "book"),
            ("Reminders", _("Reminders"), "bell"),
        ):
            parts = self._nav_row(
                filters_frame,
                text=label,
                icon=icon,
                active=filter_name == "All",
                command=lambda f=filter_name: self._apply_filter(f),
                accessible_name=_("Filter library: {name}").format(name=label),
                tooltip=filter_tooltips.get(filter_name, ""),
                is_active=lambda f=filter_name: self.active_filter == f,
            )
            self.filter_nav_parts[filter_name] = parts
            self.filter_buttons[filter_name] = parts.row
            self.filter_button_parts[filter_name] = (parts.row, parts.name, parts.count)
            self.filter_markers[filter_name] = parts.marker

        # Collections
        cat_header = tk.Frame(inner, bg=theme.bg_dark)
        cat_header.pack(fill=tk.X, padx=(inset + scaled_px(inner, 11), inset + scaled_px(inner, 4)),
                        pady=(0, scaled_px(inner, 4)))
        tk.Label(
            cat_header, text=_("Collections"), bg=theme.bg_dark,
            fg=theme.text_muted, font=FONTS.small(), anchor="w",
        ).pack(side=tk.LEFT)
        add_collection = icon_label(
            cat_header, "add", size=FONTS.size_small, fg=theme.text_secondary,
            bg=theme.bg_dark, cursor="hand2", padx=scaled_px(inner, 6), pady=scaled_px(inner, 2),
        )
        add_collection.pack(side=tk.RIGHT)
        make_keyboard_activatable(add_collection, self._add_new_category_dialog, accessible_name=_("Create a collection"))
        Tooltip(add_collection, _("Create a collection"))

        self.categories_frame = tk.Frame(inner, bg=theme.bg_dark)
        self.categories_frame.pack(fill=tk.X, padx=inset, pady=(0, scaled_px(inner, 14)))

        # Reading: highlights waiting for review. The count fills in from
        # _refresh_highlights_due.
        reading_header = tk.Frame(inner, bg=theme.bg_dark)
        reading_header.pack(fill=tk.X, padx=inset + scaled_px(inner, 11), pady=(0, scaled_px(inner, 4)))
        tk.Label(
            reading_header, text=_("Reading"), bg=theme.bg_dark,
            fg=theme.text_muted, font=FONTS.small(), anchor="w",
        ).pack(side=tk.LEFT)
        reading = tk.Frame(inner, bg=theme.bg_dark)
        reading.pack(fill=tk.X, padx=inset, pady=(0, scaled_px(inner, 14)))
        review_hint = _("Review the highlights that are due")
        highlights = self._nav_row(
            reading, text=_("Highlights due"), icon="highlight",
            command=self._review_highlights, accessible_name=review_hint, tooltip=review_hint,
        )
        self._highlights_due_label = highlights.count
        queue_hint = _("Open Read Later queue")
        self._nav_row(
            reading, text=_("Reading queue"), icon="clock",
            command=self._show_read_later_queue, accessible_name=queue_hint, tooltip=queue_hint,
        )

        # Workflows appear only once a research trail exists.
        self._flows_section = tk.Frame(inner, bg=theme.bg_dark)
        flows_header = tk.Frame(self._flows_section, bg=theme.bg_dark)
        flows_header.pack(fill=tk.X, padx=inset + scaled_px(inner, 11), pady=(0, scaled_px(inner, 4)))
        tk.Label(
            flows_header, text=_("Workflows"), bg=theme.bg_dark,
            fg=theme.text_muted, font=FONTS.small(), anchor="w",
        ).pack(side=tk.LEFT)
        self._flows_count_label = tk.Label(
            flows_header, text="", bg=theme.bg_dark, fg=theme.text_muted, font=FONTS.small(),
        )
        self._flows_count_label.pack(side=tk.RIGHT, padx=(0, scaled_px(inner, 10)))
        self._flows_frame = tk.Frame(self._flows_section, bg=theme.bg_dark)
        self._flows_frame.pack(fill=tk.X, padx=inset, pady=(0, scaled_px(inner, 14)))

        # ----- WORKSPACE: everything right of the sidebar -----
        self.workspace = tk.Frame(self.main_container, bg=theme.bg_primary)
        self.workspace.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content = tk.Frame(self.workspace, bg=theme.bg_primary)
        content.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._workspace_body = content

        self.content_area = tk.Frame(content, bg=theme.bg_primary)
        self.content_area.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._create_library_toolbar()
        self._create_collection_summary()

        self.list_frame = tk.Frame(self.content_area, bg=theme.bg_primary)

        # Logical columns stay the same for the native accessible list and the
        # semantic snapshot; the designed list lays them out as rows.
        columns = ("title", "organization", "saved", "status", "favorite")
        self.tree = BookmarkListWidget(
            self.list_frame, columns=columns, show="tree headings",
            selectmode="extended"
        )
        self.tree.heading("#0", text=_("Site"))
        self.tree.column("#0", width=180, stretch=False, minwidth=150)
        self.tree.heading("title", text=_("Title"))
        self.tree.column("title", width=280, minwidth=210)
        self.tree.heading("organization", text=_("Collection / Tags"))
        self.tree.column("organization", width=160, minwidth=135)
        self.tree.heading("saved", text=_("Saved"))
        self.tree.column("saved", width=92, minwidth=82)
        self.tree.heading("status", text=_("Status"))
        self.tree.column("status", width=108, minwidth=98)
        self.tree.heading("favorite", text=_("Pinned"))
        self.tree.column("favorite", width=70, stretch=False, minwidth=64)

        tree_scroll_y = None
        if not getattr(self.tree, "uses_internal_scrollbars", False):
            tree_scroll_y = ttk.Scrollbar(self.list_frame, orient="vertical", command=self.tree.yview)
            tree_scroll_x = ttk.Scrollbar(self.list_frame, orient="horizontal", command=self.tree.xview)
            self.tree.configure(
                yscrollcommand=self.tree.follow_scroll(tree_scroll_y.set),
                xscrollcommand=tree_scroll_x.set,
            )
        self.tree.tag_configure("oddrow", background=theme.bg_primary)
        self.tree.tag_configure("evenrow", background=theme.bg_secondary)
        self.tree.tag_configure("broken", foreground=theme.accent_error)
        self.tree.tag_configure("pinned", foreground=theme.accent_warning)
        self.tree.set_column_foreground("status", lambda value: _status_color(value, get_theme()))

        table_footer = tk.Frame(self.list_frame, bg=theme.bg_primary)
        table_footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.library_footer_label = wrap_to_width(tk.Label(
            table_footer, text=_("Showing bookmarks in this view"),
            bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
        ))
        # The row menu (open, move, sort, delete and the rest) used to be
        # reachable from the keyboard only through Shift+F10. This button puts
        # it in the Tab order.
        self.row_actions_btn = ModernButton(
            table_footer, text=_("Row actions"), style="ghost",
            command=self._show_context_menu, padx=8, pady=2, font=FONTS.small(),
            tooltip=_("Actions and sorting for the selected bookmarks"),
        )
        self.row_actions_btn.pack(side=tk.RIGHT, padx=(0, 2), pady=(6, 4))
        self.library_footer_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 8), pady=(8, 6))
        # Scrolling fetches the next page too. The button is the same action for
        # anyone who never scrolls, and only shows while rows are still waiting.
        self.load_more_btn = ModernButton(
            table_footer, text=_("Show more"), command=self._load_more_bookmarks, style="ghost",
            padx=8, pady=2, font=FONTS.small(), tooltip=_("Load the next page of this view"),
        )

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        if tree_scroll_y is not None:
            tree_scroll_y.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Double-1>", self._on_item_double_click)
        self.tree.bind("<Return>", lambda e: self._open_selected())
        self.tree.bind("<space>", self._toggle_pin_from_keyboard)
        self.tree.bind("<Button-3>", self._show_context_menu)
        self.tree.bind("<Shift-F10>", self._show_context_menu)
        self.tree.bind("<KeyPress-Menu>", self._show_context_menu)
        self.tree.bind("<ButtonRelease-1>", self._on_library_table_release, add="+")
        self.tree.bind("<<TreeviewSelect>>", self._on_selection_change)
        self.tree.bind("<<TreeviewSort>>", self._on_table_sorted)
        self.tree.bind("<<TableRowsLoaded>>", self._refresh_table_semantic_status)
        self.tree.bind("<Control-MouseWheel>", self._on_mousewheel_zoom)
        self.list_frame.bind("<Control-MouseWheel>", self._on_mousewheel_zoom)

        self._create_selection_bar()

        self.empty_state = EmptyState(
            self.content_area,
            on_import=self._show_import_dialog,
            on_add=self._add_bookmark,
            on_organize=self._show_tools_menu,
            on_search=self._focus_search,
        )
        self.filtered_empty_state = FilteredEmptyState(
            self.content_area,
            on_clear=self._clear_search,
            on_add=self._add_bookmark
        )

        self.list_frame.pack(
            fill=tk.BOTH, expand=True,
            padx=DesignTokens.CONTENT_PAD_X, pady=(0, DesignTokens.SPACE_SM),
        )

        # ----- RIGHT RAIL: the selected bookmark's details -----
        right_sidebar = tk.Frame(
            content, bg=theme.bg_primary,
            width=scaled_px(content, DesignTokens.RIGHT_SIDEBAR_WIDTH),
        )
        right_sidebar.pack(side=tk.RIGHT, fill=tk.Y, before=self.content_area)
        right_sidebar.pack_propagate(False)
        self._right_sidebar = right_sidebar
        self._right_rail_user_hidden = False
        tk.Frame(right_sidebar, bg=theme.border_muted, width=1).pack(side=tk.LEFT, fill=tk.Y)

        self.right_scroll = ScrollableFrame(right_sidebar, bg=theme.bg_primary)
        self.right_scroll.pack(fill=tk.BOTH, expand=True)

        self._create_right_rail_header()
        self._right_rail_focus = tk.Frame(self.right_scroll.inner, bg=theme.bg_primary)
        self._right_rail_assistant = tk.Frame(self.right_scroll.inner, bg=theme.bg_primary)

        # The assistant remains available as an explicit destination without
        # competing with the selected bookmark or the viewport at startup.
        self.chat_panel = None

        self.bookmark_inspector = BookmarkDetailPanel(
            self._right_rail_focus,
            on_edit=lambda _bookmark: self._edit_selected(),
            on_open=self._open_bookmark,
            on_open_offline=self._open_offline_copy,
            on_delete=lambda _bookmark: self._delete_selected(),
            on_close=lambda: self._set_right_rail_user_visibility(False),
            on_retry_processing=self._retry_processing_event,
            on_remove_processing=self._remove_processing_event,
            on_set_reminder=self._set_reminder,
            request_similar=self._request_similar,
            on_select_similar=self._select_bookmark_by_id,
            on_file_into=self._file_into_category,
            favicon_for=self._favicon_path_for,
            collection_color=self._collection_color,
        )
        self.bookmark_inspector.pack(fill=tk.BOTH, expand=True)
        self._set_right_rail_mode("focus")
        # The shell is rebuilt on every theme change. Binding again each time
        # stacked one more handler per rebuild on the root window.
        if not getattr(self, "_shell_configure_bound", False):
            self.root.bind("<Configure>", self._on_shell_viewport_configure, add="+")
            self._shell_configure_bound = True
        self.root.after_idle(lambda: self._apply_right_rail_visibility(
            self.root.winfo_width() >= 1400
        ))

    def _create_sidebar_brand(self, sidebar):
        """The app mark and name at the top of the sidebar."""
        theme = get_theme()
        brand = tk.Frame(sidebar, bg=theme.bg_dark)
        brand.pack(side=tk.TOP, fill=tk.X, padx=scaled_px(sidebar, 16),
                   pady=(scaled_px(sidebar, 16), scaled_px(sidebar, 14)))
        mark = tk.Label(brand, bg=theme.bg_dark)
        image = _brand_mark_image(brand, scaled_px(brand, 24))
        if image is not None:
            mark.configure(image=image)
            mark.image = image
        else:
            mark.configure(
                text=_("B"), bg=theme.accent_primary, fg=readable_text_on(theme.accent_primary),
                font=FONTS.small(bold=True), padx=6, pady=2,
            )
        mark.pack(side=tk.LEFT, padx=(0, scaled_px(brand, 10)))
        tk.Label(
            brand, text=APP_NAME, bg=theme.bg_dark, fg=theme.text_primary,
            font=FONTS.body(bold=True), anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        Tooltip(mark, _("Your library stays on this device"))

    def _create_library_toolbar(self):
        """Title and count on the left; search, import, add and more on the right."""
        theme = get_theme()
        toolbar = tk.Frame(self.content_area, bg=theme.bg_primary)
        toolbar.pack(fill=tk.X, padx=DesignTokens.CONTENT_PAD_X,
                     pady=(scaled_px(self.content_area, 14), scaled_px(self.content_area, 10)))
        self.content_header = toolbar

        heading = tk.Frame(toolbar, bg=theme.bg_primary)
        heading.pack(side=tk.LEFT)
        self.count_label = tk.Label(
            heading, text=_("All bookmarks"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.hero(bold=True), anchor="w",
        )
        self.count_label.pack(side=tk.LEFT)
        self.library_context_label = tk.Label(
            heading, text="", bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.hero(bold=False), anchor="w",
        )
        self.library_context_label.pack(side=tk.LEFT, padx=(scaled_px(heading, 10), 0))
        # Kept as a lightweight state target for refresh paths.
        self.view_hint_label = tk.Label(
            toolbar, text=_("Updated just now"), bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.tiny(),
        )

        actions = tk.Frame(toolbar, bg=theme.bg_primary)
        actions.pack(side=tk.RIGHT)
        self.more_btn = ModernButton(
            actions, text="", icon="more", command=self._show_shell_actions_menu,
            tooltip=_("Export, assistant, tools, and settings"), padx=8, pady=5,
            accessible_name=_("More"),
        )
        self.more_btn.pack(side=tk.RIGHT)
        add_btn = ModernButton(
            actions, text=_("New bookmark"), icon="add", style="primary",
            command=self._add_bookmark, tooltip=_("Add one bookmark manually"),
            padx=12, pady=5, font=FONTS.small(bold=True),
        )
        add_btn.pack(side=tk.RIGHT, padx=(0, scaled_px(actions, 8)))
        import_btn = ModernButton(
            actions, text=_("Import"), icon="import", command=self._show_import_dialog,
            tooltip=_("Open guided import paths for browsers, services, and files"),
            padx=12, pady=5, font=FONTS.small(bold=True),
        )
        import_btn.pack(side=tk.RIGHT, padx=(0, scaled_px(actions, 8)))
        # Compatibility handles used by theme/menu refresh paths.
        self.ai_btn = self.more_btn
        self.tools_btn = self.more_btn
        self.settings_btn = self.more_btn
        self.theme_dropdown = None

        search_frame = tk.Frame(
            toolbar, bg=theme.bg_secondary,
            highlightbackground=theme.border, highlightcolor=theme.border_active,
            highlightthickness=1,
        )
        self.search_frame = search_frame
        self._search_icon_label = icon_label(
            search_frame, "search", size=FONTS.size_small, fg=theme.text_muted, bg=theme.bg_secondary,
        )
        self._search_icon_label.pack(side=tk.LEFT, padx=(scaled_px(toolbar, 10), scaled_px(toolbar, 4)))

        self.search_var = tk.StringVar()
        self.search_var.trace_add('write', self._on_search_change)
        self.search_entry = accessible(tk.Entry(
            search_frame, textvariable=self.search_var,
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, bd=0, relief=tk.FLAT,
            font=FONTS.small(), width=1,
        ), _("Search library"))
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=scaled_px(toolbar, 6), padx=(2, 4))
        Tooltip(self.search_entry,
               "Search by title, URL, category, or tags.\n"
               "Filters: tag: category: domain: title: url:\n"
               "  content: before: after: is: has: visits:>N regex:\n"
               "Type a prefix (e.g. tag:) for suggestions.")

        self._search_placeholder = _("Search bookmarks")
        self._suppress_search_callback = True
        self.search_entry.insert(0, self._search_placeholder)
        self.search_entry.configure(fg=theme.text_muted)
        self._suppress_search_callback = False
        self.search_entry.bind("<FocusIn>", self._on_search_focus_in)
        self.search_entry.bind("<FocusOut>", self._on_search_focus_out)
        self.search_entry.bind("<Return>", self._on_search_submit)

        self.clear_search_btn = icon_label(
            search_frame, "close", size=FONTS.size_tiny, fg=theme.text_muted,
            bg=theme.bg_secondary, cursor="hand2", padx=4,
        )
        make_keyboard_activatable(self.clear_search_btn, self._clear_search, accessible_name=_("Clear search and filters"))
        self.clear_search_btn.bind("<Enter>", lambda e: self.clear_search_btn.configure(fg=theme.accent_error))
        self.clear_search_btn.bind("<Leave>", lambda e: self.clear_search_btn.configure(fg=theme.text_muted))
        Tooltip(self.clear_search_btn, _("Clear search and filters"))

        self._nl_search_mode = False
        self._nl_toggle_btn = tk.Label(
            search_frame, text=_("AI"), bg=theme.bg_tertiary,
            fg=theme.text_secondary, font=FONTS.tiny(bold=True),
            padx=scaled_px(toolbar, 7), pady=1, cursor="hand2",
        )
        # Ahead of the entry in the packing order, so a narrow toolbar
        # shortens the entry rather than squeezing the chips away.
        self._nl_toggle_btn.pack(side=tk.RIGHT, padx=(2, scaled_px(toolbar, 6)), before=self.search_entry)
        make_keyboard_activatable(self._nl_toggle_btn, self._toggle_nl_search, accessible_name=_("Interpret the query as natural language"))
        Tooltip(self._nl_toggle_btn, _("Interpret the query as natural language"))

        # An icon, not a word: the entry keeps its room in a narrow toolbar.
        self.saved_search_btn = icon_label(
            search_frame, "clock", size=FONTS.size_small, fg=theme.text_muted,
            bg=theme.bg_secondary, padx=scaled_px(toolbar, 5), pady=1, cursor="hand2",
        )
        self.saved_search_btn.pack(side=tk.RIGHT, padx=(2, 2), before=self.search_entry)
        make_keyboard_activatable(
            self.saved_search_btn, self._show_saved_search_menu,
            accessible_name=_("Saved and recent searches"),
        )
        Tooltip(self.saved_search_btn, _("Saved and recent searches"))

        # The search box takes what the heading and buttons leave, within a
        # comfortable range, instead of stretching across a wide window.
        search_frame.pack(side=tk.RIGHT, padx=(scaled_px(toolbar, 16), scaled_px(toolbar, 10)))
        search_frame.pack_propagate(False)
        search_frame.configure(height=scaled_px(toolbar, DesignTokens.INPUT_HEIGHT))

        # A short toolbar drops the words from Import, then New bookmark,
        # before the search box goes under its minimum; they come back in the
        # reverse order as the window widens.
        def fit_search(event=None):
            width = toolbar.winfo_width()
            if width <= 1:
                return
            minimum = scaled_px(toolbar, 200)
            spare = width - heading.winfo_reqwidth() - actions.winfo_reqwidth() - scaled_px(toolbar, 44)
            for button in (add_btn, import_btn):
                if button.compact and spare - button.text_room() >= minimum:
                    spare -= button.text_room()
                    button.set_compact(False)
            for button in (import_btn, add_btn):
                if spare < minimum and not button.compact:
                    spare += button.text_room()
                    button.set_compact(True)
            search_frame.configure(width=max(minimum, min(scaled_px(toolbar, 360), spare)))

        toolbar.bind("<Configure>", fit_search, add="+")
        # A new heading (a collection's name) changes the room without
        # resizing the toolbar.
        heading.bind("<Configure>", fit_search, add="+")
        # Tk sizes the buttons at idle, so a fit that just brought their words
        # back read their old width. Their resize fits the row again with the
        # real one; dropping and restoring words use the same test, so it settles.
        actions.bind("<Configure>", fit_search, add="+")

    def _nav_row(self, parent, *, text, command, accessible_name, icon=None, dot=None,
                 count="", active=False, tooltip="", indent=0, is_active=None):
        """One sidebar row: an icon or color dot, the name and a muted count.

        The selected row gets a tinted fill and a 3 px accent bar on its left.
        ``is_active`` tells hover and focus which rows to leave painted.
        """
        theme = get_theme()
        bg = theme.bg_tertiary if active else theme.bg_dark
        row = tk.Frame(parent, bg=bg, cursor="hand2")
        row.pack(fill=tk.X, pady=1)
        marker = tk.Frame(row, width=scaled_px(row, 3), bg=theme.accent_primary if active else bg)
        marker.pack(side=tk.LEFT, fill=tk.Y)
        lead_pad = (scaled_px(row, 8 + indent), scaled_px(row, 8))
        if icon:
            lead = icon_label(
                row, icon, size=FONTS.size_body, bg=bg,
                fg=theme.text_primary if active else theme.text_secondary,
            )
        else:
            lead = tk.Label(row, bg=bg)
            image = circle_image(row, scaled_px(row, 8), dot or theme.text_muted)
            if image is not None:
                lead.configure(image=image, width=scaled_px(row, 14))
                lead.image = image
            else:
                lead.configure(text=_("●"), fg=dot or theme.text_muted, font=FONTS.tiny())
        lead.pack(side=tk.LEFT, padx=lead_pad)
        name = tk.Label(
            row, text=text, bg=bg, fg=theme.text_primary if active else theme.text_secondary,
            font=FONTS.body(), anchor="w", pady=scaled_px(row, 5), cursor="hand2",
        )
        count_label = tk.Label(
            row, text=count, bg=bg, fg=theme.text_secondary if active else theme.text_muted,
            font=FONTS.small(), cursor="hand2",
        )
        count_label.pack(side=tk.RIGHT, padx=(scaled_px(row, 4), scaled_px(row, 10)))
        name.pack(side=tk.LEFT, fill=tk.X, expand=True)
        parts = SimpleNamespace(row=row, name=name, count=count_label, marker=marker, lead=lead)
        active_now = is_active or (lambda: False)

        def paint(hover: bool) -> None:
            self._paint_nav_row(parts, active_now(), hover)

        for widget in (row, name, count_label, lead):
            widget.bind("<Enter>", lambda _e: paint(True), add="+")
            widget.bind("<Leave>", lambda _e: paint(False), add="+")
        make_keyboard_activatable(row, command, accessible_name=accessible_name)
        route_pointer_to_control(row, name, count_label, lead)
        row.bind("<FocusIn>", lambda _e: paint(True), add="+")
        row.bind("<FocusOut>", lambda _e: paint(False), add="+")
        if tooltip:
            Tooltip(row, tooltip)
        return parts

    def _paint_nav_row(self, parts, active: bool, hover: bool = False):
        """Apply one visual state to a sidebar row."""
        theme = get_theme()
        bg = theme.bg_tertiary if active else (theme.bg_hover if hover else theme.bg_dark)
        strong = active or hover
        try:
            parts.row.configure(bg=bg)
            parts.marker.configure(bg=theme.accent_primary if active else bg)
            parts.name.configure(bg=bg, fg=theme.text_primary if strong else theme.text_secondary)
            parts.count.configure(bg=bg, fg=theme.text_secondary if strong else theme.text_muted)
            parts.lead.configure(bg=bg)
            if parts.lead.cget("text") and not parts.lead.cget("image"):
                parts.lead.configure(fg=theme.text_primary if strong else theme.text_secondary)
        except tk.TclError:
            pass

    def _show_shell_actions_menu(self):
        """Every secondary destination in one themed menu, one Tab stop away."""
        self._show_menu(self.more_btn, [
            (_("Undo"), self._undo),
            (_("Redo"), self._redo),
            (_("Select All"), self._select_all_bookmarks),
            (_("Refresh"), self._refresh_all),
            (_("Command Palette"), self._show_command_palette),
            (None, None),
            (_("Export bookmarks…"), self._show_export_dialog),
            (_("Restore from Backup…"), self._show_restore_dialog),
            (_("Trash…"), self._show_trash),
            (None, None),
            (_("Ask your library"), self._show_right_rail_assistant),
            (_("Assistant tools…"), self._show_ai_menu),
            (_("Library tools"), self._show_tools_menu),
            (
                _("Hide details panel") if self._right_rail_visible() else _("Show details panel"),
                self._toggle_right_rail,
            ),
            (None, None),
            (_("Settings"), self._show_settings_menu),
            (_("Search Syntax"), self._show_search_syntax_help),
            (_("Keyboard Navigation"), self._show_keyboard_navigation),
            (_("About"), self._show_about_dialog),
        ], align_right=True)

    def _show_menu(self, anchor, items, *, align_right: bool = False):
        """A themed drop-down under ``anchor``; native Windows menus ignore the theme."""
        anchor.update_idletasks()
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + scaled_px(anchor, 4)
        menu = popup_menu(self.root, items, x, y)
        if align_right and isinstance(menu, StyledDropdownMenu):
            menu.update_idletasks()
            right = anchor.winfo_rootx() + anchor.winfo_width()
            menu.geometry(f"+{max(0, right - menu.winfo_reqwidth())}+{y}")
        return menu

    def _create_right_rail_header(self):
        """A quiet heading for the details rail, with the close control."""
        theme = get_theme()
        header = tk.Frame(self.right_scroll.inner, bg=theme.bg_primary)
        header.pack(fill=tk.X, padx=(DesignTokens.PANEL_PAD + 4, DesignTokens.PANEL_PAD - 4),
                    pady=(scaled_px(header, 12), 0))
        self._right_rail_title_label = tk.Label(
            header, text=_("Details"), bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.small(), anchor="w",
        )
        self._right_rail_title_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        # The rail subtitle stays as a state target for the assistant mode.
        self._right_rail_subtitle_label = tk.Label(
            header, text="", bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.tiny(),
        )
        close = icon_label(
            header, "close", size=FONTS.size_tiny, fg=theme.text_muted, bg=theme.bg_primary,
            cursor="hand2", padx=scaled_px(header, 7), pady=scaled_px(header, 5),
        )
        close.pack(side=tk.RIGHT)
        close.bind("<Enter>", lambda _e: close.configure(fg=theme.text_primary))
        close.bind("<Leave>", lambda _e: close.configure(fg=theme.text_muted))
        make_keyboard_activatable(
            close,
            lambda: self._set_right_rail_user_visibility(False),
            accessible_name=_("Close details panel"),
        )
        Tooltip(close, _("Close details panel"))

    def _set_right_rail_mode(self, mode: str):
        """Switch between contextual focus and the optional assistant."""
        focus = getattr(self, "_right_rail_focus", None)
        assistant = getattr(self, "_right_rail_assistant", None)
        if focus is None or assistant is None:
            return
        mode = "assistant" if mode == "assistant" else "focus"
        if mode == "assistant":
            self._ensure_chat_panel()
        focus.pack_forget()
        assistant.pack_forget()
        target = assistant if mode == "assistant" else focus
        target.pack(fill=tk.BOTH, expand=True)
        title = _("Ask your library") if mode == "assistant" else _("Details")
        subtitle = _("Answers grounded in your saved sources") if mode == "assistant" else ""
        self._right_rail_title_label.configure(text=title)
        self._right_rail_subtitle_label.configure(text=subtitle)
        self._right_rail_active_mode = mode

    def _ensure_chat_panel(self):
        """Create the assistant only when the user opens that destination."""
        panel = getattr(self, "chat_panel", None)
        if panel is not None:
            return panel
        panel = ChatPanel(
            self._right_rail_assistant,
            on_ask=self._on_chat_ask,
            on_bookmark_click=self._on_chat_bookmark_click,
            on_cancel=self._on_chat_cancel,
        )
        panel.pack(fill=tk.X, pady=(DesignTokens.SPACE_SM, DesignTokens.SPACE_MD))
        self.chat_panel = panel
        return panel

    def _set_right_rail_tab(self, tab_name: str):
        """Compatibility bridge for callers using the previous tab contract."""
        self._set_right_rail_mode("focus" if tab_name == "selected" else "assistant")

    def _show_right_rail_assistant(self):
        """Reveal the assistant as a deliberate, reversible rail mode."""
        self._set_right_rail_user_visibility(True)
        self._set_right_rail_mode("assistant")
        entry = getattr(getattr(self, "chat_panel", None), "_entry", None)
        if entry is not None:
            self.root.after_idle(entry.focus_set)

    def _update_right_rail_selection(self):
        """Turn a single row selection into an immediately useful inspector."""
        inspector = getattr(self, "bookmark_inspector", None)
        if inspector is None:
            return
        selected_ids = list(getattr(self, "selected_bookmarks", []) or [])
        if len(selected_ids) != 1:
            inspector.clear(
                _("Select one bookmark to inspect")
                if not selected_ids
                else _("Select a single bookmark to inspect its details")
            )
            return
        bookmark = self.bookmark_manager.get_bookmark(selected_ids[0])
        if bookmark is None:
            inspector.clear(_("This bookmark is no longer available"))
            return
        inspector.show_bookmark(bookmark)
        self._set_right_rail_mode("focus")
        if (
            self.root.winfo_width() >= 1400
            and not getattr(self, "_right_rail_user_hidden", False)
        ):
            self._apply_right_rail_visibility(True)

    def _retry_processing_event(
        self,
        bookmark,
        event: ProcessingTimelineEvent,
    ) -> None:
        """Retry one bounded local processing step from the focus rail."""
        current = self.bookmark_manager.get_bookmark(getattr(bookmark, "id", None))
        if current is None:
            return
        operation = str(event.operation or "local processing").replace("_", " ")
        self._set_status(format_message("Retrying {operation}…", operation=operation))

        import threading

        def worker() -> None:
            try:
                succeeded, detail = self._perform_processing_retry(current, event)
            except Exception as exc:
                succeeded = False
                detail = sanitize_processing_error(exc)
            self._post_to_ui(
                lambda: self._finish_processing_action(
                    current, succeeded, detail, retry=True,
                )
            )

        threading.Thread(target=worker, daemon=True).start()

    def _remove_processing_event(
        self,
        bookmark,
        event: ProcessingTimelineEvent,
    ) -> None:
        """Remove one derived artifact while retaining its bookmark row."""
        current = self.bookmark_manager.get_bookmark(getattr(bookmark, "id", None))
        if current is None:
            return
        self._set_status(format_message(
            "Removing {operation}…",
            operation=str(event.operation or "derived artifact").replace("_", " "),
        ))

        import threading

        def worker() -> None:
            vector_store = None
            try:
                if event.operation == "embedding":
                    from bookmark_organizer_pro.services.embeddings import EmbeddingService
                    from bookmark_organizer_pro.services.vector_store import VectorStore

                    # The index's own model, whatever this bookmark was embedded with.
                    embedder = EmbeddingService()
                    vector_store = VectorStore(
                        embedder,
                        source_digest_resolver=lambda bookmark_id: self._bookmark_source_digest(bookmark_id),
                    )
                succeeded, detail = ProcessingTimelineService().remove_derived_artifact(
                    current, event, vector_store=vector_store,
                )
            except Exception as exc:
                succeeded = False
                detail = sanitize_processing_error(exc)
            self._post_to_ui(
                lambda: self._finish_processing_action(
                    current, succeeded, detail, retry=False,
                )
            )

        threading.Thread(target=worker, daemon=True).start()

    def _perform_processing_retry(self, bookmark, event: ProcessingTimelineEvent) -> tuple[bool, str]:
        """Dispatch retry actions without exposing source data in the result."""
        operation = str(event.operation or "").strip().lower()
        if operation == "snapshot":
            from bookmark_organizer_pro.services.snapshot import SnapshotArchiver

            succeeded, _detail = SnapshotArchiver().snapshot(bookmark)
            return succeeded, _("Offline snapshot captured") if succeeded else _("Offline snapshot failed")
        if operation in {"ingest", "extraction"}:
            from bookmark_organizer_pro.services.ingest import ContentIngestor

            result = ContentIngestor().ingest_bookmark(bookmark)
            changed = result.apply_to(bookmark)
            verdict = result.suitability
            if result.success and (verdict is None or verdict.state in {SUITABLE, MARGINAL}):
                return True, (
                    _("Content extraction completed")
                    if verdict is None or verdict.state == SUITABLE
                    else suitability_message(verdict)
                )
            if changed:
                # The caller only saves a success, and the verdict is worth keeping.
                self._post_to_ui(lambda: self.bookmark_manager.update_bookmark(bookmark))
            if verdict is not None:
                return False, suitability_message(verdict)
            return False, sanitize_processing_error(result.error or "Content extraction failed")
        if operation == "metadata":
            from bookmark_organizer_pro.utils.metadata import (
                fetch_page_metadata,
                fill_missing_metadata,
            )

            metadata = fetch_page_metadata(bookmark.url)
            if fill_missing_metadata(bookmark, metadata):
                return True, _("Metadata refreshed")
            if any(metadata.values()):
                return True, _("Nothing was missing, so the title and description you have were kept")
            return False, _("Metadata was unavailable")
        if operation == "link_check":
            from bookmark_organizer_pro.link_checker import (
                NO_ANSWER_STATUSES,
                SKIPPED_STATUSES,
                LinkChecker,
            )
            from bookmark_organizer_pro.services.dead_link_scanner import apply_check_verdict

            valid, status = LinkChecker(max_workers=1)._check_url(bookmark)
            if not apply_check_verdict(bookmark, valid, status):
                if status in SKIPPED_STATUSES:
                    return True, _(
                        "Private, local and intranet addresses aren't checked, "
                        "so the link was left unchanged"
                    )
                if status in NO_ANSWER_STATUSES:
                    return True, _("The site didn't answer, so the link was left unchanged")
                return True, format_message(
                    "Host is rate limiting us ({status}); the link was left unchanged",
                    status=status or 0,
                )
            return True, format_message("Link check completed ({status})", status=status or 0)
        if operation == "youtube_transcript":
            from bookmark_organizer_pro.services.youtube_transcript import YouTubeTranscriptService

            result = YouTubeTranscriptService().capture(
                bookmark, language=event.language or "en",
            )
            if result.success:
                YouTubeTranscriptService().apply(bookmark, result)
                return True, _("YouTube transcript captured")
            return False, sanitize_processing_error(result.error or "Transcript capture failed")
        if operation == "embedding":
            from bookmark_organizer_pro.services.embeddings import EmbeddingService
            from bookmark_organizer_pro.services.vector_store import VectorStore

            # The index's own model: another one would publish a generation
            # holding only this bookmark and drop the rest of the index.
            embedder = EmbeddingService()
            vector_store = VectorStore(
                embedder,
                source_digest_resolver=lambda bookmark_id: self._bookmark_source_digest(bookmark_id),
            )
            source = EmbeddingService.bookmark_source_text(bookmark)
            chunks = embedder.chunk_text(source)
            rows = vector_store.upsert_bookmark(int(bookmark.id), chunks)
            if rows:
                bookmark.embedding_model = embedder.resolved_model_name
                bookmark.embedding_dim = embedder.dim
                return True, _("Search index updated")
            return False, _("Search index could not be updated")
        return False, _("This processing step cannot be retried")

    def _finish_processing_action(
        self,
        bookmark,
        succeeded: bool,
        detail: str,
        *,
        retry: bool,
    ) -> None:
        """Persist a completed action and refresh the selected-bookmark rail."""
        if succeeded:
            try:
                self.bookmark_manager.update_bookmark(bookmark)
            except Exception as exc:
                succeeded = False
                detail = sanitize_processing_error(exc)
        self._refresh_all()
        self._update_right_rail_selection()
        verb = _("Retry complete") if retry else _("Artifact removal complete")
        if succeeded:
            self._set_status(format_message("{verb}: {detail}", verb=verb, detail=detail))
            self._show_toast(detail, "success")
        else:
            self._set_status(format_message("Processing action failed: {detail}", detail=detail))
            self._show_toast(detail, "error")

    def _bookmark_source_digest(self, bookmark_id: int):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService

        bookmark = self.bookmark_manager.get_bookmark(bookmark_id)
        return EmbeddingService.bookmark_source_digest(bookmark) if bookmark else None

    def _on_library_table_release(self, event):
        """Make the trailing star a direct, discoverable pin control."""
        column_at_event = getattr(self.tree, "column_at_event", None)
        if column_at_event is None or column_at_event(event) != "favorite":
            return None
        item_id = self.tree.identify_row(event)
        if not item_id:
            return "break"
        self.root.after_idle(lambda value=str(item_id): self._toggle_pin_from_row(value))
        return "break"

    def _toggle_pin_from_row(self, item_id: str):
        """Select one rendered row and toggle its persisted pin state."""
        if item_id not in self.tree.get_children():
            return
        try:
            self.tree.selection_set(item_id, emit=False)
        except TypeError:
            self.tree.selection_set(item_id)
        self.selected_bookmarks = [int(item_id)]
        self._toggle_pin()

    def _toggle_pin_from_keyboard(self, _event=None):
        """Expose the direct Pinned-column operation without a pointer."""
        if not self.tree.selection():
            return "break"
        self._toggle_pin()
        return "break"

    def _show_library_collection_menu(self):
        """Filter the current library by a live collection list."""
        items = [(_("All collections"), lambda: self._select_category(""))]
        counts = self.bookmark_manager.get_category_counts()
        active = sorted((name for name, count in counts.items() if count), key=collation_key)
        if active:
            items.append((None, None))
        for category in active[:20]:
            items.append((
                format_message('{value_0}  ·  {value_1}', value_0=category, value_1=counts.get(category, 0)),
                lambda value=category: self._select_category(value),
            ))
        items.append((None, None))
        for collection in self._saved_smart_collections()[:20]:
            items.append((
                truncate_middle(collection.name, 60),
                lambda value=collection: self._apply_smart_collection(value),
            ))
        items.append((_("Smart collections…"), self._show_smart_collections))
        self._show_menu(self.collection_filter_btn, items)

    def _show_library_tag_menu(self):
        """Apply a search-backed tag filter from the library toolbar."""
        items = [(_("All tags"), self._clear_search)]
        counts = {}
        for bookmark in self.bookmark_manager.get_all_bookmarks():
            for tag in (*bookmark.tags, *bookmark.ai_tags):
                counts[tag] = counts.get(tag, 0) + 1
        if counts:
            items.append((None, None))
        for tag, count in sorted(counts.items(), key=lambda item: (-item[1], collation_key(item[0])))[:20]:
            items.append((
                format_message('#{value_0}  ·  {value_1}', value_0=tag, value_1=count),
                lambda value=tag: self._set_library_search(f"tag:{value}"),
            ))
        self._show_menu(self.tag_filter_btn, items)

    def _show_library_type_menu(self):
        """The sidebar's saved views, reachable from the filter row too."""
        items = [
            (label, lambda value=filter_name: self._apply_filter(value))
            for label, filter_name in (
                (_("Any status"), "All"), (_("Pinned"), "Pinned"),
                (pgettext("read-later", "Read later"), "Read Later"), (_("In progress"), "In Progress"),
                (_("Added this week"), "Recent"), (_("Needs review"), "Broken"),
                (_("Untagged"), "Untagged"),
            )
        ]
        self._show_menu(self.type_filter_btn, items)

    # Sort choices: label, logical column (None keeps the library order) and direction.
    LIBRARY_SORTS = (
        (N_("Recently saved"), None, False),
        (N_("Oldest first"), "saved", False),
        (N_("Title A to Z"), "title", False),
        (N_("Title Z to A"), "title", True),
        (N_("Site"), "#0", False),
        (N_("Collection"), "organization", False),
        (N_("Status"), "status", False),
    )
    # Header clicks reach orders the Sort menu doesn't list. Each gets its own
    # name, so the button never reads as the opposite of what the list shows.
    HEADER_SORT_LABELS = (
        (N_("Newest first"), "saved", True),
        (N_("Site, Z to A"), "#0", True),
        (N_("Collection, Z to A"), "organization", True),
        (N_("Status, reversed"), "status", True),
        (N_("Unpinned first"), "favorite", False),
        (N_("Pinned first"), "favorite", True),
    )

    def _show_library_sort_menu(self):
        """Order the whole view; Recently saved keeps pinned bookmarks first."""
        items = [
            (_(label), lambda column=column, reverse=reverse: self._set_library_sort(column, reverse))
            for label, column, reverse in self.LIBRARY_SORTS
        ]
        self._show_menu(self.sort_btn, items, align_right=True)

    def _set_library_sort(self, column, reverse: bool):
        if column is None:
            clear = getattr(self.tree, "clear_sort", None)
            if clear is not None:
                clear()
            self._refresh_bookmark_list()
        else:
            self.tree.restore_sort_state(column, reverse)
        self._update_sort_label()

    def _update_sort_label(self):
        button = getattr(self, "sort_btn", None)
        if button is None:
            return
        try:
            column, reverse = self.tree.sort_state()
        except Exception:
            column, reverse = None, False
        label = next(
            (
                name for name, key, direction in (*self.LIBRARY_SORTS, *self.HEADER_SORT_LABELS)
                if key == column and direction == bool(reverse)
            ),
            self.LIBRARY_SORTS[0][0],
        )
        button.set_text(format_message("Sort: {order}", order=_(label)))

    def _on_table_sorted(self, event=None):
        self._update_sort_label()
        self._refresh_table_semantic_status(event)

    def _set_library_search(self, query: str):
        """Set a structured query through the shared search contract."""
        self._show_only(query=str(query or ""))

    def _apply_right_rail_visibility(self, visible: bool) -> None:
        """Show or hide the fixed rail without constraining the library viewport."""
        rail = getattr(self, "_right_sidebar", None)
        # A rebuild can run this from a queued idle callback after the old
        # rail is destroyed and before the new one exists.
        if rail is None or not rail.winfo_exists():
            return
        if visible:
            if not rail.winfo_manager():
                rail.pack(side=tk.RIGHT, fill=tk.Y, before=self.content_area)
        elif rail.winfo_manager():
            rail.pack_forget()

    def _set_right_rail_user_visibility(self, visible: bool) -> None:
        """Persist a direct user choice independently of responsive collapse."""
        self._right_rail_user_hidden = not bool(visible)
        self._apply_right_rail_visibility(bool(visible))

    def _favicon_path_for(self, bookmark) -> str:
        lookup = getattr(getattr(self, "tree", None), "favicon_path", None)
        return lookup(bookmark.id) if lookup is not None else ""

    def _right_rail_visible(self) -> bool:
        rail = getattr(self, "_right_sidebar", None)
        try:
            return bool(rail is not None and rail.winfo_exists() and rail.winfo_manager())
        except tk.TclError:
            return False

    def _toggle_right_rail(self) -> None:
        """Show or hide the details panel from the More menu."""
        self._set_right_rail_user_visibility(not self._right_rail_visible())

    def _on_shell_viewport_configure(self, event) -> None:
        """Collapse the rail at laptop widths and restore it when room returns."""
        if event.widget is not self.root:
            return
        width = int(event.width)
        if width < 1400:
            self._apply_right_rail_visibility(False)
        elif not getattr(self, "_right_rail_user_hidden", False):
            self._apply_right_rail_visibility(True)

    # --- Chat panel handlers (R-60) -----------------------------------------

    def _on_chat_ask(self, question: str):
        import threading
        token = AICancellationToken()
        self._chat_cancel_token = token
        panel = self.chat_panel

        def _do_ask():
            try:
                from bookmark_organizer_pro.services.embeddings import EmbeddingService
                from bookmark_organizer_pro.services.rag_chat import CollectionChat
                from bookmark_organizer_pro.services.vector_store import VectorStore

                if not hasattr(self, "_chat_service") or self._chat_service is None:
                    emb = EmbeddingService()
                    def _source_digest(bookmark_id: int):
                        bookmark = self.bookmark_manager.get_bookmark(bookmark_id)
                        if bookmark is None:
                            return None
                        return EmbeddingService.bookmark_source_digest(bookmark)

                    vs = VectorStore(
                        emb,
                        source_digest_resolver=_source_digest,
                    )
                    self._chat_service = CollectionChat(self.ai_config, vs)

                turn = self._chat_service.ask(question, cancel_token=token)
                self._post_to_ui(lambda: panel.show_answer(
                    turn.answer, sources=turn.sources,
                ))
            except AIOperationCancelled:
                self._post_to_ui(panel.show_stopped)
            except AIBudgetExceeded as exc:
                err_text = f"Stopped: {str(exc)[:160]}"
                self._post_to_ui(lambda: panel.show_error(err_text))
            except Exception as exc:
                # Bind the message now: Python unbinds `exc` when the except
                # block exits, but this callback runs later on the UI thread.
                err_text = f"Error: {str(exc)[:100]}"
                self._post_to_ui(lambda: panel.show_error(err_text))

        threading.Thread(target=_do_ask, daemon=True).start()

    def _on_chat_cancel(self):
        token = getattr(self, "_chat_cancel_token", None)
        if token is not None:
            token.cancel()

    def _on_chat_bookmark_click(self, bookmark_id: int):
        bm = self.bookmark_manager.get_bookmark(bookmark_id)
        if bm:
            from bookmark_organizer_pro.ui.widget_runtime import _open_external_url
            _open_external_url(bm.url)

    # --- Sidebar refresh helpers (R-67) -------------------------------------

    def _refresh_flows_sidebar(self):
        from bookmark_organizer_pro.services.flows import FlowManager
        theme = get_theme()
        flows = FlowManager().list_flows()
        section = getattr(self, "_flows_section", None)
        for widget in self._flows_frame.winfo_children():
            widget.destroy()
        self._flows_count_label.config(text=str(len(flows)) if flows else "")
        if section is not None:
            if flows and not section.winfo_manager():
                section.pack(fill=tk.X)
            elif not flows:
                section.pack_forget()
        for flow in flows[:8]:
            self._nav_row(
                self._flows_frame,
                text=truncate_middle(flow.name, 28),
                dot=theme.accent_purple,
                command=lambda: None,
                accessible_name=format_message("Workflow: {name}", name=flow.name),
            )

    def _select_bookmark_by_id(self, bookmark_id: int):
        item_id = str(bookmark_id)
        if not self.tree.ensure_loaded(item_id):
            # A search, filter or collection is hiding it.
            self._clear_search()
        if self.tree.ensure_loaded(item_id):
            self.tree.selection_set(item_id)
            self.tree.see(item_id)
            self.tree.focus(item_id)
