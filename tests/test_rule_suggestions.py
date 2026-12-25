"""Rule suggestions derived from how a library is already filed."""

from __future__ import annotations

import unittest

from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.rule_suggestions import (
    RuleSuggestion,
    existing_rule_domains,
    shipped_pattern_domains,
    suggest_domain_category_rules,
)


def _bookmark(index, url, category=""):
    return Bookmark(id=index, url=url, title=f"Bookmark {index}", category=category)


class TestRuleSuggestions(unittest.TestCase):
    def test_consistently_filed_host_becomes_a_proposal(self):
        bookmarks = [
            _bookmark(i, f"https://intranet.acme-corp.test/page{i}", "Work")
            for i in range(4)
        ]
        suggestions = suggest_domain_category_rules(bookmarks)

        self.assertEqual(len(suggestions), 1)
        proposal = suggestions[0]
        self.assertEqual(proposal.domain, "intranet.acme-corp.test")
        self.assertEqual(proposal.category, "Work")
        self.assertEqual(proposal.support, 4)
        self.assertEqual(proposal.agreement, 1.0)
        self.assertEqual(len(proposal.examples), 3)

    def test_thin_evidence_is_not_proposed(self):
        bookmarks = [_bookmark(i, f"https://rare.test/{i}", "Work") for i in range(2)]
        self.assertEqual(suggest_domain_category_rules(bookmarks), [])
        self.assertEqual(len(suggest_domain_category_rules(bookmarks, min_support=2)), 1)

    def test_a_host_filed_inconsistently_is_rejected(self):
        bookmarks = (
            [_bookmark(i, f"https://split.test/{i}", "Work") for i in range(3)]
            + [_bookmark(10 + i, f"https://split.test/x{i}", "Personal") for i in range(3)]
        )
        self.assertEqual(suggest_domain_category_rules(bookmarks), [])

    def test_dominant_category_still_wins_above_the_agreement_floor(self):
        bookmarks = (
            [_bookmark(i, f"https://mostly.test/{i}", "Reference") for i in range(9)]
            + [_bookmark(99, "https://mostly.test/odd", "Personal")]
        )
        suggestions = suggest_domain_category_rules(bookmarks)

        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0].category, "Reference")
        self.assertEqual(suggestions[0].competing, (("Personal", 1),))
        self.assertAlmostEqual(suggestions[0].agreement, 0.9)

    def test_placeholder_categories_are_not_decisions(self):
        for placeholder in ("", "Imported", "Uncategorized", "Uncategorized / Needs Review", "New folder"):
            with self.subTest(placeholder=placeholder):
                bookmarks = [
                    _bookmark(i, f"https://unfiled.test/{i}", placeholder) for i in range(5)
                ]
                self.assertEqual(suggest_domain_category_rules(bookmarks), [])

    def test_domains_the_shipped_patterns_already_route_are_skipped(self):
        bookmarks = [_bookmark(i, f"https://github.com/thing{i}", "Work") for i in range(5)]
        self.assertEqual(
            suggest_domain_category_rules(bookmarks, known_domains=shipped_pattern_domains()),
            [],
        )
        # Without that exclusion the same evidence does produce a proposal.
        self.assertEqual(len(suggest_domain_category_rules(bookmarks)), 1)

    def test_subdomains_of_shipped_patterns_are_skipped(self):
        """The pattern engine matches by suffix, so a rule for a subdomain of a
        shipped domain would change nothing."""
        from bookmark_organizer_pro.core.default_categories import DEFAULT_CATEGORIES
        from bookmark_organizer_pro.core.pattern_engine import PatternEngine

        engine = PatternEngine(DEFAULT_CATEGORIES)
        known = shipped_pattern_domains()
        for host in ("engineering.github.com", "careers.stackoverflow.com", "blog.python.org"):
            with self.subTest(host=host):
                self.assertIsNotNone(engine.match(f"https://{host}/x", ""))
                bookmarks = [_bookmark(i, f"https://{host}/p{i}", "My Own Folder") for i in range(4)]
                self.assertEqual(
                    suggest_domain_category_rules(bookmarks, known_domains=known), []
                )

    def test_long_hostnames_do_not_collide_after_name_truncation(self):
        from bookmark_organizer_pro.services.organization_rules import (
            MAX_NAME_LENGTH,
            OrganizationRule,
        )
        from bookmark_organizer_pro.services.rule_suggestions import _MAX_RULE_NAME

        self.assertEqual(_MAX_RULE_NAME, MAX_NAME_LENGTH)

        prefix = "a" * 63 + "." + "b" * 63
        bookmarks = []
        for index, tail in enumerate(("one.example", "two.example")):
            bookmarks += [
                _bookmark(index * 10 + i, f"https://{prefix}.{tail}/p{i}", "Cat")
                for i in range(3)
            ]
        suggestions = suggest_domain_category_rules(bookmarks)
        self.assertEqual(len(suggestions), 2)

        names = {OrganizationRule.from_dict(s.to_rule_document()).name for s in suggestions}
        self.assertEqual(len(names), 2, f"names collided after truncation: {names}")

    def test_domains_already_covered_by_a_saved_rule_are_skipped(self):
        bookmarks = [_bookmark(i, f"https://covered.test/{i}", "Work") for i in range(5)]
        self.assertEqual(
            suggest_domain_category_rules(bookmarks, existing_rule_domains=["covered.test"]),
            [],
        )

    def test_www_prefix_does_not_split_a_host(self):
        bookmarks = (
            [_bookmark(i, f"https://www.mixed.test/{i}", "Work") for i in range(2)]
            + [_bookmark(10 + i, f"https://mixed.test/x{i}", "Work") for i in range(2)]
        )
        suggestions = suggest_domain_category_rules(bookmarks)

        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0].domain, "mixed.test")
        self.assertEqual(suggestions[0].support, 4)

    def test_proposal_converts_to_a_valid_organization_rule(self):
        from bookmark_organizer_pro.services.organization_rules import OrganizationRule

        proposal = RuleSuggestion(
            domain="intranet.acme-corp.test", category="Work",
            support=4, total=4, agreement=1.0,
        )
        rule = OrganizationRule.from_dict(proposal.to_rule_document())

        self.assertEqual(rule.conditions[0]["field"], "domain")
        self.assertEqual(rule.conditions[0]["value"], "intranet.acme-corp.test")
        self.assertEqual(rule.actions[0], {"action": "set_category", "value": "Work"})

    def test_existing_rule_domains_reads_saved_rules(self):
        from bookmark_organizer_pro.services.organization_rules import OrganizationRule

        rule = OrganizationRule.from_dict({
            "name": "keep",
            "conditions": [{"field": "domain", "operator": "equals", "value": "WWW.Kept.test"}],
            "actions": [{"action": "set_category", "value": "Work"}],
        })
        self.assertEqual(existing_rule_domains([rule]), ["kept.test"])

    def test_strongest_evidence_is_listed_first(self):
        bookmarks = (
            [_bookmark(i, f"https://small.test/{i}", "Work") for i in range(3)]
            + [_bookmark(20 + i, f"https://big.test/{i}", "Work") for i in range(8)]
        )
        suggestions = suggest_domain_category_rules(bookmarks)

        self.assertEqual([s.domain for s in suggestions], ["big.test", "small.test"])


WIKI_NEW, SOUP, ELSEWHERE = (
    "https://wiki.acme.test/new", "https://recipes.test/soup", "https://elsewhere.test/x",
)


def _fresh_import(tmp_path, monkeypatch):
    """A library filed by hand, a saved rule, and three bookmarks an import just added."""
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager
    from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService

    monkeypatch.setattr(OrganizationRulesService, "RULES_FILE", tmp_path / "organization_rules.json")
    monkeypatch.setattr(OrganizationRulesService, "LEGACY_RULES_FILE", tmp_path / "smart_tag_rules.json")
    manager = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    for index in range(3):
        manager.add_bookmark(Bookmark(
            id=None, url=f"https://wiki.acme.test/page{index}", title=f"Wiki {index}", category="Work",
        ))
    imported = [
        manager.add_bookmark(Bookmark(id=None, url=url, title=title, category="Imported"))
        for url, title in ((WIKI_NEW, "New wiki page"), (SOUP, "Tomato soup"), (ELSEWHERE, "Trip notes"))
    ]
    rules = OrganizationRulesService(manager)
    rules.add_rule({
        "name": "Recipes",
        "conditions": [{"field": "domain", "operator": "equals", "value": "recipes.test"}],
        "actions": [{"action": "set_category", "value": "Cooking"},
                    {"action": "add_tag", "value": "dinner"}],
    })
    return manager, imported, rules


def test_a_fresh_import_gets_one_plan_from_rules_and_the_assistant_only_fills_gaps(
        tmp_path, monkeypatch):
    from bookmark_organizer_pro.services.rule_suggestions import (
        PLAN_FROM_ASSISTANT,
        PLAN_FROM_LIBRARY,
        PLAN_FROM_RULE,
        build_filing_plan,
        plan_changes,
        with_assistant_proposals,
    )

    manager, imported, rules = _fresh_import(tmp_path, monkeypatch)

    plan = {item.url: item for item in build_filing_plan(imported, manager.get_all_bookmarks(), rules)}

    assert list(plan) == [WIKI_NEW, SOUP, ELSEWHERE]
    assert plan[SOUP].changes() == {"category": "Cooking", "tags": ["dinner"]}
    assert (plan[SOUP].source, plan[SOUP].rule_names) == (PLAN_FROM_RULE, ("Recipes",))
    assert plan[WIKI_NEW].changes() == {"category": "Work"}
    assert (plan[WIKI_NEW].source, plan[WIKI_NEW].support) == (PLAN_FROM_LIBRARY, 3)
    assert plan[ELSEWHERE].changes() == {}
    # Building the plan changes nothing in the library.
    assert {bookmark.category for bookmark in imported} == {"Imported"}

    answers = [
        {"url": ELSEWHERE, "category": "Travel", "tags": ["Trips"], "confidence": 0.9},
        {"url": WIKI_NEW, "category": "Misc", "confidence": 0.99},
    ]
    filled = {item.url: item for item in with_assistant_proposals(list(plan.values()), answers,
                                                                  min_confidence=0.5)}
    assert filled[ELSEWHERE].changes() == {"category": "Travel", "tags": ["trips"]}
    assert filled[ELSEWHERE].source == PLAN_FROM_ASSISTANT
    assert filled[WIKI_NEW] == plan[WIKI_NEW]
    unsure = with_assistant_proposals(list(plan.values()), answers, min_confidence=0.95)
    assert [item.changes() for item in unsure] == [item.changes() for item in plan.values()]
    assert set(plan_changes(filled.values(), [filled[SOUP].bookmark_id, filled[ELSEWHERE].bookmark_id])) == {
        filled[SOUP].bookmark_id, filled[ELSEWHERE].bookmark_id,
    }


def test_the_plan_is_approved_in_part_decided_one_at_a_time_and_undone_whole(tmp_path, monkeypatch):
    from bookmark_organizer_pro.commands import CommandStack
    from bookmark_organizer_pro.services.rule_suggestions import build_filing_plan
    from bookmark_organizer_pro.ui.filing_plan import FilingPlanDialog
    from tests.fake_tk import FakeRoot, language, shown_text

    manager, imported, rules = _fresh_import(tmp_path, monkeypatch)
    wiki, soup, elsewhere = (bookmark.id for bookmark in imported)
    items = build_filing_plan(imported, manager.get_all_bookmarks(), rules)
    with language("qps-ploc"):
        dialog = FilingPlanDialog(
            FakeRoot(), manager, items, command_stack=CommandStack(),
            post_to_ui=lambda callback: callback(), on_change=lambda: None,
        )
        assert [text for text in shown_text(dialog) if "⟦" not in text] == []
    # Without the assistant switched on, nothing offers to ask it.
    assert dialog.assistant_button is None

    dialog.tree.selection_set([str(soup)])
    dialog._approve_selected()
    assert (manager.get_bookmark(soup).category, manager.get_bookmark(soup).tags) == ("Cooking", ["dinner"])
    assert manager.get_bookmark(wiki).category == "Imported"
    dialog._approve_all()
    assert manager.get_bookmark(wiki).category == "Work"

    # Nothing was proposed for the last one, so it is the one left to decide.
    dialog._start_one_at_a_time()
    assert dialog.card_title.cget("text") == "Trip notes"
    dialog._read_later()
    assert manager.get_bookmark(elsewhere).read_later is True
    assert dialog._current is None and len(dialog.decisions) == 3

    dialog._undo_plan()
    assert [manager.get_bookmark(bid).category for bid in (wiki, soup, elsewhere)] == ["Imported"] * 3
    assert manager.get_bookmark(soup).tags == []
    assert manager.get_bookmark(elsewhere).read_later is False
    assert dialog.decisions == {}

    dialog._start_one_at_a_time()
    dialog._trash()
    dialog._keep()
    assert manager.get_bookmark(wiki) is None and [b.id for b in manager.get_trash()] == [wiki]
    dialog._undo_plan()
    assert manager.get_bookmark(wiki) is not None and manager.get_trash() == []


if __name__ == "__main__":
    unittest.main()
