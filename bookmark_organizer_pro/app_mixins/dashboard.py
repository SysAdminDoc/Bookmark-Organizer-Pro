"""Dashboard, summary, selection bar, and status UI for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from bookmark_organizer_pro.constants import APP_VERSION
from bookmark_organizer_pro.i18n import N_, _, format_message, format_plural, pgettext
from bookmark_organizer_pro.ui.components import EnhancedProgressBar, FaviconStatusDisplay
from bookmark_organizer_pro.ui.foundation import (
    FONTS,
    DesignTokens,
    format_compact_count,
    scaled_px,
    truncate_middle,
)
from bookmark_organizer_pro.ui.widgets import ModernButton, get_theme


# The toolbar title for each sidebar view, matching the sidebar's own labels.
QUICK_FILTER_TITLES = {
    "pinned": N_("Pinned"),
    "recent": N_("Inbox"),
    "broken": N_("Needs review"),
    "untagged": N_("Untagged"),
    "in_progress": N_("In progress"),
    "reminders": N_("Reminders"),
}


class DashboardActionsMixin:
    """Collection summary, selection bar, and status widgets."""

    def _create_collection_summary(self):
        """The filter row under the toolbar: three filter menus and the sort order."""
        theme = get_theme()
        self.collection_summary_frame = tk.Frame(self.content_area, bg=theme.bg_primary)
        self.collection_summary_frame.pack(
            fill=tk.X, padx=DesignTokens.CONTENT_PAD_X, pady=(0, scaled_px(self.content_area, 10)),
        )
        row = tk.Frame(self.collection_summary_frame, bg=theme.bg_primary)
        row.pack(fill=tk.X)
        gap = scaled_px(row, 8)

        def filter_button(text, command, tooltip):
            button = ModernButton(
                row, text=text, icon_after="chevron_down", command=command,
                padx=10, pady=5, font=FONTS.small(), tooltip=tooltip,
            )
            button.pack(side=tk.LEFT, padx=(0, gap))
            return button

        self.collection_filter_btn = filter_button(
            _("Collection"), self._show_library_collection_menu, _("Filter by collection"),
        )
        self.tag_filter_btn = filter_button(_("Tags"), self._show_library_tag_menu, _("Filter by tag"))
        self.type_filter_btn = filter_button(
            _("Status"), self._show_library_type_menu, _("Pinned, read later, needs review and more"),
        )
        self.sort_btn = ModernButton(
            row, text=_("Sort: Recently saved"), icon_after="chevron_down", style="ghost",
            command=self._show_library_sort_menu, padx=8, pady=5, font=FONTS.small(),
            tooltip=_("Change the order of this view"),
        )
        self.sort_btn.pack(side=tk.RIGHT)

    def _refresh_collection_summary(
        self, visible_count: int, total_count: int, query: str, quick_filter: str, library,
    ):
        """Title the view and count it; the filter buttons name what is applied."""
        if not getattr(self, 'collection_summary_frame', None):
            return
        collection = getattr(self, "smart_collection", None)
        if query and not quick_filter:
            heading = _("Search results")
        elif quick_filter == "read_later":
            heading = pgettext("read-later", "Read later")
        elif quick_filter:
            heading = _(QUICK_FILTER_TITLES.get(quick_filter, "All bookmarks"))
        elif self.current_category:
            heading = self.current_category.rsplit(" / ", 1)[-1] or self.current_category
        elif collection is not None:
            heading = truncate_middle(collection.name, 40)
        else:
            heading = _("All bookmarks")
        self.count_label.configure(text=heading)
        if visible_count == total_count:
            count = format_compact_count(total_count)
        else:
            count = format_message(
                "{visible} of {total}",
                visible=format_compact_count(visible_count),
                total=format_compact_count(total_count),
            )
        self.library_context_label.configure(text=count)
        self.view_hint_label.configure(text=_("Updated just now"))
        if getattr(self, "library_footer_label", None):
            self.library_footer_label.configure(text=format_plural(
                "{count} bookmark", "{count} bookmarks", visible_count,
                count=format_compact_count(visible_count),
            ))
        update_sort = getattr(self, "_update_sort_label", None)
        if update_sort is not None:
            update_sort()

    def _set_collection_summary_visible(self, visible: bool):
        """An empty library has nothing to filter, so the row steps aside."""
        frame = getattr(self, 'collection_summary_frame', None)
        if not frame:
            return
        if visible:
            if frame.winfo_ismapped():
                return
            pack_options = {
                "fill": tk.X,
                "padx": DesignTokens.CONTENT_PAD_X,
                "pady": (0, scaled_px(frame, 10)),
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
        """The action bar that replaces nothing: it slides in above the list for a multi-selection."""
        theme = get_theme()
        self.selection_bar = tk.Frame(
            self.content_area, bg=theme.bg_secondary,
            highlightbackground=theme.border, highlightthickness=1,
        )
        inset = scaled_px(self.selection_bar, 6)

        self.selection_count_label = tk.Label(
            self.selection_bar, text="", bg=theme.bg_secondary,
            fg=theme.text_primary, font=FONTS.small(bold=True)
        )
        self.selection_count_label.pack(side=tk.LEFT, padx=(scaled_px(self.selection_bar, 12), 0))

        for text, icon, command, style, tooltip in (
            (_("Open"), "open", self._open_selected, "primary", _("Open selected bookmarks in browser")),
            (_("Edit"), "edit", self._edit_selected, "default", _("Edit the selected bookmark")),
            (_("Organize"), "sync", self._organize_selected, "default",
             _("Auto-categorize and tag selected bookmarks with the pattern engine")),
            (_("Pin"), "pin", self._toggle_pin, "ghost", _("Pin or unpin selected bookmarks")),
            (_("Clear tags"), "tag", self._clear_all_tags, "ghost", _("Remove all tags from selected bookmarks")),
            (_("Delete"), "delete", self._delete_selected, "ghost", _("Delete selected bookmarks")),
        ):
            ModernButton(
                self.selection_bar, text=text, icon=icon, command=command, style=style,
                padx=10, pady=4, tooltip=tooltip,
            ).pack(side=tk.RIGHT, padx=(0, inset), pady=inset)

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
                    pady=(0, scaled_px(self.selection_bar, 8)),
                    before=self.list_frame
                )
        else:
            self.selection_bar.pack_forget()

    def _create_status_bar(self):
        """A slim, quiet bar under the library: the last message left, counts right."""
        theme = get_theme()
        parent = getattr(self, "workspace", None)
        if parent is None or not parent.winfo_exists():
            parent = self.root
        self.status_bar = tk.Frame(
            parent, bg=theme.bg_primary, height=scaled_px(parent, DesignTokens.STATUS_BAR_HEIGHT),
        )
        # Packed ahead of the body, or a window shorter than its content
        # squeezed the status bar down to a sliver.
        body = getattr(self, "_workspace_body", None) if parent is not self.root else getattr(self, "main_container", None)
        if body is not None and body.winfo_exists():
            self.status_bar.pack(fill=tk.X, side=tk.BOTTOM, before=body)
        else:
            self.status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.status_bar.pack_propagate(False)
        tk.Frame(self.status_bar, bg=theme.border_muted, height=1).pack(side=tk.TOP, fill=tk.X)
        pad = scaled_px(parent, DesignTokens.CONTENT_PAD_X)

        left_frame = tk.Frame(self.status_bar, bg=theme.bg_primary)
        left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(pad, 0))

        self.status_label = tk.Label(
            left_frame, text=_("Library ready"), bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.tiny()
        )
        self.status_label.pack(side=tk.LEFT)

        # Progress indicator (hidden by default)
        self.status_progress = ttk.Progressbar(
            left_frame, mode="indeterminate", length=80
        )

        # Favicon progress
        self.favicon_status = FaviconStatusDisplay(self.status_bar)

        # Progress bar for long operations
        self.main_progress = EnhancedProgressBar(
            self.status_bar, height=scaled_px(self.root, 24), show_label=True, show_percentage=True
        )

        right_frame = tk.Frame(self.status_bar, bg=theme.bg_primary)
        right_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, pad))
        gap = scaled_px(parent, 14)

        self.status_selected_label = tk.Label(
            right_frame, text="", bg=theme.bg_primary,
            fg=theme.accent_primary, font=FONTS.tiny()
        )
        self.status_selected_label.pack(side=tk.LEFT, padx=(0, gap))

        self.status_total_label = tk.Label(
            right_frame, text=_("0 items"), bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.tiny()
        )
        self.status_total_label.pack(side=tk.LEFT, padx=(0, gap))

        tk.Label(
            right_frame, text=format_message('v{value_0}', value_0=APP_VERSION), bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.tiny()
        ).pack(side=tk.LEFT)
