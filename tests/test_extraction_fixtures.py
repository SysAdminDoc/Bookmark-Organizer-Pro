"""Content-extraction regression fixtures.

trafilatura's extraction changes between releases (2.2.0 was an explicit
"better recall" overhaul), and a silent regression there degrades reader view,
content search, and embeddings at once without failing anything else. These
fixtures pin the properties the app actually depends on for representative page
shapes, rather than exact strings, so a bump is verifiable but ordinary wording
changes upstream do not produce false alarms.
"""

from __future__ import annotations

import unittest

import tempfile
from pathlib import Path
from unittest.mock import patch

from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services import ingest
from bookmark_organizer_pro.services.ingest import ContentIngestor, _bs4_fallback, _trafilatura_extract
from bookmark_organizer_pro.services.job_ledger import JobLedger
from bookmark_organizer_pro.services.processing_timeline import ProcessingTimelineService
from bookmark_organizer_pro.services.reader_suitability import READER_SUITABILITY_KEY

ARTICLE = """<!doctype html>
<html><head>
<title>Growing tomatoes in containers</title>
<meta name="description" content="A short guide to container tomatoes.">
</head><body>
<nav><ul><li><a href="/">Home</a></li><li><a href="/about">About</a></li></ul></nav>
<article>
<h1>Growing tomatoes in containers</h1>
<p>Tomatoes grown in pots need more water than tomatoes in the ground, because
the soil volume is small and dries out quickly in full sun.</p>
<p>Choose a container of at least twenty litres. Smaller pots force daily
watering and still produce a stressed plant with split fruit.</p>
</article>
<footer><p>We use cookies to improve your experience. Accept all cookies.</p></footer>
</body></html>
"""

NEWS = """<!doctype html>
<html><head><title>Council approves the harbour plan</title></head><body>
<div class="ad">Sponsored: buy boats now</div>
<main><h1>Council approves the harbour plan</h1>
<p>The council voted on Tuesday to approve the harbour redevelopment, ending a
two year consultation.</p>
<p>Work begins in spring and the eastern slipway stays open throughout.</p>
</main>
<aside>Related: five more stories you might like</aside>
</body></html>
"""

DOCS = """<!doctype html>
<html><head><title>API reference: list_bookmarks</title></head><body>
<main><h1>list_bookmarks</h1>
<p>Return every bookmark visible to the caller.</p>
<pre><code>result = client.list_bookmarks(limit=50)
for bookmark in result.items:
    print(bookmark.url)</code></pre>
<table><tr><th>Parameter</th><th>Meaning</th></tr>
<tr><td>limit</td><td>Maximum rows returned</td></tr></table>
</main></body></html>
"""

FORUM = """<!doctype html>
<html><head><title>Why does my import stall at 90 percent?</title></head><body>
<div class="post"><p>My import stalls near the end every time. Is that normal?</p></div>
<div class="post"><p>It is usually the favicon fetch, not the import. Turn off
icon fetching and the last step finishes immediately.</p></div>
<div class="post"><p>That fixed it, thank you.</p></div>
</body></html>
"""

MINIMAL = """<!doctype html>
<html><head><title>Just a link page</title></head>
<body><p>Short note.</p></body></html>
"""

FIXTURES = {
    "article": (ARTICLE, "https://garden.test/tomatoes", ["twenty litres", "dries out"], ["Sponsored", "Accept all cookies"]),
    "news": (NEWS, "https://news.test/harbour", ["harbour redevelopment", "eastern slipway"], ["Sponsored: buy boats"]),
    # Code blocks survive; table cells do NOT with trafilatura 2.1.0. If a
    # future bump starts preserving tables this expectation should be widened
    # rather than the table dropped from the fixture.
    "docs": (DOCS, "https://docs.test/api", ["list_bookmarks", "Return every bookmark"], []),
    "forum": (FORUM, "https://forum.test/thread/1", ["favicon fetch", "stalls near the end"], []),
    "minimal": (MINIMAL, "https://notes.test/short", ["Short note"], []),
}


# Every paragraph differs, since the extractor drops repeated ones.
PARAGRAPHS = "".join(
    f"<p>In week {n}, error {400 + n} pages and cookie policy banners were easy to mistake for "
    f"articles, so Fortune 500 case study {n} describes how the team measured structure instead.</p>"
    for n in range(1, 9)
)
LONG_ARTICLE = f"""<!doctype html><html><head><title>Structure over wording</title></head><body>
<form><input type="text" name="user"><input type="password" name="pass"></form>
<article><h1>Structure over wording</h1>{PARAGRAPHS}</article>
</body></html>"""
INDEX = "<!doctype html><html><head><title>Latest</title></head><body><main><h1>Latest</h1><ul>" + "".join(
    f'<li><a href="/story/{n}">Regional headline number {n} about the harbour and the council vote</a></li>'
    for n in range(40)
) + "</ul></main></body></html>"
LOGIN = """<!doctype html><html><head><title>Members</title></head><body><main>
<h1>Welcome back</h1><p>Use your account to keep reading the story you picked.</p>
<form><label>Email <input type="email"></label><label>Password <input type="password"></label>
<button>Continue</button></form></main></body></html>"""
MEDIA = """<!doctype html><html><head><title>Harbour flyover</title>
<meta property="og:type" content="video.other"></head><body><main>
<video src="/flyover.mp4"></video><p>A short flight over the harbour at dawn.</p></main></body></html>"""
EMPTY = "<!doctype html><html><head><title>App</title></head><body><div id='root'></div></body></html>"


class TestReaderSuitability(unittest.TestCase):
    """Extraction records what Reader View can honestly say about a page."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        store = patch.object(ingest, "EXTRACTED_DIR", self.root / "extracted")
        store.start()
        self.addCleanup(store.stop)
        self.ledger = JobLedger(self.root / "job_ledger.json")
        self.ingestor = ContentIngestor(templates=[], job_ledger=self.ledger)
        self.bookmark = Bookmark(id=7, url="https://news.example/story", title="Story")

    def _capture(self, html):
        with patch.object(ingest, "_fetch_html", return_value=html):
            result = self.ingestor.ingest_bookmark(self.bookmark)
        result.apply_to(self.bookmark)
        return result

    def test_page_shapes_get_a_stable_state_and_reason(self):
        expected = {
            "article": (LONG_ARTICLE, "suitable", "readable"),
            "brief article": (ARTICLE, "marginal", "short"),
            "index": (INDEX, "unsuitable", "mostly_links"),
            "login": (LOGIN, "unsuitable", "sign_in"),
            "media": (MEDIA, "unsuitable", "media"),
            "empty": (EMPTY, "failed", "no_text"),
            "offline": (None, "failed", "fetch_failed"),
        }
        for extractor in ("installed", "fallback"):
            for name, (html, state, reason) in expected.items():
                with self.subTest(name, extractor=extractor):
                    self.bookmark = Bookmark(id=7, url="https://news.example/story", title="Story")
                    with patch.object(
                        ingest, "_trafilatura_extract",
                        _trafilatura_extract if extractor == "installed" else lambda *_args: None,
                    ):
                        self._capture(html)
                    stored = self.bookmark.custom_data[READER_SUITABILITY_KEY]
                    self.assertEqual((stored["state"], stored["reason"]), (state, reason))
                    self.assertLess(len(str(stored)), 200)

    def test_recapture_changes_the_verdict_and_the_timeline_does_not_claim_success(self):
        timeline = ProcessingTimelineService(data_dir=self.root, job_ledger=self.ledger)

        # A sign-in page is never stored as the article. The ingest event says why.
        self._capture(LOGIN)
        events = {event.operation: event for event in timeline.list_events(self.bookmark)}
        self.assertEqual((events["ingest"].state, events["ingest"].reader_reason), ("unsuitable", "sign_in"))
        self.assertNotIn("extraction", events)
        self.assertEqual(self.bookmark.extracted_text_path, "")

        self._capture(LONG_ARTICLE)
        self.assertEqual(self.bookmark.custom_data[READER_SUITABILITY_KEY]["state"], "suitable")
        events = {event.operation: event for event in timeline.list_events(self.bookmark)}
        self.assertEqual(events["extraction"].state, "success")
        self.assertEqual(
            timeline.diagnostics()["reader_suitability"],
            {"suitable": 1, "marginal": 0, "unsuitable": 0, "failed": 0},
        )

        # A failed recapture leaves the text saved earlier, and its verdict, alone.
        self.assertFalse(self._capture(None).success)
        self.assertEqual(self.bookmark.custom_data[READER_SUITABILITY_KEY]["state"], "suitable")


BOT_CHECK = """<!doctype html><html><head><title>Just a moment...</title></head><body>
<p>Checking your browser before accessing the site.</p></body></html>"""

# The wording of Anubis's own page (lib/localization/locales/en.json).
ANUBIS = """<!doctype html><html><head><title>Making sure you&#39;re not a bot!</title></head><body>
<h1>Making sure you&#39;re not a bot!</h1><p>Loading...</p>
<p>Please wait a moment while we ensure the security of your connection.</p>
<p>Sadly, you must enable JavaScript to get past this challenge.</p></body></html>"""


class _Reply:
    def __init__(self, status, body="", location=""):
        self.status_code = status
        self.headers = {"content-type": "text/html; charset=utf-8"}
        if location:
            self.headers["Location"] = location
        self.encoding = "utf-8"
        self._body = body.encode("utf-8")

    def iter_content(self, chunk_size=1):
        yield self._body

    def close(self):
        pass


class TestRefusedCaptures(unittest.TestCase):
    """An error page or a wall never replaces a page copy or reader text."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bookmark = Bookmark(id=7, url="https://news.example/story", title="Story")

    def test_an_anubis_challenge_is_a_bot_check(self):
        from bookmark_organizer_pro.services.reader_suitability import refused_capture

        self.assertEqual(refused_capture(200, ANUBIS), "bot_check")
        article = LONG_ARTICLE.replace(
            "<title>Structure over wording</title>",
            "<title>Making sure you're not a bot: how Anubis decides who gets in</title>",
        )
        self.assertEqual(refused_capture(200, article), "")

    def test_a_recapture_that_hits_an_error_or_a_wall_keeps_the_saved_copy(self):
        from bookmark_organizer_pro.services.snapshot import SnapshotArchiver, SnapshotFailureStore
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

        snapshots = self.root / "snapshots"
        archiver = SnapshotArchiver(
            snapshots, failure_store=SnapshotFailureStore(self.root / "failures.json"),
            job_ledger=JobLedger(self.root / "jobs.json"),
            history_store=SnapshotHistoryStore(snapshots),
        )
        served = {}

        def browser(_url, out_path):
            out_path.write_text(served["html"], encoding="utf-8")
            archiver._last_provenance = {
                "resolved_url": self.bookmark.url, "status_code": served["status"],
                "mime_type": "text/html", "artifact_path": str(out_path),
            }
            return True, str(out_path)

        for name in ("_snapshot_monolith", "_snapshot_singlefile", "_snapshot_python"):
            setattr(archiver, name, lambda *_args: (False, "missing"))
        archiver._snapshot_playwright = browser
        # The stand-in host never resolves, and no test looks it up.
        allow = patch.object(type(archiver.egress_policy), "check_url",
                             staticmethod(lambda _url: (True, "")))
        allow.start()
        self.addCleanup(allow.stop)

        served.update(html=LONG_ARTICLE, status=200)
        self.assertTrue(archiver.snapshot(self.bookmark)[0])
        saved = Path(self.bookmark.snapshot_path).read_text(encoding="utf-8")

        for html, status, reason in ((LONG_ARTICLE, 404, "HTTP 404"), (LONG_ARTICLE, 503, "HTTP 503"),
                                     (BOT_CHECK, 200, "bot check"), (LOGIN, 200, "sign in")):
            with self.subTest(reason):
                served.update(html=html, status=status)
                ok, error = archiver.snapshot(self.bookmark)
                self.assertFalse(ok)
                self.assertIn(reason, error)
                self.assertEqual(Path(self.bookmark.snapshot_path).read_text(encoding="utf-8"), saved)
                failure = archiver.failure_store.get_for_bookmark(self.bookmark)
                self.assertIn(reason, failure.error)
                self.assertTrue(failure.retry_eligible)
        self.assertEqual(len(archiver.history_store.list_versions(self.bookmark.id)), 1)

        # Reader extraction turns the same wall away and keeps the text it had.
        ingestor = ContentIngestor(templates=[], job_ledger=JobLedger(self.root / "jobs.json"))
        with patch.object(ingest, "EXTRACTED_DIR", self.root / "extracted"):
            with patch.object(ingest, "_fetch_html", return_value=LONG_ARTICLE):
                ingestor.ingest_bookmark(self.bookmark).apply_to(self.bookmark)
            with patch.object(ingest, "_fetch_html", return_value=BOT_CHECK):
                walled = ingestor.ingest_bookmark(self.bookmark)
        walled.apply_to(self.bookmark)
        self.assertEqual((walled.suitability.reason, walled.extracted_path), ("bot_check", ""))
        self.assertIn("Structure over wording", Path(self.bookmark.extracted_text_path).read_text(encoding="utf-8"))
        self.assertEqual(self.bookmark.custom_data[READER_SUITABILITY_KEY]["state"], "suitable")

    def test_reader_fetch_follows_relative_hops_and_refuses_error_replies(self):
        from bookmark_organizer_pro.services.egress import public_egress
        from bookmark_organizer_pro.url_utils import URLUtilities

        replies = {
            "https://a.example/start": _Reply(302, location="/step"),
            "https://a.example/step": _Reply(301, location="https://b.example/one/"),
            "https://b.example/one/": _Reply(302, location="two"),
            "https://b.example/one/two": _Reply(200, LONG_ARTICLE),
            "https://a.example/gone": _Reply(404, ARTICLE),
        }
        with patch.object(URLUtilities, "_is_safe_url", lambda _url: True), \
                patch.object(public_egress, "get", lambda url, **_kwargs: replies[url]):
            self.assertIn("Structure over wording", ingest._fetch_html("https://a.example/start"))
            self.assertIsNone(ingest._fetch_html("https://a.example/gone"))

        # A failed write leaves the text saved earlier whole, with nothing beside it.
        with patch.object(ingest, "EXTRACTED_DIR", self.root / "extracted"):
            path = Path(ingest._store_extracted(7, "first text"))
            with patch.object(ingest, "replace_with_retry", side_effect=OSError("disk full")):
                self.assertEqual(ingest._store_extracted(7, "second text"), "")
        self.assertEqual(path.read_text(encoding="utf-8"), "first text")
        self.assertEqual([item.name for item in path.parent.iterdir()], ["7.txt"])


CAFE = "Caf\u00e9 Z\u00fcrich"
CAFE_PAGE = (f"<!doctype html><html><head><title>{CAFE}</title></head><body><article>"
             f"<h1>{CAFE}</h1>{PARAGRAPHS}<p>The {CAFE} opens early.</p></article></body></html>")
CAFE_FEED = (f'<?xml version="1.0"?><rss version="2.0"><channel><title>{CAFE}</title>'
             f"<item><title>{CAFE}</title><link>https://news.example/cafe</link></item></channel></rss>")


CONSENT_OVERLAY_PAGE = f"""<!doctype html>
<html><head><title>Council approves the harbour plan</title></head>
<body style="overflow:hidden" class="sp-message-open">
<main><h1>Council approves the harbour plan</h1>
<p>The council voted on Tuesday to approve the harbour redevelopment.</p>{PARAGRAPHS}</main>
<div id="onetrust-consent-sdk"><div id="onetrust-banner-sdk">We value your privacy.
<span>Accept all cookies</span></div></div>
<div id="sp_message_container_1077"><p>Choose your consent options</p></div>
</body></html>
"""


class TestConsentOverlays(unittest.TestCase):
    """A page copy leaves out the cookie banner unless the user keeps pages as they were."""

    def _capture(self, root: Path, **options) -> str:
        from bookmark_organizer_pro.services.snapshot import SnapshotArchiver, SnapshotFailureStore
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore

        snapshots = root / "snapshots"
        archiver = SnapshotArchiver(
            snapshots, failure_store=SnapshotFailureStore(root / "failures.json"),
            job_ledger=JobLedger(root / "jobs.json"), history_store=SnapshotHistoryStore(snapshots),
            **options,
        )

        def backend(_url, out_path):
            out_path.write_text(CONSENT_OVERLAY_PAGE, encoding="utf-8")
            archiver._last_provenance = {
                "resolved_url": "https://news.example/harbour", "status_code": 200,
                "mime_type": "text/html", "artifact_path": str(out_path),
            }
            return True, str(out_path)

        for name in ("_snapshot_monolith", "_snapshot_singlefile", "_snapshot_python"):
            setattr(archiver, name, lambda *_args: (False, "missing"))
        archiver._snapshot_playwright = backend
        bookmark = Bookmark(id=11, url="https://news.example/harbour", title="Harbour")
        with patch.object(type(archiver.egress_policy), "check_url", staticmethod(lambda _url: (True, ""))):
            self.assertTrue(archiver.snapshot(bookmark)[0])
        return Path(bookmark.snapshot_path).read_text(encoding="utf-8")

    def test_the_banner_goes_and_scrolling_comes_back_unless_the_page_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch(
                "bookmark_organizer_pro.services.settings_store.load_settings", return_value={},
            ):
                hidden = self._capture(root / "default")
            with patch(
                "bookmark_organizer_pro.services.settings_store.load_settings",
                return_value={"snapshot_hide_consent_overlays": False},
            ):
                kept = self._capture(root / "kept")

        self.assertIn("approve the harbour redevelopment", hidden)
        self.assertNotIn("We value your privacy", hidden)
        self.assertNotIn("Choose your consent options", hidden)
        self.assertIn("html,body{overflow:auto!important}", hidden)
        self.assertIn("We value your privacy", kept)
        self.assertIn("Choose your consent options", kept)
        self.assertNotIn("overflow:auto!important", kept)


class _NoCharsetReply:
    """What requests hands back for text/* with no charset: ISO-8859-1 as .encoding and .text."""

    status_code = 200
    encoding = "ISO-8859-1"

    def __init__(self, body, content_type, url=""):
        self.content = body.encode("utf-8")
        self.headers = {"content-type": content_type}
        self.url = url

    @property
    def text(self):
        return self.content.decode(self.encoding)

    def iter_content(self, chunk_size=1):
        yield self.content

    def raise_for_status(self):
        return None

    def close(self):
        pass


class TestCharsetDecoding(unittest.TestCase):
    """R-217: pages and feeds are decoded by the character set they really use."""

    def test_utf8_served_without_a_charset_keeps_its_accents_on_every_path(self):
        from bookmark_organizer_pro.services.egress import public_egress
        from bookmark_organizer_pro.services.rss_feeds import FeedIngestor, FeedRegistry
        from bookmark_organizer_pro.services.snapshot import SnapshotArchiver, SnapshotFailureStore
        from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore
        from bookmark_organizer_pro.url_utils import URLUtilities
        from bookmark_organizer_pro.utils.metadata import _fetch_page_metadata

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        replies = {
            "https://news.example/cafe": lambda: _NoCharsetReply(CAFE_PAGE, "text/html"),
            "https://news.example/feed.xml": lambda: _NoCharsetReply(
                CAFE_FEED, "text/xml", "https://news.example/feed.xml"),
        }
        with patch.object(URLUtilities, "_is_safe_url", lambda _url: True), \
                patch.object(URLUtilities, "check_safe_url", lambda _url: (True, "allowed")), \
                patch.object(public_egress, "get", lambda url, **_kwargs: replies[url]()):
            self.assertEqual(_fetch_page_metadata("https://news.example/cafe")["title"], CAFE)
            self.assertIn(f"The {CAFE} opens early.", ingest._fetch_html("https://news.example/cafe"))

            snapshots = root / "snapshots"
            archiver = SnapshotArchiver(
                snapshots, failure_store=SnapshotFailureStore(root / "failures.json"),
                job_ledger=JobLedger(root / "jobs.json"), history_store=SnapshotHistoryStore(snapshots),
            )
            for name in ("_snapshot_monolith", "_snapshot_singlefile", "_snapshot_playwright"):
                setattr(archiver, name, lambda *_args: (False, "missing"))
            ok, path = archiver.snapshot(Bookmark(id=5, url="https://news.example/cafe", title="Cafe"))
            self.assertTrue(ok, path)
            self.assertIn(f"The {CAFE} opens early.", Path(path).read_text(encoding="utf-8"))

            registry = FeedRegistry(root / "feeds.json")
            feed = registry.add("https://news.example/feed.xml", name="Cafe")
            imported = []
            FeedIngestor(registry, lambda bookmark: imported.append(bookmark) or bookmark)._fetch_one(feed.id)
        self.assertEqual([bookmark.title for bookmark in imported], [CAFE])

    def test_the_decoder_reads_bom_then_header_then_declaration_then_utf8(self):
        import codecs

        from bookmark_organizer_pro.utils.charset import decode_page

        utf8, legacy = CAFE.encode("utf-8"), CAFE.encode("cp1252")
        self.assertEqual(decode_page(codecs.BOM_UTF8 + utf8, "text/html; charset=iso-8859-1"), CAFE)
        self.assertEqual(decode_page(legacy, "text/html; charset=windows-1252"), CAFE)
        self.assertEqual(decode_page(b"<meta charset='latin1'>" + legacy, "text/html"), "<meta charset='latin1'>" + CAFE)
        declaration = b'<?xml version="1.0" encoding="ISO-8859-1"?>'
        self.assertEqual(decode_page(declaration + legacy, "text/xml"), declaration.decode() + CAFE)
        # A capped read that stops inside a character is still UTF-8.
        self.assertTrue(decode_page(utf8 + "\u00e9".encode("utf-8")[:1]).startswith(CAFE))
        self.assertEqual(decode_page(legacy), CAFE)


class TestExtractionFixtures(unittest.TestCase):
    def _extract(self, html: str, url: str) -> dict:
        return _trafilatura_extract(html, url) or _bs4_fallback(html) or {}

    def test_representative_pages_keep_their_body_and_drop_boilerplate(self):
        for name, (html, url, expected, unwanted) in FIXTURES.items():
            with self.subTest(page=name):
                extracted = self._extract(html, url)
                text = str(extracted.get("text", ""))

                self.assertTrue(text.strip(), f"{name}: extraction produced no text")
                for phrase in expected:
                    self.assertIn(phrase, text, f"{name}: lost {phrase!r}")
                for phrase in unwanted:
                    self.assertNotIn(phrase, text, f"{name}: kept boilerplate {phrase!r}")

    def test_titles_survive_extraction(self):
        for name, (html, url, _expected, _unwanted) in FIXTURES.items():
            with self.subTest(page=name):
                extracted = self._extract(html, url)
                title = str(extracted.get("title", "")).strip()
                # Some backends return no title; when one is returned it must be
                # the page's own title rather than a fragment of the body.
                if title:
                    self.assertIn(title.split(":")[0][:20].lower(), html.lower())

    def test_word_counts_stay_in_a_sane_band(self):
        # Guards against an upstream change that starts returning the whole DOM
        # or collapses everything to a stub.
        bands = {"article": (30, 200), "news": (20, 200), "docs": (5, 200),
                 "forum": (15, 200), "minimal": (1, 60)}
        for name, (html, url, _expected, _unwanted) in FIXTURES.items():
            with self.subTest(page=name):
                text = str(self._extract(html, url).get("text", ""))
                words = len(text.split())
                low, high = bands[name]
                self.assertGreaterEqual(words, low, f"{name}: only {words} words")
                self.assertLessEqual(words, high, f"{name}: {words} words looks like raw DOM")

    def test_known_extraction_limits_are_recorded(self):
        """Document what the pinned extractor drops, so a bump is visible."""
        text = str(self._extract(DOCS, "https://docs.test/api").get("text", ""))
        # trafilatura 2.1.0 discards table markup entirely.
        self.assertNotIn("Maximum rows returned", text)

    def test_ad_blocks_go_but_near_miss_names_and_sponsored_articles_stay(self):
        from bookmark_organizer_pro.services.ingest import _drop_ad_blocks

        page = """<html><body>
        <div class="ad">Ad one</div><div id="ad-slot-3">Ad two</div>
        <section class="Sponsored-Content wide">Ad three</section>
        <div class="add-to-cart">Cart button</div><div class="header">Header</div>
        <div id="admin">Admin</div><p class="lead">Lead paragraph</p>
        <article class="sponsored"><h1>Paid post</h1><p>Paid body</p></article>
        </body></html>"""
        kept = _drop_ad_blocks(page)

        for gone in ("Ad one", "Ad two", "Ad three"):
            self.assertNotIn(gone, kept)
        for stays in ("Cart button", "Header", "Admin", "Lead paragraph", "Paid post", "Paid body"):
            self.assertIn(stays, kept)
        self.assertEqual(_drop_ad_blocks("plain words, no markup"), "plain words, no markup")
        self.assertEqual(_drop_ad_blocks(""), "")

    def test_fallback_matches_the_contract_when_trafilatura_is_absent(self):
        # The BS4 fallback must satisfy the same shape, since it runs whenever
        # the optional dependency is missing.
        for name, (html, _url, expected, _unwanted) in FIXTURES.items():
            with self.subTest(page=name):
                extracted = _bs4_fallback(html) or {}
                self.assertIn("text", extracted, f"{name}: fallback returned no text key")
                self.assertTrue(str(extracted["text"]).strip(), f"{name}: fallback text empty")


if __name__ == "__main__":
    unittest.main()
