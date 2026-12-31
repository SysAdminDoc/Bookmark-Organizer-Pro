import hashlib
import json
import multiprocessing
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from bookmark_organizer_pro.core import (
    SQLiteStorageManager,
    StorageConflictError,
    StorageManager,
    StorageRecoveryRequiredError,
    StorageVersionError,
)
from bookmark_organizer_pro.managers.bookmarks import BookmarkManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services import private_files
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentConflictError,
    AtomicDocumentRecoveryError,
)
from bookmark_organizer_pro.services.settings_store import (
    SETTINGS_SCHEMA,
    SETTINGS_SCHEMA_VERSION,
    SettingsConflictError,
    SettingsStore,
)


# Loading a library reads the category names, so a bare object() won't do.
NO_CATEGORIES = SimpleNamespace(categories={})


def _settings_patch_process(path, key, value, ready, release, outcomes):
    store = SettingsStore(path)
    baseline = store.read()
    ready.put(baseline.revision)
    if not release.wait(15):
        outcomes.put(("timeout", key, baseline.revision))
        return
    try:
        saved = store.set(key, value, base_snapshot=baseline)
        outcomes.put(("saved", key, value, saved.revision))
    except SettingsConflictError as exc:
        outcomes.put(("conflict", ",".join(exc.keys), str(exc), exc.actual_revision))


def _run_settings_processes(path: Path, patches: list[tuple[str, object]]) -> list[tuple]:
    context = multiprocessing.get_context("spawn")
    ready = context.Queue()
    release = context.Event()
    outcomes = context.Queue()
    processes = [
        context.Process(
            target=_settings_patch_process,
            args=(str(path), key, value, ready, release, outcomes),
        )
        for key, value in patches
    ]
    for process in processes:
        process.start()
    for _process in processes:
        ready.get(timeout=20)
    release.set()
    results = [outcomes.get(timeout=20) for _process in processes]
    for process in processes:
        process.join(timeout=20)
        assert not process.is_alive()
        assert process.exitcode == 0
    return results


def _bookmark(bookmark_id: int, name: str) -> Bookmark:
    return Bookmark(
        id=bookmark_id,
        url=f"https://{name.lower()}.example",
        title=name,
        tags=["preserved"],
        custom_data={"source_id": f"source-{bookmark_id}"},
    )


def test_settings_store_migrates_legacy_and_preserves_unknown_keys(tmp_path):
    path = tmp_path / "settings.json"
    legacy = {
        "theme": "github_dark",
        "future_plugin": {
            "enabled": True,
            "weights": [1, 2, 3],
        },
    }
    path.write_text(json.dumps(legacy), encoding="utf-8")

    store = SettingsStore(path)
    snapshot = store.read()
    saved = store.set(
        "display_density",
        "spacious",
        base_snapshot=snapshot,
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))

    assert envelope["schema"] == SETTINGS_SCHEMA
    assert envelope["version"] == SETTINGS_SCHEMA_VERSION
    assert envelope["revision"] == saved.revision == 2
    assert saved.values["future_plugin"] == legacy["future_plugin"]
    assert saved.values["theme"] == "github_dark"
    assert saved.values["display_density"] == "spacious"


def test_settings_store_rejects_invalid_values_without_overwriting(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.set("theme", "github_dark")
    before = path.read_bytes()

    with pytest.raises(ValueError, match="finite"):
        store.set("invalid", float("nan"))

    assert path.read_bytes() == before


def test_settings_store_refuses_to_replace_unrecoverable_document(tmp_path):
    path = tmp_path / "settings.json"
    damaged = b"{not-json"
    path.write_bytes(damaged)
    store = SettingsStore(path)

    assert store.read().values == {}
    assert store.storage_status.recovery_required
    with pytest.raises(AtomicDocumentRecoveryError):
        store.set("theme", "github_dark")
    assert path.read_bytes() == damaged


def test_settings_store_bounds_disjoint_conflict_retries(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path / "settings.json", conflict_retries=2)
    baseline = store.read()
    attempts = []

    def always_conflict(*_args, **_kwargs):
        attempts.append(True)
        raise AtomicDocumentConflictError("raced")

    monkeypatch.setattr(store._store, "save", always_conflict)
    with pytest.raises(SettingsConflictError, match="changed during 2 merge attempts"):
        store.set("theme", "github_dark", base_snapshot=baseline)
    assert len(attempts) == 2


def test_multiprocess_disjoint_settings_changes_merge_without_loss(tmp_path):
    path = tmp_path / "settings.json"
    SettingsStore(path).patch({"unknown_extension_key": {"keep": True}})

    outcomes = _run_settings_processes(
        path,
        [
            ("theme", "github_light"),
            ("display_density", "compact"),
        ],
    )
    values = SettingsStore(path).read().values

    assert sorted(result[0] for result in outcomes) == ["saved", "saved"]
    assert values == {
        "unknown_extension_key": {"keep": True},
        "theme": "github_light",
        "display_density": "compact",
    }


def _sharing_violation() -> PermissionError:
    error = PermissionError(13, "The process cannot access the file because it is being used by another process")
    error.winerror = 32
    return error


def test_a_settings_save_waits_out_another_process_holding_the_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.set("theme", "github_dark")
    real_replace = private_files.os.replace
    refusals = []

    def held_open_twice(source, destination):
        if Path(destination) == path and len(refusals) < 2:
            refusals.append(destination)
            raise _sharing_violation()
        return real_replace(source, destination)

    monkeypatch.setattr(private_files.os, "replace", held_open_twice)
    store.set("display_density", "compact")

    assert len(refusals) == 2
    assert SettingsStore(path).read().values == {"theme": "github_dark", "display_density": "compact"}
    assert not list(tmp_path.glob(".settings.json.*.tmp"))


def test_a_settings_save_that_stays_refused_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.set("theme", "github_dark")
    before = path.read_bytes()
    real_replace = private_files.os.replace

    def always_held(source, destination):
        if Path(destination) == path:
            raise _sharing_violation()
        return real_replace(source, destination)

    monkeypatch.setattr(private_files, "REPLACE_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(private_files.os, "replace", always_held)
    with pytest.raises(PermissionError):
        store.set("theme", "github_light")

    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".settings.json.*.tmp"))


def _held_open_twice(path: Path, monkeypatch) -> list:
    """Refuse the first two swaps onto ``path`` the way a reader holding it would."""
    real_replace = private_files.os.replace
    refusals = []

    def held(source, destination):
        if Path(destination) == path and len(refusals) < 2:
            refusals.append(destination)
            raise _sharing_violation()
        return real_replace(source, destination)

    monkeypatch.setattr(private_files.os, "replace", held)
    return refusals


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
def test_a_library_save_waits_out_another_process_holding_the_file(tmp_path, monkeypatch, backend, suffix):
    path = tmp_path / f"bookmarks{suffix}"
    manager = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    manager.add_bookmark(_bookmark(1, "First"))
    # A SQLite save writes in place, so its file swap is a backup restore.
    backup = manager.storage._backup_database("held") if backend == "sqlite" else ""
    refusals = _held_open_twice(path, monkeypatch)

    manager.add_bookmark(_bookmark(2, "Second"))
    if backup:
        assert manager.storage.restore_backup(backup)

    assert len(refusals) == 2
    reopened = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    assert {bookmark.id for bookmark in reopened.get_all_bookmarks()} == ({1} if backup else {1, 2})
    assert not list(tmp_path.glob("*.tmp"))


def test_a_category_save_waits_out_another_process_holding_the_file(tmp_path, monkeypatch):
    from bookmark_organizer_pro.core import CategoryManager

    path = tmp_path / "categories.json"
    categories = CategoryManager(path)
    categories.save_categories()
    refusals = _held_open_twice(path, monkeypatch)

    categories.add_category("Held Open Test")

    assert len(refusals) == 2
    assert "Held Open Test" in json.loads(path.read_text(encoding="utf-8"))


def test_multiprocess_same_key_settings_change_surfaces_one_conflict(tmp_path):
    path = tmp_path / "settings.json"
    SettingsStore(path).set("theme", "github_dark")

    outcomes = _run_settings_processes(
        path,
        [
            ("theme", "github_light"),
            ("theme", "dracula"),
        ],
    )
    saved = next(result for result in outcomes if result[0] == "saved")
    conflict = next(result for result in outcomes if result[0] == "conflict")

    assert sorted(result[0] for result in outcomes) == ["conflict", "saved"]
    assert conflict[1] == "theme"
    assert "persisted value was kept" in conflict[2]
    assert SettingsStore(path).read().values["theme"] == saved[2]


def test_production_settings_consumers_use_the_shared_store():
    root = Path(__file__).resolve().parents[1] / "bookmark_organizer_pro"
    expected_boundaries = {
        "launcher.py": "SettingsStore",
        "ui/theme.py": "SettingsStore",
        "ui/density.py": "SettingsStore",
        "ui/treeview.py": "SettingsStore",
        "services/favicons.py": "SettingsStore",
        "app_mixins/lifecycle.py": "load_settings",
        # services/hybrid_search.py used to appear here for the `enable_reranker`
        # lookup. That setting was only read by dead code and both are gone, so
        # the module no longer reads settings at all.
    }
    for relative, boundary in expected_boundaries.items():
        source = (root / relative).read_text(encoding="utf-8")
        assert boundary in source, relative
        assert "SETTINGS_FILE.write_text" not in source, relative
        assert "settings_file.write_text" not in source, relative


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
def test_independent_managers_interleave_writes_without_loss(tmp_path, backend, suffix):
    path = tmp_path / f"bookmarks{suffix}"
    first = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    second = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)

    first.add_bookmark(_bookmark(1, "First"))
    second.add_bookmark(_bookmark(2, "Second"))
    first.update_bookmark(1, title="First updated")
    second.update_bookmark(2, title="Second updated")

    verifier = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    assert {bookmark.id for bookmark in verifier.get_all_bookmarks()} == {1, 2}
    assert verifier.get_bookmark(1).title == "First updated"
    assert verifier.get_bookmark(2).title == "Second updated"
    assert verifier.storage.current_revision() == 4


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
def test_a_server_copy_follows_the_desktop_without_a_file_watcher(
    tmp_path, monkeypatch, backend, suffix
):
    from bookmark_organizer_pro import mcp_server

    path = tmp_path / f"shared{suffix}"
    desktop = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    server = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    monkeypatch.setattr(mcp_server, "SERVICES", SimpleNamespace(bookmark_manager=server))

    shared = desktop.add_bookmark_result(
        "https://shared.example/guide", title="Shared guide", category="Inbox",
    )
    # The server answers from what the desktop saved, not from its own copy.
    found = mcp_server.t_search("Shared guide")
    assert [row["url"] for row in found] == ["https://shared.example/guide"]

    desktop.add_bookmark_result("https://later.example/", title="Later", category="Inbox")
    assert mcp_server.t_toggle_pin(shared.bookmark.id)["is_pinned"] is True

    desktop.add_bookmark_result("https://twice.example/", title="Twice", category="Inbox")
    again = server.add_bookmark_result("https://twice.example/", title="Twice", category="Inbox")
    assert again.created is False

    verifier = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    urls = sorted(bookmark.url for bookmark in verifier.get_all_bookmarks())
    assert urls == [
        "https://later.example/", "https://shared.example/guide", "https://twice.example/",
    ]
    assert verifier.get_bookmark(shared.bookmark.id).is_pinned is True


def _another_program_saves_first(monkeypatch, manager, other, times, name="race"):
    """Have ``other`` save just before each of ``manager``'s next ``times`` writes."""
    real_write = manager._write_storage
    calls = []

    def racing(records, expected_revision):
        if len(calls) < times:
            calls.append(other.add_bookmark_result(
                f"https://{name}{len(calls)}.example/", title=name, category="Inbox",
            ))
        return real_write(records, expected_revision)

    monkeypatch.setattr(manager, "_write_storage", racing)
    return calls


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
def test_a_lost_race_retries_once_then_names_the_edit_it_could_not_save(
    tmp_path, monkeypatch, backend, suffix
):
    from bookmark_organizer_pro.core import UnsavedEditError

    path = tmp_path / f"race{suffix}"
    other = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    desktop = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    desktop.add_bookmark(_bookmark(1, "Original"))

    # One lost race: the edit is carried onto the newer library.
    _another_program_saves_first(monkeypatch, desktop, other, times=1)
    desktop.update_bookmark(1, title="Renamed")
    monkeypatch.undo()
    reread = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    assert reread.get_bookmark(1).title == "Renamed"
    assert reread.get_bookmark(1).tags == ["preserved"]
    assert "https://race0.example/" in {bookmark.url for bookmark in reread.get_all_bookmarks()}

    # The same URL saved by both in the same moment still makes one row.
    real_write = desktop._write_storage

    def same_url_first(records, expected_revision):
        monkeypatch.setattr(desktop, "_write_storage", real_write)
        other.add_bookmark_result("https://same.example/", title="Same", category="Inbox")
        return real_write(records, expected_revision)

    monkeypatch.setattr(desktop, "_write_storage", same_url_first)
    added = desktop.add_bookmark_result("https://same.example/", title="Same", category="Inbox")
    assert added.created is False
    monkeypatch.undo()
    rows = [b for b in desktop.get_all_bookmarks() if b.url == "https://same.example/"]
    assert len(rows) == 1

    # Lost twice: nothing is half saved and the error says which edit was lost.
    _another_program_saves_first(monkeypatch, desktop, other, times=2, name="again")
    with pytest.raises(UnsavedEditError, match='"Renamed"') as lost:
        desktop.update_bookmark(1, title="Renamed again")
    assert lost.value.titles == ("Renamed",)
    assert desktop.get_bookmark(1).title == "Renamed"
    assert desktop._storage_revision == desktop.storage.current_revision()
    assert {"https://again0.example/", "https://again1.example/"} <= {
        bookmark.url for bookmark in desktop.get_all_bookmarks()
    }


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
@pytest.mark.parametrize("operation", ["add", "update", "delete"])
def test_failed_bookmark_mutations_restore_memory_revision_and_disk(
    tmp_path, monkeypatch, backend, suffix, operation
):
    path = tmp_path / f"transaction{suffix}"
    manager = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    manager.add_bookmark(_bookmark(1, "Original"))
    before_state = [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()]
    before_revision = manager._storage_revision
    before_bytes = path.read_bytes()

    if operation == "add":
        mutate = lambda: manager.add_bookmark(_bookmark(2, "Added"))
    elif operation == "update":
        bookmark = manager.get_bookmark(1)
        bookmark.title = "Changed before update"
        mutate = lambda: manager.update_bookmark(bookmark)
    else:
        mutate = lambda: manager.delete_bookmark(1)

    monkeypatch.setattr(manager.storage, "save", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        mutate()

    assert [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()] == before_state
    assert manager._storage_revision == before_revision
    assert path.read_bytes() == before_bytes


def test_nested_batch_failure_rolls_back_even_when_inner_error_is_caught(tmp_path):
    path = tmp_path / "nested-batch.json"
    manager = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend="json")
    manager.add_bookmark(_bookmark(1, "Original"))
    before_state = [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()]
    before_revision = manager._storage_revision
    before_bytes = path.read_bytes()

    with manager.batch():
        manager.add_bookmark(_bookmark(2, "Outer"))
        try:
            with manager.batch():
                manager.add_bookmark(_bookmark(3, "Inner"))
                raise RuntimeError("abort nested transaction")
        except RuntimeError:
            pass
        manager.add_bookmark(_bookmark(4, "After caught failure"))

    assert [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()] == before_state
    assert manager._storage_revision == before_revision
    assert path.read_bytes() == before_bytes


@pytest.mark.parametrize("backend,suffix", [("json", ".json"), ("sqlite", ".sqlite")])
def test_the_rollback_copy_follows_in_place_edits_and_copies_only_what_changed(
    tmp_path, monkeypatch, backend, suffix
):
    from bookmark_organizer_pro.managers import bookmarks as bookmarks_module

    path = tmp_path / f"rollback{suffix}"
    manager = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    with manager.batch():
        for bookmark_id in range(1, 41):
            manager.add_bookmark(_bookmark(bookmark_id, f"Row{bookmark_id}"))

    copies = []
    real_clone = bookmarks_module._clone_bookmark

    def counted_clone(bookmark):
        copies.append(bookmark.id)
        return real_clone(bookmark)

    monkeypatch.setattr(bookmarks_module, "_clone_bookmark", counted_clone)
    # Edited in place, nested data included, then saved through the legacy path.
    first = manager.get_bookmark(1)
    first.custom_data["source_id"] = "edited in place"
    first.tags.append("kept")
    manager.update_bookmark(1, title="Saved edit")
    # One save of one changed record copies that record and nothing else.
    assert copies == [1]
    saved_state = [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()]
    saved_revision = manager._storage_revision
    saved_bytes = path.read_bytes()

    first.title = "Lost"
    first.tags.append("lost")
    first.custom_data["source_id"] = "lost"
    manager.get_bookmark(2).custom_data["source_id"] = "lost too"
    monkeypatch.setattr(
        manager.storage, "save",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )
    with pytest.raises(OSError, match="disk full"):
        manager.save_bookmarks()

    assert [bookmark.to_dict() for bookmark in manager.get_all_bookmarks()] == saved_state
    assert manager.get_bookmark(1).tags == ["preserved", "kept"]
    assert manager.get_bookmark(1).custom_data["source_id"] == "edited in place"
    assert manager._storage_revision == saved_revision
    assert path.read_bytes() == saved_bytes
    monkeypatch.undo()
    reread = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend=backend)
    assert [bookmark.to_dict() for bookmark in reread.get_all_bookmarks()] == saved_state

    # The restored copies are live again: editing one leaves the rollback copy alone.
    manager.get_bookmark(1).custom_data["source_id"] = "after restore"
    assert manager._committed_bookmarks[1].custom_data["source_id"] == "edited in place"


def test_bookmark_update_rejects_identity_changes_and_repairs_live_alias(tmp_path):
    manager = BookmarkManager(
        NO_CATEGORIES, object(), filepath=tmp_path / "immutable-id.json", storage_backend="json"
    )
    manager.add_bookmark(_bookmark(1, "Original"))

    with pytest.raises(ValueError, match="immutable"):
        manager.update_bookmark(1, id=2)
    aliased = manager.get_bookmark(1)
    aliased.id = 2
    with pytest.raises(ValueError, match="immutable"):
        manager.update_bookmark(aliased)

    assert list(manager.bookmarks) == [1]
    assert manager.get_bookmark(1).id == 1
    assert manager.get_bookmark(2) is None


@pytest.mark.parametrize("storage_type,suffix", [(StorageManager, ".json"), (SQLiteStorageManager, ".sqlite")])
def test_simultaneous_stale_writers_commit_once_and_surface_conflict(
    tmp_path, storage_type, suffix
):
    path = tmp_path / f"bookmarks{suffix}"
    left = storage_type(path)
    right = storage_type(path)
    assert left.load() == []
    assert right.load() == []
    barrier = threading.Barrier(2)
    outcomes = []

    def write(storage, bookmark):
        barrier.wait()
        try:
            storage.save([bookmark.to_dict()], expected_revision=0)
            outcomes.append("saved")
        except StorageConflictError:
            outcomes.append("conflict")

    threads = [
        threading.Thread(target=write, args=(left, _bookmark(1, "Left"))),
        threading.Thread(target=write, args=(right, _bookmark(2, "Right"))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert sorted(outcomes) == ["conflict", "saved"]
    assert storage_type(path).current_revision() == 1


def test_a_save_that_loses_the_race_to_make_the_lock_file_waits_for_the_lock(tmp_path):
    import os
    import time

    if os.name != "nt":
        pytest.skip("Windows byte-range locks")
    import msvcrt

    path = tmp_path / "bookmarks.json"
    lock_path = Path(f"{path}.lock")
    lock_path.touch()
    # The other writer made the file and locked its first byte before writing it.
    other = open(lock_path, "r+b", buffering=0)
    msvcrt.locking(other.fileno(), msvcrt.LK_NBLCK, 1)
    storage = StorageManager(path)
    saved, failed = [], []

    def save():
        try:
            saved.append(storage.save([_bookmark(1, "Saved").to_dict()], expected_revision=0))
        except Exception as exc:
            failed.append(exc)

    writer = threading.Thread(target=save)
    waiting = threading.Event()
    real_sleep = time.sleep

    def noting_sleep(seconds):
        if threading.current_thread() is writer:
            waiting.set()
        real_sleep(seconds)

    try:
        with patch("time.sleep", noting_sleep):
            writer.start()
            reached = waiting.wait(30)
            msvcrt.locking(other.fileno(), msvcrt.LK_UNLCK, 1)
            writer.join(30)
    finally:
        other.close()
    assert failed == []
    assert reached, "the save gave up before it waited for the lock"
    assert saved == [1]


def test_json_migrations_are_ordered_verified_and_idempotent(tmp_path):
    path = tmp_path / "bookmarks.json"
    backup_dir = tmp_path / "backups"
    safepoint_dir = backup_dir / "safepoints"
    original = _bookmark(7, "Legacy").to_dict()
    path.write_text(
        json.dumps({"version": 1, "metadata": {"source": "fixture"}, "data": [original]}),
        encoding="utf-8",
    )

    with (
        patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backup_dir),
        patch("bookmark_organizer_pro.core.storage_manager.SAFEPOINT_DIR", safepoint_dir),
    ):
        storage = StorageManager(path)
        loaded = storage.load()
        first_safepoints = list(safepoint_dir.glob("*.json"))
        assert len(first_safepoints) == 1
        hash_path = first_safepoints[0].with_suffix(".sha256")
        assert hash_path.is_file()
        assert hash_path.read_text(encoding="utf-8").split()[0] == hashlib.sha256(
            first_safepoints[0].read_bytes()
        ).hexdigest()

        reloaded = StorageManager(path).load()
        assert len(list(safepoint_dir.glob("*.json"))) == 1

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == StorageManager.CURRENT_VERSION
    assert payload["revision"] == 0
    assert loaded[0].to_dict() == original
    assert reloaded[0].to_dict() == original


def test_json_future_version_is_read_only_with_upgrade_guidance(tmp_path):
    path = tmp_path / "bookmarks.json"
    path.write_text(
        json.dumps(
            {
                "version": StorageManager.CURRENT_VERSION + 1,
                "revision": 9,
                "data": [_bookmark(1, "Future").to_dict()],
            }
        ),
        encoding="utf-8",
    )
    original = path.read_bytes()
    storage = StorageManager(path)

    assert storage.load() == []
    assert storage.status.state == "future_version"
    with pytest.raises(StorageVersionError, match="newer than supported"):
        storage.save([])
    assert path.read_bytes() == original


def test_sqlite_v1_migration_preserves_fields_and_creates_verified_safepoint(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    backup_dir = tmp_path / "backups"
    original = _bookmark(2**63 + 5, "Legacy sqlite").to_dict()
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO metadata VALUES('schema_version', '1')")
        conn.execute(
            SQLiteStorageManager.CREATE_BOOKMARKS_SQL.replace(
                "id TEXT PRIMARY KEY", "id INTEGER PRIMARY KEY"
            )
        )
        conn.execute(
            """
            INSERT INTO bookmarks(
                id, position, url, title, category, parent_category,
                created_at, modified_at, is_pinned, read_later, payload_json
            ) VALUES (?, 0, ?, ?, '', '', '', '', 0, 0, ?)
            """,
            (2**63 - 1, original["url"], original["title"], json.dumps(original)),
        )

    with patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backup_dir):
        storage = SQLiteStorageManager(path)
        loaded = storage.load()
        safepoints = list((backup_dir / "migrations").glob("*.sqlite"))
        assert len(safepoints) == 1
        digest = hashlib.sha256(safepoints[0].read_bytes()).hexdigest()
        assert safepoints[0].with_suffix(".sha256").read_text(
            encoding="utf-8"
        ).split()[0] == digest
        SQLiteStorageManager(path)
        assert len(list((backup_dir / "migrations").glob("*.sqlite"))) == 1

    assert loaded[0].to_dict() == original
    assert storage.get_metadata()["schema_version"] == str(storage.CURRENT_SCHEMA)
    with sqlite3.connect(path) as conn:
        id_type = next(
            row[2] for row in conn.execute("PRAGMA table_info(bookmarks)") if row[1] == "id"
        )
    assert id_type == "TEXT"


def test_sqlite_future_schema_is_not_downgraded(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO metadata VALUES('schema_version', '99')")

    storage = SQLiteStorageManager(path)
    assert storage.status.state == "future_version"
    with pytest.raises(StorageVersionError, match="newer than supported"):
        storage.save([])
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT value FROM metadata WHERE key = 'schema_version'"
        ).fetchone()[0] == "99"


def test_sqlite_corrupt_file_is_preserved_and_manager_stays_write_locked(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    recovery_dir = tmp_path / "recovery"
    damaged = b"SQLite format 3\x00" + (b"damaged" * 50)
    path.write_bytes(damaged)

    with patch("bookmark_organizer_pro.core.sqlite_storage.RECOVERY_DIR", recovery_dir):
        manager = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend="sqlite")

        assert manager.recovery_required
        assert manager.get_all_bookmarks() == []
        preserved = list(recovery_dir.glob("*.sqlite"))
        assert len(preserved) == 1
        assert preserved[0].read_bytes() == damaged
        with pytest.raises(StorageRecoveryRequiredError, match="Restore a verified backup"):
            manager.add_bookmark(_bookmark(9, "Blocked"))
        assert path.read_bytes() == damaged


def test_sqlite_malformed_row_requires_explicit_salvage(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    recovery_dir = tmp_path / "recovery"
    storage = SQLiteStorageManager(path)
    storage.save([_bookmark(1, "Valid").to_dict()])
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            """
            INSERT INTO bookmarks(id, position, url, title, payload_json)
            VALUES('2', 2, 'https://bad.example', 'Bad', '{not json')
            """
        )
        conn.commit()
    finally:
        conn.close()

    with patch("bookmark_organizer_pro.core.sqlite_storage.RECOVERY_DIR", recovery_dir):
        assert storage.load() == []
        assert storage.status.state == "corrupt"
        recovered = storage.salvage()
        assert [bookmark.id for bookmark in recovered] == [1]
        preserved = Path(storage.commit_salvage(recovered))

    assert preserved.is_file()
    assert [bookmark.id for bookmark in storage.load()] == [1]
    assert storage.status.state == "valid"


def test_sqlite_save_writes_only_the_rows_that_changed(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    storage = SQLiteStorageManager(path)
    first, second, third = (_bookmark(i, name) for i, name in enumerate(("A", "B", "C"), 1))
    storage.save([item.to_dict() for item in (first, second, third)])
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE written(what TEXT)")
        conn.execute(
            "CREATE TRIGGER put AFTER INSERT ON bookmarks "
            "BEGIN INSERT INTO written VALUES('put ' || NEW.id); END"
        )
        conn.execute(
            "CREATE TRIGGER gone AFTER DELETE ON bookmarks "
            "BEGIN INSERT INTO written VALUES('gone ' || OLD.id); END"
        )
    conn.close()

    second.title = "B, renamed"
    storage.save([item.to_dict() for item in (first, second, _bookmark(4, "D"))])

    conn = sqlite3.connect(path)
    written = sorted(row[0] for row in conn.execute("SELECT what FROM written"))
    conn.close()
    assert written == ["gone 3", "put 2", "put 4"]
    assert [(item.id, item.title) for item in SQLiteStorageManager(path).load()] == [
        (1, "A"), (2, "B, renamed"), (4, "D"),
    ]


def test_sqlite_save_reparses_only_changed_records_and_sees_nested_edits(tmp_path):
    from bookmark_organizer_pro.core import sqlite_storage

    path = tmp_path / "bookmarks.sqlite"
    storage = SQLiteStorageManager(path)
    rows = [_bookmark(i, f"Row{i}") for i in range(1, 6)]
    rows[0].custom_data["history"] = ["first"]
    storage.save([item.to_dict() for item in rows])

    parsed = []
    real_from_dict = Bookmark.from_dict

    def counted_from_dict(data):
        parsed.append(data.get("id"))
        return real_from_dict(data)

    # Edited inside a list the record shares with the live bookmark, so only
    # its contents differ from the last save.
    rows[0].custom_data["history"].append("second")
    with patch.object(sqlite_storage.Bookmark, "from_dict", side_effect=counted_from_dict):
        storage.save([item.to_dict() for item in rows], expected_revision=storage.revision)

    assert parsed == [1]
    reloaded = SQLiteStorageManager(path).load()
    assert reloaded[0].custom_data["history"] == ["first", "second"]
    assert [item.to_dict() for item in reloaded] == [item.to_dict() for item in rows]


def test_sqlite_restore_rejects_tampering_and_recovers_verified_backup(tmp_path):
    path = tmp_path / "bookmarks.sqlite"
    backup_dir = tmp_path / "backups"
    recovery_dir = tmp_path / "recovery"
    with (
        patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backup_dir),
        patch("bookmark_organizer_pro.core.sqlite_storage.RECOVERY_DIR", recovery_dir),
    ):
        storage = SQLiteStorageManager(path)
        storage.save([_bookmark(1, "First").to_dict()])
        storage.save([_bookmark(2, "Second").to_dict()])
        backup_name = storage.get_backups()[0][0]
        backup_path = backup_dir / backup_name
        original_backup = backup_path.read_bytes()

        backup_path.write_bytes(original_backup + b"tampered")
        assert not storage.restore_backup(backup_name)
        backup_path.write_bytes(original_backup)

        path.write_bytes(b"broken sqlite")
        damaged = SQLiteStorageManager(path)
        assert damaged.recovery_required
        assert damaged.restore_backup(backup_name)
        assert [bookmark.id for bookmark in damaged.load()] == [1]


def _open_default_library(folder):
    """Open a library the way every program does at launch, naming no backend."""
    return BookmarkManager(NO_CATEGORIES, object(), filepath=folder / "master_bookmarks.json")


def _ids(manager):
    return {bookmark.id for bookmark in manager.get_all_bookmarks()}


def test_moving_to_sqlite_carries_running_programs_and_the_next_launch(tmp_path):
    library = tmp_path / "master_bookmarks.json"
    desktop = _open_default_library(tmp_path)
    desktop.add_bookmark(_bookmark(1, "First"))
    # Left by an earlier copy. Being there doesn't make it the library.
    SQLiteStorageManager(library.with_suffix(".sqlite")).save(
        [_bookmark(99, "Old").to_dict()]
    )
    saving, server = _open_default_library(tmp_path), _open_default_library(tmp_path)
    assert server.storage_backend == "json"
    json_before = library.read_bytes()

    moved = desktop.move_to_sqlite()

    # One save that was past its checks when the move finished, one ordinary add.
    saving.bookmarks[2] = _bookmark(2, "Second")
    saving.save_bookmarks()
    server.add_bookmark(_bookmark(3, "Third"))
    desktop.add_bookmark(_bookmark(4, "Fourth"))

    reopened = _open_default_library(tmp_path)
    assert reopened.storage_backend == "sqlite"
    assert _ids(reopened) == {1, 2, 3, 4}
    assert moved.count == 1
    assert library.read_bytes() == json_before
    assert desktop.restore_backup(moved.replaced_backup)
    assert _ids(desktop) == {99}


def test_a_failed_move_to_sqlite_keeps_json_and_puts_the_old_database_back(tmp_path):
    library = tmp_path / "master_bookmarks.json"
    database = library.with_suffix(".sqlite")
    desktop = _open_default_library(tmp_path)
    desktop.add_bookmark(_bookmark(1, "First"))
    SQLiteStorageManager(database).save([_bookmark(99, "Old").to_dict()])
    json_before = library.read_bytes()

    # The last step, once the new file is already in place.
    with (
        patch(
            "bookmark_organizer_pro.managers.bookmarks.save_storage_backend",
            side_effect=OSError("disk full"),
        ),
        pytest.raises(OSError, match="disk full"),
    ):
        desktop.move_to_sqlite()

    assert library.read_bytes() == json_before
    assert [bookmark.id for bookmark in SQLiteStorageManager(database).load()] == [99]
    assert not [item.name for item in tmp_path.iterdir() if item.name.endswith(".tmp")]
    desktop.add_bookmark(_bookmark(2, "Second"))
    reopened = _open_default_library(tmp_path)
    assert reopened.storage_backend == "json"
    assert _ids(reopened) == {1, 2}


def test_a_bundle_holds_the_moved_library_and_reopens_without_a_saved_choice(tmp_path):
    from bookmark_organizer_pro.services.recovery_bundle import (
        create_recovery_bundle,
        restore_recovery_bundle,
    )

    source, restored = tmp_path / "source", tmp_path / "restored"
    source.mkdir()
    desktop = _open_default_library(source)
    desktop.add_bookmark(_bookmark(1, "First"))
    desktop.move_to_sqlite()
    desktop.add_bookmark(_bookmark(2, "After the move"))

    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)
    result = restore_recovery_bundle(bundle, data_dir=restored, dry_run=False)
    (restored / "settings.json").unlink()

    assert result.storage_backend == "sqlite"
    assert _ids(_open_default_library(restored)) == {1, 2}


@pytest.mark.parametrize("reloaded_first", [False, True])
def test_saving_a_held_bookmark_keeps_another_programs_edit_to_it(tmp_path, reloaded_first):
    # R-348: a held object used to be copied over the fresh record whole, so
    # the tag another program had just added vanished on the desktop's save.
    path = tmp_path / "bookmarks.json"
    desktop = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend="json")
    desktop.add_bookmark(_bookmark(1, "First"))
    held = desktop.get_bookmark(1)

    cli = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend="json")
    cli.update_bookmark(1, tags=["preserved", "from-cli"], title="Renamed by the CLI")
    if reloaded_first:
        assert desktop.refresh_if_changed()

    held.title = "Renamed on the desktop"
    desktop.update_bookmark(held)

    saved = BookmarkManager(NO_CATEGORIES, object(), filepath=path, storage_backend="json").get_bookmark(1)
    assert saved.tags == ["preserved", "from-cli"]
    # Both renamed it, and the later save wins.
    assert saved.title == "Renamed on the desktop"
