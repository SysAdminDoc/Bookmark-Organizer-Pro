"""Command-line interface for bookmark operations."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import os
import sys
from typing import List

from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION, MASTER_BOOKMARKS_FILE
from bookmark_organizer_pro.core import CategoryManager, get_category_icon
from bookmark_organizer_pro.i18n import format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.managers import BookmarkManager, TagManager


def _format_rule_conditions(rule) -> str:
    return " AND ".join(
        f"{condition['field']} {condition['operator']} {condition.get('value') or ''}".strip()
        for condition in rule.conditions
    )


def _format_rule_actions(rule) -> str:
    return ", ".join(
        f"{action['action']}={action.get('value')}" for action in rule.actions
    )


def _rule_run_counts(report) -> str:
    """Word the four totals an organization preview or run reports."""
    return ", ".join((
        format_plural("{count} bookmark", "{count} bookmarks",
                      report.affected_count, count=report.affected_count),
        format_plural("{count} change", "{count} changes",
                      report.change_count, count=report.change_count),
        format_plural("{count} conflict", "{count} conflicts",
                      report.conflict_count, count=report.conflict_count),
        format_plural("{count} error", "{count} errors",
                      report.error_count, count=report.error_count),
    ))


def _offline_message() -> str:
    """Why a link scan stopped before it changed anything."""
    from bookmark_organizer_pro.services.dead_link_scanner import OFFLINE_HOST_LIMIT

    return format_message(
        "The first {count} sites didn't answer, so this PC looks offline. "
        "The check stopped and no links were changed.",
        count=OFFLINE_HOST_LIMIT,
    )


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


class BookmarkCLI:
    """Command-line interface for Bookmark Organizer Pro."""

    def __init__(self):
        from bookmark_organizer_pro.constants import ensure_directories
        ensure_directories()
        self.category_manager = CategoryManager()
        self.tag_manager = TagManager()
        self.bookmark_manager = BookmarkManager(self.category_manager, self.tag_manager)

    @staticmethod
    def _error(message: str) -> None:
        """Print a user-facing error to stderr so pipes/scripts can see it.

        Many handlers previously logged errors via ``log.error`` (which may not
        reach the terminal) and the process still exited 0, so callers couldn't
        detect failures. Errors now go to stderr and handlers return non-zero.
        """
        print(message, file=sys.stderr)

    @classmethod
    def _failure(cls, message: str) -> int:
        """Report an operational or not-found failure."""
        cls._error(message)
        return 1

    @classmethod
    def _usage_error(cls, message: str) -> int:
        """Report invalid command usage."""
        cls._error(message)
        return 2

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
            ("import-pocket", "Import Pocket export (HTML or JSON)"),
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
        p.add_argument("action", choices=["create", "validate", "restore"])
        p.add_argument("path", help="Recovery bundle ZIP path")
        p.add_argument(
            "--apply", action="store_true",
            help="Apply a verified restore (restore is validation-only by default)",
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
  import-pocket <file>          Import Pocket export (HTML or JSON)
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
    def _cmd_extraction_repairs(self, ns: argparse.Namespace):
        """List, author, preview, or delete declarative extraction repairs."""
        from bookmark_organizer_pro.services.extraction_repairs import (
            MAX_REPAIRS,
            REPAIRS_FILE,
            ExtractionRepair,
            load_extraction_repairs,
            repair_extraction,
            save_extraction_repairs,
        )

        repairs = load_extraction_repairs()

        if ns.action == "add":
            if not ns.domain or not (ns.keep or ns.drop):
                return self._usage_error(
                    "usage: repairs add --domain <domain> [--keep <selector>] [--drop <selector>]"
                )
            if len(repairs) >= MAX_REPAIRS:
                self._error(f"Error: at most {MAX_REPAIRS} extraction repairs can be stored")
                return 1
            payload = {
                "name": ns.name or f"Repair for {ns.domain[0]}",
                "domains": list(ns.domain),
                "content_selector": ns.keep or "",
                "remove_selectors": list(ns.drop),
            }
            if ns.max_length is not None:
                payload["max_length"] = ns.max_length
            candidate = ExtractionRepair.from_dict(payload)
            if candidate is None:
                # from_dict fails closed on any unusable domain or selector.
                self._error(
                    "Error: the repair was rejected. Every --domain must be a plain hostname, "
                    "and selectors must be under the length cap and must not use the "
                    "unbounded :has(), :contains(), or :matches() forms."
                )
                return 1
            if any(existing.name == candidate.name for existing in repairs):
                self._error(f"Error: a repair named {candidate.name!r} already exists")
                return 1
            save_extraction_repairs(repairs + [candidate])
            print(f"Saved repair {candidate.name!r} for {', '.join(candidate.domains)}")
            print(f"  file: {REPAIRS_FILE}")
            return 0

        if ns.action == "remove":
            if not ns.name:
                return self._usage_error("usage: repairs remove --name <name>")
            remaining = [repair for repair in repairs if repair.name != ns.name]
            if len(remaining) == len(repairs):
                self._error(f"Error: no repair named {ns.name!r}")
                return 1
            save_extraction_repairs(remaining)
            print(f"Removed repair {ns.name!r}")
            return 0

        if ns.action == "list":
            if ns.as_json:
                print(json.dumps([r.to_dict() for r in repairs], indent=2, ensure_ascii=False))
            elif not repairs:
                print(f"No extraction repairs configured ({REPAIRS_FILE}).")
            else:
                for repair in repairs:
                    print(f"{repair.name}: {', '.join(repair.domains)}")
                    if repair.content_selector:
                        print(f"  keep:   {repair.content_selector}")
                    if repair.remove_selectors:
                        print(f"  remove: {', '.join(repair.remove_selectors)}")
            return 0

        if not ns.url or not ns.html:
            return self._usage_error("usage: repairs preview --url <url> --html <file>")
        source = Path(ns.html)
        if not source.is_file():
            self._error(f"Error: File not found: {ns.html}")
            return 1

        html = source.read_text(encoding="utf-8", errors="replace")
        from bookmark_organizer_pro.services.ingest import _bs4_fallback, _trafilatura_extract

        default = (_trafilatura_extract(html, ns.url) or _bs4_fallback(html) or {}).get("text", "")
        if ns.keep or ns.drop:
            # Try a candidate that has not been saved yet, so a repair can be
            # judged against real output before it is committed to the file.
            from urllib.parse import urlsplit

            domains = list(ns.domain) or [urlsplit(ns.url).hostname or ""]
            candidate = ExtractionRepair.from_dict({
                "name": ns.name or "Candidate repair",
                "domains": domains,
                "content_selector": ns.keep or "",
                "remove_selectors": list(ns.drop),
            })
            if candidate is None:
                self._error("Error: the candidate repair has an unusable domain or selector")
                return 1
            repairs = [candidate]
        result = repair_extraction(ns.url, html, default, repairs=repairs)
        if ns.as_json:
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
            return 0
        if not result.applied:
            print(f"No repair applied: {result.reason or 'no rule matched this URL'}")
            print(f"Default extraction: {len(default)} characters")
            return 0
        print(f"Repair '{result.rule_name}' applied")
        print(f"  default:  {len(result.default_text)} characters")
        print(f"  repaired: {len(result.text)} characters")
        print("  first lines of repaired output:")
        for line in result.text.splitlines()[:5]:
            print(f"    {line[:110]}")
        return 0

    def _cmd_organization_rules(self, ns: argparse.Namespace):
        """Inspect and run the bounded declarative organization-rules workflow."""
        from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService

        service = OrganizationRulesService(self.bookmark_manager)
        action = ns.action
        if action == "suggest":
            from bookmark_organizer_pro.services.rule_suggestions import suggest_library_rules

            suggestions = suggest_library_rules(
                self.bookmark_manager.get_all_bookmarks(),
                service.list_rules(),
                min_support=max(1, int(getattr(ns, "min_support", 3) or 3)),
            )
            if ns.as_json:
                print(json.dumps([s.to_dict() for s in suggestions], indent=2, ensure_ascii=False))
            elif not suggestions:
                print("No rules to suggest: no host is filed consistently enough yet.")
            else:
                for suggestion in suggestions:
                    print(f"{suggestion.domain} -> {suggestion.category} "
                          f"({suggestion.support}/{suggestion.total} agree)")
                    if suggestion.competing:
                        competing = ", ".join(f"{n} x{c}" for n, c in suggestion.competing)
                        print(f"  also filed as: {competing}")
                    for example in suggestion.examples:
                        print(f"  e.g. {example}")
            if getattr(ns, "adopt", False) and suggestions:
                from bookmark_organizer_pro.services.organization_rules import MAX_RULES

                room = max(0, MAX_RULES - len(service.list_rules()))
                if room <= 0:
                    self._error(f"Rule store is full ({MAX_RULES} rules); adopted nothing")
                    return 1
                adopting = suggestions[:room]
                for suggestion in adopting:
                    service.add_rule(suggestion.to_rule_document())
                print(format_plural(
                    "Saved {count} rule. Run 'rules preview' before applying.",
                    "Saved {count} rules. Run 'rules preview' before applying.",
                    len(adopting), count=len(adopting),
                ))
                if len(adopting) < len(suggestions):
                    print(f"Skipped {len(suggestions) - len(adopting)}: "
                          f"the rule store holds at most {MAX_RULES}.")
            return 0

        if action == "list":
            rules = service.list_rules()
            if ns.as_json:
                print(json.dumps([rule.to_dict() for rule in rules], indent=2, ensure_ascii=False))
            else:
                if not rules:
                    print("No organization rules configured.")
                for rule in rules:
                    state = "enabled" if rule.enabled else "disabled"
                    print(f"[{rule.rule_id}] {rule.name} ({state})")
                    print(f"  when: {_format_rule_conditions(rule)}")
                    print(f"  do:   {_format_rule_actions(rule)}")
            return 0

        if action == "preview":
            preview = service.preview()
            if ns.as_json:
                print(json.dumps(preview.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(format_message(
                    "Organization preview: {counts}", counts=_rule_run_counts(preview),
                ))
                for conflict in preview.conflicts[:10]:
                    print(f"  conflict: {conflict.message}")
                for error in preview.errors[:10]:
                    print(f"  error: {error}")
            return 0

        if action == "apply":
            report = service.apply()
            if ns.as_json:
                print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(format_message(
                    "Organization run {status}: {counts}",
                    status=report.status, counts=_rule_run_counts(report),
                ))
                for error in report.errors[:10]:
                    print(f"  error: {error}")
            return 1 if report.status in {"failed", "stale"} else 0

        if action == "undo":
            report = service.undo_last()
            if ns.as_json:
                print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(format_plural(
                    "Organization undo {status}: {count} bookmark",
                    "Organization undo {status}: {count} bookmarks",
                    report.affected_count, status=report.status, count=report.affected_count,
                ))
                for error in report.errors[:10]:
                    print(f"  error: {error}")
            return 1 if report.status in {"failed", "undo_conflict", "no_undo"} else 0

        if action in {"enable", "disable"}:
            if not ns.target:
                return self._usage_error("usage: bop rules <enable|disable> <rule-id-or-name>")
            rule = service.set_enabled(ns.target, action == "enable")
            if rule is None:
                return self._failure(f"Organization rule not found: {ns.target}")
            if ns.as_json:
                print(json.dumps(rule.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(f"Organization rule {rule.name}: {'enabled' if rule.enabled else 'disabled'}")
            return 0

        if not ns.target:
            return self._usage_error(f"usage: bop rules {action} <path>")
        if action == "import":
            count = service.import_rules(ns.target, replace=ns.replace)
            print(json.dumps({"imported": count}) if ns.as_json else format_plural(
                "Imported {count} organization rule.", "Imported {count} organization rules.",
                count, count=count,
            ))
            return 0
        if action == "export":
            path = service.export_rules(ns.target)
            print(json.dumps({"exported": str(path)}) if ns.as_json else f"Exported organization rules: {path}")
            return 0
        return self._usage_error(f"Unsupported organization-rules action: {action}")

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

    def _cmd_import(self, ns: argparse.Namespace):
        """Import bookmarks"""
        filepath = ns.file

        if not Path(filepath).exists():
            self._error(f"Error: File not found: {filepath}")
            return 1

        choices = {}
        if getattr(ns, "duplicates", None) or getattr(ns, "folder", None) is not None:
            choices = {"duplicate_policy": ns.duplicates or "skip", "folders": ns.folder}

        if Path(filepath).is_dir():
            return self._import_directory(filepath, dry_run=getattr(ns, "dry_run", False), **choices)

        if getattr(ns, "dry_run", False):
            return self._usage_error(
                "--dry-run previews a folder of exports; pass a directory instead of a file"
            )

        if choices:
            return self._import_file_with_choices(filepath, choices)

        lower_path = filepath.lower()
        if lower_path.endswith(".html") or lower_path.endswith(".htm"):
            added, dupes = self.bookmark_manager.import_html_file(filepath)
        elif lower_path.endswith(".json"):
            from bookmark_organizer_pro.importers import FirefoxBookmarkBackupImporter
            if FirefoxBookmarkBackupImporter.looks_like_backup(filepath):
                from bookmark_organizer_pro.importers_extra import import_into
                importer = FirefoxBookmarkBackupImporter()
                added, dupes = import_into(self.bookmark_manager, importer, filepath)
                print(
                    f"✓ Imported {added} bookmarks ({dupes} duplicates skipped; "
                    f"{importer.stats.skipped} invalid/missing URL skipped)"
                )
                return 0
            try:
                added, dupes = self.bookmark_manager.import_json_file(filepath)
            except ValueError as exc:
                return self._failure(f"Import failed: {exc}")
        elif lower_path.endswith(".jsonlz4"):
            from bookmark_organizer_pro.importers import FirefoxBookmarkBackupImporter
            from bookmark_organizer_pro.importers_extra import import_into
            importer = FirefoxBookmarkBackupImporter()
            added, dupes = import_into(self.bookmark_manager, importer, filepath)
            print(
                f"✓ Imported {added} bookmarks ({dupes} duplicates skipped; "
                f"{importer.stats.skipped} invalid/missing URL skipped)"
            )
            return 0
        elif lower_path.endswith((".xbel", ".opml", ".txt")):
            from bookmark_organizer_pro.importers import GenericFileSessionImporter
            from bookmark_organizer_pro.importers_extra import import_into
            importer = GenericFileSessionImporter()
            try:
                added, dupes = import_into(self.bookmark_manager, importer, filepath)
            except ValueError as exc:
                return self._failure(f"Import failed: {exc}")
            self._print_import_session(importer)
        else:
            self._error(
                "Error: Unsupported file format "
                "(use .html, .json, .jsonlz4, .xbel, .opml, or .txt)"
            )
            return 1

        print(f"✓ Imported {added} bookmarks ({dupes} duplicates skipped)")
        return 0

    def _import_file_with_choices(self, filepath: str, choices: dict) -> int:
        """Import one file through a session that applies the duplicate and folder choices."""
        from bookmark_organizer_pro.importers import (
            FirefoxBookmarkBackupImporter,
            GenericFileSessionImporter,
        )
        from bookmark_organizer_pro.importers_extra import import_into

        suffix = Path(filepath).suffix.lower()
        if suffix == ".jsonlz4" or (
            suffix == ".json" and FirefoxBookmarkBackupImporter.looks_like_backup(filepath)
        ):
            importer = FirefoxBookmarkBackupImporter()
        elif suffix in GenericFileSessionImporter.SUPPORTED_SUFFIXES:
            importer = GenericFileSessionImporter()
        else:
            return self._failure(
                "Error: Unsupported file format "
                f"(use {', '.join(sorted(GenericFileSessionImporter.SUPPORTED_SUFFIXES))})"
            )
        try:
            added, _dupes = import_into(self.bookmark_manager, importer, filepath, **choices)
        except ValueError as exc:
            return self._failure(f"Import failed: {exc}")
        report = importer.last_session_report
        print(
            f"✓ Imported {added} bookmarks ({report.updated} updated, {report.merged} merged, "
            f"{report.duplicates} already saved, {report.excluded} left out by folder)"
        )
        self._print_import_session(importer)
        return 0

    def _import_directory(self, directory: str, *, dry_run: bool = False, **choices):
        """Import every export in a folder as one deduplicated batch."""
        from bookmark_organizer_pro.services.batch_import import BatchDirectoryImporter
        from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

        importer = BatchDirectoryImporter(
            categorize=self.bookmark_manager.category_manager.categorize_url
        )
        plan = importer.plan(directory)
        summary = plan.summary()

        print(format_plural(
            "Scanned {count} file in {folder}", "Scanned {count} files in {folder}",
            summary["files"], count=summary["files"], folder=directory,
        ))
        print("  " + format_plural(
            "{unique} unique, {count} byte-identical duplicate skipped",
            "{unique} unique, {count} byte-identical duplicates skipped",
            summary["duplicate_files"],
            unique=summary["unique_files"], count=summary["duplicate_files"],
        ))
        for source in plan.unique_files:
            print(f"    {Path(source.path).name}: {source.format}, {source.entries} entries")
        for source in plan.unreadable_files:
            print(f"    {Path(source.path).name}: skipped ({source.error})")
        print("  " + format_message(
            "{entries} merged to {urls} ({merged} collapsed, {conflicts})",
            entries=format_plural(
                "{count} entry", "{count} entries",
                summary["parsed_entries"], count=summary["parsed_entries"],
            ),
            urls=format_plural(
                "{count} unique URL", "{count} unique URLs",
                summary["unique_urls"], count=summary["unique_urls"],
            ),
            merged=summary["merged"],
            conflicts=format_plural(
                "{count} field conflict", "{count} field conflicts",
                summary["conflicts"], count=summary["conflicts"],
            ),
        ))

        if not plan.bookmarks:
            self._error("Nothing to import: no readable bookmarks were found")
            return 1
        if dry_run:
            print("Dry run: no changes were made")
            return 0

        paths = [source.path for source in plan.unique_files]
        report = ImportSessionManager().run(
            self.bookmark_manager, importer, paths, source="batch-directory", **choices
        )
        print(f"✓ Imported {report.added} bookmarks ({report.duplicates} already in library)")
        if report.updated or report.merged or report.excluded:
            print(
                f"  {report.updated} updated, {report.merged} merged, "
                f"{report.excluded} left out by folder"
            )
        if report.safepoint:
            print(f"  restore safepoint {report.safepoint}")
        return 0

    def _cmd_export(self, ns: argparse.Namespace):
        """Export bookmarks"""
        filepath = ns.file
        skip_unsafe = bool(getattr(ns, "skip_unsafe_links", False))
        left_out = 0

        if filepath.endswith(".html"):
            left_out = self.bookmark_manager.export_html(filepath, skip_unsafe_links=skip_unsafe)
        elif filepath.endswith(".json"):
            self.bookmark_manager.export_json(filepath)
        elif filepath.endswith(".csv"):
            self.bookmark_manager.export_csv(filepath)
        elif filepath.endswith(".md"):
            self.bookmark_manager.export_markdown(filepath)
        elif filepath.endswith(".xbel"):
            from bookmark_organizer_pro.io_formats import XBELHandler
            XBELHandler.export(self.bookmark_manager.get_all_bookmarks(), filepath)
        else:
            print(f"Note: unrecognized extension; writing HTML to {filepath}.html")
            filepath += ".html"
            left_out = self.bookmark_manager.export_html(filepath, skip_unsafe_links=skip_unsafe)

        count = len(self.bookmark_manager.get_all_bookmarks()) - left_out
        print(format_plural("✓ Exported {count} bookmark to {path}", "✓ Exported {count} bookmarks to {path}",
                            count, count=count, path=filepath))
        if left_out:
            print(format_plural("  left out {count} javascript: or data: link",
                                "  left out {count} javascript: or data: links", left_out, count=left_out))
        return 0

    def _cmd_migration(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.migration import apply_migration, preflight_migration

        try:
            plan = preflight_migration(
                ns.source,
                ns.file,
                existing_urls=[bookmark.url for bookmark in self.bookmark_manager.get_all_bookmarks()],
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return self._failure(f"Migration preflight failed: {exc}")
        # The plan spools every converted record to a temp database. Closing it
        # is what deletes that copy of the user's export, so every exit from
        # here goes through the context manager, including the dry run.
        with plan:
            report = plan.report.to_dict()
            rendered = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
            print(rendered)
            if ns.report:
                report_path = Path(ns.report)
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(rendered + "\n", encoding="utf-8")
                print(f"Migration report written: {report_path}")
            if ns.action == "preflight":
                print("Dry run only; library unchanged.")
                return 0
            try:
                result = apply_migration(self.bookmark_manager, plan)
            except RuntimeError as exc:
                return self._failure(f"Migration blocked: {exc}")
            print(
                f"Migration applied: {result.added} added, {result.duplicates} duplicates skipped; "
                f"restore safepoint {result.safepoint}"
            )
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

    def _cmd_check(self, ns: argparse.Namespace):
        """Check for broken links through the polite dead-link scanner."""
        from bookmark_organizer_pro.link_checker import CHANGE_REASONS, SKIP_REASONS
        from bookmark_organizer_pro.services.dead_link_scanner import (
            CONFIRM_BROKEN_HOURS,
            DeadLinkScanner,
        )

        bookmarks = self.bookmark_manager.get_all_bookmarks()
        print(f"Checking {len(bookmarks)} bookmarks for broken links...")

        # A host answering 429/503 is rate limiting us, not dead. The scanner
        # caps per-host concurrency, honours Retry-After, and leaves is_valid
        # untouched when a host never gives a verdict.
        scanner = DeadLinkScanner(get_bookmarks=lambda: bookmarks)
        records = scanner.scan_now()
        self.bookmark_manager.save_bookmarks()
        progress = scanner.progress
        if progress.offline:
            return self._failure(_offline_message())

        by_id = {bm.id: bm for bm in bookmarks}
        failed = [r for r in records if r.error.startswith("HTTP")]
        broken = [r for r in failed if not getattr(by_id.get(r.bookmark_id), "is_valid", True)]
        pending = [r for r in failed if r not in broken]
        rate_limited = [r for r in records if r.error == "rate-limited"]

        print(f"\n✓ Check complete. Found {len(broken)} broken links:\n")
        titles = {bm.id: bm.title for bm in bookmarks}
        for record in broken[:20]:
            print(f"  [{record.bookmark_id}] {titles.get(record.bookmark_id, '')[:40]}")
            print(f"       {record.url[:50]} (status: {record.status})")
        if pending:
            print(
                f"\n{len(pending)} links failed but aren't marked broken. A link counts as "
                f"broken after two failed checks at least {CONFIRM_BROKEN_HOURS} hours apart, "
                "and a site that doesn't answer is never marked broken:\n"
            )
            for record in pending[:20]:
                print(f"  [{record.bookmark_id}] {record.url[:50]} (status: {record.status})")
        if progress.sign_in:
            print(f"\n{progress.sign_in} links need you to sign in. They aren't counted as broken.")
        changed = [r for r in records if r.error == "changed"]
        if changed:
            print(f"\n{len(changed)} pages answer but have changed since you saved them. "
                  "They aren't counted as broken:\n")
            for record in changed[:20]:
                reason = CHANGE_REASONS.get(record.change_reason, record.change_reason)
                print(f"  [{record.bookmark_id}] {record.url[:50]} ({reason})")
        if progress.skipped:
            print(f"\nSkipped {len(progress.skipped)} links without contacting them:\n")
            for bookmark_id, url, status in progress.skipped[:20]:
                print(f"  [{bookmark_id}] {url[:50]} ({SKIP_REASONS[status]})")
        if rate_limited:
            print(f"\n{len(rate_limited)} links were rate limited and left unchanged:\n")
            for record in rate_limited[:20]:
                print(f"  [{record.bookmark_id}] {record.url[:50]} (status: {record.status})")
        return 0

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

    def _cmd_transcript(self, ns: argparse.Namespace):
        """Fetch or remove one opt-in YouTube transcript."""
        from bookmark_organizer_pro.services.youtube_transcript import YouTubeTranscriptService

        bookmark = self.bookmark_manager.get_bookmark(ns.bookmark_id)
        if not bookmark:
            return self._failure("Bookmark not found")
        service = YouTubeTranscriptService()
        result = (
            service.remove(bookmark)
            if ns.remove
            else service.capture(bookmark, language=ns.lang, timeout=ns.timeout)
        )
        if result.success:
            if not ns.remove:
                service.apply(bookmark, result)
            self.bookmark_manager.save_bookmarks()
        payload = result.to_dict()
        payload["bookmark_id"] = bookmark.id
        if ns.as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        elif result.success:
            action = "Removed" if ns.remove else "Fetched"
            detail = f" ({result.chars} chars, {result.language})" if result.chars else ""
            print(f"{action} YouTube transcript for bookmark {bookmark.id}{detail}.")
        else:
            print(
                f"YouTube transcript {result.status}: "
                f"{result.error or 'operation failed'}"
            )
        return 0 if result.success else 1

    def _cmd_structured(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.extraction_templates import (
            format_structured_value,
            structured_metadata_fields,
            structured_metadata_payload,
        )

        bm = self.bookmark_manager.get_bookmark(ns.bookmark_id)
        if not bm:
            return self._failure("Bookmark not found")
        payload = structured_metadata_payload(bm)
        if not payload:
            print("No structured metadata.")
            return
        if ns.as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return
        template = payload.get("template") or "Structured metadata"
        print(f"Structured metadata: {template}")
        fields = structured_metadata_fields(bm)
        for key, value in sorted(fields.items()):
            print(f"- {key}: {format_structured_value(value)}")

    def _cmd_snapshot(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.snapshot import SnapshotArchiver
        bid = ns.bookmark_id
        bm = self.bookmark_manager.get_bookmark(bid)
        if not bm:
            return self._failure("Bookmark not found")
        ok, msg = SnapshotArchiver().snapshot(bm)
        if ok:
            self.bookmark_manager.save_bookmarks()
            print(f"snapshot: {msg} ({bm.snapshot_size} bytes)")
        else:
            return self._failure(f"Snapshot failed: {msg}")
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

    def _cmd_lint_tags(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.tag_linter import TagLinter
        apply = ns.apply
        bms = self.bookmark_manager.get_all_bookmarks()
        report = TagLinter().lint(bms)
        print(f"Tags: {report.total_tags}, Bookmarks: {report.total_bookmarks}")
        for s in report.suggestions[:20]:
            print(f"  {s.canonical}  <- {', '.join(s.variants)}  "
                  f"({s.bookmark_count} bms, {s.affected_count} to change: {s.reason})")
        if apply and report.suggestions:
            n = TagLinter().apply(bms, report.suggestions)
            self.bookmark_manager.save_bookmarks()
            print(f"Applied; {n} bookmarks rewritten.")

    def _cmd_dups(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.dup_hybrid import HybridDuplicateDetector
        category = (getattr(ns, "category", "") or "").strip()
        if category:
            bookmarks = self.bookmark_manager.get_bookmarks_by_category(category)
        else:
            bookmarks = self.bookmark_manager.get_all_bookmarks()
        d = HybridDuplicateDetector(
            self._embedder() if self._embedder().available else None,
            by_final_address=bool(getattr(ns, "final_address", False)),
        )
        rep = d.detect(bookmarks)
        if getattr(ns, "json", False):
            print(json.dumps({
                "scope": category or "all",
                "library_size": rep.library_size,
                "pairwise_examined": rep.pairwise_examined,
                "pairwise_skipped": rep.pairwise_skipped,
                "truncated": rep.truncated,
                "method_counts": rep.method_counts,
                "groups": [
                    {
                        "method": g.method,
                        "canonical_id": g.canonical_id,
                        "bookmark_ids": list(g.bookmark_ids),
                        "confidence": g.confidence,
                    }
                    for g in rep.groups
                ],
            }, indent=2))
            return
        if category:
            print(f"Scope: {category}")
        print(rep.coverage_summary())
        if not rep.groups:
            if rep.truncated:
                print("No duplicates among the bookmarks that were compared.")
            else:
                print("No duplicates found.")
            return
        for k, v in rep.method_counts.items():
            print(f"  {k}: {v} groups")
        for g in rep.groups[:30]:
            print(f"  [{g.method}] keep={g.canonical_id}  others={g.bookmark_ids[1:]}  "
                  f"conf={g.confidence:.2f}")

    def _cmd_urls(self, ns: argparse.Namespace):
        """Preview or apply a bulk host/prefix swap or an http-to-https move."""
        from bookmark_organizer_pro.commands import FieldChangesCommand

        manager = self.bookmark_manager
        if ns.action == "replace":
            if not ns.find or not ns.replace_with:
                return self._usage_error("usage: bop urls replace <old> <new> [--prefix] [--apply]")
            changes, skipped = manager.plan_address_rewrite(ns.find, ns.replace_with, prefix=ns.prefix)
        else:
            changes, skipped = manager.plan_https_upgrades()
        safepoint = ""
        if ns.apply and changes:
            safepoint = manager.create_safepoint(f"urls-{ns.action}") or ""
            if not safepoint:
                return self._failure("No changes made because a recovery safepoint could not be created")
            FieldChangesCommand(
                manager, {bookmark_id: {"url": new_url} for bookmark_id, _old, new_url in changes},
            ).execute()
        if ns.as_json:
            print(json.dumps({
                "applied": bool(ns.apply and changes),
                "safepoint": safepoint,
                "changes": [{"id": i, "url": old, "new_url": new} for i, old, new in changes],
                "skipped": [{"id": i, "url": old, "reason": why} for i, old, why in skipped],
            }, indent=2, ensure_ascii=False))
            return 0
        for bookmark_id, old, new in changes:
            print(f"  #{bookmark_id}: {old} -> {new}")
        for bookmark_id, old, reason in skipped:
            print(f"  skipped #{bookmark_id}: {old} ({reason})")
        if not changes:
            print("No bookmark addresses need changing.")
        elif ns.apply:
            print("✓ " + format_plural(
                "Changed {count} address", "Changed {count} addresses", len(changes), count=len(changes),
            ))
            print(f"  restore safepoint {safepoint}")
        else:
            print(format_plural(
                "{count} address would change. Add --apply to save it.",
                "{count} addresses would change. Add --apply to save them.",
                len(changes), count=len(changes),
            ))
        return 0

    def _cmd_doctor(self, ns: argparse.Namespace):
        """Report library problems, fix them on request, and exit 1 while any remain."""
        from bookmark_organizer_pro.services.library_doctor import examine_library, fix_library

        report = examine_library(self.bookmark_manager)
        fixed = None
        if ns.fix and report.problem_count:
            fixed = fix_library(self.bookmark_manager, report)
            report = examine_library(self.bookmark_manager)
        if ns.as_json:
            payload = report.to_dict()
            if fixed is not None:
                payload["fixed"] = fixed.to_dict()
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 1 if report.problem_count else 0
        if fixed is not None:
            print(
                f"Fixed. Missing paths cleared: {fixed.cleared_paths}, files moved: {fixed.moved_files}, "
                f"dead-link records dropped: {fixed.dropped_dead_links}."
            )
            if fixed.safepoint:
                print(f"  restore safepoint {fixed.safepoint}")
            if fixed.holding_folder:
                print(f"  moved and copied files are in {fixed.holding_folder}")
            for error in fixed.errors:
                self._error(f"Doctor fix failed: {error}")
        for line in report.lines():
            print(line)
        if report.problem_count and not ns.fix:
            print("Run bop doctor --fix to fix these.")
        return 1 if report.problem_count else 0

    def _cmd_scan(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner
        hours = ns.hours
        if ns.all and not ns.list:
            return self._usage_error("scan --all only applies to scan --list")
        scanner = DeadLinkScanner(
            get_bookmarks=lambda: self.bookmark_manager.get_all_bookmarks()
        )
        if ns.list:
            return self._list_dead_links(scanner, include_hidden=ns.all)
        records = scanner.scan_now(only_unchecked_for_hours=hours)
        self.bookmark_manager.save_bookmarks()
        if scanner.progress.offline:
            return self._failure(_offline_message())
        print(f"Scan complete. {len(records)} dead/redirected links recorded.")
        for r in records[:20]:
            print(f"  {r.status} {r.url}  ({r.error})")

    def _list_dead_links(self, scanner, *, include_hidden: bool):
        """Print the saved results the desktop dead-link review works from."""
        records = scanner.list_dead_links(include_hidden=include_hidden)
        if scanner.storage_status.recovery_required:
            return self._failure(
                f"Saved dead-link results could not be read: {scanner.storage_status.error}"
            )
        if not records:
            print("No dead links on file.")
            return 0
        print(format_plural(
            "{count} saved dead-link result:", "{count} saved dead-link results:",
            len(records), count=len(records),
        ))
        for record in records:
            print(
                f"  [{record.bookmark_id}] {record.state()}  {record.last_verdict} "
                f"{record.status}  {record.url}"
            )
            detail = format_plural(
                "checked {count} time", "checked {count} times",
                len(record.history), count=len(record.history),
            )
            if record.detected_at:
                detail += f", last {record.detected_at[:16].replace('T', ' ')}"
            if record.next_retry_at:
                detail += f", retry after {record.next_retry_at[:16].replace('T', ' ')}"
            if record.dismissed_until:
                detail += f", dismissed until {record.dismissed_until[:10]}"
            print(f"       {detail}")
            if record.replacement_url:
                print(f"       new address: {record.replacement_url}")
        return 0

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

    def _cmd_jobs(self, ns: argparse.Namespace):
        """Inspect, retry, or clear the local-only capture/index ledger."""
        from bookmark_organizer_pro.services.job_ledger import JobLedger

        ledger = JobLedger()
        if ns.action == "health":
            health = ledger.health()
            if ns.as_json:
                print(json.dumps(health, indent=2))
                return
            print(
                f"Jobs: {health['jobs']} completed, {health['running']} running, "
                f"{health['failures']} failed ({health['failure_rate']:.1%})"
            )
            print(
                f"Retryable: {health['retryable_failures']}; average: "
                f"{health['average_duration_ms']} ms; 7d processed: "
                f"{health['storage_growth_7d_bytes']} bytes"
            )
            for job_type, metrics in sorted(health["by_type"].items()):
                print(
                    f"  {job_type}: {metrics['jobs']} jobs, "
                    f"{metrics['failures']} failed, {metrics['bytes']} bytes"
                )
            return

        if ns.action == "list":
            records = ledger.list_records(
                job_type=ns.job_type,
                outcome=ns.outcome or "",
                retryable=True if ns.retryable else None,
                limit=ns.limit,
            )
            if ns.as_json:
                from dataclasses import asdict
                print(json.dumps([asdict(record) for record in records], indent=2))
                return
            if not records:
                print("No matching local jobs.")
                return
            for record in records:
                subject = f"bookmark={record.bookmark_id}" if record.bookmark_id is not None else record.domain
                retry = " retryable" if record.retryable else ""
                print(
                    f"{record.job_id} {record.job_type:<12} {record.outcome:<9} "
                    f"{record.duration_ms:>6} ms {record.bytes_processed:>9} bytes "
                    f"{subject or '-'}{retry}"
                )
                if record.error:
                    print(f"  {record.error}")
            return

        if ns.action == "clear":
            removed = ledger.clear(job_type=ns.job_type, outcome=ns.outcome or "")
            print(format_plural(
                "Cleared {count} local job record.", "Cleared {count} local job records.",
                removed, count=removed,
            ))
            return

        if ns.action == "retry":
            if not ns.job_id:
                return self._usage_error("usage: jobs retry <job-id>")
            record = ledger.get(ns.job_id)
            if record is None:
                return self._failure("Job not found or ID prefix is ambiguous.")
            if not record.retryable:
                return self._failure("Job is not retryable.")
            ok, detail = self._retry_local_job(record)
            if not ok:
                return self._failure("Retry failed: " + detail)
            print("Retried: " + detail)
            return 0

    def _retry_local_job(self, record) -> tuple[bool, str]:
        """Dispatch a durable job record without storing sensitive arguments."""
        bookmark = (
            self.bookmark_manager.get_bookmark(record.bookmark_id)
            if record.bookmark_id is not None else None
        )
        if record.job_type in {
            "snapshot",
            "ingest",
            "youtube_transcript",
            "youtube_transcript_remove",
            "embedding",
            "metadata",
            "link_check",
        } and not bookmark:
            return False, "bookmark no longer exists"

        if record.job_type == "snapshot":
            from bookmark_organizer_pro.services.snapshot import SnapshotArchiver
            ok, detail = SnapshotArchiver().snapshot(bookmark)
            if ok:
                self.bookmark_manager.save_bookmarks()
            return ok, detail
        if record.job_type == "ingest":
            from bookmark_organizer_pro.services.ingest import ContentIngestor
            result = ContentIngestor().ingest_bookmark(bookmark)
            if result.apply_to(bookmark):
                self.bookmark_manager.save_bookmarks()
            return result.success, result.error or "content ingested"
        if record.job_type == "youtube_transcript":
            from bookmark_organizer_pro.services.youtube_transcript import YouTubeTranscriptService
            service = YouTubeTranscriptService()
            result = service.capture(
                bookmark,
                language=record.language or "en",
            )
            if result.success:
                service.apply(bookmark, result)
                self.bookmark_manager.save_bookmarks()
            return result.success, result.error or f"transcript {result.status}"
        if record.job_type == "youtube_transcript_remove":
            from bookmark_organizer_pro.services.youtube_transcript import YouTubeTranscriptService
            result = YouTubeTranscriptService().remove(bookmark)
            if result.success:
                self.bookmark_manager.save_bookmarks()
            return result.success, result.error or f"transcript {result.status}"
        if record.job_type == "embedding":
            from bookmark_organizer_pro.services.embeddings import EmbeddingService
            text = EmbeddingService.bookmark_source_text(bookmark)
            chunks = EmbeddingService.chunk_text(text)
            count = self._vector_store().upsert_bookmark(bookmark.id, chunks)
            if count:
                bookmark.embedding_model = self._embedder().identity["id"]
                bookmark.embedding_dim = self._embedder().dim
                self.bookmark_manager.save_bookmarks()
            return bool(count), format_plural(
                "indexed {count} chunk", "indexed {count} chunks", count, count=count,
            )
        if record.job_type == "metadata":
            from bookmark_organizer_pro.utils.metadata import (
                fetch_page_metadata,
                fill_missing_metadata,
            )
            metadata = fetch_page_metadata(bookmark.url)
            # Only blanks are filled, so a title or description you wrote stays.
            if fill_missing_metadata(bookmark, metadata):
                self.bookmark_manager.save_bookmarks()
            return bool(metadata.get("title") or metadata.get("description")), "metadata refreshed"
        if record.job_type == "link_check":
            from bookmark_organizer_pro.link_checker import (
                NO_ANSWER_STATUSES,
                SKIP_REASONS,
                LinkChecker,
            )
            from bookmark_organizer_pro.services.dead_link_scanner import apply_check_verdict
            valid, status = LinkChecker()._check_url(bookmark)
            recorded = apply_check_verdict(bookmark, valid, status)
            self.bookmark_manager.save_bookmarks()
            if status in SKIP_REASONS:
                return False, f"not checked: {SKIP_REASONS[status]}"
            if status in NO_ANSWER_STATUSES:
                return False, "no HTTP response; left unchanged"
            if not recorded:
                return False, f"rate limited (HTTP {status}); left unchanged"
            return True, f"HTTP {status}"
        if record.job_type == "rss":
            from bookmark_organizer_pro.services.job_ledger import safe_domain
            from bookmark_organizer_pro.services.rss_feeds import FeedIngestor, FeedRegistry
            registry = FeedRegistry()
            matches = [feed for feed in registry.list_feeds() if safe_domain(feed.url) == record.domain]
            if len(matches) != 1:
                return False, "feed no longer exists or domain is ambiguous"
            count = FeedIngestor(registry, self.bookmark_manager.add_bookmark).fetch_one(matches[0].id)
            return True, format_plural(
                "added {count} item", "added {count} items", count, count=count,
            )
        return False, f"retry is unavailable for {record.job_type} jobs"

    @staticmethod
    def _print_import_session(importer) -> None:
        report = getattr(importer, "last_session_report", None)
        if not report:
            return
        causes = "; ".join(f"{cause} ({count})" for cause, count in report.causes.items()) or "none"
        # The reconciliation answers "did all of it arrive", which is the
        # question a large import leaves a user with.
        print(
            f"  found={report.found} added={report.added} updated={report.updated} "
            f"merged={report.merged} duplicates={report.duplicates} excluded={report.excluded} "
            f"failed={report.failed} losses={report.losses} pending={report.pending}"
        )
        if report.malformed_source:
            print(f"  DAMAGED SOURCE: {report.malformed_source}")
            print("  The file itself is incomplete, so this is not all of it.")
        if not report.balances:
            print(
                f"  ACCOUNTING ERROR: {report.unaccounted} of {report.found} records "
                f"have no recorded outcome; the import is not verified complete"
            )
        print(
            f"  session={report.session_id} status={report.status} failed={report.failed} "
            f"losses={report.losses} pending={report.pending} duration={report.duration_ms}ms "
            f"causes={causes}"
        )
        if report.failed or report.pending:
            print(
                f"  review the rows that did not land: "
                f"bop imports rejected {report.session_id[:12]} --out rejected.csv"
            )

    def _cmd_import_sessions(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

        sessions = ImportSessionManager()
        action = ns.action
        if action == "list":
            reports = sessions.list(ns.limit)
            if ns.as_json:
                print(json.dumps([report.to_dict() for report in reports], indent=2))
            else:
                for report in reports:
                    print(
                        f"{report.session_id} {report.status:<11} {report.source:<24} "
                        f"added={report.added} duplicate={report.duplicates} "
                        f"failed={report.failed} loss={report.losses} "
                        f"pending={report.pending} duration={report.duration_ms}ms"
                    )
            return 0
        if not ns.session_id:
            self._error(f"imports {action} requires a session ID")
            return 2
        try:
            if action == "rejected":
                session = sessions.get(ns.session_id)
                if not session:
                    raise RuntimeError("Import session was not found or the prefix is ambiguous")
                rows = sessions.rejected_rows(ns.session_id)
                if getattr(ns, "out", None):
                    written = sessions.write_rejected_rows(ns.session_id, ns.out)
                    print(format_plural(
                        "Wrote {count} rejected row: {path}", "Wrote {count} rejected rows: {path}",
                        len(rows), count=len(rows), path=written,
                    ))
                elif ns.as_json:
                    print(json.dumps(rows, indent=2))
                else:
                    for row in rows:
                        print(f"{row['position']:>7}  {row['state']:<9} {row['url']}  {row['reason']}")
                    if not rows:
                        print("Every record in this import landed.")
                return 0
            if action == "show":
                session = sessions.get(ns.session_id)
                if not session:
                    raise RuntimeError("Import session was not found or the prefix is ambiguous")
                report = sessions.report(ns.session_id)
            elif action == "retry":
                report = sessions.retry(self.bookmark_manager, ns.session_id)
            elif action == "cancel":
                if not sessions.request_cancel(ns.session_id):
                    raise RuntimeError("Import session was not found")
                report = sessions.report(ns.session_id)
            else:
                report = sessions.rollback(self.bookmark_manager, ns.session_id)
        except RuntimeError as exc:
            self._error(str(exc))
            return 1
        if ns.as_json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            causes = "; ".join(f"{cause} ({count})" for cause, count in report.causes.items()) or "none"
            print(
                f"Session {report.session_id}: {report.status}; {report.found} found, "
                f"{report.added} added, "
                f"{report.duplicates} duplicates, {report.failed} failed, "
                f"{report.losses} losses, {report.pending} pending, "
                f"{report.duration_ms}ms; causes: {causes}"
            )
            if not report.balances:
                print(
                    f"  ACCOUNTING ERROR: {report.unaccounted} of {report.found} records "
                    f"have no recorded outcome"
                )
        return 0

    def _cmd_import_pocket(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import PocketExportImporter, import_into
        importer = PocketExportImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_firefox_backup(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers import FirefoxBookmarkBackupImporter
        from bookmark_organizer_pro.importers_extra import import_into
        importer = FirefoxBookmarkBackupImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(
            f"Firefox backup import: {added} added, {dupes} duplicates skipped, "
            f"{importer.stats.skipped} invalid/missing URL skipped"
        )
        self._print_import_session(importer)

    def _cmd_import_omnivore(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import OmnivoreImporter, import_into
        from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

        importer = OmnivoreImporter()
        if Path(ns.file).is_dir():
            # The durable session tracks files, so expand an unpacked export.
            files = OmnivoreImporter.metadata_files(ns.file)
            if not files:
                self._error(f"No metadata_*.json files found in {ns.file}")
                return 1
            report = ImportSessionManager().run(
                self.bookmark_manager, importer, files, source="omnivore"
            )
            print(f"+{report.added} ({report.duplicates} duplicates skipped)")
            importer.last_session_report = report
            self._print_import_session(importer)
            return 0
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_csv(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import MappedCSVImporter, import_into

        mapping = {}
        for pair in getattr(ns, "map", None) or []:
            field, _, column = str(pair).partition("=")
            if not field.strip() or not column.strip():
                return self._usage_error("--map expects field=column, e.g. --map url=Address")
            if field.strip() not in MappedCSVImporter.ALIASES:
                return self._usage_error(
                    f"unknown field {field.strip()!r}; choose from "
                    f"{', '.join(sorted(MappedCSVImporter.ALIASES))}"
                )
            mapping[field.strip()] = column.strip()

        if getattr(ns, "show_columns", False):
            headers = MappedCSVImporter.headers(ns.file)
            suggested = MappedCSVImporter.suggest_mapping(headers)
            print("Columns: " + ", ".join(headers))
            for field in sorted(MappedCSVImporter.ALIASES):
                print(f"  {field:<16} -> {suggested.get(field, '(unmapped)')}")
            return 0

        importer = MappedCSVImporter(mapping)
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_readwise(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import ReadwiseReaderCSVImporter, import_into
        importer = ReadwiseReaderCSVImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_pinboard(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import PinboardJSONImporter, import_into
        importer = PinboardJSONImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_instapaper(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import InstapaperImporter, import_into
        importer = InstapaperImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_import_reddit(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import RedditSavedImporter, import_into
        importer = RedditSavedImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"+{added} ({dupes} duplicates skipped)")
        self._print_import_session(importer)

    def _cmd_zip_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.zip_export import ZipExporter
        ze = ZipExporter()
        target = ns.target
        out_path = Path(ns.path) if ns.path else None
        if target == "all":
            ok, path = ze.export_collection(self.bookmark_manager.get_all_bookmarks(), out_path=out_path)
            if not ok:
                return self._failure(f"ZIP export failed: {path}")
            print(f"wrote: {path}")
        else:
            try:
                bid = int(target)
            except ValueError:
                return self._usage_error("error: bookmark ID must be an integer")
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                return self._failure("Bookmark not found")
            ok, path = ze.export_one(bm, out_path=out_path)
            if not ok:
                return self._failure(f"ZIP export failed: {path}")
            print(f"wrote: {path}")
        return 0

    def _cmd_encrypt(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.encryption import encrypt_to_file
        from bookmark_organizer_pro.services.settings_store import active_library_file
        import getpass as _getpass
        passphrase = ns.passphrase
        src = Path(ns.src) if ns.src else active_library_file()
        dst = Path(ns.dst) if ns.dst else None
        use_recovery = getattr(ns, 'recovery', True)
        if not passphrase:
            passphrase = _getpass.getpass("Passphrase: ")
        if not passphrase:
            return self._usage_error("error: passphrase required")
        try:
            out_path = dst or src.with_suffix(src.suffix + ".enc")
            rk = encrypt_to_file(passphrase, src.read_bytes(), out_path, recovery=use_recovery)
            print(f"encrypted -> {out_path}")
            if rk:
                print(f"\nRECOVERY KEY (save this, it can decrypt without the passphrase):\n  {rk}\n")
        except Exception as e:
            return self._failure(f"Encryption failed: {e}")
        return 0

    def _cmd_decrypt(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.encryption import EncryptedStore
        import getpass as _getpass
        passphrase = ns.passphrase
        src_val = ns.src
        dst = Path(ns.dst) if ns.dst else None
        recovery_key = getattr(ns, 'recovery_key', None)

        if recovery_key and passphrase:
            # Recovery mode has no passphrase, so its one or two positional
            # values are source and optional destination respectively.
            if src_val and dst is None:
                dst = Path(src_val)
            src_val = passphrase
            passphrase = None
        elif passphrase and not src_val:
            src_val = passphrase
            passphrase = None

        if not src_val:
            return self._usage_error("usage: decrypt [passphrase] <src> [dst]")

        src = Path(src_val)

        if recovery_key:
            try:
                out_path = dst or src.with_suffix("")
                EncryptedStore.decrypt_recovery_file(src, recovery_key, out_path)
                print(f"decrypted (recovery key) -> {out_path}")
            except Exception as e:
                return self._failure(f"Decryption failed: {e}")
            return 0

        if not passphrase:
            passphrase = _getpass.getpass("Passphrase: ")
        if not passphrase:
            return self._usage_error("error: passphrase required")
        try:
            store = EncryptedStore(passphrase)
            was_legacy = EncryptedStore.format_version(src.read_bytes()) in (1, 2)
            out = store.decrypt_file(src, dst)
            store.close()
            print(f"decrypted -> {out}")
            if was_legacy and EncryptedStore.format_version(src.read_bytes()) not in (1, 2):
                print(f"upgraded {src.name} to the current encrypted format")
        except Exception as e:
            return self._failure(f"Decryption failed: {e}")
        return 0

    def _cmd_read_later(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.read_later import ReadLaterQueue
        sub = ns.action
        if sub == "list":
            for bm in ReadLaterQueue.list_queue(self.bookmark_manager.get_all_bookmarks()):
                print(f"  {bm.read_later_position:3d}. [{bm.id}] {bm.title[:60]}")
            return
        if sub == "next":
            bm = ReadLaterQueue.peek_next(self.bookmark_manager.get_all_bookmarks())
            if bm:
                print(f"[{bm.id}] {bm.title}\n  {bm.url}")
            else:
                print("(empty)")
            return
        if sub in {"add", "done"}:
            bid = ns.bookmark_id
            if bid is None:
                return self._usage_error(
                    "usage: read-later {add|next|done|list} [id]"
                )
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                return self._failure("Bookmark not found")
            if sub == "add":
                ReadLaterQueue.enqueue(bm)
            else:
                ReadLaterQueue.complete(bm)
            self.bookmark_manager.save_bookmarks()
            print("ok")
            return 0

    def _cmd_remind(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.models.bookmark import parse_remind_on

        if ns.action in {"due", "list"}:
            rows = sorted(
                (
                    bm for bm in self.bookmark_manager.get_all_bookmarks()
                    if (bm.reminder_due() if ns.action == "due" else bm.remind_on)
                ),
                key=lambda bm: (bm.remind_on, bm.id),
            )
            for bm in rows:
                print(f"  {bm.remind_on}  [{bm.id}] {bm.title[:60]}")
            if not rows:
                print("No reminders are due." if ns.action == "due" else "No reminders set.")
            return 0
        if ns.bookmark_id is None or (ns.action == "set" and not ns.date):
            return self._usage_error("usage: remind set <id> <date> | remind clear <id>")
        try:
            remind_on = parse_remind_on(ns.date) if ns.action == "set" else ""
        except ValueError as exc:
            return self._usage_error(str(exc))
        changed = self.bookmark_manager.edit_bookmark(
            ns.bookmark_id, lambda bm: setattr(bm, "remind_on", remind_on),
        )
        if changed is None:
            return self._failure("Bookmark not found")
        if remind_on:
            print(f"Reminder for [{ns.bookmark_id}] set to {remind_on}")
        else:
            print(f"Reminder for [{ns.bookmark_id}] cleared")
        return 0

    def _cmd_reader(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.reader_annotations import (
            ANNOTATION_EXPORT_FORMATS,
            HIGHLIGHT_COLORS,
            ReaderAnnotationStore,
            export_annotations,
            export_bookmark_highlights,
        )
        from bookmark_organizer_pro.services.highlight_workspace import (
            HighlightWorkspaceQuery,
            HighlightWorkspaceService,
        )
        usage = (
            "usage: reader {list <bookmark-id>|add <bookmark-id> <start> <end> "
            "[--color yellow|green|blue|pink] [--note TEXT]|note <highlight-id> "
            "<text>|delete <highlight-id>|export <bookmark-id|all> "
            "[--format markdown|csv|json|jsonld] [--template FILE] [--changed-since ISO] "
            "[--output PATH]|import <file.json|file.jsonld>|link <highlight-id>}"
        )
        sub = ns.action
        reader_args = ns.reader_args or []

        if not sub:
            return self._usage_error(usage)

        store = ReaderAnnotationStore()

        if sub == "list" and (not reader_args or reader_args[0].lower() == "all"):
            workspace = HighlightWorkspaceService(bookmark_manager=self.bookmark_manager)
            try:
                page = workspace.query(
                    HighlightWorkspaceQuery.create(
                        text=ns.text,
                        note=ns.note_filter,
                        tag=ns.tag,
                        color=ns.color,
                        bookmark_id=ns.bookmark_id,
                        review_status=ns.review,
                        anchor_status=ns.anchor,
                        limit=ns.limit,
                        offset=ns.offset,
                    )
                )
            except ValueError as exc:
                return self._usage_error(f"error: {exc}")
            if not page.items:
                print("(no reader highlights)")
                return 0
            print(format_plural(
                "{count} matching highlight; showing {first}-{last}",
                "{count} matching highlights; showing {first}-{last}",
                page.total, count=page.total,
                first=page.offset + 1, last=page.offset + len(page.items),
            ))
            for item in page.items:
                title = item.bookmark_title or "(missing bookmark)"
                preview = item.preview or "(empty highlight)"
                note = f" note={item.highlight.note[:40]}" if item.highlight.note else ""
                print(
                    f"{item.id} bookmark={item.bookmark_id} {title} "
                    f"[{item.highlight.color} {item.review_status} {item.highlight.anchor_status}] "
                    f"{preview}{note}"
                )
            if page.has_more:
                print(f"next offset: {page.next_offset}")
            return 0

        if sub == "list" and reader_args:
            try:
                bid = int(reader_args[0])
            except ValueError:
                return self._usage_error("error: bookmark ID must be an integer")
            highlights = store.list_for_bookmark(bid)
            if not highlights:
                print("(no reader highlights)")
                return 0
            for item in highlights:
                preview = " ".join(item.text.split())[:80]
                note = f" note={item.note[:40]}" if item.note else ""
                print(f"{item.id} {item.char_start}-{item.char_end} "
                      f"{item.color}: {preview}{note}")
            return 0

        if sub == "add" and len(reader_args) >= 3:
            try:
                bid = int(reader_args[0])
                start = int(reader_args[1])
                end = int(reader_args[2])
            except ValueError:
                return self._usage_error(
                    "error: bookmark ID and range must be integers"
                )
            color = ns.color or "yellow"
            note = ns.note
            if color.lower() not in HIGHLIGHT_COLORS:
                return self._usage_error(
                    "error: color must be one of yellow, green, blue, pink"
                )
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                return self._failure("Bookmark not found")
            try:
                highlight = store.add_for_bookmark(bm, start, end, color=color, note=note)
            except ValueError as exc:
                return self._usage_error(f"error: {exc}")
            print(f"highlight added: {highlight.id}")
            return 0

        if sub == "note" and len(reader_args) >= 2:
            if store.set_note(reader_args[0], " ".join(reader_args[1:])):
                print("ok")
                return 0
            return self._failure("Highlight not found")

        if sub == "delete" and reader_args:
            if not store.delete(reader_args[0]):
                return self._failure("Highlight not found")
            print("ok")
            return 0

        if sub == "due":
            due = store.due_for_review(
                bookmark_ids=[bm.id for bm in self.bookmark_manager.get_all_bookmarks()],
            )
            if not due:
                print("No highlights due for review.")
                return 0
            print(format_plural(
                "{count} highlight due for review:", "{count} highlights due for review:",
                len(due), count=len(due),
            ))
            for item in due[:20]:
                preview = " ".join(item.text.split())[:60]
                next_r = item.sr_next_review or "new"
                print(f"  {item.id} [interval={item.sr_interval}d next={next_r}] {preview}")
            return 0

        if sub == "review" and len(reader_args) >= 2:
            hid = reader_args[0]
            try:
                quality = int(reader_args[1])
            except ValueError:
                return self._usage_error("error: quality must be 0-5")
            if store.record_review(hid, quality):
                h = store.get(hid)
                print(f"reviewed: interval={h.sr_interval}d ease={h.sr_ease:.2f} next={h.sr_next_review}")
            else:
                return self._failure("Highlight not found")
            return 0

        if sub == "export" and reader_args:
            export_all = reader_args[0].lower() == "all"
            if export_all:
                bookmarks = self.bookmark_manager.get_all_bookmarks()
                workspace = HighlightWorkspaceService(
                    store=store,
                    bookmarks=bookmarks,
                )
            else:
                try:
                    bid = int(reader_args[0])
                except ValueError:
                    return self._usage_error(
                        "error: bookmark ID must be an integer or 'all'"
                    )
                bm = self.bookmark_manager.get_bookmark(bid)
                if not bm:
                    return self._failure("Bookmark not found")
                bookmarks = [bm]
                highlights = store.list_for_bookmark(bid)

            advanced = ns.format != "markdown" or ns.template or ns.changed_since
            if export_all:
                suffix = ANNOTATION_EXPORT_FORMATS[ns.format]
                output = Path(ns.output) if ns.output else (
                    Path.cwd() / f"reader-annotations{suffix}"
                )
                if output.exists() and output.is_dir():
                    output = output / f"reader-annotations{suffix}"
                elif not output.suffix:
                    output = output / f"reader-annotations{suffix}"
                try:
                    path = workspace.export(
                        output,
                        query=HighlightWorkspaceQuery.create(
                            text=ns.text,
                            note=ns.note_filter,
                            tag=ns.tag,
                            color=ns.color,
                            bookmark_id=ns.bookmark_id,
                            review_status=ns.review,
                            anchor_status=ns.anchor,
                            limit=ns.limit,
                            offset=0,
                        ),
                        output_format=ns.format,
                        template_path=ns.template,
                        changed_since=ns.changed_since,
                    )
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    return self._failure(f"Reader export failed: {exc}")
            elif not advanced:
                path = export_bookmark_highlights(
                    bookmarks[0], highlights,
                    output_dir=Path(ns.output) if ns.output else None,
                )
            else:
                suffix = ANNOTATION_EXPORT_FORMATS[ns.format]
                output = Path(ns.output) if ns.output else (
                    Path.cwd() / f"reader-annotations{suffix}"
                )
                if output.exists() and output.is_dir():
                    output = output / f"reader-annotations{suffix}"
                elif not output.suffix:
                    output = output / f"reader-annotations{suffix}"
                try:
                    path = export_annotations(
                        bookmarks,
                        highlights,
                        output,
                        output_format=ns.format,
                        template_path=ns.template,
                        changed_since=ns.changed_since,
                    )
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    return self._failure(f"Reader export failed: {exc}")
            print(f"reader highlights exported: {path}")
            return 0

        if sub == "import" and reader_args:
            workspace = HighlightWorkspaceService(
                store=store, bookmark_manager=self.bookmark_manager,
            )
            try:
                result = workspace.import_file(reader_args[0])
            except (OSError, ValueError, RuntimeError) as exc:
                return self._failure(f"Reader import failed: {exc}")
            print(format_plural(
                "{count} highlight imported, {present} already in the library",
                "{count} highlights imported, {present} already in the library",
                result.imported, count=result.imported, present=result.already_present,
            ))
            if result.kept_extra_fields:
                print(format_plural(
                    "{count} highlight kept extra fields that will be written back on a JSON-LD export",
                    "{count} highlights kept extra fields that will be written back on a JSON-LD export",
                    result.kept_extra_fields, count=result.kept_extra_fields,
                ))
            for url in result.unmatched_urls:
                print(f"no bookmark for this page, so its highlights were left out: {url}")
            for issue in result.issues:
                print(issue)
            return 0

        if sub == "link" and reader_args:
            workspace = HighlightWorkspaceService(
                store=store, bookmark_manager=self.bookmark_manager,
            )
            record = workspace.get(reader_args[0])
            if record is None:
                return self._failure("Highlight not found")
            link = record.public_link
            if not link:
                return self._failure(
                    "Only highlights on HTTP and HTTPS pages have a public link"
                )
            print(link)
            return 0

        return self._usage_error(usage)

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

    def _cmd_sqlite_migrate(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.core import migrate_json_to_sqlite
        source = Path(ns.source).expanduser() if ns.source else MASTER_BOOKMARKS_FILE
        dest = Path(ns.dest).expanduser() if ns.dest else MASTER_BOOKMARKS_FILE.with_suffix(".sqlite")
        count = migrate_json_to_sqlite(source, dest)
        print(f"Migrated {count} bookmarks to {dest}")

    def _cmd_recovery_bundle(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.recovery_bundle import (
            create_verified_bundle,
            restore_recovery_bundle,
            validate_recovery_bundle,
        )

        path = Path(ns.path).expanduser()
        if ns.action == "create":
            created, report = create_verified_bundle(path)
            print(f"Recovery bundle created: {created}")
            print(f"Verified: {report.file_count} files, {report.total_bytes} bytes")
            return 0
        if ns.action == "validate":
            report = validate_recovery_bundle(path)
            self._print_recovery_bundle_report(report)
            return 0 if report.valid else 1
        result = restore_recovery_bundle(path, dry_run=not ns.apply)
        self._print_recovery_bundle_report(result.report)
        if not result.report.valid:
            return 1
        if result.applied:
            print(
                f"Restore applied: {result.restored_count} bookmarks reopened "
                f"with the {result.storage_backend} backend."
            )
            print(f"Rollback bundle: {result.rollback_bundle}")
        else:
            print("Dry run only; no files were changed. Re-run with --apply to restore.")
        return 0

    @staticmethod
    def _print_recovery_bundle_report(report):
        state = "valid" if report.valid else "invalid"
        print(f"Recovery bundle: {state}")
        print(f"Files: {report.file_count}; uncompressed bytes: {report.total_bytes}")
        if report.storage_backend:
            print(f"Storage backend: {report.storage_backend}")
        for action in report.actions:
            suffix = f": {action.detail}" if action.detail else ""
            print(f"Plan: {action.kind} {action.path}{suffix}")
        for warning in report.warnings:
            print(f"Warning: {warning}")
        for error in report.errors:
            BookmarkCLI._error(f"Error: {error}")
        for index_name, required in sorted(report.rebuild.items()):
            if required is True:
                print(f"Rebuild after restore: {index_name}")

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

    def _cmd_obsidian_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.obsidian_export import export_collection
        if not ns.vault_path:
            return self._usage_error(
                "usage: obsidian-export <vault_path> [--tag TAG] "
                "[--category CAT] [--since DATE]"
            )
        vault = Path(ns.vault_path).expanduser()
        bms = self.bookmark_manager.get_all_bookmarks()
        paths = export_collection(bms, vault, tag_filter=ns.tag,
                                  category_filter=ns.category, since=ns.since)
        print(f"Exported {len(paths)} bookmarks to {vault}")

    def _cmd_epub_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.epub_export import export_epub
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_epub(bms, output_path=output, title=ns.title, language=ns.language)
        print(f"EPUB exported: {path} ({len(bms)} bookmarks)")

    def _cmd_atom_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_atom
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_atom(bms, title=ns.title, output_path=output)
        print(f"Atom feed exported: {path} ({len(bms)} entries)")

    def _cmd_json_feed(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_json_feed
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_json_feed(bms, title=ns.title, output_path=output)
        print(f"JSON Feed exported: {path} ({len(bms)} items)")

    def _cmd_opds_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_opds
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_opds(bms, title=ns.title, output_path=output,
                           catalog_url=ns.catalog_url)
        print(f"OPDS feed exported: {path} ({len(bms)} entries)")

    def _cmd_opds2_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_opds2
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_opds2(bms, title=ns.title, output_path=output,
                            catalog_url=ns.catalog_url)
        print(f"OPDS 2.0 feed exported: {path} ({len(bms)} entries)")

    def _cmd_graph_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.bookmark_graph import export_bookmark_graph_json
        output = Path(ns.output) if ns.output else None
        limit = ns.limit
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        path = export_bookmark_graph_json(bookmarks, output_path=output, max_bookmarks=limit)
        print(f"Graph exported: {path} ({min(len(bookmarks), max(0, limit))} bookmarks)")

    def _cmd_import_matter(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import MatterImporter, import_into
        importer = MatterImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"Matter import: {added} added, {dupes} duplicates skipped")
        self._print_import_session(importer)

    def _cmd_import_zotero(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.services.zotero_interop import import_zotero_rdf
        bookmarks = import_zotero_rdf(ns.file)
        added = 0
        dupes = 0
        for bm in bookmarks:
            if self.bookmark_manager.url_exists(bm.url):
                dupes += 1
                continue
            self.bookmark_manager.add_bookmark(bm, save=False)
            added += 1
        if added:
            self.bookmark_manager.save_bookmarks()
        print(f"Zotero import: {added} bookmarks added ({dupes} duplicates skipped)")

    def _cmd_zotero_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.zotero_interop import export_zotero_rdf
        output = Path(ns.output) if ns.output else None
        bms = self.bookmark_manager.get_all_bookmarks()
        path = export_zotero_rdf(bms, output_path=output)
        print(f"Zotero RDF export: {path} ({len(bms)} items)")

    def _cmd_import_wallabag(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import WallabagJSONImporter, import_into
        importer = WallabagJSONImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"Wallabag import: {added} added, {dupes} duplicates skipped")
        self._print_import_session(importer)

    def _cmd_import_arc(self, ns: argparse.Namespace):
        if not ns.file:
            return self._usage_error(f"usage: {ns._usage_hint}")
        from bookmark_organizer_pro.importers_extra import ArcBrowserImporter, import_into
        importer = ArcBrowserImporter()
        added, dupes = import_into(self.bookmark_manager, importer, ns.file)
        print(f"Arc Browser import: {added} added, {dupes} duplicates skipped")
        self._print_import_session(importer)

    def _cmd_import_browser(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.importers import BrowserProfileImporter
        importer = BrowserProfileImporter()
        if ns.browser == "edge-collections":
            return self._import_edge_collections(importer, ns.profile)

        browsers = [ns.browser] if ns.browser else importer.get_available_browsers()
        if not browsers:
            return self._failure("No browser profiles detected on this system.")

        total_added = 0
        total_dupes = 0
        matched_profiles = 0
        for browser in browsers:
            if not importer.is_installed(browser):
                print(f"  {browser}: not installed on this computer (no profile folder found)")
                continue
            profiles = importer.get_profiles(browser)
            if not profiles:
                print(f"  {browser}: no profiles found")
                continue
            target_profiles = profiles
            if ns.profile:
                target_profiles = [(n, p) for n, p in profiles if n == ns.profile]
                if not target_profiles:
                    self._error(f"{browser}: profile '{ns.profile}' not found")
                    continue
            for profile_name, profile_path in target_profiles:
                matched_profiles += 1
                if importer.is_firefox_family(browser):
                    bookmarks = importer.import_from_firefox(profile_path)
                else:
                    bookmarks = importer.import_from_chrome(profile_path)
                added = 0
                dupes = 0
                for bm in bookmarks:
                    if self.bookmark_manager.url_exists(bm.url):
                        dupes += 1
                        continue
                    self.bookmark_manager.add_bookmark(bm, save=False)
                    added += 1
                if added:
                    self.bookmark_manager.save_bookmarks()
                total_added += added
                total_dupes += dupes
                print(f"  {browser}/{profile_name}: {added} added, {dupes} duplicates")

        if not matched_profiles:
            return 1
        print(f"Browser import complete: {total_added} added, {total_dupes} duplicates skipped")
        return 0

    def _import_edge_collections(self, profiles, profile_name=None) -> int:
        from bookmark_organizer_pro.importers_extra import EdgeCollectionsImporter, import_into

        databases = profiles.get_edge_collections()
        if profile_name:
            databases = [(name, path) for name, path in databases if name == profile_name]
        if not databases:
            where = profiles.BROWSER_PATHS.get("edge", {}).get(profiles.os_name)
            return self._failure(
                "No Edge Collections database was found"
                + (f" in profile '{profile_name}'" if profile_name else " in any Edge profile")
                + f" (looked for Collections/collectionsSQLite under {where})."
            )
        importer = EdgeCollectionsImporter()
        added, dupes = import_into(self.bookmark_manager, importer, [str(path) for _name, path in databases])
        names = ", ".join(name for name, _path in databases)
        print(f"Edge Collections import ({names}): {added} added, {dupes} duplicates skipped")
        self._print_import_session(importer)
        return 0


def _use_utf8_when_redirected() -> None:
    """Write UTF-8 to pipes and files, where Windows would pick a legacy code page.

    Without this, ``bop add ... > log.txt`` saved the bookmark and then failed on
    the check mark. PYTHONIOENCODING still wins for anyone who sets it.
    """
    if os.environ.get("PYTHONIOENCODING"):
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and not stream.isatty():
            reconfigure(encoding="utf-8", errors="replace")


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
