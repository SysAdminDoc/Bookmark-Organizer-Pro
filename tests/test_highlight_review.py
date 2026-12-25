"""Highlights that are due can be reviewed, and paced, from the desktop."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from bookmark_organizer_pro.app_mixins import highlights
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
from bookmark_organizer_pro.ui.foundation import contrast_ratio
from bookmark_organizer_pro.ui.highlight_review import PACES, SOURCE_WEIGHTS, HighlightReviewDialog
from tests.fake_tk import (
    FakeRoot,
    language,
    overflowing_buttons,
    shown_text,
    tab_order,
    text_colors,
    themed,
)

TEXT = "Recall fades unless something brings the passage back in time."
LIBRARY = [
    Bookmark(id=1, url="https://example.com/memory", title="On memory"),
    Bookmark(id=2, url="https://example.com/notes", title="On notes"),
]


@pytest.fixture
def path(tmp_path):
    """Two highlights on one bookmark, one on another, and one that is in Trash."""
    path = tmp_path / "reader_annotations.json"
    store = ReaderAnnotationStore(path)
    for bookmark_id, start in ((1, 0), (1, 13), (2, 0), (99, 0)):
        store.add_from_text(bookmark_id, TEXT, start, start + 12)
    return path


def _open(path, **display):
    changes = []
    dialog = HighlightReviewDialog(
        FakeRoot(**display), get_bookmarks=lambda: LIBRARY,
        open_reader=lambda _highlight: None, show_bookmark=lambda _bookmark_id: None,
        on_change=lambda: changes.append(1), open_store=lambda: ReaderAnnotationStore(path),
    )
    return dialog, changes


def test_an_answer_moves_the_schedule_on_and_can_be_undone(path):
    dialog, changes = _open(path)
    first = dialog.current
    assert dialog.progress.cget("text") == "3 highlights to review"
    dialog._skip()
    assert dialog.current.id != first.id
    dialog._queue.insert(0, dialog._queue.pop())

    # Reader View saves a highlight in between. The answer must not undo that.
    added = ReaderAnnotationStore(path).add_from_text(2, TEXT, 30, 40)
    dialog.grade_buttons[-1].command()
    assert dialog.status.cget("text") == "Saved. That one comes back in about 28 days."
    assert changes and dialog.current.id != first.id

    saved = ReaderAnnotationStore(path)
    assert saved.get(added.id) is not None
    assert saved.get(first.id).sr_repetitions == 1
    due = saved.due_for_review(bookmark_ids=[1, 2])
    assert first.id not in [item.id for item in due]
    later = saved.due_for_review(datetime.now() + timedelta(days=29), bookmark_ids=[1])
    assert first.id in [item.id for item in later]

    dialog._undo()
    assert dialog.current.id == first.id
    restored = ReaderAnnotationStore(path).get(first.id)
    assert (restored.sr_last_seen, restored.sr_next_review) == ("", "")

    for _count in range(3):
        dialog._answer(1)
    assert dialog.current is None
    assert dialog.grade_buttons[0].state == "disabled"
    assert dialog.focus_get() is dialog.close_button


def test_pace_is_set_for_one_highlight_and_weight_for_its_whole_bookmark(path):
    dialog, _changes = _open(path)
    first = dialog.current
    dialog.pace_var.set(PACES[0][1])
    dialog._set_pace()
    dialog.weight_var.set(SOURCE_WEIGHTS[2][1])
    dialog._set_weight()

    store = ReaderAnnotationStore(path)
    paced = store.get(first.id)
    assert (paced.sr_half_life, paced.sr_weight, paced.sr_interval) == (7.0, 2.0, 14)
    seen = datetime.fromisoformat(paced.sr_last_seen)
    assert paced.sr_next_review == (seen + timedelta(days=14)).date().isoformat()
    weights = {item.bookmark_id: set() for item in store.list_all()}
    store.add_from_text(1, TEXT, 30, 40)
    for item in store.list_all():
        weights[item.bookmark_id].add(item.sr_weight)
    assert weights == {1: {2.0}, 2: {1.0}, 99: {1.0}}


@pytest.mark.parametrize(("theme", "dpi"), [("github_dark", 96), ("github_light", 192)])
def test_the_workspace_reads_in_every_theme_scale_and_language(path, theme, dpi):
    with themed(theme), language("qps-ploc"):
        dialog, _changes = _open(path, dpi=dpi)
        order = tab_order(dialog)
        assert order[0] is dialog.quote
        assert order[1:5] == dialog.grade_buttons
        assert order[5:7] == [dialog.pace_combo, dialog.weight_combo]
        assert order[-1] is dialog.close_button
        assert overflowing_buttons(dialog) == []
        for text, ink, surface in text_colors(dialog):
            assert contrast_ratio(ink, surface) >= 4.5, text
        untranslated = [text for text in shown_text(dialog) if "⟦" not in text]
        assert untranslated == ["On memory"]


def test_the_sidebar_counts_due_highlights_and_leaves_trash_out(path, monkeypatch):
    class _InlineThread:
        def __init__(self, target, **_options):
            self.start = target

    monkeypatch.setattr(highlights, "threading", SimpleNamespace(Thread=_InlineThread))
    monkeypatch.setattr(highlights, "ReaderAnnotationStore", lambda: ReaderAnnotationStore(path))

    app = highlights.HighlightActionsMixin()
    shown = []
    app.bookmark_manager = SimpleNamespace(get_all_bookmarks=lambda: LIBRARY)
    app._post_to_ui = lambda callback: callback()
    app._highlights_due_label = SimpleNamespace(configure=lambda text: shown.append(text))
    app._refresh_highlights_due()
    assert shown == ["3"]
