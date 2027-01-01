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
from bookmark_organizer_pro.ui.tk_interactions import accessible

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
            # Drawing data for the designed list; the native list ignores it.
            "display": dict(row.get("display") or {}),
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

    def clear_sort(self):
        """Drop the column sort; the next set_row_source keeps the library's order."""
        self._sort_column = None
        self._sort_reverse = False
        self._show_sort_indicator()

    def _show_sort_indicator(self):
        """Redraw whatever marks the sorted column."""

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

    def _show_sort_indicator(self):
        self._apply_sort_headers()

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


def BookmarkListWidget(parent, columns: Sequence[str], **kwargs):
    """Build the designed canvas list or the native accessibility-compatible table."""
    accessible_mode = kwargs.pop("accessible_mode", None)
    if accessible_mode is None:
        accessible_mode = accessible_list_mode_enabled()
    if accessible_mode:
        return SortableTreeview(parent, columns=columns, **kwargs)
    from .bookmark_list import BookmarkCanvasList

    return BookmarkCanvasList(parent, columns=columns, **kwargs)
