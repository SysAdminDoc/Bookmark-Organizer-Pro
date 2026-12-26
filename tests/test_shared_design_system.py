"""Focused contracts for the desktop design-system state vocabulary."""

from __future__ import annotations

import tkinter
from types import SimpleNamespace

import pytest

from bookmark_organizer_pro.ui import shell_widgets, treeview, widget_controls
from bookmark_organizer_pro.ui.foundation import DesignTokens, FONTS
from bookmark_organizer_pro.ui.style_manager import StyleManager
from bookmark_organizer_pro.ui.theme import ThemeColors
from bookmark_organizer_pro.ui.workflow_detail_panel import (
    BookmarkDetailPanel,
    _bookmark_type,
    _format_date,
    _next_action,
    _timeline_artifact_label,
    _timeline_operation_label,
    _timeline_state_label,
    _timeline_time_label,
)
from bookmark_organizer_pro.app_mixins.app_shell import AppShellMixin
from bookmark_organizer_pro.app_mixins.bookmarks import (
    _bookmark_status,
    _relative_added,
    _saved_cell,
    _saved_sort_value,
    _status_sort_value,
)
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.tag_suggestions import (
    parse_tag_input,
    rank_tag_suggestions,
)
from datetime import datetime


class _RecordingStyle:
    def __init__(self):
        self.configurations = {}
        self.maps = {}

    def configure(self, name, **kwargs):
        self.configurations[name] = kwargs

    def map(self, name, **kwargs):
        self.maps[name] = kwargs


class _Configurable:
    def __init__(self):
        self.options = {}

    def configure(self, **kwargs):
        self.options.update(kwargs)


def test_desktop_scale_matches_dense_library_workspace():
    assert (DesignTokens.SPACE_XS, DesignTokens.SPACE_SM) == (4, 8)
    assert DesignTokens.RADIUS_LG <= 8
    assert DesignTokens.TREEVIEW_ROW_HEIGHT == 64
    assert DesignTokens.TABLE_HEADER_HEIGHT == 40
    assert DesignTokens.RIGHT_SIDEBAR_WIDTH == 336
    assert FONTS.size_display < 28
    assert DesignTokens.BUTTON_PAD_Y == DesignTokens.CONTROL_GAP


def test_tag_suggestions_are_ranked_deterministically_and_dedupe_non_ascii():
    vocabulary = ["Research", "research notes", "Résumé", "résumé", "Café", "new tag"]

    assert rank_tag_suggestions("rés", vocabulary) == ["Résumé"]
    assert rank_tag_suggestions("re", vocabulary, selected_tags=["RESEARCH"]) == [
        "research notes",
    ]
    assert parse_tag_input("Résumé, résumé, 新しいタグ") == ["Résumé", "新しいタグ"]


def test_tag_suggestions_exclude_selected_tags_but_keep_arbitrary_input():
    assert rank_tag_suggestions("", ["alpha", "beta"], selected_tags=["ALPHA"]) == ["beta"]
    assert parse_tag_input("brand-new,  ") == ["brand-new"]
    assert rank_tag_suggestions("dev", [SimpleNamespace(full_path="Dev/Python")]) == ["Dev/Python"]


def test_ttk_controls_define_complete_interaction_states(monkeypatch):
    colors = ThemeColors()
    style = _RecordingStyle()
    manager = object.__new__(StyleManager)
    manager.style = style
    manager._current_theme_colors = None
    monkeypatch.setattr(manager, "_apply_platform_base_theme", lambda _colors: None)

    manager.apply_theme(colors)

    assert style.configurations["Treeview"]["rowheight"] == 64
    assert ("active", colors.bg_hover) in style.maps["Treeview"]["background"]
    assert ("disabled", colors.bg_tertiary) in style.maps["Treeview"]["background"]
    assert ("focus", colors.border_active) in style.maps["Treeview"]["bordercolor"]
    for style_name in ("TButton", "Primary.TButton", "Toolbar.TButton"):
        assert "disabled" in {state for state, _value in style.maps[style_name]["foreground"]}
    assert ("focus", colors.border_active) in style.maps["TEntry"]["bordercolor"]
    assert ("disabled", colors.bg_tertiary) in style.maps["TCombobox"]["fieldbackground"]


def test_modern_button_focus_and_press_are_distinct_states(monkeypatch):
    colors = ThemeColors()
    monkeypatch.setattr(widget_controls, "get_theme", lambda: colors)
    button = object.__new__(widget_controls.ModernButton)
    button.state = "normal"
    button._is_hovered = False
    button._is_focused = False
    button._is_pressed = False
    button._normal_border = colors.border_muted
    button._pressed_bg = colors.selection
    button.default_bg = colors.bg_secondary
    button.hover_bg = colors.bg_hover
    button.fg = colors.text_primary
    button.hover_fg = colors.text_primary
    button.label = _Configurable()
    button.options = {}
    button.command = None
    button.configure = lambda **kwargs: button.options.update(kwargs)

    button._on_focus_in(None)
    assert button.options["highlightthickness"] == DesignTokens.FOCUS_RING_WIDTH
    assert button.options["highlightbackground"] == colors.accent_primary
    button._on_press(None)
    assert button._is_pressed is True
    assert button.options["bg"] == colors.selection
    button._on_focus_out(None)
    assert button.options["highlightthickness"] == DesignTokens.BORDER_WIDTH


class _HoverSheet:
    def __init__(self):
        self.highlighted = []
        self.redraws = 0

    def identify_row(self, _event, **_kwargs):
        return 1

    def highlight_rows(self, row, **kwargs):
        self.highlighted.append((row, kwargs))

    def redraw(self):
        self.redraws += 1


class _SelectionSheet:
    def __init__(self, table):
        self.table = table
        self.selected = set()
        self.events = []

    def deselect(self, *_args, **_kwargs):
        self.selected.clear()
        self.table._sync_selection_from_sheet()

    def select_row(self, row, **_kwargs):
        self.selected.add(row)
        self.table._sync_selection_from_sheet()

    def get_selected_rows(self, **_kwargs):
        return self.selected

    def redraw(self):
        return None

    def event_generate(self, sequence, **_kwargs):
        self.events.append(sequence)


def test_virtual_table_columns_fit_the_visible_width():
    table = object.__new__(treeview.VirtualBookmarkSheet)
    table._column_widths = {"#0": 180, "title": 280, "status": 108, "favorite": 70}
    table._column_minwidths = {"#0": 130, "title": 210, "status": 98, "favorite": 64}
    table._column_stretch = {"#0": False, "favorite": False}

    # 638 px of columns in 538: the stretch columns can give 80, the fixed 56.
    narrow = table._fit_widths(538)
    assert sum(narrow.values()) == 538
    # Stretch columns give way first, and nothing drops under its minimum.
    assert narrow["title"] == 210 and narrow["status"] == 98
    assert narrow["#0"] >= 130 and narrow["favorite"] >= 64

    wide = table._fit_widths(838)
    assert sum(wide.values()) == 838
    assert wide["#0"] == 180 and wide["favorite"] == 70
    assert wide["title"] > 280 and wide["status"] > 108


def test_virtual_table_hover_is_quiet_and_row_scoped(monkeypatch):
    colors = ThemeColors()
    monkeypatch.setattr(
        "bookmark_organizer_pro.ui.widget_runtime.get_theme",
        lambda: colors,
    )
    table = object.__new__(treeview.VirtualBookmarkSheet)
    table._sheet = _HoverSheet()
    table._row_to_id = ["one", "two"]
    table._hovered_row = None
    restored = []
    table._apply_row_highlights = lambda redraw=True: restored.append(redraw)

    table._on_table_motion(SimpleNamespace())

    assert table._hovered_row == 1
    assert restored == [False]
    assert table._sheet.highlighted[0][0] == 1
    assert table._sheet.highlighted[0][1]["bg"] == colors.bg_hover


def test_virtual_table_programmatic_selection_is_atomic():
    table = object.__new__(treeview.VirtualBookmarkSheet)
    table._row_to_id = ["1", "2"]
    table._id_to_row = {"1": 0, "2": 1}
    table._selected_ids = ["1"]
    table._suppress_selection_events = False
    table._sheet = _SelectionSheet(table)

    table.selection_set("2", emit=False)

    assert table.selection() == ("2",)
    assert table._sheet.selected == {1}
    assert table._sheet.events == []


def test_dropdown_keyboard_selection_wraps(monkeypatch):
    monkeypatch.setattr(shell_widgets, "get_theme", lambda: ThemeColors())
    menu = object.__new__(shell_widgets.StyledDropdownMenu)
    menu._menu_items = [(_Configurable(), lambda: None), (_Configurable(), lambda: None)]
    menu._selected_index = 0

    assert menu._move_selection(-1) == "break"
    assert menu._selected_index == 1
    assert menu._move_selection(1) == "break"
    assert menu._selected_index == 0


def test_library_rows_surface_time_and_state_without_color_only():
    now = datetime(2026, 7, 12, 12, 0)
    assert _relative_added("2026-07-12T08:00:00", now) == "Today"
    assert _relative_added("2026-07-11T08:00:00", now) == "Yesterday"
    assert _relative_added("2026-07-09T08:00:00", now) == "3 days ago"
    assert _relative_added("not-a-date", now) == "—"
    assert _saved_cell("2026-07-12T08:00:00", now) == "Today\nJul 12"
    assert _saved_cell("2026-06-12T08:00:00", now) == "Jun 12\n2026"

    bookmark = Bookmark(id=1, url="https://example.com", title="Example")
    assert _bookmark_status(bookmark) == "● Unread"
    bookmark.visit_count = 1
    assert _bookmark_status(bookmark) == "● Read"
    bookmark.read_later = True
    assert _bookmark_status(bookmark) == "● Read later"
    bookmark.is_valid = False
    assert _bookmark_status(bookmark) == "● Needs review"


def test_bookmark_table_sorting_uses_typed_values_and_stable_ties():
    values = {
        "10": {"saved": _saved_sort_value("2026-01-02T00:00:00Z")},
        "7": {"saved": _saved_sort_value("2025-12-31T20:00:00-04:00")},
        "2": {"saved": _saved_sort_value("2026-01-01T00:00:00Z")},
        "11": {"saved": _saved_sort_value("not-a-date")},
    }

    assert treeview.sort_table_item_ids(
        values, values, "saved",
    ) == ["2", "7", "10", "11"]
    assert treeview.sort_table_item_ids(
        values, values, "saved", reverse=True,
    ) == ["10", "2", "7", "11"]

    bookmark = Bookmark(id=1, url="https://example.com", title="Example")
    assert _status_sort_value(bookmark) == 2
    bookmark.visit_count = 1
    assert _status_sort_value(bookmark) == 3
    bookmark.read_later = True
    assert _status_sort_value(bookmark) == 1
    bookmark.is_valid = False
    assert _status_sort_value(bookmark) == 0


_TCL_TABLE = """
set rows {}; set selected {}
proc .table {command args} {
    global rows cells selected
    switch -- $command {
        children { return $rows }
        delete { set rows {} }
        insert {
            set options [lrange $args 2 end]
            lappend rows [dict get $options -id]
            set cells([dict get $options -id]) $options
        }
        selection { if {[llength $args]} { set selected [lindex $args 1] }; return $selected }
        cget { return [list title saved] }
    }
}
proc event args {}
"""


def _native_table():
    """The native table talking to a plain Tcl interpreter. Tk is never loaded."""
    interpreter = tkinter.Tcl()
    interpreter.eval(_TCL_TABLE)
    table = object.__new__(treeview.SortableTreeview)
    table.tk, table._w = interpreter.tk, ".table"
    table._base_headers = {"#0": "Site", "title": "Title", "saved": "Saved"}
    table._row_cells, table._favicon_images = {}, {}
    table._semantic_state, table._semantic_message, table._focused_id = "ready", "", ""
    table._updating_sort_headers = False
    table.after_idle = lambda callback: callback()
    return table


def test_native_table_loads_a_page_at_a_time_and_sorts_the_whole_view():
    titles = {index: f"title {index:04d}" for index in range(500)}
    titles[0] = 'braces { and [exec calc] $env(PATH) "quote" \\'
    built = []

    def build_row(position, title):
        built.append(position)
        return {"iid": title[0], "text": "site", "values": (title[1], "today"), "favicon": None}

    table = _native_table()
    table.set_row_source(treeview.TableRowSource(
        ((index, (index, title)) for index, title in titles.items()),
        build_row=build_row,
        sort_value=lambda record, _column: record[1],
        page_size=200,
    ))

    assert (table.loaded_rows(), table.total_rows(), len(built)) == (200, 500, 200)
    assert len(table.get_children()) == 200
    options = table.tk.splitlist(table.tk.eval("set cells(0)"))
    assert table.tk.splitlist(options[options.index("-values") + 1]) == (titles[0], "today")

    # Reaching the end of the loaded rows fetches one more page, not the rest.
    moved = []
    table.follow_scroll(lambda *position: moved.append(position))("0.8", "0.98")
    assert moved == [("0.8", "0.98")]
    assert table.loaded_rows() == 400

    # A sort covers rows that were never loaded, and positions count them all.
    table.sort_by_column("title")
    table.sort_by_column("title")
    assert table.get_children()[0] == "499"
    assert table.semantic_snapshot()["rows"][0]["set_size"] == 500
    assert table.ensure_loaded(0) is True
    assert table.loaded_rows() == 500
    assert table.ensure_loaded("missing") is False


def test_virtual_table_appends_the_next_page_when_a_redraw_reaches_it():
    class Sheet:
        visible_rows = (150, 199)

        def __init__(self):
            self.inserted = []

        def insert_rows(self, rows, *, idx, heights, **options):
            assert options["create_selections"] is False
            self.inserted.append((idx, len(rows), set(heights)))

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    table = object.__new__(treeview.VirtualBookmarkSheet)
    table._columns = ("#0", "title")
    table._headers, table._column_widths, table._tag_styles = {}, {}, {}
    table._row_to_id, table._id_to_row, table._selected_ids = [], {}, []
    table._row_height, table._focused_id = 44, ""
    table._suppress_selection_events = False
    table._sheet = Sheet()
    table.after_idle = lambda callback: callback()
    table.set_row_source(treeview.TableRowSource(
        ((index, index) for index in range(450)),
        build_row=lambda _position, index: {"iid": index, "values": (f"t{index}",)},
        sort_value=lambda index, _column: index,
        page_size=200,
    ))
    assert table.get_children()[-1] == "199"

    table._on_sheet_redrawn()

    assert table._sheet.inserted == [(200, 200, {44})]
    assert table.get_children()[-1] == "399"
    assert table.item("399", "values") == ("t399",)


def test_virtual_and_native_tables_share_inspectable_semantic_contract():
    columns = ("#0", "title", "saved", "favorite")
    headers = {
        "#0": "Site",
        "title": "Title",
        "saved": "Saved",
        "favorite": "Pinned",
    }
    cells = {
        "2": ("example.com", "Example", "Jan 01\n2026", "No"),
        "10": ("python.org", "Python", "Jan 02\n2026", "Yes"),
    }
    expected = treeview.build_table_semantic_snapshot(
        columns=columns,
        header_labels=headers,
        item_ids=("2", "10"),
        cells_by_id=cells,
        selected_ids=("10",),
        sort_column="saved",
        sort_reverse=True,
        state="ready",
        message="2 bookmarks",
    )

    virtual = object.__new__(treeview.VirtualBookmarkSheet)
    virtual._columns = columns
    virtual._headers = headers
    virtual._row_to_id = ["2", "10"]
    virtual._item_text = {item_id: values[0] for item_id, values in cells.items()}
    virtual._item_values = {item_id: values[1:] for item_id, values in cells.items()}
    virtual._selected_ids = ["10"]
    virtual._sort_column = "saved"
    virtual._sort_reverse = True
    virtual._semantic_state = "ready"
    virtual._semantic_message = "2 bookmarks"

    assert virtual.semantic_snapshot() == expected
    virtual.set_semantic_state("loading", "Loading bookmarks")
    assert virtual.semantic_snapshot()["state"] == "loading"
    virtual.set_semantic_state("error", "Search query has errors")
    assert virtual.semantic_snapshot()["state"] == "error"
    virtual.set_semantic_state("ready", "2 bookmarks")
    assert all(header["label"] for header in expected["headers"])
    assert expected["headers"][2]["sort"] == "descending"
    assert expected["rows"][1]["position"] == 2
    assert expected["rows"][1]["set_size"] == 2
    assert expected["rows"][1]["selected"] is True
    assert {action["keys"] for action in expected["actions"]} == {
        "Enter", "Space", "Shift+F10",
    }


def test_bookmark_table_contract_rejects_phantom_rows_and_falls_back_to_column_names():
    with pytest.raises(ValueError, match="duplicate item ID"):
        treeview.build_table_semantic_snapshot(
            columns=("#0", "title"),
            header_labels={"#0": "Site", "title": "Title"},
            item_ids=("1", "1"),
            cells_by_id={"1": ("example.com", "Example")},
            selected_ids=(),
            sort_column=None,
            sort_reverse=False,
            state="ready",
            message="",
        )

    with pytest.raises(ValueError, match="expected 2"):
        treeview.build_table_semantic_snapshot(
            columns=("#0", "title"),
            header_labels={},
            item_ids=("1",),
            cells_by_id={"1": ("example.com",)},
            selected_ids=(),
            sort_column=None,
            sort_reverse=False,
            state="ready",
            message="",
        )

    snapshot = treeview.build_table_semantic_snapshot(
        columns=("#0", "title"),
        header_labels={"#0": ""},
        item_ids=("1",),
        cells_by_id={"1": ("example.com", None)},
        selected_ids=(),
        sort_column=None,
        sort_reverse=False,
        state="ready",
        message="1 bookmark",
        focused_id="1",
    )
    assert [header["label"] for header in snapshot["headers"]] == ["#0", "title"]
    assert snapshot["rows"][0]["focused"] is True
    assert snapshot["rows"][0]["cells"][1]["value"] == ""
    assert snapshot["focused_id"] == "1"
    assert snapshot["row_count"] == 1
    assert snapshot["column_count"] == 2


def test_bookmark_table_row_normalization_removes_none_display_sentinels():
    rows = treeview._normalize_table_rows(
        [{"iid": 7, "text": None, "values": ("Title", None), "tags": ["oddrow"]}],
        ("#0", "title", "saved"),
    )
    assert rows == [{
        "iid": "7",
        "text": "",
        "values": ("Title", ""),
        "tags": ("oddrow",),
        "sort_values": {},
        "favicon": "",
    }]


def test_contextual_inspector_formats_type_time_and_offline_state(tmp_path):
    assert _bookmark_type("https://example.com/reference.pdf") == "PDF"
    assert _bookmark_type("https://example.com/watch.webm") == "Video"
    assert _bookmark_type("https://example.com/article") == "Website"
    assert _format_date("2026-07-14T08:05:00").startswith("Jul 14, 2026")
    assert _format_date("not-a-date") == "not-a-date"

    bookmark = Bookmark(id=2, url="https://example.com", title="Example")
    assert BookmarkDetailPanel._offline_state(bookmark) == "Not captured"
    snapshot = tmp_path / "snapshot.html"
    snapshot.write_bytes(b"x" * 2048)
    bookmark.snapshot_path = str(snapshot)
    assert BookmarkDetailPanel._offline_state(bookmark) == "Available (2 KB)"
    bookmark.snapshot_mime_type = "application/pdf"
    assert BookmarkDetailPanel._offline_state(bookmark) == "Available (PDF, 2 KB)"


def test_contextual_inspector_recommends_one_state_aware_next_action():
    bookmark = Bookmark(
        id=3,
        url="https://example.com",
        title="Example",
        read_later=True,
    )
    assert _next_action(bookmark)[2:] == ("Continue reading", "open")
    bookmark.read_later = False
    assert _next_action(bookmark)[2:] == ("Add a note", "edit")
    bookmark.is_valid = False
    assert _next_action(bookmark)[2:] == ("Review details", "edit")


def test_contextual_inspector_processing_timeline_labels_are_bounded():
    from bookmark_organizer_pro.services.processing_timeline import ProcessingTimelineEvent

    event = ProcessingTimelineEvent(
        event_id="job:1",
        operation="embedding",
        backend="memory/fake",
        state="failure",
        timestamp="2026-07-14T08:05:00+00:00",
        artifact_size=2048,
        artifact_digest="a" * 64,
        error="safe diagnostic",
        retryable=True,
    )

    assert _timeline_operation_label(event.operation) == "Search index"
    assert _timeline_state_label(event.state) == "Failed"
    assert _timeline_time_label(event.timestamp).startswith("Jul 14, 2026")
    assert "2,048 bytes" in _timeline_artifact_label(event)
    assert "aaaaaaaaaaaa" in _timeline_artifact_label(event)


def test_single_selection_opens_contextual_focus_inspector():
    bookmark = Bookmark(id=3, url="https://example.com", title="Example", visit_count=1)

    class Manager:
        def get_bookmark(self, bookmark_id):
            return bookmark if bookmark_id == bookmark.id else None

    class Inspector:
        def __init__(self):
            self.calls = []

        def show_bookmark(self, selected, **context):
            self.calls.append((selected, context))

        def clear(self, _message=None):
            raise AssertionError("single selection should not clear the inspector")

    shell = object.__new__(AppShellMixin)
    shell.bookmark_manager = Manager()
    shell.bookmark_inspector = Inspector()
    shell.selected_bookmarks = [bookmark.id]
    shell.root = SimpleNamespace(winfo_width=lambda: 1540)
    shell._right_rail_user_hidden = False
    visibility = []
    modes = []
    shell._apply_right_rail_visibility = visibility.append
    shell._set_right_rail_mode = modes.append

    shell._update_right_rail_selection()

    selected, context = shell.bookmark_inspector.calls[0]
    assert selected is bookmark
    assert context == {}
    assert visibility == [True]
    assert modes == ["focus"]


def test_favorite_column_release_routes_to_direct_pin_action():
    class Tree:
        @staticmethod
        def column_at_event(_event):
            return "favorite"

        @staticmethod
        def identify_row(_event):
            return "42"

    class Root:
        @staticmethod
        def after_idle(callback):
            callback()

    shell = object.__new__(AppShellMixin)
    shell.tree = Tree()
    shell.root = Root()
    toggled = []
    shell._toggle_pin_from_row = toggled.append

    assert shell._on_library_table_release(SimpleNamespace()) == "break"
    assert toggled == ["42"]


def test_favorite_column_has_keyboard_parity():
    class Tree:
        @staticmethod
        def selection():
            return ("42",)

    shell = object.__new__(AppShellMixin)
    shell.tree = Tree()
    toggled = []
    shell._toggle_pin = lambda: toggled.append("42")

    assert shell._toggle_pin_from_keyboard() == "break"
    assert toggled == ["42"]


def test_detail_panel_lists_similar_bookmarks_and_files_into_a_suggestion(tmp_path, monkeypatch):
    from unittest.mock import patch

    from bookmark_organizer_pro.app_mixins import selection
    from bookmark_organizer_pro.commands import CommandStack
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager
    from bookmark_organizer_pro.services.embeddings import EmbeddingService
    from bookmark_organizer_pro.services.vector_store import VectorStore
    from tests.fake_tk import FakeRoot, shown_text

    class Embedder:
        available = True
        backend = "fake"
        dim = 2
        identity = {
            "schema_version": 1, "id": "fake:pair", "backend": "fake",
            "model": "pair", "revision": "1", "dimension": 2,
        }

        @staticmethod
        def embed(texts):
            return [[text.lower().count("python") + 0.01, text.lower().count("bread") + 0.01] for text in texts]

    class Inline:
        def __init__(self, target, **_kwargs):
            self._target = target

        def start(self):
            self._target()

    manager = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    ids = [
        manager.add_bookmark_clean(f"https://panel-{index}.example/", title=title, category=category).id
        for index, (title, category) in enumerate((
            ("Python python notes", "Programming"), ("Bread bread", "Cooking"),
            ("Python again", "Inbox"), ("Not indexed", "Inbox"),
        ))
    ]
    with patch("bookmark_organizer_pro.services.vector_store._try_import", return_value=None):
        store = VectorStore(
            Embedder(), store_dir=tmp_path / "vectors",
            source_digest_resolver=lambda bookmark_id: EmbeddingService.bookmark_source_digest(
                manager.get_bookmark(bookmark_id)),
        )
    for bookmark_id in ids[:3]:
        text = EmbeddingService.bookmark_source_text(manager.get_bookmark(bookmark_id))
        store.upsert_bookmark(bookmark_id, EmbeddingService.chunk_text(text))
    monkeypatch.setattr(selection.threading, "Thread", Inline)

    class App(selection.SelectionActionsMixin):
        bookmark_manager = manager
        command_stack = CommandStack()
        _similar_vector_store = store

        def _post_to_ui(self, callback):
            callback()

        def _run_undoable(self, command, message):
            self.command_stack.execute(command)

    app = App()
    selected = []
    timeline = SimpleNamespace(list_events=lambda _bookmark: [])
    panel = BookmarkDetailPanel(
        FakeRoot(), timeline_service=timeline, request_similar=app._request_similar,
        on_select_similar=selected.append, on_file_into=app._file_into_category,
    )

    panel.show_bookmark(manager.get_bookmark(ids[2]))
    # Section headings are shown in small capitals.
    assert "SIMILAR BOOKMARKS" in shown_text(panel)
    rows = [row for row in panel.similar_frame.children.values() if row.children]
    lines = [shown_text(row) for row in rows]
    assert lines, shown_text(panel.similar_frame)
    # Two neighbors, best first with its score, then a heading and where to file it.
    assert [line[1] for line in lines[:2]] == ["Python python notes", "Bread bread"]
    assert float(lines[0][0]) > float(lines[1][0])
    assert "Where to file it" in shown_text(panel.similar_frame)
    assert lines[2][-1] == "Programming" and lines[2][0].endswith("%")
    assert "Comparing with the search index on this PC…" not in shown_text(panel.similar_frame)

    neighbor = [child for child in rows[0].children.values() if hasattr(child, "command")][0]
    neighbor.command()
    assert selected == [ids[0]]
    file_here = [child for child in rows[2].children.values() if getattr(child, "text", "") == "File here"][0]
    file_here.command()
    assert manager.get_bookmark(ids[2]).category == "Programming"

    panel.show_bookmark(manager.get_bookmark(ids[3]))
    assert any(f"bop embed {ids[3]}" in line for line in shown_text(panel.similar_frame))
