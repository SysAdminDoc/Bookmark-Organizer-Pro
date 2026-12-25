"""Propose organization rules from the way a library is already filed.

The shipped pattern set cannot cover a personal library: employer intranets,
local council sites, and niche vendors are meaningless to everyone else, so
they stay uncategorized forever. Those domains are, however, perfectly visible
in the user's own filing decisions. Where every bookmark on one host already
sits in the same category, that is a rule the user has been applying by hand.

Proposals are plain data. They become real rules only through the existing
``OrganizationRulesService`` preview and apply path, which keeps the
allowlisted-predicate and undo guarantees intact.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from bookmark_organizer_pro.models import Bookmark

# Categories that mean "not filed yet" rather than a real decision.
PLACEHOLDER_CATEGORIES = frozenset({
    "", "imported", "uncategorized", "uncategorized / needs review", "other", "misc",
    "unsorted", "bookmarks bar", "bookmarks", "unfiled", "new folder",
})

DEFAULT_MIN_SUPPORT = 3
DEFAULT_MIN_AGREEMENT = 0.8

# Mirrors organization_rules.MAX_NAME_LENGTH; imported lazily there to avoid a
# circular import, so the value is asserted equal by the tests.
_MAX_RULE_NAME = 120


@dataclass(frozen=True)
class RuleSuggestion:
    """A proposed domain to category rule, with the evidence behind it."""

    domain: str
    category: str
    support: int
    total: int
    agreement: float
    examples: Tuple[str, ...] = ()
    competing: Tuple[Tuple[str, int], ...] = ()

    @property
    def name(self) -> str:
        """A name that stays unique after the rule store truncates it.

        Rules are deduplicated by name, and long hostnames sharing a prefix
        would collapse into one rule once truncated, silently dropping every
        proposal but the last.
        """
        full = f"{self.domain} to {self.category}"
        if len(full) <= _MAX_RULE_NAME:
            return full
        import hashlib

        digest = hashlib.sha256(full.encode("utf-8")).hexdigest()[:8]
        return full[: _MAX_RULE_NAME - len(digest) - 1] + " " + digest

    def to_rule_document(self) -> Dict[str, Any]:
        """Shape this proposal as an OrganizationRule payload."""
        return {
            "name": self.name,
            "conditions": [{"field": "domain", "operator": "equals", "value": self.domain}],
            "actions": [{"action": "set_category", "value": self.category}],
            "enabled": True,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain": self.domain,
            "category": self.category,
            "support": self.support,
            "total": self.total,
            "agreement": round(self.agreement, 3),
            "examples": list(self.examples),
            "competing": [{"category": name, "count": count} for name, count in self.competing],
        }


@dataclass(frozen=True)
class FilingSuggestion:
    """One bookmark a proposed rule would refile, with that rule as evidence."""

    bookmark: Bookmark
    rule: RuleSuggestion

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bookmark_id": self.bookmark.id,
            "title": self.bookmark.title,
            "url": self.bookmark.url,
            "current_category": self.bookmark.category,
            "proposed_category": self.rule.category,
            "confidence": round(self.rule.agreement, 3),
            "evidence": {"rule": self.rule.name, **self.rule.to_dict()},
        }


def _is_placeholder(category: str) -> bool:
    return str(category or "").strip().lower() in PLACEHOLDER_CATEGORIES


def _domain_of(bookmark: Bookmark) -> str:
    domain = str(getattr(bookmark, "domain", "") or "").strip().lower()
    if domain:
        return domain.removeprefix("www.")
    from urllib.parse import urlsplit

    try:
        host = (urlsplit(str(bookmark.url)).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def suggest_domain_category_rules(
    bookmarks: Iterable[Bookmark],
    *,
    min_support: int = DEFAULT_MIN_SUPPORT,
    min_agreement: float = DEFAULT_MIN_AGREEMENT,
    known_domains: Optional[Sequence[str]] = None,
    existing_rule_domains: Optional[Sequence[str]] = None,
) -> List[RuleSuggestion]:
    """Propose one rule per host whose filing is consistent enough to encode.

    ``known_domains`` are hosts the shipped pattern engine already routes, so
    proposing them would add a rule that changes nothing.
    """
    min_support = max(1, int(min_support))
    min_agreement = min(1.0, max(0.0, float(min_agreement)))
    # The pattern engine registers each shipped domain for exact AND suffix
    # match, so "github.com" already routes "engineering.github.com". Comparing
    # exact strings would propose a rule that changes nothing.
    skip = {str(d).strip().lower().removeprefix("www.") for d in (known_domains or ())}
    skip |= {str(d).strip().lower().removeprefix("www.") for d in (existing_rule_domains or ())}
    skip.discard("")

    by_domain: Dict[str, Counter] = defaultdict(Counter)
    examples: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    def _already_routed(domain: str) -> bool:
        if domain in skip:
            return True
        return any(domain.endswith("." + known) for known in skip)

    for bookmark in bookmarks:
        domain = _domain_of(bookmark)
        if not domain or _already_routed(domain):
            continue
        category = str(getattr(bookmark, "category", "") or "").strip()
        if _is_placeholder(category):
            continue
        by_domain[domain][category] += 1
        bucket = examples[(domain, category)]
        if len(bucket) < 3:
            bucket.append(str(bookmark.url))

    suggestions: List[RuleSuggestion] = []
    for domain, counts in by_domain.items():
        total = sum(counts.values())
        category, support = counts.most_common(1)[0]
        if support < min_support:
            continue
        agreement = support / total if total else 0.0
        if agreement < min_agreement:
            continue
        competing = tuple(
            (name, count) for name, count in counts.most_common() if name != category
        )
        suggestions.append(RuleSuggestion(
            domain=domain,
            category=category,
            support=support,
            total=total,
            agreement=agreement,
            examples=tuple(examples[(domain, category)]),
            competing=competing,
        ))

    # Strongest evidence first, then alphabetically for a stable listing.
    suggestions.sort(key=lambda item: (-item.support, -item.agreement, item.domain))
    return suggestions


def shipped_pattern_domains() -> List[str]:
    """Domains the bundled pattern engine already routes."""
    from bookmark_organizer_pro.core.default_categories import DEFAULT_CATEGORIES

    domains: List[str] = []
    for patterns in DEFAULT_CATEGORIES.values():
        for pattern in patterns:
            if isinstance(pattern, str) and pattern.lower().startswith("domain:"):
                value = pattern[7:].strip().lower().strip(".")
                if value:
                    domains.append(value.removeprefix("www."))
    return domains


def suggest_library_rules(
    bookmarks: Iterable[Bookmark],
    saved_rules: Iterable[Any],
    *,
    min_support: int = DEFAULT_MIN_SUPPORT,
) -> List[RuleSuggestion]:
    """Propose rules for hosts that neither the app nor a saved rule covers yet."""
    return suggest_domain_category_rules(
        bookmarks,
        min_support=min_support,
        known_domains=shipped_pattern_domains(),
        existing_rule_domains=existing_rule_domains(saved_rules),
    )


def bookmarks_to_refile(
    bookmarks: Iterable[Bookmark],
    suggestions: Sequence[RuleSuggestion],
) -> List[FilingSuggestion]:
    """List the bookmarks each proposed rule would move, strongest rule first."""
    order = {rule.domain: index for index, rule in enumerate(suggestions)}
    found: List[Tuple[int, int, FilingSuggestion]] = []
    for bookmark in bookmarks:
        index = order.get(_domain_of(bookmark))
        if index is None or bookmark.category == suggestions[index].category:
            continue
        found.append((index, int(bookmark.id), FilingSuggestion(bookmark, suggestions[index])))
    found.sort(key=lambda item: item[:2])
    return [item[2] for item in found]


# Where a filing plan's proposal for one bookmark came from.
PLAN_FROM_RULE = "rule"
PLAN_FROM_LIBRARY = "library"
PLAN_FROM_ASSISTANT = "assistant"


@dataclass(frozen=True)
class PlanItem:
    """One freshly imported bookmark and what a filing plan would do with it.

    ``category`` and ``tags`` are the proposal, empty when nothing would
    change. ``tags`` is the whole list the bookmark would end up with.
    """

    bookmark_id: int
    title: str
    url: str
    current_category: str
    current_tags: Tuple[str, ...] = ()
    category: str = ""
    tags: Tuple[str, ...] = ()
    source: str = ""
    rule_names: Tuple[str, ...] = ()
    domain: str = ""
    support: int = 0
    total: int = 0
    confidence: float = 0.0

    def changes(self) -> Dict[str, Any]:
        """The fields approving this item writes, empty when it proposes nothing."""
        found: Dict[str, Any] = {}
        if self.category and self.category != self.current_category:
            found["category"] = self.category
        if self.tags and list(self.tags) != list(self.current_tags):
            found["tags"] = list(self.tags)
        return found


def build_filing_plan(
    imported: Iterable[Bookmark],
    library: Iterable[Bookmark],
    rules_service: Any = None,
) -> List[PlanItem]:
    """Propose a category and tags for each bookmark an import added, from rules.

    The user's saved organization rules come first. A bookmark they leave
    where it is gets the category the rest of the library files its host
    under, when that filing is consistent enough to be a rule. Nothing is
    written here: the plan is data until someone approves it.
    """
    fresh = [bookmark for bookmark in imported if bookmark.id is not None]
    fresh_ids = {bookmark.id for bookmark in fresh}
    saved_rules: List[Any] = []
    planned: Dict[int, Bookmark] = {}
    names: Dict[int, List[str]] = defaultdict(list)
    if rules_service is not None:
        saved_rules = list(rules_service.list_rules(include_disabled=False))
        preview = rules_service.preview(fresh)
        planned = dict(preview.after_snapshots)
        for change in preview.changes:
            names[change.bookmark_id].extend(change.rule_names)
    learned = {
        rule.domain: rule for rule in suggest_domain_category_rules(
            (bookmark for bookmark in library if bookmark.id not in fresh_ids),
            existing_rule_domains=existing_rule_domains(saved_rules),
        )
    }
    items: List[PlanItem] = []
    for bookmark in fresh:
        item = PlanItem(
            bookmark_id=int(bookmark.id), title=str(bookmark.title or bookmark.url),
            url=str(bookmark.url), current_category=str(bookmark.category or ""),
            current_tags=tuple(bookmark.tags),
        )
        after = planned.get(item.bookmark_id)
        if after is not None:
            item = replace(
                item, category=str(after.category or ""), tags=tuple(after.tags),
                source=PLAN_FROM_RULE,
                rule_names=tuple(dict.fromkeys(names.get(item.bookmark_id, ()))),
            )
            item = replace(
                item,
                category=item.category if "category" in item.changes() else "",
                tags=item.tags if "tags" in item.changes() else (),
            )
        rule = learned.get(_domain_of(bookmark))
        if not item.category and rule is not None and rule.category != item.current_category:
            item = replace(
                item, category=rule.category, source=item.source or PLAN_FROM_LIBRARY,
                domain=rule.domain, support=rule.support, total=rule.total,
            )
        if not item.changes():
            item = replace(item, source="", rule_names=())
        items.append(item)
    return items


def with_assistant_proposals(
    items: Sequence[PlanItem],
    answers: Iterable[Dict[str, Any]],
    *,
    min_confidence: float = 0.0,
) -> List[PlanItem]:
    """Fill in the items no rule placed from the assistant's answers, matched by address.

    An item a rule already proposes something for keeps that proposal, and an
    answer below ``min_confidence`` is left out.
    """
    by_url = {
        str(answer.get("url") or ""): answer for answer in answers if isinstance(answer, dict)
    }
    updated: List[PlanItem] = []
    for item in items:
        answer = by_url.get(item.url)
        if item.changes() or not answer:
            updated.append(item)
            continue
        try:
            confidence = float(answer.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < min_confidence:
            updated.append(item)
            continue
        tags = list(item.current_tags)
        for tag in answer.get("tags") or ():
            text = str(tag or "").strip().lower()
            if text and not any(str(existing).casefold() == text for existing in tags):
                tags.append(text)
        proposal = replace(
            item, category=str(answer.get("category") or "").strip(), tags=tuple(tags),
            source=PLAN_FROM_ASSISTANT, confidence=confidence,
        )
        proposal = replace(
            proposal,
            category=proposal.category if "category" in proposal.changes() else "",
            tags=proposal.tags if "tags" in proposal.changes() else (),
        )
        updated.append(proposal if proposal.changes() else item)
    return updated


def plan_changes(items: Iterable[PlanItem], approved_ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """The field changes for the approved items that propose something, by bookmark id."""
    wanted = {int(bookmark_id) for bookmark_id in approved_ids}
    return {
        item.bookmark_id: item.changes()
        for item in items if item.bookmark_id in wanted and item.changes()
    }


def existing_rule_domains(rules: Iterable[Any]) -> List[str]:
    """Domains already targeted by saved organization rules."""
    found: List[str] = []
    for rule in rules or ():
        for condition in getattr(rule, "conditions", ()) or ():
            if condition.get("field") == "domain" and condition.get("operator") == "equals":
                value = str(condition.get("value") or "").strip().lower()
                if value:
                    found.append(value.removeprefix("www."))
    return found
