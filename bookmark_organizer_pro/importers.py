"""Importers for various bookmark formats and services.

Supports: Chrome/Edge/Brave, Firefox, Pocket, Raindrop.io, OPML, OneTab,
Netscape/Mozilla HTML, plain text URLs.
"""

import csv
import html as html_module
import json
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
try:
    from defusedxml import ElementTree as _safe_ET
except ImportError:  # pragma: no cover - defusedxml is a declared dependency
    # Do NOT silently alias to the stdlib parser: it processes DTDs/external
    # entities (XXE, billion-laughs). Refuse safe-XML parsing; the OPML path
    # has a regex fallback that does no entity expansion.
    _safe_ET = None
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .constants import DATA_DIR, IS_WINDOWS, IS_MAC
from .logging_config import log
from .models import Bookmark

from .utils import xml_safe_text

# Python caps a CSV field at 131,072 characters and raises `csv.Error` for
# anything longer, which aborts the whole file rather than one row. Real
# exports embed article text in a cell (Readwise "Document note", Instapaper
# "Selection"), so the ceiling is raised once for every importer.
MAX_CSV_FIELD_CHARS = 50_000_000


def raise_csv_field_limit(limit: int = MAX_CSV_FIELD_CHARS) -> int:
    """Raise the CSV field ceiling as far as this platform allows."""
    while limit > 131_072:
        try:
            csv.field_size_limit(limit)
            return limit
        except OverflowError:
            limit //= 2
    return csv.field_size_limit()


raise_csv_field_limit()


def _iter_csv_rows(reader, stats=None):
    """Yield CSV rows, reporting a malformed file instead of raising.

    `csv.Error` leaves the reader's state undefined, so the file stops here
    rather than being retried row by row; the rows already parsed are kept and
    the loss is recorded for the import report.
    """
    while True:
        try:
            yield next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            if stats is not None:
                stats.record(f"CSV could not be read past this row: {str(exc)[:120]}")
            else:
                log.warning(f"CSV import stopped early: {exc}")
            return


def _decode(text: str) -> str:
    """Decode HTML entities in text. Safe for None/empty."""
    if not text:
        return text or ""
    return html_module.unescape(text)


def _escape_attr(text: str) -> str:
    """Escape text for XML/HTML attributes (strips XML-illegal control chars)."""
    return html_module.escape(xml_safe_text(text), quote=True)


def _is_supported_web_url(url: str) -> bool:
    """Return True for importable http(s) URLs with a real host."""
    if not isinstance(url, str):
        return False
    value = url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        return False
    try:
        parsed = urlparse(value)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


def _dedup_bookmarks(bookmarks: List[Bookmark]) -> List[Bookmark]:
    """Remove intra-file duplicates by normalized URL, keeping the first occurrence."""
    seen: set = set()
    out: List[Bookmark] = []
    for bm in bookmarks:
        key = bm.url.strip().lower().rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(bm)
    return out


def _firefox_timestamp(value) -> str:
    """Convert Firefox backup timestamps to ISO when possible."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    try:
        if number > 10_000_000_000_000:
            return datetime.fromtimestamp(number / 1_000_000).isoformat()
        if number > 10_000_000_000:
            return datetime.fromtimestamp(number / 1_000).isoformat()
        return datetime.fromtimestamp(number).isoformat()
    except Exception:
        return ""


def _netscape_created_at(timestamp: int) -> str:
    """ISO local time for a Netscape ADD_DATE, tolerating pre-epoch values.

    ``datetime.fromtimestamp`` raises ``OSError`` on Windows whenever the value
    lands before 1970 in local time, and real browser exports carry
    ``ADD_DATE="1"``. Keep local time for every ordinary value so imported dates
    stay consistent with the rest of the app, and only fall back to epoch plus
    offset for the values the platform refuses, where losing the date entirely
    is the worse answer.
    """
    try:
        return datetime.fromtimestamp(timestamp).isoformat()
    except (OSError, OverflowError, ValueError):
        return (datetime(1970, 1, 1) + timedelta(seconds=timestamp)).isoformat()


def netscape_timestamp(value) -> str:
    """Epoch seconds for a stored date, or "" when it isn't a date.

    The inverse of ``_netscape_created_at``: a date written with this reads back
    as the same local time. Windows refuses to convert dates around 1970, so
    each way of counting is checked against the reader before it is used.
    """
    text = str(value or "").strip()
    if re.fullmatch(r"-?\d{1,12}", text):
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00")).replace(microsecond=0)
    except ValueError:
        return ""
    if moment.tzinfo is not None:
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        return str(int((moment - epoch).total_seconds()))
    offset = int((moment - datetime(1970, 1, 1)).total_seconds())
    candidates = [offset + time.timezone, offset]
    try:
        candidates.insert(0, int(moment.timestamp()))
    except (OSError, OverflowError, ValueError):
        pass
    wanted = moment.isoformat()
    return str(next(
        (stamp for stamp in candidates if _netscape_created_at(stamp) == wanted),
        candidates[0],
    ))


#: Seconds from Chrome's epoch (1601-01-01 UTC) to the Unix epoch.
_CHROME_EPOCH_OFFSET_SECONDS = 11_644_473_600

#: How far past the clock a source date may sit before it is read as damage (a
#: millisecond count stored as seconds, a placeholder year) rather than a date.
_FUTURE_DATE_SLACK = timedelta(days=1)


def local_import_date(value, *, now: datetime = None) -> str:
    """A source date in the one form the library stores: naive local ISO time.

    The app stamps its own rows with local time, so a date read as UTC (a
    trailing Z, an offset, Chrome's 1601 epoch) sorts hours away from a row
    saved at the same moment. Epoch numbers in seconds, milliseconds or
    microseconds, ISO text with or without an offset and RFC 2822 text all
    arrive here. Anything that is not a date, or lies in the future, gives "".
    """
    if value is None or isinstance(value, bool):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    moment = None
    if re.fullmatch(r"-?\d{1,19}(?:\.\d+)?", text):
        number = float(text)
        if abs(number) >= 1e14:
            number /= 1_000_000
        elif abs(number) >= 1e11:
            number /= 1_000
        try:
            moment = datetime.fromisoformat(_netscape_created_at(int(number)))
        except (OverflowError, ValueError):
            return ""
    else:
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            from email.utils import parsedate_to_datetime

            try:
                moment = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError):
                return ""
        if moment.tzinfo is not None:
            epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
            try:
                moment = datetime.fromisoformat(
                    _netscape_created_at(int((moment - epoch).total_seconds()))
                )
            except (OverflowError, ValueError):
                return ""
    if moment > (now or datetime.now()) + _FUTURE_DATE_SLACK:
        return ""
    return moment.isoformat()


def normalize_import_dates(bookmark, *, now: datetime = None) -> None:
    """Put every date an importer set on ``bookmark`` into local time.

    A missing, unreadable or future creation date becomes the import time, so a
    damaged stamp can't pin a row to the top of a date sort forever.
    """
    now = now or datetime.now()
    bookmark.created_at = local_import_date(bookmark.created_at, now=now) or now.isoformat()
    bookmark.modified_at = local_import_date(bookmark.modified_at, now=now) or bookmark.created_at
    if str(getattr(bookmark, "add_date", "") or "").strip():
        bookmark.add_date = local_import_date(bookmark.add_date, now=now)


#: Sentence punctuation that ends a URL written in prose but is never the last
#: character of the address itself.
_URL_TAIL_PUNCTUATION = ".,;:!?'\"*"
_URL_CLOSERS = {")": "(", "]": "[", "}": "{", ">": "<"}


def trim_url_tail(url: str) -> str:
    """Drop what a sentence put after a URL: punctuation and unpaired brackets.

    "(see https://example.com/a_(b))." keeps the "(b)" that belongs to the
    address and loses the closing bracket and full stop that belong to the
    sentence.
    """
    value = str(url or "").strip()
    while value:
        last = value[-1]
        opener = _URL_CLOSERS.get(last)
        if last in _URL_TAIL_PUNCTUATION or (
            opener and value.count(last) > value.count(opener)
        ):
            value = value[:-1]
            continue
        break
    return value


#: Opens the comment this app writes near the top of its own HTML exports.
NATIVE_EXPORT_MARKER = "<!-- Exported by Bookmark Organizer Pro"

_NATIVE_EXTRA_KEYS = ("categories", "tags", "highlights", "reading_progress")


def native_library_extras(data) -> Dict:
    """What one of this app's own JSON exports carries besides bookmark rows.

    Other tools use keys such as "tags" and "categories" for shapes of their
    own, so only a file this app wrote qualifies. Highlights and reading
    positions name bookmarks by exported ID; ``urls`` says which address each ID
    stood for, since the ID can differ in the library that reads the file.
    """
    if not isinstance(data, dict) or "app_version" not in data:
        return {}
    extras = {key: data[key] for key in _NATIVE_EXTRA_KEYS if data.get(key)}
    rows = data.get("bookmarks")
    if extras and isinstance(rows, list):
        extras["urls"] = {
            str(row.get("id")): str(row.get("url") or "")
            for row in rows
            if isinstance(row, dict)
        }
    return extras


def _bookmark_url_key(url: str) -> str:
    return str(url or "").strip().lower().rstrip("/")


@dataclass
class FirefoxBackupImportStats:
    total_nodes: int = 0
    bookmarks_seen: int = 0
    imported: int = 0
    skipped_missing_url: int = 0
    skipped_invalid_url: int = 0
    tag_references: int = 0
    malformed: int = 0

    @property
    def skipped(self) -> int:
        return self.skipped_missing_url + self.skipped_invalid_url + self.malformed


@dataclass
class SessionImportStats:
    """Parse losses that the durable import-session UI can surface."""

    skipped: int = 0
    causes: Dict[str, int] = None
    #: Set when the file itself is damaged rather than a record being bad. A
    #: truncated export parses into fewer records with no error at all, which
    #: is how a partial import gets reported as a complete one.
    malformed_source: str = ""
    #: What the app's own exports carry besides bookmark rows, one entry per
    #: file, for ``BookmarkManager.import_library_extras``.
    library_extras: List[Dict] = None

    def __post_init__(self):
        if self.causes is None:
            self.causes = {}
        if self.library_extras is None:
            self.library_extras = []

    def record(self, cause: str, count: int = 1) -> None:
        count = max(1, int(count))
        self.skipped += count
        self.causes[cause] = self.causes.get(cause, 0) + count

    def record_malformed(self, detail: str) -> None:
        """Note that the source file is damaged. Not a record count."""
        detail = str(detail or "").strip()[:300]
        if detail and detail not in self.malformed_source:
            self.malformed_source = (
                f"{self.malformed_source}; {detail}" if self.malformed_source else detail
            )


class FirefoxBookmarkBackupImporter:
    """Import Firefox bookmark backup JSON trees from bookmarkbackups."""

    MAX_BYTES = 250_000_000

    def __init__(self):
        self.stats = FirefoxBackupImportStats()

    @staticmethod
    def looks_like_backup(path: str) -> bool:
        try:
            data = FirefoxBookmarkBackupImporter._load_json(Path(path))
        except Exception:
            return False
        return isinstance(data, dict) and FirefoxBookmarkBackupImporter._looks_like_node(data)

    @staticmethod
    def import_from_json(filepath: str) -> List[Bookmark]:
        return FirefoxBookmarkBackupImporter().from_path(filepath)

    def from_path(self, path: str) -> List[Bookmark]:
        self.stats = FirefoxBackupImportStats()
        try:
            data = self._load_json(Path(path))
        except Exception as exc:
            self.stats.malformed = 1
            log.error(f"Error importing Firefox bookmark backup: {exc}")
            return []
        if not isinstance(data, dict) or not self._looks_like_node(data):
            self.stats.malformed = 1
            log.error(f"Invalid Firefox bookmark backup structure: {path}")
            return []

        tag_map = self._collect_tag_map(data)
        bookmarks: List[Bookmark] = []
        self._walk(data, [], tag_map, bookmarks, in_tags_root=False)
        return _dedup_bookmarks(bookmarks)

    @staticmethod
    def _load_json(path: Path):
        if not path.exists() or path.stat().st_size > FirefoxBookmarkBackupImporter.MAX_BYTES:
            raise ValueError("backup file is missing or too large")
        raw = path.read_bytes()
        if raw.startswith(b"mozLz40\0"):
            try:
                import lz4.block
            except Exception as exc:
                raise ValueError("Firefox .jsonlz4 import requires the lz4 package") from exc
            raw = lz4.block.decompress(raw[8:])
        return json.loads(raw.decode("utf-8-sig"))

    @staticmethod
    def _looks_like_node(data: dict) -> bool:
        return (
            "children" in data
            or data.get("root") in {"placesRoot", "bookmarksMenuFolder", "toolbarFolder", "unfiledBookmarksFolder"}
            or data.get("typeCode") in {1, 2, 3}
        )

    @staticmethod
    def _is_folder(node: dict) -> bool:
        node_type = str(node.get("type") or "").lower()
        return node.get("typeCode") == 2 or "container" in node_type or isinstance(node.get("children"), list)

    @staticmethod
    def _is_bookmark(node: dict) -> bool:
        node_type = str(node.get("type") or "").lower()
        return node.get("typeCode") == 1 or node_type == "text/x-moz-place" or "uri" in node

    @staticmethod
    def _is_tags_root(node: dict) -> bool:
        return node.get("root") == "tagsFolder" or str(node.get("title") or "").strip().lower() == "tags"

    def _collect_tag_map(self, root: dict) -> Dict[str, List[str]]:
        tag_map: Dict[str, List[str]] = {}

        def add_tag(url: str, tag: str) -> None:
            key = _bookmark_url_key(url)
            tag = str(tag or "").strip()
            if not key or not tag:
                return
            values = tag_map.setdefault(key, [])
            if tag.lower() not in {existing.lower() for existing in values}:
                values.append(tag)

        def walk_tags(node: dict, active_tag: str = "") -> None:
            if not isinstance(node, dict):
                return
            if self._is_folder(node):
                tag_name = str(node.get("title") or active_tag).strip()
                for child in node.get("children", []) or []:
                    if isinstance(child, dict):
                        walk_tags(child, tag_name)
                return
            if self._is_bookmark(node):
                self.stats.tag_references += 1
                add_tag(str(node.get("uri") or node.get("url") or ""), active_tag)

        def find_tags(node: dict) -> None:
            if not isinstance(node, dict):
                return
            if self._is_tags_root(node):
                for child in node.get("children", []) or []:
                    if isinstance(child, dict):
                        walk_tags(child)
                return
            for child in node.get("children", []) or []:
                if isinstance(child, dict):
                    find_tags(child)

        find_tags(root)
        return tag_map

    def _walk(
        self,
        node: dict,
        path: List[str],
        tag_map: Dict[str, List[str]],
        out: List[Bookmark],
        in_tags_root: bool,
    ) -> None:
        if not isinstance(node, dict):
            return
        self.stats.total_nodes += 1
        if self._is_tags_root(node):
            in_tags_root = True

        if self._is_bookmark(node):
            if in_tags_root:
                return
            self.stats.bookmarks_seen += 1
            url = str(node.get("uri") or node.get("url") or "").strip()
            if not url:
                self.stats.skipped_missing_url += 1
                return
            if not _is_supported_web_url(url):
                self.stats.skipped_invalid_url += 1
                return
            title = _decode(str(node.get("title") or url)).strip() or url
            category = " / ".join(path) if path else "Firefox Backup"
            explicit_tags = node.get("tags")
            tags = _clean_firefox_tags(explicit_tags)
            for tag in tag_map.get(_bookmark_url_key(url), []):
                if tag.lower() not in {existing.lower() for existing in tags}:
                    tags.append(tag)
            bm = Bookmark(
                id=None,
                url=url,
                title=title,
                category=category,
                tags=tags,
                created_at=_firefox_timestamp(node.get("dateAdded")),
                modified_at=_firefox_timestamp(node.get("lastModified")),
                source_file="firefox-bookmark-backup",
                custom_data={
                    "firefox_guid": str(node.get("guid") or ""),
                    "firefox_folder": category,
                },
            )
            out.append(bm)
            self.stats.imported += 1
            return

        children = node.get("children", []) or []
        if not isinstance(children, list):
            return
        next_path = list(path)
        if self._is_folder(node) and not in_tags_root:
            title = str(node.get("title") or "").strip()
            root_name = str(node.get("root") or "")
            if title and root_name != "placesRoot":
                next_path.append(_decode(title))
        for child in children:
            self._walk(child, next_path, tag_map, out, in_tags_root)


def _clean_firefox_tags(value) -> List[str]:
    if isinstance(value, str):
        raw = re.split(r"[,;]", value)
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        return []
    out: List[str] = []
    seen = set()
    for item in raw:
        tag = str(item or "").strip()
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(tag)
    return out


#: Zen keeps its sidebar (spaces, pinned tabs, folders and Essentials) here,
#: outside places.sqlite. Written by ZenSessionManager.sys.mjs.
ZEN_SIDEBAR_FILE = "zen-sessions.jsonlz4"
ZEN_PINNED_TAG = "zen-pinned"
ZEN_ESSENTIAL_TAG = "zen-essential"


def _zen_tab_address(tab: Dict) -> Tuple[str, str]:
    """The address and page title a Zen tab shows: its current history entry."""
    entries = [entry for entry in tab.get("entries") or () if isinstance(entry, dict)]
    if not entries:
        return "", ""
    try:
        index = int(tab.get("index") or len(entries))
    except (TypeError, ValueError):
        index = len(entries)
    entry = entries[max(1, min(index, len(entries))) - 1]
    return str(entry.get("url") or "").strip(), str(entry.get("title") or "").strip()


def read_zen_sidebar(path, stats: Optional["SessionImportStats"] = None) -> List[Bookmark]:
    """Pinned tabs, folder tabs and Essentials from a Zen ``zen-sessions.jsonlz4``.

    Each space becomes a category and each folder a category nested under the
    space or folder that holds it, named by its path ("Space / Folder") like
    the Arc import. The tree goes to ``stats.library_extras``
    the way the HTML importer hands over folders. Pinned tabs and Essentials
    are tagged, and a title the user renamed the tab to is kept. Unpinned tabs
    are open pages rather than saved ones, so they stay out, as do empty
    tabs, Glance previews and live-folder feed items.
    """
    data = FirefoxBookmarkBackupImporter._load_json(Path(path))
    if not isinstance(data, dict):
        raise ValueError("Zen sidebar file does not hold a session object")
    spaces = {
        str(space.get("uuid")): str(space.get("name") or "").strip()
        for space in data.get("spaces") or () if isinstance(space, dict) and space.get("uuid")
    }
    groups = {
        str(folder.get("id")): folder
        for folder in data.get("folders") or () if isinstance(folder, dict) and folder.get("id")
    }
    tree: Dict[str, Dict[str, str]] = {}

    def remember(name: str, parent: str) -> None:
        if name:
            tree.setdefault(name, {"name": name, "parent": parent})

    def folder_category(group_id: str, space: str) -> str:
        """The folder's category, with its parents and space put in the tree."""
        chain, seen = [], set()
        folder = groups.get(group_id)
        while folder is not None and str(folder.get("id")) not in seen:
            seen.add(str(folder.get("id")))
            if not folder.get("splitViewGroup"):
                chain.append(folder)
            folder = groups.get(str(folder.get("parentId") or ""))
        if not chain:
            return ""
        top_space = spaces.get(str(chain[-1].get("workspaceId") or "")) or space
        remember(top_space, "")
        parent = top_space
        for folder in reversed(chain):
            name = str(folder.get("name") or "").strip()
            if not name:
                continue
            # The full path, as the Arc import names them, so two spaces'
            # "Work" folders stay apart; the parent link nests it.
            path = f"{parent} / {name}" if parent else name
            remember(path, parent)
            parent = path
        return parent

    bookmarks: List[Bookmark] = []
    for tab in data.get("tabs") or ():
        if not isinstance(tab, dict):
            continue
        essential = bool(tab.get("zenEssential"))
        if not (tab.get("pinned") or essential):
            continue
        if tab.get("zenIsEmpty") or tab.get("zenIsGlance") or tab.get("zenLiveFolderItemId"):
            continue
        url, page_title = _zen_tab_address(tab)
        if not _is_supported_web_url(url):
            if stats is not None:
                stats.record("pinned tab address was not http(s)")
            continue
        space = spaces.get(str(tab.get("zenWorkspace") or ""), "")
        category = folder_category(str(tab.get("groupId") or ""), space)
        if not category and space:
            remember(space, "")
            category = space
        label = tab.get("zenStaticLabel")
        title = label.strip() if isinstance(label, str) and label.strip() else page_title
        bookmarks.append(Bookmark(
            id=None, url=url, title=title or url, category=category or "Imported",
            tags=[ZEN_ESSENTIAL_TAG if essential else ZEN_PINNED_TAG],
        ))
    if tree and stats is not None:
        stats.library_extras.append({"categories": tree})
    return bookmarks


class BrowserProfileImporter:
    """Import bookmarks directly from browser profiles"""

    BROWSER_PATHS = {
        "chrome": {
            "windows": Path(__import__('os').environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data",
            "darwin": Path.home() / "Library/Application Support/Google/Chrome",
            "linux": Path.home() / ".config/google-chrome",
        },
        "firefox": {
            "windows": Path(__import__('os').environ.get("APPDATA", "")) / "Mozilla/Firefox/Profiles",
            "darwin": Path.home() / "Library/Application Support/Firefox/Profiles",
            "linux": Path.home() / ".mozilla/firefox",
        },
        "edge": {
            "windows": Path(__import__('os').environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/User Data",
            "darwin": Path.home() / "Library/Application Support/Microsoft Edge",
            "linux": Path.home() / ".config/microsoft-edge",
        },
        "brave": {
            "windows": Path(__import__('os').environ.get("LOCALAPPDATA", "")) / "BraveSoftware/Brave-Browser/User Data",
            "darwin": Path.home() / "Library/Application Support/BraveSoftware/Brave-Browser",
            "linux": Path.home() / ".config/BraveSoftware/Brave-Browser",
        },
        "vivaldi": {
            "windows": Path(__import__('os').environ.get("LOCALAPPDATA", "")) / "Vivaldi/User Data",
            "darwin": Path.home() / "Library/Application Support/Vivaldi",
            "linux": Path.home() / ".config/vivaldi",
        },
        "opera": {
            "windows": Path(__import__('os').environ.get("APPDATA", "")) / "Opera Software/Opera Stable",
            "darwin": Path.home() / "Library/Application Support/com.operasoftware.Opera",
            "linux": Path.home() / ".config/opera",
        },
        "zen": {
            "windows": Path(__import__('os').environ.get("APPDATA", "")) / "zen/Profiles",
            "darwin": Path.home() / "Library/Application Support/zen/Profiles",
            "linux": Path.home() / ".zen",
        },
    }

    # Browsers that keep bookmarks in a Firefox places.sqlite. Every other
    # entry above is Chromium and keeps a JSON "Bookmarks" file per profile.
    FIREFOX_FAMILY = frozenset({"firefox", "zen"})

    def __init__(self):
        self.os_name = "windows" if IS_WINDOWS else ("darwin" if IS_MAC else "linux")

    @classmethod
    def is_firefox_family(cls, browser: str) -> bool:
        return str(browser or "").lower() in cls.FIREFOX_FAMILY

    def is_installed(self, browser: str) -> bool:
        """True when this browser's profile folder exists on this computer."""
        browser_path = self.BROWSER_PATHS.get(browser, {}).get(self.os_name)
        return bool(browser_path and browser_path.exists())

    def get_available_browsers(self) -> List[str]:
        """Get list of browsers with detected profiles"""
        available = []
        for browser, paths in self.BROWSER_PATHS.items():
            browser_path = paths.get(self.os_name)
            if browser_path and browser_path.exists():
                available.append(browser)
        return available

    def get_edge_collections(self) -> List[Tuple[str, Path]]:
        """Every Edge profile's Collections database, as (profile, file).

        Edge 149 removed Collections but left ``Collections\\collectionsSQLite``
        in each profile folder. Every folder under User Data is checked, not
        only Default and "Profile N", since any of them can hold one.
        """
        user_data = self.BROWSER_PATHS.get("edge", {}).get(self.os_name)
        found: List[Tuple[str, Path]] = []
        try:
            folders = sorted(
                (item for item in user_data.iterdir() if item.is_dir()),
                key=lambda item: (item.name != "Default", item.name.lower()),
            ) if user_data else []
        except OSError:
            return found
        for folder in folders:
            database = folder / "Collections" / "collectionsSQLite"
            if database.is_file():
                found.append((folder.name, database))
        return found

    def get_profiles(self, browser: str) -> List[Tuple[str, Path]]:
        """Get available profiles for a browser"""
        browser_path = self.BROWSER_PATHS.get(browser, {}).get(self.os_name)
        if not browser_path or not browser_path.exists():
            return []

        profiles = []

        if self.is_firefox_family(browser):
            for profile_dir in browser_path.iterdir():
                if profile_dir.is_dir():
                    places_db = profile_dir / "places.sqlite"
                    if places_db.exists():
                        profiles.append((profile_dir.name, profile_dir))
        else:
            default = browser_path / "Default"
            if default.exists():
                profiles.append(("Default", default))
            elif (browser_path / "Bookmarks").is_file():
                # Opera kept its one profile in the data folder itself before
                # it moved to Chromium's Default / Profile N layout.
                profiles.append(("Default", browser_path))
            for item in browser_path.iterdir():
                if item.is_dir() and item.name.startswith("Profile "):
                    profiles.append((item.name, item))

        return profiles

    def import_from_chrome(self, profile_path: Path) -> List[Bookmark]:
        """Import bookmarks from Chrome/Edge/Brave"""
        bookmarks_file = profile_path / "Bookmarks"
        if not bookmarks_file.exists():
            return []

        try:
            with open(bookmarks_file, 'r', encoding='utf-8') as f:
                data = json.load(f)

            bookmarks = []

            def process_node(node, path=""):
                if node.get("type") == "url":
                    url = _decode(str(node.get("url", "") or "")).strip()
                    if not _is_supported_web_url(url):
                        return
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=node.get("name", ""),
                        category=path or "Imported"
                    )
                    try:
                        # Chrome counts UTC microseconds from 1601-01-01. The
                        # library keeps local time, like every other importer.
                        microseconds = int(node.get("date_added") or 0)
                        if microseconds > 0:
                            bm.created_at = _netscape_created_at(
                                microseconds // 1_000_000 - _CHROME_EPOCH_OFFSET_SECONDS
                            )
                    except (TypeError, ValueError, OverflowError):
                        pass
                    bookmarks.append(bm)
                elif node.get("type") == "folder":
                    folder_name = node.get("name", "")
                    new_path = f"{path}/{folder_name}" if path else folder_name
                    for child in node.get("children", []):
                        process_node(child, new_path)

            roots = data.get("roots", {})
            for root_name, root_node in roots.items():
                if isinstance(root_node, dict):
                    process_node(root_node, "")

            return bookmarks
        except Exception as e:
            log.error(f"Error importing Chrome bookmarks: {e}")
            return []

    def import_from_firefox(self, profile_path: Path) -> List[Bookmark]:
        """Import bookmarks from Firefox"""
        places_db = profile_path / "places.sqlite"
        if not places_db.exists():
            return []

        # Guard against oversized or corrupt files
        try:
            if places_db.stat().st_size > 500_000_000:  # 500MB limit
                log.error(f"Firefox places.sqlite too large: {places_db.stat().st_size} bytes")
                return []
        except OSError:
            return []

        import sqlite3

        fd, temp_name = tempfile.mkstemp(
            prefix="places_", suffix=".sqlite", dir=DATA_DIR
        )
        os.close(fd)
        temp_db = Path(temp_name)
        shutil.copy2(places_db, temp_db)

        bookmarks = []
        conn = None

        try:
            conn = sqlite3.connect(str(temp_db))
            cursor = conn.cursor()

            query = """
            SELECT
                b.title,
                p.url,
                b.dateAdded,
                (SELECT GROUP_CONCAT(parent_b.title, '/')
                 FROM moz_bookmarks parent_b
                 WHERE parent_b.id IN (
                     WITH RECURSIVE ancestors(id, parent) AS (
                         SELECT id, parent FROM moz_bookmarks WHERE id = b.parent
                         UNION ALL
                         SELECT mb.id, mb.parent FROM moz_bookmarks mb
                         JOIN ancestors a ON mb.id = a.parent
                     )
                     SELECT id FROM ancestors
                 ) AND parent_b.type = 2
                ) as folder_path
            FROM moz_bookmarks b
            JOIN moz_places p ON b.fk = p.id
            WHERE b.type = 1 AND p.url NOT LIKE 'place:%'
            """

            cursor.execute(query)

            for row in cursor.fetchall():
                title, url, date_added, folder_path = row
                cat = "Imported"
                if folder_path and isinstance(folder_path, str):
                    parts = folder_path.split('/')
                    cat = parts[-1] if parts[-1] else "Imported"
                bm = Bookmark(
                    id=None,
                    url=url or "",
                    title=title or url or "",
                    category=cat
                )
                if date_added:
                    try:
                        bm.created_at = datetime.fromtimestamp(date_added / 1000000).isoformat()
                    except Exception:
                        pass
                bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing Firefox bookmarks: {e}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            if temp_db.exists():
                try:
                    temp_db.unlink()
                except OSError as e:
                    log.warning(f"Could not remove temporary Firefox import DB {temp_db}: {e}")

        return bookmarks

    @staticmethod
    def zen_sidebar_file(profile_path: Path) -> Optional[Path]:
        """The profile's Zen sidebar file, or None for a profile without one."""
        path = Path(profile_path) / ZEN_SIDEBAR_FILE
        return path if path.is_file() else None

    def import_from_zen(self, profile_path: Path, stats: Optional[SessionImportStats] = None) -> List[Bookmark]:
        """Zen's places.sqlite bookmarks plus its sidebar's spaces, folders and pinned tabs.

        A pinned tab that is also a bookmark stays one row: the bookmark keeps
        its folder and gains the tab's tag. A profile without the sidebar file
        imports its bookmarks only.
        """
        bookmarks = self.import_from_firefox(profile_path)
        sidebar = self.zen_sidebar_file(profile_path)
        if sidebar is None:
            return bookmarks
        by_url = {bookmark.url.strip().lower().rstrip("/"): bookmark for bookmark in bookmarks}
        for tab in read_zen_sidebar(sidebar, stats):
            key = tab.url.strip().lower().rstrip("/")
            saved = by_url.get(key)
            if saved is None:
                by_url[key] = tab
                bookmarks.append(tab)
            else:
                saved.tags = _clean_firefox_tags([*(saved.tags or []), *tab.tags])
        return bookmarks


class GenericFileSessionImporter:
    """Adapt every generic file format to the durable session contract."""

    SUPPORTED_SUFFIXES = {".html", ".htm", ".json", ".jsonlz4", ".csv", ".opml", ".xbel", ".txt"}

    def __init__(self):
        self.stats = SessionImportStats()

    def from_path(self, path: str) -> List[Bookmark]:
        return self.from_paths([path])

    def from_paths(self, paths: List[str]) -> List[Bookmark]:
        self.stats = SessionImportStats()
        bookmarks: List[Bookmark] = []
        for value in paths:
            path = Path(value)
            suffix = path.suffix.lower()
            if suffix not in self.SUPPORTED_SUFFIXES:
                self.stats.record(f"{path.name}: unsupported file type")
                continue
            try:
                parsed = self._parse_one(path, suffix, stats=self.stats)
            except Exception as exc:
                # A format-level failure means the file was not read, which is
                # damage to the source rather than one unusable record.
                self.stats.record_malformed(f"{path.name}: {str(exc)[:160]}")
                self.stats.record(f"{path.name}: {str(exc)[:160]}")
                continue
            if not parsed:
                self.stats.record(f"{path.name}: no supported bookmark rows found")
                continue
            for bookmark in parsed:
                if not bookmark.source_file:
                    bookmark.source_file = path.name
            bookmarks.extend(parsed)
        if not bookmarks:
            detail = next(iter(self.stats.causes), "no supported bookmark rows found")
            raise ValueError(f"Import source contains 0 valid bookmarks ({detail})")
        return bookmarks

    @staticmethod
    def _parse_one(path: Path, suffix: str, *, stats=None) -> List[Bookmark]:
        if suffix in {".html", ".htm"}:
            return NetscapeBookmarkImporter.import_from_netscape(
                str(path),
                categorize=NetscapeBookmarkImporter.default_categorize(),
                stats=stats,
            )
        if suffix in {".json", ".jsonlz4"}:
            if suffix == ".jsonlz4" or FirefoxBookmarkBackupImporter.looks_like_backup(str(path)):
                return FirefoxBookmarkBackupImporter().from_path(str(path))
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            items = data if isinstance(data, list) else data.get("bookmarks", [])
            if not isinstance(items, list):
                raise ValueError("JSON bookmarks must be an array")
            extras = native_library_extras(data)
            if extras and stats is not None:
                stats.library_extras.append(extras)
            from bookmark_organizer_pro.utils.safe import drop_artifact_paths

            output = []
            for item in items:
                try:
                    bookmark = Bookmark.from_dict(item)
                except (TypeError, ValueError):
                    continue
                drop_artifact_paths(bookmark)
                output.append(bookmark)
            return output
        if suffix == ".csv":
            return RaindropImporter.import_from_csv(str(path))
        if suffix == ".opml":
            return OPMLImporter.import_from_opml(str(path))
        if suffix == ".xbel":
            from bookmark_organizer_pro.io_formats import XBELHandler

            return XBELHandler.import_from_xbel(str(path))
        return TextURLImporter.import_from_text(str(path))


class BrowserProfileSessionImporter:
    """Adapt one explicitly selected browser profile to a restartable source file."""

    def __init__(self, browser: str):
        browser = str(browser or "").strip().lower()
        if browser not in BrowserProfileImporter.BROWSER_PATHS:
            raise ValueError(f"Unsupported browser profile: {browser or 'unknown'}")
        self.browser = browser
        self.stats = SessionImportStats()

    def from_paths(self, paths: List[str]) -> List[Bookmark]:
        """A Zen import names places.sqlite and the sidebar file, so both are in its digest."""
        sources = [Path(path) for path in paths]
        main = [source for source in sources if source.name != ZEN_SIDEBAR_FILE]
        if len(main) != 1 or len(sources) - len(main) > 1:
            raise ValueError("A browser profile import reads one bookmarks file and at most one Zen sidebar file")
        return self.from_path(str(main[0]))

    def from_path(self, path: str) -> List[Bookmark]:
        self.stats = SessionImportStats()
        source = Path(path)
        profile = source.parent
        importer = BrowserProfileImporter()
        if importer.is_firefox_family(self.browser):
            if source.name != "places.sqlite":
                raise ValueError("Firefox session source must be places.sqlite")
            if self.browser == "zen":
                bookmarks = importer.import_from_zen(profile, self.stats)
            else:
                bookmarks = importer.import_from_firefox(profile)
        else:
            if source.name != "Bookmarks":
                raise ValueError("Chromium session source must be the Bookmarks file")
            bookmarks = importer.import_from_chrome(profile)
        if not bookmarks:
            raise ValueError(
                f"{self.browser.title()} profile {profile.name!r} contains 0 valid bookmarks"
            )
        for bookmark in bookmarks:
            bookmark.source_file = f"{self.browser}:{profile.name}"
        return bookmarks


class ZoteroRDFSessionImporter:
    """Expose Zotero RDF through the same restartable session interface."""

    def from_path(self, path: str) -> List[Bookmark]:
        from bookmark_organizer_pro.services.zotero_interop import import_zotero_rdf

        bookmarks = list(import_zotero_rdf(path))
        if not bookmarks:
            raise ValueError("Zotero RDF source contains 0 valid bookmarks")
        return bookmarks


# A browser's "Save Page As" writes this first line (the mark of the web).
_SAVED_FROM_RE = re.compile(r"<!--\s*saved from url=\(\d+\)\s*(\S+?)\s*-->", re.IGNORECASE)
# SingleFile opens the page with a comment holding the address and save date.
_SINGLEFILE_RE = re.compile(
    r"<!--\s*Page saved with SingleFile\b(?:(?!-->).)*?\burl:\s*(\S+)", re.IGNORECASE | re.DOTALL
)
_HEAD_END_RE = re.compile(r"</head\s*>", re.IGNORECASE)


class _SavedPageHead(HTMLParser):
    """Collect the title and the address markers from a saved page's head."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.markers: Dict[str, str] = {}
        self._in_title = False
        self._title_parts: List[str] = []

    def handle_starttag(self, tag, attrs):
        values = {str(name).lower(): str(value or "") for name, value in attrs}
        if tag == "title" and not self.title:
            self._in_title = True
        elif tag == "meta":
            name = (values.get("name") or values.get("property") or "").strip().lower()
            if name in {"savepage-url", "savepage-title", "og:url"} and name not in self.markers:
                self.markers[name] = values.get("content", "").strip()
        elif tag == "link":
            relations = values.get("rel", "").lower().split()
            if "canonical" in relations and "canonical" not in self.markers:
                self.markers["canonical"] = values.get("href", "").strip()

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "title" and self._in_title:
            self._in_title = False
            self.title = " ".join("".join(self._title_parts).split())


class SavedPageImporter:
    """Pages saved by SingleFile, Save Page WE or a browser's "Save Page As".

    Each file becomes one bookmark whose address comes from the marker the
    saving tool wrote into it (a canonical link is the last resort). Once the
    rows land, the file is attached as that bookmark's sanitized offline copy.
    Files with no address go in the report, one line per file.
    """

    SUFFIXES = frozenset({".html", ".htm"})
    #: The same ceiling as any other offline copy.
    MAX_BYTES = 25_000_000

    def __init__(self):
        self.stats = SessionImportStats()
        self._files: Dict[int, Path] = {}

    @classmethod
    def discover(cls, folder) -> List[Path]:
        """Every saved page under ``folder``, in a stable order."""
        root = Path(folder)
        if not root.is_dir():
            raise ValueError(f"Not a folder: {root}")
        found: List[Path] = []
        for current, folders, files in os.walk(root):
            names = {name.lower() for name in files}
            # "Save Page As, complete" keeps a page's pictures and frames in a
            # "<page>_files" folder beside it. Those are parts of that page.
            folders[:] = sorted(
                name for name in folders
                if not name.startswith(".") and not (
                    name.lower().endswith("_files")
                    and {f"{name[:-6].lower()}.html", f"{name[:-6].lower()}.htm"} & names
                )
            )
            for name in sorted(files):
                if not name.startswith(".") and Path(name).suffix.lower() in cls.SUFFIXES:
                    found.append(Path(current) / name)
        return found

    def from_path(self, path: str) -> List[Bookmark]:
        return self.from_paths([path])

    def from_paths(self, paths: List[str]) -> List[Bookmark]:
        self.stats = SessionImportStats()
        self._files = {}
        bookmarks: List[Bookmark] = []
        for value in paths:
            path = Path(value)
            try:
                bookmark = self._read_page(path)
            except (OSError, ValueError) as exc:
                self.stats.record(f"{path.name}: {str(exc)[:160]}")
                continue
            self._files[id(bookmark)] = path
            bookmarks.append(bookmark)
        if not bookmarks:
            detail = next(iter(self.stats.causes), "no saved pages found")
            raise ValueError(f"Import source contains 0 valid bookmarks ({detail})")
        return bookmarks

    @classmethod
    def page_address(cls, text: str) -> Tuple[str, str]:
        """The page's address and title from the markers in its HTML."""
        top = text[:65536]
        candidates = []
        for pattern in (_SAVED_FROM_RE, _SINGLEFILE_RE):
            match = pattern.search(top)
            if match:
                candidates.append(_decode(match.group(1)))
        end = _HEAD_END_RE.search(text)
        head = _SavedPageHead()
        head.feed(text[:end.end()] if end else text[:2_000_000])
        head.close()
        candidates.extend(head.markers.get(name, "") for name in ("savepage-url", "canonical", "og:url"))
        url = next((value.strip() for value in candidates if _is_supported_web_url(value.strip())), "")
        return url, head.title or head.markers.get("savepage-title", "")

    def _read_page(self, path: Path) -> Bookmark:
        info = path.stat()
        if info.st_size > self.MAX_BYTES:
            raise ValueError("larger than the 25 MB limit for an offline copy")
        from .utils.charset import decode_page

        url, title = self.page_address(decode_page(path.read_bytes()))
        if not url:
            raise ValueError("no saved-from address in the file")
        return Bookmark(
            id=None,
            url=url,
            title=title or path.stem,
            add_date=str(int(info.st_mtime)),
            source_file=path.name,
        )

    def after_rows(self, manager, landed) -> Dict[str, str]:
        """Attach each landed page's file as its bookmark's offline copy.

        ``landed`` holds ``(row key, bookmark, state)`` for rows now in the
        library. A bookmark that already has a copy keeps it. Returns the rows
        whose copy could not be attached, with the reason.
        """
        work = [
            (key, bookmark, self._files[id(bookmark)])
            for key, bookmark, _state in landed if id(bookmark) in self._files
        ]
        if not work:
            return {}
        import contextlib

        from .services.snapshot import SnapshotArchiver

        filepath = getattr(manager, "filepath", None)
        archiver = (
            SnapshotArchiver(snapshots_dir=Path(filepath).parent / "snapshots")
            if filepath else SnapshotArchiver()
        )
        problems: Dict[str, str] = {}
        batch = getattr(manager, "batch", None)
        with batch() if callable(batch) else contextlib.nullcontext():
            for key, bookmark, path in work:
                target = manager.find_by_url(bookmark.url)
                if target is None:
                    continue
                current = str(target.snapshot_path or "")
                if current and Path(current).is_file():
                    continue
                try:
                    manager.edit_bookmark(
                        target.id, lambda saved, page=path: archiver.import_saved_page(saved, page)
                    )
                except (OSError, RuntimeError, ValueError) as exc:
                    log.warning(f"Saved page {path.name} was not attached: {exc}")
                    problems[key] = f"{path.name}: offline copy not attached ({str(exc)[:160]})"
        return problems


class PocketImporter:
    """Import bookmarks from Pocket export"""

    @staticmethod
    def import_from_html(filepath: str) -> List[Bookmark]:
        """Import from Pocket HTML export file"""
        bookmarks = []

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

            pattern = r'<a\s+href="([^"]+)"[^>]*time_added="(\d+)"[^>]*(?:tags="([^"]*)")?[^>]*>([^<]*)</a>'
            matches = re.findall(pattern, content, re.IGNORECASE)

            for match in matches:
                url, timestamp, tags, title = match
                url = _decode(url).strip()
                if not _is_supported_web_url(url):
                    continue
                bm = Bookmark(
                    id=None,
                    url=url,
                    title=_decode(title).strip() or url,
                    category="Imported from Pocket"
                )
                try:
                    bm.created_at = datetime.fromtimestamp(int(timestamp)).isoformat()
                except Exception:
                    pass
                if tags:
                    bm.tags = [_decode(t).strip() for t in tags.split(',') if t.strip()]
                bookmarks.append(bm)

            if not bookmarks:
                simple_pattern = r'<a\s+href="([^"]+)"[^>]*>([^<]*)</a>'
                matches = re.findall(simple_pattern, content, re.IGNORECASE)
                for url, title in matches:
                    url = _decode(url).strip()
                    if _is_supported_web_url(url):
                        bm = Bookmark(
                            id=None,
                            url=url,
                            title=_decode(title).strip() or url,
                            category="Imported from Pocket"
                        )
                        bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing Pocket: {e}")

        return bookmarks


class RaindropImporter:
    """Import bookmarks from Raindrop.io export"""

    @staticmethod
    def import_from_csv(filepath: str) -> List[Bookmark]:
        """Import from Raindrop CSV export"""
        bookmarks = []

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in _iter_csv_rows(reader):
                    url = str(row.get('url', row.get('link', '')) or '').strip()
                    if not _is_supported_web_url(url):
                        continue
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=row.get('title', ''),
                        category=row.get('folder', row.get('collection', 'Imported from Raindrop'))
                    )
                    if row.get('note') or row.get('excerpt'):
                        bm.notes = row.get('note', '') or row.get('excerpt', '')
                    tags = row.get('tags', '')
                    if tags:
                        bm.tags = [t.strip() for t in tags.split(',') if t.strip()]
                    created = row.get('created', row.get('created_at', ''))
                    if created:
                        try:
                            bm.created_at = datetime.fromisoformat(created.replace('Z', '+00:00')).isoformat()
                        except Exception:
                            pass
                    bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing Raindrop: {e}")

        return bookmarks

    @staticmethod
    def import_from_html(filepath: str) -> List[Bookmark]:
        """Import from Raindrop HTML export"""
        bookmarks = []

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

            folder_pattern = r'<h3[^>]*>([^<]+)</h3>\s*<dl>(.*?)</dl>'
            folder_matches = re.findall(folder_pattern, content, re.DOTALL | re.IGNORECASE)

            for folder_name, folder_content in folder_matches:
                bm_pattern = r'<a\s+href="([^"]+)"[^>]*>([^<]*)</a>'
                bm_matches = re.findall(bm_pattern, folder_content, re.IGNORECASE)
                for url, title in bm_matches:
                    url = _decode(url).strip()
                    if not _is_supported_web_url(url):
                        continue
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=_decode(title).strip() or url,
                        category=_decode(folder_name).strip()
                    )
                    bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing Raindrop HTML: {e}")

        return bookmarks


class OPMLExporter:
    """Export bookmarks in OPML format"""

    @staticmethod
    def export(bookmarks: List[Bookmark], filepath: str,
               title: str = "Bookmark Export"):
        """Export bookmarks to OPML file"""
        by_category: Dict[str, List[Bookmark]] = {}
        for bm in bookmarks:
            cat = bm.category or "Uncategorized"
            if cat not in by_category:
                by_category[cat] = []
            by_category[cat].append(bm)

        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<opml version="2.0">',
            '  <head>',
            f'    <title>{_escape_attr(title)}</title>',
            f'    <dateCreated>{datetime.now().isoformat()}</dateCreated>',
            '  </head>',
            '  <body>',
        ]

        for category, cat_bookmarks in sorted(by_category.items()):
            cat_escaped = _escape_attr(category)
            lines.append(f'    <outline text="{cat_escaped}" title="{cat_escaped}">')
            for bm in cat_bookmarks:
                title_escaped = _escape_attr(bm.title)
                url_escaped = _escape_attr(bm.url)
                lines.append(f'      <outline type="link" text="{title_escaped}" title="{title_escaped}" xmlUrl="{url_escaped}" htmlUrl="{url_escaped}"/>')
            lines.append('    </outline>')

        lines.extend([
            '  </body>',
            '</opml>'
        ])

        with open(filepath, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))


class TextURLImporter:
    """Import URLs from plain text files (one URL per line)"""

    URL_PATTERN = re.compile(
        r'https?://(?:[-\w.]|(?:%[\da-fA-F]{2}))+[^\s]*',
        re.IGNORECASE
    )

    @staticmethod
    def import_from_text(filepath: str) -> List[Bookmark]:
        """Import URLs from text file"""
        bookmarks = []

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

            # A OneTab export is "url | title" per line. Reading it as bare
            # URLs would keep the links and throw every title away.
            if re.search(r'^https?://\S+ \| \S', content, re.MULTILINE):
                return OneTabImporter.import_from_onetab(filepath)

            urls = TextURLImporter.URL_PATTERN.findall(content)

            for url in urls:
                url = trim_url_tail(url)
                if _is_supported_web_url(url):
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=url,
                        category="Imported from Text"
                    )
                    bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing text file: {e}")

        return bookmarks


class OPMLImporter:
    """Import bookmarks from OPML files"""

    @staticmethod
    def import_from_opml(filepath: str) -> List[Bookmark]:
        """Import from OPML file"""
        bookmarks = []

        try:
            path = Path(filepath)
            if path.stat().st_size > 50_000_000:
                log.error(f"OPML file too large: {filepath}")
                return []

            def tag_name(element):
                return element.tag.rsplit('}', 1)[-1].lower()

            def walk(element, category: str = "Imported from OPML"):
                current_category = category
                if tag_name(element) == "outline":
                    attrs = element.attrib
                    url = attrs.get("xmlUrl") or attrs.get("htmlUrl") or attrs.get("url") or ""
                    title = attrs.get("text") or attrs.get("title") or url

                    if url and _is_supported_web_url(url):
                        url = _decode(url).strip()
                        bookmarks.append(Bookmark(
                            id=None,
                            url=url,
                            title=_decode(title) or url,
                            category=current_category,
                        ))
                    elif title:
                        current_category = _decode(title).strip() or current_category

                for child in list(element):
                    walk(child, current_category)

            try:
                if _safe_ET is None:
                    log.warning("defusedxml unavailable; using regex OPML fallback (no XML entity expansion)")
                    raise ET.ParseError("defusedxml unavailable")
                root = _safe_ET.parse(filepath).getroot()
                walk(root)
                return bookmarks
            except ET.ParseError:
                bookmarks.clear()

            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

            outline_pattern = r'<outline[^>]*(?:xmlUrl|htmlUrl)="([^"]*)"[^>]*(?:text|title)="([^"]*)"[^>]*/?\s*>'
            matches = re.findall(outline_pattern, content, re.IGNORECASE)

            for url, title in matches:
                url = _decode(url).strip()
                if _is_supported_web_url(url):
                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=_decode(title) or url,
                        category="Imported from OPML"
                    )
                    bookmarks.append(bm)

            if not bookmarks:
                alt_pattern = r'<outline[^>]*text="([^"]*)"[^>]*(?:xmlUrl|htmlUrl)="([^"]*)"[^>]*/?\s*>'
                matches = re.findall(alt_pattern, content, re.IGNORECASE)
                for title, url in matches:
                    url = _decode(url).strip()
                    if _is_supported_web_url(url):
                        bm = Bookmark(
                            id=None,
                            url=url,
                            title=_decode(title) or url,
                            category="Imported from OPML"
                        )
                        bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing OPML: {e}")

        return bookmarks


class OneTabImporter:
    """Import from OneTab export format"""

    @staticmethod
    def import_from_onetab(filepath: str) -> List[Bookmark]:
        """Import from OneTab export (pipe-separated format)"""
        bookmarks = []

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue

                    if ' | ' in line:
                        parts = line.split(' | ', 1)
                        url = parts[0].strip()
                        title = parts[1].strip() if len(parts) > 1 else url
                    else:
                        url = line
                        title = line

                    if _is_supported_web_url(url):
                        bm = Bookmark(
                            id=None,
                            url=url,
                            title=title,
                            category="Imported from OneTab"
                        )
                        bookmarks.append(bm)

        except Exception as e:
            log.error(f"Error importing OneTab: {e}")

        return bookmarks


def _netscape_source_defect(content: str) -> str:
    """Describe damage to a Netscape export, or "" when it looks whole.

    A browser writes one ``</DL>`` for every ``<DL>`` it opened. A file cut off
    mid-write closes fewer than it opened, which the parser cannot otherwise
    notice: it simply finds fewer anchors and returns them.
    """
    if not content.strip():
        return "the file is empty"
    opened = len(re.findall(r"<DL[^>]*>", content, re.IGNORECASE))
    closed = len(re.findall(r"</DL\s*>", content, re.IGNORECASE))
    if opened and closed < opened:
        return (
            f"the file ends inside a bookmark folder "
            f"({opened} opened, {closed} closed), so it is truncated"
        )
    if not opened and "<A" not in content.upper():
        return "the file contains no bookmark list"
    return ""


class NetscapeBookmarkImporter:
    """Enhanced Netscape bookmark format parser (used by most browsers)"""

    DEFAULT_FOLDER = "Imported"

    @staticmethod
    def default_categorize():
        """The URL categorization policy every surface shares.

        Callers that already hold a CategoryManager should pass its own
        ``categorize_url`` so the categories file is read once. This exists for
        the paths that have no manager to hand, and returns None rather than
        raising if categories cannot be loaded, which leaves the folder fallback
        in place instead of failing an import.
        """
        try:
            from .core import CategoryManager

            return CategoryManager().categorize_url
        except Exception as exc:  # pragma: no cover - defensive
            log.warning(f"URL categorization unavailable for this import: {exc}")
            return None

    @staticmethod
    def import_from_netscape(filepath: str, *, categorize=None, stats=None) -> List[Bookmark]:
        """Import from Netscape/Mozilla bookmark format.

        ``categorize`` is an optional ``(url, title) -> category`` policy applied
        only to bookmarks the file places outside any folder. Callers that share
        this parser must share the policy too, or their records will differ.

        ``stats`` is an optional ``SessionImportStats`` that receives damage to
        the file itself. A truncated export parses into fewer bookmarks with no
        error raised anywhere, so without this a half-written file imports as a
        smaller library and reports success. It also receives the folder tree of
        a file this app exported, because a bookmark only keeps the name of the
        folder it sits in.
        """
        bookmarks = []
        current_folder = NetscapeBookmarkImporter.DEFAULT_FOLDER
        folder_stack = []
        folder_depth = 0

        try:
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()

            if stats is not None:
                defect = _netscape_source_defect(content)
                if defect:
                    stats.record_malformed(defect)

            native = NATIVE_EXPORT_MARKER in content[:500]
            folders: Dict[str, Dict] = {}

            # Netscape files are not valid HTML and browsers emit them one
            # element per line, but plain HTML pages, single-line exports and
            # exports that close a folder on the same line as its last anchor
            # all occur. Walk the markup in document order by token instead of
            # deciding what a whole line is.
            token_pattern = re.compile(
                r"""<H3[^>]*>(?P<folder>[^<]*)</H3>
                  | (?P<close></DL\s*>)
                  | <DD[^>]*>(?P<note>.*?)(?=</?(?:DT|DL|DD|HR|H3|A)\b|\Z)
                  | <A(?P<attrs>[^>]*)>(?P<title>.*?)</A>""",
                re.IGNORECASE | re.VERBOSE | re.DOTALL,
            )
            href_pattern = re.compile(r"""HREF\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.IGNORECASE)
            stamp = r"""\s*=\s*(?:"(-?\d+)"|'(-?\d+)'|(-?\d+))"""
            add_date_pattern = re.compile("ADD_DATE" + stamp, re.IGNORECASE)
            modified_pattern = re.compile("LAST_MODIFIED" + stamp, re.IGNORECASE)
            icon_pattern = re.compile(r"""ICON\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
            tags_pattern = re.compile(r"""TAGS\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)

            def _attr(pattern, text):
                match = pattern.search(text)
                if not match:
                    return ""
                return next((group for group in match.groups() if group is not None), "")

            def _date(pattern, text):
                value = _attr(pattern, text)
                try:
                    return _netscape_created_at(int(value)) if value else ""
                except (ValueError, OverflowError):
                    return ""

            previous = None
            previous_end = 0

            for token in token_pattern.finditer(content):
                if token.group("note") is not None:
                    # A description belongs to the link right before it. After a
                    # folder heading it describes the folder instead.
                    if previous is not None and not content[previous_end:token.start()].strip():
                        note = re.sub(r"<[^>]*>", "", token.group("note"))
                        previous.notes = _decode(note).strip()
                    previous = None
                    continue
                previous = None

                if token.group("folder") is not None:
                    folder_name = _decode(token.group("folder")).strip()
                    if native and folder_name:
                        folders.setdefault(folder_name, {
                            "name": folder_name,
                            "parent": current_folder if folder_depth else "",
                        })
                    folder_stack.append(current_folder)
                    current_folder = folder_name or current_folder
                    folder_depth += 1
                    continue

                if token.group("close") is not None:
                    if folder_stack:
                        current_folder = folder_stack.pop()
                        folder_depth = max(0, folder_depth - 1)
                    continue

                attrs = token.group("attrs") or ""
                url = _decode(_attr(href_pattern, attrs))
                title = _decode(re.sub(r"<[^>]*>", "", token.group("title") or "")).strip()

                if url and _is_supported_web_url(url):
                    category = current_folder
                    if folder_depth == 0 and categorize is not None:
                        category = categorize(url, title or url) or current_folder

                    bm = Bookmark(
                        id=None,
                        url=url,
                        title=title or url,
                        category=category
                    )

                    # The source date lands in created_at, not add_date. The
                    # batch merge compares add_date as a parsed stamp and this
                    # attribute is raw epoch seconds, so writing both makes the
                    # newer-wins comparison pick the string.
                    bm.created_at = _date(add_date_pattern, attrs) or bm.created_at
                    bm.modified_at = _date(modified_pattern, attrs) or bm.modified_at

                    icon = _decode(_attr(icon_pattern, attrs))
                    if icon:
                        bm.icon = icon

                    raw_tags = _decode(_attr(tags_pattern, attrs))
                    if raw_tags:
                        bm.tags = [t.strip() for t in raw_tags.split(',') if t.strip()]

                    bookmarks.append(bm)
                    previous, previous_end = bm, token.end()
                elif stats is not None:
                    # A link the library can't hold is still a record the file
                    # had, so it is counted and named rather than vanishing.
                    stats.record("link has no address" if not url.strip() else "link address was not http(s)")

            if folders and stats is not None:
                stats.library_extras.append({"categories": folders})

        except Exception as e:
            log.error(f"Error importing Netscape bookmarks: {e}")
            # Whatever parsed before the error is returned, so the caller has
            # to be told the rest of the file was never read.
            if stats is not None:
                stats.record_malformed(f"the file could not be read to the end: {e}")

        return _dedup_bookmarks(bookmarks)
