"""Library doctor: check saved files, dead-link records and indexes against the library.

Every problem it reports comes with a fix that can be taken back. A bookmark
pointing at a file that's gone gets the path cleared after a safepoint, so
the safepoint restore or the undo puts it back. A file no bookmark owns is
moved into a holding folder under ``backups/doctor`` rather than deleted, and
the dead-link file is copied there before stale records are dropped.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from bookmark_organizer_pro.logging_config import log


ARTIFACT_FIELDS = {
    "snapshot_path": "page copy",
    "screenshot_path": "screenshot",
    "extracted_text_path": "extracted text",
    "youtube_transcript_path": "transcript",
}
ARTIFACT_FOLDERS = {
    "snapshots": "page copy",
    "screenshots": "screenshot",
    "extracted": "extracted text",
    "transcripts": "transcript",
}
MISSING_FILE = "missing_file"
ORPHAN_FILE = "orphan_file"
STALE_DEAD_LINK = "stale_dead_link"
HOLDING_FOLDER = Path("backups") / "doctor"
# A saved file is named after its bookmark: 41.html, 41-en.txt, 41/<version>,
# or .41.<backend>.<token>.html while a capture is in progress.
_OWNER_ID = re.compile(r"^\.?(\d+)(?=\D|$)")


@dataclass(frozen=True)
class DoctorFinding:
    """One problem and the fix the doctor would apply for it."""

    kind: str
    label: str
    detail: str
    fix: str
    bookmark_id: Optional[int] = None
    field: str = ""
    path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DoctorReport:
    """What one examination found, plus figures that aren't problems."""

    findings: List[DoctorFinding] = field(default_factory=list)
    vector_index: Dict[str, Any] = field(default_factory=dict)
    backup_sizes: Dict[str, int] = field(default_factory=dict)
    bookmark_count: int = 0

    @property
    def problem_count(self) -> int:
        return len(self.findings)

    def by_kind(self, kind: str) -> List[DoctorFinding]:
        return [finding for finding in self.findings if finding.kind == kind]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "problem_count": self.problem_count,
            "bookmark_count": self.bookmark_count,
            "findings": [finding.to_dict() for finding in self.findings],
            "vector_index": dict(self.vector_index),
            "backup_sizes": dict(self.backup_sizes),
        }

    def lines(self) -> List[str]:
        """A plain-text report for the CLI and the desktop window."""
        out = [f"Bookmarks checked: {self.bookmark_count}."]
        if not self.findings:
            out.append("No problems found.")
        for kind, heading in (
            (MISSING_FILE, "Bookmarks pointing at files that are gone"),
            (ORPHAN_FILE, "Saved files no bookmark owns"),
            (STALE_DEAD_LINK, "Dead-link records for bookmarks that are gone or moved"),
        ):
            items = self.by_kind(kind)
            if not items:
                continue
            out.append("")
            out.append(f"{heading} ({len(items)}). Fix: {items[0].fix}")
            out.extend(f"  {item.label}: {item.detail}" for item in items[:50])
            if len(items) > 50:
                out.append(f"  ...and {len(items) - 50} more")
        index = self.vector_index
        out.append("")
        out.append(
            "Search index: {status}. Bookmarks: {bookmarks}, chunks: {chunks}.".format(
                status=index.get("status", "unknown"),
                bookmarks=index.get("bookmark_count", 0),
                chunks=index.get("chunk_count", 0),
            )
        )
        if index.get("keyword_label"):
            out.append(f"  Keyword search profile: {index['keyword_label']}.")
        if index.get("note"):
            out.append(f"  {index['note']}")
        total = sum(self.backup_sizes.values())
        out.append(f"Backups: {_format_size(total)} in total.")
        for name, size in sorted(self.backup_sizes.items(), key=lambda item: -item[1]):
            out.append(f"  {name}: {_format_size(size)}")
        return out


@dataclass
class DoctorFixResult:
    """What a fix pass changed and where anything it moved went."""

    cleared_paths: int = 0
    moved_files: int = 0
    dropped_dead_links: int = 0
    holding_folder: str = ""
    safepoint: str = ""
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _format_size(size: int) -> str:
    value = float(max(0, int(size)))
    for unit in ("bytes", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} bytes" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def _resolve(value: str) -> Optional[Path]:
    try:
        return Path(value).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def _folder_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _vector_index_state(root: Path, bookmark_count: int) -> Dict[str, Any]:
    """Read the index manifest without loading a model or the vectors."""
    import json

    manifest_path = root / "embeddings" / "vector-index-manifest.json"
    if not manifest_path.is_file():
        return {"status": "missing", "bookmark_count": 0, "chunk_count": 0,
                "note": "Run bop embed to build it when you want semantic search."}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "unreadable", "bookmark_count": 0, "chunk_count": 0,
                "note": f"Its manifest can't be read ({exc}). bop embed builds a new one."}
    from bookmark_organizer_pro.services.vector_store import (
        DEFAULT_FTS_PROFILE,
        FTS_ANALYZER_VERSION,
        FTS_PROFILES,
        fts_profile_availability,
        leftover_index_tables,
    )

    indexed = int(manifest.get("bookmark_count", 0) or 0)
    contract = manifest.get("contract") or {}
    keyword = contract.get("fts") if isinstance(contract.get("fts"), dict) else {}
    profile = keyword.get("profile") if keyword.get("profile") in FTS_PROFILES else DEFAULT_FTS_PROFILE
    state = {
        "status": "ready" if int(manifest.get("chunk_count", 0) or 0) else "empty",
        "bookmark_count": indexed,
        "chunk_count": int(manifest.get("chunk_count", 0) or 0),
        "embedder_id": str((contract.get("embedder") or {}).get("id") or ""),
        "keyword_profile": profile,
        "keyword_label": FTS_PROFILES[profile]["label"],
        "keyword_analyzer_version": int(keyword.get("analyzer_version") or 0) if keyword.get("built") else 0,
    }
    notes = []
    if indexed > bookmark_count:
        notes.append(
            f"Bookmarks it holds that the library no longer has: {indexed - bookmark_count}. "
            "bop embed brings it up to date."
        )
    available, reason = fts_profile_availability(profile)
    if not available and reason == "model_missing":
        notes.append(
            f"Keyword search is set to the {FTS_PROFILES[profile]['label']} profile, but its "
            "tokenizer model isn't on this PC, so keyword matches are off until it is. "
            "bop embed --fts-profile auto switches back."
        )
    elif state["keyword_analyzer_version"] not in (0, FTS_ANALYZER_VERSION):
        notes.append("Keyword search was built by an older version. Its next search rebuilds it.")
    try:
        leftovers = leftover_index_tables(manifest_path.parent, manifest)
    except OSError as exc:
        log.warning("Library doctor could not measure old search index copies: %s", exc)
        leftovers = []
    state["reclaimable_bytes"] = sum(entry["bytes"] for entry in leftovers)
    if leftovers:
        notes.append(
            f"Old copies of the search index left by earlier switches: {len(leftovers)}, "
            f"{_format_size(state['reclaimable_bytes'])}. The next bop embed or semantic search "
            "deletes them, as long as the switch was more than two minutes ago."
        )
    if notes:
        state["note"] = " ".join(notes)
    return state


def examine_library(manager, *, data_dir: str | Path | None = None) -> DoctorReport:
    """Compare the library with the files and records kept beside it. Changes nothing."""
    from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner
    from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

    root = Path(data_dir or Path(manager.filepath).parent).resolve()
    every = list(manager.get_all_bookmarks(include_deleted=True))
    live = [bookmark for bookmark in every if not bookmark.is_deleted]
    report = DoctorReport(bookmark_count=len(live))
    known_ids = {int(bookmark.id) for bookmark in every if bookmark.id is not None}

    referenced: set[Path] = set()
    for bookmark in every:
        for field_name, label in ARTIFACT_FIELDS.items():
            value = str(getattr(bookmark, field_name, "") or "").strip()
            if not value:
                continue
            path = _resolve(value)
            if path is None:
                continue
            referenced.add(path)
            if not bookmark.is_deleted and not path.exists():
                report.findings.append(DoctorFinding(
                    kind=MISSING_FILE,
                    label=f"#{bookmark.id} {label}",
                    detail=f"{bookmark.title or bookmark.url} points at {value}",
                    fix="clear the path after a safepoint, so it can be undone",
                    bookmark_id=int(bookmark.id),
                    field=field_name,
                    path=value,
                ))
    if (root / "snapshot_history.json").is_file():
        try:
            for version in SnapshotHistoryStore(root / "snapshots").list_all_versions():
                path = _resolve(version.path)
                if path is not None:
                    referenced.add(path)
        except Exception as exc:
            log.warning("Library doctor could not read snapshot history: %s", exc)

    for folder, label in ARTIFACT_FOLDERS.items():
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.resolve() in referenced:
                continue
            relative = path.relative_to(base)
            owner = _OWNER_ID.match(relative.parts[0])
            if owner and int(owner.group(1)) in known_ids:
                continue
            report.findings.append(DoctorFinding(
                kind=ORPHAN_FILE,
                label=label,
                detail=f"{path.relative_to(root).as_posix()} ({_format_size(path.stat().st_size)})",
                fix=f"move it into {HOLDING_FOLDER.as_posix()}, where it can be put back",
                path=str(path),
            ))

    dead_links = root / "dead_links.json"
    if dead_links.is_file():
        scanner = DeadLinkScanner(get_bookmarks=lambda: every, results_file=dead_links)
        for record in scanner.stale_records():
            gone = record.bookmark_id not in known_ids
            report.findings.append(DoctorFinding(
                kind=STALE_DEAD_LINK,
                label=f"#{record.bookmark_id} dead-link record",
                detail=f"{record.url} ({'bookmark is gone' if gone else 'bookmark now has another address'})",
                fix=f"drop it after copying dead_links.json into {HOLDING_FOLDER.as_posix()}",
                bookmark_id=record.bookmark_id,
                path=record.url,
            ))

    report.vector_index = _vector_index_state(root, len(live))
    backups = root / "backups"
    if backups.is_dir():
        loose = 0
        for item in backups.iterdir():
            if item.is_dir():
                report.backup_sizes[item.name] = _folder_size(item)
            elif item.is_file():
                loose += item.stat().st_size
        if loose:
            report.backup_sizes["(files in backups)"] = loose
    return report


def missing_file_changes(report: DoctorReport) -> Dict[int, Dict[str, str]]:
    """The field edits that clear every missing path, ready for a FieldChangesCommand."""
    changes: Dict[int, Dict[str, str]] = {}
    for finding in report.by_kind(MISSING_FILE):
        changes.setdefault(int(finding.bookmark_id), {})[finding.field] = ""
    return changes


def _holding_folder(root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return root / HOLDING_FOLDER / stamp


def fix_files_and_records(
    manager,
    report: DoctorReport,
    *,
    data_dir: str | Path | None = None,
    kinds: Iterable[str] = (ORPHAN_FILE, STALE_DEAD_LINK),
) -> DoctorFixResult:
    """Move orphaned files aside and drop stale dead-link records, keeping a copy of each."""
    from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner

    root = Path(data_dir or Path(manager.filepath).parent).resolve()
    wanted = set(kinds)
    result = DoctorFixResult()
    holding = _holding_folder(root)
    if ORPHAN_FILE in wanted:
        for finding in report.by_kind(ORPHAN_FILE):
            source = Path(finding.path)
            try:
                relative = source.resolve().relative_to(root)
                if not source.is_file():
                    continue
                target = holding / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
                result.moved_files += 1
            except (OSError, ValueError) as exc:
                result.errors.append(f"{finding.path}: {exc}")
    dead_links = root / "dead_links.json"
    if STALE_DEAD_LINK in wanted and report.by_kind(STALE_DEAD_LINK) and dead_links.is_file():
        try:
            holding.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dead_links, holding / dead_links.name)
            every = list(manager.get_all_bookmarks(include_deleted=True))
            scanner = DeadLinkScanner(get_bookmarks=lambda: every, results_file=dead_links)
            result.dropped_dead_links = scanner.drop_stale()
        except Exception as exc:
            result.errors.append(f"dead_links.json: {exc}")
    if holding.is_dir():
        result.holding_folder = str(holding)
    return result


def fix_library(
    manager,
    report: DoctorReport,
    *,
    data_dir: str | Path | None = None,
) -> DoctorFixResult:
    """Apply every fix: a safepoint first, then cleared paths, moved files and dropped records."""
    from bookmark_organizer_pro.commands import FieldChangesCommand

    changes = missing_file_changes(report)
    safepoint = ""
    if changes:
        safepoint = manager.create_safepoint("library-doctor") or ""
        if not safepoint:
            result = fix_files_and_records(manager, report, data_dir=data_dir)
            result.errors.append("No paths were cleared because a recovery safepoint could not be created")
            return result
        FieldChangesCommand(manager, changes).execute()
    result = fix_files_and_records(manager, report, data_dir=data_dir)
    result.safepoint = safepoint
    result.cleared_paths = sum(len(fields) for fields in changes.values())
    return result
