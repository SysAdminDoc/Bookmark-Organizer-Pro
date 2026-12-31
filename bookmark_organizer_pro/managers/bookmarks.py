"""Core bookmark manager and import/export operations."""

from __future__ import annotations

import bisect
import contextlib
import copy
import csv
import json
import os
import tempfile
import threading
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from bookmark_organizer_pro.constants import APP_VERSION, MASTER_BOOKMARKS_FILE
from bookmark_organizer_pro.i18n import _, format_message
from bookmark_organizer_pro.core import (
    CategoryManager,
    LibraryMovedError,
    SQLiteMigration,
    SQLiteStorageManager,
    StorageConflictError,
    StorageManager,
    StorageRecoveryRequiredError,
    UnsavedEditError,
    switch_json_to_sqlite,
)
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.search import SearchEngine
from bookmark_organizer_pro.services.extraction_templates import (
    format_structured_value,
    structured_metadata_fields,
    structured_metadata_payload,
)
from bookmark_organizer_pro.services.private_files import replace_with_retry
from bookmark_organizer_pro.services.settings_store import (
    STORAGE_BACKEND_ENV,
    active_storage_backend,
    save_storage_backend,
    saved_storage_backend,
)
from bookmark_organizer_pro.utils import (
    calculate_health_score,
    fetch_page_metadata,
    merge_duplicate_bookmarks,
    normalize_url,
    safe_int,
    validate_url,
    wayback_check,
)
from bookmark_organizer_pro.utils.metadata import (
    WAYBACK_FAILED,
    WaybackSave,
    request_wayback_capture,
)
from bookmark_organizer_pro.utils.runtime import csv_safe_cell as _csv_safe_cell
from bookmark_organizer_pro.utils.safe import drop_artifact_paths
from bookmark_organizer_pro.utils.url import strip_tracking_params

from .tags import TagManager

_SCRIPT_OR_DATA_SCHEMES = frozenset({"javascript", "data"})
_ARTIFACT_FIELDS = (
    "snapshot_path",
    "extracted_text_path",
    "youtube_transcript_path",
    "screenshot_path",
)


def _is_script_or_data_url(url: object) -> bool:
    """Whether a browser would run or render this link instead of opening a page.

    Browsers drop leading spaces and control characters and ignore tabs and
    newlines anywhere in the scheme, so "  java\tscript:" still runs.
    """
    text = str(url or "")
    scheme, sep, _rest = text.partition(":")
    if not sep:
        return False
    cleaned = "".join(ch for ch in scheme if ord(ch) > 0x20)
    return cleaned.lower() in _SCRIPT_OR_DATA_SCHEMES


def _clone_bookmark(bookmark: Bookmark) -> Bookmark:
    """A copy that shares nothing a caller can edit in place.

    A bookmark is flat apart from its tag lists and custom data, so only those
    are copied deeply. That costs a fraction of ``copy.deepcopy``.
    """
    clone = copy.copy(bookmark)
    state = vars(clone)
    for name, value in list(state.items()):
        if isinstance(value, (list, dict, set)):
            state[name] = copy.deepcopy(value)
    return clone


def _frozen_copies(
    mapping: Dict[int, Bookmark], reuse: Dict[int, Bookmark],
) -> Dict[int, Bookmark]:
    """Private copies of ``mapping``, reusing each copy in ``reuse`` that still matches.

    The copies in ``reuse`` are never handed out or edited, so one that equals
    the live bookmark field for field can stand in for a fresh copy. Only the
    bookmarks that changed are copied, which keeps a one-record save from
    costing the size of the library.
    """
    frozen: Dict[int, Bookmark] = OrderedDict()
    for key, bookmark in mapping.items():
        kept = reuse.get(key)
        if kept is None or kept is bookmark or vars(kept) != vars(bookmark):
            kept = _clone_bookmark(bookmark)
        frozen[key] = kept
    return frozen


def _live_copies(mapping: Dict[int, Bookmark]) -> Dict[int, Bookmark]:
    """Copies of saved state that can go back into memory and be edited."""
    return OrderedDict((key, _clone_bookmark(bookmark)) for key, bookmark in mapping.items())


@dataclass(frozen=True)
class BookmarkAddResult:
    """Outcome of one clean add, separating a new row from an existing one.

    add_bookmark_clean returns the existing bookmark for a duplicate, which
    reads as success at the call site. Callers that need to tell the two apart,
    so they do not claim to have added something or start work against a row
    that was already there, use this instead.
    """

    bookmark: Optional[Bookmark] = None
    created: bool = False

    @property
    def already_exists(self) -> bool:
        return self.bookmark is not None and not self.created


@dataclass(frozen=True)
class TrashPurgeResult:
    """Outcome of one recovery-backed permanent trash purge."""

    requested_ids: tuple[int, ...] = ()
    purged_ids: tuple[int, ...] = ()
    failed_ids: tuple[int, ...] = ()
    recovery_bundle: str = ""
    errors: tuple[str, ...] = ()
    # Files a purged record pointed at outside the data folder. They stay put.
    skipped_paths: tuple[str, ...] = ()
    # Bookmarks that left Trash (restored or removed elsewhere) during the purge.
    skipped_ids: tuple[int, ...] = ()

    @property
    def success(self) -> bool:
        return bool(self.requested_ids) and not self.failed_ids and not self.errors

    @property
    def purged_count(self) -> int:
        return len(self.purged_ids)

    def to_dict(self) -> dict[str, object]:
        return {
            "success": self.success,
            "requested_ids": list(self.requested_ids),
            "purged_ids": list(self.purged_ids),
            "failed_ids": list(self.failed_ids),
            "purged_count": self.purged_count,
            "recovery_bundle": self.recovery_bundle,
            "errors": list(self.errors),
            "skipped_paths": list(self.skipped_paths),
            "skipped_ids": list(self.skipped_ids),
        }


class BookmarkManager:
    """
        Central manager for all bookmark operations.
        
        Coordinates between storage, categories, tags, and search
        to provide a unified API for bookmark management.
        
        Attributes:
            bookmarks: Dict mapping IDs to Bookmark objects
            category_manager: CategoryManager instance
            tag_manager: TagManager instance
            storage: StorageManager instance
            search_engine: SearchEngine instance
            pattern_engine: PatternEngine instance
        
        Methods:
            add_bookmark(url, title, category, tags): Add new bookmark
            update_bookmark(id, **kwargs): Update bookmark
            delete_bookmark(id): Delete bookmark
            delete_bookmarks(ids): Bulk delete
            get_bookmark(id): Get by ID
            get_all_bookmarks(): Get all bookmarks
            get_by_category(category): Filter by category
            get_by_tag(tag): Filter by tag
            search(query): Search bookmarks
            import_bookmarks(filepath): Import from file
            export_bookmarks(filepath, format): Export to file
            validate_urls(bookmarks): Check URL validity
            get_statistics(): Get bookmark statistics
            get_category_counts(): Get counts per category
        
        Events:
            Emits callbacks on add, update, delete operations
        """
    
    SQLITE_SUFFIXES = {".sqlite", ".sqlite3", ".db"}

    def __init__(self, category_manager: CategoryManager,
                 tag_manager: TagManager,
                 filepath: Path = MASTER_BOOKMARKS_FILE,
                 storage_backend: Optional[str] = None):
        self.category_manager = category_manager
        self.tag_manager = tag_manager
        self.storage_backend = self._resolve_storage_backend(filepath, storage_backend)
        self.filepath = self._resolve_storage_path(filepath, self.storage_backend)
        self.storage = self._create_storage(self.filepath, self.storage_backend)
        # Nobody named a backend, so this manager goes where the library goes.
        self._follows_saved_backend = (
            not storage_backend
            and not os.getenv(STORAGE_BACKEND_ENV, "").strip()
            and self._is_default_library(filepath)
        )
        if self._follows_saved_backend and self.storage_backend == "json":
            self.storage.library_has_moved = self._library_has_moved
        self.bookmarks: Dict[int, Bookmark] = OrderedDict()
        self._lock = threading.RLock()
        self._committed_bookmarks: Dict[int, Bookmark] = OrderedDict()
        # Bookmarks a reload replaced while someone may still hold them, with
        # what each was last saved as, keyed by id() and dropped when it dies.
        self._released: Dict[int, Tuple[weakref.ref, Bookmark]] = {}
        self._batch_depth = 0
        self._batch_dirty = False
        self._batch_failed = False
        # normalized URL -> bookmark ids, in insertion order. Without it every
        # duplicate check re-normalizes the whole library, which is ~0.4s per
        # lookup at 50k bookmarks and happens twice on each extension save.
        self._url_index: Dict[str, List[int]] = {}
        self._url_key: Dict[int, str] = {}
        self._url_rank: Dict[int, int] = {}
        self._url_rank_next = 0
        self._url_index_ready = False
        # File stamps from the last time this copy was known to match disk.
        # None means "ask storage for its revision on the next refresh".
        self._seen_signature: Optional[tuple] = None
        self.search_engine = SearchEngine()
        from bookmark_organizer_pro.services.reader_progress import ReaderProgressStore

        self.reader_progress_store = ReaderProgressStore(
            path=self.filepath.parent / "reader_progress.json",
        )
        self._load_bookmarks()

    @classmethod
    def _resolve_storage_backend(cls, filepath: Path, requested: Optional[str] = None) -> str:
        backend = (requested or os.getenv(STORAGE_BACKEND_ENV, "")).strip().lower()
        if backend in {"sqlite", "sqlite3"}:
            return "sqlite"
        if backend == "json":
            return "json"
        if backend:
            log.warning(f"Unknown bookmark storage backend {backend!r}; using JSON")
            return "json"
        if Path(filepath).suffix.lower() in cls.SQLITE_SUFFIXES:
            return "sqlite"
        return active_storage_backend(filepath) if cls._is_default_library(filepath) else "json"

    @staticmethod
    def _is_default_library(filepath: Path) -> bool:
        return Path(filepath).name == Path(MASTER_BOOKMARKS_FILE).name

    @classmethod
    def _resolve_storage_path(cls, filepath: Path, backend: str) -> Path:
        path = Path(filepath)
        if backend == "sqlite" and path.suffix.lower() not in cls.SQLITE_SUFFIXES:
            return path.with_suffix(".sqlite")
        return path

    @staticmethod
    def _create_storage(filepath: Path, backend: str):
        if backend == "sqlite":
            return SQLiteStorageManager(filepath)
        return StorageManager(filepath)

    # --- Moving the library into SQLite -------------------------------------

    def _library_has_moved(self) -> bool:
        """Whether the library this manager opened now lives in the other format.

        Moving into SQLite records the choice in settings. Restoring a recovery
        bundle in the other format leaves only that file behind instead.
        """
        if self.storage_backend == "json":
            return self.filepath.with_suffix(".sqlite").is_file() and (
                saved_storage_backend(self.filepath) == "sqlite" or not self.filepath.is_file()
            )
        return not self.filepath.is_file() and self.filepath.with_suffix(".json").is_file()

    def _follow_library_move(self) -> bool:
        """Carry on in the other format once the library has moved there.

        The desktop, the MCP server and the local API are separate programs
        with the same library open. The SQLite copy keeps the JSON revision, so
        a manager that was up to date still is, and one that was behind reloads
        the way it would after any other change on disk. A restore numbers the
        library above anything it replaced, so every manager reloads after one.
        """
        if not self._follows_saved_backend:
            return False
        with self._lock:
            if not self._library_has_moved():
                return False
            backend = "sqlite" if self.storage_backend == "json" else "json"
            path = self._resolve_storage_path(self.filepath.with_suffix(f".{backend}"), backend)
            self.storage = self._create_storage(path, backend)
            self.storage_backend = backend
            self.filepath = path
            if backend == "json":
                self.storage.library_has_moved = self._library_has_moved
        log.info(f"The library moved; now using {path}")
        return True

    def _write_storage(self, records: List[Dict], expected_revision: int) -> int:
        """Save, and finish in SQLite if the library was moved there meanwhile."""
        try:
            return self.storage.save(records, expected_revision=expected_revision)
        except LibraryMovedError:
            if not self._follow_library_move():
                raise
            return self.storage.save(records, expected_revision=expected_revision)

    def move_to_sqlite(self) -> SQLiteMigration:
        """Copy the JSON library into SQLite, check the copy, and switch to it.

        The JSON file is left as it was. If anything fails, a SQLite file that
        was already there goes back and JSON stays the library.
        """
        if self.storage_backend == "sqlite":
            raise ValueError("This library already uses SQLite")
        if not self._follows_saved_backend:
            raise ValueError(
                f"This library was opened as JSON by name or by {STORAGE_BACKEND_ENV}, "
                "which a saved choice can't override. Clear it and start again."
            )
        library = self.filepath
        target = self._resolve_storage_path(library, "sqlite")

        def remember_choice() -> None:
            try:
                save_storage_backend(library, "sqlite")
                # Ask the code the next launch runs, not the value just written.
                if self._resolve_storage_backend(library) != "sqlite":
                    raise StorageRecoveryRequiredError(
                        "The choice of SQLite did not read back from settings"
                    )
            except Exception:
                try:
                    save_storage_backend(library, "json")
                except Exception as exc:
                    log.error(f"Could not put the storage choice back to JSON: {exc}")
                raise

        for attempts_left in (2, 1, 0):
            try:
                result = switch_json_to_sqlite(
                    library, target, on_installed=remember_choice,
                )
                break
            except StorageConflictError:
                # A save landed while the copy was being checked. Copy again.
                if not attempts_left:
                    raise
                log.info("The library changed during the move to SQLite; copying it again")
        self._follow_library_move()
        self._load_bookmarks()
        return result

    def _assign_unique_id(self, bookmark: Bookmark, existing: Optional[Dict[int, Bookmark]] = None):
        """Ensure an incoming bookmark cannot overwrite an existing ID."""
        existing = self.bookmarks if existing is None else existing
        while bookmark.id in existing:
            old_id = bookmark.id
            bookmark.id = int.from_bytes(os.urandom(8), 'big')
            log.warning(f"Regenerated duplicate bookmark id {old_id}")

    def _coerce_bookmark_id(self, bookmark_id) -> Optional[int]:
        """Normalize user/UI supplied bookmark IDs before dictionary lookup."""
        try:
            value = int(bookmark_id)
            return value if value >= 0 else None
        except (TypeError, ValueError):
            return None

    def _load_bookmarks(self):
        """Load all bookmarks from storage"""
        with self._lock:
            # Stamp the files before reading them, so a save that lands during
            # the read changes the stamp and the next refresh looks again.
            signature = self._library_signature()
            loaded = self.storage.load()
            if self.recovery_required:
                return
            self._seen_signature = signature
            self._storage_revision = getattr(self.storage, "revision", 0)
            self._release_live_bookmarks()
            self.bookmarks.clear()
            categories = self.category_manager.categories
            nested = {item.full_path: name for name, item in categories.items() if item.parent}
            for bm in loaded:
                # Automatic filing used to store a nested category as
                # "Parent / Child", a name that no list or filter knows.
                if bm.category not in categories:
                    bm.category = nested.get(bm.category, bm.category)
                self._assign_unique_id(bm)
                self.bookmarks[bm.id] = bm
            self.reader_progress_store.apply_to_bookmarks(self.bookmarks.values())
            self._committed_bookmarks = _frozen_copies(self.bookmarks, self._committed_bookmarks)
            self._rebuild_url_index()

    def _restore_committed_state(self) -> None:
        """Restore the last successfully persisted in-memory representation."""
        self._release_live_bookmarks()
        self.bookmarks = _live_copies(self._committed_bookmarks)
        self._invalidate_url_index()

    def _release_live_bookmarks(self) -> None:
        """Remember what each live bookmark was last saved as before it's replaced.

        Windows and workers keep the objects get_bookmark handed them. When one
        is saved after a reload, this is how the save knows which of its fields
        the caller changed and which only look different because another
        program edited the record meanwhile.
        """
        released = self._released

        for key, live in self.bookmarks.items():
            saved = self._committed_bookmarks.get(key)
            if saved is None:
                continue
            token = id(live)
            released[token] = (
                weakref.ref(live, lambda _ref, token=token: released.pop(token, None)),
                saved,
            )

    def _saved_state_of(self, bookmark: Bookmark) -> Optional[Bookmark]:
        """The last saved state of a bookmark object this manager handed out."""
        for key, value in self.bookmarks.items():
            if value is bookmark:
                return self._committed_bookmarks.get(key)
        entry = self._released.get(id(bookmark))
        if entry is not None and entry[0]() is bookmark:
            return entry[1]
        return None

    @staticmethod
    def _merge_held_edit(current: Bookmark, held: Bookmark, saved: Bookmark) -> Bookmark:
        """The fresh record with only the fields ``held`` changed since ``saved``."""
        before = vars(saved)
        changed = {
            name: value for name, value in vars(held).items()
            if name not in {"id", "modified_at"} and before.get(name) != value
        }
        merged = copy.deepcopy(current)
        clashes = sorted(name for name in changed if vars(current).get(name) != before.get(name))
        if clashes:
            log.info(
                f"Bookmark {current.id}: {', '.join(clashes)} also changed in another "
                "program; keeping this edit"
            )
        for name, value in changed.items():
            setattr(merged, name, copy.deepcopy(value))
        return merged

    # ---- normalized URL index ---------------------------------------------
    # Every method below assumes the caller already holds ``self._lock``.

    def _rebuild_url_index(self) -> None:
        index: Dict[str, List[int]] = {}
        keys: Dict[int, str] = {}
        rank: Dict[int, int] = {}
        for bookmark_id, bookmark in self.bookmarks.items():
            if bookmark.is_deleted:
                continue
            rank[bookmark_id] = len(rank)
            key = normalize_url(bookmark.url)
            if key:
                index.setdefault(key, []).append(bookmark_id)
                keys[bookmark_id] = key
        self._url_index = index
        self._url_key = keys
        self._url_rank = rank
        self._url_rank_next = len(rank)
        self._url_index_ready = True

    def _invalidate_url_index(self) -> None:
        """Force a rebuild; used when the whole mapping is swapped out."""
        self._url_index = {}
        self._url_key = {}
        self._url_rank = {}
        self._url_rank_next = 0
        self._url_index_ready = False

    def _index_bookmark(self, bookmark: Bookmark) -> None:
        """(Re)index one bookmark under its current URL.

        The previous key comes from ``_url_key`` rather than from the stored
        object, because a caller can hand us the very object already in
        ``self.bookmarks`` after mutating its URL, in which case the old URL
        is already gone and re-deriving it would leave a phantom entry.
        """
        if not self._url_index_ready:
            return
        bookmark_id = bookmark.id
        if bookmark.is_deleted:
            previous = self._url_key.get(bookmark_id)
            if previous is not None:
                self._drop_index_entry(bookmark_id, previous)
            self._url_rank.pop(bookmark_id, None)
            return
        key = normalize_url(bookmark.url)
        previous = self._url_key.get(bookmark_id)
        if previous == key:
            return
        if previous is not None:
            self._drop_index_entry(bookmark_id, previous)
        if not key:
            return
        if bookmark_id not in self._url_rank:
            self._url_rank[bookmark_id] = self._url_rank_next
            self._url_rank_next += 1
        ids = self._url_index.setdefault(key, [])
        # Keep each key's ids in library order so a duplicate resolves to the
        # same row a full scan would have returned.
        position = bisect.bisect_left(
            [self._url_rank.get(i, 0) for i in ids], self._url_rank[bookmark_id],
        )
        ids.insert(position, bookmark_id)
        self._url_key[bookmark_id] = key

    def _drop_index_entry(self, bookmark_id: int, key: str) -> None:
        ids = self._url_index.get(key)
        if ids and bookmark_id in ids:
            ids.remove(bookmark_id)
        if ids is not None and not ids:
            self._url_index.pop(key, None)
        self._url_key.pop(bookmark_id, None)

    def _unindex_bookmark(self, bookmark_id: int) -> None:
        if not self._url_index_ready:
            return
        key = self._url_key.get(bookmark_id)
        if key is not None:
            self._drop_index_entry(bookmark_id, key)
        self._url_rank.pop(bookmark_id, None)

    def _lookup_by_normalized_url(self, normalized: str) -> Optional[Bookmark]:
        """First live bookmark for a normalized URL, matching scan order."""
        if not self._url_index_ready:
            self._rebuild_url_index()
        for bookmark_id in self._url_index.get(normalized, []):
            bookmark = self.bookmarks.get(bookmark_id)
            if bookmark is not None and not bookmark.is_deleted:
                return bookmark
        return None

    def _mapping_from_snapshot(self, snapshot: List[Bookmark]) -> Dict[int, Bookmark]:
        """Validate stable bookmark identity and rebuild an ordered snapshot map."""
        mapping: Dict[int, Bookmark] = OrderedDict()
        for bookmark in snapshot:
            bookmark_id = self._coerce_bookmark_id(bookmark.id)
            if bookmark_id is None:
                raise ValueError("bookmark id must be a non-negative integer")
            if bookmark_id in mapping:
                raise ValueError(f"duplicate bookmark id {bookmark_id}")
            mapping[bookmark_id] = bookmark
        if list(mapping) != list(self.bookmarks):
            raise ValueError("bookmark IDs are immutable; use add/delete instead of re-keying an update")
        return mapping

    def _record_committed_state(self, mapping: Dict[int, Bookmark], revision: int) -> None:
        self.bookmarks = mapping
        self._storage_revision = revision
        self._committed_bookmarks = _frozen_copies(mapping, self._committed_bookmarks)
        # Another program may have saved right after this one, so the next
        # refresh asks storage instead of trusting the stamp taken now.
        self._seen_signature = None
        if hasattr(self, "_watch_revision"):
            self._watch_revision = revision
        if hasattr(self, "_watch_mtime"):
            self._watch_mtime = self._get_mtime()

    @property
    def storage_status(self):
        """Backend storage status; JSON exposes absent/valid-empty/corrupt states."""
        return getattr(self.storage, "status", None)

    @property
    def recovery_required(self) -> bool:
        status = self.storage_status
        return bool(status and status.recovery_required)

    @property
    def recovery_message(self) -> str:
        status = self.storage_status
        if not status or not status.recovery_required:
            return ""
        return (
            f"Library recovery required for {status.path}: {status.error}. "
            "Restore a verified backup or salvage complete records before editing."
        )

    def _ensure_storage_writable(self) -> None:
        check = getattr(self.storage, "assert_writable", None)
        if callable(check):
            check()

    def _sync_before_write(self) -> None:
        """Reload a newer persisted revision before applying a local mutation."""
        self._follow_library_move()
        self._ensure_storage_writable()
        get_revision = getattr(self.storage, "current_revision", None)
        if not callable(get_revision):
            return
        persisted = get_revision()
        loaded = getattr(self, "_storage_revision", 0)
        if persisted != loaded:
            log.info(
                f"Library advanced from revision {loaded} to {persisted}; "
                "reloading before write"
            )
            self._load_bookmarks()

    def _library_signature(self) -> tuple:
        """Cheap stamps of the library file and a SQLite write-ahead log."""
        stamps = []
        for path in (Path(self.filepath), Path(f"{self.filepath}-wal")):
            try:
                info = path.stat()
            except OSError:
                stamps.append(None)
                continue
            stamps.append((info.st_mtime_ns, info.st_size, info.st_ino))
        return tuple(stamps)

    def refresh_if_changed(self) -> bool:
        """Reload when another program saved the library since this copy was read.

        The MCP and REST servers call this before they answer, since only the
        desktop runs a file watcher. An unchanged library costs a file stat.
        Returns True when the library was reloaded.
        """
        with self._lock:
            if self._batch_depth:
                return False
            signature = self._library_signature()
            if signature == self._seen_signature:
                return False
            try:
                self._follow_library_move()
                get_revision = getattr(self.storage, "current_revision", None)
                persisted = get_revision() if callable(get_revision) else None
            except Exception as exc:
                log.warning(f"Could not check the library for changes: {exc}")
                return False
            self._seen_signature = signature
            if persisted is None or persisted == getattr(self, "_storage_revision", 0):
                return False
            log.info(
                f"Library advanced from revision {self._storage_revision} to {persisted}; reloading"
            )
            self._load_bookmarks()
            return True

    def reload(self):
        """Reload bookmarks from disk"""
        self._load_bookmarks()

    # --- Safepoints / backups (disaster recovery) ----------------------------

    def create_safepoint(self, label: str = "manual") -> Optional[str]:
        """Capture a preserved snapshot for recovery (startup, pre-import, etc.).

        Returns the safepoint name or None. No-ops gracefully on storage
        backends that don't support it.
        """
        fn = getattr(self.storage, "create_safepoint", None)
        if callable(fn):
            try:
                return fn(label)
            except Exception as exc:
                log.warning(f"Safepoint failed: {exc}")
        return None

    def list_backups(self) -> List[Tuple[str, datetime, int]]:
        """Available backups + safepoints (name, mtime, size), newest first."""
        fn = getattr(self.storage, "get_backups", None)
        return fn() if callable(fn) else []

    def restore_backup(self, name: str) -> bool:
        """Restore a backup/safepoint by name and reload into memory."""
        fn = getattr(self.storage, "restore_backup", None)
        if not callable(fn):
            return False
        with self._lock:
            if not fn(name):
                return False
            self._load_bookmarks()
        return True

    def install_recovery_bundle(self, bundle_path, *, data_dir=None):
        """Restore a full backup over this library, then read everything back.

        The library lock is held throughout, so no save lands between the files
        moving and the reload. ``data_dir`` defaults to the app's data folder,
        as ``bop recovery-bundle restore`` does. Returns the RestoreResult.
        """
        from bookmark_organizer_pro.services.recovery_bundle import restore_recovery_bundle

        with self._lock:
            result = restore_recovery_bundle(bundle_path, data_dir=data_dir, dry_run=False)
            if not result.applied:
                return result
            backend = result.storage_backend or self.storage_backend
            if backend != self.storage_backend:
                # The backup keeps its library in the other format, so open that one.
                suffix = ".sqlite" if backend == "sqlite" else ".json"
                path = self._resolve_storage_path(self.filepath.with_suffix(suffix), backend)
                self.storage = self._create_storage(path, backend)
                self.storage_backend = backend
                self.filepath = path
                if self._follows_saved_backend and backend == "json":
                    self.storage.library_has_moved = self._library_has_moved
            for manager in (self.category_manager, self.tag_manager):
                reload = getattr(manager, "reload", None)
                if callable(reload):
                    reload()
            self._load_bookmarks()
        return result

    def salvage_corrupt_file(self) -> Tuple[int, str]:
        """Explicitly salvage complete records while preserving the damaged source."""
        salvage = getattr(self.storage, "salvage", None)
        commit = getattr(self.storage, "commit_salvage", None)
        if not callable(salvage) or not callable(commit):
            return 0, ""
        with self._lock:
            bookmarks = salvage()
            preserved_path = commit(bookmarks)
            self._load_bookmarks()
        return len(bookmarks), preserved_path

    # --- File-change watching (R-74) ----------------------------------------

    def start_file_watcher(
        self,
        interval: float = 5.0,
        on_reload: callable = None,
        callback_scheduler: callable = None,
    ):
        """Poll the bookmark file's mtime and reload on external changes.

        ``on_reload`` is called (no args) after a successful reload so the
        GUI can refresh its views.
        """
        self.stop_file_watcher()
        self._watch_mtime = self._get_mtime()
        self._watch_signature = self._library_signature()
        self._watch_revision = getattr(self, "_storage_revision", 0)
        self._watch_callback = on_reload
        self._watch_scheduler = callback_scheduler
        self._watch_interval = interval
        self._watch_stop = threading.Event()
        self._watch_thread = threading.Thread(
            target=self._file_watch_loop, daemon=True
        )
        self._watch_thread.start()

    def stop_file_watcher(self):
        stop = getattr(self, "_watch_stop", None)
        if stop:
            stop.set()
        thread = getattr(self, "_watch_thread", None)
        if thread and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=max(getattr(self, "_watch_interval", 0.1) * 2, 0.2))

    def _get_mtime(self) -> float:
        try:
            return self.filepath.stat().st_mtime
        except OSError:
            return 0.0

    def _file_watch_loop(self):
        while not self._watch_stop.wait(self._watch_interval):
            try:
                self._follow_library_move()
                # Reading the revision parses the whole JSON library, so an
                # unchanged size, modified time and file identity stop here.
                signature = self._library_signature()
                if signature == self._watch_signature:
                    continue
                current = self._get_mtime()
                get_revision = getattr(self.storage, "current_revision", None)
                revision = get_revision() if callable(get_revision) else None
            except Exception as exc:
                log.warning(f"Could not poll library revision: {exc}")
                continue
            revision_changed = revision is not None and revision != self._watch_revision
            if revision_changed or (current != self._watch_mtime and current > 0):
                log.info("Bookmark file changed externally — reloading")
                try:
                    self._load_bookmarks()
                except Exception as exc:
                    # The signature stays old, so the next poll tries again.
                    log.warning(f"Could not reload the changed library: {exc}")
                    continue
                self._watch_mtime = current
                self._watch_revision = revision
                self._watch_signature = signature
                cb = self._watch_callback
                if cb:
                    try:
                        scheduler = self._watch_scheduler
                        scheduler(cb) if scheduler else cb()
                    except Exception as exc:
                        log.warning(f"Library reload callback failed: {exc}")
            else:
                self._watch_signature = signature

    def save_bookmarks(self):
        """Save all bookmarks to storage (thread-safe — holds lock through write)."""
        with self._lock:
            try:
                self._ensure_storage_writable()
            except Exception:
                self._restore_committed_state()
                raise
            if getattr(self, "_batch_depth", 0) > 0:
                self._batch_dirty = True
                return
            snapshot = list(self.bookmarks.values())
            self._save_snapshot(snapshot)

    def _save_snapshot(
        self,
        snapshot: List[Bookmark],
        removable: Callable[[int, Bookmark], bool] | None = None,
    ):
        """Persist a snapshot unless the current batch should coalesce saves.

        Caller must hold self._lock when batch state is relevant. ``removable``
        is asked about each bookmark this save drops when another program saved
        first; one it turns down stays in the library.
        """
        if getattr(self, "_batch_depth", 0) > 0:
            self._batch_dirty = True
            return
        try:
            mapping = self._mapping_from_snapshot(snapshot)
            revision = self._write_storage(
                [bm.to_dict() for bm in mapping.values()],
                expected_revision=getattr(self, "_storage_revision", 0),
            )
        except StorageConflictError as exc:
            if isinstance(exc, LibraryMovedError):
                self._restore_committed_state()
                raise
            self._retry_on_newer_library(
                self._committed_bookmarks, mapping, exc, removable=removable
            )
            return
        except Exception:
            self._restore_committed_state()
            raise
        self._record_committed_state(mapping, revision)

    def _retry_on_newer_library(
        self,
        baseline: Dict[int, Bookmark],
        local: Dict[int, Bookmark],
        conflict: StorageConflictError,
        *,
        removable: Callable[[int, Bookmark], bool] | None = None,
    ) -> None:
        """Apply this edit once more on top of what another program just saved.

        ``baseline`` is the library as this copy last saved or loaded it and
        ``local`` is the same library with the edit made. Only the fields the
        edit changed are carried over, so the other program's changes to the
        rest survive. When the edit can't be carried over, or the second save
        loses another race, memory holds the newer library and
        :class:`UnsavedEditError` names what was lost.
        """
        base = {key: bookmark.to_dict() for key, bookmark in baseline.items()}
        mine = {key: bookmark.to_dict() for key, bookmark in local.items()}
        changed = [key for key in mine if key in base and mine[key] != base[key]]
        added = [key for key in mine if key not in base]
        removed = [key for key in base if key not in mine]
        # Named as the user last saw them, before this edit.
        touched = [baseline.get(key) or local.get(key) for key in changed + added + removed]

        def lost(cause: BaseException) -> UnsavedEditError:
            error = UnsavedEditError(
                [bookmark.title or bookmark.url for bookmark in touched[:3]],
                len(touched),
            )
            error.__cause__ = cause
            return error

        log.info("Another program saved the library first; applying this edit to its copy")
        try:
            self._load_bookmarks()
        except Exception:
            self._restore_committed_state()
            raise
        if not touched:
            return
        newer = OrderedDict(self.bookmarks)
        for key in removed:
            if key in newer and removable is not None and not removable(key, newer[key]):
                log.info(f"Bookmark {key} changed in another program, so it stays")
                continue
            newer.pop(key, None)
        for key in changed:
            if key not in newer:
                raise lost(conflict)
            merged = newer[key].to_dict()
            for field, value in mine[key].items():
                if base[key].get(field) != value:
                    merged[field] = value
            newer[key] = Bookmark.from_dict(merged)
        live_urls = {
            normalize_url(bookmark.url)
            for bookmark in newer.values()
            if not bookmark.is_deleted
        }
        for key in added:
            bookmark = local[key]
            if key in newer or (
                not bookmark.is_deleted and normalize_url(bookmark.url) in live_urls
            ):
                raise lost(conflict)
            newer[key] = bookmark
        self.bookmarks = newer
        self._invalidate_url_index()
        try:
            revision = self._write_storage(
                [bookmark.to_dict() for bookmark in newer.values()],
                expected_revision=self._storage_revision,
            )
        except StorageConflictError as exc:
            self._restore_committed_state()
            if isinstance(exc, LibraryMovedError):
                raise
            # Show what beat this edit, so trying again starts from it.
            try:
                self._load_bookmarks()
            except Exception as reload_error:
                log.warning(f"Could not reload the library after a lost save: {reload_error}")
            raise lost(exc)
        except Exception:
            self._restore_committed_state()
            raise
        self._record_committed_state(newer, revision)
        self._rebuild_url_index()

    @contextlib.contextmanager
    def batch(self):
        """Suppress per-mutation saves; flush once on exit.

        Usage::

            with manager.batch():
                for url in urls:
                    manager.add_bookmark_clean(url=url, ...)
            # single save happens here
        """
        with self._lock:
            outermost = self._batch_depth == 0
            if outermost:
                self._sync_before_write()
                self._batch_snapshot = _frozen_copies(self.bookmarks, self._committed_bookmarks)
                self._batch_revision = getattr(self, "_storage_revision", 0)
                self._batch_dirty = False
                self._batch_failed = False
            self._batch_depth += 1
            try:
                yield
            except BaseException:
                self._batch_failed = True
                raise
            finally:
                self._batch_depth -= 1
                if self._batch_depth == 0:
                    snapshot_before = self._batch_snapshot
                    revision_before = self._batch_revision
                    conflict = None
                    try:
                        if self._batch_failed:
                            self.bookmarks = _live_copies(snapshot_before)
                            self._invalidate_url_index()
                            self._storage_revision = revision_before
                        elif self._batch_dirty:
                            snapshot = list(self.bookmarks.values())
                            mapping = self._mapping_from_snapshot(snapshot)
                            try:
                                revision = self._write_storage(
                                    [bm.to_dict() for bm in mapping.values()],
                                    expected_revision=revision_before,
                                )
                            except StorageConflictError as exc:
                                if isinstance(exc, LibraryMovedError):
                                    raise
                                conflict = exc
                            else:
                                self._record_committed_state(mapping, revision)
                    except Exception:
                        self.bookmarks = _live_copies(snapshot_before)
                        self._invalidate_url_index()
                        self._storage_revision = revision_before
                        raise
                    finally:
                        self._batch_dirty = False
                        self._batch_failed = False
                        del self._batch_snapshot
                        del self._batch_revision
                    if conflict is not None:
                        self._retry_on_newer_library(snapshot_before, mapping, conflict)

    def add_bookmark(self, bookmark: Bookmark, save: bool = True) -> Bookmark:
        """Add a new bookmark. Set save=False for batch operations."""
        if save and self._batch_depth == 0:
            self._sync_before_write()
        return self._insert_bookmark(bookmark, save)

    def _insert_bookmark(self, bookmark: Bookmark, save: bool = True) -> Bookmark:
        with self._lock:
            self._assign_unique_id(bookmark)
            self.bookmarks[bookmark.id] = bookmark
            self._index_bookmark(bookmark)
            if save and self._batch_depth > 0:
                # The batch saves once at the end. Copying the library here
                # would make every add inside it cost the size of the library.
                self._batch_dirty = True
            elif save:
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
        return bookmark
    
    def update_bookmark(self, bookmark_or_id, **kwargs) -> Optional[Bookmark]:
        """Update a bookmark's attributes. Can accept Bookmark object or bookmark_id.

        A Bookmark this manager handed out writes only the fields the caller
        changed since it was last saved, so an edit another program made to the
        same record in the meantime survives. When both changed one field, this
        save wins and the log says so.
        """
        saved_state = None
        if isinstance(bookmark_or_id, Bookmark):
            with self._lock:
                saved_state = self._saved_state_of(bookmark_or_id)
        if self._batch_depth == 0:
            self._sync_before_write()
        # Handle both Bookmark object and ID
        if isinstance(bookmark_or_id, Bookmark):
            bookmark = bookmark_or_id
            with self._lock:
                identity_key = next(
                    (key for key, value in self.bookmarks.items() if value is bookmark),
                    None,
                )
                requested_id = self._coerce_bookmark_id(bookmark.id)
                if identity_key is not None and requested_id != identity_key:
                    if self._batch_depth == 0:
                        self._restore_committed_state()
                    raise ValueError("bookmark IDs are immutable")
                bookmark_id = identity_key if identity_key is not None else requested_id
                if bookmark_id is None or bookmark_id not in self.bookmarks:
                    return None
                current = self.bookmarks[bookmark_id]
                if current.is_deleted:
                    return None
                if current is bookmark or saved_state is None or saved_state.id != bookmark_id:
                    updated = copy.deepcopy(bookmark)
                else:
                    updated = self._merge_held_edit(current, bookmark, saved_state)
                updated.id = bookmark_id
                updated.modified_at = datetime.now().isoformat()
                self.bookmarks[bookmark_id] = updated
                self._index_bookmark(updated)
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
            return updated

        # Legacy: ID with kwargs
        bookmark_id = self._coerce_bookmark_id(bookmark_or_id)
        if bookmark_id is None:
            return None
        with self._lock:
            bm = self.bookmarks.get(bookmark_id)
            if bm and not bm.is_deleted:
                if "id" in kwargs:
                    requested_id = self._coerce_bookmark_id(kwargs["id"])
                    if requested_id != bookmark_id:
                        raise ValueError("bookmark IDs are immutable")
                for key, value in kwargs.items():
                    if key != "id" and hasattr(bm, key):
                        setattr(bm, key, value)
                bm.modified_at = datetime.now().isoformat()
                self._index_bookmark(bm)
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
        return bm
    
    def edit_bookmark(
        self, bookmark_id, change: Callable[[Bookmark], Any]
    ) -> Optional[Bookmark]:
        """Apply ``change`` to the current copy of one live bookmark and save it.

        The library is brought up to date first, so a program that has been
        idle while another one saved still edits the newest record instead of
        failing on a stale copy. Returns the saved bookmark, or None when there
        is no live bookmark with that ID.
        """
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        if bookmark_id is None:
            return None
        if self._batch_depth == 0:
            self._sync_before_write()
        with self._lock:
            bookmark = self.bookmarks.get(bookmark_id)
            if bookmark is None or bookmark.is_deleted:
                return None
            try:
                change(bookmark)
            except Exception:
                if self._batch_depth == 0:
                    self._restore_committed_state()
                raise
            bookmark.modified_at = datetime.now().isoformat()
            self._index_bookmark(bookmark)
            if self._batch_depth > 0:
                # The batch saves once at the end, so an import that updates
                # thousands of rows doesn't copy the library for each one.
                self._batch_dirty = True
            else:
                self._save_snapshot(list(self.bookmarks.values()))
            return self.bookmarks.get(bookmark_id)

    def delete_bookmark(self, bookmark_id: int) -> bool:
        """Move a live bookmark to persistent trash without touching artifacts."""
        return self.move_to_trash(bookmark_id)

    def discard_uncommitted_bookmark(self, bookmark_id: int) -> bool:
        """Remove a row created by a failed transaction before it became user data."""
        if self._batch_depth == 0:
            self._sync_before_write()
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        if bookmark_id is None:
            return False
        with self._lock:
            if bookmark_id in self.bookmarks:
                del self.bookmarks[bookmark_id]
                self._unindex_bookmark(bookmark_id)
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
                try:
                    self.reader_progress_store.reset(bookmark_id)
                except Exception as exc:
                    log.warning("Could not remove reader progress for %s: %s", bookmark_id, exc)
                return True
        return False
    
    def get_bookmark(
        self,
        bookmark_id: int,
        *,
        include_deleted: bool = False,
    ) -> Optional[Bookmark]:
        """Get a bookmark by ID, hiding persistent trash by default."""
        return self.get_bookmark_record(bookmark_id, include_deleted=include_deleted)

    def get_bookmark_record(
        self,
        bookmark_id: int,
        *,
        include_deleted: bool = False,
    ) -> Optional[Bookmark]:
        """Get one bookmark record, optionally including persistent trash."""
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        if bookmark_id is None:
            return None
        bookmark = self.bookmarks.get(bookmark_id)
        if bookmark is None or (bookmark.is_deleted and not include_deleted):
            return None
        return bookmark
    
    def import_html_file(self, filepath: str, source_name: str = "") -> Tuple[int, int]:
        """Import bookmarks from a Netscape HTML file.

        Routed through the same parser the desktop uses so both surfaces read
        the enclosing folder as the category and the TAGS attribute as tags.
        """
        from bookmark_organizer_pro.importers import (
            NetscapeBookmarkImporter,
            SessionImportStats,
        )

        stats = SessionImportStats()
        parsed = NetscapeBookmarkImporter.import_from_netscape(
            filepath, categorize=self.category_manager.categorize_url, stats=stats
        )
        if stats.malformed_source:
            log.warning(f"Import source {Path(filepath).name}: {stats.malformed_source}")
        added = duplicates = 0
        existing_urls = {normalize_url(bm.url) for bm in self._iter_snapshot()}
        source = source_name or Path(filepath).name

        for parsed_bookmark in parsed:
            href = parsed_bookmark.url
            valid_url, error = validate_url(href)
            if not valid_url or not href.startswith(('http://', 'https://')):
                if href:
                    log.warning(f"Skipping invalid imported URL '{href[:80]}': {error}")
                continue

            normalized = normalize_url(href)
            if normalized in existing_urls:
                duplicates += 1
                continue

            try:
                bm = Bookmark(
                    id=None,
                    title=(parsed_bookmark.title or href)[:500],
                    url=href,
                    category=parsed_bookmark.category,
                    tags=list(parsed_bookmark.tags),
                    notes=parsed_bookmark.notes,
                    modified_at=parsed_bookmark.modified_at,
                    source_file=source
                )
            except ValueError as exc:
                log.warning(f"Skipping invalid imported bookmark '{href[:80]}': {exc}")
                continue
            if parsed_bookmark.created_at:
                bm.created_at = parsed_bookmark.created_at
            if parsed_bookmark.icon:
                bm.icon = parsed_bookmark.icon
            self.add_bookmark(bm, save=False)
            existing_urls.add(normalized)
            added += 1

        if added > 0:
            self.save_bookmarks()
        for extras in stats.library_extras:
            self.import_library_extras(extras)

        return added, duplicates
    
    def import_json_file(self, filepath: str) -> Tuple[int, int]:
        """Import bookmarks from a JSON file.

        Raises ValueError with the reason when the file can't be read as a
        bookmark list, so a damaged file never reads as an import of nothing.
        File paths in the records are cleared, since they point at files on
        the machine the export came from, or anywhere on this one.
        """
        from bookmark_organizer_pro.importers import native_library_extras

        try:
            # utf-8-sig: Windows tools often save JSON with a byte order mark.
            with open(filepath, 'r', encoding='utf-8-sig') as f:
                data = json.load(f)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            log.error(f"Error reading JSON file {filepath}: {e}")
            raise ValueError(f"{filepath} could not be read as JSON: {e}") from e

        added = duplicates = 0
        existing_urls = {normalize_url(bm.url) for bm in self._iter_snapshot()}

        bookmarks_data = data.get("bookmarks", data.get("data", [])) if isinstance(data, dict) else data
        if not isinstance(bookmarks_data, list):
            log.error(f"Invalid JSON structure in {filepath}")
            raise ValueError(f"{filepath} holds no list of bookmarks")

        for item in bookmarks_data:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            valid_url, error = validate_url(url)
            if not valid_url:
                log.warning(f"Skipping invalid bookmark URL '{url[:80]}': {error}")
                continue
            normalized = normalize_url(url)
            if normalized in existing_urls:
                duplicates += 1
                continue

            try:
                bm = Bookmark.from_dict(item)
                drop_artifact_paths(bm)
                self.add_bookmark(bm, save=False)
                existing_urls.add(normalized)
                added += 1
            except Exception as e:
                log.warning(f"Skipping invalid bookmark '{url[:80]}': {e}")

        if added > 0:
            self.save_bookmarks()
        extras = native_library_extras(data)
        if extras:
            self.import_library_extras(extras)

        return added, duplicates

    def import_library_extras(self, extras: Dict[str, Any]) -> Dict[str, int]:
        """Restore what a native export carries besides its bookmark rows.

        Call it once the rows are in. Highlights and reading positions name a
        bookmark by the ID it had in the exported library, so they are matched
        here by address. Nothing already in this library is replaced, which is
        what makes importing the same file twice harmless.
        """
        from bookmark_organizer_pro.services.reader_annotations import (
            ReaderAnnotationStore,
            ReaderHighlight,
        )

        urls = extras.get("urls") if isinstance(extras.get("urls"), dict) else {}

        def rows_here(key: str) -> List[Dict[str, Any]]:
            rows = extras.get(key)
            matched = []
            for row in rows if isinstance(rows, list) else ():
                url = urls.get(str(row.get("bookmark_id"))) if isinstance(row, dict) else ""
                bookmark = self.find_by_url(url) if url else None
                if bookmark is not None:
                    matched.append({**row, "bookmark_id": bookmark.id})
            return matched

        counts = {
            "categories": self.category_manager.adopt_categories(extras.get("categories")),
            "tags": self.tag_manager.adopt_tags(extras.get("tags")),
            "highlights": 0,
            "reading_progress": self.reader_progress_store.merge(rows_here("reading_progress")),
        }
        if counts["reading_progress"]:
            self.reader_progress_store.apply_to_bookmarks(self.bookmarks.values())
            self.save_bookmarks()

        highlight_rows = rows_here("highlights")
        if highlight_rows:
            store = ReaderAnnotationStore(self.filepath.parent / "reader_annotations.json")

            def passage(item: ReaderHighlight) -> tuple:
                return item.bookmark_id, item.char_start, item.char_end, item.quote_exact

            known = {passage(item) for item in store.list_all()}
            additions = []
            for row in highlight_rows:
                try:
                    highlight = ReaderHighlight.from_dict(row)
                except (TypeError, ValueError) as exc:
                    log.warning(f"Skipping an unusable highlight in the import: {exc}")
                    continue
                if passage(highlight) not in known:
                    known.add(passage(highlight))
                    additions.append(highlight)
            counts["highlights"] = store.add_many(additions)
        log.info(f"Restored from the export: {counts}")
        return counts
    
    def get_bookmarks_by_category(self, category: str, 
                                   include_children: bool = True) -> List[Bookmark]:
        """Get bookmarks in a category"""
        results = []
        for bm in self._iter_snapshot():
            if bm.category == category:
                results.append(bm)
            elif include_children and bm.parent_category == category:
                results.append(bm)
        return results

    def category_rename_refusal(self, old_name: str, new_name: str) -> str:
        """Why ``old_name`` can't become ``new_name``, or "" when it can."""
        new_name = str(new_name or "").strip()
        categories = self.category_manager.categories
        if old_name not in categories:
            return format_message("There's no category named '{name}'.", name=old_name)
        if "Uncategorized" in old_name:
            return _("The review category can't be renamed.")
        if not new_name or new_name == old_name:
            return _("Type a new name with at least one visible character.")
        if new_name in categories:
            return format_message(
                "A category named '{name}' already exists, so nothing was renamed.", name=new_name,
            )
        return ""

    def rename_category(self, old_name: str, new_name: str) -> Tuple[bool, str]:
        """Rename a category on its bookmarks and in the category list, in one save.

        A bookmark filed under the old name moves to the new one. A bookmark in
        a subcategory keeps its own category and only its parent follows, so a
        rename never flattens the tree. Returns ``(renamed, reason)``, where the
        reason says why nothing changed.
        """
        new_name = str(new_name or "").strip()
        refusal = self.category_rename_refusal(old_name, new_name)
        if refusal:
            return False, refusal
        try:
            with self.batch():
                stamp = datetime.now().isoformat()
                for bookmark in self.bookmarks.values():
                    moved = bookmark.category == old_name or bookmark.parent_category == old_name
                    if bookmark.category == old_name:
                        bookmark.category = new_name
                    if bookmark.parent_category == old_name:
                        bookmark.parent_category = new_name
                    if moved:
                        bookmark.modified_at = stamp
                        self._batch_dirty = True
                if not self.category_manager.rename_category(old_name, new_name):
                    raise RuntimeError(f"category {old_name!r} could not be renamed")
        except Exception:
            # The batch put the bookmarks back; the category list follows them.
            if new_name in self.category_manager.categories and old_name not in self.category_manager.categories:
                self.category_manager.rename_category(new_name, old_name)
            raise
        return True, ""

    def get_bookmarks_by_tag(self, tag: str) -> List[Bookmark]:
        """Get bookmarks with a specific tag"""
        tag_lower = str(tag or "").strip().lower()
        if not tag_lower:
            return []
        return [bm for bm in self._iter_snapshot()
                if any(tag_lower == str(t).lower() for t in bm.tags)]
    
    def _iter_snapshot(self, *, include_deleted: bool = False) -> List[Bookmark]:
        """Return a thread-safe snapshot for read-only iteration.

        Readers must never iterate ``self.bookmarks`` directly: a concurrent
        mutating thread (AI categorization, file-watcher reload, merge/trash)
        can change the dict size mid-iteration and raise ``RuntimeError`` or
        yield a torn view. Snapshotting the values under the lock avoids both.
        """
        with self._lock:
            values = list(self.bookmarks.values())
        if include_deleted:
            return values
        return [bookmark for bookmark in values if not bookmark.is_deleted]

    def get_all_bookmarks(self, *, include_deleted: bool = False) -> List[Bookmark]:
        """Get live bookmarks, or every persisted record when explicitly requested."""
        return self._iter_snapshot(include_deleted=include_deleted)

    def get_pinned_bookmarks(self) -> List[Bookmark]:
        """Get pinned bookmarks"""
        return [bm for bm in self._iter_snapshot() if bm.is_pinned]

    def get_archived_bookmarks(self) -> List[Bookmark]:
        """Get archived bookmarks"""
        return [bm for bm in self._iter_snapshot() if bm.is_archived]

    def get_recent_bookmarks(self, days: int = 7) -> List[Bookmark]:
        """Get recently added bookmarks"""
        try:
            days = max(0, int(days))
        except (TypeError, ValueError):
            days = 7
        cutoff = datetime.now() - timedelta(days=days)
        results = []
        for bm in self._iter_snapshot():
            try:
                created = datetime.fromisoformat(bm.created_at.replace('Z', '+00:00'))
                if created.replace(tzinfo=None) > cutoff:
                    results.append(bm)
            except Exception:
                pass
        return sorted(results, key=lambda x: x.created_at, reverse=True)

    def get_stale_bookmarks(self, days: int = 90) -> List[Bookmark]:
        """Get bookmarks not visited in the given number of days."""
        return [bm for bm in self._iter_snapshot() if bm.age_days > days or bm.is_stale]

    def get_frequently_visited(self, limit: int = 20) -> List[Bookmark]:
        """Get most frequently visited bookmarks"""
        try:
            limit = max(0, int(limit))
        except (TypeError, ValueError):
            limit = 20
        visited = [
            bm for bm in self._iter_snapshot()
            if safe_int(getattr(bm, "visit_count", 0), 0) > 0
        ]
        return sorted(
            visited,
            key=lambda x: safe_int(getattr(x, "visit_count", 0), 0),
            reverse=True,
        )[:limit]

    def get_category_counts(self) -> Dict[str, int]:
        """Get bookmark count per category"""
        counts = {cat: 0 for cat in self.category_manager.categories}
        for bm in self._iter_snapshot():
            counts[bm.category] = counts.get(bm.category, 0) + 1
        return counts

    def get_tag_counts(self) -> Dict[str, int]:
        """Get bookmark count per tag"""
        counts: Dict[str, int] = {}
        for bm in self._iter_snapshot():
            for tag in bm.tags:
                counts[tag] = counts.get(tag, 0) + 1
        return counts
    
    def search_bookmarks(
        self, query: str, category: str = None, *, candidates: List[Bookmark] = None
    ) -> List[Bookmark]:
        """Search bookmarks with advanced query.

        ``candidates`` lets a caller that already holds a snapshot search it
        instead of causing another full copy of the library.
        """
        results = self.search_engine.search(
            self._search_candidates(category, candidates), query,
        )
        return [bm for bm, score in results]

    def search_bookmarks_with_diagnostics(
        self, query: str, category: str = None, *, candidates: List[Bookmark] = None
    ) -> Tuple[List[Bookmark], list]:
        """Search and return the query's own diagnostics beside its results.

        The servers answer several clients at once, so they can't read the
        diagnostics back from the shared search engine afterwards.
        """
        results, diagnostics = self.search_engine.search_with_diagnostics(
            self._search_candidates(category, candidates), query,
        )
        return [bm for bm, score in results], diagnostics

    def _search_candidates(
        self, category: str = None, candidates: List[Bookmark] = None
    ) -> List[Bookmark]:
        if candidates is not None:
            return candidates
        if category:
            return self.get_bookmarks_by_category(category)
        return self.get_all_bookmarks()
    
    def find_duplicates(self, *, by_final_address: bool = False) -> Dict[str, List[Bookmark]]:
        """Find duplicate bookmarks using normalized URLs.

        Uses academic-grade URL canonicalization: strips tracking params,
        normalizes scheme/host/port/path, removes fragments, sorts query params.
        ``by_final_address`` groups by the redirect target a link check stored.
        """
        from bookmark_organizer_pro.services.dup_hybrid import final_address

        url_map: Dict[str, List[Bookmark]] = {}
        for bm in self._iter_snapshot():
            canonical = normalize_url(final_address(bm) if by_final_address else bm.url)
            url_map.setdefault(canonical, []).append(bm)

        return {url: bms for url, bms in url_map.items() if len(bms) > 1}

    def _plan_address_changes(
        self, proposals: Iterable[Tuple[Bookmark, Optional[str]]]
    ) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
        """Turn (bookmark, new URL) proposals into changes and skips.

        A new address that isn't a web address, or that another bookmark
        already has, is skipped with the reason so nothing merges by accident.
        """
        taken = {normalize_url(bm.url): int(bm.id) for bm in self._iter_snapshot()}
        changes: List[Tuple[int, str, str]] = []
        skipped: List[Tuple[int, str, str]] = []
        for bm, new_url in proposals:
            if not new_url or new_url == bm.url:
                continue
            valid, error = validate_url(new_url)
            if not valid or not new_url.startswith(("http://", "https://")):
                skipped.append((int(bm.id), bm.url, error or "not a web address"))
                continue
            key = normalize_url(new_url)
            owner = taken.get(key)
            if owner is not None and owner != int(bm.id):
                skipped.append((int(bm.id), bm.url, f"bookmark {owner} already has {new_url}"))
                continue
            taken[key] = int(bm.id)
            changes.append((int(bm.id), bm.url, new_url))
        return changes, skipped

    def recheck_address_changes(
        self, changes: Iterable[Tuple[int, str, str]]
    ) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
        """Check planned (id, old URL, new URL) changes again against the library as it is now.

        A preview can stay open while another window saves a bookmark at one
        of the new addresses, so the plan is redone under the lock right
        before it applies. Returns the changes that still hold and the skips
        with their reasons.
        """
        with self._lock:
            if not self._batch_depth:
                self._sync_before_write()
            proposals: List[Tuple[Bookmark, Optional[str]]] = []
            skipped: List[Tuple[int, str, str]] = []
            for bookmark_id, old_url, new_url in changes:
                current = self.bookmarks.get(int(bookmark_id))
                if current is None or current.is_deleted:
                    skipped.append((int(bookmark_id), old_url, "it was deleted after the preview"))
                elif current.url != old_url:
                    skipped.append((int(bookmark_id), old_url, "its address changed after the preview"))
                else:
                    proposals.append((current, new_url))
            still, taken = self._plan_address_changes(proposals)
            return still, skipped + taken

    def plan_address_rewrite(
        self, find: str, replace: str, *, prefix: bool = False
    ) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
        """Preview swapping a hostname (or, with ``prefix``, an address start) everywhere.

        Returns ``(changes, skipped)``, each a list of ``(id, url, new url or reason)``.
        Nothing is saved: apply the changes with a FieldChangesCommand.
        """
        from bookmark_organizer_pro.url_utils import URLUtilities

        rewrite = URLUtilities.rewrite_prefix if prefix else URLUtilities.rewrite_host
        return self._plan_address_changes(
            (bm, rewrite(bm.url, find, replace)) for bm in self._iter_snapshot()
        )

    def plan_https_upgrades(
        self, *, checker: Optional[Callable[[str], bool]] = None, max_workers: int = 4,
    ) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
        """Try the https form of every http:// link and preview the ones that answer.

        This makes one request per http:// link, so call it off the UI thread
        and only when the user asks.
        """
        from bookmark_organizer_pro.url_utils import URLUtilities

        checker = checker or URLUtilities.check_https_available
        plain = [bm for bm in self._iter_snapshot() if bm.url.lower().startswith("http://")]
        if not plain:
            return [], []
        with ThreadPoolExecutor(max_workers=max(1, min(int(max_workers), 8))) as pool:
            working = list(pool.map(lambda bm: bool(checker(bm.url)), plain))
        return self._plan_address_changes(
            (bm, "https://" + bm.url[len("http://"):] if ok else None)
            for bm, ok in zip(plain, working)
        )

    def merge_duplicates(self, dry_run: bool = False) -> Tuple[int, int]:
        """Find and merge duplicate bookmarks, keeping the best data from each.

        Returns (groups_merged, bookmarks_removed).
        If dry_run=True, returns counts without modifying data.
        """
        dupes = self.find_duplicates()
        groups_merged = 0
        bookmarks_removed = 0

        if dry_run:
            for bm_list in dupes.values():
                if len(bm_list) >= 2:
                    groups_merged += 1
                    bookmarks_removed += len(bm_list) - 1
            return groups_merged, bookmarks_removed

        self._ensure_storage_writable()

        # Mutating the dict (keeper update + removals) must happen under the
        # lock so a concurrent reader/watcher can't observe a half-merged state
        # or raise "dictionary changed size during iteration".
        with self._lock:
            for canonical_url, bm_list in dupes.items():
                if len(bm_list) < 2:
                    continue

                merged_data = merge_duplicate_bookmarks(bm_list)
                # Keep the first bookmark, update it with merged data, delete the rest
                keeper = bm_list[0]
                for key, value in merged_data.items():
                    if key != 'id' and hasattr(keeper, key):
                        setattr(keeper, key, value)
                keeper.modified_at = datetime.now().isoformat()
                self.bookmarks[keeper.id] = keeper

                for bm in bm_list[1:]:
                    self._trash_bookmark_locked(bm)
                # The keeper's URL can change during the merge, so rebuild
                # rather than trying to patch each entry.
                self._invalidate_url_index()

                groups_merged += 1
                bookmarks_removed += len(bm_list) - 1

            if groups_merged > 0:
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)

        return groups_merged, bookmarks_removed

    def get_health_scores(self) -> List[Tuple[Bookmark, int]]:
        """Get health scores for all bookmarks, sorted worst-first."""
        scored = [(bm, calculate_health_score(bm)) for bm in self._iter_snapshot()]
        return sorted(scored, key=lambda x: x[1])

    def fetch_metadata_for_bookmark(self, bookmark_id: int) -> bool:
        """Fetch and update title/description/favicon from the live URL.

        Returns True if any field was updated.
        """
        self._ensure_storage_writable()
        bm = self.get_bookmark(bookmark_id)
        if not bm:
            return False

        meta = fetch_page_metadata(bm.url)
        updated = False

        if meta['title'] and (not bm.title or bm.title == bm.url):
            bm.title = meta['title']
            updated = True

        if meta['description'] and not bm.description:
            bm.description = meta['description']
            updated = True

        if meta['favicon_url'] and not bm.favicon_url:
            bm.favicon_url = meta['favicon_url']
            updated = True

        if updated:
            bm.modified_at = datetime.now().isoformat()
            self.save_bookmarks()

        return updated

    def check_wayback(self, bookmark_id: int) -> Optional[str]:
        """Check if a bookmark has a Wayback Machine snapshot.

        Returns the archive URL or None.
        """
        bm = self.get_bookmark(bookmark_id)
        if not bm:
            return None
        return wayback_check(bm.url)

    def save_to_wayback(self, bookmark_id: int) -> WaybackSave:
        """Ask the Wayback Machine for a public copy of a bookmark's page.

        The result says whether a new capture exists, the archive kept an
        older one, the job is still running, or why it failed.
        """
        bm = self.get_bookmark(bookmark_id)
        if not bm:
            return WaybackSave(WAYBACK_FAILED, reason="that bookmark is no longer in the library")
        return request_wayback_capture(bm.url)
    
    # ── Persistent trash ---------------------------------------------------
    def _trash_bookmark_locked(self, bookmark: Bookmark) -> bool:
        if bookmark.is_deleted:
            return False
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        bookmark.deleted_at = now
        bookmark.custom_data.pop("_deleted_at", None)
        bookmark.modified_at = now
        self._unindex_bookmark(int(bookmark.id))
        return True

    def move_to_trash(self, bookmark_id: int) -> bool:
        """Persist a deletion timestamp while preserving state and artifacts."""
        if self._batch_depth == 0:
            self._sync_before_write()
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        if bookmark_id is None:
            return False
        with self._lock:
            bookmark = self.bookmarks.get(bookmark_id)
            if bookmark is None or not self._trash_bookmark_locked(bookmark):
                return False
            self._save_snapshot(list(self.bookmarks.values()))
        return True

    def soft_delete_bookmark(self, bookmark_id: int) -> bool:
        """Compatibility alias for the persistent trash contract."""
        return self.move_to_trash(bookmark_id)

    def restore_from_trash(self, bookmark_id: int) -> bool:
        """Restore one trashed bookmark without changing its archive state."""
        if self._batch_depth == 0:
            self._sync_before_write()
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        if bookmark_id is None:
            return False
        with self._lock:
            bookmark = self.bookmarks.get(bookmark_id)
            if bookmark is None or not bookmark.is_deleted:
                return False
            normalized = normalize_url(bookmark.url)
            existing = self._lookup_by_normalized_url(normalized)
            if existing is not None and existing.id != bookmark_id:
                return False
            bookmark.deleted_at = ""
            bookmark.custom_data.pop("_deleted_at", None)
            bookmark.modified_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            self._index_bookmark(bookmark)
            self._save_snapshot(list(self.bookmarks.values()))
        return True

    def restore_blocker(self, bookmark_id: int) -> tuple[str, Optional[Bookmark]]:
        """Why ``restore_from_trash`` would refuse a bookmark.

        ``("live", None)`` when it's already out of Trash, ``("gone", None)``
        when it was purged, ``("duplicate", other)`` when a live bookmark has
        its address, and ``("", None)`` when nothing stands in the way.
        """
        bookmark_id = self._coerce_bookmark_id(bookmark_id)
        with self._lock:
            bookmark = self.bookmarks.get(bookmark_id) if bookmark_id is not None else None
            if bookmark is None:
                return "gone", None
            if not bookmark.is_deleted:
                return "live", None
            existing = self._lookup_by_normalized_url(normalize_url(bookmark.url))
            if existing is not None and existing.id != bookmark_id:
                return "duplicate", existing
            return "", None

    def get_trash(self) -> List[Bookmark]:
        """Return trashed records newest first."""
        trashed = [
            bookmark
            for bookmark in self._iter_snapshot(include_deleted=True)
            if bookmark.is_deleted
        ]
        return sorted(trashed, key=lambda item: (item.deleted_at, int(item.id)), reverse=True)

    def owned_artifact_paths(self, bookmark: Bookmark) -> tuple[Path, ...]:
        """Resolve every existing local artifact owned by one bookmark."""
        owned, foreign = self.split_artifact_paths(bookmark)
        if foreign:
            raise ValueError(f"owned artifact is outside local library storage: {foreign[0]}")
        return owned

    def split_artifact_paths(self, bookmark: Bookmark) -> tuple[tuple[Path, ...], tuple[str, ...]]:
        """Return a bookmark's existing files inside the library, and the paths that aren't.

        A path outside the data folder, or one that can't be checked, lands in
        the second tuple so a caller can leave it alone and report it.
        """
        root = self.filepath.parent.resolve()
        candidates: set[Path] = set()
        for field_name in (
            "snapshot_path",
            "extracted_text_path",
            "youtube_transcript_path",
            "screenshot_path",
        ):
            value = str(getattr(bookmark, field_name, "") or "").strip()
            if value:
                candidates.add(Path(value).expanduser())
        snapshots_root = root / "snapshots"
        bookmark_id = str(int(bookmark.id))
        if snapshots_root.is_dir():
            candidates.update(path for path in snapshots_root.glob(f"{bookmark_id}.*") if path.is_file())
            history_root = snapshots_root / bookmark_id
            if history_root.is_dir():
                candidates.update(path for path in history_root.rglob("*") if path.is_file())
        resolved: set[Path] = set()
        foreign: set[str] = set()
        for candidate in candidates:
            try:
                path = candidate.resolve(strict=False)
                if not path.exists():
                    continue
                if not path.is_file() or not path.is_relative_to(root):
                    foreign.add(str(candidate))
                    continue
            except (OSError, RuntimeError):
                foreign.add(str(candidate))
                continue
            resolved.add(path)
        return tuple(sorted(resolved, key=lambda path: path.as_posix())), tuple(sorted(foreign))

    def purge_trash(
        self,
        bookmark_ids: Iterable[int] | None = None,
        *,
        recovery_dir: str | Path | None = None,
        recovery_bundle_factory: Callable | None = None,
        recovery_coverage_verifier: Callable | None = None,
    ) -> TrashPurgeResult:
        """Permanently purge trash once a recovery copy of those bookmarks is verified.

        The manager lock is held only to read the targets and to commit, never
        while the bundle is written, so reads stay quick during a long purge.
        Records are saved before any file is removed, so a failed save leaves
        every file in place. A file outside the data folder is left alone and
        reported in ``skipped_paths``. The library is checked again under the
        lock right before removal, and a bookmark another program took out of
        Trash meanwhile keeps its record and files and lands in ``skipped_ids``.
        """
        if self._batch_depth:
            raise RuntimeError("Trash cannot be purged inside a bookmark batch")
        self._sync_before_write()
        with self._lock:
            trash = {int(bookmark.id): bookmark for bookmark in self.get_trash()}
            if bookmark_ids is None:
                requested = tuple(trash)
            else:
                normalized = {
                    value
                    for raw in bookmark_ids
                    if (value := self._coerce_bookmark_id(raw)) is not None
                }
                requested = tuple(sorted(normalized))
            targets = {
                bookmark_id: copy.deepcopy(trash[bookmark_id])
                for bookmark_id in requested
                if bookmark_id in trash
            }
            missing = tuple(sorted(set(requested) - set(targets)))
            if not targets:
                errors = ("No matching trashed bookmarks were found",) if requested else ()
                return TrashPurgeResult(
                    requested_ids=requested,
                    failed_ids=missing,
                    errors=errors,
                )
            reference_values = {
                value
                for bookmark in self.bookmarks.values()
                if int(bookmark.id) not in targets
                for field_name in _ARTIFACT_FIELDS
                if (value := str(getattr(bookmark, field_name, "") or "").strip())
            }

        root = self.filepath.parent.resolve()
        artifacts: dict[int, tuple[Path, ...]] = {}
        foreign: dict[int, tuple[str, ...]] = {}
        for bookmark_id, bookmark in targets.items():
            artifacts[bookmark_id], foreign[bookmark_id] = self.split_artifact_paths(bookmark)
        remaining_references: set[Path] = set()
        for value in reference_values:
            try:
                remaining_references.add(Path(value).expanduser().resolve(strict=False))
            except (OSError, RuntimeError):
                continue
        artifacts = {
            bookmark_id: tuple(path for path in paths if path not in remaining_references)
            for bookmark_id, paths in artifacts.items()
        }
        coverage_paths = {
            path.relative_to(root).as_posix()
            for paths in artifacts.values()
            for path in paths
        }

        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
        from bookmark_organizer_pro.services.recovery_bundle import (
            create_trash_purge_bundle,
            prune_trash_purge_bundles,
            verify_recovery_bundle_coverage,
        )
        from bookmark_organizer_pro.services.snapshot import SnapshotFailureStore
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

        recovery_bundle_factory = recovery_bundle_factory or create_trash_purge_bundle
        recovery_coverage_verifier = recovery_coverage_verifier or verify_recovery_bundle_coverage
        destination_root = Path(recovery_dir) if recovery_dir is not None else root / "backups" / "trash"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        destination = destination_root / f"trash_purge_{stamp}.zip"
        try:
            destination_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="bop-purge-") as scratch:
                sidecars = self._trash_sidecar_slices(root, Path(scratch), tuple(targets))
                coverage_paths.update(sidecars)
                bundle = Path(recovery_bundle_factory(
                    destination,
                    data_dir=root,
                    records=[bookmark.to_dict() for bookmark in targets.values()],
                    artifacts=[path for paths in artifacts.values() for path in paths],
                    sidecars=sidecars,
                )).resolve()
            recovery_coverage_verifier(
                bundle,
                bookmark_ids=targets,
                relative_paths=coverage_paths,
            )
        except Exception as exc:
            return TrashPurgeResult(
                requested_ids=requested,
                failed_ids=tuple(sorted(set(targets) | set(missing))),
                recovery_bundle=str(destination) if destination.is_file() else "",
                errors=(f"Recovery bundle verification failed: {exc}",),
            )

        annotations_path = root / "reader_annotations.json"
        progress_path = root / "reader_progress.json"
        history_path = root / "snapshot_history.json"
        failures_path = root / "snapshot_failures.json"
        try:
            annotations = (
                ReaderAnnotationStore(annotations_path)
                if annotations_path.is_file()
                else None
            )
            history = (
                SnapshotHistoryStore(root / "snapshots")
                if history_path.is_file()
                else None
            )
            failures = (
                SnapshotFailureStore(failures_path)
                if failures_path.is_file()
                else None
            )
        except Exception as exc:
            return TrashPurgeResult(
                requested_ids=requested,
                failed_ids=tuple(sorted(set(targets) | set(missing))),
                recovery_bundle=str(bundle),
                errors=(f"Trash metadata could not be opened safely: {exc}",),
            )

        failed: list[int] = list(missing)
        errors: list[str] = []
        purged: list[int] = []
        # Bookmarks another program took out of Trash while the copy was written.
        skipped: list[int] = []

        def unchanged(bookmark_id: int, current: Bookmark) -> bool:
            snapshot = targets[bookmark_id]
            return (
                current.is_deleted
                and current.deleted_at == snapshot.deleted_at
                and current.modified_at == snapshot.modified_at
            )

        def sort_out(bookmark_id: int, current: Bookmark | None) -> None:
            if current is None or not current.is_deleted:
                skipped.append(bookmark_id)
                return
            failed.append(bookmark_id)
            errors.append(
                f"Bookmark {bookmark_id} changed while its recovery copy was written, so it stays"
            )

        with self._lock:
            try:
                # Another program may have restored or edited one of these
                # while the bundle was written, so look again right before removal.
                self._sync_before_write()
            except Exception as exc:
                return TrashPurgeResult(
                    requested_ids=requested,
                    failed_ids=tuple(sorted(set(targets) | set(missing))),
                    recovery_bundle=str(bundle),
                    errors=(f"The library could not be checked before purging: {exc}",),
                )
            for bookmark_id in targets:
                current = self.bookmarks.get(bookmark_id)
                if current is None or not unchanged(bookmark_id, current):
                    sort_out(bookmark_id, current)
                    continue
                purged.append(bookmark_id)
            if purged:
                for bookmark_id in purged:
                    self.bookmarks.pop(bookmark_id, None)
                    self._unindex_bookmark(bookmark_id)
                try:
                    self._save_snapshot(list(self.bookmarks.values()), removable=unchanged)
                except Exception as exc:
                    # The save put the records back. Nothing on disk was touched.
                    failed.extend(purged)
                    errors.append(f"Purged bookmark records could not be committed: {exc}")
                    purged = []
                # A save that lost a race keeps any bookmark the winner restored.
                for bookmark_id in [key for key in purged if key in self.bookmarks]:
                    purged.remove(bookmark_id)
                    sort_out(bookmark_id, self.bookmarks[bookmark_id])

        for bookmark_id in purged:
            try:
                for path in artifacts[bookmark_id]:
                    path.unlink(missing_ok=True)
                if annotations is not None:
                    annotations.delete_for_bookmark(bookmark_id)
                if progress_path.is_file():
                    self.reader_progress_store.reset(bookmark_id)
                if history is not None:
                    history.clear_bookmark(bookmark_id)
                if failures is not None:
                    failures.clear_for_bookmark(targets[bookmark_id])
            except Exception as exc:
                errors.append(
                    f"Bookmark {bookmark_id} was purged but some of its files stayed: {exc}"
                )
        if purged:
            removed = prune_trash_purge_bundles(destination_root)
            if removed:
                log.info(f"Older Trash purge bundles removed: {len(removed)}")
        return TrashPurgeResult(
            requested_ids=requested,
            purged_ids=tuple(sorted(purged)),
            failed_ids=tuple(sorted(set(failed))),
            skipped_ids=tuple(sorted(set(skipped))),
            recovery_bundle=str(bundle),
            errors=tuple(errors),
            skipped_paths=tuple(
                path for bookmark_id in sorted(purged) for path in foreign[bookmark_id]
            ),
        )

    def _trash_sidecar_slices(
        self, root: Path, scratch: Path, bookmark_ids: tuple[int, ...]
    ) -> dict[str, Path]:
        """Write the purged bookmarks' highlights, progress and snapshot history to ``scratch``."""
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
        from bookmark_organizer_pro.services.reader_progress import ReaderProgressStore
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

        slices: dict[str, Path] = {}
        if (root / "reader_annotations.json").is_file():
            live = ReaderAnnotationStore(root / "reader_annotations.json")
            highlights = [
                highlight
                for bookmark_id in bookmark_ids
                for highlight in live.list_for_bookmark(bookmark_id)
            ]
            if highlights:
                ReaderAnnotationStore(scratch / "reader_annotations.json").add_many(highlights)
                slices["reader_annotations.json"] = scratch / "reader_annotations.json"
        if (root / "reader_progress.json").is_file():
            rows = [
                progress.to_dict()
                for bookmark_id in bookmark_ids
                if (progress := self.reader_progress_store.get(bookmark_id)) is not None
            ]
            if rows:
                ReaderProgressStore(scratch / "reader_progress.json").merge(rows)
                slices["reader_progress.json"] = scratch / "reader_progress.json"
        if (root / "snapshot_history.json").is_file():
            history = SnapshotHistoryStore(root / "snapshots")
            versions = [
                version
                for bookmark_id in bookmark_ids
                for version in history.list_versions(bookmark_id)
            ]
            if versions:
                SnapshotHistoryStore(scratch / "snapshots").add_versions(versions)
                slices["snapshot_history.json"] = scratch / "snapshot_history.json"
        return slices

    def empty_trash(self) -> int:
        """Compatibility wrapper around recovery-backed purge-all."""
        return self.purge_trash().purged_count

    # ── Random Bookmark Rediscovery (inspired by Buku) ──────────────────
    def get_random_bookmark(self, exclude_trash: bool = True) -> Optional[Bookmark]:
        """Get a random bookmark for rediscovery.

        Trash is always hidden; archived bookmarks are excluded by default.
        """
        import random
        candidates = [
            bm for bm in self._iter_snapshot()
            if not (exclude_trash and bm.is_archived)
        ]
        return random.choice(candidates) if candidates else None

    # ── Batch Metadata Refresh (inspired by Buku's multi-threaded refresh) ──
    def batch_refresh_metadata(self, bookmark_ids: List[int] = None,
                                max_workers: int = 5,
                                progress_callback: Callable = None) -> int:
        """Re-fetch titles and descriptions for multiple bookmarks.

        If bookmark_ids is None, refreshes all bookmarks.
        Returns count of bookmarks updated.
        """
        self._ensure_storage_writable()
        try:
            max_workers = max(1, min(32, int(max_workers)))
        except (TypeError, ValueError):
            max_workers = 5

        if bookmark_ids is None:
            targets = self._iter_snapshot()
        else:
            normalized_ids = []
            for bid in bookmark_ids:
                try:
                    normalized_ids.append(int(bid))
                except (TypeError, ValueError):
                    continue
            targets = [
                self.bookmarks[bid]
                for bid in normalized_ids
                if bid in self.bookmarks and not self.bookmarks[bid].is_deleted
            ]

        if not targets:
            return 0

        updated = 0
        total = len(targets)

        def refresh_one(bm):
            meta = fetch_page_metadata(bm.url, timeout=8)
            return bm.id, meta

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(refresh_one, bm): bm for bm in targets}
            done = 0
            for future in as_completed(futures):
                done += 1
                try:
                    bm_id, meta = future.result()
                    with self._lock:
                        bm = self.bookmarks.get(bm_id)
                        if bm:
                            changed = False
                            if meta['title'] and (not bm.title or bm.title == bm.url):
                                bm.title = meta['title']
                                changed = True
                            if meta['description'] and not bm.description:
                                bm.description = meta['description']
                                changed = True
                            if meta['favicon_url'] and not bm.favicon_url:
                                bm.favicon_url = meta['favicon_url']
                                changed = True
                            if changed:
                                bm.modified_at = datetime.now().isoformat()
                                updated += 1
                except Exception as exc:
                    bm = futures[future]
                    log.warning(f"Metadata refresh failed for bookmark {bm.id} ({bm.url[:60]}): {exc}")
                if progress_callback:
                    try:
                        progress_callback(done, total)
                    except Exception:
                        pass

        if updated > 0:
            with self._lock:
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
        return updated

    # ── Auto-Clean URLs on Add (inspired by Shaarli) ────────────────────
    def add_bookmark_clean(self, url: str, title: str = "",
                           category: str = "", tags: List[str] = None,
                           **kwargs) -> Optional[Bookmark]:
        """Add a bookmark with automatic URL cleaning and categorization.

        Returns the bookmark, existing or new. Callers that need to know which
        one they got should use :meth:`add_bookmark_result`.
        """
        return self.add_bookmark_result(
            url, title=title, category=category, tags=tags, **kwargs
        ).bookmark

    def add_bookmark_result(self, url: str, title: str = "",
                            category: str = "", tags: List[str] = None,
                            **kwargs) -> "BookmarkAddResult":
        """Add a bookmark, reporting whether a new row was actually created.

        Stores the URL as given apart from known tracking parameters,
        auto-categorizes if no category given, and checks for duplicates on the
        normalized form, which is only ever the matching key. Normalizing the
        stored address lost single-page-app routes and merged different pages.
        """
        url = str(url or "").strip()
        valid_url, error = validate_url(url)
        if not valid_url or not url.startswith(('http://', 'https://')):
            log.warning(f"Rejected invalid bookmark URL '{str(url)[:80]}': {error}")
            return BookmarkAddResult()

        clean = strip_tracking_params(url)
        canonical = normalize_url(url)

        # Auto-categorize before taking the lock (category_manager has its own
        # lock; doing it here keeps the critical section short).
        if not category:
            category = self.category_manager.categorize_url(clean, title)

        for attempts_left in (1, 0):
            try:
                return self._add_new_or_existing(canonical, clean, title, category, tags, kwargs)
            except UnsavedEditError:
                # Another program saved this URL, or something else, in the
                # moment between the check and the save. Look again once.
                if not attempts_left or self._batch_depth:
                    raise
                log.info("The library changed during an add; checking for the URL again")

    def add_bookmark_results(self, rows: Iterable[Dict[str, Any]]) -> List["BookmarkAddResult"]:
        """Add several bookmarks with one save, reporting for each whether it was new.

        Each row holds :meth:`add_bookmark_result` keyword arguments. A failed
        save raises and leaves the library as it was.
        """
        rows = list(rows)
        if not rows:
            return []
        with self.batch():
            return [self.add_bookmark_result(**row) for row in rows]

    def _add_new_or_existing(self, canonical, clean, title, category, tags, kwargs):
        # Another program may have saved since this copy was read, and the
        # duplicate check has to see what it saved.
        if self._batch_depth == 0:
            self._sync_before_write()
        # Hold the lock across the duplicate scan AND the insert so two threads
        # adding the same URL concurrently can't both pass the scan and create a
        # duplicate (the scan and add_bookmark were previously separate critical
        # sections — a TOCTOU window). add_bookmark re-enters the reentrant lock.
        with self._lock:
            existing = self._lookup_by_normalized_url(canonical)
            if existing is not None:
                # Already exists. Return it rather than creating a duplicate,
                # and say so, so a caller cannot report it as a new row.
                return BookmarkAddResult(bookmark=existing, created=False)

            bm = Bookmark(
                id=None, url=clean, title=title or clean,
                category=category, tags=tags or [], **kwargs
            )
            if bm.read_later and bm.read_later_position == 0:
                from bookmark_organizer_pro.services.read_later import ReadLaterQueue
                ReadLaterQueue.enqueue(bm, all_bookmarks=self._iter_snapshot())
            # Insert without add_bookmark's own sync: a reload here would
            # undo the duplicate check just made.
            return BookmarkAddResult(bookmark=self._insert_bookmark(bm), created=True)

    def find_broken_links(self) -> List[Bookmark]:
        """Get bookmarks marked as broken"""
        return [bm for bm in self._iter_snapshot() if not bm.is_valid]

    def find_by_url(self, url: str) -> Optional[Bookmark]:
        """Find a bookmark by its URL"""
        if not url:
            return None

        # Normalize URL for comparison
        normalized = normalize_url(url)
        if not normalized:
            return None

        with self._lock:
            return self._lookup_by_normalized_url(normalized)
    
    def url_exists(self, url: str) -> bool:
        """Check if a URL already exists in bookmarks"""
        return self.find_by_url(url) is not None
    
    def get_domain_stats(self) -> List[Tuple[str, int]]:
        """Get bookmark count per domain"""
        domain_counts: Dict[str, int] = {}
        for bm in self._iter_snapshot():
            domain = bm.domain
            if domain:
                domain_counts[domain] = domain_counts.get(domain, 0) + 1
        return sorted(domain_counts.items(), key=lambda x: -x[1])
    
    def preview_tracking_cleanup(self) -> List[Tuple[int, str, str]]:
        """Every live bookmark whose address would change, as (id, current, cleaned)."""
        changes = []
        for bm in self._iter_snapshot():
            cleaned = strip_tracking_params(bm.url)
            if cleaned != bm.url:
                changes.append((bm.id, bm.url, cleaned))
        return changes

    def clean_tracking_params(
        self, changes: Optional[Iterable[Tuple[int, str, str]]] = None
    ) -> int:
        """Remove tracking parameters, from only the previewed rows when given.

        ``changes`` comes from :meth:`preview_tracking_cleanup`. A row whose
        address changed after the preview is left alone, so nothing is written
        that the user didn't see.
        """
        self._ensure_storage_writable()
        with self._lock:
            if changes is None:
                planned = {
                    bm.id: (bm.url, strip_tracking_params(bm.url))
                    for bm in self.bookmarks.values()
                }
            else:
                planned = {bookmark_id: (old, new) for bookmark_id, old, new in changes}
            cleaned = 0
            for bookmark_id, (old_url, clean_url) in planned.items():
                bm = self.bookmarks.get(bookmark_id)
                if bm is None or bm.is_deleted or bm.url != old_url or clean_url == old_url:
                    continue
                bm.url = clean_url
                bm.modified_at = datetime.now().isoformat()
                # Reindex, or a cleaned bookmark whose matching key moved
                # becomes invisible to the duplicate check.
                self._index_bookmark(bm)
                cleaned += 1
            if cleaned > 0:
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
        return cleaned
    
    def merge_tags(self, source_tag: str, target_tag: str) -> int:
        """Merge one tag into another across all bookmarks"""
        self._ensure_storage_writable()
        source_tag = str(source_tag or "").strip()
        target_tag = str(target_tag or "").strip()
        if not source_tag or not target_tag:
            return 0
        source_key = source_tag.lower()
        target_key = target_tag.lower()
        if source_key == target_key:
            return 0

        with self._lock:
            count = 0
            for bm in self.bookmarks.values():
                if bm.is_deleted:
                    continue
                existing_tags = list(bm.tags)
                if any(str(tag).lower() == source_key for tag in existing_tags):
                    bm.tags = [tag for tag in existing_tags if str(tag).lower() != source_key]
                    if not any(str(tag).lower() == target_key for tag in bm.tags):
                        bm.tags.append(target_tag)
                    bm.modified_at = datetime.now().isoformat()
                    count += 1
            if count > 0:
                snapshot = list(self.bookmarks.values())
                self._save_snapshot(snapshot)
        return count
    
    def _category_folders(self) -> Dict[str, Tuple[str, ...]]:
        """Each category's place in the tree, outermost folder first.

        Keyed by name, and by "Parent / Name" as well, which is how automatic
        filing used to store a nested category.
        """
        categories = dict(self.category_manager.categories)
        folders: Dict[str, Tuple[str, ...]] = {}
        for name, category in categories.items():
            path = [name]
            parent = category.parent
            while parent in categories and parent not in path:
                path.insert(0, parent)
                parent = categories[parent].parent
            folders[name] = tuple(path)
        for name, category in categories.items():
            folders.setdefault(category.full_path, folders[name])
        return folders

    @staticmethod
    def _folder_path(bookmark: Bookmark, folders: Dict[str, Tuple[str, ...]]) -> Tuple[str, ...]:
        """The folders one bookmark is exported under."""
        name = str(bookmark.category or "").strip() or "Uncategorized / Needs Review"
        if name in folders:
            return folders[name]
        parent = str(bookmark.parent_category or "").strip()
        if parent and parent != name:
            return (*folders.get(parent, (parent,)), name)
        return (name,)

    def export_html(
        self,
        filepath: str,
        category: str = None,
        *,
        bookmarks: Optional[Iterable[Bookmark]] = None,
        include_tags: bool = True,
        include_notes: bool = True,
        include_metadata: bool = True,
        skip_unsafe_links: bool = False,
    ) -> int:
        """Export bookmarks as a Netscape file with the category tree as folders.

        With ``skip_unsafe_links`` the file leaves out javascript: and data:
        links, which run or render in whatever browser opens it.
        Returns how many links were left out.
        """
        from bookmark_organizer_pro.importers import NATIVE_EXPORT_MARKER, netscape_timestamp

        if bookmarks is None:
            bookmarks = (
                self.get_bookmarks_by_category(category) if category else self._iter_snapshot()
            )
        folders = self._category_folders()
        tree: Dict[str, Any] = {"folders": {}, "bookmarks": []}
        left_out = 0
        for bm in bookmarks:
            if skip_unsafe_links and _is_script_or_data_url(bm.url):
                left_out += 1
                continue
            node = tree
            for name in self._folder_path(bm, folders):
                node = node["folders"].setdefault(name, {"folders": {}, "bookmarks": []})
            node["bookmarks"].append(bm)

        escape = self._escape_html
        lines = [
            '<!DOCTYPE NETSCAPE-Bookmark-file-1>',
            f'{NATIVE_EXPORT_MARKER} v{APP_VERSION} -->',
            '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
            '<TITLE>Bookmarks</TITLE>',
            '<H1>Bookmarks</H1>',
            '<DL><p>',
        ]

        def folder_order(name: str) -> tuple:
            known = self.category_manager.get_category(name)
            return ("Uncategorized" in name, known.sort_order if known else 0, name.lower())

        def write_contents(node: Dict[str, Any], depth: int) -> None:
            pad = "    " * depth
            for name in sorted(node["folders"], key=folder_order):
                lines.append(f'{pad}<DT><H3>{escape(name)}</H3>')
                lines.append(f'{pad}<DL><p>')
                write_contents(node["folders"][name], depth + 1)
                lines.append(f'{pad}</DL><p>')
            for bm in node["bookmarks"]:
                attrs = {"HREF": bm.url}
                if include_metadata:
                    attrs["ADD_DATE"] = (
                        netscape_timestamp(bm.add_date)
                        or bm.add_date
                        or netscape_timestamp(bm.created_at)
                    )
                    attrs["LAST_MODIFIED"] = netscape_timestamp(bm.modified_at)
                attrs["ICON"] = bm.icon
                if include_tags:
                    attrs["TAGS"] = ",".join(map(str, bm.tags))
                written = " ".join(
                    f'{key}="{escape(value)}"' for key, value in attrs.items() if value
                )
                lines.append(f'{pad}<DT><A {written}>{escape(bm.title)}</A>')
                if include_notes and bm.notes:
                    note = str(bm.notes).replace("\r\n", "\n").replace("\r", "\n")
                    lines.append(f'{pad}<DD>{escape(note)}')

        write_contents(tree, 1)
        lines.append('</DL><p>')
        self._replace_export(filepath, "\n".join(lines) + "\n")
        return left_out

    def library_extras(self, bookmarks: Optional[Iterable[Bookmark]] = None) -> Dict[str, Any]:
        """What a native JSON export carries besides its bookmark rows.

        With ``bookmarks`` given, categories, highlights and reading positions
        cover only those, plus the parent categories they sit under.
        """
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        categories = self.category_manager.categories
        wanted = set(categories)
        if bookmarks is None:
            bookmarks = self._iter_snapshot()
        else:
            bookmarks = list(bookmarks)
            folders = self._category_folders()
            wanted = {name for bm in bookmarks for name in self._folder_path(bm, folders)}
        ids = {bm.id for bm in bookmarks}
        annotations = self.filepath.parent / "reader_annotations.json"
        highlights = ReaderAnnotationStore(annotations).list_all() if annotations.is_file() else []
        return {
            "categories": {
                name: category.to_dict()
                for name, category in categories.items()
                if name in wanted
            },
            "tags": [tag.to_dict() for tag in self.tag_manager.tags.values()],
            "highlights": [item.to_dict() for item in highlights if item.bookmark_id in ids],
            "reading_progress": [
                item.to_dict()
                for item in self.reader_progress_store.list_all()
                if item.bookmark_id in ids
            ],
        }

    def export_json(self, filepath: str):
        """Export the library to JSON, in the shape ``import_json_file`` restores."""
        data = {
            "version": 4,
            "exported_at": datetime.now().isoformat(),
            "app_version": APP_VERSION,
            **self.library_extras(),
            "bookmarks": [bm.to_dict() for bm in self._iter_snapshot()]
        }
        self._replace_export(filepath, json.dumps(data, indent=2, ensure_ascii=False))

    @classmethod
    def _replace_export(cls, filepath: str, text: str) -> None:
        """Write an export so a failure partway leaves any earlier file alone."""
        with cls._export_file(filepath) as f:
            f.write(text)

    @staticmethod
    @contextlib.contextmanager
    def _export_file(filepath, *, newline: Optional[str] = None):
        """Open a temporary file beside ``filepath`` that replaces it only on success."""
        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=filepath.parent, suffix='.tmp', text=True)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline=newline) as f:
                yield f
            replace_with_retry(temp_path, filepath)
        except BaseException:
            if os.path.exists(temp_path):
                os.remove(temp_path)
            raise

    def export_csv(self, filepath: str):
        """Export bookmarks to CSV format"""
        with self._export_file(filepath, newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['Title', 'URL', 'Category', 'Tags', 'Notes',
                           'Created', 'Visits', 'Is Pinned'])
            for bm in self._iter_snapshot():
                writer.writerow([
                    _csv_safe_cell(bm.title),
                    _csv_safe_cell(bm.url),
                    _csv_safe_cell(bm.category),
                    _csv_safe_cell(','.join(bm.tags)),
                    _csv_safe_cell(bm.notes),
                    bm.created_at,
                    bm.visit_count,
                    bm.is_pinned
                ])
    
    def export_markdown(self, filepath: str):
        """Export bookmarks to Markdown format"""
        live = self._iter_snapshot()
        by_category: Dict[str, List[Bookmark]] = {}
        for bm in live:
            by_category.setdefault(bm.category, []).append(bm)

        with self._export_file(filepath) as f:
            f.write('# Bookmarks\n\n')
            f.write(f'Exported: {datetime.now().strftime("%Y-%m-%d %H:%M")}\n\n')
            f.write(f'Total: {len(live)} bookmarks\n\n---\n\n')
            
            for cat in sorted(by_category.keys()):
                bookmarks = by_category[cat]
                f.write(f'## {self._markdown_text(cat)}\n\n')
                for bm in bookmarks:
                    tags_str = (
                        ' '.join(f'`{self._markdown_text(t)}`' for t in bm.tags)
                        if bm.tags else ''
                    )
                    f.write(
                        f'- [{self._markdown_text(bm.title)}]'
                        f'({self._markdown_url(bm.url)})'
                    )
                    if tags_str:
                        f.write(f' {tags_str}')
                    f.write('\n')
                    if bm.notes:
                        notes = self._markdown_text(bm.notes).replace('\n', '\n  > ')
                        f.write(f'  > {notes}\n')
                    fields = structured_metadata_fields(bm)
                    if fields:
                        template = structured_metadata_payload(bm).get("template", "")
                        label = f"Structured metadata ({template})" if template else "Structured metadata"
                        f.write(f'  - {self._markdown_text(label)}:\n')
                        for key, value in sorted(fields.items()):
                            f.write(
                                f'    - {self._markdown_text(key)}: '
                                f'{self._markdown_text(format_structured_value(value))}\n'
                            )
                f.write('\n')
    
    def export_txt(self, filepath: str, include_titles: bool = True):
        """Export bookmarks to text format"""
        by_category: Dict[str, List[Bookmark]] = {}
        for bm in self._iter_snapshot():
            by_category.setdefault(bm.category, []).append(bm)

        with self._export_file(filepath) as f:
            for cat in sorted(by_category.keys()):
                f.write(f"=== {cat} ===\n\n")
                for bm in by_category[cat]:
                    if include_titles:
                        f.write(f"{bm.title}\n{bm.url}\n\n")
                    else:
                        f.write(f"{bm.url}\n")
                f.write("\n")
    
    def export_urls_only(self, filepath: str):
        """Export just URLs"""
        with self._export_file(filepath) as f:
            for bm in self._iter_snapshot():
                f.write(bm.url + '\n')
    
    def _escape_html(self, text: str) -> str:
        """Escape HTML special characters"""
        text = str(text or "")
        return (text.replace("&", "&amp;")
                   .replace("<", "&lt;")
                   .replace(">", "&gt;")
                   .replace('"', "&quot;"))

    def _markdown_text(self, text) -> str:
        """Escape Markdown syntax that can break exports."""
        text = str(text or "")
        return (
            text.replace("\\", "\\\\")
                .replace("[", "\\[")
                .replace("]", "\\]")
                .replace("`", "\\`")
                .replace("*", "\\*")
                .replace("_", "\\_")
                .replace("#", "\\#")
                .replace("|", "\\|")
        )

    def _markdown_url(self, url) -> str:
        """Escape URL delimiters for inline Markdown links."""
        return str(url or "").replace("\\", "%5C").replace("(", "\\(").replace(")", "\\)")
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get comprehensive statistics from one consistent snapshot."""
        snapshot = self._iter_snapshot()
        total = len(snapshot)
        category_counts = {cat: 0 for cat in self.category_manager.categories}
        tag_counts: Dict[str, int] = {}
        domain_counts: Dict[str, int] = {}
        duplicate_candidates: Dict[str, List[Bookmark]] = {}
        age_dist = {"<7 days": 0, "7-30 days": 0, "1-6 months": 0, ">6 months": 0}
        pinned = archived = stale = broken = with_notes = with_tags = 0

        for bm in snapshot:
            category_counts[bm.category] = category_counts.get(bm.category, 0) + 1
            for tag in bm.tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1

            domain = bm.domain
            if domain:
                domain_counts[domain] = domain_counts.get(domain, 0) + 1
            duplicate_candidates.setdefault(normalize_url(bm.url), []).append(bm)

            age = bm.age_days
            if age < 7:
                age_dist["<7 days"] += 1
            elif age < 30:
                age_dist["7-30 days"] += 1
            elif age < 180:
                age_dist["1-6 months"] += 1
            else:
                age_dist[">6 months"] += 1

            pinned += bool(bm.is_pinned)
            archived += bool(bm.is_archived)
            stale += age > 90 or bm.is_stale
            broken += not bm.is_valid
            with_notes += bool(bm.notes)
            with_tags += bool(bm.tags)

        duplicates = [bms for bms in duplicate_candidates.values() if len(bms) > 1]
        domain_stats = sorted(domain_counts.items(), key=lambda item: -item[1])[:10]
        
        return {
            "total_bookmarks": total,
            "total_categories": len(self.category_manager.categories),
            "total_tags": len(tag_counts),
            "category_counts": category_counts,
            "tag_counts": dict(sorted(tag_counts.items(), key=lambda x: -x[1])[:20]),
            "top_domains": domain_stats,
            "duplicate_groups": len(duplicates),
            "duplicate_bookmarks": sum(len(bms) - 1 for bms in duplicates),
            "uncategorized": category_counts.get("Uncategorized / Needs Review", 0),
            "pinned": pinned,
            "archived": archived,
            "stale": stale,
            "broken": broken,
            "age_distribution": age_dist,
            "with_notes": with_notes,
            "with_tags": with_tags,
        }
