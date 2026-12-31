"""Durable import session behavior."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import contextlib
import json
import threading
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.importers import GenericFileSessionImporter
from bookmark_organizer_pro.services.import_sessions import ImportSessionManager


class _Storage:
    def __init__(self):
        self.revision = 0

    def current_revision(self):
        return self.revision


class _Manager:
    def __init__(self):
        self.bookmarks = {}
        self.storage = _Storage()
        self.snapshots = {}
        self.fail_once = set()

    def get_all_bookmarks(self):
        return list(self.bookmarks.values())

    def create_safepoint(self, label):
        name = f"safepoints/{label}.json"
        self.snapshots[name] = (dict(self.bookmarks), self.storage.revision)
        return name

    def add_bookmark(self, bookmark):
        if bookmark.url in self.fail_once:
            self.fail_once.remove(bookmark.url)
            raise OSError("transient row write failure")
        bookmark.id = bookmark.id or len(self.bookmarks) + 1
        self.bookmarks[bookmark.id] = bookmark
        self.storage.revision += 1
        return bookmark

    def restore_backup(self, name):
        snapshot = self.snapshots.get(name)
        if snapshot is None:
            return False
        self.bookmarks, self.storage.revision = dict(snapshot[0]), snapshot[1]
        return True


@dataclass
class _Stats:
    skipped: int = 0


class _Importer:
    def __init__(self, bookmarks, skipped=0):
        self.bookmarks = bookmarks
        self.stats = _Stats(skipped)

    def from_path(self, _path):
        return iter(self.bookmarks)


def _bookmark(url):
    return Bookmark(id=None, url=url, title=url)


def _real_manager(tmp_path):
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager

    return BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "library" / "bookmarks.json",
        storage_backend="json",
    )


def _link_file(tmp_path, count):
    source = tmp_path / "links.txt"
    source.write_text(
        "".join(f"https://site{n}.example/page\n" for n in range(count)), encoding="utf-8"
    )
    return source


def test_importing_again_after_a_delete_or_a_rollback_puts_the_rows_back(tmp_path):
    source = _link_file(tmp_path, 3)
    manager = _real_manager(tmp_path)
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    def import_once():
        before = len(manager.get_all_bookmarks())
        report = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files")
        assert report.added == len(manager.get_all_bookmarks()) - before
        return report

    assert import_once().added == 3
    for bookmark in manager.get_all_bookmarks():
        manager.move_to_trash(bookmark.id)
    assert manager.get_all_bookmarks() == []

    again = import_once()
    assert (again.added, again.duplicates, len(manager.get_all_bookmarks())) == (3, 0, 3)

    rolled_back = sessions.rollback(manager, again.session_id)
    assert manager.get_all_bookmarks() == []
    assert (rolled_back.status, rolled_back.added) == ("rolled_back", 0)

    after_rollback = import_once()
    assert (after_rollback.added, len(manager.get_all_bookmarks())) == (3, 3)
    replay = import_once()
    assert (replay.added, replay.duplicates) == (0, 3)


def test_a_save_that_fails_leaves_its_rows_pending_for_the_retry(tmp_path):
    source = _link_file(tmp_path, 2)
    manager = _real_manager(tmp_path)
    manager.save_bookmarks()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    real_save = manager.storage.save
    failures = [OSError("disk full")]

    def save_that_fails_once(records, **kwargs):
        if failures:
            raise failures.pop()
        return real_save(records, **kwargs)

    with patch.object(manager.storage, "save", side_effect=save_that_fails_once):
        with pytest.raises(OSError, match="disk full"):
            sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files")
        interrupted = sessions.list(1)[0]
        assert (interrupted.status, interrupted.added, interrupted.pending) == ("interrupted", 0, 2)
        assert manager.get_all_bookmarks() == []

        retried = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files")

    assert (retried.status, retried.added) == ("completed", 2)
    assert len(manager.get_all_bookmarks()) == 2


def test_a_large_import_checkpoints_every_500_rows_and_stays_readable(tmp_path):
    source = _link_file(tmp_path, 1200)
    manager = _real_manager(tmp_path)
    manager.save_bookmarks()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    record_rows = sessions._record_rows
    read_between_chunks = []

    def checkpoint(session_id, outcomes):
        record_rows(session_id, outcomes)
        # Another thread, as the window would be, reads while the import runs.
        reader = threading.Thread(
            target=lambda: read_between_chunks.append(len(manager.get_all_bookmarks())),
            daemon=True,
        )
        reader.start()
        reader.join(timeout=30)

    with patch.object(sessions, "_record_rows", side_effect=checkpoint), \
            patch.object(manager.storage, "save", wraps=manager.storage.save) as library_saves, \
            patch.object(sessions._store, "update", wraps=sessions._store.update) as ledger_writes, \
            patch.object(sessions._store, "load", wraps=sessions._store.load) as ledger_reads:
        report = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files")

    assert (report.status, report.added) == ("completed", 1200)
    assert read_between_chunks == [500, 1000, 1200]
    assert library_saves.call_count == 3
    # Row states live in memory: the ledger is touched a fixed number of times
    # plus once per checkpoint, never once per row.
    assert ledger_writes.call_count <= 8
    assert ledger_reads.call_count <= 12


def test_first_import_into_an_unwritten_library_creates_a_real_safepoint(tmp_path):
    """A never-saved library has no file to snapshot; that is the normal
    first-run migration case and must not refuse the import."""

    library = tmp_path / "library" / "master_bookmarks.json"

    class _FreshManager(_Manager):
        def __init__(self):
            super().__init__()
            self.storage.filepath = library
            self.saved = False

        def create_safepoint(self, label):
            # StorageManager returns None while the library file is absent.
            if not library.exists():
                return None
            return super().create_safepoint(label)

        def save_bookmarks(self):
            library.parent.mkdir(parents=True, exist_ok=True)
            library.write_text("[]", encoding="utf-8")
            self.saved = True

    source = tmp_path / "source.json"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://fresh.example")])
    manager = _FreshManager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(manager, importer, source, source="fixture")

    assert manager.saved, "an unwritten library should be persisted before the safepoint"
    assert report.added == 1
    assert report.safepoint, "the session must record a restorable safepoint"
    assert manager.restore_backup(report.safepoint) is True


def test_import_refuses_without_writing_when_an_existing_library_cannot_be_snapshotted(tmp_path):
    """A snapshot failure on a library that DOES exist (unwritable backup dir,
    full disk) must refuse the import and leave the library untouched."""
    library = tmp_path / "master_bookmarks.json"
    library.write_text("[]", encoding="utf-8")
    saves = []

    class _UnsnapshottableManager(_Manager):
        def __init__(self):
            super().__init__()
            self.storage.filepath = library

        def create_safepoint(self, label):
            return None  # e.g. shutil.copy2 raised

        def save_bookmarks(self):
            saves.append(True)

    source = tmp_path / "source.json"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://guarded.example")])
    manager = _UnsnapshottableManager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    with pytest.raises(RuntimeError, match="rollback safepoint"):
        sessions.run(manager, importer, source, source="fixture")
    assert manager.bookmarks == {}
    assert saves == [], "a refused import must not rewrite an existing library"


def test_import_writes_the_library_once_for_the_whole_batch(tmp_path):
    writes = []

    class _CountingManager(_Manager):
        def __init__(self):
            super().__init__()
            self._batch_depth = 0

        @contextlib.contextmanager
        def batch(self):
            self._batch_depth += 1
            try:
                yield self
            finally:
                self._batch_depth -= 1
                if self._batch_depth == 0:
                    writes.append(len(self.bookmarks))

        def add_bookmark(self, bookmark):
            result = super().add_bookmark(bookmark)
            if self._batch_depth == 0:
                writes.append(len(self.bookmarks))
            return result

    source = tmp_path / "source.json"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark(f"https://row{n}.example") for n in range(5)])
    manager = _CountingManager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(manager, importer, source, source="fixture")

    assert report.added == 5
    assert writes == [5], f"expected one batched write, got {writes}"


def test_cancelled_import_resumes_without_duplicate_rows(tmp_path):
    source = tmp_path / "source.json"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://one.example"), _bookmark("https://two.example")])
    manager = _Manager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    checks = 0

    def cancel_after_first():
        nonlocal checks
        checks += 1
        return checks > 1

    cancelled = sessions.run(
        manager, importer, source, source="fixture", cancel_requested=cancel_after_first
    )
    assert cancelled.status == "cancelled"
    assert (cancelled.added, cancelled.pending) == (1, 1)

    restarted = ImportSessionManager(tmp_path / "sessions.json")
    completed = restarted.run(manager, importer, source, source="fixture")
    replay = restarted.run(manager, importer, source, source="fixture")

    assert completed.status == "completed"
    assert (completed.added, completed.pending, len(manager.bookmarks)) == (2, 0, 2)
    assert replay.session_id == completed.session_id
    assert len(manager.bookmarks) == 2


def test_failed_row_retry_preserves_causes_and_loss_count(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    failing_url = "https://retry.example"
    importer = _Importer([_bookmark(failing_url), _bookmark("https://ok.example")], skipped=3)
    manager = _Manager()
    manager.fail_once.add(failing_url)
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    first = sessions.run(manager, importer, source, source="fixture")
    assert (first.failed, first.added, first.losses) == (1, 1, 3)
    assert first.causes == {"transient row write failure": 1}

    retried = sessions.run(manager, importer, source, source="fixture", retry_failed=True)
    assert (retried.failed, retried.added, retried.losses) == (0, 2, 3)
    assert retried.causes == {}
    assert len(manager.bookmarks) == 2


def test_generic_multi_file_import_uses_one_session_and_one_safepoint(tmp_path):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("https://one.example\n", encoding="utf-8")
    second.write_text("https://two.example\n", encoding="utf-8")
    manager = _Manager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    importer = GenericFileSessionImporter()

    preflight = sessions.preflight(
        importer, [first, second], source="generic-files"
    )
    report = sessions.run(
        manager,
        importer,
        [first, second],
        source="generic-files",
        prepared=preflight,
    )
    replay = ImportSessionManager(tmp_path / "sessions.json").resume(
        manager, report.session_id
    )

    record = sessions.get(report.session_id)
    assert preflight.total == 2
    assert report.status == "completed"
    assert len(manager.snapshots) == 1
    assert record["source_paths"] == [str(first.resolve()), str(second.resolve())]
    assert replay.session_id == report.session_id
    assert len(manager.bookmarks) == 2


def test_preflight_rejects_zero_rows_without_creating_session_or_safepoint(tmp_path):
    source = tmp_path / "empty.txt"
    source.write_text("not a URL", encoding="utf-8")
    manager = _Manager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    try:
        sessions.run(
            manager,
            GenericFileSessionImporter(),
            source,
            source="generic-files",
        )
    except ValueError as exc:
        assert "0 valid bookmarks" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("empty import unexpectedly succeeded")

    assert sessions.list() == []
    assert manager.snapshots == {}


def test_preflight_reports_field_coverage_and_partial_file_loss(tmp_path):
    valid = tmp_path / "valid.json"
    invalid = tmp_path / "invalid.txt"
    valid.write_text(
        json.dumps([{"url": "https://example.com", "title": "Example", "tags": ["saved"]}]),
        encoding="utf-8",
    )
    invalid.write_text("no bookmark URLs here", encoding="utf-8")
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    preflight = sessions.preflight(
        GenericFileSessionImporter(), [valid, invalid], source="generic-files"
    )

    assert preflight.total == 1
    assert preflight.losses == 1
    assert preflight.field_coverage["tags"] == 1
    assert preflight.causes == {"invalid.txt: no supported bookmark rows found": 1}


def test_browser_import_requires_profile_picker_instead_of_first_profile(tmp_path):
    from bookmark_organizer_pro.app_mixins.import_export import ImportExportMixin

    profiles = [("Default", tmp_path / "Default"), ("Profile 2", tmp_path / "Profile 2")]
    seen = []
    app = ImportExportMixin()
    app._show_toast = lambda *_args: None
    app._show_browser_profile_picker = lambda browser, choices: seen.append((browser, choices))

    with patch(
        "bookmark_organizer_pro.app_mixins.import_export.BrowserProfileImporter.get_profiles",
        return_value=profiles,
    ):
        app._import_from_browser("chrome")

    assert seen == [("chrome", profiles)]


def _write_chromium_profile(profile_dir, url):
    profile_dir.mkdir(parents=True)
    tree = {
        "roots": {
            "bookmark_bar": {
                "type": "folder",
                "name": "Bookmarks bar",
                "children": [{
                    "type": "folder",
                    "name": "Reading",
                    "children": [{
                        "type": "url",
                        "name": "Saved page",
                        "url": url,
                        # Microseconds since 1601-01-01, which is 2024-01-17T21:20:00 UTC
                        # (Unix 1705526400).
                        "date_added": "13350000000000000",
                    }],
                }],
            }
        }
    }
    (profile_dir / "Bookmarks").write_text(json.dumps(tree), encoding="utf-8")


def test_vivaldi_opera_and_zen_profiles_import_like_their_engines(tmp_path):
    import sqlite3

    from bookmark_organizer_pro.importers import BrowserProfileImporter, BrowserProfileSessionImporter

    importer = BrowserProfileImporter()
    vivaldi = tmp_path / "Vivaldi" / "User Data"
    _write_chromium_profile(vivaldi / "Default", "https://vivaldi.example/one")
    _write_chromium_profile(vivaldi / "Profile 1", "https://vivaldi.example/two")
    opera = tmp_path / "Opera Stable"
    _write_chromium_profile(opera, "https://opera.example/legacy")
    zen_profile = tmp_path / "zen" / "Profiles" / "abc123.Default (release)"
    zen_profile.mkdir(parents=True)
    connection = sqlite3.connect(zen_profile / "places.sqlite")
    connection.executescript(
        "CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT);"
        "CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER,"
        " parent INTEGER, title TEXT, dateAdded INTEGER);"
        "INSERT INTO moz_places VALUES (1, 'https://zen.example/saved');"
        "INSERT INTO moz_bookmarks VALUES (1, 2, NULL, 0, 'Research', 0);"
        "INSERT INTO moz_bookmarks VALUES (2, 1, 1, 1, 'Zen page', 1700000000000000);"
    )
    connection.commit()
    connection.close()

    os_name = importer.os_name
    paths = {
        "vivaldi": {os_name: vivaldi},
        "opera": {os_name: opera},
        "zen": {os_name: zen_profile.parent},
        "chrome": {os_name: tmp_path / "not-installed"},
    }
    with patch.dict(BrowserProfileImporter.BROWSER_PATHS, paths):
        available = set(importer.get_available_browsers())
        assert {"vivaldi", "opera", "zen"} <= available
        assert "chrome" not in available
        assert not importer.is_installed("chrome")
        assert importer.get_profiles("chrome") == []

        assert [name for name, _path in importer.get_profiles("vivaldi")] == ["Default", "Profile 1"]
        assert importer.get_profiles("opera") == [("Default", opera)]
        assert importer.get_profiles("zen") == [(zen_profile.name, zen_profile)]

        second = importer.import_from_chrome(vivaldi / "Profile 1")
        assert [(b.url, b.category) for b in second] == [
            ("https://vivaldi.example/two", "Bookmarks bar/Reading")
        ]
        assert second[0].created_at == datetime.fromtimestamp(1705526400).isoformat()
        assert [b.url for b in importer.import_from_chrome(opera)] == ["https://opera.example/legacy"]

        zen_marks = BrowserProfileSessionImporter("zen").from_path(str(zen_profile / "places.sqlite"))
        assert [(b.url, b.title, b.category) for b in zen_marks] == [
            ("https://zen.example/saved", "Zen page", "Research")
        ]
        assert zen_marks[0].source_file == f"zen:{zen_profile.name}"


def test_picking_a_zen_profile_imports_its_places_file(tmp_path):
    import sqlite3

    from bookmark_organizer_pro.app_mixins.import_export import ImportExportMixin

    profile = tmp_path / "zen" / "Profiles" / "abc123.Default (release)"
    profile.mkdir(parents=True)
    connection = sqlite3.connect(profile / "places.sqlite")
    connection.executescript(
        "CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT);"
        "CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER,"
        " parent INTEGER, title TEXT, dateAdded INTEGER);"
        "INSERT INTO moz_places VALUES (1, 'https://zen.example/picked');"
        "INSERT INTO moz_bookmarks VALUES (1, 2, NULL, 0, 'Research', 0);"
        "INSERT INTO moz_bookmarks VALUES (2, 1, 1, 1, 'Picked page', 1700000000000000);"
    )
    connection.commit()
    connection.close()
    started = []

    class Picker(ImportExportMixin):
        def _begin_import_session(self, label, importer, path, **kwargs):
            started.append((label, importer, path))

    Picker()._import_browser_profile("zen", profile.name, profile)

    label, importer, path = started[0]
    assert path == [profile / "places.sqlite"]
    assert label == f"Zen ({profile.name})"
    assert [b.url for b in importer.from_path(str(path[0]))] == ["https://zen.example/picked"]


def test_a_zen_profile_brings_its_spaces_folders_pinned_tabs_and_essentials(tmp_path):
    import sqlite3

    import lz4.block

    from bookmark_organizer_pro.app_mixins.import_export import ImportExportMixin
    from bookmark_organizer_pro.importers import ZEN_SIDEBAR_FILE

    profile = tmp_path / "zen" / "Profiles" / "abc123.Default (release)"
    profile.mkdir(parents=True)
    connection = sqlite3.connect(profile / "places.sqlite")
    connection.executescript(
        "CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT);"
        "CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER,"
        " parent INTEGER, title TEXT, dateAdded INTEGER);"
        "INSERT INTO moz_places VALUES (1, 'https://zen.example/saved');"
        "INSERT INTO moz_bookmarks VALUES (1, 2, NULL, 0, 'Research', 0);"
        "INSERT INTO moz_bookmarks VALUES (2, 1, 1, 1, 'Zen page', 1700000000000000);"
    )
    connection.commit()
    connection.close()
    sample = (Path(__file__).parent / "fixtures" / "zen-sessions.json").read_bytes()
    (profile / ZEN_SIDEBAR_FILE).write_bytes(b"mozLz40\0" + lz4.block.compress(sample))
    started = []

    class Picker(ImportExportMixin):
        def _begin_import_session(self, label, importer, path, **kwargs):
            started.append((importer, path, kwargs["source"]))

    Picker()._import_browser_profile("zen", profile.name, profile)
    importer, paths, source = started[0]
    assert paths == [profile / "places.sqlite", profile / ZEN_SIDEBAR_FILE]

    manager = _real_manager(tmp_path)
    report = ImportSessionManager(tmp_path / "sessions.json").run(manager, importer, paths, source=source)

    assert (report.added, report.failed) == (5, 0)
    rows = {b.url: (b.title, b.category, b.tags) for b in manager.get_all_bookmarks()}
    assert rows == {
        "https://zen.example/saved": ("Zen page", "Research", ["zen-pinned"]),
        "https://mail.example/": ("Inbox (3)", "Work", ["zen-essential"]),
        "https://tracker.example/": ("Sprint board", "Work", ["zen-pinned"]),
        "https://docs.example/api": ("API reference", "Work / Projects / Docs", ["zen-pinned"]),
        "https://recipes.example/": ("Recipes", "Home", ["zen-pinned"]),
    }
    categories = manager.category_manager.categories
    assert categories["Work / Projects / Docs"].parent == "Work / Projects"
    assert categories["Work / Projects"].parent == "Work"
    assert categories["Home"].parent == ""


def test_import_center_offers_fork_profiles_and_says_when_one_is_missing():
    from bookmark_organizer_pro.ui.import_center import build_import_sources

    sources = {source.key: source for source in build_import_sources(["vivaldi", "zen", "brave"])}

    for key in ("browser-vivaldi", "browser-zen", "browser-brave"):
        assert sources[key].action_kind == "browser_profile", key
    assert sources["browser-opera"].action_kind == "file"
    assert "Opera was not found on this computer" in sources["browser-opera"].description


def test_rollback_refuses_newer_edits_then_restores_exact_safepoint(tmp_path):
    source = tmp_path / "source.html"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://one.example")])
    manager = _Manager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    report = sessions.run(manager, importer, source, source="fixture")

    manager.storage.revision += 1
    try:
        sessions.rollback(manager, report.session_id)
    except RuntimeError as exc:
        assert "newer edits" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("unsafe rollback unexpectedly succeeded")

    manager.storage.revision -= 1
    rolled_back = sessions.rollback(manager, report.session_id)
    assert rolled_back.status == "rolled_back"
    assert manager.bookmarks == {}


def test_authenticated_api_surfaces_session_rows_and_rollback(tmp_path):
    from bookmark_organizer_pro.services.api import BookmarkAPI

    source = tmp_path / "source.json"
    source.write_text("source-v1", encoding="utf-8")
    session_path = tmp_path / "sessions.json"
    manager = _Manager()
    with patch(
        "bookmark_organizer_pro.services.import_sessions.IMPORT_SESSIONS_FILE",
        session_path,
    ), patch(
        "bookmark_organizer_pro.services.api._load_or_create_token",
        return_value="test-token",
    ):
        report = ImportSessionManager().run(
            manager, _Importer([_bookmark("https://one.example")]), source, source="fixture"
        )
        api = BookmarkAPI(manager, port=0)
        try:
            api.start()
            headers = {"Authorization": "Bearer test-token"}
            base = f"http://127.0.0.1:{api.port}"
            request = urllib.request.Request(f"{base}/imports/{report.session_id}", headers=headers)
            with urllib.request.urlopen(request, timeout=3) as response:
                payload = json.loads(response.read().decode("utf-8"))
            assert payload["session_id"] == report.session_id
            assert payload["rows"][0]["state"] == "completed"

            rollback = urllib.request.Request(
                f"{base}/imports/{report.session_id}/rollback",
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(rollback, timeout=3) as response:
                payload = json.loads(response.read().decode("utf-8"))
            assert payload["status"] == "rolled_back"
            assert manager.bookmarks == {}
        finally:
            api.stop()


def test_the_reconciliation_accounts_for_every_record_the_source_held(tmp_path):
    """The question a large import leaves: did all of it arrive?"""
    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    failing = "https://fails.example"
    importer = _Importer(
        [_bookmark(failing), _bookmark("https://ok.example"), _bookmark("https://ok.example")],
        skipped=2,
    )
    manager = _Manager()
    manager.fail_once.add(failing)
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(manager, importer, source, source="fixture")

    # Three rows parsed plus two the parser could not use is what the file held.
    assert report.found == 5
    assert (report.added, report.duplicates, report.failed, report.losses) == (1, 1, 1, 2)
    assert report.balances
    assert report.unaccounted == 0
    payload = report.to_dict()
    assert payload["found"] == 5
    assert payload["balances"] is True


def test_a_row_in_an_unrecognized_state_is_reported_not_counted_as_success(tmp_path):
    """A state no counter covers is how a partial import reads as complete."""
    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://one.example"), _bookmark("https://two.example")])
    manager = _Manager()
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    report = sessions.run(manager, importer, source, source="fixture")
    assert report.status == "completed" and report.balances

    def corrupt(document):
        document["sessions"][0]["rows"][0]["state"] = "quietly-dropped"
        document["sessions"][0]["status"] = "pending"
        return document

    sessions._store.update(corrupt)
    damaged = sessions.report(report.session_id)

    assert not damaged.balances
    assert damaged.unaccounted == 1
    assert damaged.to_dict()["unaccounted"] == 1


def test_rejected_rows_name_the_records_that_did_not_land(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    failing = "https://fails.example"
    importer = _Importer([_bookmark(failing), _bookmark("https://ok.example")])
    manager = _Manager()
    manager.fail_once.add(failing)
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(manager, importer, source, source="fixture")
    rejected = sessions.rejected_rows(report.session_id)

    assert len(rejected) == 1
    assert rejected[0]["url"] == failing
    assert rejected[0]["state"] == "failed"
    assert rejected[0]["reason"] == "transient row write failure"
    assert rejected[0]["position"] == 1


def test_the_rejected_list_is_written_where_a_user_can_open_it(tmp_path):
    import csv as _csv

    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    # A URL a spreadsheet would execute if it were written through unguarded.
    hostile = "=cmd|'/c calc'!A0"
    importer = _Importer([_bookmark(hostile), _bookmark("https://ok.example")])
    manager = _Manager()
    manager.fail_once.add(hostile)
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(manager, importer, source, source="fixture")
    destination = tmp_path / "review" / "rejected.csv"
    written = sessions.write_rejected_rows(report.session_id, destination)

    assert written == destination and destination.is_file()
    rows = list(_csv.DictReader(destination.open(encoding="utf-8", newline="")))
    assert [row["position"] for row in rows] == ["1"]
    assert not rows[0]["url"].startswith("=")
    assert hostile in rows[0]["url"]


def test_an_import_with_nothing_rejected_writes_an_empty_review_list(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text("source-v1", encoding="utf-8")
    importer = _Importer([_bookmark("https://ok.example")])
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(_Manager(), importer, source, source="fixture")

    assert sessions.rejected_rows(report.session_id) == []
    written = sessions.write_rejected_rows(report.session_id, tmp_path / "none.csv")
    assert written.read_text(encoding="utf-8").strip() == "position,url,state,reason"


def test_a_truncated_export_is_reported_instead_of_imported_quietly(tmp_path):
    """The file parses into fewer bookmarks with no error raised anywhere."""
    whole = (
        '<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><p>'
        + "".join(f'<DT><A HREF="https://e{index}.example">E{index}</A>' for index in range(20))
        + '</DL><p>'
    )
    source = tmp_path / "truncated.html"
    source.write_text(whole[: len(whole) // 2], encoding="utf-8")
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    importer = GenericFileSessionImporter()

    report = sessions.run(_Manager(), importer, source, source="generic-files")

    assert report.malformed_source
    assert "truncated" in report.malformed_source
    # Every record it could read landed, and it still must not say completed.
    assert report.failed == 0
    assert report.status == "attention"
    assert report.to_dict()["malformed_source"]


def test_a_whole_export_reports_no_damage(tmp_path):
    """The truncation check must not fire on a well-formed file."""
    source = tmp_path / "whole.html"
    source.write_text(
        '<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><p>'
        '<DT><H3>Work</H3><DL><p><DT><A HREF="https://one.example">One</A></DL><p>'
        '<DT><A HREF="https://two.example">Two</A></DL><p>',
        encoding="utf-8",
    )
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    report = sessions.run(_Manager(), GenericFileSessionImporter(), source, source="generic-files")

    assert report.malformed_source == ""
    assert report.status == "completed"
    assert report.found == 2 and report.added == 2 and report.balances


def test_every_row_of_a_hostile_export_gets_an_outcome(tmp_path):
    from bookmark_organizer_pro.utils import validate_url

    long_url = "https://long.example/search?q=" + "a" * 3000
    source = tmp_path / "hostile.html"
    source.write_text(
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<DL><p>\n<DT><H3>Hostile</H3>\n<DL><p>\n"
        '<DT><A HREF="" TAGS="rejected-row">Empty address</A>\n'
        '<DT><A HREF="https://nodate.example/page">No date</A>\n'
        '<DT><A HREF="https://future.example/page" ADD_DATE="99999999999">Far future</A>\n'
        "<DT><A HREF=\"https://quote.example/it's-here\" ADD_DATE=\"1700000000\">Bob's page</A>\n"
        f'<DT><A HREF="{long_url}" ADD_DATE="1700000000">Long</A>\n'
        '<DT><A HREF="https://app.example/#/inbox/42" ADD_DATE="1700000000">Inbox route</A>\n'
        "</DL><p>\n</DL><p>\n",
        encoding="utf-8",
    )
    manager = _real_manager(tmp_path)
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    started = datetime.now()

    report = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files")

    assert (report.found, report.added, report.losses, report.failed) == (6, 5, 1, 0)
    assert report.balances and report.causes.get("link has no address") == 1
    rows = {bookmark.title: bookmark for bookmark in manager.get_all_bookmarks()}
    dated = datetime.fromtimestamp(1700000000).isoformat()
    assert rows["Long"].url == long_url and validate_url(long_url)[0]
    assert rows["Inbox route"].url == "https://app.example/#/inbox/42"
    assert rows["Bob's page"].url == "https://quote.example/it's-here"
    assert rows["Bob's page"].created_at == rows["Long"].created_at == dated
    # The rejected row's tags stay with it rather than spreading to the others.
    assert not any("rejected-row" in bookmark.tags for bookmark in rows.values())
    for title in ("No date", "Far future"):
        assert started <= datetime.fromisoformat(rows[title].created_at) <= datetime.now()


def test_dates_from_every_importer_are_stored_in_local_time(tmp_path):
    from bookmark_organizer_pro.importers import BrowserProfileSessionImporter

    moment = 1700000000  # 2023-11-14T22:13:20 UTC
    html = tmp_path / "export.html"
    html.write_text(
        f'<DL><p><DT><A HREF="https://html.example" ADD_DATE="{moment}">H</A></DL><p>',
        encoding="utf-8",
    )
    csv_file = tmp_path / "raindrop.csv"
    csv_file.write_text(
        "url,title,created\nhttps://csv.example,C,2023-11-14T22:13:20.000Z\n", encoding="utf-8"
    )
    profile = tmp_path / "Chrome" / "Default"
    profile.mkdir(parents=True)
    chrome_stamp = str((moment + 11_644_473_600) * 1_000_000)
    (profile / "Bookmarks").write_text(json.dumps({"roots": {"bookmark_bar": {
        "type": "folder", "name": "Bar", "children": [
            {"type": "url", "name": "G", "url": "https://chrome.example", "date_added": chrome_stamp},
        ],
    }}}), encoding="utf-8")
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    stored = [
        bookmark.created_at
        for importer, path in (
            (GenericFileSessionImporter(), html),
            (GenericFileSessionImporter(), csv_file),
            (BrowserProfileSessionImporter("chrome"), profile / "Bookmarks"),
        )
        for bookmark in sessions.preflight(importer, path, source="fixture").bookmarks
    ]

    assert stored == [datetime.fromtimestamp(moment).isoformat()] * 3


def test_text_import_trims_sentence_punctuation_but_keeps_balanced_brackets(tmp_path):
    from bookmark_organizer_pro.importers import TextURLImporter

    source = tmp_path / "notes.txt"
    source.write_text(
        "See https://example.com/page. Also (https://en.wikipedia.org/wiki/Python_(language))\n"
        "and <https://example.org/a>, then \"https://example.net/q?x=1\"!\n",
        encoding="utf-8",
    )

    urls = [bookmark.url for bookmark in TextURLImporter.import_from_text(str(source))]

    assert urls == [
        "https://example.com/page",
        "https://en.wikipedia.org/wiki/Python_(language)",
        "https://example.org/a",
        "https://example.net/q?x=1",
    ]


# The tables of an Edge collectionsSQLite, as Edge 149 left it on disk (schema
# read from a real file on 2026-12-25; the rows below are invented).
_EDGE_COLLECTIONS_SCHEMA = (
    "CREATE TABLE collections ( id LONGVARCHAR PRIMARY KEY, date_created REAL NOT NULL, "
    "date_modified REAL NOT NULL, title LONGVARCHAR NOT NULL, position INTEGER NOT NULL, "
    "is_syncable INTEGER DEFAULT 1, suggestion_url LONGVARCHAR, suggestion_dismissed INTEGER, "
    "suggestion_type INTEGER, thumbnail BLOB, is_custom_thumbnail INTEGER NOT NULL DEFAULT 0, "
    "tag LONGVARCHAR, thumbnail_url LONGVARCHAR, is_marked_for_deletion INTEGER)",
    "CREATE TABLE collections_items_relationship ( item_id LONGVARCHAR NOT NULL REFERENCES items(id) "
    "ON DELETE CASCADE, parent_id LONGVARCHAR NOT NULL REFERENCES collections(id) ON DELETE CASCADE, "
    "position INTEGER NOT NULL)",
    "CREATE TABLE comments ( id LONGVARCHAR PRIMARY KEY, parent_id LONGVARCHAR NOT NULL, "
    "text LONGVARCHAR NOT NULL, properties BLOB, FOREIGN KEY (parent_id) REFERENCES items(id) "
    "ON DELETE CASCADE)",
    "CREATE TABLE favicons ( url LONGVARCHAR PRIMARY KEY, data BLOB)",
    "CREATE TABLE items ( id LONGVARCHAR PRIMARY KEY, date_created REAL NOT NULL, "
    "date_modified REAL NOT NULL, title LONGVARCHAR, source BLOB, entity_blob BLOB, "
    "favicon_url LONGVARCHAR REFERENCES favicons(url) ON DELETE CASCADE, canonical_image_data BLOB, "
    "canonical_image_url LONGVARCHAR, text_content LONGVARCHAR, html_content LONGVARCHAR, "
    "type LONGVARCHAR, progressing INTEGER, is_syncable INTEGER DEFAULT 1, color LONGVARCHAR, "
    "third_party_data BLOB, remote_url LONGVARCHAR, tag LONGVARCHAR, is_marked_for_deletion INTEGER)",
    "CREATE TABLE meta(key LONGVARCHAR NOT NULL UNIQUE PRIMARY KEY, value LONGVARCHAR)",
)


def _edge_collections_db(profile_dir, collections, items, links, comments=()):
    import sqlite3

    folder = profile_dir / "Collections"
    folder.mkdir(parents=True)
    database = folder / "collectionsSQLite"
    connection = sqlite3.connect(database)
    for statement in _EDGE_COLLECTIONS_SCHEMA:
        connection.execute(statement)
    connection.executemany(
        "INSERT INTO collections (id, date_created, date_modified, title, position, is_marked_for_deletion) "
        "VALUES (?, 1.7e12, 1.7e12, ?, ?, ?)",
        collections,
    )
    connection.executemany(
        "INSERT INTO items (id, date_created, date_modified, title, source, text_content, type, "
        "is_marked_for_deletion) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        items,
    )
    connection.executemany(
        "INSERT INTO collections_items_relationship (item_id, parent_id, position) VALUES (?, ?, ?)", links,
    )
    connection.executemany("INSERT INTO comments (id, parent_id, text) VALUES (?, ?, ?)", comments)
    connection.commit()
    connection.close()
    return database


def _edge_page(item_id, url, title, created=1_700_000_000_000.0, deleted=None):
    source = json.dumps({"url": url, "websiteName": "Example"}).encode("utf-8")
    return (item_id, created, created, title, source, None, "website", deleted)


def test_edge_collections_import_every_profile_from_a_copy(tmp_path, capsys):
    import hashlib

    from bookmark_organizer_pro import constants
    from bookmark_organizer_pro.cli import BookmarkCLI
    from bookmark_organizer_pro.importers import BrowserProfileImporter

    user_data = tmp_path / "Edge" / "User Data"
    first = _edge_collections_db(
        user_data / "Default",
        collections=[("c1", "Recipes", 1, None), ("c2", "Trip to Maine", 0, None), ("c3", "Old", 2, 1)],
        items=[
            _edge_page("i1", "https://edge-food.example/bread", "Bread"),
            _edge_page("i2", "https://edge-maine.example/lighthouse", "Lighthouse"),
            ("i3", 1.7e12, 1.7e12, "Packing", None, "pack boots", "note", None),
            _edge_page("i4", "https://edge-food.example/deleted", "Deleted", deleted=1),
            _edge_page("i5", "https://edge-old.example/", "In a deleted collection"),
        ],
        links=[("i1", "c1", 0), ("i4", "c1", 1), ("i2", "c2", 0), ("i3", "c2", 1), ("i5", "c3", 0)],
        comments=[("k1", "i1", "Use the rye flour"), ("k2", "i1", "Bake at 450F")],
    )
    _edge_collections_db(
        user_data / "Profile 2",
        collections=[("c4", "Work", 0, None)],
        items=[_edge_page("i6", "https://edge-work.example/wiki", "Wiki")],
        links=[("i6", "c4", 0)],
    )
    before = hashlib.sha256(first.read_bytes()).hexdigest()
    cli = BookmarkCLI()

    with patch.dict(BrowserProfileImporter.BROWSER_PATHS,
                    {"edge": {BrowserProfileImporter().os_name: user_data}}):
        code = cli.run(["import-browser", "edge-collections"])

    out = capsys.readouterr().out
    assert code == 0, out
    assert "Edge Collections import (Default, Profile 2): 3 added" in out
    assert "losses=1" in out
    rows = {
        url: cli.bookmark_manager.find_by_url(url)
        for url in ("https://edge-food.example/bread", "https://edge-maine.example/lighthouse",
                    "https://edge-work.example/wiki")
    }
    assert {url: row.category for url, row in rows.items()} == {
        "https://edge-food.example/bread": "Recipes",
        "https://edge-maine.example/lighthouse": "Trip to Maine",
        "https://edge-work.example/wiki": "Work",
    }
    bread = rows["https://edge-food.example/bread"]
    assert bread.notes == "Use the rye flour\n\nBake at 450F"
    assert bread.created_at == datetime.fromtimestamp(1_700_000_000).isoformat()
    for gone in ("https://edge-food.example/deleted", "https://edge-old.example/"):
        assert cli.bookmark_manager.find_by_url(gone) is None
    # Edge's file is untouched and the working copy is gone.
    assert hashlib.sha256(first.read_bytes()).hexdigest() == before
    assert not list(constants.DATA_DIR.glob("edge_collections_*"))


def test_edge_collections_say_plainly_when_missing_or_unreadable(tmp_path, capsys):
    from bookmark_organizer_pro.cli import BookmarkCLI
    from bookmark_organizer_pro.importers import BrowserProfileImporter
    from bookmark_organizer_pro.importers_extra import EdgeCollectionsImporter
    from bookmark_organizer_pro.ui.import_center import build_import_sources

    empty = tmp_path / "User Data"
    (empty / "Default").mkdir(parents=True)
    with patch.dict(BrowserProfileImporter.BROWSER_PATHS,
                    {"edge": {BrowserProfileImporter().os_name: empty}}):
        code = BookmarkCLI().run(["import-browser", "edge-collections"])
    assert code == 1
    assert "No Edge Collections database was found in any Edge profile" in capsys.readouterr().err

    garbage = tmp_path / "Profile 3" / "Collections" / "collectionsSQLite"
    garbage.parent.mkdir(parents=True)
    garbage.write_bytes(b"not a database at all" * 64)
    with pytest.raises(ValueError, match="could not be read as an Edge Collections database"):
        EdgeCollectionsImporter().from_path(str(garbage))

    cards = {source.key: source for source in build_import_sources([], edge_collections=["Default"])}
    assert cards["edge-collections"].action_label == "Import Edge Collections"
    assert "Default" in cards["edge-collections"].description


_CHOICES_EXPORT = (
    "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<DL><p>\n"
    "<DT><H3>Work</H3>\n<DL><p>\n"
    '<DT><A HREF="https://dup.example/a" TAGS="new,old">New A</A>\n'
    "<DD>from file\n"
    '<DT><A HREF="https://dup.example/b" TAGS="fresh">B</A>\n'
    '<DT><A HREF="https://new.example/c">C</A>\n'
    "</DL><p>\n"
    "<DT><H3>Games</H3>\n<DL><p>\n"
    '<DT><A HREF="https://games.example/d">D</A>\n'
    "</DL><p>\n</DL><p>\n"
)


def test_duplicate_choices_and_folder_picks_each_get_counted(tmp_path):
    source = tmp_path / "export.html"
    source.write_text(_CHOICES_EXPORT, encoding="utf-8")
    manager = _real_manager(tmp_path)
    manager.add_bookmark(Bookmark(id=None, url="https://dup.example/a", title="Old A",
                                  category="Saved", tags=["old"], notes="mine"))
    manager.add_bookmark(Bookmark(id=None, url="https://dup.example/b", title="Old B",
                                  category="Uncategorized / Needs Review"))
    sessions = ImportSessionManager(tmp_path / "sessions.json")

    preflight = sessions.preflight(GenericFileSessionImporter(), source, source="generic-files")
    assert preflight.folders == (("Work", 3), ("Games", 1))

    merged = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files",
                          duplicate_policy="merge", folders=["Work"])

    assert (merged.found, merged.added, merged.merged, merged.excluded, merged.duplicates) == (4, 1, 2, 1, 0)
    assert merged.balances
    a = manager.find_by_url("https://dup.example/a")
    assert (a.title, a.category, a.tags, a.notes) == ("Old A", "Saved", ["old", "new"], "mine\n\nfrom file")
    assert manager.find_by_url("https://dup.example/b").category == "Work"
    assert manager.find_by_url("https://games.example/d") is None

    updated = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files",
                           duplicate_policy="update")

    assert (updated.found, updated.added, updated.updated, updated.duplicates, updated.excluded) == (4, 1, 2, 1, 0)
    assert updated.balances
    a = manager.find_by_url("https://dup.example/a")
    assert (a.title, a.category, a.tags, a.notes) == ("New A", "Work", ["new", "old"], "from file")
    assert manager.find_by_url("https://games.example/d") is not None


def test_changed_choices_reach_rows_an_unfinished_import_already_settled(tmp_path):
    source = tmp_path / "export.html"
    source.write_text(
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<DL><p>\n"
        "<DT><H3>Games</H3>\n<DL><p>\n"
        '<DT><A HREF="https://games.example/d">D</A>\n'
        "</DL><p>\n"
        "<DT><H3>Work</H3>\n<DL><p>\n"
        '<DT><A HREF="https://dup.example/a">New A</A>\n'
        '<DT><A HREF="https://new.example/c">C</A>\n'
        "</DL><p>\n</DL><p>\n",
        encoding="utf-8",
    )
    manager = _real_manager(tmp_path)
    manager.add_bookmark(Bookmark(id=None, url="https://dup.example/a", title="Old A", category="Saved"))
    sessions = ImportSessionManager(tmp_path / "sessions.json")
    checks = 0

    def cancel_after_two():
        nonlocal checks
        checks += 1
        return checks > 2

    stopped = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files",
                           duplicate_policy="skip", folders=["Work"], cancel_requested=cancel_after_two)
    assert (stopped.status, stopped.excluded, stopped.duplicates, stopped.pending) == ("cancelled", 1, 1, 1)

    finished = sessions.run(manager, GenericFileSessionImporter(), source, source="generic-files",
                            duplicate_policy="update")

    assert finished.session_id == stopped.session_id
    assert (finished.added, finished.updated, finished.duplicates, finished.excluded) == (2, 1, 0, 0)
    assert finished.balances
    assert manager.find_by_url("https://games.example/d") is not None
    assert manager.find_by_url("https://dup.example/a").title == "New A"


def test_bop_import_takes_the_same_choices(tmp_path, capsys):
    from bookmark_organizer_pro.cli import BookmarkCLI

    source = tmp_path / "cli-export.html"
    source.write_text(_CHOICES_EXPORT.replace("dup.example", "cli-dup.example"), encoding="utf-8")
    cli = BookmarkCLI()
    cli.bookmark_manager.add_bookmark(Bookmark(id=None, url="https://cli-dup.example/a", title="Old A",
                                               category="Saved", tags=["old"]))

    code = cli.run(["import", str(source), "--duplicates", "merge", "--folder", "Games"])

    out = capsys.readouterr().out
    assert code == 0, out
    assert "added=1 updated=0 merged=0 duplicates=0 excluded=3" in out
    assert cli.bookmark_manager.find_by_url("https://cli-dup.example/a").tags == ["old"]


def test_the_desktop_asks_for_choices_before_anything_is_written(monkeypatch):
    from types import SimpleNamespace

    from bookmark_organizer_pro.app_mixins import import_export
    from bookmark_organizer_pro.services import import_sessions
    from bookmark_organizer_pro.ui.import_center import ImportChoices, resolve_import_choices

    asked, runs, importing = [], [], []

    class _Sessions:
        def preflight(self, _importer, _paths, *, source):
            return SimpleNamespace(total=3, folders=(("Work", 2), ("", 1)))

        def run(self, *_args, **kwargs):
            runs.append(kwargs)

    class _Runner:
        def run_task(self, name, work, on_complete=None, on_error=None):
            result = work()
            if name.startswith("import-preflight"):
                on_complete(result)

    class _Activity:
        def __init__(self, *_args, **_kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(import_sessions, "ImportSessionManager", _Sessions)
    monkeypatch.setattr(import_export, "LiveWorkflowDialog", _Activity)
    monkeypatch.setattr(import_export, "ImportChoicesDialog", lambda _root, **kwargs: asked.append(kwargs))
    app = SimpleNamespace(
        root=None, bookmark_manager=object(), task_runner=_Runner(),
        import_area=SimpleNamespace(set_importing=importing.append),
        _set_status=lambda _text: None, _report_import_preflight=lambda *_args: None,
    )

    import_export.ImportExportMixin._begin_import_session(
        app, "Chrome", object(), "export.html", source="generic-files", next_action="",
    )

    assert asked[0]["folders"] == (("Work", 2), ("", 1)) and runs == []
    asked[0]["on_choose"](ImportChoices("merge", frozenset({"Work"})))
    assert (runs[0]["duplicate_policy"], runs[0]["folders"]) == ("merge", frozenset({"Work"}))
    asked[0]["on_cancel"]()
    assert importing == [True, False]

    assert resolve_import_choices("update", {"Work": True, "": True}) == ImportChoices("update", None)
    assert resolve_import_choices("merge", {"Work": True, "": False}).folders == frozenset({"Work"})
    assert resolve_import_choices("skip", {"Work": False}) is None


def test_saved_page_folder_imports_each_page_with_its_file_as_the_offline_copy(tmp_path):
    from pathlib import Path

    from bookmark_organizer_pro.importers import SavedPageImporter
    from bookmark_organizer_pro.services.snapshot import is_sanitized_snapshot

    folder = tmp_path / "pages"
    (folder / "Article_files").mkdir(parents=True)
    article = (
        "<!-- saved from url=(0032)https://example.com/articles/one -->\n"
        "<!DOCTYPE html><html><head><title>First article</title></head>"
        '<body><p onclick="steal()">Body one</p><script>steal()</script></body></html>'
    )
    (folder / "Article.html").write_text(article, encoding="utf-8")
    # A "complete" save's frame sits in the page's _files folder; it is not a page of its own.
    (folder / "Article_files" / "frame.html").write_text(
        "<!-- saved from url=(0023)https://ads.example.net/ --><html><body>ad</body></html>", encoding="utf-8"
    )
    (folder / "singlefile.html").write_text(
        '<!DOCTYPE html> <html lang="en"><!--\n Page saved with SingleFile \n url: https://example.org/guide \n'
        " saved date: Mon Jan 01 2024 10:00:00 GMT+0000\n--><head><title>The guide</title></head>"
        "<body><p>Guide text</p></body></html>",
        encoding="utf-8",
    )
    (folder / "savepage.htm").write_text(
        '<html><head><meta name="savepage-url" content="https://example.net/recipe">'
        "<title>Recipe</title></head><body>Soup</body></html>",
        encoding="utf-8",
    )
    (folder / "notes.htm").write_text(
        "<html><head><title>Local notes</title></head><body>no address</body></html>", encoding="utf-8"
    )

    files = SavedPageImporter.discover(folder)
    assert [path.name for path in files] == ["Article.html", "notes.htm", "savepage.htm", "singlefile.html"]

    manager = _real_manager(tmp_path)
    report = ImportSessionManager(tmp_path / "sessions.json").run(
        manager, SavedPageImporter(), files, source="savedpage"
    )

    assert (report.added, report.losses) == (3, 1)
    assert [cause for cause in report.causes if cause.startswith("notes.htm")] == [
        "notes.htm: no saved-from address in the file"
    ]
    reloaded = {bookmark.url: bookmark for bookmark in _real_manager(tmp_path).get_all_bookmarks()}
    assert set(reloaded) == {
        "https://example.com/articles/one", "https://example.org/guide", "https://example.net/recipe",
    }
    # A filing plan starts from exactly what this import added.
    added = ImportSessionManager(tmp_path / "sessions.json").imported_bookmarks(manager, report.session_id)
    assert sorted(bookmark.url for bookmark in added) == sorted(reloaded)
    first = reloaded["https://example.com/articles/one"]
    assert first.title == "First article" and first.snapshot_backend == "saved-page"
    copy = Path(first.snapshot_path)
    assert copy.parent == tmp_path / "library" / "snapshots"
    payload = copy.read_bytes()
    assert is_sanitized_snapshot(payload) and b"Body one" in payload
    assert b"<script" not in payload and b"onclick" not in payload
    assert all(Path(bookmark.snapshot_path).is_file() for bookmark in reloaded.values())
    assert (folder / "Article.html").read_text(encoding="utf-8") == article
