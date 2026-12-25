"""Background link checker with threading, redirect detection, and per-domain rate limiting."""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from .constants import APP_VERSION
from .logging_config import log
from .models import Bookmark
from .url_utils import URLUtilities

_USER_AGENT = f"BookmarkOrganizerPro/{APP_VERSION} LinkChecker"

# A negative status is never an HTTP answer: the link was not checked at all.
STATUS_PRIVATE = -1
STATUS_EXCLUDED = -2
STATUS_NOT_WEB = -3
SKIP_REASONS = {
    STATUS_PRIVATE: "private, local or intranet address",
    STATUS_EXCLUDED: "site excluded from link checks",
    STATUS_NOT_WEB: "not an address a link check can open",
}
SKIPPED_STATUSES = frozenset(SKIP_REASONS)
# No server answered: a failed DNS lookup, a refused or dropped connection, or
# a timeout. None of these says the page is gone.
NO_ANSWER_STATUSES = frozenset({0, 408})
# The page is there but wants a signed-in visitor.
SIGN_IN_STATUSES = frozenset({401, 403})
# Set on the bookmark when the last answer was a bot check in front of the page.
CHALLENGE_KEY = "link_check_challenge"
# Each redirect the last check followed, as {"status": ..., "url": ...}.
REDIRECT_HOPS_KEY = "redirect_hops"
PERMANENT_REDIRECTS = frozenset({301, 308})
# Set on the bookmark when the last check got a 2xx page that isn't the page
# that was saved, holding one of the CHANGE_* reasons. Never a broken link.
CHANGED_KEY = "link_check_changed"
CHANGE_SITE_ROOT = "site_root"
CHANGE_ERROR_PAGE = "error_page"
CHANGE_DRIFTED = "drifted"
CHANGE_REASONS = {
    CHANGE_SITE_ROOT: "redirected to the site's front page",
    CHANGE_ERROR_PAGE: "reads like an error page",
    CHANGE_DRIFTED: "no longer matches what you saved",
}
# Enough of a page for its title and opening text.
PAGE_SAMPLE_BYTES = 262_144
# Below this cosine similarity, from the default local model, a page no longer
# reads like the saved one. A reworded copy of the same article scores about
# 0.86 with bge-small, a different page on the same site about 0.6.
DRIFT_SIMILARITY = 0.7
# Without a local model: below this share of the saved page's words still on
# the live page, it no longer resembles what was saved.
DRIFT_WORD_SHARE = 0.25
_STOP_WORDS = frozenset(
    "the and for with that this from your you are was were has have not but our its all can "
    "will more about into than they their there what when which who how also been one".split()
)
_WORD_RE = re.compile(r"[^\W\d_]{3,}")

# Names that only resolve on a home or work network.
_INTRANET_SUFFIXES = (
    ".local", ".localdomain", ".lan", ".home", ".home.arpa", ".internal",
    ".intranet", ".corp",
)


def is_intranet_host(host: str) -> bool:
    """Whether a host name can only mean a machine on a private network."""
    host = str(host or "").strip().rstrip(".").lower()
    if not host or ":" in host:
        return False
    if any(pattern.search(host) for pattern in URLUtilities.SSRF_ALLOW_LIST):
        return False
    return "." not in host or host.endswith(_INTRANET_SUFFIXES)


def _refused_status(url: str) -> Optional[int]:
    """Why a link check must not fetch an address, or None when it may."""
    try:
        parsed = urlparse(url)
        scheme, host = parsed.scheme.lower(), parsed.hostname or ""
    except ValueError:
        return STATUS_NOT_WEB
    if scheme not in ("http", "https"):
        return STATUS_NOT_WEB
    if is_intranet_host(host):
        return STATUS_PRIVATE
    allowed, reason = URLUtilities.check_safe_url(url)
    if allowed:
        return None
    if reason.startswith("URL validation failed") or reason == "hostname did not resolve":
        # The name did not resolve, which is what an offline PC sees too.
        return 0
    if reason == "URL credentials are not allowed":
        return STATUS_NOT_WEB
    return STATUS_PRIVATE


def _is_challenge(response) -> bool:
    """A bot check standing in front of the page, from the headers that mark one."""
    headers = response.headers
    return (
        str(headers.get("cf-mitigated", "")).lower() == "challenge"
        or str(headers.get("x-amzn-waf-action", "")).lower() in {"challenge", "captcha"}
    )


def _is_site_root(url: str) -> bool:
    """Whether an address is a site's front page."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.path in ("", "/") and not parsed.query


def _is_html(response) -> bool:
    content_type = str(response.headers.get("Content-Type", "") or "").lower()
    return "html" in content_type


def _terms(text: str) -> set:
    """The meaningful words of a text, for comparing two pages without a model."""
    return {
        word[:-1] if word.endswith("s") else word
        for word in (match.lower() for match in _WORD_RE.findall(text or ""))
        if word not in _STOP_WORDS
    }


def _drifted(bookmark: Bookmark, live_title: str, live_text: str) -> bool:
    """Whether a live page no longer reads like the title and text that were saved.

    Judged only when something beyond the title was saved, with the local
    embedding model when one is on this PC and by shared words when not.
    """
    from .services.embeddings import EmbeddingService, local_similarity

    title = str(bookmark.title or "").strip()
    saved = EmbeddingService.bookmark_source_text(bookmark).strip()
    if not saved or saved == title:
        return False
    reference = " ".join(f"{title} {saved}".split())[:2000]
    live = " ".join(f"{live_title} {live_text}".split())[:2000]
    if not live:
        return False
    score = local_similarity(reference, live, str(getattr(bookmark, "embedding_model", "") or ""))
    if score is not None:
        return score < DRIFT_SIMILARITY
    before = _terms(reference)
    if len(before) < 4:
        return False
    return len(before & _terms(live)) / len(before) < DRIFT_WORD_SHARE


class LinkChecker:
    """Background link checker with threading and per-domain rate limiting."""

    def __init__(self, callback: Callable = None, max_workers: int = 10,
                 job_ledger=None):
        from .services.job_ledger import JobLedger

        self.callback = callback
        try:
            self.max_workers = max(1, min(32, int(max_workers)))
        except (TypeError, ValueError):
            self.max_workers = 10
        self._executor: Optional[ThreadPoolExecutor] = None
        self._running = False
        self._checked = 0
        self._total = 0
        self._lock = threading.Lock()
        self._domain_locks: Dict[str, threading.Lock] = {}
        self._domain_last_request: Dict[str, float] = {}
        self.job_ledger = job_ledger or JobLedger()

    def check_links(self, bookmarks: List[Bookmark],
                   progress_callback: Callable = None):
        """Start checking links in background"""
        if self._running:
            return

        bookmarks = list(bookmarks or [])
        self._running = True
        self._checked = 0
        self._total = len(bookmarks)
        self._domain_locks.clear()
        self._domain_last_request.clear()

        thread = threading.Thread(
            target=self._worker,
            args=(bookmarks, progress_callback),
            daemon=True
        )
        thread.start()

    def _worker(self, bookmarks: List[Bookmark], progress_callback: Callable):
        """Worker thread"""
        try:
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                self._executor = executor
                futures = {
                    executor.submit(self._check_url, bm): bm
                    for bm in bookmarks
                }

                for future in as_completed(futures):
                    if not self._running:
                        break

                    bookmark = futures[future]
                    with self._lock:
                        try:
                            from .services.dead_link_scanner import apply_check_verdict

                            is_valid, status_code = future.result()
                            # A 429/503 means the host asked us to slow down,
                            # not that the link is dead.
                            apply_check_verdict(bookmark, is_valid, status_code)
                        except Exception:
                            bookmark.is_valid = False
                            bookmark.http_status = 0
                        self._checked += 1
                        checked = self._checked
                        total = self._total
                    if progress_callback:
                        progress_callback(checked, total, bookmark)
        finally:
            self._running = False
            self._executor = None
            if self.callback:
                self.callback()

    def _rate_limit(self, url: str):
        """Per-domain rate limiting: max 1 request/second/domain."""
        try:
            domain = urlparse(url).hostname or ""
        except Exception:
            domain = ""
        if not domain:
            return
        # setdefault is atomic in CPython, avoiding the defaultdict race
        lock = self._domain_locks.setdefault(domain, threading.Lock())
        with lock:
            last = self._domain_last_request.get(domain, 0)
            elapsed = time.monotonic() - last
            if elapsed < 1.0:
                time.sleep(1.0 - elapsed)
            self._domain_last_request[domain] = time.monotonic()

    def _check_url(self, bookmark: Bookmark) -> Tuple[bool, int]:
        job = self.job_ledger.start(
            "link_check", bookmark_id=bookmark.id,
            url_or_domain=bookmark.url, backend="requests",
        )
        valid, status = self._perform_check_url(bookmark)
        if status in SKIPPED_STATUSES:
            job.cancel(f"Not checked: {SKIP_REASONS[status]}")
        elif status:
            job.succeed()
        else:
            job.fail("Link check did not receive an HTTP response", retryable=True)
        return valid, status

    def _perform_check_url(self, bookmark: Bookmark) -> Tuple[bool, int]:
        """Check a single URL. Detects redirects; returns (is_valid, status_code).
        Redirect metadata is stored on bookmark.custom_data under the lock."""
        try:
            from .services.egress import public_egress as requests
            headers = {'User-Agent': _USER_AGENT}
            current_url = bookmark.url
            redirects = []
            response = None

            seen_urls = {current_url}
            for _ in range(6):
                refused = _refused_status(current_url)
                if refused is not None:
                    return False, refused

                self._rate_limit(current_url)

                response = requests.head(
                    current_url, timeout=10,
                    allow_redirects=False, headers=headers,
                )
                has_body = False

                if response.status_code in (405, 403):
                    response.close()
                    self._rate_limit(current_url)
                    response = requests.get(
                        current_url, timeout=10,
                        allow_redirects=False, stream=True, headers=headers,
                    )
                    has_body = True

                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get('Location', '')
                    response.close()
                    if not location:
                        break
                    next_url = urljoin(current_url, location)
                    if next_url in seen_urls:
                        break
                    refused = _refused_status(next_url)
                    if refused is not None:
                        return False, refused
                    seen_urls.add(next_url)
                    redirects.append({"status": response.status_code, "url": next_url})
                    current_url = next_url
                    continue
                break

            status_code = response.status_code if response is not None else 0
            change = ""
            if response is not None:
                challenge = _is_challenge(response)
                if 200 <= status_code < 300 and not challenge:
                    change = self._page_change(
                        bookmark, current_url, bool(redirects), response, has_body,
                        requests, headers,
                    )
                with self._lock:
                    if challenge:
                        bookmark.custom_data[CHALLENGE_KEY] = True
                    else:
                        bookmark.custom_data.pop(CHALLENGE_KEY, None)
                    if change:
                        bookmark.custom_data[CHANGED_KEY] = change
                    else:
                        bookmark.custom_data.pop(CHANGED_KEY, None)
                # Preserve the server's own pacing request so callers can back
                # off instead of hammering a host that is rate limiting us.
                if status_code in (429, 503):
                    retry_after = str(response.headers.get('Retry-After', '') or '').strip()
                    with self._lock:
                        if retry_after:
                            bookmark.custom_data['retry_after'] = retry_after
                        else:
                            bookmark.custom_data.pop('retry_after', None)
                response.close()

            if status_code in (301, 302, 303, 307, 308):
                return False, status_code

            with self._lock:
                data = bookmark.custom_data
                for key in ('redirect_url', 'redirect_count', 'redirect_chain', REDIRECT_HOPS_KEY):
                    data.pop(key, None)
                if redirects and current_url != bookmark.url:
                    data[REDIRECT_HOPS_KEY] = redirects
                    # Only a permanent move is a new address. A temporary one,
                    # like a sign-in page for signed-out visitors, is not, and
                    # neither is a site's front page standing in for a lost one.
                    if change != CHANGE_SITE_ROOT and all(
                            hop["status"] in PERMANENT_REDIRECTS for hop in redirects):
                        data['redirect_url'] = current_url
                        data['redirect_count'] = len(redirects)
                        data['redirect_chain'] = ' -> '.join(hop["url"] for hop in redirects[:5])

            return status_code < 400, status_code
        except Exception as e:
            exc_type = type(e).__name__
            if 'Timeout' in exc_type:
                return False, 408
            elif 'SSLError' in exc_type:
                return False, 495
            elif 'ConnectionError' in exc_type:
                return False, 0
            return False, 0

    def _page_change(self, bookmark: Bookmark, url: str, redirected: bool, response,
                     has_body: bool, requests, headers: dict) -> str:
        """Why a 2xx answer isn't the page that was saved, as a CHANGE_* reason, or ""."""
        if redirected and _is_site_root(url) and not _is_site_root(bookmark.url):
            return CHANGE_SITE_ROOT
        if not _is_html(response):
            return ""
        html = self._page_sample(url, response if has_body else None, requests, headers)
        if not html:
            return ""
        from .services.reader_suitability import _title_and_text, page_wall_label

        title, text = _title_and_text(html)
        if page_wall_label(title, text) == "http-error-page":
            return CHANGE_ERROR_PAGE
        return CHANGE_DRIFTED if _drifted(bookmark, title, text) else ""

    def _page_sample(self, url: str, response, requests, headers: dict) -> str:
        """The opening of an HTML page as text, fetched when only its headers were read."""
        from .utils.charset import decode_page

        owned = response is None
        try:
            if owned:
                self._rate_limit(url)
                response = requests.get(
                    url, timeout=10, allow_redirects=False, stream=True, headers=headers,
                )
                if not 200 <= response.status_code < 300 or not _is_html(response):
                    return ""
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=16_384):
                raw.extend(chunk)
                if len(raw) >= PAGE_SAMPLE_BYTES:
                    break
            content_type = str(response.headers.get("Content-Type", "") or "")
            return decode_page(bytes(raw[:PAGE_SAMPLE_BYTES]), content_type)
        except (OSError, ValueError) as exc:
            log.debug(f"Could not read {url} to compare it with the saved page: {exc}")
            return ""
        finally:
            if owned and response is not None:
                response.close()

    def get_redirected_bookmarks(self, bookmarks: List[Bookmark]) -> List[Tuple[Bookmark, str]]:
        """Get bookmarks that have been redirected to a new URL."""
        return [(bm, bm.custom_data['redirect_url'])
                for bm in bookmarks
                if 'redirect_url' in bm.custom_data]

    @staticmethod
    def fix_redirect(bookmark: Bookmark) -> bool:
        """Update a bookmark's URL to its redirect destination."""
        new_url = bookmark.custom_data.get('redirect_url')
        if not new_url:
            return False
        bookmark.url = new_url
        for key in ('redirect_url', 'redirect_count', 'redirect_chain', REDIRECT_HOPS_KEY):
            bookmark.custom_data.pop(key, None)
        bookmark.modified_at = datetime.now().isoformat()
        return True

    def stop(self):
        """Stop the checker"""
        self._running = False
        if self._executor:
            self._executor.shutdown(wait=False)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def progress(self) -> Tuple[int, int]:
        return self._checked, self._total
