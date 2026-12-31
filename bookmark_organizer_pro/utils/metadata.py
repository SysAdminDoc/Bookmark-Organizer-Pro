"""Page metadata and Wayback Machine integration.

- fetch_page_metadata(): auto-fetches title, description, favicon from live URLs
- wayback_check(): checks for existing archive.org snapshot
- request_wayback_capture(): asks the Wayback Machine for a capture and reports
  saved, an older copy kept, still running, limited, busy or failed
- wayback_save(): the capture address once one exists, or None
- wayback_original_url(): the toolbar-free address of a snapshot, for reading its text

Inspired by Linkding, Shiori, Hoarder, Linkwarden, ArchiveBox.
"""

import html as html_module
import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.url_utils import URLUtilities
from bookmark_organizer_pro.utils.charset import decode_page

_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
_MAX_REDIRECTS = 5
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def _is_safe_url(url: str) -> bool:
    """Block requests to private/internal networks (SSRF protection)."""
    return URLUtilities._is_safe_url(url)


def fetch_page_metadata(url: str, timeout: int = 10) -> Dict[str, str]:
    from bookmark_organizer_pro.services.job_ledger import JobLedger

    job = JobLedger().start("metadata", url_or_domain=url, backend="requests")
    try:
        result = _fetch_page_metadata(url, timeout)
    except Exception as exc:
        job.fail(exc, retryable=True)
        raise
    if any(result.values()):
        job.succeed(bytes_processed=sum(len(value.encode("utf-8")) for value in result.values()))
    else:
        job.fail("Metadata unavailable", retryable=True)
    return result


def fill_missing_metadata(bookmark, metadata: Dict[str, str]) -> bool:
    """Put fetched metadata only where the bookmark has nothing yet.

    A title counts as missing when it is blank or just the address. Anything
    the user wrote stays. Returns True if a field changed.
    """
    changed = False
    for field in ('title', 'description', 'favicon_url'):
        value = str((metadata or {}).get(field) or '').strip()
        current = str(getattr(bookmark, field, '') or '').strip()
        missing = not current or (field == 'title' and current == bookmark.url)
        if value and missing and current != value:
            setattr(bookmark, field, value)
            changed = True
    return changed


def _fetch_page_metadata(url: str, timeout: int = 10) -> Dict[str, str]:
    """Fetch page title, description, and favicon URL from a live URL.

    Returns dict with keys: title, description, favicon_url.
    All values default to empty string on failure.
    """
    result = {'title': '', 'description': '', 'favicon_url': ''}
    from bookmark_organizer_pro.services.egress import public_egress as requests

    if not _is_safe_url(url):
        return result

    # Redirects are followed by hand so every hop gets the same SSRF check, and
    # a page that never answers 2xx has no title: "301 Moved Permanently" and
    # "404 Not Found" pages are not what the user bookmarked.
    resp = None
    current = url
    try:
        for _hop in range(_MAX_REDIRECTS + 1):
            resp = requests.get(current, timeout=timeout, headers={
                'User-Agent': _USER_AGENT,
                'Accept': 'text/html,application/xhtml+xml',
                'Accept-Language': 'en-US,en;q=0.9',
            }, allow_redirects=False, stream=True)
            if resp.status_code not in _REDIRECT_STATUSES:
                break
            location = str(resp.headers.get('location', '') or '').strip()
            resp.close()
            resp = None
            current = urllib.parse.urljoin(current, location) if location else ''
            if not current or not _is_safe_url(current):
                return result
    except Exception:
        if resp is not None:
            resp.close()
        return result
    if resp is None:
        return result
    if not 200 <= int(resp.status_code) < 300:
        resp.close()
        return result

    content_type = resp.headers.get('content-type', '')
    if 'text/html' not in content_type and 'application/xhtml' not in content_type:
        resp.close()
        return result

    # Cap download size before reading body (defense against huge responses)
    try:
        content_length = int(resp.headers.get('content-length', 0))
    except (TypeError, ValueError):
        content_length = 0
    if content_length > 2_000_000:
        resp.close()
        return result

    chunks = bytearray()
    try:
        for chunk in resp.iter_content(chunk_size=8192):
            if not chunk:
                continue
            chunks.extend(chunk)
            if len(chunks) >= 100_000:
                break
    finally:
        resp.close()

    html_text = decode_page(bytes(chunks[:100_000]), content_type)

    # Extract <title>
    m = re.search(r'<title[^>]*>(.*?)</title>', html_text, re.IGNORECASE | re.DOTALL)
    if m:
        result['title'] = html_module.unescape(m.group(1).strip())[:500]

    # Extract meta description (tries both attribute orders)
    m = re.search(
        r'<meta\s+(?:[^>]*?\s+)?(?:name|property)\s*=\s*["\'](?:description|og:description)["\']'
        r'\s+(?:[^>]*?\s+)?content\s*=\s*["\']([^"\']*)["\']',
        html_text, re.IGNORECASE
    )
    if not m:
        m = re.search(
            r'<meta\s+(?:[^>]*?\s+)?content\s*=\s*["\']([^"\']*)["\']'
            r'\s+(?:[^>]*?\s+)?(?:name|property)\s*=\s*["\'](?:description|og:description)["\']',
            html_text, re.IGNORECASE
        )
    if m:
        result['description'] = html_module.unescape(m.group(1).strip())[:1000]

    # Extract favicon — only accept safe schemes
    m = re.search(
        r'<link\s+[^>]*?rel\s*=\s*["\'](?:icon|shortcut icon|apple-touch-icon)["\']'
        r'[^>]*?href\s*=\s*["\']([^"\']+)["\']',
        html_text, re.IGNORECASE
    )
    if not m:
        m = re.search(
            r'<link\s+[^>]*?href\s*=\s*["\']([^"\']+)["\']'
            r'[^>]*?rel\s*=\s*["\'](?:icon|shortcut icon|apple-touch-icon)["\']',
            html_text, re.IGNORECASE
        )
    if m:
        favicon_href = m.group(1)
        favicon_href = urllib.parse.urljoin(current, favicon_href)
        # Only store http/https favicon URLs (block javascript:, data:, etc.)
        if favicon_href.startswith(('http://', 'https://')):
            result['favicon_url'] = favicon_href

    return result


def wayback_check(url: str, timeout: int = 10) -> Optional[str]:
    """Check if a URL has a Wayback Machine snapshot.

    Returns the latest snapshot URL, or None if not archived.
    """
    from bookmark_organizer_pro.services.egress import public_egress as requests

    if not _is_safe_url(url):
        return None

    resp = None
    try:
        api_url = f"https://archive.org/wayback/available?url={urllib.parse.quote(url, safe='')}"
        resp = requests.get(api_url, timeout=timeout)
        data = resp.json()
        snapshot = data.get('archived_snapshots', {}).get('closest', {})
        if snapshot.get('available'):
            return snapshot.get('url', '')
    except Exception:
        pass
    finally:
        if resp is not None:
            resp.close()
    return None


_WAYBACK_SNAPSHOT = re.compile(
    r'^https?://web\.archive\.org/web/(\d{4,14})(?:[a-z]{2}_)?/(.+)$', re.IGNORECASE,
)


def wayback_timestamp(snapshot_url: str) -> str:
    """The capture time in a snapshot address (YYYYMMDDhhmmss), or ''."""
    m = _WAYBACK_SNAPSHOT.match(str(snapshot_url or '').strip())
    return m.group(1) if m else ''


def wayback_original_url(snapshot_url: str) -> str:
    """The address that serves the page as it was captured, without the archive's toolbar."""
    text = str(snapshot_url or '').strip()
    m = _WAYBACK_SNAPSHOT.match(text)
    if not m:
        return text
    return f"https://web.archive.org/web/{m.group(1)}id_/{m.group(2)}"


WAYBACK_SAVED = 'saved'
WAYBACK_RECENT = 'recent'
WAYBACK_RUNNING = 'running'
WAYBACK_LIMITED = 'limited'
WAYBACK_BUSY = 'busy'
WAYBACK_FAILED = 'failed'

_WAYBACK_HOST = 'https://web.archive.org'
_WAYBACK_JOB = re.compile(r"""watchJob\(\s*["'](spn2-[0-9a-f]+)["']""", re.IGNORECASE)
# A capture stamped a little before the request still counts as new, for clock drift.
_WAYBACK_CLOCK_SLACK = timedelta(minutes=2)
_WAYBACK_POLLS = 6
_WAYBACK_POLL_SECONDS = 5.0


@dataclass
class WaybackSave:
    """What came of asking the Wayback Machine for a capture."""

    status: str
    snapshot_url: str = ''
    timestamp: str = ''
    reason: str = ''
    job_id: str = ''

    @property
    def captured(self) -> bool:
        return self.status in (WAYBACK_SAVED, WAYBACK_RECENT) and bool(self.snapshot_url)


def _wayback_stamp_time(stamp: str) -> Optional[datetime]:
    try:
        return datetime.strptime(stamp[:14].ljust(14, '0'), '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _wayback_snapshot(location: str, requested_at: datetime) -> WaybackSave:
    snapshot = urllib.parse.urljoin(_WAYBACK_HOST, location)
    stamp = wayback_timestamp(snapshot)
    captured_at = _wayback_stamp_time(stamp) if stamp else None
    if captured_at is None:
        return WaybackSave(WAYBACK_FAILED, reason=f"it pointed to {snapshot}, which isn't a capture")
    if captured_at >= requested_at - _WAYBACK_CLOCK_SLACK:
        return WaybackSave(WAYBACK_SAVED, snapshot_url=snapshot, timestamp=stamp)
    return WaybackSave(WAYBACK_RECENT, snapshot_url=snapshot, timestamp=stamp)


def _wayback_job_status(requests, job_id: str, original: str, requested_at: datetime,
                        timeout: int, polls: int, poll_seconds: float) -> WaybackSave:
    for attempt in range(polls):
        if attempt:
            time.sleep(poll_seconds)
        resp = None
        try:
            resp = requests.get(f"{_WAYBACK_HOST}/save/status/{job_id}", timeout=min(timeout, 15))
            data = resp.json() if resp.status_code == 200 else {}
        except Exception:
            log.warning("Couldn't read Wayback save job %s", job_id, exc_info=True)
            data = {}
        finally:
            if resp is not None:
                resp.close()
        state = str(data.get('status') or '')
        if state == 'success' and data.get('timestamp'):
            target = data.get('original_url') or original
            return _wayback_snapshot(f"/web/{data['timestamp']}/{target}", requested_at)
        if state == 'error':
            reason = str(data.get('message') or data.get('status_ext') or 'the capture failed')
            return WaybackSave(WAYBACK_FAILED, reason=reason, job_id=job_id)
    return WaybackSave(WAYBACK_RUNNING, job_id=job_id)


def request_wayback_capture(url: str, timeout: int = 150, *, polls: int = _WAYBACK_POLLS,
                            poll_seconds: float = _WAYBACK_POLL_SECONDS) -> WaybackSave:
    """Ask the Wayback Machine for a public capture and report what really happened.

    A capture counts as saved only when one stamped at or after the request
    exists. An older copy means the archive kept the one it had.
    """
    from bookmark_organizer_pro.services.egress import wayback_egress as requests

    if not _is_safe_url(url):
        return WaybackSave(WAYBACK_FAILED, reason="that address isn't a public web page")

    requested_at = datetime.now(timezone.utc)
    resp = None
    try:
        resp = requests.get(f"{_WAYBACK_HOST}/save/{url}", timeout=timeout, headers={
            'User-Agent': 'BookmarkOrganizerPro (bookmark archival)',
        }, allow_redirects=False)
        code = resp.status_code
        location = resp.headers.get('Location') or resp.headers.get('Content-Location') or ''
        body = resp.text if code in (200, 429) else ''
    except Exception as exc:
        log.warning("Wayback save request for %s failed", url, exc_info=True)
        return WaybackSave(WAYBACK_FAILED, reason=f"the request didn't go through ({type(exc).__name__})")
    finally:
        if resp is not None:
            resp.close()

    if code in _REDIRECT_STATUSES or (code == 200 and location):
        result = _wayback_snapshot(location, requested_at) if location else WaybackSave(
            WAYBACK_FAILED, reason=f"it answered HTTP {code} without a capture address")
    elif code == 200 and (job := _WAYBACK_JOB.search(body)):
        result = _wayback_job_status(
            requests, job.group(1), url, requested_at, timeout, polls, poll_seconds)
    elif code == 429 and 'daily limit' in body.lower():
        result = WaybackSave(WAYBACK_LIMITED, reason="this address has reached the archive's daily capture limit")
    elif code == 429 or code >= 500:
        result = WaybackSave(WAYBACK_BUSY, reason=f"it answered HTTP {code}")
    else:
        result = WaybackSave(WAYBACK_FAILED, reason=f"it answered HTTP {code} without a capture")
    if not result.captured and result.status != WAYBACK_RUNNING:
        log.warning("Wayback didn't save %s: %s (%s)", url, result.reason, result.status)
    return result


def wayback_save(url: str, timeout: int = 150) -> Optional[str]:
    """Submit a URL to the Wayback Machine for archival.

    Returns the archive URL once a capture exists, or None otherwise.
    """
    result = request_wayback_capture(url, timeout=timeout)
    return result.snapshot_url if result.captured else None
