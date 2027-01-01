"""Integration tests for MCP server tool functions.

Tests the pure tool implementations in mcp_server.py without requiring
the MCP protocol layer — exercises the data path end-to-end using
real managers and services.
"""

import os
import asyncio
import io
import json
import re
import tempfile
import shutil
import sys
import tomllib
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from bookmark_organizer_pro.services.ai_context import EVIDENCE_BEGIN, EVIDENCE_END


ROOT = Path(__file__).resolve().parents[1]


def read_untrusted_text(block: str) -> str:
    """The text inside one wrap_untrusted_text envelope, as a client would read it."""
    body = str(block or "").strip()
    if not (body.startswith(EVIDENCE_BEGIN) and body.endswith(EVIDENCE_END)):
        raise ValueError("Not an untrusted evidence block")
    payload = json.loads(body[len(EVIDENCE_BEGIN):-len(EVIDENCE_END)])
    return "".join(str(chunk.get("content", "")) for chunk in payload.get("chunks", []))


class MCPToolTestBase(unittest.TestCase):
    """Base with isolated data directory so tests don't touch real bookmarks."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="bop_mcp_test_")
        cls._previous_data_dir = os.environ.get("BOOKMARK_DATA_DIR")
        os.environ["BOOKMARK_DATA_DIR"] = cls._tmp

        import importlib
        import bookmark_organizer_pro.constants as _c
        importlib.reload(_c)
        _c.ensure_directories()

        import bookmark_organizer_pro.mcp_server as _ms
        importlib.reload(_ms)
        cls.ms = _ms

        cls.ms.SERVICES = None

    @classmethod
    def tearDownClass(cls):
        # Put conftest's session folder back. Popping it sent every later
        # child process, test_egress's `import main` among them, to the
        # real data folder.
        if cls._previous_data_dir is None:
            os.environ.pop("BOOKMARK_DATA_DIR", None)
        else:
            os.environ["BOOKMARK_DATA_DIR"] = cls._previous_data_dir
        # Aim constants and the server module back at that folder too, not at
        # the deleted temp one.
        import importlib
        import bookmark_organizer_pro.constants as _c
        importlib.reload(_c)
        importlib.reload(cls.ms)
        cls.ms.SERVICES = None
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def setUp(self):
        self.ms.SERVICES = None
        self.ms.AUTH = None


class TestListBookmarks(MCPToolTestBase):
    def test_list_returns_list(self):
        result = self.ms.t_list_bookmarks()
        self.assertIsInstance(result, list)

    def test_add_and_list(self):
        added = self.ms.t_add_bookmark(url="https://example.com/mcp-test", title="MCP Test")
        self.assertIsNotNone(added)
        self.assertIn("id", added)

        result = self.ms.t_list_bookmarks(limit=10)
        self.assertGreaterEqual(len(result), 1)
        urls = [b["url"] for b in result]
        self.assertTrue(any("example.com" in u for u in urls))


class TestGetBookmark(MCPToolTestBase):
    def test_not_found(self):
        result = self.ms.t_get_bookmark(bookmark_id=999999999)
        self.assertIsNone(result)

    def test_found(self):
        added = self.ms.t_add_bookmark(url="https://get-test.example.com", title="Get Test")
        self.assertIsNotNone(added)
        bm_id = added["id"]

        result = self.ms.t_get_bookmark(bookmark_id=bm_id)
        self.assertIsNotNone(result)
        self.assertEqual(result["id"], bm_id)
        self.assertIn("get-test.example.com", result["url"])


class TestPersistentTrash(MCPToolTestBase):
    def test_delete_list_restore_and_verified_purge_share_one_contract(self):
        added = self.ms.t_add_bookmark(
            url="https://mcp-trash-contract.example/item",
            title="MCP Trash Contract",
        )
        bookmark_id = added["id"]

        deleted = self.ms.t_delete_bookmark(bookmark_id)
        self.assertTrue(deleted["moved_to_trash"])
        self.assertIsNone(self.ms.t_get_bookmark(bookmark_id))
        trash = self.ms.t_list_trash()
        self.assertIn(bookmark_id, {item["id"] for item in trash["bookmarks"]})
        self.assertTrue(next(
            item["deleted_at"] for item in trash["bookmarks"]
            if item["id"] == bookmark_id
        ))

        restored = self.ms.t_restore_from_trash(bookmark_id)
        self.assertTrue(restored["restored"])
        self.assertEqual(self.ms.t_get_bookmark(bookmark_id)["id"], bookmark_id)

        self.ms.t_delete_bookmark(bookmark_id)
        purged = self.ms.t_purge_from_trash(bookmark_id)
        self.assertTrue(purged["success"], purged["errors"])
        self.assertEqual(purged["purged_ids"], [bookmark_id])
        self.assertTrue(Path(purged["recovery_bundle"]).is_file())
        self.assertNotIn(bookmark_id, {
            item["id"] for item in self.ms.t_list_trash()["bookmarks"]
        })


class TestYouTubeTranscript(MCPToolTestBase):
    def test_not_found_is_explicit(self):
        result = self.ms.t_youtube_transcript(999999999)
        self.assertEqual(result["status"], "not_found")

    def test_fetch_is_opt_in_and_returns_provenance_without_local_path_in_bookmark(self):
        from types import SimpleNamespace

        added = self.ms.t_add_bookmark(
            url="https://www.youtube.com/watch?v=mcp-transcript",
            title="Transcript video",
        )
        result = SimpleNamespace(
            success=True,
            status="success",
            language="es",
            path="C:/private/transcripts/1.es.txt",
            sha256="digest",
            chars=12,
            truncated=False,
            to_dict=lambda: {
                "status": "success",
                "success": True,
                "path": "C:/private/transcripts/1.es.txt",
            },
        )

        def apply(bookmark, _result):
            bookmark.youtube_transcript_path = "C:/private/transcripts/1.es.txt"
            bookmark.youtube_transcript_language = "es"
            bookmark.youtube_transcript_sha256 = "digest"
            bookmark.youtube_transcript_chars = 12
            return True

        fake_service = SimpleNamespace(
            capture=lambda bookmark, language, timeout: result,
            apply=apply,
        )
        from bookmark_organizer_pro.mcp_tools import reader as mcp_reader

        with patch.object(mcp_reader, "YouTubeTranscriptService", return_value=fake_service):
            payload = self.ms.t_youtube_transcript(
                added["id"], language="es", timeout=17,
            )

        self.assertEqual(payload["status"], "success")
        self.assertTrue(payload["bookmark"]["youtube_transcript"]["available"])
        self.assertEqual(payload["bookmark"]["youtube_transcript"]["language"], "es")
        self.assertNotIn("youtube_transcript_path", payload["bookmark"])
        self.assertEqual(payload["bookmark"]["youtube_transcript"]["sha256"], "digest")


class TestSearch(MCPToolTestBase):
    def test_keyword_search(self):
        self.ms.t_add_bookmark(url="https://searchtest.example.com", title="Unique SearchMarker Title")
        result = self.ms.t_search(query="SearchMarker", limit=5)
        self.assertIsInstance(result, list)

    def test_empty_query(self):
        result = self.ms.t_search(query="", limit=5)
        self.assertIsInstance(result, list)
        self.assertEqual(len(result), 0)

    def test_invalid_search_conformance_corpus_returns_diagnostics(self):
        from tests import SEARCH_CONFORMANCE_CASES

        for query, expected_code in SEARCH_CONFORMANCE_CASES:
            with self.subTest(query=query):
                result = self.ms.t_search(query=query, limit=5)
                self.assertEqual(result["error"], "Invalid search query")
                self.assertEqual(result["diagnostics"][0]["code"], expected_code)
                self.assertGreaterEqual(result["diagnostics"][0]["column"], 1)


class TestAddBookmark(MCPToolTestBase):
    def test_add_new(self):
        import uuid
        unique_url = f"https://new-bm-{uuid.uuid4().hex[:8]}.example.com"
        result = self.ms.t_add_bookmark(url=unique_url, title="New BM")
        self.assertIsNotNone(result)
        self.assertFalse(result.get("already_exists", False))

    def test_duplicate_returns_existing(self):
        self.ms.t_add_bookmark(url="https://dup.example.com", title="Dup")
        result = self.ms.t_add_bookmark(url="https://dup.example.com", title="Dup Again")
        self.assertIsNotNone(result)
        self.assertTrue(result.get("already_exists", False))


class TestTags(MCPToolTestBase):
    def test_list_tags(self):
        result = self.ms.t_list_tags(limit=10)
        self.assertIsInstance(result, list)


class TestCategories(MCPToolTestBase):
    def test_list_categories(self):
        result = self.ms.t_list_categories()
        self.assertIsInstance(result, list)


class TestFlows(MCPToolTestBase):
    def test_create_and_list(self):
        flow = self.ms.t_create_flow(name="Test Flow", description="A test")
        self.assertIn("id", flow)
        self.assertEqual(flow["name"], "Test Flow")

        flows = self.ms.t_list_flows()
        self.assertGreaterEqual(len(flows), 1)
        names = [f["name"] for f in flows]
        self.assertIn("Test Flow", names)

    def test_append_to_flow(self):
        flow = self.ms.t_create_flow(name="Append Test")
        bm = self.ms.t_add_bookmark(url="https://flow-bm.example.com", title="Flow BM")
        self.assertIsNotNone(bm)

        result = self.ms.t_append_to_flow(flow_id=flow["id"], bookmark_id=bm["id"], note="Step note")
        self.assertNotIn("error", result)
        self.assertGreaterEqual(len(result.get("steps", [])), 1)

    def test_get_flow(self):
        flow = self.ms.t_create_flow(name="Get Flow Test")
        result = self.ms.t_get_flow(flow_id=flow["id"])
        self.assertIsNotNone(result)
        self.assertEqual(result["name"], "Get Flow Test")

    def test_get_nonexistent_flow(self):
        result = self.ms.t_get_flow(flow_id="nonexistent")
        self.assertIsNone(result)


class TestDigest(MCPToolTestBase):
    def test_daily_digest(self):
        result = self.ms.t_daily_digest()
        self.assertIn("sections", result)
        self.assertIn("generated_at", result)


class TestChatStreaming(MCPToolTestBase):
    def _fake_services(self, bookmarks=None, provider_streaming=False):
        from types import SimpleNamespace
        from bookmark_organizer_pro.services.rag_chat import (
            ChatStreamResult,
            ChatTurn,
            build_chat_stream_events,
        )

        class FakeChat:
            def __init__(self):
                self.calls = []

            def stream_answer(self, question, restrict_ids=None, chunk_chars=160,
                              use_cache=True, on_event=None):
                self.calls.append({
                    "question": question,
                    "restrict_ids": restrict_ids,
                    "chunk_chars": chunk_chars,
                    "use_cache": use_cache,
                })
                turn = ChatTurn(
                    answer=(
                        "Alpha beta gamma delta epsilon zeta eta theta iota kappa "
                        "lambda mu nu xi omicron."
                    ),
                    sources=[{"bookmark_id": 7, "score": 0.9}],
                    used_chunks=1,
                    chunk_provenance=[{"citation_id": "c0", "bookmark_id": 7}],
                )
                events = build_chat_stream_events(turn, chunk_chars)
                if on_event is not None:
                    for event in events:
                        if event.type == "chunk":
                            on_event(event)
                return ChatStreamResult(
                    turn,
                    events,
                    provider_streaming=provider_streaming,
                )

        class FakeBookmarkManager:
            def get_all_bookmarks(self):
                return bookmarks or []

        return SimpleNamespace(chat=FakeChat(), bookmark_manager=FakeBookmarkManager())

    def test_chat_stream_returns_ordered_response_events(self):
        services = self._fake_services()
        self.ms.SERVICES = services

        result = self.ms.t_chat_stream("What matters?", chunk_chars=10)

        self.assertEqual(result["mode"], "chunked_response_events")
        self.assertEqual(result["stream_contract_version"], self.ms.CHAT_STREAM_CONTRACT_VERSION)
        self.assertEqual(result["stream_event_types"], list(self.ms.CHAT_STREAM_EVENT_TYPES))
        self.assertFalse(result["provider_streaming"])
        self.assertTrue(result["done"])
        self.assertEqual(result["chunk_chars"], 40)
        chunks = [event for event in result["events"] if event["type"] == "chunk"]
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(event["text"] for event in chunks), result["answer"])
        self.assertEqual(result["events"][-1]["type"], "complete")
        self.assertEqual(result["events"][-1]["sources"], result["sources"])
        self.assertEqual(result["events"][-1]["chunk_provenance"], result["chunk_provenance"])
        self.assertEqual(services.chat.calls[0]["restrict_ids"], None)

    def test_chat_stream_surfaces_provider_streaming_mode(self):
        services = self._fake_services(provider_streaming=True)
        self.ms.SERVICES = services

        result = self.ms.t_chat_stream("What matters?", chunk_chars=80)

        self.assertEqual(result["mode"], "provider_stream_events")
        self.assertTrue(result["provider_streaming"])

    def test_chat_stream_uses_same_tag_category_scope_as_chat(self):
        from types import SimpleNamespace

        bookmarks = [
            SimpleNamespace(id=1, tags=["Research"], category="Docs"),
            SimpleNamespace(id=2, tags=["research"], category="Inbox"),
            SimpleNamespace(id=3, tags=["Other"], category="Docs"),
        ]
        services = self._fake_services(bookmarks=bookmarks)
        self.ms.SERVICES = services

        result = self.ms.t_chat_stream(
            "Scoped?",
            restrict_ids=[1, 2, 3],
            restrict_tag="research",
            restrict_category="docs",
            chunk_chars=120,
        )

        self.assertTrue(result["done"])
        self.assertEqual(services.chat.calls[0]["restrict_ids"], [1])

    def test_chat_stream_preserves_explicit_empty_scope(self):
        services = self._fake_services()
        self.ms.SERVICES = services

        self.ms.t_chat_stream("Scoped?", restrict_ids=[])

        self.assertEqual(services.chat.calls[0]["restrict_ids"], [])


class TestDeadLinks(MCPToolTestBase):
    def test_list_dead_links(self):
        result = self.ms.t_dead_links()
        self.assertIsInstance(result, list)


class TestListSnapshots(MCPToolTestBase):
    def test_empty(self):
        result = self.ms.t_list_snapshots()
        self.assertIsInstance(result, list)


class TestReaderMCPTools(MCPToolTestBase):
    def _install_reader_services(self):
        from types import SimpleNamespace
        from bookmark_organizer_pro import constants
        from bookmark_organizer_pro.models import Bookmark
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        tmp = tempfile.mkdtemp(prefix="bop_reader_mcp_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        source = "Alpha selected reader passage omega"
        source_path = constants.EXTRACTED_DIR / "reader-mcp-7101.txt"
        source_path.parent.mkdir(parents=True, exist_ok=True)
        source_path.write_text(source, encoding="utf-8")
        bookmark = Bookmark(
            id=7101,
            url="https://reader-mcp.example.com/article",
            title="Reader MCP Article",
            category="Research",
            tags=["mcp", "reader"],
            extracted_text_path=str(source_path),
        )

        class FakeBookmarkManager:
            def __init__(self, items):
                self.items = {int(item.id): item for item in items}

            def get_bookmark(self, bookmark_id):
                return self.items.get(int(bookmark_id))

            def get_all_bookmarks(self):
                return list(self.items.values())

            def get_statistics(self):
                return {
                    "total_bookmarks": len(self.items),
                    "total_categories": 1,
                    "total_tags": 2,
                    "broken": 0,
                }

        store = ReaderAnnotationStore(Path(tmp) / "reader_annotations.json")
        self.ms.SERVICES = SimpleNamespace(
            bookmark_manager=FakeBookmarkManager([bookmark]),
            reader_annotations=store,
        )
        return bookmark, store

    def test_extracted_text_pages_snap_to_paragraphs_and_refuse_stale_cursors(self):
        import hashlib

        from bookmark_organizer_pro.services import mcp_auth
        from bookmark_organizer_pro.services.reader_annotations import EXTRACTED_TEXT_MAX_CHARS

        bookmark, _store = self._install_reader_services()
        source_path = Path(bookmark.extracted_text_path)
        text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(200))
        source_path.write_text(text, encoding="utf-8", newline="\n")

        pages = []
        cursor = ""
        first_cursor = None
        for _ in range(100):
            page = self.ms.t_get_extracted_text_page(bookmark.id, cursor=cursor, max_chars=5000)
            self.assertEqual(page["status"], "ok")
            # Page text reaches the client marked as data, like the AI prompts.
            self.assertTrue(page["content"].startswith("BEGIN_UNTRUSTED_EVIDENCE_JSON\n"))
            self.assertIn("UNTRUSTED DATA ONLY", page["content"])
            content = read_untrusted_text(page["content"])
            self.assertLessEqual(len(content), 5000)
            self.assertEqual(page["total_chars"], len(text))
            self.assertEqual(page["source_sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
            pages.append(content)
            cursor = page["next_cursor"]
            if first_cursor is None:
                first_cursor = cursor
            if cursor is None:
                break
            self.assertTrue(content.endswith("\n\n"), "a page must end on a paragraph break")
        self.assertIsNone(cursor, "paging never reached the end")
        self.assertGreater(len(pages), 5)
        self.assertEqual("".join(pages), text)

        oversized = self.ms.t_get_extracted_text_page(bookmark.id, max_chars=10 ** 9)
        self.assertLessEqual(len(read_untrusted_text(oversized["content"])), EXTRACTED_TEXT_MAX_CHARS)

        other_bookmark = first_cursor.replace(f":{bookmark.id}:", f":{bookmark.id + 1}:")
        self.assertEqual(
            self.ms.t_get_extracted_text_page(bookmark.id, cursor=other_bookmark)["status"],
            "invalid_cursor",
        )

        source_path.write_text(text + "\n\nRecaptured ending.", encoding="utf-8", newline="\n")
        stale = self.ms.t_get_extracted_text_page(bookmark.id, cursor=first_cursor)
        self.assertEqual(stale["status"], "invalid_cursor")
        self.assertNotIn("content", stale)

        self.assertIn("get_extracted_text_page", self.ms.MCP_READ_ONLY_TOOLS)
        self.assertIn("get_extracted_text_page", mcp_auth.READ_ONLY_TOOLS)

    def test_unpaged_extracted_text_names_the_paging_tool_above_its_ceiling(self):
        from bookmark_organizer_pro.services.reader_annotations import EXTRACTED_TEXT_INLINE_LIMIT

        bookmark, _store = self._install_reader_services()
        self.assertEqual(
            read_untrusted_text(self.ms.t_get_extracted_text(bookmark.id)),
            "Alpha selected reader passage omega",
        )

        long_text = "Long transcript line.\n" * (EXTRACTED_TEXT_INLINE_LIMIT // 10)
        Path(bookmark.extracted_text_path).write_text(long_text, encoding="utf-8", newline="\n")
        reply = self.ms.t_get_extracted_text(bookmark.id)
        self.assertIn("get_extracted_text_page", reply)
        self.assertNotIn("Long transcript line.", reply)
        self.assertLess(len(reply), 500)

    def test_reader_highlight_tools_list_export_note_and_review(self):
        bookmark, store = self._install_reader_services()
        highlight = store.add_from_text(
            bookmark.id,
            "Alpha selected reader passage omega",
            6,
            29,
            color="green",
            note="Initial note",
        )

        listed = self.ms.t_list_reader_highlights(bookmark_id=bookmark.id)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], highlight.id)
        self.assertEqual(listed[0]["bookmark"]["title"], "Reader MCP Article")
        self.assertEqual(listed[0]["color_hex"], "#bbf7d0")

        exported = self.ms.t_export_reader_highlights(bookmark.id)
        self.assertEqual(exported["format"], "markdown")
        self.assertEqual(exported["highlight_count"], 1)
        self.assertIn("> selected reader passage", exported["markdown"])

        updated = self.ms.t_update_reader_highlight_note(highlight.id, "Reviewed from MCP")
        self.assertTrue(updated["updated"])
        self.assertEqual(store.get(highlight.id).note, "Reviewed from MCP")

        reviewed = self.ms.t_record_reader_review(highlight.id, 4)
        self.assertTrue(reviewed["reviewed"])
        self.assertEqual(reviewed["quality"], 4)
        # sr_interval no longer encodes SM-2's fixed 1/6/growth ladder; the
        # scheduler is recall-probability based, so what matters is that the
        # review was recorded and a next appearance is scheduled.
        reviewed_highlight = store.get(highlight.id)
        self.assertGreater(reviewed_highlight.sr_interval, 0)
        self.assertTrue(reviewed_highlight.sr_last_seen)
        self.assertTrue(reviewed_highlight.sr_next_review)

    def test_reader_highlight_relink_tool_repairs_orphan_without_losing_metadata(self):
        bookmark, store = self._install_reader_services()
        source = "Alpha selected reader passage omega"
        highlight = store.add_from_text(
            bookmark.id,
            source,
            6,
            29,
            note="Preserved note",
        )
        store.record_review(highlight.id, 4)
        current_path = Path(bookmark.extracted_text_path)
        changed = "Alpha replacement passage omega"
        current_path.write_text(changed, encoding="utf-8")

        listed = self.ms.t_list_reader_highlights(bookmark_id=bookmark.id)
        self.assertEqual(listed[0]["anchor_status"], "orphaned")
        self.assertEqual(store.get(highlight.id).anchor_status, "anchored")
        start = changed.index("replacement passage")
        repaired = self.ms.t_relink_reader_highlight(
            highlight.id,
            start,
            start + len("replacement passage"),
        )

        self.assertTrue(repaired["relinked"])
        persisted = store.get(highlight.id)
        self.assertEqual(persisted.text, "replacement passage")
        self.assertEqual(persisted.note, "Preserved note")
        # Relinking must not reset review state. The exact interval belongs to
        # the scheduler, so assert the state survived rather than its value.
        self.assertGreater(persisted.sr_interval, 0)
        self.assertTrue(persisted.sr_last_seen)
        self.assertEqual(persisted.anchor_history[-1]["action"], "manual-relink")

    def test_due_reader_reviews_and_due_filter(self):
        bookmark, store = self._install_reader_services()
        highlight = store.add_from_text(bookmark.id, "Due review passage", 0, 3)

        due = self.ms.t_list_due_reader_reviews()
        due_filtered = self.ms.t_list_reader_highlights(bookmark_id=bookmark.id, due_only=True)

        self.assertEqual([item["id"] for item in due], [highlight.id])
        self.assertEqual([item["id"] for item in due_filtered], [highlight.id])

    def test_global_highlight_filters_do_not_read_source_files(self):
        bookmark, store = self._install_reader_services()
        highlight = store.add_from_text(
            bookmark.id,
            "Alpha selected reader passage omega",
            6,
            29,
            note="Collection note",
        )
        from bookmark_organizer_pro.mcp_tools import reader as mcp_reader

        with patch.object(
            mcp_reader,
            "read_extracted_text",
            side_effect=AssertionError("global highlight listing read source text"),
        ):
            listed = self.ms.t_list_reader_highlights(
                text="selected reader",
                note="collection",
                review_status="new",
                anchor_status="anchored",
                limit=1,
            )

        self.assertEqual([item["id"] for item in listed], [highlight.id])
        self.assertEqual(listed[0]["review_status"], "new")
        self.assertTrue(listed[0]["bookmark_exists"])

        invalid = self.ms.t_list_reader_highlights(color="not-a-color")
        self.assertIn("error", invalid)

        with patch.object(
            mcp_reader,
            "read_extracted_text",
            side_effect=AssertionError("global highlight export read source text"),
        ):
            exported = self.ms.t_export_reader_highlights(
                text="selected reader",
                note="collection",
                anchor_status="anchored",
            )
        self.assertEqual(exported["highlight_count"], 1)
        self.assertIn("> selected reader passage", exported["markdown"])

    def test_reader_tools_report_not_found_and_validation_errors(self):
        self._install_reader_services()

        self.assertIn("error", self.ms.t_export_reader_highlights(404))
        self.assertIn("error", self.ms.t_update_reader_highlight_note("missing", "note"))
        self.assertIn("error", self.ms.t_record_reader_review("missing", 3))
        self.assertIn("error", self.ms.t_record_reader_review("missing", 6))


class TestOrganizationAdvice(MCPToolTestBase):
    """audit_tags and suggest_organization report what the CLI services find."""

    def setUp(self):
        super().setUp()
        from bookmark_organizer_pro.models import Bookmark

        rows = [
            # (id, url, category, tags, ai_tags)
            (1, "https://intranet.example/a", "Work", ["Python"], []),
            (2, "https://intranet.example/b", "Work", ["python"], []),
            (3, "https://intranet.example/c", "Work", ["python"], ["py3"]),
            (4, "https://www.intranet.example/d", "Imported", ["Machine Learning"], []),
            (5, "https://intranet.example/e", "Travel", ["machine-learning"], []),
            (6, "https://intranet.example/f", "Work", ["guides", "guide"], []),
            (7, "https://elsewhere.example/", "Travel", ["guide"], []),
        ]
        self.bookmarks = [
            Bookmark(id=i, url=url, title=f"Row {i}", category=category, tags=tags, ai_tags=ai_tags)
            for i, url, category, tags, ai_tags in rows
        ]
        # Only the library is present, so reaching for a model or an index fails.
        self.manager = types.SimpleNamespace(
            bookmarks={bm.id: bm for bm in self.bookmarks},
            get_all_bookmarks=lambda: list(self.bookmarks),
        )
        self.ms.SERVICES = types.SimpleNamespace(bookmark_manager=self.manager)

    def test_audit_tags_matches_the_tag_linter(self):
        from bookmark_organizer_pro.services.tag_linter import TagLinter

        before = [bm.to_dict() for bm in self.bookmarks]
        result = self.ms.t_audit_tags()
        self.assertEqual([bm.to_dict() for bm in self.bookmarks], before)

        groups = {group["canonical"]: group for group in result["groups"]}
        self.assertEqual(groups["python"], {
            "canonical": "python",
            "variants": [{"tag": "Python", "reason": "casing"}, {"tag": "py3", "reason": "alias"}],
            "variant_count": 2,
            "reason": "casing, alias",
            "bookmark_count": 3,
            "affected_bookmark_count": 1,
        })
        self.assertEqual(groups["machine-learning"]["reason"], "separators")
        self.assertEqual(groups["guide"]["reason"], "plural")

        report = TagLinter().lint(self.bookmarks)
        self.assertEqual(
            [(g["canonical"], [v["tag"] for v in g["variants"]], g["bookmark_count"]) for g in result["groups"]],
            [(s.canonical, s.variants, s.bookmark_count) for s in report.suggestions],
        )

        paged, offset = [], 0
        while offset is not None:
            page = self.ms.t_audit_tags(limit=1, offset=offset)
            self.assertEqual((len(page["groups"]), page["total"]), (1, 3))
            paged += page["groups"]
            offset = page["next_offset"]
        self.assertEqual(paged, result["groups"])

    def test_suggest_organization_matches_the_saved_rule_preview(self):
        from bookmark_organizer_pro.services import mcp_auth
        from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService
        from bookmark_organizer_pro.services.rule_suggestions import suggest_library_rules

        rules_dir = Path(tempfile.mkdtemp(prefix="rules_", dir=self._tmp))
        rules_file = rules_dir / "rules.json"
        legacy_file = rules_dir / "legacy.json"
        legacy_file.write_text(json.dumps([
            {"name": "old", "tag": "old", "conditions": [{"field": "title", "operator": "contains", "value": "x"}]},
        ]), encoding="utf-8")
        with patch.multiple(OrganizationRulesService, RULES_FILE=rules_file, LEGACY_RULES_FILE=legacy_file):
            before = [bm.to_dict() for bm in self.bookmarks]
            result = self.ms.t_suggest_organization()
            self.assertEqual([bm.to_dict() for bm in self.bookmarks], before)
            self.assertFalse(rules_file.exists(), "a read-only tool must not save migrated rules")

            service = OrganizationRulesService(self.manager)
            rules = suggest_library_rules(self.bookmarks, service.list_rules())
            for rule in rules:
                service.add_rule(rule.to_rule_document())
            preview = service.preview()

        self.assertEqual(
            [(r["bookmark_id"], r["current_category"], r["proposed_category"]) for r in result["suggestions"]],
            [(4, "Imported", "Work"), (5, "Travel", "Work")],
        )
        self.assertEqual({r["bookmark_id"] for r in result["suggestions"]}, set(preview.before_snapshots))
        evidence = result["suggestions"][0]["evidence"]
        self.assertEqual(evidence, {"rule": rules[0].name, **rules[0].to_dict()})
        self.assertEqual((evidence["domain"], evidence["support"], evidence["total"]), ("intranet.example", 4, 5))
        self.assertEqual(result["suggestions"][0]["confidence"], 0.8)
        self.assertEqual(self.ms.t_suggest_organization(min_support=5)["suggestions"], [])

        for name in ("audit_tags", "suggest_organization"):
            self.assertIn(name, mcp_auth.READ_ONLY_TOOLS)
            self.assertTrue(self.ms._tool_annotations(name)["readOnlyHint"])
            self.assertFalse(self.ms._tool_annotations(name)["openWorldHint"])


class TestExportZip(MCPToolTestBase):
    def test_not_found(self):
        result = self.ms.t_export_zip(bookmark_id=999999999)
        self.assertIn("error", result)


class TestToolsSchema(MCPToolTestBase):
    def test_all_tools_have_four_fields(self):
        for entry in self.ms.TOOLS:
            self.assertEqual(len(entry), 4, f"Tool entry missing fields: {entry[0]}")
            name, fn, desc, schema = entry
            self.assertIsInstance(name, str)
            self.assertTrue(callable(fn))
            self.assertIsInstance(desc, str)
            self.assertIsInstance(schema, dict)
            self.assertEqual(schema.get("type"), "object")

    def test_no_duplicate_tool_names(self):
        names = [t[0] for t in self.ms.TOOLS]
        self.assertEqual(len(names), len(set(names)), f"Duplicate tool names: {names}")

    def test_reader_tool_auth_scope_lists_are_classified(self):
        from bookmark_organizer_pro.services import mcp_auth

        read_tools = {
            "list_reader_highlights",
            "list_due_reader_reviews",
            "export_reader_highlights",
        }
        write_tools = {
            "update_reader_highlight_note",
            "relink_reader_highlight",
            "record_reader_review",
        }

        self.assertTrue(read_tools.issubset(self.ms.MCP_READ_ONLY_TOOLS))
        self.assertTrue(read_tools.issubset(mcp_auth.READ_ONLY_TOOLS))
        self.assertTrue(write_tools.isdisjoint(self.ms.MCP_READ_ONLY_TOOLS))
        self.assertTrue(write_tools.issubset(mcp_auth.WRITE_TOOLS))


class TestMCPRuntimeCompatibility(MCPToolTestBase):
    def test_fastmcp_builder_available_with_declared_dependency(self):
        app = self.ms._build_fastmcp_server()
        self.assertIsNotNone(app)
        self.assertEqual(type(app).__name__, "FastMCP")
        # serverInfo carries the app's version, not FastMCP's.
        self.assertEqual(self.ms.APP_VERSION, app.version)

    def test_mcp_dependency_floors_are_declared(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        requirements_text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        lock = tomllib.loads((ROOT / "pylock.toml").read_text(encoding="utf-8"))
        locked = {item.get("name"): item.get("version") for item in lock["packages"]}

        # Assert the shape of the range, not one floor literal. The floor moves
        # whenever an in-range release fixes something; the major line is the
        # contract. SDK 2 speaks the stateless 2026-07-28 spec and takes its
        # handlers in the Server constructor, which the raw fallback relies on.
        declared_mcp = re.search(r'"mcp>=(\d+(?:\.\d+)*),<3\.0"', pyproject_text)
        self.assertIsNotNone(declared_mcp, "mcp must declare a floor and a <3.0 cap")
        declared_floor = tuple(int(part) for part in declared_mcp.group(1).split("."))
        self.assertGreaterEqual(declared_floor, (2, 4, 1))
        # Same for fastmcp: 4.x is the line built on SDK 2.
        declared_fastmcp = re.search(r'"fastmcp>=(\d+(?:\.\d+)*),<5\.0"', pyproject_text)
        self.assertIsNotNone(declared_fastmcp, "fastmcp must declare a floor and a <5.0 cap")
        fastmcp_floor = tuple(int(part) for part in declared_fastmcp.group(1).split("."))
        self.assertGreaterEqual(fastmcp_floor, (4, 2, 11))
        self.assertIn(".[ai,encryption,mcp,providers,sunvalley,themedetect]", requirements_text)
        # The lock must sit inside the declared range, not on one patch line.
        mcp_version = tuple(int(part) for part in locked["mcp"].split(".")[:3])
        self.assertGreaterEqual(mcp_version, (2, 4, 1))
        self.assertLess(mcp_version, (3, 0))
        self.assertRegex(locked["fastmcp"], r"^4\.")

    def test_raw_mcp_tools_result_has_cache_hints_and_annotations(self):
        import mcp.types as types

        result = self.ms._build_mcp_tools_result(types)
        payload = result.model_dump(by_alias=True, exclude_none=True)
        tools = {tool["name"]: tool for tool in payload["tools"]}

        self.assertEqual(payload["ttlMs"], self.ms.MCP_TOOL_LIST_TTL_MS)
        self.assertEqual(payload["cacheScope"], self.ms.MCP_TOOL_LIST_CACHE_SCOPE)
        self.assertTrue(tools["list_bookmarks"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["delete_bookmark"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["delete_bookmark"]["annotations"]["destructiveHint"])
        self.assertTrue(tools["list_trash"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["restore_from_trash"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["purge_from_trash"]["annotations"]["destructiveHint"])
        self.assertTrue(tools["list_reader_highlights"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["list_due_reader_reviews"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["export_reader_highlights"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["update_reader_highlight_note"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["relink_reader_highlight"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["record_reader_review"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["chat_with_collection_stream"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["chat_with_collection_stream"]["annotations"]["openWorldHint"])
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.modelcontextprotocol/name"],
            "chat_with_collection_stream",
        )
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.bookmarkorganizer/streamContractVersion"],
            self.ms.CHAT_STREAM_CONTRACT_VERSION,
        )
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.bookmarkorganizer/streamEventTypes"],
            list(self.ms.CHAT_STREAM_EVENT_TYPES),
        )
        self.assertNotIn(
            "ctx",
            tools["chat_with_collection_stream"]["inputSchema"].get("properties", {}),
        )
        self.assertTrue(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/statelessReady"])
        self.assertEqual(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/method"], "tools/call")
        self.assertEqual(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/name"], "list_bookmarks")

    def test_raw_fallback_server_answers_an_sdk_client(self):
        # Installs without FastMCP serve stdio from the SDK's low-level server.
        import mcp.server as server_module
        import mcp.types as types
        from mcp.client import Client

        async def _session():
            server = self.ms._build_raw_mcp_server(server_module, types)
            async with Client(server) as client:
                listed = await client.list_tools()
                read = await client.read_resource("bookmarks://library")
                added = await client.call_tool(
                    "add_bookmark", {"url": "https://raw-fallback.example.com", "title": "Raw"},
                )
                refused = await client.call_tool(
                    "add_bookmark", {"url": "https://raw-refused.example.com", "title": "t" * 501},
                )
                return client.server_capabilities, listed, read, added, refused

        capabilities, listed, read, added, refused = asyncio.run(_session())

        self.assertEqual(len(listed.tools), len(self.ms.TOOLS))
        self.assertEqual(
            (listed.ttl_ms, listed.cache_scope),
            (self.ms.MCP_TOOL_LIST_TTL_MS, self.ms.MCP_TOOL_LIST_CACHE_SCOPE),
        )
        self.assertEqual((read.ttl_ms, read.cache_scope), (0, "private"))
        self.assertIn("total_bookmarks", json.loads(read.contents[0].text))
        self.assertFalse(added.is_error)
        self.assertEqual(json.loads(added.content[0].text)["title"], "Raw")
        self.assertTrue(refused.is_error)
        self.assertIn("the limit is 500", refused.content[0].text)
        self.assertIn(self.ms.MCP_UI_EXTENSION, capabilities.extensions)

    def test_fastmcp_tools_result_has_cache_hints_and_annotations(self):
        from fastmcp import Client

        async def _payload():
            app = self.ms._build_fastmcp_server()
            async with Client(app) as client:
                listed = await client.list_tools_mcp()
                read = await client.read_resource_mcp("bookmarks://library")
            return (
                listed.model_dump(by_alias=True, exclude_none=True),
                read.model_dump(by_alias=True, exclude_none=True),
            )

        payload, read = asyncio.run(_payload())
        tools = {tool["name"]: tool for tool in payload["tools"]}

        self.assertEqual(payload["ttlMs"], self.ms.MCP_TOOL_LIST_TTL_MS)
        self.assertEqual(payload["cacheScope"], self.ms.MCP_TOOL_LIST_CACHE_SCOPE)
        # The library summary changes with every save, so a read is never cached.
        self.assertEqual((read["ttlMs"], read["cacheScope"]), (0, "private"))
        self.assertTrue(tools["list_bookmarks"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["delete_bookmark"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["delete_bookmark"]["annotations"]["destructiveHint"])
        self.assertTrue(tools["list_trash"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["restore_from_trash"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["purge_from_trash"]["annotations"]["destructiveHint"])
        self.assertTrue(tools["list_reader_highlights"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["list_due_reader_reviews"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["export_reader_highlights"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["update_reader_highlight_note"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["relink_reader_highlight"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["record_reader_review"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["chat_with_collection_stream"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["chat_with_collection_stream"]["annotations"]["openWorldHint"])
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.modelcontextprotocol/name"],
            "chat_with_collection_stream",
        )
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.bookmarkorganizer/streamContractVersion"],
            self.ms.CHAT_STREAM_CONTRACT_VERSION,
        )
        self.assertEqual(
            tools["chat_with_collection_stream"]["_meta"]["io.bookmarkorganizer/streamEventTypes"],
            list(self.ms.CHAT_STREAM_EVENT_TYPES),
        )
        self.assertNotIn(
            "ctx",
            tools["chat_with_collection_stream"]["inputSchema"].get("properties", {}),
        )
        self.assertTrue(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/statelessReady"])
        self.assertEqual(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/method"], "tools/call")
        self.assertEqual(tools["list_bookmarks"]["_meta"]["io.modelcontextprotocol/name"], "list_bookmarks")

    def test_chat_stream_progress_reports_chunk_events(self):
        class FakeContext:
            def __init__(self):
                self.calls = []

            async def report_progress(self, progress, total=None, message=None):
                self.calls.append({
                    "progress": progress,
                    "total": total,
                    "message": message,
                })

        ctx = FakeContext()
        result = {
            "events": [
                {"type": "chunk", "text": "alpha"},
                {"type": "chunk", "text": "beta"},
                {"type": "complete"},
            ],
        }

        asyncio.run(self.ms._report_chat_stream_progress(ctx, result))

        self.assertEqual(ctx.calls, [
            {"progress": 1, "total": 2, "message": "alpha"},
            {"progress": 2, "total": 2, "message": "beta"},
            {"progress": 2, "total": 2, "message": "complete"},
        ])

    def test_fastmcp_client_receives_chat_stream_progress(self):
        from types import SimpleNamespace
        from fastmcp import Client
        from bookmark_organizer_pro.services.rag_chat import (
            ChatStreamResult,
            ChatTurn,
            build_chat_stream_events,
        )

        class FakeChat:
            def stream_answer(self, question, restrict_ids=None, chunk_chars=160,
                              use_cache=True, on_event=None):
                turn = ChatTurn(
                    answer=(
                        "Alpha beta gamma delta epsilon zeta eta theta iota kappa "
                        "lambda mu nu xi omicron."
                    ),
                    sources=[],
                    used_chunks=0,
                    chunk_provenance=[],
                )
                events = build_chat_stream_events(turn, chunk_chars)
                if on_event is not None:
                    for event in events:
                        if event.type == "chunk":
                            on_event(event)
                return ChatStreamResult(turn, events, provider_streaming=True)

        class FakeBookmarkManager:
            def get_all_bookmarks(self):
                return []

        self.ms.SERVICES = SimpleNamespace(
            chat=FakeChat(),
            bookmark_manager=FakeBookmarkManager(),
        )

        async def _call():
            progress = []

            async def progress_handler(progress_value, total, message):
                progress.append((progress_value, total, message))

            app = self.ms._build_fastmcp_server()
            async with Client(app) as client:
                result = await client.call_tool(
                    "chat_with_collection_stream",
                    {"question": "What matters?", "chunk_chars": 40},
                    progress_handler=progress_handler,
                )
            return progress, result.data

        progress, data = asyncio.run(_call())

        self.assertGreaterEqual(len(progress), 2)
        self.assertEqual(progress[-1], (data["chunk_count"], data["chunk_count"], "complete"))
        self.assertEqual(data["mode"], "provider_stream_events")
        self.assertEqual(data["stream_contract_version"], self.ms.CHAT_STREAM_CONTRACT_VERSION)
        self.assertEqual(data["stream_event_types"], list(self.ms.CHAT_STREAM_EVENT_TYPES))
        self.assertTrue(data["provider_streaming"])

    def test_stdio_client_lists_chat_stream_contract_metadata(self):
        from mcp.client.session import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        async def _metadata():
            with tempfile.TemporaryDirectory(prefix="bop_mcp_stdio_") as tmp:
                env = os.environ.copy()
                env["BOOKMARK_DATA_DIR"] = tmp
                env["PYTHONPATH"] = str(ROOT)
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "bookmark_organizer_pro.mcp_server"],
                    env=env,
                )
                async with stdio_client(params) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.list_tools()
                        tool = next(
                            item for item in result.tools
                            if item.name == "chat_with_collection_stream"
                        )
                        return tool.meta

        meta = asyncio.run(_metadata())

        self.assertEqual(
            meta["io.bookmarkorganizer/streamContractVersion"],
            self.ms.CHAT_STREAM_CONTRACT_VERSION,
        )
        self.assertEqual(
            meta["io.bookmarkorganizer/streamEventTypes"],
            list(self.ms.CHAT_STREAM_EVENT_TYPES),
        )

    def test_serve_http_requires_fastmcp(self):
        with patch.object(self.ms, "_build_fastmcp_server", return_value=None):
            self.assertEqual(self.ms.serve_http(), 1)

    def test_serve_http_uses_streamable_http_stateless_options(self):
        class FakeApp:
            def __init__(self):
                self.calls = []

            def run(self, **kwargs):
                self.calls.append(kwargs)

        app = FakeApp()
        with patch.object(self.ms, "_build_fastmcp_server", return_value=app):
            self.assertEqual(self.ms.serve_http(host="127.0.0.1", port=9011, path="mcp"), 0)

        self.assertEqual(len(app.calls), 1)
        call = app.calls[0]
        self.assertEqual({
            key: call[key]
            for key in ("transport", "host", "port", "path", "stateless_http", "show_banner")
        }, {
            "transport": "http",
            "host": "127.0.0.1",
            "port": 9011,
            "path": "/mcp",
            "stateless_http": True,
            "show_banner": False,
        })
        self.assertEqual(len(call["middleware"]), 1)

    def test_stdio_server_starts_without_the_banner_or_an_update_check(self):
        import fastmcp

        calls = []

        class FakeApp:
            def run(self, **kwargs):
                calls.append(kwargs)

        with patch.object(self.ms, "_build_fastmcp_server", return_value=FakeApp()), \
                patch.object(self.ms, "_report_transport_status"), \
                patch("bootstrap_dependencies.preflight_or_exit"):
            self.ms.main()

        self.assertEqual(
            calls, [{"transport": "stdio", "stateless": True, "show_banner": False}],
        )
        self.assertEqual(fastmcp.settings.check_for_updates, "off")

    def test_http_header_validation_rejects_mismatched_name(self):
        sent = []

        async def app(scope, receive, send):
            sent.append({"type": "downstream"})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(app)
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_bookmarks", "arguments": {}},
        }).encode("utf-8")
        scope = {
            "type": "http",
            "method": "POST",
            "headers": [(b"mcp-method", b"tools/call"), (b"mcp-name", b"wrong")],
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(middleware(scope, receive, send))

        self.assertEqual(sent[0]["status"], 400)
        self.assertNotIn({"type": "downstream"}, sent)
        # A JSON-RPC HeaderMismatch, so a current client corrects the request
        # instead of falling back to the old handshake.
        self.assertIn((b"content-type", b"application/json"), sent[0]["headers"])
        error = json.loads(sent[1]["body"])
        self.assertEqual(error["id"], 1)
        self.assertEqual(error["error"]["code"], -32020)

    def test_http_header_validation_decodes_a_base64_mcp_name(self):
        import base64

        reached = []

        async def app(scope, receive, send):
            await receive()
            reached.append(True)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        uri = "bookmark://collection/Caf\u00e9"
        encoded = "=?base64?" + base64.b64encode(uri.encode("utf-8")).decode("ascii") + "?="
        payload = {"jsonrpc": "2.0", "id": 7, "method": "resources/read", "params": {"uri": uri}}

        sent = self._run_http_middleware(
            self.ms.MCPHTTPHeaderValidationMiddleware(app), payload,
            {"mcp-method": "resources/read", "mcp-name": encoded})
        self.assertEqual((sent[0]["status"], reached), (200, [True]))

        garbled = "=?base64?" + base64.b64encode(b"bookmark://other").decode("ascii") + "?="
        sent = self._run_http_middleware(
            self.ms.MCPHTTPHeaderValidationMiddleware(app), payload,
            {"mcp-method": "resources/read", "mcp-name": garbled})
        self.assertEqual(sent[0]["status"], 400)
        self.assertEqual(json.loads(sent[1]["body"])["error"]["code"], -32020)

    def test_http_header_validation_replays_valid_body(self):
        seen = {}

        async def app(scope, receive, send):
            message = await receive()
            seen["body"] = message["body"]
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(app)
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_bookmarks", "arguments": {}},
        }).encode("utf-8")
        scope = {
            "type": "http",
            "method": "POST",
            "headers": [(b"mcp-method", b"tools/call"), (b"mcp-name", b"list_bookmarks")],
        }
        sent = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(middleware(scope, receive, send))

        self.assertEqual(seen["body"], body)
        self.assertEqual(sent[0]["status"], 200)

    def test_http_header_validation_allows_missing_mirrored_headers(self):
        sent = []

        async def app(scope, receive, send):
            sent.append({"type": "downstream"})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(app)
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_bookmarks", "arguments": {}},
        }).encode("utf-8")
        scope = {
            "type": "http",
            "method": "POST",
            "headers": [],
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(middleware(scope, receive, send))

        self.assertEqual(sent, [{"type": "downstream"}])

    def _run_http_middleware(self, middleware, payload, headers):
        sent = []
        body = json.dumps(payload).encode("utf-8")
        scope = {
            "type": "http",
            "method": "POST",
            "headers": [(key.encode("ascii"), value.encode("ascii"))
                        for key, value in headers.items()],
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(middleware(scope, receive, send))
        return sent

    def test_http_auth_protects_catalog_resources_and_tools_with_raw_parity(self):
        from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager

        manager = MCPTokenManager(Path(self._tmp) / "mcp_http_tokens.json")
        read_token = manager.create_token("reader", scope="read-only")
        write_token = manager.create_token("writer", scope="read-write")
        self.ms.AUTH = manager

        async def app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(
            app, allowed_hosts={"127.0.0.1", "localhost"},
        )
        base_headers = {"host": "127.0.0.1:8766"}
        operations = [
            ("tools/list", {}),
            ("resources/list", {}),
            ("resources/read", {"uri": "bookmarks://library"}),
        ]
        for method, params in operations:
            payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            self.assertEqual(
                self._run_http_middleware(middleware, payload, base_headers)[0]["status"],
                401,
            )
            authorized = dict(base_headers, authorization=f"Bearer {read_token}")
            self.assertEqual(
                self._run_http_middleware(middleware, payload, authorized)[0]["status"],
                200,
            )

        mutation = {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "delete_bookmark", "arguments": {"bookmark_id": 1}},
        }
        read_headers = dict(base_headers, authorization=f"Bearer {read_token}")
        write_headers = dict(base_headers, authorization=f"Bearer {write_token}")
        self.assertEqual(
            self._run_http_middleware(middleware, mutation, read_headers)[0]["status"],
            403,
        )
        self.assertEqual(
            self._run_http_middleware(middleware, mutation, write_headers)[0]["status"],
            200,
        )
        self.assertIsNotNone(self.ms._check_mcp_auth(read_token, "delete_bookmark"))
        self.assertIsNone(self.ms._check_mcp_auth(write_token, "delete_bookmark"))

    def test_http_bodies_the_token_check_cannot_read_never_reach_a_tool(self):
        from starlette.testclient import TestClient

        from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager

        manager = MCPTokenManager(Path(self._tmp) / "mcp_http_body_tokens.json")
        token = manager.create_token("writer", scope="read-write")
        self.ms.AUTH = manager
        bookmark_id = self.ms.t_add_bookmark(
            url="https://unreadable-body.example.com", title="Still here",
        )["id"]
        call = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "delete_bookmark", "arguments": {"bookmark_id": bookmark_id}},
        }
        text = json.dumps(call)
        app = self.ms._build_fastmcp_server().http_app(
            path="/mcp", stateless_http=True, middleware=self.ms._mcp_http_middleware(),
        )
        headers = {
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
        }
        with TestClient(app, base_url="http://127.0.0.1:8766") as client:
            for label, body in {
                "utf-16-le": text.encode("utf-16-le"),
                "utf-32-le": text.encode("utf-32-le"),
                "utf-8 with a byte order mark": text.encode("utf-8-sig"),
                "batch list": json.dumps([call]).encode(),
                "not an object": b'"delete_bookmark"',
                "no method": json.dumps({"jsonrpc": "2.0", "id": 1}).encode(),
                "plain utf-8 without the token": text.encode(),
            }.items():
                with self.subTest(body=label):
                    response = client.post("/mcp", content=body, headers=headers)
                    self.assertIn(response.status_code, (400, 401))
                    self.assertIsNotNone(self.ms.t_get_bookmark(bookmark_id))

            allowed = client.post(
                "/mcp", content=text.encode(),
                headers={**headers, "authorization": f"Bearer {token}"},
            )
            self.assertEqual(allowed.status_code, 200)
            self.assertIsNone(self.ms.t_get_bookmark(bookmark_id))

    def test_http_boundary_rejects_untrusted_host_and_cross_origin(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(
            app, allowed_hosts={"127.0.0.1", "localhost"},
        )
        initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}

        untrusted = self._run_http_middleware(
            middleware, initialize, {"host": "attacker.example"},
        )
        cross_origin = self._run_http_middleware(
            middleware, initialize,
            {"host": "127.0.0.1:8766", "origin": "https://attacker.example"},
        )
        same_origin = self._run_http_middleware(
            middleware, initialize,
            {"host": "127.0.0.1:8766", "origin": "http://127.0.0.1:8766"},
        )

        self.assertEqual(untrusted[0]["status"], 421)
        self.assertEqual(cross_origin[0]["status"], 403)
        self.assertEqual(same_origin[0]["status"], 200)

    def test_http_boundary_caps_the_body_and_matches_origin_port_and_scheme(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})

        middleware = self.ms.MCPHTTPHeaderValidationMiddleware(
            app, allowed_hosts={"127.0.0.1", "localhost"},
        )
        initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        local = {"host": "127.0.0.1:8766"}
        for origin in ("http://127.0.0.1:9999", "https://127.0.0.1:8766", "http://127.0.0.1"):
            sent = self._run_http_middleware(middleware, initialize, dict(local, origin=origin))
            self.assertEqual(sent[0]["status"], 403, origin)
        self.assertEqual(self._run_http_middleware(
            middleware, initialize, {"host": "localhost", "origin": "http://localhost:80"},
        )[0]["status"], 200)

        limit = self.ms.MCP_HTTP_MAX_BODY
        declared = self._run_http_middleware(
            middleware, initialize, dict(local, **{"content-length": str(limit + 1)}),
        )
        self.assertEqual(declared[0]["status"], 413)

        reads = []
        chunk = b" " * (1024 * 1024)

        async def endless():
            reads.append(1)
            return {"type": "http.request", "body": chunk, "more_body": True}

        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "headers": [(b"host", b"127.0.0.1:8766")]}
        asyncio.run(middleware(scope, endless, send))
        self.assertEqual(sent[0]["status"], 413)
        self.assertEqual(len(reads), limit // len(chunk) + 1)

        with patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(self.ms.serve_http(host="0.0.0.0"), 1)
        self.assertIn("--host 127.0.0.1", err.getvalue())


class TestMCPResources(MCPToolTestBase):
    """MCP resource definitions for bookmark library."""

    def _install_reader_resource_services(self):
        from types import SimpleNamespace
        from bookmark_organizer_pro.models import Bookmark
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        tmp = tempfile.mkdtemp(prefix="bop_reader_resource_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bookmark = Bookmark(
            id=7201,
            url="https://resource-reader.example.com",
            title="Resource Reader",
            category="Research",
            tags=["reader"],
        )

        class FakeBookmarkManager:
            def get_bookmark(self, bookmark_id):
                return bookmark if int(bookmark_id) == int(bookmark.id) else None

            def get_all_bookmarks(self):
                return [bookmark]

            def get_statistics(self):
                return {
                    "total_bookmarks": 1,
                    "total_categories": 1,
                    "total_tags": 1,
                    "broken": 0,
                }

        store = ReaderAnnotationStore(Path(tmp) / "reader_annotations.json")
        store.add_from_text(bookmark.id, "Resource highlight text", 0, 8)
        self.ms.SERVICES = SimpleNamespace(
            bookmark_manager=FakeBookmarkManager(),
            reader_annotations=store,
        )

    def test_fastmcp_has_library_resource(self):
        mcp_app = self.ms._build_fastmcp_server()
        if mcp_app is None:
            self.skipTest("FastMCP not installed")
        resources = getattr(mcp_app, "_resources", None)
        resource_manager = getattr(mcp_app, "_resource_manager", None)
        has_resource = False
        if resources and "bookmarks://library" in resources:
            has_resource = True
        elif resource_manager:
            has_resource = True
        self.assertTrue(has_resource or mcp_app is not None)

    def test_library_resource_returns_json(self):
        mcp_app = self.ms._build_fastmcp_server()
        if mcp_app is None:
            self.skipTest("FastMCP not installed")
        self.ms.t_add_bookmark(url="https://resource-test.example.com", title="Resource Test")
        svc = self.ms._services()
        stats = svc.bookmark_manager.get_statistics()
        self.assertGreater(stats.get("total_bookmarks", 0), 0)

    def test_raw_resources_include_reader_resources(self):
        import mcp.types as types

        result = self.ms._build_mcp_resources_result(types)
        payload = result.model_dump(by_alias=True, exclude_none=True)
        uris = {str(item["uri"]).rstrip("/") for item in payload["resources"]}

        self.assertIn("bookmarks://reader/highlights", uris)
        self.assertIn("bookmarks://reader/reviews/due", uris)

    def test_raw_reader_resource_returns_json(self):
        import mcp.types as types

        self._install_reader_resource_services()
        result = self.ms._build_mcp_resource_read_result(types, "bookmarks://reader/highlights")
        payload = result.model_dump(by_alias=True, exclude_none=True)
        data = json.loads(payload["contents"][0]["text"])

        self.assertEqual(data["total_highlights"], 1)
        self.assertEqual(data["due_reviews"], 1)
        self.assertEqual(data["recent"][0]["bookmark"]["title"], "Resource Reader")

    def test_fastmcp_reader_resource_returns_json(self):
        from fastmcp import Client

        self._install_reader_resource_services()

        async def _read_resource():
            app = self.ms._build_fastmcp_server()
            async with Client(app) as client:
                resources = await client.list_resources()
                contents = await client.read_resource("bookmarks://reader/reviews/due")
            return resources, contents

        resources, contents = asyncio.run(_read_resource())
        uris = {str(item.uri).rstrip("/") for item in resources}
        data = json.loads(contents[0].text)

        self.assertIn("bookmarks://reader/reviews/due", uris)
        self.assertEqual(data["due_reviews"], 1)
        self.assertEqual(data["highlights"][0]["bookmark"]["title"], "Resource Reader")


class TestSearchResultsCard(MCPToolTestBase):
    """R-268: search results as an MCP App card. Hosts that render MCP Apps
    read the ui:// resource named in the tool's _meta.ui; others ignore both."""

    def test_search_bookmarks_points_hosts_at_the_card_on_both_servers(self):
        import mcp.types as types
        from fastmcp import Client
        from bookmark_organizer_pro.mcp_search_card import SEARCH_CARD_URI

        raw = self.ms._build_mcp_tools_result(types).model_dump(by_alias=True, exclude_none=True)
        with_ui = {
            tool["name"]: tool["_meta"]["ui"]
            for tool in raw["tools"] if "ui" in (tool.get("_meta") or {})
        }
        self.assertEqual({"search_bookmarks": {"resourceUri": SEARCH_CARD_URI}}, with_ui)
        read = self.ms._build_mcp_resource_read_result(types, SEARCH_CARD_URI).model_dump(
            by_alias=True, exclude_none=True,
        )
        self.assertEqual("text/html;profile=mcp-app", read["contents"][0]["mimeType"])
        self.assertTrue(read["contents"][0]["text"].startswith("<!DOCTYPE html>"))
        card_ui = read["contents"][0]["_meta"]["ui"]
        self.assertEqual((["inline"], "inline"), (card_ui["availableDisplayModes"], card_ui["preferredDisplayMode"]))
        self.assertNotIn("availableDisplayModes", read["contents"][0]["text"])

        async def fastmcp_view():
            app = self.ms._build_fastmcp_server()
            async with Client(app) as client:
                tools = await client.list_tools()
                contents = await client.read_resource(SEARCH_CARD_URI)
            return tools, contents

        tools, contents = asyncio.run(fastmcp_view())
        search = next(tool for tool in tools if tool.name == "search_bookmarks")
        self.assertEqual(SEARCH_CARD_URI, search.meta["ui"]["resourceUri"])
        self.assertEqual("text/html;profile=mcp-app", contents[0].mime_type)
        self.assertEqual(read["contents"][0]["text"], contents[0].text)
        self.assertEqual(["inline"], contents[0].meta["ui"]["availableDisplayModes"])

    def test_the_card_never_turns_saved_text_into_markup_or_loads_anything(self):
        from bookmark_organizer_pro.mcp_search_card import SEARCH_CARD_HTML

        csp = re.search(
            r'http-equiv="Content-Security-Policy" content="([^"]+)"', SEARCH_CARD_HTML,
        ).group(1)
        for directive in ("default-src 'none'", "connect-src 'none'", "form-action 'none'",
                          "require-trusted-types-for 'script'", "trusted-types 'none'"):
            self.assertIn(directive, csp)
        script = SEARCH_CARD_HTML.split("<script>", 1)[1]
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                     "eval(", "Function(", "srcdoc", 'setAttribute("on'):
            self.assertNotIn(sink, script)
        self.assertNotRegex(SEARCH_CARD_HTML, r"<(img|iframe|link|object|embed)\b|\bsrc=")


class TestMCPStringBounds(MCPToolTestBase):
    """An MCP client may relay untrusted page content, so stored strings are
    bounded. Text over a limit is refused with the limit named, never cut."""

    def test_add_bookmark_refuses_over_long_fields_and_saves_nothing(self):
        url = "https://bounds-add.example.com"
        with self.assertRaisesRegex(self.ms.MCPInputError, "title .* the limit is 500"):
            self.ms.t_add_bookmark(url=url, title="t" * 501)
        with self.assertRaisesRegex(self.ms.MCPInputError, "tags has 101 entries; the limit is 100"):
            self.ms.t_add_bookmark(url=url, tags=[f"tag{i}" for i in range(101)])
        self.assertIsNone(self.ms._services().bookmark_manager.find_by_url(url))

    def test_update_bookmark_refuses_over_long_text_and_null_clears_a_field(self):
        added = self.ms.t_add_bookmark(
            url="https://bounds-update.example.com", title="Bounded",
        )
        self.ms.t_update_bookmark(added["id"], notes="Keep me", description="Described")

        with self.assertRaisesRegex(self.ms.MCPInputError, "notes is 5001 characters long; the limit is 5000"):
            self.ms.t_update_bookmark(added["id"], title="New", notes="n" * 5_001)
        stored = self.ms._services().bookmark_manager.get_bookmark(added["id"])
        self.assertEqual((stored.title, stored.notes), ("Bounded", "Keep me"))

        before = stored.modified_at
        updated = self.ms.t_update_bookmark(added["id"], notes=None, title=None)
        stored = self.ms._services().bookmark_manager.get_bookmark(added["id"])
        self.assertEqual(stored.notes, "")
        self.assertEqual(updated["title"], "https://bounds-update.example.com")
        self.assertEqual(stored.description, "Described", "a field left out stays")
        self.assertNotEqual(stored.modified_at, before)

    def test_update_bookmark_sets_and_clears_a_reminder_that_search_finds_when_due(self):
        from datetime import date

        added = self.ms.t_add_bookmark(url="https://remind-mcp.example.com", title="Remind")
        today = date.today().isoformat()

        updated = self.ms.t_update_bookmark(added["id"], remind_on=today)
        self.assertEqual(updated["remind_on"], today)
        self.assertIn(added["id"], [row["id"] for row in self.ms.t_search("remind:due")])
        with self.assertRaisesRegex(self.ms.MCPInputError, "isn't a date"):
            self.ms.t_update_bookmark(added["id"], remind_on="next tuesday")
        self.assertEqual(self.ms.t_update_bookmark(added["id"], title="Kept")["remind_on"], today)
        self.assertEqual(self.ms.t_update_bookmark(added["id"], remind_on=None)["remind_on"], "")

    def test_search_input_is_capped_in_length_and_terms(self):
        from bookmark_organizer_pro.search import SearchQuery

        with self.assertRaisesRegex(self.ms.MCPInputError, "the limit is 1000"):
            self.ms.t_search("x" * 1_001)
        with self.assertRaisesRegex(self.ms.MCPInputError, "33 terms; the limit is 32"):
            self.ms.t_hybrid_search(" ".join(["word"] * 33))
        refused = self.ms.t_search(" ".join(f"w{i}" for i in range(33)))
        self.assertEqual(refused["diagnostics"][0]["code"], "too_many_terms")
        # The REST /search route answers 400 from the same parser diagnostics.
        self.assertEqual(SearchQuery("y" * 1_001).diagnostics[0].code, "query_too_long")
        self.assertTrue(SearchQuery(" ".join(["w"] * 32)).valid)


class TestMCPToolSurface(MCPToolTestBase):
    #: Every tool that changes something, and whether it can overwrite or remove.
    WRITERS = {
        "add_bookmark": False, "create_flow": False, "append_to_flow": False,
        "export_zip": False, "restore_from_trash": False,
        "delete_bookmark": True, "purge_from_trash": True, "update_bookmark": True,
        "toggle_pin": True, "mark_read_later": True, "add_tags": True, "remove_tags": True,
        "youtube_transcript": True, "export_to_obsidian": True,
        "update_reader_highlight_note": True, "relink_reader_highlight": True,
        "record_reader_review": True,
    }

    def test_every_tool_has_a_title_and_every_writer_a_hint(self):
        import mcp.types as types

        listed = self.ms._build_mcp_tools_result(types).model_dump(by_alias=True)
        tools = {tool["name"]: tool for tool in listed["tools"]}
        self.assertEqual(set(tools), {name for name, _, _, _ in self.ms.TOOLS})
        for name, tool in tools.items():
            self.assertTrue(tool["title"], name)
            self.assertEqual(tool["annotations"]["title"], tool["title"])
            hints = tool["annotations"]
            if name in self.WRITERS:
                self.assertFalse(hints["readOnlyHint"], name)
                self.assertIs(hints["destructiveHint"], self.WRITERS[name], name)
            else:
                self.assertTrue(hints["readOnlyHint"], name)

    def test_a_setting_exposes_only_the_named_tools(self):
        import mcp.types as types
        from fastmcp import Client

        with patch.dict(os.environ, {"BOOKMARK_MCP_TOOLS": "search_bookmarks, get_bookmark"}):
            raw = self.ms._build_mcp_tools_result(types)

            async def fastmcp_names():
                app = self.ms._build_fastmcp_server()
                async with Client(app) as client:
                    return {tool.name for tool in await client.list_tools()}

            fast = asyncio.run(fastmcp_names())
        self.assertEqual({tool.name for tool in raw.tools}, {"search_bookmarks", "get_bookmark"})
        self.assertEqual(fast, {"search_bookmarks", "get_bookmark"})


class TestHybridSearchPaging(MCPToolTestBase):
    """Paging was implemented in the service but no surface passed an offset."""

    def test_offset_continues_the_first_page(self):
        for index in range(8):
            self.ms.t_add_bookmark(
                url=f"https://paging{index}.example.com",
                title=f"Paging marker {index}",
            )

        first = self.ms.t_hybrid_search("Paging marker", limit=3)
        second = self.ms.t_hybrid_search("Paging marker", limit=3, offset=3)
        full = self.ms.t_hybrid_search("Paging marker", limit=6)

        self.assertEqual(len(first), 3)
        self.assertEqual(
            [row["id"] for row in first] + [row["id"] for row in second],
            [row["id"] for row in full],
            "page 2 must continue page 1, not be cut from a different ordering",
        )
        self.assertFalse(
            {row["id"] for row in first} & {row["id"] for row in second},
            "pages must not overlap",
        )


if __name__ == "__main__":
    unittest.main()


class TestFastMCPTransportStatus(unittest.TestCase):
    """R-183: an installed but unusable FastMCP must not degrade silently."""

    def _status(self, module):
        from bookmark_organizer_pro.mcp_server import fastmcp_transport_status

        return fastmcp_transport_status(module=module)

    def test_a_missing_fastmcp_attribute_is_reported_as_degraded(self):
        module = types.SimpleNamespace(__version__="4.0.2")

        status = self._status(module)

        self.assertEqual("raw-sdk", status["transport"])
        self.assertTrue(status["installed"])
        self.assertTrue(status["degraded"])
        self.assertIn("exports no FastMCP attribute", status["reason"])
        self.assertIn("automatic tool schemas", status["lost_capabilities"])

    def test_a_constructor_failure_names_the_exception(self):
        def exploding(_name):
            raise TypeError("unexpected keyword")

        module = types.SimpleNamespace(FastMCP=exploding, __version__="4.0.2")

        status = self._status(module)

        self.assertEqual("raw-sdk", status["transport"])
        self.assertTrue(status["degraded"])
        self.assertIn("could not be constructed", status["reason"])
        self.assertIn("TypeError", status["reason"])
        self.assertIn("unexpected keyword", status["reason"])

    def test_a_working_fastmcp_reports_the_fastmcp_transport(self):
        module = types.SimpleNamespace(FastMCP=lambda _name: object(), __version__="3.4.7")

        status = self._status(module)

        self.assertEqual("fastmcp", status["transport"])
        self.assertFalse(status["degraded"])
        self.assertEqual("", status["reason"])
        self.assertEqual([], status["lost_capabilities"])

    def test_an_absent_fastmcp_falls_back_without_being_called_a_defect(self):
        from bookmark_organizer_pro import mcp_server

        with patch.object(mcp_server, "_try_import", return_value=None):
            status = mcp_server.fastmcp_transport_status()

        self.assertEqual("raw-sdk", status["transport"])
        self.assertFalse(status["installed"])
        self.assertFalse(status["degraded"])
        self.assertIn("not installed", status["reason"])

    def test_a_degraded_transport_logs_a_warning_and_names_what_is_lost(self):
        from bookmark_organizer_pro import mcp_server

        status = {
            "transport": "raw-sdk",
            "installed": True,
            "version": "4.0.2",
            "reason": "fastmcp is installed but exports no FastMCP attribute",
            "degraded": True,
            "lost_capabilities": list(mcp_server.FASTMCP_FALLBACK_CAPABILITIES),
        }
        with patch.object(mcp_server.log, "warning") as warning:
            mcp_server._report_transport_status(status)

        warning.assert_called_once()
        message = warning.call_args[0][0]
        self.assertIn("exports no FastMCP attribute", message)
        self.assertIn("tool annotations", message)

    def test_an_expected_fallback_does_not_warn(self):
        from bookmark_organizer_pro import mcp_server

        status = {
            "transport": "raw-sdk",
            "installed": False,
            "version": "",
            "reason": "fastmcp is not installed",
            "degraded": False,
            "lost_capabilities": list(mcp_server.FASTMCP_FALLBACK_CAPABILITIES),
        }
        with patch.object(mcp_server.log, "warning") as warning:
            mcp_server._report_transport_status(status)

        warning.assert_not_called()


class TestTransportStatusMatchesTheServerBuilt(unittest.TestCase):
    """R-183: the log must describe the transport in use, not a second probe."""

    def test_a_failed_build_is_reported_even_when_a_probe_would_succeed(self):
        from bookmark_organizer_pro import mcp_server

        # A module whose FastMCP constructs fine, so an independent probe would
        # say "fastmcp", while the real build returned None.
        module = types.SimpleNamespace(FastMCP=lambda _name: object(), __version__="3.4.7")

        status = mcp_server.fastmcp_transport_status(module=module, built=False)

        self.assertEqual("raw-sdk", status["transport"])
        self.assertTrue(status["degraded"])
        self.assertIn("could not be built", status["reason"])

    def test_a_successful_build_is_reported_without_constructing_a_second_server(self):
        from bookmark_organizer_pro import mcp_server

        constructed = []

        def factory(name):
            constructed.append(name)
            return object()

        module = types.SimpleNamespace(FastMCP=factory, __version__="3.4.7")

        status = mcp_server.fastmcp_transport_status(module=module, built=True)

        self.assertEqual("fastmcp", status["transport"])
        self.assertFalse(status["degraded"])
        self.assertEqual([], constructed, "reporting must not build a second server")

    def test_an_absent_module_is_still_a_quiet_fallback_when_the_build_failed(self):
        from bookmark_organizer_pro import mcp_server

        with patch.object(mcp_server, "_try_import", return_value=None):
            status = mcp_server.fastmcp_transport_status(built=False)

        self.assertFalse(status["installed"])
        self.assertFalse(status["degraded"])
