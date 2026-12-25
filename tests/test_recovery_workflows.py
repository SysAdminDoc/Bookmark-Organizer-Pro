"""Focused tests for non-blocking recovery services and durable category undo."""

from __future__ import annotations

import argparse
import contextlib
import json
import threading
import zipfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import bookmark_organizer_pro.constants as app_constants
from bookmark_organizer_pro.app_mixins import tools_data as tools_data_module
from bookmark_organizer_pro.app_mixins.tools import ToolsActionsMixin
from bookmark_organizer_pro.cli import BookmarkCLI
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark, Category
from bookmark_organizer_pro.services.category_delete_recovery import CategoryDeleteRecovery
from bookmark_organizer_pro.services.encryption import EncryptedStore
from bookmark_organizer_pro.services.recovery_bundle import MANIFEST_NAME, create_trash_purge_bundle
from bookmark_organizer_pro.services.recovery_workflow import RecoveryWorkflow
from bookmark_organizer_pro.ui import full_backup as full_backup_module
from bookmark_organizer_pro.ui import workflow_selective_export as export_module
from bookmark_organizer_pro.ui.live_workflow import LiveWorkflowDialog
from bookmark_organizer_pro.ui.workflow_selective_export import (
    EXPORT_FORMATS,
    FORMATS_BY_KEY,
    RecoveryKeyWindow,
    SelectiveExportDialog,
)
from tests.fake_tk import FakeRoot, shown_text


@dataclass
class _Status:
    path: Path
    count: int
    recovery_required: bool = False


class _RecoveryManager:
    def __init__(self, tmp_path: Path):
        self.filepath = tmp_path / "bookmarks.json"
        self.filepath.write_text("[]", encoding="utf-8")
        self.bookmarks = [Bookmark(id=1, url="https://example.com", title="Example")]
        self.storage_status = _Status(self.filepath, 1)
        self.recovery_required = False
        self.recovery_message = ""
        self.restores: list[str] = []
        self.restore_ok = True

    def list_backups(self):
        return [("backup.json", None, 2)]

    def create_safepoint(self, _label):
        return "safepoints/pre-restore.json"

    def restore_backup(self, name):
        self.restores.append(name)
        return self.restore_ok or name.startswith("safepoints/")

    def get_all_bookmarks(self):
        return list(self.bookmarks)


def test_restore_failure_rolls_back_and_reports_preserved_source(tmp_path):
    manager = _RecoveryManager(tmp_path)
    manager.restore_ok = False
    progress = []

    result = RecoveryWorkflow(manager, lambda *event: progress.append(event)).restore("backup.json")

    assert not result.success
    assert manager.restores == ["backup.json", "safepoints/pre-restore.json"]
    assert result.preserved_source == "safepoints/pre-restore.json"
    assert "previous library was restored" in result.summary
    assert [event[1] for event in progress] == [
        "Selected recovery source",
        "Protected current library",
    ]


def test_restore_success_has_validated_terminal_progress(tmp_path):
    manager = _RecoveryManager(tmp_path)
    progress = []

    result = RecoveryWorkflow(manager, lambda *event: progress.append(event)).restore("backup.json")

    assert result.success
    assert result.recovered_count == 1
    assert progress[-1][1] == "Validated restored library"
    assert "validated 1 bookmark" in result.summary


def test_live_workflow_external_runner_terminal_state_without_desktop():
    dialog = LiveWorkflowDialog.__new__(LiveWorkflowDialog)
    scheduled = []
    dialog._schedule_pump = lambda: scheduled.append(True)
    dialog._finished = False
    dialog._finish_summary = None
    dialog._finish_outcome = "success"

    dialog.start()
    dialog.signal_finish("Restore failed validation", outcome="error")

    assert scheduled == [True]
    assert dialog._finished
    assert dialog._finish_summary == "Restore failed validation"
    assert dialog._finish_outcome == "error"


def test_live_workflow_worker_only_enqueues_until_main_thread_drain():
    dialog = LiveWorkflowDialog.__new__(LiveWorkflowDialog)
    dialog._worker_events = deque()
    dialog._worker_event_lock = threading.Lock()
    dialog._dispatcher = None
    dialog._accept_events = True
    dialog._finished = False
    dialog._finish_summary = None
    dialog._finish_outcome = "success"

    worker = threading.Thread(
        target=lambda: dialog.signal_finish("Worker finished", outcome="warning")
    )
    worker.start()
    worker.join(timeout=5)

    assert not dialog._finished
    assert len(dialog._worker_events) == 1
    dialog._drain_worker_events()
    assert dialog._finished
    assert dialog._finish_summary == "Worker finished"
    assert dialog._finish_outcome == "warning"


class _CategoryManager:
    def __init__(self, path: Path):
        self.filepath = path
        self.categories = {
            "Dev": Category("Dev", patterns=["github.com"], icon="D"),
            "Uncategorized / Needs Review": Category("Uncategorized / Needs Review", icon="?"),
        }
        self.save_categories()

    def save_categories(self):
        self.filepath.write_text(
            json.dumps({name: category.to_dict() for name, category in self.categories.items()}),
            encoding="utf-8",
        )

    def _rebuild_patterns(self):
        return None


class _CategoryBookmarkManager:
    def __init__(self):
        self.bookmarks = {
            1: Bookmark(id=1, url="https://example.com/1", title="One", category="Dev"),
            2: Bookmark(id=2, url="https://example.com/2", title="Two", category="Dev"),
        }
        self.snapshots = {}
        self.fail_updates = False

    def get_bookmarks_by_category(self, category):
        return [bookmark for bookmark in self.bookmarks.values() if bookmark.category == category]

    def get_bookmark(self, bookmark_id):
        return self.bookmarks.get(bookmark_id)

    def update_bookmark(self, bookmark):
        if self.fail_updates:
            self.fail_updates = False
            raise OSError("simulated bookmark write failure")
        self.bookmarks[bookmark.id] = bookmark
        return bookmark

    def create_safepoint(self, label):
        name = f"safepoints/{label}-{len(self.snapshots)}.json"
        self.snapshots[name] = {key: value.category for key, value in self.bookmarks.items()}
        return name

    def restore_backup(self, name):
        snapshot = self.snapshots.get(name)
        if snapshot is None:
            return False
        for bookmark_id, category in snapshot.items():
            self.bookmarks[bookmark_id].category = category
        return True

    def batch(self):
        return contextlib.nullcontext()


def test_category_delete_recovery_survives_restart(tmp_path):
    categories = _CategoryManager(tmp_path / "categories.json")
    bookmarks = _CategoryBookmarkManager()
    path = tmp_path / "category-delete.json"

    first_session = CategoryDeleteRecovery(categories, bookmarks, path)
    record = first_session.delete("Dev")
    assert record["state"] == "ready"
    assert "Dev" not in categories.categories
    assert {bookmark.category for bookmark in bookmarks.bookmarks.values()} == {
        "Uncategorized / Needs Review"
    }

    restarted = CategoryDeleteRecovery(categories, bookmarks, path)
    assert restarted.pending()["name"] == "Dev"
    name, restored = restarted.restore()

    assert (name, restored) == ("Dev", 2)
    assert "Dev" in categories.categories
    assert {bookmark.category for bookmark in bookmarks.bookmarks.values()} == {"Dev"}
    assert restarted.pending() is None


def test_category_delete_failure_rolls_back_to_durable_safepoint(tmp_path):
    categories = _CategoryManager(tmp_path / "categories.json")
    bookmarks = _CategoryBookmarkManager()
    bookmarks.fail_updates = True
    recovery = CategoryDeleteRecovery(categories, bookmarks, tmp_path / "category-delete.json")

    try:
        recovery.delete("Dev")
    except RuntimeError as exc:
        assert "rollback completed" in str(exc)
        assert "bookmark safepoint" in str(exc)
    else:  # pragma: no cover - assertion guard
        raise AssertionError("category deletion unexpectedly succeeded")

    assert "Dev" in categories.categories
    assert {bookmark.category for bookmark in bookmarks.bookmarks.values()} == {"Dev"}
    assert recovery.pending() is None


def _purge_library(root: Path) -> BookmarkManager:
    root.mkdir(parents=True, exist_ok=True)
    return BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.json",
    )


def _trashed_with_copy(manager: BookmarkManager, bookmark_id: int, **fields) -> Path:
    snapshots = manager.filepath.parent / "snapshots"
    snapshots.mkdir(exist_ok=True)
    copy = snapshots / f"{bookmark_id}.html"
    copy.write_text(f"<p>{bookmark_id}</p>", encoding="utf-8")
    manager.add_bookmark(Bookmark(
        id=bookmark_id,
        url=f"https://example.com/purge/{bookmark_id}",
        title=f"Purge {bookmark_id}",
        snapshot_path=str(copy),
        **fields,
    ))
    assert manager.move_to_trash(bookmark_id)
    return copy


def test_purge_lets_reads_through_and_bundles_only_the_purged_rows(tmp_path):
    manager = _purge_library(tmp_path / "library")
    kept_copy = _trashed_with_copy(manager, 2)
    assert manager.restore_from_trash(2)
    purged_copy = _trashed_with_copy(manager, 1)
    entered, release = threading.Event(), threading.Event()

    def slow_bundle(destination, **kwargs):
        entered.set()
        assert release.wait(30)
        return create_trash_purge_bundle(destination, **kwargs)

    outcome = {}
    purge = threading.Thread(
        target=lambda: outcome.update(result=manager.purge_trash([1], recovery_bundle_factory=slow_bundle)),
        daemon=True,
    )
    purge.start()
    assert entered.wait(30)
    reads = {}
    reader = threading.Thread(
        target=lambda: reads.update(
            live=[bookmark.id for bookmark in manager.get_all_bookmarks()],
            trash=[bookmark.id for bookmark in manager.get_trash()],
        ),
        daemon=True,
    )
    reader.start()
    reader.join(10)
    alive = reader.is_alive()
    release.set()
    purge.join(30)

    assert not alive, "a read waited on the purge"
    assert reads == {"live": [2], "trash": [1]}
    result = outcome["result"]
    assert result.success, result.errors
    assert not purged_copy.exists() and kept_copy.exists()
    with zipfile.ZipFile(result.recovery_bundle) as archive:
        names = set(archive.namelist())
        rows = json.loads(archive.read("library/master_bookmarks.json"))["data"]
    assert [row["id"] for row in rows] == [1]
    assert "library/snapshots/1.html" in names
    assert "library/snapshots/2.html" not in names


def test_purge_save_failure_keeps_every_file_and_record(tmp_path):
    manager = _purge_library(tmp_path / "library")
    copy = _trashed_with_copy(manager, 5)

    def refuse(*_args, **_kwargs):
        raise OSError("simulated disk error")

    manager.storage.save = refuse
    result = manager.purge_trash([5])

    assert not result.success
    assert result.purged_ids == ()
    assert "simulated disk error" in " ".join(result.errors)
    assert copy.read_text(encoding="utf-8") == "<p>5</p>"
    assert manager.get_bookmark(5, include_deleted=True).is_deleted


def test_purge_skips_a_foreign_file_and_keeps_five_bundles(tmp_path):
    manager = _purge_library(tmp_path / "library")
    outside = tmp_path / "elsewhere" / "notes.txt"
    outside.parent.mkdir()
    outside.write_text("not ours", encoding="utf-8")
    inside = _trashed_with_copy(manager, 7, extracted_text_path=str(outside))
    _trashed_with_copy(manager, 8)

    result = manager.purge_trash(None)

    assert result.success, result.errors
    assert result.purged_ids == (7, 8)
    assert result.skipped_paths == (str(outside),)
    assert outside.read_text(encoding="utf-8") == "not ours"
    assert not inside.exists()

    for bookmark_id in range(20, 26):
        _trashed_with_copy(manager, bookmark_id)
        assert manager.purge_trash([bookmark_id]).success
    bundles = sorted((manager.filepath.parent / "backups" / "trash").glob("trash_purge_*.zip"))
    assert len(bundles) == 5
    with zipfile.ZipFile(bundles[-1]) as archive:
        rows = json.loads(archive.read("library/master_bookmarks.json"))["data"]
    assert [row["id"] for row in rows] == [25]


class _InlineThread:
    """Runs a worker at start(), so a test sees its result at once."""

    def __init__(self, target=None, name=None, daemon=None):
        self._target = target

    def start(self):
        self._target()


class _Desktop:
    """The parts of the main window that full backup and restore talk to."""

    _back_up_everything = ToolsActionsMixin._back_up_everything
    _finish_full_backup = ToolsActionsMixin._finish_full_backup
    _restore_everything = ToolsActionsMixin._restore_everything
    _after_full_restore = ToolsActionsMixin._after_full_restore

    def __init__(self, root, manager):
        self.root = root
        self.bookmark_manager = manager
        self.statuses: list[str] = []
        self.toasts: list[tuple[str, str]] = []
        self.refreshed = 0

    def _set_status(self, message):
        self.statuses.append(message)

    def _toast(self, message, kind="info"):
        self.toasts.append((message, kind))

    def _post_to_ui(self, callback):
        callback()
        return True

    def _refresh_all(self):
        self.refreshed += 1


def _library_with(root: Path, title: str, category: str) -> BookmarkManager:
    manager = _purge_library(root)
    copy = root / "snapshots" / "1.html"
    copy.parent.mkdir(exist_ok=True)
    copy.write_text(f"<p>{title}</p>", encoding="utf-8")
    manager.category_manager.add_category(category)
    manager.add_bookmark(Bookmark(
        id=1, url="https://example.com/one", title=title, category=category,
        tags=[category.lower()], snapshot_path=str(copy),
    ))
    return manager


def _manifest_entries(bundle: Path) -> set[tuple[str, str, int]]:
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read(MANIFEST_NAME))
    return {
        (entry["relative_path"], entry["sha256"], entry["size"])
        for entry in manifest["entries"] if entry["relative_path"]
    }


def _restored_bytes(root: Path, relative: str) -> bytes:
    # Saved-copy paths point into whichever folder took the restore.
    data = (root / relative).read_bytes()
    folder = root.resolve()
    for form in (str(folder), json.dumps(str(folder))[1:-1], folder.as_posix()):
        data = data.replace(form.encode("utf-8"), b"<library>")
    return data


def test_desktop_backup_and_restore_match_the_cli(tmp_path, monkeypatch):
    source = tmp_path / "source"
    _library_with(source, "From the backup", "Research")
    desktop_target = tmp_path / "desktop"
    cli_target = tmp_path / "cli"
    desktop_manager = _library_with(desktop_target, "Keep me", "Old")
    _library_with(cli_target, "Keep me", "Old")
    cli = BookmarkCLI()
    monkeypatch.setattr(tools_data_module, "threading", SimpleNamespace(Thread=_InlineThread))
    monkeypatch.setattr(full_backup_module, "threading", SimpleNamespace(Thread=_InlineThread))
    desktop = _Desktop(FakeRoot(), desktop_manager)

    monkeypatch.setattr(app_constants, "DATA_DIR", source)
    desktop_bundle = tmp_path / "desktop-backup.zip"
    cli_bundle = tmp_path / "cli-backup.zip"
    desktop._back_up_everything(str(desktop_bundle))
    assert cli.run(["recovery-bundle", "create", str(cli_bundle)]) == 0
    assert desktop.toasts[-1][1] == "success", desktop.toasts
    assert desktop.toasts[-1][0].startswith("Backed up everything to desktop-backup.zip")
    assert _manifest_entries(desktop_bundle) == _manifest_entries(cli_bundle)

    monkeypatch.setattr(app_constants, "DATA_DIR", desktop_target)
    dialog = desktop._restore_everything(str(desktop_bundle))
    shown = shown_text(dialog)
    assert any(text.startswith("This backup checks out:") for text in shown), shown
    assert "Replace master_bookmarks.json" in shown
    assert dialog.restore_button.state == "normal"
    assert [bm.title for bm in desktop_manager.get_all_bookmarks()] == ["Keep me"]

    dialog._restore()
    assert dialog.result.applied
    assert dialog.restore_button.state == "disabled"
    assert desktop.refreshed == 1
    assert desktop.toasts[-1] == (
        "Restored 1 bookmark from the backup. Restart the app to load its settings, "
        "flows and rules too.",
        "success",
    )
    assert [bm.title for bm in desktop_manager.get_all_bookmarks()] == ["From the backup"]
    assert "Research" in desktop_manager.category_manager.get_sorted_categories()

    monkeypatch.setattr(app_constants, "DATA_DIR", cli_target)
    assert cli.run(["recovery-bundle", "restore", str(cli_bundle), "--apply"]) == 0
    for relative, _digest, _size in _manifest_entries(cli_bundle):
        assert _restored_bytes(desktop_target, relative) == _restored_bytes(cli_target, relative), relative


def test_export_dialog_lists_and_writes_every_format_the_cli_can(tmp_path, monkeypatch):
    parser = BookmarkCLI.__new__(BookmarkCLI)._build_parser()
    commands = next(
        action.choices for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    writers = {name for name in commands if name.endswith("-export")} | {"export", "json-feed", "encrypt"}
    assert writers <= {spec.cli_command for spec in EXPORT_FORMATS}

    manager = _library_with(tmp_path / "library", "Exported", "Research")
    toasts = []
    monkeypatch.setattr(
        export_module, "ToastNotification",
        SimpleNamespace(show=lambda _owner, message, kind, duration=0: toasts.append((message, kind))),
    )
    monkeypatch.setattr(export_module, "threading", SimpleNamespace(Thread=_InlineThread))
    root = FakeRoot()
    dialog = SelectiveExportDialog(root, manager, post_to_ui=lambda callback: callback())
    assert set(dialog.format_buttons) == set(FORMATS_BY_KEY)

    bookmarks = dialog._selected_bookmarks()
    out = tmp_path / "out"
    out.mkdir()
    for spec in EXPORT_FORMATS:
        if spec.key == "encrypted":
            continue
        target = out / (spec.key if spec.filetype is None else f"{spec.key}{spec.filetype[1].lstrip('*')}")
        written, left_out, key = dialog._write_selected(spec.key, bookmarks, str(target))
        assert (written, left_out, key) == (1, 0, ""), spec.key
        assert target.is_file() or any(target.rglob("*.md")), spec.key

    dialog.format_var.set("encrypted")
    dialog._update_export_summary()
    assert dialog.export_button.state == "disabled"
    dialog.passphrase_var.set("correct horse battery")
    dialog._update_export_summary()
    assert dialog.export_button.state == "normal"
    locked = out / "library.enc"
    monkeypatch.setattr(export_module.filedialog, "asksaveasfilename", lambda **_kwargs: str(locked))
    dialog._export()

    assert dialog.result == {"filepath": str(locked), "format": "encrypted", "count": 1, "left_out": 0}
    assert toasts == [("Exported 1 bookmark to library.enc.", "success")]
    key_window = next(child for child in root.children.values() if isinstance(child, RecoveryKeyWindow))
    payload = json.loads(EncryptedStore.decrypt_with_recovery_key(locked.read_bytes(), key_window.key_var.get()))
    assert [row["title"] for row in payload["bookmarks"]] == ["Exported"]


def test_cli_encrypt_writes_a_file_its_recovery_key_opens(tmp_path, capsys):
    source = tmp_path / "library.json"
    source.write_text('{"bookmarks": []}', encoding="utf-8")
    locked = tmp_path / "nested" / "library.enc"

    code = BookmarkCLI.__new__(BookmarkCLI).run(["encrypt", "correct horse battery", str(source), str(locked)])

    assert code == 0
    out = capsys.readouterr().out
    assert f"encrypted -> {locked}" in out
    key = out.split("RECOVERY KEY", 1)[1].splitlines()[1].strip()
    assert EncryptedStore.decrypt_with_recovery_key(locked.read_bytes(), key) == source.read_bytes()
    assert EncryptedStore("correct horse battery").decrypt(locked.read_bytes()) == source.read_bytes()
