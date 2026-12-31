"""Dialog geometry and keyboard-accessibility contracts."""

from pathlib import Path
from types import SimpleNamespace

from bookmark_organizer_pro.ui.dependencies import DependencyCheckDialog
from bookmark_organizer_pro.ui.reader_view import ReaderViewDialog
from bookmark_organizer_pro.ui.trash import build_trash_rows
from bookmark_organizer_pro.ui.window_geometry import fit_window_geometry
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
from bookmark_organizer_pro.services.reader_suitability import bookmark_suitability


ROOT = Path(__file__).resolve().parents[1]


def test_dialog_geometry_fits_supported_laptop_viewport():
    geometry = fit_window_geometry(640, 760, 1280, 720)
    assert geometry.width == 640
    assert geometry.height <= 672
    assert geometry.x >= 24
    assert geometry.y >= 24
    assert geometry.x + geometry.width <= 1280 - 24
    assert geometry.y + geometry.height <= 720 - 24


def test_controls_wrap_at_their_own_widths_without_one_long_one_isolating_the_rest():
    from bookmark_organizer_pro.ui.workspace_widgets import flow_columns, wrap_lines

    # The reader's note buttons at 125% in the pseudo-locale: Save, Delete,
    # a long Relink and a short Undo, in a 400-pixel panel.
    widths = [150, 210, 330, 60]
    assert wrap_lines(widths, 400, gap=6) == [2, 2]
    # Shared columns, by contrast, give every control a line of its own.
    assert flow_columns(widths, 400, gap=6) == 1
    # A control wider than the room still gets its own line, never none.
    assert wrap_lines([500, 40], 400, gap=6) == [1, 1]
    assert wrap_lines([], 400) == []


def test_trash_rows_keep_deletion_and_archive_as_independent_state():
    rows = build_trash_rows([
        Bookmark(
            id=17,
            url="https://example.com/archived-trash",
            title="Archived trash",
            is_archived=True,
            deleted_at="2026-08-23T10:20:30+00:00",
        ),
        Bookmark(
            id=18,
            url="https://example.com/live",
            title="Live",
        ),
    ])

    assert len(rows) == 1
    assert rows[0].bookmark_id == 17
    assert rows[0].archive_state == "Archived"
    assert rows[0].deleted_at == "Aug 23, 2026 10:20 AM"


def test_trash_purge_ui_is_immediate_and_runs_bundle_work_off_the_ui_thread():
    source = (ROOT / "bookmark_organizer_pro/ui/trash.py").read_text(encoding="utf-8")

    assert "messagebox" not in source
    assert "threading.Thread" in source
    assert "daemon=True" in source
    assert "self.bookmark_manager.purge_trash" in source
    assert "Saving and checking a recovery copy of these bookmarks" in source


def test_mouse_only_labels_use_shared_keyboard_activation():
    shell = (ROOT / "bookmark_organizer_pro/app_mixins/app_shell.py").read_text(
        encoding="utf-8"
    )
    editor = (ROOT / "bookmark_organizer_pro/ui/widget_bookmark_editor.py").read_text(
        encoding="utf-8"
    )
    assert "make_keyboard_activatable(self._nl_toggle_btn" in shell
    assert "make_keyboard_activatable(add_btn, add_ai_tags, accessible_name=" in editor


def test_bookmark_editor_uses_scrollable_body_and_fixed_footer():
    source = (ROOT / "bookmark_organizer_pro/ui/widget_bookmark_editor.py").read_text(
        encoding="utf-8"
    )
    assert "self.content_canvas" in source
    assert 'self.bind("<Prior>"' in source
    assert 'self.bind("<Next>"' in source
    assert "btn_frame = tk.Frame(self" in source


def test_dependency_dialog_is_guidance_only_and_cannot_start_an_installer():
    source = (ROOT / "bookmark_organizer_pro/ui/dependencies.py").read_text(encoding="utf-8")
    manager_source = (ROOT / "bookmark_organizer_pro/utils/dependencies.py").read_text(encoding="utf-8")

    assert "self.dep_manager.repair_guidance()" in source
    assert 'text=_("Close")' in source
    assert "self.footer.pack(fill=tk.X, side=tk.BOTTOM)" in source
    assert source.index("self.footer.pack") < source.index("self.content.pack")
    assert "Install All" not in source
    assert "install_all_missing" not in source
    assert "subprocess.Popen" not in manager_source
    assert "runtime_install_supported" in manager_source


class _Control:
    def __init__(self):
        self.state = "normal"
        self.text = ""
        self.config = {}
        self.focused = False

    def set_state(self, state):
        self.state = state

    def set_text(self, text):
        self.text = text

    def configure(self, **kwargs):
        self.config.update(kwargs)

    def stop(self):
        self.state = "stopped"

    def pack_forget(self):
        self.state = "hidden"

    def focus_set(self):
        self.focused = True

    def delete(self, *_args):
        self.text = ""

    def insert(self, _index, text):
        self.text = text


class _ListControl:
    def __init__(self):
        self.selected = None
        self.focused = False

    def selection_clear(self, *_args):
        self.selected = None

    def selection_set(self, index):
        self.selected = index

    def activate(self, index):
        self.selected = index

    def see(self, index):
        self.selected = index

    def focus_set(self):
        self.focused = True


def test_dependency_dialog_close_is_immediate_and_non_mutating():
    dialog = object.__new__(DependencyCheckDialog)
    dialog.result = True
    destroyed = []
    dialog.destroy = lambda: destroyed.append(True)

    dialog._on_cancel()

    assert destroyed == [True]
    assert dialog.result is False


def test_reader_delete_exposes_focusable_one_step_undo(tmp_path):
    store = ReaderAnnotationStore(tmp_path / "reader-annotations.json")
    highlight = store.add_from_text(
        9,
        "Alpha selected passage omega",
        6,
        22,
        color="blue",
        note="Keep this note",
    )
    dialog = object.__new__(ReaderViewDialog)
    dialog.store = store
    dialog._deleted_highlight = None
    dialog.highlight_ids = [highlight.id]
    dialog._selected_highlight_id = lambda: highlight.id
    dialog.note_text = _Control()
    dialog.status = _Control()
    dialog.undo_delete_button = _Control()
    dialog.highlight_list = _ListControl()
    dialog._load_highlights = lambda: setattr(
        dialog,
        "highlight_ids",
        [item.id for item in store.list_for_bookmark(9)],
    )
    dialog._on_highlight_selected = lambda: None

    dialog._delete_selected_highlight()

    assert store.get(highlight.id) is None
    assert dialog._deleted_highlight.to_dict() == highlight.to_dict()
    assert dialog.undo_delete_button.state == "normal"
    assert dialog.undo_delete_button.focused is True
    assert "Undo" in dialog.status.config["text"]

    assert dialog._undo_deleted_highlight() == "break"
    assert store.get(highlight.id).to_dict() == highlight.to_dict()
    assert dialog._deleted_highlight is None
    assert dialog.undo_delete_button.state == "disabled"
    assert dialog.highlight_list.selected == 0
    assert dialog.highlight_list.focused is True


def test_reader_says_what_it_has_and_extracting_again_can_change_it(tmp_path, monkeypatch):
    from bookmark_organizer_pro import constants
    from bookmark_organizer_pro.services.ingest import IngestResult
    from bookmark_organizer_pro.services.reader_suitability import assess_extraction

    monkeypatch.setattr(constants, "APP_DIR", tmp_path)
    article = "The harbour plan passed after a long public meeting on Tuesday night. " * 20
    text_path = tmp_path / "9.txt"
    text_path.write_text(article, encoding="utf-8")
    bookmark = Bookmark(id=9, url="https://news.example/story", title="Story")
    login = '<main><p>Welcome back.</p><input type="password"></main>'
    assess_result = IngestResult(suitability=assess_extraction("Welcome back.", login))
    assert assess_result.apply_to(bookmark)

    class _Notice(_Control):
        def pack(self, **_kwargs):
            self.state = "shown"

    dialog = object.__new__(ReaderViewDialog)
    dialog.bookmark = bookmark
    dialog.library = SimpleNamespace(
        get_bookmark=lambda _id: bookmark, update_bookmark=lambda item: saved.append(item.id),
    )
    saved = []
    dialog.text_content = ""
    dialog.suitability = bookmark_suitability(bookmark, "")
    dialog.reader_body = None
    dialog.on_progress_changed = None
    dialog._progress = dialog._progress_after = None
    dialog._extracting = False
    dialog.notice = _Notice()
    for name in (
        "notice_title", "notice_detail", "extract_button", "open_original_button",
        "open_snapshot_button", "status", "text", "subtitle_label",
    ):
        setattr(dialog, name, _Control())
    dialog.progress_store = SimpleNamespace(restore=lambda *_a: None, apply_to_bookmark=lambda *_a: None)
    dialog._load_highlights = dialog._update_progress_display = lambda: None
    dialog.after_idle = lambda _callback: None
    dialog.winfo_exists = lambda: True
    dialog.master = SimpleNamespace(after=lambda _delay, callback: callback())
    monkeypatch.setattr(
        "bookmark_organizer_pro.ui.reader_view.threading.Thread",
        lambda target, **_kwargs: SimpleNamespace(start=target),
    )

    dialog._show_notice()
    assert dialog.notice.state == "shown"
    assert "sign-in form" in dialog.notice_detail.config["text"]
    assert dialog.open_snapshot_button.state == "disabled"

    dialog._ingest = lambda _item: IngestResult(
        text=article, extracted_path=str(text_path), success=True, suitability=assess_extraction(article),
    )
    dialog._extract_text()
    assert saved == [9]
    assert dialog.text_content == article
    assert dialog.notice.state == "hidden"
    assert dialog.extract_button.state == "normal"
    assert dialog.status.config["text"] == "Text extracted."

    dialog._ingest = lambda _item: (_ for _ in ()).throw(OSError("offline"))
    dialog._extract_text()
    assert "offline" in dialog.status.config["text"]
    assert dialog.text_content == article


def test_reader_reports_a_highlight_export_that_could_not_be_written(tmp_path, monkeypatch):
    dialog = object.__new__(ReaderViewDialog)
    dialog.bookmark = Bookmark(id=9, url="https://news.example/story", title="Story")
    dialog.store = SimpleNamespace(list_for_bookmark=lambda _id: [])
    dialog.status = _Control()
    blocked = tmp_path / "notes.md"
    blocked.mkdir()
    monkeypatch.setattr(
        "bookmark_organizer_pro.ui.reader_view.filedialog.asksaveasfilename",
        lambda **_kwargs: str(blocked),
    )

    dialog._export_highlights()
    assert dialog.status.config["text"].startswith("Could not export the highlights: ")


def test_reader_undo_is_a_button_not_a_shortcut_key():
    source = (ROOT / "bookmark_organizer_pro/ui/reader_view.py").read_text(encoding="utf-8")
    assert "command=self._undo_deleted_highlight" in source
    assert "<Control-z>" not in source and "<Command-z>" not in source
    assert 'text=_("Undo")' in source
    assert 'state="disabled"' in source


class _GeometryWindow:
    def __init__(self, screen=(1366, 768)):
        self.screen = screen
        self.applied = []

    def winfo_screenwidth(self):
        return self.screen[0]

    def winfo_screenheight(self):
        return self.screen[1]

    def geometry(self, text):
        self.applied.append(text)


def test_main_window_comes_back_on_a_screen_that_is_still_there():
    from bookmark_organizer_pro.launcher import tk_scaling_for_dpi
    from bookmark_organizer_pro.ui.window_geometry import parse_geometry, restore_window_geometry

    assert parse_geometry("1540x980+-1600+40") == (1540, 980, -1600, 40)
    assert parse_geometry("garbage") is None
    # Tk scaling is pixels per point: 96 DPI is 4/3, 150% (144 DPI) is 2.
    assert tk_scaling_for_dpi(144) == 2.0

    laptop = (0, 0, 1366, 728)  # 1366x768 with a 40 px taskbar
    monitors = {"left": (-1920, 0, 0, 1040), "main": laptop}

    def work_area(x, y, width, height):
        middle = (x + width // 2, y + height // 2)
        for left, top, right, bottom in monitors.values():
            if left <= middle[0] < right and top <= middle[1] < bottom:
                return (left, top, right, bottom)
        return None

    window = _GeometryWindow()
    # Too big for the laptop: shrunk to its work area and kept on it.
    placed = restore_window_geometry(window, "1540x980+100+50", 1540, 980, work_area_for=work_area)
    assert (placed.width, placed.height, placed.x, placed.y) == (1366, 728, 0, 0)
    # On the second monitor, which is still plugged in: kept there as saved.
    placed = restore_window_geometry(window, "1200x800-1700+60".replace("-", "+-"), 1540, 980,
                                     work_area_for=work_area)
    assert (placed.x, placed.y, placed.width, placed.height) == (-1700, 60, 1200, 800)
    # That monitor is gone now: back to a centered default that fits the laptop.
    del monitors["left"]
    placed = restore_window_geometry(window, "1200x800+-1700+60", 1540, 980, work_area_for=work_area)
    assert placed.x >= 0 and placed.x + placed.width <= 1366
    assert placed.y >= 0 and placed.y + placed.height <= 768
    assert window.applied[-1] == f"{placed.width}x{placed.height}+{placed.x}+{placed.y}"


class _DpiCall:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


def test_the_app_asks_windows_to_size_each_window_for_its_own_monitor():
    """R-372: Tk never rescales for a monitor at another DPI, so Windows has to."""
    from types import SimpleNamespace

    from bookmark_organizer_pro.desktop_bootstrap import setup_dpi_awareness

    shcore = _DpiCall(0)
    legacy = _DpiCall(1)
    windll = SimpleNamespace(shcore=SimpleNamespace(SetProcessDpiAwareness=shcore),
                             user32=SimpleNamespace(SetProcessDPIAware=legacy))
    assert setup_dpi_awareness(windll) == "system"
    assert shcore.calls == [(1,)]  # PROCESS_SYSTEM_DPI_AWARE, not per-monitor (2)
    assert legacy.calls == []

    # A manifest already chose the mode (E_ACCESSDENIED): leave it alone.
    denied = SimpleNamespace(shcore=SimpleNamespace(SetProcessDpiAwareness=_DpiCall(-2147024891)),
                             user32=SimpleNamespace(SetProcessDPIAware=legacy))
    assert setup_dpi_awareness(denied) == "unchanged"
    assert legacy.calls == []


def test_zoom_sort_and_column_widths_survive_a_restart_at_a_new_display_scale(tmp_path, monkeypatch):
    from bookmark_organizer_pro.app_mixins.zoom import ZoomActionsMixin
    from bookmark_organizer_pro.ui import window_geometry

    settings = tmp_path / "settings.json"
    monkeypatch.setattr(
        "bookmark_organizer_pro.app_mixins.zoom.save_window_layout",
        lambda layout: window_geometry.save_window_layout(layout, settings),
    )

    class FakeTree:
        def __init__(self, scaling):
            self.tk = SimpleNamespace(call=lambda *_args: scaling)
            self.widths = {"#0": 180, "title": 280, "saved": 92}
            self.sort = (None, False)

        def current_column_widths(self):
            return dict(self.widths)

        def column(self, name, width=None):
            self.widths[name] = width

        def sort_state(self):
            return self.sort

        def restore_sort_state(self, column, reverse=False):
            if column not in self.widths:
                raise ValueError(column)
            self.sort = (column, reverse)

    class Shell(ZoomActionsMixin):
        pass

    before = Shell()
    before.root = SimpleNamespace(state=lambda: "normal", geometry=lambda: "1300x700+20+10")
    before.zoom_level = 130
    before.tree = FakeTree(scaling=96 / 72)  # a 100% display
    before.tree.widths["title"] = 400  # dragged wider
    before.tree.sort = ("saved", True)
    assert before._save_window_layout()

    layout = window_geometry.load_window_layout(settings)
    assert layout["geometry"] == "1300x700+20+10" and layout["zoom"] == 130
    after = Shell()
    after.tree = FakeTree(scaling=144 / 72)  # the same library opened on a 150% display
    after._restore_table_layout(layout | {"columns": layout["columns"] | {"gone": 50}})
    assert after.tree.widths["title"] == 600  # same width on the glass
    assert "gone" not in after.tree.widths
    assert after.tree.sort == ("saved", True)
