"""Durable, resumable import sessions with row-level diagnostics."""

from __future__ import annotations

import contextlib
import csv
import hashlib
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from typing import Any, Callable, Iterable

from bookmark_organizer_pro.constants import DATA_DIR
from bookmark_organizer_pro.i18n import format_plural
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentStore, file_signature
from bookmark_organizer_pro.services.job_ledger import JobLedger, redact_job_error
from bookmark_organizer_pro.utils import normalize_url


IMPORT_SESSIONS_FILE = DATA_DIR / "import_sessions.json"

#: Rows saved to the library and checkpointed in the ledger together.
CHECKPOINT_ROWS = 500
#: How often, in rows, an import looks for a stop request from another process.
_CANCEL_POLL_ROWS = 25

#: What an import does with a row whose address is already saved: leave the
#: saved bookmark alone, overwrite it with the imported title, folder, tags and
#: notes, or add the imported tags and notes to it (and its folder if it has none).
DUPLICATE_POLICIES = ("skip", "update", "merge")

#: Categories that mean "no folder" rather than a folder the source had.
_PLACEHOLDER_CATEGORIES = frozenset({"", "Imported", "Uncategorized", "Uncategorized / Needs Review"})

# States a row is finished in: running the import again leaves it alone.
_SETTLED_ROW_STATES = frozenset({"completed", "duplicate", "updated", "merged", "excluded"})

# States whose row is a bookmark in the library now.
_LANDED_ROW_STATES = frozenset({"completed", "updated", "merged"})

# Settled states that wrote nothing. The duplicate choice and the folder picks
# decided them, so a run with other choices looks at them again.
_CHOICE_SETTLED_ROW_STATES = frozenset({"duplicate", "excluded"})

# Every state a row can end in that one of the report's counters covers. A row
# outside this set is a record with no reported outcome.
_COUNTED_ROW_STATES = _SETTLED_ROW_STATES | {"failed", "pending"}


def import_folder(bookmark: Any) -> str:
    """The folder a row came from in its source, or "" when it had none."""
    category = str(getattr(bookmark, "category", "") or "").strip()
    return "" if category in _PLACEHOLDER_CATEGORIES else category


def _incoming_changes(current: Any, incoming: Any, policy: str) -> dict[str, Any]:
    """The fields ``policy`` would change on ``current`` from ``incoming``."""
    folder = import_folder(incoming)
    url = str(getattr(incoming, "url", "") or "")
    title = str(getattr(incoming, "title", "") or "").strip()
    title = "" if title == url else title
    notes = str(getattr(incoming, "notes", "") or "").strip()
    description = str(getattr(incoming, "description", "") or "").strip()
    tags = list(getattr(incoming, "tags", None) or [])
    saved_tags = list(getattr(current, "tags", None) or [])
    saved_notes = str(getattr(current, "notes", "") or "").strip()
    saved_description = str(getattr(current, "description", "") or "").strip()
    changes: dict[str, Any] = {}
    if policy == "update":
        if title and title != current.title:
            changes["title"] = title
        if folder and folder != current.category:
            changes["category"] = folder
        if tags and tags != saved_tags:
            changes["tags"] = tags
        if notes and notes != saved_notes:
            changes["notes"] = notes
        if description and description != saved_description:
            changes["description"] = description
        return changes
    seen = {tag.lower() for tag in saved_tags}
    extra = []
    for tag in tags:
        if tag.lower() not in seen:
            seen.add(tag.lower())
            extra.append(tag)
    if extra:
        changes["tags"] = saved_tags + extra
    if notes and notes not in saved_notes:
        changes["notes"] = f"{saved_notes}\n\n{notes}" if saved_notes else notes
    if folder and str(current.category or "") in _PLACEHOLDER_CATEGORIES:
        changes["category"] = folder
    if description and not saved_description:
        changes["description"] = description
    if title and str(current.title or "").strip() in {"", str(current.url or "")}:
        changes["title"] = title
    return changes


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _validate(document: Any) -> None:
    if not isinstance(document, dict) or not isinstance(document.get("sessions", []), list):
        raise ValueError("import sessions must contain a sessions array")
    for session in document.get("sessions", []):
        if not isinstance(session, dict) or not session.get("session_id"):
            raise ValueError("import session record is invalid")
        if not isinstance(session.get("rows", []), list):
            raise ValueError("import session rows must be an array")


@dataclass(frozen=True)
class ImportSessionReport:
    session_id: str
    source: str
    source_digest: str
    status: str
    total: int
    added: int
    duplicates: int
    failed: int
    losses: int
    pending: int
    duration_ms: int
    causes: dict[str, int]
    safepoint: str
    #: Damage to the source file. A truncated export parses into fewer records
    #: with no error, so an import can only be called complete when this is "".
    malformed_source: str = ""
    #: Saved bookmarks the import overwrote or added to, by duplicate choice.
    updated: int = 0
    merged: int = 0
    #: Rows left out because their folder wasn't chosen.
    excluded: int = 0

    @property
    def found(self) -> int:
        """Records the source actually contained.

        The rows are what parsed; the losses are what the parser could not turn
        into a row. Their sum is the number a user counts in the export file,
        which is the question an import has to be able to answer.
        """
        return self.total + self.losses

    @property
    def accounted(self) -> int:
        """Records this import can say an outcome for."""
        return (
            self.added + self.duplicates + self.updated + self.merged + self.excluded
            + self.failed + self.pending + self.losses
        )

    @property
    def balances(self) -> bool:
        """Whether every record found has a recorded outcome.

        A row in an unrecognized state is invisible in the four counts above,
        which is how a partial import reads as a complete one. Reporting the
        gap is the entire point of the reconciliation.
        """
        return self.found == self.accounted

    @property
    def unaccounted(self) -> int:
        return self.found - self.accounted

    def to_dict(self) -> dict[str, Any]:
        payload = dict(self.__dict__)
        payload.update(
            found=self.found,
            accounted=self.accounted,
            unaccounted=self.unaccounted,
            balances=self.balances,
        )
        return payload


@dataclass(frozen=True)
class ImportPreflight:
    """Parsed source summary shown before a durable import mutates the library."""

    source: str
    source_paths: tuple[str, ...]
    source_digest: str
    total: int
    losses: int
    causes: dict[str, int]
    field_coverage: dict[str, int]
    bookmarks: tuple[Any, ...] = field(repr=False, compare=False)
    #: Damage to the file itself, as opposed to a bad record inside it.
    malformed_source: str = ""
    #: Categories, tags, highlights and reading positions from the app's own
    #: exports, applied once the rows are in.
    library_extras: tuple[dict, ...] = field(default=(), repr=False, compare=False)
    #: Each source folder with its row count, in file order ("" is no folder),
    #: so the user can choose which to bring in.
    folders: tuple[tuple[str, int], ...] = ()


class ImportSessionManager:
    """Persist row checkpoints so interrupted imports can resume safely."""

    def __init__(self, path: str | Path | None = None, job_ledger: JobLedger | None = None):
        self.path = Path(path or IMPORT_SESSIONS_FILE)
        self._store = AtomicDocumentStore(
            self.path,
            schema="bookmark-organizer-pro/import-sessions",
            default_factory=lambda: {"sessions": []},
            validator=_validate,
        )
        ledger_path = self.path.with_name("job_ledger.json")
        self.job_ledger = job_ledger or JobLedger(ledger_path)

    @staticmethod
    def digest_source(path: str | Path) -> str:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    @classmethod
    def digest_sources(cls, paths: list[Path]) -> str:
        if len(paths) == 1:
            return cls.digest_source(paths[0])
        digest = hashlib.sha256()
        for path in paths:
            digest.update(b"\0source\0")
            digest.update(cls.digest_source(path).encode("ascii"))
        return digest.hexdigest()

    @staticmethod
    def _session_id(source: str, digest: str) -> str:
        return hashlib.sha256(f"{source}\0{digest}".encode()).hexdigest()[:20]

    @staticmethod
    def _row_key(index: int, url: str) -> str:
        canonical = normalize_url(url)
        return hashlib.sha256(f"{index}\0{canonical}".encode()).hexdigest()[:24]

    @staticmethod
    def _source_paths(source_path) -> list[Path]:
        values = source_path if isinstance(source_path, (list, tuple)) else [source_path]
        paths = [Path(value).resolve() for value in values]
        if not paths:
            raise ValueError("Import requires at least one source file")
        for path in paths:
            if not path.is_file():
                raise ValueError(f"Import source is not a readable file: {path}")
        return paths

    @staticmethod
    def _parse(importer, paths: list[Path]) -> list[Any]:
        if len(paths) > 1 and hasattr(importer, "from_paths"):
            return list(importer.from_paths([str(path) for path in paths]))
        if len(paths) != 1:
            raise ValueError("This importer accepts exactly one source file")
        return list(importer.from_path(str(paths[0])))

    def _apply_rows(
        self, manager, parsed, session_id, cancel_requested, on_progress,
        policy: str = "skip", folders: frozenset[str] | None = None,
    ) -> bool:
        """Write pending rows a chunk at a time. Returns True if cancelled early.

        Each chunk of up to ``CHECKPOINT_ROWS`` rows runs inside one
        ``manager.batch()``, so the library is written once per chunk instead
        of once per row; a 20k-bookmark migration would otherwise rewrite the
        entire library 20k times. The manager lock is free between chunks, so
        the window can read the library while a long import runs.

        Row outcomes are held in memory and reach the ledger in one write after
        their chunk has saved. A row the ledger calls completed is then a row
        the library holds, and a save that fails leaves its chunk pending for
        the next attempt instead of reporting it as added.
        """
        session = self.get(session_id) or {}
        rows = {row["key"]: row for row in session.get("rows", [])}
        pending = [
            (key, bookmark) for key, bookmark in parsed
            if key in rows and rows[key].get("state") not in _SETTLED_ROW_STATES
        ]
        # A report covers every row, so building one per row is quadratic.
        report_every = max(1, len(rows) // 100)
        ledger_seen = [file_signature(self.path)]
        existing: dict[str, Any] | None = None
        done = 0
        for start in range(0, len(pending), CHECKPOINT_ROWS):
            outcomes: dict[str, tuple[str, str]] = {}
            cancelled = False
            batch = getattr(manager, "batch", None)
            scope = batch() if callable(batch) else contextlib.nullcontext()
            with scope:
                if existing is None:
                    # Read inside the batch, which first catches up with a newer save.
                    existing = {
                        normalize_url(bookmark.url): bookmark.id for bookmark in manager.get_all_bookmarks()
                    }
                for key, bookmark in pending[start:start + CHECKPOINT_ROWS]:
                    if (cancel_requested and cancel_requested()) or (
                        done % _CANCEL_POLL_ROWS == 0 and self._cancel_recorded(session_id, ledger_seen)
                    ):
                        cancelled = True
                        break
                    state, cause = self._apply_row(manager, bookmark, existing, policy, folders)
                    outcomes[key] = (state, cause)
                    rows[key].update(state=state, cause=cause)
                    done += 1
                    if on_progress and (done % report_every == 0 or done == len(pending)):
                        on_progress(self._report(session))
            self._record_rows(session_id, outcomes)
            if cancelled:
                return True
        return False

    @staticmethod
    def _apply_row(
        manager, bookmark, existing: dict[str, Any], policy: str = "skip",
        folders: frozenset[str] | None = None,
    ) -> tuple[str, str]:
        canonical = normalize_url(bookmark.url)
        try:
            if folders is not None and import_folder(bookmark) not in folders:
                return "excluded", "folder not chosen for this import"
            if canonical in existing:
                if policy == "skip":
                    return "duplicate", "canonical URL already exists"
                return ImportSessionManager._fold_into(manager, existing[canonical], bookmark, policy)
            category = str(getattr(bookmark, "category", "") or "")
            if category in _PLACEHOLDER_CATEGORIES:
                categorizer = getattr(getattr(manager, "category_manager", None), "categorize_url", None)
                if categorizer:
                    bookmark.category = categorizer(bookmark.url, bookmark.title)
            manager.add_bookmark(bookmark)
            existing[canonical] = bookmark.id
            return "completed", ""
        except Exception as exc:
            return "failed", str(redact_job_error(exc) or "")[:300]

    @staticmethod
    def _fold_into(manager, bookmark_id, incoming, policy: str) -> tuple[str, str]:
        """Update or merge an imported row into the bookmark already saved."""
        current = manager.get_bookmark(bookmark_id)
        if current is None:
            return "failed", "the saved copy of this address is no longer in the library"
        changes = _incoming_changes(current, incoming, policy)
        if not changes:
            return "duplicate", "saved bookmark already matches the import"

        def apply(bookmark):
            for name, value in changes.items():
                setattr(bookmark, name, value)

        if manager.edit_bookmark(bookmark_id, apply) is None:
            return "failed", "the saved copy of this address is no longer in the library"
        return ("updated" if policy == "update" else "merged"), ""

    def _cancel_recorded(self, session_id: str, seen: list) -> bool:
        """Whether ``bop imports cancel`` or the local API asked this import to stop.

        Reading the ledger costs as much as its row count, so it is read again
        only when the file changed since this import last looked.
        """
        signature = file_signature(self.path)
        if signature == seen[0]:
            return False
        seen[0] = signature
        return bool((self.get(session_id) or {}).get("cancel_requested"))

    def _record_rows(self, session_id: str, outcomes: dict[str, tuple[str, str]]) -> None:
        """Write the outcomes of rows whose batch has saved, in one ledger write."""
        if not outcomes:
            return

        def mutate(item):
            for row in item.get("rows", []):
                outcome = outcomes.get(row.get("key"))
                if outcome:
                    row.update(state=outcome[0], cause=outcome[1])
            return item

        self._update_session(session_id, mutate)

    @staticmethod
    def _is_finished(session: dict[str, Any]) -> bool:
        """Whether running this session again is a new import of the file."""
        if session.get("status") == "rolled_back":
            return True
        states = {row.get("state") for row in session.get("rows", [])}
        return bool(states) and states <= _SETTLED_ROW_STATES

    @staticmethod
    def _choices_changed(session: dict[str, Any], policy: str, chosen: frozenset[str] | None) -> bool:
        """Whether this run's choices differ from the ones the session last ran with."""
        if "duplicate_policy" not in session:
            return False
        folders = session.get("folders")
        stored = None if folders is None else frozenset(str(name) for name in folders)
        return str(session.get("duplicate_policy") or "skip") != policy or stored != chosen

    @staticmethod
    def _reopen_choice_settled_rows(item):
        # A row skipped as a duplicate or left out with its folder wrote
        # nothing, so the new choices decide it. Rows already written stay.
        for row in item.get("rows", []):
            if row.get("state") in _CHOICE_SETTLED_ROW_STATES:
                row.update(state="pending", cause="")
        return item

    @staticmethod
    def _start_new_pass(item):
        # Every row is checked against the library again: one still there is a
        # duplicate, one deleted or rolled back since is added again. The old
        # safepoint predates edits made after the first pass, so the new pass
        # takes its own.
        for row in item.get("rows", []):
            row.update(state="pending", cause="")
        item.update(
            status="pending", safepoint="", final_revision=0, duration_ms=0,
            cancel_requested=False, terminal_cause="",
        )
        return item

    @staticmethod
    def _mark_rolled_back(item):
        # The library is back where it was before this import, so none of its
        # rows is in the library because of it. The safepoint is spent: using it
        # again would throw away whatever was saved after the rollback.
        for row in item.get("rows", []):
            row.update(state="pending", cause="")
        item.update(status="rolled_back", safepoint="", final_revision=0)
        return item

    @staticmethod
    def _library_file_is_absent(manager) -> bool:
        """True only when the library has never been written to disk.

        A missing file is the one safepoint failure that is safe to recover
        from, because there is no prior state that a write could destroy.
        """
        storage = getattr(manager, "storage", None)
        filepath = getattr(storage, "filepath", None)
        if filepath is None:
            return False
        try:
            return not Path(filepath).exists()
        except (OSError, TypeError, ValueError):
            return False

    def preflight(self, importer, source_path, *, source: str) -> ImportPreflight:
        paths = self._source_paths(source_path)
        digest = self.digest_sources(paths)
        bookmarks = self._parse(importer, paths)
        if not bookmarks:
            raise ValueError("Import source contains 0 valid bookmarks; no changes were made")
        from bookmark_organizer_pro.importers import normalize_import_dates

        # Each format writes dates its own way (UTC text, epoch numbers, local
        # time). The library holds one zone, so they are settled here, once,
        # for every source.
        imported_at = datetime.now()
        for bookmark in bookmarks:
            normalize_import_dates(bookmark, now=imported_at)
        stats = getattr(importer, "stats", None)
        losses = max(0, int(getattr(stats, "skipped", 0) or 0))
        raw_causes = getattr(stats, "causes", {}) or {}
        causes = {
            str(cause)[:300]: max(1, int(count))
            for cause, count in raw_causes.items()
            if str(cause).strip()
        }
        folders: dict[str, int] = {}
        for bookmark in bookmarks:
            name = import_folder(bookmark)
            folders[name] = folders.get(name, 0) + 1
        coverage = {
            "title": sum(bool(str(bookmark.title or "").strip()) for bookmark in bookmarks),
            "folder": sum(count for name, count in folders.items() if name),
            "tags": sum(bool(bookmark.tags) for bookmark in bookmarks),
            "notes": sum(bool(str(bookmark.notes or bookmark.description or "").strip()) for bookmark in bookmarks),
            "source date": sum(bool(str(bookmark.add_date or "").strip()) for bookmark in bookmarks),
        }
        return ImportPreflight(
            source=str(source),
            source_paths=tuple(str(path) for path in paths),
            source_digest=digest,
            total=len(bookmarks),
            losses=losses,
            causes=causes,
            field_coverage=coverage,
            bookmarks=tuple(bookmarks),
            malformed_source=str(getattr(stats, "malformed_source", "") or "")[:300],
            library_extras=tuple(getattr(stats, "library_extras", None) or ()),
            folders=tuple(folders.items()),
        )

    def run(
        self,
        manager,
        importer,
        source_path,
        *,
        source: str,
        retry_failed: bool = False,
        cancel_requested: Callable[[], bool] | None = None,
        on_progress: Callable[[ImportSessionReport], None] | None = None,
        prepared: ImportPreflight | None = None,
        duplicate_policy: str = "skip",
        folders: Iterable[str] | None = None,
    ) -> ImportSessionReport:
        """Import ``source_path``, checkpointing every row.

        ``duplicate_policy`` is one of ``DUPLICATE_POLICIES``. ``folders``
        names the source folders to bring in ("" for rows with no folder);
        None brings in all of them. Rows left out are counted as excluded.
        """
        if duplicate_policy not in DUPLICATE_POLICIES:
            raise ValueError(
                f"Unknown duplicate choice {duplicate_policy!r}; use one of {', '.join(DUPLICATE_POLICIES)}"
            )
        chosen = None if folders is None else frozenset(str(name).strip() for name in folders)
        paths = self._source_paths(source_path)
        digest = self.digest_sources(paths)
        if prepared is None:
            prepared = self.preflight(importer, paths, source=source)
        if prepared.source != str(source) or prepared.source_digest != digest:
            raise RuntimeError("Import preflight no longer matches the selected source")
        session_id = self._session_id(source, digest)
        bookmarks = list(prepared.bookmarks)
        parsed = [(self._row_key(index, bookmark.url), bookmark) for index, bookmark in enumerate(bookmarks)]
        session = self._ensure_session(session_id, source, paths, digest, parsed, prepared)
        if retry_failed:
            self._update_session(session_id, lambda item: self._reset_failed(item))
        elif self._is_finished(session):
            # Handing back the earlier report would count rows the library may
            # no longer hold, after a delete or a rollback.
            self._update_session(session_id, self._start_new_pass)
        if self._choices_changed(session, duplicate_policy, chosen):
            self._update_session(session_id, self._reopen_choice_settled_rows)
        session = self.get(session_id) or session
        if not session.get("safepoint"):
            safepoint = manager.create_safepoint(f"pre-import-{session_id[:8]}") or ""
            if not safepoint and self._library_file_is_absent(manager):
                # A library that has never been written has no file to snapshot,
                # which is the normal first-run migration case. Persist the
                # empty state so the safepoint is a real rollback target.
                # Any OTHER safepoint failure (copy error, unwritable backup
                # directory, full disk) must still refuse the import without
                # touching the library.
                try:
                    manager.save_bookmarks()
                except Exception as exc:
                    raise RuntimeError(
                        "Import stopped because a rollback safepoint could not be created"
                    ) from exc
                safepoint = manager.create_safepoint(f"pre-import-{session_id[:8]}") or ""
            if not safepoint:
                raise RuntimeError("Import stopped because a rollback safepoint could not be created")
            self._update_session(session_id, lambda item: item.update(safepoint=safepoint) or item)

        started = time.monotonic()
        job = self.job_ledger.start("import", backend=source)
        # The choices are kept so a resume or retry applies the same ones.
        self._update_session(session_id, lambda item: item.update(
            status="running", cancel_requested=False, duplicate_policy=duplicate_policy,
            folders=None if chosen is None else sorted(chosen),
        ) or item)
        try:
            cancelled_early = self._apply_rows(
                manager, parsed, session_id, cancel_requested, on_progress,
                policy=duplicate_policy, folders=chosen,
            )
            self._after_rows(importer, manager, parsed, session_id)
            if cancelled_early:
                self._update_session(session_id, lambda item: item.update(status="cancelled") or item)
                job.cancel("import cancelled with remaining rows checkpointed")
                return self._finalize(session_id, started, manager, on_progress)
            for extras in prepared.library_extras:
                manager.import_library_extras(extras)
            report = self._finalize(session_id, started, manager, on_progress)
            if report.failed:
                job.fail(
                    format_plural(
                        "{count} import row failed", "{count} import rows failed",
                        report.failed, count=report.failed,
                    ),
                    retryable=True,
                    bytes_processed=self._source_size(paths),
                )
            else:
                job.succeed(bytes_processed=self._source_size(paths))
            return report
        except Exception as exc:
            terminal_cause = redact_job_error(exc)
            self._update_session(
                session_id,
                lambda item: item.update(status="interrupted", terminal_cause=terminal_cause) or item,
            )
            job.fail(exc, retryable=True, bytes_processed=self._source_size(paths))
            raise

    def _after_rows(self, importer, manager, parsed, session_id: str) -> None:
        """Let the importer finish the rows in the library (a saved page attaches its file).

        A row it could not finish keeps its state and gets the reason as its
        cause, so the report names it.
        """
        hook = getattr(importer, "after_rows", None)
        if not callable(hook):
            return
        states = {row.get("key"): row.get("state") for row in (self.get(session_id) or {}).get("rows", [])}
        landed = [
            (key, bookmark, states[key]) for key, bookmark in parsed
            if states.get(key) in _LANDED_ROW_STATES
        ]
        problems = hook(manager, landed) if landed else {}
        if not problems:
            return

        def mutate(item):
            for row in item.get("rows", []):
                cause = problems.get(row.get("key"))
                if cause:
                    row["cause"] = str(cause)[:300]
            return item

        self._update_session(session_id, mutate)

    @staticmethod
    def _source_size(paths: list[Path]) -> int:
        return sum(path.stat().st_size for path in paths)

    def request_cancel(self, session_id: str) -> bool:
        session = self.get(session_id)
        if not session:
            return False
        full_id = session["session_id"]

        def mutate(item):
            item["cancel_requested"] = True
            return item

        self._update_session(full_id, mutate)
        return True

    def retry(self, manager, session_id: str) -> ImportSessionReport:
        session = self.get(session_id)
        if not session:
            raise RuntimeError("Import session was not found")
        importer = self._importer_for_source(session.get("source", ""))
        source_paths = self._paths_for_session(session)
        self._validate_retry_sources(session, source_paths)
        return self.run(
            manager,
            importer,
            source_paths,
            source=session["source"],
            retry_failed=True,
            **self._stored_choices(session),
        )

    def resume(self, manager, session_id: str) -> ImportSessionReport:
        session = self.get(session_id)
        if not session:
            raise RuntimeError("Import session was not found")
        importer = self._importer_for_source(session.get("source", ""))
        source_paths = self._paths_for_session(session)
        self._validate_retry_sources(session, source_paths)
        return self.run(
            manager, importer, source_paths, source=session["source"], **self._stored_choices(session)
        )

    @staticmethod
    def _stored_choices(session: dict[str, Any]) -> dict[str, Any]:
        policy = str(session.get("duplicate_policy") or "skip")
        folders = session.get("folders")
        return {
            "duplicate_policy": policy if policy in DUPLICATE_POLICIES else "skip",
            "folders": folders if isinstance(folders, list) else None,
        }

    @staticmethod
    def _paths_for_session(session: dict[str, Any]) -> list[Path]:
        values = session.get("source_paths") or [session.get("source_path")]
        return [Path(str(value or "")) for value in values]

    def _validate_retry_sources(self, session: dict[str, Any], paths: list[Path]) -> None:
        if not paths or any(not path.is_file() for path in paths):
            raise RuntimeError("Original import source is no longer available")
        if self.digest_sources(paths) != session.get("source_digest"):
            raise RuntimeError("Original import source changed; retry was refused")

    def rollback(self, manager, session_id: str) -> ImportSessionReport:
        session = self.get(session_id)
        if not session or not session.get("safepoint"):
            raise RuntimeError("Import session has no rollback safepoint")
        current_revision = getattr(manager.storage, "current_revision", lambda: 0)()
        final_revision = int(session.get("final_revision") or 0)
        if final_revision and current_revision != final_revision:
            raise RuntimeError("Library changed after this import; rollback was refused to protect newer edits")
        if not manager.restore_backup(session["safepoint"]):
            raise RuntimeError("Import rollback safepoint could not be restored")
        full_id = session["session_id"]
        self._update_session(full_id, self._mark_rolled_back)
        return self._report(self.get(full_id) or {})

    def list(self, limit: int = 50) -> list[ImportSessionReport]:
        sessions = self._store.load().get("sessions", [])
        sessions.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return [self._report(item) for item in sessions[: max(0, int(limit))]]

    def rejected_rows(self, session_id: str) -> list[dict[str, Any]]:
        """Every record that did not land, with the reason it did not.

        A count tells a user something went wrong; this tells them which rows,
        so they can fix the source and re-import only those.
        """
        session = self.get(session_id) or {}
        rejected = []
        for row in session.get("rows", []):
            state = str(row.get("state") or "pending")
            if state in _SETTLED_ROW_STATES:
                continue
            rejected.append({
                "position": int(row.get("index", 0)) + 1,
                # Sessions written before rows carried a URL still list their
                # position and reason rather than being dropped from the file.
                "url": str(row.get("url") or ""),
                "state": state,
                "reason": str(row.get("cause") or "").strip() or "no reason recorded",
            })
        return rejected

    def imported_bookmarks(self, manager, session_id: str) -> list[Any]:
        """The bookmarks this import added that are still in the library, in file order."""
        session = self.get(session_id) or {}
        rows = sorted(session.get("rows", []), key=lambda row: int(row.get("index", 0)))
        found: list[Any] = []
        seen: set[int] = set()
        for row in rows:
            if row.get("state") != "completed" or not row.get("url"):
                continue
            bookmark = manager.find_by_url(str(row["url"]))
            if bookmark is not None and bookmark.id not in seen:
                seen.add(bookmark.id)
                found.append(bookmark)
        return found

    def write_rejected_rows(self, session_id: str, destination: str | Path) -> Path:
        """Write the rejected rows somewhere the user can open them."""
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        from bookmark_organizer_pro.utils.runtime import csv_safe_cell

        rows = self.rejected_rows(session_id)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["position", "url", "state", "reason"]
            )
            writer.writeheader()
            for row in rows:
                # The URL and the reason come from a file the user did not
                # write, and this one opens in a spreadsheet.
                writer.writerow({
                    "position": row["position"],
                    "url": csv_safe_cell(row["url"]),
                    "state": csv_safe_cell(row["state"]),
                    "reason": csv_safe_cell(row["reason"]),
                })
        return path

    def get(self, session_id: str) -> dict[str, Any] | None:
        prefix = str(session_id or "")
        matches = [
            item for item in self._store.load().get("sessions", [])
            if str(item.get("session_id", "")).startswith(prefix)
        ]
        return matches[0] if len(matches) == 1 else None

    def report(self, session_id: str) -> ImportSessionReport | None:
        session = self.get(session_id)
        return self._report(session) if session else None

    def _ensure_session(self, session_id, source, paths, digest, parsed, preflight):
        existing = self.get(session_id)
        if existing:
            return existing
        session = {
            "session_id": session_id,
            "source": str(source)[:80],
            "source_path": str(paths[0]),
            "source_paths": [str(path) for path in paths],
            "source_digest": digest,
            "status": "pending",
            "created_at": _now(),
            "updated_at": _now(),
            "duration_ms": 0,
            "losses": preflight.losses,
            "malformed_source": preflight.malformed_source,
            "source_causes": dict(preflight.causes),
            "field_coverage": dict(preflight.field_coverage),
            "safepoint": "",
            "final_revision": 0,
            "cancel_requested": False,
            "terminal_cause": "",
            # The key is a digest, so the URL is kept alongside it: a list of
            # rejected rows is only reviewable if it names the rows.
            "rows": [
                {
                    "key": key,
                    "index": index,
                    "state": "pending",
                    "cause": "",
                    "url": str(getattr(bookmark, "url", "") or "")[:2048],
                }
                for index, (key, bookmark) in enumerate(parsed)
            ],
        }
        self._store.update(lambda doc: doc["sessions"].append(session) or doc)
        return session

    @staticmethod
    def _reset_failed(item):
        for row in item.get("rows", []):
            if row.get("state") == "failed":
                row.update(state="pending", cause="")
        item["status"] = "pending"
        item["terminal_cause"] = ""
        return item

    def _finalize(self, session_id, started, manager, on_progress):
        def mutate(item):
            states = [row.get("state") for row in item.get("rows", [])]
            if item.get("status") != "cancelled":
                item["status"] = "completed" if "failed" not in states and "pending" not in states else "attention"
                # Everything the parser found may have landed and the file can
                # still have been cut off. That is not a completed import of
                # that file, and calling it one is the failure this reports.
                if item.get("malformed_source") and item["status"] == "completed":
                    item["status"] = "attention"
                # A row in a state none of the counters recognize would be
                # invisible, and the import would report success while having
                # silently lost it. Say so instead.
                unknown = [state for state in states if state not in _COUNTED_ROW_STATES]
                if unknown:
                    item["status"] = "accounting_error"
                    item["terminal_cause"] = (
                        f"unaccounted row states: {sorted(set(map(str, unknown)))}"
                    )
            item["duration_ms"] = int(item.get("duration_ms", 0)) + round((time.monotonic() - started) * 1000)
            item["final_revision"] = int(getattr(manager.storage, "current_revision", lambda: 0)())
            return item
        self._update_session(session_id, mutate)
        report = self._report(self.get(session_id) or {})
        if on_progress:
            on_progress(report)
        return report

    def _update_session(self, session_id: str, mutator: Callable[[dict], Any]) -> None:
        def update(document):
            for item in document.get("sessions", []):
                if item.get("session_id") == session_id:
                    mutator(item)
                    item["updated_at"] = _now()
                    break
            return document
        self._store.update(update)

    @staticmethod
    def _importer_for_source(source: str):
        from bookmark_organizer_pro import importers_extra
        from bookmark_organizer_pro.importers import (
            BrowserProfileSessionImporter,
            FirefoxBookmarkBackupImporter,
            GenericFileSessionImporter,
            SavedPageImporter,
            ZoteroRDFSessionImporter,
        )

        normalized = str(source or "").lower()
        if normalized in {"generic-files", "genericfilesession"}:
            return GenericFileSessionImporter()
        if normalized.startswith("browserprofile:"):
            return BrowserProfileSessionImporter(normalized.split(":", 1)[1])

        classes = {
            cls.__name__.removesuffix("Importer").lower(): cls
            for cls in (
                importers_extra.PocketExportImporter,
                importers_extra.ReadwiseReaderCSVImporter,
                importers_extra.PinboardJSONImporter,
                importers_extra.InstapaperImporter,
                importers_extra.RedditSavedImporter,
                importers_extra.MatterImporter,
                importers_extra.WallabagJSONImporter,
                importers_extra.ArcBrowserImporter,
                importers_extra.EdgeCollectionsImporter,
                importers_extra.MappedCSVImporter,
                importers_extra.OmnivoreImporter,
                FirefoxBookmarkBackupImporter,
                ZoteroRDFSessionImporter,
                SavedPageImporter,
            )
        }
        importer_class = classes.get(normalized)
        if importer_class is None:
            raise RuntimeError(f"Retry is unavailable for import source {source!r}")
        return importer_class()

    @staticmethod
    def _report(session: dict[str, Any]) -> ImportSessionReport:
        rows = session.get("rows", [])
        states = [row.get("state", "pending") for row in rows]
        causes: dict[str, int] = {}
        for cause, count in (session.get("source_causes") or {}).items():
            causes[str(cause)] = max(1, int(count))
        for row in rows:
            cause = str(row.get("cause") or "").strip()
            if cause:
                causes[cause] = causes.get(cause, 0) + 1
        terminal = str(session.get("terminal_cause") or "").strip()
        if terminal:
            causes[terminal] = causes.get(terminal, 0) + 1
        return ImportSessionReport(
            session_id=str(session.get("session_id") or ""),
            source=str(session.get("source") or ""),
            source_digest=str(session.get("source_digest") or ""),
            status=str(session.get("status") or "unknown"),
            total=len(rows),
            added=states.count("completed"),
            duplicates=states.count("duplicate"),
            failed=states.count("failed"),
            losses=max(0, int(session.get("losses") or 0)),
            pending=states.count("pending"),
            duration_ms=max(0, int(session.get("duration_ms") or 0)),
            causes=causes,
            safepoint=str(session.get("safepoint") or ""),
            malformed_source=str(session.get("malformed_source") or ""),
            updated=states.count("updated"),
            merged=states.count("merged"),
            excluded=states.count("excluded"),
        )
