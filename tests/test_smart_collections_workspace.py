"""Smart collections can be built, counted and shown from the desktop."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bookmark_organizer_pro.app_mixins.smart_collections import SmartCollectionActionsMixin
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.smart_collections import (
    SmartCollectionFilter,
    SmartCollectionManager,
)
from bookmark_organizer_pro.ui import smart_collections as workspace
from bookmark_organizer_pro.ui.foundation import contrast_ratio
from tests.fake_tk import (
    FakeRoot,
    language,
    overflowing_buttons,
    shown_text,
    tab_order,
    text_colors,
    themed,
)
from tests.test_maintenance_flows import LibraryHarness, StandInWidget


def _library():
    return [
        Bookmark(id=1, url="https://docs.python.org/3/", title="Python docs", tags=["python"]),
        Bookmark(id=2, url="https://github.com/python/cpython", title="CPython", tags=["python"]),
        Bookmark(id=3, url="https://example.com/soup", title="Soup", category="Food, Drink"),
    ]


class _InlineThread:
    """Runs the work where it is started, so a test needs no waiting."""

    def __init__(self, target, **_options):
        self.start = target


@pytest.fixture
def open_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace, "threading", SimpleNamespace(Thread=_InlineThread))

    def build(**display):
        manager = SmartCollectionManager(tmp_path / "smart_collections.json")
        seen = SimpleNamespace(applied=[], changes=0)

        def changed():
            seen.changes += 1

        dialog = workspace.SmartCollectionsDialog(
            FakeRoot(**display), manager, get_bookmarks=_library,
            post_to_ui=lambda callback: callback(), apply=seen.applied.append, on_change=changed,
        )
        return dialog, manager, seen

    return build


def test_a_collection_is_counted_saved_edited_restored_and_applied(open_workspace):
    dialog, manager, seen = open_workspace()
    dialog.values["name"].set("Python")
    dialog.values["tags"].set("python, go")
    dialog._count_draft()
    assert dialog.status.cget("text") == "2 bookmarks fit these filters."
    assert manager.list_all() == []

    dialog._submit()
    saved = manager.list_all()[0]
    assert saved.filters.tags == ["python", "go"]
    assert dialog.tree.set(saved.id, "matches") == "2"

    # A comma inside one value survives the trip through the form.
    dialog.values["tags"].set("")
    dialog.values["categories"].set('"Food, Drink"')
    dialog._submit()
    assert manager.get(saved.id).filters.categories == ["Food, Drink"]
    assert dialog.values["categories"].get() == '"Food, Drink"'
    assert dialog.tree.set(saved.id, "matches") == "1"

    dialog._delete()
    assert SmartCollectionManager(manager.filepath).list_all() == []
    dialog._undo_delete()
    assert SmartCollectionManager(manager.filepath).get(saved.id).name == "Python"
    assert seen.changes == 4

    dialog._apply()
    assert [collection.id for collection in seen.applied] == [saved.id]
    assert not dialog.winfo_exists()


@pytest.mark.parametrize(("name", "values", "said", "goes_to"), [
    ("", {"tags": "python"}, "Give the collection a name.", "name"),
    ("All", {}, "Fill in at least one filter", "keywords"),
    ("Site", {"domains": "https://github.com/x"}, "without https:// or a path", "domains"),
    ("New", {"after": "last week"}, "Added after like 2026-01-31", "after"),
    ("Old", {"before": "31/01/2026"}, "Added before like 2026-01-31", "before"),
    ("Never", {"after": "2026-02-01", "before": "2026-01-01"}, "earlier than", "after"),
])
def test_an_unusable_filter_is_explained_and_never_saved(open_workspace, name, values, said, goes_to):
    dialog, manager, seen = open_workspace()
    dialog.values["name"].set(name)
    for field, value in values.items():
        dialog.values[field].set(value)
    dialog._submit()
    assert said in dialog.status.cget("text")
    assert dialog.tk.focused == str(dialog.entries[goes_to])
    assert {field: dialog.values[field].get() for field in values} == values
    assert not manager.filepath.exists()
    assert seen.changes == 0


def test_a_damaged_file_is_reported_and_left_alone_until_the_reader_starts_over(open_workspace, tmp_path):
    path = tmp_path / "smart_collections.json"
    path.write_bytes(b"[{damaged")
    dialog, manager, _seen = open_workspace()
    assert "could not be read" in dialog.status.cget("text")
    dialog.values["name"].set("Python")
    dialog.values["tags"].set("python")
    dialog._create()
    assert "could not be saved" in dialog.status.cget("text")
    assert path.read_bytes() == b"[{damaged"

    dialog._start_over()
    kept = list((tmp_path / "recovery").iterdir())
    assert kept and all(copy.read_bytes() == b"[{damaged" for copy in kept)
    dialog.values["name"].set("Python")
    dialog.values["tags"].set("python")
    dialog._create()
    assert [item.name for item in SmartCollectionManager(path).list_all()] == ["Python"]


@pytest.mark.parametrize(("theme", "dpi"), [("github_dark", 96), ("github_light", 192)])
@pytest.mark.parametrize("filled", [False, True])
def test_the_workspace_reads_in_every_theme_scale_and_language(open_workspace, tmp_path, theme, dpi, filled):
    if filled:
        SmartCollectionManager(tmp_path / "smart_collections.json").create(
            "Python", SmartCollectionFilter(tags=["python"], reader_state="unread"),
        )
    with themed(theme), language("qps-ploc"):
        dialog, _manager, _seen = open_workspace(dpi=dpi)
        order = tab_order(dialog)
        assert order[0] is dialog.tree
        assert order[1:9] == list(dialog.entries.values())
        assert order[9] is dialog.reading_combo
        assert order[-1] is dialog.close_button
        assert dialog.tk.focused == str(dialog.tree if filled else dialog.entries["name"])
        assert overflowing_buttons(dialog) == []
        for text, ink, surface in text_colors(dialog):
            assert contrast_ratio(ink, surface) >= 4.5, text
        assert [text for text in shown_text(dialog) if "⟦" not in text] == []
        if filled:
            # Saving what is on screen must not read the translated label as a state.
            assert dialog._read_filters().reader_state == "unread"


class _App(SmartCollectionActionsMixin, LibraryHarness):
    def __init__(self, bookmarks, manager):
        super().__init__(bookmarks)
        self._smart_collection_manager = manager
        self.filter_buttons = {}
        self.search_entry = self.collection_filter_btn = StandInWidget()
        self.collection_filter_btn.set_text = lambda text: setattr(self, "scope", text)

    def _set_search_silent(self, text):
        self.search_query = text

    def _refresh_category_list(self):
        pass

    def shown(self):
        return sorted(int(row["iid"]) for row in self.tree.rows)


def test_an_applied_collection_filters_the_table_until_something_else_does(tmp_path):
    manager = SmartCollectionManager(tmp_path / "smart_collections.json")
    python = manager.create("Python", SmartCollectionFilter(tags=["python"]))
    app = _App(_library(), manager)
    app.quick_filter = "pinned"
    app._apply_smart_collection(python)
    assert app.shown() == [1, 2]
    assert app.scope == "Python"
    assert app.library_context_label.text == "Showing 2 bookmarks in this smart collection."

    # Another program edits it, then the workspace reports a change.
    SmartCollectionManager(manager.filepath).update(
        python.id, filters=SmartCollectionFilter(domains=["github.com"]),
    )
    app._smart_collections_changed()
    assert app.shown() == [2]
    manager.delete(python.id)
    app._smart_collections_changed()
    assert app.shown() == [1, 2, 3]

    app._apply_smart_collection(python)
    app._show_only()
    assert app.smart_collection is None and app.shown() == [1, 2, 3]
