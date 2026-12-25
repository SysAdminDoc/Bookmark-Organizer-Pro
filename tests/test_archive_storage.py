"""Saved copies can be measured, cleaned up and put back from the desktop."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from bookmark_organizer_pro.services import archive_storage, snapshot
from bookmark_organizer_pro.services.job_ledger import JobLedger
from bookmark_organizer_pro.services.snapshot import SnapshotArchiver, SnapshotFailureStore
from bookmark_organizer_pro.services.snapshot_history import SnapshotHistoryStore
from bookmark_organizer_pro.ui import archive_storage as workspace
from bookmark_organizer_pro.ui.foundation import contrast_ratio
from tests.fake_tk import (
    FakeRoot,
    language,
    overflowing_buttons,
    shown_text,
    tab_order,
    text_colors,
    themed,
)
from tests.test_recovery_bundle import _make_bookmark_manager

PICTURE = b"data:image/png;base64," + base64.b64encode(b"\x89PNG" + b"p" * 60_000)
HEAVY = b'<html><body><p>Read me</p><img alt="A chart" src="' + PICTURE + b'"></body></html>'
PLAIN = b"<html><body>" + b"<p>Only words</p>" * 200 + b"</body></html>"
PDF = b"%PDF-1.7\n" + b"0" * 5_000 + b"\n%%EOF"


class _InlineThread:
    """Runs the work where it is started, so a test needs no waiting."""

    def __init__(self, target, **_options):
        self.start = target


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Three saved pages, the first one captured twice, and a stand-in web."""
    root = tmp_path / "library"
    root.mkdir()
    web = {}

    def _snapshot_monolith(self, url, out_path):
        if url not in web:
            return False, "the site did not answer"
        payload = web[url]
        path = out_path.with_suffix(".pdf") if payload is PDF else out_path
        path.write_bytes(payload)
        return True, str(path)

    def missing(self, _url, _out_path):
        return False, "not installed"

    monkeypatch.setattr(SnapshotArchiver, "_snapshot_monolith", _snapshot_monolith)
    for name in ("_snapshot_singlefile", "_snapshot_playwright", "_snapshot_python"):
        backend = lambda self, url, out, missing=missing: missing(self, url, out)  # noqa: E731
        backend.__name__ = name
        monkeypatch.setattr(SnapshotArchiver, name, backend)
    monkeypatch.setattr(
        snapshot.SnapshotEgressPolicy, "check_url", staticmethod(lambda _url: (True, "")),
    )
    manager = _make_bookmark_manager(root)
    archiver = SnapshotArchiver(
        root / "snapshots", SnapshotFailureStore(root / "snapshot_failures.json"),
        job_ledger=JobLedger(root / "job_ledger.json"),
    )
    for name, payload in (("heavy", HEAVY), ("plain", PLAIN), ("paper", PDF)):
        url = f"https://example.com/{name}"
        web[url] = payload
        bookmark = manager.add_bookmark_clean(url=url, title=name.title())
        for _capture in range(2 if name == "heavy" else 1):
            assert archiver.snapshot(bookmark)[0]
        text = root / "extracted" / f"{bookmark.id}.txt"
        text.parent.mkdir(exist_ok=True)
        text.write_text(f"The words of {name}", encoding="utf-8")
        bookmark.extracted_text_path = str(text)
        manager.update_bookmark(bookmark)
    ids = {item.title: item.id for item in manager.get_all_bookmarks()}
    # What reached the disk. Saving a page changes it, so the sizes differ from the web's.
    sizes = {
        name: Path(manager.get_bookmark(number).snapshot_path).stat().st_size
        for name, number in ids.items()
    }
    return SimpleNamespace(root=root, manager=manager, web=web, ids=ids, sizes=sizes)


def _files(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in ("snapshots", "extracted") for path in (root / folder).rglob("*")
        if path.is_file()
    }


def _open(library, monkeypatch, package_dir=None, **display):
    monkeypatch.setattr(workspace, "threading", SimpleNamespace(Thread=_InlineThread))
    seen = SimpleNamespace(changes=0)

    def changed():
        seen.changes += 1

    return workspace.ArchiveStorageDialog(
        FakeRoot(**display), library.manager,
        package_dir=package_dir or library.root / "backups" / "archive",
        save_package_dir=lambda _folder: None,
        post_to_ui=lambda callback: callback(), on_change=changed,
    ), seen


def test_removed_copies_are_previewed_packed_and_can_be_put_back(library, monkeypatch):
    dialog, seen = _open(library, monkeypatch)
    heavy, paper, sizes = library.ids["Heavy"], library.ids["Paper"], library.sizes
    assert dialog.tree.get_children("")[0] == str(heavy)
    report = archive_storage.measure_archive(library.manager)
    assert [item.total_bytes for item in report.captures] == [
        3 * sizes["Heavy"], 2 * sizes["Paper"], 2 * sizes["Plain"],
    ]
    assert (report.median_bytes, report.p95_bytes) == (
        2 * sizes["Paper"], 3 * sizes["Heavy"],
    )
    assert (report.unverified, report.other_bytes) == (0, 0)
    assert "By type: Web page 2" in dialog.breakdown.cget("text")
    assert dialog.remove_button.state == "disabled"

    before = _files(library.root)
    dialog.tree.selection_set((str(heavy), str(paper)))
    dialog._selection_changed()
    assert dialog.preview.cget("text").startswith("Removing 2 saved copies frees ")
    freed = dialog._removal.freed_bytes
    assert freed >= 3 * sizes["Heavy"] + 2 * sizes["Paper"]
    assert _files(library.root) == before

    dialog.remove_button.command()
    left = _files(library.root)
    assert sum(map(len, before.values())) - sum(map(len, left.values())) == freed
    assert {name for name in before if name.startswith("extracted/")} <= set(left)
    removed = library.manager.get_bookmark(heavy)
    assert (removed.snapshot_path, removed.snapshot_size) == ("", 0)
    assert removed.extracted_text_path
    history = SnapshotHistoryStore(library.root / "snapshots")
    assert history.list_versions(heavy) == []
    assert seen.changes == 1 and "Recovery package: " in dialog.status.cget("text")

    dialog.undo_button.command()
    assert _files(library.root) == before
    back = library.manager.get_bookmark(heavy)
    assert SnapshotArchiver(library.root / "snapshots").has_snapshot(back)
    assert len(history.list_versions(heavy)) == 2
    assert dialog.undo_button.state == "disabled"

    # A file outside the library couldn't be put back, so that copy is left out.
    elsewhere = library.root.parent / "elsewhere.txt"
    elsewhere.write_text("kept somewhere else", encoding="utf-8")
    library.manager.update_bookmark(paper, extracted_text_path=str(elsewhere))
    dialog._select_all()
    assert paper not in dialog._removal.bookmark_ids and heavy in dialog._removal.bookmark_ids
    assert "1 selected copy stays." in dialog.preview.cget("text")


def test_a_recapture_drops_media_and_older_versions_and_keeps_what_it_cannot_fetch(
    library, monkeypatch,
):
    heavy, plain = library.ids["Heavy"], library.ids["Plain"]
    dialog, _seen = _open(library, monkeypatch)
    before = _files(library.root)
    dialog._select_all()
    assert dialog._recapture.bookmark_ids == (heavy,)
    expected = dialog._recapture.freed_bytes

    page = library.web.pop("https://example.com/heavy")
    dialog.recapture_button.command()
    assert _files(library.root) == before
    assert "the site did not answer" in dialog.status.cget("text")

    library.web["https://example.com/heavy"] = page
    dialog._select_all()
    dialog.recapture_button.command()
    lean = library.manager.get_bookmark(heavy)
    saved = (library.root / "snapshots" / f"{heavy}.html").read_bytes()
    assert b"Read me" in saved and b"A chart" in saved and PICTURE not in saved
    assert lean.snapshot_size == len(saved) < 1_000
    history = SnapshotHistoryStore(library.root / "snapshots")
    assert len(history.list_versions(heavy)) == 1
    after = _files(library.root)
    gone = sum(map(len, before.values())) - sum(map(len, after.values()))
    assert abs(gone - expected) < 200  # The record beside the copy changes length.
    assert after[f"snapshots/{plain}.html"] == before[f"snapshots/{plain}.html"]

    dialog._undo()
    assert library.manager.get_bookmark(heavy).snapshot_size == library.sizes["Heavy"]
    assert len(history.list_versions(heavy)) == 3


def test_nothing_is_removed_or_restored_without_a_sound_package(library, monkeypatch):
    blocked = library.root / "not-a-folder"
    blocked.write_text("in the way", encoding="utf-8")
    dialog, seen = _open(library, monkeypatch, package_dir=blocked)
    before = _files(library.root)
    dialog._select_all()
    dialog.remove_button.command()
    assert _files(library.root) == before
    assert dialog.status.cget("text").startswith("Nothing was changed. ")
    assert seen.changes == 0

    # A package that comes back different from what went in.
    monkeypatch.setattr(archive_storage, "_hash_member", lambda *_args: "0" * 64)
    folder = library.root / "packages"
    with pytest.raises(archive_storage.ArchiveStorageError, match="Damaged file"):
        archive_storage.remove_saved_copies(library.manager, library.ids.values(), folder)
    assert _files(library.root) == before
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize(("theme", "dpi"), [("github_dark", 96), ("github_light", 192)])
def test_the_workspace_reads_in_every_theme_scale_and_language(library, monkeypatch, theme, dpi):
    with themed(theme), language("qps-ploc"):
        dialog, _seen = _open(library, monkeypatch, dpi=dpi)
        dialog._select_all()
        order = tab_order(dialog)
        assert order[0] is dialog.tree
        assert order[-1] is dialog.close_button
        assert overflowing_buttons(dialog) == []
        for text, ink, surface in text_colors(dialog):
            assert contrast_ratio(ink, surface) >= 4.5, text
        assert [text for text in shown_text(dialog) if "⟦" not in text] == []
