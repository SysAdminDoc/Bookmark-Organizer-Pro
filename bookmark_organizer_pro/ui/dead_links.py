"""Workspace for deciding what to do about links that failed a check."""

from __future__ import annotations

import threading
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from tkinter import ttk
from typing import Callable, Iterable, Mapping, Optional
from urllib.parse import urlsplit

from bookmark_organizer_pro.commands import (
    ChangeUrlsCommand,
    Command,
    CommandStack,
    DeleteBookmarksCommand,
)
from bookmark_organizer_pro.i18n import (
    N_,
    _,
    format_datetime,
    format_message,
    format_plural,
)
from bookmark_organizer_pro.link_checker import (
    CHANGE_DRIFTED,
    CHANGE_ERROR_PAGE,
    CHANGE_SITE_ROOT,
)
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import AtomicDocumentError
from bookmark_organizer_pro.services.dead_link_scanner import (
    DISMISS_DAYS,
    STATE_ATTENTION,
    STATE_DISMISSED,
    STATE_GOOD,
    STATE_RESOLVED,
    STATE_SIGN_IN,
    STATE_WAITING,
    VERDICT_BROKEN,
    VERDICT_CHANGED,
    VERDICT_OK,
    VERDICT_RATE_LIMITED,
    VERDICT_REDIRECTED,
    VERDICT_SIGN_IN,
    DeadLinkRecord,
    DeadLinkScanner,
    excluded_domain_for,
)
from bookmark_organizer_pro.services.ingest import (
    ARCHIVE_NOT_FOUND,
    ARCHIVE_UNAVAILABLE,
    ContentIngestor,
    IngestResult,
)
from bookmark_organizer_pro.services.snapshot import open_snapshot_file
from bookmark_organizer_pro.utils.validators import validate_url

from .cleanup_review import CleanupApplyResult, CleanupReviewGroup
from .foundation import FONTS, truncate_middle
from .widget_controls import ModernButton
from .widgets import _open_external_url, get_theme
from .workspace_widgets import (
    flow_buttons,
    prepare_workspace,
    workspace_header,
    workspace_table,
    wrap_to_width,
)
from .tk_interactions import accessible

VIEW_ALL = "all"
VIEWS = (
    (STATE_ATTENTION, N_("Needs attention")),
    (STATE_WAITING, N_("Waiting to retry")),
    (STATE_SIGN_IN, N_("Needs sign-in")),
    (STATE_DISMISSED, N_("Dismissed")),
    (STATE_GOOD, N_("Marked good")),
    (STATE_RESOLVED, N_("Working again")),
    (VIEW_ALL, N_("Everything on file")),
)
SHOWN_CHECKS = 5
MARGIN = 22
CHANGE_DETAILS = {
    CHANGE_SITE_ROOT: N_("The address now sends you to the site's front page."),
    CHANGE_ERROR_PAGE: N_("The page answers, but it reads like an error page."),
    CHANGE_DRIFTED: N_("The page no longer matches the title and text you saved."),
}


@dataclass(frozen=True)
class DeadLinkRow:
    """Display data for one failed link."""

    bookmark_id: int
    title: str
    url: str
    result: str
    checked: str
    checks: int
    state: str


def _when(value: str) -> str:
    try:
        return format_datetime(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return _("Unknown")


def result_label(verdict: str, status: int) -> str:
    """What one check found, in words."""
    if verdict == VERDICT_OK:
        return _("Working")
    if verdict == VERDICT_REDIRECTED:
        return _("Moved")
    if verdict == VERDICT_RATE_LIMITED:
        return _("Asked us to slow down")
    if verdict == VERDICT_SIGN_IN:
        return _("Needs sign-in")
    if verdict == VERDICT_CHANGED:
        return _("Changed")
    if verdict == VERDICT_BROKEN:
        if status == 495:
            return _("Certificate problem")
        return format_message("Broken ({status})", status=status)
    if not status:
        return _("No answer")
    return format_message("Server trouble ({status})", status=status)


def build_dead_link_rows(records: Iterable[DeadLinkRecord], bookmarks: Mapping[int, Bookmark],
                         view: str = STATE_ATTENTION,
                         now: Optional[datetime] = None) -> list[DeadLinkRow]:
    """Rows for one view, most recently checked first."""
    moment = now or datetime.now()
    rows = []
    for record in sorted(records, key=lambda item: item.detected_at, reverse=True):
        state = record.state(moment)
        bookmark = bookmarks.get(record.bookmark_id)
        if bookmark is None or view not in {VIEW_ALL, state}:
            continue
        rows.append(DeadLinkRow(
            bookmark_id=record.bookmark_id,
            title=bookmark.title or record.url,
            url=record.url,
            result=result_label(record.last_verdict, record.status),
            checked=_when(record.detected_at),
            checks=len(record.history),
            state=state,
        ))
    return rows


def domain_root(url: str) -> str:
    """The front page of the site an address belongs to, without any sign-in part."""
    try:
        parts = urlsplit(str(url))
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() not in {"http", "https"} or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme.lower()}://{host}{f':{port}' if port else ''}/"


class DeadLinksDialog(tk.Toplevel):
    """Retry, accept, repoint or remove links that failed a check."""

    def __init__(
        self,
        parent,
        bookmark_manager,
        *,
        command_stack: CommandStack,
        review: Callable,
        create_safepoint: Callable[[str], object],
        post_to_ui: Callable[[Callable[[], None]], object],
        on_change: Callable[[], None],
        scanner: DeadLinkScanner | None = None,
        open_url: Callable[[str], bool] = _open_external_url,
        read_archive: Callable[[Bookmark], IngestResult] | None = None,
    ) -> None:
        super().__init__(parent)
        self.bookmark_manager = bookmark_manager
        self.scanner = scanner or DeadLinkScanner(
            get_bookmarks=bookmark_manager.get_all_bookmarks,
        )
        self._read_archive = read_archive or (
            lambda bookmark: ContentIngestor().ingest_archived_copy(bookmark)
        )
        self._command_stack = command_stack
        self._review = review
        self._create_safepoint = create_safepoint
        self._post_to_ui = post_to_ui
        self._on_change = on_change
        self._open_url = open_url
        self._records: dict[int, DeadLinkRecord] = {}
        self._commands: list[Command] = []
        self._busy = False
        self._cancel = threading.Event()

        self._width = prepare_workspace(
            self, parent, _("Dead links"), 1040, 700, min_width=720, min_height=520,
        ).width
        self._build()
        self._refresh()
        self.tree.focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        theme = get_theme()
        workspace_header(
            self, _("Dead links"),
            _("Links that failed a check stay here until you decide about them. "
              "Failures that look temporary come back once they are due for another try."),
        )
        filters = tk.Frame(self, bg=theme.bg_primary)
        filters.pack(fill=tk.X, padx=MARGIN, pady=(0, 10))
        tk.Label(
            filters, text=_("Show"), bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 8))
        self._view_labels = {_(label): view for view, label in VIEWS}
        self.view_var = tk.StringVar(self, value=_(VIEWS[0][1]))
        self.view_combo = accessible(ttk.Combobox(
            filters, textvariable=self.view_var, state="readonly",
            values=list(self._view_labels), width=24,
        ), _("Show"))
        self.view_combo.pack(side=tk.LEFT)
        self.view_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh())

        # Tab follows the order these are made in. The footer is packed first so
        # a short window shrinks the table and never the actions under it.
        body = tk.Frame(self, bg=theme.bg_primary)
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=MARGIN, pady=(0, 14))
        self._build_details(footer)
        self.status = tk.Label(
            footer, text="", bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.status.pack(fill=tk.X, pady=(8, 8))
        wrap_to_width(self.status)
        self._build_actions(footer)

        body.pack(fill=tk.BOTH, expand=True, padx=MARGIN, pady=(0, 10))
        self.tree = workspace_table(body, "DeadLinks", (
            ("title", _("Title"), 230, True),
            ("url", _("Address"), 320, True),
            ("result", _("Last result"), 170, False),
            ("checked", _("Checked"), 160, False),
            ("checks", _("Checks"), 70, False),
        ), name=_("Dead links"))
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selection_changed())

    def _build_details(self, parent) -> None:
        theme = get_theme()
        self.details = tk.Label(
            parent, text="", bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        self.details.pack(fill=tk.X, pady=(0, 8))
        wrap_to_width(self.details)
        editor = tk.Frame(parent, bg=theme.bg_primary)
        editor.pack(fill=tk.X)
        tk.Label(
            editor, text=_("Edit URL"), bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 8))
        self.url_var = tk.StringVar(self)
        self.url_entry = accessible(ttk.Entry(editor, textvariable=self.url_var), _("Edit URL"))
        self.url_entry.bind("<Return>", lambda _event: self._save_url())
        self.save_url_button = ModernButton(
            editor, text=_("Save URL"), command=self._save_url, padx=10, pady=6,
        )
        self.save_url_button.pack(side=tk.RIGHT, padx=(8, 0))
        self.url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _build_actions(self, parent) -> None:
        actions = tk.Frame(parent, bg=get_theme().bg_primary)
        actions.pack(fill=tk.X)

        def button(text, command, *, style="default", tooltip=None):
            return ModernButton(
                actions, text=text, command=command, style=style, tooltip=tooltip,
                padx=10, pady=6,
            )

        self.retry_button = button(_("Retry"), self._retry_selected, style="primary")
        self.good_button = button(
            _("Mark good"), self._mark_good,
            tooltip=_("Stop reporting this address, whatever the site answers"),
        )
        self.dismiss_button = button(
            format_message("Dismiss for {days} days", days=DISMISS_DAYS), self._dismiss,
        )
        self.put_back_button = button(_("Put back in list"), self._put_back)
        self.root_button = button(_("Open domain root"), self._open_domain_root)
        self.archive_button = button(
            _("Open archived copy"), self._open_archived_copy,
            tooltip=_("Opens your saved copy, or asks the Wayback Machine for one"),
        )
        self.archive_text_button = button(
            _("Read archived text"), self._read_archived_text,
            tooltip=_("Saves the readable text of the Wayback Machine's copy for Reader View"),
        )
        self.replace_button = button(
            _("Use new addresses"), self._use_new_addresses,
            tooltip=_("Point the selected bookmarks at the address each one moved to"),
        )
        self.trash_button = button(_("Move to Trash"), self._move_to_trash, style="danger")
        self.undo_button = button(_("Undo"), self._undo)
        self.close_button = button(_("Close"), self.destroy)
        flow_buttons(actions, (
            self.retry_button, self.good_button, self.dismiss_button, self.put_back_button,
            self.root_button, self.archive_button, self.archive_text_button,
            self.replace_button, self.trash_button,
            self.undo_button, self.close_button,
        ), self._width - 2 * MARGIN)

    def destroy(self) -> None:
        self._cancel.set()
        super().destroy()

    # ---- rows and selection ------------------------------------------------
    def _view(self) -> str:
        return self._view_labels.get(self.view_var.get(), STATE_ATTENTION)

    def _refresh(self, message: str = "") -> None:
        """Reload the saved results, keeping the selection where it can."""
        previous = [str(bookmark_id) for bookmark_id in self._selected_ids()]
        order = list(self.tree.get_children(""))
        records = self.scanner.list_dead_links(include_hidden=True)
        if self._view() != VIEW_ALL:
            # Sites the user told link checks to skip are only on file now.
            excluded = self.scanner.excluded_domains()
            records = [record for record in records if not excluded_domain_for(record.url, excluded)]
        self._records = {record.bookmark_id: record for record in records}
        bookmarks = {
            bookmark.id: bookmark for bookmark in self.bookmark_manager.get_all_bookmarks()
            if bookmark.id in self._records
        }
        rows = build_dead_link_rows(records, bookmarks, self._view())
        for item in order:
            self.tree.delete(item)
        for row in rows:
            self.tree.insert("", tk.END, iid=str(row.bookmark_id), values=(
                truncate_middle(row.title, 60), truncate_middle(row.url, 90),
                row.result, row.checked, row.checks,
            ))
        available = {str(row.bookmark_id) for row in rows}
        selected = [item for item in previous if item in available]
        if not selected and rows:
            # Land on whatever took the place of the row that just left, so
            # working down the list does not start over at the top each time.
            position = order.index(previous[0]) if previous and previous[0] in order else 0
            selected = [str(rows[min(position, len(rows) - 1)].bookmark_id)]
        if selected:
            self.tree.selection_set(selected)
            self.tree.focus(selected[0])
            self.tree.see(selected[0])
        self._selection_changed()
        self.status.configure(text=message or self._summary(len(rows)))

    def _summary(self, shown: int) -> str:
        status = self.scanner.storage_status
        if status.recovery_required:
            return format_message(
                "Saved link results could not be read. A copy of the file was kept in "
                "the recovery folder. Run Check All Links to start again. {error}",
                error=status.error,
            )
        if not self._records:
            return _("No dead links on file. Run Check All Links from the Tools menu first.")
        if shown:
            return format_plural("{count} link listed.", "{count} links listed.", shown, count=shown)
        waiting = sum(record.state() == STATE_WAITING for record in self._records.values())
        if self._view() == STATE_ATTENTION and waiting:
            return format_plural(
                "Nothing needs a decision. {count} link is waiting to be tried again.",
                "Nothing needs a decision. {count} links are waiting to be tried again.",
                waiting, count=waiting,
            )
        return _("Nothing to show in this view.")

    def _selected_ids(self) -> list[int]:
        return [int(item) for item in self.tree.selection()]

    def _selected_records(self) -> list[DeadLinkRecord]:
        return [
            self._records[bookmark_id] for bookmark_id in self._selected_ids()
            if bookmark_id in self._records
        ]

    def _selection_changed(self) -> None:
        records = self._selected_records()
        only = records[0] if len(records) == 1 else None
        self.url_var.set((only.replacement_url or only.url) if only else "")
        self.details.configure(text=self._details(only) if only else "")
        self._sync_actions()

    def _details(self, record: DeadLinkRecord) -> str:
        checks = "; ".join(
            format_message(
                "{when}: {result}", when=_when(str(entry.get("checked_at") or "")),
                result=result_label(str(entry.get("verdict") or ""), int(entry.get("status") or 0)),
            )
            for entry in reversed(record.history[-SHOWN_CHECKS:])
        )
        lines = [record.url, format_message("Recent checks: {checks}", checks=checks)]
        if record.last_verdict == VERDICT_CHANGED and record.change_reason in CHANGE_DETAILS:
            lines.append(_(CHANGE_DETAILS[record.change_reason]))
        if record.redirect_hops:
            lines.append(format_message("Redirects: {hops}", hops=" → ".join(
                f"{hop['status']} {hop['url']}" for hop in record.redirect_hops
            )))
        if record.replacement_url and record.replacement_url != record.url:
            lines.append(format_message("New address: {url}", url=record.replacement_url))
        state = record.state()
        if state == STATE_WAITING:
            lines.append(format_message("Due for another try: {when}", when=_when(record.next_retry_at)))
        elif state == STATE_DISMISSED:
            lines.append(format_message("Dismissed until {when}", when=_when(record.dismissed_until)))
        elif state == STATE_GOOD:
            lines.append(_("You marked this link good."))
        return "\n".join(lines)

    def _sync_actions(self) -> None:
        records = self._selected_records()
        states = {record.state() for record in records}
        ready = bool(records) and not self._busy
        one = len(records) == 1 and not self._busy

        def enable(button, condition) -> None:
            button.set_state("normal" if condition else "disabled")

        enable(self.retry_button, ready)
        enable(self.good_button, ready and states - {STATE_GOOD, STATE_RESOLVED})
        enable(self.dismiss_button, ready and states - {STATE_GOOD, STATE_RESOLVED, STATE_DISMISSED})
        enable(self.put_back_button, ready and states & {STATE_GOOD, STATE_DISMISSED, STATE_WAITING})
        enable(self.root_button, one and domain_root(records[0].url))
        enable(self.archive_button, one)
        enable(self.archive_text_button, one)
        enable(self.save_url_button, one)
        enable(self.replace_button, ready and self._new_addresses(records))
        enable(self.trash_button, ready)
        enable(self.undo_button, bool(self._commands) and not self._busy)

    # ---- decisions kept with the record ------------------------------------
    def _decide(self, change: Callable[[list[int]], int], message: Callable[[int], str]) -> None:
        if self._busy or not self._selected_ids():
            return
        try:
            count = change(self._selected_ids())
            self.bookmark_manager.save_bookmarks()
        except Exception as exc:
            log.warning("Could not save a dead-link decision", exc_info=True)
            self._refresh(format_message("That could not be saved. {error}", error=exc))
            return
        self._on_change()
        self._refresh(message(count))

    def _mark_good(self) -> None:
        self._decide(self.scanner.mark_good, lambda count: format_plural(
            "Marked {count} link good. Find it again under Marked good.",
            "Marked {count} links good. Find them again under Marked good.",
            count, count=count,
        ))

    def _dismiss(self) -> None:
        self._decide(self.scanner.dismiss, lambda count: format_plural(
            "Dismissed {count} link for {days} days.",
            "Dismissed {count} links for {days} days.",
            count, count=count, days=DISMISS_DAYS,
        ))

    def _put_back(self) -> None:
        self._decide(self.scanner.put_back, lambda count: format_plural(
            "Put {count} link back in the list.",
            "Put {count} links back in the list.",
            count, count=count,
        ))

    # ---- retry -------------------------------------------------------------
    def _retry_selected(self) -> None:
        ids = self._selected_ids()
        if self._busy or not ids:
            return
        self._busy = True
        self._sync_actions()
        self.status.configure(text=format_plural(
            "Checking {count} link…", "Checking {count} links…", len(ids), count=len(ids),
        ))

        def worker() -> None:
            error = ""
            try:
                self.scanner.scan_now(bookmark_ids=ids, should_cancel=self._cancel.is_set)
            except Exception as exc:
                log.warning("Dead-link retry failed", exc_info=True)
                error = str(exc) or type(exc).__name__
            self._post_to_ui(lambda: self._finish_retry(ids, error))

        threading.Thread(target=worker, name="dead-link-retry", daemon=True).start()

    def _finish_retry(self, ids: list[int], error: str) -> None:
        # The verdicts are already on the bookmarks, so they are saved even
        # when the window was closed while the check was running.
        try:
            self.bookmark_manager.save_bookmarks()
        except Exception as exc:
            log.warning("Could not save dead-link retry results", exc_info=True)
            error = error or str(exc) or type(exc).__name__
        self._on_change()
        self._busy = False
        if not self._alive():
            return
        if error:
            self._refresh(format_message("The check could not finish. {error}", error=error))
            return
        if self.scanner.progress.offline:
            self._refresh(_("No site answered, so this PC looks offline. Nothing was changed."))
            return
        self._refresh()
        working = sum(
            record.last_verdict == VERDICT_OK
            for record in (self._records.get(bookmark_id) for bookmark_id in ids) if record
        )
        self.status.configure(text=format_message(
            "Checked {checked}. {working} working, {failing} still failing.",
            checked=len(ids), working=working, failing=len(ids) - working,
        ))

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    # ---- opening things ----------------------------------------------------
    def _open_domain_root(self) -> None:
        records = self._selected_records()
        root = domain_root(records[0].url) if len(records) == 1 else ""
        if root and self._open_url(root):
            self.status.configure(text=format_message("Opened {url}", url=root))
        else:
            self.status.configure(text=_("That site could not be opened."))

    def _open_archived_copy(self) -> None:
        ids = self._selected_ids()
        bookmark = self.bookmark_manager.get_bookmark(ids[0]) if len(ids) == 1 else None
        if self._busy or bookmark is None:
            return
        if bookmark.snapshot_path:
            digest = bookmark.snapshot_sha256
            opened, detail = open_snapshot_file(bookmark)
            if bookmark.snapshot_sha256 != digest:
                # Opening verified or sanitized an older copy; keep its new digest.
                self.bookmark_manager.update_bookmark(bookmark)
            self.status.configure(text=_("Opened your saved copy.") if opened else detail)
            return
        self._busy = True
        self._sync_actions()
        self.status.configure(text=_("Asking the Wayback Machine for a copy…"))

        def worker() -> None:
            address = ""
            try:
                address = self.bookmark_manager.check_wayback(bookmark.id) or ""
            except Exception:
                log.warning("Wayback lookup failed", exc_info=True)
            self._post_to_ui(lambda: self._finish_archive_lookup(address))

        threading.Thread(target=worker, name="dead-link-archive", daemon=True).start()

    def _finish_archive_lookup(self, address: str) -> None:
        self._busy = False
        if not self._alive():
            return
        self._sync_actions()
        if not address:
            self.status.configure(text=_("No archived copy was found for this address."))
        elif self._open_url(address):
            self.status.configure(text=_("Opened the Wayback Machine copy."))
        else:
            self.status.configure(text=_("The archived copy could not be opened."))

    def _read_archived_text(self) -> None:
        """Pull the readable text out of the Wayback Machine's copy, on request only."""
        ids = self._selected_ids()
        bookmark = self.bookmark_manager.get_bookmark(ids[0]) if len(ids) == 1 else None
        if self._busy or bookmark is None:
            return
        self._busy = True
        self._sync_actions()
        self.status.configure(text=_("Reading the Wayback Machine's copy…"))

        def worker() -> None:
            result, error = None, ""
            try:
                result = self._read_archive(bookmark)
            except Exception as exc:
                log.warning("Reading the archived copy failed", exc_info=True)
                error = str(exc) or type(exc).__name__
            self._post_to_ui(lambda: self._finish_archived_text(bookmark.id, result, error))

        threading.Thread(target=worker, name="dead-link-archive-text", daemon=True).start()

    def _finish_archived_text(self, bookmark_id: int, result: IngestResult | None,
                              error: str) -> None:
        # The text is already on disk, so it is recorded even if the window closed.
        current = self.bookmark_manager.get_bookmark(bookmark_id)
        if not error and result is not None and current is not None:
            try:
                if result.apply_to(current):
                    self.bookmark_manager.update_bookmark(current)
            except (OSError, ValueError, AtomicDocumentError) as exc:
                log.warning("Could not save the archived text", exc_info=True)
                error = str(exc) or type(exc).__name__
        self._busy = False
        if not self._alive():
            return
        self._sync_actions()
        if error:
            message = format_message("The archived copy could not be read. {error}", error=error)
        elif result is None or result.error == ARCHIVE_NOT_FOUND:
            message = _("No archived copy was found for this address.")
        elif result.error == ARCHIVE_UNAVAILABLE:
            message = _("The Wayback Machine's copy could not be loaded. Try again later.")
        elif not result.source:
            message = _("The Wayback Machine's copy had no readable text, so nothing was saved.")
        else:
            self._on_change()
            message = _(
                "Saved the text of the Wayback Machine's copy. Reader View shows it, "
                "labeled as an archived copy."
            )
        self.status.configure(text=message)

    # ---- changes to the library --------------------------------------------
    def _run(self, command: Command) -> str:
        """Execute an undoable command, returning why it failed or an empty string."""
        try:
            self._command_stack.execute(command)
        except Exception as exc:
            log.warning("Dead-link change failed", exc_info=True)
            return str(exc) or type(exc).__name__
        self._commands.append(command)
        self._on_change()
        return ""

    def _new_addresses(self, records: Iterable[DeadLinkRecord]) -> dict[int, str]:
        """The usable replacement for each record that has one."""
        found: dict[int, str] = {}
        for record in records:
            url = record.replacement_url
            if url and url != record.url and not self._url_problem(record.bookmark_id, url):
                found[record.bookmark_id] = url
        return found

    def _url_problem(self, bookmark_id: int, url: str) -> str:
        valid, error = validate_url(url)
        if not valid:
            return _(error)
        existing = self.bookmark_manager.find_by_url(url)
        if existing is not None and existing.id != bookmark_id:
            return format_message(
                "Another bookmark already uses that address: {title}",
                title=truncate_middle(existing.title or existing.url, 60),
            )
        return ""

    def _save_url(self) -> None:
        records = self._selected_records()
        if self._busy or len(records) != 1:
            return
        record, url = records[0], self.url_var.get().strip()
        if url == record.url:
            self.status.configure(text=_("Type a different address first."))
            return
        problem = self._url_problem(record.bookmark_id, url)
        if problem:
            self.status.configure(text=problem)
            return
        self._change_addresses({record.bookmark_id: url})

    def _use_new_addresses(self) -> None:
        records = self._selected_records()
        urls = self._new_addresses(records)
        if self._busy or not urls:
            return
        if len(urls) == 1:
            self._change_addresses(urls)
            return
        groups = [
            CleanupReviewGroup(
                key=str(record.bookmark_id),
                title=self._title(record),
                subtitle=_("The bookmark keeps its title, tags and saved copy."),
                items=(
                    format_message("Now: {url}", url=record.url),
                    format_message("New: {url}", url=urls[record.bookmark_id]),
                ),
                action_label=_("Change the address"),
            )
            for record in records if record.bookmark_id in urls
        ]
        self._review_batch(
            _("New addresses"),
            _("Pick the bookmarks to point at their new address."),
            groups,
            lambda ids: self._change_addresses({bookmark_id: urls[bookmark_id] for bookmark_id in ids}),
        )

    def _change_addresses(self, urls: dict[int, str]) -> str:
        for bookmark_id, url in urls.items():
            try:
                self.scanner.set_replacement(bookmark_id, url)
            except (OSError, ValueError, AtomicDocumentError):
                # Only a note of the new address. The change itself is below.
                log.warning("Could not note a replacement address", exc_info=True)
        error = self._run(ChangeUrlsCommand(self.bookmark_manager, urls))
        message = format_message("The address was not changed. {error}", error=error) if error else format_plural(
            "Changed the address of {count} bookmark. The next check will try the new one.",
            "Changed the address of {count} bookmarks. The next check will try the new ones.",
            len(urls), count=len(urls),
        )
        self._refresh(message)
        return message

    def _move_to_trash(self) -> None:
        records = self._selected_records()
        if self._busy or not records:
            return
        if len(records) == 1:
            self._trash([records[0].bookmark_id])
            return
        groups = [
            CleanupReviewGroup(
                key=str(record.bookmark_id),
                title=self._title(record),
                subtitle=result_label(record.last_verdict, record.status),
                items=(record.url,),
                action_label=_("Move to Trash"),
            )
            for record in records
        ]
        self._review_batch(
            _("Move dead links to Trash"),
            _("Pick the bookmarks to move. You can restore them from Trash until it is purged."),
            groups, self._trash,
        )

    def _trash(self, ids: list[int]) -> str:
        error = self._run(DeleteBookmarksCommand(self.bookmark_manager, ids))
        message = format_message("Nothing was moved. {error}", error=error) if error else format_plural(
            "Moved {count} bookmark to Trash.", "Moved {count} bookmarks to Trash.",
            len(ids), count=len(ids),
        )
        self._refresh(message)
        return message

    def _title(self, record: DeadLinkRecord) -> str:
        bookmark = self.bookmark_manager.get_bookmark(record.bookmark_id)
        return truncate_middle((bookmark.title if bookmark else "") or record.url, 80)

    def _review_batch(self, title: str, intro: str, groups, apply: Callable[[list[int]], str]) -> None:
        """Preview several changes at once in the shared cleanup review."""
        def on_apply(keys):
            if not self._create_safepoint("dead-links"):
                return CleanupApplyResult(
                    _("No changes made because a recovery safepoint could not be created."),
                    retryable=True,
                )
            return apply([int(key) for key in keys])

        dialog = self._review(title, intro, groups, on_apply)
        if dialog is not None:
            # Restoring the safepoint from there changes the library under this
            # window, so the list is read again once the review closes.
            dialog.bind(
                "<Destroy>",
                lambda event: self._refresh() if event.widget is dialog and self._alive() else None,
                add="+",
            )

    def _undo(self) -> None:
        if self._busy or not self._commands:
            return
        command = self._commands[-1]
        if self._command_stack.last_command is not command:
            self._commands.clear()
            self._refresh(_("Something else changed since. Use Undo in the Edit menu instead."))
            return
        try:
            self._command_stack.undo()
        except Exception as exc:
            log.warning("Dead-link undo failed", exc_info=True)
            self._refresh(format_message("Undo failed. {error}", error=exc))
            return
        self._commands.pop()
        self._on_change()
        self._refresh(_("Undone."))


__all__ = [
    "DeadLinkRow", "DeadLinksDialog", "build_dead_link_rows", "domain_root", "result_label",
]
