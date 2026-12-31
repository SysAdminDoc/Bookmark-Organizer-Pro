"""Checksummed, portable full-library backup and restore bundles."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from bookmark_organizer_pro import constants as app_constants
from bookmark_organizer_pro.core.revisions import advance_revision, read_revision
from bookmark_organizer_pro.services.private_files import replace_with_retry
from bookmark_organizer_pro.services.settings_store import active_storage_backend


BUNDLE_FORMAT = "bookmark-organizer-recovery"
BUNDLE_VERSION = 2
SUPPORTED_BUNDLE_VERSIONS = {1, BUNDLE_VERSION}
MANIFEST_NAME = "recovery-manifest.json"
INDEX_NAME = "library-index.json"
PAYLOAD_PREFIX = "library"
# What each restore saves first, as an ordinary bundle, so it can be put back.
CHECKPOINT_DIR = "backups/recovery_bundles"
CHECKPOINT_PATTERN = "pre_restore_*.zip"
CHECKPOINT_KEEP = 5
MAX_MEMBERS = 100_000
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024 * 1024
# A bundle written by a Trash purge holds only the purged bookmarks, so it can
# be restored into an empty folder but never over a live library.
TRASH_PURGE_SCOPE = "trash_purge"
TRASH_PURGE_PATTERN = "trash_purge_*.zip"
TRASH_PURGE_KEEP = 5

# Every file and folder the app keeps in its data folder, and whether a
# full-library bundle carries it. An empty reason means it goes in the bundle.
# tests/test_recovery_bundle.py fails when the code writes a data file that
# isn't listed here, so a new one has to be placed on one side or the other.
DATA_FILES: dict[str, str] = {
    "master_bookmarks.json": "",
    "master_bookmarks.sqlite": "",
    "categories.json": "",
    "category_delete_recovery.json": "",
    "tags.json": "",
    "settings.json": "",
    "patterns.json": "",
    "reader_annotations.json": "",
    "reader_progress.json": "",
    "flows.json": "",
    "feeds.json": "",
    "smart_collections.json": "",
    "saved_searches.json": "",
    "organization_rules.json": "",
    # Rules from before organization_rules.json, read once to carry them over.
    "smart_tag_rules.json": "",
    "extraction_repairs.json": "",
    "extraction_templates.json": "",
    "snapshot_schedule.json": "",
    "dead_links.json": "",
    "snapshot_failures.json": "",
    "snapshot_history.json": "",
    "import_sessions.json": "",
    "job_ledger.json": "",
    "update_config.json": "",
    # Written by older versions. Nothing writes them now, but a library that
    # still has them keeps them.
    "collections.json": "",
    "settings_profiles.json": "",
    "category_colors.json": "",
    "ai_config.json": "holds AI provider keys",
    "api_token.txt": "the local API's secret token",
    "mcp_tokens.json": "MCP client tokens",
    "approved_extension_origins.json": "browser pairing belongs to this PC, so pair again after a restore",
    "failed_favicons.json": "a cache of favicon misses, which are retried anyway",
    "bookmark_organizer.ico": "the window icon, written again at start",
    "bookmark_organizer.png": "the window icon, written again at start",
    ".write_test": "a probe that checks the folder is writable",
}
DATA_DIRS: dict[str, str] = {
    "snapshots": "",
    "extracted": "",
    "transcripts": "",
    "screenshots": "",
    "ai_snapshots": "",
    "themes": "",
    "embeddings": "search indexes, rebuilt after a restore",
    "favicons": "a cache of site icons",
    "favicon_wrappers": "a cache of site icons",
    "cache": "a cache",
    "updates": "downloaded update files",
    "backups": "rolling backups and restore checkpoints",
    "exports": "files the user exported on purpose",
    "logs": "logs",
}
LIBRARY_FILES = tuple(name for name, reason in DATA_FILES.items() if not reason)
LIBRARY_DIRS = tuple(name for name, reason in DATA_DIRS.items() if not reason)
# What a bundle covered before it listed its own files. Restoring one of those
# leaves everything outside this list alone, so rules or themes saved since are
# not removed for being absent from a bundle that never knew about them.
LEGACY_MANAGED_ROOTS = (
    "master_bookmarks.json", "master_bookmarks.sqlite", "categories.json", "tags.json",
    "settings.json", "patterns.json", "reader_annotations.json", "flows.json", "feeds.json",
    "smart_collections.json", "saved_searches.json", "collections.json", "smart_tag_rules.json",
    "settings_profiles.json", "category_colors.json", "snapshot_schedule.json",
    "extraction_templates.json", "dead_links.json", "snapshot_failures.json",
    "snapshot_history.json", "import_sessions.json", "reader_progress.json",
    "snapshots", "extracted", "transcripts", "screenshots", "ai_snapshots",
)


@dataclass(frozen=True)
class BundleReport:
    """Result of validation or restore preflight."""

    valid: bool
    bundle_version: int | None = None
    file_count: int = 0
    total_bytes: int = 0
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    contents: tuple[str, ...] = ()
    rebuild: dict[str, Any] = field(default_factory=dict)
    storage_backend: str = ""
    actions: tuple["RestoreAction", ...] = ()
    managed_roots: tuple[str, ...] = ()
    scope: str = ""
    # Filled in by a restore preview: bookmarks in the bundle and in the
    # library it would replace, Trash included on both sides.
    bookmark_count: int | None = None
    current_bookmark_count: int | None = None


@dataclass(frozen=True)
class RestoreAction:
    """One observable mutation proposed by recovery preflight."""

    kind: str
    path: str
    detail: str = ""


@dataclass(frozen=True)
class RestoreResult:
    """Restore outcome; ``applied`` is false for every dry run."""

    report: BundleReport
    applied: bool = False
    rollback_bundle: str = ""
    storage_backend: str = ""
    restored_count: int = 0


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_member(archive: zipfile.ZipFile, name: str) -> str:
    digest = hashlib.sha256()
    with archive.open(name, "r") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value: str) -> PurePosixPath | None:
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        return None
    return path


def _source_storage_backend(data_dir: Path) -> str:
    """Resolve the one live backend that a newly created bundle represents."""

    json_exists = (data_dir / "master_bookmarks.json").is_file()
    sqlite_exists = (data_dir / "master_bookmarks.sqlite").is_file()
    requested = os.getenv("BOOKMARK_STORAGE_BACKEND", "").strip().lower()
    if requested in {"sqlite", "sqlite3"} and sqlite_exists:
        return "sqlite"
    if requested and json_exists:
        return "json"
    if json_exists or sqlite_exists:
        return active_storage_backend(data_dir / "master_bookmarks.json")
    raise ValueError(f"No bookmark library found under {data_dir}")


def _backend_filename(backend: str) -> str:
    return "master_bookmarks.sqlite" if backend == "sqlite" else "master_bookmarks.json"


def _payload_files(data_dir: Path) -> list[tuple[Path, str]]:
    backend = _source_storage_backend(data_dir)
    selected_library = _backend_filename(backend)
    files: list[tuple[Path, str]] = []
    for name in LIBRARY_FILES:
        if name in {"master_bookmarks.json", "master_bookmarks.sqlite"} and name != selected_library:
            continue
        path = data_dir / name
        if path.is_file():
            files.append((path, name))
    for dirname in LIBRARY_DIRS:
        root = data_dir / dirname
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                files.append((path, path.relative_to(data_dir).as_posix()))
    return sorted(files, key=lambda item: item[1])


def _managed_files(
    data_dir: Path,
    roots: Iterable[str] = (*LIBRARY_FILES, *LIBRARY_DIRS),
) -> list[tuple[Path, str]]:
    """Return every current file under ``roots`` that an exact-state restore governs."""

    files: list[tuple[Path, str]] = []
    for name in roots:
        root = data_dir / name
        if root.is_symlink():
            raise ValueError(f"Managed library path may not be a symbolic link: {root}")
        if name not in DATA_DIRS:
            if root.is_file():
                files.append((root, name))
            continue
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Managed library path may not be a symbolic link: {path}")
            if path.is_file():
                files.append((path, path.relative_to(data_dir).as_posix()))
    return sorted(files, key=lambda item: item[1])


def _sqlite_snapshot(source: Path, scratch: Path) -> Path:
    """Copy a live SQLite library through SQLite's own backup.

    A plain file copy can miss pages that are still in the write-ahead log, or
    catch the file halfway through a write.
    """

    copy = scratch / source.name
    with closing(sqlite3.connect(source)) as live, closing(sqlite3.connect(copy)) as target:
        live.backup(target)
    return copy


def _portable_path_index(data_dir: Path) -> list[dict[str, str]]:
    library = data_dir / "master_bookmarks.json"
    items: list[Any] = []
    if _source_storage_backend(data_dir) == "json":
        try:
            raw = json.loads(library.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else raw.get("data", [])
        except (OSError, json.JSONDecodeError, AttributeError):
            items = []
    elif (data_dir / "master_bookmarks.sqlite").is_file():
        try:
            with closing(sqlite3.connect(data_dir / "master_bookmarks.sqlite")) as connection:
                items = [
                    json.loads(row[0])
                    for row in connection.execute("SELECT payload_json FROM bookmarks")
                ]
        except (sqlite3.Error, json.JSONDecodeError, OSError):
            items = []
    return _portable_paths_for(items, data_dir)


def _portable_paths_for(items: Any, data_dir: Path) -> list[dict[str, str]]:
    rewrites: list[dict[str, str]] = []
    root = data_dir.resolve()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        for field_name in (
            "snapshot_path",
            "extracted_text_path",
            "youtube_transcript_path",
            "screenshot_path",
        ):
            value = item.get(field_name)
            if not value:
                continue
            try:
                relative = Path(value).expanduser().resolve().relative_to(root).as_posix()
            except (OSError, ValueError):
                continue
            if (data_dir / relative).is_file():
                rewrites.append({
                    "bookmark_id": str(item.get("id", "")),
                    "field": field_name,
                    "relative_path": relative,
                })
    return rewrites


def create_recovery_bundle(
    destination: str | Path,
    *,
    data_dir: str | Path | None = None,
) -> Path:
    """Create an atomic, checksummed library bundle and validate it."""

    root = Path(data_dir or app_constants.DATA_DIR).expanduser().resolve()
    destination = Path(destination).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    return _write_bundle(
        destination,
        _payload_files(root),
        storage_backend=_source_storage_backend(root),
        portable_paths=_portable_path_index(root),
    )


def create_verified_bundle(
    destination: str | Path,
    *,
    data_dir: str | Path | None = None,
) -> tuple[Path, BundleReport]:
    """Back up everything and read the bundle back, for the CLI and the desktop alike."""

    created = create_recovery_bundle(destination, data_dir=data_dir)
    return created, validate_recovery_bundle(created)


def create_trash_purge_bundle(
    destination: str | Path,
    *,
    data_dir: str | Path,
    records: Iterable[dict[str, Any]],
    artifacts: Iterable[str | Path] = (),
    sidecars: dict[str, str | Path] | None = None,
) -> Path:
    """Bundle only the bookmarks a purge removes, their files and their sidecar rows.

    ``sidecars`` maps a library file name such as ``reader_annotations.json``
    to a copy already trimmed to the purged bookmarks.
    """

    from bookmark_organizer_pro.core import StorageManager

    root = Path(data_dir).expanduser().resolve()
    destination = Path(destination).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(record) for record in records]
    scratch = Path(tempfile.mkdtemp(prefix=destination.name + ".", dir=destination.parent))
    try:
        library = scratch / "master_bookmarks.json"
        StorageManager(library).save(rows)
        payloads: list[tuple[Path, str]] = [(library, "master_bookmarks.json")]
        for name, source in sorted((sidecars or {}).items()):
            if name not in LIBRARY_FILES or name.startswith("master_bookmarks."):
                raise ValueError(f"Not a library sidecar file: {name}")
            payloads.append((Path(source), name))
        for artifact in artifacts:
            path = Path(artifact).resolve()
            relative = path.relative_to(root).as_posix()
            if PurePosixPath(relative).parts[0] not in LIBRARY_DIRS:
                raise ValueError(f"Artifact is outside the library folders: {artifact}")
            payloads.append((path, relative))
        return _write_bundle(
            destination,
            sorted(payloads, key=lambda item: item[1]),
            storage_backend="json",
            portable_paths=_portable_paths_for(rows, root),
            extra_manifest={
                "scope": TRASH_PURGE_SCOPE,
                "bookmark_ids": sorted(int(row["id"]) for row in rows if row.get("id") is not None),
            },
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def prune_trash_purge_bundles(directory: str | Path, *, keep: int = TRASH_PURGE_KEEP) -> list[Path]:
    """Delete all but the newest ``keep`` purge bundles and return what went."""

    return _prune_bundles(Path(directory), TRASH_PURGE_PATTERN, keep)


def restore_checkpoints(data_dir: str | Path | None = None) -> list[Path]:
    """The restore checkpoints kept for a data folder, newest first."""

    root = Path(data_dir or app_constants.DATA_DIR).expanduser()
    folder = root / CHECKPOINT_DIR
    if not folder.is_dir():
        return []
    return sorted(
        (path for path in folder.glob(CHECKPOINT_PATTERN) if path.is_file()),
        reverse=True,
    )


def _prune_bundles(
    folder: Path, pattern: str, keep: int, *, protect: Path | None = None
) -> list[Path]:
    if not folder.is_dir():
        return []
    # The name carries a sortable stamp, so name order is age order.
    bundles = sorted(
        path for path in folder.glob(pattern) if path.is_file() and path != protect
    )
    room = max(1, int(keep)) - (1 if protect is not None else 0)
    removed: list[Path] = []
    for path in bundles[: max(0, len(bundles) - room)]:
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(path)
    return removed


def _write_bundle(
    destination: Path,
    payloads: list[tuple[Path, str]],
    *,
    storage_backend: str,
    portable_paths: list[dict[str, str]],
    extra_manifest: dict[str, Any] | None = None,
    managed_roots: Iterable[str] = (*LIBRARY_FILES, *LIBRARY_DIRS),
) -> Path:
    managed_roots = list(dict.fromkeys(managed_roots))
    generated_index = {
        "format_version": 1,
        "portable_paths": portable_paths,
        "rebuild": {
            "embeddings": True,
            "full_text_index": True,
            "reason": "Search indexes are rebuildable and intentionally excluded from recovery bundles.",
        },
        "excluded_sensitive": ["ai_config.json", "api_token.txt", "mcp_tokens.json"],
    }
    index_bytes = json.dumps(generated_index, indent=2, ensure_ascii=False).encode("utf-8")
    entries: list[dict[str, Any]] = []
    fd, temp_name = tempfile.mkstemp(prefix=destination.name + ".", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    scratch = Path(tempfile.mkdtemp(prefix=destination.name + ".", dir=destination.parent))
    try:
        payloads = [
            (_sqlite_snapshot(source, scratch) if relative == "master_bookmarks.sqlite" else source, relative)
            for source, relative in payloads
        ]
        with zipfile.ZipFile(temp_name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for source, relative in payloads:
                archive_name = f"{PAYLOAD_PREFIX}/{relative}"
                size = source.stat().st_size
                digest = _hash_file(source)
                archive.write(source, archive_name)
                entries.append({
                    "path": archive_name,
                    "relative_path": relative,
                    "size": size,
                    "sha256": digest,
                })
            archive.writestr(INDEX_NAME, index_bytes)
            entries.append({
                "path": INDEX_NAME,
                "relative_path": "",
                "size": len(index_bytes),
                "sha256": _sha256(index_bytes),
            })
            manifest = {
                "format": BUNDLE_FORMAT,
                "version": BUNDLE_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "storage_backend": storage_backend,
                # The files and folders this bundle speaks for. A restore
                # replaces these and leaves everything else in place.
                "managed_roots": managed_roots,
                "entries": entries,
                **(extra_manifest or {}),
            }
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False))
        report = validate_recovery_bundle(temp_name)
        if not report.valid:
            raise ValueError("Created recovery bundle failed validation: " + "; ".join(report.errors))
        replace_with_retry(temp_name, destination)
    finally:
        try:
            Path(temp_name).unlink(missing_ok=True)
        except OSError:
            pass
        shutil.rmtree(scratch, ignore_errors=True)
    return destination


def validate_recovery_bundle(bundle_path: str | Path) -> BundleReport:
    """Verify structure, supported version, member paths, sizes and hashes."""

    errors: list[str] = []
    warnings: list[str] = []
    contents: list[str] = []
    version: int | None = None
    storage_backend = ""
    total = 0
    rebuild: dict[str, Any] = {}
    managed_roots: tuple[str, ...] = ()
    scope = ""
    try:
        with zipfile.ZipFile(Path(bundle_path).expanduser(), "r") as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                errors.append("Bundle contains duplicate member names")
            if len(infos) > MAX_MEMBERS:
                errors.append(f"Bundle contains too many members ({len(infos)} > {MAX_MEMBERS})")
            total = sum(info.file_size for info in infos)
            if total > MAX_UNCOMPRESSED_BYTES:
                errors.append("Bundle uncompressed size exceeds the 50 GiB safety limit")
            for info in infos:
                if _safe_relative(info.filename) is None:
                    errors.append(f"Unsafe archive path: {info.filename}")
                if info.flag_bits & 0x1:
                    errors.append(f"Encrypted archive member is unsupported: {info.filename}")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    errors.append(f"Symbolic links are unsupported: {info.filename}")
            if MANIFEST_NAME not in names:
                errors.append(f"Missing {MANIFEST_NAME}")
                return BundleReport(False, errors=tuple(errors), total_bytes=total)
            try:
                manifest = json.loads(archive.read(MANIFEST_NAME))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                errors.append(f"Invalid manifest JSON: {exc}")
                return BundleReport(False, errors=tuple(errors), total_bytes=total)
            if manifest.get("format") != BUNDLE_FORMAT:
                errors.append("Unsupported recovery bundle format")
            version = manifest.get("version")
            if version not in SUPPORTED_BUNDLE_VERSIONS:
                errors.append(
                    f"Unsupported recovery bundle version {version!r}; "
                    f"supported versions are {sorted(SUPPORTED_BUNDLE_VERSIONS)}"
                )
            entries = manifest.get("entries")
            if not isinstance(entries, list):
                errors.append("Manifest entries must be an array")
                entries = []
            expected_names = {MANIFEST_NAME}
            library_backends: set[str] = set()
            for position, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    errors.append(f"Manifest entry {position} is not an object")
                    continue
                name = entry.get("path", "")
                if _safe_relative(name) is None or name == MANIFEST_NAME:
                    errors.append(f"Manifest entry {position} has an unsafe path")
                    continue
                expected_names.add(name)
                if name not in names:
                    errors.append(f"Missing payload: {name}")
                    continue
                info = archive.getinfo(name)
                if info.file_size != entry.get("size"):
                    errors.append(f"Size mismatch: {name}")
                if _hash_member(archive, name) != entry.get("sha256"):
                    errors.append(f"Checksum mismatch: {name}")
                relative = entry.get("relative_path", "")
                if name.startswith(f"{PAYLOAD_PREFIX}/"):
                    if _safe_relative(relative) is None or name != f"{PAYLOAD_PREFIX}/{relative}":
                        errors.append(f"Invalid restore path mapping: {name}")
                    else:
                        contents.append(relative)
                        if relative == "master_bookmarks.json":
                            library_backends.add("json")
                        elif relative == "master_bookmarks.sqlite":
                            library_backends.add("sqlite")
            extras = sorted(set(names) - expected_names)
            if extras:
                errors.append("Unmanifested archive members: " + ", ".join(extras[:5]))
            scope = manifest.get("scope", "")
            if scope not in ("", TRASH_PURGE_SCOPE):
                errors.append(f"Unsupported recovery bundle scope {scope!r}")
                scope = ""
            declared_roots = manifest.get("managed_roots")
            if declared_roots is None:
                managed_roots = LEGACY_MANAGED_ROOTS
            elif not isinstance(declared_roots, list) or not all(isinstance(item, str) for item in declared_roots):
                errors.append("Manifest managed_roots must be an array of names")
            else:
                managed_roots = tuple(dict.fromkeys(declared_roots))
                unknown = sorted(set(managed_roots) - set(LIBRARY_FILES) - set(LIBRARY_DIRS))
                if unknown:
                    errors.append("Bundle covers files this version doesn't know: " + ", ".join(unknown[:5]))
            outside = sorted(
                relative for relative in contents if PurePosixPath(relative).parts[0] not in managed_roots
            )
            if outside:
                errors.append("Bundle members outside the files it covers: " + ", ".join(outside[:5]))
            if not library_backends:
                errors.append("Bundle does not contain a bookmark library")
            elif len(library_backends) != 1:
                errors.append("Bundle must contain exactly one bookmark storage backend")
            else:
                inferred_backend = next(iter(library_backends))
                declared_backend = manifest.get("storage_backend", "")
                if version == 1 and not declared_backend:
                    storage_backend = inferred_backend
                    warnings.append(
                        f"Legacy bundle backend inferred as {storage_backend}; apply will upgrade semantics"
                    )
                elif declared_backend not in {"json", "sqlite"}:
                    errors.append("Bundle storage_backend must be 'json' or 'sqlite'")
                elif declared_backend != inferred_backend:
                    errors.append(
                        f"Bundle storage_backend {declared_backend!r} does not match its library payload"
                    )
                else:
                    storage_backend = declared_backend
            if INDEX_NAME not in names:
                errors.append(f"Missing {INDEX_NAME}")
            else:
                try:
                    index = json.loads(archive.read(INDEX_NAME))
                    rebuild = index.get("rebuild", {}) if isinstance(index, dict) else {}
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    errors.append(f"Invalid library index: {exc}")
            for expected in ("categories.json", "tags.json", "settings.json", "reader_annotations.json"):
                if expected not in contents:
                    warnings.append(f"Optional library component is absent: {expected}")
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        errors.append(f"Could not open recovery bundle: {exc}")
    return BundleReport(
        not errors,
        bundle_version=version,
        file_count=len(contents),
        total_bytes=total,
        errors=tuple(errors),
        warnings=tuple(warnings),
        contents=tuple(sorted(contents)),
        rebuild=rebuild,
        storage_backend=storage_backend,
        managed_roots=managed_roots,
        scope=scope,
    )


def _bundled_bookmark_ids(bundle_path: str | Path, backend: str) -> set[int]:
    """Read bookmark identities from an already validated bundle."""

    member = f"{PAYLOAD_PREFIX}/{_backend_filename(backend)}"
    with zipfile.ZipFile(Path(bundle_path).expanduser(), "r") as archive:
        if backend == "json":
            document = json.loads(archive.read(member))
            rows = (
                document
                if isinstance(document, list)
                else document.get("data", [])
                if isinstance(document, dict)
                else []
            )
            return {
                int(item["id"])
                for item in rows if isinstance(item, dict) and item.get("id") is not None
            }
        with tempfile.TemporaryDirectory(prefix="bop-bundle-coverage-") as temp:
            database = Path(temp) / "library.sqlite"
            with archive.open(member, "r") as source, database.open("wb") as destination:
                shutil.copyfileobj(source, destination, length=1024 * 1024)
            with closing(sqlite3.connect(database)) as connection:
                return {
                    int(row[0])
                    for row in connection.execute("SELECT id FROM bookmarks").fetchall()
                }


def verify_recovery_bundle_coverage(
    bundle_path: str | Path,
    *,
    bookmark_ids: Iterable[int] = (),
    relative_paths: Iterable[str] = (),
) -> BundleReport:
    """Require a valid bundle to contain named records and owned artifacts."""

    report = validate_recovery_bundle(bundle_path)
    if not report.valid:
        raise ValueError("Recovery bundle validation failed: " + "; ".join(report.errors))
    required_ids = {int(value) for value in bookmark_ids}
    bundled_ids = _bundled_bookmark_ids(bundle_path, report.storage_backend)
    missing_ids = sorted(required_ids - bundled_ids)
    if missing_ids:
        raise ValueError(
            "Recovery bundle is missing bookmark records: "
            + ", ".join(str(value) for value in missing_ids)
        )
    required_paths: set[str] = set()
    for value in relative_paths:
        candidate = _safe_relative(str(value).replace("\\", "/"))
        if candidate is None:
            raise ValueError(f"Recovery coverage path is unsafe: {value}")
        required_paths.add(candidate.as_posix())
    missing_paths = sorted(required_paths - set(report.contents))
    if missing_paths:
        raise ValueError(
            "Recovery bundle is missing owned artifacts: " + ", ".join(missing_paths)
        )
    return report


def _rewrite_portable_paths(staging: Path, target: Path, index: dict[str, Any]) -> None:
    history_path = staging / "snapshot_history.json"
    if history_path.is_file():
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore
        SnapshotHistoryStore(staging / "snapshots").relocate_paths(target / "snapshots")
    rewrites = index.get("portable_paths", [])
    if not isinstance(rewrites, list) or not rewrites:
        return
    json_path = staging / "master_bookmarks.json"
    if json_path.is_file():
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else raw.get("data", [])
        lookup = {
            (str(item.get("id", "")), field): item
            for item in items if isinstance(item, dict)
            for field in (
                "snapshot_path",
                "extracted_text_path",
                "youtube_transcript_path",
                "screenshot_path",
            )
        }
        for rewrite in rewrites:
            relative = rewrite.get("relative_path", "")
            if _safe_relative(relative) is None:
                continue
            item = lookup.get((str(rewrite.get("bookmark_id", "")), rewrite.get("field", "")))
            if item is not None:
                item[rewrite["field"]] = str((target / relative).resolve())
        json_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    sqlite_path = staging / "master_bookmarks.sqlite"
    if sqlite_path.is_file():
        with closing(sqlite3.connect(sqlite_path)) as connection:
            rows = connection.execute("SELECT id, payload_json FROM bookmarks").fetchall()
            rewrite_lookup = {(str(item.get("bookmark_id", "")), item.get("field", "")): item.get("relative_path", "") for item in rewrites if isinstance(item, dict)}
            for bookmark_id, encoded in rows:
                payload = json.loads(encoded)
                changed = False
                for field_name in (
                    "snapshot_path",
                    "extracted_text_path",
                    "youtube_transcript_path",
                    "screenshot_path",
                ):
                    relative = rewrite_lookup.get((str(bookmark_id), field_name))
                    if relative and _safe_relative(relative) is not None:
                        payload[field_name] = str((target / relative).resolve())
                        changed = True
                if changed:
                    connection.execute("UPDATE bookmarks SET payload_json=? WHERE id=?", (json.dumps(payload, ensure_ascii=False, separators=(",", ":")), str(bookmark_id)))
            connection.commit()


def _bundle_payload_entries(bundle_path: str | Path) -> dict[str, dict[str, Any]]:
    with zipfile.ZipFile(bundle_path, "r") as archive:
        manifest = json.loads(archive.read(MANIFEST_NAME))
    return {
        str(entry["relative_path"]): entry
        for entry in manifest.get("entries", [])
        if isinstance(entry, dict) and entry.get("relative_path")
    }


def _plan_restore_actions(
    bundle_path: str | Path,
    target: Path,
    report: BundleReport,
) -> tuple[RestoreAction, ...]:
    entries = _bundle_payload_entries(bundle_path)
    expected = set(entries)
    actions: list[RestoreAction] = []
    alternate = "master_bookmarks.sqlite" if report.storage_backend == "json" else "master_bookmarks.json"
    if (target / alternate).exists():
        actions.append(RestoreAction(
            "backend-switch",
            _backend_filename(report.storage_backend),
            f"activate {report.storage_backend} and retire {alternate}",
        ))
    for relative, entry in sorted(entries.items()):
        path = target / relative
        if not path.is_file():
            actions.append(RestoreAction("create", relative, "install bundle member"))
        elif _hash_file(path) != entry.get("sha256"):
            actions.append(RestoreAction("update", relative, "replace with bundle member"))
    current = {relative for _, relative in _managed_files(target, report.managed_roots)}
    for relative in sorted(current - expected):
        actions.append(RestoreAction("delete", relative, "absent from exact recovery state"))
    for dirname in (name for name in report.managed_roots if name in DATA_DIRS):
        path = target / dirname
        if path.is_dir() and not any(item == dirname or item.startswith(dirname + "/") for item in expected):
            if not any(action.kind == "delete" and action.path.startswith(dirname + "/") for action in actions):
                actions.append(RestoreAction("delete", dirname, "empty managed directory is absent from bundle"))
    order = {"backend-switch": 0, "create": 1, "update": 2, "delete": 3}
    return tuple(sorted(actions, key=lambda action: (order[action.kind], action.path)))


def _create_restore_checkpoint(target: Path, destination: Path, managed_roots: Iterable[str]) -> Path:
    """Save what a restore is about to replace as a bundle that restores like any other.

    It covers the same files the restore replaces and nothing more, keeps only
    the library the app has open (the restore retires the other one anyway)
    and copies SQLite through its own backup. A folder with no library yet
    gets an empty one, so the checkpoint still restores.
    """

    from bookmark_organizer_pro.core import StorageManager

    managed_roots = tuple(managed_roots)
    libraries = {_backend_filename("json"), _backend_filename("sqlite")}
    payloads = [item for item in _managed_files(target, managed_roots) if item[1] not in libraries]
    scratch = Path(tempfile.mkdtemp(prefix=destination.name + ".", dir=destination.parent))
    try:
        if any((target / name).is_file() for name in libraries):
            backend = _source_storage_backend(target)
            library = target / _backend_filename(backend)
            portable_paths = _portable_path_index(target)
        else:
            backend = "json"
            library = scratch / _backend_filename(backend)
            StorageManager(library).save([])
            portable_paths = []
        payloads.append((library, _backend_filename(backend)))
        return _write_bundle(
            destination,
            sorted(payloads, key=lambda item: item[1]),
            storage_backend=backend,
            portable_paths=portable_paths,
            managed_roots=managed_roots,
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _library_bookmark_count(root: Path) -> int | None:
    """How many bookmarks the library in ``root`` holds, Trash included.

    A preview must not write anything, and opening settings through its store
    upgrades an old file in place, so the saved backend is read from the raw file.
    """

    present = [name for name in ("json", "sqlite") if (root / _backend_filename(name)).is_file()]
    if not present:
        return 0
    backend = present[0]
    if len(present) == 2:
        try:
            raw = json.loads((root / "settings.json").read_text(encoding="utf-8"))
            values = raw.get("document", raw) if isinstance(raw, dict) else {}
            backend = "sqlite" if values.get("storage_backend") == "sqlite" else "json"
        except (OSError, ValueError, AttributeError):
            backend = "json"
    library = root / _backend_filename(backend)
    try:
        if backend == "sqlite":
            uri = f"{library.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as connection:
                return int(connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0])
        raw = json.loads(library.read_text(encoding="utf-8"))
        rows = raw if isinstance(raw, list) else raw.get("data", []) if isinstance(raw, dict) else []
        return len(rows) if isinstance(rows, list) else None
    except (OSError, ValueError, sqlite3.Error):
        return None


def _validate_restored_state(
    root: Path,
    backend: str,
    expected_paths: set[str],
    managed_roots: Iterable[str],
) -> tuple[tuple[int, ...], dict[str, str]]:
    """Open the selected backend and fingerprint the exact managed fixture."""

    from bookmark_organizer_pro.core import SQLiteStorageManager, StorageManager

    selected = root / _backend_filename(backend)
    alternate = root / _backend_filename("json" if backend == "sqlite" else "sqlite")
    if not selected.is_file() or alternate.exists():
        raise ValueError(f"Restored state is not a single {backend} backend")
    storage = SQLiteStorageManager(selected) if backend == "sqlite" else StorageManager(selected)
    bookmarks = storage.load()
    status = getattr(storage, "status", None)
    if status is not None and getattr(status, "recovery_required", False):
        raise ValueError(f"Restored backend failed to reopen: {getattr(status, 'error', 'invalid state')}")
    ids = tuple(sorted(int(bookmark.id) for bookmark in bookmarks))
    if len(ids) != len(set(ids)):
        raise ValueError("Restored backend contains duplicate bookmark IDs")
    expected_count = getattr(status, "count", len(bookmarks)) if status is not None else len(bookmarks)
    if expected_count != len(bookmarks):
        raise ValueError(
            f"Restored backend count mismatch: storage={expected_count}, loaded={len(bookmarks)}"
        )
    actual_files = {relative for _, relative in _managed_files(root, managed_roots)}
    if actual_files != expected_paths:
        missing = sorted(expected_paths - actual_files)
        extra = sorted(actual_files - expected_paths)
        raise ValueError(f"Restored managed-state mismatch; missing={missing[:3]}, extra={extra[:3]}")
    checksums = {relative: _hash_file(root / relative) for relative in sorted(expected_paths)}
    return ids, checksums


def _advance_restored_revisions(staging: Path, target: Path, restored: set[str]) -> None:
    """Number each restored library file and document above the one it replaces.

    Programs with the library open reload only when the number differs from the
    one they last saw, so putting an older number back would let one of them
    save its stale copy over the restore a few saves later.
    """

    libraries = {_backend_filename("json"), _backend_filename("sqlite")}
    library_floor = max(read_revision(target / name) for name in libraries)
    for relative in sorted(restored):
        if "/" in relative or relative not in DATA_FILES:
            continue
        is_library = relative in libraries
        floor = library_floor if is_library else read_revision(target / relative)
        advance_revision(staging / relative, floor, library=is_library)


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def restore_recovery_bundle(
    bundle_path: str | Path,
    *,
    data_dir: str | Path | None = None,
    dry_run: bool = True,
) -> RestoreResult:
    """Preflight or transactionally install one exact managed-library state."""

    report = validate_recovery_bundle(bundle_path)
    target = Path(data_dir or app_constants.DATA_DIR).expanduser().resolve()
    if report.valid and report.scope == TRASH_PURGE_SCOPE and any(
        (target / name).exists() for name in ("master_bookmarks.json", "master_bookmarks.sqlite")
    ):
        # Restoring it in place would replace the whole library with only the
        # purged bookmarks.
        report = replace(report, valid=False, errors=(
            "This bundle holds only bookmarks purged from Trash. Restore it into an "
            "empty folder with bop recovery-bundle restore <bundle> --into <folder> "
            "--apply, then import master_bookmarks.json from that folder.",
        ))
    if report.valid:
        report = replace(
            report,
            actions=_plan_restore_actions(bundle_path, target, report),
            bookmark_count=len(_bundled_bookmark_ids(bundle_path, report.storage_backend)),
            current_bookmark_count=_library_bookmark_count(target),
        )
    if dry_run or not report.valid:
        return RestoreResult(report=report, storage_backend=report.storage_backend)
    target.mkdir(parents=True, exist_ok=True)
    rollback_dir = target / CHECKPOINT_DIR
    rollback_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    rollback = rollback_dir / f"pre_restore_{stamp}.zip"

    with tempfile.TemporaryDirectory(prefix="bop-restore-", dir=target.parent) as temp:
        transaction = Path(temp)
        staging = transaction / "candidate"
        staging.mkdir()
        prior = transaction / "prior"
        prior.mkdir()
        with zipfile.ZipFile(bundle_path, "r") as archive:
            manifest = json.loads(archive.read(MANIFEST_NAME))
            index = json.loads(archive.read(INDEX_NAME))
            extracted: set[str] = set()
            for entry in manifest["entries"]:
                relative = entry.get("relative_path", "")
                if not relative:
                    continue
                output = staging / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry["path"], "r") as source, output.open("wb") as destination:
                    shutil.copyfileobj(source, destination, length=1024 * 1024)
                if output.stat().st_size != entry.get("size") or _hash_file(output) != entry.get("sha256"):
                    raise ValueError(f"Bundle changed during restore extraction: {relative}")
                extracted.add(relative)
        expected_paths = set(report.contents)
        if extracted != expected_paths:
            raise ValueError("Extracted bundle members do not match validated recovery contents")
        _rewrite_portable_paths(staging, target, index)
        _advance_restored_revisions(staging, target, expected_paths)
        managed_roots = report.managed_roots
        staged_ids, staged_checksums = _validate_restored_state(
            staging,
            report.storage_backend,
            expected_paths,
            managed_roots,
        )
        _create_restore_checkpoint(target, rollback, managed_roots)
        _prune_bundles(rollback_dir, CHECKPOINT_PATTERN, CHECKPOINT_KEEP, protect=rollback)

        candidate_roots = tuple(sorted({PurePosixPath(path).parts[0] for path in expected_paths}))
        moved_prior: list[str] = []
        installed: list[str] = []
        try:
            for name in managed_roots:
                current = target / name
                if current.exists() or current.is_symlink():
                    destination = prior / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    replace_with_retry(current, destination)
                    moved_prior.append(name)
            for name in candidate_roots:
                source = staging / name
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                replace_with_retry(source, destination)
                installed.append(name)
            installed_ids, installed_checksums = _validate_restored_state(
                target,
                report.storage_backend,
                expected_paths,
                managed_roots,
            )
            if installed_ids != staged_ids or installed_checksums != staged_checksums:
                raise ValueError("Installed recovery state differs from its validated staging fixture")
        except Exception:
            for name in reversed(installed):
                _remove_path(target / name)
            for name in reversed(moved_prior):
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                replace_with_retry(prior / name, destination)
            raise
    return RestoreResult(
        report=report,
        applied=True,
        rollback_bundle=str(rollback),
        storage_backend=report.storage_backend,
        restored_count=len(staged_ids),
    )
