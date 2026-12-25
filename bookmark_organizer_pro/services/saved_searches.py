"""Named searches and the recent-search list, kept between runs."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from bookmark_organizer_pro.constants import SAVED_SEARCHES_FILE
from bookmark_organizer_pro.i18n import _, format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.search import SearchQuery, migrate_legacy_search_query
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentError,
    AtomicDocumentRecoveryError,
    AtomicDocumentStatus,
    AtomicDocumentStore,
)

MAX_SAVED_SEARCHES = 200
MAX_RECENT_SEARCHES = 20
MAX_NAME_CHARS = 80
MAX_QUERY_CHARS = 1000


@dataclass(frozen=True)
class SavedSearch:
    name: str
    query: str


@dataclass(frozen=True)
class SearchMemory:
    """Everything the store holds, as of one read."""

    searches: tuple[SavedSearch, ...] = ()
    recent: tuple[str, ...] = ()
    remember_recent: bool = True

    def named(self, name: str) -> SavedSearch | None:
        wanted = name.casefold()
        return next((item for item in self.searches if item.name.casefold() == wanted), None)


def _empty() -> dict[str, Any]:
    return {"searches": [], "recent": [], "remember_recent": True}


def _upgrade_legacy(document: Any) -> dict[str, Any]:
    """Schema 0 was a bare name-to-query mapping, on its own or under "searches"."""
    if isinstance(document, dict) and "searches" in document:
        document = document["searches"]
    if not isinstance(document, dict):
        raise ValueError("saved searches must map names to searches")
    return {**_empty(), "searches": [
        {"name": str(name).strip(), "query": migrate_legacy_search_query(str(query).strip())}
        for name, query in document.items()
    ]}


def _validate(document: Any) -> None:
    if not isinstance(document, dict):
        raise ValueError("saved searches must be an object")
    searches, recent = document.get("searches"), document.get("recent")
    if not isinstance(searches, list) or len(searches) > MAX_SAVED_SEARCHES:
        raise ValueError("saved searches must be a bounded array")
    names = set()
    for entry in searches:
        if not isinstance(entry, dict):
            raise ValueError("a saved search must be an object")
        for key, limit in (("name", MAX_NAME_CHARS), ("query", MAX_QUERY_CHARS)):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"a saved search has an invalid {key}")
        names.add(entry["name"].casefold())
    if len(names) != len(searches):
        raise ValueError("saved search names must be different")
    if not isinstance(recent, list) or len(recent) > MAX_RECENT_SEARCHES or not all(
        isinstance(query, str) and 0 < len(query) <= MAX_QUERY_CHARS for query in recent
    ):
        raise ValueError("recent searches must be a bounded array of text")
    if not isinstance(document.get("remember_recent"), bool):
        raise ValueError("the recent-search switch must be on or off")
    if recent and not document["remember_recent"]:
        raise ValueError("recent searches are kept although the switch is off")


class SavedSearchStore:
    """Reads and changes saved searches in one atomic, versioned file.

    Names are unique whatever their letter case, so a name identifies a search.
    A change raises ``ValueError`` when its values are not usable and an
    ``AtomicDocumentError`` when the file is damaged, with nothing changed.
    """

    def __init__(self, filepath: Path = SAVED_SEARCHES_FILE):
        self.filepath = Path(filepath)
        self._store = AtomicDocumentStore(
            self.filepath,
            schema="bookmark-organizer-pro/saved-searches",
            default_factory=_empty,
            migrations={0: _upgrade_legacy},
            validator=_validate,
        )
        self._lock = threading.RLock()
        self._read_at: tuple[int, int] | None = None
        self._memory = SearchMemory()

    @property
    def storage_status(self) -> AtomicDocumentStatus:
        """Integrity of the file as of the last read."""
        return self._store.status

    def _signature(self) -> tuple[int, int] | None:
        try:
            details = self.filepath.stat()
        except OSError:
            return None
        return details.st_mtime_ns, details.st_size

    def load(self) -> SearchMemory:
        """The current searches, read again only when the file has changed.

        A damaged file is copied to the recovery folder by each read, so it is
        not read again until something replaces it.
        """
        with self._lock:
            signature = self._signature()
            if signature is None:
                self._memory = SearchMemory()
            elif signature != self._read_at:
                self._remember_document(self._store.load())
                signature = self._signature()
            self._read_at = signature
            return self._memory

    def _remember_document(self, document: dict[str, Any]) -> None:
        self._memory = SearchMemory(
            searches=tuple(
                SavedSearch(entry["name"], entry["query"]) for entry in document["searches"]
            ),
            recent=tuple(document["recent"]),
            remember_recent=document["remember_recent"],
        )

    def _change(self, mutate: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self.load()
            if self.filepath.exists() and self.storage_status.recovery_required:
                raise AtomicDocumentRecoveryError(self.storage_status.error)
            self._remember_document(self._store.update(mutate))
            self._read_at = self._signature()

    # ---- named searches ----------------------------------------------------
    @staticmethod
    def _usable(name: str, query: str) -> SavedSearch:
        """A search with tidy values, or the reason it can't be saved."""
        name, query = str(name or "").strip(), str(query or "").strip()
        if not name:
            raise ValueError(_("Give the search a name."))
        if not query:
            raise ValueError(_("Type what to search for."))
        if len(name) > MAX_NAME_CHARS:
            raise ValueError(format_message(
                "Keep the name under {limit} characters.", limit=MAX_NAME_CHARS,
            ))
        if len(query) > MAX_QUERY_CHARS:
            raise ValueError(format_message(
                "Keep the search under {limit} characters.", limit=MAX_QUERY_CHARS,
            ))
        parsed = SearchQuery(query)
        if not parsed.valid:
            raise ValueError(parsed.diagnostics[0].display)
        return SavedSearch(name, query)

    @staticmethod
    def _position(document: dict[str, Any], name: str) -> int:
        for index, entry in enumerate(document["searches"]):
            if entry["name"].casefold() == name.casefold():
                return index
        raise ValueError(format_message("There is no saved search named {name}.", name=name))

    @staticmethod
    def _refuse_taken_name(document: dict[str, Any], name: str, *, apart_from: int = -1) -> None:
        for index, entry in enumerate(document["searches"]):
            if index != apart_from and entry["name"].casefold() == name.casefold():
                raise ValueError(format_message(
                    "There is already a saved search named {name}.", name=entry["name"],
                ))

    def add(self, name: str, query: str, *, position: int | None = None) -> SavedSearch:
        """Save a new search, at the end of the list unless told otherwise."""
        search = self._usable(name, query)

        def insert(document):
            self._refuse_taken_name(document, search.name)
            entries = document["searches"]
            if len(entries) >= MAX_SAVED_SEARCHES:
                raise ValueError(format_message(
                    "You can keep up to {limit} saved searches.", limit=MAX_SAVED_SEARCHES,
                ))
            entries.insert(
                len(entries) if position is None else position,
                {"name": search.name, "query": search.query},
            )

        self._change(insert)
        return search

    def replace(self, name: str, *, new_name: str, query: str) -> SavedSearch:
        """Rename a search or change what it looks for, keeping its place."""
        search = self._usable(new_name, query)

        def edit(document):
            index = self._position(document, name)
            self._refuse_taken_name(document, search.name, apart_from=index)
            document["searches"][index] = {"name": search.name, "query": search.query}

        self._change(edit)
        return search

    def move(self, name: str, offset: int) -> None:
        """Move a search up (negative) or down the list, stopping at the ends."""
        def reorder(document):
            entries = document["searches"]
            index = self._position(document, name)
            target = max(0, min(len(entries) - 1, index + offset))
            entries.insert(target, entries.pop(index))

        self._change(reorder)

    def delete(self, name: str) -> tuple[int, SavedSearch]:
        """Remove a search, returning what it takes to `add` it back."""
        removed = {}

        def drop(document):
            index = self._position(document, name)
            removed["at"] = index, SavedSearch(**document["searches"].pop(index))

        self._change(drop)
        return removed["at"]

    # ---- recent searches ---------------------------------------------------
    def remember(self, query: str) -> bool:
        """Put a finished search at the top of the recent list.

        Nothing reaches the disk while the list is switched off. A file that
        cannot be written costs the entry, never the search itself.
        """
        query = str(query or "").strip()
        if not query or len(query) > MAX_QUERY_CHARS or not SearchQuery(query).valid:
            return False

        def record(document):
            # Asked again here: another window may have switched it off.
            if document["remember_recent"]:
                kept = [entry for entry in document["recent"] if entry != query]
                document["recent"] = [query, *kept][:MAX_RECENT_SEARCHES]

        try:
            memory = self.load()
            if not memory.remember_recent or memory.recent[:1] == (query,):
                return False
            self._change(record)
        except (OSError, ValueError, AtomicDocumentError) as exc:
            log.warning("Could not keep a recent search: %s", exc)
            return False
        return True

    def clear_recent(self) -> None:
        """Forget every recent search."""
        self._forget_recent(remember=self.load().remember_recent)

    def set_remember_recent(self, enabled: bool) -> None:
        """Switch the recent list on or off. Switching it off also empties it."""
        if enabled:
            self._change(lambda document: document.update(remember_recent=True))
        else:
            self._forget_recent(remember=False)

    def _forget_recent(self, *, remember: bool) -> None:
        def forget(document):
            document.update(recent=[], remember_recent=remember)

        # Each write keeps the version before it as a backup. The second one
        # makes sure that copy has forgotten the searches as well.
        self._change(forget)
        self._change(forget)

    # ---- recovery ----------------------------------------------------------
    def start_over(self) -> None:
        """Replace a damaged file with an empty one. Its copy stays in recovery."""
        with self._lock:
            self._store.start_over()
            self._read_at = None


__all__ = [
    "MAX_RECENT_SEARCHES", "MAX_SAVED_SEARCHES", "SavedSearch", "SavedSearchStore", "SearchMemory",
]
