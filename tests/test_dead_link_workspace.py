"""The dead-link workspace remembers decisions and acts on the real library."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from bookmark_organizer_pro.commands import CommandStack
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.dead_link_scanner import (
    STATE_ATTENTION,
    STATE_DISMISSED,
    STATE_GOOD,
    STATE_WAITING,
    DeadLinkScanner,
)
from bookmark_organizer_pro.ui.dead_links import DeadLinksDialog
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

GONE = "https://gone.example/page"
DOWN = "https://down.example/page"
MOVED = "https://old.example/page"


def _library(tmp_path):
    manager = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    ids = {
        url: manager.add_bookmark(Bookmark(id=None, url=url, title=url.split("/")[2])).id
        for url in (GONE, DOWN, MOVED)
    }
    return manager, ids


def _scanner(tmp_path, manager, answers):
    scanner = DeadLinkScanner(
        get_bookmarks=manager.get_all_bookmarks,
        results_file=tmp_path / "dead_links.json", sleep=lambda _seconds: None,
    )

    def check(bookmark):
        bookmark.custom_data.pop("redirect_url", None)
        status = answers.get(bookmark.url, 200)
        if isinstance(status, str):
            bookmark.custom_data["redirect_url"] = status
            status = 200
        return 200 <= status < 400, status

    scanner.checker._check_url = check
    return scanner


def test_an_older_results_file_keeps_its_records_and_new_decisions_stick(tmp_path):
    manager, ids = _library(tmp_path)
    checked = datetime.now() - timedelta(days=2)
    (tmp_path / "dead_links.json").write_text(json.dumps([{
        "bookmark_id": ids[GONE], "url": GONE, "status": 404, "error": "HTTP 404",
        "redirect_to": "", "detected_at": checked.isoformat(),
    }]), encoding="utf-8")
    answers = {GONE: 404, DOWN: 0, MOVED: "https://new.example/page"}
    _scanner(tmp_path, manager, answers).scan_now()

    # Read back by a second scanner, the way the next start of the app would.
    reopened = _scanner(tmp_path, manager, answers)
    records = {record.url: record for record in reopened.list_dead_links(include_hidden=True)}
    assert [entry["status"] for entry in records[GONE].history] == [404, 404]
    assert records[MOVED].replacement_url == "https://new.example/page"
    # No answer once is not a dead link until its retry time comes.
    assert records[DOWN].state() == STATE_WAITING
    assert records[DOWN].state(datetime.now() + timedelta(hours=2)) == STATE_ATTENTION
    assert {record.url for record in reopened.list_dead_links()} == {GONE, MOVED}

    reopened.mark_good([ids[GONE]])
    reopened.dismiss([ids[MOVED]], days=30)
    reopened.scan_now()
    states = {record.url: record.state() for record in reopened.list_dead_links(include_hidden=True)}
    assert states[GONE] == STATE_GOOD
    assert states[MOVED] == STATE_DISMISSED
    assert manager.get_bookmark(ids[GONE]).is_valid is True
    assert reopened.list_dead_links() == []


def _open(tmp_path, manager, scanner, *, review=lambda *_args: None, **display):
    return DeadLinksDialog(
        FakeRoot(**display), manager, scanner=scanner, command_stack=CommandStack(),
        review=review, create_safepoint=lambda _label: "safepoint",
        post_to_ui=lambda callback: callback(), on_change=lambda: None,
        open_url=lambda _url: True,
    )


def test_changes_are_previewed_in_batches_and_can_be_undone(tmp_path):
    manager, ids = _library(tmp_path)
    scanner = _scanner(tmp_path, manager, {GONE: 404, DOWN: 410, MOVED: 404})
    scanner.scan_now()
    previews = []
    dialog = _open(tmp_path, manager, scanner, review=lambda *args: previews.append(args))
    assert len(dialog.tree.get_children()) == 3

    # One bookmark changes straight away and Undo brings it back.
    dialog.tree.selection_set([str(ids[GONE])])
    dialog._selection_changed()
    dialog.url_var.set("not a url")
    dialog._save_url()
    dialog.url_var.set(DOWN)
    dialog._save_url()
    assert manager.get_bookmark(ids[GONE]).url == GONE
    dialog.url_var.set("https://found.example/page")
    dialog._save_url()
    assert manager.get_bookmark(ids[GONE]).url == "https://found.example/page"
    assert str(ids[GONE]) not in dialog.tree.get_children()
    dialog._undo()
    assert manager.get_bookmark(ids[GONE]).url == GONE

    # Several are listed first, and nothing moves until the review applies.
    chosen = [ids[DOWN], ids[MOVED]]
    dialog.tree.selection_set([str(bookmark_id) for bookmark_id in chosen])
    dialog._selection_changed()
    dialog._move_to_trash()
    assert manager.get_trash() == []
    _title, _intro, groups, on_apply = previews[0]
    on_apply([group.key for group in groups])
    assert {bookmark.id for bookmark in manager.get_trash()} == set(chosen)
    dialog._undo()
    assert manager.get_trash() == []


@pytest.mark.parametrize("theme", ["github_dark", "github_light"])
@pytest.mark.parametrize("dpi", [96.0, 192.0])
def test_the_workspace_reads_in_every_theme_scale_and_language(tmp_path, theme, dpi):
    manager, _ids = _library(tmp_path)
    scanner = _scanner(tmp_path, manager, {GONE: 404, MOVED: "https://new.example/page"})
    scanner.scan_now()
    with themed(theme), language("qps-ploc"):
        dialog = _open(tmp_path, manager, scanner, dpi=dpi)
        order = tab_order(dialog)
        assert order[:2] == [dialog.view_combo, dialog.tree]
        assert order[-1] is dialog.close_button
        assert {dialog.url_entry, dialog.retry_button, dialog.trash_button} <= set(order)
        assert dialog.tk.focused == str(dialog.tree)
        assert overflowing_buttons(dialog) == []
        for text, ink, surface in text_colors(dialog):
            assert contrast_ratio(ink, surface) >= 4.5, text
        # Addresses and check times are data. Everything else is translated.
        untranslated = [text for text in shown_text(dialog) if "⟦" not in text]
        assert untranslated == []
