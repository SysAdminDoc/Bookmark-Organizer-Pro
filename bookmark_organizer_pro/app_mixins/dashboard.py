"""Dashboard, summary, selection bar, and status UI for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from collections import Counter
from tkinter import ttk

from bookmark_organizer_pro.constants import APP_VERSION
from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.ui.components import EnhancedProgressBar, FaviconStatusDisplay
from bookmark_organizer_pro.ui.foundation import FONTS, DesignTokens, format_compact_count, scaled_px
from bookmark_organizer_pro.ui.tk_interactions import accessible
from bookmark_organizer_pro.ui.view_models import build_collection_summary
from bookmark_organizer_pro.ui.widgets import ModernButton, get_theme


class DashboardActionsMixin:
    """Collection summary, selection bar, and status widgets."""

    def _create_collection_summary(self):
        """Create the library query/filter toolbar below the collection header."""
        theme = get_theme()
        self.collection_summary_frame = tk.Frame(
            self.content_area, bg=theme.bg_primary,
            highlightbackground=theme.border_muted, highlightthickness=0,
        )
        self.collection_summary_frame.pack(
            fill=tk.X, padx=DesignTokens.CONTENT_PAD_X, pady=(0, 12),
        )
        query_row = tk.Frame(self.collection_summary_frame, bg=theme.bg_primary)
        query_row.pack(fill=tk.X, pady=(0, 12))

        local_search = tk.Frame(
            query_row, bg=theme.bg_secondary,
            highlightbackground=theme.border_muted, highlightthickness=1,
        )
        tk.Label(
            local_search, text=_("⌕"), bg=theme.bg_secondary,
            fg=theme.text_muted, font=FONTS.body(),
        ).pack(side=tk.LEFT, padx=(11, 5))
        self.library_search_entry = accessible(tk.Entry(
            local_search, textvariable=self.search_var, bg=theme.bg_secondary,
            fg=theme.text_primary, insertbackground=theme.text_primary,
            bd=0, font=FONTS.small(), width=1,
        ), _("Search library"))
        self.library_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=8, padx=(0, 8))
        self.library_search_entry.bind(
            "<FocusIn>",
            lambda event: (
                local_search.configure(highlightbackground=theme.accent_primary),
                self._on_search_focus_in(event),
            ),
        )
        self.library_search_entry.bind(
            "<FocusOut>",
            lambda event: (
                local_search.configure(highlightbackground=theme.border_muted),
                self._on_search_focus_out(event),
            ),
        )

        self.library_search_entry.bind("<Return>", self._on_search_submit)

        filters = tk.Frame(query_row, bg=theme.bg_primary)
        self.collection_filter_btn = ModernButton(
            filters, text=_("All collections"), icon="⌄",
            command=self._show_library_collection_menu, padx=9, pady=7,
            font=FONTS.small(), tooltip=_("Filter by collection"),
        )
        self.collection_filter_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.tag_filter_btn = ModernButton(
            filters, text=_("All tags"), icon="⌄",
            command=self._show_library_tag_menu, padx=9, pady=7,
            font=FONTS.small(), tooltip=_("Filter by tag"),
        )
        self.tag_filter_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.type_filter_btn = ModernButton(
            filters, text=_("All types"), icon="⌄",
            command=self._show_library_type_menu, padx=9, pady=7,
            font=FONTS.small(), tooltip=_("Open saved library views"),
        )
        self.type_filter_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.view_options_btn = ModernButton(
            filters, text=_("View"), icon="☷",
            command=self._show_library_view_menu, padx=9, pady=7,
            font=FONTS.small(),
            tooltip=_("Refresh the view, toggle insights, or open display settings"),
        )
        self.view_options_btn.pack(side=tk.LEFT)

        # The filters sit beside the search box when the row has room for both,
        # and drop under it when it does not, so no button is squeezed away.
        query_layout = {"stacked": None}

        def arrange_query_row(stacked: bool) -> None:
            if stacked == query_layout["stacked"]:
                return
            query_layout["stacked"] = stacked
            filters.pack_forget()
            local_search.pack_forget()
            if stacked:
                local_search.pack(side=tk.TOP, fill=tk.X)
                filters.pack(side=tk.TOP, anchor="w", pady=(8, 0))
            else:
                filters.pack(side=tk.RIGHT)
                local_search.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        arrange_query_row(False)
        query_row.bind("<Configure>", lambda event: arrange_query_row(
            event.width < filters.winfo_reqwidth() + scaled_px(query_row, 220)
        ))

        separator = tk.Frame(self.collection_summary_frame, bg=theme.border_muted, height=1)
        separator.pack(fill=tk.X)
        separator.pack_propagate(False)

    def _create_summary_metric(self, parent, key: str, label: str, color: str):
        """Create one compact metric in the summary strip."""
        theme = get_theme()
        block = tk.Frame(parent, bg=theme.bg_card)
        block.pack(side=tk.LEFT, padx=(8, 0))
        value_lbl = tk.Label(
            block, text=_("0"), bg=theme.bg_card, fg=color,
            font=FONTS.title(bold=True), width=3, anchor="e"
        )
        value_lbl.pack(anchor="e")
        label_lbl = tk.Label(
            block, text=label, bg=theme.bg_card, fg=theme.text_muted,
            font=FONTS.tiny(bold=True), anchor="e"
        )
        label_lbl.pack(anchor="e", pady=(2, 0))
        self.summary_metric_labels[key] = (value_lbl, label_lbl)

    def _refresh_collection_summary(
        self, visible_count: int, total_count: int, query: str, quick_filter: str, library,
    ):
        """Refresh the summary strip from the snapshot the refresh already holds."""
        if not getattr(self, 'collection_summary_frame', None):
            return
        collection = getattr(self, "smart_collection", None)
        summary = build_collection_summary(
            visible_count=visible_count,
            total_count=total_count,
            # Only what the strip shows. The full statistics pass normalizes
            # every URL to look for duplicates, which this never displays.
            stats={
                "pinned": sum(1 for bookmark in library if bookmark.is_pinned),
                "broken": sum(1 for bookmark in library if not bookmark.is_valid),
                "category_counts": Counter(bookmark.category for bookmark in library),
            },
            all_bookmarks=library,
            query=query,
            quick_filter=quick_filter,
            current_category=self.current_category,
            smart_collection=getattr(collection, "name", ""),
        )
        heading = _("Library") if summary.title == "Library Overview" else _(summary.title)
        self.count_label.configure(text=heading)
        read_later = sum(1 for bookmark in library if bookmark.read_later)
        if query or quick_filter or self.current_category or collection:
            context = summary.detail
        else:
            context = format_plural(
                "{total} bookmark · {pinned} pinned · {read_later} read later",
                "{total} bookmarks · {pinned} pinned · {read_later} read later",
                total_count,
                total=format_compact_count(total_count),
                pinned=format_compact_count(summary.metrics.get("pinned", 0)),
                read_later=format_compact_count(read_later),
            )
        self.library_context_label.configure(text=context)
        self.view_hint_label.configure(text=_("Updated just now"))
        if getattr(self, "library_footer_label", None):
            self.library_footer_label.configure(
                text=format_plural(
                    "Showing {visible} of {total} bookmark",
                    "Showing {visible} of {total} bookmarks",
                    total_count,
                    visible=format_compact_count(visible_count),
                    total=format_compact_count(total_count),
                )
            )

    def _set_collection_summary_visible(self, visible: bool):
        """Keep the empty-library state uncluttered while preserving list context."""
        frame = getattr(self, 'collection_summary_frame', None)
        if not frame:
            return
        if visible:
            if frame.winfo_ismapped():
                return
            pack_options = {
                "fill": tk.X,
                "padx": DesignTokens.CONTENT_PAD_X,
                "pady": (0, 12),
            }
            try:
                if getattr(self, 'list_frame', None):
                    frame.pack(**pack_options, before=self.list_frame)
                else:
                    frame.pack(**pack_options)
            except tk.TclError:
                frame.pack(**pack_options)
        else:
            frame.pack_forget()

    def _create_selection_bar(self):
        """Create the contextual action bar shown when rows are selected."""
        theme = get_theme()
        self.selection_bar = tk.Frame(
            self.content_area, bg=theme.bg_tertiary,
            highlightbackground=theme.border_muted, highlightthickness=1
        )

        self.selection_count_label = tk.Label(
            self.selection_bar, text="", bg=theme.bg_tertiary,
            fg=theme.text_primary, font=FONTS.small(bold=True)
        )
        self.selection_count_label.pack(side=tk.LEFT, padx=(14, 10), pady=8)

        ModernButton(
            self.selection_bar, text=_("Open"),
            command=self._open_selected, padx=12, pady=6,
            tooltip=_("Open selected bookmarks in browser")
        ).pack(side=tk.RIGHT, padx=(4, 10), pady=6)
        ModernButton(
            self.selection_bar, text=_("Edit"),
            command=self._edit_selected, padx=12, pady=6,
            tooltip=_("Edit the selected bookmark")
        ).pack(side=tk.RIGHT, padx=4, pady=6)
        ModernButton(
            self.selection_bar, text=_("Organize"),
            command=self._organize_selected, padx=12, pady=6, style="primary",
            tooltip=_("Auto-categorize and tag selected bookmarks with the pattern engine")
        ).pack(side=tk.RIGHT, padx=4, pady=6)
        ModernButton(
            self.selection_bar, text=_("Clear Tags"),
            command=self._clear_all_tags, padx=12, pady=6,
            tooltip=_("Remove all tags from selected bookmarks")
        ).pack(side=tk.RIGHT, padx=4, pady=6)
        ModernButton(
            self.selection_bar, text=_("Pin"),
            command=self._toggle_pin, padx=12, pady=6,
            tooltip=_("Pin or unpin selected bookmarks")
        ).pack(side=tk.RIGHT, padx=4, pady=6)
        ModernButton(
            self.selection_bar, text=_("Delete"),
            command=self._delete_selected, style="danger", padx=12, pady=6,
            tooltip=_("Delete selected bookmarks")
        ).pack(side=tk.RIGHT, padx=4, pady=6)

    def _update_selection_bar(self):
        """Show or hide the contextual action bar based on selection."""
        if not getattr(self, 'selection_bar', None):
            return
        count = len(self.selected_bookmarks)
        if count > 1:
            self.selection_count_label.configure(text=format_plural(
                '{count} bookmark selected', '{count} bookmarks selected',
                count, count=count,
            ))
            if not self.selection_bar.winfo_ismapped():
                self.selection_bar.pack(
                    fill=tk.X,
                    padx=DesignTokens.CONTENT_PAD_X,
                    pady=(0, 8),
                    before=self.list_frame
                )
        else:
            self.selection_bar.pack_forget()

    def _create_status_bar(self):
        """Create enhanced status bar with counts and progress"""
        theme = get_theme()
        
        self.status_bar = tk.Frame(
            self.root, bg=theme.bg_dark, height=scaled_px(self.root, DesignTokens.STATUS_BAR_HEIGHT),
        )
        # Packed ahead of the main area, or a window shorter than its content
        # squeezed the status bar down to a sliver.
        main = getattr(self, "main_container", None)
        if main is not None and main.winfo_exists():
            self.status_bar.pack(fill=tk.X, side=tk.BOTTOM, before=main)
        else:
            self.status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.status_bar.pack_propagate(False)
        
        # Left section: status message
        left_frame = tk.Frame(self.status_bar, bg=theme.bg_dark)
        left_frame.pack(side=tk.LEFT, fill=tk.Y)
        
        self.status_label = tk.Label(
            left_frame, text=_("✓ Library ready"), bg=theme.bg_dark,
            fg=theme.text_secondary, font=FONTS.small()
        )
        self.status_label.pack(side=tk.LEFT, padx=DesignTokens.SPACE_MD, pady=DesignTokens.SPACE_SM)
        
        # Progress indicator (hidden by default)
        self.status_progress = ttk.Progressbar(
            left_frame, mode="indeterminate", length=80
        )
        
        # Favicon progress
        self.favicon_status = FaviconStatusDisplay(self.status_bar)
        
        # Progress bar for long operations
        self.main_progress = EnhancedProgressBar(
            self.status_bar, height=scaled_px(self.root, 32), show_label=True, show_percentage=True
        )
        
        # Right section: counts and version
        right_frame = tk.Frame(self.status_bar, bg=theme.bg_dark)
        right_frame.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Separator
        sep = tk.Frame(right_frame, bg=theme.border, width=1)
        sep.pack(side=tk.LEFT, fill=tk.Y, padx=DesignTokens.SPACE_SM, pady=DesignTokens.SPACE_SM)
        
        # Selected count
        self.status_selected_label = tk.Label(
            right_frame, text="", bg=theme.bg_dark,
            fg=theme.accent_primary, font=FONTS.small()
        )
        self.status_selected_label.pack(side=tk.LEFT, padx=DesignTokens.SPACE_SM)
        
        # Total count
        self.status_total_label = tk.Label(
            right_frame, text=_("0 items"), bg=theme.bg_dark,
            fg=theme.text_secondary, font=FONTS.small()
        )
        self.status_total_label.pack(side=tk.LEFT, padx=DesignTokens.SPACE_SM)
        
        # Separator
        sep2 = tk.Frame(right_frame, bg=theme.border, width=1)
        sep2.pack(side=tk.LEFT, fill=tk.Y, padx=DesignTokens.SPACE_SM, pady=DesignTokens.SPACE_SM)
        
        # Version
        tk.Label(
            right_frame, text=format_message('v{value_0}', value_0=APP_VERSION), bg=theme.bg_dark,
            fg=theme.text_muted, font=FONTS.tiny()
        ).pack(side=tk.LEFT, padx=DesignTokens.SPACE_MD)
