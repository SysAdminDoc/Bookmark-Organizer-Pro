"""Pre-operation snapshots for bulk AI actions.

Captures every field a batch AI operation can write before it runs, and
what it wrote once it ends, so an undo can put back only the fields nobody
has touched since. Snapshots auto-expire after 7 days.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bookmark_organizer_pro.constants import DATA_DIR
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.private_files import replace_with_retry

AI_SNAPSHOTS_DIR = DATA_DIR / "ai_snapshots"
EXPIRY_DAYS = 7

# Every field an assistant run can write.
SNAPSHOT_FIELDS = (
    "category", "parent_category", "tags", "ai_tags", "title", "description", "ai_confidence",
)


def _ensure_dir():
    AI_SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)


def _fields(bm) -> Dict:
    values = {}
    for name in SNAPSHOT_FIELDS:
        value = getattr(bm, name, None)
        values[name] = list(value) if isinstance(value, (list, tuple)) else value
    return values


def _write(path, data) -> None:
    fd, tmp = tempfile.mkstemp(dir=AI_SNAPSHOTS_DIR, suffix=".tmp", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        replace_with_retry(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def create_snapshot(operation: str, bookmarks) -> str:
    """Snapshot every field an AI batch can write, before it runs.

    Returns the snapshot ID (ISO timestamp slug).
    """
    _ensure_dir()
    _expire_old()

    snap_id = datetime.now().strftime("%Y%m%dT%H%M%S")
    records = [{"id": bm.id, **_fields(bm)} for bm in bookmarks]

    data = {
        "snapshot_id": snap_id,
        "operation": operation,
        "created_at": datetime.now().isoformat(),
        "bookmark_count": len(records),
        "bookmarks": records,
    }

    _write(AI_SNAPSHOTS_DIR / f"{snap_id}.json", data)
    log.info(f"AI snapshot created: {snap_id} ({len(records)} bookmarks, op={operation})")
    return snap_id


def record_snapshot_result(snap_id: str, bookmarks) -> bool:
    """Keep what the run wrote, so an undo can leave later edits alone."""
    data = load_snapshot(snap_id)
    if not data:
        return False
    after = {bm.id: _fields(bm) for bm in bookmarks}
    for record in data.get("bookmarks", []):
        if record.get("id") in after:
            record["after"] = after[record["id"]]
    try:
        _write(AI_SNAPSHOTS_DIR / f"{snap_id}.json", data)
    except OSError as exc:
        log.warning("Could not record the assistant result in snapshot %s: %s", snap_id, exc)
        return False
    return True


def list_snapshots() -> List[Dict]:
    """List available AI operation snapshots (newest first)."""
    _ensure_dir()
    results = []
    for path in sorted(AI_SNAPSHOTS_DIR.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            results.append({
                "snapshot_id": data.get("snapshot_id", path.stem),
                "operation": data.get("operation", ""),
                "created_at": data.get("created_at", ""),
                "bookmark_count": data.get("bookmark_count", 0),
            })
        except (OSError, json.JSONDecodeError):
            continue
    return results


def load_snapshot(snap_id: str) -> Optional[Dict]:
    """Load a snapshot by ID."""
    path = AI_SNAPSHOTS_DIR / f"{snap_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def restore_snapshot(snap_id: str, bookmark_manager) -> int:
    """Restore bookmarks to their pre-AI-operation state, in one save.

    When the snapshot knows what the run wrote, a field goes back only while
    it still holds that value, so a title edited after the run survives. An
    older snapshot without that record restores every field it holds.

    Returns the number of bookmarks restored.
    """
    data = load_snapshot(snap_id)
    if not data:
        return 0

    restored = 0
    batch = getattr(bookmark_manager, "batch", None)
    with batch() if callable(batch) else contextlib.nullcontext():
        for record in data.get("bookmarks", []):
            bm = bookmark_manager.get_bookmark(record["id"])
            if not bm:
                continue
            after = record.get("after")
            changes = {}
            for name in SNAPSHOT_FIELDS:
                if name not in record:
                    continue
                current = getattr(bm, name, None)
                if isinstance(current, tuple):
                    current = list(current)
                if after is not None and current != after.get(name):
                    continue
                if current != record[name]:
                    value = record[name]
                    changes[name] = list(value) if isinstance(value, list) else value
            if changes:
                bookmark_manager.update_bookmark(bm.id, **changes)
                restored += 1

    log.info(f"AI snapshot restored: {snap_id} ({restored} bookmarks)")
    return restored


def delete_snapshot(snap_id: str) -> bool:
    """Delete a snapshot file."""
    path = AI_SNAPSHOTS_DIR / f"{snap_id}.json"
    try:
        if path.exists():
            path.unlink()
            return True
    except OSError:
        pass
    return False


def _expire_old():
    """Remove snapshots older than EXPIRY_DAYS."""
    cutoff = datetime.now() - timedelta(days=EXPIRY_DAYS)
    for path in AI_SNAPSHOTS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            created = datetime.fromisoformat(data.get("created_at", ""))
            if created < cutoff:
                path.unlink()
                log.debug(f"Expired AI snapshot: {path.name}")
        except Exception:
            continue
