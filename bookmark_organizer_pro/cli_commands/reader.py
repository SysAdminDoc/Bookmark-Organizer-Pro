"""Reader commands for the bop CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from bookmark_organizer_pro.cli_commands.base import CommandBase
from bookmark_organizer_pro.i18n import format_plural


class ReaderCommandsMixin(CommandBase):
    """Extraction repairs, transcripts, structured metadata, offline snapshots,
    the read-later queue, reminders and reader highlights."""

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
