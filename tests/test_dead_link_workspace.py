"""The dead-link workspace remembers decisions and acts on the real library."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import pytest

from bookmark_organizer_pro.commands import CommandStack
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.link_checker import (
    CHALLENGE_KEY,
    STATUS_EXCLUDED,
    STATUS_PRIVATE,
    LinkChecker,
)
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.dead_link_scanner import (
    STATE_ATTENTION,
    STATE_DISMISSED,
    STATE_GOOD,
    STATE_SIGN_IN,
    STATE_WAITING,
    DeadLinkScanner,
    apply_check_verdict,
    excluded_link_domains,
    save_excluded_link_domains,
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


def _failed_before(tmp_path, ids, statuses, days=2):
    """A results file holding one failed check of each address, days ago."""
    checked = (datetime.now() - timedelta(days=days)).isoformat()
    (tmp_path / "dead_links.json").write_text(json.dumps([
        {"bookmark_id": ids[url], "url": url, "status": status, "error": f"HTTP {status}",
         "redirect_to": "", "detected_at": checked}
        for url, status in statuses.items()
    ]), encoding="utf-8")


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
    answers = {GONE: 404, DOWN: 410, MOVED: 404}
    # A second failure a day or more after the first is what puts a link in the list.
    _failed_before(tmp_path, ids, answers)
    scanner = _scanner(tmp_path, manager, answers)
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


def test_an_offline_scan_stops_after_ten_silent_sites_and_changes_nothing(tmp_path):
    bookmarks = [Bookmark(id=i, url=f"https://site{i}.example/page", title=str(i)) for i in range(60)]
    calls = []
    scanner = DeadLinkScanner(
        get_bookmarks=lambda: bookmarks, results_file=tmp_path / "dead_links.json",
        max_workers=2, sleep=lambda _seconds: None,
    )

    def refused(bookmark):
        # Every connection refused, the way an unplugged PC answers.
        calls.append(bookmark.url)
        time.sleep(0.05)
        return False, 0

    scanner.checker._check_url = refused

    assert scanner.scan_now() == []

    assert scanner.progress.offline is True
    assert 10 <= len(calls) <= 20
    assert all(b.is_valid and not b.last_checked for b in bookmarks)
    assert scanner.list_dead_links(include_hidden=True) == []


def test_only_a_second_failure_twelve_hours_on_marks_a_link_broken(tmp_path):
    start = datetime(2026, 12, 1, 9, 0)
    gone = Bookmark(id=1, url="https://gone.example/page", title="Gone")
    for hours in (0, 6):
        apply_check_verdict(gone, False, 404, now=start + timedelta(hours=hours))
        assert gone.is_valid is True
    apply_check_verdict(gone, False, 404, now=start + timedelta(hours=12))
    assert gone.is_valid is False

    # Sign-in pages and bot checks are never broken, however often they come back.
    walled = Bookmark(id=2, url="https://intranet.example/wiki", title="Wiki")
    challenged = Bookmark(id=3, url="https://shop.example/item", title="Shop")
    challenged.custom_data[CHALLENGE_KEY] = True
    for day in range(3):
        apply_check_verdict(walled, False, 403, now=start + timedelta(days=day))
        apply_check_verdict(challenged, False, 503, now=start + timedelta(days=day))
    assert walled.is_valid and challenged.is_valid
    assert "rate_limited_at" not in challenged.custom_data

    # The list holds a first failure back until the second check is due.
    manager, ids = _library(tmp_path)
    scanner = _scanner(tmp_path, manager, {GONE: 404, DOWN: 401})
    scanner.scan_now()
    states = {record.url: record.state() for record in scanner.list_dead_links(include_hidden=True)}
    assert states == {GONE: STATE_WAITING, DOWN: STATE_SIGN_IN}
    assert manager.get_bookmark(ids[GONE]).is_valid is True


class _Reply:
    def __init__(self, status, location="", page=""):
        self.status_code = status
        self.headers = {"Location": location} if location else {}
        self.body = page.encode("utf-8")
        if page:
            self.headers["Content-Type"] = "text/html; charset=utf-8"

    def iter_content(self, chunk_size=1):
        yield self.body

    def close(self):
        pass


def test_only_a_chain_of_permanent_redirects_offers_a_new_address(tmp_path, monkeypatch):
    from bookmark_organizer_pro.services.egress import public_egress
    from bookmark_organizer_pro.url_utils import URLUtilities

    inbox, old = "https://app.example/inbox", "https://old.example/page"
    replies = {
        inbox: _Reply(302, "/login"),
        "https://app.example/login": _Reply(200),
        old: _Reply(301, "https://mid.example/page"),
        "https://mid.example/page": _Reply(308, "/final"),
        "https://mid.example/final": _Reply(200),
    }
    monkeypatch.setattr(URLUtilities, "check_safe_url", lambda _url: (True, "allowed"))
    monkeypatch.setattr(public_egress, "head", lambda url, **_kwargs: replies[url])
    bookmarks = [Bookmark(id=1, url=inbox, title="Inbox"), Bookmark(id=2, url=old, title="Old")]
    # An older scan offered the sign-in page as the inbox's new address.
    (tmp_path / "dead_links.json").write_text(json.dumps([{
        "bookmark_id": 1, "url": inbox, "status": 200, "error": "redirect",
        "redirect_to": "https://app.example/login", "detected_at": "2026-11-01T09:00:00",
    }]), encoding="utf-8")
    scanner = DeadLinkScanner(
        get_bookmarks=lambda: bookmarks, results_file=tmp_path / "dead_links.json",
        sleep=lambda _seconds: None,
    )
    scanner.checker._rate_limit = lambda _url: None

    listed = scanner.scan_now()

    assert [record.url for record in listed] == [old]
    records = {record.url: record for record in scanner.list_dead_links(include_hidden=True)}
    assert records[old].replacement_url == "https://mid.example/final"
    assert records[old].redirect_hops == [
        {"status": 301, "url": "https://mid.example/page"},
        {"status": 308, "url": "https://mid.example/final"},
    ]
    assert records[inbox].replacement_url == ""
    assert records[inbox].redirect_hops == [{"status": 302, "url": "https://app.example/login"}]
    assert records[inbox].state() != STATE_ATTENTION
    assert "redirect_url" not in bookmarks[0].custom_data


TOMATOES = ("Tomatoes grown in pots need more water than tomatoes in the ground, because "
            "the soil volume is small and dries out quickly in full sun.")
HARBOUR = ("<html><head><title>Council approves the harbour plan</title></head><body><p>The "
           "council voted on Tuesday to approve the harbour redevelopment, ending a two year "
           "consultation. Work begins in spring.</p></body></html>")


def test_a_page_that_answers_but_is_not_the_saved_one_is_listed_as_changed(tmp_path, monkeypatch):
    from bookmark_organizer_pro.services import embeddings
    from bookmark_organizer_pro.services.egress import public_egress
    from bookmark_organizer_pro.url_utils import URLUtilities

    product, story = "https://shop.example/products/42", "https://news.example/story"
    swapped, kept = "https://garden.example/tomatoes", "https://garden.example/pots"
    replies = {
        product: _Reply(301, "https://shop.example/"),
        "https://shop.example/": _Reply(200),
        story: _Reply(200, page="<html><head><title>Page not found</title></head>"
                                "<body><p>Try the search box.</p></body></html>"),
        swapped: _Reply(200, page=HARBOUR),
        kept: _Reply(200, page="<html><head><title>Container tomatoes</title></head><body><p>"
                               "Potted tomato plants dry out faster, so water daily.</p></body></html>"),
    }
    monkeypatch.setattr(URLUtilities, "check_safe_url", lambda _url: (True, "allowed"))
    monkeypatch.setattr(public_egress, "head", lambda url, **_kwargs: replies[url])
    monkeypatch.setattr(public_egress, "get", lambda url, **_kwargs: replies[url])
    # The local model's answer for each page, so no model has to be on this PC.
    monkeypatch.setattr(embeddings, "local_similarity",
                        lambda _saved, live, _model="": 0.31 if "harbour" in live else 0.88)
    manager, _ids = _library(tmp_path)
    ids = {
        url: manager.add_bookmark(Bookmark(id=None, url=url, title=title, description=TOMATOES)).id
        for url, title in ((product, "Blue kettle"), (story, "Election night"),
                           (swapped, "Growing tomatoes in containers"),
                           (kept, "Growing tomatoes in containers"))
    }
    scanner = DeadLinkScanner(
        get_bookmarks=lambda: [manager.get_bookmark(ids[url]) for url in ids],
        results_file=tmp_path / "dead_links.json", sleep=lambda _seconds: None,
    )
    scanner.checker._rate_limit = lambda _url: None

    listed = {record.url: record for record in scanner.scan_now()}

    assert {url: record.change_reason for url, record in listed.items()} == {
        product: "site_root", story: "error_page", swapped: "drifted",
    }
    assert scanner.progress.changed == 3 and scanner.progress.broken == 0
    assert listed[product].replacement_url == ""
    for url in ids:
        bookmark = manager.get_bookmark(ids[url])
        assert bookmark is not None and bookmark.is_valid is True and bookmark.http_status == 200
    stored = {record.url: record for record in scanner.list_dead_links(include_hidden=True)}
    assert {stored[url].last_verdict for url in listed} == {"changed"}
    assert all(stored[url].state() == STATE_ATTENTION for url in listed)

    dialog = _open(tmp_path, manager, scanner)
    dialog.tree.selection_set([str(ids[swapped])])
    dialog._selection_changed()
    assert "no longer matches the title and text you saved" in dialog.details.cget("text")
    assert "Changed" in dialog.details.cget("text")


def test_without_a_local_model_a_page_is_compared_by_the_words_it_shares(monkeypatch):
    from bookmark_organizer_pro import link_checker
    from bookmark_organizer_pro.services import embeddings

    monkeypatch.setattr(embeddings, "local_similarity", lambda *_args, **_kwargs: None)
    saved = Bookmark(id=1, url="https://garden.example/t", title="Growing tomatoes in containers",
                     description=TOMATOES)

    assert link_checker._drifted(saved, "Council approves the harbour plan",
                                 "The council voted to approve the harbour redevelopment.")
    assert not link_checker._drifted(saved, "Tomatoes in pots",
                                     "Soil in small pots dries out in full sun, so tomatoes "
                                     "grown there need more water.")
    # With only a title saved there is nothing to compare, so nothing is flagged.
    assert not link_checker._drifted(Bookmark(id=2, url="https://a.example/", title="Tomatoes"),
                                     "Council", "The council voted.")


def test_private_and_excluded_sites_are_skipped_with_a_reason(tmp_path):
    wiki = Bookmark(id=1, url="http://wiki/start", title="Wiki")
    assert LinkChecker()._check_url(wiki) == (False, STATUS_PRIVATE)

    manager, ids = _library(tmp_path)
    previous = excluded_link_domains()
    save_excluded_link_domains(["https://Down.Example/", "old.example"])
    try:
        scanner = _scanner(tmp_path, manager, {GONE: 404})
        checked = []
        check = scanner.checker._check_url
        scanner.checker._check_url = lambda bookmark: checked.append(bookmark.url) or check(bookmark)
        scanner.scan_now()
    finally:
        save_excluded_link_domains(previous)

    assert checked == [GONE]
    assert sorted(scanner.progress.skipped) == sorted(
        (ids[url], url, STATUS_EXCLUDED) for url in (DOWN, MOVED)
    )
    assert manager.get_bookmark(ids[DOWN]).last_checked in ("", None)


def test_the_link_check_schedule_is_off_until_set_and_its_verdicts_survive_a_restart(
        tmp_path, monkeypatch):
    import threading

    from bookmark_organizer_pro.app_mixins.lifecycle import LifecycleActionsMixin
    from bookmark_organizer_pro.services import dead_link_scanner
    from bookmark_organizer_pro.services.dead_link_scanner import (
        LINK_FAILED_SINCE_KEY,
        link_check_schedule_hours,
    )

    manager, ids = _library(tmp_path)
    gone = manager.get_bookmark(ids[GONE])
    gone.custom_data[LINK_FAILED_SINCE_KEY] = (datetime.now() - timedelta(hours=13)).isoformat()
    manager.save_bookmarks()
    contacted = []

    def check(_checker, bookmark):
        contacted.append(bookmark.url)
        return (False, 404) if bookmark.url == GONE else (True, 200)

    monkeypatch.setattr(LinkChecker, "_check_url", check)
    monkeypatch.setattr(dead_link_scanner, "FIRST_SCHEDULED_SCAN_DELAY", 0)
    saved = threading.Event()

    class App(LifecycleActionsMixin):
        def __init__(self):
            self.bookmark_manager = manager
            self.statuses = []

        def _post_to_ui(self, callback):
            callback()
            saved.set()

        def _refresh_all(self):
            pass

        def _set_status(self, message):
            self.statuses.append(message)

        def _show_toast(self, message, style="info"):
            self.statuses.append(message)

    app = App()
    assert link_check_schedule_hours() == 0
    app._start_dead_link_scheduler()
    assert getattr(app, "_dead_link_scanner", None) is None
    try:
        assert app._set_link_check_schedule(6)
        assert link_check_schedule_hours() == 6
        assert saved.wait(30), "the scheduled pass never finished"
    finally:
        assert app._set_link_check_schedule(0)
    assert app._dead_link_scanner is None
    assert sorted(contacted) == sorted((GONE, DOWN, MOVED))
    assert app.statuses[-1] == "Scheduled link check done: 1 broken link"

    reopened = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    assert reopened.get_bookmark(ids[GONE]).is_valid is False
    assert reopened.get_bookmark(ids[DOWN]).last_checked


class _Inline:
    """Runs a worker thread's target at once, so a test can read its outcome."""

    def __init__(self, target, **_kwargs):
        self._target = target

    def start(self):
        self._target()


def test_archived_text_is_read_only_on_request_and_kept_labeled_as_wayback(tmp_path, monkeypatch):
    from bookmark_organizer_pro.services.ingest import TEXT_SOURCE_KEY, ContentIngestor
    from bookmark_organizer_pro.services.job_ledger import JobLedger
    from bookmark_organizer_pro.services.reader_annotations import read_extracted_text
    from bookmark_organizer_pro.ui import dead_links
    from bookmark_organizer_pro.ui.reader_view import reader_subtitle

    manager, ids = _library(tmp_path)
    answers = {GONE: 404}
    _failed_before(tmp_path, ids, answers)
    scanner = _scanner(tmp_path, manager, answers)
    scanner.scan_now()
    snapshot = "http://web.archive.org/web/20200102030405/https://gone.example/page"
    page = (
        "<html><head><title>Gone</title></head><body><article><p>"
        + "The archived words are still readable here. " * 80
        + "</p></article></body></html>"
    )
    asked = []

    def read(bookmark):
        # Stand-ins for archive.org: the lookup and the page fetch.
        return ContentIngestor(templates=[], job_ledger=JobLedger(tmp_path / "jobs.json")).ingest_archived_copy(
            bookmark,
            find_snapshot=lambda url: asked.append(("lookup", url)) or snapshot,
            fetch=lambda url: asked.append(("fetch", url)) or page,
        )

    monkeypatch.setattr(dead_links.threading, "Thread", _Inline)
    dialog = DeadLinksDialog(
        FakeRoot(), manager, scanner=scanner, command_stack=CommandStack(),
        review=lambda *_args: None, create_safepoint=lambda _label: "safepoint",
        post_to_ui=lambda callback: callback(), on_change=lambda: None,
        open_url=lambda _url: True, read_archive=read,
    )
    dialog.tree.selection_set([str(ids[GONE])])
    dialog._selection_changed()
    assert asked == []

    dialog._read_archived_text()

    # The toolbar-free copy is read, and the live page is never fetched.
    assert asked == [
        ("lookup", GONE),
        ("fetch", "https://web.archive.org/web/20200102030405id_/https://gone.example/page"),
    ]
    assert "Wayback Machine" in dialog.status.cget("text")
    reopened = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    stored = reopened.get_bookmark(ids[GONE])
    assert stored.custom_data[TEXT_SOURCE_KEY] == {
        "kind": "wayback", "url": snapshot, "captured": "20200102030405",
    }
    assert "archived words are still readable" in read_extracted_text(stored)
    assert "Wayback Machine" in reader_subtitle(stored)


def test_the_row_menu_submits_a_page_to_the_wayback_machine_and_reports_back(tmp_path, monkeypatch):
    from bookmark_organizer_pro.app_mixins import selection
    from bookmark_organizer_pro.managers import bookmarks as bookmarks_module

    from bookmark_organizer_pro.utils.metadata import WaybackSave

    manager, ids = _library(tmp_path)
    submitted = []
    archived = {GONE: "https://web.archive.org/web/20261225000000/https://gone.example/page"}
    monkeypatch.setattr(
        bookmarks_module, "request_wayback_capture",
        lambda url, **_kwargs: submitted.append(url) or (
            WaybackSave("saved", snapshot_url=archived[url], timestamp="20261225000000")
            if url in archived else WaybackSave("failed", reason="it answered HTTP 403 without a capture")
        ),
    )
    monkeypatch.setattr(selection.threading, "Thread", _Inline)

    class App(selection.SelectionActionsMixin):
        bookmark_manager = manager

        def __init__(self):
            self.toasts = []

        def _post_to_ui(self, callback):
            callback()

        def _set_status(self, message):
            pass

        def _toast(self, message, style="info"):
            self.toasts.append((style, message))

    app = App()
    app._submit_to_wayback(manager.get_bookmark(ids[GONE]))
    app._submit_to_wayback(manager.get_bookmark(ids[DOWN]))

    assert submitted == [GONE, DOWN]
    assert app.toasts[0][0] == "success"
    assert archived[GONE] in app.toasts[0][1]
    assert "public copy" in app.toasts[0][1]
    assert app.toasts[1][0] == "error"
    assert "didn't save" in app.toasts[1][1]
    assert "HTTP 403" in app.toasts[1][1]
    assert "full address will be public" in app._wayback_menu_label(
        Bookmark(id=None, url="https://example.com/search?q=private", title="Search"))
    assert "full address" not in app._wayback_menu_label(
        Bookmark(id=None, url="https://example.com/page", title="Page"))
