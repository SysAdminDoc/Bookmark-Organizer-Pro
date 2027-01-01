"""Search engine with advanced query parsing and fuzzy matching."""

import re as stdlib_re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import regex as safe_regex

from .i18n import N_, _
from .logging_config import log
from .models import Bookmark


MAX_REGEX_PATTERN_LENGTH = 250
MAX_REGEX_SEARCH_TEXT = 20_000
REGEX_MATCH_TIMEOUT_SECONDS = 0.02
REGEX_QUERY_BUDGET_SECONDS = 0.5
# Every clause is checked against every bookmark, so a long query from a
# server client costs the whole library many times over. Refuse it up front.
MAX_SEARCH_QUERY_CHARS = 1_000
MAX_SEARCH_QUERY_TERMS = 32
HAS_FILTER_VALUES = frozenset({"notes", "tags", "highlights", "snapshot", "transcript", "redirect"})


def search_input_problem(query: str) -> str:
    """Why a search string is refused before any matching runs, or ''."""
    text = str(query or "")
    if len(text) > MAX_SEARCH_QUERY_CHARS:
        return (
            f"The search is {len(text)} characters long; the limit is "
            f"{MAX_SEARCH_QUERY_CHARS}."
        )
    terms = len(text.split())
    if terms > MAX_SEARCH_QUERY_TERMS:
        return f"The search has {terms} terms; the limit is {MAX_SEARCH_QUERY_TERMS}."
    return ""

# Titles and descriptions go through the catalog. The query examples stay out
# of it: they are the syntax itself, and a translated "is:pinned" finds nothing.
_SYNTAX_HELP_SECTIONS: Tuple[Tuple[str, Tuple[Tuple[str, str], ...]], ...] = (
    (N_("Basic Search:"), (
        ("python flask", N_('Search for "python" AND "flask"')),
        ('"exact phrase"', N_("Search for exact phrase")),
        ('"go"', N_("One quoted word matches whole words only")),
        ("python OR rust", N_("Match either AND group")),
        ("-deprecated", N_("Exclude a matching clause")),
        ("(python OR rust) -beta", N_("Parentheses group OR and exclusion")),
        ("-(draft OR old)", N_("Exclude everything the group matches")),
    )),
    (N_("Field Filters:"), (
        ("title:python", N_("Search title only")),
        ("url:docs.example", N_("Search URL only")),
    )),
    (N_("Domain Filter:"), (
        ("domain:github.com", N_("Only bookmarks from github.com")),
    )),
    (N_("Tag Filter:"), (
        ("tag:python  or  #python", N_('Bookmarks with tag "python"')),
    )),
    (N_("Category Filter:"), (
        ("category:Development", N_("Bookmarks in Development category")),
        ("cat:AI", N_("Short form")),
    )),
    (N_("Date Filters:"), (
        ("after:2024-01-01", N_("Created after date")),
        ("before:2024-06-01", N_("Created before date")),
    )),
    (N_("Status Filters:"), (
        ("is:pinned", N_("Pinned bookmarks")),
        ("is:in-progress", N_("Reader items currently in progress")),
        ("is:finished", N_("Reader items marked finished")),
        ("is:unread", N_("Reader items not started")),
        ("is:archived", N_("Archived bookmarks")),
        ("is:broken", N_("Broken links")),
        ("is:stale", N_("Not visited in 90+ days")),
    )),
    (N_("Content Filters:"), (
        ("content:keyword", N_("Search extracted page text")),
        ("has:notes", N_("Has notes")),
        ("has:tags", N_("Has tags")),
        ("has:highlights", N_("Has reader highlights")),
        ("has:snapshot", N_("Has a saved page copy")),
        ("has:transcript", N_("Has a video transcript")),
        ("has:redirect", N_("The link check found a redirect")),
        ("visits:>5", N_("Visited more than 5 times")),
    )),
    (N_("Reminders:"), (
        ("remind:due", N_("The remind-on date is today or past")),
        ("remind:set", N_("Has a remind-on date")),
    )),
    (N_("Regex Search:"), (
        ("regex:pattern", N_("Search with a time-bounded regular expression")),
        ('regex:"a\\s+b"', N_("Quote patterns that contain spaces")),
    )),
    (N_("Grammar:"), (
        ('query := and_expr ("OR" and_expr)*', ""),
        ('and_expr := unary (("AND")? unary)*', ""),
        ('unary := ["-"] ("(" query ")" | clause)', ""),
        ('clause := term | field ":" value', ""),
    )),
    (N_("Malformed queries return no results and identify the error column."), ()),
    (N_("Examples:"), (
        ("domain:github.com python", N_("GitHub Python repos")),
        ("#tutorial after:2024-01-01", N_("Recent tutorials")),
        ("is:stale cat:Shopping", N_("Stale shopping bookmarks")),
    )),
)


@dataclass(frozen=True)
class SearchDiagnostic:
    """A parser or evaluator error with an exact source span."""

    code: str
    message: str
    start: int
    end: int

    @property
    def display(self) -> str:
        return f"Column {self.start + 1}: {self.message}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "start": self.start,
            "end": self.end,
            "column": self.start + 1,
        }


@dataclass(frozen=True)
class SearchClause:
    """One normalized search predicate."""

    kind: str
    value: Any
    start: int
    end: int
    operator: str = ""
    negated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        value = self.value
        if isinstance(value, datetime):
            value = value.isoformat()
        return {
            "kind": self.kind,
            "value": value,
            "operator": self.operator,
            "negated": self.negated,
            "start": self.start,
            "end": self.end,
        }


@dataclass(frozen=True)
class SearchAST:
    """An OR-of-AND-groups query tree."""

    groups: Tuple[Tuple[SearchClause, ...], ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": "or",
            "groups": [
                {
                    "type": "and",
                    "clauses": [clause.to_dict() for clause in group],
                }
                for group in self.groups
            ],
        }


@dataclass(frozen=True)
class _SearchToken:
    value: str
    start: int
    end: int
    quoted: bool = False
    # "(" or "-(" opens a group and ")" closes one. Empty for every other token.
    group: str = ""


class _QueryTooComplex(Exception):
    """Raised when expanding parentheses would make too many AND groups."""


# Parentheses are expanded into the OR-of-AND form the matcher runs, and a
# negated group multiplies out. This caps what one query may grow into.
MAX_SEARCH_AND_GROUPS = 64


def migrate_legacy_search_query(query: str) -> str:
    """Convert the former whole-query /pattern/ syntax to explicit regex: syntax."""
    value = str(query or "")
    stripped = value.strip()
    if len(stripped) >= 2 and stripped.startswith("/") and stripped.endswith("/"):
        pattern = stripped[1:-1]
        escaped = pattern.replace("\\", "\\\\").replace('"', '\\"')
        return f'regex:"{escaped}"'
    return value


class SearchQuery:
    """Parses and represents advanced search queries.

    Grammar::

        query    := and_expr ("OR" and_expr)*
        and_expr := unary (("AND")? unary)*
        unary    := ["-"] ("(" query ")" | clause)
        clause   := term | field ":" value

    Adjacent clauses imply AND. OR has lower precedence. Quoted values may
    contain spaces, and one quoted word matches whole words. Groups are
    expanded into the same OR-of-AND tree the matcher runs. Invalid input
    produces positional diagnostics and never evaluates as a broader query.
    """

    def __init__(self, raw_query: str = ""):
        self.raw_query = str(raw_query or "")
        self.diagnostics: List[SearchDiagnostic] = []
        self.ast = SearchAST(())
        self.text_terms: List[str] = []
        self.or_terms: List[str] = []
        self.excluded_terms: List[str] = []
        self.domain_filters: List[str] = []
        self.tag_filters: List[str] = []
        self.category_filters: List[str] = []
        self.title_filters: List[str] = []
        self.url_filters: List[str] = []
        self.date_after: Optional[datetime] = None
        self.date_before: Optional[datetime] = None
        self.has_notes: Optional[bool] = None
        self.has_tags: Optional[bool] = None
        self.has_highlights: Optional[bool] = None
        self.has_snapshot: Optional[bool] = None
        self.has_transcript: Optional[bool] = None
        self.has_redirect: Optional[bool] = None
        self.is_pinned: Optional[bool] = None
        self.is_archived: Optional[bool] = None
        self.is_broken: Optional[bool] = None
        self.is_stale: Optional[bool] = None
        self.min_visits: Optional[int] = None
        self.content_filters: List[str] = []
        self.is_regex: bool = False
        self.regex_pattern: Optional[Any] = None
        self._regex_patterns: Dict[Tuple[int, int], Any] = {}
        self._evaluation_deadline: Optional[float] = None
        self._runtime_error_codes: set[str] = set()

        if self.raw_query:
            self._parse(self.raw_query)

    @property
    def valid(self) -> bool:
        return not self.diagnostics

    @staticmethod
    def _safe_compile_regex(pattern: str) -> Any:
        try:
            return safe_regex.compile(pattern, safe_regex.IGNORECASE)
        except (safe_regex.error, ValueError, OverflowError):
            return None

    def _diagnose(self, code: str, message: str, start: int, end: int) -> None:
        self.diagnostics.append(
            SearchDiagnostic(code, message, max(0, start), max(start + 1, end))
        )

    def _tokenize(self, query: str) -> List[_SearchToken]:
        tokens: List[_SearchToken] = []
        chars: List[str] = []
        token_start: Optional[int] = None
        quote_start: Optional[int] = None
        token_was_quoted = False
        index = 0

        while index < len(query):
            char = query[index]
            if token_start is None and char.isspace():
                index += 1
                continue
            if token_start is None:
                token_start = index

            if quote_start is None and char == "(" and not token_was_quoted and "".join(chars) in {"", "-"}:
                marker = "-(" if chars else "("
                tokens.append(_SearchToken(marker, token_start, index + 1, group=marker))
                chars = []
                token_start = None
                index += 1
                continue

            if quote_start is None and char == ")":
                current = "".join(chars)
                # A ")" closing a "(" inside the value, as in a Wikipedia
                # address or an unquoted regex, belongs to the value.
                if current.count("(") <= current.count(")"):
                    if current or token_was_quoted:
                        tokens.append(_SearchToken(current, token_start, index, quoted=token_was_quoted))
                    tokens.append(_SearchToken(")", index, index + 1, group=")"))
                    chars = []
                    token_start = None
                    token_was_quoted = False
                    index += 1
                    continue

            if char == '"':
                token_was_quoted = True
                if quote_start is None:
                    quote_start = index
                else:
                    quote_start = None
                index += 1
                continue

            if (
                quote_start is not None
                and char == "\\"
                and index + 1 < len(query)
                and query[index + 1] in {'"', "\\"}
            ):
                chars.append(query[index + 1])
                index += 2
                continue

            if char.isspace() and quote_start is None:
                tokens.append(
                    _SearchToken(
                        "".join(chars),
                        token_start,
                        index,
                        quoted=token_was_quoted,
                    )
                )
                chars = []
                token_start = None
                token_was_quoted = False
            else:
                chars.append(char)
            index += 1

        if token_start is not None:
            tokens.append(
                _SearchToken(
                    "".join(chars),
                    token_start,
                    len(query),
                    quoted=token_was_quoted,
                )
            )
        if quote_start is not None:
            self._diagnose(
                "unclosed_quote",
                "Quoted values must end with a matching quote.",
                quote_start,
                len(query),
            )
        return tokens

    def _parse(self, query: str) -> None:
        if len(query) > MAX_SEARCH_QUERY_CHARS:
            self._diagnose(
                "query_too_long",
                f"Searches are limited to {MAX_SEARCH_QUERY_CHARS} characters.",
                MAX_SEARCH_QUERY_CHARS,
                len(query),
            )
            return
        stripped = query.strip()
        if len(stripped) >= 2 and stripped.startswith("/") and stripped.endswith("/"):
            start = query.find("/")
            self._diagnose(
                "legacy_regex_syntax",
                "Use the explicit regex: prefix instead of /pattern/.",
                start,
                start + len(stripped),
            )
            return

        tokens = self._tokenize(query)
        terms = [
            token for token in tokens
            if not token.group and (token.quoted or token.value.upper() not in {"AND", "OR"})
        ]
        if len(terms) > MAX_SEARCH_QUERY_TERMS:
            extra = terms[MAX_SEARCH_QUERY_TERMS]
            self._diagnose(
                "too_many_terms",
                f"Searches are limited to {MAX_SEARCH_QUERY_TERMS} terms.",
                extra.start,
                len(query),
            )
            return

        # One frame per open parenthesis. Each frame collects OR groups of AND
        # nodes, and every node is already in OR-of-AND form.
        frames: List[Dict[str, Any]] = [self._new_frame(None)]
        try:
            for token in tokens:
                frame = frames[-1]
                if token.group in {"(", "-("}:
                    frames.append(self._new_frame(token))
                    continue
                if token.group == ")":
                    if len(frames) == 1:
                        self._diagnose(
                            "unbalanced_group", "This ) has no ( before it.", token.start, token.end,
                        )
                        continue
                    self._close_frame(frames, token)
                    continue

                operator = token.value.upper()
                if not token.quoted and operator in {"AND", "OR"}:
                    frame["last"] = token
                    if frame["expecting"]:
                        self._diagnose(
                            "unexpected_operator",
                            f"{operator} must follow a search clause.",
                            token.start,
                            token.end,
                        )
                        frame["previous"] = operator
                        continue
                    if operator == "OR":
                        frame["groups"].append([])
                    frame["expecting"] = True
                    frame["previous"] = operator
                    continue

                clause = self._parse_clause(token)
                if clause is not None:
                    frame["groups"][-1].append(((clause,),))
                    frame["expecting"] = False
                    frame["previous"] = ""

            root = frames[0]
            if tokens and root["expecting"] and root["previous"]:
                last = tokens[-1]
                self._diagnose(
                    "trailing_operator",
                    f"{root['previous']} must be followed by a search clause.",
                    last.start,
                    last.end,
                )
            for frame in frames[1:]:
                opener = frame["opener"]
                self._diagnose(
                    "unbalanced_group", "This ( is never closed.", opener.start, opener.end,
                )

            if self.diagnostics:
                self.ast = SearchAST(())
                return
            groups = self._frame_dnf(root)
        except _QueryTooComplex:
            self._diagnose(
                "query_too_complex",
                f"The parentheses expand to more than {MAX_SEARCH_AND_GROUPS} alternatives.",
                0,
                len(query),
            )
            self.ast = SearchAST(())
            return

        normalized_groups = tuple(tuple(group) for group in groups if group)
        self.ast = SearchAST(normalized_groups)
        self._populate_compatibility_fields()

    @staticmethod
    def _new_frame(opener: Optional[_SearchToken]) -> Dict[str, Any]:
        return {
            "opener": opener,
            "groups": [[]],
            "expecting": True,
            "previous": "",
            "last": None,
        }

    def _close_frame(self, frames: List[Dict[str, Any]], closer: _SearchToken) -> None:
        frame = frames.pop()
        opener = frame["opener"]
        if frame["expecting"] and frame["previous"]:
            last = frame["last"] or closer
            self._diagnose(
                "trailing_operator",
                f"{frame['previous']} must be followed by a search clause.",
                last.start,
                last.end,
            )
            return
        if not any(frame["groups"]):
            self._diagnose(
                "empty_group", "Parentheses must hold a search clause.", opener.start, closer.end,
            )
            return
        dnf = self._frame_dnf(frame)
        if opener.group == "-(":
            dnf = self._negate_dnf(dnf)
        parent = frames[-1]
        parent["groups"][-1].append(tuple(dnf))
        parent["expecting"] = False
        parent["previous"] = ""

    @staticmethod
    def _frame_dnf(frame: Dict[str, Any]) -> List[Tuple[SearchClause, ...]]:
        """OR the frame's groups, each the AND (cross product) of its nodes."""
        result: List[Tuple[SearchClause, ...]] = []
        for group in frame["groups"]:
            if not group:
                continue
            product: List[Tuple[SearchClause, ...]] = [()]
            for node in group:
                product = [left + right for left in product for right in node]
                if len(product) > MAX_SEARCH_AND_GROUPS:
                    raise _QueryTooComplex()
            result.extend(product)
            if len(result) > MAX_SEARCH_AND_GROUPS:
                raise _QueryTooComplex()
        return result

    @staticmethod
    def _negate_dnf(dnf: List[Tuple[SearchClause, ...]]) -> List[Tuple[SearchClause, ...]]:
        """NOT (a b OR c) is (NOT a OR NOT b) AND NOT c, multiplied back out."""
        result: List[Tuple[SearchClause, ...]] = [()]
        for conjunction in dnf:
            result = [
                accumulated + (replace(clause, negated=not clause.negated),)
                for accumulated in result
                for clause in conjunction
            ]
            if len(result) > MAX_SEARCH_AND_GROUPS:
                raise _QueryTooComplex()
        return result

    def _parse_clause(self, token: _SearchToken) -> Optional[SearchClause]:
        raw = token.value
        negated = raw.startswith("-")
        if negated:
            raw = raw[1:]
        if not raw:
            self._diagnose(
                "empty_negation" if negated else "empty_term",
                (
                    "Negation must be followed by a term or filter."
                    if negated
                    else "Search terms cannot be empty."
                ),
                token.start,
                token.end,
            )
            return None

        if raw.startswith("#"):
            value = raw[1:].strip()
            if not value:
                self._diagnose(
                    "empty_filter", "Tag shorthand requires a value.", token.start, token.end
                )
                return None
            return SearchClause("tag", value, token.start, token.end, negated=negated)

        if ":" not in raw or stdlib_re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", raw):
            # One quoted word matches whole words, so "go" stops finding
            # "google". A quoted phrase with spaces is still a plain substring.
            kind = "word" if token.quoted and not any(char.isspace() for char in raw) else "term"
            return SearchClause(kind, raw, token.start, token.end, negated=negated)

        field, value = raw.split(":", 1)
        field_lower = field.lower()
        aliases = {"cat": "category"}
        allowed_fields = {
            "domain", "tag", "category", "title", "url", "content",
            "after", "before", "has", "is", "visits", "regex", "remind",
        }
        field_lower = aliases.get(field_lower, field_lower)
        if field_lower not in allowed_fields:
            self._diagnose(
                "unknown_field",
                f"Unknown search field '{field}'.",
                token.start,
                token.start + len(field),
            )
            return None
        if not value.strip():
            self._diagnose(
                "empty_filter",
                f"The {field}: filter requires a value.",
                token.start,
                token.end,
            )
            return None
        value = value.strip()

        if field_lower == "domain":
            value = value.lower().removeprefix("www.")
            if not value or any(char.isspace() for char in value):
                self._diagnose(
                    "invalid_domain",
                    "domain: requires one hostname.",
                    token.start,
                    token.end,
                )
                return None
        elif field_lower in {"after", "before"}:
            try:
                value = self._parse_date(value)
            except (TypeError, ValueError):
                self._diagnose(
                    "invalid_date",
                    f"{field}: requires an ISO date such as 2026-07-29.",
                    token.start,
                    token.end,
                )
                return None
        elif field_lower == "has":
            value = value.lower()
            if value not in HAS_FILTER_VALUES:
                self._diagnose(
                    "invalid_has_filter",
                    "has: supports notes, tags, highlights, snapshot, transcript or redirect.",
                    token.start,
                    token.end,
                )
                return None
        elif field_lower == "is":
            value = value.lower()
            if value not in {
                "pinned", "archived", "broken", "stale", "recent", "untagged",
                "in-progress", "finished", "unread",
            }:
                self._diagnose(
                    "invalid_status_filter",
                    "is: supports pinned, archived, broken, stale, recent, untagged, in-progress, finished, or unread.",
                    token.start,
                    token.end,
                )
                return None
        elif field_lower == "remind":
            value = value.lower()
            if value not in {"due", "set"}:
                self._diagnose(
                    "invalid_remind_filter",
                    "remind: supports due or set.",
                    token.start,
                    token.end,
                )
                return None
        elif field_lower == "visits":
            match = stdlib_re.fullmatch(r"(>=|<=|>|<|=)?(\d+)", value)
            if not match:
                self._diagnose(
                    "invalid_visits_filter",
                    "visits: requires a non-negative integer with =, >, >=, <, or <=.",
                    token.start,
                    token.end,
                )
                return None
            operator = match.group(1) or ">="
            return SearchClause(
                "visits",
                int(match.group(2)),
                token.start,
                token.end,
                operator=operator,
                negated=negated,
            )
        elif field_lower == "regex":
            if len(value) > MAX_REGEX_PATTERN_LENGTH:
                self._diagnose(
                    "regex_too_long",
                    f"regex: patterns are limited to {MAX_REGEX_PATTERN_LENGTH} characters.",
                    token.start,
                    token.end,
                )
                return None
            compiled = self._safe_compile_regex(value)
            if compiled is None:
                self._diagnose(
                    "invalid_regex",
                    "regex: contains an invalid regular expression.",
                    token.start,
                    token.end,
                )
                return None
            self._regex_patterns[(token.start, token.end)] = compiled

        return SearchClause(
            field_lower,
            value,
            token.start,
            token.end,
            negated=negated,
        )

    def _populate_compatibility_fields(self) -> None:
        for group_index, group in enumerate(self.ast.groups):
            for clause in group:
                if clause.kind in {"term", "word"}:
                    if clause.negated:
                        self.excluded_terms.append(str(clause.value))
                    elif group_index:
                        self.or_terms.append(str(clause.value))
                    else:
                        self.text_terms.append(str(clause.value))
                elif clause.negated:
                    continue
                elif clause.kind == "domain":
                    self.domain_filters.append(str(clause.value))
                elif clause.kind == "tag":
                    self.tag_filters.append(str(clause.value))
                elif clause.kind == "category":
                    self.category_filters.append(str(clause.value))
                elif clause.kind == "title":
                    self.title_filters.append(str(clause.value))
                elif clause.kind == "url":
                    self.url_filters.append(str(clause.value))
                elif clause.kind == "content":
                    self.content_filters.append(str(clause.value))
                elif clause.kind == "after":
                    self.date_after = clause.value
                elif clause.kind == "before":
                    self.date_before = clause.value
                elif clause.kind == "has":
                    setattr(self, f"has_{clause.value}", True)
                elif clause.kind == "is" and clause.value in {
                    "pinned", "archived", "broken", "stale", "in-progress", "finished", "unread",
                }:
                    setattr(self, f"is_{clause.value}", True)
                elif clause.kind == "visits" and clause.operator in {">", ">="}:
                    self.min_visits = int(clause.value) + (1 if clause.operator == ">" else 0)
                elif clause.kind == "regex":
                    self.is_regex = True
                    self.regex_pattern = self._regex_patterns.get((clause.start, clause.end))

    @staticmethod
    def _parse_date(value: str) -> datetime:
        """Parse an ISO date and normalize timezone-aware values to naive UTC."""
        if not stdlib_re.fullmatch(
            r"\d{4}-\d{2}-\d{2}(?:[Tt ][0-9:.]+(?:[Zz]|[+-]\d{2}:\d{2})?)?",
            value,
        ):
            raise ValueError("not an ISO date")
        parsed = datetime.fromisoformat(value.replace("z", "+00:00").replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed

    def begin_evaluation(self) -> None:
        """Reset runtime diagnostics and start the total regex budget."""
        self.diagnostics = [
            diagnostic
            for diagnostic in self.diagnostics
            if not diagnostic.code.startswith("regex_runtime_")
        ]
        self._runtime_error_codes.clear()
        self._evaluation_deadline = time.monotonic() + REGEX_QUERY_BUDGET_SECONDS

    def _runtime_error(self, code: str, message: str, clause: SearchClause) -> None:
        if code in self._runtime_error_codes:
            return
        self._runtime_error_codes.add(code)
        self._diagnose(code, message, clause.start, clause.end)

    @staticmethod
    def _searchable_text(bookmark: Bookmark) -> str:
        return " ".join(
            (
                bookmark.title,
                bookmark.url,
                bookmark.notes,
                bookmark.description,
                bookmark.category,
                bookmark.parent_category,
                " ".join(bookmark.tags),
                " ".join(getattr(bookmark, "ai_tags", [])),
            )
        )

    @staticmethod
    def _bookmark_created_at(bookmark: Bookmark) -> Optional[datetime]:
        try:
            parsed = datetime.fromisoformat(bookmark.created_at.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
            return parsed
        except (AttributeError, TypeError, ValueError):
            return None

    def _matches_clause(self, clause: SearchClause, bookmark: Bookmark) -> bool:
        value = clause.value
        value_lower = str(value).lower()
        all_tags = list(bookmark.tags) + list(getattr(bookmark, "ai_tags", []))

        if clause.kind == "term":
            matched = value_lower in self._searchable_text(bookmark).lower()
        elif clause.kind == "word":
            matched = bool(_whole_word(value_lower).search(self._searchable_text(bookmark)))
        elif clause.kind == "domain":
            domain = bookmark.domain.lower()
            matched = domain == value_lower or domain.endswith("." + value_lower)
        elif clause.kind == "tag":
            prefix = value_lower + "/"
            matched = any(
                tag.lower() == value_lower or tag.lower().startswith(prefix)
                for tag in all_tags
            )
        elif clause.kind == "category":
            matched = (
                value_lower in bookmark.category.lower()
                or value_lower in bookmark.parent_category.lower()
            )
        elif clause.kind == "title":
            matched = value_lower in bookmark.title.lower()
        elif clause.kind == "url":
            matched = value_lower in bookmark.url.lower()
        elif clause.kind == "content":
            body = "\n".join(
                filter(
                    None,
                    [
                        _load_extracted_text(bookmark.id),
                        _load_youtube_transcript(bookmark.id, bookmark.youtube_transcript_path),
                    ],
                )
            )
            matched = bool(body) and value_lower in body.lower()
        elif clause.kind in {"after", "before"}:
            created = self._bookmark_created_at(bookmark)
            matched = created is not None and (
                created >= value if clause.kind == "after" else created <= value
            )
        elif clause.kind == "has":
            if value == "notes":
                matched = bool(bookmark.notes)
            elif value == "tags":
                matched = bool(all_tags)
            elif value == "highlights":
                matched = _bookmark_key(bookmark) in _highlighted_bookmark_ids()
            elif value == "snapshot":
                matched = bool(getattr(bookmark, "snapshot_path", ""))
            elif value == "transcript":
                matched = bool(getattr(bookmark, "youtube_transcript_path", ""))
            else:
                custom = getattr(bookmark, "custom_data", None)
                matched = isinstance(custom, dict) and bool(custom.get("redirect_url"))
        elif clause.kind == "is":
            if value == "pinned":
                matched = bookmark.is_pinned
            elif value == "archived":
                matched = bookmark.is_archived
            elif value == "broken":
                matched = not bookmark.is_valid
            elif value == "stale":
                matched = bookmark.is_stale
            elif value == "untagged":
                matched = not all_tags
            elif value == "in-progress":
                matched = getattr(bookmark, "reader_progress_state", "unread") == "in_progress"
            elif value == "finished":
                matched = getattr(bookmark, "reader_progress_state", "unread") == "finished"
            elif value == "unread":
                matched = getattr(bookmark, "reader_progress_state", "unread") == "unread"
            else:
                created = self._bookmark_created_at(bookmark)
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                matched = created is not None and created >= now - timedelta(days=7)
        elif clause.kind == "remind":
            due = getattr(bookmark, "reminder_due", None)
            if value == "due":
                matched = bool(due and due())
            else:
                matched = bool(getattr(bookmark, "remind_on", ""))
        elif clause.kind == "visits":
            count = bookmark.visit_count
            matched = {
                ">": count > value,
                ">=": count >= value,
                "=": count == value,
                "<": count < value,
                "<=": count <= value,
            }[clause.operator]
        elif clause.kind == "regex":
            if (
                self._evaluation_deadline is not None
                and time.monotonic() >= self._evaluation_deadline
            ):
                self._runtime_error(
                    "regex_runtime_budget",
                    "Regular-expression search exceeded its total time budget.",
                    clause,
                )
                return False
            compiled = self._regex_patterns[(clause.start, clause.end)]
            searchable = self._searchable_text(bookmark)[:MAX_REGEX_SEARCH_TEXT]
            try:
                matched = bool(
                    compiled.search(searchable, timeout=REGEX_MATCH_TIMEOUT_SECONDS)
                )
            except (TimeoutError, RecursionError, MemoryError):
                self._runtime_error(
                    "regex_runtime_timeout",
                    "Regular-expression evaluation exceeded its time budget.",
                    clause,
                )
                return False
        else:  # pragma: no cover - parser constrains kinds
            matched = False

        return not matched if clause.negated else matched

    @staticmethod
    def _is_plain_word(clause: SearchClause) -> bool:
        # A bare word can't hold a space, so a term with one was a quoted phrase.
        return (clause.kind == "term" and not clause.negated
                and not any(char.isspace() for char in str(clause.value)))

    def meaning_text(self) -> str:
        """The plain words, the only part of a query that's matched by meaning.

        Filters, quoted words and exclusions stay exact, so they never go to
        the embedding or the full-text index's own query parser.
        """
        if not self.valid:
            return ""
        words: List[str] = []
        for group in self.ast.groups:
            for clause in group:
                if self._is_plain_word(clause) and clause.value not in words:
                    words.append(clause.value)
        return " ".join(words)

    def matches_besides_words(self, bookmark: Bookmark) -> bool:
        """Whether a bookmark found by meaning meets everything but the plain words."""
        if not self.valid or not self.ast.groups:
            return False
        if self._evaluation_deadline is None:
            self.begin_evaluation()
        matched = any(
            all(self._matches_clause(clause, bookmark)
                for clause in group if not self._is_plain_word(clause))
            for group in self.ast.groups
        )
        return matched and self.valid

    def matches(self, bookmark: Bookmark) -> bool:
        """Check if a bookmark matches this query, failing closed on errors."""
        if not self.valid or not self.ast.groups:
            return False
        if self._evaluation_deadline is None:
            self.begin_evaluation()
        matched = any(
            all(self._matches_clause(clause, bookmark) for clause in group)
            for group in self.ast.groups
        )
        return matched and self.valid


class SearchEngine:
    """Full-text search engine for bookmarks with relevance scoring."""

    def __init__(self):
        self.last_diagnostics: List[SearchDiagnostic] = []
        self.last_ast = SearchAST(())

    def search(self, bookmarks: List[Bookmark], query: str,
               fuzzy: bool = False) -> List[Tuple[Bookmark, float]]:
        """Search bookmarks with query. Returns (bookmark, relevance_score) tuples.

        Also leaves the diagnostics on ``last_diagnostics`` for the desktop,
        which searches on one thread. A server answering several clients at
        once calls :meth:`search_with_diagnostics` instead.
        """
        results, diagnostics, ast = self._search(bookmarks, query)
        self.last_diagnostics = diagnostics
        self.last_ast = ast
        return results

    def search_with_diagnostics(
        self, bookmarks: List[Bookmark], query: str,
    ) -> Tuple[List[Tuple[Bookmark, float]], List[SearchDiagnostic]]:
        """Search and return this query's own diagnostics with its results."""
        results, diagnostics, _ast = self._search(bookmarks, query)
        return results, diagnostics

    def _search(
        self, bookmarks: List[Bookmark], query: str,
    ) -> Tuple[List[Tuple[Bookmark, float]], List[SearchDiagnostic], SearchAST]:
        query = str(query or "")
        if not query.strip():
            return [], [], SearchAST(())

        parsed = SearchQuery(query)
        if not parsed.valid:
            return [], list(parsed.diagnostics), parsed.ast

        parsed.begin_evaluation()

        results = []
        for bm in bookmarks:
            if parsed.matches(bm):
                score = self._calculate_relevance(bm, parsed)
                results.append((bm, score))
            if not parsed.valid:
                return [], list(parsed.diagnostics), parsed.ast

        results.sort(key=lambda x: x[1], reverse=True)
        return results, list(parsed.diagnostics), parsed.ast

    def _calculate_relevance(self, bookmark: Bookmark, query: SearchQuery) -> float:
        """Calculate relevance score for a bookmark"""
        score = 1.0

        for term in query.text_terms + query.or_terms:
            term_lower = term.lower()
            if term_lower in bookmark.title.lower():
                score += 2.0
            if term_lower in bookmark.url.lower():
                score += 1.0
            if term_lower == bookmark.domain.lower():
                score += 3.0

        if bookmark.is_pinned:
            score += 1.0
        if bookmark.visit_count > 0:
            score += min(0.5, bookmark.visit_count * 0.1)
        if bookmark.age_days < 7:
            score += 0.3
        elif bookmark.age_days < 30:
            score += 0.1

        return score

    @staticmethod
    def syntax_help_title() -> str:
        return _("Search Syntax:")

    @staticmethod
    def syntax_help_sections() -> List[Tuple[str, List[Tuple[str, str]]]]:
        """Return the help as (title, [(query example, description)]) in the active language.

        Only titles and descriptions are translated. A row with no description
        is a grammar line, and a section with no rows is a note.
        """
        return [
            (_(title), [(example, _(description) if description else "") for example, description in rows])
            for title, rows in _SYNTAX_HELP_SECTIONS
        ]

    @staticmethod
    def get_syntax_help() -> str:
        """Plain-text help with every description starting in the same column."""
        sections = SearchEngine.syntax_help_sections()
        width = max(len(example) for _title, rows in sections for example, description in rows if description)
        lines = ["", SearchEngine.syntax_help_title()]
        for title, rows in sections:
            lines.extend(["", title])
            for example, description in rows:
                lines.append(f"  {example.ljust(width)}   {description}".rstrip())
        return "\n".join(lines) + "\n"


@lru_cache(maxsize=256)
def _whole_word(word: str) -> Any:
    # Not \b: a word like "c++" ends in a non-word character, where \b fails.
    return stdlib_re.compile(rf"(?<!\w){stdlib_re.escape(word)}(?!\w)", stdlib_re.IGNORECASE)


def _bookmark_key(bookmark: Bookmark) -> int:
    try:
        return int(bookmark.id)
    except (AttributeError, TypeError, ValueError):
        return -1


# (file, mtime, size) of the highlight store and the bookmark ids it holds, so
# has:highlights reads the file once and again only after it changes.
_HIGHLIGHT_IDS: Tuple[Optional[Tuple[str, int, int]], frozenset] = (None, frozenset())


def _highlighted_bookmark_ids() -> frozenset:
    global _HIGHLIGHT_IDS
    from . import constants as app_constants

    path = app_constants.READER_ANNOTATIONS_FILE
    try:
        stat = path.stat()
    except OSError:
        return frozenset()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _HIGHLIGHT_IDS[0] != key:
        from .services.reader_annotations import ReaderAnnotationStore

        try:
            ids = frozenset(int(item.bookmark_id) for item in ReaderAnnotationStore(path).list_all())
        except Exception as exc:
            log.warning("has:highlights could not read the highlight store: %s", exc)
            return frozenset()
        _HIGHLIGHT_IDS = (key, ids)
    return _HIGHLIGHT_IDS[1]


@lru_cache(maxsize=256)
def _load_extracted_text(bookmark_id: int) -> str:
    """Load extracted page text for a bookmark, cached for search sessions."""
    from .constants import EXTRACTED_DIR
    path = EXTRACTED_DIR / f"{bookmark_id}.txt"
    try:
        if path.exists():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


@lru_cache(maxsize=256)
def _load_youtube_transcript(bookmark_id: int, path_value: str = "") -> str:
    """Load one opt-in transcript without allowing paths outside app data."""

    from .constants import APP_DIR, YOUTUBE_TRANSCRIPTS_DIR
    from pathlib import Path

    path = Path(path_value).expanduser() if path_value else None
    if path is None:
        matches = sorted(YOUTUBE_TRANSCRIPTS_DIR.glob(f"{int(bookmark_id)}.*.txt"))
        path = matches[-1] if matches else None
    if path is None:
        return ""
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(APP_DIR.resolve()):
            return ""
        return resolved.read_text(encoding="utf-8", errors="replace")[:2_000_000]
    except (OSError, ValueError):
        return ""


def levenshtein_distance(s1: str, s2: str) -> int:
    """Calculate Levenshtein distance between two strings"""
    if len(s1) < len(s2):
        return levenshtein_distance(s2, s1)

    if len(s2) == 0:
        return len(s1)

    previous_row = range(len(s2) + 1)
    for i, c1 in enumerate(s1):
        current_row = [i + 1]
        for j, c2 in enumerate(s2):
            insertions = previous_row[j + 1] + 1
            deletions = current_row[j] + 1
            substitutions = previous_row[j] + (c1 != c2)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row

    return previous_row[-1]


def fuzzy_match(query: str, text: str, threshold: float = 0.6) -> Tuple[bool, float]:
    """Check if query fuzzy matches text. Returns (matches, similarity_score)."""
    query = str(query or "").lower()
    text = str(text or "").lower()
    try:
        threshold = max(0.0, min(1.0, float(threshold)))
    except (TypeError, ValueError):
        threshold = 0.6

    if not query.strip() or not text.strip():
        return False, 0.0

    if query in text:
        return True, 1.0

    query_words = query.split()
    text_words = text.split()

    total_score = 0
    matched_words = 0

    for qword in query_words:
        best_score = 0
        for tword in text_words:
            max_len = max(len(qword), len(tword))
            if max_len == 0:
                continue
            distance = levenshtein_distance(qword, tword)
            similarity = 1 - (distance / max_len)
            best_score = max(best_score, similarity)

        if best_score >= threshold:
            matched_words += 1
            total_score += best_score

    if len(query_words) == 0:
        return False, 0.0

    match_ratio = matched_words / len(query_words)
    avg_score = total_score / len(query_words) if query_words else 0

    return match_ratio >= 0.8, avg_score


class FuzzySearchEngine:
    """Enhanced search engine with fuzzy matching"""

    def __init__(self):
        self._cache: Dict[str, List[Tuple[int, float]]] = {}
        self._search_history: List[str] = []
        self._saved_searches: Dict[str, SearchQuery] = {}
        self.last_diagnostics: List[SearchDiagnostic] = []

    def search(self, bookmarks: List[Bookmark], query: str,
               fuzzy: bool = True, threshold: float = 0.6) -> List[Tuple[Bookmark, float]]:
        """Search bookmarks with optional fuzzy matching."""
        query = str(query or "")
        self.last_diagnostics = []
        if not query.strip():
            return [(bm, 1.0) for bm in bookmarks]

        if query not in self._search_history:
            self._search_history.insert(0, query)
            self._search_history = self._search_history[:50]

        try:
            threshold = max(0.0, min(1.0, float(threshold)))
        except (TypeError, ValueError):
            threshold = 0.6

        parsed = SearchQuery(query)
        self.last_diagnostics = list(parsed.diagnostics)
        if not parsed.valid:
            return []
        is_advanced = (
            len(parsed.ast.groups) > 1
            or any(
                clause.kind != "term" or clause.negated
                for group in parsed.ast.groups
                for clause in group
            )
            or bool(stdlib_re.search(r"(?:^|\s)AND(?:\s|$)", query, stdlib_re.IGNORECASE))
        )
        if is_advanced:
            self.last_diagnostics = list(parsed.diagnostics)
            parsed.begin_evaluation()
            results = []
            for bookmark in bookmarks:
                if parsed.matches(bookmark):
                    results.append((bookmark, 1.0))
                if not parsed.valid:
                    self.last_diagnostics = list(parsed.diagnostics)
                    return []
            return results

        results = []
        query_lower = query.lower()

        for bm in bookmarks:
            searchable = (
                f"{bm.title} {bm.url} {bm.notes} "
                f"{' '.join(bm.tags)} {' '.join(getattr(bm, 'ai_tags', []))}"
            )

            if query_lower in searchable.lower():
                score = 1.0
                if query_lower in bm.title.lower():
                    score += 0.5
                if query_lower in bm.domain.lower():
                    score += 0.3
                results.append((bm, score))
                continue

            if fuzzy:
                matches, score = fuzzy_match(query, searchable, threshold)
                if matches:
                    results.append((bm, score * 0.8))

        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def get_suggestions(self, partial: str, bookmarks: List[Bookmark], limit: int = 5) -> List[str]:
        """Get search suggestions based on partial input"""
        suggestions = set()
        partial_lower = str(partial or "").lower()
        try:
            limit = max(1, min(50, int(limit)))
        except (TypeError, ValueError):
            limit = 5

        for hist in self._search_history:
            if partial_lower in hist.lower():
                suggestions.add(hist)

        for bm in bookmarks:
            if partial_lower in bm.title.lower():
                words = bm.title.split()
                for word in words:
                    if partial_lower in word.lower():
                        suggestions.add(word)

        for bm in bookmarks:
            for tag in list(bm.tags) + list(getattr(bm, "ai_tags", [])):
                if partial_lower in tag.lower():
                    suggestions.add(f"#{tag}")

        return list(suggestions)[:limit]
