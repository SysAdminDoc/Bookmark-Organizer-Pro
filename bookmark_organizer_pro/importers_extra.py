"""Importers added in v6.0: Pocket export, Readwise Reader CSV,
Pinboard JSON, Instapaper CSV/HTML, Reddit Saved JSON.

Each importer takes a path and yields Bookmark objects (without IDs); the
caller is responsible for dedupe and persistence via BookmarkManager.
"""

from __future__ import annotations

import csv
import html as html_module
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator, List, Tuple

from bookmark_organizer_pro.importers import (
    SessionImportStats,
    _iter_csv_rows,
    raise_csv_field_limit,
)
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark


raise_csv_field_limit()

# Metadata JSON in a real export is a few megabytes; a zip declares the
# uncompressed size of each member, so an absurd one is refused before it is
# read into memory.
MAX_ARCHIVE_MEMBER_BYTES = 50_000_000


def _ts(value) -> str:
    if value is None:
        return ""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(int(value)).isoformat()
        return str(value)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
class PocketExportImporter:
    """Mozilla Pocket export (HTML, CSV or JSON).

    Pocket's last exports were CSV (``title,url,time_added,tags,status``, older
    files with a ``cursor`` column too) with tags joined by ``|``. Read as HTML
    they held no links, so a CSV export used to import nothing.
    """

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        suffix = p.suffix.lower()
        if suffix == ".json":
            return self._from_json(p)
        if suffix == ".csv":
            return self._from_csv(p)
        return self._from_html(p)

    def _from_csv(self, p: Path) -> Iterator[Bookmark]:
        out: List[Bookmark] = []
        with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in _iter_csv_rows(reader):
                row = {str(k or "").strip().lower(): v for k, v in row.items()}
                url = str(row.get("url") or "").strip()
                if not url:
                    continue
                tags = [t.strip() for t in re.split(r"[|,]", str(row.get("tags") or "")) if t.strip()]
                try:
                    out.append(Bookmark(
                        id=None,
                        url=url,
                        title=str(row.get("title") or "").strip() or url,
                        add_date=_ts(str(row.get("time_added") or "").strip() or None),
                        tags=tags,
                        source_file="pocket-export-csv",
                    ))
                except ValueError:
                    continue
        return iter(out)

    def _from_html(self, p: Path) -> Iterator[Bookmark]:
        try:
            from bs4 import BeautifulSoup
        except Exception:
            log.error("Pocket HTML import requires beautifulsoup4")
            return iter(())
        soup = BeautifulSoup(p.read_text(encoding="utf-8", errors="ignore"),
                             "html.parser")
        out: List[Bookmark] = []
        for a in soup.find_all("a"):
            url = (a.get("href") or "").strip()
            if not url:
                continue
            tags_attr = (a.get("tags") or "").strip()
            tags = [t.strip() for t in tags_attr.split(",") if t.strip()]
            try:
                bm = Bookmark(
                    id=None,
                    url=url,
                    title=html_module.unescape(a.get_text(strip=True) or url),
                    add_date=_ts(a.get("time_added") or a.get("add_date")),
                    tags=tags,
                    source_file="pocket-export",
                )
                out.append(bm)
            except ValueError:
                continue
        return iter(out)

    def _from_json(self, p: Path) -> Iterator[Bookmark]:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.error(f"Pocket JSON parse failed: {exc}")
            return iter(())
        items = data.get("list", data) if isinstance(data, dict) else data
        out: List[Bookmark] = []
        if isinstance(items, dict):
            items = items.values()
        for item in items if isinstance(items, Iterable) else []:
            if not isinstance(item, dict):
                continue
            url = item.get("resolved_url") or item.get("given_url") or ""
            if not url:
                continue
            tags = []
            t = item.get("tags")
            if isinstance(t, dict):
                tags = list(t.keys())
            elif isinstance(t, list):
                tags = [str(x) for x in t]
            try:
                out.append(Bookmark(
                    id=None, url=str(url),
                    title=str(item.get("resolved_title") or
                              item.get("given_title") or url),
                    add_date=_ts(item.get("time_added")),
                    tags=tags,
                    source_file="pocket-export-json",
                ))
            except ValueError:
                continue
        return iter(out)


# ---------------------------------------------------------------------------
class ReadwiseReaderCSVImporter:
    """Readwise Reader CSV export."""

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        out: List[Bookmark] = []
        with p.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in _iter_csv_rows(reader):
                url = (row.get("URL") or row.get("url") or "").strip()
                if not url:
                    continue
                tags_field = row.get("Tags") or row.get("tags") or ""
                tags = [t.strip() for t in re.split(r"[,;]", tags_field) if t.strip()]
                try:
                    out.append(Bookmark(
                        id=None, url=url,
                        title=row.get("Title") or row.get("title") or url,
                        description=row.get("Document note") or row.get("Note") or "",
                        category=row.get("Category") or "",
                        tags=tags,
                        add_date=row.get("Saved date") or row.get("created_at") or "",
                        source_file="readwise-reader-csv",
                    ))
                except ValueError:
                    continue
        return iter(out)


# ---------------------------------------------------------------------------
class MappedCSVImporter:
    """Any CSV export with a URL column.

    Column names vary by product, so headers are matched case-insensitively
    against known aliases and an explicit mapping can override them. This
    covers Markwise (``Title,URL,Main Category,Sub Category,Added At``),
    start.me, and Pinboard CSV without a bespoke importer for each.
    """

    ALIASES = {
        "url": ("url", "href", "link", "address"),
        "title": ("title", "name", "description"),
        "category": ("sub category", "subcategory", "category", "folder", "collection"),
        "parent_category": ("main category", "parent category", "group"),
        "tags": ("tags", "labels", "keywords"),
        "notes": ("notes", "note", "comment", "excerpt", "document note"),
        "add_date": ("added at", "saved date", "created_at", "created", "time_added", "date", "time"),
    }

    def __init__(self, mapping: dict | None = None):
        self.mapping = {k: str(v) for k, v in (mapping or {}).items() if v}
        self.stats = SessionImportStats()

    @classmethod
    def headers(cls, path: str) -> List[str]:
        """Read just the header row, for building a column mapping."""
        # utf-8-sig strips the BOM that Excel writes; without it the first
        # header becomes "﻿Title" and every title falls back to the URL.
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.reader(handle):
                return [str(cell).strip() for cell in row]
        return []

    @classmethod
    def suggest_mapping(cls, headers: Iterable[str]) -> dict:
        """Best-guess field -> column name from a header row."""
        lowered = {str(h).strip().lower(): str(h).strip() for h in headers if str(h).strip()}
        mapping = {}
        for field, aliases in cls.ALIASES.items():
            for alias in aliases:
                if alias in lowered:
                    mapping[field] = lowered[alias]
                    break
        return mapping

    def _value(self, row: dict, field: str) -> str:
        # Row keys are lower-cased, so an explicit mapping must be too.
        column = self.mapping.get(field, "").strip().lower()
        if column and column in row:
            return str(row.get(column) or "").strip()
        for alias in self.ALIASES.get(field, ()):
            if alias in row:
                return str(row.get(alias) or "").strip()
        return ""

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        out: List[Bookmark] = []
        with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle)
            for raw in _iter_csv_rows(reader, self.stats):
                row = {str(k or "").strip().lower(): (v or "") for k, v in raw.items()}
                url = self._value(row, "url")
                if not url:
                    self.stats.record("row has no URL column value")
                    continue
                if not url.startswith(("http://", "https://")):
                    self.stats.record("row URL was not http(s)")
                    continue
                # Pocket's CSV joins tags with "|".
                tags = [t.strip() for t in re.split(r"[,;|]", self._value(row, "tags")) if t.strip()]
                try:
                    out.append(Bookmark(
                        id=None,
                        url=url,
                        title=self._value(row, "title") or url,
                        category=self._value(row, "category"),
                        parent_category=self._value(row, "parent_category"),
                        tags=tags,
                        notes=self._value(row, "notes"),
                        add_date=self._value(row, "add_date"),
                        source_file="csv-import",
                    ))
                except ValueError as exc:
                    self.stats.record(f"invalid row: {str(exc)[:120]}")
        return iter(out)


# ---------------------------------------------------------------------------
class PinboardJSONImporter:
    """Pinboard `format=json` export."""

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return iter(())
        if not isinstance(data, list):
            return iter(())
        out: List[Bookmark] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            url = (item.get("href") or "").strip()
            if not url:
                continue
            tags_str = item.get("tags") or ""
            tags = [t.strip() for t in tags_str.split(" ") if t.strip()]
            try:
                out.append(Bookmark(
                    id=None, url=url,
                    title=item.get("description") or url,
                    description=item.get("extended") or "",
                    tags=tags,
                    add_date=item.get("time") or "",
                    source_file="pinboard-json",
                ))
            except ValueError:
                continue
        return iter(out)


# ---------------------------------------------------------------------------
class InstapaperImporter:
    """Instapaper CSV export (folder, URL, title, selection, timestamp)."""

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        out: List[Bookmark] = []
        with p.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            for row in _iter_csv_rows(reader):
                if len(row) < 2:
                    continue
                # Header detection
                if row[0].lower() == "url" or row[0].lower() == "folder":
                    continue
                # Layout: URL,Title,Selection,Folder,Timestamp
                if "://" in row[0]:
                    url = row[0]
                    title = row[1] if len(row) > 1 else url
                    folder = row[3] if len(row) > 3 else ""
                else:
                    folder = row[0]
                    url = row[1]
                    title = row[2] if len(row) > 2 else url
                if not url:
                    continue
                try:
                    out.append(Bookmark(
                        id=None, url=url, title=title or url,
                        category=folder or "",
                        source_file="instapaper-csv",
                    ))
                except ValueError:
                    continue
        return iter(out)


# ---------------------------------------------------------------------------
class RedditSavedImporter:
    """Reddit `saved.json` from Reddit data export."""

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return iter(())
        children = []
        if isinstance(data, dict):
            children = data.get("data", {}).get("children", []) or []
        elif isinstance(data, list):
            children = data
        out: List[Bookmark] = []
        for child in children:
            if not isinstance(child, dict):
                continue
            d = child.get("data") if "data" in child else child
            if not isinstance(d, dict):
                continue
            url = d.get("url") or d.get("link") or ""
            permalink = d.get("permalink") or ""
            if permalink and not url:
                url = "https://www.reddit.com" + permalink
            if not url:
                continue
            title = d.get("title") or d.get("link_title") or url
            subreddit = d.get("subreddit") or ""
            tags = ["reddit"]
            if subreddit:
                tags.append(f"r/{subreddit}")
            try:
                out.append(Bookmark(
                    id=None, url=url, title=title,
                    category=f"Reddit / {subreddit}" if subreddit else "Reddit",
                    tags=tags,
                    add_date=_ts(d.get("created_utc") or d.get("created")),
                    source_file="reddit-saved",
                ))
            except ValueError:
                continue
        return iter(out)


class MatterImporter:
    """Import from Matter app CSV export.

    Matter exports a CSV with columns: Title, URL, Author, Tags, Status,
    Highlight Count, Note Count, Date Saved. All fields are optional except URL.
    """

    @staticmethod
    def from_path(path: str) -> List[Bookmark]:
        bookmarks = []
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in _iter_csv_rows(reader):
                    url = (row.get("URL") or row.get("url") or "").strip()
                    if not url or not url.startswith(("http://", "https://")):
                        continue
                    title = (row.get("Title") or row.get("title") or url).strip()
                    tags_raw = row.get("Tags") or row.get("tags") or ""
                    tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
                    created = _ts(row.get("Date Saved") or row.get("date_saved") or "")
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=html_module.unescape(title),
                        tags=tags,
                        created_at=created,
                        source_file=str(path),
                    )
                    status = (row.get("Status") or "").strip().lower()
                    if status in ("queue", "later", "unread"):
                        bm.read_later = True
                    bookmarks.append(bm)
        except Exception as exc:
            log.error(f"Matter import failed: {exc}")
        return bookmarks


# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _UnreadableMember:
    """A metadata file that could not be parsed, reported instead of dropped."""

    error: str


class OmnivoreImporter:
    """Omnivore export: a directory or zip of ``metadata_*.json`` files.

    Omnivore shut down in November 2024 and its export became a common
    migration format, so accept the archive as downloaded rather than asking
    people to merge the per-batch metadata files by hand. Each file holds a
    list of entries with url, title, labels, savedAt, and a state field.
    """

    def __init__(self):
        self.stats = SessionImportStats()

    @staticmethod
    def _iter_documents(path: Path) -> Iterator[Tuple[str, object]]:
        if path.is_dir():
            for candidate in sorted(path.rglob("metadata_*.json")):
                try:
                    size = candidate.stat().st_size
                    if size > MAX_ARCHIVE_MEMBER_BYTES:
                        yield candidate.name, _UnreadableMember(
                            f"member is {size} bytes, over the "
                            f"{MAX_ARCHIVE_MEMBER_BYTES}-byte limit"
                        )
                        continue
                    # utf-8-sig so a BOM-prefixed export member still parses.
                    yield candidate.name, json.loads(candidate.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError) as exc:
                    yield candidate.name, _UnreadableMember(str(exc))
            return
        if path.suffix.lower() == ".zip":
            import zipfile

            try:
                with zipfile.ZipFile(path) as archive:
                    names = [n for n in archive.namelist()
                             if n.endswith(".json") and "metadata_" in Path(n).name]
                    for name in sorted(names):
                        try:
                            # A zip declares its uncompressed size, so check it
                            # before reading: a small archive can hold a
                            # highly compressible multi-gigabyte member.
                            declared = archive.getinfo(name).file_size
                            if declared > MAX_ARCHIVE_MEMBER_BYTES:
                                yield name, _UnreadableMember(
                                    f"member is {declared} bytes, over the "
                                    f"{MAX_ARCHIVE_MEMBER_BYTES}-byte limit"
                                )
                                continue
                            yield name, json.loads(archive.read(name).decode("utf-8-sig"))
                        except (KeyError, ValueError, UnicodeDecodeError) as exc:
                            yield name, _UnreadableMember(str(exc))
            except (OSError, zipfile.BadZipFile):
                return
            return
        try:
            size = path.stat().st_size
            if size > MAX_ARCHIVE_MEMBER_BYTES:
                yield path.name, _UnreadableMember(
                    f"member is {size} bytes, over the "
                    f"{MAX_ARCHIVE_MEMBER_BYTES}-byte limit"
                )
                return
            yield path.name, json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            yield path.name, _UnreadableMember(str(exc))

    @staticmethod
    def metadata_files(directory: str) -> List[str]:
        """List the metadata files inside an unpacked export directory."""
        root = Path(directory)
        if not root.is_dir():
            return []
        return [str(p) for p in sorted(root.rglob("metadata_*.json"))]

    def from_paths(self, paths: List[str]) -> Iterator[Bookmark]:
        return self._collect([Path(p) for p in paths])

    def from_path(self, path: str) -> Iterator[Bookmark]:
        return self._collect([Path(path)])

    def _collect(self, sources: List[Path]) -> Iterator[Bookmark]:
        out: List[Bookmark] = []
        seen: set = set()
        for source in sources:
            if not source.exists():
                continue
            self._collect_one(source, out, seen)
        return iter(out)

    def _collect_one(self, source: Path, out: List[Bookmark], seen: set) -> None:
        for _name, document in self._iter_documents(source):
            if isinstance(document, _UnreadableMember):
                self.stats.record(f"metadata file could not be parsed: {document.error[:120]}")
                continue
            entries = document if isinstance(document, list) else []
            if isinstance(document, dict):
                for key in ("items", "data", "articles"):
                    if isinstance(document.get(key), list):
                        entries = document[key]
                        break
            for item in entries:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                if not url or not url.startswith(("http://", "https://")):
                    if url:
                        self.stats.record("entry URL was not http(s)")
                    continue
                if url in seen:
                    continue
                seen.add(url)
                labels = []
                for label in (item.get("labels") or []):
                    if isinstance(label, dict):
                        name = str(label.get("name") or "").strip()
                    else:
                        name = str(label or "").strip()
                    if name:
                        labels.append(name)
                state = str(item.get("state") or "").strip().upper()
                try:
                    bookmark = Bookmark(
                        id=None,
                        url=url,
                        title=str(item.get("title") or url),
                        description=str(item.get("description") or ""),
                        notes=str(item.get("note") or ""),
                        tags=labels,
                        add_date=_ts(item.get("savedAt") or item.get("createdAt")),
                        source_file="omnivore",
                    )
                except ValueError as exc:
                    self.stats.record(f"invalid entry: {str(exc)[:120]}")
                    continue
                if state in {"SUCCEEDED", "SAVED", "ACTIVE", ""}:
                    bookmark.read_later = True
                if state == "ARCHIVED":
                    # Archived means read and filed away, which is distinct from
                    # never having been saved to the queue at all.
                    bookmark.read_later = False
                    bookmark.is_archived = True
                out.append(bookmark)


# ---------------------------------------------------------------------------
class WallabagJSONImporter:
    """Wallabag JSON export.

    Wallabag exports entries as a JSON array. Each entry has: title, url,
    content, is_archived, is_starred, tags (list of {label, slug}),
    created_at, updated_at, reading_time, domain_name, etc.
    Maps is_starred to pinned.
    """

    def from_path(self, path: str) -> Iterator[Bookmark]:
        p = Path(path)
        if not p.exists():
            return iter(())
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return iter(())
        if not isinstance(data, list):
            return iter(())
        out: List[Bookmark] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            url = (item.get("url") or "").strip()
            if not url or not url.startswith(("http://", "https://")):
                continue
            tags = []
            for tag_obj in (item.get("tags") or []):
                label = ""
                if isinstance(tag_obj, dict):
                    label = (tag_obj.get("label") or tag_obj.get("slug") or "").strip()
                elif isinstance(tag_obj, str):
                    label = tag_obj.strip()
                if label:
                    tags.append(label)
            bm = Bookmark(
                id=None,
                url=url,
                title=html_module.unescape(item.get("title") or url),
                description=item.get("preview_picture") or "",
                tags=tags,
                created_at=item.get("created_at") or "",
                source_file="wallabag-json",
            )
            if item.get("is_starred"):
                bm.is_pinned = True
            out.append(bm)
        return iter(out)


# ---------------------------------------------------------------------------
ARC_SIDEBAR_FILE = "StorableSidebar.json"


def arc_sidebar_candidates(local_appdata: str | Path | None = None,
                           home: str | Path | None = None) -> List[Path]:
    """Arc sidebar files on this computer, newest first.

    Windows keeps the file in the Store package folder
    ``%LOCALAPPDATA%\\Packages\\TheBrowserCompany.Arc_<id>\\LocalCache\\Local\\Arc``,
    macOS in ``~/Library/Application Support/Arc``.
    """
    import os

    found: List[Path] = []
    appdata = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    if appdata:
        packages = Path(appdata) / "Packages"
        try:
            found.extend(
                package / "LocalCache" / "Local" / "Arc" / ARC_SIDEBAR_FILE
                for package in packages.glob("TheBrowserCompany.Arc_*")
            )
        except OSError:
            pass
    home_dir = Path(home) if home is not None else Path.home()
    found.append(home_dir / "Library" / "Application Support" / "Arc" / ARC_SIDEBAR_FILE)

    existing = []
    for path in found:
        try:
            if path.is_file():
                existing.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _mtime, path in sorted(existing, key=lambda pair: pair[0], reverse=True)]


def _arc_pairs(values) -> List[Tuple[str, dict]]:
    """Read one of Arc's Swift dictionaries as (id, object) pairs.

    Swift encodes a dictionary as a flat list that alternates keys and values,
    some builds write a plain list of objects, and the last key can be left
    without a value. All three shapes, and a real JSON object, are accepted.
    """
    if isinstance(values, dict):
        return [(str(key), value) for key, value in values.items() if isinstance(value, dict)]
    if not isinstance(values, list):
        return []
    pairs: List[Tuple[str, dict]] = []
    pending = ""
    for value in values:
        if isinstance(value, dict):
            pairs.append((str(value.get("id") or pending), value))
            pending = ""
        elif isinstance(value, str):
            pending = value
    return pairs


def _arc_space_roots(space: dict) -> dict:
    """Map a space's root container IDs to "pinned" or "unpinned" (Today)."""
    roots: dict = {}
    for key in ("newContainerIDs", "containerIDs"):
        values = space.get(key)
        if not isinstance(values, list):
            continue
        for marker, value in zip(values[::2], values[1::2]):
            role = next(iter(marker), "") if isinstance(marker, dict) else str(marker)
            if isinstance(value, str) and role in {"pinned", "unpinned"}:
                roots.setdefault(value, role)
    return roots


def _arc_created_at(value) -> str:
    """Arc's ``createdAt``: Unix seconds or milliseconds, or Apple's 2001 epoch."""
    from bookmark_organizer_pro.importers import local_import_date

    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if 4e8 <= number < 1e9:
        number += 978_307_200
    return local_import_date(int(number))


class ArcBrowserImporter:
    """Arc Browser sidebar file (StorableSidebar.json).

    The file is a Swift object graph, not a bookmark list. ``sidebar.containers``
    holds a ``{"global": {}}`` marker and the container that matters, whose
    ``spaces`` and ``items`` are Swift dictionaries. A space names its Pinned
    and Today roots; every item points at its parent with ``parentID`` and
    lists its children in ``childrenIds``. A tab keeps its address in
    ``data.tab.savedURL``. Each link is filed under its space and folders.
    """

    #: Category for a link whose root is not one of the file's spaces.
    FALLBACK_CATEGORY = "Imported from Arc"
    _MAX_DEPTH = 64

    def __init__(self):
        self.stats = SessionImportStats()

    def from_path(self, path: str) -> Iterator[Bookmark]:
        self.stats = SessionImportStats()
        p = Path(path)
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise ValueError(f"Arc sidebar file was not found: {p}") from None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"{p.name} could not be read as JSON: {str(exc)[:160]}") from None

        sidebar = data.get("sidebar") if isinstance(data, dict) else None
        containers = sidebar.get("containers") if isinstance(sidebar, dict) else None
        containers = [
            container for container in (containers if isinstance(containers, list) else [])
            if isinstance(container, dict) and ("items" in container or "spaces" in container)
        ]
        if not containers:
            raise ValueError(
                f"{p.name} has no Arc sidebar in it (no sidebar.containers with spaces and items). "
                f"Choose the {ARC_SIDEBAR_FILE} file from Arc's folder."
            )

        out: List[Bookmark] = []
        for container in containers:
            out.extend(self._container_links(container))
        if not out:
            detail = next(iter(self.stats.causes), "the sidebar holds no saved tabs")
            raise ValueError(f"No links were found in {p.name} ({detail}); nothing was imported")
        return iter(out)

    def _container_links(self, container: dict) -> List[Bookmark]:
        roots: dict = {}
        unnamed = 0
        for space_id, space in _arc_pairs(container.get("spaces")):
            title = str(space.get("title") or "").strip()
            if not title:
                unnamed += 1
                title = f"Space {unnamed}"
            for root_id, role in _arc_space_roots(space).items():
                roots.setdefault(root_id, title if role == "pinned" else f"{title} / Today")

        items = {item_id: item for item_id, item in _arc_pairs(container.get("items")) if item_id}
        parents: dict = {}
        for item_id, item in items.items():
            children = item.get("childrenIds")
            for child in children if isinstance(children, list) else []:
                if isinstance(child, str):
                    parents.setdefault(child, item_id)

        out: List[Bookmark] = []
        for item_id, item in items.items():
            payload = item.get("data")
            tab = payload.get("tab") if isinstance(payload, dict) else None
            if not isinstance(tab, dict):
                continue
            url = str(tab.get("savedURL") or "").strip()
            if not url.startswith(("http://", "https://")):
                self.stats.record("Arc tab was not a web page (empty, arc:// or a browser page)")
                continue
            title = str(item.get("title") or tab.get("savedTitle") or "").strip()
            bookmark = Bookmark(
                id=None,
                url=url,
                title=html_module.unescape(title or url),
                category=self._category(item_id, items, parents, roots),
                source_file="arc-browser",
            )
            created = _arc_created_at(item.get("createdAt"))
            if created:
                bookmark.created_at = created
                bookmark.modified_at = created
            out.append(bookmark)
        return out

    def _category(self, item_id: str, items: dict, parents: dict, roots: dict) -> str:
        folders: List[str] = []
        space = ""
        seen = {item_id}
        current = item_id
        for _depth in range(self._MAX_DEPTH):
            item = items.get(current) or {}
            parent = str(item.get("parentID") or parents.get(current) or "")
            if not parent or parent in seen:
                break
            if parent in roots:
                space = roots[parent]
                break
            seen.add(parent)
            node = items.get(parent)
            if node is None:
                break
            payload = node.get("data")
            if isinstance(payload, dict) and "itemContainer" in payload:
                break
            name = str(node.get("title") or "").strip()
            if name:
                folders.insert(0, html_module.unescape(name))
            current = parent
        return " / ".join([space or self.FALLBACK_CATEGORY, *folders])


# ---------------------------------------------------------------------------
#: Tables the Collections database has to hold for this reader to trust it.
_EDGE_COLLECTIONS_TABLES = frozenset({"collections", "items", "collections_items_relationship"})


def _edge_item_url(source, remote_url) -> str:
    """The page address of a Collections item, or "" for a note or an image.

    ``items.source`` is a small JSON blob carrying the page's ``url``.
    """
    if isinstance(source, (bytes, bytearray, memoryview)):
        source = bytes(source).decode("utf-8", "replace")
    text = str(source or "").strip().lstrip("\ufeff")
    url = ""
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            url = str(data.get("url") or "").strip()
    elif text.startswith(("http://", "https://")):
        url = text
    if not url.startswith(("http://", "https://")):
        remote = str(remote_url or "").strip()
        url = remote if remote.startswith(("http://", "https://")) else ""
    return url


class EdgeCollectionsImporter:
    """Microsoft Edge Collections, read from the ``collectionsSQLite`` database.

    Edge 149 removed the Collections panel but left the database in every
    profile. Each file is copied first and only the copy is opened, read-only,
    so Edge's file is never locked or changed. Every collection becomes a
    category, its saved pages land there in their saved order, and the notes
    typed under a page (the ``comments`` table) are carried into its notes.
    Items marked for deletion are left out. A typed note or an image has no
    page address, so it is counted as a loss with that reason.
    """

    FALLBACK_CATEGORY = "Edge Collection"

    def __init__(self):
        self.stats = SessionImportStats()

    def from_path(self, path: str) -> List[Bookmark]:
        return self.from_paths([path])

    def from_paths(self, paths: Iterable[str]) -> List[Bookmark]:
        self.stats = SessionImportStats()
        out: List[Bookmark] = []
        for value in paths:
            out.extend(self._read_database(Path(value)))
        if not out:
            detail = next(iter(self.stats.causes), "the collections hold no saved pages")
            raise ValueError(f"No saved pages were found in Edge Collections ({detail}); nothing was imported")
        return out

    def _read_database(self, path: Path) -> List[Bookmark]:
        import shutil
        import sqlite3
        import tempfile

        from bookmark_organizer_pro.constants import DATA_DIR
        from bookmark_organizer_pro.importers import local_import_date

        if not path.is_file():
            raise ValueError(f"Edge Collections database was not found: {path}")
        profile = path.parent.parent.name or "Edge"
        with tempfile.TemporaryDirectory(prefix="edge_collections_", dir=DATA_DIR,
                                         ignore_cleanup_errors=True) as folder:
            copy = Path(folder) / "collectionsSQLite"
            try:
                shutil.copy2(path, copy)
                for suffix in ("-wal", "-journal"):
                    sidecar = path.with_name(path.name + suffix)
                    if sidecar.is_file():
                        shutil.copy2(sidecar, copy.with_name(copy.name + suffix))
            except OSError as exc:
                raise ValueError(f"Edge Collections database could not be copied from {path}: {exc}") from None
            conn = None
            try:
                conn = sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                missing = sorted(_EDGE_COLLECTIONS_TABLES - tables)
                if missing:
                    raise ValueError(
                        f"{path.name} in {profile} is not an Edge Collections database "
                        f"(missing tables: {', '.join(missing)})"
                    )
                comments: dict = {}
                if "comments" in tables:
                    for item_id, text in conn.execute("SELECT parent_id, text FROM comments"):
                        if str(text or "").strip():
                            comments.setdefault(item_id, []).append(str(text).strip())
                rows = conn.execute(
                    """
                    SELECT c.title, i.id, i.title, i.source, i.remote_url, i.date_created, i.date_modified
                    FROM collections c
                    JOIN collections_items_relationship r ON r.parent_id = c.id
                    JOIN items i ON i.id = r.item_id
                    WHERE COALESCE(c.is_marked_for_deletion, 0) = 0
                      AND COALESCE(i.is_marked_for_deletion, 0) = 0
                    ORDER BY c.position, r.position
                    """
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                raise ValueError(
                    f"{path.name} in {profile} could not be read as an Edge Collections database: {exc}"
                ) from None
            finally:
                if conn is not None:
                    conn.close()

        out: List[Bookmark] = []
        for collection, item_id, title, source, remote_url, created, modified in rows:
            url = _edge_item_url(source, remote_url)
            if not url:
                self.stats.record("Collections item with no web address (a typed note or an image)")
                continue
            bookmark = Bookmark(
                id=None,
                url=url,
                title=str(title or "").strip() or url,
                category=str(collection or "").strip() or self.FALLBACK_CATEGORY,
                notes="\n\n".join(comments.get(item_id, [])),
                source_file=f"edge-collections:{profile}",
            )
            created_at = local_import_date(created)
            if created_at:
                bookmark.created_at = created_at
                bookmark.modified_at = local_import_date(modified) or created_at
            out.append(bookmark)
        return out


def import_into(manager, importer, path: str, **choices) -> Tuple[int, int]:
    """Run an importer through a durable, resumable import session.

    ``choices`` are ``duplicate_policy`` and ``folders`` for
    ``ImportSessionManager.run``. Returns (added, duplicates).
    """
    from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

    source = importer.__class__.__name__.removesuffix("Importer").lower()
    sessions = ImportSessionManager()
    report = sessions.run(manager, importer, path, source=source, **choices)
    importer.last_session_report = report
    return report.added, report.duplicates
