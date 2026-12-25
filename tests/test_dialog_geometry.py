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
    assert "Creating and verifying a full recovery bundle" in source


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
        "open_snapshot_button", "status", "text",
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


def test_reader_undo_keyboard_contract_is_bound_to_session_action():
    source = (ROOT / "bookmark_organizer_pro/ui/reader_view.py").read_text(encoding="utf-8")
    assert 'self.bind("<Control-z>", self._undo_deleted_highlight)' in source
    assert 'self.bind("<Command-z>", self._undo_deleted_highlight)' in source
    assert 'text=_("Undo")' in source
    assert 'state="disabled"' in source
