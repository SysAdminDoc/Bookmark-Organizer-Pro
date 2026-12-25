"""sv-ttk's palette pass must not paint over the app's own widget colours.

These tests use a real Tk interpreter because the bug lives in Tk's own
palette code (Tk 9 recolours every classic widget, Tk 8.6 only the ones still
on a default colour). The root is withdrawn before any event processing, so
Tk never maps a window.

The root is built inside the test body, not in a fixture: on Windows, a root
made during pytest's setup phase fails its first Tcl file read in the call
phase ("couldn't read file ...: No error") after pytest swaps the standard
handles between phases.
"""

import contextlib
import tkinter as tk
from tkinter import ttk

import pytest

from bookmark_organizer_pro.ui.style_manager import StyleManager
from bookmark_organizer_pro.ui.theme import ThemeColors

sv_ttk = pytest.importorskip("sv_ttk")


@contextlib.contextmanager
def hidden_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk is not available here: {exc}")
    root.withdraw()
    try:
        yield root
    finally:
        root.destroy()


def _manager_for(root) -> StyleManager:
    manager = object.__new__(StyleManager)
    manager._initialized = True
    manager.root = root
    manager.style = ttk.Style(root)
    manager._current_theme_colors = None
    manager._sv_ttk = sv_ttk
    manager._sv_ttk_enabled = False
    manager._base_theme_name = ""
    manager._base_theme_error = ""
    return manager


def check_dark_native_theme_keeps_explicit_colours(root):
    themed = tk.Frame(root, bg="#3b4252")
    label = tk.Label(themed, text="Nord", bg="#3b4252", fg="#eceff4")
    bare = tk.Frame(root)
    # Tk drops <<ThemeChanged>> for a window it hasn't created yet. The app's
    # root exists long before any theme switch, so let Tk create this one first.
    root.update_idletasks()

    manager = _manager_for(root)
    manager._apply_platform_base_theme(ThemeColors(bg_primary="#2e3440"))
    root.update_idletasks()

    assert manager.native_theme_status["base_theme"] == "sv-ttk:dark"
    assert themed.cget("bg") == "#3b4252"
    assert label.cget("bg") == "#3b4252"
    assert label.cget("fg") == "#eceff4"
    # A widget left on Tk's default still takes the sv-ttk palette, as on Tk 8.6.
    assert root.winfo_rgb(bare.cget("bg")) == root.winfo_rgb("#1c1c1c")


def test_dark_native_theme_keeps_explicit_colours_and_recolours_bare_widgets():
    with hidden_root() as root:
        check_dark_native_theme_keeps_explicit_colours(root)
