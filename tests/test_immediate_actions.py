"""R-133: reversible actions run immediately instead of asking first.

The product rule is immediate action plus a toast, with an undo or safepoint
behind anything destructive. These cases pin the two halves of that: the
confirmations that were removed stay removed, and the undo each removal now
relies on actually restores what was deleted.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bookmark_organizer_pro.core import CategoryManager
from bookmark_organizer_pro.managers import BookmarkManager, TagManager
from unittest import mock

from bookmark_organizer_pro.services.organization_rules import (
    ORGANIZATION_RULES_SCHEMA,
    ORGANIZATION_RULES_VERSION,
    OrganizationRule,
    OrganizationRulesService,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "bookmark_organizer_pro"

# Errors and warnings may still stop the user. Nothing else may: success and
# "nothing to do" news goes to a toast, and actions run at once without asking.
APPROVED_MESSAGEBOX_CALLS = {"showerror", "showwarning"}


def test_no_success_box_or_confirmation_is_left():
    import ast

    found = []
    for source in sorted(PACKAGE.rglob("*.py")):
        relative = source.relative_to(PACKAGE).as_posix()
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Attribute) or node.attr in APPROVED_MESSAGEBOX_CALLS:
                continue
            owner = node.value
            owner_name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            if owner_name == "messagebox":
                found.append(f"{relative}:{node.lineno} messagebox.{node.attr}")
    assert found == []


def test_choosing_an_icon_proxy_applies_at_once_and_its_toast_undoes_it(monkeypatch):
    from bookmark_organizer_pro.app_mixins import tools
    from bookmark_organizer_pro.services.favicons import FAVICON_PROXY_NONE

    class Var:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    class Icons:
        enabled = True
        proxy_provider = FAVICON_PROXY_NONE

        def set_policy(self, policy):
            self.proxy_provider = policy.proxy_provider

        def queue_bookmarks(self, _bookmarks):
            pass

    saved, toasts = [], []
    monkeypatch.setattr(tools, "save_favicon_policy", lambda policy: saved.append(policy) or policy)
    monkeypatch.setattr(tools.ToastNotification, "show", lambda *args, **kwargs: toasts.append(kwargs))
    app = tools.ToolsActionsMixin()
    app.root = object()
    app.favicon_manager = Icons()
    app.bookmark_manager = mock.Mock(get_all_bookmarks=lambda: [])
    app._favicon_proxy_var = Var("google")
    app._set_status = lambda _message: None
    app._show_toast = lambda message, style="info": toasts.append({"message": message})

    app._save_favicon_proxy_preference()

    assert [policy.proxy_provider for policy in saved] == ["google"]
    assert app.favicon_manager.proxy_provider == "google"
    toasts[-1]["action"]()
    assert [policy.proxy_provider for policy in saved] == ["google", FAVICON_PROXY_NONE]
    assert app._favicon_proxy_var.get() == FAVICON_PROXY_NONE
    assert "action" not in toasts[-1]


def test_no_import_or_rule_flow_blocks_on_a_confirmation():
    """These four flows all have a rollback safepoint or an undo behind them."""
    for name in (
        "app_mixins/import_export.py",
        "ui/highlights_workspace.py",
        "ui/organization_rules.py",
    ):
        text = (PACKAGE / name).read_text(encoding="utf-8")
        assert "messagebox.ask" not in text, f"{name} blocks on a confirmation again"


def test_deleting_a_rule_is_immediate_and_restorable(tmp_path, monkeypatch):
    """The Delete button no longer asks, so Restore has to work."""
    monkeypatch.setattr(
        OrganizationRulesService, "RULES_FILE", tmp_path / "organization_rules.json"
    )
    monkeypatch.setattr(
        OrganizationRulesService, "LEGACY_RULES_FILE", tmp_path / "smart_tag_rules.json"
    )
    manager = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    service = OrganizationRulesService(manager)

    rule = OrganizationRule.from_dict(
        {
            "name": "Docs to Reference",
            "conditions": [{"field": "domain", "operator": "equals", "value": "docs.python.org"}],
            "actions": [{"action": "set_category", "value": "Reference"}],
        }
    )
    service.add_rule(rule)
    stored = service.list_rules()[0]

    assert service.remove_rule(stored.rule_id) is True
    assert service.list_rules() == []

    # This is exactly what `_restore_rule` does with the rule it held on to.
    service.add_rule(stored)
    restored = service.list_rules()
    assert len(restored) == 1
    assert restored[0].rule_id == stored.rule_id
    assert restored[0].name == stored.name
    assert restored[0].to_dict() == stored.to_dict()


class _StubButton:
    """The two state calls `_delete_rule` and `_restore_rule` make on a button."""

    def __init__(self):
        self.state = "disabled"
        self.focused = False

    def set_state(self, state):
        self.state = state

    def focus_set(self):
        self.focused = True


class _StubLabel:
    def __init__(self):
        self.text = ""

    def configure(self, **kwargs):
        self.text = kwargs.get("text", self.text)


def _dialog(service):
    """An OrganizationRulesDialog with only what the undo paths touch.

    Built without Tk on purpose: the standing rule is that GUI validation never
    takes over the screen, and these two methods are pure state machines over
    the service plus three widgets.
    """
    from bookmark_organizer_pro.ui.organization_rules import OrganizationRulesDialog

    dialog = OrganizationRulesDialog.__new__(OrganizationRulesDialog)
    dialog.service = service
    dialog._undo_stack = []
    dialog.restore_button = _StubButton()
    dialog.apply_button = _StubButton()
    dialog.preview_status = _StubLabel()
    dialog.preview = None
    dialog._refresh_rules = lambda: None
    dialog._selected_rule = lambda: None
    return dialog


def _rule(name, value="Reference"):
    return OrganizationRule.from_dict(
        {
            "name": name,
            "conditions": [{"field": "domain", "operator": "equals", "value": f"{name.lower()}.example"}],
            "actions": [{"action": "set_category", "value": value}],
        }
    )


def _service(tmp_path, monkeypatch):
    monkeypatch.setattr(
        OrganizationRulesService, "RULES_FILE", tmp_path / "organization_rules.json"
    )
    monkeypatch.setattr(
        OrganizationRulesService, "LEGACY_RULES_FILE", tmp_path / "smart_tag_rules.json"
    )
    manager = BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )
    return OrganizationRulesService(manager)


def test_a_second_delete_does_not_throw_the_first_one_away(tmp_path, monkeypatch):
    """The undo was one slot, so deleting A then B lost A for good while the
    status line still said a restore was available."""
    service = _service(tmp_path, monkeypatch)
    for name in ("Alpha", "Beta", "Gamma"):
        service.add_rule(_rule(name))
    dialog = _dialog(service)

    for name in ("Alpha", "Beta"):
        target = next(r for r in service.list_rules() if r.name == name)
        dialog._selected_rule = lambda target=target: target
        dialog._delete_rule()

    assert [r.name for r in service.list_rules()] == ["Gamma"]
    dialog._restore_rule()
    dialog._restore_rule()
    # Both come back, and each lands where it was rather than on the end.
    assert [r.name for r in service.list_rules()] == ["Alpha", "Beta", "Gamma"]
    assert dialog.restore_button.state == "disabled"


def test_a_refused_restore_keeps_the_rule_it_could_not_put_back(tmp_path, monkeypatch):
    """The held rule used to be cleared before the service accepted it, so a
    restore refused at the rule ceiling threw the rule away for good."""
    service = _service(tmp_path, monkeypatch)
    service.add_rule(_rule("Alpha"))
    dialog = _dialog(service)
    dialog._selected_rule = lambda: service.list_rules()[0]
    dialog._delete_rule()

    errors = []
    with mock.patch(
        "bookmark_organizer_pro.ui.organization_rules.messagebox.showerror",
        side_effect=lambda *a, **k: errors.append(a),
    ), mock.patch.object(
        OrganizationRulesService, "restore_rules", side_effect=ValueError("no room")
    ):
        dialog._restore_rule()

    assert errors, "the user was not told the restore failed"
    assert dialog.restore_button.state == "normal"
    assert len(dialog._undo_stack) == 1

    dialog._restore_rule()
    assert [r.name for r in service.list_rules()] == ["Alpha"]


def test_restore_refuses_rather_than_overwriting_a_rule_that_took_the_name(
    tmp_path, monkeypatch
):
    """`add_rule` upserts on id **or** name, so undoing a delete through it
    could silently replace a different rule that had taken the name."""
    service = _service(tmp_path, monkeypatch)
    service.add_rule(_rule("Alpha", value="Reference"))
    dialog = _dialog(service)
    dialog._selected_rule = lambda: service.list_rules()[0]
    dialog._delete_rule()

    service.add_rule(_rule("Alpha", value="Development"))

    errors = []
    with mock.patch(
        "bookmark_organizer_pro.ui.organization_rules.messagebox.showerror",
        side_effect=lambda *a, **k: errors.append(a),
    ):
        dialog._restore_rule()

    assert errors, "the user was not told why nothing was restored"
    surviving = service.list_rules()
    assert len(surviving) == 1
    action = surviving[0].actions[0]
    value = action["value"] if isinstance(action, dict) else action.value
    assert value == "Development", "the newer rule was clobbered"


def test_a_replace_import_can_be_put_back(tmp_path, monkeypatch):
    """Replacing discards every rule at once and nothing else undoes that."""
    import json

    service = _service(tmp_path, monkeypatch)
    for name in ("Alpha", "Beta"):
        service.add_rule(_rule(name))
    before = [r.name for r in service.list_rules()]

    source = tmp_path / "incoming.json"
    source.write_text(
        json.dumps(
            {
                "schema": ORGANIZATION_RULES_SCHEMA,
                "schema_version": ORGANIZATION_RULES_VERSION,
                "rules": [_rule("Imported").to_dict()],
            }
        ),
        encoding="utf-8",
    )

    previous = service.list_rules()
    service.import_rules(source, replace=True)
    assert [r.name for r in service.list_rules()] == ["Imported"]

    dialog = _dialog(service)
    dialog._push_undo(("all", previous))
    dialog._restore_rule()
    assert [r.name for r in service.list_rules()] == before


def test_the_import_preflight_reports_instead_of_asking():
    source = (PACKAGE / "app_mixins/import_export.py").read_text(encoding="utf-8")
    assert "_confirm_import_preflight" not in source
    assert "def _report_import_preflight(self, label, preflight) -> None:" in source
    # The result summary is where the rollback lives, so it has to stay.
    assert "_show_import_result_summary" in source
    assert 'text=_("Roll Back")' in source


def test_highlight_deletes_stack_so_a_second_one_keeps_the_first():
    """Deleting is immediate now, so the undo has to survive a second delete.
    One slot meant batch two silently replaced batch one while the status line
    still said undo was available."""
    from bookmark_organizer_pro.ui.highlights_workspace import HighlightsWorkspaceDialog

    class _Workspace:
        def __init__(self):
            self.live = {"a", "b", "c", "d"}

        def delete_many(self, ids):
            removed = tuple(i for i in ids if i in self.live)
            self.live -= set(removed)
            return removed

        def restore_many(self, ids):
            self.live |= set(ids)
            return len(ids)

    dialog = HighlightsWorkspaceDialog.__new__(HighlightsWorkspaceDialog)
    dialog.workspace = _Workspace()
    dialog._deleted_batches = []
    dialog.page = None
    dialog.status = _StubLabel()
    dialog.undo_button = _StubButton()
    dialog._refresh = lambda **kwargs: None

    class _Record:
        def __init__(self, ident):
            self.id = ident

    dialog._selected_records = lambda: [_Record("a"), _Record("b")]
    dialog._delete_selected()
    dialog._selected_records = lambda: [_Record("c")]
    dialog._delete_selected()
    assert dialog.workspace.live == {"d"}
    assert len(dialog._deleted_batches) == 2

    dialog._undo_delete()
    assert dialog.workspace.live == {"c", "d"}
    assert "earlier batch can still be restored" in dialog.status.text
    dialog._undo_delete()
    assert dialog.workspace.live == {"a", "b", "c", "d"}
    assert dialog._deleted_batches == []


def test_highlights_workspace_copies_a_public_link_and_reports_an_import():
    from bookmark_organizer_pro.services.reader_annotations import AnnotationImportResult
    from bookmark_organizer_pro.ui.highlights_workspace import HighlightsWorkspaceDialog

    dialog = HighlightsWorkspaceDialog.__new__(HighlightsWorkspaceDialog)
    dialog.status = _StubLabel()
    dialog.import_button = _StubButton()
    clipboard = []
    dialog.clipboard_clear = clipboard.clear
    dialog.clipboard_append = clipboard.append
    dialog._refresh = lambda **kwargs: None

    class _Record:
        public_link = "https://example.com/#:~:text=passage"

    dialog._selected_records = lambda: [_Record()]
    dialog._copy_link()
    assert clipboard == [_Record.public_link]

    dialog._finish_import(
        AnnotationImportResult(
            total=3, imported=1, already_present=1,
            unmatched_urls=("https://example.net/",),
        ),
        "",
    )
    assert dialog.status.text == (
        "Imported 1 highlight. 1 was already here. "
        "1 page is not in your library. The log has the list."
    )
    dialog._finish_import(None, "unsupported annotation export schema")
    assert "unsupported annotation export schema" in dialog.status.text


# ── R-212: no window-level accelerators ──────────────────────────────────────
#
# A binding on a window fires in every child, text boxes included, so the old
# root Ctrl+A then Delete in the search box trashed every visible bookmark. The
# product answers only to Tab, Enter, Escape and the arrow keys at that level.

WINDOW_NAMES = {"root", "dialog", "dlg", "win", "window", "form", "preview_window", "top", "toplevel", "popup"}
WINDOW_KEYS_ALLOWED = {
    "Escape", "Return", "KP_Enter", "Tab", "Shift-Tab", "ISO_Left_Tab",
    "Up", "Down", "Left", "Right", "Prior", "Next", "Home", "End",
}
NON_KEY_EVENTS = {
    "Button", "ButtonPress", "ButtonRelease", "Motion", "MouseWheel", "Enter",
    "Leave", "Configure", "FocusIn", "FocusOut", "Destroy", "Map", "Unmap",
    "Visibility", "Expose", "Activate", "Deactivate",
}


def _is_key_sequence(sequence: str) -> bool:
    if sequence.startswith("<<"):
        return False
    parts = sequence.strip("<>").split("-")
    if any(part in NON_KEY_EVENTS for part in parts):
        return False
    return not parts[-1].isdigit()


def _window_receiver(func, in_window_class: bool) -> bool:
    import ast

    if func.attr in {"bind_all", "bind_class"}:
        return True
    target = func.value
    if isinstance(target, ast.Name):
        return (target.id == "self" and in_window_class) or target.id in WINDOW_NAMES
    return isinstance(target, ast.Attribute) and target.attr == "root"


def _window_classes(trees) -> set:
    """Class names that are a Toplevel, directly or through another class here."""
    import ast

    bases = {}
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases[node.name] = {ast.unparse(base).rsplit(".", 1)[-1] for base in node.bases}
    windows = {"Toplevel"}
    while True:
        grown = windows | {name for name, parents in bases.items() if parents & windows}
        if grown == windows:
            return windows
        windows = grown


def _window_key_bindings():
    import ast

    sources = sorted(PACKAGE.rglob("*.py"))
    trees = [ast.parse(source.read_text(encoding="utf-8")) for source in sources]
    windows = _window_classes(trees)
    found = []

    def visit(node, path, in_window_class):
        if isinstance(node, ast.ClassDef):
            in_window_class = node.name in windows
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"bind", "bind_all", "bind_class"}
        ):
            index = 1 if node.func.attr == "bind_class" else 0
            if len(node.args) > index and isinstance(node.args[index], ast.Constant):
                sequence = node.args[index].value
                if (
                    isinstance(sequence, str)
                    and _is_key_sequence(sequence)
                    and _window_receiver(node.func, in_window_class)
                ):
                    found.append((path, node.lineno, sequence))
        for child in ast.iter_child_nodes(node):
            visit(child, path, in_window_class)

    for source, tree in zip(sources, trees):
        visit(tree, source.relative_to(PACKAGE).as_posix(), False)
    return found


def test_no_window_level_key_binding_beyond_escape_and_navigation():
    offenders = [
        (path, line, sequence)
        for path, line, sequence in _window_key_bindings()
        if sequence.strip("<>") not in WINDOW_KEYS_ALLOWED
    ]
    assert offenders == [], f"window-level accelerators: {offenders}"
    root_keys = {
        sequence for path, _line, sequence in _window_key_bindings() if path == "app.py"
    }
    assert root_keys == {"<Escape>"}
    # The detector itself must see the shape that caused the bug.
    import ast

    call = ast.parse('self.root.bind("<Control-a>", f)').body[0].value
    assert _window_receiver(call.func, False) and _is_key_sequence("<Control-a>")
    assert "ReaderViewDialog" in _window_classes(
        [ast.parse((PACKAGE / "ui/reader_view.py").read_text(encoding="utf-8"))]
    )
    assert not _is_key_sequence("<Control-MouseWheel>")
    assert not _is_key_sequence("<Double-1>")


def test_menus_print_no_accelerator_text_and_manifests_suggest_no_key():
    import json
    import re

    for source in sorted(PACKAGE.rglob("*.py")):
        text = source.read_text(encoding="utf-8")
        assert "accelerator=" not in text, source
        assert not re.search(r'"Ctrl\+', text), source
    for name in ("manifest.json", "manifest.firefox.json"):
        manifest = json.loads((ROOT / "browser-extension" / name).read_text(encoding="utf-8"))
        assert manifest.get("commands", {}) == {}, name


def test_every_action_the_keys_reached_is_one_tab_stop_away(monkeypatch):
    """Undo, Redo, Select All, Refresh and the palette sit in the More menu."""
    import tkinter
    from types import SimpleNamespace

    from bookmark_organizer_pro.app_mixins.app_shell import AppShellMixin

    labels = []

    class _Menu:
        def __init__(self, *_args, **_kwargs):
            pass

        def add_command(self, label, command):
            assert callable(command)
            labels.append(label)

        def add_separator(self):
            pass

        def tk_popup(self, *_args):
            pass

    monkeypatch.setattr(tkinter, "Menu", _Menu)
    button = SimpleNamespace(winfo_rootx=lambda: 0, winfo_rooty=lambda: 0, winfo_height=lambda: 20)
    app = SimpleNamespace(root=None, more_btn=button)
    for name in (
        "_undo", "_redo", "_select_all_bookmarks", "_refresh_all", "_show_command_palette",
        "_show_export_dialog", "_show_right_rail_assistant", "_show_ai_menu",
        "_show_tools_menu", "_show_settings_menu",
    ):
        setattr(app, name, lambda: None)
    AppShellMixin._show_shell_actions_menu(app)
    for label in ("Undo", "Redo", "Select All", "Refresh", "Command Palette", "Export bookmarks…"):
        assert label in labels


# ── R-234: every edit offers Undo in its toast ───────────────────────────────


def _library_manager(tmp_path):
    return BookmarkManager(
        CategoryManager(filepath=tmp_path / "categories.json"),
        TagManager(filepath=tmp_path / "tags.json"),
        filepath=tmp_path / "bookmarks.json",
    )


def _edit_harness(manager):
    from bookmark_organizer_pro.app_mixins.bookmarks import BookmarkViewMixin
    from bookmark_organizer_pro.app_mixins.lifecycle import LifecycleActionsMixin
    from bookmark_organizer_pro.app_mixins.selection import SelectionActionsMixin
    from bookmark_organizer_pro.commands import CommandStack

    class Harness(SelectionActionsMixin, LifecycleActionsMixin, BookmarkViewMixin):
        def __init__(self):
            self.bookmark_manager = manager
            self.command_stack = CommandStack()
            self.root = None
            self.selected_bookmarks = []
            self.statuses = []

        def _refresh_all(self):
            pass

        def _set_status(self, message):
            self.statuses.append(message)

    return Harness()


def test_undo_in_the_toast_puts_fifty_moved_bookmarks_back_in_one_save(tmp_path):
    from bookmark_organizer_pro.models import Bookmark

    manager = _library_manager(tmp_path)
    with manager.batch():
        for number in range(50):
            manager.add_bookmark(Bookmark(
                id=number + 1, url=f"https://example.com/{number}", title=f"Page {number}",
                category=f"Folder {number % 5}",
            ))
    before = {bm.id: bm.category for bm in manager.get_all_bookmarks()}
    app = _edit_harness(manager)
    app.selected_bookmarks = list(before)
    toasts = []

    with mock.patch(
        "bookmark_organizer_pro.app_mixins.bookmarks.ToastNotification.show",
        side_effect=lambda *args, **kwargs: toasts.append((args, kwargs)),
    ):
        app._send_to_category("Archive")
        assert {bm.category for bm in manager.get_all_bookmarks()} == {"Archive"}
        _args, toast = toasts[-1]
        assert toast["action_label"] == "Undo"

        writes = []
        original = manager._write_storage
        with mock.patch.object(
            manager, "_write_storage",
            side_effect=lambda *a, **k: writes.append(1) or original(*a, **k),
        ):
            toast["action"]()

    assert {bm.id: bm.category for bm in manager.get_all_bookmarks()} == before
    assert len(writes) == 1
    reloaded = _library_manager(tmp_path)
    assert {bm.id: bm.category for bm in reloaded.get_all_bookmarks()} == before


def test_marking_a_link_broken_sets_the_flag_and_leaves_the_notes_alone(tmp_path):
    from bookmark_organizer_pro.models import Bookmark

    manager = _library_manager(tmp_path)
    manager.add_bookmark(Bookmark(
        id=1, url="https://example.com/a", title="A", notes="My own words",
    ))
    app = _edit_harness(manager)
    app.selected_bookmarks = [1]

    with mock.patch("bookmark_organizer_pro.app_mixins.bookmarks.ToastNotification.show"):
        app._mark_as_broken()

    bookmark = manager.get_bookmark(1)
    assert bookmark.is_valid is False
    assert bookmark.notes == "My own words"


def test_undoing_a_delete_says_which_bookmark_a_live_duplicate_keeps_in_trash(tmp_path):
    from bookmark_organizer_pro.commands import DeleteBookmarksCommand
    from bookmark_organizer_pro.models import Bookmark

    manager = _library_manager(tmp_path)
    for number, url in ((1, "https://example.com/kept"), (2, "https://example.com/back")):
        manager.add_bookmark(Bookmark(id=number, url=url, title=f"Page {number}"))
    app = _edit_harness(manager)
    toasts = []
    app._show_toast = lambda message, style="info": toasts.append((style, message))
    app.command_stack.execute(DeleteBookmarksCommand(manager, [1, 2]))
    manager.add_bookmark(Bookmark(id=None, url="https://example.com/kept", title="Saved again"))

    app._undo()

    assert manager.get_bookmark(2) is not None
    assert manager.get_bookmark(1) is None
    style, message = toasts[-1]
    assert style == "warning"
    assert "Page 1" in message and "Saved again" in message and "same address" in message
    assert "other 1 bookmark is back" in message
    assert app.command_stack.can_undo() and not app.command_stack.can_redo()

    # Once the copy is gone, the same Undo finishes the step.
    manager.move_to_trash(manager.find_by_url("https://example.com/kept").id)
    app._undo()
    assert manager.get_bookmark(1) is not None
    assert not app.command_stack.can_undo()
    assert app.statuses[-1].startswith("Undid")


def test_a_failed_undo_keeps_its_step_to_try_again():
    from bookmark_organizer_pro.commands import Command, CommandStack

    class Flaky(Command):
        attempts = 0

        def execute(self):
            pass

        def undo(self):
            Flaky.attempts += 1
            if Flaky.attempts == 1:
                raise OSError("disk full")

        def description(self):
            return "flaky"

    stack = CommandStack()
    stack.execute(Flaky())
    with pytest.raises(OSError):
        stack.undo()
    assert stack.can_undo() and not stack.can_redo()
    assert stack.undo() == "flaky"
    assert not stack.can_undo() and stack.can_redo()


def test_undoing_an_assistant_run_leaves_a_later_edit_alone(tmp_path):
    from bookmark_organizer_pro.models import Bookmark
    from bookmark_organizer_pro.services.ai_snapshot import (
        create_snapshot,
        record_snapshot_result,
        restore_snapshot,
    )

    manager = _library_manager(tmp_path)
    bm = manager.add_bookmark(Bookmark(
        id=1, url="https://example.com/post", title="Original", category="Inbox", description="",
    ))
    snap_id = create_snapshot("ai_categorize", [bm])
    bm.category, bm.title = "Research", "Assistant title"
    bm.description, bm.ai_confidence, bm.ai_tags = "Assistant reasoning", 0.9, ["ml"]
    manager.save_bookmarks()
    record_snapshot_result(snap_id, [bm])

    manager.update_bookmark(bm.id, title="My own title")
    assert restore_snapshot(snap_id, manager) == 1

    restored = manager.get_bookmark(bm.id)
    assert restored.title == "My own title"
    assert restored.category == "Inbox"
    assert restored.description == ""
    assert restored.ai_confidence != 0.9
    assert restored.ai_tags == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
