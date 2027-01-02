"""Local accessibility contract checks for extension and Tk control surfaces."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.contract_runtime import (  # noqa: E402
    lock_foreground,
    release_log_files_under,
    unlock_foreground,
)

EXTENSION_FILES = ("popup.html", "options.html", "sidepanel.html")
INTERACTIVE_TAGS = {"button", "input", "select", "textarea"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    text: str = ""

    def attr(self, name: str) -> str:
        return self.attrs.get(name, "").strip()


class AccessibilityContractError(AssertionError):
    """Raised when a local accessibility contract check fails."""


class ContractHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[Element] = []
        self._stack: list[Element] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        attr_map = {str(name).lower(): str(value or "") for name, value in attrs}
        if any(parent.tag == "label" for parent in self._stack):
            attr_map["__wrapped_label"] = "1"
        if self._stack:
            attr_map["__parent_tag"] = self._stack[-1].tag
        element = Element(tag, attr_map)
        self.elements.append(element)
        if tag not in VOID_TAGS:
            self._stack.append(element)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        while self._stack:
            current = self._stack.pop()
            if current.tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self._stack:
            return
        text = " ".join(data.split())
        if text:
            self._stack[-1].text = f"{self._stack[-1].text} {text}".strip()


def parse_html(path: Path) -> list[Element]:
    parser = ContractHTMLParser()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser.elements


def element_id_map(elements: list[Element]) -> dict[str, Element]:
    return {element.attr("id"): element for element in elements if element.attr("id")}


def text_for_labelledby(element: Element, ids: dict[str, Element]) -> str:
    parts: list[str] = []
    for ref in element.attr("aria-labelledby").split():
        if ref in ids:
            parts.append(ids[ref].text)
    return " ".join(part for part in parts if part).strip()


def has_accessible_name(element: Element, ids: dict[str, Element], label_controls: set[str]) -> bool:
    if element.text.strip():
        return True
    if element.attr("aria-label"):
        return True
    if text_for_labelledby(element, ids):
        return True
    if element.attr("title"):
        return True
    control_id = element.attr("id")
    return bool(control_id and control_id in label_controls)


def explicit_and_wrapped_label_targets(elements: list[Element]) -> set[str]:
    targets: set[str] = set()
    for element in elements:
        if element.tag == "label":
            target = element.attr("for")
            if target:
                targets.add(target)
            continue
        if element.attr("__wrapped_label") and element.tag in {"input", "select", "textarea"} and element.attr("id"):
            targets.add(element.attr("id"))
    return targets


def check_extension_file(path: Path) -> dict[str, object]:
    elements = parse_html(path)
    ids = element_id_map(elements)
    label_controls = explicit_and_wrapped_label_targets(elements)
    failures: list[str] = []

    html = next((element for element in elements if element.tag == "html"), None)
    if not html or html.attr("lang") != "en":
        failures.append("html element must declare lang=\"en\"")

    if not any(element.tag == "main" for element in elements):
        failures.append("page must expose a main landmark")

    title = next((element for element in elements if element.tag == "title"), None)
    if not title or not title.text:
        failures.append("page must include a non-empty title")

    for element in elements:
        role = element.attr("role")
        if element.tag in INTERACTIVE_TAGS and not has_accessible_name(element, ids, label_controls):
            failures.append(f"{element.tag}#{element.attr('id') or '<no-id>'} has no accessible name")
        if role == "status" and element.attr("aria-live") not in {"polite", "assertive"}:
            failures.append(f"status region #{element.attr('id') or '<no-id>'} must declare aria-live")
        if element.attr("__parent_tag") == "ul" and element.tag != "li":
            failures.append(f"ul must contain li children, found {element.tag}")

    if path.name == "sidepanel.html":
        options = ids.get("openOptions")
        recent = ids.get("recentList")
        if not options:
            failures.append("side panel must expose an Options recovery action")
        if not recent or recent.attr("aria-busy") not in {"true", "false"}:
            failures.append("recent list must expose an aria-busy loading state")

    tablists = [element for element in elements if element.attr("role") == "tablist"]
    for tablist in tablists:
        if not has_accessible_name(tablist, ids, set()):
            failures.append("tablist must have an accessible name")

    tabs = [element for element in elements if element.attr("role") == "tab"]
    panels = [element for element in elements if element.attr("role") == "tabpanel"]
    if tabs or panels:
        tab_controls = {tab.attr("aria-controls") for tab in tabs}
        panel_ids = {panel.attr("id") for panel in panels}
        selected = [tab for tab in tabs if tab.attr("aria-selected") == "true"]
        if len(selected) != 1:
            failures.append("exactly one tab must be aria-selected=true")
        if tab_controls != panel_ids:
            failures.append("tab aria-controls values must match tabpanel ids")
        for panel in panels:
            label_id = panel.attr("aria-labelledby")
            if label_id not in ids:
                failures.append(f"tabpanel #{panel.attr('id')} must reference an existing tab")

    if failures:
        raise AccessibilityContractError(f"{path.name} accessibility failures: " + "; ".join(failures))
    return {"file": path.name, "elements": len(elements), "interactive": sum(1 for e in elements if e.tag in INTERACTIVE_TAGS)}


def check_extension_css(path: Path) -> dict[str, object]:
    css = path.read_text(encoding="utf-8")
    failures = []
    if "@media (prefers-reduced-motion: reduce)" not in css:
        failures.append("extension CSS must respect reduced motion")
    # Read the desktop palette rather than repeating its hex values here, so a
    # palette change can't leave this check guarding the old colors.
    from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES

    studio = BUILT_IN_THEMES["github_dark"].colors
    if f"--bg: {studio.bg_primary}" not in css or f"--accent: {studio.accent_primary}" not in css:
        failures.append("extension dark tokens must match Studio Dark")
    if failures:
        raise AccessibilityContractError(f"{path.name} accessibility failures: " + "; ".join(failures))
    return {"file": path.name, "reduced_motion": True, "studio_tokens": True}


@contextlib.contextmanager
def _isolated_data_dir():
    """Point BOOKMARK_DATA_DIR at a throwaway folder, then put the old value back.

    Left on the deleted folder, every later caller in the same process saw a
    data folder that no longer existed. In the test suite that was every class
    that saves and restores the variable, and the files ingest had already
    written were refused as outside app data.
    """
    previous = os.environ.get("BOOKMARK_DATA_DIR")
    with tempfile.TemporaryDirectory(prefix="bop-a11y-data-", ignore_cleanup_errors=True) as data_dir:
        os.environ["BOOKMARK_DATA_DIR"] = data_dir
        try:
            yield data_dir
        finally:
            if previous is None:
                os.environ.pop("BOOKMARK_DATA_DIR", None)
            else:
                os.environ["BOOKMARK_DATA_DIR"] = previous
            release_log_files_under(data_dir)


def check_tk_interactions() -> dict[str, object]:
    import tkinter as tk

    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    # The app is imported inside the throwaway folder, so a standalone run
    # never binds the real data folder.
    with _isolated_data_dir():
        from bookmark_organizer_pro.ui.tk_interactions import make_keyboard_activatable
        from bookmark_organizer_pro.ui.treeview import BookmarkListWidget, SortableTreeview
        from bookmark_organizer_pro.ui.widget_controls import ModernButton

        # Tk activates the window when it maps it. Locked, it can't take the
        # foreground from the user, so it may never hold the system focus and
        # focus_get() can be None. The checks read focus_lastfor(), the control
        # Tk gives focus to whenever the window is active.
        lock_foreground()
        root = tk.Tk()
        root.geometry("520x220+32000+32000")
        root.title("Bookmark Organizer Pro Accessibility Smoke")
        root.update()
        # Tk hands a process's first window its focus as it maps, but not a
        # window made after an earlier one ran update(), as the test suite's
        # canvas list does. Without Tk's focus the generated keys below are
        # dropped, so claim it. The lock keeps the window behind the user's.
        root.focus_force()
        root.update()
        activations: list[str] = []
        try:
            label = tk.Label(root, text="Clear")
            label.pack(padx=8, pady=8)
            make_keyboard_activatable(label, lambda: activations.append("label"))
            root.update()
            if label.cget("takefocus") not in {1, "1"}:
                raise AccessibilityContractError("make_keyboard_activatable must set takefocus=1")
            if getattr(label, "_bop_accessible_name", "") != "Clear":
                raise AccessibilityContractError("custom controls must expose an accessible name")
            for sequence in ("<Return>", "<KP_Enter>", "<space>"):
                if not label.bind(sequence):
                    raise AccessibilityContractError(f"keyboard activatable label missing {sequence} binding")
            label.focus_set()
            label.event_generate("<Return>")
            root.update()
            if activations != ["label"] or root.focus_lastfor() is not label:
                raise AccessibilityContractError("activation must invoke once and restore visible focus")

            button_hits: list[str] = []
            button = ModernButton(root, text="Run", command=lambda: button_hits.append("button"))
            button.pack()
            root.update()
            if button.cget("takefocus") not in {1, "1"}:
                raise AccessibilityContractError("ModernButton must be focusable")
            for sequence in ("<Return>", "<KP_Enter>", "<space>"):
                if not button.bind(sequence):
                    raise AccessibilityContractError(f"ModernButton missing {sequence} binding")
            button.set_state("disabled")
            root.update()
            if button.cget("takefocus") not in {0, "0"}:
                raise AccessibilityContractError("disabled ModernButton must leave the tab order")
            button.set_state("normal")

            table = BookmarkListWidget(
                root,
                columns=("title", "saved", "favorite"),
                accessible_mode=True,
                show="tree headings",
                selectmode="extended",
            )
            if not isinstance(table, SortableTreeview):
                raise AccessibilityContractError("accessible mode must use a native ttk.Treeview")
            table.heading("#0", text="Site")
            table.heading("title", text="Title")
            table.heading("saved", text="Saved")
            table.heading("favorite", text="Pinned")
            table.set_bookmark_rows([
                {
                    "iid": "2",
                    "text": "example.com",
                    "values": ("Older", "Jan 01\n2026", "No"),
                    "sort_values": {
                        "#0": "example.com",
                        "title": "Older",
                        "saved": datetime(2026, 1, 1),
                        "favorite": False,
                    },
                },
                {
                    "iid": "10",
                    "text": "python.org",
                    "values": ("Newer", "Jan 02\n2026", "Yes"),
                    "sort_values": {
                        "#0": "python.org",
                        "title": "Newer",
                        "saved": datetime(2026, 1, 2),
                        "favorite": True,
                    },
                },
            ])
            table.set_semantic_state("ready", "2 bookmarks")
            table.sort_by_column("saved")
            table.sort_by_column("saved")
            table.selection_set("10")
            snapshot = table.semantic_snapshot()
            if table.heading("title", "text") != "Title" or table.selection() != ("10",):
                raise AccessibilityContractError("native bookmark table lost header or selection semantics")
            if (
                [header["label"] for header in snapshot["headers"]]
                != ["Site", "Title", "Saved", "Pinned"]
                or snapshot["headers"][2]["sort"] != "descending"
                or [row["id"] for row in snapshot["rows"]] != ["10", "2"]
                or snapshot["rows"][0]["position"] != 1
                or snapshot["rows"][0]["set_size"] != 2
                or not snapshot["rows"][0]["selected"]
            ):
                raise AccessibilityContractError(
                    "native bookmark table lost semantic sort, position, or selection state"
                )
            action_keys = {action["keys"] for action in snapshot["actions"]}
            if action_keys != {"Enter", "Space", "Shift+F10"}:
                raise AccessibilityContractError("native bookmark table lost keyboard action metadata")
            return {
                "focusable_label": True,
                "modern_button": True,
                "native_bookmark_table": True,
                "semantic_bookmark_table": True,
            }
        finally:
            root.destroy()
            unlock_foreground()


def run_checks() -> dict[str, object]:
    extension_dir = ROOT / "browser-extension"
    return {
        "extension": [check_extension_file(extension_dir / name) for name in EXTENSION_FILES],
        "extension_css": check_extension_css(extension_dir / "popup.css"),
        "tk": check_tk_interactions(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local accessibility contract checks.")
    parser.parse_args(argv)
    try:
        print(json.dumps(run_checks(), indent=2))
        return 0
    except AccessibilityContractError as exc:
        print(f"accessibility contract failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
