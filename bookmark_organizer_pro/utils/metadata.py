"""Page metadata and Wayback Machine integration.

- fetch_page_metadata(): auto-fetches title, description, favicon from live URLs
- wayback_check(): checks for existing archive.org snapshot
- wayback_save(): submits URL to Wayback Machine for archival
- wayback_original_url(): the toolbar-free address of a snapshot, for reading its text

Inspired by Linkding, Shiori, Hoarder, Linkwarden, ArchiveBox.
"""

import html as html_module
import re
import urllib.parse
from typing import Dict, Optional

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


def wayback_save(url: str, timeout: int = 30) -> Optional[str]:
    """Submit a URL to the Wayback Machine for archival.

    Returns the archive URL on success, or None on failure.
    """
    from bookmark_organizer_pro.services.egress import public_egress as requests

    if not _is_safe_url(url):
        return None

    resp = None
    try:
        save_url = f"https://web.archive.org/save/{url}"
        resp = requests.get(save_url, timeout=timeout, headers={
            'User-Agent': 'BookmarkOrganizerPro (bookmark archival)',
        }, allow_redirects=True)
        if resp.status_code in (200, 301, 302):
            location = resp.headers.get('Content-Location') or resp.headers.get('Location', '')
            if location:
                return f"https://web.archive.org{location}"
            return resp.url
    except Exception:
        pass
    finally:
        if resp is not None:
            resp.close()
    return None
