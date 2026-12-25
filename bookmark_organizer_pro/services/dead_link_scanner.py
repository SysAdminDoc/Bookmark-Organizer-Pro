"""Scheduled dead-link scanner.

Periodically scans bookmarks for HTTP errors / dropped DNS / redirects, and
records findings to a JSON queue (`dead_links.json`). Runs in a daemon
thread; designed for desktop use without polluting the UI thread.

Only LinkAce among self-hosted competitors ships scheduled link monitoring;
this module brings BOP up to parity.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Collection, Dict, Iterable, List, Optional

from bookmark_organizer_pro.constants import DEAD_LINKS_FILE
from bookmark_organizer_pro.link_checker import LinkChecker
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.atomic_document_store import (
    AtomicDocumentError,
    AtomicDocumentStatus,
    AtomicDocumentStore,
    require_list_document,
)

VERDICT_BROKEN = "broken"
VERDICT_UNREACHABLE = "unreachable"
VERDICT_RATE_LIMITED = "rate_limited"
VERDICT_REDIRECTED = "redirected"
VERDICT_OK = "ok"
VERDICTS = frozenset({
    VERDICT_BROKEN, VERDICT_UNREACHABLE, VERDICT_RATE_LIMITED,
    VERDICT_REDIRECTED, VERDICT_OK,
})

STATE_ATTENTION = "attention"
STATE_WAITING = "waiting"
STATE_DISMISSED = "dismissed"
STATE_GOOD = "good"
STATE_RESOLVED = "resolved"

# Answers that say "try again later" rather than "this page is gone", along
# with every 5xx. 0 is no answer at all, which covers a dropped connection and
# a failed DNS lookup.
TRANSIENT_STATUSES = frozenset({0, 408, 425})
# How long each failure in a row stays out of the list. One that has used up
# every delay is treated as broken and listed from then on.
TRANSIENT_RETRY_HOURS = (1, 6, 24)

MAX_HISTORY = 20
DISMISS_DAYS = 30

# Set on the bookmark itself so every path that applies a verdict honours it,
# not just the scanner. Holds the address it was given for, so a bookmark whose
# address changes is judged again.
LINK_GOOD_KEY = "link_marked_good"


@dataclass
class DeadLinkRecord:
    """What is known about one bookmark whose link check has failed before."""

    bookmark_id: int
    url: str
    status: int
    error: str
    redirect_to: str = ""
    detected_at: str = ""
    last_verdict: str = ""
    history: List[dict] = field(default_factory=list)
    manual_good: bool = False
    dismissed_until: str = ""
    next_retry_at: str = ""
    replacement_url: str = ""

    def __post_init__(self) -> None:
        if self.last_verdict not in VERDICTS:
            self.last_verdict = _verdict_for(self.status, self.error)

    def state(self, now: Optional[datetime] = None) -> str:
        """Where this record belongs in the review list right now."""
        moment = now or datetime.now()
        if self.last_verdict == VERDICT_OK:
            return STATE_RESOLVED
        if self.manual_good:
            return STATE_GOOD
        if self.dismissed_until and _isoparse(self.dismissed_until) > moment:
            return STATE_DISMISSED
        if self.next_retry_at and _isoparse(self.next_retry_at) > moment:
            return STATE_WAITING
        return STATE_ATTENTION

    def to_dict(self) -> dict:
        return asdict(self)

    def describe(self, now: Optional[datetime] = None) -> dict:
        """The stored fields plus the state derived from them."""
        return {**self.to_dict(), "state": self.state(now)}

    @classmethod
    def from_dict(cls, data: dict) -> "DeadLinkRecord":
        """Read a stored record, filling in what older versions did not keep."""
        if not isinstance(data, dict):
            raise ValueError("dead-link record must be an object")
        url = data.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError("dead-link record has no address")
        record = cls(
            bookmark_id=int(data["bookmark_id"]),
            url=url,
            status=int(data.get("status") or 0),
            error=str(data.get("error") or ""),
            redirect_to=str(data.get("redirect_to") or ""),
            detected_at=str(data.get("detected_at") or data.get("checked_at") or ""),
            last_verdict=str(data.get("last_verdict") or ""),
            manual_good=data.get("manual_good") is True,
            dismissed_until=str(data.get("dismissed_until") or ""),
            next_retry_at=str(data.get("next_retry_at") or ""),
            replacement_url=str(data.get("replacement_url") or ""),
        )
        history = data.get("history")
        if isinstance(history, list):
            record.history = [
                dict(entry) for entry in history if isinstance(entry, dict)
            ][-MAX_HISTORY:]
        else:
            record.history = [record._history_entry()]
            if record.last_verdict == VERDICT_REDIRECTED:
                record.replacement_url = record.redirect_to
        return record

    def _history_entry(self) -> dict:
        return {
            "checked_at": self.detected_at,
            "status": self.status,
            "verdict": self.last_verdict,
        }

    def after_check(self, observed: "DeadLinkRecord") -> "DeadLinkRecord":
        """This record brought up to date with a newer check of the same bookmark.

        A changed address starts over: a decision made about the old one says
        nothing about the new one.
        """
        if observed.url != self.url:
            return observed._with_retry()
        return replace(
            observed,
            history=[*self.history, *observed.history][-MAX_HISTORY:],
            manual_good=self.manual_good,
            dismissed_until="" if observed.last_verdict == VERDICT_OK else self.dismissed_until,
            replacement_url=observed.replacement_url or self.replacement_url,
        )._with_retry()

    def _with_retry(self) -> "DeadLinkRecord":
        """Set the time a temporary failure may be listed again."""
        self.next_retry_at = ""
        if self.last_verdict not in {VERDICT_UNREACHABLE, VERDICT_RATE_LIMITED}:
            return self
        failures = 0
        for entry in reversed(self.history):
            if entry.get("verdict") != self.last_verdict:
                break
            failures += 1
        failures = max(1, failures)
        if failures > len(TRANSIENT_RETRY_HOURS) and self.last_verdict == VERDICT_UNREACHABLE:
            return self
        hours = TRANSIENT_RETRY_HOURS[min(failures, len(TRANSIENT_RETRY_HOURS)) - 1]
        checked_at = _isoparse(self.detected_at)
        if checked_at != datetime.min:
            self.next_retry_at = (checked_at + timedelta(hours=hours)).isoformat()
        return self


def _verdict_for(status: int, error: str) -> str:
    if error == "rate-limited" or status in RATE_LIMIT_STATUSES:
        return VERDICT_RATE_LIMITED
    if error == "redirect":
        return VERDICT_REDIRECTED
    if status in TRANSIENT_STATUSES or 500 <= status < 600:
        return VERDICT_UNREACHABLE
    return VERDICT_BROKEN


def _records_from(document) -> List[DeadLinkRecord]:
    records = []
    for entry in document if isinstance(document, list) else []:
        try:
            records.append(DeadLinkRecord.from_dict(entry))
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Skipped an unreadable dead-link record: %s", exc)
    return records


def _upgrade_legacy_records(document) -> list:
    """Schema 0 was a bare array of the first six fields."""
    require_list_document(document)
    return [record.to_dict() for record in _records_from(document)]


@dataclass
class ScanProgress:
    total: int = 0
    done: int = 0
    broken: int = 0
    redirected: int = 0
    rate_limited: int = 0
    cached: int = 0


# A server asking us to slow down is not a dead link. Reporting 429/503 as
# broken is how a large library produces a page of false positives.
RATE_LIMIT_STATUSES = frozenset({429, 503})

MAX_RATE_LIMIT_RETRIES = 2
MAX_BACKOFF_SECONDS = 30.0
# Longest a cancelled scan should keep sleeping before it notices.
CANCEL_POLL_SECONDS = 0.25


def apply_check_verdict(bookmark: Bookmark, is_valid: bool, status_code: int, *,
                        rate_limited: Optional[bool] = None,
                        now: Optional[datetime] = None) -> bool:
    """Record one link-check result, leaving `is_valid` alone for a rate limit.

    A host answering 429/503, or one that never answered at all, has not told
    us the link is dead. Writing `is_valid=False` there marks the bookmark
    broken in `find_broken_links`, `is:broken`, the broken quick filter, and
    the dashboard badge. An address the user has marked good stays good whatever
    the server answers. Returns True when a real verdict was recorded.
    """
    stamp = (now or datetime.now()).isoformat()
    if rate_limited is None:
        rate_limited = status_code in RATE_LIMIT_STATUSES
    bookmark.last_checked = stamp
    bookmark.http_status = status_code
    if rate_limited:
        bookmark.custom_data["rate_limited_at"] = stamp
        return False
    marked_good = bookmark.custom_data.get(LINK_GOOD_KEY) == bookmark.url
    bookmark.is_valid = bool(is_valid or marked_good)
    bookmark.custom_data.pop("rate_limited_at", None)
    return True


def _default_sleep(seconds: float) -> None:
    import time as _time

    _time.sleep(max(0.0, float(seconds)))


def _host_of(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""


def _retry_after_seconds(raw: str, attempt: int) -> float:
    """Seconds to wait, from a Retry-After header or exponential backoff."""
    text = str(raw or "").strip()
    if text:
        try:
            return max(0.0, min(MAX_BACKOFF_SECONDS, float(text)))
        except ValueError:
            try:
                from email.utils import parsedate_to_datetime

                target = parsedate_to_datetime(text)
                if target is not None:
                    if target.tzinfo is not None:
                        from datetime import timezone as _tz

                        delta = (target - datetime.now(_tz.utc)).total_seconds()
                    else:
                        delta = (target - datetime.now()).total_seconds()
                    return max(0.0, min(MAX_BACKOFF_SECONDS, delta))
            except (TypeError, ValueError):
                pass
    return min(MAX_BACKOFF_SECONDS, 2.0 ** attempt)


class _HostGate:
    """Caps concurrent requests per host and holds a per-host backoff clock."""

    def __init__(self, per_host: int = 2):
        self.per_host = max(1, int(per_host))
        self._lock = threading.Lock()
        self._slots: Dict[str, threading.Semaphore] = {}
        self._ready_at: Dict[str, float] = {}

    def _slot(self, host: str) -> threading.Semaphore:
        with self._lock:
            if host not in self._slots:
                self._slots[host] = threading.Semaphore(self.per_host)
            return self._slots[host]

    def penalize(self, host: str, seconds: float) -> None:
        import time as _time

        with self._lock:
            self._ready_at[host] = max(self._ready_at.get(host, 0.0), _time.monotonic() + seconds)

    def acquire(self, host: str, sleep: Callable[[float], None],
                should_cancel: Optional[Callable[[], bool]] = None) -> threading.Semaphore:
        import time as _time

        slot = self._slot(host)
        slot.acquire()
        while True:
            if should_cancel is not None and should_cancel():
                return slot
            with self._lock:
                wait = self._ready_at.get(host, 0.0) - _time.monotonic()
            if wait <= 0:
                return slot
            # Sleep in short slices so a cancelled scan does not sit out a
            # 30 second Retry-After before noticing.
            sleep(min(wait, CANCEL_POLL_SECONDS))


class DeadLinkScanner:
    """Background dead-link scanner with persistent results queue."""

    def __init__(self, get_bookmarks: Callable[[], Iterable[Bookmark]],
                 results_file: Path = DEAD_LINKS_FILE,
                 max_workers: int = 8,
                 per_host_workers: int = 2,
                 sleep: Optional[Callable[[float], None]] = None):
        self.get_bookmarks = get_bookmarks
        self.results_file = Path(results_file)
        self.checker = LinkChecker(callback=None, max_workers=max_workers)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_scan: Optional[datetime] = None
        self._progress = ScanProgress()
        self._gate = _HostGate(per_host_workers)
        # Injectable so tests exercise backoff without real delays.
        self._sleep = sleep or _default_sleep
        self._verdicts: Dict[str, dict] = {}
        self._store = AtomicDocumentStore(
            self.results_file,
            schema="bookmark-organizer-pro/dead-links",
            default_factory=list,
            migrations={0: _upgrade_legacy_records},
            validator=require_list_document,
        )
        self._results: Dict[str, dict] = {
            record.url: record.to_dict() for record in self._load_records()
        }

    def _check_with_backoff(self, bm: Bookmark,
                            should_cancel: Optional[Callable[[], bool]] = None):
        """Check one URL, pausing for hosts that ask us to slow down.

        Returns (is_valid, status_code, rate_limited).
        """
        def cancelled() -> bool:
            if self._stop.is_set():
                return True
            return bool(should_cancel is not None and should_cancel())

        host = _host_of(bm.url)
        status_code = 0
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            slot = self._gate.acquire(host, self._sleep, cancelled)
            try:
                if cancelled():
                    # Never contacted. `None` marks "no attempt" so the caller
                    # can leave the bookmark untouched rather than stamping a
                    # last_checked that would make a later scan skip it.
                    return None, 0, True
                is_valid, status_code = self.checker._check_url(bm)
            finally:
                slot.release()
            if status_code not in RATE_LIMIT_STATUSES:
                return is_valid, status_code, False
            delay = _retry_after_seconds(bm.custom_data.get("retry_after", ""), attempt)
            self._gate.penalize(host, delay)
            if attempt >= MAX_RATE_LIMIT_RETRIES or cancelled():
                break
            # Slice the wait so cancelling does not have to outlast a long
            # Retry-After before the worker returns.
            remaining = delay
            while remaining > 0 and not cancelled():
                step = min(remaining, CANCEL_POLL_SECONDS)
                self._sleep(step)
                remaining -= step
        return False, status_code, True

    # ---- single scan -------------------------------------------------------
    def scan_now(self, progress_callback: Optional[Callable[[ScanProgress], None]] = None,
                 only_unchecked_for_hours: int = 0,
                 cache_ttl_hours: float = 0,
                 should_cancel: Optional[Callable[[], bool]] = None,
                 bookmark_ids: Optional[Collection[int]] = None) -> List[DeadLinkRecord]:
        """Scan every bookmark once, honouring per-host politeness.

        ``should_cancel`` is polled between completed checks and inside the
        per-host backoff, so an interactive caller can stop a long scan without
        waiting out a Retry-After. Bookmarks already checked keep their
        verdicts, the partial results are persisted, and the scan is not
        recorded as a completed pass. ``bookmark_ids`` limits the check to a
        few bookmarks, which is never recorded as a completed pass either.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        bookmarks = list(self.get_bookmarks())
        whole_library = bookmark_ids is None
        if bookmark_ids is not None:
            wanted = set(bookmark_ids)
            bookmarks = [b for b in bookmarks if b.id in wanted]
        if only_unchecked_for_hours > 0:
            cutoff = datetime.now() - timedelta(hours=only_unchecked_for_hours)
            bookmarks = [
                b for b in bookmarks
                if not b.last_checked or _isoparse(b.last_checked) < cutoff
            ]

        cached_hits = 0
        if cache_ttl_hours > 0:
            fresh_after = datetime.now() - timedelta(hours=cache_ttl_hours)
            pending = []
            for bookmark in bookmarks:
                verdict = self._verdicts.get(bookmark.url)
                if verdict and _isoparse(str(verdict.get("checked_at", ""))) >= fresh_after:
                    bookmark.is_valid = bool(verdict.get("is_valid"))
                    bookmark.http_status = int(verdict.get("status") or 0)
                    cached_hits += 1
                    continue
                pending.append(bookmark)
            bookmarks = pending
        records: List[DeadLinkRecord] = []
        observed: List[DeadLinkRecord] = []
        progress = ScanProgress(total=len(bookmarks), cached=cached_hits)
        with self._lock:
            self._progress = progress

        if not bookmarks:
            # A fully cached rescan is still a scan; leaving _last_scan behind
            # makes the library look permanently unchecked.
            if whole_library:
                with self._lock:
                    self._last_scan = datetime.now()
            self._persist(observed)
            if progress_callback:
                try:
                    progress_callback(progress)
                except Exception:
                    pass
            return records

        started_at = datetime.now()
        now = started_at.isoformat()
        cancelled = False
        with ThreadPoolExecutor(max_workers=self.checker.max_workers) as ex:
            futures = {
                ex.submit(self._check_with_backoff, bm, should_cancel): bm
                for bm in bookmarks
            }
            for fut in as_completed(futures):
                bm = futures[fut]
                rate_limited = False
                try:
                    is_valid, status_code, rate_limited = fut.result()
                except Exception as exc:
                    is_valid, status_code = False, 0
                    log.debug(f"check failed for {bm.url}: {exc}")
                if is_valid is None:
                    # Cancelled before this bookmark was ever contacted; leave
                    # it exactly as it was so the next scan still picks it up.
                    cancelled = True
                    ex.shutdown(wait=False, cancel_futures=True)
                    break
                with self._lock:
                    recorded = apply_check_verdict(
                        bm, is_valid, status_code,
                        rate_limited=rate_limited, now=started_at,
                    )
                    redirect = str(bm.custom_data.get("redirect_url", "") or "")
                    if recorded:
                        self._verdicts[bm.url] = {
                            "is_valid": bm.is_valid, "status": status_code, "checked_at": now,
                        }
                progress.done += 1
                error = ""
                if rate_limited:
                    # Unknown, not dead: the host never gave us an answer.
                    error = "rate-limited"
                elif not is_valid:
                    error = f"HTTP {status_code}"
                elif redirect and redirect != bm.url:
                    error = "redirect"
                record = DeadLinkRecord(
                    bookmark_id=bm.id, url=bm.url, status=status_code,
                    error=error, redirect_to=redirect, detected_at=now,
                    last_verdict="" if error else VERDICT_OK,
                    replacement_url=redirect if error == "redirect" else "",
                )
                observed.append(record)
                # The check is still kept in the link's history, but a link the
                # user has marked good is not reported as a problem again.
                if rate_limited:
                    progress.rate_limited += 1
                    records.append(record)
                elif not is_valid and not bm.is_valid:
                    progress.broken += 1
                    records.append(record)
                elif error == "redirect":
                    progress.redirected += 1
                    records.append(record)
                if progress_callback:
                    try:
                        progress_callback(progress)
                    except Exception:
                        pass
                # Checked AFTER the verdict is applied, so a cancelled scan
                # keeps everything that had already finished rather than
                # discarding it while its side effects stay on the bookmark.
                if should_cancel is not None and should_cancel():
                    cancelled = True
                    ex.shutdown(wait=False, cancel_futures=True)
                    break

        if whole_library and not cancelled:
            # A cancelled scan is partial, so recording it as the last full
            # scan would let `only_unchecked_for_hours` skip the rest.
            with self._lock:
                self._last_scan = datetime.now()
        self._persist(observed)
        if progress_callback:
            try:
                progress_callback(progress)
            except Exception:
                pass
        return records

    # ---- background loop ---------------------------------------------------
    def start(self, interval_hours: int = 24):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, args=(interval_hours,),
            name="DeadLinkScanner", daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _loop(self, interval_hours: int):
        wait_seconds = max(60, interval_hours * 3600)
        # First-pass after a short delay so app startup isn't slammed
        if self._stop.wait(timeout=120):
            return
        while not self._stop.is_set():
            try:
                self.scan_now(only_unchecked_for_hours=interval_hours)
            except Exception as exc:
                log.warning(f"Dead-link scan failed: {exc}")
            if self._stop.wait(timeout=wait_seconds):
                break

    # ---- persistence -------------------------------------------------------
    @property
    def storage_status(self) -> AtomicDocumentStatus:
        """Integrity of the saved results as of the last read."""
        return self._store.status

    def _persist(self, observed: Iterable[DeadLinkRecord]) -> bool:
        """Merge the latest checks into the saved records.

        A healthy result only matters for a link that has failed before, so a
        clean library does not grow a record for every bookmark in it.
        """
        fresh = list(observed)
        for record in fresh:
            if not record.history:
                record.history = [record._history_entry()]
        flagged = [record for record in fresh if record.last_verdict != VERDICT_OK]
        if not flagged and not self.results_file.exists():
            return True

        def merge(document):
            merged = {record.bookmark_id: record for record in _records_from(document)}
            for record in fresh:
                known = merged.get(record.bookmark_id)
                if known is not None:
                    merged[record.bookmark_id] = known.after_check(record)
                elif record.last_verdict != VERDICT_OK:
                    merged[record.bookmark_id] = record._with_retry()
            return [record.to_dict() for record in merged.values()]

        try:
            self._store.load()
            damaged = self._store.status
            if damaged.state == "corrupt" and damaged.quarantine_path is not None:
                # The damaged file has already been copied to the recovery
                # folder and no backup could replace it. Every later scan would
                # be thrown away if this one did not start a new file.
                log.warning(
                    "Dead-link results were unreadable and have been started again; "
                    "the damaged file is at %s", damaged.quarantine_path,
                )
                self.clear()
            document = self._store.update(merge)
        except (OSError, ValueError, AtomicDocumentError) as exc:
            log.warning(f"Could not persist dead-link records: {exc}")
            return False
        self._results = {entry["url"]: entry for entry in document}
        return True

    def _save_results(self):
        """Compatibility persistence for callers that still populate _results."""
        self._persist(_records_from([
            value.to_dict() if isinstance(value, DeadLinkRecord) else value
            for value in self._results.values()
        ]))

    def _load_records(self) -> List[DeadLinkRecord]:
        if not self.results_file.exists():
            return []
        try:
            return _records_from(self._store.load())
        except OSError as exc:
            log.warning(f"Could not read dead-link records: {exc}")
            return []

    def list_dead_links(self, include_hidden: bool = False) -> List[DeadLinkRecord]:
        """Records for bookmarks still in the library at the address checked.

        Only the ones that need a decision unless ``include_hidden`` is set.
        That leaves out links that work again, ones marked good or dismissed,
        and temporary failures whose retry time has not come.
        """
        addresses = {bookmark.id: bookmark.url for bookmark in self.get_bookmarks()}
        now = datetime.now()
        return [
            record for record in self._load_records()
            if addresses.get(record.bookmark_id) == record.url
            and (include_hidden or record.state(now) == STATE_ATTENTION)
        ]

    # ---- decisions ---------------------------------------------------------
    # Each returns how many records changed, and raises with nothing changed
    # when the saved results cannot be written. `mark_good` and `put_back` also
    # change the bookmarks, which the caller then saves.
    def mark_good(self, bookmark_ids: Collection[int]) -> int:
        """Accept links whatever the server answers."""
        def accept(record: DeadLinkRecord) -> None:
            record.manual_good = True
            record.dismissed_until = ""

        def accept_bookmark(_record: DeadLinkRecord, bookmark: Bookmark) -> None:
            bookmark.custom_data[LINK_GOOD_KEY] = bookmark.url
            bookmark.is_valid = True

        return self._decide(bookmark_ids, accept, accept_bookmark)

    def dismiss(self, bookmark_ids: Collection[int], days: int = DISMISS_DAYS) -> int:
        """Leave links out of the list for a while without calling them good."""
        until = (datetime.now() + timedelta(days=max(1, int(days)))).isoformat()

        def hide(record: DeadLinkRecord) -> None:
            record.dismissed_until = until

        return self._decide(bookmark_ids, hide)

    def put_back(self, bookmark_ids: Collection[int]) -> int:
        """Return dismissed, waiting or accepted links to the list."""
        def restore(record: DeadLinkRecord) -> None:
            record.manual_good = False
            record.dismissed_until = ""
            record.next_retry_at = ""

        def restore_bookmark(record: DeadLinkRecord, bookmark: Bookmark) -> None:
            bookmark.custom_data.pop(LINK_GOOD_KEY, None)
            if record.last_verdict in {VERDICT_BROKEN, VERDICT_UNREACHABLE}:
                bookmark.is_valid = False

        return self._decide(bookmark_ids, restore, restore_bookmark)

    def set_replacement(self, bookmark_id: int, url: str) -> bool:
        """Keep the address meant to replace a dead one with its record."""
        def suggest(record: DeadLinkRecord) -> None:
            record.replacement_url = str(url or "").strip()

        return bool(self._decide([bookmark_id], suggest))

    def _decide(self, bookmark_ids: Collection[int],
                change_record: Callable[[DeadLinkRecord], None],
                change_bookmark: Optional[Callable[[DeadLinkRecord, Bookmark], None]] = None,
                ) -> int:
        wanted = set(bookmark_ids)
        live = {b.id: b for b in self.get_bookmarks() if b.id in wanted}
        if not live or not self.results_file.exists():
            return 0
        changed: List[tuple[DeadLinkRecord, Bookmark]] = []

        def decide(document):
            records = _records_from(document)
            for record in records:
                bookmark = live.get(record.bookmark_id)
                if bookmark is not None and bookmark.url == record.url:
                    change_record(record)
                    changed.append((record, bookmark))
            return [record.to_dict() for record in records]

        self._store.update(decide)
        if change_bookmark is not None:
            for record, bookmark in changed:
                change_bookmark(record, bookmark)
        return len(changed)

    def clear(self):
        try:
            if self.results_file.exists():
                self.results_file.unlink()
        except OSError:
            pass

    @property
    def last_scan(self) -> Optional[datetime]:
        return self._last_scan


def _isoparse(s: str) -> datetime:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return datetime.min
