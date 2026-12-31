"""Library maintenance commands for the bop CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from bookmark_organizer_pro.cli_commands.base import CommandBase
from bookmark_organizer_pro.i18n import format_message, format_plural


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


class MaintenanceCommandsMixin(CommandBase):
    """Organization rules, link checks and dead-link scans, tag lint, duplicates,
    address cleanup, the doctor, local jobs and recovery bundles."""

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

    def _cmd_recovery_bundle(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.recovery_bundle import (
            create_verified_bundle,
            restore_checkpoints,
            restore_recovery_bundle,
            validate_recovery_bundle,
        )

        if ns.action == "checkpoints":
            checkpoints = restore_checkpoints()
            if not checkpoints:
                print("No restore checkpoints yet. Each restore saves one first.")
                return 0
            print("Restore checkpoints, newest first:")
            for checkpoint in checkpoints:
                print(f"  {checkpoint}")
            print("Put one back with: bop recovery-bundle restore <checkpoint> --apply")
            return 0
        if not ns.path:
            return self._usage_error(f"recovery-bundle {ns.action} needs a bundle path")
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
        into = Path(ns.into).expanduser() if getattr(ns, "into", None) else None
        result = restore_recovery_bundle(path, data_dir=into, dry_run=not ns.apply)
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
        if report.bookmark_count is not None and report.current_bookmark_count is not None:
            print(
                f"Bookmarks: {report.bookmark_count} in the bundle, "
                f"{report.current_bookmark_count} in the library now"
            )
        for action in report.actions:
            suffix = f": {action.detail}" if action.detail else ""
            print(f"Plan: {action.kind} {action.path}{suffix}")
        for warning in report.warnings:
            print(f"Warning: {warning}")
        for error in report.errors:
            CommandBase._error(f"Error: {error}")
        for index_name, required in sorted(report.rebuild.items()):
            if required is True:
                print(f"Rebuild after restore: {index_name}")
