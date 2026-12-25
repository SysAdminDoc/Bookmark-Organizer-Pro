"""Zoom and font-scaling actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from bookmark_organizer_pro.i18n import format_message
from bookmark_organizer_pro.ui.foundation import FONTS, DesignTokens, scaled_px
from bookmark_organizer_pro.ui.window_geometry import save_window_layout


class ZoomActionsMixin:
    """Application zoom controls backed by the shared font token system."""

    def _zoom_in(self):
        """Increase zoom level"""
        if self.zoom_level < self.zoom_max:
            self.zoom_level = min(self.zoom_level + 15, self.zoom_max)
            self._apply_zoom()

    def _zoom_out(self):
        """Decrease zoom level"""
        if self.zoom_level > self.zoom_min:
            self.zoom_level = max(self.zoom_level - 15, self.zoom_min)
            self._apply_zoom()

    def _restore_table_layout(self, layout: dict) -> None:
        """Put back the saved column widths and sort. Unknown columns are ignored."""
        tree = getattr(self, "tree", None)
        if tree is None or not isinstance(layout, dict):
            return
        widths = layout.get("columns")
        if isinstance(widths, dict):
            known = set(tree.current_column_widths())
            for column, design_width in widths.items():
                if column not in known or not isinstance(design_width, (int, float)):
                    continue
                width = max(40, min(2000, scaled_px(tree, design_width)))
                try:
                    tree.column(column, width=width)
                except tk.TclError:
                    pass
        sort = layout.get("sort")
        if isinstance(sort, (list, tuple)) and len(sort) == 2 and isinstance(sort[0], str):
            try:
                tree.restore_sort_state(sort[0], bool(sort[1]))
            except ValueError:
                pass  # a column that no longer exists

    def _save_window_layout(self) -> bool:
        """Remember size, zoom, sort and column widths for the next start."""
        layout = dict(getattr(self, "_window_layout", None) or {})
        try:
            state = str(self.root.state())
            if state == "normal":
                layout["geometry"] = str(self.root.geometry())
            if state in ("normal", "zoomed"):
                layout["state"] = state
        except tk.TclError:
            pass
        layout["zoom"] = int(self.zoom_level)
        layout.update(self._table_layout_snapshot())
        return save_window_layout(layout)

    def _table_layout_snapshot(self) -> dict:
        """The table's sort and column widths, widths at the 96 DPI design size."""
        tree = getattr(self, "tree", None)
        if tree is None:
            return {}
        try:
            column, reverse = tree.sort_state()
            factor = scaled_px(tree, 1000) / 1000.0
            return {
                "sort": [column, bool(reverse)] if column else None,
                "columns": {
                    name: int(round(width / factor))
                    for name, width in tree.current_column_widths().items() if width
                },
            }
        except (tk.TclError, AttributeError):
            return {}

    def _on_mousewheel_zoom(self, event):
        """Handle Ctrl+Scroll for zoom"""
        if event.state & 0x4:
            if event.delta > 0:
                self._zoom_in()
            else:
                self._zoom_out()
            return "break"

    def _apply_zoom(self):
        """Apply zoom to ALL UI elements — fonts, spacing, widget sizes."""
        if self.zoom_label:
            self.zoom_label.configure(text=format_message('{value_0}%', value_0=self.zoom_level))

        scale = self.zoom_level / 100.0

        # Scale the global FONTS config (base sizes at 100%)
        FONTS.size_title = max(12, int(18 * scale))
        FONTS.size_subtitle = max(10, int(14 * scale))
        FONTS.size_header = max(10, int(13 * scale))
        FONTS.size_body = max(8, int(11 * scale))
        FONTS.size_small = max(7, int(10 * scale))
        FONTS.size_tiny = max(7, int(9 * scale))

        # Scale treeview. Row heights are pixels, so they grow with the display
        # scale as well as the zoom, or taller text would be cut off.
        row_height = max(
            scaled_px(self.root, 24),
            min(scaled_px(self.root, 84), int(scaled_px(self.root, DesignTokens.TREEVIEW_ROW_HEIGHT) * scale)),
        )
        style = ttk.Style()
        style.configure("Treeview", rowheight=row_height, font=FONTS.body())
        style.configure("Treeview.Heading", font=FONTS.small(bold=True))
        if hasattr(getattr(self, "tree", None), "apply_zoom"):
            self.tree.apply_zoom(row_height)

        # Update ALL tk default fonts so every widget picks up the change
        for font_name in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
            try:
                f = tkfont.nametofont(font_name)
                f.configure(family=FONTS.family, size=FONTS.size_body)
            except Exception:
                pass
        try:
            tkfont.nametofont("TkHeadingFont").configure(
                family=FONTS.family, size=FONTS.size_small, weight="bold"
            )
        except Exception:
            pass

        # Scale layout dimensions
        self._rescale_layout(scale)

        # Force all widgets to redraw
        if self.root:
            self.root.update_idletasks()

        self._set_status(format_message("Zoom: {level}%", level=self.zoom_level))

    def _rescale_layout(self, scale: float):
        """Resize the sidebars and button padding for the zoom and the display scale."""
        # The left rail never gets narrower than its minimum, and neither grows
        # past 1.6 times its design width, so a large zoom leaves room for the table.
        for attr, design, minimum in (
            ("_left_sidebar", DesignTokens.SIDEBAR_WIDTH, DesignTokens.SIDEBAR_MIN_WIDTH),
            ("_right_sidebar", DesignTokens.RIGHT_SIDEBAR_WIDTH, DesignTokens.RIGHT_SIDEBAR_WIDTH * 0.8),
        ):
            sidebar = getattr(self, attr, None)
            if sidebar is None:
                continue
            try:
                width = scaled_px(sidebar, design) * scale
                width = max(scaled_px(sidebar, minimum), min(scaled_px(sidebar, design * 1.6), width))
                sidebar.configure(width=int(width))
            except tk.TclError:
                pass

        # Scale button padding by updating all ModernButton instances recursively
        self._rescale_buttons(self.root, scale)

    def _rescale_buttons(self, widget, scale: float):
        """Walk the widget tree and re-pad any ModernButton."""
        from bookmark_organizer_pro.ui.widget_controls import ModernButton
        try:
            for child in widget.winfo_children():
                if isinstance(child, ModernButton):
                    pad_x = max(scaled_px(child, 6), int(scaled_px(child, 14) * scale))
                    pad_y = max(scaled_px(child, 4), int(scaled_px(child, 7) * scale))
                    child.label.configure(padx=pad_x, pady=pad_y)
                self._rescale_buttons(child, scale)
        except Exception:
            pass
