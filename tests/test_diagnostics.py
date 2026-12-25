"""Diagnostics and support bundle tests."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from bookmark_organizer_pro.services import local_state


class TestDiagnosticsSupportBundle(unittest.TestCase):

    def test_support_bundle_excludes_bookmark_content_and_redacts_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_file = root / "logs" / "bookmark_organizer.log"
            log_file.parent.mkdir(parents=True)
            log_file.write_text(
                "2026-06-27 | ERROR | BookmarkOrganizer | Authorization: Bearer secret-token\n"
                "2026-06-27 | INFO | BookmarkOrganizer | api_key=secret-key\n",
                encoding="utf-8",
            )
            bookmarks = root / "master_bookmarks.json"
            bookmarks.write_text(json.dumps([{"title": "Private bookmark title"}]), encoding="utf-8")
            settings = root / "settings.json"
            settings.write_text(json.dumps({"apiToken": "secret-settings-token"}), encoding="utf-8")
            bundle = root / "support.zip"

            with patch.object(local_state, "LOG_FILE", log_file), \
                    patch.object(local_state, "MASTER_BOOKMARKS_FILE", bookmarks), \
                    patch.object(local_state, "SETTINGS_FILE", settings), \
                    patch.object(local_state, "SUPPORT_BUNDLES_DIR", root):
                bundle_path = local_state.export_redacted_support_bundle(bundle)
                summary = local_state.format_diagnostics(local_state.build_diagnostics_snapshot())

            self.assertEqual(bundle, bundle_path)
            self.assertNotIn("Private bookmark title", summary)
            self.assertNotIn("secret-token", summary)
            self.assertIn("bookmark contents excluded", summary)

            with zipfile.ZipFile(bundle_path) as archive:
                names = set(archive.namelist())
                self.assertEqual(
                    {
                        "diagnostics.json",
                        "diagnostics.txt",
                        "recent_log_redacted.txt",
                        "crash_reports_redacted.txt",
                        "README.txt",
                    },
                    names,
                )
                combined = "\n".join(archive.read(name).decode("utf-8") for name in sorted(names))

            self.assertNotIn("Private bookmark title", combined)
            self.assertNotIn("secret-token", combined)
            self.assertNotIn("secret-key", combined)
            self.assertNotIn("secret-settings-token", combined)
            self.assertIn("[REDACTED:", combined)
            self.assertIn('"bookmark_contents_included": false', combined)
            self.assertIn('"free_form_log_messages_included": false', combined)

    def test_preview_is_exact_allowlisted_payload_and_host_retention_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_file = root / "bookmark_organizer.log"
            private_title = "Quarterly acquisition target"
            encoded = base64.b64encode(b"encoded-secret-fragment").decode("ascii")
            log_file.write_text(
                "2026-07-29 18:03:04 | ERROR | BookmarkOrganizer | "
                f"title={private_title} owner=alice@example.test "
                "GET https://user:pw@docs.example.test/private/report?"
                f"token=secret#fragment file=C:\\Users\\Alice\\report.txt {encoded} "
                "ValueError\n"
                "Traceback (most recent call last):\n"
                "  File \"C:\\Users\\Alice\\app.py\", line 7\n",
                encoding="utf-8",
            )
            destination = root / "support.zip"
            with patch.object(local_state, "LOG_FILE", log_file), \
                    patch.object(local_state, "MASTER_BOOKMARKS_FILE", root / "bookmarks.json"), \
                    patch.object(local_state, "SETTINGS_FILE", root / "settings.json"), \
                    patch(
                        "bookmark_organizer_pro.services.job_ledger.JobLedger.health",
                        return_value={},
                    ):
                private_preview = local_state.build_support_bundle_preview()
                host_preview = local_state.build_support_bundle_preview(
                    retain_url_hosts=True
                )
                exported = local_state.export_redacted_support_bundle(
                    destination,
                    preview=host_preview,
                )

            private_text = private_preview.render()
            host_text = host_preview.render()
            for text in (private_text, host_text):
                for forbidden in (
                    private_title,
                    "alice@example.test",
                    "/private/report",
                    "token=secret",
                    "#fragment",
                    "encoded-secret-fragment",
                    r"C:\Users\Alice",
                    encoded,
                ):
                    self.assertNotIn(forbidden, text)
                self.assertIn("[REDACTED:", text)
                self.assertNotIn("File \"", text)

            self.assertNotIn("docs.example.test", private_text)
            self.assertIn("url_hosts=docs.example.test", host_text)
            self.assertEqual(
                tuple(name for name, _content in host_preview.files),
                (
                    "diagnostics.json",
                    "diagnostics.txt",
                    "recent_log_redacted.txt",
                    "crash_reports_redacted.txt",
                    "README.txt",
                ),
            )

            with zipfile.ZipFile(exported) as archive:
                archived = {
                    name: archive.read(name).decode("utf-8")
                    for name in archive.namelist()
                }
            self.assertEqual(archived, host_preview.as_dict())

    def test_diagnostics_schema_contains_only_allowlisted_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(local_state, "LOG_FILE", root / "missing.log"), \
                    patch.object(local_state, "MASTER_BOOKMARKS_FILE", root / "bookmarks.json"), \
                    patch.object(local_state, "SETTINGS_FILE", root / "settings.json"):
                snapshot = local_state.build_diagnostics_snapshot()

        self.assertEqual(
            set(snapshot),
            {
                "schema",
                "schema_version",
                "generated_at",
                "application",
                "dependencies",
                "data_files",
                "recent_errors",
                "job_health",
                "processing_health",
                "credential_health",
                "privacy",
            },
        )
        self.assertEqual(
            set(snapshot["application"]),
            {"name", "version", "python", "platform", "architecture"},
        )
        self.assertEqual(
            set(snapshot["data_files"]),
            {"bookmarks", "settings", "log"},
        )
        for metadata in snapshot["data_files"].values():
            self.assertEqual(
                set(metadata),
                {"exists", "size_bytes", "modified"},
            )
        self.assertEqual(
            set(snapshot["privacy"]),
            {
                "bookmark_contents_included",
                "free_form_log_messages_included",
                "secrets_redacted",
                "url_hosts_included",
                "recent_log_lines",
            },
        )


def _doctor_library(tmp):
    """A real library with one missing page copy, two stray files and a stale dead-link record."""
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager
    from bookmark_organizer_pro.models.bookmark import Bookmark

    root = Path(tmp)
    manager = BookmarkManager(
        CategoryManager(filepath=root / "categories.json"),
        TagManager(filepath=root / "tags.json"),
        filepath=root / "master_bookmarks.json",
    )
    for folder in ("snapshots", "extracted", "screenshots"):
        (root / folder).mkdir()
    kept = root / "extracted" / "2.txt"
    kept.write_text("kept", encoding="utf-8")
    (root / "extracted" / "2-en.txt").write_text("owned by bookmark 2", encoding="utf-8")
    (root / "snapshots" / "77.html").write_text("<p>stray</p>", encoding="utf-8")
    (root / "screenshots" / "stray.png").write_bytes(b"png")
    with manager.batch():
        manager.add_bookmark(Bookmark(
            id=1, url="https://gone-copy.example/", title="Gone copy",
            snapshot_path=str(root / "snapshots" / "1.html"),
        ))
        manager.add_bookmark(Bookmark(
            id=2, url="https://kept.example/", title="Kept", extracted_text_path=str(kept),
        ))
    (root / "dead_links.json").write_text(json.dumps([
        {"bookmark_id": 99, "url": "https://deleted.example/", "status": 404},
        {"bookmark_id": 2, "url": "https://kept.example/", "status": 404},
    ]), encoding="utf-8")
    return root, manager


class _InlineThread:
    def __init__(self, target, name=None, daemon=None):
        self._target = target

    def start(self):
        self._target()


class TestLibraryDoctor(unittest.TestCase):

    def test_cli_reports_fixes_through_a_safepoint_and_exits_on_problems(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        from bookmark_organizer_pro.cli import BookmarkCLI
        from bookmark_organizer_pro.services import library_doctor as doctor
        from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner

        with tempfile.TemporaryDirectory() as tmp:
            root, manager = _doctor_library(tmp)
            report = doctor.examine_library(manager)
            self.assertEqual([f.bookmark_id for f in report.by_kind(doctor.MISSING_FILE)], [1])
            self.assertEqual(
                sorted(Path(f.path).name for f in report.by_kind(doctor.ORPHAN_FILE)),
                ["77.html", "stray.png"],
            )
            self.assertEqual([f.bookmark_id for f in report.by_kind(doctor.STALE_DEAD_LINK)], [99])

            cli = BookmarkCLI.__new__(BookmarkCLI)
            cli.bookmark_manager = manager
            text, fixed_json = StringIO(), StringIO()
            with redirect_stdout(text), redirect_stderr(StringIO()):
                self.assertEqual(cli.run(["doctor"]), 1)
            self.assertIn("Run bop doctor --fix", text.getvalue())
            with redirect_stdout(fixed_json), redirect_stderr(StringIO()):
                self.assertEqual(cli.run(["doctor", "--fix", "--json"]), 0)

            payload = json.loads(fixed_json.getvalue())
            fixed = payload["fixed"]
            self.assertEqual(payload["problem_count"], 0)
            self.assertEqual(
                (fixed["cleared_paths"], fixed["moved_files"], fixed["dropped_dead_links"]), (1, 2, 1),
            )
            self.assertTrue(fixed["safepoint"])
            self.assertEqual(manager.get_bookmark(1).snapshot_path, "")
            holding = Path(fixed["holding_folder"])
            self.assertEqual(holding.parent, root / "backups" / "doctor")
            self.assertTrue((holding / "snapshots" / "77.html").is_file())
            self.assertTrue((holding / "screenshots" / "stray.png").is_file())
            copy = DeadLinkScanner(get_bookmarks=list, results_file=holding / "dead_links.json")
            self.assertEqual(sorted(record.bookmark_id for record in copy.stale_records()), [2, 99])
            self.assertTrue((root / "extracted" / "2-en.txt").is_file())
            self.assertTrue(manager.restore_backup(fixed["safepoint"]))
            self.assertTrue(manager.get_bookmark(1).snapshot_path.endswith("1.html"))

    def test_desktop_fix_clears_paths_as_one_undoable_step_after_a_safepoint(self):
        from bookmark_organizer_pro.app_mixins.tools import ToolsActionsMixin
        from bookmark_organizer_pro.services import library_doctor as doctor

        class DoctorHarness(ToolsActionsMixin):
            def __init__(self, manager):
                self.bookmark_manager = manager
                self.statuses, self.toasts, self.reports, self.undoable = [], [], [], []

            def _set_status(self, message):
                self.statuses.append(message)

            def _show_toast(self, message, style="info"):
                self.toasts.append((style, message))

            def _post_to_ui(self, callback):
                callback()
                return True

            def _run_undoable(self, command, message, refresh=None):
                command.execute()
                self.undoable.append(command)
                return True

            def _show_nonblocking_report(self, title, lines, status, toast=None, actions=None):
                self.reports.append((title, lines, status, actions or []))

        with tempfile.TemporaryDirectory() as tmp:
            root, manager = _doctor_library(tmp)
            app = DoctorHarness(manager)
            with patch("threading.Thread", _InlineThread):
                app._open_library_doctor()
                title, lines, status, actions = app.reports[-1]
                self.assertEqual((title, status), ("Library Doctor", "Library check found 4 problems"))
                self.assertIn("Saved files no bookmark owns (2). Fix: move it into backups/doctor, where it can be put back", lines)
                self.assertEqual([label for label, _callback, _style in actions], ["Fix these"])
                actions[0][1]()

            self.assertTrue(app._last_maintenance_safepoint)
            self.assertEqual(len(app.undoable), 1)
            self.assertEqual(manager.get_bookmark(1).snapshot_path, "")
            self.assertEqual(app.toasts[-1][0], "success")
            app.undoable[0].undo()
            self.assertTrue(manager.get_bookmark(1).snapshot_path.endswith("1.html"))
            self.assertEqual(doctor.examine_library(manager).problem_count, 1)


if __name__ == "__main__":
    unittest.main()
