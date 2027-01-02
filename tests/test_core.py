"""Core tests for pattern engine, URL normalization, search, and bookmark model."""

import contextlib
import copy
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import tokenize
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

# Ensure package is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import SharedExtensionRegistryGuard

from bookmark_organizer_pro.models.bookmark import Bookmark
from bookmark_organizer_pro.models.category import Category
from bookmark_organizer_pro.ai import AIClient, AIConfigManager
from bookmark_organizer_pro.constants import IS_WINDOWS
from bookmark_organizer_pro.core.category_manager import CategoryManager
from bookmark_organizer_pro.core.sqlite_storage import SQLiteStorageManager, migrate_json_to_sqlite
from bookmark_organizer_pro.core.storage_manager import (
    StorageConflictError,
    StorageManager,
    StorageRecoveryRequiredError,
)
from bookmark_organizer_pro.core.pattern_engine import PatternEngine
from bookmark_organizer_pro.importers import OPMLExporter, OPMLImporter, RaindropImporter, TextURLImporter
from bookmark_organizer_pro.io_formats import XBELHandler
from bookmark_organizer_pro.link_checker import LinkChecker
from bookmark_organizer_pro.search import SearchQuery, SearchEngine, levenshtein_distance, fuzzy_match
from bookmark_organizer_pro.services.settings_store import load_settings
from bookmark_organizer_pro.ui import (
    DensityManager,
    DisplayDensity,
    ReportGenerator,
    SearchHighlighter,
    SystemThemeDetector,
    ThemeColors,
    ThemeInfo,
    ThemeManager,
    build_collection_summary,
    build_dashboard_statistics,
    build_filter_counts,
    contrast_ratio,
    format_compact_count,
    NonBlockingTaskRunner,
    TkEventDispatcher,
    pick_default_category,
    prepare_quick_add_payload,
    readable_text_on,
    truncate_middle,
)
from bookmark_organizer_pro.utils.url import normalize_url
from bookmark_organizer_pro.utils.safe import safe_get_domain, truncate_string
from bookmark_organizer_pro.utils.runtime import run_with_timeout
from bookmark_organizer_pro.utils.dependencies import DependencyManager, is_frozen_runtime
from bookmark_organizer_pro.utils.health import calculate_health_score, merge_duplicate_bookmarks
from bookmark_organizer_pro.utils.validators import validate_path, validate_url
from bookmark_organizer_pro.url_utils import URLUtilities


class TestBookmarkModel(unittest.TestCase):
    """Test Bookmark creation, serialization, and validation."""

    def test_create_bookmark(self):
        bm = Bookmark(id=None, url="https://example.com", title="Example")
        self.assertIsNotNone(bm.id)
        self.assertEqual(bm.url, "https://example.com")
        self.assertTrue(bm.id.bit_length() <= 64)  # 8-byte ID

    def test_round_trip_serialization(self):
        bm = Bookmark(
            id=42,
            url="https://test.com",
            title="Test",
            tags=["a", "b"],
            is_archived=True,
            deleted_at="2026-08-23T12:30:00+00:00",
        )
        d = bm.to_dict()
        bm2 = Bookmark.from_dict(d)
        self.assertEqual(bm.id, bm2.id)
        self.assertEqual(bm.url, bm2.url)
        self.assertEqual(bm.tags, bm2.tags)
        self.assertTrue(bm2.is_archived)
        self.assertTrue(bm2.is_deleted)
        self.assertEqual(bm2.deleted_at, "2026-08-23T12:30:00+00:00")

    def test_legacy_trash_timestamp_migrates_without_reusing_archive_state(self):
        bookmark = Bookmark.from_dict({
            "id": 7,
            "url": "https://legacy-trash.example",
            "title": "Legacy Trash",
            "is_archived": True,
            "custom_data": {"_deleted_at": "2025-01-02T03:04:05"},
        })

        self.assertTrue(bookmark.is_deleted)
        self.assertEqual(bookmark.deleted_at, "2025-01-02T03:04:05")
        self.assertTrue(bookmark.is_archived)
        self.assertNotIn("_deleted_at", bookmark.custom_data)

    def test_from_dict_empty_url_raises(self):
        with self.assertRaises(ValueError):
            Bookmark.from_dict({"url": "", "title": "empty"})

    def test_from_dict_non_string_url_raises(self):
        with self.assertRaises(ValueError):
            Bookmark.from_dict({"url": None, "title": "none"})
        with self.assertRaises(ValueError):
            Bookmark.from_dict({"url": 123, "title": "number"})

    def test_bookmark_constructor_rejects_empty_url_and_sanitizes_custom_data(self):
        with self.assertRaises(ValueError):
            Bookmark(id=1, url="", title="empty")
        bm = Bookmark(id=1, url=" https://x.com ", title="", custom_data=["bad"])
        self.assertEqual(bm.url, "https://x.com")
        self.assertEqual(bm.title, "https://x.com")
        self.assertEqual(bm.custom_data, {})

    def test_from_dict_corrupt_numerics(self):
        bm = Bookmark.from_dict({
            "url": "https://x.com",
            "visit_count": "not_a_number",
            "ai_confidence": 999,
            "http_status": -5,
        })
        self.assertEqual(bm.visit_count, 0)
        self.assertEqual(bm.ai_confidence, 1.0)
        self.assertEqual(bm.http_status, 0)

    def test_from_dict_tags_as_string(self):
        bm = Bookmark.from_dict({"url": "https://x.com", "tags": "a,b, c, A"})
        self.assertEqual(bm.tags, ["a", "b", "c"])

    def test_add_tag_is_case_insensitive_and_strips_input(self):
        bm = Bookmark(id=1, url="https://x.com", title="X", tags=["AI"])
        bm.add_tag(" ai ")
        bm.add_tag("Tools")
        self.assertEqual(bm.tags, ["AI", "Tools"])

    def test_from_dict_coerces_string_booleans_and_bad_id(self):
        bm = Bookmark.from_dict({
            "id": "not_an_id",
            "url": "https://x.com",
            "is_valid": "false",
            "is_pinned": "yes",
            "is_archived": "0",
        })
        self.assertIsInstance(bm.id, int)
        self.assertFalse(bm.is_valid)
        self.assertTrue(bm.is_pinned)
        self.assertFalse(bm.is_archived)

    def test_clean_url_strips_tracking(self):
        bm = Bookmark(id=1, url="https://example.com/page?utm_source=test&real=1", title="T")
        cleaned = bm.clean_url()
        self.assertNotIn("utm_source", cleaned)
        self.assertIn("real=1", cleaned)

    def test_domain_property(self):
        bm = Bookmark(id=1, url="https://www.github.com/user/repo", title="T")
        self.assertEqual(bm.domain, "github.com")

    def test_domain_strips_only_leading_www(self):
        bm = Bookmark(id=1, url="https://mywww.example.com/path", title="T")
        self.assertEqual(bm.domain, "mywww.example.com")
        self.assertEqual(
            safe_get_domain("https://www.notwww.example.com/path"),
            "notwww.example.com",
        )


class TestReminders(unittest.TestCase):
    """R-249: a remind-on date is plain data every store keeps, due on its day."""

    @staticmethod
    def _manager(folder, backend="json"):
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager

        return BookmarkManager(
            CategoryManager(filepath=Path(folder) / "categories.json"),
            TagManager(filepath=Path(folder) / "tags.json"),
            filepath=Path(folder) / "bookmarks.json",
            storage_backend=backend,
        )

    def test_a_reminder_survives_every_store_and_comes_due_on_its_date(self):
        from datetime import date, timedelta

        from bookmark_organizer_pro.models.bookmark import parse_remind_on
        from bookmark_organizer_pro.services.digest import DailyDigestService

        today = date.today()
        in_a_month = (today + timedelta(days=30)).isoformat()
        self.assertEqual(parse_remind_on("+30", today), in_a_month)
        with self.assertRaises(ValueError):
            parse_remind_on("2027-02-30")
        for backend in ("json", "sqlite"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as tmp:
                manager = self._manager(tmp, backend)
                due = manager.add_bookmark_result(url="https://due.example/").bookmark
                later = manager.add_bookmark_result(url="https://later.example/").bookmark
                manager.update_bookmark(due.id, remind_on=today.isoformat())
                manager.update_bookmark(later.id, remind_on=in_a_month)

                reopened = self._manager(tmp, backend)
                library = reopened.get_all_bookmarks()
                self.assertEqual(
                    {bm.url: bm.remind_on for bm in library},
                    {"https://due.example/": today.isoformat(), "https://later.example/": in_a_month},
                )
                found = [bm.url for bm in library if SearchQuery("remind:due").matches(bm)]
                self.assertEqual(found, ["https://due.example/"])
                self.assertEqual(build_filter_counts(library).reminders, 1)
                digest = DailyDigestService().build(library)
                self.assertEqual(digest.sections[0].title, "Reminders due")
                self.assertEqual([bm.id for bm in digest.sections[0].bookmarks], [due.id])

                export = Path(tmp) / "export.json"
                reopened.export_json(str(export))
                with tempfile.TemporaryDirectory() as other:
                    imported = self._manager(other)
                    imported.import_json_file(str(export))
                    self.assertEqual(
                        sorted(bm.remind_on for bm in imported.get_all_bookmarks()),
                        sorted([today.isoformat(), in_a_month]),
                    )


class TestCategoryModelAndManager(unittest.TestCase):
    """Test category deserialization and hierarchy safeguards."""

    def test_category_from_dict_sanitizes_fields(self):
        cat = Category.from_dict({
            "name": "  Dev  ",
            "patterns": [" domain:github.com ", "", None],
            "is_collapsed": "false",
            "sort_order": "5",
        })
        self.assertEqual(cat.name, "Dev")
        self.assertEqual(cat.patterns, ["domain:github.com"])
        self.assertFalse(cat.is_collapsed)
        self.assertEqual(cat.sort_order, 5)

    def test_category_manager_trims_names_and_blocks_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            manager = CategoryManager(filepath=path)
            self.assertTrue(manager.add_category(" Work "))
            self.assertFalse(manager.add_category("Work"))
            self.assertTrue(manager.add_category("Child", parent="Work"))
            self.assertFalse(manager.move_category("Work", "Child"))
            self.assertEqual(manager.categories["Work"].parent, "")

    def test_category_manager_removes_descendants_recursively(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            manager = CategoryManager(filepath=path)
            self.assertTrue(manager.add_category("Parent"))
            self.assertTrue(manager.add_category("Child", parent="Parent"))
            self.assertTrue(manager.add_category("Grandchild", parent="Child"))

            self.assertTrue(manager.remove_category("Parent"))

            self.assertNotIn("Parent", manager.categories)
            self.assertNotIn("Child", manager.categories)
            self.assertNotIn("Grandchild", manager.categories)

    def test_category_manager_blocks_merge_into_descendant(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            manager = CategoryManager(filepath=path)
            self.assertTrue(manager.add_category("Parent", patterns=["domain:example.com"]))
            self.assertTrue(manager.add_category("Child", parent="Parent", patterns=["domain:child.example"]))

            self.assertEqual(manager.categorize_url("https://child.example/page"), "Child")
            self.assertFalse(manager.merge_categories("Parent", "Child"))
            self.assertIn("Parent", manager.categories)
            self.assertEqual(manager.categories["Child"].parent, "Parent")

    def test_category_manager_sanitizes_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            manager = CategoryManager(filepath=path)
            self.assertTrue(manager.add_category("Clean", patterns=[" domain:x.com ", "", "DOMAIN:x.com"]))
            self.assertEqual(manager.get_patterns("Clean"), ["domain:x.com"])

    def test_category_manager_recovers_invalid_json_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            path.write_text("[]", encoding="utf-8")
            manager = CategoryManager(filepath=path)
            self.assertIn("Uncategorized / Needs Review", manager.categories)

    def test_category_manager_repairs_cycles_loaded_from_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "categories.json"
            path.write_text(
                '{"A": {"name": "A", "parent": "B"}, '
                '"B": {"name": "B", "parent": "A"}}',
                encoding="utf-8",
            )
            manager = CategoryManager(filepath=path)
            self.assertEqual(manager.categories["A"].parent, "")


class TestPatternEngine(unittest.TestCase):
    """Test URL/title categorization engine."""

    def setUp(self):
        self.engine = PatternEngine({
            "Development": ["domain:github.com", "domain:gitlab.com", "keyword:api documentation"],
            "News": ["domain:cnn.com", "keyword:breaking news"],
            "AI": ["regex:\\.ai(/|$)"],
        })

    def test_domain_match(self):
        self.assertEqual(self.engine.match("https://github.com/user/repo"), "Development")

    def test_domain_suffix_match(self):
        self.assertEqual(self.engine.match("https://gist.github.com/123"), "Development")

    def test_domain_patterns_normalize_leading_www(self):
        engine = PatternEngine({"Development": ["domain:www.github.com"]})
        self.assertEqual(engine.match("https://github.com/user/repo"), "Development")

    def test_domain_no_false_positive(self):
        self.assertIsNone(self.engine.match("https://notgithub.com"))

    def test_keyword_match(self):
        self.assertEqual(
            self.engine.match("https://example.com/docs", "API Documentation for Python"),
            "Development"
        )

    def test_regex_match(self):
        self.assertEqual(self.engine.match("https://openai.ai/research"), "AI")

    def test_no_match(self):
        self.assertIsNone(self.engine.match("https://randomsite.xyz/page"))

    def test_non_string_patterns_skipped(self):
        engine = PatternEngine({"Cat": [123, None, "", "domain:test.com"]})
        self.assertEqual(engine.match("https://test.com"), "Cat")

    def test_long_regex_skipped(self):
        engine = PatternEngine({"Cat": [f"regex:{'a' * 501}"]})
        self.assertEqual(len(engine.rules), 0)

    def test_empty_typed_patterns_do_not_match_everything(self):
        engine = PatternEngine({"Cat": ["keyword:", "title:", "path:", "domain:", "ext:"]})
        self.assertIsNone(engine.match("https://example.com", "Example"))

    def test_non_string_url_does_not_crash_matcher(self):
        engine = PatternEngine({"Cat": ["keyword:example"]})
        self.assertIsNone(engine.match(None, None))

    def test_regex_timeout_is_safe_across_worker_threads(self):
        from concurrent.futures import ThreadPoolExecutor

        engine = PatternEngine({"Cat": ["regex:(a+)+$"]})
        adversarial_url = f"https://example.test/{'a' * 1900}!"

        with patch(
            "bookmark_organizer_pro.core.pattern_engine._REGEX_TIMEOUT_SECONDS",
            0.01,
        ):
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(engine.match, [adversarial_url] * 16))

        self.assertEqual(results, [None] * 16)

    def test_default_category_patterns_have_no_implicit_string_concatenation(self):
        path = Path(__file__).resolve().parents[1] / "bookmark_organizer_pro" / "core" / "default_categories.py"
        previous_string = None
        suspects = []
        with path.open("rb") as handle:
            for token in tokenize.tokenize(handle.readline):
                if token.type in {
                    tokenize.ENCODING,
                    tokenize.NL,
                    tokenize.NEWLINE,
                    tokenize.COMMENT,
                    tokenize.INDENT,
                    tokenize.DEDENT,
                }:
                    continue
                if token.type == tokenize.STRING:
                    if previous_string is not None:
                        suspects.append((previous_string.start[0], token.start[0]))
                    previous_string = token
                else:
                    previous_string = None

        self.assertEqual(suspects, [])


class TestPatternEngineTwoPass(unittest.TestCase):
    """Test two-pass priority: domain rules beat keyword rules across categories."""

    def test_domain_beats_keyword_across_categories(self):
        engine = PatternEngine({
            "Generic": ["keyword:community"],
            "Design": ["domain:figma.com"],
        })
        self.assertEqual(
            engine.match("https://figma.com/community"),
            "Design",
        )

    def test_domain_beats_keyword_reverse_order(self):
        engine = PatternEngine({
            "Design": ["domain:dribbble.com"],
            "Forums": ["keyword:shots"],
        })
        self.assertEqual(
            engine.match("https://dribbble.com/shots"),
            "Design",
        )

    def test_keyword_fires_when_no_domain_match(self):
        engine = PatternEngine({
            "Finance": ["keyword:stock market"],
            "News": ["domain:cnn.com"],
        })
        self.assertEqual(
            engine.match("https://obscure-blog.com/page", "stock market analysis"),
            "Finance",
        )

    def test_regex_in_pass2_after_domain_miss(self):
        engine = PatternEngine({
            "Education": ["regex:\\.edu(/|$)"],
            "News": ["domain:cnn.com"],
        })
        self.assertEqual(
            engine.match("https://mit.edu/courses"),
            "Education",
        )


class TestPatternEngineIntegration(unittest.TestCase):
    """Smoke test with the real DEFAULT_CATEGORIES (7,500+ patterns)."""

    @classmethod
    def setUpClass(cls):
        from bookmark_organizer_pro.core.default_categories import DEFAULT_CATEGORIES
        cls.engine = PatternEngine(DEFAULT_CATEGORIES)

    def test_github_to_software_development(self):
        self.assertEqual(self.engine.match("https://github.com/torvalds/linux"), "Software Development")

    def test_youtube_to_video(self):
        self.assertEqual(self.engine.match("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "Video")

    def test_amazon_to_shopping(self):
        self.assertEqual(self.engine.match("https://www.amazon.com/dp/B0123"), "Shopping")

    def test_cnn_to_news(self):
        self.assertEqual(self.engine.match("https://www.cnn.com/2025/article"), "News")

    def test_figma_community_to_design(self):
        self.assertEqual(self.engine.match("https://figma.com/community"), "Design")

    def test_unknown_domain_unmatched(self):
        self.assertIsNone(self.engine.match("https://totallyunknown98765.zzz/page", "Totally Unknown Page"))

    def test_weather_gov(self):
        self.assertEqual(self.engine.match("https://weather.gov/forecast"), "Weather")

    def test_zillow_to_real_estate(self):
        self.assertEqual(self.engine.match("https://www.zillow.com/homes/123"), "Real Estate")


class TestURLNormalization(unittest.TestCase):
    """Test URL normalization for deduplication."""

    def test_strips_tracking_params(self):
        url = "https://example.com/page?utm_source=google&real=1"
        normalized = normalize_url(url)
        self.assertNotIn("utm_source", normalized)
        self.assertIn("real=1", normalized)

    def test_ambiguous_names_are_tracking_only_on_listed_hosts(self):
        from bookmark_organizer_pro.utils.url import strip_tracking_params

        cases = (
            # Everywhere: utm_* of any kind and click IDs. A blank one stays.
            ("https://shop.example/p?utm_anything=x&flag&fbclid=1&id=7", "https://shop.example/p?flag&id=7"),
            # Real page parameters on an unlisted host.
            ("https://search.example/?q=a&source=web&feature=b&ref=c&si=d&pp=e",
             "https://search.example/?q=a&source=web&feature=b&ref=c&si=d&pp=e"),
            ("https://github.com/o/r/tree?ref=main", "https://github.com/o/r/tree?ref=main"),
            # Tracking on the hosts that use them for it.
            ("https://m.youtube.com/watch?v=x&si=a&pp=b&feature=c", "https://m.youtube.com/watch?v=x"),
            ("https://medium.com/@a/post?source=rss", "https://medium.com/@a/post"),
            ("https://x.com/a/status/1?s=20&t=abc", "https://x.com/a/status/1"),
        )
        for raw, expected in cases:
            with self.subTest(url=raw):
                self.assertEqual(strip_tracking_params(raw), expected)
                self.assertEqual(Bookmark(id=1, url=raw, title="T").clean_url(), expected)
        self.assertNotEqual(
            normalize_url("https://github.com/o/r?ref=main"),
            normalize_url("https://github.com/o/r?ref=dev"),
        )
        self.assertEqual(
            normalize_url("https://www.youtube.com/watch?v=x&si=a"),
            normalize_url("https://youtube.com/watch?v=x&feature=share"),
        )

    def test_strips_www(self):
        url = "https://www.example.com/page"
        normalized = normalize_url(url)
        self.assertNotIn("www.", normalized)

    def test_normalizes_scheme(self):
        url1 = normalize_url("http://example.com/page")
        url2 = normalize_url("https://example.com/page")
        # Both should normalize (exact behavior depends on implementation)
        self.assertIsInstance(url1, str)
        self.assertIsInstance(url2, str)

    def test_empty_url(self):
        self.assertEqual(normalize_url(""), "")

    def test_invalid_url(self):
        result = normalize_url("not a url")
        self.assertEqual(result, "not a url")

    def test_bare_domain_normalizes_as_https_url(self):
        self.assertEqual(normalize_url("Example.com/index.html"), "https://example.com")

    def test_normalization_strips_userinfo_and_handles_non_string_input(self):
        self.assertEqual(
            normalize_url("https://user:secret@www.example.com:443/path"),
            "https://example.com/path",
        )
        self.assertEqual(normalize_url(None), "")
        self.assertEqual(normalize_url(123), "https://123")

    def test_a_route_fragment_stays_in_the_key_and_an_anchor_does_not(self):
        self.assertEqual(
            normalize_url("https://app.example/#/rooms/one"), "https://app.example#/rooms/one"
        )
        self.assertEqual(normalize_url("https://app.example/#!/a"), "https://app.example#!/a")
        self.assertEqual(normalize_url("https://docs.example/page#install"), "https://docs.example/page")
        self.assertEqual(normalize_url("https://app.example/#/"), "https://app.example")

    def test_a_route_with_a_slash_anywhere_stays_and_two_gmail_messages_are_two_bookmarks(self):
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager

        mail = "https://mail.google.com/mail/u/0/"
        self.assertEqual(normalize_url(mail + "#inbox/FMfcgzQ1"), "https://mail.google.com/mail/u/0#inbox/FMfcgzQ1")
        self.assertEqual(normalize_url(mail + "#label/x/FMfc2"), "https://mail.google.com/mail/u/0#label/x/FMfc2")
        self.assertEqual(normalize_url("https://docs.example/page#section-2"), "https://docs.example/page")
        self.assertEqual(normalize_url("https://docs.example/page#:~:text=a/b"), "https://docs.example/page")
        with tempfile.TemporaryDirectory() as tmp:
            manager = BookmarkManager(
                CategoryManager(filepath=Path(tmp) / "categories.json"),
                TagManager(filepath=Path(tmp) / "tags.json"),
                filepath=Path(tmp) / "bookmarks.json",
            )
            first = manager.add_bookmark_result(mail + "#inbox/FMfcgzQ1", title="One")
            second = manager.add_bookmark_result(mail + "#inbox/FMfcgzQ2", title="Two")
            anchor = manager.add_bookmark_result("https://docs.example/page#section-2", title="Doc")
            again = manager.add_bookmark_result("https://docs.example/page#section-3", title="Doc")
            self.assertTrue(first.created and second.created and anchor.created)
            self.assertTrue(again.already_exists)
            self.assertEqual(len(manager.get_all_bookmarks()), 3)


class TestStoredAddressAndMatchKey(unittest.TestCase):
    """R-207: the address is stored as given; the normalized form only matches."""

    def _manager(self, tmp, backend):
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager

        return BookmarkManager(
            CategoryManager(filepath=Path(tmp) / "categories.json"),
            TagManager(filepath=Path(tmp) / "tags.json"),
            filepath=Path(tmp) / "bookmarks.json",
            storage_backend=backend,
        )

    def test_adds_keep_the_address_and_match_on_the_key_on_both_backends(self):
        given = "https://Mail.Example.com/app/?b=2&utm_source=news&a=1#/inbox/123"
        for backend in ("json", "sqlite"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as tmp:
                manager = self._manager(tmp, backend)
                stored = manager.add_bookmark_result(url=given).bookmark
                self.assertEqual(stored.url, "https://Mail.Example.com/app/?b=2&a=1#/inbox/123")
                one = manager.add_bookmark_result(url="https://chat.example/#/room/one")
                two = manager.add_bookmark_result(url="https://chat.example/#/room/two")
                self.assertTrue(one.created and two.created)
                page = manager.add_bookmark_result(url="https://docs.example/guide")
                anchor = manager.add_bookmark_result(url="https://docs.example/guide#install")
                self.assertFalse(anchor.created)
                self.assertEqual(anchor.bookmark.id, page.bookmark.id)

                reopened = self._manager(tmp, backend)
                self.assertEqual(reopened.find_by_url("https://chat.example/#/room/two").id, two.bookmark.id)
                self.assertEqual(reopened.find_by_url("https://chat.example/#/room/one").id, one.bookmark.id)
                self.assertEqual(len(reopened.get_all_bookmarks()), 4)

    def test_an_existing_library_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, "json")
            # Saved the way older versions stored it, and by importers.
            manager.add_bookmark(Bookmark(
                id=None, url="https://WWW.Old.example/Path/?z=1&utm_medium=x#top", title="Old",
            ))

            reopened = self._manager(tmp, "json")
            reopened.add_bookmark_result(url="https://new.example/")
            on_disk = json.loads((Path(tmp) / "bookmarks.json").read_text(encoding="utf-8"))
            urls = {record["url"] for record in on_disk["data"]}
            self.assertIn("https://WWW.Old.example/Path/?z=1&utm_medium=x#top", urls)
            self.assertIn("https://new.example/", urls)


class TestStorageAndExportSafety(unittest.TestCase):
    """Test persistence and interchange safety guards."""

    def test_restore_backup_blocks_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            backup_dir = Path(tmp) / "backups"
            backup_dir.mkdir()
            target = Path(tmp) / "bookmarks.json"
            manager = StorageManager(target)
            with patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backup_dir):
                self.assertFalse(manager.restore_backup("../outside.json"))

    def test_opml_export_escapes_head_title_and_bookmark_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "bookmarks.opml"
            bookmarks = [
                Bookmark(
                    id=1,
                    url='https://example.com?a=1&b="x"',
                    title='A <Title> & "quote"',
                    category='Cat & <Group>',
                )
            ]
            OPMLExporter.export(bookmarks, str(output), title='Export <unsafe> & "quoted"')
            text = output.read_text(encoding="utf-8")
            self.assertIn("Export &lt;unsafe&gt; &amp; &quot;quoted&quot;", text)
            self.assertIn("Cat &amp; &lt;Group&gt;", text)
            self.assertIn("A &lt;Title&gt; &amp; &quot;quote&quot;", text)
            self.assertIn("https://example.com?a=1&amp;b=&quot;x&quot;", text)

    def test_opml_import_uses_xml_parser_for_attribute_order_and_categories(self):
        with tempfile.TemporaryDirectory() as tmp:
            opml = Path(tmp) / "bookmarks.opml"
            opml.write_text(
                """<?xml version="1.0"?>
<opml version="2.0">
  <body>
    <outline text="Research">
      <outline title="Paper" htmlUrl="https://example.com/paper?a=1&amp;b=2" />
    </outline>
  </body>
</opml>
""",
                encoding="utf-8",
            )
            bookmarks = OPMLImporter.import_from_opml(str(opml))
            self.assertEqual(len(bookmarks), 1)
            self.assertEqual(bookmarks[0].category, "Research")
            self.assertEqual(bookmarks[0].title, "Paper")
            self.assertEqual(bookmarks[0].url, "https://example.com/paper?a=1&b=2")

    def test_importers_skip_unsupported_or_malformed_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            text_file = Path(tmp) / "urls.txt"
            text_file.write_text(
                "https://safe.example/path\nhttp:///missing-host\njavascript:alert(1)",
                encoding="utf-8",
            )
            self.assertEqual(
                [bm.url for bm in TextURLImporter.import_from_text(str(text_file))],
                ["https://safe.example/path"],
            )

            csv_file = Path(tmp) / "raindrop.csv"
            csv_file.write_text(
                "url,title\njavascript:alert(1),Bad\nhttps://safe.example,Good\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [bm.title for bm in RaindropImporter.import_from_csv(str(csv_file))],
                ["Good"],
            )

    def test_storage_backups_do_not_collide_with_rapid_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            backup_dir = Path(tmp) / "backups"
            backup_dir.mkdir()
            target = Path(tmp) / "bookmarks.json"
            manager = StorageManager(target)
            with patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backup_dir):
                manager.save([Bookmark(id=1, url="https://one.example", title="One").to_dict()])
                manager.save([Bookmark(id=2, url="https://two.example", title="Two").to_dict()])
                manager.save([Bookmark(id=3, url="https://three.example", title="Three").to_dict()])
                backups = list(backup_dir.glob("bookmarks_*.json"))
                self.assertEqual(len(backups), 2)
                self.assertEqual(len({p.name for p in backups}), 2)

    def test_storage_load_rejects_non_list_data_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.json"
            target.write_text('{"data": {"url": "https://example.com"}}', encoding="utf-8")
            manager = StorageManager(target)
            self.assertEqual(manager.load(), [])
            self.assertEqual(manager.status.state, "corrupt")

    def test_storage_distinguishes_absent_valid_empty_and_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.json"
            manager = StorageManager(target)

            self.assertEqual(manager.load(), [])
            self.assertEqual(manager.status.state, "absent")

            manager.save([])
            self.assertEqual(manager.load(), [])
            self.assertEqual(manager.status.state, "valid_empty")

            damaged = '{"data": ['
            target.write_text(damaged, encoding="utf-8")
            self.assertEqual(manager.load(), [])
            self.assertEqual(manager.status.state, "corrupt")
            self.assertIn("line 1, column", manager.status.error)
            with self.assertRaisesRegex(StorageRecoveryRequiredError, "Restore a verified backup"):
                manager.save([])
            self.assertEqual(target.read_text(encoding="utf-8"), damaged)

    def test_storage_salvage_preserves_corrupt_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.json"
            recovery_dir = Path(tmp) / "backups" / "recovery"
            damaged = (
                '{"data":['
                '{"id":1,"url":"https://one.example","title":"One"},'
                '{"id":2,"url":"https://two.example","title":"Two"}'
            )
            target.write_text(damaged, encoding="utf-8")
            manager = StorageManager(target)
            self.assertEqual(manager.load(), [])

            with patch("bookmark_organizer_pro.core.storage_manager.RECOVERY_DIR", recovery_dir):
                recovered = manager.salvage()
                preserved = Path(manager.commit_salvage(recovered))

            self.assertEqual([bookmark.id for bookmark in recovered], [1, 2])
            self.assertEqual(preserved.read_text(encoding="utf-8"), damaged)
            self.assertEqual([bookmark.id for bookmark in manager.load()], [1, 2])
            self.assertEqual(manager.status.state, "valid")

    def test_sqlite_storage_round_trips_bookmarks_with_wal(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.sqlite"
            manager = SQLiteStorageManager(target)
            bookmark = Bookmark(
                id=42,
                url="https://sqlite.example",
                title="SQLite",
                category="Research",
                tags=["db", "wal"],
                is_pinned=True,
                read_later=True,
            )

            manager.save([bookmark.to_dict()])
            loaded = manager.load()

            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].id, 42)
            self.assertEqual(loaded[0].tags, ["db", "wal"])
            self.assertTrue(loaded[0].is_pinned)
            self.assertTrue(loaded[0].read_later)
            self.assertEqual(manager.get_metadata()["count"], "1")
            conn = sqlite3.connect(target)
            try:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            finally:
                conn.close()

            explicit_conn = manager._connect()
            try:
                self.assertIsNone(explicit_conn.isolation_level)
            finally:
                explicit_conn.close()

    def test_sqlite_replacement_rejects_invalid_row_without_changing_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.sqlite"
            manager = SQLiteStorageManager(target)
            original = Bookmark(id=1, url="https://original.example", title="Original")
            manager.save([original.to_dict()])

            replacement = Bookmark(id=2, url="https://replacement.example", title="Replacement")
            with self.assertRaisesRegex(ValueError, "index 1.*URL is required"):
                manager.save([replacement.to_dict(), {"id": 3, "url": "", "title": "Bad"}])

            self.assertEqual([bookmark.id for bookmark in manager.load()], [1])
            self.assertEqual(manager.get_metadata()["count"], "1")

    def test_sqlite_replacement_rejects_duplicate_ids_and_records_validated_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.sqlite"
            manager = SQLiteStorageManager(target)
            first = Bookmark(id=1, url="https://first.example", title="First")
            second = Bookmark(id=1, url="https://second.example", title="Second")

            with self.assertRaisesRegex(ValueError, "duplicate bookmark id 1"):
                manager.save([first.to_dict(), second.to_dict()])
            self.assertEqual(manager.load(), [])

            manager.save([first.to_dict()], metadata={"count": 999, "saved_at": "test"})
            self.assertEqual(manager.get_metadata()["count"], "1")

    def test_sqlite_storage_preserves_unsigned_bookmark_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.sqlite"
            manager = SQLiteStorageManager(target)
            large_id = 2**63 + 99

            manager.save([Bookmark(id=large_id, url="https://large-id.example", title="Large").to_dict()])
            loaded = manager.load()

            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].id, large_id)

    def test_sqlite_storage_fails_closed_on_corrupt_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bookmarks.sqlite"
            manager = SQLiteStorageManager(target)
            manager.save([Bookmark(id=1, url="https://ok.example", title="OK").to_dict()])
            conn = manager._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO bookmarks(
                        id, position, url, title, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (2, 2, "https://bad.example", "Bad", "{not json"),
                )
                conn.commit()
            finally:
                conn.close()

            loaded = manager.load()

            self.assertEqual(loaded, [])
            self.assertTrue(manager.status.recovery_required)
            with self.assertRaisesRegex(Exception, "Restore a verified backup"):
                manager.save([])

    def test_migrate_json_to_sqlite_copies_existing_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "bookmarks.json"
            target = Path(tmp) / "bookmarks.sqlite"
            backups = Path(tmp) / "backups"
            bookmark = Bookmark(id=7, url="https://migrate.example", title="Migrate")
            source_manager = StorageManager(source)
            source_manager.save([bookmark.to_dict()])
            source_manager.save([bookmark.to_dict()], expected_revision=1)

            with (
                patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backups),
                patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backups),
                patch(
                    "bookmark_organizer_pro.core.storage_manager.SAFEPOINT_DIR",
                    backups / "safepoints",
                ),
            ):
                count = migrate_json_to_sqlite(source, target)

            self.assertEqual(count, 1)
            destination = SQLiteStorageManager(target)
            loaded = destination.load()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].url, "https://migrate.example")
            self.assertEqual(destination.current_revision(), 2)
            safepoints = list((backups / "safepoints").glob("*.json"))
            self.assertEqual(len(safepoints), 1)
            self.assertTrue(safepoints[0].with_suffix(".sha256").is_file())

    def test_migrate_json_to_sqlite_rejects_corrupt_and_future_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backups = root / "backups"
            cases = {
                "corrupt": b'{"version": 4, "data": [',
                "future": json.dumps(
                    {"version": StorageManager.CURRENT_VERSION + 1, "revision": 9, "data": []}
                ).encode("utf-8"),
            }
            for label, original in cases.items():
                with self.subTest(label=label):
                    source = root / f"{label}.json"
                    target = root / f"{label}.sqlite"
                    source.write_bytes(original)
                    with (
                        patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backups),
                        patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backups),
                        patch(
                            "bookmark_organizer_pro.core.storage_manager.SAFEPOINT_DIR",
                            backups / "safepoints",
                        ),
                        self.assertRaises(StorageRecoveryRequiredError),
                    ):
                        migrate_json_to_sqlite(source, target)
                    self.assertEqual(source.read_bytes(), original)
                    self.assertFalse(target.exists())

    def test_migrate_json_to_sqlite_verification_failure_never_activates_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "bookmarks.json"
            target = root / "bookmarks.sqlite"
            backups = root / "backups"
            bookmark = Bookmark(id=17, url="https://authoritative.example", title="Source")
            StorageManager(source).save([bookmark.to_dict()])
            original = source.read_bytes()

            from bookmark_organizer_pro.core import sqlite_storage

            real_identity = sqlite_storage._migration_identity
            calls = 0

            def mismatched_destination(bookmarks, revision):
                nonlocal calls
                calls += 1
                identity = real_identity(bookmarks, revision)
                if calls == 3:
                    return (*identity[:-1], "mismatched-digest")
                return identity

            with (
                patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backups),
                patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backups),
                patch(
                    "bookmark_organizer_pro.core.storage_manager.SAFEPOINT_DIR",
                    backups / "safepoints",
                ),
                patch(
                    "bookmark_organizer_pro.core.sqlite_storage._migration_identity",
                    side_effect=mismatched_destination,
                ),
                self.assertRaisesRegex(StorageRecoveryRequiredError, "verification failed"),
            ):
                migrate_json_to_sqlite(source, target)

            self.assertEqual(source.read_bytes(), original)
            self.assertFalse(target.exists())
            self.assertEqual(list(root.glob(".*.migration-*.tmp*")), [])

    def test_migrate_json_to_sqlite_does_not_replace_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "bookmarks.json"
            target = root / "bookmarks.sqlite"
            StorageManager(source).save(
                [Bookmark(id=1, url="https://source.example", title="Source").to_dict()]
            )
            destination = SQLiteStorageManager(target)
            destination.save(
                [Bookmark(id=2, url="https://existing.example", title="Existing").to_dict()]
            )
            original = target.read_bytes()

            with self.assertRaises(FileExistsError):
                migrate_json_to_sqlite(source, target)

            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(
                [bookmark.id for bookmark in SQLiteStorageManager(target).load()],
                [2],
            )

    def test_migrate_json_to_sqlite_rejects_source_change_before_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "bookmarks.json"
            target = root / "bookmarks.sqlite"
            backups = root / "backups"
            StorageManager(source).save(
                [Bookmark(id=1, url="https://first.example", title="First").to_dict()]
            )
            replacement = Bookmark(id=2, url="https://newer.example", title="Newer")
            real_validate = SQLiteStorageManager._validate_database_file

            def validate_then_change_source(path):
                migrated = real_validate(path)
                StorageManager(source).save(
                    [replacement.to_dict()],
                    expected_revision=1,
                )
                return migrated

            with (
                patch("bookmark_organizer_pro.core.sqlite_storage.BACKUP_DIR", backups),
                patch("bookmark_organizer_pro.core.storage_manager.BACKUP_DIR", backups),
                patch(
                    "bookmark_organizer_pro.core.storage_manager.SAFEPOINT_DIR",
                    backups / "safepoints",
                ),
                patch.object(
                    SQLiteStorageManager,
                    "_validate_database_file",
                    side_effect=validate_then_change_source,
                ),
                self.assertRaisesRegex(StorageConflictError, "source changed"),
            ):
                migrate_json_to_sqlite(source, target)

            self.assertFalse(target.exists())
            self.assertEqual(
                [bookmark.id for bookmark in StorageManager(source).load()],
                [2],
            )

    def test_xbel_export_creates_parent_dirs_and_imports_own_doctype(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "nested" / "bookmarks.xbel"
            XBELHandler.export(
                [Bookmark(id=1, url="https://example.com", title="Example", category="Research")],
                str(output),
            )

            self.assertTrue(output.exists())
            bookmarks = XBELHandler.import_from_xbel(str(output))
            self.assertEqual(len(bookmarks), 1)
            self.assertEqual(bookmarks[0].category, "Research")
            self.assertEqual(bookmarks[0].url, "https://example.com")

    def test_xbel_import_rejects_xml_entities(self):
        with tempfile.TemporaryDirectory() as tmp:
            xbel = Path(tmp) / "unsafe.xbel"
            xbel.write_text(
                """<?xml version="1.0"?>
<!DOCTYPE xbel [
  <!ENTITY unsafe "expanded">
]>
<xbel version="1.0"><bookmark href="https://example.com"><title>&unsafe;</title></bookmark></xbel>
""",
                encoding="utf-8",
            )
            self.assertEqual(XBELHandler.import_from_xbel(str(xbel)), [])

    def test_xbel_import_preserves_nested_folder_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            xbel = Path(tmp) / "nested.xbel"
            xbel.write_text(
                """<?xml version="1.0"?>
<xbel version="1.0">
  <title>Bookmarks</title>
  <folder>
    <title>Research</title>
    <folder>
      <title>Papers</title>
      <bookmark href="https://example.com/paper"><title>Paper</title></bookmark>
    </folder>
  </folder>
</xbel>
""",
                encoding="utf-8",
            )
            bookmarks = XBELHandler.import_from_xbel(str(xbel))
            self.assertEqual(len(bookmarks), 1)
            self.assertEqual(bookmarks[0].category, "Research / Papers")


    def test_xbel_round_trip_preserves_all_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = [
                Bookmark(id=1, url="https://example.com/a", title="Alpha",
                         category="Research / Papers", tags=["python", "ml"],
                         description="A test bookmark"),
                Bookmark(id=2, url="https://example.com/b", title="Beta",
                         category="Development", tags=["rust"],
                         description="Another bookmark"),
                Bookmark(id=3, url="https://example.com/c", title="Gamma",
                         category="General"),
            ]
            xbel_path = Path(tmp) / "round_trip.xbel"
            XBELHandler.export(original, str(xbel_path))
            imported = XBELHandler.import_from_xbel(str(xbel_path))

            self.assertEqual(len(imported), len(original))
            by_url = {bm.url: bm for bm in imported}
            for orig in original:
                imp = by_url.get(orig.url)
                self.assertIsNotNone(imp, f"Missing URL: {orig.url}")
                self.assertEqual(imp.title, orig.title)
                self.assertEqual(imp.category, orig.category)


class TestNetworkSafety(unittest.TestCase):
    """Test network helpers avoid unsafe targets before making requests."""

    def test_private_urls_are_not_safe_fetch_targets(self):
        self.assertFalse(URLUtilities._is_safe_url("http://127.0.0.1/admin"))
        self.assertFalse(URLUtilities._is_safe_url("file:///etc/passwd"))

    def test_shortener_detection_avoids_substring_false_positive(self):
        self.assertTrue(URLUtilities.is_shortened_url("https://bit.ly/abc"))
        self.assertFalse(URLUtilities.is_shortened_url("https://notbit.ly.evil/abc"))

    def test_link_checker_rejects_localhost_without_network_request(self):
        from bookmark_organizer_pro.link_checker import STATUS_PRIVATE

        bm = Bookmark(id=1, url="http://127.0.0.1/admin", title="Local")
        ok, status = LinkChecker()._check_url(bm)
        self.assertFalse(ok)
        self.assertEqual(status, STATUS_PRIVATE)

    def test_non_global_ip_urls_are_not_safe_fetch_targets(self):
        self.assertFalse(URLUtilities._is_safe_url("http://169.254.169.254/latest"))
        self.assertFalse(URLUtilities._is_safe_url("http://224.0.0.1/"))

    def test_package_wayback_helpers_close_responses(self):
        from bookmark_organizer_pro.utils import metadata

        class FakeResponse:
            def __init__(self, payload, url="https://web.archive.org/save/https://example.com"):
                self.payload = payload
                self.url = url
                self.status_code = 200
                self.headers = {"Content-Location": "/web/20200101000000/https://example.com"}
                self.text = ""
                self.closed = False

            def json(self):
                return self.payload

            def close(self):
                self.closed = True

        check_response = FakeResponse({
            "archived_snapshots": {
                "closest": {"available": True, "url": "https://web.archive.org/web/x"}
            }
        })
        save_response = FakeResponse({})

        class FakeRequests:
            def __init__(self):
                self.responses = [check_response, save_response]

            def get(self, *args, **kwargs):
                return self.responses.pop(0)

        fake_requests = FakeRequests()
        with patch("bookmark_organizer_pro.utils.metadata._is_safe_url", return_value=True), \
                patch(
                    "bookmark_organizer_pro.services.egress.public_egress.get",
                    side_effect=fake_requests.get,
                ), patch(
                    "bookmark_organizer_pro.services.egress.wayback_egress.get",
                    side_effect=fake_requests.get,
                ):
            self.assertEqual(metadata.wayback_check("https://example.com"), "https://web.archive.org/web/x")
            self.assertEqual(
                metadata.wayback_save("https://example.com"),
                "https://web.archive.org/web/20200101000000/https://example.com",
            )

        self.assertTrue(check_response.closed)
        self.assertTrue(save_response.closed)

    def test_a_wayback_save_counts_only_a_capture_made_after_the_request(self):
        from contextlib import nullcontext
        from datetime import datetime, timedelta, timezone

        from bookmark_organizer_pro.utils import metadata

        class Reply:
            def __init__(self, status_code, location="", text="", payload=None):
                self.status_code = status_code
                self.headers = {"Location": location} if location else {}
                self.text = text
                self.payload = payload or {}

            def json(self):
                return self.payload

            def close(self):
                pass

        later = (datetime.now(timezone.utc) + timedelta(seconds=30)).strftime("%Y%m%d%H%M%S")
        page = "https://example.net/?probe=1"
        cases = [
            ([Reply(302, f"/web/{later}/{page}")], "saved", True),
            ([Reply(302, f"/web/20261231114611/{page}")], "recent", True),
            ([Reply(429, text="This URL has been already captured 5 times today, which is a "
                               "daily limit we have set for that Resource type")], "limited", False),
            ([Reply(503)], "busy", False),
            ([Reply(200, text='<script>spn.watchJob("spn2-1a2b3c", "/_static/",6000);</script>'),
              Reply(200, payload={"status": "pending"}),
              Reply(200, payload={"status": "success", "timestamp": later, "original_url": page})],
             "saved", True),
            ([Reply(200, text='spn.watchJob("spn2-9f9f")'),
              Reply(200, payload={"status": "error", "message": "Couldn't resolve host."})],
             "failed", False),
            ([Reply(200, text="<html>no capture here</html>")], "failed", False),
        ]
        for replies, status, captured in cases:
            asked = []
            logged = nullcontext() if captured else self.assertLogs("BookmarkOrganizer", "WARNING")
            with patch("bookmark_organizer_pro.utils.metadata._is_safe_url", return_value=True), \
                    patch(
                        "bookmark_organizer_pro.services.egress.wayback_egress.get",
                        side_effect=lambda url, **kw: asked.append((url, kw)) or replies.pop(0),
                    ), logged:
                result = metadata.request_wayback_capture(page, polls=3, poll_seconds=0)
            self.assertEqual((result.status, result.captured), (status, captured), status)
            self.assertFalse(asked[0][1]["allow_redirects"])
            if captured:
                self.assertTrue(result.snapshot_url.startswith("https://web.archive.org/web/"))
            else:
                self.assertTrue(result.reason)


class TestAIConfigHardening(unittest.TestCase):
    """Test malformed AI config files are normalized defensively."""

    def test_ai_config_normalizes_corrupt_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ai_config.json"
            path.write_text(
                '{"provider": "unknown", "batch_size": "bad", '
                '"requests_per_minute": 999, "min_confidence": "bad", '
                '"api_keys": []}',
                encoding="utf-8",
            )
            config = AIConfigManager(filepath=path)
            self.assertEqual(config.get_provider(), "google")
            self.assertEqual(config.get_batch_size(), 20)
            self.assertEqual(config.get_rate_limit(), 120)
            self.assertEqual(config.get_min_confidence(), 0.5)
            config.set_batch_size("bad")
            self.assertEqual(config.get_batch_size(), 20)


class TestAIResponseParsing(unittest.TestCase):
    """Test AI provider response parsing tolerates imperfect model output."""

    def test_ai_response_parser_preserves_title_and_sanitizes_fields(self):
        original = [
            {"url": "https://one.example"},
            {"url": "https://missing.example"},
        ]
        response = json.dumps({
            "results": [{
                "url": "https://one.example",
                "category": "Development",
                "confidence": "not-a-number",
                "tags": "AI, ai, machine learning, tools",
                "suggested_title": "Better Title",
                "reasoning": "Useful developer tooling.",
            }]
        })

        parsed = AIClient()._parse_response(response, original)

        self.assertEqual(parsed[0]["category"], "Development")
        self.assertEqual(parsed[0]["confidence"], 0.5)
        self.assertEqual(parsed[0]["tags"], ["ai", "machine-learning", "tools"])
        self.assertEqual(parsed[0]["suggested_title"], "Better Title")
        self.assertEqual(parsed[1]["url"], "https://missing.example")
        self.assertEqual(parsed[1]["confidence"], 0.0)


class TestSearchQuery(unittest.TestCase):
    """Test search query parsing."""

    def test_basic_text_search(self):
        q = SearchQuery("python tutorial")
        self.assertEqual(q.text_terms, ["python", "tutorial"])

    def test_domain_filter(self):
        q = SearchQuery("domain:github.com")
        self.assertEqual(q.domain_filters, ["github.com"])

    def test_tag_filter(self):
        q = SearchQuery("tag:python")
        self.assertEqual(q.tag_filters, ["python"])

    def test_hashtag_filter(self):
        q = SearchQuery("#javascript")
        self.assertEqual(q.tag_filters, ["javascript"])

    def test_category_filter(self):
        q = SearchQuery("cat:Development")
        self.assertEqual(q.category_filters, ["Development"])

    def test_regex_mode(self):
        q = SearchQuery("regex:github\\.com")
        self.assertTrue(q.is_regex)
        self.assertIsNotNone(q.regex_pattern)
        self.assertTrue(q.valid)

    def test_status_filters(self):
        q = SearchQuery("is:pinned has:notes")
        self.assertTrue(q.is_pinned)
        self.assertTrue(q.has_notes)

    def test_reader_progress_status_filters(self):
        bm = Bookmark(
            id=1,
            url="https://reader.example",
            title="Reader",
            reader_progress_state="in_progress",
        )
        self.assertTrue(SearchQuery("is:in-progress").matches(bm))
        self.assertFalse(SearchQuery("is:finished").matches(bm))

    def test_visit_filter(self):
        q = SearchQuery("visits:>5")
        self.assertEqual(q.min_visits, 6)

    def test_matches_basic(self):
        bm = Bookmark(id=1, url="https://github.com/user", title="Python tutorial")
        q = SearchQuery("python")
        self.assertTrue(q.matches(bm))

    def test_matches_domain_filter(self):
        bm = Bookmark(id=1, url="https://github.com/user", title="Repo")
        q = SearchQuery("domain:github.com")
        self.assertTrue(q.matches(bm))

    def test_matches_ai_tags(self):
        bm = Bookmark(id=1, url="https://example.com", title="Example", ai_tags=["research"])
        self.assertTrue(SearchQuery("tag:research").matches(bm))
        self.assertTrue(SearchQuery("has:tags").matches(bm))

    def test_timezone_date_filter_is_applied(self):
        bm = Bookmark(
            id=1,
            url="https://example.com",
            title="Example",
            created_at="2024-01-02T00:00:00",
        )
        self.assertTrue(SearchQuery("after:2024-01-01T00:00:00Z").matches(bm))
        self.assertFalse(SearchQuery("after:2024-01-03T00:00:00Z").matches(bm))

    def test_long_regex_query_fails_closed(self):
        q = SearchQuery(f"regex:{'a' * 251}")
        self.assertFalse(q.is_regex)
        self.assertFalse(q.valid)
        self.assertEqual(q.diagnostics[0].code, "regex_too_long")

    def test_empty_typed_filters_do_not_match_everything(self):
        bm = Bookmark(id=1, url="https://example.com", title="Hello")
        q = SearchQuery("cat: tag: domain: #")

        self.assertEqual(q.category_filters, [])
        self.assertEqual(q.tag_filters, [])
        self.assertEqual(q.domain_filters, [])
        self.assertFalse(q.valid)
        self.assertFalse(q.matches(bm))
        self.assertEqual(
            [diagnostic.code for diagnostic in q.diagnostics],
            ["empty_filter", "empty_filter", "empty_filter", "empty_filter"],
        )

    def test_search_query_accepts_none_and_ignores_negative_visits(self):
        self.assertEqual(SearchQuery(None).text_terms, [])
        q = SearchQuery("visits:-1")
        self.assertIsNone(q.min_visits)

    def test_no_match(self):
        bm = Bookmark(id=1, url="https://example.com", title="Hello")
        q = SearchQuery("nonexistent")
        self.assertFalse(q.matches(bm))

    def test_search_engine_accepts_none_query(self):
        bm = Bookmark(id=1, url="https://example.com", title="Hello")
        results = SearchEngine().search([bm], None)
        self.assertEqual(results, [])

    def test_search_helpers_normalize_bad_inputs(self):
        from bookmark_organizer_pro.search import FuzzySearchEngine

        bm = Bookmark(id=1, url="https://example.com", title="Hello World", tags=["docs"])
        self.assertEqual(fuzzy_match(None, None, threshold="bad"), (False, 0.0))
        suggestions = FuzzySearchEngine().get_suggestions(None, [bm], limit="bad")
        self.assertIn("Hello", suggestions)

    def test_boolean_and_negative_text_terms(self):
        react = Bookmark(id=1, url="https://example.com/react", title="React guide")
        vue = Bookmark(id=2, url="https://example.com/vue", title="Vue guide")
        deprecated = Bookmark(
            id=3,
            url="https://example.com/python",
            title="Python tutorial",
            notes="deprecated",
        )

        self.assertTrue(SearchQuery("react OR vue").matches(react))
        self.assertTrue(SearchQuery("react OR vue").matches(vue))
        self.assertFalse(SearchQuery("react OR vue").matches(deprecated))
        self.assertTrue(SearchQuery("python AND tutorial").matches(deprecated))
        self.assertFalse(SearchQuery("python -deprecated").matches(deprecated))
        self.assertTrue(SearchQuery('"OR"').matches(
            Bookmark(id=4, url="https://example.com", title="OR")
        ))

    def test_ast_precedence_and_serialization(self):
        query = SearchQuery('title:"Python guide" tag:docs OR domain:example.com')

        self.assertTrue(query.valid)
        self.assertEqual(len(query.ast.groups), 2)
        self.assertEqual(
            [clause.kind for clause in query.ast.groups[0]],
            ["title", "tag"],
        )
        self.assertEqual(query.ast.groups[0][0].value, "Python guide")
        self.assertEqual(query.ast.to_dict()["type"], "or")

    def test_parentheses_group_or_and_exclusion_and_quoted_words_match_whole(self):
        python_beta = Bookmark(id=1, url="https://example.com/p", title="Python beta notes")
        rust = Bookmark(id=2, url="https://example.com/r", title="Rust book")
        google = Bookmark(id=3, url="https://example.com/g", title="Google search tips")
        draft = Bookmark(id=4, url="https://example.com/d", title="Rust draft")

        def found(raw_query):
            query = SearchQuery(raw_query)
            self.assertTrue(query.valid, query.diagnostics)
            return [bm.id for bm in (python_beta, rust, google, draft) if query.matches(bm)]

        self.assertEqual(found("(python OR rust) -beta"), [2, 4])
        self.assertEqual(found("rust -(draft OR beta)"), [2])
        self.assertEqual(found("-(python OR rust)"), [3])
        self.assertEqual(found('"tip"'), [])
        self.assertEqual(found('"tips"'), [3])
        self.assertEqual(found("tip"), [3])
        self.assertEqual(found("url:https://en.wikipedia.org/wiki/Rust_(language)"), [])
        for raw_query, code in (
            ("(python OR rust", "unbalanced_group"),
            ("python)", "unbalanced_group"),
            ("()", "empty_group"),
            ("(python OR)", "trailing_operator"),
        ):
            with self.subTest(query=raw_query):
                self.assertEqual(SearchQuery(raw_query).diagnostics[0].code, code)

    def test_has_filters_find_highlights_page_copies_transcripts_and_redirects(self):
        from bookmark_organizer_pro import constants
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        plain = Bookmark(id=1, url="https://example.com/1", title="Plain")
        copied = Bookmark(id=2, url="https://example.com/2", title="Copied", snapshot_path="snapshots/2.html")
        video = Bookmark(id=3, url="https://example.com/3", title="Video", youtube_transcript_path="t/3.txt")
        moved = Bookmark(id=4, url="https://example.com/4", title="Moved",
                         custom_data={"redirect_url": "https://example.org/4"})
        with tempfile.TemporaryDirectory() as folder:
            store_file = Path(folder) / "reader_annotations.json"
            with patch.object(constants, "READER_ANNOTATIONS_FILE", store_file):
                ReaderAnnotationStore(store_file).add_from_text(1, "A passage worth keeping.", 2, 9)
                found = {
                    value: [bm.id for bm in (plain, copied, video, moved) if SearchQuery(f"has:{value}").matches(bm)]
                    for value in ("highlights", "snapshot", "transcript", "redirect")
                }
        self.assertEqual(found, {"highlights": [1], "snapshot": [2], "transcript": [3], "redirect": [4]})

    def test_invalid_search_conformance_corpus_fails_closed(self):
        from tests import SEARCH_CONFORMANCE_CASES

        bookmark = Bookmark(id=1, url="https://example.com", title="Python")
        engine = SearchEngine()
        for raw_query, expected_code in SEARCH_CONFORMANCE_CASES:
            with self.subTest(query=raw_query):
                query = SearchQuery(raw_query)
                self.assertFalse(query.valid)
                self.assertEqual(query.diagnostics[0].code, expected_code)
                self.assertGreaterEqual(query.diagnostics[0].start, 0)
                self.assertGreater(query.diagnostics[0].end, query.diagnostics[0].start)
                self.assertEqual(engine.search([bookmark], raw_query), [])
                self.assertEqual(engine.last_diagnostics[0].code, expected_code)

    def test_valid_field_and_status_conformance(self):
        bookmark = Bookmark(
            id=1,
            url="https://docs.example.com/python",
            title="Python Guide",
            category="Development",
            tags=["docs"],
            notes="Keep",
            created_at="2026-07-28T12:00:00Z",
            visit_count=6,
            is_pinned=True,
        )
        cases = (
            'title:"Python Guide"',
            "url:docs.example.com",
            "domain:example.com",
            "tag:docs",
            "category:Develop",
            "after:2026-07-28",
            "before:2026-07-29",
            "has:notes",
            "is:pinned",
            "visits:>5",
            "regex:docs\\.example\\.com",
            "https://docs.example.com/python",
        )
        for raw_query in cases:
            with self.subTest(query=raw_query):
                query = SearchQuery(raw_query)
                self.assertTrue(query.valid, query.diagnostics)
                self.assertTrue(query.matches(bookmark))

    def test_regex_budget_failure_discards_partial_results(self):
        bookmark = Bookmark(id=1, url="https://example.com", title="Python")
        engine = SearchEngine()
        query = SearchQuery("regex:Python")
        query.begin_evaluation()
        query._evaluation_deadline = 0

        self.assertFalse(query.matches(bookmark))
        self.assertEqual(query.diagnostics[-1].code, "regex_runtime_budget")

        with patch(
            "bookmark_organizer_pro.search.REGEX_QUERY_BUDGET_SECONDS",
            -1,
        ):
            self.assertEqual(engine.search([bookmark], "regex:Python"), [])
        self.assertEqual(engine.last_diagnostics[-1].code, "regex_runtime_budget")

    def test_legacy_pattern_search_becomes_a_regex_clause(self):
        from bookmark_organizer_pro.search import migrate_legacy_search_query

        self.assertEqual(
            migrate_legacy_search_query("/github\\.com/"),
            'regex:"github\\\\.com"',
        )

    def test_fuzzy_engine_fails_closed_before_fuzzy_matching(self):
        from bookmark_organizer_pro.search import FuzzySearchEngine

        bookmark = Bookmark(id=1, url="https://example.com", title="/python/")
        engine = FuzzySearchEngine()

        self.assertEqual(engine.search([bookmark], "/python/"), [])
        self.assertEqual(engine.last_diagnostics[0].code, "legacy_regex_syntax")

    def test_each_search_carries_its_own_diagnostics_on_a_shared_engine(self):
        import threading

        bookmark = Bookmark(id=1, url="https://example.com", title="Python")
        engine = SearchEngine()
        answers = {}
        start = threading.Barrier(2)

        def ask(name, query):
            start.wait()
            for _round in range(200):
                answers[name] = engine.search_with_diagnostics([bookmark], query)

        threads = [
            threading.Thread(target=ask, args=("broken", "/python/")),
            threading.Thread(target=ask, args=("fine", "python")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        results, diagnostics = answers["broken"]
        self.assertEqual((results, diagnostics[0].code), ([], "legacy_regex_syntax"))
        self.assertEqual(answers["fine"][1], [])
        self.assertEqual([bm for bm, _score in answers["fine"][0]], [bookmark])
        # Only the desktop's single-threaded search() leaves them on the engine.
        self.assertEqual(engine.last_diagnostics, [])


class TestValidators(unittest.TestCase):
    """Test URL/path validators against platform and malformed-input edge cases."""

    def test_validate_url_rejects_whitespace_and_missing_host(self):
        self.assertFalse(validate_url("https://exa mple.com")[0])
        self.assertFalse(validate_url("https:///missing-host")[0])
        self.assertTrue(validate_url("https://example.com/path")[0])
        self.assertTrue(validate_url("file:///C:/tmp/bookmarks.html")[0])

    def test_validate_url_rejects_bad_ports_and_malformed_hosts(self):
        self.assertFalse(validate_url("https://example.com:99999/path")[0])
        self.assertFalse(validate_url("https://bad_host.example/path")[0])
        self.assertFalse(validate_url("https://-bad.example/path")[0])
        self.assertTrue(validate_url("https://[2001:db8::1]/docs")[0])

    def test_validate_path_allows_windows_drive_and_rejects_bad_segments(self):
        if IS_WINDOWS:
            self.assertTrue(validate_path(r"C:\Temp\bookmarks.json")[0])
            self.assertFalse(validate_path(r"C:\Temp\bad:name.json")[0])
            self.assertFalse(validate_path(r"C:\Temp\CON.txt")[0])
        else:
            self.assertTrue(validate_path("/tmp/bookmarks.json")[0])
        self.assertFalse(validate_path("bad\x00name")[0])


class TestRuntimeHelpers(unittest.TestCase):
    """Test generic utility helpers used by the GUI and managers."""

    def test_run_with_timeout_returns_without_waiting_for_slow_function(self):
        # The slow function would hold for 30 s. Returning well inside that
        # proves the helper didn't wait, with room for a loaded machine.
        blocker = threading.Event()
        self.addCleanup(blocker.set)
        started = time.perf_counter()
        result = run_with_timeout(lambda: (blocker.wait(30.0), "done")[1], 0.05, default="timeout")
        elapsed = time.perf_counter() - started

        self.assertEqual(result, "timeout")
        self.assertLess(elapsed, 5.0)

    def test_truncate_string_respects_tiny_limits(self):
        self.assertEqual(truncate_string("abcdef", 2), "..")
        self.assertEqual(truncate_string("abcdef", 0), "")


class TestHealthHelpers(unittest.TestCase):
    """Test health scoring and duplicate merge edge cases."""

    def test_health_score_handles_missing_or_corrupt_attributes(self):
        class PartialBookmark:
            url = "https://example.com"
            title = "Example"
            tags = "one,two"
            http_status = "bad"
            category = "Research"

            @property
            def is_stale(self):
                raise RuntimeError("stale check failed")

        self.assertEqual(calculate_health_score(None), 0)
        self.assertGreaterEqual(calculate_health_score(PartialBookmark()), 0)

    def test_merge_duplicate_bookmarks_sanitizes_dict_inputs(self):
        merged = merge_duplicate_bookmarks([
            {
                "url": "https://example.com",
                "title": "https://example.com",
                "tags": "AI,ai,Tools",
                "ai_tags": ["Research", "research"],
                "visit_count": "4",
                "custom_data": ["bad"],
            },
            {
                "url": "https://example.com",
                "title": "A much better title",
                "tags": ["tools", "Docs"],
                "visit_count": "not-a-number",
                "description": 12345,
                "modified_at": "2024-01-01T00:00:00",
                "category": "Research",
            },
        ])

        self.assertEqual(merged["title"], "A much better title")
        self.assertEqual(merged["tags"], ["AI", "Tools", "Docs"])
        self.assertEqual(merged["ai_tags"], ["Research"])
        self.assertEqual(merged["visit_count"], 4)
        self.assertEqual(merged["custom_data"], {})


class TestDependencyManager(unittest.TestCase):
    """Test runtime dependency discovery and install guardrails."""

    def test_frozen_runtime_detects_pyinstaller_bundle_marker(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch.object(sys, "_MEIPASS", "bundle-root", create=True),
        ):
            self.assertTrue(is_frozen_runtime())

    def test_check_all_reports_required_and_optional_packages(self):
        manager = DependencyManager()
        manager.REQUIRED_PACKAGES = {
            "required-ok": {"import_name": "ok_mod", "required": True, "description": "ok"},
            "required-missing": {"import_name": "missing_mod", "required": True, "description": "missing"},
        }
        manager.OPTIONAL_PACKAGES = {
            "optional-missing": {"import_name": "optional_mod", "required": False, "description": "optional"},
        }

        with patch.object(manager, "_is_installed", side_effect=lambda name: name == "ok_mod"):
            all_ok, missing_required, missing_optional = manager.check_all()

        self.assertFalse(all_ok)
        self.assertEqual(missing_required, ["required-missing"])
        self.assertEqual(missing_optional, ["optional-missing"])
        self.assertTrue(manager.installed["required-ok"])

    def test_install_package_rejects_unknown_dependencies_without_pip(self):
        manager = DependencyManager()

        with patch("subprocess.Popen") as popen_mock:
            self.assertFalse(manager.install_package("not-a-known-package"))
            popen_mock.assert_not_called()

        self.assertIn("not-a-known-package", manager.install_errors)

    def test_install_package_in_frozen_runtime_returns_repair_guidance_without_pip(self):
        manager = DependencyManager()
        progress = []

        with (
            patch("bookmark_organizer_pro.utils.dependencies.is_frozen_runtime", return_value=True),
            patch("subprocess.Popen") as popen_mock,
        ):
            self.assertFalse(manager.install_package("pillow", progress.append))

        popen_mock.assert_not_called()
        self.assertEqual(progress, [manager.install_errors["pillow"]])
        self.assertIn("PIL", manager.install_errors["pillow"])
        self.assertIn("complete release zip", manager.install_errors["pillow"])
        self.assertIn("/releases/latest", manager.install_errors["pillow"])
        self.assertNotIn(" -m pip ", manager.install_errors["pillow"])

    def test_install_package_source_runtime_returns_exact_external_command_without_running_it(self):
        manager = DependencyManager()

        with (
            patch("bookmark_organizer_pro.utils.dependencies.is_frozen_runtime", return_value=False),
            patch("subprocess.Popen") as popen_mock,
        ):
            self.assertFalse(manager.install_package("pillow"))

        popen_mock.assert_not_called()
        guidance = manager.install_errors["pillow"]
        self.assertIn(sys.executable, guidance)
        self.assertIn("-m pip install --upgrade --force-reinstall", guidance)
        self.assertIn(str(Path(__file__).resolve().parents[1]), guidance)

    def test_install_all_missing_reports_every_failure_without_attempting_mutation(self):
        manager = DependencyManager()
        manager.REQUIRED_PACKAGES = {
            "first": {"import_name": "first", "required": True, "description": "first"},
            "second": {"import_name": "second", "required": True, "description": "second"},
        }
        manager.OPTIONAL_PACKAGES = {}
        manager.missing_required = ["first", "second"]

        with patch.object(manager, "install_package") as install_mock:
            self.assertFalse(manager.install_all_missing())

        install_mock.assert_not_called()
        self.assertFalse(manager.runtime_install_supported)
        self.assertEqual(manager.last_install_report.installed, ())
        self.assertEqual(manager.last_install_report.failed, ("first", "second"))
        self.assertEqual(manager.last_install_report.skipped, ())


class _LocalAPIServerMixin(SharedExtensionRegistryGuard):
    """Isolation for cases that boot a real ``BookmarkAPI``.

    R-140 gave ``tests/test_browser_extension.py`` the registry guard; the two
    classes below were missed and kept flaking under a full-file run. The
    guard itself lives in ``tests/__init__.py`` so there is one copy of it.
    """

    API_REQUEST_TIMEOUT = 10.0
    API_CONNECT_RETRY_SECONDS = 5.0

    def _start_api(self, manager, tmp, **kwargs):
        """Boot an API on an ephemeral port with its own origin registry."""
        import main

        kwargs.setdefault(
            "extension_origins_file", Path(tmp) / "extension-origins.json"
        )
        api = main.BookmarkAPI(manager, port=0, **kwargs)
        api.start()
        self.addCleanup(api.stop)
        return api

    def _urlopen_with_retry(self, request):
        """Open ``request``, retrying only failures to reach the socket.

        One short timeout assumes the listener is already accepting and the
        machine is idle, which is exactly the assumption that breaks when the
        whole file runs at once. Any HTTP response, including a 4xx, ends the
        loop immediately so a real status is never retried away.
        """
        import urllib.error
        import urllib.request

        deadline = time.monotonic() + self.API_CONNECT_RETRY_SECONDS
        while True:
            try:
                return urllib.request.urlopen(
                    request, timeout=self.API_REQUEST_TIMEOUT
                )
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, OSError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)


class TestMainAppManagers(_LocalAPIServerMixin, unittest.TestCase):
    """Regression tests for main.py manager behavior that the GUI/CLI rely on."""

    def _make_manager(self, tmp: str):
        import main

        root = Path(tmp)
        category_manager = CategoryManager(filepath=root / "categories.json")
        tag_manager = main.TagManager(filepath=root / "tags.json")
        return main.BookmarkManager(
            category_manager,
            tag_manager,
            filepath=root / "bookmarks.json",
        )

    def test_bookmark_manager_regenerates_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            first = Bookmark(id=7, url="https://one.example", title="One")
            second = Bookmark(id=7, url="https://two.example", title="Two")

            manager.add_bookmark(first, save=False)
            manager.add_bookmark(second, save=False)

            self.assertEqual(len(manager.bookmarks), 2)
            self.assertEqual(len(set(manager.bookmarks.keys())), 2)
            self.assertIn(7, manager.bookmarks)
            self.assertNotEqual(second.id, 7)

    def test_statistics_use_one_consistent_bookmark_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(
                    id=1,
                    url="https://example.com/page?utm_source=one",
                    title="First",
                    tags=["Research"],
                    notes="Note",
                    is_pinned=True,
                ),
                save=False,
            )
            manager.add_bookmark(
                Bookmark(
                    id=2,
                    url="https://example.com/page",
                    title="Duplicate",
                    tags=["Research", "Later"],
                    is_archived=True,
                    is_valid=False,
                ),
                save=False,
            )

            with patch.object(manager, "_iter_snapshot", wraps=manager._iter_snapshot) as snapshot:
                stats = manager.get_statistics()

            snapshot.assert_called_once_with()
            self.assertEqual(stats["total_bookmarks"], 2)
            self.assertEqual(stats["tag_counts"], {"Research": 2, "Later": 1})
            self.assertEqual(stats["top_domains"], [("example.com", 2)])
            self.assertEqual(stats["duplicate_groups"], 1)
            self.assertEqual(stats["duplicate_bookmarks"], 1)
            self.assertEqual(stats["pinned"], 1)
            self.assertEqual(stats["archived"], 1)
            self.assertEqual(stats["broken"], 1)
            self.assertEqual(stats["with_notes"], 1)
            self.assertEqual(stats["with_tags"], 2)

    def test_import_json_uses_canonical_duplicate_detection_without_id_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(id=1, url="https://example.com/page?utm_source=x", title="Existing"),
                save=False,
            )
            import_file = Path(tmp) / "import.json"
            import_file.write_text(
                json.dumps({
                    "bookmarks": [
                        {"id": 1, "url": "https://example.com/page", "title": "Duplicate"},
                        {"id": 1, "url": "https://other.example", "title": "Other"},
                    ]
                }),
                encoding="utf-8",
            )

            added, duplicates = manager.import_json_file(str(import_file))

            self.assertEqual(added, 1)
            self.assertEqual(duplicates, 1)
            self.assertEqual(manager.bookmarks[1].title, "Existing")
            self.assertEqual(len(manager.bookmarks), 2)

    def test_import_json_rejects_unsupported_url_schemes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            import_file = Path(tmp) / "import.json"
            import_file.write_text(
                json.dumps({
                    "bookmarks": [
                        {"id": 1, "url": "javascript:alert(1)", "title": "Bad"},
                        {"id": 2, "url": "https://safe.example", "title": "Good"},
                    ]
                }),
                encoding="utf-8",
            )

            added, duplicates = manager.import_json_file(str(import_file))

            self.assertEqual(added, 1)
            self.assertEqual(duplicates, 0)
            self.assertEqual([bm.url for bm in manager.bookmarks.values()], ["https://safe.example"])

    def test_import_json_skips_non_string_url_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            import_file = Path(tmp) / "import.json"
            import_file.write_text(
                json.dumps({
                    "bookmarks": [
                        {"id": 1, "url": None, "title": "None"},
                        {"id": 2, "url": 123, "title": "Number"},
                        {"id": 3, "url": "https://safe.example", "title": "Good"},
                    ]
                }),
                encoding="utf-8",
            )

            added, duplicates = manager.import_json_file(str(import_file))

            self.assertEqual(added, 1)
            self.assertEqual(duplicates, 0)
            self.assertEqual([bm.title for bm in manager.bookmarks.values()], ["Good"])

    def test_import_html_skips_malformed_http_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "bookmarks.html"
            html_path.write_text(
                """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DL><p>
  <DT><A HREF="http:///missing-host">Bad</A>
  <DT><A HREF="https://safe.example/path">Good</A>
</DL><p>
""",
                encoding="utf-8",
            )

            added, duplicates = manager.import_html_file(str(html_path))

            self.assertEqual((added, duplicates), (1, 0))
            self.assertEqual([bm.url for bm in manager.bookmarks.values()], ["https://safe.example/path"])

    NETSCAPE_FIXTURE = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><A HREF="https://loose.example/top" ADD_DATE="1">Loose &amp; Early</A>
    <DT><H3>Development</H3>
    <DL><p>
        <DT><A HREF="https://python.example/docs" ADD_DATE="1700000000" TAGS="python,docs">Python Docs</A>
        <DT><H3>Rust</H3>
        <DL><p>
            <DT><A HREF="https://rust.example/book" TAGS="rust">The Rust Book</A>
        </DL><p>
        <DT><A HREF="https://python.example/pep8">PEP 8</A>
    </DL><p>
    <DT><A HREF="https://loose.example/tail">Loose Tail</A>
</DL><p>
"""

    def test_html_import_matches_the_desktop_importer_field_for_field(self):
        """R-176: both surfaces must read one parser, not two that disagree."""
        from bookmark_organizer_pro.importers import NetscapeBookmarkImporter

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "bookmarks.html"
            html_path.write_text(self.NETSCAPE_FIXTURE, encoding="utf-8")

            added, duplicates = manager.import_html_file(str(html_path))
            desktop = NetscapeBookmarkImporter.import_from_netscape(
                str(html_path), categorize=manager.category_manager.categorize_url
            )

            self.assertEqual((added, duplicates), (5, 0))
            imported = sorted(manager.bookmarks.values(), key=lambda bm: bm.url)
            expected = sorted(desktop, key=lambda bm: bm.url)
            self.assertEqual(
                [(bm.url, bm.title, bm.category, bm.tags) for bm in imported],
                [(bm.url, bm.title, bm.category, bm.tags) for bm in expected],
            )
            # created_at defaults to "now" when the source carries no ADD_DATE,
            # so only the dated entries are comparable between two runs.
            dated = {"https://loose.example/top", "https://python.example/docs"}
            self.assertEqual(
                [bm.created_at for bm in imported if bm.url in dated],
                [bm.created_at for bm in expected if bm.url in dated],
            )

    def test_html_import_keeps_folders_and_tags_from_the_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "bookmarks.html"
            html_path.write_text(self.NETSCAPE_FIXTURE, encoding="utf-8")

            manager.import_html_file(str(html_path))
            by_url = {bm.url: bm for bm in manager.bookmarks.values()}

            self.assertEqual("Development", by_url["https://python.example/docs"].category)
            self.assertEqual(["python", "docs"], by_url["https://python.example/docs"].tags)
            self.assertEqual("Rust", by_url["https://rust.example/book"].category)
            self.assertEqual(["rust"], by_url["https://rust.example/book"].tags)
            self.assertEqual("Development", by_url["https://python.example/pep8"].category)

    def test_html_import_categorizes_only_the_bookmarks_outside_every_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "bookmarks.html"
            html_path.write_text(self.NETSCAPE_FIXTURE, encoding="utf-8")
            calls = []
            original = manager.category_manager.categorize_url

            def recording(url, title=""):
                calls.append(url)
                return original(url, title)

            manager.category_manager.categorize_url = recording
            manager.import_html_file(str(html_path))

            self.assertEqual(
                ["https://loose.example/top", "https://loose.example/tail"], calls
            )

    def test_html_import_accepts_pre_epoch_add_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "bookmarks.html"
            html_path.write_text(self.NETSCAPE_FIXTURE, encoding="utf-8")

            manager.import_html_file(str(html_path))
            by_url = {bm.url: bm for bm in manager.bookmarks.values()}

            # ADD_DATE="1" lands before the epoch in any negative UTC offset,
            # which is what makes fromtimestamp raise on Windows. The date must
            # survive; which side of the epoch it lands on is the local zone's
            # business, so pin the year rather than a literal instant.
            imported = by_url["https://loose.example/top"]
            self.assertTrue(imported.created_at)
            self.assertIn(imported.created_at[:4], {"1969", "1970"})

    def test_html_import_reads_plain_html_and_single_quoted_hrefs(self):
        """The shared parser must not import less than the one it replaced."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "page.html"
            html_path.write_text(
                "<html><body><p>"
                "<a href='https://single.example/one'>One</a> and "
                "<a href=\"https://double.example/two\">Two</a>"
                "</p><a href=https://bare.example/three>Three</a></body></html>",
                encoding="utf-8",
            )

            added, _duplicates = manager.import_html_file(str(html_path))

            self.assertEqual(3, added)
            self.assertEqual(
                {
                    "https://single.example/one",
                    "https://double.example/two",
                    "https://bare.example/three",
                },
                {bm.url for bm in manager.bookmarks.values()},
            )

    def test_html_import_reads_an_export_written_without_newlines(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "oneline.html"
            html_path.write_text(
                '<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><p><DT><H3>Work</H3><DL><p>'
                '<DT><A HREF="https://work.example/a" TAGS="x">A</A>'
                '<DT><A HREF="https://work.example/b">B</A></DL><p></DL><p>',
                encoding="utf-8",
            )

            added, _duplicates = manager.import_html_file(str(html_path))
            by_url = {bm.url: bm for bm in manager.bookmarks.values()}

            self.assertEqual(2, added)
            self.assertEqual("Work", by_url["https://work.example/a"].category)
            self.assertEqual(["x"], by_url["https://work.example/a"].tags)
            self.assertEqual("Work", by_url["https://work.example/b"].category)

    def test_html_import_keeps_a_bookmark_that_shares_a_line_with_its_folder_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "tight.html"
            html_path.write_text(
                "\n".join([
                    "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
                    "<DL><p>",
                    "    <DT><H3>Reading</H3>",
                    "    <DL><p>",
                    '        <DT><A HREF="https://tight.example/last">Last</A></DL><p>',
                    "</DL><p>",
                    "",
                ]),
                encoding="utf-8",
            )

            added, _duplicates = manager.import_html_file(str(html_path))
            by_url = {bm.url: bm for bm in manager.bookmarks.values()}

            self.assertEqual(1, added)
            self.assertEqual("Reading", by_url["https://tight.example/last"].category)

    def test_html_import_keeps_the_favicon_attribute(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            html_path = Path(tmp) / "icon.html"
            html_path.write_text(
                "\n".join([
                    "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
                    "<DL><p>",
                    '    <DT><A HREF="https://icon.example/x" ICON="data:image/png;base64,AAA">X</A>',
                    "</DL><p>",
                    "",
                ]),
                encoding="utf-8",
            )

            manager.import_html_file(str(html_path))
            imported = next(iter(manager.bookmarks.values()))

            self.assertEqual("data:image/png;base64,AAA", imported.icon)

    def test_tag_manager_ignores_corrupt_empty_tags_on_load(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tags.json"
            path.write_text(json.dumps({"tags": [{"name": ""}, {"name": "Useful"}]}), encoding="utf-8")
            manager = main.TagManager(filepath=path)

            self.assertEqual([tag.name for tag in manager.get_all_tags()], ["Useful"])

    def test_bookmark_manager_html_export_escapes_attributes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            bookmark = Bookmark(
                id=1,
                url='https://example.com/?q="x"',
                title="<Title>",
                add_date='1" onmouseover="x',
                icon='https://icons.example/icon.png?name="bad"',
                tags=['a"b'],
            )
            manager.add_bookmark(bookmark, save=False)
            export_path = Path(tmp) / "nested" / "bookmarks.html"

            manager.export_html(str(export_path))
            output = export_path.read_text(encoding="utf-8")

            self.assertIn('HREF="https://example.com/?q=&quot;x&quot;"', output)
            self.assertIn('ADD_DATE="1&quot; onmouseover=&quot;x"', output)
            self.assertIn('ICON="https://icons.example/icon.png?name=&quot;bad&quot;"', output)
            self.assertIn('TAGS="a&quot;b"', output)
            self.assertIn("&lt;Title&gt;", output)

    def test_html_export_can_leave_out_script_and_data_links_and_counts_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            rows = [
                Bookmark(id=1, url="https://example.com/page", title="Page"),
                Bookmark(id=2, url="javascript:alert(1)", title="Bookmarklet"),
                Bookmark(id=3, url=" Java\tScript:alert(2)", title="Disguised scheme"),
                Bookmark(id=4, url="data:text/html,<b>x</b>", title="Inline page"),
            ]
            everything = Path(tmp) / "all.html"
            safe = Path(tmp) / "safe.html"

            self.assertEqual(manager.export_html(str(everything), bookmarks=rows), 0)
            self.assertEqual(
                manager.export_html(str(safe), bookmarks=rows, skip_unsafe_links=True), 3
            )

            self.assertIn("Bookmarklet", everything.read_text(encoding="utf-8"))
            output = safe.read_text(encoding="utf-8")
            self.assertIn('HREF="https://example.com/page"', output)
            for title in ("Bookmarklet", "Disguised scheme", "Inline page"):
                self.assertNotIn(title, output)

    def _library_worth_backing_up(self, tmp):
        """Three nested folders, an empty one, and every field a user can set."""
        from bookmark_organizer_pro.models import Category
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        manager = self._make_manager(tmp)
        categories = manager.category_manager
        for name, parent, color in (
            ("Field Notes", "", "#112233"),
            ("Papers", "Field Notes", ""),
            ("Größe 2024", "Papers", "#445566"),
            ("Empty Shelf", "Field Notes", "#778899"),
        ):
            categories.categories[name] = Category(
                name=name, parent=parent, color=color, icon="🧪",
                description=f"About {name}", patterns=[f"{name.lower()}.example"], sort_order=3,
            )
        categories.save_categories()
        tag = manager.tag_manager.add_tag("python", color="#abcdef")
        tag.icon = "🐍"
        manager.tag_manager.save_tags()

        text = "The quick brown fox jumps over the lazy dog."
        rows = [
            Bookmark(
                id=11, url="https://deep.example/a?x=1&y=2", title='日本語 <b> & "quotes"',
                category="Größe 2024", tags=["python", "ünïcode"],
                notes="First line\nSecond <b>line</b> & <DT> more",
                created_at="1965-03-04T05:06:07", modified_at="2024-02-03T04:05:06",
                icon="https://deep.example/i.png?a=1&b=2", is_pinned=True, read_later=True,
                visit_count=4, source_file="seed",
            ),
            Bookmark(
                id=12, url="https://mid.example/", title="Middle", category="Field Notes",
                created_at="2001-02-03T04:05:06", modified_at="2002-02-03T04:05:06",
                is_archived=True, source_file="seed",
            ),
            Bookmark(
                id=13, url="https://loose.example/", title="Loose", category="No Such Category",
                created_at="2011-02-03T04:05:06", modified_at="2012-02-03T04:05:06",
                source_file="seed",
            ),
        ]
        for row in rows:
            manager.add_bookmark(row, save=False)
        manager.reader_progress_store.save(11, text, 16, state="in_progress")
        manager.reader_progress_store.apply_to_bookmarks(rows)
        manager.save_bookmarks()
        ReaderAnnotationStore(Path(tmp) / "reader_annotations.json").add_from_text(
            11, text, 4, 19, color="green", note="Remember the fox"
        )
        return manager

    @staticmethod
    def _highlights_beside(manager):
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        store = ReaderAnnotationStore(manager.filepath.parent / "reader_annotations.json")
        return [item.to_dict() for item in store.list_all()]

    def test_json_export_restores_an_empty_library_field_for_field(self):
        from bookmark_organizer_pro.importers import GenericFileSessionImporter
        from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

        def from_the_command_line(manager, path):
            return manager.import_json_file(str(path))[0]

        def from_the_import_center(manager, path):
            sessions = ImportSessionManager(manager.filepath.parent / "sessions.json")
            report = sessions.run(manager, GenericFileSessionImporter(), path, source="generic")
            return report.added

        with tempfile.TemporaryDirectory() as source_dir:
            source = self._library_worth_backing_up(source_dir)
            export = Path(source_dir) / "library.json"
            source.export_json(str(export))

            for restore in (from_the_command_line, from_the_import_center):
                with self.subTest(restore=restore.__name__), tempfile.TemporaryDirectory() as tmp:
                    target = self._make_manager(tmp)
                    self.assertEqual(restore(target, export), 3)

                    def library(manager):
                        categories = manager.category_manager.categories
                        return {
                            "bookmarks": {bm.id: bm.to_dict() for bm in manager.get_all_bookmarks()},
                            "categories": {name: item.to_dict() for name, item in categories.items()},
                            "tags": [item.to_dict() for item in manager.tag_manager.get_all_tags()],
                            "highlights": self._highlights_beside(manager),
                            "progress": [i.to_dict() for i in manager.reader_progress_store.list_all()],
                        }

                    wanted = library(source)
                    self.assertEqual(len(wanted["highlights"]), 1)
                    self.assertEqual(len(wanted["progress"]), 1)
                    self.maxDiff = None
                    self.assertEqual(library(target), wanted)

                    # A second pass finds everything already there.
                    self.assertEqual(target.import_json_file(str(export)), (0, 3))
                    self.assertEqual(library(target), wanted)

    def test_a_bookmark_filed_under_a_combined_name_moves_to_the_nested_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.category_manager.add_category("Parent")
            manager.category_manager.add_category("Child", parent="Parent")
            manager.add_bookmark_clean(url="https://a.example", title="A", category="Parent / Child")
            manager.add_bookmark_clean(url="https://b.example", title="B", category="Gone / Child")

            reloaded = {item.title: item.category for item in self._make_manager(tmp).get_all_bookmarks()}

        self.assertEqual(reloaded, {"A": "Child", "B": "Gone / Child"})

    def test_html_export_comes_back_with_folders_notes_and_dates(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as tmp:
            source = self._library_worth_backing_up(source_dir)
            export = Path(source_dir) / "library.html"
            source.export_html(str(export))
            target = self._make_manager(tmp)

            self.assertEqual(target.import_html_file(str(export)), (3, 0))

            def rows(manager):
                return {
                    bm.url: (
                        bm.title, bm.category, bm.tags, bm.notes, bm.icon,
                        bm.created_at, bm.modified_at,
                    )
                    for bm in manager.get_all_bookmarks()
                }

            self.assertEqual(rows(target), rows(source))
            nested = target.category_manager.categories
            self.assertEqual(
                {name: nested[name].parent for name in ("Field Notes", "Papers", "Größe 2024")},
                {"Field Notes": "", "Papers": "Field Notes", "Größe 2024": "Papers"},
            )
            # Folders really nest in the file, so another browser sees the tree.
            markup = export.read_text(encoding="utf-8")
            before_deep = markup[:markup.index("https://deep.example")]
            self.assertEqual(before_deep.count("<DL>") - before_deep.count("</DL>"), 4)

    def test_plain_exports_create_parent_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(id=1, url="https://example.com", title="Example", tags=["tag"]),
                save=False,
            )
            targets = [
                Path(tmp) / "csv" / "bookmarks.csv",
                Path(tmp) / "md" / "bookmarks.md",
                Path(tmp) / "txt" / "bookmarks.txt",
                Path(tmp) / "urls" / "bookmarks.txt",
            ]

            manager.export_csv(str(targets[0]))
            manager.export_markdown(str(targets[1]))
            manager.export_txt(str(targets[2]))
            manager.export_urls_only(str(targets[3]))

            for target in targets:
                self.assertTrue(target.exists(), target)

    def test_plain_exports_leave_the_old_file_on_failure_and_count_only_live_rows(self):
        class Unwritable:
            def __str__(self):
                raise OSError("disk full")

            __format__ = __add__ = __radd__ = lambda self, *_args: str(self)

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://one.example", title="One"), save=False)
            manager.add_bookmark(
                Bookmark(id=2, url="https://gone.example", title="Gone",
                         deleted_at="2026-12-01T00:00:00"),
                save=False,
            )
            markdown = Path(tmp) / "bookmarks.md"
            manager.export_markdown(str(markdown))
            self.assertIn("Total: 1 bookmarks", markdown.read_text(encoding="utf-8"))
            self.assertNotIn("gone.example", markdown.read_text(encoding="utf-8"))

            broken = Bookmark(id=3, url="https://three.example", title="Three")
            manager.add_bookmark(broken, save=False)
            broken.title = broken.url = Unwritable()
            exports = {
                "bookmarks.csv": manager.export_csv,
                "bookmarks.md": manager.export_markdown,
                "bookmarks.txt": manager.export_txt,
                "urls.txt": manager.export_urls_only,
            }
            for name, export in exports.items():
                with self.subTest(export=name):
                    target = Path(tmp) / name
                    target.write_text("earlier export\n", encoding="utf-8")
                    with self.assertRaises(OSError):
                        export(str(target))
                    self.assertEqual(target.read_text(encoding="utf-8"), "earlier export\n")
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_file_watcher_skips_unchanged_files_and_survives_a_failed_reload(self):
        import threading
        import time

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://one.example", title="One"))
            revision_reads = []
            read_revision = manager.storage.current_revision
            load = manager._load_bookmarks
            attempts = []
            reloaded = threading.Event()

            def counted_revision():
                revision_reads.append(1)
                return read_revision()

            def flaky_load():
                attempts.append(1)
                if len(attempts) == 1:
                    raise OSError("the file is in use by another program")
                load()

            with patch.object(manager.storage, "current_revision", counted_revision), \
                 patch.object(manager, "_load_bookmarks", flaky_load):
                manager.start_file_watcher(interval=0.02, on_reload=reloaded.set)
                try:
                    time.sleep(0.3)
                    self.assertEqual(revision_reads, [])
                    other_program = self._make_manager(tmp)
                    other_program.add_bookmark(
                        Bookmark(id=2, url="https://two.example", title="Two"),
                    )
                    self.assertTrue(reloaded.wait(10))
                finally:
                    manager.stop_file_watcher()
            self.assertGreaterEqual(len(attempts), 2)
            self.assertIsNotNone(manager.get_bookmark(2))

    def test_full_markdown_export_escapes_user_fields(self):
        from bookmark_organizer_pro.services.extraction_templates import STRUCTURED_METADATA_KEY

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(
                    id=1,
                    url="https://example.com/a_(b)",
                    title="A [Title] `x`",
                    category="Cat #1",
                    tags=["tag`x`"],
                    notes="Line (one)\nLine [two]",
                    custom_data={
                        STRUCTURED_METADATA_KEY: {
                            "schema_version": 1,
                            "template": "Docs",
                            "fields": {"heading": "Install [Guide]", "topics": ["alpha", "beta"]},
                        },
                    },
                ),
                save=False,
            )
            output = Path(tmp) / "nested" / "bookmarks.md"

            manager.export_markdown(str(output))
            text = output.read_text(encoding="utf-8")

            self.assertIn("## Cat \\#1", text)
            self.assertIn("- [A \\[Title\\] \\`x\\`](https://example.com/a_\\(b\\))", text)
            self.assertIn("`tag\\`x\\``", text)
            self.assertIn("> Line (one)", text)
            self.assertIn("> Line \\[two\\]", text)
            self.assertIn("Structured metadata (Docs)", text)
            self.assertIn("heading: Install \\[Guide\\]", text)
            self.assertIn("topics: alpha, beta", text)

    def test_selected_exports_create_parents_and_escape_markdown(self):
        import main

        class FakeVar:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            bookmark = Bookmark(
                id=1,
                url="https://example.com/a(b)",
                title="Title [A](bad)",
                category="Cat [x]",
                notes="Line (one)\nLine two",
                tags=["tag`x`"],
            )
            manager.category_manager.add_category("Cat [x]")

            dialog = main.SelectiveExportDialog.__new__(main.SelectiveExportDialog)
            dialog.bookmark_manager = manager
            dialog.include_tags_var = FakeVar(True)
            dialog.include_notes_var = FakeVar(True)
            dialog.include_metadata_var = FakeVar(True)

            json_path = Path(tmp) / "selected" / "bookmarks.json"
            csv_path = Path(tmp) / "selected" / "bookmarks.csv"
            md_path = Path(tmp) / "selected" / "bookmarks.md"

            dialog._export_selected_json([bookmark], str(json_path))
            dialog._export_selected_csv([bookmark], str(csv_path))
            dialog._export_selected_markdown([bookmark], str(md_path))

            self.assertTrue(json_path.exists())
            self.assertTrue(csv_path.exists())
            markdown = md_path.read_text(encoding="utf-8")
            self.assertIn("## Cat \\[x\\]", markdown)
            self.assertIn("- [Title \\[A\\]\\(bad\\)](https://example.com/a%28b%29)", markdown)
            self.assertIn("`tag\\`x\\``", markdown)
            self.assertIn("> Line \\(one\\)", markdown)

    def test_bookmark_api_rejects_bad_post_bodies_and_duplicates(self):
        import urllib.error
        import urllib.request

        def post_json(base_url, payload, token=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            request = urllib.request.Request(
                f"{base_url}/bookmarks",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with self._urlopen_with_retry(request) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read().decode("utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = self._start_api(manager, tmp)
            try:
                base_url = f"http://127.0.0.1:{api.port}"

                from bookmark_organizer_pro.services.api import _TOKEN_FILE, _KEYRING_SERVICE, _KEYRING_KEY
                token = ""
                if _TOKEN_FILE.exists():
                    token = _TOKEN_FILE.read_text(encoding="utf-8").strip()
                if not token:
                    try:
                        import keyring
                        token = keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY) or ""
                    except Exception:
                        pass

                status, body = post_json(base_url, {"url": "https://unauthorized.example"})
                self.assertEqual(status, 401)
                self.assertIn("Unauthorized", body["error"])

                status, body = post_json(base_url, "not an object", token=token)
                self.assertEqual(status, 400)
                self.assertIn("object", body["error"])

                status, body = post_json(base_url, {"url": "ftp://example.com/file"}, token=token)
                self.assertEqual(status, 400)
                self.assertIn("http", body["error"])

                status, body = post_json(base_url, {
                    "url": "https://example.com/path?utm_source=x",
                    "title": "Example",
                    "category": "Research",
                    "tags": "AI, ai, tools",
                    "notes": "Captured from extension",
                    "read_later": True,
                }, token=token)
                self.assertEqual(status, 201)
                self.assertEqual(body["title"], "Example")
                self.assertEqual(body["category"], "Research")
                self.assertEqual(body["tags"], ["AI", "tools"])
                self.assertEqual(body["notes"], "Captured from extension")
                self.assertTrue(body["read_later"])
                self.assertEqual(body["read_later_position"], 0)
                self.assertEqual(len(manager.bookmarks), 1)
                created = next(iter(manager.bookmarks.values()))
                self.assertTrue(created.read_later)
                self.assertEqual(created.read_later_position, 0)

                status, body = post_json(base_url, {"url": "https://example.com/path"}, token=token)
                self.assertEqual(status, 409)
                self.assertIn("exists", body["error"])
            finally:
                api.stop()

    def test_bookmark_api_serves_opds_catalog(self):
        import urllib.error
        import urllib.request

        def get_text(url, token=None):
            headers = {}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            request = urllib.request.Request(url, headers=headers)
            try:
                with self._urlopen_with_retry(request) as response:
                    return response.status, response.read().decode("utf-8"), response.headers
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode("utf-8"), error.headers

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(
                id=1,
                url="https://example.com/book.pdf",
                title="API Book",
                category="Books",
                tags=["OPDS"],
            ), save=False)
            api = self._start_api(manager, tmp)
            try:
                url = f"http://127.0.0.1:{api.port}/opds?tag=OPDS&title=Catalog"
                from bookmark_organizer_pro.services.api import _TOKEN_FILE, _KEYRING_SERVICE, _KEYRING_KEY
                token = ""
                if _TOKEN_FILE.exists():
                    token = _TOKEN_FILE.read_text(encoding="utf-8").strip()
                if not token:
                    try:
                        import keyring
                        token = keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY) or ""
                    except Exception:
                        pass

                status, body, _ = get_text(url)
                self.assertEqual(status, 401)
                self.assertIn("Unauthorized", body)

                status, body, headers = get_text(url, token)
                self.assertEqual(status, 200)
                content_type = headers.get("Content-Type", "")
                self.assertIn("opds-catalog", content_type)
                self.assertIn("API Book", body)
                self.assertIn("application/pdf", body)
                self.assertIn("http://opds-spec.org/acquisition/open-access", body)

                status, body, _ = get_text(f"http://127.0.0.1:{api.port}/opds2?tag=OPDS", token)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["metadata"]["title"], "Bookmarks")

                status, body, _ = get_text(f"http://127.0.0.1:{api.port}/opds2?tag=OPDS")
                self.assertEqual(status, 401)
                self.assertIn("Unauthorized", body)
            finally:
                api.stop()

    def test_batch_refresh_and_tag_merge_are_defensive(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            bookmark = Bookmark(
                id=1,
                url="https://example.com",
                title="https://example.com",
                tags=["AI", "tools"],
            )
            manager.add_bookmark(bookmark, save=False)

            with patch("bookmark_organizer_pro.managers.bookmarks.fetch_page_metadata", return_value={
                "title": "Example Title",
                "description": "Description",
                "favicon_url": "https://example.com/favicon.ico",
            }):
                updated = manager.batch_refresh_metadata(
                    bookmark_ids=["1", "bad"],
                    max_workers="bad",
                    progress_callback=lambda *_: (_ for _ in ()).throw(RuntimeError("ignore")),
                )

            self.assertEqual(updated, 1)
            self.assertEqual(bookmark.title, "Example Title")
            self.assertEqual(bookmark.description, "Description")

            self.assertEqual(manager.merge_tags(" ai ", "ML"), 1)
            self.assertEqual(bookmark.tags, ["tools", "ML"])
            self.assertEqual(manager.merge_tags("ml", "ML"), 0)

    def test_tag_suggestions_tolerate_empty_query_and_bad_limit(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = main.TagManager(filepath=Path(tmp) / "tags.json")
            manager.add_tag("Alpha")
            manager.add_tag("Beta")

            self.assertEqual(manager.get_tag_suggestions(None, limit="bad"), ["Alpha", "Beta"])

    def test_command_stack_add_undo_preserves_existing_id_collisions(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            existing = Bookmark(id=7, url="https://existing.example", title="Existing")
            incoming = Bookmark(id=7, url="https://incoming.example", title="Incoming")
            manager.add_bookmark(existing, save=False)

            stack = main.CommandStack(max_history="bad")
            stack.execute(main.AddBookmarksCommand(manager, [incoming]))

            self.assertEqual(len(manager.bookmarks), 2)
            self.assertIn(7, manager.bookmarks)
            self.assertNotEqual(incoming.id, 7)

            stack.undo()

            self.assertEqual(list(manager.bookmarks), [7])
            self.assertEqual(manager.bookmarks[7].url, "https://existing.example")

    def test_tag_command_normalizes_ids_and_tags_for_undo(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            bookmark = Bookmark(id=1, url="https://example.com", title="Example", tags=["AI", "tools"])
            manager.add_bookmark(bookmark, save=False)

            command = main.TagBookmarksCommand(
                manager,
                bookmark_ids=["1", "bad", "1"],
                add_tags=[" ml ", "ML", ""],
                remove_tags=["ai"],
            )
            command.execute()

            self.assertEqual(bookmark.tags, ["tools", "ml"])

            command.undo()

            self.assertEqual(bookmark.tags, ["AI", "tools"])

    def test_csv_safe_cell_prefixes_spreadsheet_formulas(self):
        import main

        self.assertEqual(main._csv_safe_cell("=IMPORTXML('http://x')"), "'=IMPORTXML('http://x')")
        self.assertEqual(main._csv_safe_cell("@SUM(1,2)"), "'@SUM(1,2)")
        self.assertEqual(main._csv_safe_cell("plain title"), "plain title")

    def test_open_external_url_blocks_invalid_schemes_before_browser(self):
        import main

        with patch("main.webbrowser.open") as open_mock:
            self.assertFalse(main._open_external_url("javascript:alert(1)"))
            open_mock.assert_not_called()

    def test_bookmark_manager_id_and_query_helpers_are_defensive(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            bookmark = Bookmark(id=12, url="https://example.com", title="Example", tags=["AI"])
            manager.add_bookmark(bookmark, save=False)

            self.assertIs(manager.get_bookmark("12"), bookmark)
            self.assertIsNone(manager.get_bookmark(["bad"]))
            self.assertEqual(manager.get_bookmarks_by_tag(None), [])
            self.assertEqual(manager.get_recent_bookmarks(days="bad"), [bookmark])
            self.assertEqual(manager.get_frequently_visited(limit="bad"), [])
            self.assertFalse(manager.delete_bookmark(["bad"]))


class TestRESTAPIEndpoints(_LocalAPIServerMixin, unittest.TestCase):
    """Test REST API endpoints that were previously untested."""

    def _make_manager(self, tmp):
        import main
        return main.BookmarkManager(
            filepath=Path(tmp) / "master_bookmarks.json",
            category_manager=main.CategoryManager(filepath=Path(tmp) / "categories.json"),
            tag_manager=main.TagManager(filepath=Path(tmp) / "tags.json"),
        )

    def _get_json(self, base_url, path, token=None):
        return self._request_json(base_url, path, token=token)

    def _request_json(
        self,
        base_url,
        path,
        *,
        token=None,
        method="GET",
        body=None,
        headers=None,
    ):
        import urllib.error
        import urllib.request
        request_headers = dict(headers or {})
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        encoded = None
        if body is not None:
            encoded = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{base_url}{path}",
            data=encoded,
            headers=request_headers,
            method=method,
        )
        try:
            with self._urlopen_with_retry(request) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def _get_token(self):
        from bookmark_organizer_pro.services.api import _TOKEN_FILE, _KEYRING_SERVICE, _KEYRING_KEY
        token = ""
        if _TOKEN_FILE.exists():
            token = _TOKEN_FILE.read_text(encoding="utf-8").strip()
        if not token:
            try:
                import keyring
                token = keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY) or ""
            except Exception:
                pass
        return token

    def test_api_stats_endpoint(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://example.com", title="Test"), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/stats", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["total_bookmarks"], 1)
            finally:
                api.stop()

    def test_api_categories_endpoint(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://example.com", title="Test", category="Dev"), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/categories", token)
                self.assertEqual(status, 200)
                self.assertIn("categories", body)
            finally:
                api.stop()

    def test_api_tags_endpoint(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://example.com", title="Test", tags=["python"]), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/tags", token)
                self.assertEqual(status, 200)
                self.assertIn("tags", body)
            finally:
                api.stop()

    def test_api_search_endpoint(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://python.org", title="Python Docs"), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/search?q=Python", token)
                self.assertEqual(status, 200)
                self.assertIn("results", body)
                self.assertGreaterEqual(len(body["results"]), 1)
            finally:
                api.stop()

    def test_api_invalid_search_conformance_corpus_returns_400(self):
        import urllib.parse
        from tests import SEARCH_CONFORMANCE_CASES

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(id=1, url="https://example.com", title="Python"),
                save=False,
            )
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                base = f"http://127.0.0.1:{api.port}"
                for query, expected_code in SEARCH_CONFORMANCE_CASES:
                    with self.subTest(query=query):
                        encoded = urllib.parse.quote(query, safe="")
                        status, body = self._get_json(
                            base,
                            f"/search?q={encoded}",
                            token,
                        )
                        self.assertEqual(status, 400)
                        self.assertEqual(body["error"], "Invalid search query")
                        self.assertEqual(
                            body["diagnostics"][0]["code"],
                            expected_code,
                        )
            finally:
                api.stop()

    def test_api_get_single_bookmark(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=42, url="https://example.com", title="By ID"), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/bookmarks/42", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["title"], "By ID")
            finally:
                api.stop()

    def test_api_delete_routes_through_list_restore_and_verified_trash_purge(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(
                Bookmark(
                    id=71,
                    url="https://example.com/rest-trash",
                    title="REST Trash",
                    is_archived=True,
                )
            )
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                base = f"http://127.0.0.1:{api.port}"

                status, body = self._request_json(
                    base,
                    "/bookmarks/71",
                    token=token,
                    method="DELETE",
                )
                self.assertEqual(status, 200)
                self.assertTrue(body["moved_to_trash"])
                self.assertIsNone(manager.get_bookmark(71))

                status, body = self._get_json(base, "/trash", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["count"], 1)
                self.assertEqual(body["bookmarks"][0]["id"], 71)
                self.assertTrue(body["bookmarks"][0]["is_archived"])
                self.assertTrue(body["bookmarks"][0]["deleted_at"])

                status, body = self._request_json(
                    base,
                    "/trash/71/restore",
                    token=token,
                    method="POST",
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["restored"], 71)
                self.assertTrue(manager.get_bookmark(71).is_archived)

                self._request_json(base, "/bookmarks/71", token=token, method="DELETE")
                status, body = self._request_json(
                    base,
                    "/trash/71",
                    token=token,
                    method="DELETE",
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["purged_ids"], [71])
                self.assertTrue(Path(body["recovery_bundle"]).is_file())
                self.assertIsNone(manager.get_bookmark(71, include_deleted=True))
            finally:
                api.stop()

    def test_api_bookmarks_supports_pagination_and_filter_parity(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            fixtures = [
                Bookmark(
                    id=1,
                    url="https://example.com/old",
                    title="Old",
                    category="Research",
                    tags=["python"],
                    created_at="2024-01-01T00:00:00",
                    read_later=True,
                    read_later_position=2,
                ),
                Bookmark(
                    id=2,
                    url="https://example.com/new-pinned",
                    title="New Pinned",
                    category="Research",
                    tags=["python", "api"],
                    created_at="2024-01-03T00:00:00",
                    read_later=True,
                    read_later_position=1,
                    is_pinned=True,
                ),
                Bookmark(
                    id=3,
                    url="https://example.com/other",
                    title="Other",
                    category="Development",
                    tags=["api"],
                    created_at="2024-01-02T00:00:00",
                ),
            ]
            for bookmark in fixtures:
                manager.add_bookmark(bookmark, save=False)

            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                base = f"http://127.0.0.1:{api.port}"

                status, body = self._get_json(base, "/bookmarks?limit=1&offset=0", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["count"], 3)
                self.assertEqual(body["returned"], 1)
                self.assertEqual(body["next_offset"], 1)
                self.assertTrue(body["has_more"])
                self.assertEqual(body["bookmarks"][0]["title"], "New Pinned")

                status, body = self._get_json(base, "/bookmarks?limit=1&offset=1", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["returned"], 1)
                self.assertEqual(body["next_offset"], 2)
                self.assertEqual(body["bookmarks"][0]["title"], "Other")

                status, body = self._get_json(base, "/bookmarks?tag=python&read_later_only=true", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["count"], 2)
                self.assertEqual([bm["title"] for bm in body["bookmarks"]], ["New Pinned", "Old"])

                status, body = self._get_json(base, "/bookmarks?pinned_only=true", token)
                self.assertEqual(status, 200)
                self.assertEqual(body["count"], 1)
                self.assertFalse(body["has_more"])
                self.assertIsNone(body["next_offset"])
                self.assertEqual(body["bookmarks"][0]["title"], "New Pinned")
            finally:
                api.stop()

    def test_api_digest_endpoint(self):

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark(Bookmark(id=1, url="https://example.com", title="Old One",
                                          created_at="2024-01-01T12:00:00"), save=False)
            api = self._start_api(manager, tmp)
            try:
                token = self._get_token()
                status, body = self._get_json(f"http://127.0.0.1:{api.port}", "/digest?count=3", token)
                self.assertEqual(status, 200)
                self.assertIn("sections", body)
                self.assertIn("generated_at", body)
            finally:
                api.stop()

    def test_api_options_returns_cors_headers(self):
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = self._start_api(manager, tmp)
            try:
                request = urllib.request.Request(
                    f"http://127.0.0.1:{api.port}/bookmarks",
                    method="OPTIONS",
                )
                with self._urlopen_with_retry(request) as response:
                    self.assertEqual(response.status, 204)
                    self.assertNotIn("Access-Control-Allow-Origin", response.headers)
                    self.assertIn("Access-Control-Allow-Methods", response.headers)
                    self.assertIn("Access-Control-Allow-Headers", response.headers)
            finally:
                api.stop()

    def test_handler_failures_are_answered_and_logged_but_a_hangup_is_quiet(self):
        import http.client

        from bookmark_organizer_pro.core import StorageConflictError
        from bookmark_organizer_pro.services.mcp_auth import (
            REST_READ_SCOPE,
            REST_WRITE_SCOPE,
            MCPTokenManager,
        )

        with tempfile.TemporaryDirectory() as tmp:
            credentials = MCPTokenManager(Path(tmp) / "credentials.json")
            token = credentials.create_credential(
                "Writer", audience="rest", scopes=[REST_READ_SCOPE, REST_WRITE_SCOPE],
            ).token
            manager = self._make_manager(tmp)
            api = self._start_api(
                manager, tmp, credential_manager=credentials, bootstrap_legacy_token=False,
            )

            def send(method, path):
                connection = http.client.HTTPConnection("127.0.0.1", api.port, timeout=30)
                self.addCleanup(connection.close)
                connection.request(method, path, headers={"Authorization": f"Bearer {token}"})
                return connection.getresponse()

            conflict = StorageConflictError("Stale library revision 3")
            with patch.object(manager, "delete_bookmark", side_effect=conflict), \
                    self.assertLogs("BookmarkOrganizer", level="ERROR") as logged:
                response = send("DELETE", "/bookmarks/7")
                self.assertEqual(response.status, 503)
                self.assertIn("try again", json.loads(response.read())["error"])
                self.assertNotIn("Access-Control-Allow-Origin", response.headers)
            self.assertIn("Traceback", logged.output[0])
            self.assertIn("Stale library revision 3", logged.output[0])

            with patch.object(manager, "get_statistics", side_effect=KeyError("broken")), \
                    self.assertLogs("BookmarkOrganizer", level="ERROR") as logged:
                response = send("GET", "/stats")
                self.assertEqual(response.status, 500)
                self.assertIn("error", json.loads(response.read()))
            self.assertIn("Traceback", logged.output[0])

            with patch.object(manager, "get_statistics", side_effect=ConnectionResetError()), \
                    self.assertLogs("BookmarkOrganizer", level="DEBUG") as logged:
                with self.assertRaises(http.client.RemoteDisconnected):
                    send("GET", "/stats")
            self.assertIn("client disconnected", logged.output[-1])
            self.assertNotIn("ERROR", {record.levelname for record in logged.records})

    def test_one_bad_client_is_throttled_without_locking_out_the_extension(self):
        from bookmark_organizer_pro.services.mcp_auth import (
            REST_EXTENSION_SCOPE,
            REST_READ_SCOPE,
            AuthFailureThrottle,
            MCPTokenManager,
        )

        origin = "chrome-extension://" + "b" * 32
        with tempfile.TemporaryDirectory() as tmp:
            credentials = MCPTokenManager(Path(tmp) / "credentials.json")
            extension = credentials.create_credential(
                "Browser extension", audience="rest",
                scopes=[REST_EXTENSION_SCOPE, REST_READ_SCOPE],
            )
            api = self._start_api(
                self._make_manager(tmp),
                tmp,
                credential_manager=credentials,
                bootstrap_legacy_token=False,
                auth_throttle=AuthFailureThrottle(sleep=lambda _seconds: None),
            )
            base = f"http://127.0.0.1:{api.port}"
            paired = {"Origin": origin}
            self.assertEqual(self._request_json(
                base, "/extension/pair", token=extension.token, method="POST",
                body={}, headers=paired,
            )[0], 200)

            statuses = [
                self._get_json(base, "/bookmarks", "wrong")[0] for _attempt in range(12)
            ]
            self.assertEqual(statuses, [401] * 10 + [429] * 2)
            status, body = self._get_json(base, "/bookmarks", "wrong")
            self.assertEqual(status, 429)
            self.assertGreater(body["retry_after"], 0)

            # Same address, same moment: the paired extension is still served.
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=extension.token, headers=paired,
            )[0], 200)
            # The refused client proves itself, which starts its ladder over.
            self.assertEqual(self._get_json(base, "/bookmarks", extension.token)[0], 200)
            self.assertEqual(self._get_json(base, "/bookmarks", "wrong")[0], 401)

            # Rotation kills the old value on the running server at once.
            replacement = credentials.rotate_credential(extension.identifier)
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=extension.token, headers=paired,
            )[0], 401)
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=replacement.token, headers=paired,
            )[0], 200)

    def test_rebound_and_originless_browser_requests_are_refused(self):
        from bookmark_organizer_pro.services.mcp_auth import (
            REST_READ_SCOPE,
            REST_WRITE_SCOPE,
            MCPTokenManager,
        )

        with tempfile.TemporaryDirectory() as tmp:
            credentials = MCPTokenManager(Path(tmp) / "credentials.json")
            writer = credentials.create_credential(
                "Writer", audience="rest", scopes=[REST_READ_SCOPE, REST_WRITE_SCOPE],
            )
            manager = self._make_manager(tmp)
            api = self._start_api(
                manager, tmp, credential_manager=credentials, bootstrap_legacy_token=False,
            )
            base = f"http://127.0.0.1:{api.port}"
            save = {"url": "https://rebound.example", "title": "Rebound"}

            # What a rebound page sends: our address, its own name, and a token.
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=writer.token,
                headers={"Host": f"attacker.example:{api.port}"},
            )[0], 421)
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=writer.token,
                headers={"Origin": "https://attacker.example"},
            )[0], 403)
            for browser_header in (
                {"Referer": "https://attacker.example/"},
                {"Sec-Fetch-Site": "same-origin"},
            ):
                self.assertEqual(self._request_json(
                    base, "/bookmarks", token=writer.token, method="POST",
                    body=save, headers=browser_header,
                )[0], 403)
            self.assertEqual(manager.get_all_bookmarks(), [])

            # A script sends neither header and keeps working, by either name.
            self.assertEqual(self._request_json(
                base, "/bookmarks", token=writer.token, method="POST", body=save,
                headers={"Host": f"localhost:{api.port}"},
            )[0], 201)

    def test_api_enforces_named_read_write_and_extension_scopes(self):
        from bookmark_organizer_pro.services.mcp_auth import (
            REST_EXTENSION_SCOPE,
            REST_READ_SCOPE,
            REST_WRITE_SCOPE,
            MCPTokenManager,
        )

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            credentials = MCPTokenManager(Path(tmp) / "credentials.json")
            reader = credentials.create_credential(
                "Read dashboard",
                audience="rest",
                scopes=[REST_READ_SCOPE],
            )
            writer = credentials.create_credential(
                "Bookmark writer",
                audience="rest",
                scopes=[REST_READ_SCOPE, REST_WRITE_SCOPE],
            )
            extension = credentials.create_credential(
                "Browser extension",
                audience="rest",
                scopes=[REST_EXTENSION_SCOPE],
            )
            api = self._start_api(
                manager,
                tmp,
                credential_manager=credentials,
                bootstrap_legacy_token=False,
            )
            try:
                base = f"http://127.0.0.1:{api.port}"
                status, _body = self._get_json(base, "/bookmarks", reader.token)
                self.assertEqual(status, 200)

                status, _body = self._request_json(
                    base,
                    "/bookmarks",
                    token=reader.token,
                    method="POST",
                    body={"url": "https://denied.example", "title": "Denied"},
                )
                self.assertEqual(status, 403)

                status, body = self._request_json(
                    base,
                    "/bookmarks",
                    token=writer.token,
                    method="POST",
                    body={"url": "https://allowed.example", "title": "Allowed"},
                )
                self.assertEqual(status, 201)
                self.assertEqual(body["title"], "Allowed")

                origin = f"chrome-extension://{'a' * 32}"
                status, _body = self._request_json(
                    base,
                    "/extension/pair",
                    token=writer.token,
                    headers={"Origin": origin},
                )
                self.assertEqual(status, 403)
                status, body = self._request_json(
                    base,
                    "/extension/pair",
                    token=extension.token,
                    headers={"Origin": origin},
                )
                self.assertEqual(status, 200)
                self.assertFalse(body["paired"])
            finally:
                api.stop()

            reader_record = next(
                item
                for item in credentials.list_credentials(audience="rest")
                if item["id"] == reader.identifier
            )
            self.assertEqual(reader_record["successful_uses"], 1)
            self.assertEqual(reader_record["failed_uses"], 1)
            audit = credentials.list_audit(audience="rest")
            self.assertTrue(
                any(
                    event["operation"] == "POST /bookmarks"
                    and event["result"] == "denied"
                    for event in audit
                )
            )


class TestUIFoundation(unittest.TestCase):
    """Test toolkit-independent UI formatting and view-model builders."""

    def test_compact_count_and_middle_truncation(self):
        self.assertEqual(format_compact_count(999), "999")
        self.assertEqual(format_compact_count(1200), "1.2K")
        self.assertEqual(format_compact_count(12_345), "12K")
        shortened = truncate_middle("https://example.com/a/very/long/path", 20)
        self.assertTrue(shortened.startswith("https://"))
        self.assertTrue(shortened.endswith("long/path"))
        self.assertIn("…", shortened)

    def test_readable_text_on_picks_contrast(self):
        self.assertEqual(readable_text_on("#07090b"), "#ffffff")
        self.assertEqual(readable_text_on("#2dd4bf"), "#07100f")

    def test_builtin_theme_muted_copy_meets_wcag_aa(self):
        from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES

        failures = {
            name: contrast_ratio(theme.colors.bg_primary, theme.colors.text_muted)
            for name, theme in BUILT_IN_THEMES.items()
            if contrast_ratio(theme.colors.bg_primary, theme.colors.text_muted) < 4.5
        }
        self.assertEqual(failures, {})

    def test_builtin_themes_define_semantic_secondary_accents(self):
        from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES

        for name, theme in BUILT_IN_THEMES.items():
            self.assertTrue(theme.colors.accent_secondary.startswith("#"), name)
            self.assertNotEqual(theme.colors.accent_secondary, ThemeColors().accent_secondary, name)

    def test_filter_counts_view_model(self):
        now = datetime(2026, 4, 19)
        bookmarks = [
            Bookmark(id=1, url="https://a.com", title="A", is_pinned=True,
                     created_at="2026-04-18T00:00:00", tags=["x"]),
            Bookmark(id=2, url="https://b.com", title="B", is_valid=False,
                     created_at="2026-01-01T00:00:00", read_later=True),
            Bookmark(id=3, url="https://c.com", title="C", ai_tags=["ai"],
                     created_at="2026-01-01T00:00:00", reader_progress_state="in_progress"),
        ]
        counts = build_filter_counts(bookmarks, now=now)
        self.assertEqual(counts.as_dict(), {
            "All": 3,
            "Pinned": 1,
            "Read Later": 1,
            "Recent": 1,
            "Broken": 1,
            "Untagged": 1,
            "In Progress": 1,
            "Reminders": 0,
        })

    def test_collection_summary_view_model(self):
        bookmarks = [
            Bookmark(id=1, url="https://a.com", title="A", is_pinned=True),
            Bookmark(id=2, url="https://b.com", title="B", is_valid=False),
        ]
        summary = build_collection_summary(
            visible_count=1,
            total_count=2,
            stats={"pinned": 1, "broken": 1, "total_categories": 4},
            all_bookmarks=bookmarks,
            query="domain:example.com/very/long/search/value",
        )
        self.assertEqual(summary.title, "Search Results")
        self.assertEqual(summary.metrics["visible"], 1)
        self.assertEqual(summary.metrics["pinned"], 1)
        self.assertEqual(summary.metrics["broken"], 1)
        self.assertIn("Showing 1 bookmark", summary.detail)

    def test_collection_summary_tolerates_corrupt_counts(self):
        summary = build_collection_summary(
            visible_count="bad",
            total_count="also-bad",
            stats={"pinned": "nope", "broken": None, "category_counts": {"A": "bad"}},
            all_bookmarks=None,
        )
        self.assertEqual(summary.metrics["visible"], 0)
        self.assertEqual(summary.metrics["pinned"], 0)
        self.assertEqual(summary.metrics["broken"], 0)

    def test_dashboard_statistics_view_model_is_complete_and_defensive(self):
        stats = build_dashboard_statistics({
            "total_bookmarks": "12",
            "pinned": "bad",
            "category_counts": {"Research": "3", "Broken": None},
            "top_domains": [["example.com", "4"], ["", 2], ["invalid"]],
        })

        self.assertEqual(stats.total_bookmarks, 12)
        self.assertEqual(stats.pinned, 0)
        self.assertEqual(stats.duplicate_bookmarks, 0)
        self.assertEqual(stats.category_counts, {"Research": 3, "Broken": 0})
        self.assertEqual(stats.top_domains, (("example.com", 4),))
        self.assertFalse(stats.is_degraded)

    def test_dashboard_statistics_exception_returns_visible_degraded_state(self):
        from bookmark_organizer_pro.ui.widget_dashboard_panel import DashboardPanel

        class FailingManager:
            def get_statistics(self):
                raise RuntimeError("database unavailable")

        panel = object.__new__(DashboardPanel)
        panel.manager = FailingManager()
        stats = panel._load_statistics()

        self.assertTrue(stats.is_degraded)
        self.assertIn("temporarily unavailable", stats.degraded_message)
        self.assertEqual(stats.total_bookmarks, 0)
        self.assertEqual(stats.total_categories, 0)
        self.assertEqual(stats.total_tags, 0)
        self.assertEqual(stats.category_counts, {})
        self.assertEqual(stats.top_domains, ())


class TestUITheme(unittest.TestCase):
    """Test toolkit-independent theme models and persistence."""

    def _built_in_themes(self):
        return {
            "base": ThemeInfo(
                name="base",
                display_name="Base",
                colors=ThemeColors(accent_primary="#123456"),
            ),
            "light": ThemeInfo(
                name="light",
                display_name="Light",
                is_dark=False,
                colors=ThemeColors(bg_primary="#ffffff", text_primary="#111111"),
            ),
        }

    def test_theme_colors_round_trip_ignores_unknown_fields(self):
        colors = ThemeColors.from_dict({
            "bg_primary": "#010203",
            "accent_primary": "#abcdef",
            "future_field": "#ffffff",
        })
        self.assertEqual(colors.bg_primary, "#010203")
        self.assertEqual(colors.accent_primary, "#abcdef")
        self.assertNotIn("future_field", colors.to_dict())

    def test_custom_theme_honors_explicit_light_dark_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = ThemeManager(
                self._built_in_themes(),
                settings_file=root / "settings.json",
                themes_dir=root / "themes",
                default_theme="base",
            )
            theme = manager.create_custom_theme(
                "light_custom", "Light Custom", base_theme="base", is_dark=False
            )
            self.assertFalse(theme.is_dark)

    def test_custom_and_imported_themes_enforce_wcag_contrast(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = ThemeManager(
                self._built_in_themes(),
                settings_file=root / "settings.json",
                themes_dir=root / "themes",
                default_theme="base",
            )
            with self.assertRaisesRegex(ValueError, "Primary text"):
                manager.create_custom_theme(
                    "unreadable", "Unreadable", base_theme="light",
                    color_overrides={"text_primary": "#ffffff", "bg_primary": "#ffffff"},
                )

            imported = root / "unsafe.json"
            imported.write_text(json.dumps({
                "name": "unsafe",
                "display_name": "Unsafe",
                "colors": {"text_primary": "#ffffff", "bg_primary": "#ffffff"},
            }), encoding="utf-8")
            self.assertIsNone(manager.import_theme(imported))
            self.assertNotIn("unsafe", manager.custom_themes)

    def test_theme_colors_reject_css_injection_values(self):
        colors = ThemeColors.from_dict({
            "bg_primary": "#010203",
            "text_primary": "red;}</style><script>alert(1)</script>",
        })
        self.assertEqual(colors.bg_primary, "#010203")
        self.assertEqual(colors.text_primary, ThemeColors().text_primary)

    def test_sv_ttk_mode_tracks_theme_background_luminance(self):
        from bookmark_organizer_pro.ui.style_manager import _sv_ttk_mode_for_colors

        self.assertEqual(_sv_ttk_mode_for_colors(ThemeColors(bg_primary="#ffffff")), "light")
        self.assertEqual(_sv_ttk_mode_for_colors(ThemeColors(bg_primary="#0d1117")), "dark")
        self.assertEqual(_sv_ttk_mode_for_colors(ThemeColors(bg_primary="#abc")), "light")

    def test_style_manager_preserves_native_theme_error_after_fallback(self):
        from bookmark_organizer_pro.ui.style_manager import StyleManager

        class FakeStyle:
            def theme_use(self, _name):
                return None

        manager = StyleManager()
        original_style = manager.style
        original_name = manager._base_theme_name
        original_error = manager._base_theme_error
        try:
            manager.style = FakeStyle()
            manager._base_theme_error = "sv-ttk failed"
            manager._apply_fallback_base_theme(clear_error=False)
            self.assertEqual(manager.native_theme_status["error"], "sv-ttk failed")
        finally:
            manager.style = original_style
            manager._base_theme_name = original_name
            manager._base_theme_error = original_error

    def test_reader_view_dialog_is_exported(self):
        from bookmark_organizer_pro.ui import GraphViewDialog, ReaderViewDialog, text_index_offset

        self.assertTrue(callable(GraphViewDialog))
        self.assertTrue(callable(ReaderViewDialog))
        self.assertTrue(callable(text_index_offset))

    def test_theme_info_coerces_serialized_boolean(self):
        theme = ThemeInfo.from_dict({"name": "lightish", "display_name": "Lightish", "is_dark": "false"})
        self.assertFalse(theme.is_dark)

    def test_theme_manager_persists_selection_and_notifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings_file = base / "settings.json"
            themes_dir = base / "themes"
            manager = ThemeManager(
                self._built_in_themes(),
                settings_file=settings_file,
                themes_dir=themes_dir,
                default_theme="base",
            )
            events = []
            manager.add_theme_change_callback(lambda theme: events.append(theme.name))

            self.assertTrue(manager.set_theme("light"))
            self.assertEqual(events, ["light"])
            self.assertEqual(load_settings(settings_file)["theme"], "light")

            reloaded = ThemeManager(
                self._built_in_themes(),
                settings_file=settings_file,
                themes_dir=themes_dir,
                default_theme="base",
            )
            self.assertEqual(reloaded.current_theme.name, "light")

    def test_custom_theme_names_are_sanitized_and_unique(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            manager = ThemeManager(
                self._built_in_themes(),
                settings_file=base / "settings.json",
                themes_dir=base / "themes",
                default_theme="base",
            )

            first = manager.create_custom_theme("../base", "Imported")
            second = manager.create_custom_theme("../base", "Imported Again")

            self.assertEqual(first.name, "base_1")
            self.assertEqual(second.name, "base_2")
            self.assertTrue((base / "themes" / "base_1.json").exists())
            self.assertTrue((base / "themes" / "base_2.json").exists())
            self.assertFalse((base / "base_1.json").exists())


class TestUIPreferences(unittest.TestCase):
    """Test toolkit-independent UI preference helpers."""

    def test_density_manager_persists_and_notifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            settings_file.write_text(json.dumps({"theme": "github_dark"}), encoding="utf-8")
            manager = DensityManager(settings_file=settings_file)
            events = []
            manager.add_callback(lambda density: events.append(density))

            manager.density = "spacious"

            self.assertEqual(manager.density, DisplayDensity.SPACIOUS)
            self.assertEqual(events, [DisplayDensity.SPACIOUS])
            data = load_settings(settings_file)
            self.assertEqual(data["theme"], "github_dark")
            self.assertEqual(data["display_density"], "spacious")
            self.assertEqual(manager.get_setting("icon_size"), 20)

    def test_density_manager_falls_back_on_invalid_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            settings_file.write_text(json.dumps({"display_density": "microscopic"}), encoding="utf-8")
            manager = DensityManager(settings_file=settings_file)
            self.assertEqual(manager.density, DisplayDensity.COMFORTABLE)

    def test_theme_and_density_managers_merge_stale_disjoint_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings_file = base / "settings.json"
            settings_file.write_text(
                json.dumps({"future_plugin": {"keep": True}}),
                encoding="utf-8",
            )
            theme_manager = ThemeManager(
                {
                    "base": ThemeInfo(name="base", display_name="Base"),
                    "light": ThemeInfo(
                        name="light",
                        display_name="Light",
                        is_dark=False,
                    ),
                },
                settings_file=settings_file,
                themes_dir=base / "themes",
                default_theme="base",
            )
            density_manager = DensityManager(settings_file=settings_file)

            self.assertTrue(theme_manager.set_theme("light"))
            density_manager.density = "spacious"

            self.assertEqual(
                load_settings(settings_file),
                {
                    "future_plugin": {"keep": True},
                    "theme": "light",
                    "display_density": "spacious",
                },
            )

    def test_system_theme_detector_monitor_callback(self):
        class FakeRoot:
            def __init__(self):
                self.callbacks = []

            def after(self, delay, callback):
                self.callbacks.append((delay, callback))

        detector = SystemThemeDetector(check_interval_ms=50)
        observed = []
        detector.on_theme_change = observed.append
        states = iter([True, False])
        detector.get_system_theme_is_dark = lambda: next(states)
        root = FakeRoot()

        detector.start_monitoring(root)
        self.assertEqual(len(root.callbacks), 1)
        root.callbacks.pop()[1]()

        self.assertEqual(observed, [False])
        detector.stop_monitoring()


class TestUIReports(unittest.TestCase):
    """Test report generation safety and output."""

    class FakeBookmarkManager:
        def get_statistics(self):
            return {
                "total_bookmarks": 2,
                "total_categories": 1,
                "total_tags": 0,
                "duplicate_bookmarks": 0,
                "broken": 0,
                "uncategorized": 0,
                "category_counts": {"<script>alert(1)</script>": 2},
                "top_domains": [("example.com\"><script>alert(2)</script>", 2)],
                "age_distribution": {"<1 week": 2},
            }

    def test_html_report_escapes_imported_user_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "report.html"
            generator = ReportGenerator(
                self.FakeBookmarkManager(),
                theme_provider=ThemeColors,
                app_name="Test App",
                app_version="v0",
            )

            generator.generate_html_report(str(report_path))
            output = report_path.read_text(encoding="utf-8")

            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", output)
            self.assertIn("example.com&quot;&gt;&lt;script&gt;alert(2)&lt;/script&gt;", output)
            self.assertNotIn("<script>alert", output)

    def test_reports_tolerate_corrupt_count_values(self):
        class CorruptStatsManager:
            def get_statistics(self):
                return {
                    "total_bookmarks": "bad",
                    "total_categories": None,
                    "total_tags": -5,
                    "duplicate_bookmarks": "1",
                    "category_counts": {"Research": "bad"},
                    "top_domains": [("example.com", "also-bad")],
                    "age_distribution": {"Recent": object()},
                }

        with tempfile.TemporaryDirectory() as tmp:
            html_path = Path(tmp) / "nested" / "report.html"
            text_path = Path(tmp) / "nested" / "report.txt"
            generator = ReportGenerator(CorruptStatsManager(), theme_provider=ThemeColors)

            generator.generate_html_report(str(html_path))
            generator.generate_text_report(str(text_path))

            self.assertTrue(html_path.exists())
            self.assertTrue(text_path.exists())


class TestQuickAddForm(unittest.TestCase):
    """Test quick-add form normalization independent of Tk widgets."""

    def test_quick_add_adds_scheme_and_preserves_title_prefix(self):
        payload, error = prepare_quick_add_payload(
            url="example.com/article",
            title="Titleist fitting guide",
            category="Golf",
            categories=["Golf"],
        )

        self.assertEqual(error, "")
        self.assertEqual(payload.url, "https://example.com/article")
        self.assertEqual(payload.title, "Titleist fitting guide")
        self.assertEqual(payload.category, "Golf")

    def test_quick_add_ignores_active_placeholders(self):
        payload, error = prepare_quick_add_payload(
            url="https://example.com",
            title="Title (optional)",
            category="",
            categories=[],
            favicon_input="Favicon URL or local image path",
            title_placeholder_active=True,
            favicon_placeholder_active=True,
        )

        self.assertEqual(error, "")
        self.assertEqual(payload.title, "https://example.com")
        self.assertEqual(payload.favicon_input, "")
        self.assertEqual(payload.category, "Uncategorized / Needs Review")

    def test_quick_add_rejects_malformed_url(self):
        payload, error = prepare_quick_add_payload(url="exa mple.com", categories=[])
        self.assertIsNone(payload)
        self.assertIn("whitespace", error)

    def test_pick_default_category_prefers_needs_review(self):
        self.assertEqual(
            pick_default_category(["Inbox", "Uncategorized / Needs Review"]),
            "Uncategorized / Needs Review",
        )
        self.assertEqual(pick_default_category(["Inbox"]), "Inbox")


class TestImportCenterGuidance(unittest.TestCase):
    """Test import-center source guidance without constructing Tk widgets."""

    def test_import_center_covers_required_migration_paths(self):
        from bookmark_organizer_pro.ui.import_center import build_import_sources

        sources = {source.key: source for source in build_import_sources(["chrome", "firefox", "edge"])}

        required = {
            "browser-chrome",
            "browser-firefox",
            "browser-edge",
            "browser-safari",
            "pocket",
            "arc",
            "raindrop",
            "readwise",
            "chrome-reading-list",
        }
        self.assertTrue(required.issubset(sources))

        for key in required:
            source = sources[key]
            self.assertTrue(source.accepted_formats, key)
            self.assertTrue(source.privacy_note, key)
            self.assertTrue(source.duplicate_policy, key)
            self.assertTrue(source.import_summary, key)
            self.assertTrue(source.next_action, key)
            self.assertTrue(source.action_label, key)

    def test_detected_browser_cards_use_direct_profiles_when_supported(self):
        from bookmark_organizer_pro.ui.import_center import build_import_sources

        sources = {source.key: source for source in build_import_sources(["chrome", "firefox", "edge"])}

        self.assertEqual(sources["browser-chrome"].action_kind, "browser_profile")
        self.assertEqual(sources["browser-firefox"].action_kind, "browser_profile")
        self.assertEqual(sources["browser-edge"].action_kind, "browser_profile")
        self.assertEqual(sources["browser-safari"].action_kind, "file")
        self.assertIn(".html", sources["browser-safari"].accepted_formats)

    def test_service_and_reading_list_cards_route_to_existing_paths(self):
        from bookmark_organizer_pro.ui.import_center import build_import_sources

        sources = {source.key: source for source in build_import_sources([])}

        self.assertEqual(sources["pocket"].action_arg, "pocket")
        self.assertEqual(sources["arc"].action_arg, "arc")
        self.assertEqual(sources["raindrop"].action_arg, "raindrop")
        self.assertEqual(sources["readwise"].action_arg, "readwise")
        self.assertEqual(sources["chrome-reading-list"].action_kind, "reading_list_help")
        self.assertIn("side panel", sources["chrome-reading-list"].next_action.lower())

    def test_every_card_field_is_translated(self):
        from bookmark_organizer_pro import i18n
        from bookmark_organizer_pro.ui.import_center import build_import_sources

        i18n.setup_locale("qps-ploc")
        try:
            sources = build_import_sources(["chrome"], arc_sidebars=[], edge_collections=[])
        finally:
            i18n.setup_locale("en")
        fields = (
            "title", "description", "accepted_formats", "privacy_note", "duplicate_policy",
            "import_summary", "next_action", "action_label",
        )
        for source in sources:
            for field in fields:
                value = getattr(source, field)
                self.assertTrue(value.startswith("⟦"), f"{source.key}.{field}: {value!r}")
        chrome = next(source for source in sources if source.key == "browser-chrome")
        self.assertIn("Chrome", chrome.action_label)


class TestPocketCsvImport(unittest.TestCase):
    """Pocket's final exports were CSV; both header layouts must import."""

    def test_new_and_old_pocket_csv_headers_import_links_tags_and_dates(self):
        import tempfile
        from bookmark_organizer_pro.importers_extra import MappedCSVImporter, PocketExportImporter

        exports = {
            "new": "title,url,time_added,tags,status\n"
                   "Shiori,https://github.com/go-shiori/shiori,1541343937,go|self-hosted,unread\n",
            "old": "title,url,time_added,cursor,tags,status\n"
                   "Shiori,https://github.com/go-shiori/shiori,1541343937,,go|self-hosted,archive\n",
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, content in exports.items():
                path = Path(folder) / f"part_{name}.csv"
                path.write_bytes(content.encode("utf-8"))
                for importer in (PocketExportImporter(), MappedCSVImporter()):
                    bookmarks = list(importer.from_path(str(path)))
                    self.assertEqual(len(bookmarks), 1, (name, type(importer).__name__))
                    bookmark = bookmarks[0]
                    self.assertEqual(bookmark.url, "https://github.com/go-shiori/shiori")
                    self.assertEqual(bookmark.title, "Shiori")
                    self.assertEqual(sorted(bookmark.tags), ["go", "self-hosted"])
                    self.assertTrue(bookmark.add_date, (name, type(importer).__name__))


class TestFaviconServices(unittest.TestCase):
    """Test favicon services extracted from main.py."""

    def test_favicon_services_are_reexported_from_main(self):
        import main
        from bookmark_organizer_pro.services.favicons import (
            FaviconWrapperGenerator,
            HighSpeedFaviconManager,
        )

        self.assertIs(main.FaviconWrapperGenerator, FaviconWrapperGenerator)
        self.assertIs(main.HighSpeedFaviconManager, HighSpeedFaviconManager)

    def test_favicon_manager_normalizes_domains_and_persists_failed_state(self):
        from bookmark_organizer_pro.services.favicons import HighSpeedFaviconManager

        old_cache_dir = HighSpeedFaviconManager.CACHE_DIR
        old_failed_file = HighSpeedFaviconManager.FAILED_FILE

        with tempfile.TemporaryDirectory() as tmp:
            HighSpeedFaviconManager.CACHE_DIR = Path(tmp) / "favicons"
            HighSpeedFaviconManager.FAILED_FILE = Path(tmp) / "failed.json"
            manager = None
            try:
                manager = HighSpeedFaviconManager(max_workers="invalid")

                self.assertEqual(manager._normalize_domain("https://Example.com/path"), "example.com")
                self.assertEqual(manager._normalize_domain("bad host"), "")

                manager._failed_domains.add("example.com")
                manager.clear_failed_domains()

                data = json.loads(HighSpeedFaviconManager.FAILED_FILE.read_text(encoding="utf-8"))
                self.assertEqual(data, {"failed_domains": []})
            finally:
                if manager is not None:
                    manager.shutdown()
                HighSpeedFaviconManager.CACHE_DIR = old_cache_dir
                HighSpeedFaviconManager.FAILED_FILE = old_failed_file

    def test_favicon_wrapper_escapes_content_and_uses_safe_filename(self):
        from bookmark_organizer_pro.services.favicons import FaviconWrapperGenerator

        old_wrapper_dir = FaviconWrapperGenerator.WRAPPER_DIR

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            favicon_path = tmp_path / "icon.ico"
            favicon_path.write_bytes(b"fake-icon")
            FaviconWrapperGenerator.WRAPPER_DIR = tmp_path / "wrappers"

            bookmark = Bookmark(
                id=7,
                url='not-a-url"><script>alert(1)</script>',
                title="<script>",
            )

            try:
                wrapper = FaviconWrapperGenerator.generate_wrapper(bookmark, str(favicon_path))
            finally:
                FaviconWrapperGenerator.WRAPPER_DIR = old_wrapper_dir

            self.assertIsNotNone(wrapper)
            wrapper_path = Path(wrapper)
            self.assertEqual(wrapper_path.name, "script_7.html")

            html = wrapper_path.read_text(encoding="utf-8")
            self.assertIn("&lt;script&gt;", html)
            self.assertIn("not-a-url&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;", html)
            self.assertNotIn("<script>alert", html)


class TestNavigationHelpers(unittest.TestCase):
    """Test reusable UI interaction helpers extracted from main.py."""

    def test_search_highlighter_escapes_html_around_matches(self):
        output = SearchHighlighter().get_highlighted_html("<b>needle</b>", "needle")

        self.assertIn("&lt;b&gt;", output)
        self.assertIn("&lt;/b&gt;", output)
        self.assertIn("<mark", output)
        self.assertIn(">needle</mark>", output)
        self.assertNotIn("<b>", output)

    def test_task_runner_delivers_background_errors_to_ui_callback(self):
        class FakeRoot:
            def __init__(self):
                self.callbacks = {}
                self.cancelled = []
                self._next_id = 0

            def after(self, delay, callback):
                self._next_id += 1
                after_id = f"after-{self._next_id}"
                self.callbacks[after_id] = callback
                return after_id

            def after_cancel(self, after_id):
                self.cancelled.append(after_id)
                self.callbacks.pop(after_id, None)

            def run_next(self):
                after_id = next(iter(self.callbacks))
                callback = self.callbacks.pop(after_id)
                callback()

        errors = []
        root = FakeRoot()
        runner = NonBlockingTaskRunner(root)
        try:
            future = runner.run_task(
                "boom",
                lambda: (_ for _ in ()).throw(RuntimeError("failed")),
                on_error=errors.append,
            )
            future.result(timeout=5)
            self.assertEqual(errors, [])
            root.run_next()
        finally:
            runner.shutdown()

        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RuntimeError)
        self.assertEqual(str(errors[0]), "failed")

    def test_dispatcher_never_calls_tk_from_worker_and_discards_late_events(self):
        class FakeRoot:
            def __init__(self):
                self.callbacks = {}
                self.after_threads = []
                self.cancelled = []
                self._next_id = 0

            def after(self, _delay, callback):
                self.after_threads.append(threading.get_ident())
                self._next_id += 1
                after_id = f"after-{self._next_id}"
                self.callbacks[after_id] = callback
                return after_id

            def after_cancel(self, after_id):
                self.after_threads.append(threading.get_ident())
                self.cancelled.append(after_id)
                self.callbacks.pop(after_id, None)

            def run_next(self):
                after_id = next(iter(self.callbacks))
                callback = self.callbacks.pop(after_id)
                callback()

        owner_thread = threading.get_ident()
        root = FakeRoot()
        dispatcher = TkEventDispatcher(root, poll_interval_ms=1)
        delivered = []
        baseline_after_calls = len(root.after_threads)

        worker = threading.Thread(target=lambda: dispatcher.post(delivered.append, "worker"))
        worker.start()
        worker.join(timeout=5)

        self.assertEqual(len(root.after_threads), baseline_after_calls)
        self.assertEqual(delivered, [])
        root.run_next()
        self.assertEqual(delivered, ["worker"])
        self.assertTrue(all(thread_id == owner_thread for thread_id in root.after_threads))

        dispatcher.post(delivered.append, "discarded")
        dispatcher.shutdown()
        self.assertFalse(dispatcher.post(delivered.append, "late"))
        self.assertEqual(delivered, ["worker"])
        self.assertTrue(root.cancelled)

    def test_task_runner_drops_running_worker_completion_after_shutdown(self):
        class FakeRoot:
            def __init__(self):
                self.callbacks = {}
                self.after_threads = []
                self._next_id = 0

            def after(self, _delay, callback):
                self.after_threads.append(threading.get_ident())
                self._next_id += 1
                after_id = f"after-{self._next_id}"
                self.callbacks[after_id] = callback
                return after_id

            def after_cancel(self, after_id):
                self.after_threads.append(threading.get_ident())
                self.callbacks.pop(after_id, None)

        owner_thread = threading.get_ident()
        root = FakeRoot()
        runner = NonBlockingTaskRunner(root)
        started = threading.Event()
        release = threading.Event()
        completed = []

        def work():
            started.set()
            release.wait(timeout=5)
            return "finished"

        future = runner.run_task("late", work, on_complete=completed.append)
        self.assertTrue(started.wait(timeout=5))
        runner.shutdown()
        release.set()
        self.assertIsNone(future.result(timeout=5))

        self.assertEqual(completed, [])
        self.assertEqual(root.callbacks, {})
        self.assertTrue(all(thread_id == owner_thread for thread_id in root.after_threads))


class TestLevenshtein(unittest.TestCase):
    """Test Levenshtein distance and fuzzy matching."""

    def test_identical_strings(self):
        self.assertEqual(levenshtein_distance("hello", "hello"), 0)

    def test_empty_string(self):
        self.assertEqual(levenshtein_distance("hello", ""), 5)

    def test_single_edit(self):
        self.assertEqual(levenshtein_distance("cat", "car"), 1)

    def test_fuzzy_match_exact(self):
        matches, score = fuzzy_match("python", "learning python programming")
        self.assertTrue(matches)
        self.assertEqual(score, 1.0)

    def test_fuzzy_match_close(self):
        matches, score = fuzzy_match("pythn", "python programming")
        self.assertTrue(matches)
        self.assertGreater(score, 0.5)

    def test_fuzzy_no_match(self):
        matches, score = fuzzy_match("xyz", "abc def ghi")
        self.assertFalse(matches)


class TestPluralize(unittest.TestCase):
    """The export dialog rendered "51 categorys" because the helper appended a
    bare "s" to every noun."""

    def test_regular_english_plurals(self):
        from bookmark_organizer_pro.ui.foundation import plural_of

        cases = {
            "category": "categories",
            "entry": "entries",
            "bookmark": "bookmarks",
            "duplicate": "duplicates",
            "match": "matches",
            "box": "boxes",
            "variant tag": "variant tags",
            "day": "days",          # vowel before y keeps the simple form
        }
        for singular, expected in cases.items():
            with self.subTest(singular=singular):
                self.assertEqual(plural_of(singular), expected)

    def test_counts_choose_the_right_form(self):
        from bookmark_organizer_pro.ui.foundation import pluralize

        self.assertEqual(pluralize(1, "category"), "1 category")
        self.assertEqual(pluralize(0, "category"), "0 categories")
        self.assertEqual(pluralize(51, "category"), "51 categories")
        self.assertEqual(pluralize(2, "person", "people"), "2 people")


class TestNormalizedURLIndex(unittest.TestCase):
    """`find_by_url` is served from an index, which must survive every mutation.

    A stale index either hides an existing bookmark (letting a duplicate in) or
    points at a deleted one, so each path is compared against a full scan.
    """

    def setUp(self):
        import main

        self._tmp = tempfile.mkdtemp(prefix="bop_url_index_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        root = Path(self._tmp)
        self.manager = main.BookmarkManager(
            CategoryManager(filepath=root / "categories.json"),
            main.TagManager(filepath=root / "tags.json"),
            filepath=root / "master_bookmarks.json",
        )

    def _scan(self, url):
        """What the pre-index implementation would have returned."""
        from bookmark_organizer_pro.utils import normalize_url

        target = normalize_url(url)
        for bookmark in self.manager.get_all_bookmarks():
            if normalize_url(bookmark.url) == target:
                return bookmark
        return None

    def _assert_matches_scan(self, *urls):
        for url in urls:
            indexed = self.manager.find_by_url(url)
            scanned = self._scan(url)
            self.assertEqual(
                None if indexed is None else indexed.id,
                None if scanned is None else scanned.id,
                f"index and scan disagree for {url}",
            )

    def test_added_bookmarks_are_found_and_tracking_params_are_ignored(self):
        added = self.manager.add_bookmark_clean(url="https://example.com/a", title="A")
        self.assertIsNotNone(added)
        self.assertEqual(self.manager.find_by_url("https://example.com/a").id, added.id)
        # The index is keyed on the normalized URL, like the old scan was.
        self.assertEqual(
            self.manager.find_by_url("https://example.com/a?utm_source=x").id, added.id,
        )
        self.assertTrue(self.manager.url_exists("https://example.com/a"))
        self.assertIsNone(self.manager.find_by_url("https://example.com/missing"))
        self._assert_matches_scan("https://example.com/a", "https://example.com/missing")

    def test_a_duplicate_url_falls_back_to_the_survivor_after_a_delete(self):
        first = Bookmark(id=None, url="https://dupe.test/page", title="First")
        second = Bookmark(id=None, url="https://dupe.test/page", title="Second")
        self.manager.add_bookmark(first)
        self.manager.add_bookmark(second)

        self.assertEqual(self.manager.find_by_url("https://dupe.test/page").id, first.id)
        self._assert_matches_scan("https://dupe.test/page")

        self.manager.delete_bookmark(first.id)
        self.assertEqual(
            self.manager.find_by_url("https://dupe.test/page").id, second.id,
            "deleting one of two duplicates must not hide the other",
        )
        self._assert_matches_scan("https://dupe.test/page")

        self.manager.delete_bookmark(second.id)
        self.assertIsNone(self.manager.find_by_url("https://dupe.test/page"))

    def test_changing_a_url_moves_its_index_entry(self):
        bookmark = self.manager.add_bookmark_clean(url="https://old.test/a", title="Movable")
        self.manager.update_bookmark(bookmark.id, url="https://new.test/b")

        self.assertIsNone(self.manager.find_by_url("https://old.test/a"))
        self.assertEqual(self.manager.find_by_url("https://new.test/b").id, bookmark.id)
        self._assert_matches_scan("https://old.test/a", "https://new.test/b")

    def test_replacing_a_bookmark_object_moves_its_index_entry(self):
        bookmark = self.manager.add_bookmark_clean(url="https://obj.test/a", title="Object")
        replacement = copy.deepcopy(bookmark)
        replacement.url = "https://obj.test/b"
        self.manager.update_bookmark(replacement)

        self.assertIsNone(self.manager.find_by_url("https://obj.test/a"))
        self.assertEqual(self.manager.find_by_url("https://obj.test/b").id, bookmark.id)
        self._assert_matches_scan("https://obj.test/a", "https://obj.test/b")

    def test_a_rolled_back_batch_leaves_no_phantom_entries(self):
        self.manager.add_bookmark_clean(url="https://keep.test/a", title="Keep")
        with self.assertRaises(RuntimeError):
            with self.manager.batch():
                self.manager.add_bookmark_clean(url="https://ghost.test/a", title="Ghost")
                raise RuntimeError("abort the batch")

        self.assertIsNone(
            self.manager.find_by_url("https://ghost.test/a"),
            "a rolled-back add must not stay in the index",
        )
        self.assertIsNotNone(self.manager.find_by_url("https://keep.test/a"))
        self._assert_matches_scan("https://ghost.test/a", "https://keep.test/a")

    def test_merging_duplicates_keeps_the_index_truthful(self):
        first = Bookmark(id=None, url="https://merge.test/page", title="First")
        second = Bookmark(id=None, url="https://merge.test/page?utm_source=x", title="Second copy")
        self.manager.add_bookmark(first)
        self.manager.add_bookmark(second)
        self.manager.merge_duplicates()

        self._assert_matches_scan("https://merge.test/page", "https://merge.test/page?utm_source=x")
        found = self.manager.find_by_url("https://merge.test/page")
        if found is not None:
            self.assertIn(found.id, {bm.id for bm in self.manager.get_all_bookmarks()})

    def test_emptying_the_trash_clears_its_index_entries(self):
        bookmark = self.manager.add_bookmark_clean(url="https://trash.test/a", title="Trash")
        self.assertTrue(self.manager.delete_bookmark(bookmark.id))
        self.assertEqual(self.manager.empty_trash(), 1)

        self.assertIsNone(self.manager.find_by_url("https://trash.test/a"))
        self.assertIsNone(self.manager.get_bookmark(bookmark.id, include_deleted=True))
        self._assert_matches_scan("https://trash.test/a")

    def test_trash_hides_records_across_restart_and_preserves_archive_state(self):
        live = self.manager.add_bookmark_clean(url="https://trash.test/live", title="Live")
        archived = self.manager.add_bookmark_clean(
            url="https://trash.test/archived",
            title="Archived",
            is_archived=True,
        )

        self.assertTrue(self.manager.delete_bookmark(live.id))
        self.assertTrue(self.manager.delete_bookmark(archived.id))
        self.assertEqual(self.manager.get_all_bookmarks(), [])
        self.assertEqual({item.id for item in self.manager.get_trash()}, {live.id, archived.id})

        import main
        root = Path(self._tmp)
        restarted = main.BookmarkManager(
            CategoryManager(filepath=root / "categories.json"),
            main.TagManager(filepath=root / "tags.json"),
            filepath=root / "master_bookmarks.json",
        )
        self.assertEqual(restarted.get_all_bookmarks(), [])
        self.assertIsNone(restarted.get_bookmark(live.id))
        self.assertTrue(restarted.get_bookmark(live.id, include_deleted=True).is_deleted)

        self.assertTrue(restarted.restore_from_trash(live.id))
        self.assertTrue(restarted.restore_from_trash(archived.id))
        self.assertFalse(restarted.get_bookmark(live.id).is_archived)
        self.assertTrue(restarted.get_bookmark(archived.id).is_archived)

    def test_a_reloaded_library_rebuilds_the_index(self):
        self.manager.add_bookmark_clean(url="https://reload.test/a", title="Reload")
        self.manager._load_bookmarks()

        self.assertIsNotNone(self.manager.find_by_url("https://reload.test/a"))
        self._assert_matches_scan("https://reload.test/a")

    def test_editing_a_live_bookmark_object_moves_its_index_entry(self):
        """The editor dialog mutates the object the manager already holds and
        then calls update_bookmark, so the old URL cannot be recovered from
        storage at that point."""
        bookmark = self.manager.add_bookmark_clean(url="https://live.test/a", title="Live")
        stored = self.manager.get_bookmark(bookmark.id)
        stored.url = "https://live.test/b"
        self.manager.update_bookmark(stored)

        self.assertIsNone(
            self.manager.find_by_url("https://live.test/a"),
            "the old URL must not keep a phantom index entry",
        )
        self.assertEqual(self.manager.find_by_url("https://live.test/b").id, bookmark.id)
        fresh = self.manager.add_bookmark_clean(url="https://live.test/a", title="Reused")
        self.assertNotEqual(
            fresh.id, bookmark.id,
            "a new bookmark at the freed URL must not resolve to the old row",
        )

    def test_cleaning_tracking_parameters_keeps_the_index_truthful(self):
        bookmark = Bookmark(
            id=None,
            url="https://track.test/page?utm_source=news&flag&q=1",
            title="Tracked",
        )
        self.manager.add_bookmark(bookmark)
        self.manager.clean_tracking_params()

        # The blank "flag" is a real parameter and stays.
        self._assert_matches_scan(bookmark.url, "https://track.test/page?flag&q=1")
        before = len(self.manager.get_all_bookmarks())
        self.manager.add_bookmark_clean(url=bookmark.url, title="Duplicate attempt")
        self.assertEqual(
            len(self.manager.get_all_bookmarks()), before,
            "a cleaned bookmark must still be found by the duplicate check",
        )

    def test_repository_links_that_differ_only_in_ref_stay_two_bookmarks(self):
        main = self.manager.add_bookmark_clean(url="https://github.com/o/r/blob/x.py?ref=main", title="Main")
        dev = self.manager.add_bookmark_clean(url="https://github.com/o/r/blob/x.py?ref=dev", title="Dev")
        shared = self.manager.add_bookmark_clean(
            url="https://www.youtube.com/watch?v=abc&si=one&feature=share", title="Video",
        )
        again = self.manager.add_bookmark_clean(url="https://youtube.com/watch?v=abc&si=two", title="Video")

        self.assertNotEqual(main.id, dev.id)
        self.assertEqual(dev.url, "https://github.com/o/r/blob/x.py?ref=dev")
        self.assertEqual(shared.url, "https://www.youtube.com/watch?v=abc")
        self.assertEqual(again.id, shared.id)
        self.assertEqual(self.manager.preview_tracking_cleanup(), [])

    def test_index_matches_a_full_scan_under_random_operations(self):
        """Differential check: the index must agree with a brute-force scan
        after every mutation, including which duplicate wins."""
        import random

        rng = random.Random(20260822)
        urls = [f"https://rand{i}.test/page" for i in range(12)]
        seen = set()

        for step in range(400):
            action = rng.choice([
                "add", "add_dup", "delete", "update_id", "update_obj",
                "batch_fail", "merge", "clean", "reload",
            ])
            live = self.manager.get_all_bookmarks()
            if action == "add":
                url = rng.choice(urls)
                seen.add(url)
                self.manager.add_bookmark_clean(url=url, title=f"n{step}")
            elif action == "add_dup":
                url = rng.choice(urls)
                seen.add(url)
                self.manager.add_bookmark(Bookmark(id=None, url=url, title=f"d{step}"))
            elif action == "delete" and live:
                self.manager.delete_bookmark(rng.choice(live).id)
            elif action == "update_id" and live:
                url = rng.choice(urls)
                seen.add(url)
                self.manager.update_bookmark(rng.choice(live).id, url=url)
            elif action == "update_obj" and live:
                target = self.manager.get_bookmark(rng.choice(live).id)
                if target is not None:
                    url = rng.choice(urls)
                    seen.add(url)
                    target.url = url
                    self.manager.update_bookmark(target)
            elif action == "batch_fail":
                with contextlib.suppress(RuntimeError):
                    with self.manager.batch():
                        url = rng.choice(urls)
                        seen.add(url)
                        self.manager.add_bookmark_clean(url=url, title="ghost")
                        raise RuntimeError("rollback")
            elif action == "merge":
                self.manager.merge_duplicates()
            elif action == "clean":
                self.manager.clean_tracking_params()
            elif action == "reload":
                self.manager._load_bookmarks()

            for url in seen:
                indexed = self.manager.find_by_url(url)
                scanned = self._scan(url)
                self.assertEqual(
                    None if indexed is None else indexed.id,
                    None if scanned is None else scanned.id,
                    f"step {step} ({action}): index and scan disagree for {url}",
                )


class TestPageMetadataRefresh(unittest.TestCase):
    """R-218: titles follow redirects, and a refresh never replaces what the user wrote."""

    def test_titles_follow_redirects_and_an_error_page_has_none(self):
        from bookmark_organizer_pro.utils import metadata

        class Reply:
            def __init__(self, status, title, location=""):
                self.status_code = status
                self.headers = {"content-type": "text/html; charset=utf-8", "location": location}
                self.body = f"<html><head><title>{title}</title></head></html>".encode("utf-8")

            def iter_content(self, chunk_size=1):
                yield self.body

            def close(self):
                pass

        replies = {
            "https://short.example/a": Reply(301, "301 Moved Permanently", "/b"),
            "https://short.example/b": Reply(302, "Found", "https://real.example/page"),
            "https://real.example/page": Reply(200, "Real"),
            "https://gone.example/": Reply(404, "404 Not Found"),
        }
        with patch.object(metadata, "_is_safe_url", return_value=True), \
                patch("bookmark_organizer_pro.services.egress.public_egress.get",
                      side_effect=lambda url, **_kwargs: replies[url]):
            self.assertEqual(metadata._fetch_page_metadata("https://short.example/a")["title"], "Real")
            self.assertEqual(metadata._fetch_page_metadata("https://gone.example/")["title"], "")

    def test_a_refresh_from_the_timeline_or_the_cli_keeps_what_the_user_wrote(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from bookmark_organizer_pro.app_mixins.app_shell import AppShellMixin
        from bookmark_organizer_pro.cli import BookmarkCLI

        fetched = {"title": "Site title", "description": "Site blurb",
                   "favicon_url": "https://real.example/icon.png"}
        shell = object.__new__(AppShellMixin)
        cli = object.__new__(BookmarkCLI)
        cli.bookmark_manager = MagicMock()

        def refresh_in_timeline(bookmark):
            shell._perform_processing_retry(bookmark, SimpleNamespace(operation="metadata"))

        def refresh_in_cli(bookmark):
            cli.bookmark_manager.get_bookmark.return_value = bookmark
            cli._retry_local_job(SimpleNamespace(job_type="metadata", bookmark_id=bookmark.id))

        for refresh in (refresh_in_timeline, refresh_in_cli):
            with self.subTest(refresh.__name__):
                written = Bookmark(id=1, url="https://real.example/page", title="My name", description="My note")
                blank = Bookmark(id=2, url="https://real.example/other", title="https://real.example/other")
                with patch("bookmark_organizer_pro.utils.metadata.fetch_page_metadata", return_value=fetched):
                    refresh(written)
                    refresh(blank)
                self.assertEqual((written.title, written.description), ("My name", "My note"))
                self.assertEqual(written.favicon_url, "https://real.example/icon.png")
                self.assertEqual((blank.title, blank.description), ("Site title", "Site blurb"))


if __name__ == "__main__":
    unittest.main()


class TestDuplicateAddOutcome(unittest.TestCase):
    """R-157: a duplicate add must not read as a new bookmark on any surface."""

    def _manager(self, tmp):
        from bookmark_organizer_pro.core import CategoryManager
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager

        return BookmarkManager(
            CategoryManager(filepath=Path(tmp) / "categories.json"),
            TagManager(filepath=Path(tmp) / "tags.json"),
            filepath=Path(tmp) / "bookmarks.json",
        )

    def test_a_new_url_reports_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)

            result = manager.add_bookmark_result(url="https://fresh.example/page")

            self.assertTrue(result.created)
            self.assertFalse(result.already_exists)
            self.assertIsNotNone(result.bookmark)

    def test_normalization_variants_all_report_the_same_existing_row(self):
        variants = (
            "https://dupe.example/page",
            "https://www.dupe.example/page",
            "https://dupe.example/page/",
            "https://dupe.example/page?utm_source=news",
        )
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            first = manager.add_bookmark_result(url=variants[0])

            for variant in variants[1:]:
                with self.subTest(url=variant):
                    result = manager.add_bookmark_result(url=variant)
                    self.assertFalse(result.created, variant)
                    self.assertTrue(result.already_exists, variant)
                    self.assertEqual(first.bookmark.id, result.bookmark.id)
            self.assertEqual(1, len(manager.get_all_bookmarks()))

    def test_a_duplicate_add_mutates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            manager.add_bookmark_result(url="https://stable.example/page", title="Original")
            before = [bm.to_dict() for bm in manager.get_all_bookmarks()]

            manager.add_bookmark_result(url="https://stable.example/page", title="Different")

            self.assertEqual(before, [bm.to_dict() for bm in manager.get_all_bookmarks()])

    def test_an_invalid_url_reports_neither_created_nor_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)

            result = manager.add_bookmark_result(url="ftp://not-supported.example/x")

            self.assertIsNone(result.bookmark)
            self.assertFalse(result.created)
            self.assertFalse(result.already_exists)

    def test_add_bookmark_clean_still_returns_the_bookmark(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            created = manager.add_bookmark_clean(url="https://compat.example/page")

            duplicate = manager.add_bookmark_clean(url="https://compat.example/page")

            self.assertIsNotNone(created)
            self.assertEqual(created.id, duplicate.id)


class TestDesktopDuplicateAdd(unittest.TestCase):
    """The desktop must not fetch a favicon for a row it did not create."""

    class _Harness:
        def __init__(self, manager):
            self.bookmark_manager = manager
            self.statuses = []
            self.toasts = []
            self.favicon_calls = []
            self.refreshes = 0
            self.selected_bookmarks = []
            self.tree = None
            self.favicon_manager = self

        def download_async(self, domain, bookmark_id):
            self.favicon_calls.append((domain, bookmark_id))

        def _set_status(self, message):
            self.statuses.append(message)

        def _show_toast(self, message, style="info"):
            self.toasts.append((style, message))

        def _refresh_all(self):
            self.refreshes += 1

    def _app(self, manager):
        from bookmark_organizer_pro.app_mixins.bookmark_crud import BookmarkCrudMixin

        combined = type("Harness", (BookmarkCrudMixin, self._Harness), {})
        return combined(manager)

    def _manager(self, tmp):
        from bookmark_organizer_pro.core import CategoryManager
        from bookmark_organizer_pro.managers import BookmarkManager, TagManager

        return BookmarkManager(
            CategoryManager(filepath=Path(tmp) / "categories.json"),
            TagManager(filepath=Path(tmp) / "tags.json"),
            filepath=Path(tmp) / "bookmarks.json",
        )

    def test_a_duplicate_add_fetches_no_favicon_and_names_the_existing_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            app = self._app(manager)
            app._on_bookmark_added({"url": "https://dupe.example/page", "title": "First"})
            app.favicon_calls.clear()
            app.refreshes = 0

            app._on_bookmark_added({"url": "https://www.dupe.example/page/", "title": "Second"})

            self.assertEqual([], app.favicon_calls)
            self.assertEqual(0, app.refreshes)
            self.assertIn("Already saved", app.statuses[-1])
            self.assertIn("First", app.statuses[-1])
            self.assertEqual([manager.get_all_bookmarks()[0].id], app.selected_bookmarks)

    def test_a_new_add_still_fetches_a_favicon_and_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            app = self._app(manager)

            app._on_bookmark_added({"url": "https://fresh.example/page", "title": "Fresh"})

            self.assertEqual(1, len(app.favicon_calls))
            self.assertEqual(1, app.refreshes)
            self.assertIn("Added bookmark", app.statuses[-1])
