"""The optional new version notice: off by default, daily at most, no identifiers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bookmark_organizer_pro.services import release_notice as notice
from bookmark_organizer_pro.services.egress import EGRESS_INVENTORY


def test_the_notice_stays_off_checks_daily_and_tells_once(tmp_path):
    settings = tmp_path / "settings.json"
    calls = []

    def fetch():
        calls.append(1)
        return {"tag_name": "v6.18.0", "draft": False, "prerelease": False,
                "html_url": f"{notice.RELEASES_PAGE}/tag/v6.18.0"}

    start = datetime(2027, 1, 2, 9, tzinfo=timezone.utc)

    def check(at):
        return notice.check_for_new_release(current="6.17.0", now=at, fetch=fetch, settings_path=settings)

    assert check(start) is None and calls == []

    notice.set_release_notice_enabled(True, settings)
    assert check(start) == notice.ReleaseNotice("6.18.0", f"{notice.RELEASES_PAGE}/tag/v6.18.0")
    assert check(start + timedelta(hours=23)) is None and len(calls) == 1
    # The next day's check sees the same release and stays quiet about it.
    assert check(start + timedelta(days=1, minutes=1)) is None and len(calls) == 2
    assert notice.check_for_new_release(current="6.18.0", now=start + timedelta(days=3),
                                        fetch=fetch, settings_path=settings) is None


def test_the_request_names_the_app_and_nothing_else():
    sent = {}

    def get(url, **kwargs):
        sent.update(url=url, **kwargs)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"tag_name": "v1.0.0"})

    assert notice.fetch_latest_release(get)["tag_name"] == "v1.0.0"
    assert sent["url"] == notice.RELEASES_API
    assert sent["headers"] == {"Accept": "application/vnd.github+json", "User-Agent": "BookmarkOrganizerPro"}
    entry = next(item for item in EGRESS_INVENTORY if item.key == "release_notice")
    assert (entry.trigger, entry.module) == ("opt-in", "bookmark_organizer_pro.services.release_notice")
