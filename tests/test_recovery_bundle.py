"""Integration coverage for checksummed full-library recovery bundles."""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from pathlib import Path

import pytest

import bookmark_organizer_pro.services.recovery_bundle as recovery_bundle_module
from bookmark_organizer_pro.cli import BookmarkCLI
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.core.sqlite_storage import SQLiteStorageManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentConflictError,
    AtomicDocumentStore,
)
from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
from bookmark_organizer_pro.services.reader_progress import ReaderProgressStore
from bookmark_organizer_pro.services.recovery_bundle import (
    INDEX_NAME,
    MANIFEST_NAME,
    create_recovery_bundle,
    restore_recovery_bundle,
    validate_recovery_bundle,
    verify_recovery_bundle_coverage,
)
from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore


def _write_library(root: Path, *, title: str = "Original") -> None:
    (root / "snapshots").mkdir(parents=True)
    (root / "extracted").mkdir()
    snapshot = root / "snapshots" / "1.html"
    history_snapshot = root / "snapshots" / "1" / "history" / "v1.html"
    history_snapshot.parent.mkdir(parents=True)
    extracted = root / "extracted" / "1.txt"
    snapshot.write_text("<html>saved</html>", encoding="utf-8")
    history_snapshot.write_text("<html>older</html>", encoding="utf-8")
    extracted.write_text("saved article", encoding="utf-8")
    bookmark = {
        "id": 1,
        "url": "https://example.com/article",
        "title": title,
        "category": "Research",
        "tags": ["portable"],
        "snapshot_path": str(snapshot.resolve()),
        "extracted_text_path": str(extracted.resolve()),
    }
    (root / "master_bookmarks.json").write_text(
        json.dumps({"version": 4, "metadata": {"count": 1}, "data": [bookmark]}),
        encoding="utf-8",
    )
    fixtures = {
        "categories.json": {"Research": ["example.com"]},
        "tags.json": {"portable": {"count": 1}},
        "settings.json": {"theme": "studio_dark"},
        "reader_annotations.json": {"version": 1, "highlights": [{"bookmark_id": 1}]},
        "reader_progress.json": {"progress": [{"bookmark_id": 1, "state": "in_progress", "position": 8}]},
        "flows.json": {"version": 1, "flows": [{"name": "Investigation"}]},
        "feeds.json": {"version": 1, "feeds": [{"url": "https://example.com/feed"}]},
        "smart_collections.json": {"version": 1, "collections": [{"name": "Research"}]},
        "saved_searches.json": {"version": 2, "searches": {"Docs": "tag:docs"}},
        "snapshot_history.json": {"versions": [{"bookmark_id": 1, "path": str(history_snapshot)}]},
    }
    for name, payload in fixtures.items():
        (root / name).write_text(json.dumps(payload), encoding="utf-8")


def test_bundle_round_trip_restores_full_library_and_rewrites_portable_paths(tmp_path):
    source = tmp_path / "source"
    restored = tmp_path / "restored"
    source.mkdir()
    _write_library(source)
    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)

    report = validate_recovery_bundle(bundle)
    assert report.valid
    assert report.rebuild == {
        "embeddings": True,
        "full_text_index": True,
        "reason": "Search indexes are rebuildable and intentionally excluded from recovery bundles.",
    }
    assert {
        "master_bookmarks.json",
        "categories.json",
        "tags.json",
        "settings.json",
        "reader_annotations.json",
        "reader_progress.json",
        "flows.json",
        "feeds.json",
        "smart_collections.json",
        "saved_searches.json",
        "snapshots/1.html",
        "snapshots/1/history/v1.html",
        "snapshot_history.json",
        "extracted/1.txt",
    }.issubset(report.contents)

    result = restore_recovery_bundle(bundle, data_dir=restored, dry_run=False)
    assert result.applied
    assert Path(result.rollback_bundle).is_file()
    assert (restored / "snapshots" / "1.html").read_text(encoding="utf-8") == "<html>saved</html>"
    assert (restored / "snapshots" / "1" / "history" / "v1.html").read_text(encoding="utf-8") == "<html>older</html>"
    history_envelope = json.loads((restored / "snapshot_history.json").read_text(encoding="utf-8"))
    history_record = history_envelope["document"]["versions"][0]
    assert history_record["path"] == str((restored / "snapshots" / "1" / "history" / "v1.html").resolve())
    payload = json.loads((restored / "master_bookmarks.json").read_text(encoding="utf-8"))
    bookmark = payload["data"][0]
    assert bookmark["snapshot_path"] == str((restored / "snapshots" / "1.html").resolve())
    assert bookmark["extracted_text_path"] == str((restored / "extracted" / "1.txt").resolve())
    assert json.loads((restored / "reader_annotations.json").read_text())["highlights"]
    assert json.loads((restored / "reader_progress.json").read_text())["progress"][0]["state"] == "in_progress"


def test_restore_defaults_to_non_mutating_dry_run(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _write_library(source, title="Bundle")
    _write_library(target, title="Keep me")
    before = (target / "master_bookmarks.json").read_bytes()
    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)

    result = restore_recovery_bundle(bundle, data_dir=target)

    assert result.report.valid
    assert not result.applied
    assert result.rollback_bundle == ""
    assert (target / "master_bookmarks.json").read_bytes() == before
    assert not (target / "backups" / "recovery_bundles").exists()


def test_dry_run_plans_exact_state_and_backend_switch_without_mutating(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _write_library(source, title="Bundle")
    _write_library(target, title="Keep me")
    current = json.loads((target / "master_bookmarks.json").read_text(encoding="utf-8"))
    SQLiteStorageManager(target / "master_bookmarks.sqlite").save(current["data"])
    stale = target / "snapshots" / "stale.html"
    stale.write_text("stale", encoding="utf-8")
    before = {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob("*") if path.is_file()}
    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)

    result = restore_recovery_bundle(bundle, data_dir=target)

    actions = {(action.kind, action.path) for action in result.report.actions}
    assert result.report.storage_backend == "json"
    assert ("backend-switch", "master_bookmarks.json") in actions
    assert ("delete", "master_bookmarks.sqlite") in actions
    assert ("delete", "snapshots/stale.html") in actions
    assert ("update", "master_bookmarks.json") in actions
    after = {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob("*") if path.is_file()}
    assert after == before


def test_apply_installs_exact_members_retires_alternate_and_verifies_checkpoint(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _write_library(source, title="Bundle")
    _write_library(target, title="Old")
    old = json.loads((target / "master_bookmarks.json").read_text(encoding="utf-8"))
    SQLiteStorageManager(target / "master_bookmarks.sqlite").save(old["data"])
    (target / "snapshots" / "stale.html").write_text("stale", encoding="utf-8")
    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)

    result = restore_recovery_bundle(bundle, data_dir=target, dry_run=False)

    assert result.applied
    assert result.storage_backend == "json"
    assert result.restored_count == 1
    assert not (target / "master_bookmarks.sqlite").exists()
    assert not (target / "snapshots" / "stale.html").exists()
    assert json.loads((target / "master_bookmarks.json").read_text(encoding="utf-8"))["data"][0]["title"] == "Bundle"
    checkpoint = validate_recovery_bundle(result.rollback_bundle)
    assert checkpoint.valid, checkpoint.errors
    # The checkpoint keeps only the library that was open, as a restore can't hold two.
    assert len({"master_bookmarks.json", "master_bookmarks.sqlite"} & set(checkpoint.contents)) == 1
    assert "snapshots/stale.html" in checkpoint.contents


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_a_restore_checkpoint_puts_the_replaced_library_back_and_only_five_are_kept(
    tmp_path, backend, monkeypatch
):
    monkeypatch.setenv("BOOKMARK_STORAGE_BACKEND", backend)
    source = tmp_path / "source"
    target = tmp_path / "target"
    _library_in(source, "json", ["Backup one"], first_id=1)
    _library_in(target, backend, ["Mine one", "Mine two", "Mine three"], first_id=10)
    (target / "extracted").mkdir()
    (target / "extracted" / "10.txt").write_text("my saved text", encoding="utf-8")
    before_titles = sorted(bm.title for bm in _named_manager(target, backend).get_all_bookmarks())
    monkeypatch.delenv("BOOKMARK_STORAGE_BACKEND")
    bundle = create_recovery_bundle(tmp_path / "backup.zip", data_dir=source)

    preview = restore_recovery_bundle(bundle, data_dir=target)
    assert preview.report.bookmark_count == 1
    assert preview.report.current_bookmark_count == len(before_titles)

    result = restore_recovery_bundle(bundle, data_dir=target, dry_run=False)
    assert result.applied
    undo = restore_recovery_bundle(result.rollback_bundle, data_dir=target, dry_run=False)
    assert undo.applied, undo.report.errors
    assert undo.storage_backend == backend
    after_titles = sorted(bm.title for bm in _named_manager(target, backend).get_all_bookmarks())
    assert after_titles == before_titles
    assert (target / "extracted" / "10.txt").read_text(encoding="utf-8") == "my saved text"

    for _ in range(5):
        restore_recovery_bundle(bundle, data_dir=target, dry_run=False)
    kept = recovery_bundle_module.restore_checkpoints(target)
    assert len(kept) == 5
    assert all(validate_recovery_bundle(path).valid for path in kept)


def test_apply_failure_restores_every_original_managed_root(tmp_path, monkeypatch):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _write_library(source, title="Bundle")
    _write_library(target, title="Original")
    (target / "snapshots" / "stale.html").write_text("keep", encoding="utf-8")
    bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)
    before = {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob("*") if path.is_file()}
    real_replace = recovery_bundle_module.os.replace
    failed = False

    def fail_once(source_path, destination_path):
        nonlocal failed
        source_path = Path(source_path)
        if (
            not failed
            and source_path.parent.name == "candidate"
            and Path(destination_path).parent == target
        ):
            failed = True
            raise OSError("simulated interrupted install")
        return real_replace(source_path, destination_path)

    monkeypatch.setattr(recovery_bundle_module.os, "replace", fail_once)
    try:
        restore_recovery_bundle(bundle, data_dir=target, dry_run=False)
    except OSError as exc:
        assert "interrupted install" in str(exc)
    else:
        raise AssertionError("simulated interrupted restore unexpectedly succeeded")

    after = {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file() and "backups/recovery_bundles" not in path.relative_to(target).as_posix()
    }
    assert after == before


def test_sqlite_bundle_rewrites_capture_paths(tmp_path):
    source = tmp_path / "source"
    restored = tmp_path / "restored"
    source.mkdir()
    _write_library(source)
    raw = json.loads((source / "master_bookmarks.json").read_text(encoding="utf-8"))
    SQLiteStorageManager(source / "master_bookmarks.sqlite").save(raw["data"])
    (source / "master_bookmarks.json").unlink()
    bundle = create_recovery_bundle(tmp_path / "sqlite-library.zip", data_dir=source)

    result = restore_recovery_bundle(bundle, data_dir=restored, dry_run=False)

    assert result.applied
    bookmarks = SQLiteStorageManager(restored / "master_bookmarks.sqlite").load()
    assert bookmarks[0].snapshot_path == str((restored / "snapshots" / "1.html").resolve())
    assert bookmarks[0].extracted_text_path == str((restored / "extracted" / "1.txt").resolve())


_NEWER_DATA = {
    "organization_rules.json": {"version": 1, "rules": [{"name": "Docs"}]},
    "extraction_repairs.json": {"version": 1, "repairs": [{"bookmark_id": 1}]},
    "category_delete_recovery.json": {"version": 1, "entries": []},
    "themes/mine.json": {"name": "Mine"},
}


def _write_newer_data(root: Path) -> None:
    for name, payload in _NEWER_DATA.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(json.dumps(payload), encoding="utf-8")


def test_round_trip_brings_back_rules_repairs_and_themes_from_a_live_sqlite_library(tmp_path):
    source = tmp_path / "source"
    restored = tmp_path / "restored"
    source.mkdir()
    _write_library(source)
    raw = json.loads((source / "master_bookmarks.json").read_text(encoding="utf-8"))
    database = source / "master_bookmarks.sqlite"
    SQLiteStorageManager(database).save(raw["data"])
    (source / "master_bookmarks.json").unlink()
    _write_newer_data(source)
    # A writer whose last change is still only in the write-ahead log.
    writer = sqlite3.connect(database)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        row = json.loads(writer.execute("SELECT payload_json FROM bookmarks WHERE id = 1").fetchone()[0])
        row["title"] = "Edited after the last checkpoint"
        writer.execute(
            "UPDATE bookmarks SET title = ?, payload_json = ? WHERE id = 1",
            (row["title"], json.dumps(row)),
        )
        writer.commit()
        bundle = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)
    finally:
        writer.close()

    result = restore_recovery_bundle(bundle, data_dir=restored, dry_run=False)

    assert result.applied
    for name, payload in _NEWER_DATA.items():
        assert json.loads((restored / name).read_text(encoding="utf-8")) == payload
    bookmarks = SQLiteStorageManager(restored / "master_bookmarks.sqlite").load()
    assert bookmarks[0].title == "Edited after the last checkpoint"


def test_restoring_an_older_bundle_keeps_files_it_never_covered(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _write_library(source, title="Bundle")
    _write_library(target, title="Current")
    _write_newer_data(target)
    current = create_recovery_bundle(tmp_path / "current.zip", data_dir=source)
    older = tmp_path / "older.zip"
    with zipfile.ZipFile(current) as archive, zipfile.ZipFile(older, "w") as output:
        for info in archive.infolist():
            data = archive.read(info)
            if info.filename == MANIFEST_NAME:
                manifest = json.loads(data)
                del manifest["managed_roots"]
                data = json.dumps(manifest).encode("utf-8")
            output.writestr(info.filename, data)

    result = restore_recovery_bundle(older, data_dir=target, dry_run=False)

    assert result.applied
    payload = json.loads((target / "master_bookmarks.json").read_text(encoding="utf-8"))
    assert payload["data"][0]["title"] == "Bundle"
    for name, payload in _NEWER_DATA.items():
        assert json.loads((target / name).read_text(encoding="utf-8")) == payload


def test_every_data_file_the_code_writes_is_placed_in_or_out_of_the_bundle():
    package = Path(recovery_bundle_module.__file__).resolve().parents[1]
    joined = re.compile(
        r'\b(?:DATA_DIR|APP_DIR|data_dir|app_dir)\s*/\s*"([^"/]+)"'
        r'|(?<!__file__\))\.with_name\(\s*"([^"/]+)"\s*\)'
    )
    registered = set(recovery_bundle_module.DATA_FILES) | set(recovery_bundle_module.DATA_DIRS)
    unregistered = set()
    for source in package.rglob("*.py"):
        for match in joined.finditer(source.read_text(encoding="utf-8")):
            name = match.group(1) or match.group(2)
            if name not in registered:
                unregistered.add(f"{name} ({source.relative_to(package).as_posix()})")

    assert not unregistered, (
        "Add these to DATA_FILES or DATA_DIRS in services/recovery_bundle.py, "
        f"with a reason if a bundle should leave them out: {sorted(unregistered)}"
    )


def test_validation_rejects_tampered_payload(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    _write_library(source)
    original = create_recovery_bundle(tmp_path / "library.zip", data_dir=source)
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(original) as archive, zipfile.ZipFile(tampered, "w") as output:
        for info in archive.infolist():
            data = archive.read(info)
            if info.filename == "library/settings.json":
                data = b'{}'
            output.writestr(info.filename, data)

    report = validate_recovery_bundle(tampered)

    assert not report.valid
    assert any("mismatch: library/settings.json" in error for error in report.errors)


def test_validation_rejects_unmanifested_and_unsafe_members(tmp_path):
    bundle = tmp_path / "unsafe.zip"
    manifest = {"format": "bookmark-organizer-recovery", "version": 1, "entries": []}
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(manifest))
        archive.writestr(INDEX_NAME, "{}")
        archive.writestr("../escape.txt", "bad")

    report = validate_recovery_bundle(bundle)

    assert not report.valid
    assert any("Unsafe archive path" in error for error in report.errors)
    assert any("Unmanifested archive members" in error for error in report.errors)


def test_create_refuses_missing_bookmark_library(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "settings.json").write_text("{}", encoding="utf-8")

    try:
        create_recovery_bundle(tmp_path / "library.zip", data_dir=source)
    except ValueError as exc:
        assert "No bookmark library" in str(exc)
    else:
        raise AssertionError("missing bookmark library should be rejected")


def test_cli_recovery_bundle_restore_is_dry_run_unless_apply_is_present():
    parser = BookmarkCLI.__new__(BookmarkCLI)._build_parser()

    dry_run = parser.parse_args(["recovery-bundle", "restore", "library.zip"])
    apply = parser.parse_args(["recovery-bundle", "restore", "library.zip", "--apply"])

    assert dry_run.action == "restore"
    assert not dry_run.apply
    assert apply.apply


def _make_bookmark_manager(root: Path) -> BookmarkManager:
    return BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.json",
    )


def test_trash_purge_bundle_restores_record_and_every_owned_artifact(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    snapshots = root / "snapshots"
    extracted = root / "extracted"
    transcripts = root / "transcripts"
    screenshots = root / "screenshots"
    for directory in (snapshots, extracted, transcripts, screenshots):
        directory.mkdir()
    snapshot = snapshots / "41.html"
    snapshot_manifest = snapshots / "41.snapshot.json"
    extracted_text = extracted / "41.txt"
    transcript = transcripts / "41-en.txt"
    screenshot = screenshots / "41.png"
    snapshot.write_text("<html>saved article</html>", encoding="utf-8")
    snapshot_manifest.write_text('{"artifact_name":"41.html"}', encoding="utf-8")
    extracted_text.write_text("Alpha selected passage omega", encoding="utf-8")
    transcript.write_text("Transcript text", encoding="utf-8")
    screenshot.write_bytes(b"PNG fixture")

    manager = _make_bookmark_manager(root)
    bookmark = Bookmark(
        id=41,
        url="https://example.com/trash-contract",
        title="Trash contract",
        is_archived=True,
        snapshot_path=str(snapshot),
        extracted_text_path=str(extracted_text),
        youtube_transcript_path=str(transcript),
        screenshot_path=str(screenshot),
    )
    manager.add_bookmark(bookmark)
    progress = manager.reader_progress_store.save(
        bookmark.id,
        extracted_text.read_text(encoding="utf-8"),
        12,
        state="in_progress",
    ).progress
    annotations = ReaderAnnotationStore(root / "reader_annotations.json")
    highlight = annotations.add_from_text(
        bookmark.id,
        extracted_text.read_text(encoding="utf-8"),
        6,
        14,
        note="Preserve this note",
    )
    history = SnapshotHistoryStore(snapshots)
    version = history.record(
        bookmark.id,
        snapshot,
        source_url=bookmark.url,
        backend="fixture",
    )

    assert manager.delete_bookmark(bookmark.id)
    restarted = _make_bookmark_manager(root)
    trashed = restarted.get_bookmark(bookmark.id, include_deleted=True)
    assert trashed is not None and trashed.is_deleted and trashed.is_archived
    assert restarted.get_bookmark(bookmark.id) is None
    assert Path(trashed.snapshot_path).is_file()
    assert Path(trashed.extracted_text_path).is_file()
    assert Path(trashed.youtube_transcript_path).is_file()
    assert Path(trashed.screenshot_path).is_file()
    assert ReaderProgressStore(root / "reader_progress.json").get(bookmark.id) == progress
    assert ReaderAnnotationStore(root / "reader_annotations.json").list_for_bookmark(bookmark.id)[0].id == highlight.id
    assert SnapshotHistoryStore(snapshots).list_versions(bookmark.id)[0].version_id == version.version_id

    result = restarted.purge_trash([bookmark.id])

    assert result.success, result.errors
    assert result.purged_ids == (bookmark.id,)
    bundle = Path(result.recovery_bundle)
    assert bundle.is_file()
    report = verify_recovery_bundle_coverage(
        bundle,
        bookmark_ids=[bookmark.id],
        relative_paths=[
            "snapshots/41.html",
            "snapshots/41.snapshot.json",
            Path(version.path).relative_to(root).as_posix(),
            "extracted/41.txt",
            "transcripts/41-en.txt",
            "screenshots/41.png",
            "reader_annotations.json",
            "reader_progress.json",
            "snapshot_history.json",
        ],
    )
    assert report.valid
    assert restarted.get_bookmark(bookmark.id, include_deleted=True) is None
    for path in (snapshot, snapshot_manifest, extracted_text, transcript, screenshot, Path(version.path)):
        assert not path.exists()
    assert ReaderProgressStore(root / "reader_progress.json").get(bookmark.id) is None
    assert ReaderAnnotationStore(root / "reader_annotations.json").list_for_bookmark(bookmark.id) == []
    assert SnapshotHistoryStore(snapshots).list_versions(bookmark.id) == []

    restored = tmp_path / "restored"
    restore_result = restore_recovery_bundle(bundle, data_dir=restored, dry_run=False)
    assert restore_result.applied
    restored_manager = _make_bookmark_manager(restored)
    restored_bookmark = restored_manager.get_bookmark(bookmark.id, include_deleted=True)
    assert restored_bookmark is not None and restored_bookmark.is_deleted
    assert restored_bookmark.is_archived
    assert Path(restored_bookmark.snapshot_path).is_file()
    assert Path(restored_bookmark.extracted_text_path).is_file()
    assert Path(restored_bookmark.youtube_transcript_path).is_file()
    assert Path(restored_bookmark.screenshot_path).is_file()
    assert ReaderProgressStore(restored / "reader_progress.json").get(bookmark.id) == progress
    assert ReaderAnnotationStore(restored / "reader_annotations.json").list_for_bookmark(bookmark.id)[0].id == highlight.id
    assert SnapshotHistoryStore(restored / "snapshots").list_versions(bookmark.id)[0].version_id == version.version_id


def test_trash_purge_bundle_failure_leaves_records_and_artifacts_untouched(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    extracted = root / "extracted"
    extracted.mkdir()
    artifact = extracted / "9.txt"
    artifact.write_text("keep me", encoding="utf-8")
    manager = _make_bookmark_manager(root)
    bookmark = manager.add_bookmark(
        Bookmark(
            id=9,
            url="https://example.com/keep-trash",
            title="Keep trash",
            extracted_text_path=str(artifact),
        )
    )
    manager.delete_bookmark(bookmark.id)

    def fail_bundle(*_args, **_kwargs):
        raise OSError("simulated full disk")

    result = manager.purge_trash(
        [bookmark.id],
        recovery_bundle_factory=fail_bundle,
    )

    assert not result.success
    assert result.purged_ids == ()
    assert result.failed_ids == (bookmark.id,)
    assert "simulated full disk" in result.errors[0]
    assert artifact.read_text(encoding="utf-8") == "keep me"
    assert manager.get_bookmark(bookmark.id, include_deleted=True).is_deleted


@pytest.mark.parametrize("restored_during", ["bundle", "save"])
def test_a_trash_restore_during_a_purge_keeps_that_bookmark_and_its_files(
    tmp_path, restored_during
):
    root = tmp_path / "library"
    (root / "extracted").mkdir(parents=True)
    pages = {
        bookmark_id: root / "extracted" / f"{bookmark_id}.txt"
        for bookmark_id in (21, 22)
    }
    for bookmark_id, page in pages.items():
        page.write_text(f"Saved page {bookmark_id}", encoding="utf-8")
    desktop = _make_bookmark_manager(root)
    for bookmark_id, page in pages.items():
        desktop.add_bookmark(Bookmark(
            id=bookmark_id,
            url=f"https://example.com/purge-race-{bookmark_id}",
            title=f"Race {bookmark_id}",
            extracted_text_path=str(page),
        ))
    annotations = ReaderAnnotationStore(root / "reader_annotations.json")
    highlight = annotations.add_from_text(21, "Saved page 21", 0, 5, note="keep")
    for bookmark_id in pages:
        desktop.delete_bookmark(bookmark_id)

    def restore_elsewhere():
        # What `bop trash restore 21` does from another process.
        assert _make_bookmark_manager(root).restore_from_trash(21)

    def bundle_then_restore(*args, **kwargs):
        bundle = recovery_bundle_module.create_trash_purge_bundle(*args, **kwargs)
        if restored_during == "bundle":
            restore_elsewhere()
        return bundle

    if restored_during == "save":
        real_write = desktop._write_storage
        calls = []

        def restore_then_write(*args, **kwargs):
            if not calls:
                restore_elsewhere()
            calls.append(1)
            return real_write(*args, **kwargs)

        desktop._write_storage = restore_then_write

    result = desktop.purge_trash(recovery_bundle_factory=bundle_then_restore)

    assert result.success, result.errors
    assert result.purged_ids == (22,)
    assert result.skipped_ids == (21,)
    fresh = _make_bookmark_manager(root)
    kept = fresh.get_bookmark(21)
    assert kept is not None and not kept.is_deleted
    assert fresh.get_bookmark(22, include_deleted=True) is None
    assert pages[21].read_text(encoding="utf-8") == "Saved page 21"
    assert not pages[22].exists()
    assert [item.id for item in ReaderAnnotationStore(
        root / "reader_annotations.json"
    ).list_for_bookmark(21)] == [highlight.id]


def test_trash_purge_coverage_failure_keeps_records_and_artifacts(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    snapshots = root / "snapshots"
    snapshots.mkdir()
    artifact = snapshots / "12.html"
    artifact.write_text("saved copy", encoding="utf-8")
    manager = _make_bookmark_manager(root)
    bookmark = manager.add_bookmark(
        Bookmark(
            id=12,
            url="https://example.com/reject-incomplete-recovery",
            title="Reject incomplete recovery",
            snapshot_path=str(artifact),
        )
    )
    manager.move_to_trash(bookmark.id)

    def reject_coverage(*_args, **_kwargs):
        raise ValueError("simulated missing artifact coverage")

    result = manager.purge_trash(
        [bookmark.id],
        recovery_coverage_verifier=reject_coverage,
    )

    assert not result.success
    assert result.purged_ids == ()
    assert result.failed_ids == (bookmark.id,)
    assert "missing artifact coverage" in result.errors[0]
    assert Path(result.recovery_bundle).is_file()
    assert artifact.read_text(encoding="utf-8") == "saved copy"
    assert manager.get_bookmark(bookmark.id, include_deleted=True).is_deleted


def test_sqlite_trash_purge_verifies_the_stored_record(tmp_path):
    root = tmp_path / "sqlite-library"
    root.mkdir()
    manager = BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.sqlite",
        storage_backend="sqlite",
    )
    bookmark = manager.add_bookmark(
        Bookmark(
            id=22,
            url="https://example.com/sqlite-trash",
            title="SQLite trash",
        )
    )
    manager.move_to_trash(bookmark.id)

    result = manager.purge_trash([bookmark.id])

    assert result.success, result.errors
    assert result.purged_ids == (bookmark.id,)
    report = verify_recovery_bundle_coverage(
        result.recovery_bundle,
        bookmark_ids=[bookmark.id],
    )
    assert report.valid
    # A purge bundle holds only the purged rows, written as a small JSON library.
    assert report.storage_backend == "json"
    assert report.scope == "trash_purge"
    assert manager.get_bookmark(bookmark.id, include_deleted=True) is None


def _named_manager(root: Path, backend: str) -> BookmarkManager:
    return BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.json",
        storage_backend=backend,
    )


def _library_in(root: Path, backend: str, titles: list[str], *, first_id: int) -> None:
    """A library saved once per bookmark, so its revision equals len(titles)."""
    root.mkdir(parents=True, exist_ok=True)
    manager = _named_manager(root, backend)
    for offset, title in enumerate(titles):
        manager.add_bookmark(Bookmark(id=first_id + offset, url=f"https://example.com/{title.lower().replace(' ', '-')}", title=title))


@pytest.mark.parametrize(
    ("library_backend", "bundle_backend"),
    [("json", "json"), ("json", "sqlite"), ("sqlite", "json")],
)
def test_a_program_that_missed_a_restore_reloads_instead_of_saving_over_it(
    tmp_path, monkeypatch, library_backend, bundle_backend
):
    # R-347: the restore used to put the bundle's older revision back, so two
    # saves later the number matched what the stale program saw and its save
    # replaced the restored library without an error.
    monkeypatch.delenv("BOOKMARK_STORAGE_BACKEND", raising=False)
    source = tmp_path / "source"
    _library_in(source, bundle_backend, ["Restored"], first_id=1)
    flows = AtomicDocumentStore(source / "flows.json", schema="bookmark-organizer-pro/flows", default_factory=list)
    flows.save([{"name": "From the bundle"}])
    bundle = create_recovery_bundle(tmp_path / "older.zip", data_dir=source)

    root = tmp_path / "library"
    _library_in(root, library_backend, ["Old one", "Old two", "Old three"], first_id=10)
    target_flows = AtomicDocumentStore(root / "flows.json", schema="bookmark-organizer-pro/flows", default_factory=list)
    for name in ("one", "two", "three"):
        target_flows.save([{"name": name}])
    stale = _make_bookmark_manager(root)
    stale_flows = AtomicDocumentStore(root / "flows.json", schema="bookmark-organizer-pro/flows", default_factory=list)
    stale_flows.load()
    seen_flow_revision = stale_flows.revision

    restorer = _make_bookmark_manager(root)
    result = restorer.install_recovery_bundle(bundle, data_dir=root)
    assert result.applied
    restorer.add_bookmark(Bookmark(id=50, url="https://example.com/after-one", title="After one"))
    restorer.add_bookmark(Bookmark(id=51, url="https://example.com/after-two", title="After two"))
    restored_flows = AtomicDocumentStore(root / "flows.json", schema="bookmark-organizer-pro/flows", default_factory=list)
    restored_flows.load()
    restored_flows.save(restored_flows.load() + [{"name": "after one"}])
    restored_flows.save(restored_flows.load() + [{"name": "after two"}])

    stale.add_bookmark(Bookmark(id=60, url="https://example.com/from-stale", title="From stale"))
    with pytest.raises(AtomicDocumentConflictError):
        stale_flows.save([{"name": "stale"}], expected_revision=seen_flow_revision)

    titles = {bookmark.title for bookmark in _make_bookmark_manager(root).get_all_bookmarks()}
    assert titles == {"Restored", "After one", "After two", "From stale"}
    assert [flow["name"] for flow in restored_flows.load()] == ["From the bundle", "after one", "after two"]


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_a_safepoint_restore_is_numbered_above_the_library_it_replaces(tmp_path, backend):
    root = tmp_path / "library"
    _library_in(root, backend, ["Kept"], first_id=1)
    stale = _named_manager(root, backend)
    safepoint = stale.create_safepoint("r347")
    stale.add_bookmark(Bookmark(id=2, url="https://example.com/dropped", title="Dropped"))
    stale.add_bookmark(Bookmark(id=3, url="https://example.com/also-dropped", title="Also dropped"))

    restorer = _named_manager(root, backend)
    assert restorer.restore_backup(safepoint)
    restorer.add_bookmark(Bookmark(id=4, url="https://example.com/after-one", title="After one"))
    restorer.add_bookmark(Bookmark(id=5, url="https://example.com/after-two", title="After two"))
    stale.add_bookmark(Bookmark(id=6, url="https://example.com/from-stale", title="From stale"))

    titles = {bookmark.title for bookmark in _named_manager(root, backend).get_all_bookmarks()}
    assert titles == {"Kept", "After one", "After two", "From stale"}
