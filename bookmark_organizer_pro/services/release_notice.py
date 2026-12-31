"""An optional "a new version is out" notice. Off until the user turns it on.

Applying updates stays blocked (see ``services.updates``), so this only tells
the user a newer release exists and links to it. With the setting on, the app
reads GitHub's latest-release record at most once a day. The request carries
no identifiers: a plain GET with the app's name as its User-Agent, which
GitHub requires, and no version, cookie or token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import requests

from bookmark_organizer_pro.constants import APP_VERSION, SETTINGS_FILE
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.settings_store import load_settings, update_settings

RELEASES_API = "https://api.github.com/repos/SysAdminDoc/Bookmark-Organizer-Pro/releases/latest"
RELEASES_PAGE = "https://github.com/SysAdminDoc/Bookmark-Organizer-Pro/releases"
ENABLED_SETTING = "release_notice_enabled"
CHECKED_SETTING = "release_notice_checked_at"
SHOWN_SETTING = "release_notice_shown_version"
CHECK_EVERY = timedelta(days=1)
_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "BookmarkOrganizerPro"}
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class ReleaseNotice:
    version: str
    url: str


def version_key(text: Any) -> Optional[tuple[int, int, int]]:
    """``(major, minor, patch)`` for "6.17.0" or "v6.17.0", else None."""
    match = _VERSION.fullmatch(str(text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def release_notice_enabled(settings_path: str | Path = SETTINGS_FILE) -> bool:
    try:
        return load_settings(settings_path).get(ENABLED_SETTING) is True
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        log.warning("Could not read the new version notice setting: %s", exc)
        return False


def set_release_notice_enabled(enabled: bool, settings_path: str | Path = SETTINGS_FILE) -> None:
    update_settings({ENABLED_SETTING: bool(enabled)}, settings_path)


def fetch_latest_release(get: Optional[Callable[..., Any]] = None) -> dict:
    """GitHub's record of the newest published release."""
    if get is None:
        from bookmark_organizer_pro.services.egress import public_egress

        get = public_egress.get
    response = get(RELEASES_API, headers=dict(_HEADERS), timeout=15, allow_redirects=False,
                   max_bytes=500_000)
    response.raise_for_status()
    return response.json()


def _due(checked_at: Any, now: datetime) -> bool:
    try:
        last = datetime.fromisoformat(str(checked_at))
    except (TypeError, ValueError):
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    # A stamp from the future (a clock that was wrong) doesn't hold checks off.
    return not (now - CHECK_EVERY < last <= now)


def check_for_new_release(
    *,
    current: str = APP_VERSION,
    now: Optional[datetime] = None,
    fetch: Callable[[], dict] = fetch_latest_release,
    settings_path: str | Path = SETTINGS_FILE,
) -> Optional[ReleaseNotice]:
    """The newer release to tell the user about, or None.

    Nothing is fetched while the setting is off or within a day of the last
    check. A release is announced once: the next check stays quiet about the
    same version, so dismissing the toast is the end of it.
    """
    values = load_settings(settings_path)
    if values.get(ENABLED_SETTING) is not True:
        return None
    now = now or datetime.now(timezone.utc)
    if not _due(values.get(CHECKED_SETTING), now):
        return None
    update_settings({CHECKED_SETTING: now.isoformat()}, settings_path)
    try:
        release = fetch()
    except (requests.RequestException, ValueError) as exc:
        log.info("The new version check didn't get an answer: %s", exc)
        return None
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    latest, here = version_key(release.get("tag_name")), version_key(current)
    if latest is None or here is None or latest <= here:
        return None
    version = ".".join(str(part) for part in latest)
    if values.get(SHOWN_SETTING) == version:
        return None
    url = str(release.get("html_url") or "")
    if not url.startswith(RELEASES_PAGE + "/"):
        url = RELEASES_PAGE
    update_settings({SHOWN_SETTING: version}, settings_path)
    return ReleaseNotice(version=version, url=url)
