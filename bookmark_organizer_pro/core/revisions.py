"""Keep revision numbers moving forward when an older file is put back.

The desktop, the CLI, the MCP server and the local API each hold the library
in memory and decide whether to reload by comparing the stored revision with
the one they last saw. A save is refused only when those two differ. Restoring
a backup puts an older file back, and with it an older number, so a few saves
later the number can match what a program that missed the restore last saw.
That program then saves its stale copy over the restore without any error.

Writing the restored file at one above both the number it replaces and its
own keeps every program that missed the restore reloading first. Old backups
need no migration, since the number is set when they are put back.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

SQLITE_HEADER = b"SQLite format 3\x00"


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    except OSError:
        return False


def _as_revision(value) -> int:
    try:
        revision = int(value)
    except (TypeError, ValueError):
        return 0
    return max(revision, 0)


def read_revision(path: str | Path) -> int:
    """The revision a library or document file holds, or 0 when it holds none."""
    path = Path(path)
    if not path.is_file():
        return 0
    if _is_sqlite(path):
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                row = conn.execute("SELECT value FROM metadata WHERE key = 'revision'").fetchone()
        except sqlite3.Error:
            return 0
        return _as_revision(row[0]) if row else 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return 0
    return _as_revision(raw.get("revision")) if isinstance(raw, dict) else 0


def advance_revision(path: str | Path, floor: int, *, library: bool = False) -> int | None:
    """Set the file's revision to one above both ``floor`` and its own.

    ``library`` marks the bookmark library itself, which may be an old bare
    array or an object saved before it carried a revision. Any other JSON file
    is changed only when it already carries a revision. Returns the new
    revision, or None when the file has no revision to move.
    """
    path = Path(path)
    if not path.is_file():
        return None
    if _is_sqlite(path):
        return _advance_sqlite(path, floor) if library else None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if isinstance(raw, list) and library:
        revision = _as_revision(floor) + 1
        # Schema 1 is the first that wraps the array, and loading migrates on.
        raw = {"version": 1, "revision": revision, "metadata": {"count": len(raw)}, "data": raw}
    elif isinstance(raw, dict) and (library or isinstance(raw.get("revision"), int)):
        revision = max(_as_revision(floor), _as_revision(raw.get("revision"))) + 1
        raw["revision"] = revision
    else:
        return None
    _write_json(path, raw)
    return revision


def _advance_sqlite(path: Path, floor: int) -> int:
    with closing(sqlite3.connect(path)) as conn:
        row = conn.execute("SELECT value FROM metadata WHERE key = 'revision'").fetchone()
        revision = max(_as_revision(floor), _as_revision(row[0]) if row else 0) + 1
        conn.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES('revision', ?)",
            (str(revision),),
        )
        conn.commit()
        # Fold the change into the file itself, so a copy of it is complete.
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return revision


def _write_json(path: Path, payload) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise
