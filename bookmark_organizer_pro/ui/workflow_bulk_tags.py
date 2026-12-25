"""Bulk tag editing dialog."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Dict, List, Set

from bookmark_organizer_pro.i18n import _, collation_key, format_message, format_plural
from bookmark_organizer_pro.models import Bookmark

from .foundation import FONTS, scaled_px
from .widget_controls import ModernButton, TagEditor, TagWidget, ThemedWidget
from .widget_runtime import apply_window_chrome, get_theme
from .tk_interactions import accessible
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import flow_buttons, workspace_checkbutton, wrap_to_width


# =============================================================================
# Bulk Tag Editor Dialog
# =============================================================================
class BulkTagEditorDialog(tk.Toplevel, ThemedWidget):
    """Dialog for bulk editing tags on multiple bookmarks"""
    
    def __init__(self, parent, bookmarks: List[Bookmark], 
                 available_tags: List[str],
                 on_apply: Callable = None):
        super().__init__(parent)
        self.bookmarks = bookmarks
        self.available_tags = available_tags
        self.on_apply = on_apply
        self.result = None
        
        theme = get_theme()
        
        self.title(_("Bulk Tag Editor"))
        width = apply_screen_aware_geometry(self, 500, 540).width
        self.configure(bg=theme.bg_primary)
        self.transient(parent)
        self.grab_set()
        self.focus_set()
        self.bind("<Escape>", lambda e: self.destroy())

        apply_window_chrome(self)

        # Header. The strut keeps its height without fixing it, so a title
        # that wraps on a scaled display or in a longer language still fits.
        header = tk.Frame(self, bg=theme.bg_dark)
        header.pack(fill=tk.X)
        tk.Frame(header, bg=theme.bg_dark, width=1, height=scaled_px(header, 60)).pack(side=tk.LEFT)

        wrap_to_width(tk.Label(
            header, text=format_plural(
                "Edit tags for {count} bookmark", "Edit tags for {count} bookmarks",
                len(bookmarks), count=len(bookmarks),
            ),
            bg=theme.bg_dark, fg=theme.text_primary,
            font=FONTS.header()
        )).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=20, pady=15)

        # Buttons go in before the content so they keep their room when it runs long.
        btn_frame = tk.Frame(self, bg=theme.bg_primary)
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=15)

        ModernButton(
            btn_frame, text=_("Cancel"), command=self.destroy
        ).pack(side=tk.RIGHT, padx=(10, 0))

        ModernButton(
            btn_frame, text=_("Apply"), command=self._apply,
            style="primary"
        ).pack(side=tk.RIGHT)

        # Content
        content = tk.Frame(self, bg=theme.bg_primary)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=15)

        # Current common tags
        wrap_to_width(tk.Label(
            content, text=_("Common Tags (present in all selected):"),
            bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.body()
        )).pack(fill=tk.X)
        
        self.common_tags = self._get_common_tags()
        common_frame = tk.Frame(content, bg=theme.bg_primary)
        common_frame.pack(fill=tk.X, pady=(5, 15))
        
        if self.common_tags:
            for tag in self.common_tags:
                TagWidget(common_frame, tag, show_remove=False).pack(side=tk.LEFT, padx=2)
        else:
            tk.Label(
                common_frame, text=_("No common tags"),
                bg=theme.bg_primary, fg=theme.text_muted,
                font=FONTS.tiny()
            ).pack(side=tk.LEFT)
        
        # Add tags section
        wrap_to_width(tk.Label(
            content, text=_("Add Tags:"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.body()
        )).pack(fill=tk.X, pady=(10, 5))

        self.add_tag_editor = TagEditor(content, tags=[], available_tags=available_tags)
        self.add_tag_editor.pack(fill=tk.X)

        # Remove tags section
        wrap_to_width(tk.Label(
            content, text=_("Remove Tags:"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.body()
        )).pack(fill=tk.X, pady=(15, 5))

        # Checkboxes for tags that exist on any bookmark
        self.all_tags = self._get_all_tags()
        self.remove_vars: Dict[str, tk.BooleanVar] = {}

        remove_frame = tk.Frame(content, bg=theme.bg_secondary)
        remove_frame.pack(fill=tk.X, pady=5)

        row_frame = tk.Frame(remove_frame, bg=theme.bg_secondary)
        row_frame.pack(fill=tk.X, padx=10, pady=10)
        tag_boxes = []

        for tag in sorted(self.all_tags, key=collation_key):
            var = tk.BooleanVar(value=False)
            self.remove_vars[tag] = var

            tag_boxes.append(accessible(ttk.Checkbutton(
                row_frame, text=format_message('#{value_0}', value_0=tag), variable=var
            )))
        # As many columns as fit, rather than three that run off a narrow window.
        flow_buttons(row_frame, tag_boxes, width - scaled_px(self, 60))

        # Replace all option
        self.replace_var = tk.BooleanVar(value=False)
        wrap_to_width(workspace_checkbutton(
            content, _("Replace all existing tags (instead of add/remove)"),
            self.replace_var,
        )).pack(fill=tk.X, pady=(15, 10))

        self.center_window()
    
    def _get_common_tags(self) -> List[str]:
        """Get tags that are present in all selected bookmarks"""
        if not self.bookmarks:
            return []
        
        common = set(self.bookmarks[0].tags)
        for bm in self.bookmarks[1:]:
            common &= set(bm.tags)
        
        return sorted(common)
    
    def _get_all_tags(self) -> Set[str]:
        """Get all unique tags across selected bookmarks"""
        all_tags = set()
        for bm in self.bookmarks:
            all_tags.update(bm.tags)
        return all_tags
    
    def _apply(self):
        """Apply tag changes"""
        add_tags = self.add_tag_editor.get_tags()
        remove_tags = [tag for tag, var in self.remove_vars.items() if var.get()]
        replace_all = self.replace_var.get()
        
        self.result = {
            "add": add_tags,
            "remove": remove_tags,
            "replace_all": replace_all
        }
        
        if self.on_apply:
            self.on_apply(self.result)
        
        self.destroy()
    
    def center_window(self):
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (width // 2)
        y = (self.winfo_screenheight() // 2) - (height // 2)
        self.geometry(f'+{x}+{y}')
