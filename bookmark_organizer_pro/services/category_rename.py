"""Rename a category everywhere it is named, as one undoable step.

Bookmarks and the category list move with ``BookmarkManager.rename_category``.
Organization rules, saved searches and smart collections hold the name as
text, so they are rewritten here: a ``set_category`` action, a category
``equals``/``not_equals`` condition, a ``category:``/``cat:`` search filter and
a smart collection's category list. Looser matches (a ``contains`` condition,
a partial search filter) still describe what the user typed and stay as they
are.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from bookmark_organizer_pro.commands import Command, UndoIncomplete
from bookmark_organizer_pro.i18n import format_message, format_plural
from bookmark_organizer_pro.logging_config import log

_CATEGORY_FIELDS = {"category", "cat"}
_EXACT_OPERATORS = {"equals", "not_equals"}
_NEEDS_QUOTES = set(' \t\r\n"()\\')


def _same(left: str, right: str) -> bool:
    return str(left or "").casefold() == str(right or "").casefold()


def _quoted(value: str) -> str:
    if value and not any(char in _NEEDS_QUOTES for char in value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def rewrite_category_filters(query: str, old_name: str, new_name: str) -> str:
    """``query`` with every ``category:``/``cat:`` filter for ``old_name`` renamed."""
    from bookmark_organizer_pro.search import SearchQuery

    parts: List[str] = []
    cursor = 0
    for token in SearchQuery()._tokenize(query):
        if token.group:
            continue
        raw = token.value
        sign = "-" if raw.startswith("-") else ""
        field, colon, value = raw[len(sign):].partition(":")
        if not colon or field.lower() not in _CATEGORY_FIELDS or not _same(value, old_name):
            continue
        parts.append(query[cursor:token.start])
        parts.append(f"{sign}{field}:{_quoted(new_name)}")
        cursor = token.end
    if not parts:
        return query
    parts.append(query[cursor:])
    return "".join(parts)


def _renamed_rule(rule, old_name: str, new_name: str):
    actions = tuple(
        {**action, "value": new_name}
        if action.get("action") == "set_category" and action.get("value") == old_name
        else action
        for action in rule.actions
    )
    conditions = tuple(
        {**condition, "value": new_name}
        if condition.get("field") == "category"
        and condition.get("operator") in _EXACT_OPERATORS
        and _same(condition.get("value", ""), old_name)
        else condition
        for condition in rule.conditions
    )
    if actions == tuple(rule.actions) and conditions == tuple(rule.conditions):
        return None
    return dataclasses.replace(
        rule, actions=actions, conditions=conditions,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )


class RenameCategoryCommand(Command):
    """Rename a category and every rule, saved search and collection naming it.

    ``rules``, ``searches`` and ``collections`` are callables returning the
    store to use, so a store that can't be opened skips only its own part.
    """

    def __init__(
        self,
        manager,
        old_name: str,
        new_name: str,
        *,
        rules: Optional[Callable[[], Any]] = None,
        searches: Optional[Callable[[], Any]] = None,
        collections: Optional[Callable[[], Any]] = None,
    ):
        self.manager = manager
        self.old_name = old_name
        self.new_name = str(new_name or "").strip()
        self._open = {"rules": rules, "searches": searches, "collections": collections}
        self._rules_before: Dict[str, Any] = {}
        self._queries: List[Tuple[str, str, str]] = []
        self._filters: List[Tuple[str, List[str], List[str]]] = []
        self.skipped: List[str] = []

    def _store(self, kind: str):
        opener = self._open.get(kind)
        if opener is None:
            return None
        try:
            return opener()
        except OSError as exc:
            log.warning("Category rename skipped %s: %s", kind, exc)
            self.skipped.append(kind)
            return None

    # ---- execute ---------------------------------------------------------------
    def execute(self):
        self._rules_before, self._queries, self._filters, self.skipped = {}, [], [], []
        renamed, reason = self.manager.rename_category(self.old_name, self.new_name)
        if not renamed:
            raise ValueError(reason)
        try:
            self._rename_in_rules()
            self._rename_in_searches()
            self._rename_in_collections()
        except Exception:
            # Leave nothing half renamed: put back whatever already moved.
            try:
                self.undo()
            except Exception as exc:
                log.warning("Category rename rollback was incomplete: %s", exc)
            raise

    def _rename_in_rules(self) -> None:
        service = self._store("rules")
        if service is None:
            return
        current = service.list_rules()
        updated = []
        for rule in current:
            changed = _renamed_rule(rule, self.old_name, self.new_name)
            if changed is not None:
                self._rules_before[rule.rule_id] = rule
            updated.append(changed or rule)
        if self._rules_before:
            service.replace_all_rules(updated)

    def _rename_in_searches(self) -> None:
        store = self._store("searches")
        if store is None:
            return
        for search in store.load().searches:
            query = rewrite_category_filters(search.query, self.old_name, self.new_name)
            if query != search.query:
                store.replace(search.name, new_name=search.name, query=query)
                self._queries.append((search.name, search.query, query))

    def _rename_in_collections(self) -> None:
        manager = self._store("collections")
        if manager is None:
            return
        for collection in manager.list_all():
            before = list(collection.filters.categories)
            after = [self.new_name if _same(name, self.old_name) else name for name in before]
            if after != before:
                manager.update(
                    collection.id, filters=dataclasses.replace(collection.filters, categories=after),
                )
                self._filters.append((collection.id, before, after))

    # ---- undo ------------------------------------------------------------------
    def undo(self):
        renamed, reason = self.manager.rename_category(self.new_name, self.old_name)
        if not renamed:
            raise UndoIncomplete(
                format_message("The category wasn't renamed back. {reason}", reason=reason),
                retryable=False,
            )
        if self._rules_before:
            service = self._store("rules")
            if service is not None:
                service.replace_all_rules([
                    self._rules_before.get(rule.rule_id, rule) for rule in service.list_rules()
                ])
        if self._queries:
            store = self._store("searches")
            if store is not None:
                memory = store.load()
                for name, before, after in self._queries:
                    search = memory.named(name)
                    if search is not None and search.query == after:
                        store.replace(name, new_name=search.name, query=before)
        if self._filters:
            manager = self._store("collections")
            if manager is not None:
                for collection_id, before, after in self._filters:
                    collection = manager.get(collection_id)
                    if collection is not None and list(collection.filters.categories) == after:
                        manager.update(
                            collection_id,
                            filters=dataclasses.replace(collection.filters, categories=before),
                        )

    # ---- reporting -------------------------------------------------------------
    @property
    def counts(self) -> Dict[str, int]:
        return {
            "rules": len(self._rules_before),
            "searches": len(self._queries),
            "collections": len(self._filters),
        }

    def summary(self) -> str:
        counts = self.counts
        message = format_message("Renamed category to: {name}", name=self.new_name)
        changed = [
            format_plural("{count} rule", "{count} rules", counts["rules"], count=counts["rules"]),
            format_plural(
                "{count} saved search", "{count} saved searches",
                counts["searches"], count=counts["searches"],
            ),
            format_plural(
                "{count} smart collection", "{count} smart collections",
                counts["collections"], count=counts["collections"],
            ),
        ]
        message = format_message(
            "{message}. Updated {rules}, {searches} and {collections}.",
            message=message, rules=changed[0], searches=changed[1], collections=changed[2],
        )
        if self.skipped:
            message = format_message(
                "{message} Some saved filters couldn't be opened, so check them by hand.",
                message=message,
            )
        return message

    def description(self) -> str:
        return format_message("Rename category to {name}", name=self.new_name)
