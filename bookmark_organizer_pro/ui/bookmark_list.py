"""The library's bookmark list, drawn on a Tk canvas.

Only the rows in view are drawn, so a library of any size scrolls at the same
cost. Each row shows the site tile, the title over the domain and description,
the collection, up to three tags and the save date. The widget keeps the
Treeview-style surface the app already uses (selection, sorting, paging and the
semantic snapshot), so the native accessible list can stand in for it.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from typing import Callable, Dict, Iterable, List, Mapping, Sequence

from bookmark_organizer_pro.i18n import _

from .drawing import circle_image, favicon_image, is_dark_surface, rounded_rect_image, tile_colors
from .foundation import FONTS, DesignTokens, scaled_px
from .icons import icon_font, icon_text
from .tk_interactions import accessible
from .treeview import (
    PagedTableMixin,
    SEMANTIC_TABLE_STATES,
    _normalize_table_columns,
    build_table_semantic_snapshot,
)

# Design sizes at 100% for a 56 px row. Everything scales with the row height,
# which already carries the display scale and the zoom.
_DESIGN_ROW = 56
_GUTTER_DOT_X = 10
_DOT = 6
_TILE_X = 22
_TILE = 30
_TEXT_GAP = 12
_PAD_RIGHT = 16
_COLUMN_GAP = 16
_SAVED_WIDTH = 78
_TAGS_WIDTH = 196
_COLLECTION_WIDTH = 150
_SCROLLBAR = 6
_MAX_TAGS = 3

# Visual columns and the logical column each one sorts.
_SORT_FOR_VISUAL = {"name": "title", "collection": "organization", "saved": "saved"}

_STATUS_KINDS = ("broken", "read_later", "in_progress", "finished")


class BookmarkCanvasList(PagedTableMixin, tk.Frame):
    """Treeview-compatible bookmark list with designed two-line rows."""

    uses_internal_scrollbars = True
    _column_fg: Mapping[str, Callable[[str], str | None]] = {}

    _VIRTUAL_EVENTS = ("<<TreeviewSelect>>", "<<TreeviewSort>>", "<<TableRowsLoaded>>", "<<Copy>>")

    def __init__(self, parent, columns: Sequence[str], **kwargs):
        columns = _normalize_table_columns(columns)
        if "#0" in columns:
            raise ValueError("Bookmark table data columns must not include the tree column #0")
        from .widget_runtime import get_theme

        theme = get_theme()
        kwargs.pop("show", None)
        kwargs.pop("selectmode", None)
        bg = str(kwargs.pop("background", theme.bg_primary))
        super().__init__(parent, bg=bg)

        self._columns = ("#0", *tuple(columns))
        self._headers: Dict[str, str] = {column: "" for column in self._columns}
        self._column_widths: Dict[str, int] = {}
        self._column_minwidths: Dict[str, int] = {}
        self._column_stretch: Dict[str, bool] = {}
        self._tag_styles: Dict[str, Dict[str, str]] = {}
        self._row_to_id: List[str] = []
        self._id_to_row: Dict[str, int] = {}
        self._item_values: Dict[str, tuple] = {}
        self._item_text: Dict[str, str] = {}
        self._item_tags: Dict[str, tuple] = {}
        self._item_display: Dict[str, dict] = {}
        self._item_favicon: Dict[str, str] = {}
        self._selected_ids: List[str] = []
        self._anchor_id = ""
        self._focused_id = ""
        self._keyboard_focus = False
        self._sort_column: str | None = None
        self._sort_reverse = False
        self._hovered_row: int | None = None
        self._hover_pin = False
        self._semantic_state = "loading"
        self._semantic_message = ""
        self._top = 0
        self._pending_see: str | None = None
        self._drag_origin: int | None = None
        self._thumb_drag: tuple[int, int] | None = None
        self._layout: Dict[str, object] = {}
        self._elide_cache: Dict[tuple, str] = {}
        self._images: List[object] = []

        self._row_height = scaled_px(self, DesignTokens.TREEVIEW_ROW_HEIGHT)
        self._build_fonts()

        self._header = accessible(
            tk.Canvas(self, height=self._header_height(), bg=bg, highlightthickness=0, bd=0),
            _("Bookmark columns, click one to sort"), role="Canvas",
        )
        self._header.pack(fill=tk.X)
        self._canvas = accessible(
            tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, takefocus=1),
            _("Bookmarks"), role="Table",
        )
        self._canvas.pack(fill=tk.BOTH, expand=True)

        self._canvas.bind("<Configure>", self._on_configure)
        self._canvas.bind("<ButtonPress-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)
        self._canvas.bind("<Motion>", self._on_motion)
        self._canvas.bind("<Leave>", self._on_leave)
        self._canvas.bind("<MouseWheel>", self._on_wheel)
        self._canvas.bind("<Button-4>", lambda _e: self._scroll_rows(-3))
        self._canvas.bind("<Button-5>", lambda _e: self._scroll_rows(3))
        self._canvas.bind("<FocusIn>", lambda _e: self._redraw())
        self._canvas.bind("<FocusOut>", lambda _e: self._redraw())
        for sequence, delta in (("<Up>", -1), ("<Down>", 1)):
            self._canvas.bind(sequence, lambda _e, d=delta: self._move_focus(d, extend=False))
            self._canvas.bind(f"<Shift-{sequence[1:-1]}>", lambda _e, d=delta: self._move_focus(d, extend=True))
        self._canvas.bind("<Prior>", lambda _e: self._move_focus(-self._page_rows(), extend=False))
        self._canvas.bind("<Next>", lambda _e: self._move_focus(self._page_rows(), extend=False))
        self._canvas.bind("<Home>", lambda _e: self._move_to_edge(first=True))
        self._canvas.bind("<End>", lambda _e: self._move_to_edge(first=False))
        self._canvas.bind("<Control-a>", self._select_all_loaded)
        self._canvas.bind("<Control-c>", self._copy_selection)
        tk.Frame.bind(self, "<<Copy>>", self._copy_selection)
        self._header.bind("<ButtonRelease-1>", self._on_header_release)
        self._header.bind("<Configure>", lambda _e: self._draw_header())

    # ----- fonts and geometry -------------------------------------------------

    def _build_fonts(self):
        self._font_title = tkfont.Font(self, font=FONTS.body(bold=True))
        self._font_body = tkfont.Font(self, font=FONTS.body())
        self._font_sub = tkfont.Font(self, font=FONTS.small())
        self._font_chip = tkfont.Font(self, font=FONTS.tiny())
        self._font_header = tkfont.Font(self, font=FONTS.small())
        self._font_tile = tkfont.Font(self, font=FONTS.small(bold=True))
        self._font_icon = icon_font(max(7, FONTS.size_tiny), self)
        self._elide_cache.clear()

    def _unit(self) -> float:
        return self._row_height / float(_DESIGN_ROW)

    def _u(self, value: float) -> int:
        return int(round(value * self._unit()))

    def _header_height(self) -> int:
        return max(self._u(DesignTokens.TABLE_HEADER_HEIGHT), self._font_header.metrics("linespace") + self._u(12))

    def _compute_layout(self, width: int) -> Dict[str, object]:
        """Where each visual column starts, with narrow views dropping tags then collection."""
        text_x = self._u(_TILE_X + _TILE + _TEXT_GAP)
        right = width - self._u(_PAD_RIGHT)
        saved_w = self._u(_SAVED_WIDTH)
        tags_w = self._u(_TAGS_WIDTH)
        collection_w = self._u(_COLLECTION_WIDTH)
        gap = self._u(_COLUMN_GAP)
        name_min = self._u(260)
        show_tags = right - text_x - saved_w - tags_w - collection_w - 3 * gap >= name_min
        show_collection = right - text_x - saved_w - collection_w - 2 * gap >= name_min
        saved_x = right - saved_w
        cursor = saved_x - gap
        tags_x = collection_x = None
        if show_tags:
            tags_x = cursor - tags_w
            cursor = tags_x - gap
        if show_collection:
            collection_x = cursor - collection_w
            cursor = collection_x - gap
        return {
            "width": width,
            "text_x": text_x,
            "name_right": cursor,
            "collection_x": collection_x,
            "tags_x": tags_x,
            "saved_x": saved_x,
            "right": right,
        }

    def _elide(self, text: str, font: tkfont.Font, width: int) -> str:
        """``text`` cut with an ellipsis to fit ``width`` pixels."""
        text = str(text or "")
        if width <= 0:
            return ""
        key = (text, str(font), width)
        cached = self._elide_cache.get(key)
        if cached is not None:
            return cached
        if font.measure(text) <= width:
            result = text
        else:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if font.measure(text[:middle].rstrip() + "…") <= width:
                    low = middle
                else:
                    high = middle - 1
            result = (text[:low].rstrip() + "…") if low else ""
        if len(self._elide_cache) > 4096:
            self._elide_cache.clear()
        self._elide_cache[key] = result
        return result

    # ----- Treeview-compatible surface ----------------------------------------

    def heading(self, column: str, text: str | None = None, command=None):
        if text is not None:
            self._headers[column] = text
        if command is not None:
            self._headers[f"{column}:command"] = command
        return self._headers.get(column, "")

    def column(self, column: str, width: int | None = None, minwidth: int | None = None,
               stretch: bool | None = None, **_kwargs):
        """Record column sizes for layout persistence and the native list."""
        if width is not None:
            self._column_widths[column] = int(width)
        if minwidth is not None:
            self._column_minwidths[column] = int(minwidth)
        if stretch is not None:
            self._column_stretch[column] = bool(stretch)
        return {"width": self._column_widths.get(column)}

    def current_column_widths(self) -> Dict[str, int]:
        return {column: width for column, width in self._column_widths.items() if width}

    def tag_configure(self, tag: str, **kwargs):
        current = self._tag_styles.setdefault(tag, {})
        for key in ("background", "foreground"):
            if key in kwargs:
                current[key] = kwargs[key]
        self._redraw()

    def set_column_foreground(self, column: str, color_for_value: Callable[[str], str | None]) -> None:
        self._column_fg = {**self._column_fg, column: color_for_value}
        self._redraw()

    def _logical_columns(self) -> tuple[str, ...]:
        return self._columns

    def _remember_rows(self, rows: Sequence[dict]):
        for row in rows:
            item_id = row["iid"]
            self._id_to_row[item_id] = len(self._row_to_id)
            self._row_to_id.append(item_id)
            self._item_values[item_id] = row["values"]
            self._item_text[item_id] = row["text"]
            self._item_tags[item_id] = row["tags"]
            self._item_display[item_id] = dict(row.get("display") or {})
            if row.get("favicon"):
                self._item_favicon[item_id] = row["favicon"]

    def _replace_rows(self, rows: Sequence[dict]):
        previous_selection = set(self._selected_ids)
        previous_focus = self._focused_id
        anchor_id = self._row_at_y(0)
        anchor_offset = (self._id_to_row.get(anchor_id, 0) * self._row_height - self._top) if anchor_id else 0
        self._row_to_id, self._id_to_row = [], {}
        self._item_values, self._item_text, self._item_tags = {}, {}, {}
        self._item_display, self._item_favicon = {}, {}
        self._remember_rows(rows)
        self._selected_ids = [item_id for item_id in self._row_to_id if item_id in previous_selection]
        self._focused_id = previous_focus if previous_focus in self._id_to_row else ""
        if anchor_id and anchor_id in self._id_to_row:
            # The same view refreshed: keep the row that was at the top in place.
            self._top = self._id_to_row[anchor_id] * self._row_height - anchor_offset
        else:
            self._top = 0
        self._clamp_top()
        self._redraw()

    def _append_rows(self, rows: Sequence[dict]):
        self._remember_rows(rows)
        self._redraw()

    def get_children(self, _parent: str = ""):
        return tuple(self._row_to_id)

    def selection(self):
        return tuple(self._selected_ids)

    def selection_set(self, items, emit: bool = True):
        item_ids = [str(items)] if isinstance(items, (str, int)) else [str(item) for item in items]
        item_ids = [item_id for item_id in item_ids if item_id in self._id_to_row]
        self._selected_ids = item_ids
        self._focused_id = item_ids[0] if item_ids else ""
        self._anchor_id = self._focused_id
        self._redraw()
        if emit:
            self.event_generate("<<TreeviewSelect>>")

    def selection_clear(self):
        self._selected_ids = []
        self._focused_id = ""
        self._redraw()
        self.event_generate("<<TreeviewSelect>>")

    def item(self, item: str, option: str | None = None, **kwargs):
        item_id = str(item)
        if kwargs:
            if "values" in kwargs:
                self._item_values[item_id] = tuple(kwargs["values"])
            if "text" in kwargs:
                self._item_text[item_id] = str(kwargs["text"])
            if "tags" in kwargs:
                self._item_tags[item_id] = tuple(kwargs["tags"])
            self._redraw()
        data = {
            "text": self._item_text.get(item_id, ""),
            "values": self._item_values.get(item_id, ()),
            "tags": self._item_tags.get(item_id, ()),
        }
        return data.get(option) if option else data

    def set(self, item: str, column: str, value=None):
        item_id = str(item)
        index = self._value_index(column)
        if index is None:
            return ""
        values = list(self._item_values.get(item_id, ()))
        while len(values) <= index:
            values.append("")
        if value is None:
            return values[index]
        values[index] = value
        self._item_values[item_id] = tuple(values)
        self._redraw()
        return value

    def identify_row(self, event_or_y):
        try:
            y = event_or_y.y if hasattr(event_or_y, "y") else int(event_or_y)
        except (TypeError, ValueError):
            return ""
        return self._row_at_y(y)

    def column_at_event(self, event) -> str:
        """The logical column under the pointer; the pin glyph counts as Pinned."""
        row = self._row_index_at_y(getattr(event, "y", -1))
        x = getattr(event, "x", -1)
        if row is None or x < 0:
            return ""
        layout = self._layout or self._compute_layout(self._canvas.winfo_width())
        box = self._pin_box(row)
        if box and box[0] <= x <= box[2]:
            return "favorite"
        if x < layout["text_x"]:
            return "#0"
        if x < layout["name_right"]:
            return "title"
        if layout["collection_x"] is not None and x < layout["saved_x"]:
            return "organization"
        return "saved"

    def focus(self, item: str | None = None):
        if item is not None and str(item) in self._id_to_row:
            self._focused_id = str(item)
            self.see(str(item))
            self._redraw()
        return self._focused_id or (self._selected_ids[0] if self._selected_ids else "")

    def focus_set(self):
        self._canvas.focus_set()

    def see(self, item: str):
        row = self._id_to_row.get(str(item))
        if row is None:
            return
        view = self._canvas.winfo_height()
        if view <= 1:
            # Not laid out yet: a 1 px view would scroll the row to the top.
            self._pending_see = str(item)
            return
        self._pending_see = None
        top, bottom = row * self._row_height, (row + 1) * self._row_height
        if top < self._top:
            self._top = top
        elif bottom > self._top + view:
            self._top = bottom - view
        self._clamp_top()
        self._redraw()

    def set_favicon(self, item_id: str, image_path: str):
        item_id = str(item_id)
        if item_id in self._id_to_row and image_path:
            self._item_favicon[item_id] = str(image_path)
            self._redraw()

    def favicon_path(self, item_id) -> str:
        """The site icon file drawn for ``item_id``, or an empty string."""
        return self._item_favicon.get(str(item_id), "")

    def set_placeholder(self, _item_id: str, _letter: str, _color: str):
        """Letter tiles are drawn for every row without a site icon."""
        return None

    def set_semantic_state(self, state: str, message: str = ""):
        if state not in SEMANTIC_TABLE_STATES:
            raise ValueError(f"Unknown bookmark table state: {state}")
        self._semantic_state = state
        self._semantic_message = str(message)

    def semantic_snapshot(self) -> dict:
        cells_by_id = {
            item_id: [self._item_text.get(item_id, ""), *self._item_values.get(item_id, ())]
            for item_id in self._row_to_id
        }
        return build_table_semantic_snapshot(
            columns=self._columns,
            header_labels=self._headers,
            item_ids=self._row_to_id,
            cells_by_id=cells_by_id,
            total_rows=self.total_rows(),
            selected_ids=self._selected_ids,
            sort_column=self._sort_column,
            sort_reverse=self._sort_reverse,
            state=self._semantic_state,
            message=self._semantic_message,
            focused_id=self._focused_id or None,
        )

    def yview(self, *args):
        total = max(1, len(self._row_to_id) * self._row_height)
        view = max(1, self._canvas.winfo_height())
        if not args:
            return (self._top / total, min(1.0, (self._top + view) / total))
        if args[0] == "moveto":
            self._top = int(float(args[1]) * total)
        elif args[0] == "scroll":
            amount = int(args[1])
            step = self._row_height if len(args) < 3 or args[2] == "units" else view
            self._top += amount * step
        self._clamp_top()
        self._redraw()
        return None

    def xview(self, *_args):
        return (0.0, 1.0)

    def configure(self, cnf=None, **kwargs):
        kwargs.pop("yscrollcommand", None)
        kwargs.pop("xscrollcommand", None)
        if kwargs or cnf:
            return super().configure(cnf, **kwargs)
        return super().configure()

    config = configure

    def bind(self, sequence=None, func=None, add=None):
        if sequence is None or sequence in self._VIRTUAL_EVENTS:
            return tk.Frame.bind(self, sequence, func, add)
        return self._canvas.bind(sequence, func, add)

    def unbind(self, sequence, funcid=None):
        if sequence in self._VIRTUAL_EVENTS:
            return tk.Frame.unbind(self, sequence, funcid)
        return self._canvas.unbind(sequence, funcid)

    def event_generate(self, sequence, **kwargs):
        if sequence in self._VIRTUAL_EVENTS:
            return tk.Frame.event_generate(self, sequence, **kwargs)
        return self._canvas.event_generate(sequence, **kwargs)

    def apply_theme_colors(self):
        from .widget_runtime import get_theme

        theme = get_theme()
        for widget in (self, self._header, self._canvas):
            widget.configure(bg=theme.bg_primary)
        self._redraw()

    def apply_zoom(self, row_height: int):
        self._row_height = max(24, int(row_height))
        self._build_fonts()
        self._header.configure(height=self._header_height())
        self._layout = self._compute_layout(self._canvas.winfo_width())
        self._clamp_top()
        self._redraw()

    # ----- sorting ------------------------------------------------------------

    def _apply_sort(self):
        self._resort_rows()
        self._draw_header()
        self.event_generate("<<TreeviewSort>>")

    def _sort_by_column(self, column: str):
        reverse = not self._sort_reverse if self._sort_column == column else False
        self._sort_column = column
        self._sort_reverse = reverse
        self._apply_sort()

    def sort_by_column(self, column: str):
        if column not in self._columns:
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_by_column(column)
        return "break"

    def sort_state(self) -> tuple[str | None, bool]:
        return self._sort_column, self._sort_reverse

    def _show_sort_indicator(self):
        self._draw_header()

    def restore_sort_state(self, column: str | None, reverse: bool = False):
        if column is None:
            return
        if column not in self._columns:
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_column = column
        self._sort_reverse = bool(reverse)
        self._apply_sort()

    def _value_index(self, column: str) -> int | None:
        try:
            index = self._columns.index(column)
        except ValueError:
            return None
        return index - 1 if index else None

    # ----- geometry helpers ---------------------------------------------------

    def _clamp_top(self):
        total = len(self._row_to_id) * self._row_height
        view = max(1, self._canvas.winfo_height()) if hasattr(self, "_canvas") else 1
        self._top = max(0, min(int(self._top), max(0, total - view)))

    def _row_index_at_y(self, y) -> int | None:
        try:
            row = int((int(y) + self._top) // self._row_height)
        except (TypeError, ValueError):
            return None
        return row if 0 <= row < len(self._row_to_id) else None

    def _row_at_y(self, y) -> str:
        row = self._row_index_at_y(y)
        return self._row_to_id[row] if row is not None else ""

    def _page_rows(self) -> int:
        return max(1, self._canvas.winfo_height() // self._row_height - 1)

    def _visible_range(self) -> tuple[int, int]:
        view = max(1, self._canvas.winfo_height())
        first = self._top // self._row_height
        last = min(len(self._row_to_id), (self._top + view) // self._row_height + 1)
        return first, last

    def _pin_box(self, row: int) -> tuple[int, int, int, int] | None:
        """Where the pin control sits in ``row``: after a pinned title, or at the end on hover."""
        return self._layout.get("pin_boxes", {}).get(row) if self._layout else None

    # ----- events -------------------------------------------------------------

    def _on_configure(self, event):
        self._layout = self._compute_layout(event.width)
        self._clamp_top()
        self._draw_header()
        self._redraw()
        if self._pending_see and event.height > 1:
            self.see(self._pending_see)

    def _scrollbar_geometry(self):
        total = len(self._row_to_id) * self._row_height
        view = max(1, self._canvas.winfo_height())
        if total <= view:
            return None
        width = self._canvas.winfo_width()
        bar = max(4, self._u(_SCROLLBAR))
        track_top, track_bottom = self._u(4), view - self._u(4)
        track = max(1, track_bottom - track_top)
        thumb = max(self._u(32), int(track * view / total))
        offset = int((track - thumb) * self._top / max(1, total - view))
        x1 = width - bar - self._u(3)
        return (x1, track_top + offset, x1 + bar, track_top + offset + thumb, track, thumb, total, view)

    def _on_press(self, event):
        self._canvas.focus_set()
        self._keyboard_focus = False
        geometry = self._scrollbar_geometry()
        if geometry and event.x >= geometry[0] - self._u(4):
            x1, y1, _x2, y2, _track, _thumb, total, view = geometry
            if y1 <= event.y <= y2:
                self._thumb_drag = (event.y, self._top)
            else:
                self._top += view if event.y > y2 else -view
                self._clamp_top()
                self._redraw()
            return "break"
        row = self._row_index_at_y(event.y)
        if row is None:
            return None
        item_id = self._row_to_id[row]
        control = bool(event.state & 0x0004)
        shift = bool(event.state & 0x0001)
        if shift and self._anchor_id in self._id_to_row:
            start, end = sorted((self._id_to_row[self._anchor_id], row))
            selected = self._row_to_id[start:end + 1]
        elif control:
            selected = [i for i in self._selected_ids if i != item_id]
            if item_id not in self._selected_ids:
                selected.append(item_id)
            self._anchor_id = item_id
        else:
            selected = [item_id]
            self._anchor_id = item_id
            self._drag_origin = row
        self._focused_id = item_id
        self._set_selection(selected)
        return None

    def _on_drag(self, event):
        if self._thumb_drag is not None:
            geometry = self._scrollbar_geometry()
            if geometry:
                start_y, start_top = self._thumb_drag
                _x1, _y1, _x2, _y2, track, thumb, total, view = geometry
                ratio = (total - view) / max(1, track - thumb)
                self._top = int(start_top + (event.y - start_y) * ratio)
                self._clamp_top()
                self._redraw()
            return "break"
        if self._drag_origin is None:
            return None
        view = self._canvas.winfo_height()
        if event.y < 0:
            self._scroll_rows(-1)
        elif event.y > view:
            self._scroll_rows(1)
        row = self._row_index_at_y(min(max(event.y, 0), view - 1))
        if row is None:
            return None
        start, end = sorted((self._drag_origin, row))
        self._focused_id = self._row_to_id[row]
        self._set_selection(self._row_to_id[start:end + 1])
        return None

    def _on_release(self, _event):
        self._drag_origin = None
        self._thumb_drag = None

    def _on_motion(self, event):
        row = self._row_index_at_y(event.y)
        box = self._pin_box(row) if row is not None else None
        over_pin = bool(box and box[0] <= event.x <= box[2] and box[1] <= event.y <= box[3])
        self._canvas.configure(cursor="hand2" if over_pin else "")
        if row != self._hovered_row or over_pin != self._hover_pin:
            self._hovered_row = row
            self._hover_pin = over_pin
            self._redraw()

    def _on_leave(self, _event=None):
        if self._hovered_row is not None:
            self._hovered_row = None
            self._hover_pin = False
            self._redraw()

    def _on_wheel(self, event):
        if event.state & 0x0004:
            return None  # Ctrl+wheel is the app's zoom.
        steps = -int(event.delta / 120) if event.delta else 0
        if steps:
            self._scroll_rows(steps * 3)
        return "break"

    def _scroll_rows(self, rows: int):
        self._top += rows * self._row_height
        self._clamp_top()
        self._redraw()

    def _set_selection(self, selected: List[str]):
        if selected != self._selected_ids:
            self._selected_ids = list(selected)
            self._redraw()
            self.event_generate("<<TreeviewSelect>>")
        else:
            self._redraw()

    def _move_focus(self, delta: int, *, extend: bool):
        if not self._row_to_id:
            return "break"
        current = self._id_to_row.get(self._focused_id)
        row = 0 if current is None else max(0, min(len(self._row_to_id) - 1, current + delta))
        if row >= len(self._row_to_id) - 1:
            # Reaching the end loads the next page, the same as scrolling there.
            self.load_more()
        self._keyboard_focus = True
        item_id = self._row_to_id[row]
        self._focused_id = item_id
        if extend and self._anchor_id in self._id_to_row:
            start, end = sorted((self._id_to_row[self._anchor_id], row))
            selection = self._row_to_id[start:end + 1]
        else:
            self._anchor_id = item_id
            selection = [item_id]
        self.see(item_id)
        self._set_selection(selection)
        return "break"

    def _move_to_edge(self, *, first: bool):
        if not self._row_to_id:
            return "break"
        if not first:
            self.load_all()
        target = 0 if first else len(self._row_to_id) - 1
        current = self._id_to_row.get(self._focused_id, 0)
        return self._move_focus(target - current, extend=False)

    def _select_all_loaded(self, _event=None):
        self._set_selection(list(self._row_to_id))
        return "break"

    def _copy_selection(self, _event=None):
        urls = [
            str(self._item_display.get(item_id, {}).get("url") or "")
            for item_id in self._selected_ids
        ]
        urls = [url for url in urls if url]
        if urls:
            self.clipboard_clear()
            self.clipboard_append("\n".join(urls))
        return "break"

    def _on_header_release(self, event):
        for visual, (x1, x2) in self._layout.get("header_boxes", {}).items():
            if x1 <= event.x <= x2 and visual in _SORT_FOR_VISUAL:
                self._sort_by_column(_SORT_FOR_VISUAL[visual])
                return

    # ----- drawing ------------------------------------------------------------

    def _theme(self):
        from .widget_runtime import get_theme

        return get_theme()

    def _draw_header(self):
        header = self._header
        header.delete("all")
        if not self._layout:
            return
        theme = self._theme()
        width = header.winfo_width()
        height = header.winfo_height()
        header.configure(bg=theme.bg_primary)
        mid = height // 2
        layout = self._layout
        columns = [("name", _("Name"), self._u(_TILE_X))]
        if layout["collection_x"] is not None:
            columns.append(("collection", _("Collection"), layout["collection_x"]))
        if layout["tags_x"] is not None:
            columns.append(("tags", _("Tags"), layout["tags_x"]))
        columns.append(("saved", _("Saved"), layout["saved_x"]))
        active_visual = next(
            (visual for visual, column in _SORT_FOR_VISUAL.items() if column == self._sort_column), None,
        )
        boxes = {}
        for visual, label, x in columns:
            active = visual == active_visual
            header.create_text(
                x, mid, text=label, anchor="w", font=self._font_header,
                fill=theme.text_secondary if active else theme.text_muted,
            )
            end = x + self._font_header.measure(label)
            if active:
                header.create_text(
                    end + self._u(5), mid + 1,
                    text=icon_text("chevron_down" if self._sort_reverse else "chevron_up", self),
                    anchor="w", font=self._font_icon, fill=theme.text_secondary,
                )
                end += self._u(16)
            boxes[visual] = (x - self._u(4), end + self._u(4))
        layout["header_boxes"] = boxes
        header.create_line(0, height - 1, width, height - 1, fill=theme.border_muted)

    def _redraw(self):
        canvas = getattr(self, "_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        self._images = []
        width = canvas.winfo_width()
        if width <= 1 or not self._layout:
            return
        if self._layout.get("width") != width:
            self._layout = self._compute_layout(width)
        theme = self._theme()
        self._layout["pin_boxes"] = {}
        first, last = self._visible_range()
        selected = set(self._selected_ids)
        try:
            has_focus = str(self.focus_get() or "") == str(canvas)
        except (KeyError, tk.TclError):
            # focus_get() raises while a combobox's drop-down list has focus.
            has_focus = False
        for row in range(first, last):
            self._draw_row(canvas, theme, row, selected, has_focus)
        self._draw_scrollbar(canvas, theme)
        last_visible = (self._top + canvas.winfo_height()) / float(self._row_height)
        self._load_ahead(last_visible)

    def _draw_row(self, canvas, theme, row: int, selected: set, has_focus: bool):
        item_id = self._row_to_id[row]
        display = self._item_display.get(item_id) or self._fallback_display(item_id)
        layout = self._layout
        height = self._row_height
        width = layout["width"]
        y0 = row * height - self._top
        y1 = y0 + height
        mid = y0 + height // 2
        is_selected = item_id in selected
        is_hovered = row == self._hovered_row

        if is_selected:
            canvas.create_rectangle(0, y0, width, y1, fill=theme.selection, outline="")
            canvas.create_rectangle(0, y0, self._u(3) - 1, y1 - 1, fill=theme.accent_primary, outline="")
        elif is_hovered:
            canvas.create_rectangle(0, y0, width, y1, fill=theme.bg_hover, outline="")
        if has_focus and self._keyboard_focus and item_id == self._focused_id:
            canvas.create_rectangle(
                1, y0 + 1, width - 2, y1 - 2, outline=theme.border_active, width=1,
            )
        canvas.create_line(
            self._u(_TILE_X), y1 - 1, layout["right"], y1 - 1, fill=theme.border_muted,
        )

        if display.get("unread"):
            dot = max(4, self._u(_DOT))
            image = circle_image(self, dot, theme.accent_primary)
            if image is not None:
                self._images.append(image)
                canvas.create_image(self._u(_GUTTER_DOT_X), mid, image=image)

        self._draw_tile(canvas, theme, item_id, display, mid)

        row_fg = self._style_for_tags(self._item_tags.get(item_id, ())).get("foreground")
        title_color = row_fg or (theme.text_muted if display.get("archived") else theme.text_primary)
        text_x = layout["text_x"]
        name_right = layout["name_right"]
        line_title = self._font_title.metrics("linespace")
        line_sub = self._font_sub.metrics("linespace")
        block = line_title + self._u(2) + line_sub
        top = y0 + (height - block) // 2
        title_y = top + line_title // 2
        sub_y = top + line_title + self._u(2) + line_sub // 2

        pin_size = self._font_title.metrics("linespace")
        status_text, status_color = self._status_badge(item_id, display, theme)
        reserved = 0
        if display.get("pinned"):
            reserved += pin_size + self._u(4)
        if status_text:
            reserved += self._font_sub.measure(status_text) + self._u(10)
        hover_pin = is_hovered and not display.get("pinned")
        title_room = name_right - text_x - reserved - (pin_size + self._u(6) if hover_pin else 0)
        title = self._elide(display.get("title", ""), self._font_title, max(0, title_room))
        canvas.create_text(text_x, title_y, text=title, anchor="w", font=self._font_title, fill=title_color)
        cursor = text_x + self._font_title.measure(title) + self._u(6)
        if display.get("pinned"):
            pin_color = theme.accent_primary if (is_hovered and self._hover_pin) else theme.text_muted
            canvas.create_text(
                cursor, title_y + 1, text=icon_text("pin", self), anchor="w",
                font=self._font_icon, fill=pin_color,
            )
            self._layout["pin_boxes"][row] = (cursor - self._u(3), y0, cursor + pin_size, y1)
            cursor += pin_size + self._u(4)
        if status_text:
            canvas.create_text(
                cursor, title_y, text=status_text, anchor="w", font=self._font_sub, fill=status_color,
            )
        if hover_pin:
            px = name_right - pin_size
            canvas.create_text(
                px, title_y + 1, text=icon_text("pin", self), anchor="w", font=self._font_icon,
                fill=theme.accent_primary if self._hover_pin else theme.text_muted,
            )
            self._layout["pin_boxes"][row] = (px - self._u(4), y0, px + pin_size, y1)

        domain = str(display.get("domain") or "")
        subtitle = str(display.get("subtitle") or "")
        sub_text = f"{domain}  ·  {subtitle}" if domain and subtitle and subtitle != domain else (domain or subtitle)
        canvas.create_text(
            text_x, sub_y, text=self._elide(sub_text, self._font_sub, name_right - text_x),
            anchor="w", font=self._font_sub, fill=theme.text_muted,
        )

        if layout["collection_x"] is not None:
            self._draw_collection(canvas, theme, display, layout, mid)
        if layout["tags_x"] is not None:
            self._draw_tags(canvas, theme, display, layout, mid)
        canvas.create_text(
            layout["saved_x"], mid, text=self._elide(display.get("saved", ""), self._font_sub, self._u(_SAVED_WIDTH)),
            anchor="w", font=self._font_sub, fill=theme.text_secondary,
        )

    def _draw_tile(self, canvas, theme, item_id: str, display: dict, mid: int):
        size = self._u(_TILE)
        x = self._u(_TILE_X)
        path = self._item_favicon.get(item_id, "")
        if path:
            image = favicon_image(self, path, max(12, self._u(20)))
            if image is not None:
                plate = rounded_rect_image(self, size, size, self._u(7), theme.bg_tertiary)
                if plate is not None:
                    self._images.append(plate)
                    canvas.create_image(x, mid, image=plate, anchor="w")
                self._images.append(image)
                canvas.create_image(x + size // 2, mid, image=image)
                return
        seed = str(display.get("domain") or display.get("title") or item_id)
        tile_bg, tile_fg = tile_colors(seed, is_dark_surface(theme.bg_primary))
        plate = rounded_rect_image(self, size, size, self._u(7), tile_bg)
        if plate is not None:
            self._images.append(plate)
            canvas.create_image(x, mid, image=plate, anchor="w")
        else:
            canvas.create_rectangle(x, mid - size // 2, x + size, mid + size // 2, fill=tile_bg, outline="")
        letter = str(display.get("letter") or seed[:1] or "?").upper()
        canvas.create_text(x + size // 2, mid, text=letter, font=self._font_tile, fill=tile_fg)

    def _draw_collection(self, canvas, theme, display: dict, layout, mid: int):
        name = str(display.get("collection") or "")
        if not name:
            return
        x = layout["collection_x"]
        dot = max(6, self._u(8))
        color = str(display.get("collection_color") or theme.text_muted)
        image = circle_image(self, dot, color)
        if image is not None:
            self._images.append(image)
            canvas.create_image(x + dot // 2, mid, image=image)
        room = self._u(_COLLECTION_WIDTH) - dot - self._u(8)
        canvas.create_text(
            x + dot + self._u(8), mid, text=self._elide(name, self._font_sub, room), anchor="w",
            font=self._font_sub, fill=theme.text_primary,
        )

    def _draw_tags(self, canvas, theme, display: dict, layout, mid: int):
        tags = [str(tag) for tag in (display.get("tags") or []) if str(tag)]
        x = layout["tags_x"]
        limit = x + self._u(_TAGS_WIDTH)
        pad = self._u(7)
        gap = self._u(6)
        chip_h = self._font_chip.metrics("linespace") + self._u(5)
        shown = 0
        for index, tag in enumerate(tags[:_MAX_TAGS]):
            remaining = len(tags) - index - 1
            more_w = self._font_chip.measure(f"+{remaining}") + gap if remaining else 0
            text = self._elide(tag, self._font_chip, self._u(96))
            chip_w = self._font_chip.measure(text) + 2 * pad
            if x + chip_w + more_w > limit:
                break
            chip = rounded_rect_image(self, chip_w, chip_h, self._u(5), theme.tag_bg)
            if chip is not None:
                self._images.append(chip)
                canvas.create_image(x, mid, image=chip, anchor="w")
            canvas.create_text(x + pad, mid, text=text, anchor="w", font=self._font_chip, fill=theme.tag_text)
            x += chip_w + gap
            shown += 1
        if shown < len(tags):
            canvas.create_text(
                x, mid, text=f"+{len(tags) - shown}", anchor="w", font=self._font_chip, fill=theme.text_muted,
            )

    def _draw_scrollbar(self, canvas, theme):
        geometry = self._scrollbar_geometry()
        if not geometry:
            return
        x1, y1, x2, y2 = geometry[:4]
        color = theme.scrollbar_thumb_hover if self._thumb_drag else theme.scrollbar_thumb
        image = rounded_rect_image(self, x2 - x1, max(1, y2 - y1), (x2 - x1) // 2, color)
        if image is not None:
            self._images.append(image)
            canvas.create_image(x1, y1, image=image, anchor="nw")
        else:
            canvas.create_rectangle(x1, y1, x2, y2, fill=color, outline="")

    def _status_badge(self, item_id: str, display: dict, theme) -> tuple[str, str]:
        kind = str(display.get("status_kind") or "")
        if kind not in _STATUS_KINDS:
            return "", ""
        label = str(display.get("status_label") or "")
        color_for = self._column_fg.get("status")
        color = None
        if color_for is not None:
            index = self._value_index("status")
            values = self._item_values.get(item_id, ())
            if index is not None and index < len(values):
                color = color_for(str(values[index]))
        fallback = {
            "broken": theme.accent_error,
            "read_later": theme.accent_warning,
            "in_progress": theme.accent_cyan,
            "finished": theme.accent_success,
        }[kind]
        return label, color or fallback

    _DECORATIVE_TAGS = frozenset(("oddrow", "evenrow"))

    def _style_for_tags(self, tags: Iterable[str]) -> Dict[str, str]:
        style: Dict[str, str] = {}
        for tag in tags:
            if tag in self._DECORATIVE_TAGS:
                continue
            for key, value in self._tag_styles.get(tag, {}).items():
                style[key] = value
        return style

    def _fallback_display(self, item_id: str) -> dict:
        """A row drawn from its cells alone, for rows built without display data."""
        values = self._item_values.get(item_id, ())
        first = str(values[0]) if values else ""
        title, _sep, subtitle = first.partition("\n")
        return {
            "title": title,
            "subtitle": subtitle,
            "domain": self._item_text.get(item_id, ""),
            "saved": str(values[2]).replace("\n", " ") if len(values) > 2 else "",
        }
