"""Command-line interface for bookmark operations."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import os
import sys
from typing import List

# Handlers live in cli_commands/, one mixin per domain. This module keeps the
# parser, dispatch and the entry points, so every name stays importable here.
from bookmark_organizer_pro.cli_commands.export import ExportCommandsMixin
from bookmark_organizer_pro.cli_commands.maintenance import MaintenanceCommandsMixin
from bookmark_organizer_pro.cli_commands.maintenance import (
    _format_rule_actions, _format_rule_conditions, _offline_message, _rule_run_counts,  # noqa: F401
)
from bookmark_organizer_pro.cli_commands.migration import MigrationCommandsMixin
from bookmark_organizer_pro.cli_commands.reader import ReaderCommandsMixin
from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION
from bookmark_organizer_pro.core import CategoryManager, get_category_icon
from bookmark_organizer_pro.i18n import format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.managers import BookmarkManager, TagManager


# =============================================================================
# CLI Tool
# =============================================================================
class _CLIParser(argparse.ArgumentParser):
    """Argument parser with compact, script-safe usage errors."""

    def error(self, message: str) -> None:  # noqa: D401 – override
        # When argparse cannot match a subcommand it says
        # "argument command: invalid choice: 'x' (choose from …)" —
        # detect that and emit the legacy "Unknown command" text.
        if "invalid choice" in message:
            # Extract the bad token from the argparse message.
            token = message.split("'")[1] if "'" in message else message
            print(f"Unknown command: {token}", file=sys.stderr)
        else:
            prog = self.prog or "bop"
            print(f"usage: {prog.split()[-1]}: {message}", file=sys.stderr)
        raise SystemExit(2)


class BookmarkCLI(
    MigrationCommandsMixin, MaintenanceCommandsMixin, ReaderCommandsMixin, ExportCommandsMixin,
):
    """Command-line interface for Bookmark Organizer Pro."""

    def __init__(self):
        from bookmark_organizer_pro.constants import ensure_directories
        ensure_directories()
        self.category_manager = CategoryManager()
        self.tag_manager = TagManager()
        self.bookmark_manager = BookmarkManager(self.category_manager, self.tag_manager)

    # ──────────────────────────────────────────────────────────────────
    # Parser construction
    # ──────────────────────────────────────────────────────────────────
    def _build_parser(self) -> _CLIParser:
        parser = _CLIParser(
            prog="bop",
            description=f"{APP_NAME} CLI v{APP_VERSION}",
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        parser.add_argument(
            "--version", "-V", action="version",
            version=f"{APP_NAME} v{APP_VERSION}",
        )

        sub = parser.add_subparsers(
            dest="command", metavar="command",
            parser_class=_CLIParser,
        )

        # ── Core ────────────────────────────────────────────────────
        p = sub.add_parser("list", help="List bookmarks (optionally filter by category)")
        p.add_argument("category", nargs="*", help="Category to filter by")
        p.add_argument("--all", action="store_true", dest="show_all", help="Show all bookmarks")
        p.set_defaults(func=self._cmd_list)

        p = sub.add_parser("add", help="Add a new bookmark")
        p.add_argument("url", help="URL to bookmark")
        p.add_argument("title", nargs="*", help="Bookmark title")
        p.add_argument("--json", action="store_true", help="Emit the result as JSON")
        p.set_defaults(func=self._cmd_add)

        p = sub.add_parser("delete", help="Move a bookmark to Trash by ID")
        p.add_argument("bookmark_id", type=int, help="Bookmark ID")
        p.add_argument("--force", "-y", "--yes", action="store_true", help=argparse.SUPPRESS)
        p.set_defaults(func=self._cmd_delete)

        p = sub.add_parser("trash", help="List, restore, or permanently purge Trash")
        p.add_argument("action", choices=["list", "restore", "purge"])
        p.add_argument("target", nargs="?", help="Bookmark ID, or 'all' for purge")
        p.set_defaults(func=self._cmd_trash)

        p = sub.add_parser("search", help="Search bookmarks")
        p.add_argument("query", nargs="+", help="Search query")
        p.set_defaults(func=self._cmd_search)

        p = sub.add_parser("import", help="Import bookmarks from a file or a folder of exports")
        p.add_argument("file", help="File or directory path to import")
        p.add_argument("--dry-run", action="store_true",
                       help="For a directory, show the batch plan without importing")
        p.add_argument("--duplicates", choices=["skip", "update", "merge"],
                       help="An address that's already saved: skip it (default), update it with the "
                            "imported title, folder, tags and notes, or merge in the imported tags "
                            "and notes (and the folder if it has none)")
        p.add_argument("--folder", action="append", metavar="NAME",
                       help="Bring in only rows from this source folder (repeatable; \"\" means "
                            "rows with no folder)")
        p.set_defaults(func=self._cmd_import)

        p = sub.add_parser("migration", help="Preflight or apply a competitor export")
        p.add_argument("action", choices=["preflight", "apply"], help="Parse only or import after preflight")
        p.add_argument("source", choices=["linkwarden", "karakeep", "raindrop", "readwise"])
        p.add_argument("file", help="Competitor export path")
        p.add_argument("--report", help="Optional JSON report output path")
        p.set_defaults(func=self._cmd_migration)

        p = sub.add_parser("export", help="Export bookmarks to file")
        p.add_argument("file", help="Output file path; the extension picks the format "
                                    "(.html, .json, .csv, .md, .xbel)")
        p.add_argument("--skip-unsafe-links", action="store_true",
                       help="HTML only: leave out javascript: and data: links")
        p.set_defaults(func=self._cmd_export)

        p = sub.add_parser("categories", help="List all categories")
        p.set_defaults(func=self._cmd_categories)

        p = sub.add_parser("tags", help="List all tags")
        p.set_defaults(func=self._cmd_tags)

        p = sub.add_parser("stats", help="Show statistics")
        p.set_defaults(func=self._cmd_stats)

        p = sub.add_parser("check", help="Check for broken links")
        p.set_defaults(func=self._cmd_check)

        p = sub.add_parser("help", help="Show help message")
        p.set_defaults(func=self._cmd_help)

        # ── AI ──────────────────────────────────────────────────────
        p = sub.add_parser("ai-audit", help="Inspect AI audit log")
        p.add_argument("action", nargs="?", default="learn-defaults",
                        help="Subcommand: stats | learn-defaults (default: learn-defaults)")
        p.add_argument("--min-confidence", type=float, default=0.7,
                        help="Ignore AI categories below this (default 0.7)")
        p.add_argument("--min-support", type=int, default=2,
                        help="Require >= N confident samples per domain (default 2)")
        p.add_argument("--json", action="store_true", dest="as_json",
                        help="Print the full machine-readable JSON report")
        p.add_argument("--out", help="Write the full JSON report to FILE")
        p.set_defaults(func=self._cmd_ai_audit)

        # ── v6.0.0 ─────────────────────────────────────────────────
        p = sub.add_parser("ingest", help="Extract text + reading time + language")
        p.add_argument("ids", nargs="*", type=int, help="Bookmark IDs (default: all)")
        p.add_argument("--templates", help="Optional JSON/YAML structured extraction templates")
        p.set_defaults(func=self._cmd_ingest)

        p = sub.add_parser("transcript", help="Opt-in fetch or remove a YouTube transcript")
        p.add_argument("bookmark_id", type=int, help="YouTube bookmark ID")
        p.add_argument(
            "--lang", "--language", dest="lang", default="en",
            help="Subtitle language, such as en or pt-BR",
        )
        p.add_argument("--timeout", type=int, default=60, help="Provider timeout in seconds (1-300)")
        p.add_argument("--remove", action="store_true", help="Remove the stored transcript")
        p.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable result")
        p.set_defaults(func=self._cmd_transcript)

        p = sub.add_parser("structured", help="Show structured metadata for a bookmark")
        p.add_argument("bookmark_id", type=int, help="Bookmark ID")
        p.add_argument("--json", action="store_true", dest="as_json", help="Print raw JSON payload")
        p.set_defaults(func=self._cmd_structured)

        p = sub.add_parser("snapshot", help="Capture a verified offline snapshot")
        p.add_argument("bookmark_id", type=int, help="Bookmark ID")
        p.set_defaults(func=self._cmd_snapshot)

        p = sub.add_parser("embed", help="Build/update vector embeddings")
        p.add_argument("ids", nargs="*", type=int, help="Bookmark IDs (default: all)")
        p.add_argument(
            "--model", dest="model",
            help="Embedding model name or key (default, granite, multilingual, nomic, minilm). "
                 "With no IDs the whole library is re-embedded and search switches once it's done",
        )
        from bookmark_organizer_pro.services.vector_store import FTS_PROFILE_NAMES
        p.add_argument(
            "--fts-profile", dest="fts_profile", choices=FTS_PROFILE_NAMES,
            help="Rebuild keyword search with this analyzer profile (vectors are kept, nothing is re-embedded)",
        )
        p.set_defaults(func=self._cmd_embed)

        p = sub.add_parser("semantic", help="Vector-only semantic search")
        p.add_argument("query", nargs="+", help="Search query")
        p.set_defaults(func=self._cmd_semantic)

        p = sub.add_parser(
            "similar",
            help="Saved bookmarks most like one, and where to file it (local index only)",
        )
        p.add_argument("bookmark_id", type=int, help="Bookmark ID")
        p.add_argument("--limit", type=int, default=10, help="How many similar bookmarks (default: 10)")
        p.add_argument("--json", dest="as_json", action="store_true", help="Print the result as JSON")
        p.set_defaults(func=self._cmd_similar)

        p = sub.add_parser("hybrid",help="Hybrid keyword + semantic (RRF) search")
        p.add_argument("query", nargs="+", help="Search query")
        p.add_argument("--limit", type=int, default=15, help="Results per page (default: 15)")
        p.add_argument("--offset", type=int, default=0, help="Skip this many results")
        p.set_defaults(func=self._cmd_hybrid)

        p = sub.add_parser("summarize", help="AI summary with inline citations")
        p.add_argument("bookmark_id", type=int, help="Bookmark ID")
        p.set_defaults(func=self._cmd_summarize)

        p = sub.add_parser("chat", help="Conversational REPL over your collection (RAG)")
        p.set_defaults(func=self._cmd_chat)

        p = sub.add_parser("ask", help="One-shot RAG question")
        p.add_argument("question", nargs="+", help="Question to ask")
        p.set_defaults(func=self._cmd_ask)

        p = sub.add_parser("lint-tags", help="Detect tag duplicates / casing drift")
        p.add_argument("--apply", action="store_true", help="Apply merge fixes")
        p.set_defaults(func=self._cmd_lint_tags)

        p = sub.add_parser("dups", help="Layered duplicate detector")
        p.add_argument("--category", default="",
                       help="Only compare bookmarks in this collection (avoids the pairwise cap)")
        p.add_argument("--json", action="store_true", help="Emit the report as JSON")
        p.add_argument("--final-address", action="store_true", dest="final_address",
                       help="Group links by where they redirect, as the last link check recorded")
        p.set_defaults(func=self._cmd_dups)

        p = sub.add_parser("urls", help="Repair bookmark addresses in bulk, previewed first")
        p.add_argument("action", choices=["replace", "https"],
                       help="replace: swap a host or address start; https: move http:// links that answer over https")
        p.add_argument("find", nargs="?", default="", help="Host (or, with --prefix, address start) to replace")
        p.add_argument("replace_with", nargs="?", default="", help="What to put in its place")
        p.add_argument("--prefix", action="store_true", help="Match the start of the address instead of the host")
        p.add_argument("--apply", action="store_true", help="Save the changes (a preview is the default)")
        p.add_argument("--json", action="store_true", dest="as_json", help="Machine-readable output")
        p.set_defaults(func=self._cmd_urls)

        p = sub.add_parser("doctor", help="Check saved files, dead-link records, the search index and backups")
        p.add_argument("--fix", action="store_true",
                       help="Fix what it finds: a safepoint first, and moved files go to backups/doctor")
        p.add_argument("--json", action="store_true", dest="as_json", help="Machine-readable output")
        p.set_defaults(func=self._cmd_doctor)

        p = sub.add_parser("scan", help="Dead-link scan")
        p.add_argument("--hours", type=int, default=0, help="Only scan unchecked for N hours")
        p.add_argument("--list", action="store_true", help="List saved results without checking anything")
        p.add_argument("--all", action="store_true",
                       help="With --list, include links marked good, dismissed, waiting or working again")
        p.set_defaults(func=self._cmd_scan)

        p = sub.add_parser("digest", help="On-this-day + rediscover + read-later view")
        p.set_defaults(func=self._cmd_digest)

        # ── Flows ───────────────────────────────────────────────────
        p = sub.add_parser("flow", help="Manage research-trail flows")
        p.add_argument("action", nargs="?", default="list",
                        choices=["list", "new", "add", "show"],
                        help="Action: list, new, add, show")
        p.add_argument("flow_args", nargs="*", help="Action-specific arguments")
        p.set_defaults(func=self._cmd_flow)

        # ── Feeds ───────────────────────────────────────────────────
        p = sub.add_parser("feed", help="Manage RSS/Atom feeds")
        p.add_argument("action", nargs="?", default="list",
                        choices=["list", "add", "remove", "fetch"],
                        help="Action: list, add, remove, fetch")
        p.add_argument("feed_args", nargs="*", help="Action-specific arguments")
        p.set_defaults(func=self._cmd_feed)

        p = sub.add_parser("jobs", help="Inspect and manage local capture/index jobs")
        p.add_argument("action", nargs="?", default="health",
                       choices=["health", "list", "retry", "clear"])
        p.add_argument("job_id", nargs="?", help="Job ID prefix for retry")
        p.add_argument("--type", dest="job_type", default="", help="Filter by job type")
        p.add_argument("--outcome", choices=["running", "success", "failure", "cancelled"])
        p.add_argument("--retryable", action="store_true", help="Show retryable jobs only")
        p.add_argument("--limit", type=int, default=50)
        p.add_argument("--json", action="store_true", dest="as_json")
        p.set_defaults(func=self._cmd_jobs)

        p = sub.add_parser("imports", help="Inspect, retry, cancel, or roll back import sessions")
        p.add_argument("action", nargs="?", default="list",
                       choices=["list", "show", "rejected", "retry", "cancel", "rollback"])
        p.add_argument("session_id", nargs="?", help="Import session ID prefix")
        p.add_argument("--limit", type=int, default=50)
        p.add_argument("--out", help="Write rejected rows to this CSV file")
        p.add_argument("--json", action="store_true", dest="as_json")
        p.set_defaults(func=self._cmd_import_sessions)

        # ── Importers ──────────────────────────────────────────────
        _importer_usage = {
            "import-pocket": "import-pocket <file>",
            "import-firefox-backup": "import-firefox-backup <file>",
            "import-readwise": "import-readwise <csv>",
            "import-pinboard": "import-pinboard <json>",
            "import-instapaper": "import-instapaper <csv>",
            "import-reddit": "import-reddit <json>",
            "import-matter": "import-matter <path_to_matter_export.csv>",
            "import-zotero": "import-zotero <path_to_zotero_export.rdf>",
            "import-wallabag": "import-wallabag <path_to_wallabag_export.json>",
            "import-arc": "import-arc <path_to_StorableSidebar.json>",
            "import-omnivore": "import-omnivore <export.zip|directory|metadata_0.json>",
        }
        for name, helptext in [
            ("import-pocket", "Import Pocket export (HTML, CSV or JSON)"),
            ("import-firefox-backup", "Import Firefox bookmarkbackups JSON"),
            ("import-readwise", "Import Readwise Reader CSV"),
            ("import-pinboard", "Import Pinboard JSON export"),
            ("import-instapaper", "Import Instapaper CSV export"),
            ("import-reddit", "Import Reddit saved.json"),
            ("import-matter", "Import Matter export CSV"),
            ("import-zotero", "Import Zotero RDF export"),
            ("import-wallabag", "Import Wallabag JSON export"),
            ("import-arc", "Import Arc Browser StorableSidebar.json"),
            ("import-omnivore", "Import an Omnivore export (zip, folder, or metadata JSON)"),
        ]:
            p = sub.add_parser(name, help=helptext)
            p.add_argument("file", nargs="?", help="File to import")
            p.set_defaults(
                func=getattr(self, f"_cmd_{name.replace('-', '_')}"),
                _usage_hint=_importer_usage[name],
            )

        p = sub.add_parser("import-csv", help="Import any CSV export with a URL column")
        p.add_argument("file", nargs="?", help="CSV file to import")
        p.add_argument("--map", action="append", metavar="FIELD=COLUMN",
                       help="Override a column mapping, e.g. --map url=Address (repeatable)")
        p.add_argument("--show-columns", action="store_true",
                       help="Print the header row and the detected mapping, then exit")
        p.set_defaults(func=self._cmd_import_csv, _usage_hint="import-csv <csv> [--map field=column]")

        p = sub.add_parser("import-browser",
                          help="Import bookmarks from Chrome/Firefox/Edge/Brave/Vivaldi/Opera/Zen profiles")
        p.add_argument("browser", nargs="?",
                       choices=["chrome", "firefox", "edge", "brave", "vivaldi", "opera", "zen",
                                "edge-collections"],
                       help="Browser to import from (auto-detect if omitted); edge-collections reads "
                            "the Collections every Edge profile kept")
        p.add_argument("--profile", help="Profile name (default: Default)")
        p.set_defaults(func=self._cmd_import_browser)

        # ── Exporters ──────────────────────────────────────────────
        p = sub.add_parser("zip-export", help="Per-bookmark or whole-collection ZIP export")
        p.add_argument("target", nargs="?", default="all", help="Bookmark ID or 'all'")
        p.add_argument("path", nargs="?", help="Output path")
        p.set_defaults(func=self._cmd_zip_export)

        p = sub.add_parser("obsidian-export", help="Export to Obsidian vault")
        p.add_argument("vault_path", nargs="?", help="Path to Obsidian vault")
        p.add_argument("--tag", help="Filter by tag")
        p.add_argument("--category", help="Filter by category")
        p.add_argument("--since", help="Filter by date")
        p.set_defaults(func=self._cmd_obsidian_export)

        p = sub.add_parser("epub-export", help="Export bookmarks as EPUB")
        p.add_argument("--title", default="Bookmark Collection", help="EPUB title")
        p.add_argument("--output", help="Output path")
        p.add_argument("--tag", help="Filter by tag")
        p.add_argument("--language", help="Book language tag such as en or pt-BR "
                                          "(default: the pages' most common language)")
        p.set_defaults(func=self._cmd_epub_export)

        p = sub.add_parser("atom-export", help="Export Atom feed")
        p.add_argument("--title", default="Bookmarks", help="Feed title")
        p.add_argument("--output", help="Output path")
        p.add_argument("--tag", help="Filter by tag")
        p.set_defaults(func=self._cmd_atom_export)

        p = sub.add_parser("json-feed", help="Export JSON Feed")
        p.add_argument("--title", default="Bookmarks", help="Feed title")
        p.add_argument("--output", help="Output path")
        p.add_argument("--tag", help="Filter by tag")
        p.set_defaults(func=self._cmd_json_feed)

        p = sub.add_parser("opds-export", help="Export OPDS 1.2 acquisition feed")
        p.add_argument("--title", default="Bookmarks", help="Feed title")
        p.add_argument("--output", help="Output path")
        p.add_argument("--tag", help="Filter by tag")
        p.add_argument("--catalog-url", default="", help="Catalog URL")
        p.set_defaults(func=self._cmd_opds_export)

        p = sub.add_parser("opds2-export", help="Export OPDS 2.0 JSON-LD acquisition feed")
        p.add_argument("--title", default="Bookmarks", help="Feed title")
        p.add_argument("--output", help="Output path")
        p.add_argument("--tag", help="Filter by tag")
        p.add_argument("--catalog-url", default="", help="Catalog URL")
        p.set_defaults(func=self._cmd_opds2_export)

        p = sub.add_parser("graph-export", help="Export bookmark relationship graph JSON")
        p.add_argument("--output", help="Output path")
        p.add_argument("--limit", type=int, default=300, help="Max bookmarks (default 300)")
        p.set_defaults(func=self._cmd_graph_export)

        p = sub.add_parser("zotero-export", help="Export as Zotero RDF")
        p.add_argument("output", nargs="?", help="Output path")
        p.set_defaults(func=self._cmd_zotero_export)

        # ── Crypto ─────────────────────────────────────────────────
        p = sub.add_parser("encrypt", help="Encrypt a JSON file with AES-256-GCM")
        p.add_argument("passphrase", nargs="?", help="Encryption passphrase")
        p.add_argument("src", nargs="?", help="Source JSON file")
        p.add_argument("dst", nargs="?", help="Destination file")
        p.add_argument("--no-recovery", dest="recovery", action="store_false",
                       default=True, help="Skip recovery key generation")
        p.set_defaults(func=self._cmd_encrypt)

        p = sub.add_parser("decrypt", help="Decrypt an encrypted JSON file")
        p.add_argument("passphrase", nargs="?", help="Decryption passphrase")
        p.add_argument("src", nargs="?", help="Source encrypted file")
        p.add_argument("dst", nargs="?", help="Destination file")
        p.add_argument("--recovery-key", help="Decrypt using recovery key instead of passphrase")
        p.set_defaults(func=self._cmd_decrypt)

        # ── Read-later ─────────────────────────────────────────────
        p = sub.add_parser("read-later", help="Manage read-later queue")
        p.add_argument("action", choices=["add", "next", "done", "list"],
                        help="Action: add, next, done, list")
        p.add_argument("bookmark_id", nargs="?", type=int, help="Bookmark ID")
        p.set_defaults(func=self._cmd_read_later)

        # ── Reminders ──────────────────────────────────────────────
        p = sub.add_parser("remind", help="Set, clear or list remind-on dates")
        p.add_argument("action", choices=["set", "clear", "due", "list"],
                       help="Action: set, clear, due, list")
        p.add_argument("bookmark_id", nargs="?", type=int, help="Bookmark ID (set, clear)")
        p.add_argument("date", nargs="?", help="YYYY-MM-DD, or +N for N days from today (set)")
        p.set_defaults(func=self._cmd_remind)

        # ── Reader ─────────────────────────────────────────────────
        p = sub.add_parser("reader", help="Manage reader highlights/notes")
        p.add_argument("action", nargs="?", default=None,
                        choices=["list", "add", "note", "delete", "due", "review", "export",
                                 "import", "link"],
                        help="Action: list, add, note, delete, due, review, export, import, link")
        p.add_argument("reader_args", nargs="*", help="Action-specific arguments")
        p.add_argument("--color", default="",
                        choices=["yellow", "green", "blue", "pink"],
                        help="Filter color, or highlight color for add (default: yellow for add)")
        p.add_argument("--note", default="", help="Note text")
        p.add_argument("--text", default="", help="Filter selected highlight text")
        p.add_argument("--note-filter", default="", help="Filter highlight notes")
        p.add_argument("--tag", default="", help="Filter highlight tags")
        p.add_argument("--bookmark-id", type=int, help="Filter the global workspace by bookmark ID")
        p.add_argument(
            "--review", default="all",
            choices=["all", "new", "due", "scheduled", "reviewed"],
            help="Filter review state",
        )
        p.add_argument(
            "--anchor", default="all",
            choices=["all", "anchored", "reanchored", "orphaned", "unverified"],
            help="Filter anchor state",
        )
        p.add_argument("--limit", type=int, default=50, help="Global workspace page size")
        p.add_argument("--offset", type=int, default=0, help="Global workspace page offset")
        p.add_argument("--output", help="Export output directory")
        p.add_argument("--format", choices=["markdown", "csv", "json", "jsonld"], default="markdown",
                        help="Reader export format; jsonld is W3C Web Annotation (default: markdown)")
        p.add_argument("--template", help="JSON annotation export template")
        p.add_argument("--changed-since", help="Only export highlights modified at/after ISO timestamp")
        p.set_defaults(func=self._cmd_reader)

        # ── Servers ────────────────────────────────────────────────
        p = sub.add_parser("api-server", help="Run the local HTTP API")
        p.add_argument("--port", type=int, default=8765, help="Port number (default 8765)")
        p.set_defaults(func=self._cmd_api_server)

        p = sub.add_parser("credentials", help="List, rotate, or revoke local access credentials")
        p.add_argument("action", nargs="?", default="list",
                        choices=["list", "rotate", "revoke"],
                        help="Action (default: list)")
        p.add_argument(
            "credential_id", nargs="?", default="",
            help="Credential ID or a unique prefix (default: the only active REST credential)",
        )
        p.set_defaults(func=self._cmd_credentials)

        p = sub.add_parser("mcp-server", help="Run the MCP server (stdio)")
        p.set_defaults(func=self._cmd_mcp_server)

        p = sub.add_parser("mcp-status", help="Report which MCP transport would be used")
        p.add_argument("--json", action="store_true", help="Emit the status as JSON")
        p.set_defaults(func=self._cmd_mcp_status)

        p = sub.add_parser("mcp-http-server", help="Run the MCP Streamable HTTP server")
        p.add_argument("--host", default="127.0.0.1", help="Host (default 127.0.0.1)")
        p.add_argument("--port", type=int, default=8766, help="Port (default 8766)")
        p.add_argument("--path", default="/mcp", help="Endpoint path (default /mcp)")
        p.set_defaults(func=self._cmd_mcp_http_server)

        # ── Data ───────────────────────────────────────────────────
        p = sub.add_parser("sqlite-migrate", help="Copy JSON bookmarks into SQLite DB")
        p.add_argument("--source", help="Source JSON file")
        p.add_argument("--dest", help="Destination SQLite DB")
        p.set_defaults(func=self._cmd_sqlite_migrate)

        p = sub.add_parser("recovery-bundle", help="Create or restore a full-library backup")
        p.add_argument("action", choices=["create", "validate", "restore", "checkpoints"])
        p.add_argument(
            "path", nargs="?",
            help="Recovery bundle ZIP path (checkpoints lists the ones each restore saved)",
        )
        p.add_argument(
            "--apply", action="store_true",
            help="Apply a verified restore (restore is validation-only by default)",
        )
        p.add_argument(
            "--into", metavar="FOLDER",
            help="Restore into this folder instead of the library, as a Trash purge bundle needs",
        )
        p.set_defaults(func=self._cmd_recovery_bundle)

        p = sub.add_parser("updates", help="Manage update policy")
        p.add_argument("action", nargs="?", default="status",
                        choices=["status", "check", "configure", "download",
                                 "staged", "clean-staged", "plan", "apply"],
                        help="Action (default: status)")
        p.add_argument("--dry-run", "--preflight", action="store_true",
                        dest="dry_run", help="Preflight check only")
        # configure options
        p.add_argument("--enable", action="store_true", default=None,
                        dest="updates_enable", help="Enable updates")
        p.add_argument("--disable", action="store_true", default=None,
                        dest="updates_disable", help="Disable updates")
        p.add_argument("--metadata-url", help="Metadata URL")
        p.add_argument("--targets-url", help="Targets URL")
        p.add_argument("--channel", help="Update channel")
        p.add_argument("--allow-prerelease", action="store_true", default=None,
                        dest="allow_prerelease", help="Allow prerelease")
        p.add_argument("--no-prerelease", action="store_true", default=None,
                        dest="no_prerelease", help="Disallow prerelease")
        p.set_defaults(func=self._cmd_updates)

        # ── Collections ────────────────────────────────────────────
        p = sub.add_parser("smart-collections", help="Manage smart collections")
        p.add_argument("action", nargs="?", default="list",
                        choices=["list", "eval", "create", "update"],
                        help="Action: list, eval, create, update")
        p.add_argument(
            "collection_id",
            nargs="?",
            help="Collection ID/prefix, or collection name for create",
        )
        p.add_argument("--name", help="Replacement name for update")
        p.add_argument("--icon", help="Collection icon")
        p.add_argument("--tags", help="Comma-separated tags")
        p.add_argument("--categories", help="Comma-separated categories")
        p.add_argument("--domains", help="Comma-separated exact domains")
        p.add_argument("--content-types", help="Comma-separated content types")
        p.add_argument("--keywords", help="Comma-separated keywords")
        p.add_argument("--after", help="ISO-8601 lower date bound")
        p.add_argument("--before", help="ISO-8601 upper date bound")
        p.add_argument(
            "--read-later-only",
            action=argparse.BooleanOptionalAction,
            default=None,
        )
        p.add_argument(
            "--has-snapshot",
            action=argparse.BooleanOptionalAction,
            default=None,
        )
        p.add_argument(
            "--reader-state",
            choices=["unread", "in_progress", "finished"],
            help="Filter by persisted reader state",
        )
        p.set_defaults(func=self._cmd_smart_collections)

        p = sub.add_parser("repairs", help="Manage declarative extraction repairs")
        p.add_argument("action", nargs="?", default="list",
                       choices=["list", "preview", "add", "remove"],
                       help="Action (default: list)")
        p.add_argument("--url", help="Page URL to preview a repair against")
        p.add_argument("--html", help="Local HTML file to preview a repair against")
        p.add_argument("--domain", action="append", default=[],
                       help="Domain the repair applies to (repeatable)")
        p.add_argument("--keep", help="Selector for the element holding the article body")
        p.add_argument("--drop", action="append", default=[],
                       help="Selector for boilerplate to remove (repeatable)")
        p.add_argument("--name", help="Name of the repair to add or remove")
        p.add_argument("--max-length", type=int, dest="max_length",
                       help="Cap on repaired text length")
        p.add_argument("--json", action="store_true", dest="as_json", help="Machine-readable output")
        p.set_defaults(func=self._cmd_extraction_repairs)

        p = sub.add_parser("rules", help="Preview and apply declarative organization rules")
        p.add_argument(
            "action", nargs="?", default="list",
            choices=["list", "preview", "apply", "undo", "import", "export", "enable", "disable", "suggest"],
            help="Action (default: list)",
        )
        p.add_argument("target", nargs="?", help="Rule ID/name or JSON path for import/export")
        p.add_argument("--replace", action="store_true", help="Replace existing rules during import")
        p.add_argument("--min-support", type=int, default=3,
                       help="Bookmarks that must agree before a rule is suggested (default: 3)")
        p.add_argument("--adopt", action="store_true",
                       help="Save every suggested rule instead of only listing them")
        p.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable output")
        p.set_defaults(func=self._cmd_organization_rules)

        p = sub.add_parser("nl-query", help="Natural language query")
        p.add_argument("query", nargs="*", help="Natural language query")
        p.set_defaults(func=self._cmd_nl_query)

        return parser

    # ──────────────────────────────────────────────────────────────────
    # Dispatch
    # ──────────────────────────────────────────────────────────────────
    def run(self, args: List[str]) -> int:
        """Run a CLI command. Returns a process exit code (0 = success)."""
        parser = self._build_parser()

        if not args:
            self._print_help()
            return 0

        try:
            ns = parser.parse_args(args)
        except SystemExit as exc:
            return exc.code if isinstance(exc.code, int) else 2

        if not hasattr(ns, "func"):
            self._print_help()
            return 0

        try:
            result = ns.func(ns)
        except KeyboardInterrupt:
            self._error("Interrupted")
            return 130
        except Exception as exc:
            log.error(f"Command '{ns.command}' failed", exc_info=True)
            self._error(f"Error: {exc}")
            return 1
        return result if isinstance(result, int) else 0

    def _print_help(self, ns=None):
        """Print help message"""
        print(f"""
{APP_NAME} CLI v{APP_VERSION}

Usage: python main.py [command] [options]

Commands:
  list [category]        List bookmarks (optionally filter by category)
  add <url> [title]      Add a new bookmark
  delete <id>            Move a bookmark to Trash by ID
  trash <action> [id]    List, restore, or recovery-backed purge Trash
  search <query>         Search bookmarks
  import <file>          Import bookmarks from file (HTML/JSON/Firefox JSONLZ4)
  migration <preflight|apply> <linkwarden|karakeep|raindrop|readwise> <file>
                         Report migration fidelity before a reversible import
  export <file>          Export bookmarks to file
  categories             List all categories
  tags                   List all tags
  stats                  Show statistics
  ai-audit [sub]         Inspect AI audit log; 'ai-audit learn-defaults' mines
                         default-category improvements from past AI runs
  check                  Check for broken links
  help                   Show this help message

v6.0.0 commands:
  ingest [id...]                Extract text + reading time + language for bookmarks
  transcript <id>               Opt-in fetch/remove a bounded YouTube transcript
  structured <id>               Show structured metadata extracted from templates
  snapshot <id>                 Capture a verified offline snapshot of a bookmark
  embed [id...]                 Build/update vector embeddings (uses ingested text)
  embed --fts-profile NAME      Rebuild keyword search with another analyzer profile
  semantic <query>              Vector-only semantic search
  similar <id> [--json]         Nearest saved bookmarks and category suggestions
  hybrid <query>               Hybrid keyword + semantic (RRF) search
  summarize <id>                AI summary with inline [#cN] citations
  chat                          Conversational REPL over your collection (RAG)
  ask <question>                One-shot RAG question against your collection
  lint-tags [--apply]           Detect tag duplicates / casing drift; --apply merges
  dups                          Layered duplicate detector (URL + SimHash + embedding)
  doctor [--fix] [--json]       Check saved files, dead-link records, index and backups
  scan [--hours N]              Dead-link scan (default: full library)
  scan --list [--all]           Show saved dead-link results and their review state
  digest                        On-this-day + rediscover + read-later view
  flow {{list|new|add|show}}    Manage research-trail flows
  feed {{list|add|fetch|remove}} Manage RSS/Atom feeds
  jobs {{health|list|retry|clear}} Inspect and manage local capture/index jobs
  import-pocket <file>          Import Pocket export (HTML, CSV or JSON)
  import-firefox-backup <file>  Import Firefox bookmarkbackups JSON
  import-readwise <csv>         Import Readwise Reader CSV
  import-pinboard <json>        Import Pinboard JSON export
  import-instapaper <csv>       Import Instapaper CSV export
  import-reddit <json>          Import Reddit saved.json
  import-wallabag <json>        Import Wallabag JSON export
  import-arc <json>             Import Arc Browser StorableSidebar.json
  opds-export [--output PATH]   Export an OPDS 1.2 acquisition feed
  graph-export [--output PATH]  Export bookmark relationship graph JSON
  zip-export [id|all] [path]    Per-bookmark or whole-collection ZIP export
  encrypt <pass> [src] [dst]    Encrypt a JSON file with AES-256-GCM
  decrypt <pass> <src> [dst]    Decrypt an encrypted JSON file
  read-later {{add|next|done|list}} <id>   Manage the read-later queue
  remind {{set|clear|due|list}} [id] [date]  Set or list remind-on dates (+N = N days)
  reader {{list|add|note|delete|due|review|export}}   Manage reader highlights/notes
    export <id|all> [--format markdown|csv|json] [--template FILE] [--changed-since ISO]
  smart-collections {{list|eval|create|update}}
                                Manage validated saved collection filters.
  rules {{list|preview|apply|undo|import|export|enable|disable}}
                                Preview, apply, undo, and transfer organization rules.
  api-server [--port N]          Run the local HTTP API for the browser extension
  mcp-server                    Run the MCP server (stdio) for compatible clients.
  mcp-http-server [--host H] [--port N] [--path /mcp]
                                Run the MCP Streamable HTTP server on loopback.
  sqlite-migrate [--source JSON] [--dest DB]
                                Copy JSON bookmarks into an opt-in SQLite DB.
  updates [status|check|configure|download|staged|clean-staged|plan|apply [--dry-run]]
                                Manage disabled-by-default update policy.

Examples:
  python main.py list
  python main.py add https://example.com "Example Site"
  python main.py hybrid "python async tutorials"
  python main.py ingest        # ingest all
  python main.py structured 42 # show structured metadata
  python main.py mcp-server    # expose to an MCP-compatible client
  python main.py mcp-http-server --port 8766
  python main.py sqlite-migrate
  python main.py updates status
""")

    # ──────────────────────────────────────────────────────────────────
    # Core command handlers
    # ──────────────────────────────────────────────────────────────────
    def _cmd_help(self, ns: argparse.Namespace):
        """Show help."""
        self._print_help()

    def _cmd_list(self, ns: argparse.Namespace):
        """List bookmarks"""
        show_all = ns.show_all
        if ns.category:
            category = " ".join(ns.category)
            bookmarks = self.bookmark_manager.get_bookmarks_by_category(category)
            print(f"\nBookmarks in '{category}':")
        else:
            bookmarks = self.bookmark_manager.get_all_bookmarks()
            print(f"\nAll Bookmarks ({len(bookmarks)}):")

        limit = len(bookmarks) if show_all else 50
        for bm in bookmarks[:limit]:
            pin = "\U0001f4cc " if bm.is_pinned else ""
            print(f"  [{bm.id}] {pin}{bm.title[:50]}")
            print(f"       {bm.url[:60]}")
            if bm.tags:
                print(f"       Tags: {', '.join(bm.tags)}")
            print()
        if not show_all and len(bookmarks) > limit:
            print(f"  Showing {limit} of {len(bookmarks)}. Use --all to see everything.")

    def _cmd_add(self, ns: argparse.Namespace):
        """Add a bookmark"""
        url = ns.url
        title = " ".join(ns.title) if ns.title else url

        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        result = self.bookmark_manager.add_bookmark_result(
            url=url,
            title=title,
            category="Uncategorized / Needs Review",
        )
        bookmark = result.bookmark
        as_json = bool(getattr(ns, "json", False))
        if bookmark is None:
            if as_json:
                print(json.dumps({"added": False, "already_exists": False,
                                  "error": "invalid URL"}, indent=2))
                return 1
            self._error("Could not add bookmark: invalid URL")
            return 1

        if as_json:
            print(json.dumps({
                "added": result.created,
                "already_exists": result.already_exists,
                "id": bookmark.id,
                "url": bookmark.url,
                "title": bookmark.title,
                "category": bookmark.category,
            }, indent=2))
            return 0

        if result.already_exists:
            print(f"• Already saved: {bookmark.title}")
            print(f"  URL: {bookmark.url}")
            print(f"  ID: {bookmark.id}")
            return 0

        print(f"✓ Added: {bookmark.title}")
        print(f"  URL: {bookmark.url}")
        print(f"  ID: {bookmark.id}")
        return 0

    def _cmd_delete(self, ns: argparse.Namespace):
        """Move a bookmark to persistent Trash without prompting."""
        bm_id = ns.bookmark_id
        bookmark = self.bookmark_manager.get_bookmark(bm_id)
        if not bookmark:
            self._error(f"Error: Bookmark with ID {bm_id} not found")
            return 1

        if not self.bookmark_manager.delete_bookmark(bm_id):
            return self._failure(f"Error: Bookmark with ID {bm_id} could not be moved to Trash")
        print(f"✓ Moved to Trash: {bookmark.title}")
        return 0

    def _cmd_trash(self, ns: argparse.Namespace):
        """List, restore, or permanently purge trashed bookmarks."""
        action = ns.action
        target = str(ns.target or "").strip().lower()
        if action == "list":
            if target:
                return self._usage_error("trash list does not accept a bookmark ID")
            bookmarks = self.bookmark_manager.get_trash()
            if not bookmarks:
                print("Trash is empty")
                return 0
            print(f"Trash ({len(bookmarks)}):")
            for bookmark in bookmarks:
                archive_state = "archived" if bookmark.is_archived else "not archived"
                print(
                    f"  [{bookmark.id}] {bookmark.title[:60]} | "
                    f"deleted {bookmark.deleted_at} | {archive_state}"
                )
            return 0
        if not target:
            return self._usage_error(f"trash {action} requires a bookmark ID")
        if action == "restore":
            if target == "all":
                return self._usage_error("trash restore requires one bookmark ID")
            try:
                bookmark_id = int(target)
            except ValueError:
                return self._usage_error("trash restore requires a numeric bookmark ID")
            if not self.bookmark_manager.restore_from_trash(bookmark_id):
                return self._failure(f"Trashed bookmark {bookmark_id} could not be restored")
            print(f"✓ Restored bookmark {bookmark_id} from Trash")
            return 0
        if target == "all":
            bookmark_ids = None
        else:
            try:
                bookmark_ids = [int(target)]
            except ValueError:
                return self._usage_error("trash purge requires a numeric bookmark ID or 'all'")
        result = self.bookmark_manager.purge_trash(bookmark_ids)
        if result.recovery_bundle:
            print(f"Recovery bundle: {result.recovery_bundle}")
        for path in result.skipped_paths:
            self._error(f"Warning: left a file outside the library folder in place: {path}")
        if result.skipped_ids:
            print(format_plural(
                "Skipped {count} bookmark that left Trash during the purge: {ids}",
                "Skipped {count} bookmarks that left Trash during the purge: {ids}",
                len(result.skipped_ids), count=len(result.skipped_ids),
                ids=", ".join(str(bookmark_id) for bookmark_id in result.skipped_ids),
            ))
        if not result.success:
            for error in result.errors or ("No bookmarks were purged",):
                self._error(f"Trash purge failed: {error}")
            return 1
        print("✓ " + format_plural(
            "Permanently purged {count} bookmark from Trash",
            "Permanently purged {count} bookmarks from Trash",
            result.purged_count, count=result.purged_count,
        ))
        return 0

    def _cmd_search(self, ns: argparse.Namespace):
        """Search bookmarks"""
        query = " ".join(ns.query)
        results, diagnostics = self.bookmark_manager.search_bookmarks_with_diagnostics(query)
        if diagnostics:
            self._error("Invalid search query:")
            for diagnostic in diagnostics:
                self._error(f"  {diagnostic.display}")
            return 2

        print(f"\nSearch results for '{query}' ({len(results)} found):")
        for bm in results[:20]:
            print(f"  [{bm.id}] {bm.title[:50]}")
            print(f"       {bm.domain} | {bm.category}")
        return 0

    def _cmd_ai_audit(self, ns: argparse.Namespace):
        """Inspect the AI audit log and mine default-pattern improvements."""
        import json as _json
        from bookmark_organizer_pro.services.ai_audit_log import (
            analyze_for_default_improvements, get_audit_stats,
        )

        sub = ns.action

        if sub == "stats":
            print(_json.dumps(get_audit_stats(), indent=2, ensure_ascii=False))
            return 0

        if sub not in ("learn-defaults", "defaults", "learn"):
            return self._usage_error(f"Unknown ai-audit subcommand: {sub}")

        min_conf = ns.min_confidence
        min_support = ns.min_support

        report = analyze_for_default_improvements(
            min_confidence=min_conf, min_support=min_support)

        if ns.out:
            out_path = ns.out
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_text(
                _json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"Wrote full report to {out_path}")

        if ns.as_json:
            print(_json.dumps(report, indent=2, ensure_ascii=False))
            return 0

        # Human-readable summary.
        s = report["summary"]
        print(f"\nAI categorization vs. shipped defaults "
              f"({report['categorize_entries_with_evaluation']} evaluated, "
              f"{report['unique_domains']} domains, conf>={min_conf}, support>={min_support}):")
        print(f"  + add patterns:    {s['add_patterns']}  (defaults missed; AI was confident)")
        print(f"  ~ review patterns: {s['review_patterns']}  (defaults disagree with AI)")
        print(f"  = confirmed:       {s['confirmed']}  (defaults already correct)\n")

        if report["add_patterns"]:
            print("Top default patterns to ADD (domain → category, support, avg-conf):")
            for r in report["add_patterns"][:30]:
                print(f"  domain:{r['domain']:<32} → {r['suggested_category']:<28} "
                      f"(n={r['support']}, conf={r['avg_confidence']})")
        if report["review_patterns"]:
            print("\nExisting defaults the AI consistently DISAGREES with "
                  "(⚠ = likely AI artifact, do not auto-apply):")
            for r in report["review_patterns"][:20]:
                flag = f"  ⚠ {r['suspect_reason']}" if r.get("suspect") else ""
                print(f"  {r['domain']:<30} default={r['current_default']!r} "
                      f"→ AI={r['suggested_category']!r} "
                      f"(n={r['support']}, share={r.get('share', 0):.0%}, "
                      f"conf={r['avg_confidence']}){flag}")
        if report["summary"].get("suspect_flagged"):
            flagged = report["summary"]["suspect_flagged"]
            print("\n  (" + format_plural(
                "{count} candidate flagged suspect as search-engine/portal or sensitive reclassification",
                "{count} candidates flagged suspect as search-engine/portal or sensitive reclassification",
                flagged, count=flagged,
            ) + ")")
        print()
        return 0

    def _cmd_categories(self, ns: argparse.Namespace):
        """List categories"""
        counts = self.bookmark_manager.get_category_counts()

        print(f"\nCategories ({len(counts)}):")
        for cat, count in sorted(counts.items(), key=lambda x: -x[1]):
            icon = get_category_icon(cat)
            print(f"  {icon} {cat}: {count}")

    def _cmd_tags(self, ns: argparse.Namespace):
        """List tags"""
        counts = self.bookmark_manager.get_tag_counts()

        print(f"\nTags ({len(counts)}):")
        for tag, count in sorted(counts.items(), key=lambda x: -x[1])[:30]:
            print(f"  #{tag}: {count}")

    def _cmd_stats(self, ns: argparse.Namespace):
        """Show statistics"""
        stats = self.bookmark_manager.get_statistics()

        print(f"""
Bookmark Statistics
═══════════════════
Total Bookmarks:  {stats['total_bookmarks']}
Categories:       {stats['total_categories']}
Tags:             {stats['total_tags']}
Duplicates:       {stats['duplicate_bookmarks']}
Broken Links:     {stats['broken']}
Uncategorized:    {stats['uncategorized']}
With Tags:        {stats['with_tags']}
With Notes:       {stats['with_notes']}
Pinned:           {stats['pinned']}
Archived:         {stats['archived']}

Top Domains:
""")
        for domain, count in stats["top_domains"][:10]:
            print(f"  {domain}: {count}")

    # ──────────────────────────────────────────────────────────────────
    # v6.0.0 commands
    # ──────────────────────────────────────────────────────────────────
    def _ai_config(self):
        from bookmark_organizer_pro.ai import AIConfigManager
        if not hasattr(self, "_ai_cfg"):
            self._ai_cfg = AIConfigManager()
        return self._ai_cfg

    def _embedder(self):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService
        if not hasattr(self, "_emb"):
            self._emb = EmbeddingService()
        return self._emb

    def _vector_store(self):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService
        from bookmark_organizer_pro.services.vector_store import VectorStore
        if not hasattr(self, "_vstore"):
            def _source_digest(bookmark_id: int):
                bookmark = self.bookmark_manager.get_bookmark(bookmark_id)
                if bookmark is None:
                    return None
                return EmbeddingService.bookmark_source_digest(bookmark)

            self._vstore = VectorStore(
                self._embedder(),
                source_digest_resolver=_source_digest,
            )
        return self._vstore

    def _bookmark_ids_from_ns(self, ns: argparse.Namespace):
        """Extract bookmark IDs from namespace; empty list means all."""
        ids = getattr(ns, "ids", None) or []
        if not ids:
            return [b.id for b in self.bookmark_manager.get_all_bookmarks()]
        return ids

    def _cmd_ingest(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.ingest import ContentIngestor
        from bookmark_organizer_pro.services.reader_suitability import SUITABLE
        verdicts = Counter()
        template_path = getattr(ns, "templates", None)
        templates = None
        if template_path:
            from bookmark_organizer_pro.services.extraction_templates import load_extraction_templates
            problems: list[str] = []
            templates = load_extraction_templates(template_path, problems=problems)
            for problem in problems:
                self._error(f"Warning: {problem}")
        ing = ContentIngestor(template_path=template_path, templates=templates)
        ids = self._bookmark_ids_from_ns(ns)
        ok = updated = missing = 0
        for bid in ids:
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                missing += 1
                continue
            r = ing.ingest_bookmark(bm)
            ok += int(r.success)
            if r.apply_to(bm):
                updated += 1
            if r.suitability is not None:
                verdicts[r.suitability.state] += 1
                # Name pages only when some were asked for, not for a whole library.
                if ns.ids and r.suitability.state != SUITABLE:
                    reason = r.suitability.reason.replace("_", " ")
                    print(f"  [{bid}] {r.suitability.state}: {reason}")
        if updated:
            self.bookmark_manager.save_bookmarks()
        print(f"Ingested {ok}/{len(ids)} bookmarks; {updated} updated.")
        if verdicts:
            print("Reader View: " + ", ".join(f"{count} {state}" for state, count in verdicts.items()))
        if missing:
            return self._failure(format_plural(
                "{count} requested bookmark was not found",
                "{count} requested bookmarks were not found",
                missing, count=missing,
            ))
        return 0

    def _switch_fts_profile(self, profile: str) -> int:
        """Move keyword search to another analyzer profile as a new index generation."""
        from bookmark_organizer_pro.services.vector_store import FTS_PROFILES, language_model_home

        spec = FTS_PROFILES[profile]
        result = self._vector_store().rebuild_fts(profile)
        if result["ok"]:
            print(f"Keyword search now uses the {spec['label']} profile "
                  f"(generation {result['generation_id'][:8]}). Vectors were kept as they were.")
            return 0
        messages = {
            "model_missing": (
                f"The {spec['label']} profile needs its tokenizer model in "
                f"{language_model_home() / spec.get('model', '')}. Nothing is downloaded. "
                "Put the model there (or set LANCE_LANGUAGE_MODEL_HOME) and run this again."
            ),
            "lancedb_unavailable": "Keyword search profiles need LanceDB, which isn't installed.",
            "index_not_ready": "There's no current search index to rebuild. Run bop embed first.",
            "generation_table_missing": "The search index files are missing. Run bop embed to rebuild them.",
            "build_failed": (
                f"The {spec['label']} keyword index didn't pass its checks, "
                "so search keeps using the one it had. The log has the details."
            ),
            "index_changed": (
                f"The search index changed while the {spec['label']} keyword index was being built, "
                "so search keeps using the one it had. Run this again."
            ),
        }
        return self._failure(messages.get(result["reason"], f"Keyword index rebuild failed: {result['reason']}"))

    def _cmd_embed(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.embeddings import EmbeddingService, RECOMMENDED_MODELS
        if getattr(ns, "fts_profile", None):
            return self._switch_fts_profile(ns.fts_profile)
        model_name = None
        if ns.model:
            key = ns.model
            if key in RECOMMENDED_MODELS:
                model_name = RECOMMENDED_MODELS[key]["model"]
            else:
                model_name = key
        if model_name and not getattr(ns, "ids", None):
            switched = self._switch_embedding_model(model_name)
            if switched is not None:
                return switched
        if model_name:
            self._emb = EmbeddingService(model_name=model_name)
            if hasattr(self, "_vstore"):
                del self._vstore
        emb = self._embedder()
        if not emb.available:
            return self._failure(
                "No embedding backend available. Install fastembed or model2vec."
            )
        store = self._vector_store()
        ids = self._bookmark_ids_from_ns(ns)
        total_chunks = missing = 0
        for bid in ids:
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                missing += 1
                continue
            text = EmbeddingService.bookmark_source_text(bm)
            chunks = EmbeddingService.chunk_text(text)
            n = store.upsert_bookmark(bm.id, chunks)
            if n:
                bm.embedding_model = emb.identity["id"]
                bm.embedding_dim = emb.dim
                total_chunks += n
        if total_chunks:
            self.bookmark_manager.save_bookmarks()
        print(f"Indexed {total_chunks} chunks across {len(ids)} bookmarks "
              f"({emb.backend}, dim={emb.dim}).")
        if missing:
            return self._failure(format_plural(
                "{count} requested bookmark was not found",
                "{count} requested bookmarks were not found",
                missing, count=missing,
            ))
        return 0

    def _switch_embedding_model(self, model_name: str):
        """Re-embed everything with a fastembed model, keeping the old index until done.

        Returns None when fastembed can't run the model, so the caller embeds
        bookmark by bookmark through the fallback backends as before.
        """
        from bookmark_organizer_pro.services.vector_store import rebuild_with_model

        bookmarks = self.bookmark_manager.get_all_bookmarks()
        result = rebuild_with_model(model_name, bookmarks)
        if result["status"] == "unsupported":
            return None
        if result["status"] != "published":
            return self._failure("Nothing could be embedded, so search keeps the index it had.")
        indexed = set(result["bookmark_ids"])
        for bookmark in bookmarks:
            if bookmark.id in indexed:
                bookmark.embedding_model = result["embedder_id"]
                bookmark.embedding_dim = result["dimension"]
            elif bookmark.embedding_model:
                bookmark.embedding_model = ""
                bookmark.embedding_dim = 0
        self.bookmark_manager.save_bookmarks()
        # Later commands in this run reopen the index with the new model.
        for cached in ("_emb", "_vstore"):
            if hasattr(self, cached):
                delattr(self, cached)
        print(f"Indexed {result['chunks']} chunks across {result['bookmarks']} bookmarks "
              f"(fastembed, dim={result['dimension']}). Search now uses {model_name}.")
        return 0

    def _cmd_semantic(self, ns: argparse.Namespace):
        store = self._vector_store()
        hits = store.search(" ".join(ns.query), k=10)
        if not hits:
            status = store.index_status()
            if status["rebuild_required"]:
                reasons = ", ".join(status["diagnostics"]) or "incompatible generation"
                print(f"(semantic index is stale: {reasons}; run `bop embed` to rebuild)")
            elif status["status"] == "missing":
                print("(semantic index is missing; run `bop embed` first)")
            else:
                print("(no semantic results)")
            return
        for h in hits:
            bm = self.bookmark_manager.get_bookmark(h["bookmark_id"])
            if not bm:
                continue
            print(f"[{bm.id}] {bm.title[:60]}  ({h['score']:.3f})")
            print(f"      {h['text'][:160]}")

    def _cmd_similar(self, ns: argparse.Namespace):
        """List the nearest saved bookmarks from stored vectors, never the network."""
        from bookmark_organizer_pro.services.vector_store import similar_report

        report = similar_report(
            self._vector_store(),
            ns.bookmark_id,
            self.bookmark_manager.get_bookmark,
            k=max(1, int(ns.limit)),
        )
        if ns.as_json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 1 if report["status"] == "not_found" else 0
        if report["status"] == "not_found":
            return self._failure(report["message"])
        if report["status"] != "ready":
            print(report["message"])
            return 0
        print("Similar bookmarks:")
        for item in report["similar"]:
            print(f"[{item['bookmark_id']}] {item['title'][:60]}  ({item['score']:.3f})  {item['category']}")
        print("Suggested categories:")
        for item in report["categories"]:
            current = "  (current)" if item["current"] else ""
            print(f"  {item['category']}  {item['score']:.0%}{current}")
        return 0

    def _cmd_hybrid(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.hybrid_search import HybridSearch
        hs = HybridSearch(self._vector_store())
        results = hs.search(self.bookmark_manager.get_all_bookmarks(),
                            " ".join(ns.query),
                            limit=max(1, int(ns.limit)),
                            offset=max(0, int(ns.offset)))
        for r in results:
            tag = "K+S" if r.semantic_rank is not None else "K"
            print(f"[{r.bookmark.id}] {r.bookmark.title[:60]}  "
                  f"({tag}, score {r.score:.3f})")

    def _cmd_summarize(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.citation_summarizer import CitationSummarizer
        bid = ns.bookmark_id
        bm = self.bookmark_manager.get_bookmark(bid)
        if not bm:
            return self._failure("Bookmark not found")
        cs = CitationSummarizer(self._ai_config(), self._embedder())
        out = cs.summarize_bookmark(bm)
        print(out.summary)
        for c in out.citations:
            print(f"  · {c.chunk_id} ({c.char_start}-{c.char_end}): {c.text[:120]}")

    def _cmd_chat(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.rag_chat import CollectionChat
        chat = CollectionChat(self._ai_config(), self._vector_store())
        print("Chat with your collection (blank line to exit).")
        while True:
            try:
                q = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not q:
                break
            turn = chat.ask(q)
            print(turn.answer)

    def _cmd_ask(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.rag_chat import CollectionChat
        chat = CollectionChat(self._ai_config(), self._vector_store())
        turn = chat.ask(" ".join(ns.question))
        print(turn.answer)

    def _cmd_digest(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.digest import DailyDigestService
        d = DailyDigestService().build(self.bookmark_manager.get_all_bookmarks())
        for sec in d.sections:
            print(f"\n== {sec.title} ==")
            print(f"   {sec.description}")
            for bm in sec.bookmarks[:8]:
                print(f"   - {bm.title[:60]}  [{bm.domain}]")

    def _cmd_flow(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.flows import FlowManager
        fm = FlowManager()
        cmd = ns.action
        flow_args = ns.flow_args or []

        if cmd == "list":
            for f in fm.list_flows():
                print(f"  {f.id[:8]}  {f.name}  ({len(f.steps)} steps)")
            return
        if cmd == "new":
            name = " ".join(flow_args) or "Untitled flow"
            f = fm.create(name)
            print(f"Created flow {f.id[:8]} '{f.name}'")
            return 0
        elif cmd == "add" and len(flow_args) >= 2:
            try:
                bid = int(flow_args[1])
            except ValueError:
                return self._usage_error("error: bookmark ID must be an integer")
            flow_id = flow_args[0]
            note = " ".join(flow_args[2:])
            for f in fm.list_flows():
                if f.id.startswith(flow_id):
                    fm.add_step(f.id, bid, note)
                    print(f"Added bookmark {bid} to flow '{f.name}'")
                    return 0
            return self._failure("Flow not found")
        elif cmd == "show" and flow_args:
            flow_id = flow_args[0]
            for f in fm.list_flows():
                if f.id.startswith(flow_id):
                    print(f"Flow: {f.name}")
                    for s in f.steps:
                        bm = self.bookmark_manager.get_bookmark(s.bookmark_id)
                        title = bm.title if bm else "(missing)"
                        print(f"  {s.position + 1:2d}. [{s.bookmark_id}] {title[:60]}")
                        if s.note:
                            print(f"      note: {s.note}")
                    return 0
            return self._failure("Flow not found")
        return self._usage_error("usage: flow {list|new|add|show} [arguments]")

    def _cmd_feed(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.rss_feeds import FeedRegistry, FeedIngestor
        reg = FeedRegistry()
        cmd = ns.action
        feed_args = ns.feed_args or []

        if cmd == "list":
            for f in reg.list_feeds():
                print(f"  {f.id[:8]}  {f.name}  ({f.url})  [{f.ai_mode}]")
            return
        if cmd == "add" and feed_args:
            url = feed_args[0]
            name = " ".join(feed_args[1:]) or url
            cfg = reg.add(url, name=name)
            print(f"Added feed {cfg.id[:8]} '{cfg.name}'")
            return 0
        elif cmd == "remove" and feed_args:
            for f in reg.list_feeds():
                if f.id.startswith(feed_args[0]):
                    reg.remove(f.id)
                    print(f"Removed {f.name}")
                    return 0
            return self._failure("Feed not found")
        elif cmd == "fetch":
            ing = FeedIngestor(
                reg, add_bookmark_callable=self.bookmark_manager.add_bookmark
            )
            results = ing.fetch_all()
            for fid, n in results.items():
                cfg = reg.get(fid)
                print(f"  {cfg.name if cfg else fid}: {n} new")
            failures = sum(1 for count in results.values() if count < 0)
            if failures:
                return self._failure(format_plural(
                    "{count} feed failed to fetch", "{count} feeds failed to fetch",
                    failures, count=failures,
                ))
            return 0
        return self._usage_error("usage: feed {list|add|remove|fetch} [arguments]")

    def _cmd_mcp_server(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.mcp_server import main as _mcp_main
        _mcp_main()

    def _cmd_mcp_status(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.mcp_server import fastmcp_transport_status
        status = fastmcp_transport_status()
        if getattr(ns, "json", False):
            print(json.dumps(status, indent=2))
            return 0
        print(f"Transport: {status['transport']}")
        print(f"FastMCP installed: {'yes' if status['installed'] else 'no'}")
        if status["version"]:
            print(f"FastMCP version: {status['version']}")
        if status["reason"]:
            print(f"Reason: {status['reason']}")
        if status["lost_capabilities"]:
            print("Not available on this transport:")
            for capability in status["lost_capabilities"]:
                print(f"  - {capability}")
        return 1 if status["degraded"] else 0

    def _cmd_mcp_http_server(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.mcp_server import serve_http
        host = ns.host
        port = ns.port
        path = ns.path
        if not host or port < 1 or port > 65535 or not path:
            return self._usage_error(
                "usage: mcp-http-server [--host HOST] [--port N] [--path /mcp]"
            )
        return serve_http(host=host, port=port, path=path)

    def _cmd_updates(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.updates import UpdateManager

        manager = UpdateManager()
        sub = ns.action
        if sub == "status":
            self._print_update_status(manager.status())
            return
        if sub == "check":
            result = manager.check_for_updates()
            if result.update_available:
                print(f"Update available: {result.latest_version}")
                print(f"Target: {result.target_name}")
            elif result.checked:
                print(f"No update available: {result.reason}")
            else:
                print(f"Update check not ready: {result.reason}")
            if result.error:
                self._error(f"Error: {result.error}")
            return 0 if result.checked and not result.error else 1
        if sub == "configure":
            return self._configure_updates_from_ns(manager, ns)
        if sub == "download":
            return self._print_update_download_result(manager.download_update())
        if sub == "staged":
            return self._print_staged_update(manager.staged_update())
        if sub == "clean-staged":
            return self._print_update_cleanup(manager.clear_staged_update())
        if sub == "plan":
            self._print_update_apply_plan(manager.build_apply_plan())
            return 0
        if sub == "apply":
            if ns.dry_run:
                result = manager.apply_preflight()
                self._print_update_apply_preflight(result)
                return 1 if result.blockers else 0
            self._print_update_apply_gate(manager)
            return 1
        return self._usage_error(
            "usage: updates [status|check|configure|download|staged|"
            "clean-staged|plan|apply [--dry-run]]"
        )

    def _print_update_status(self, status):
        policy = status.policy
        print(f"Updates: {'enabled' if policy.enabled else 'disabled'}")
        print(f"Repository: {'configured' if policy.configured else 'not configured'}")
        print(f"Channel: {policy.channel}")
        print(f"Current version: {status.current_version}")
        print(f"tufup: {'available' if status.tufup_installed else 'not installed'}")
        print(f"Trusted root: {'present' if status.trusted_root_exists else 'missing'}")
        print(f"Status: {status.reason}")

    def _print_update_download_result(self, result):
        if result.downloaded:
            print(f"Update staged: {result.latest_version}")
            if result.target_name:
                print(f"Target: {result.target_name}")
            for staged_path in result.staged_paths:
                print(f"Staged: {staged_path}")
            print("Run updates apply after install and rollback gates are available.")
            return 0
        if result.error:
            self._error(f"Update download failed: {result.reason}")
            self._error(f"Error: {result.error}")
            return 1
        if result.update_available:
            return self._failure(f"Update available but not staged: {result.reason}")
        if result.checked:
            print(f"No update available: {result.reason}")
            return 0
        return self._failure(f"Update download not ready: {result.reason}")

    def _print_staged_update(self, status):
        if not status.available:
            print(f"Staged update: {status.reason}")
            if status.error:
                self._error(f"Error: {status.error}")
                return 1
            return 0
        print(f"Staged update: {status.latest_version}")
        print(f"Current version: {status.current_version}")
        print(f"Channel: {status.channel}")
        print(f"Manifest: {status.manifest_path}")
        print(f"Status: {status.reason}")
        if status.target_name:
            print(f"Target: {status.target_name}")
        for staged_path in status.staged_paths:
            print(f"Staged: {staged_path}")
        if status.error:
            self._error(f"Error: {status.error}")
            return 1
        return 0

    def _print_update_apply_gate(self, manager):
        status = manager.status()
        print("Update apply is disabled in this release.")
        print("Run updates check to verify trusted metadata readiness first.")
        if not status.can_check:
            print(f"Readiness: {status.reason}")

    def _print_update_apply_preflight(self, result):
        print(f"Update apply preflight: {result.reason}")
        if result.latest_version:
            print(f"Target version: {result.latest_version}")
        if result.target_name:
            print(f"Target: {result.target_name}")
        for staged_path in result.staged_paths:
            print(f"Staged: {staged_path}")
        for blocker in result.blockers:
            print(f"Blocker: {blocker}")

    def _print_update_cleanup(self, result):
        print(f"Staged update cleanup: {result.reason}")
        print(f"Removed manifest: {'yes' if result.removed_manifest else 'no'}")
        for removed_target in result.removed_targets:
            print(f"Removed target: {removed_target}")
        for error in result.errors:
            self._error(f"Error: {error}")
        return 1 if result.errors else 0

    def _print_update_apply_plan(self, result):
        print(f"Update apply plan: {result.reason}")
        print(f"Install dir: {result.install_dir}")
        print(f"Rollback dir: {result.rollback_dir}")
        if result.latest_version:
            print(f"Target version: {result.latest_version}")
        if result.target_name:
            print(f"Target: {result.target_name}")
        for staged_path in result.staged_paths:
            print(f"Staged: {staged_path}")
        for action in result.actions:
            print(f"Plan: {action}")
        for blocker in result.blockers:
            print(f"Blocker: {blocker}")

    def _configure_updates_from_ns(self, manager, ns: argparse.Namespace):
        enabled = None
        if ns.updates_enable:
            enabled = True
        elif ns.updates_disable:
            enabled = False

        allow_prerelease = None
        if ns.allow_prerelease:
            allow_prerelease = True
        elif ns.no_prerelease:
            allow_prerelease = False

        try:
            policy = manager.configure(
                enabled=enabled,
                metadata_url=ns.metadata_url,
                targets_url=ns.targets_url,
                channel=ns.channel,
                allow_prerelease=allow_prerelease,
            )
        except ValueError as exc:
            return self._failure(f"Could not configure updates: {exc}")
        print(f"Updates configured: {'enabled' if policy.enabled else 'disabled'}")
        print(f"Repository: {'configured' if policy.configured else 'not configured'}")
        return 0

    def _cmd_api_server(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.api import APIPortBusyError, BookmarkAPI
        port = ns.port
        if port < 1 or port > 65535:
            return self._usage_error("usage: api-server [--port N]")

        api = BookmarkAPI(self.bookmark_manager, port=port)
        try:
            api.start()
            print(f"Local API running at http://127.0.0.1:{api.port}")
            print("Press Ctrl+C to stop.")
            while True:
                import time
                time.sleep(3600)
        except APIPortBusyError as exc:
            return self._failure(f"{exc} Choose another one with --port.")
        except KeyboardInterrupt:
            print("\nStopping local API.")
            return 130
        finally:
            api.stop()

    def _cmd_credentials(self, ns: argparse.Namespace):
        """Inspect, replace, or turn off the credentials local clients use."""
        from bookmark_organizer_pro.services.api import (
            credential_store_path,
            revoke_local_credential,
            rotate_local_credential,
        )
        from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
        from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager

        manager = MCPTokenManager(credential_store_path(self.bookmark_manager))
        rows = manager.list_credentials()
        if any(row["status"] == "recovery-required" for row in rows):
            return self._failure("The credential store is damaged and has to be recovered first")

        def describe(row):
            return (
                f"  {row['id']}  {row['name']} | {row['audience']} {row['scope']} | "
                f"{row['status']} | last used {row['last_used_at'][:16] or 'never'} | "
                f"sha256:{row['fingerprint']}"
            )

        wanted = str(ns.credential_id or "").strip().lower()
        if ns.action == "list":
            if wanted:
                return self._usage_error("credentials list does not accept an ID")
            if not rows:
                print("No credentials yet. Run api-server once, or create one in the desktop app.")
            for row in rows:
                print(describe(row))
            for burst in manager.list_failures(limit=5):
                refused = format_plural(
                    "refused {count} time", "refused {count} times",
                    burst["count"], count=burst["count"],
                )
                print(
                    f"  {refused}, last {burst['last_at'][:16]}: "
                    f"{burst['name'] or 'unknown credential'} from {burst['peer']} "
                    f"({burst['reason'].replace('_', ' ')})"
                )
            return 0

        if wanted:
            matches = [row for row in rows if row["id"].startswith(wanted)]
        else:
            matches = [
                row for row in rows
                if row["audience"] == "rest" and row["status"] == "active"
            ]
        if len(matches) != 1:
            if wanted:
                return self._failure("Credential not found, or the ID prefix is ambiguous")
            self._error(
                f"{len(matches)} active REST credentials. "
                f"Say which: credentials {ns.action} <id>"
            )
            for row in matches:
                self._error(describe(row))
            return 2
        target = matches[0]
        try:
            if ns.action == "revoke":
                if not revoke_local_credential(manager, target["id"]):
                    return self._failure(f"'{target['name']}' was already revoked")
                print(f"✓ Revoked '{target['name']}'. Its value no longer works anywhere.")
                print("Create a replacement in the desktop app under Settings > Access Credentials.")
                return 0
            created, saved_copy = rotate_local_credential(manager, target["id"])
        except (AtomicDocumentError, KeyError, ValueError, OSError) as exc:
            return self._failure(f"Could not {ns.action} '{target['name']}': {exc}")
        print(f"✓ Rotated '{target['name']}'. The old value stopped working just now.")
        print("New value, shown once:")
        print(created.token)
        if target["audience"] == "rest":
            print(
                "Browser extension: open its Options, paste this as the API token, and "
                "choose Save Settings. The pairing itself is unchanged."
            )
        if not saved_copy:
            self._error("The saved copy of this token could not be updated. Keep the value above.")
        return 0

    def _cmd_smart_collections(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.smart_collections import (
            SmartCollectionFilter,
            SmartCollectionManager,
        )
        mgr = SmartCollectionManager()
        sub = ns.action
        if sub == "list":
            for sc in mgr.list_all():
                print(f"  [{sc.id[:8]}] {sc.name}")
                f = sc.filters
                parts = []
                if f.tags:
                    parts.append(f"tags={f.tags}")
                if f.categories:
                    parts.append(f"categories={f.categories}")
                if f.domains:
                    parts.append(f"domains={f.domains}")
                if f.keywords:
                    parts.append(f"keywords={f.keywords}")
                if f.reader_state:
                    parts.append(f"reader_state={f.reader_state}")
                if parts:
                    print(f"    Filters: {', '.join(parts)}")
            for diagnostic in mgr.diagnostics:
                self._error(diagnostic.message)
            return 1 if mgr.diagnostics else 0
        elif sub == "eval":
            sc_id = ns.collection_id
            if not sc_id:
                return self._usage_error(
                    "usage: smart-collections eval <id>"
                )
            collection = mgr.resolve(sc_id)
            if collection is None:
                return self._failure("Smart collection not found or prefix is ambiguous")
            bms = self.bookmark_manager.get_all_bookmarks()
            matches = collection.evaluate(bms)
            print(f"Matches: {len(matches)}")
            for bm in matches[:20]:
                print(f"  {bm.title[:60]}: {bm.url[:60]}")
            return 0
        elif sub == "create":
            if not ns.collection_id:
                return self._usage_error("usage: smart-collections create <name> [filters]")
            try:
                collection = mgr.create(
                    ns.collection_id,
                    self._smart_collection_filter_from_ns(ns, SmartCollectionFilter()),
                    icon=ns.icon or "",
                )
            except ValueError as exc:
                return self._usage_error(str(exc))
            print(f"Created smart collection [{collection.id[:8]}] {collection.name}")
            return 0
        elif sub == "update":
            if not ns.collection_id:
                return self._usage_error("usage: smart-collections update <id> [changes]")
            collection = mgr.resolve(ns.collection_id)
            if collection is None:
                return self._failure("Smart collection not found or prefix is ambiguous")
            try:
                updated = mgr.update(
                    collection.id,
                    name=ns.name,
                    icon=ns.icon,
                    filters=self._smart_collection_filter_from_ns(ns, collection.filters),
                )
            except ValueError as exc:
                return self._usage_error(str(exc))
            print(f"Updated smart collection [{updated.id[:8]}] {updated.name}")
            return 0
        else:
            return self._usage_error(
                "usage: smart-collections [list|eval|create|update]"
            )

    @staticmethod
    def _smart_collection_filter_from_ns(ns, base):
        from dataclasses import asdict
        from bookmark_organizer_pro.services.smart_collections import SmartCollectionFilter

        values = asdict(base)
        for field_name in ("tags", "categories", "domains", "content_types", "keywords"):
            raw = getattr(ns, field_name, None)
            if raw is not None:
                values[field_name] = [item.strip() for item in raw.split(",") if item.strip()]
        for field_name in (
            "after", "before", "read_later_only", "has_snapshot", "reader_state",
        ):
            value = getattr(ns, field_name, None)
            if value is not None:
                values[field_name] = value
        return SmartCollectionFilter(**values)

    def _cmd_nl_query(self, ns: argparse.Namespace):
        query = " ".join(ns.query) if ns.query else ""
        if not query:
            return self._usage_error("usage: nl-query <natural language query>")
        try:
            from bookmark_organizer_pro.services.nl_query import NLQueryService
            from bookmark_organizer_pro.ai import AIConfigManager
            config = AIConfigManager()
            service = NLQueryService(config)
            bms = self.bookmark_manager.get_all_bookmarks()
            results = service.query(query, bms)
            print(f"Results: {len(results)}")
            for bm in results[:20]:
                print(f"  {bm.title[:60]}: {bm.url[:60]}")
        except Exception as e:
            return self._failure(f"NL query failed: {e}")


def _use_utf8_when_redirected() -> None:
    """Write UTF-8 to pipes and files, where Windows would pick a legacy code page.

    Without this, ``bop add ... > log.txt`` saved the bookmark and then failed on
    the check mark. PYTHONIOENCODING still wins for anyone who sets it. Windows
    reports the NUL device as a terminal, so ``> NUL`` is told apart from a real
    console by the console stream Python opens for one.
    """
    if os.environ.get("PYTHONIOENCODING"):
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and not _is_console(stream):
            reconfigure(encoding="utf-8", errors="replace")


def _is_console(stream) -> bool:
    if os.name == "nt":
        raw = getattr(getattr(stream, "buffer", None), "raw", None)
        return type(raw).__name__ == "_WindowsConsoleIO"
    return stream.isatty()


def main(argv=None) -> int:
    """Console-script and module entry point. Returns the command's exit code.

    Returning (rather than calling sys.exit) keeps main() callable/testable; the
    console_scripts wrapper and the __main__ block below turn it into an exit
    status.
    """
    from bootstrap_dependencies import preflight_or_exit

    _use_utf8_when_redirected()
    preflight_or_exit()
    args = sys.argv[1:] if argv is None else list(argv)
    return BookmarkCLI().run(args) or 0


if __name__ == "__main__":
    sys.exit(main())
