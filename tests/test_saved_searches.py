"""Saved and recent searches outlive the app, and forget when told to."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from bookmark_organizer_pro.app_mixins.filters import FilterActionsMixin
from bookmark_organizer_pro.app_mixins.saved_searches import SavedSearchActionsMixin
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentRecoveryError
from bookmark_organizer_pro.services.saved_searches import SavedSearch, SavedSearchStore
from bookmark_organizer_pro.ui.foundation import contrast_ratio
from bookmark_organizer_pro.ui.saved_searches import SavedSearchesDialog
from tests.fake_tk import (
    FakeRoot,
    language,
    overflowing_buttons,
    shown_text,
    tab_order,
    text_colors,
    themed,
)

PYTHON = SavedSearch("Python", "tag:python")
UNREAD = SavedSearch("To read", "is:unread")


def _names(store):
    return [search.name for search in store.load().searches]


def test_the_list_survives_a_restart_and_an_older_file_is_upgraded(tmp_path):
    path = tmp_path / "saved_searches.json"
    path.write_text(json.dumps({"Python": "tag:python", "To read": "is:unread"}), encoding="utf-8")
    store = SavedSearchStore(path)
    assert store.load().searches == (PYTHON, UNREAD)

    store.add("Docs", "domain:docs.python.org")
    store.replace("python", new_name="Snakes", query="tag:python is:pinned")
    store.move("Docs", -5)
    with pytest.raises(ValueError, match="already a saved search named Snakes"):
        store.add("SNAKES", "tag:go")
    with pytest.raises(ValueError):
        store.add("Broken", "before:not-a-date")
    position, removed = store.delete("To read")
    assert (position, removed) == (2, UNREAD)

    reopened = SavedSearchStore(path)
    assert _names(reopened) == ["Docs", "Snakes"]
    assert reopened.load().named("snakes").query == "tag:python is:pinned"


def test_recent_searches_are_bounded_and_never_written_while_switched_off(tmp_path):
    store = SavedSearchStore(tmp_path / "saved_searches.json")
    for number in range(30):
        assert store.remember(f"private{number}")
    assert store.remember("private12")
    recent = SavedSearchStore(store.filepath).load().recent
    assert len(recent) == 20
    assert recent[:2] == ("private12", "private29")

    store.set_remember_recent(False)
    assert store.remember("private diagnosis") is False
    store.add("Python", "tag:python")
    # The backup beside the file has to forget as well as the file itself.
    written = b"".join(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())
    assert b"private" not in written
    assert SavedSearchStore(store.filepath).load().remember_recent is False


def test_a_damaged_file_is_reported_and_left_alone_until_the_reader_starts_over(tmp_path):
    path = tmp_path / "saved_searches.json"
    path.write_bytes(b'{"not": closed')
    store = SavedSearchStore(path)
    dialog = SavedSearchesDialog(FakeRoot(), store, run=lambda _query: None)
    assert store.storage_status.recovery_required
    assert "could not be read" in dialog.status.cget("text")
    assert store.remember("tag:python") is False
    with pytest.raises(AtomicDocumentRecoveryError):
        store.add("Python", "tag:python")
    assert path.read_bytes() == b'{"not": closed'

    dialog._start_over()
    kept = list((tmp_path / "recovery").iterdir())
    assert len(kept) == 1 and kept[0].read_bytes() == b'{"not": closed'
    dialog.name_var.set("Python")
    dialog.query_var.set("tag:python")
    dialog._add()
    assert _names(SavedSearchStore(path)) == ["Python"]


def test_the_workspace_edits_runs_and_restores_searches(tmp_path):
    store = SavedSearchStore(tmp_path / "saved_searches.json")
    store.add(PYTHON.name, PYTHON.query)
    ran = []
    dialog = SavedSearchesDialog(FakeRoot(), store, run=ran.append, draft="is:unread")
    assert dialog.query_var.get() == "is:unread"
    assert dialog.tk.focused == str(dialog.name_entry)

    dialog._submit()
    assert dialog.status.cget("text") == "Give the search a name."
    assert dialog.query_var.get() == "is:unread"
    dialog.name_var.set("To read")
    dialog._submit()
    dialog._move(-1)
    assert _names(store) == ["To read", "Python"]
    dialog._delete()
    assert _names(store) == ["Python"]
    dialog._undo_delete()
    assert _names(store) == ["To read", "Python"]

    dialog._run()
    assert ran == ["is:unread"]
    assert not dialog.winfo_exists()


@pytest.mark.parametrize(("theme", "dpi"), [("github_dark", 96), ("github_light", 192)])
def test_the_workspace_reads_in_every_theme_scale_and_language(tmp_path, theme, dpi):
    with themed(theme), language("qps-ploc"):
        dialog = SavedSearchesDialog(
            FakeRoot(dpi=dpi), SavedSearchStore(tmp_path / "saved_searches.json"),
            run=lambda _query: None,
        )
        order = tab_order(dialog)
        assert order[0] is dialog.tree
        assert order[1:3] == [dialog.name_entry, dialog.query_entry]
        assert order[-1] is dialog.close_button
        assert overflowing_buttons(dialog) == []
        for text, ink, surface in text_colors(dialog):
            assert contrast_ratio(ink, surface) >= 4.5, text
        assert [text for text in shown_text(dialog) if "⟦" not in text] == []


class _App(SavedSearchActionsMixin, FilterActionsMixin):
    """The parts of the app the search box talks to."""

    def __init__(self, store):
        self._saved_search_store = store
        self._nl_search_mode = False
        self.search_query = ""
        self.filter_buttons = {}
        self.quick_filter = "pinned"
        self.current_category = "Research"
        self.search_entry = SimpleNamespace(configure=lambda **_options: None)
        self.shown = []

    def _toggle_nl_search(self):
        self._nl_search_mode = not self._nl_search_mode

    def _set_search_silent(self, text):
        self.shown.append(text)

    def _refresh_category_list(self):
        pass

    def _refresh_bookmark_list(self):
        self.shown.append((self.search_query, self.quick_filter, self.current_category))


def test_the_search_box_remembers_finished_searches_and_the_palette_runs_saved_ones(tmp_path):
    store = SavedSearchStore(tmp_path / "saved_searches.json")
    store.add(PYTHON.name, PYTHON.query)
    app = _App(store)
    app.search_query = "is:unread"
    app._remember_search()
    app._toggle_nl_search()
    app.search_query = "what did I save about my health"
    app._remember_search()
    assert store.load().recent == ("is:unread",)

    commands = {name: callback for name, _shortcut, callback in app._saved_search_commands()}
    commands["Search: Python"]()
    assert app.shown == ["tag:python", ("tag:python", None, None)]
    assert app._nl_search_mode is False
