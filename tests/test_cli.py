"""CLI dispatch routing and subcommand smoke tests."""

import os
import re
import sys
import tempfile
import shutil
import unittest
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
from unittest.mock import patch


class CLITestBase(unittest.TestCase):
    """Base with isolated data directory."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="bop_cli_test_")
        cls._previous_data_dir = os.environ.get("BOOKMARK_DATA_DIR")
        os.environ["BOOKMARK_DATA_DIR"] = cls._tmp
        import importlib
        import bookmark_organizer_pro.constants as _c
        importlib.reload(_c)
        _c.ensure_directories()

    @classmethod
    def tearDownClass(cls):
        # Put conftest's session folder back. Popping it sent every later
        # child process, test_egress's `import main` among them, to the
        # real data folder.
        if cls._previous_data_dir is None:
            os.environ.pop("BOOKMARK_DATA_DIR", None)
        else:
            os.environ["BOOKMARK_DATA_DIR"] = cls._previous_data_dir
        # Aim constants back at that folder too, not at the deleted temp one.
        import importlib
        import bookmark_organizer_pro.constants as _c
        importlib.reload(_c)
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _run(self, args):
        from bookmark_organizer_pro.cli import BookmarkCLI
        cli = BookmarkCLI()
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        sys.stdout = captured = StringIO()
        sys.stderr = captured_errors = StringIO()
        try:
            cli.run(args)
        except SystemExit:
            pass
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr
        return captured.getvalue() + captured_errors.getvalue()


class TestCLIDispatch(CLITestBase):
    def test_no_args_prints_help(self):
        out = self._run([])
        self.assertIn("CLI", out)

    def test_version_flag(self):
        out = self._run(["--version"])
        self.assertIn("Bookmark Organizer Pro", out)
        self.assertIn("v", out)

    def test_version_short_flag(self):
        out = self._run(["-V"])
        self.assertIn("v", out)

    def test_unknown_command_shows_help(self):
        out = self._run(["nonexistent-command-xyz"])
        self.assertIn("Unknown command", out)

    def test_help_command(self):
        out = self._run(["help"])
        self.assertIn("Usage", out)

    def test_delete_and_trash_commands_list_restore_and_recovery_backed_purge(self):
        added = self._run([
            "add",
            "https://cli-trash-contract.example/item",
            "CLI Trash Contract",
        ])
        bookmark_id = re.search(r"ID: (\d+)", added).group(1)

        deleted = self._run(["delete", bookmark_id])
        self.assertIn("Moved to Trash: CLI Trash Contract", deleted)
        self.assertNotIn("[y/N]", deleted)
        self.assertNotIn("Cancelled", deleted)
        self.assertNotIn("CLI Trash Contract", self._run(["list", "--all"]))
        trash = self._run(["trash", "list"])
        self.assertIn(f"[{bookmark_id}] CLI Trash Contract", trash)
        self.assertIn("not archived", trash)

        restored = self._run(["trash", "restore", bookmark_id])
        self.assertIn(f"Restored bookmark {bookmark_id}", restored)
        self.assertIn("CLI Trash Contract", self._run(["list", "--all"]))

        self._run(["delete", bookmark_id])
        purged = self._run(["trash", "purge", bookmark_id])
        self.assertIn("Recovery bundle:", purged)
        self.assertIn("Permanently purged 1 bookmark", purged)
        # Other modules share this library, so only this bookmark is checked.
        self.assertNotIn(f"[{bookmark_id}]", self._run(["trash", "list"]))

    def test_updates_status_command(self):
        out = self._run(["updates", "status"])
        self.assertIn("Updates:", out)
        self.assertIn("Current version:", out)

    def test_updates_download_reports_default_not_ready(self):
        out = self._run(["updates", "download"])
        self.assertIn("Update download not ready", out)
        self.assertIn("disabled", out)

    def test_updates_staged_reports_default_empty(self):
        out = self._run(["updates", "staged"])
        self.assertIn("Staged update:", out)
        self.assertIn("no staged update", out)

    def test_updates_staged_reports_manifest_errors(self):
        from bookmark_organizer_pro.services.updates import UPDATE_CACHE_DIR

        manifest = UPDATE_CACHE_DIR / "staged_update.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("{not-json", encoding="utf-8")
        try:
            out = self._run(["updates", "staged"])
        finally:
            manifest.unlink(missing_ok=True)
        self.assertIn("staged manifest unreadable", out)
        self.assertIn("Error:", out)

    def test_updates_apply_command_is_gated(self):
        out = self._run(["updates", "apply"])
        self.assertIn("disabled in this release", out)
        self.assertIn("updates check", out)

    def test_updates_apply_dry_run_reports_preflight_blockers(self):
        out = self._run(["updates", "apply", "--dry-run"])
        self.assertIn("Update apply preflight", out)
        self.assertIn("Blocker: no staged update", out)
        self.assertIn("Blocker: update application is disabled in this release", out)

    def test_updates_clean_staged_reports_default_empty(self):
        out = self._run(["updates", "clean-staged"])
        self.assertIn("Staged update cleanup:", out)
        self.assertIn("no staged update", out)

    def test_updates_plan_reports_default_blockers(self):
        out = self._run(["updates", "plan"])
        self.assertIn("Update apply plan", out)
        self.assertIn("Plan: verify staged target files", out)
        self.assertIn("Blocker: no staged update", out)

    def test_main_entrypoint_accepts_argv(self):
        from bookmark_organizer_pro.cli import main

        old_stdout = sys.stdout
        sys.stdout = captured = StringIO()
        try:
            main(["--version"])
        finally:
            sys.stdout = old_stdout

        self.assertIn("Bookmark Organizer Pro", captured.getvalue())

    def test_package_bookmark_cli_export_is_available(self):
        from bookmark_organizer_pro import BookmarkCLI

        self.assertTrue(callable(BookmarkCLI))


class TestCLIList(CLITestBase):
    def test_list_empty(self):
        out = self._run(["list"])
        self.assertIn("Bookmarks", out)

    def test_list_all_flag(self):
        out = self._run(["list", "--all"])
        self.assertIn("Bookmarks", out)


class TestCLIAdd(CLITestBase):
    def test_add_no_url(self):
        out = self._run(["add"])
        self.assertTrue(out, "Expected error output when adding with no URL")
        self.assertIn("URL", out.upper())

    def test_add_valid_url(self):
        out = self._run(["add", "https://test-cli-add.example.com", "CLI Test"])
        self.assertTrue(out, "Expected output when adding a bookmark")
        self.assertIn("Added", out)

    def test_add_stores_a_single_page_app_link_as_given(self):
        import json

        given = "https://App.Chat-cli.example/#/room/!abc:matrix.org"
        first = json.loads(self._run(["add", given, "--json"]))
        other = json.loads(self._run(["add", "https://App.Chat-cli.example/#/room/!xyz:matrix.org", "--json"]))
        self.assertEqual((first["url"], first["added"]), (given, True))
        self.assertTrue(other["added"])


    def test_redirected_output_is_utf8(self):
        from bookmark_organizer_pro import cli

        raw = BytesIO()
        piped = TextIOWrapper(raw, encoding="cp1252")
        with patch.dict(os.environ), patch.object(sys, "stdout", piped):
            os.environ.pop("PYTHONIOENCODING", None)
            self.assertEqual(cli.main(["add", "https://piped.example/", "Caf\u00e9"]), 0)
            piped.flush()
        self.assertIn("\u2713", raw.getvalue().decode("utf-8"))

    @unittest.skipUnless(os.name == "nt", "the NUL device answers isatty() only on Windows")
    def test_output_sent_to_nul_is_utf8_too(self):
        from bookmark_organizer_pro import cli

        class LikeNul(BytesIO):
            def isatty(self):
                return True

        raw = LikeNul()
        nul = TextIOWrapper(raw, encoding="cp1252")
        with patch.dict(os.environ), patch.object(sys, "stdout", nul):
            os.environ.pop("PYTHONIOENCODING", None)
            self.assertEqual(cli.main(["add", "https://nul.example/", "Nul"]), 0)
            nul.flush()
        self.assertIn("\u2713", raw.getvalue().decode("utf-8"))

    def test_redirected_output_through_main_py_is_utf8(self):
        from bookmark_organizer_pro import launcher

        raw = BytesIO()
        piped = TextIOWrapper(raw, encoding="cp1252")
        with patch.dict(os.environ), patch.object(sys, "stdout", piped), \
             patch.object(launcher, "install_crash_handlers", lambda **_kw: None), \
             patch.object(launcher, "setup_dpi_awareness", lambda: None), \
             patch.object(launcher, "setup_locale", lambda _value: None), \
             patch.object(launcher, "set_widget_window_chrome_provider", lambda _p: None):
            os.environ.pop("PYTHONIOENCODING", None)
            with self.assertRaises(SystemExit) as stop:
                launcher.main(["add", "https://launcher-piped.example/", "Caf\u00e9"])
            piped.flush()
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("\u2713 Added: Caf\u00e9", raw.getvalue().decode("utf-8"))


class TestCLIImportSafety(CLITestBase):
    """R-225: a bad file fails loudly and file paths from outside stay out."""

    def _main(self, args):
        from bookmark_organizer_pro import cli

        out, err = StringIO(), StringIO()
        with patch.object(sys, "stdout", out), patch.object(sys, "stderr", err):
            code = cli.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_a_truncated_json_file_fails_with_the_reason(self):
        path = Path(self._tmp) / "truncated.json"
        path.write_text('{"bookmarks": [{"url": "https://cut.example/"', encoding="utf-8")

        code, out, err = self._main(["import", str(path)])

        self.assertEqual(code, 1)
        self.assertIn("could not be read as JSON", err)
        self.assertNotIn("Imported", out)

    def test_a_file_with_a_bom_imports_without_its_file_paths(self):
        import json
        from bookmark_organizer_pro.cli import BookmarkCLI

        with tempfile.TemporaryDirectory() as elsewhere:
            private = Path(elsewhere) / "private.txt"
            private.write_text("not for export", encoding="utf-8")
            record = {
                "url": "https://bom-import.example/page", "title": "BOM",
                "extracted_text_path": str(private), "snapshot_path": str(private),
            }
            path = Path(self._tmp) / "shared.json"
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"bookmarks": [record]}).encode("utf-8"))

            code, out, _err = self._main(["import", str(path)])

        self.assertEqual(code, 0)
        self.assertIn("Imported 1 bookmarks", out)
        imported = BookmarkCLI().bookmark_manager.find_by_url("https://bom-import.example/page")
        self.assertEqual((imported.extracted_text_path, imported.snapshot_path), ("", ""))

    def test_zip_export_takes_files_only_from_the_data_folder(self):
        import zipfile
        from bookmark_organizer_pro import constants
        from bookmark_organizer_pro.cli import BookmarkCLI

        inside = Path(constants.DATA_DIR) / "extracted" / "zip-confine.txt"
        inside.parent.mkdir(parents=True, exist_ok=True)
        inside.write_text("library text", encoding="utf-8")
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere) / "elsewhere.txt"
            outside.write_text("not library data", encoding="utf-8")
            manager = BookmarkCLI().bookmark_manager
            bookmark = manager.add_bookmark_clean(url="https://zip-confine.example/", title="Zip")
            manager.update_bookmark(
                bookmark.id, extracted_text_path=str(inside),
                youtube_transcript_path=str(outside), snapshot_path=str(outside),
            )

            target = Path(elsewhere) / "picked.zip"
            code, out, _err = self._main(["zip-export", str(bookmark.id), str(target)])

            self.assertEqual(code, 0)
            written = out.split("wrote:", 1)[1].strip()
            self.assertEqual(written, str(target))
            with zipfile.ZipFile(written) as archive:
                names = archive.namelist()
                self.assertEqual(archive.read("extracted.txt"), b"library text")
        self.assertNotIn("youtube-transcript.txt", names)
        self.assertFalse([name for name in names if name.startswith("snapshot")])


class TestCLICategories(CLITestBase):
    def test_categories(self):
        out = self._run(["categories"])
        self.assertTrue(out, "Expected category list output")

    def test_tags(self):
        out = self._run(["tags"])
        self.assertIsNotNone(out)

    def test_stats(self):
        out = self._run(["stats"])
        self.assertTrue(out, "Expected statistics output")
        self.assertIn("bookmark", out.lower())


class TestCLISearchAndCheck(CLITestBase):
    def test_search_empty(self):
        out = self._run(["search", "nonexistent-term-xyz"])
        self.assertIsNotNone(out)

    def test_invalid_search_conformance_corpus_reports_positions(self):
        from tests import SEARCH_CONFORMANCE_CASES

        for query, expected_code in SEARCH_CONFORMANCE_CASES:
            with self.subTest(query=query):
                out = self._run(["search", query])
                self.assertIn("Invalid search query", out)
                self.assertIn("Column ", out)


    @patch("bookmark_organizer_pro.services.dead_link_scanner.DeadLinkScanner")
    def test_scan_accepts_space_separated_hours(self, scanner_cls):
        scanner = scanner_cls.return_value
        scanner.scan_now.return_value = []
        scanner.progress.offline = False

        out = self._run(["scan", "--hours", "12"])

        self.assertIn("Scan complete", out)
        scanner.scan_now.assert_called_once_with(only_unchecked_for_hours=12)

    @patch("bookmark_organizer_pro.services.dead_link_scanner.DeadLinkScanner")
    def test_scan_accepts_equals_hours(self, scanner_cls):
        scanner = scanner_cls.return_value
        scanner.scan_now.return_value = []
        scanner.progress.offline = False

        out = self._run(["scan", "--hours=8"])

        self.assertIn("Scan complete", out)
        scanner.scan_now.assert_called_once_with(only_unchecked_for_hours=8)

    @patch("bookmark_organizer_pro.services.dead_link_scanner.DeadLinkScanner")
    def test_scan_rejects_invalid_hours(self, scanner_cls):
        out = self._run(["scan", "--hours", "soon"])

        self.assertIn("usage: scan", out)
        scanner_cls.assert_not_called()

    @patch("bookmark_organizer_pro.services.api.BookmarkAPI")
    def test_api_server_rejects_invalid_port(self, api_cls):
        out = self._run(["api-server", "--port", "bad"])

        self.assertIn("usage: api-server", out)
        api_cls.assert_not_called()

    @patch("time.sleep", side_effect=KeyboardInterrupt)
    @patch("bookmark_organizer_pro.services.api.BookmarkAPI")
    def test_api_server_starts_and_stops(self, api_cls, _sleep):
        api = api_cls.return_value
        api.port = 9010

        out = self._run(["api-server", "--port=9010"])

        api_cls.assert_called_once()
        self.assertEqual(api_cls.call_args.kwargs["port"], 9010)
        api.start.assert_called_once()
        api.stop.assert_called_once()
        self.assertIn("Local API running", out)

    @patch("bookmark_organizer_pro.mcp_server.serve_http")
    def test_mcp_http_server_rejects_invalid_port(self, serve_http):
        out = self._run(["mcp-http-server", "--port", "bad"])

        self.assertIn("usage: mcp-http-server", out)
        serve_http.assert_not_called()

    @patch("bookmark_organizer_pro.mcp_server.serve_http")
    def test_mcp_http_server_passes_endpoint_options(self, serve_http):
        out = self._run([
            "mcp-http-server",
            "--host",
            "127.0.0.1",
            "--port=9011",
            "--path",
            "/mcp",
        ])

        serve_http.assert_called_once_with(host="127.0.0.1", port=9011, path="/mcp")
        self.assertIsInstance(out, str)

    @patch("bookmark_organizer_pro.core.migrate_json_to_sqlite", return_value=3)
    def test_sqlite_migrate_passes_paths(self, migrate):
        out = self._run([
            "sqlite-migrate",
            "--source",
            "source.json",
            "--dest=bookmarks.sqlite",
        ])

        migrate.assert_called_once()
        self.assertEqual(migrate.call_args.args[0], Path("source.json"))
        self.assertEqual(migrate.call_args.args[1], Path("bookmarks.sqlite"))
        self.assertIn("Migrated 3 bookmarks", out)

    @patch("bookmark_organizer_pro.core.migrate_json_to_sqlite")
    def test_sqlite_migrate_rejects_missing_value(self, migrate):
        out = self._run(["sqlite-migrate", "--source"])

        self.assertIn("usage: sqlite-migrate", out)
        migrate.assert_not_called()

    def test_digest(self):
        out = self._run(["digest"])
        self.assertIsNotNone(out)


class TestCLISmartCollections(CLITestBase):
    def test_smart_collections_list(self):
        out = self._run(["smart-collections", "list"])
        self.assertIsNotNone(out)


class TestCLIExportSubcommands(CLITestBase):
    def test_epub_export_no_args(self):
        out = self._run(["epub-export"])
        self.assertIsNotNone(out)

    def test_obsidian_export_no_args(self):
        out = self._run(["obsidian-export"])
        self.assertIn("usage", out.lower())

    def test_atom_export(self):
        import tempfile, os
        fd, tmp = tempfile.mkstemp(suffix=".atom.xml")
        os.close(fd)
        try:
            out = self._run(["atom-export", "--output", tmp, "--title", "Test"])
            self.assertTrue(out, "Expected export output")
            self.assertIn("exported", out.lower())
        finally:
            os.unlink(tmp) if os.path.exists(tmp) else None

    def test_json_feed_export(self):
        import tempfile, os
        fd, tmp = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            out = self._run(["json-feed", "--output", tmp, "--title", "Test"])
            self.assertTrue(out, "Expected export output")
            self.assertIn("exported", out.lower())
        finally:
            os.unlink(tmp) if os.path.exists(tmp) else None

    def test_opds_export(self):
        import tempfile, os
        fd, tmp = tempfile.mkstemp(suffix=".opds.xml")
        os.close(fd)
        try:
            out = self._run(["opds-export", "--output", tmp, "--title", "Test"])
            self.assertTrue(out, "Expected OPDS export output")
            self.assertIn("opds", out.lower())
        finally:
            os.unlink(tmp) if os.path.exists(tmp) else None

    def test_graph_export(self):
        import json
        import tempfile, os
        fd, tmp = tempfile.mkstemp(suffix=".graph.json")
        os.close(fd)
        try:
            out = self._run(["graph-export", "--output", tmp, "--limit", "25"])
            self.assertIn("graph exported", out.lower())
            payload = json.loads(Path(tmp).read_text(encoding="utf-8"))
            self.assertIn("nodes", payload)
            self.assertIn("edges", payload)
        finally:
            os.unlink(tmp) if os.path.exists(tmp) else None


class TestCLICredentials(CLITestBase):
    def test_rotating_the_api_token_replaces_every_copy_and_revoking_ends_it(self):
        from types import SimpleNamespace

        from bookmark_organizer_pro.services import api, mcp_auth

        saved = {"token": "original-api-token-value-0123456789"}
        keyring = SimpleNamespace(
            get_password=lambda _service, _key: saved.get("token"),
            set_password=lambda _service, _key, value: saved.update(token=value),
            delete_password=lambda _service, _key: saved.pop("token"),
        )
        store = Path(self._tmp) / "credentials-under-test" / "mcp_tokens.json"
        manager = mcp_auth.MCPTokenManager(store)
        manager.import_legacy_rest_token(saved["token"])

        def allowed(token):
            return manager.authorize(
                token, mcp_auth.REST_READ_SCOPE,
                operation="rest:GET:bookmarks", audience="rest",
            ).allowed

        self.assertTrue(allowed("original-api-token-value-0123456789"))
        with patch.dict(sys.modules, {"keyring": keyring}), \
             patch.object(api, "_TOKEN_FILE", store.with_name("api_token.txt")), \
             patch.object(api, "credential_store_path", return_value=store):
            rotated = self._run(["credentials", "rotate"])
            replacement = saved["token"]
            self.assertIn(replacement, rotated.splitlines())
            self.assertIn("old value stopped working", rotated)
            self.assertFalse(allowed("original-api-token-value-0123456789"))
            self.assertTrue(allowed(replacement))

            self.assertIn("Revoked", self._run(["credentials", "revoke"]))
            self.assertFalse(allowed(replacement))
            self.assertEqual(saved, {})
            self.assertIn("revoked", self._run(["credentials"]))


class TestCLIReader(CLITestBase):
    def test_reader_add_list_and_export(self):
        from bookmark_organizer_pro.cli import BookmarkCLI
        from bookmark_organizer_pro.constants import EXTRACTED_DIR, READER_ANNOTATIONS_FILE
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        if READER_ANNOTATIONS_FILE.exists():
            READER_ANNOTATIONS_FILE.unlink()
        cli = BookmarkCLI()
        bookmark = cli.bookmark_manager.add_bookmark_clean(
            url="https://reader-cli.example.com",
            title="Reader CLI",
            category="Testing",
        )
        self.assertIsNotNone(bookmark)
        EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
        text_path = EXTRACTED_DIR / f"{bookmark.id}.txt"
        text_path.write_text("Useful reader passage for clipping.", encoding="utf-8")
        bookmark.extracted_text_path = str(text_path)
        cli.bookmark_manager.save_bookmarks()

        out = self._run([
            "reader", "add", str(bookmark.id), "7", "13",
            "--color", "pink", "--note", "Clip",
        ])
        self.assertIn("highlight added", out)

        out = self._run(["reader", "list", str(bookmark.id)])
        self.assertIn("pink", out)
        self.assertIn("reader", out)

        out = self._run(["reader", "list", "all", "--text", "reader", "--color", "pink"])
        # R-142: the CLI says "1 matching highlight", not "1 matching highlight(s)".
        self.assertIn("1 matching highlight;", out)
        self.assertIn("Reader CLI", out)

        output_dir = Path(self._tmp) / "reader_cli_exports"
        out = self._run(["reader", "export", str(bookmark.id), "--output", str(output_dir)])

        self.assertIn("exported", out)
        self.assertTrue(list(output_dir.glob("*.md")))

        highlight_id = ReaderAnnotationStore().list_for_bookmark(bookmark.id)[0].id
        self.assertEqual(
            self._run(["reader", "link", highlight_id]).strip(),
            "https://reader-cli.example.com#:~:text=Useful-,reader,-passage%20for%20clipping.",
        )
        web_file = Path(self._tmp) / "highlights.jsonld"
        self._run(["reader", "export", "all", "--format", "jsonld", "--output", str(web_file)])
        self._run(["reader", "delete", highlight_id])
        self.assertIn("1 highlight imported, 0 already", self._run(["reader", "import", str(web_file)]))
        self.assertIn("0 highlights imported, 1 already", self._run(["reader", "import", str(web_file)]))


class TestCLIStructuredMetadata(CLITestBase):
    def test_structured_command_prints_saved_template_fields(self):
        from bookmark_organizer_pro.cli import BookmarkCLI
        from bookmark_organizer_pro.services.extraction_templates import STRUCTURED_METADATA_KEY

        cli = BookmarkCLI()
        bookmark = cli.bookmark_manager.add_bookmark_clean(
            url="https://structured-cli.example.com",
            title="Structured CLI",
            category="Testing",
        )
        self.assertIsNotNone(bookmark)
        bookmark.custom_data[STRUCTURED_METADATA_KEY] = {
            "schema_version": 1,
            "template": "CLI Template",
            "fields": {"heading": "Structured Heading", "tags": ["one", "two"]},
        }
        cli.bookmark_manager.save_bookmarks()

        out = self._run(["structured", str(bookmark.id)])

        self.assertIn("CLI Template", out)
        self.assertIn("heading: Structured Heading", out)
        self.assertIn("tags: one, two", out)


class TestCLINlQuery(CLITestBase):
    def test_nl_query_no_args(self):
        out = self._run(["nl-query"])
        self.assertIn("usage", out.lower())


class TestCLIXbelRoundTrip(unittest.TestCase):
    """XBEL in and out through the command line, across two separate libraries."""

    ROOT = Path(__file__).resolve().parents[1]
    FIXTURE = "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<xbel version="1.0">',
        "  <folder>",
        "    <title>Research</title>",
        "    <folder>",
        "      <title>Papers</title>",
        "      <folder>",
        "        <title>2024</title>",
        '        <bookmark href="https://example.org/deep-paper"'
        ' added="2024-03-05T10:15:00" visited="2024-06-01T08:00:00">',
        "          <title>Deep paper &amp; notes</title>",
        "          <desc>Read before the review; Tags: ml, reading</desc>",
        "        </bookmark>",
        "      </folder>",
        "    </folder>",
        '    <bookmark href="https://example.org/top-level" added="2023-01-02T03:04:05">',
        "      <title>Top level</title>",
        "    </bookmark>",
        "  </folder>",
        "</xbel>",
    ]) + "\n"

    def _cli(self, data_dir, *args):
        import subprocess

        env = dict(os.environ)
        env["BOOKMARK_DATA_DIR"] = str(data_dir)
        env["PYTHONPATH"] = str(self.ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, "-m", "bookmark_organizer_pro.cli", *args],
            cwd=self.ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )

    def _library(self, data_dir, work):
        import json

        out = work / f"{data_dir.name}.json"
        result = self._cli(data_dir, "export", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(out.read_text(encoding="utf-8"))
        records = data["bookmarks"] if isinstance(data, dict) else data
        return {
            record["url"]: (
                record["title"], record["category"], sorted(record.get("tags") or []),
                record.get("description", ""), record["created_at"], record.get("last_visited", ""),
            )
            for record in records
        }

    def test_nesting_dates_and_descriptions_survive_export_and_reimport(self):
        work = Path(tempfile.mkdtemp(prefix="bop_xbel_cli_"))
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        first, second = work / "first", work / "second"
        source = work / "source.xbel"
        source.write_text(self.FIXTURE, encoding="utf-8", newline="\n")

        imported = self._cli(first, "import", str(source))
        self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
        exported = work / "exported.xbel"
        self.assertEqual(self._cli(first, "export", str(exported)).returncode, 0)
        reimported = self._cli(second, "import", str(exported))
        self.assertEqual(reimported.returncode, 0, reimported.stdout + reimported.stderr)

        expected = {
            "https://example.org/deep-paper": (
                "Deep paper & notes", "Research / Papers / 2024", ["ml", "reading"],
                "Read before the review", "2024-03-05T10:15:00", "2024-06-01T08:00:00",
            ),
            "https://example.org/top-level": (
                "Top level", "Research", [], "", "2023-01-02T03:04:05", "",
            ),
        }
        self.assertEqual(self._library(first, work), expected)
        self.assertEqual(self._library(second, work), expected)
        # Real nesting in the file, not one flat folder named after the path.
        self.assertEqual(exported.read_text(encoding="utf-8").count("<folder>"), 3)

    def test_documented_text_and_opml_imports_work_and_keep_onetab_titles(self):
        work = Path(tempfile.mkdtemp(prefix="bop_text_cli_"))
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        tabs = work / "tabs.txt"
        tabs.write_text(
            "https://example.com/a | Example A\nhttps://example.com/b | Example B\n",
            encoding="utf-8", newline="\n",
        )
        feeds = work / "feeds.opml"
        feeds.write_text(
            '<?xml version="1.0"?><opml version="2.0"><body>'
            '<outline text="Feed" title="Feed" type="rss" xmlUrl="https://example.net/feed.xml"'
            ' htmlUrl="https://example.net/"/></body></opml>',
            encoding="utf-8",
        )

        for source in (tabs, feeds):
            result = self._cli(work / "data", "import", str(source))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        library = self._library(work / "data", work)
        self.assertEqual(library["https://example.com/a"][0], "Example A")
        self.assertEqual(library["https://example.com/b"][0], "Example B")
        self.assertEqual(len(library), 3)


class TestCLIImportMatter(CLITestBase):
    def test_import_matter_no_args(self):
        out = self._run(["import-matter"])
        self.assertIn("usage", out.lower())


class TestCLIReminders(CLITestBase):
    def test_remind_sets_lists_due_and_clears_a_date(self):
        import json
        from datetime import date

        from bookmark_organizer_pro import cli

        def run(*args):
            out, err = StringIO(), StringIO()
            with patch.object(sys, "stdout", out), patch.object(sys, "stderr", err):
                code = cli.main(list(args))
            return code, out.getvalue() + err.getvalue()

        added = json.loads(self._run(["add", "https://remind-cli.example/", "Remind", "--json"]))
        today = date.today().isoformat()

        self.assertEqual(run("remind", "set", str(added["id"]), "tomorrow")[0], 2)
        self.assertEqual(run("remind", "set", str(added["id"]), today)[0], 0)
        code, out = run("remind", "due")
        self.assertEqual(code, 0)
        self.assertIn(f"{today}  [{added['id']}]", out)
        self.assertEqual(run("remind", "clear", str(added["id"]))[0], 0)
        self.assertIn("No reminders set.", run("remind", "list")[1])


class TestCLISimilar(CLITestBase):
    class Embedder:
        available = True
        backend = "fake"
        dim = 2
        identity = {
            "schema_version": 1, "id": "fake:pair", "backend": "fake",
            "model": "pair", "revision": "1", "dimension": 2,
        }

        @staticmethod
        def embed(texts):
            return [[text.lower().count("python") + 0.01, text.lower().count("bread") + 0.01] for text in texts]

    def test_similar_prints_the_same_list_the_mcp_tool_returns(self):
        import json
        from types import SimpleNamespace

        from bookmark_organizer_pro import mcp_server
        from bookmark_organizer_pro.cli import BookmarkCLI
        from bookmark_organizer_pro.services.embeddings import EmbeddingService
        from bookmark_organizer_pro.services.vector_store import VectorStore

        cli = BookmarkCLI()
        manager = cli.bookmark_manager
        ids = {}
        for title, category in (
            ("Python python notes", "Programming"), ("Python tricks", "Programming"),
            ("Bread bread", "Cooking"), ("Python again", "Inbox"),
        ):
            ids[title] = manager.add_bookmark_clean(
                f"https://similar-{len(ids)}.example/", title=title, category=category,
            ).id

        def digest(bookmark_id):
            bookmark = manager.get_bookmark(bookmark_id)
            return EmbeddingService.bookmark_source_digest(bookmark) if bookmark else None

        with patch("bookmark_organizer_pro.services.vector_store._try_import", return_value=None):
            store = VectorStore(self.Embedder(), store_dir=Path(self._tmp) / "similar_vectors",
                                source_digest_resolver=digest)
        target = ids["Python again"]
        out, err = StringIO(), StringIO()
        cli._vstore = store
        with patch.object(sys, "stdout", out), patch.object(sys, "stderr", err):
            self.assertEqual(cli.run(["similar", str(target)]), 0)
        self.assertIn("bop embed", out.getvalue())

        for bookmark_id in ids.values():
            text = EmbeddingService.bookmark_source_text(manager.get_bookmark(bookmark_id))
            store.upsert_bookmark(bookmark_id, EmbeddingService.chunk_text(text))
        out = StringIO()
        with patch.object(sys, "stdout", out):
            self.assertEqual(cli.run(["similar", str(target), "--json"]), 0)
        printed = json.loads(out.getvalue())

        previous = mcp_server.SERVICES
        mcp_server.SERVICES = SimpleNamespace(bookmark_manager=manager, vector_store=store)
        try:
            returned = mcp_server.t_similar_bookmarks(target)
        finally:
            mcp_server.SERVICES = previous
        self.assertEqual(printed, returned)
        self.assertEqual(printed["status"], "ready")
        self.assertEqual(
            {item["bookmark_id"] for item in printed["similar"][:2]},
            {ids["Python python notes"], ids["Python tricks"]},
        )
        self.assertEqual(printed["categories"][0]["category"], "Programming")


if __name__ == "__main__":
    unittest.main()
