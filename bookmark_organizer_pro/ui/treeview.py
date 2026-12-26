"""Table widgets used by the desktop bookmark list."""

from __future__ import annotations

import tkinter as tk
import math
import unicodedata
from datetime import date, datetime, timezone
from numbers import Real
from pathlib import Path
from tkinter import ttk
from typing import Callable, Dict, Iterable, List, Mapping, Sequence

from bookmark_organizer_pro.constants import SETTINGS_FILE
from bookmark_organizer_pro.i18n import _, collation_key
from bookmark_organizer_pro.services.favicons import FAVICON_IMAGE_FORMATS
from bookmark_organizer_pro.services.settings_store import (
    SettingsStore,
    load_settings,
)
from bookmark_organizer_pro.ui.foundation import FONTS, DesignTokens, scaled_px
from bookmark_organizer_pro.ui.tk_interactions import accessible

try:  # pragma: no cover - exercised when the optional GUI dependency exists
    from tksheet import Sheet
except Exception:  # pragma: no cover - fallback keeps the app usable
    Sheet = None


TKSHEET_AVAILABLE = Sheet is not None

BOOKMARK_TABLE_ACTIONS = (
    {"id": "open", "keys": "Enter"},
    {"id": "toggle_pin", "keys": "Space"},
    {"id": "actions", "keys": "Shift+F10"},
    {"id": "sort", "keys": "Shift+F10"},
)
SEMANTIC_TABLE_STATES = frozenset(("loading", "ready", "empty", "error"))

# Rows a table builds at a time, and how close to the last loaded row the
# viewport gets before the next page is fetched.
TABLE_PAGE_SIZE = 200
TABLE_LOAD_AHEAD_ROWS = 20


def _item_id_key(item_id: str) -> tuple:
    """Sort numeric identifiers numerically and all other IDs predictably."""
    text = str(item_id)
    try:
        return (0, int(text))
    except ValueError:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        return (1, normalized, text)


def _typed_sort_key(value: object) -> tuple | None:
    """Normalize a typed source value without guessing from display text."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (0, parsed.astimezone(timezone.utc).timestamp())
    if isinstance(value, date):
        return (0, value.toordinal())
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, Real):
        numeric = float(value)
        if math.isfinite(numeric):
            return (0, numeric)
        return None
    return (1, collation_key(value))


def sort_table_item_ids(
    item_ids: Iterable[str],
    values_by_id: Mapping[str, Mapping[str, object]],
    column: str,
    *,
    reverse: bool = False,
) -> List[str]:
    """Return one deterministic table order with missing values always last."""
    present: List[str] = []
    missing: List[str] = []
    normalized: Dict[str, tuple] = {}
    for raw_item_id in item_ids:
        item_id = str(raw_item_id)
        key = _typed_sort_key(values_by_id.get(item_id, {}).get(column))
        if key is None:
            missing.append(item_id)
        else:
            normalized[item_id] = key
            present.append(item_id)

    # The first stable pass provides an invariant tie-breaker. The second
    # changes only the typed source-value direction, never tie ordering.
    present.sort(key=_item_id_key)
    present.sort(key=normalized.__getitem__, reverse=bool(reverse))
    missing.sort(key=_item_id_key)
    return [*present, *missing]


def _display_cell_value(value: object) -> str:
    """Render an optional cell value without leaking Python sentinels to users."""
    return "" if value is None else str(value)


def _normalize_table_columns(columns: Sequence[str]) -> tuple[str, ...]:
    """Return one validated logical column sequence for both table adapters."""
    normalized = tuple(str(column) for column in columns)
    if not normalized or any(not column for column in normalized):
        raise ValueError("Bookmark table requires non-empty column identifiers")
    if len(set(normalized)) != len(normalized):
        raise ValueError("Bookmark table column identifiers must be unique")
    return normalized


def _normalize_table_rows(rows: Sequence[dict], columns: Sequence[str]) -> list[dict]:
    """Validate and copy row specs before either renderer mutates its state."""
    expected_values = len(columns) - 1
    normalized: list[dict] = []
    seen_ids: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"Bookmark table row {index + 1} is not an object")
        item_id = str(row.get("iid", ""))
        if not item_id:
            raise ValueError(f"Bookmark table row {index + 1} has no item ID")
        if item_id in seen_ids:
            raise ValueError(f"Bookmark table contains duplicate item ID {item_id!r}")
        seen_ids.add(item_id)
        values = tuple(row.get("values", ()))
        if len(values) != expected_values:
            raise ValueError(
                f"Bookmark table row {item_id!r} has {len(values)} value cells; "
                f"expected {expected_values}"
            )
        normalized.append({
            "iid": item_id,
            "text": _display_cell_value(row.get("text", "")),
            "values": tuple(_display_cell_value(value) for value in values),
            "tags": tuple(str(tag) for tag in row.get("tags", ())),
            "sort_values": dict(row.get("sort_values", {})),
            "favicon": str(row.get("favicon") or ""),
        })
    return normalized


class TableRowSource:
    """One ordered table view whose row specs are built only when shown.

    The source holds every record in the view, so the total, the sort order and
    Select All cover the whole view, while a table asks for row specs one page
    at a time through ``take``.
    """

    def __init__(
        self,
        records: Iterable[tuple[object, object]],
        *,
        build_row: Callable[[int, object], dict],
        sort_value: Callable[[object, str], object],
        page_size: int = TABLE_PAGE_SIZE,
    ):
        self._records = {str(item_id): record for item_id, record in records}
        self._build_row = build_row
        self._sort_value = sort_value
        self.page_size = max(1, int(page_size))
        self.loaded = 0
        self._set_order(list(self._records))

    @classmethod
    def from_rows(cls, rows: Sequence[dict], columns: Sequence[str]) -> "TableRowSource":
        """Wrap finished row specs, sorting on display text where no raw value exists."""
        display_index = {column: index for index, column in enumerate(columns)}

        def sort_value(row: dict, column: str) -> object:
            if column in row["sort_values"]:
                return row["sort_values"][column]
            return (row["text"], *row["values"])[display_index[column]]

        return cls(
            ((row["iid"], row) for row in rows),
            build_row=lambda _position, row: row,
            sort_value=sort_value,
        )

    def _set_order(self, order: List[str]):
        self._order = order
        self._position = {item_id: index for index, item_id in enumerate(order)}

    @property
    def total(self) -> int:
        return len(self._order)

    def sort(self, column: str, *, reverse: bool = False):
        """Order the whole view, reading each record's sort value once."""
        values = {
            item_id: {column: self._sort_value(record, column)}
            for item_id, record in self._records.items()
        }
        self._set_order(sort_table_item_ids(self._order, values, column, reverse=reverse))

    def rows_through(self, item_ids: Iterable[object]) -> int:
        """Return how many leading rows must load to include every named item."""
        return 1 + max(
            (self._position.get(str(item_id), -1) for item_id in item_ids),
            default=-1,
        )

    def rewind(self):
        self.loaded = 0

    def take(self, count: int) -> List[dict]:
        """Build the next ``count`` row specs and advance past them."""
        start = self.loaded
        self.loaded = min(self.total, start + max(0, int(count)))
        return [
            self._build_row(position, self._records[self._order[position]])
            for position in range(start, self.loaded)
        ]


class PagedTableMixin:
    """Load-more contract shared by the virtual and the native table.

    An adapter supplies ``_replace_rows`` and ``_append_rows`` for normalized
    specs. ``<<TableRowsLoaded>>`` fires whenever another page has arrived.
    """

    _row_source: TableRowSource | None = None
    _sort_column: str | None = None
    _sort_reverse = False
    _load_pending = False

    def _logical_columns(self) -> tuple[str, ...]:
        raise NotImplementedError

    def set_column_foreground(self, column: str, color_for_value: Callable[[str], str | None]) -> None:
        """Color one column's text from its value (the native list keeps its own)."""

    def set_bookmark_rows(self, rows: Sequence[dict]):
        """Replace the table with finished row specs, all of them loaded."""
        columns = self._logical_columns()
        source = TableRowSource.from_rows(_normalize_table_rows(rows, columns), columns)
        self.set_row_source(source, minimum=source.total)

    def set_row_source(
        self,
        source: TableRowSource,
        *,
        minimum: int = 0,
        keep: Iterable[object] = (),
    ):
        """Present a new view: one page, or enough rows to reach ``keep``."""
        self._row_source = source
        if self._sort_column:
            source.sort(self._sort_column, reverse=self._sort_reverse)
        self._present_rows(minimum=minimum, keep=keep)

    def _present_rows(self, *, minimum: int = 0, keep: Iterable[object] = ()):
        source = self._row_source
        if source is None:
            return
        source.rewind()
        rows = source.take(max(source.page_size, minimum, source.rows_through(keep)))
        self._replace_rows(_normalize_table_rows(rows, self._logical_columns()))

    def _resort_rows(self):
        """Apply the active sort to the whole view, not only the loaded rows."""
        source = self._row_source
        if source is None or not self._sort_column:
            return
        loaded = source.loaded
        source.sort(self._sort_column, reverse=self._sort_reverse)
        self._present_rows(minimum=loaded, keep=self.selection())

    def loaded_rows(self) -> int:
        return self._row_source.loaded if self._row_source is not None else 0

    def total_rows(self) -> int:
        return self._row_source.total if self._row_source is not None else 0

    def load_more(self, count: int | None = None) -> int:
        """Append the next page and return how many rows arrived."""
        source = self._row_source
        if source is None or source.loaded >= source.total:
            return 0
        rows = source.take(source.page_size if count is None else count)
        if rows:
            self._append_rows(_normalize_table_rows(rows, self._logical_columns()))
            self.event_generate("<<TableRowsLoaded>>")
        return len(rows)

    def load_all(self) -> int:
        """Load the rest of the view for an action that needs every row."""
        return self.load_more(self.total_rows() - self.loaded_rows())

    def ensure_loaded(self, item_id: object) -> bool:
        """Load far enough to show one item. False when it is not in this view."""
        if self._row_source is None:
            return False
        needed = self._row_source.rows_through((item_id,))
        if needed > self.loaded_rows():
            self.load_more(needed - self.loaded_rows())
        return needed > 0

    def _load_ahead(self, last_visible_row: float):
        """Queue the next page once the viewport nears the last loaded row."""
        if self._load_pending or self.loaded_rows() >= self.total_rows():
            return
        if last_visible_row < self.loaded_rows() - TABLE_LOAD_AHEAD_ROWS:
            return
        self._load_pending = True
        self.after_idle(self._run_queued_load)

    def _run_queued_load(self):
        self._load_pending = False
        self.load_more()


# One Tcl script for a whole page. Rows travel as list arguments, so titles that
# hold braces, brackets or dollar signs are never parsed as script text.
_INSERT_ROWS_TCL = (
    "widget rows",
    "foreach {iid text values tags image} $rows {"
    "$widget insert {} end -id $iid -text $text -values $values "
    "-tags $tags -image $image}",
)


def insert_native_rows(
    tk_app,
    widget_path: str,
    rows: Sequence[dict],
    image_for: Callable[[str], str] = lambda _path: "",
):
    """Append a page of rows to a ttk.Treeview in a single Tcl call."""
    if not rows:
        return
    arguments: List[object] = []
    for row in rows:
        arguments.extend((
            row["iid"], row["text"], row["values"], row["tags"],
            image_for(row["favicon"]) if row["favicon"] else "",
        ))
    tk_app.call("apply", _INSERT_ROWS_TCL, widget_path, tuple(arguments))


def build_table_semantic_snapshot(
    *,
    columns: Sequence[str],
    header_labels: Mapping[str, str],
    item_ids: Sequence[str],
    cells_by_id: Mapping[str, Sequence[object]],
    selected_ids: Iterable[str],
    sort_column: str | None,
    sort_reverse: bool,
    state: str,
    message: str,
    focused_id: str | None = None,
    total_rows: int | None = None,
) -> dict:
    """Build the adapter-neutral semantic table contract.

    ``total_rows`` is the size of the whole view when only its first pages are
    loaded, so a row announces its position out of every match.
    """
    if state not in SEMANTIC_TABLE_STATES:
        raise ValueError(f"Unknown bookmark table state: {state}")
    normalized_columns = _normalize_table_columns(columns)
    ordered_ids = [str(item_id) for item_id in item_ids]
    if len(set(ordered_ids)) != len(ordered_ids):
        raise ValueError("Bookmark table contains duplicate item ID values")
    set_size = max(len(ordered_ids), int(total_rows or 0))
    selected = {str(item_id) for item_id in selected_ids}
    focused = str(focused_id) if focused_id is not None else None
    if focused is not None and focused not in ordered_ids:
        focused = None
    headers = [
        {
            "id": column,
            "label": str(header_labels.get(column, "")) or column,
            "sort": (
                "descending" if sort_reverse else "ascending"
            ) if column == sort_column else "none",
        }
        for column in normalized_columns
    ]
    rows = []
    for position, item_id in enumerate(ordered_ids, start=1):
        values = tuple(cells_by_id.get(item_id, ()))
        if len(values) != len(normalized_columns):
            raise ValueError(
                f"Bookmark table semantic row {item_id!r} has {len(values)} cells; "
                f"expected {len(normalized_columns)}"
            )
        rows.append({
            "id": item_id,
            "position": position,
            "set_size": set_size,
            "selected": item_id in selected,
            "focused": item_id == focused,
            "cells": [
                {
                    "column": column,
                    "value": _display_cell_value(values[index]),
                }
                for index, column in enumerate(normalized_columns)
            ],
        })
    return {
        "role": "table",
        "state": state,
        "message": str(message),
        "headers": headers,
        "rows": rows,
        "focused_id": focused,
        "row_count": set_size,
        "loaded_count": len(rows),
        "column_count": len(normalized_columns),
        "actions": [dict(action) for action in BOOKMARK_TABLE_ACTIONS],
    }


def accessible_list_mode_enabled(settings_file: Path = SETTINGS_FILE) -> bool:
    """Return the persisted preference for the native semantic table."""
    try:
        data = load_settings(settings_file)
    except (OSError, TypeError, ValueError):
        return False
    return bool(data.get("accessible_bookmark_list", False))


def save_accessible_list_mode(enabled: bool, settings_file: Path = SETTINGS_FILE) -> None:
    """Persist accessible table selection without discarding other settings."""
    SettingsStore(settings_file).set("accessible_bookmark_list", bool(enabled))


# =============================================================================
# SORTABLE TREEVIEW WITH FAVICONS
# =============================================================================
class SortableTreeview(PagedTableMixin, ttk.Treeview):
    """
    Enhanced Treeview with:
    - Sortable columns (click header)
    - Favicon support
    - Rows inserted a page at a time, one Tcl call per page
    """
    
    def __init__(self, parent, columns, **kwargs):
        columns = _normalize_table_columns(columns)
        if "#0" in columns:
            raise ValueError("Bookmark table data columns must not include the tree column #0")
        super().__init__(parent, columns=columns, **kwargs)
        accessible(self, _("Bookmarks"))
        
        self._sort_column = None
        self._sort_reverse = False
        self._base_headers: Dict[str, str] = {
            column: "" for column in ("#0", *tuple(columns))
        }
        self._updating_sort_headers = False
        self._row_cells: Dict[str, tuple] = {}
        self._favicon_images: Dict[str, tk.PhotoImage] = {}
        self._placeholder_images: Dict[str, tk.PhotoImage] = {}
        self._semantic_state = "loading"
        self._semantic_message = ""
        self._focused_id = ""
        
        # Setup column headers for sorting
        for col in columns:
            self.heading(col, command=lambda c=col: self._sort_by_column(c))
        
        # Also make #0 (tree column) sortable if shown
        self.heading("#0", command=lambda: self._sort_by_column("#0"))
    
    def heading(self, column, option=None, **kwargs):
        """Track stable header labels separately from sort indicators."""
        if (
            "text" in kwargs
            and not self._updating_sort_headers
            and hasattr(self, "_base_headers")
        ):
            self._base_headers[str(column)] = str(kwargs["text"])
        return super().heading(column, option, **kwargs)

    def _logical_columns(self) -> tuple[str, ...]:
        return ("#0", *tuple(self["columns"]))

    def _replace_rows(self, rows: Sequence[dict]):
        """Replace native rows while preserving selection and focus."""
        selected = set(str(item) for item in self.selection())
        focused = self._focused_id or str(super().focus())
        existing = self.get_children("")
        if existing:
            super().delete(*existing)
        self._row_cells = {}
        self._append_rows(rows)
        restored = [row["iid"] for row in rows if row["iid"] in selected]
        if restored:
            self.selection_set(restored)
        if focused and focused in self._row_cells:
            super().focus(focused)
            self._focused_id = focused
        else:
            self._focused_id = ""

    def _append_rows(self, rows: Sequence[dict]):
        insert_native_rows(self.tk, self._w, rows, self._favicon_name)
        for row in rows:
            self._row_cells[row["iid"]] = (row["text"], *row["values"])

    def follow_scroll(self, set_scrollbar: Callable):
        """Return a yscrollcommand that also fetches the next page near the end."""
        def scrolled(first, last):
            set_scrollbar(first, last)
            self._load_ahead(float(last) * self.loaded_rows())

        return scrolled

    def _apply_sort(self):
        self._resort_rows()
        self._apply_sort_headers()
        self.event_generate("<<TreeviewSort>>")

    def _sort_by_column(self, column: str):
        """Toggle and apply typed deterministic sorting for one column."""
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        self._apply_sort()

    def sort_by_column(self, column: str):
        """Public keyboard/menu sorting surface shared with the virtual table."""
        if column not in ("#0", *tuple(self["columns"])):
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_by_column(column)
        return "break"

    def focus(self, item=None):
        """Track the row with keyboard focus for the semantic projection."""
        if item is None:
            return super().focus()
        result = super().focus(item)
        self._focused_id = str(item) if item else ""
        return result

    def sort_state(self) -> tuple[str | None, bool]:
        """Return the active column and reverse flag for shell reconstruction."""
        return self._sort_column, self._sort_reverse

    def current_column_widths(self) -> Dict[str, int]:
        """Each column's width now, after any drag by the user."""
        return {column: int(self.column(column, "width")) for column in self._logical_columns()}

    def restore_sort_state(self, column: str | None, reverse: bool = False):
        """Restore an existing sort without toggling its direction."""
        if column is None:
            return
        if column not in ("#0", *tuple(self["columns"])):
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_column = column
        self._sort_reverse = bool(reverse)
        self._apply_sort()

    def _apply_sort_headers(self):
        self._updating_sort_headers = True
        try:
            for column in ("#0", *tuple(self["columns"])):
                label = self._base_headers.get(column, "")
                if column == self._sort_column:
                    indicator = "▼" if self._sort_reverse else "▲"
                    label = f"{label} {indicator}"
                super().heading(column, text=label)
        finally:
            self._updating_sort_headers = False

    def set_semantic_state(self, state: str, message: str = ""):
        """Expose non-row table state through the native fallback contract."""
        if state not in SEMANTIC_TABLE_STATES:
            raise ValueError(f"Unknown bookmark table state: {state}")
        self._semantic_state = state
        self._semantic_message = str(message)

    def semantic_snapshot(self) -> dict:
        """Return an inspectable native-table-equivalent semantic projection."""
        return build_table_semantic_snapshot(
            columns=self._logical_columns(),
            header_labels=self._base_headers,
            item_ids=[str(item) for item in self.get_children("")],
            cells_by_id=self._row_cells,
            total_rows=self.total_rows(),
            selected_ids=self.selection(),
            sort_column=self._sort_column,
            sort_reverse=self._sort_reverse,
            state=self._semantic_state,
            message=self._semantic_message,
            focused_id=self._focused_id or str(super().focus()) or None,
        )

    def column_at_event(self, event) -> str:
        """Return the logical column under a pointer event."""
        identified = super().identify_column(event.x)
        try:
            index = int(str(identified).lstrip("#"))
        except (TypeError, ValueError):
            return ""
        if index == 0:
            return "#0"
        columns = tuple(self["columns"])
        return str(columns[index - 1]) if index <= len(columns) else ""
    
    def _favicon_name(self, image_path: str) -> str:
        """Return the Tk image name for a cached favicon, or "" without one."""
        photo = self._favicon_image(image_path)
        return str(photo) if photo is not None else ""

    def set_favicon(self, item_id: str, image_path: str):
        """Set favicon for an item"""
        photo = self._favicon_image(image_path)
        if photo is None:
            return
        try:
            self.item(item_id, image=photo)
        except tk.TclError:
            pass  # The row left the table before its icon arrived.

    def _favicon_image(self, image_path: str):
        """Load one favicon once. None when the file can't be drawn."""
        try:
            if image_path in self._favicon_images:
                return self._favicon_images[image_path]

            # Load image
            if image_path.endswith('.ico'):
                # For ICO files, try to load with PIL if available
                try:
                    from PIL import Image, ImageTk
                    img = Image.open(image_path, formats=FAVICON_IMAGE_FORMATS)
                    img = img.resize((16, 16), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(img)
                except Exception:
                    # Fallback - try direct load
                    photo = tk.PhotoImage(file=image_path)
                    try:
                        photo = photo.subsample(photo.width() // 16, photo.height() // 16)
                    except Exception:
                        pass
            else:
                # PNG or other format
                try:
                    from PIL import Image, ImageTk
                    img = Image.open(image_path, formats=FAVICON_IMAGE_FORMATS)
                    img = img.resize((16, 16), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(img)
                except Exception:
                    photo = tk.PhotoImage(file=image_path)
                    try:
                        photo = photo.subsample(max(1, photo.width() // 16), max(1, photo.height() // 16))
                    except Exception:
                        pass
            
            self._favicon_images[image_path] = photo
            return photo
        except Exception:
            return None  # A favicon is decoration; the row still shows.
    
    def set_placeholder(self, item_id: str, letter: str, color: str):
        """Set placeholder image for an item"""
        key = f"{letter}_{color}"
        
        if key not in self._placeholder_images:
            # Create a simple colored square with letter
            # This is a minimal placeholder - real implementation would draw properly
            try:
                size = 16
                from PIL import Image, ImageDraw, ImageFont, ImageTk
                
                img = Image.new('RGB', (size, size), color)
                draw = ImageDraw.Draw(img)
                
                # Draw letter
                try:
                    font = ImageFont.truetype("arial.ttf", 10)
                except Exception:
                    font = ImageFont.load_default()
                
                # Center letter
                bbox = draw.textbbox((0, 0), letter, font=font)
                text_width = (bbox[2] - bbox[0]) if bbox else 0
                text_height = bbox[3] - bbox[1]
                x = (size - text_width) // 2
                y = (size - text_height) // 2 - 2
                
                draw.text((x, y), letter, fill="white", font=font)
                
                photo = ImageTk.PhotoImage(img)
                self._placeholder_images[key] = photo
            except Exception:
                return  # Can't create placeholder
        
        if key in self._placeholder_images:
            self.item(item_id, image=self._placeholder_images[key])


class VirtualBookmarkSheet(PagedTableMixin, tk.Frame):
    """Treeview-compatible bookmark table backed by tksheet virtual drawing."""

    uses_internal_scrollbars = True
    _column_fg: Mapping[str, Callable[[str], str | None]] = {}

    def __init__(self, parent, columns: Sequence[str], **kwargs):
        if Sheet is None:
            raise RuntimeError("tksheet is not available")

        columns = _normalize_table_columns(columns)
        if "#0" in columns:
            raise ValueError("Bookmark table data columns must not include the tree column #0")

        from .widget_runtime import get_theme
        theme = get_theme()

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
        self._row_height = scaled_px(self, DesignTokens.TREEVIEW_ROW_HEIGHT)
        self._selected_ids: List[str] = []
        self._sort_column: str | None = None
        self._sort_reverse = False
        self._hovered_row: int | None = None
        self._suppress_selection_events = False
        self._semantic_state = "loading"
        self._semantic_message = ""
        self._focused_id = ""

        self._sheet = accessible(Sheet(
            self,
            headers=[""] * len(self._columns),
            data=[],
            show_row_index=False,
            show_x_scrollbar=False,
            show_y_scrollbar=True,
            default_row_height=self._row_height,
            default_header_height=scaled_px(self, DesignTokens.TABLE_HEADER_HEIGHT),
            align="w",
            header_align="w",
            font=FONTS.body(),
            header_font=FONTS.tiny(bold=True),
            table_wrap="w",
            header_wrap="",
            rounded_boxes=False,
            # Rows are separated by hairlines only; column rules made the
            # list read as a spreadsheet.
            show_vertical_grid=False,
            show_horizontal_grid=True,
            column_drag_and_drop_perform=False,
            row_drag_and_drop_perform=False,
            show_selected_cells_border=False,
            **self._sheet_colors(theme),
        ), _("Bookmarks"), role="Table")
        self._sheet.pack(fill=tk.BOTH, expand=True)
        self._sheet.enable_bindings(
            "single_select",
            "row_select",
            "drag_select",
            "ctrl_row_select",
            "shift_row_select",
            "copy",
            "arrowkeys",
        )
        self._sheet.extra_bindings("select", lambda _event: self._sync_selection_from_sheet())
        # Every scroll ends in a redraw, so this is where the next page is due.
        self._sheet.bind("<<SheetRedrawn>>", self._on_sheet_redrawn)
        try:
            # Table-body clicks update the actionable selection; header clicks sort.
            self._sheet.MT.bind("<ButtonRelease-1>", self._on_table_release, add="+")
            self._sheet.MT.bind("<Motion>", self._on_table_motion, add="+")
            self._sheet.MT.bind("<Leave>", self._on_table_leave, add="+")
            self._sheet.MT.bind("<Configure>", self._on_table_configure, add="+")
            self._sheet.CH.bind("<ButtonRelease-1>", self._on_header_release, add="+")
        except AttributeError:
            self._sheet.bind("<ButtonRelease-1>", self._on_header_release, add="+")

    def heading(self, column: str, text: str | None = None, command=None):
        """Set or get a column heading."""
        if text is not None:
            self._headers[column] = text
            self._apply_headers()
        if command is not None:
            self._headers[f"{column}:command"] = command
        return self._headers.get(column, "")

    def column(
        self,
        column: str,
        width: int | None = None,
        minwidth: int | None = None,
        stretch: bool | None = None,
        **_kwargs,
    ):
        """Set or get a column width, with ttk's ``minwidth`` and ``stretch``."""
        if width is not None:
            self._column_widths[column] = int(width)
        if minwidth is not None:
            self._column_minwidths[column] = int(minwidth)
        if stretch is not None:
            self._column_stretch[column] = bool(stretch)
        if width is not None or minwidth is not None or stretch is not None:
            self._apply_column_widths()
        return {"width": self._column_widths.get(column)}

    def _fit_widths(self, available: int) -> Dict[str, int]:
        """Spread the columns across ``available`` pixels the way ttk does.

        The sheet has no horizontal scrollbar, so columns wider than the view
        used to run off the edge and the last ones (Status, Pinned) couldn't be
        seen at all. Stretch columns give up room first, down to their
        minimum, then the fixed ones; spare room goes to the stretch columns.
        """
        widths = {column: width for column, width in self._column_widths.items() if width}
        if available <= 1 or not widths:
            return widths
        minimums = {
            column: min(width, getattr(self, "_column_minwidths", {}).get(column, width))
            for column, width in widths.items()
        }
        stretchy = [c for c in widths if getattr(self, "_column_stretch", {}).get(c, True)]
        extra = available - sum(widths.values())
        if extra > 0 and stretchy:
            share = sum(widths[c] for c in stretchy)
            grown = {c: extra * widths[c] // share for c in stretchy}
            # Whole pixels left over by the division go to the first column.
            grown[stretchy[0]] += extra - sum(grown.values())
            for column, gain in grown.items():
                widths[column] += gain
        elif extra < 0:
            fixed = [c for c in widths if c not in stretchy]
            for group in (stretchy, fixed):
                room = {c: widths[c] - minimums[c] for c in group if widths[c] > minimums[c]}
                total_room = sum(room.values())
                if extra >= 0 or not total_room:
                    continue
                take = min(-extra, total_room)
                cuts = {c: take * spare // total_room for c, spare in room.items()}
                leftover = take - sum(cuts.values())
                while leftover:
                    for column in room:
                        if leftover and cuts[column] < room[column]:
                            cuts[column] += 1
                            leftover -= 1
                for column, cut in cuts.items():
                    widths[column] -= cut
                extra += take
        return widths

    def _on_table_configure(self, event) -> None:
        self._apply_column_widths(available=event.width)

    def tag_configure(self, tag: str, **kwargs):
        """Store row style tokens and apply them to existing rows."""
        current = self._tag_styles.setdefault(tag, {})
        for key in ("background", "foreground"):
            if key in kwargs:
                current[key] = kwargs[key]
        self._apply_row_highlights()

    def _logical_columns(self) -> tuple[str, ...]:
        return self._columns

    def _remember_rows(self, rows: Sequence[dict]) -> List[List[str]]:
        """Cache a page of specs and return its cells in sheet order."""
        for row in rows:
            item_id = row["iid"]
            self._id_to_row[item_id] = len(self._row_to_id)
            self._row_to_id.append(item_id)
            self._item_values[item_id] = row["values"]
            self._item_text[item_id] = row["text"]
            self._item_tags[item_id] = row["tags"]
        return [[row["text"], *row["values"]] for row in rows]

    def _append_rows(self, rows: Sequence[dict]):
        """Add the next page without rebuilding the rows already drawn."""
        start = len(self._row_to_id)
        self._sheet.insert_rows(
            self._remember_rows(rows),
            idx=start,
            heights=[self._row_height] * len(rows),
            undo=False,
            create_selections=False,
            add_column_widths=False,
            redraw=False,
        )
        self._apply_row_highlights(start=start)

    def _on_sheet_redrawn(self, _event=None):
        try:
            last_visible = self._sheet.visible_rows[1]
        except Exception:
            return
        self._load_ahead(last_visible)

    def _replace_rows(self, rows: Sequence[dict]):
        """Replace the loaded rows in one tksheet data update."""
        previous_selection = set(self._selected_ids)
        previous_focus = self._focused_id
        self._row_to_id = []
        self._id_to_row = {}
        self._item_values = {}
        self._item_text = {}
        self._item_tags = {}
        data = self._remember_rows(rows)
        self._suppress_selection_events = True
        try:
            self._sheet.set_sheet_data(
                data,
                reset_col_positions=False,
                reset_row_positions=True,
                reset_highlights=True,
                redraw=False,
            )
            self._sheet.set_all_row_heights(
                self._row_height,
                only_set_if_too_small=False,
                redraw=False,
            )
            self._apply_headers()
            self._apply_column_widths()
            self._apply_row_highlights(redraw=False)

            restored = [
                item_id for item_id in self._row_to_id
                if item_id in previous_selection
            ]
            if restored:
                self.selection_set(restored, emit=False)
            else:
                self._selected_ids = []
                self._sheet.deselect("all", redraw=False)
            self._focused_id = previous_focus if previous_focus in self._id_to_row else ""
            self._sheet.redraw()
        finally:
            self._suppress_selection_events = False

    def get_children(self, _parent: str = ""):
        return tuple(self._row_to_id)

    def selection(self):
        return tuple(self._selected_ids)

    def selection_set(self, items, emit: bool = True):
        if isinstance(items, (str, int)):
            item_ids = [str(items)]
        else:
            item_ids = [str(item) for item in items]
        item_ids = [item_id for item_id in item_ids if item_id in self._id_to_row]

        prior_suppression = self._suppress_selection_events
        self._suppress_selection_events = True
        try:
            self._sheet.deselect("all", redraw=False)
            for item_id in item_ids:
                self._sheet.select_row(
                    self._id_to_row[item_id],
                    redraw=False,
                    run_binding_func=False,
                )
            self._selected_ids = item_ids
            self._focused_id = item_ids[0] if item_ids else ""
        finally:
            self._suppress_selection_events = prior_suppression
        self._sheet.redraw()
        if emit:
            self.event_generate("<<TreeviewSelect>>")

    def selection_clear(self):
        prior_suppression = self._suppress_selection_events
        self._suppress_selection_events = True
        try:
            self._selected_ids = []
            self._focused_id = ""
            self._sheet.deselect("all", redraw=True)
        finally:
            self._suppress_selection_events = prior_suppression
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
            self._redraw_from_cache()
        data = {
            "text": self._item_text.get(item_id, ""),
            "values": self._item_values.get(item_id, ()),
            "tags": self._item_tags.get(item_id, ()),
        }
        return data.get(option) if option else data

    def set(self, item: str, column: str, value=None):
        item_id = str(item)
        values = list(self._item_values.get(item_id, ()))
        value_index = self._value_index(column)
        if value_index is None:
            return ""
        while len(values) <= value_index:
            values.append("")
        if value is None:
            return values[value_index]
        values[value_index] = value
        self._item_values[item_id] = tuple(values)
        self._redraw_from_cache()
        return value

    def identify_row(self, event_or_y):
        try:
            y = event_or_y.y if hasattr(event_or_y, 'y') else int(event_or_y)
            row = self._sheet.MT.identify_row(y=y, allow_end=False)
        except Exception:
            row = None
        if row is None or row < 0 or row >= len(self._row_to_id):
            return ""
        return self._row_to_id[row]

    def column_at_event(self, event) -> str:
        """Return the logical column under a pointer event."""
        try:
            column = self._sheet.identify_column(event, allow_end=False)
        except Exception:
            return ""
        if column is None or column < 0 or column >= len(self._columns):
            return ""
        return self._columns[column]

    def focus(self, item: str | None = None):
        if item is not None and str(item) in self._id_to_row:
            self._focused_id = str(item)
            self.see(str(item))
        return self._focused_id or (self._selected_ids[0] if self._selected_ids else "")

    def focus_set(self):
        self._sheet.focus_set()

    def see(self, item: str):
        item_id = str(item)
        row = self._id_to_row.get(item_id)
        if row is not None:
            self._sheet.see(row, 0)

    def set_favicon(self, _item_id: str, _image_path: str):
        """tksheet does not expose per-row images; retain API compatibility."""
        return None

    def set_placeholder(self, _item_id: str, _letter: str, _color: str):
        return None

    def set_semantic_state(self, state: str, message: str = ""):
        """Expose table states unavailable through tksheet's drawn canvas."""
        if state not in SEMANTIC_TABLE_STATES:
            raise ValueError(f"Unknown bookmark table state: {state}")
        self._semantic_state = state
        self._semantic_message = str(message)

    def semantic_snapshot(self) -> dict:
        """Return the same semantic projection as the native fallback."""
        cells_by_id = {
            item_id: [
                self._item_text.get(item_id, ""),
                *self._item_values.get(item_id, ()),
            ]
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
            focused_id=getattr(self, "_focused_id", "") or None,
        )

    def yview(self, *args):
        return self._sheet.yview(*args)

    def xview(self, *args):
        return self._sheet.xview(*args)

    def configure(self, cnf=None, **kwargs):
        if any(key in kwargs for key in ("yscrollcommand", "xscrollcommand")):
            kwargs.pop("yscrollcommand", None)
            kwargs.pop("xscrollcommand", None)
        if kwargs or cnf:
            return super().configure(cnf, **kwargs)
        return super().configure()

    config = configure

    _MOUSE_TAGS = ("<Button", "<Double-", "<ButtonRelease", "<Control-Mouse", "<MouseWheel")

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<TreeviewSelect>>":
            return super().bind(sequence, func, add)
        if sequence:
            if any(tag in sequence for tag in self._MOUSE_TAGS):
                try:
                    return self._sheet.MT.bind(sequence, func, add="+" if add is None else add)
                except AttributeError:
                    pass
            return self._sheet.bind(sequence, func, add=add)
        return super().bind(sequence, func, add)

    def unbind(self, sequence, funcid=None):
        if sequence == "<<TreeviewSelect>>":
            return super().unbind(sequence, funcid)
        if any(tag in sequence for tag in self._MOUSE_TAGS):
            try:
                return self._sheet.MT.unbind(sequence, funcid)
            except AttributeError:
                pass
        return self._sheet.unbind(sequence, funcid)

    def event_generate(self, sequence, **kwargs):
        if sequence == "<<TreeviewSelect>>":
            return super().event_generate(sequence, **kwargs)
        return self._sheet.event_generate(sequence, **kwargs)

    def apply_theme_colors(self):
        """Re-apply theme colors after a live theme switch."""
        from .widget_runtime import get_theme
        theme = get_theme()
        self.configure(bg=theme.bg_primary)
        self._sheet.set_options(**self._sheet_colors(theme), redraw=True)
        self._apply_row_highlights()

    @staticmethod
    def _sheet_colors(theme) -> Dict[str, str]:
        """The sheet's colors, shared by the first build and live theme switches.

        The header sits on the table background with muted labels and one
        hairline under it, so the column names read as labels, not a band.
        """
        return {
            "frame_bg": theme.bg_primary,
            "table_bg": theme.bg_primary,
            "table_fg": theme.text_primary,
            "table_grid_fg": theme.border_muted,
            "table_selected_rows_bg": theme.selection,
            "table_selected_rows_fg": theme.text_primary,
            "table_selected_rows_border_fg": theme.accent_primary,
            "table_selected_cells_bg": theme.selection,
            "table_selected_cells_fg": theme.text_primary,
            "table_selected_cells_border_fg": theme.accent_primary,
            "table_selected_columns_bg": theme.selection,
            "table_selected_columns_fg": theme.text_primary,
            "header_bg": theme.bg_primary,
            "header_fg": theme.text_muted,
            "header_grid_fg": theme.bg_primary,
            "header_border_fg": theme.border_muted,
            # A selected row selects every cell in it, so a highlighted header
            # cell would turn the whole header into a band on every click.
            "header_selected_cells_bg": theme.bg_primary,
            "header_selected_cells_fg": theme.text_muted,
            "header_selected_columns_bg": theme.bg_tertiary,
            "header_selected_columns_fg": theme.text_primary,
            "top_left_bg": theme.bg_primary,
            "top_left_fg": theme.text_muted,
            "popup_menu_bg": theme.bg_secondary,
            "popup_menu_fg": theme.text_primary,
            "popup_menu_highlight_bg": theme.selection,
            "popup_menu_highlight_fg": theme.text_primary,
        }

    def apply_zoom(self, row_height: int):
        self._row_height = row_height
        self._sheet.set_options(
            default_row_height=row_height,
            font=FONTS.body(),
            header_font=FONTS.tiny(bold=True),
        )
        self._sheet.set_all_row_heights(
            row_height,
            only_set_if_too_small=False,
            redraw=True,
        )

    def _sync_selection_from_sheet(self):
        if self._suppress_selection_events:
            return
        rows: set[int] = set()
        # Captures full-row selections AND rows touched by a single cell click.
        try:
            rows = set(self._sheet.get_selected_rows(get_cells_as_rows=True))
        except Exception:
            rows = set()
        # Fallback for the lone-cell-click case on tksheet builds that report
        # nothing through get_selected_rows.
        if not rows:
            try:
                current = self._sheet.get_currently_selected()
                row = getattr(current, "row", None)
                if isinstance(row, int) and row >= 0:
                    rows = {row}
            except Exception:
                rows = set()
        selected = [
            self._row_to_id[row]
            for row in sorted(rows)
            if 0 <= row < len(self._row_to_id)
        ]
        if selected:
            self._focused_id = selected[0]
        if selected != self._selected_ids:
            self._selected_ids = selected
            self.event_generate("<<TreeviewSelect>>")

    def _on_table_release(self, _event):
        # Guarantees the actionable selection tracks the visual selection even
        # when tksheet's "select" extra-binding does not fire for a plain click.
        self.after_idle(self._sync_selection_from_sheet)

    def _on_table_motion(self, event):
        """Apply a quiet row hover without disturbing semantic row tags."""
        try:
            row = self._sheet.identify_row(event, exclude_index=True, allow_end=False)
        except Exception:
            row = None
        if row == self._hovered_row:
            return
        self._hovered_row = row
        self._apply_row_highlights(redraw=False)
        if isinstance(row, int) and 0 <= row < len(self._row_to_id):
            from .widget_runtime import get_theme
            self._sheet.highlight_rows(
                row,
                bg=get_theme().bg_hover,
                highlight_index=False,
                redraw=False,
            )
        self._sheet.redraw()

    def _on_table_leave(self, _event=None):
        if self._hovered_row is None:
            return
        self._hovered_row = None
        self._apply_row_highlights()

    def _on_header_release(self, event):
        try:
            column_index = self._sheet.identify_column(event, allow_end=False)
        except Exception:
            return
        if column_index is None or column_index >= len(self._columns):
            return
        self._sort_by_column(self._columns[column_index])

    def _apply_sort(self):
        self._resort_rows()
        self._apply_headers()
        self.event_generate("<<TreeviewSort>>")

    def _sort_by_column(self, column: str):
        reverse = not self._sort_reverse if self._sort_column == column else False
        self._sort_column = column
        self._sort_reverse = reverse
        self._apply_sort()

    def sort_by_column(self, column: str):
        """Public keyboard/menu sorting surface shared with native mode."""
        if column not in self._columns:
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_by_column(column)
        return "break"

    def sort_state(self) -> tuple[str | None, bool]:
        """Return the active column and reverse flag for shell reconstruction."""
        return self._sort_column, self._sort_reverse

    def current_column_widths(self) -> Dict[str, int]:
        """Each column's width now, after any drag by the user."""
        try:
            widths = self._sheet.get_column_widths()
        except Exception:
            return {column: width for column, width in self._column_widths.items() if width}
        return {column: int(width) for column, width in zip(self._columns, widths)}

    def restore_sort_state(self, column: str | None, reverse: bool = False):
        """Restore an existing sort without toggling its direction."""
        if column is None:
            return
        if column not in self._columns:
            raise ValueError(f"Unknown bookmark table column: {column}")
        self._sort_column = column
        self._sort_reverse = bool(reverse)
        self._apply_sort()

    def _redraw_from_cache(self):
        self._replace_rows([
            {
                "iid": item_id,
                "text": self._item_text[item_id],
                "values": self._item_values[item_id],
                "tags": self._item_tags[item_id],
            }
            for item_id in self._row_to_id
        ])

    def _apply_headers(self):
        labels = []
        for column in self._columns:
            # Shown in capitals as quiet column labels. The accessible names in
            # semantic_snapshot() keep the translated casing.
            label = self._headers.get(column, "").upper()
            if column == self._sort_column:
                indicator = "▼" if self._sort_reverse else "▲"
                label = f"{label} {indicator}"
            labels.append(label)
        self._sheet.headers(labels, reset_col_positions=False, redraw=True)

    def _apply_column_widths(self, available: int | None = None):
        if not self._column_widths:
            return
        if available is None:
            available = getattr(self._sheet, "MT", self._sheet).winfo_width()
        for column, width in self._fit_widths(available).items():
            col_index = self._column_index(column)
            if col_index is not None:
                self._sheet.column_width(col_index, width=width, redraw=False)
        self._sheet.redraw()

    def _apply_row_highlights(self, redraw: bool = True, start: int = 0):
        """Style rows from ``start`` on; a new page leaves earlier rows alone."""
        if not self._row_to_id:
            return
        if start == 0:
            self._sheet.dehighlight_all(redraw=False)
        grouped: Dict[tuple, List[int]] = {}
        for row_index, item_id in enumerate(self._row_to_id[start:], start=start):
            style = self._style_for_tags(self._item_tags.get(item_id, ()))
            grouped.setdefault((style.get("background"), style.get("foreground")), []).append(row_index)
        for (bg, fg), rows in grouped.items():
            if bg or fg:
                self._sheet.highlight_rows(
                    rows,
                    bg=bg,
                    fg=fg,
                    highlight_index=False,
                    redraw=False,
                )
        for column, color_for_value in self._column_fg.items():
            col_index = self._column_index(column)
            if not col_index:
                continue
            cells: Dict[str, List[tuple]] = {}
            for row_index, item_id in enumerate(self._row_to_id[start:], start=start):
                values = self._item_values.get(item_id, ())
                value = values[col_index - 1] if col_index - 1 < len(values) else ""
                color = color_for_value(str(value or ""))
                if color:
                    cells.setdefault(color, []).append((row_index, col_index))
            for color, group in cells.items():
                self._sheet.highlight_cells(cells=group, fg=color, redraw=False)
        if redraw:
            self._sheet.redraw()

    def set_column_foreground(self, column: str, color_for_value: Callable[[str], str | None]) -> None:
        """Color one column's text from its value, such as a status per state."""
        # Replaced, never changed in place: the class-level default is shared.
        self._column_fg = {**self._column_fg, column: color_for_value}
        self._apply_row_highlights()

    _DECORATIVE_TAGS = frozenset(("oddrow", "evenrow"))

    def _style_for_tags(self, tags: Iterable[str]) -> Dict[str, str]:
        style: Dict[str, str] = {}
        for tag in tags:
            if tag in self._DECORATIVE_TAGS:
                continue
            tag_style = self._tag_styles.get(tag, {})
            if "background" in tag_style:
                style["background"] = tag_style["background"]
            if "foreground" in tag_style:
                style["foreground"] = tag_style["foreground"]
        return style

    def _column_index(self, column: str) -> int | None:
        try:
            return self._columns.index(column)
        except ValueError:
            return None

    def _value_index(self, column: str) -> int | None:
        col_index = self._column_index(column)
        if col_index is None or col_index == 0:
            return None
        return col_index - 1


def BookmarkListWidget(parent, columns: Sequence[str], **kwargs):
    """Build the virtual table or the native accessibility-compatible table."""
    accessible_mode = kwargs.pop("accessible_mode", None)
    if accessible_mode is None:
        accessible_mode = accessible_list_mode_enabled()
    widget_class = SortableTreeview if accessible_mode or not TKSHEET_AVAILABLE else VirtualBookmarkSheet
    return widget_class(parent, columns=columns, **kwargs)
