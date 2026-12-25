"""The desktop assistant actions that change many bookmarks at once.

Each action runs on a small saved library with a stand-in AI client and a
stand-in progress dialog, then the test reads the library back from disk,
counts the saves and, where the action offers it, takes the change back with
Undo Last Assistant Action.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bookmark_organizer_pro.app_mixins import ai_categorization, ai_enrichment
from bookmark_organizer_pro.app_mixins.ai_categorization import AiCategorizationMixin
from bookmark_organizer_pro.app_mixins.ai_enrichment import AiEnrichmentMixin
from bookmark_organizer_pro.app_mixins.ai_menu_data import AiMenuDataMixin
from bookmark_organizer_pro.app_mixins.ai_support import AiSupportMixin
from bookmark_organizer_pro.app_mixins.ai_titles import AiTitleImprovementMixin
from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services import ai_snapshot


class _Dialog:
    """Stands in for LiveWorkflowDialog and runs the worker inline."""

    def __init__(self, *_args, **_kwargs):
        from bookmark_organizer_pro.services.ai_operation import AICancellationToken

        self.cancel_token = AICancellationToken()
        self.theme = SimpleNamespace(accent_primary="#89b4fa")
        self.rows = []
        self.finished = None

    def set_status(self, _text):
        pass

    def add_result(self, **row):
        self.rows.append(row)

    def signal_finish(self, summary, outcome="success"):
        self.finished = (summary, outcome)

    def close(self):
        pass

    def run(self, worker):
        worker()


class _Config:
    def get_provider(self):
        return "stand-in"

    def get_model(self):
        return "stand-in-model"

    def get_auto_create_categories(self):
        return True

    def get_suggest_tags(self):
        return True

    def get_min_confidence(self):
        return 0.5

    def get_batch_size(self):
        return 20

    def get_rate_limit(self):
        return 600

    def get_tag_vocabulary_mode(self):
        return "prefer-existing"

    def get_max_suggested_tags(self):
        return 3


class _Client:
    last_provider = "stand-in"
    last_model = "stand-in-model"

    def __init__(self, categorized=None, completion=""):
        self.categorized = categorized or []
        self.completion = completion

    def categorize_bookmarks(self, bookmarks, categories, allow_new=False, suggest_tags=True):
        wanted = {item["url"] for item in bookmarks}
        return [row for row in self.categorized if row["url"] in wanted]

    def complete(self, prompt, system="", max_tokens=0, temperature=0.0):
        return self.completion


class _App(AiSupportMixin, AiCategorizationMixin, AiEnrichmentMixin,
           AiTitleImprovementMixin, AiMenuDataMixin):
    def __init__(self, manager, client):
        self.root = None
        self.bookmark_manager = manager
        self.category_manager = manager.category_manager
        self.ai_config = _Config()
        self.client = client
        self.toasts = []

    def _get_ai_client(self):
        return self.client

    def _show_toast(self, message, kind="info"):
        self.toasts.append((str(message), kind))

    def _set_status(self, _message):
        pass

    def _post_to_ui(self, callback):
        callback()

    def _refresh_all(self):
        pass

    def _refresh_bookmark_list(self):
        pass


class AssistantBulkActionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="bop_ai_bulk_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.manager = self._manager()
        with self.manager.batch():
            self.ids = [
                self.manager.add_bookmark(Bookmark(
                    id=1, url="https://docs.python.org/3/library/asyncio.html",
                    title="asyncio", category="Uncategorized / Needs Review",
                    tags=["python"],
                )).id,
                self.manager.add_bookmark(Bookmark(
                    id=2, url="https://developer.mozilla.org/en-US/docs/Web/CSS/grid",
                    title="CSS grid", category="Uncategorized / Needs Review",
                )).id,
            ]
        self.saves = 0
        real_save = self.manager.save_bookmarks

        def counting_save():
            self.saves += 1
            return real_save()

        self.manager.save_bookmarks = counting_save
        for target in (
            patch.object(ai_snapshot, "AI_SNAPSHOTS_DIR", self.folder / "ai_snapshots"),
            patch.object(ai_categorization, "LiveWorkflowDialog", _Dialog),
            patch.object(ai_enrichment, "LiveWorkflowDialog", _Dialog),
        ):
            target.start()
            self.addCleanup(target.stop)

    def _manager(self):
        return BookmarkManager(
            CategoryManager(filepath=self.folder / "categories.json"),
            TagManager(filepath=self.folder / "tags.json"),
            filepath=self.folder / "bookmarks.json",
            storage_backend="json",
        )

    def _selected(self):
        return [self.manager.get_bookmark(bookmark_id) for bookmark_id in self.ids]

    def _saved(self, bookmark_id):
        """The record as a fresh manager reads it from disk."""
        return self._manager().get_bookmark(bookmark_id)

    def _undo(self, app):
        app._undo_last_ai_operation()
        self.assertEqual(app.toasts[-1][1], "success", app.toasts[-1][0])

    def test_categorize_saves_once_and_undo_puts_the_old_category_back(self):
        first, second = self._selected()
        client = _Client(categorized=[
            {"url": first.url, "category": "Programming", "new_category": True,
             "confidence": 0.9, "tags": ["Async"], "suggested_title": "Python asyncio docs",
             "reasoning": "The asyncio reference."},
            {"url": second.url, "category": "Design", "confidence": 0.2, "tags": ["css"]},
        ])
        app = _App(self.manager, client)

        with patch.object(ai_categorization, "create_failover_client", return_value=client):
            app._run_ai_categorization_live([first, second])

        self.assertEqual(self.saves, 1)
        saved = self._saved(first.id)
        self.assertEqual(
            (saved.category, saved.title, saved.ai_tags, saved.description),
            ("Programming", "Python asyncio docs", ["async"], "The asyncio reference."),
        )
        self.assertEqual(self._saved(second.id).category, "Uncategorized / Needs Review",
                         "a result under the confidence floor changes nothing")
        self.assertIn("Programming", self._manager().category_manager.categories)

        self._undo(app)
        restored = self._saved(first.id)
        self.assertEqual(
            (restored.category, restored.title, restored.ai_tags, restored.description),
            ("Uncategorized / Needs Review", "asyncio", [], ""),
        )

    def test_suggest_tags_adds_them_once_and_undo_takes_them_off(self):
        first, second = self._selected()
        client = _Client(categorized=[
            {"url": first.url, "tags": ["Concurrency", "python", "docs"]},
            {"url": second.url, "tags": ["layout", "mozilla"]},
        ])
        app = _App(self.manager, client)

        with patch.object(ai_enrichment, "create_failover_client", return_value=client):
            app._run_ai_tags_live([first, second])

        self.assertEqual(self.saves, 1)
        # Words from the site's own name ("docs", "python", "mozilla") are dropped.
        self.assertEqual(self._saved(first.id).tags, ["python", "concurrency"])
        self.assertEqual(self._saved(second.id).tags, ["layout"])

        self._undo(app)
        self.assertEqual(self._saved(first.id).tags, ["python"])
        self.assertEqual(self._saved(second.id).tags, [])

    def test_summaries_write_descriptions_once_and_undo_clears_them(self):
        first, second = self._selected()
        client = _Client(completion=json.dumps({"summaries": [
            {"url": first.url, "description": "Python's event loop reference."},
        ]}))
        app = _App(self.manager, client)

        app._run_ai_summaries_live([first, second])

        self.assertEqual(self.saves, 1)
        self.assertEqual(self._saved(first.id).description, "Python's event loop reference.")
        self.assertEqual(self._saved(second.id).description, "")

        self._undo(app)
        self.assertEqual(self._saved(first.id).description, "")

    def test_accepted_titles_save_once_and_undo_restores_the_old_ones(self):
        first, second = self._selected()
        app = _App(self.manager, _Client())

        applied = app._apply_title_changes([(first, "Python asyncio reference")])

        self.assertEqual((applied, self.saves), (1, 1))
        self.assertEqual(self._saved(first.id).title, "Python asyncio reference")
        self.assertEqual(self._saved(second.id).title, "CSS grid")

        self._undo(app)
        self.assertEqual(self._saved(first.id).title, "asyncio")

    def test_accept_suggested_tags_merges_once_and_undo_takes_them_off(self):
        first, _second = self._selected()
        first.ai_tags = ["async", "Python"]
        self.manager.save_bookmarks()
        self.saves = 0
        app = _App(self.manager, _Client())

        app._merge_ai_tags()

        self.assertEqual(self.saves, 1)
        self.assertEqual(self._saved(first.id).tags, ["python", "async"])
        self.assertIn(("Added 1 suggested tag to 1 bookmark", "success"), app.toasts)

        self._undo(app)
        self.assertEqual(self._saved(first.id).tags, ["python"])


if __name__ == "__main__":
    unittest.main()
