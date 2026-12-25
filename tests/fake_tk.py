"""Builds real dialogs with no window, by standing in for the Tcl interpreter.

`FakeRoot` hands tkinter an interpreter that keeps each widget's options, its
place in the layout and the rows of a table, and draws nothing. A test can then
read what a dialog would put on the screen: colors, copy, Tab order and size.
"""

from __future__ import annotations

import contextlib
import tkinter as tk
from unittest.mock import patch

from bookmark_organizer_pro import i18n
from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES
from bookmark_organizer_pro.ui import widget_runtime

# Widget classes that take keyboard focus without being told to.
_FOCUSABLE = frozenset({
    "ttk::combobox", "ttk::entry", "ttk::treeview", "ttk::checkbutton", "ttk::spinbox",
    "checkbutton", "entry", "spinbox", "text", "listbox",
})
_CHARACTER_WIDTH = 7
_LINE_HEIGHT = 15


def _options(args) -> dict:
    return {
        str(name).lstrip("-"): value for name, value in zip(args[::2], args[1::2])
    }


class FakeTcl:
    """Answers the Tcl commands the workspace dialogs send."""

    def __init__(self, *, dpi: float = 96.0, screen: tuple[int, int] = (1920, 1080)):
        self.dpi = dpi
        self.screen = screen
        self.widgets: dict[str, dict] = {".": {"class": "root", "options": {}}}
        self.styles: dict[str, dict] = {}
        self.wm: dict[tuple, tuple] = {}
        self.variables: dict[str, object] = {}
        self.commands: dict[str, object] = {}
        self.focused = ""

    # ---- what tkinter calls besides `call` ---------------------------------
    def createcommand(self, name, function):
        self.commands[name] = function

    def deletecommand(self, name):
        self.commands.pop(name, None)

    def splitlist(self, value):
        return value if isinstance(value, tuple) else tuple(str(value or "").split())

    getint = staticmethod(int)
    getdouble = staticmethod(float)
    getboolean = staticmethod(bool)

    def wantobjects(self):
        return True

    def globalsetvar(self, name, value):
        self.variables[str(name)] = value

    def globalgetvar(self, name):
        return self.variables[str(name)]

    def globalunsetvar(self, name):
        self.variables.pop(str(name), None)

    # ---- commands ----------------------------------------------------------
    def call(self, *args):
        if len(args) == 1 and isinstance(args[0], tuple):
            args = args[0]
        # Tcl ends the command at the None tkinter passes when it is only asking.
        if None in args:
            args = args[:args.index(None)]
        head, rest = str(args[0]), args[1:]
        if head in self.widgets:
            return self._widget_command(self.widgets[head], str(rest[0]), rest[1:])
        if head in {"winfo", "wm", "font", "focus", "destroy", "pack", "grid", "ttk::style"}:
            return getattr(self, f"_{head.rsplit('::', 1)[-1]}")(*rest)
        if rest and str(rest[0]).startswith(".") and head not in {"bind", "grab", "raise", "lower"}:
            self.widgets[str(rest[0])] = {
                "class": head, "options": _options(rest[1:]), "rows": [], "selection": (),
            }
        return ""

    def _widget_command(self, widget, command, args):
        rows = widget.get("rows")
        if command == "configure":
            widget["options"].update(_options(args))
            return ()
        if command == "cget":
            return widget["options"].get(str(args[0]).lstrip("-"), "")
        if command == "heading" and len(args) > 1:
            widget.setdefault("headings", {}).setdefault(str(args[0]), {}).update(_options(args[1:]))
        elif command == "column" and len(args) > 1:
            widget.setdefault("columns", {}).setdefault(str(args[0]), {}).update(_options(args[1:]))
        elif command == "children":
            return tuple(rows)
        elif command == "exists":
            return int(str(args[0]) in rows)
        elif command == "insert" and widget["class"] == "ttk::treeview":
            item = str(_options(args[2:]).get("id", f"I{len(rows)}"))
            rows.append(item)
            return item
        elif command == "delete" and widget["class"] == "ttk::treeview":
            gone = {str(item) for entry in args for item in (
                entry if isinstance(entry, (tuple, list)) else (entry,))}
            widget["rows"] = [item for item in rows if item not in gone]
            widget["selection"] = tuple(i for i in widget["selection"] if i not in gone)
        elif command == "set" and widget["class"] == "ttk::treeview":
            cells = widget.setdefault("cells", {})
            if len(args) == 3:
                cells[str(args[0]), str(args[1])] = args[2]
            return cells.get((str(args[0]), str(args[1])), "")
        elif command == "selection":
            if not args:
                return widget["selection"]
            chosen = args[1] if isinstance(args[1], (tuple, list)) else args[1:]
            widget["selection"] = tuple(str(item) for item in chosen)
        elif command == "focus":
            if args:
                widget["row_focus"] = str(args[0])
            return widget.get("row_focus", "")
        elif command == "create":
            return 1
        return ""

    def _winfo(self, what, *args):
        if what == "exists":
            return int(str(args[0]) in self.widgets)
        if what == "fpixels":
            return self.dpi
        if what in {"screenwidth", "screenheight"}:
            return self.screen[what == "screenheight"]
        if what == "reqwidth":
            return self.required_width(str(args[0]))
        if what in {"width", "height", "reqheight", "rootx", "rooty"}:
            return 1
        return ""

    def _wm(self, what, window, *args):
        if not args:
            return self.wm.get((what, window), ("",))[0]
        self.wm[(what, window)] = args
        return ""

    def _font(self, what, *args):
        if what == "metrics":
            return round(_LINE_HEIGHT * self.dpi / 96)
        if what == "measure":
            return self._text_width(args[-1])
        return ()

    def _style(self, what, *args):
        if what in {"configure", "map"} and len(args) > 1:
            self.styles.setdefault(str(args[0]), {}).setdefault(what, {}).update(_options(args[1:]))
        return ()

    def _focus(self, *args):
        if args:
            self.focused = str(args[-1])
        return self.focused

    def _destroy(self, path):
        for known in list(self.widgets):
            if known == path or known.startswith(f"{path}."):
                del self.widgets[known]
        return ""

    def _place(self, manager, args):
        if args and str(args[0]) in self.widgets:
            self.widgets[str(args[0])][manager] = _options(args[1:])
        elif len(args) > 1 and str(args[1]) in self.widgets:
            widget = self.widgets[str(args[1])]
            if args[0] in {"forget", "remove"}:
                widget.pop(manager, None)
            elif args[0] == "configure":
                widget[manager] = _options(args[2:])
            elif args[0] == "columnconfigure":
                widget.setdefault("grid_columns", {})[args[2]] = _options(args[3:])
        return ""

    def _pack(self, *args):
        return self._place("pack", args)

    def _grid(self, *args):
        return self._place("grid", args)

    # ---- size --------------------------------------------------------------
    def _text_width(self, text) -> int:
        return round(len(str(text)) * _CHARACTER_WIDTH * self.dpi / 96)

    def required_width(self, path: str) -> int:
        """What a widget asks for: its own text, or its children plus padding."""
        widget = self.widgets[path]
        text = widget["options"].get("text")
        if text:
            return self._text_width(text)
        children = [
            known for known in self.widgets
            if known.startswith(f"{path}.") and "." not in known[len(path) + 1:]
        ]
        return 24 + sum(self.required_width(child) for child in children)


class FakeRoot(tk.Misc, tk.Wm):
    """A parent for dialogs that owns a `FakeTcl` in place of a display."""

    def __init__(self, **display):
        self.tk = FakeTcl(**display)
        self.master = None
        self.children = {}
        self._w = "."
        self._windowingsystem_cached = "win32"


def descendants(widget) -> list:
    """Every widget inside this one, in the order Tab would meet them."""
    found = []
    for child in widget.children.values():
        found.append(child)
        found.extend(descendants(child))
    return found


def _record(widget) -> dict:
    return widget.tk.widgets[str(widget)]


def is_placed(widget, window) -> bool:
    """Whether a widget and everything around it is in the layout."""
    while widget is not window:
        record = _record(widget)
        if "pack" not in record and "grid" not in record:
            return False
        widget = widget.master
    return True


def tab_order(window) -> list:
    """The controls Tab reaches, first to last."""
    reached = []
    for widget in descendants(window):
        record = _record(widget)
        takes_focus = record["options"].get("takefocus", record["class"] in _FOCUSABLE)
        if takes_focus not in (0, "0", "", False) and is_placed(widget, window):
            reached.append(widget)
    return reached


def shown_text(window) -> list[str]:
    """Every label and column heading in a window that isn't blank."""
    texts = []
    for widget in descendants(window):
        record = _record(widget)
        texts.append(str(record["options"].get("text", "")))
        texts.extend(str(heading.get("text", "")) for heading in record.get("headings", {}).values())
    return [text for text in texts if text.strip()]


def text_colors(window) -> list[tuple[str, str, str]]:
    """(text, ink, surface) for every label in a window."""
    found = []
    for widget in descendants(window):
        record = _record(widget)
        options = record["options"]
        if record["class"] in {"label", "checkbutton"}:
            found.append((
                str(options.get("text", "")),
                str(options.get("fg", options.get("foreground", ""))),
                str(options.get("bg", options.get("background", ""))),
            ))
    return found


def window_size(window) -> tuple[int, int]:
    """The width and height a window asked to open at."""
    width, height = str(window.geometry()).split("+")[0].split("x")
    return int(width), int(height)


def overflowing_buttons(window) -> list[str]:
    """Labels of gridded buttons whose row is wider than the window."""
    crowded = []
    width = window_size(window)[0]
    for widget in descendants(window):
        columns = _record(widget).get("grid_columns", {})
        used = [column for column, options in columns.items() if int(options.get("weight") or 0)]
        buttons = [child for child in widget.children.values() if "grid" in _record(child)]
        if used and max(child.winfo_reqwidth() for child in buttons) * len(used) > width:
            crowded.extend(str(getattr(child, "text", child)) for child in buttons)
    return crowded


@contextlib.contextmanager
def themed(name: str):
    """Draw with one built-in theme for the length of a test."""
    colors = BUILT_IN_THEMES[name].colors
    with patch.object(widget_runtime, "_theme_provider", lambda: colors):
        yield colors


@contextlib.contextmanager
def language(code: str):
    """Use one language for the length of a test."""
    kept = ("_active_language", "_translation", "_date_style", "_system_collation")
    previous = {name: getattr(i18n, name) for name in kept}
    try:
        i18n.setup_locale(code)
        yield
    finally:
        for name, value in previous.items():
            setattr(i18n, name, value)
