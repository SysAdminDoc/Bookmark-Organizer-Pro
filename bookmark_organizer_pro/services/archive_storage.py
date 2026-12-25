"""Measure what saved page copies use on disk, and free it with a way back.

Nothing here starts by itself. Removing copies, or replacing them with ones that
leave out embedded media, first writes a package holding the exact files and
checks every one of them. If that fails, nothing is touched.
`restore_archive_package` puts the files of a package back.
"""

from __future__ import annotations

import copy
import json
import math
import os
import statistics
import tempfile
import zipfile
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentError,
    file_signature,
)
from bookmark_organizer_pro.services.job_ledger import JobLedger
from bookmark_organizer_pro.services.private_files import replace_with_retry
from bookmark_organizer_pro.services.recovery_bundle import (
    _hash_file,
    _hash_member,
    _safe_relative,
)
from bookmark_organizer_pro.services.snapshot import (
    SnapshotArchiver,
    SnapshotFailureStore,
    ensure_snapshot_manifest,
    snapshot_manifest_path,
    strip_embedded_media,
)
from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore, SnapshotVersion

PACKAGE_FORMAT = "bookmark-organizer-archive-package"
PACKAGE_VERSION = 1
PACKAGE_MANIFEST = "archive-package.json"
# What a bookmark record says about its saved copy when it has none.
NO_SNAPSHOT = {
    "snapshot_path": "", "snapshot_size": 0, "snapshot_at": "",
    "snapshot_mime_type": "", "snapshot_sha256": "", "snapshot_backend": "",
}


class ArchiveStorageError(RuntimeError):
    """A cleanup that stopped before it changed anything."""


@dataclass(frozen=True)
class ArchiveCapture:
    """One bookmark's saved copy, checked against its manifest."""

    bookmark_id: int
    title: str
    size_bytes: int
    family: str
    backend: str
    captured_at: str
    version_count: int
    version_bytes: int

    @property
    def total_bytes(self) -> int:
        """The copy that opens now plus every version kept beside it."""
        return self.size_bytes + self.version_bytes


@dataclass(frozen=True)
class ArchiveReport:
    """Every checked copy, largest first, and what else fills the folder."""

    captures: tuple[ArchiveCapture, ...] = ()
    unverified: int = 0
    other_bytes: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(item.total_bytes for item in self.captures)

    @property
    def median_bytes(self) -> int:
        sizes = [item.total_bytes for item in self.captures]
        return round(statistics.median(sizes)) if sizes else 0

    @property
    def p95_bytes(self) -> int:
        """The size 95% of the copies stay within."""
        sizes = sorted(item.total_bytes for item in self.captures)
        return sizes[math.ceil(0.95 * len(sizes)) - 1] if sizes else 0

    def grouped(self, field: str) -> list[tuple[str, int, int]]:
        """(value, copies, bytes) for each family or backend, largest first."""
        groups: dict[str, list[int]] = defaultdict(list)
        for item in self.captures:
            groups[getattr(item, field)].append(item.total_bytes)
        return sorted(
            ((value, len(sizes), sum(sizes)) for value, sizes in groups.items()),
            key=lambda group: (-group[2], group[0]),
        )


@dataclass(frozen=True)
class CleanupPreview:
    """What one cleanup would change, before it runs."""

    bookmark_ids: tuple[int, ...] = ()
    freed_bytes: int = 0
    package_bytes: int = 0


@dataclass(frozen=True)
class CleanupResult:
    """What one cleanup or restore did."""

    bookmark_ids: tuple[int, ...] = ()
    freed_bytes: int = 0
    package: str = ""
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Owned:
    """A bookmark with a saved copy and the files that belong to it."""

    bookmark: Bookmark
    files: tuple[Path, ...]  # Everything the package keeps.
    snapshots: tuple[Path, ...]  # The part a cleanup may delete.


def _root(manager) -> Path:
    return Path(manager.filepath).parent.resolve()


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _family(mime_type: str) -> str:
    if mime_type == "application/pdf":
        return "pdf"
    return "image" if mime_type.startswith("image/") else "page"


def measure_archive(manager) -> ArchiveReport:
    """Check every live bookmark's saved copy and add up what they use."""
    snapshots = _root(manager) / "snapshots"
    versions: dict[int | None, list[int]] = defaultdict(list)
    for version in SnapshotHistoryStore(snapshots).list_all_versions():
        versions[version.bookmark_id].append(_size(Path(version.path)))
    captures: list[ArchiveCapture] = []
    unverified = counted = 0
    for bookmark in manager.get_all_bookmarks():
        if not bookmark.snapshot_path:
            continue
        try:
            # On a copy, because this fills in the record of an older capture
            # that was made before there were manifests.
            manifest = ensure_snapshot_manifest(copy.copy(bookmark))
        except (OSError, ValueError) as exc:
            log.warning("Saved copy of bookmark %s could not be checked: %s", bookmark.id, exc)
            unverified += 1
            continue
        kept = versions.get(bookmark.id, [])
        capture = ArchiveCapture(
            bookmark_id=int(bookmark.id), title=bookmark.title or bookmark.url,
            size_bytes=manifest.size_bytes, family=_family(manifest.mime_type),
            backend=manifest.backend, captured_at=manifest.captured_at,
            version_count=len(kept), version_bytes=sum(kept),
        )
        captures.append(capture)
        counted += capture.total_bytes + _size(snapshot_manifest_path(bookmark.snapshot_path))
    on_disk = sum(_size(path) for path in snapshots.rglob("*") if path.is_file())
    captures.sort(key=lambda item: (-item.total_bytes, item.bookmark_id))
    return ArchiveReport(tuple(captures), unverified, max(0, on_disk - counted))


def _owned(manager, bookmark_ids: Iterable[int]) -> list[_Owned]:
    """The chosen bookmarks that have a saved copy of their own, with its files."""
    wanted = dict.fromkeys(int(value) for value in bookmark_ids)
    snapshots = _root(manager) / "snapshots"
    # Trash counts too. A restored bookmark must still find its copy.
    shared = {
        Path(item.snapshot_path).resolve()
        for item in manager.get_all_bookmarks(include_deleted=True)
        if item.snapshot_path and item.id not in wanted
    }
    found = []
    for bookmark_id in wanted:
        bookmark = manager.get_bookmark(bookmark_id)
        if bookmark is None or not bookmark.snapshot_path:
            continue
        if Path(bookmark.snapshot_path).resolve() in shared:
            log.info("Saved copy of bookmark %s is used by another one, so it stays", bookmark_id)
            continue
        try:
            files = manager.owned_artifact_paths(bookmark)
        except ValueError as exc:
            # A file outside the library folder couldn't be put back later.
            log.warning("Saved copy of bookmark %s can't be packed: %s", bookmark_id, exc)
            continue
        found.append(_Owned(
            copy.deepcopy(bookmark), files,
            tuple(path for path in files if path.is_relative_to(snapshots)),
        ))
    return found


def _bytes_without_media(item: _Owned) -> int | None:
    """What a copy with no embedded media would use, or None when it has none."""
    artifact = Path(item.bookmark.snapshot_path)
    if artifact.suffix.lower() != ".html":
        return None
    payload = artifact.read_bytes()
    lean = len(strip_embedded_media(payload))
    if lean == len(payload):
        return None
    # The capture is kept twice: the copy that opens, and its first version.
    return 2 * lean + _size(snapshot_manifest_path(artifact))


def preview_cleanup(manager, bookmark_ids: Iterable[int]) -> tuple[CleanupPreview, CleanupPreview]:
    """What removing these copies, or recapturing them without media, would free."""
    owned = _owned(manager, bookmark_ids)
    sizes = {item.bookmark.id: sum(map(_size, item.snapshots)) for item in owned}
    packed = {item.bookmark.id: sum(map(_size, item.files)) for item in owned}
    recapture = {}
    for item in owned:
        after = _bytes_without_media(item)
        if after is not None and after < sizes[item.bookmark.id]:
            recapture[item.bookmark.id] = sizes[item.bookmark.id] - after
    return (
        CleanupPreview(tuple(sizes), sum(sizes.values()), sum(packed.values())),
        CleanupPreview(
            tuple(recapture), sum(recapture.values()), sum(packed[key] for key in recapture),
        ),
    )


# ---- the recovery package --------------------------------------------------
def _write_package(
    manager, owned: list[_Owned], directory: Path,
) -> tuple[Path, dict[Path, tuple[int, int] | None]]:
    """Write and check a package of these files. Also returns their signatures."""
    if not owned:
        raise ArchiveStorageError("None of the chosen bookmarks has a saved copy of its own.")
    root = _root(manager)
    history = SnapshotHistoryStore(root / "snapshots")
    versions = defaultdict(list)
    for version in history.list_all_versions():
        versions[version.bookmark_id].append(version)
    if history.storage_status.recovery_required:
        raise ArchiveStorageError(
            f"The list of kept versions can't be read: {history.storage_status.error}"
        )
    signatures = {path: file_signature(path) for item in owned for path in item.files}

    def relative(path: str | Path) -> str:
        return Path(path).resolve().relative_to(root).as_posix() if path else ""

    directory = Path(directory).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    handle, name = tempfile.mkstemp(prefix=".archive_cleanup_", suffix=".tmp", dir=directory)
    os.close(handle)
    temporary = Path(name)
    entries: list[dict[str, Any]] = []
    stored: set[str] = set()
    try:
        with zipfile.ZipFile(
            temporary, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False,
        ) as package:
            for item in owned:
                files = []
                for path in item.files:
                    digest = _hash_file(path)
                    files.append({
                        "path": relative(path), "sha256": digest, "size": path.stat().st_size,
                    })
                    # The newest version is the same file as the copy that opens.
                    if digest not in stored:
                        package.write(path, f"files/{digest}")
                        stored.add(digest)
                bookmark = item.bookmark
                entries.append({
                    "id": bookmark.id, "url": bookmark.url, "title": bookmark.title,
                    "snapshot_path": relative(bookmark.snapshot_path),
                    "extracted_text_path": relative(bookmark.extracted_text_path),
                    "youtube_transcript_path": relative(bookmark.youtube_transcript_path),
                    "files": files,
                    "versions": [
                        {**asdict(version), "path": relative(version.path)}
                        for version in versions[bookmark.id]
                    ],
                })
            package.writestr(PACKAGE_MANIFEST, json.dumps({
                "format": PACKAGE_FORMAT, "format_version": PACKAGE_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(), "bookmarks": entries,
            }, indent=2, ensure_ascii=False))
        if _read_package(temporary) != entries:
            raise ArchiveStorageError("The recovery package doesn't hold what was put in it.")
        if any(file_signature(path) != before for path, before in signatures.items()):
            raise ArchiveStorageError("A saved copy changed while it was being packed.")
        destination = directory / f"archive_cleanup_{stamp}.zip"
        replace_with_retry(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination, signatures


def _read_package(path: str | Path) -> list[dict[str, Any]]:
    """The bookmarks in a package, once every file in it matches its checksum."""
    try:
        with zipfile.ZipFile(path) as package:
            document = json.loads(package.read(PACKAGE_MANIFEST))
            if (
                document["format"] != PACKAGE_FORMAT
                or document["format_version"] != PACKAGE_VERSION
            ):
                raise ArchiveStorageError("This version of the app can't read that package.")
            checked = set()
            for entry in document["bookmarks"]:
                for item in entry["files"]:
                    if _safe_relative(item["path"]) is None:
                        raise ArchiveStorageError(f"Unsafe path in the package: {item['path']}")
                    digest = item["sha256"]
                    if digest in checked:
                        continue
                    member = package.getinfo(f"files/{digest}")
                    if member.file_size != item["size"] or (
                        _hash_member(package, member.filename) != digest
                    ):
                        raise ArchiveStorageError(f"Damaged file in the package: {item['path']}")
                    checked.add(digest)
            return document["bookmarks"]
    except (AttributeError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as exc:
        raise ArchiveStorageError(f"The recovery package can't be read: {exc}") from exc


# ---- cleanups --------------------------------------------------------------
def remove_saved_copies(manager, bookmark_ids: Iterable[int], package_dir: Path) -> CleanupResult:
    """Pack the chosen saved copies, then delete them and their versions.

    The bookmarks stay, and so do their extracted text and transcripts, which
    search and Reader View use.
    """
    owned = _owned(manager, bookmark_ids)
    package, signatures = _write_package(manager, owned, package_dir)
    history = SnapshotHistoryStore(_root(manager) / "snapshots")
    # Records first. If they can't be saved, every file is still where it was.
    with manager.batch():
        for item in owned:
            manager.update_bookmark(item.bookmark.id, **NO_SNAPSHOT)
    freed = 0
    errors = []
    for item in owned:
        try:
            history.clear_bookmark(item.bookmark.id)
        except (OSError, AtomicDocumentError) as exc:
            errors.append(f"{item.bookmark.title or item.bookmark.url}: {exc}")
            continue
        for path in item.snapshots:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                errors.append(f"{path.name}: {exc}")
            else:
                freed += (signatures[path] or (0, 0))[1]
    return CleanupResult(
        tuple(item.bookmark.id for item in owned), freed, str(package), tuple(errors),
    )


def recapture_without_media(
    manager,
    bookmark_ids: Iterable[int],
    package_dir: Path,
    *,
    keep_going: Callable[[int], bool] = lambda _done: True,
) -> CleanupResult:
    """Pack the chosen copies, then fetch each page again without its media.

    A page that can't be fetched keeps the copy it has. `keep_going` is asked
    before every page with the number finished so far.
    """
    root = _root(manager)
    owned = _owned(manager, bookmark_ids)
    package, signatures = _write_package(manager, owned, package_dir)
    history = SnapshotHistoryStore(root / "snapshots")
    archiver = SnapshotArchiver(
        root / "snapshots", SnapshotFailureStore(root / "snapshot_failures.json"),
        job_ledger=JobLedger(root / "job_ledger.json"), history_store=history,
        include_media=False,
    )
    done: list[int] = []
    errors = []
    freed = 0
    for index, item in enumerate(owned):
        if not keep_going(index):
            break
        bookmark = item.bookmark
        try:
            succeeded, detail = archiver.snapshot(bookmark)
            if not succeeded:
                raise ValueError(detail)
            done.append(bookmark.id)  # Its files changed, so the package is needed.
            manager.update_bookmark(
                bookmark.id, **{name: getattr(bookmark, name) for name in NO_SNAPSHOT},
            )
            for version in history.list_versions(bookmark.id):
                if version.captured_at != bookmark.snapshot_at:
                    history.remove_version(version.version_id)
            freed += sum((signatures[path] or (0, 0))[1] for path in item.snapshots) - sum(
                _size(path) for path in manager.owned_artifact_paths(bookmark)
                if path.is_relative_to(root / "snapshots")
            )
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{bookmark.title or bookmark.url}: {exc}")
    if not done:
        package.unlink(missing_ok=True)
        return CleanupResult(errors=tuple(errors))
    # A page can have grown by more than its media weighed.
    return CleanupResult(tuple(done), max(0, freed), str(package), tuple(errors))


def restore_archive_package(manager, package_path: str | Path) -> CleanupResult:
    """Put the saved copies in a package back where they were.

    A capture made since then stays in the list of kept versions.
    """
    root = _root(manager)
    entries = _read_package(package_path)
    history = SnapshotHistoryStore(root / "snapshots")
    done: list[int] = []
    errors = []
    with zipfile.ZipFile(package_path) as package:
        for entry in entries:
            bookmark = manager.get_bookmark(entry["id"])
            if bookmark is None or bookmark.url != entry["url"]:
                errors.append(f"{entry['title']}: not in the library any more")
                continue
            try:
                changes = _restore_entry(package, entry, copy.deepcopy(bookmark), root, history)
                manager.update_bookmark(bookmark.id, **changes)
            except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                errors.append(f"{entry['title']}: {exc}")
            else:
                done.append(bookmark.id)
    return CleanupResult(tuple(done), 0, str(package_path), tuple(errors))


def _restore_entry(package, entry, bookmark, root: Path, history) -> dict[str, Any]:
    """Write one bookmark's files and return what its record should say."""
    placed: dict[str, str] = {}
    for item in entry["files"]:
        target = (root / item["path"]).resolve()
        if not any(
            target.is_relative_to(root / name)
            for name in ("snapshots", "extracted", "transcripts", "screenshots")
        ):
            raise ValueError(f"unsafe path in the package: {item['path']}")
        placed[item["path"]] = str(target)
        # Text made since then is newer, so only a missing file comes back.
        if target.is_relative_to(root / "snapshots") or not target.exists():
            _copy_member(package, item["sha256"], target)
    replaced = Path(bookmark.snapshot_path).resolve() if bookmark.snapshot_path else None
    bookmark.snapshot_path = placed[entry["snapshot_path"]]
    ensure_snapshot_manifest(bookmark)
    history.add_versions(
        SnapshotVersion.from_dict(
            {**version, "bookmark_id": bookmark.id, "path": placed[version["path"]]}
        )
        for version in entry["versions"] if version["path"] in placed
    )
    if (
        replaced is not None and replaced != Path(bookmark.snapshot_path)
        and replaced.parent == root / "snapshots"
    ):
        replaced.unlink(missing_ok=True)
    changes = {name: getattr(bookmark, name) for name in NO_SNAPSHOT}
    for name in ("extracted_text_path", "youtube_transcript_path"):
        if not getattr(bookmark, name) and entry[name] in placed:
            changes[name] = placed[entry[name]]
    return changes


def _copy_member(package, digest: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as out, package.open(f"files/{digest}") as source:
            while chunk := source.read(1024 * 1024):
                out.write(chunk)
        replace_with_retry(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


__all__ = [
    "ArchiveCapture",
    "ArchiveReport",
    "ArchiveStorageError",
    "CleanupPreview",
    "CleanupResult",
    "measure_archive",
    "preview_cleanup",
    "recapture_without_media",
    "remove_saved_copies",
    "restore_archive_package",
]
