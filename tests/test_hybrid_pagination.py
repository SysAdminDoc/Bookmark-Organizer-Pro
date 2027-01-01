"""Hybrid search paging and LanceDB full-text index options."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import patch

from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.hybrid_search import HybridSearch


class _StubKeywordEngine:
    def __init__(self, ordering):
        self.ordering = ordering

    def search(self, bookmarks, query):
        lookup = {b.id: b for b in bookmarks}
        return [(lookup[bid], 1.0 - index * 0.01)
                for index, bid in enumerate(self.ordering) if bid in lookup]


class _StubVectorStore:
    def __init__(self, semantic=(), fts=()):
        self.semantic = list(semantic)
        self.fts = list(fts)
        self.fts_calls: List[Dict[str, Any]] = []

    def search(self, query, k=50):
        return [{"bookmark_id": bid, "text": f"snippet {bid}"} for bid in self.semantic[:k]]

    def fts_search(self, query, k=50, offset=0):
        self.fts_calls.append({"k": k, "offset": offset})
        return self.fts[offset:offset + k]


def _bookmarks(count):
    return [Bookmark(id=i, url=f"https://page{i}.test/", title=f"Page {i}") for i in range(count)]


class TestHybridPagination(unittest.TestCase):
    def _service(self, ids, semantic=None, fts=None):
        service = HybridSearch.__new__(HybridSearch)
        service.keyword_engine = _StubKeywordEngine(ids)
        service.vector_store = _StubVectorStore(
            semantic if semantic is not None else ids,
            fts if fts is not None else ids,
        )
        return service

    def test_pages_do_not_overlap_or_skip(self):
        bookmarks = _bookmarks(20)
        ids = [b.id for b in bookmarks]
        service = self._service(ids)

        first = service.search(bookmarks, "query", limit=5)
        second = service.search(bookmarks, "query", limit=5, offset=5)
        third = service.search(bookmarks, "query", limit=5, offset=10)

        first_ids = [r.bookmark.id for r in first]
        second_ids = [r.bookmark.id for r in second]
        third_ids = [r.bookmark.id for r in third]

        self.assertEqual(len(first_ids), 5)
        self.assertEqual(len(second_ids), 5)
        self.assertEqual(set(first_ids) & set(second_ids), set())
        self.assertEqual(set(second_ids) & set(third_ids), set())

        combined = service.search(bookmarks, "query", limit=15)
        self.assertEqual(first_ids + second_ids + third_ids,
                         [r.bookmark.id for r in combined])

    def test_offset_past_the_end_returns_nothing(self):
        bookmarks = _bookmarks(6)
        service = self._service([b.id for b in bookmarks])
        self.assertEqual(service.search(bookmarks, "query", limit=5, offset=99), [])

    def test_keyword_only_path_also_pages(self):
        bookmarks = _bookmarks(10)
        ids = [b.id for b in bookmarks]
        service = self._service(ids, semantic=[], fts=[])

        first = [r.bookmark.id for r in service.search(bookmarks, "query", limit=3)]
        second = [r.bookmark.id for r in service.search(bookmarks, "query", limit=3, offset=3)]

        self.assertEqual(first, ids[:3])
        self.assertEqual(second, ids[3:6])

    def test_zero_and_negative_offsets_behave_like_the_first_page(self):
        bookmarks = _bookmarks(8)
        service = self._service([b.id for b in bookmarks])

        base = [r.bookmark.id for r in service.search(bookmarks, "query", limit=4)]
        for offset in (0, -5, None):
            with self.subTest(offset=offset):
                page = [r.bookmark.id for r in
                        service.search(bookmarks, "query", limit=4, offset=offset)]
                self.assertEqual(page, base)


class _RecordingVectorStore(_StubVectorStore):
    def __init__(self, semantic=(), fts=()):
        super().__init__(semantic, fts)
        self.queries: List[tuple] = []

    def search(self, query, k=50):
        self.queries.append(("semantic", query))
        return super().search(query, k)

    def fts_search(self, query, k=50, offset=0):
        self.queries.append(("fts", query))
        return super().fts_search(query, k, offset)


class TestHybridFilters(unittest.TestCase):
    """Results found by meaning still have to pass the query's filters."""

    def setUp(self):
        self.bookmarks = [
            Bookmark(id=1, url="https://a.test/", title="Docker networking", tags=["python"]),
            Bookmark(id=2, url="https://b.test/", title="Docker volumes"),
            Bookmark(id=3, url="https://c.test/", title="Container basics", tags=["python"]),
        ]

    def test_filters_and_exclusions_hold_for_semantic_and_full_text_hits(self):
        store = _RecordingVectorStore(semantic=[2, 3, 1], fts=[2])
        results = HybridSearch(store).search(self.bookmarks, "tag:python docker")
        self.assertEqual({r.bookmark.id for r in results}, {1, 3})
        # Only the plain words are matched by meaning; the filter never reaches
        # the embedding or LanceDB's query parser.
        self.assertEqual(store.queries, [("semantic", "docker"), ("fts", "docker")])

        store = _RecordingVectorStore(semantic=[2, 1], fts=[])
        results = HybridSearch(store).search(self.bookmarks, "docker -volumes")
        self.assertEqual([r.bookmark.id for r in results], [1])

    def test_a_query_of_filters_alone_stays_keyword_only(self):
        store = _RecordingVectorStore(semantic=[2], fts=[2])
        results = HybridSearch(store).search(self.bookmarks, "tag:python")
        self.assertEqual({r.bookmark.id for r in results}, {1, 3})
        self.assertEqual(store.queries, [])


class _FakeSearch:
    def __init__(self, rows, supports_offset=True):
        self.rows = rows
        self.supports_offset = supports_offset
        self._limit = len(rows)
        self._offset = 0

    def limit(self, value):
        self._limit = value
        return self

    def offset(self, value):
        if not self.supports_offset:
            raise AttributeError("offset is unsupported in this build")
        self._offset = value
        return self

    def to_list(self):
        return self.rows[self._offset:self._offset + self._limit]


class _FakeTable:
    def __init__(self, rows, supports_offset=True, supports_options=True):
        self.rows = rows
        self.supports_offset = supports_offset
        self.supports_options = supports_options
        self.index_calls: List[Dict[str, Any]] = []

    def create_fts_index(self, column, **kwargs):
        if not self.supports_options and set(kwargs) - {"replace"}:
            raise TypeError("unexpected keyword argument")
        self.index_calls.append({"column": column, **kwargs})

    def search(self, query, query_type="fts"):
        return _FakeSearch(self.rows, self.supports_offset)


class TestFtsIndexOptions(unittest.TestCase):
    def _store(self, table):
        from bookmark_organizer_pro.services.vector_store import VectorStore

        store = VectorStore.__new__(VectorStore)
        store.fts_language = "English"
        store.fts_remove_stop_words = True
        store.fts_ascii_folding = True
        store._fts_indexed = False
        return store, table

    def test_index_is_built_with_stop_word_and_folding_options(self):
        table = _FakeTable(rows=[])
        store, table = self._store(table)
        store._create_fts_index(table)

        self.assertEqual(len(table.index_calls), 1)
        call = table.index_calls[0]
        self.assertTrue(call["replace"])
        self.assertTrue(call["remove_stop_words"])
        self.assertEqual(call["language"], "English")
        self.assertTrue(call["ascii_folding"])

    def test_a_rejected_option_never_falls_back_to_other_analyzers(self):
        table = _FakeTable(rows=[], supports_options=False)
        store, table = self._store(table)
        with self.assertRaises(TypeError):
            store._create_fts_index(table)

        self.assertEqual(table.index_calls, [])

    def test_stop_word_removal_can_be_disabled(self):
        table = _FakeTable(rows=[])
        store, table = self._store(table)
        store.fts_remove_stop_words = False
        store._create_fts_index(table)

        # LanceDB removes stop words unless told not to, so False is passed.
        self.assertIs(table.index_calls[0]["remove_stop_words"], False)


class _ConstantEmbedder:
    available = True
    backend = "fake"
    dim = 2
    identity = {
        "schema_version": 1, "id": "fake:fts", "backend": "fake",
        "model": "fts", "revision": "1", "dimension": 2,
    }

    @staticmethod
    def embed(texts):
        return [[1.0, 0.0] for _text in texts]

    @staticmethod
    def embed_one(_text):
        return [1.0, 0.0]


@unittest.skipUnless(importlib.util.find_spec("lancedb"), "LanceDB is not installed")
class TestKeywordProfiles(unittest.TestCase):
    """Real LanceDB keyword indexes built from each analyzer profile."""

    DOCS = {
        1: "The runners were running quickly through the park",
        2: "Café crème recipes from a Parisian bistro",
        3: "東京タワーの夜景がとても綺麗でした",
        4: "北京烤鸭是一道著名的中国菜",
        5: "Visit https://example.com/東京/guide for the travel guide",
        6: "def getUserName(user_id): return fetch_user_name(user_id)",
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.model_home = self.root / "models"
        self.model_home.mkdir()
        env = patch.dict(os.environ, {"LANCE_LANGUAGE_MODEL_HOME": str(self.model_home)})
        env.start()
        self.addCleanup(env.stop)

    def _store(self, **kwargs):
        from bookmark_organizer_pro.services.vector_store import VectorStore

        return VectorStore(_ConstantEmbedder(), store_dir=self.root / "embeddings", **kwargs)

    def _filled_store(self):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService

        store = self._store()
        self.assertEqual(store.backend, "lancedb")
        for bookmark_id, text in self.DOCS.items():
            self.assertTrue(store.upsert_bookmark(bookmark_id, EmbeddingService.chunk_text(text)))
        return store

    def _manifest(self):
        return json.loads((self.root / "embeddings" / "vector-index-manifest.json").read_text(encoding="utf-8"))

    def _tables(self):
        return sorted(path.stem for path in (self.root / "embeddings" / "lancedb").glob("*.lance"))

    def test_auto_finds_accented_cjk_url_and_identifier_text_and_keeps_english(self):
        from bookmark_organizer_pro.services.vector_store import FTS_ANALYZER_VERSION

        store = self._filled_store()
        expected = {
            "cafe": [2], "café": [2], "北京": [4], "烤鸭": [4], "タワー": [3],
            "example.com": [5], "getUserName": [6], "user_name": [6],
        }
        for query, ids in expected.items():
            with self.subTest(query=query):
                self.assertEqual(store.fts_search(query), ids)
        self.assertEqual(sorted(store.fts_search("東京")), [3, 5])
        recorded = self._manifest()["contract"]["fts"]
        self.assertEqual(recorded["profile"], "auto")
        self.assertEqual(recorded["analyzer_version"], FTS_ANALYZER_VERSION)
        self.assertEqual(recorded["analyzer"]["base_tokenizer"], "icu/split")

        english = ["run", "running", "quickly", "the", "recipes", "travel guide", "fetch"]
        auto = {query: store.fts_search(query) for query in english}
        self.assertTrue(store.rebuild_fts("latin")["ok"])
        latin = {query: store.fts_search(query) for query in english}
        self.assertEqual(auto, latin)
        self.assertEqual(auto["run"], [1])
        self.assertEqual(auto["the"], [])

    def test_profile_change_switches_generation_only_after_validation(self):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService

        store = self._filled_store()
        self.assertEqual(store.fts_search("username"), [])
        first = self._manifest()

        switched = store.rebuild_fts("ngram")
        self.assertTrue(switched["ok"])
        after = self._manifest()
        self.assertNotEqual(after["generation_id"], first["generation_id"])
        self.assertNotEqual(after["table_name"], first["table_name"])
        self.assertEqual(after["sources"], first["sources"])
        self.assertEqual(after["contract"]["fts"]["profile"], "ngram")
        self.assertEqual(store.fts_search("username")[0], 6)

        # Another process keeps the stored profile and its generation.
        other = self._store()
        self.assertEqual(other.fts_search("username")[0], 6)
        self.assertEqual(self._manifest()["generation_id"], after["generation_id"])

        # A new bookmark refreshes the same analyzer's index in place.
        other.upsert_bookmark(7, EmbeddingService.chunk_text("Zebra crossing database"))
        self.assertEqual(other.fts_search("zebra")[0], 7)
        refreshed = self._manifest()
        self.assertEqual(refreshed["contract"]["fts"]["built"]["source_set_digest"], refreshed["source_set_digest"])

        with patch.object(type(other), "_validate_fts_table", side_effect=RuntimeError("bad index")):
            failed = other.rebuild_fts("latin")
        self.assertEqual((failed["ok"], failed["reason"]), (False, "build_failed"))
        kept = self._manifest()
        self.assertEqual(kept["generation_id"], after["generation_id"])
        self.assertEqual(kept["contract"]["fts"]["profile"], "ngram")
        self.assertEqual(other.fts_search("zebra")[0], 7)

    def test_search_answers_from_the_old_index_while_a_new_profile_builds(self):
        from bookmark_organizer_pro.services.vector_store import VectorStore

        store = self._filled_store()
        self.assertEqual(store.fts_search("username"), [])
        before = self._manifest()
        building, release = threading.Event(), threading.Event()
        real_validate = VectorStore._validate_fts_table

        def slow_validate(table, expected_rows):
            real_validate(table, expected_rows)
            if threading.current_thread().name == "keyword-rebuild":
                building.set()
                release.wait(30)

        result = {}
        with patch.object(VectorStore, "_validate_fts_table", staticmethod(slow_validate)):
            worker = threading.Thread(
                target=lambda: result.update(store.rebuild_fts("ngram")), name="keyword-rebuild")
            worker.start()
            try:
                self.assertTrue(building.wait(30))
                # The same store answers from its Auto index while N-gram builds.
                self.assertEqual(store.fts_search("run"), [1])
                self.assertEqual(store.fts_search("username"), [])
                self.assertEqual(self._manifest()["generation_id"], before["generation_id"])
            finally:
                release.set()
                worker.join(30)

        self.assertTrue(result["ok"])
        self.assertEqual(store.fts_search("username")[0], 6)
        self.assertEqual(self._manifest()["contract"]["fts"]["profile"], "ngram")

    def test_model_backed_profiles_report_unavailable_and_never_download(self):
        from bookmark_organizer_pro.services.vector_store import fts_profile_availability

        for profile in ("chinese", "japanese"):
            self.assertEqual(fts_profile_availability(profile), (False, "model_missing"))
        store = self._filled_store()
        store.fts_search("guide")
        before = self._manifest()

        self.assertEqual(store.rebuild_fts("chinese")["reason"], "model_missing")
        requested = self._store(fts_profile="japanese")
        self.assertEqual(requested.fts_search("guide"), [])
        self.assertEqual(requested.diagnostics, ("fts_profile_model_missing",))
        self.assertEqual(requested.index_status()["keyword_index"]["state"], "unavailable")
        self.assertEqual(self._manifest(), before)
        self.assertEqual(list(self.model_home.iterdir()), [])

    def test_replaced_generations_are_dropped_and_a_stale_store_follows_the_switch(self):
        from bookmark_organizer_pro.services import vector_store
        from bookmark_organizer_pro.services.library_doctor import _vector_index_state

        store = self._filled_store()
        stale = self._store()  # keeps the Auto manifest it read, like the chat service
        self.assertEqual(stale.fts_search("run"), [1])
        self.assertTrue(store.rebuild_fts("ngram")["ok"])
        self.assertTrue(store.rebuild_fts("latin")["ok"])
        active = self._manifest()["table_name"]
        self.assertEqual(len(self._tables()), 3)

        # A reopen right after the switch leaves searches already running alone.
        self._store()
        self.assertEqual(len(self._tables()), 3)
        before = _vector_index_state(self.root, len(self.DOCS))
        self.assertGreater(before["reclaimable_bytes"], 0)
        self.assertIn("Old copies of the search index left by earlier switches: 2", before["note"])

        with patch.object(vector_store, "RETIRED_TABLE_GRACE_SECONDS", 0):
            self._store()
        self.assertEqual(self._tables(), [active])
        self.assertNotIn("retired_tables", self._manifest())
        self.assertEqual(_vector_index_state(self.root, len(self.DOCS))["reclaimable_bytes"], 0)

        # The store still holding the Auto manifest reloads instead of failing.
        self.assertEqual(stale.fts_search("run"), [1])
        self.assertEqual(stale.diagnostics, ())
        self.assertEqual(stale.index_status()["keyword_index"]["profile"], "latin")


class TestLeftoverIndexTables(unittest.TestCase):
    """Which index tables the cleanup at store open may drop."""

    def test_only_replaced_and_long_idle_generation_tables_are_listed(self):
        from bookmark_organizer_pro.services.vector_store import leftover_index_tables

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            store_dir = Path(name)
            now = time.time()
            names = {
                "active": "bookmarks_" + "a" * 16, "retired": "bookmarks_" + "b" * 16,
                "just_retired": "bookmarks_" + "c" * 16, "crashed": "bookmarks_" + "d" * 16,
                "building": "bookmarks_" + "e" * 16, "legacy": "bookmarks",
            }
            for key, table in names.items():
                data = store_dir / "lancedb" / f"{table}.lance" / "data" / "part.lance"
                data.parent.mkdir(parents=True)
                data.write_bytes(b"x" * 100)
                if key != "building":
                    os.utime(data, (now - 2 * 86_400, now - 2 * 86_400))
            models = store_dir / "models" / "bookmarks_ffffffffffffffff.lance"
            models.mkdir(parents=True)
            manifest = {
                "table_name": names["active"],
                "retired_tables": [
                    {"table_name": names["retired"], "retired_at": "2026-01-01T00:00:00+00:00"},
                    {"table_name": names["just_retired"],
                     "retired_at": datetime.now(timezone.utc).isoformat()},
                ],
            }

            found = {entry["table_name"]: entry for entry in leftover_index_tables(store_dir, manifest, now=now)}

        self.assertEqual(
            {table: (entry["reason"], entry["ready"], entry["bytes"]) for table, entry in found.items()},
            {
                names["retired"]: ("retired", True, 100),
                names["just_retired"]: ("retired", False, 100),
                names["crashed"]: ("orphan", True, 100),
            },
        )


class _StandInRoot:
    """Collects after() callbacks so a test runs the Tk side by hand."""

    def __init__(self):
        self.pending = []

    def after(self, _ms, callback, *args):
        self.pending.append((callback, args))
        return f"after#{len(self.pending)}"

    def after_cancel(self, _after_id):
        pass

    def pump(self):
        ready, self.pending = self.pending, []
        for callback, args in ready:
            callback(*args)


class _Var:
    def __init__(self):
        self.value = ""

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _Widget(dict):
    def configure(self, **options):
        self.update(options)


class TestKeywordProfilePicker(unittest.TestCase):
    """The Assistant Settings section that switches keyword search profiles."""

    def setUp(self):
        models = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(models.cleanup)
        env = patch.dict(os.environ, {"LANCE_LANGUAGE_MODEL_HOME": models.name})
        env.start()
        self.addCleanup(env.stop)

    def _app(self, store):
        from bookmark_organizer_pro.app_mixins.keyword_search_settings import KeywordSearchSettingsMixin
        from bookmark_organizer_pro.ui.infrastructure import NonBlockingTaskRunner, TkEventDispatcher

        class Harness(KeywordSearchSettingsMixin):
            def __init__(self):
                self.root = _StandInRoot()
                self.task_runner = NonBlockingTaskRunner(self.root, dispatcher=TkEventDispatcher(self.root))
                self.statuses, self.toasts = [], []

            def _keyword_search_store(self):
                return store

            def _set_status(self, message):
                self.statuses.append(message)

            def _show_toast(self, message, style="info"):
                self.toasts.append((message, style))

            def run_until(self, done):
                for _ in range(250):
                    self.root.pump()
                    if done():
                        return
                    time.sleep(0.02)
                raise AssertionError("the worker never reported back")

        app = Harness()
        self.addCleanup(app.task_runner.shutdown)
        return app

    def test_every_profile_is_listed_and_a_pick_rebuilds_on_a_worker(self):
        from bookmark_organizer_pro.app_mixins.keyword_search_settings import KeywordProfilePicker
        from bookmark_organizer_pro.services.vector_store import FTS_PROFILE_NAMES

        release = threading.Event()
        calls = []

        class Store:
            def fts_status(self):
                return {"profile": "auto", "state": "ready"}

            def rebuild_fts(self, profile):
                calls.append(profile)
                release.wait(10)
                ok = profile == "latin"
                return {"ok": ok, "profile": profile, "reason": "" if ok else "build_failed"}

        app = self._app(Store())
        variable, note = _Var(), _Widget()
        rows = {name: (_Widget(), _Widget()) for name in FTS_PROFILE_NAMES}
        picker = KeywordProfilePicker(
            variable, rows, note, SimpleNamespace(accent_warning="amber", text_muted="grey"))
        picker.render()
        self.assertEqual({radio["state"] for radio, _detail in rows.values()}, {"disabled"})

        app._start_keyword_picker(picker)
        app.run_until(lambda: picker.state)
        self.assertEqual(variable.get(), "auto")
        self.assertEqual(
            {name: radio["state"] for name, (radio, _detail) in rows.items()},
            {"auto": "normal", "latin": "normal", "icu": "normal",
             "chinese": "disabled", "japanese": "disabled", "ngram": "normal"},
        )
        self.assertIn("jieba/default tokenizer model", rows["chinese"][1]["text"])
        self.assertIn("uses the Auto profile", note["text"])

        variable.set("chinese")
        picker.pick()
        self.assertEqual((variable.get(), calls), ("auto", []))

        variable.set("latin")
        picker.pick()  # returns while the rebuild is still waiting
        self.assertEqual({radio["state"] for radio, _detail in rows.values()}, {"disabled"})
        self.assertIn("Building the Latin keyword index", note["text"])
        self.assertIn("Building the Latin keyword index", app.statuses[-1])
        self.assertEqual(app.toasts, [])
        release.set()
        app.run_until(lambda: app.toasts)
        self.assertEqual(calls, ["latin"])
        self.assertEqual(app.toasts, [("Keyword search now uses the Latin profile.", "success")])
        self.assertEqual((picker.current, rows["auto"][0]["state"]), ("latin", "normal"))

        variable.set("ngram")
        picker.pick()
        app.run_until(lambda: len(app.toasts) == 2)
        message, style = app.toasts[-1]
        self.assertEqual(style, "error")
        self.assertIn("keeps using the one it had", message)
        self.assertEqual((variable.get(), picker.current), ("latin", "latin"))


if __name__ == "__main__":
    unittest.main()
