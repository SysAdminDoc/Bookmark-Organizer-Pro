"""Import and migration commands for the bop CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from bookmark_organizer_pro.cli_commands.base import CommandBase
from bookmark_organizer_pro.constants import MASTER_BOOKMARKS_FILE
from bookmark_organizer_pro.i18n import format_message, format_plural


class MigrationCommandsMixin(CommandBase):
    """File, folder, browser and service imports, import sessions, competitor
    migrations and the SQLite move."""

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

    def _cmd_sqlite_migrate(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.core import migrate_json_to_sqlite
        source = Path(ns.source).expanduser() if ns.source else MASTER_BOOKMARKS_FILE
        dest = Path(ns.dest).expanduser() if ns.dest else MASTER_BOOKMARKS_FILE.with_suffix(".sqlite")
        count = migrate_json_to_sqlite(source, dest)
        print(f"Migrated {count} bookmarks to {dest}")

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
        from bookmark_organizer_pro.importers import BrowserProfileImporter, SessionImportStats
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
                if browser == "zen":
                    stats = SessionImportStats()
                    bookmarks = importer.import_from_zen(profile_path, stats)
                    for extras in stats.library_extras:
                        self.bookmark_manager.import_library_extras(extras)
                elif importer.is_firefox_family(browser):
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
