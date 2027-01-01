"""Local visual smoke checks for desktop and extension surfaces.

The script captures screenshots into a temporary output directory by default.
It intentionally avoids the user's live bookmark library by running the desktop
app against a temporary BOOKMARK_DATA_DIR unless --data-dir is supplied.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import gc
import json
import os
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.contract_runtime import (
    ScriptWatchdog,
    lock_foreground,
    release_log_files_under,
    unlock_foreground,
)

DEFAULT_OUTPUT_DIR = Path(tempfile.gettempdir()) / "bookmark-organizer-pro-visual-smoke"
DESKTOP_VIEWPORTS = (
    (1280, 720, 1.0),
    (1540, 980, 1.25),
    (1920, 1080, 1.0),
)

# The two GitHub themes are the shipped defaults; Solarized Dark is included
# because its surfaces sit closest to the AA floor, so a palette regression
# shows up there first. These three are rendered at every viewport and DPI.
DESKTOP_SMOKE_THEMES = ("github_dark", "github_light", "solarized_dark")

# R-122 checked the other nine themes as palette maths only, never as pixels.
# Each one now gets rendered once, at the scaled laptop viewport where clipping
# and overflow show up first, which is far cheaper than the full matrix.
THEME_SWEEP_VIEWPORT = (1540, 980, 1.25)

# Translations run longer than English, so every surface is rendered once more
# with expanded strings at the smallest laptop size the app supports. The second
# locale also lays out from right to left.
PSEUDO_LOCALE_VIEWPORT = (1280, 720)
PSEUDO_LOCALE = "qps-ploc"
PSEUDO_RTL_LOCALE = "qps-plocm"
EXPANDED_TEXT_MARK = "\N{MATHEMATICAL LEFT WHITE SQUARE BRACKET}"
LAYOUT_TOLERANCE = 8
DIALOG_MARGIN = 24


def theme_sweep_names() -> tuple[str, ...]:
    """Built-in themes that the deep matrix above does not already cover."""
    from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES

    return tuple(
        name for name in BUILT_IN_THEMES if name not in DESKTOP_SMOKE_THEMES
    )


@dataclass(frozen=True)
class ExtensionSurface:
    name: str
    html_file: str
    viewport: tuple[int, int]
    color_scheme: str
    expected_text: tuple[str, ...]
    click_selector: str = ""


DESKTOP_SURFACES = (
    "desktop-main-empty-dark",
    "desktop-main-list-dark",
    "desktop-search-error-dark",
    "desktop-main-list-light",
    "desktop-bookmark-editor-1280x720",
    "desktop-about-1280x720",
    "desktop-support-bundle-preview",
    "desktop-dependency-repair-1280x720",
    "desktop-assistant-settings",
    "desktop-access-credentials",
    "desktop-import-progress",
    "desktop-import-center",
    "desktop-cleanup-review",
    "desktop-read-later-queue",
    "desktop-trash-workspace-1280x720",
    "desktop-dead-links-1280x720",
    "desktop-saved-searches",
    "desktop-smart-collections-1280x720",
    "desktop-highlight-review-1280x720",
    "desktop-archive-storage-1280x720",
    "desktop-snapshot-failures-sidebar",
    "desktop-export-dialog",
    "desktop-reader-view",
    "desktop-highlights-workspace",
    "desktop-organization-rules",
    "desktop-reader-highlight-deleted",
    "desktop-reader-orphaned-highlight",
    "desktop-graph-view",
)

EXTENSION_SURFACES = (
    ExtensionSurface(
        "extension-popup-dark",
        "popup.html",
        (380, 620),
        "dark",
        ("Save Bookmark", "Category", "Read Later"),
    ),
    ExtensionSurface(
        "extension-popup-light",
        "popup.html",
        (380, 620),
        "light",
        ("Save Bookmark", "Options", "Read Later"),
    ),
    ExtensionSurface(
        "extension-options-light",
        "options.html",
        (560, 620),
        "light",
        ("Local API", "Save Settings", "Test API"),
    ),
    ExtensionSurface(
        "extension-sidepanel-recent-dark",
        "sidepanel.html",
        (430, 760),
        "dark",
        ("Recent", "Search", "Connected", "Options", "Visual QA Handbook"),
    ),
    ExtensionSurface(
        "extension-sidepanel-add-light",
        "sidepanel.html",
        (430, 760),
        "light",
        ("Add", "Read Later", "Save Bookmark"),
        click_selector='button[data-tab="add"]',
    ),
    ExtensionSurface(
        "extension-popup-200pct-dark",
        "popup.html",
        (220, 760),
        "dark",
        ("Save Bookmark", "Category", "Read Later"),
    ),
    ExtensionSurface(
        "extension-sidepanel-search-200pct-light",
        "sidepanel.html",
        (220, 760),
        "light",
        ("Search", "Enter a query to search bookmarks."),
        click_selector='button[data-tab="search"]',
    ),
)


@dataclass(frozen=True)
class CaptureResult:
    name: str
    path: Path
    width: int
    height: int


class VisualSmokeError(AssertionError):
    """Raised when a visual smoke surface fails its contract."""


_USER32 = None


def _user32():
    """The Win32 entry point every capture path goes through.

    Routed through one accessor so the offscreen contract can be tested without
    mapping a real window, which is the behaviour under test.

    Every function is declared with its real signature. ``ctypes.windll`` hands
    each Python int over as a 32-bit C int, so HWND_NOTOPMOST (-2) reached
    SetWindowPos as an invalid 64-bit handle, the move failed, and the window
    stayed where Windows first put it, on the user's screen.
    """
    global _USER32
    if _USER32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = wintypes.HWND
        rect_pointer = ctypes.POINTER(wintypes.RECT)
        signatures = {
            "GetSystemMetrics": ([ctypes.c_int], ctypes.c_int),
            "GetAncestor": ([hwnd, wintypes.UINT], hwnd),
            "GetForegroundWindow": ([], hwnd),
            "GetWindowThreadProcessId": ([hwnd, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
            "GetWindowLongW": ([hwnd, ctypes.c_int], wintypes.LONG),
            "SetWindowLongW": ([hwnd, ctypes.c_int, wintypes.LONG], wintypes.LONG),
            "SetWindowPos": (
                [hwnd, hwnd, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT],
                wintypes.BOOL,
            ),
            "ShowWindow": ([hwnd, ctypes.c_int], wintypes.BOOL),
            "IsWindowVisible": ([hwnd], wintypes.BOOL),
            "RedrawWindow": ([hwnd, ctypes.c_void_p, wintypes.HRGN, wintypes.UINT], wintypes.BOOL),
            "UpdateWindow": ([hwnd], wintypes.BOOL),
            "GetWindowRect": ([hwnd, rect_pointer], wintypes.BOOL),
            "GetClientRect": ([hwnd, rect_pointer], wintypes.BOOL),
            "ClientToScreen": ([hwnd, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
            "GetWindowDC": ([hwnd], wintypes.HDC),
            "ReleaseDC": ([hwnd, wintypes.HDC], ctypes.c_int),
            "PrintWindow": ([hwnd, wintypes.HDC, wintypes.UINT], wintypes.BOOL),
        }
        for name, (argtypes, restype) in signatures.items():
            function = getattr(user32, name)
            function.argtypes = argtypes
            function.restype = restype
        _USER32 = user32
    return _USER32


_GDI32 = None


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _gdi32():
    """GDI entry points for copying a window's own rendering, typed like _user32."""
    global _GDI32
    if _GDI32 is None:
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        signatures = {
            "CreateCompatibleDC": ([wintypes.HDC], wintypes.HDC),
            "CreateCompatibleBitmap": ([wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP),
            "SelectObject": ([wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ),
            "DeleteObject": ([wintypes.HGDIOBJ], wintypes.BOOL),
            "DeleteDC": ([wintypes.HDC], wintypes.BOOL),
            "GetDIBits": (
                [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                 ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT],
                ctypes.c_int,
            ),
        }
        for name, (argtypes, restype) in signatures.items():
            function = getattr(gdi32, name)
            function.argtypes = argtypes
            function.restype = restype
        _GDI32 = gdi32
    return _GDI32


def _print_window(hwnd: int, width: int, height: int):
    """Ask Windows for a window's own rendering, wherever the window sits.

    A screen grab (Pillow's ``ImageGrab.grab(window=...)`` included) copies
    pixels from the display, and a window parked off the desktop has none
    there, so every capture came back one flat colour. PrintWindow with
    PW_RENDERFULLCONTENT copies the window's composed surface instead, which
    exists offscreen and on a desktop nobody is looking at.
    """
    from PIL import Image

    user32 = _user32()
    gdi32 = _gdi32()
    window_dc = user32.GetWindowDC(hwnd)
    if not window_dc:
        raise VisualSmokeError(f"could not open a device context for window {hwnd} (error {_last_error()})")
    memory_dc = bitmap = previous = None
    try:
        memory_dc = gdi32.CreateCompatibleDC(window_dc)
        bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
        if not memory_dc or not bitmap:
            raise VisualSmokeError(f"could not allocate a {width}x{height} capture bitmap (error {_last_error()})")
        previous = gdi32.SelectObject(memory_dc, bitmap)
        pw_renderfullcontent = 0x00000002
        if not user32.PrintWindow(hwnd, memory_dc, pw_renderfullcontent):
            raise VisualSmokeError(f"PrintWindow failed for window {hwnd} (error {_last_error()})")
        # A negative height asks for top-down rows, the order Pillow expects.
        header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        copied = gdi32.GetDIBits(memory_dc, bitmap, 0, height, pixels, ctypes.byref(header), 0)
        if copied != height:
            raise VisualSmokeError(f"copied {copied} of {height} rows from window {hwnd} (error {_last_error()})")
        return Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "BGRX", 0, 1)
    finally:
        if previous:
            gdi32.SelectObject(memory_dc, previous)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory_dc:
            gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(hwnd, window_dc)


def _last_error() -> object:
    """The calling thread's last Win32 error, or '?' where there is none."""
    return ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else "?"


# How far left of the virtual desktop Tk parks a window before its real size is
# known. Wider than any window the smoke opens.
_PARK_DISTANCE = 8000
_HWND_BOTTOM = 1
_DWMWA_CLOAK = 13
_DWMWA_CLOAKED = 14
_DWMAPI = None


def _dwmapi():
    """DWM entry points for cloaking, routed like _user32 so tests can fake them."""
    global _DWMAPI
    if _DWMAPI is None:
        dwmapi = ctypes.WinDLL("dwmapi")
        for name in ("DwmSetWindowAttribute", "DwmGetWindowAttribute"):
            function = getattr(dwmapi, name)
            function.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            # A plain long, so a failure comes back as a value to report.
            function.restype = ctypes.c_long
        dwmapi.DwmFlush.argtypes = []
        dwmapi.DwmFlush.restype = ctypes.c_long
        _DWMAPI = dwmapi
    return _DWMAPI


def _window_is_cloaked(hwnd: int) -> bool:
    if os.name != "nt":
        return False
    state = wintypes.DWORD(0)
    result = _dwmapi().DwmGetWindowAttribute(
        hwnd, _DWMWA_CLOAKED, ctypes.byref(state), ctypes.sizeof(state)
    )
    return result == 0 and state.value != 0


def _cloak(hwnd: int) -> None:
    """Hide a window from view while DWM keeps composing it, or fail the run."""
    hide = wintypes.BOOL(True)
    result = _dwmapi().DwmSetWindowAttribute(hwnd, _DWMWA_CLOAK, ctypes.byref(hide), ctypes.sizeof(hide))
    if result != 0 or not _window_is_cloaked(hwnd):
        raise VisualSmokeError(
            f"could not cloak capture window {hwnd} (HRESULT {result & 0xFFFFFFFF:#010x}); "
            "it stays off the desktop, where it can't be captured correctly"
        )


def _rect_is_offscreen(rect: tuple[int, int, int, int], bounds: tuple[int, int, int, int]) -> bool:
    """Whether a window rectangle lies wholly outside the visible desktop."""
    left, top, right, bottom = rect
    desk_left, desk_top, desk_width, desk_height = bounds
    return (
        right <= desk_left
        or left >= desk_left + desk_width
        or bottom <= desk_top
        or top >= desk_top + desk_height
    )


def _background_position(
    virtual_desktop: tuple[int, int, int, int], width: int, height: int
) -> tuple[int, int]:
    """Place a capture window completely left of the virtual desktop."""
    left, top, _desktop_width, desktop_height = virtual_desktop
    return left - max(1, width) - 128, top + max(0, (desktop_height - height) // 2)


def _virtual_desktop_bounds() -> tuple[int, int, int, int]:
    if os.name != "nt":
        return (0, 0, 1920, 1080)
    user32 = _user32()
    return (
        user32.GetSystemMetrics(76),
        user32.GetSystemMetrics(77),
        user32.GetSystemMetrics(78),
        user32.GetSystemMetrics(79),
    )


def _get_toplevel_hwnd(window) -> int:
    """Resolve Tk's client handle to the native top-level window handle."""
    window.update_idletasks()
    hwnd = int(window.winfo_id())
    if os.name == "nt":
        hwnd = int(_user32().GetAncestor(hwnd, 2) or 0) or hwnd
    return hwnd


def _apply_theme(theme_manager, theme_name: str) -> None:
    """Switch themes, refusing to capture the previous one by accident.

    ThemeManager.set_theme returns False for a name it does not know and leaves
    the previous theme rendered. Dropping that result means a capture can pass
    while showing the wrong palette, which is the failure this smoke exists to
    catch, so both the return value and the resulting active theme are checked.
    """
    applied = theme_manager.set_theme(theme_name)
    active = getattr(getattr(theme_manager, "current_theme", None), "name", "")
    if not applied or (active and active != theme_name):
        raise VisualSmokeError(
            f"theme {theme_name!r} could not be applied; "
            f"active theme is {active or 'unknown'!r}"
        )


def _display_is_virtual() -> bool:
    """Whether a non-Windows run is pointed at a display nobody can see.

    Xvfb and Xvnc are conventionally given a high display number by the CI and
    container recipes that start them, and a real seat is :0. That is a
    convention rather than a guarantee, so an operator who knows better can say
    so outright with XVFB_DISPLAY or BOP_VISUAL_SMOKE_VIRTUAL_DISPLAY.
    """
    if os.environ.get("BOP_VISUAL_SMOKE_VIRTUAL_DISPLAY") == "1":
        return True
    display = os.environ.get("DISPLAY", "")
    if not display:
        return False
    if display == os.environ.get("XVFB_DISPLAY"):
        return True
    number = display.partition(":")[2].partition(".")[0]
    return number.isdigit() and int(number) >= 10


def _prepare_background_window(window) -> int:
    """Get a Windows Tk window painted and ready to capture without anyone seeing it.

    Captured while parked off the desktop, Tk's labels and buttons come through
    but frame backgrounds don't, so every theme reads as bare black (measured
    on 3.12 with Tk 8.6 and 3.14 with Tk 9 on 2026-12-25). The same window
    cloaked and on the desktop captures correctly. DWM keeps composing a
    cloaked window but never shows it, which is how virtual desktops hide
    windows. So the window is mapped off the desktop, cloaked, checked to be
    cloaked, and only then moved onto the desktop at the bottom of the z-order.
    A window that can't be cloaked stays off the desktop and fails the run.
    """
    if os.name != "nt":
        # There is no repositioning here and the offscreen and focus assertions
        # below are Windows-only, so on any other platform this maps a window
        # onto whatever display is attached. That is the one thing this helper
        # exists to prevent, so it runs only against a display nobody is
        # looking at, and says so instead of guessing.
        if not _display_is_virtual():
            raise VisualSmokeError(
                "the offscreen capture contract is only enforced on Windows; "
                "run this under a virtual display (Xvfb, or DISPLAY set to one) "
                "so captures cannot appear on a screen someone is using"
            )
        window.deiconify()
        window.update_idletasks()
        return _get_toplevel_hwnd(window)

    user32 = _user32()
    # Tk activates a window as it maps it. A click since the last window lifts
    # the lock, so it goes back on before each one.
    lock_foreground()
    bounds = _virtual_desktop_bounds()
    # Tk keeps its own idea of where a window belongs and puts it back there
    # when it maps the window, or maps a dialog again after its owner returns.
    # Parking it through Tk first means neither can land it on the desktop
    # uncloaked. The About dialog was moved back to its centred spot this way.
    set_geometry = getattr(window, "geometry", None)
    if callable(set_geometry):
        set_geometry(f"+{bounds[0] - _PARK_DISTANCE}+{bounds[1]}")
    owner = getattr(window, "master", None)
    if owner is not None and not hasattr(owner, "wm_state"):
        owner = None
    if owner is not None:
        # The owner goes first. Tk maps a dialog whose owner is withdrawn only
        # once the owner is back, and only then creates the top-level window a
        # cloak applies to. Resolved earlier, the About dialog's handle was a
        # child window and DWM refused to cloak it.
        _prepare_background_window(owner)
    window.update_idletasks()
    client_hwnd = int(window.winfo_id())
    hwnd = _get_toplevel_hwnd(window)
    # A window that is ALREADY visible still has to be moved off the desktop.
    # Returning early here left every surface that maps itself before this
    # helper runs sitting on the user's screen, which is the one thing the
    # capture design exists to prevent.
    min_width, min_height = window.minsize()
    width = max(window.winfo_width(), window.winfo_reqwidth(), min_width, 240)
    height = max(window.winfo_height(), window.winfo_reqheight(), min_height, 180)
    x, y = _background_position(bounds, width, height)
    if callable(set_geometry):
        set_geometry(f"+{x}+{y}")

    swp_nozorder = 0x0004
    swp_noactivate = 0x0010
    swp_showwindow = 0x0040

    def park(target: int) -> None:
        gwl_exstyle = -20
        ws_ex_toolwindow = 0x00000080
        ws_ex_appwindow = 0x00040000
        ws_ex_noactivate = 0x08000000
        style = int(user32.GetWindowLongW(target, gwl_exstyle))
        style = (style | ws_ex_toolwindow | ws_ex_noactivate) & ~ws_ex_appwindow
        user32.SetWindowLongW(target, gwl_exstyle, style)
        if target != client_hwnd:
            try:
                window.attributes("-topmost", False)
            except Exception:
                pass
        flags = swp_noactivate
        if target == client_hwnd:
            flags |= swp_nozorder
        if owner is None:
            flags |= swp_showwindow
        insert = _HWND_BOTTOM if target != client_hwnd else 0
        if not user32.SetWindowPos(target, insert, x, y, width, height, flags):
            raise VisualSmokeError(
                f"could not move capture window {target} offscreen (error {_last_error()})"
            )

    park(hwnd)
    user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    for _ in range(8):
        window.update_idletasks()
        window.update()
        if user32.IsWindowVisible(hwnd):
            break
        time.sleep(0.01)
    if not user32.IsWindowVisible(hwnd):
        raise VisualSmokeError("background capture window did not map")
    mapped_hwnd = _get_toplevel_hwnd(window)
    if mapped_hwnd != hwnd:
        # Tk created the window's top-level frame while mapping it. Mapped at
        # the parked spot, it is still off the desktop, and it gets the same
        # treatment before anything is cloaked or moved.
        hwnd = mapped_hwnd
        park(hwnd)
    insert_after = _HWND_BOTTOM if hwnd != client_hwnd else 0
    _cloak(hwnd)
    # The primary monitor always starts at (0, 0).
    on_desktop_flags = swp_noactivate | (swp_nozorder if hwnd == client_hwnd else 0)
    if not user32.SetWindowPos(hwnd, insert_after, 0, 0, width, height, on_desktop_flags):
        raise VisualSmokeError(
            f"could not bring cloaked capture window {hwnd} onto the desktop (error {_last_error()})"
        )
    rdw_invalidate, rdw_erase, rdw_frame = 0x0001, 0x0004, 0x0400
    rdw_allchildren, rdw_updatenow = 0x0080, 0x0100
    user32.RedrawWindow(
        hwnd, None, None,
        rdw_invalidate | rdw_erase | rdw_frame | rdw_allchildren | rdw_updatenow,
    )
    user32.UpdateWindow(hwnd)
    for _ in range(4):
        # Tk redraws from its idle queue after the repaint reaches it.
        window.update()
        time.sleep(0.02)
    _assert_window_unseen(hwnd)
    return hwnd


def _fit_for_capture(window, desired_width: int, desired_height: int, **screen):
    """Size a dialog the way the app would for the given screen, but keep it parked.

    ``apply_screen_aware_geometry`` also centres the dialog, and the next
    ``update()`` would map it there, on the user's screen, before
    ``_prepare_background_window`` got to it.
    """
    from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry

    geometry = apply_screen_aware_geometry(window, desired_width, desired_height, **screen)
    if os.name == "nt":
        x, y = _background_position(_virtual_desktop_bounds(), geometry.width, geometry.height)
        window.geometry(f"{geometry.width}x{geometry.height}+{x}+{y}")
    return geometry


def _foreground_window() -> int:
    """The window that currently has focus, or 0 off Windows."""
    if os.name != "nt":
        return 0
    return int(_user32().GetForegroundWindow() or 0)


class _ProcessEntry(ctypes.Structure):
    """PROCESSENTRY32W, one row of a Toolhelp process snapshot."""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _process_parents() -> dict[int, int]:
    """Every running process id mapped to its parent's, or {} when unreadable."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        function = getattr(kernel32, name)
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        function.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return {}
    parents: dict[int, int] = {}
    entry = _ProcessEntry()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return parents


def _window_belongs_to_this_run(hwnd: int) -> bool:
    """True when this process or one it started owns the window.

    A window whose owner can't be read counts as ours, so the focus guard
    fails closed.
    """
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    parents = _process_parents()
    if not pid.value or not parents:
        return True
    me = os.getpid()
    current, seen = int(pid.value), set()
    while current and current not in seen:
        if current == me:
            return True
        seen.add(current)
        current = parents.get(current, 0)
    return False


def _assert_foreground_unchanged(before: int) -> None:
    """Fail a run that stole focus from whoever is at the machine.

    A run takes minutes, and the person at the machine may switch windows in
    that time. Only a foreground window this run owns counts as a theft.
    """
    if os.name != "nt":
        return
    after = _foreground_window()
    if before and after != before and _window_belongs_to_this_run(after):
        raise VisualSmokeError(
            f"capture changed the foreground window from {before} to {after}; "
            "a run must not take focus from the user"
        )


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Read a window's screen rectangle.

    A failed call leaves ``rect`` zeroed, and an all-zero rectangle satisfies
    the offscreen test against any desktop whose origin is (0, 0). This guard
    exists to stop a capture appearing on the user's screen, so a rectangle it
    could not measure is a failure, never a pass.
    """
    rect = wintypes.RECT()
    if not _user32().GetWindowRect(hwnd, ctypes.byref(rect)):
        raise VisualSmokeError(
            f"GetWindowRect failed for window {hwnd} "
            f"(error {_last_error()}); "
            "the offscreen contract cannot be verified"
        )
    measured = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    if measured[2] <= measured[0] or measured[3] <= measured[1]:
        raise VisualSmokeError(
            f"window {hwnd} reported a degenerate rectangle {measured}; "
            "the offscreen contract cannot be verified"
        )
    return measured


def _assert_window_unseen(hwnd: int) -> None:
    """Refuse to capture a window the user can see.

    A capture window is either off every monitor or cloaked. That is what keeps
    a run from interrupting whoever is at the machine, so it is checked rather
    than assumed.
    """
    if os.name != "nt":
        return
    rect = _window_rect(hwnd)
    bounds = _virtual_desktop_bounds()
    if not _rect_is_offscreen(rect, bounds) and not _window_is_cloaked(hwnd):
        raise VisualSmokeError(
            f"capture window at {rect} is on the visible desktop {bounds} and not cloaked; "
            "it would interrupt the user"
        )


def _capture_background_window(window, hwnd: int):
    """Capture a mapped HWND's own rendering, independent of where it sits."""
    if os.name != "nt":
        from PIL import ImageGrab

        x = window.winfo_rootx()
        y = window.winfo_rooty()
        return ImageGrab.grab(
            bbox=(x, y, x + window.winfo_width(), y + window.winfo_height())
        )

    user32 = _user32()
    window_rect = wintypes.RECT()
    client_rect = wintypes.RECT()
    client_origin = wintypes.POINT(0, 0)
    if not user32.GetWindowRect(hwnd, ctypes.byref(window_rect)):
        raise VisualSmokeError("could not read capture window bounds")
    if not user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
        raise VisualSmokeError("could not read capture client bounds")
    user32.ClientToScreen(hwnd, ctypes.byref(client_origin))
    image = _print_window(
        hwnd,
        max(1, window_rect.right - window_rect.left),
        max(1, window_rect.bottom - window_rect.top),
    )
    client_width = max(1, client_rect.right - client_rect.left)
    client_height = max(1, client_rect.bottom - client_rect.top)
    if image.size == (client_width, client_height):
        return image
    left = max(0, client_origin.x - window_rect.left)
    top = max(0, client_origin.y - window_rect.top)
    right = left + client_width
    bottom = top + client_height
    return image.crop((left, top, right, bottom))


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Capture and validate local visual smoke screenshots.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_DIR, help="directory for captured PNG files")
    parser.add_argument("--data-dir", type=Path, default=None, help="desktop app data dir; defaults to a temp dir")
    parser.add_argument(
        "--surface",
        choices=("all", "desktop", "extension"),
        default="all",
        help="surface group to capture",
    )
    parser.add_argument("--total-timeout", type=float, default=600.0)
    parser.add_argument("--phase-timeout", type=float, default=420.0)
    return parser.parse_args(argv)


def set_process_dpi_aware() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _blank_reason(rgb) -> str:
    """Why an RGB image reads as blank, or an empty string when it doesn't."""
    from PIL import ImageStat

    if all(high - low < 8 for low, high in rgb.getextrema()):
        return "low color range"
    if max(ImageStat.Stat(rgb).stddev) < 2.0:
        return "low variance"
    width, height = rgb.size
    sample = rgb.resize((min(width, 180), min(height, 180)))
    pixels = sample.get_flattened_data() if hasattr(sample, "get_flattened_data") else sample.getdata()
    if len(set(pixels)) < 16:
        return "too few colors"
    return ""


def _repaint_for_capture(window, hwnd: int) -> None:
    """Repaint the window and wait for DWM to compose the result."""
    if os.name == "nt":
        rdw_invalidate, rdw_erase, rdw_frame = 0x0001, 0x0004, 0x0400
        rdw_allchildren, rdw_updatenow = 0x0080, 0x0100
        _user32().RedrawWindow(
            hwnd, None, None,
            rdw_invalidate | rdw_erase | rdw_frame | rdw_allchildren | rdw_updatenow,
        )
    window.update()
    if os.name == "nt":
        # Blocks until DWM's next composition pass, so the surface PrintWindow
        # copies holds what Tk just drew.
        _dwmapi().DwmFlush()
    time.sleep(0.25)


def _capture_when_composed(window, hwnd: int, *, attempts: int = 5):
    """Capture, and capture again after a repaint while the result reads blank.

    PrintWindow returns a black surface for a window DWM hasn't composed yet.
    The preparation waits a fixed 80 ms for that, which isn't always enough when
    the capped smoke shares the machine with a heavy job (a 3.14 run went black
    on the reader dialog during a Nuitka build). A window that really draws
    nothing stays blank through every attempt and still fails the health check.
    """
    image = _capture_background_window(window, hwnd)
    for _ in range(attempts - 1):
        if not _blank_reason(image.convert("RGB")):
            break
        _repaint_for_capture(window, hwnd)
        image = _capture_background_window(window, hwnd)
    return image


def assert_image_healthy(path: Path, *, min_width: int = 240, min_height: int = 180) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        if width < min_width or height < min_height:
            raise VisualSmokeError(f"{path.name} is too small: {width}x{height}")
        reason = _blank_reason(rgb)
        if reason:
            raise VisualSmokeError(f"{path.name} appears blank: {reason}")
        return width, height


def collect_tk_text(widget) -> str:
    parts: list[str] = []

    def visit(current) -> None:
        try:
            text = current.cget("text")
            if text:
                parts.append(str(text))
        except Exception:
            pass

        try:
            if current.winfo_class() == "Text":
                text = current.get("1.0", "end").strip()
                if text:
                    parts.append(text)
            elif current.winfo_class() == "Listbox":
                for index in range(current.size()):
                    parts.append(str(current.get(index)))
            elif current.winfo_class() == "Canvas":
                for item in current.find_all():
                    if current.type(item) == "text":
                        text = current.itemcget(item, "text")
                        if text:
                            parts.append(str(text))
        except Exception:
            pass

        try:
            if current.winfo_class() == "Treeview":
                columns = ("#0", *tuple(current["columns"]))
                for column in columns:
                    heading = current.heading(column, "text")
                    if heading:
                        parts.append(str(heading))
                for item in current.get_children(""):
                    text = current.item(item, "text")
                    if text:
                        parts.append(str(text))
                    parts.extend(str(value) for value in current.item(item, "values"))
        except Exception:
            pass

        try:
            children = current.winfo_children()
        except Exception:
            children = []
        for child in children:
            visit(child)

    visit(widget)
    return "\n".join(parts)


def require_text(surface: str, text_blob: str, expected: Iterable[str]) -> None:
    missing = [text for text in expected if text not in text_blob]
    if missing:
        raise VisualSmokeError(f"{surface} is missing expected text: {', '.join(missing)}")


def capture_tk_window(window, output_dir: Path, name: str, expected_text: Iterable[str]) -> CaptureResult:
    hwnd = _prepare_background_window(window)

    text_blob = collect_tk_text(window)
    require_text(name, text_blob, expected_text)

    output_path = output_dir / f"{name}.png"
    image = _capture_when_composed(window, hwnd)
    width, height = image.size
    if width < 240 or height < 180:
        raise VisualSmokeError(f"{name} window is too small: {width}x{height}")
    image.save(output_path)
    owner = getattr(window, "master", None)
    try:
        if owner is not None:
            window.withdraw()
        if owner is not None and hasattr(owner, "withdraw"):
            owner.withdraw()
    except Exception:
        pass
    width, height = assert_image_healthy(output_path)
    return CaptureResult(name, output_path, width, height)


def destroy_window(window) -> None:
    try:
        window.withdraw()
        window.update_idletasks()
    except Exception:
        pass
    try:
        window.grab_release()
    except Exception:
        pass
    try:
        window.destroy()
    except Exception:
        pass
    # Automatic collection is off during the desktop smoke (see
    # run_desktop_smoke), so collect a closed window's leftovers here, on the
    # main thread.
    gc.collect()


def _shown(widget, window) -> bool:
    """True when a widget and every container up to `window` are mapped.

    winfo_ismapped reads only the widget's own flag, so the buttons of a
    container that was packed away (the right rail at laptop widths) still
    answer True there and sit wherever the container was last drawn.
    """
    while widget is not None and widget is not window:
        if not widget.winfo_ismapped():
            return False
        widget = getattr(widget, "master", None)
    return True


def assert_actionable_controls_inside(window) -> None:
    """Fail when a visible actionable widget is partially clipped by the client area."""
    window.update_idletasks()
    left = window.winfo_rootx()
    top = window.winfo_rooty()
    right = left + window.winfo_width()
    bottom = top + window.winfo_height()
    failures: list[str] = []
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if not _shown(widget, window) or widget.winfo_width() <= 1 or widget.winfo_height() <= 1:
            continue
        widget_left = widget.winfo_rootx()
        widget_top = widget.winfo_rooty()
        widget_right = widget_left + widget.winfo_width()
        widget_bottom = widget_top + widget.winfo_height()
        if widget_right <= left or widget_left >= right or widget_bottom <= top or widget_top >= bottom:
            continue
        takefocus = str(widget.cget("takefocus")) if "takefocus" in widget.keys() else ""
        cursor = str(widget.cget("cursor")) if "cursor" in widget.keys() else ""
        actionable = takefocus not in {"", "0", "false"} or cursor == "hand2"
        if not actionable:
            continue
        chrome_tolerance = 8
        horizontal_clip = widget_left < left - chrome_tolerance or widget_right > right + chrome_tolerance
        vertical_clip = widget_top < top - chrome_tolerance or widget_bottom > bottom + chrome_tolerance
        ancestor = widget.master
        inside_scroll_viewport = False
        while ancestor is not None and ancestor is not window:
            if ancestor.winfo_class() == "Canvas":
                inside_scroll_viewport = True
                break
            ancestor = getattr(ancestor, "master", None)
        if horizontal_clip or (vertical_clip and not inside_scroll_viewport):
            text = str(widget.cget("text")) if "text" in widget.keys() else ""
            failures.append(
                f"{widget} {widget.winfo_class()}:{text!r} "
                f"({widget_left - left},{widget_top - top},{widget.winfo_width()}x{widget.winfo_height()})"
                f"{_outermost_overflow(window, widget, left, right)}"
            )
    if failures:
        raise VisualSmokeError(
            f"actionable controls clipped in a {window.winfo_width()}x{window.winfo_height()} window: "
            + ", ".join(failures[:8])
        )


def _outermost_overflow(window, widget, left: int, right: int) -> str:
    """Name the highest container that already runs past the window's sides,
    which is where an overflow starts."""
    culprit = None
    ancestor = widget.master
    while ancestor is not None and ancestor is not window:
        a_left = ancestor.winfo_rootx()
        if a_left < left or a_left + ancestor.winfo_width() > right:
            culprit = ancestor
        ancestor = getattr(ancestor, "master", None)
    if culprit is None:
        return ""
    return (
        f" inside {culprit} ({culprit.winfo_manager()}, x={culprit.winfo_rootx() - left}, "
        f"width={culprit.winfo_width()}, reqwidth={culprit.winfo_reqwidth()})"
    )


def assert_named_controls_visible(window, expected_labels: Iterable[str]) -> None:
    """Require named controls to be mapped and fully inside the client area."""
    window.update_idletasks()
    left = window.winfo_rootx()
    top = window.winfo_rooty()
    right = left + window.winfo_width()
    bottom = top + window.winfo_height()
    text_widgets: dict[str, list] = {label: [] for label in expected_labels}
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if "text" not in widget.keys():
            continue
        text = str(widget.cget("text"))
        for label in expected_labels:
            if label in text:
                text_widgets[label].append(widget)

    failures: list[str] = []
    for label, widgets in text_widgets.items():
        visible = False
        states: list[str] = []
        for widget in widgets:
            states.append(
                f"{widget.winfo_class()} mapped={widget.winfo_ismapped()} "
                f"at {widget.winfo_rootx() - left},{widget.winfo_rooty() - top} "
                f"size {widget.winfo_width()}x{widget.winfo_height()}"
            )
            if not _shown(widget, window) or widget.winfo_width() <= 1 or widget.winfo_height() <= 1:
                continue
            widget_left = widget.winfo_rootx()
            widget_top = widget.winfo_rooty()
            widget_right = widget_left + widget.winfo_width()
            widget_bottom = widget_top + widget.winfo_height()
            if (
                widget_left >= left
                and widget_top >= top
                and widget_right <= right
                and widget_bottom <= bottom
            ):
                visible = True
                break
        if not visible:
            detail = "; ".join(states) if states else "not found"
            failures.append(f"{label} ({detail})")
    if failures:
        raise VisualSmokeError(
            "named controls not visible: " + ", ".join(failures)
        )


def assert_realized_viewport(window, width: int, height: int) -> None:
    """Require Tk to honor the requested client viewport exactly."""
    actual = (window.winfo_width(), window.winfo_height())
    expected = (int(width), int(height))
    if actual != expected:
        raise VisualSmokeError(f"viewport realized as {actual[0]}x{actual[1]}, expected {width}x{height}")


def assert_no_horizontal_overflow(window) -> None:
    """Fail when mapped widget geometry forces content past the client width."""
    window.update_idletasks()
    left = window.winfo_rootx()
    right = left + window.winfo_width()
    tolerance = 8
    failures: list[str] = []
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if not _shown(widget, window) or widget.winfo_width() <= 1:
            continue
        widget_left = widget.winfo_rootx()
        widget_right = widget_left + widget.winfo_width()
        if widget_left < left - tolerance or widget_right > right + tolerance:
            text = str(widget.cget("text")) if "text" in widget.keys() else ""
            failures.append(
                f"{widget.winfo_class()}:{widget.winfo_name()}:{text!r} "
                f"x={widget_left - left} width={widget.winfo_width()}"
            )
    if failures:
        raise VisualSmokeError("horizontal overflow: " + ", ".join(failures[:8]))


def _expanded_text_problem(widget, text: str) -> str:
    """Say what cuts off a widget's own text, or return an empty string."""
    options = widget.keys()
    font = str(widget.cget("font")) if "font" in options else ""
    if font:
        needed = max(
            int(widget.tk.call("font", "measure", font, "-displayof", str(widget), line))
            for line in text.splitlines()
        )
        wraps_at = int(str(widget.cget("wraplength")) or 0) if "wraplength" in options else 0
        if wraps_at and needed > wraps_at:
            # Wrapped lines break between words, so they end short of the wrap
            # length. The widget asks for the width its longest line takes.
            needed = widget.winfo_reqwidth() - LAYOUT_TOLERANCE
    else:
        # Themed widgets keep their font in a style, so go by what they ask for.
        needed = widget.winfo_reqwidth() - LAYOUT_TOLERANCE
    if needed > widget.winfo_width():
        return f"text needs {needed} px and has {widget.winfo_width()}"
    if widget.winfo_reqheight() > widget.winfo_height() + LAYOUT_TOLERANCE:
        return f"text needs {widget.winfo_reqheight()} px of height and has {widget.winfo_height()}"
    return ""


def assert_expanded_text_fits(window, *, every_label: bool = False) -> None:
    """Fail when expanded text is cut off or pushes a widget out of its container.

    Only translated text is measured unless every_label is set (the scaled
    display pass, where English text grows too). Titles and addresses from the
    library are shortened on purpose, and a table heading can be widened by hand.
    """
    window.update_idletasks()
    failures: list[str] = []
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        manager = widget.winfo_manager()
        if manager == "wm":
            continue
        options = widget.keys()
        text = str(widget.cget("text")) if "text" in options else ""
        label = f"{widget.winfo_class()}:{widget.winfo_name()}:{text!r}"
        if not widget.winfo_ismapped():
            # Tk unmaps a packed or gridded widget when no space is left for it.
            if (
                manager in {"pack", "grid"}
                and widget.winfo_reqwidth() > 1
                and widget.winfo_reqheight() > 1
            ):
                failures.append(f"{label} has no room in its container")
            continue
        container = widget.master
        left, top, right, bottom = _widget_bounds(widget)
        inner_left, inner_top, inner_right, inner_bottom = _widget_bounds(container)
        # What a canvas holds is meant to be taller than the canvas.
        scrolls = container.winfo_class() == "Canvas"
        if (
            left < inner_left - LAYOUT_TOLERANCE
            or right > inner_right + LAYOUT_TOLERANCE
            or not scrolls and (
                top < inner_top - LAYOUT_TOLERANCE or bottom > inner_bottom + LAYOUT_TOLERANCE)
        ):
            failures.append(f"{label} is outside its container")
        elif text.strip() and (every_label or EXPANDED_TEXT_MARK in text):
            problem = _expanded_text_problem(widget, text)
            if problem:
                failures.append(f"{label} {problem}")
        # The virtual table draws library data and manages its own parts.
        if type(widget).__name__ != "Sheet":
            stack.extend(widget.winfo_children())
    if failures:
        shown = ", ".join(failures[:8])
        more = f" and {len(failures) - 8} more" if len(failures) > 8 else ""
        raise VisualSmokeError(f"expanded text does not fit: {shown}{more}")


def assert_gate_sees_overflow(window, container) -> None:
    """Narrow a container until its expanded text can't fit, and require a failure."""
    assert_expanded_text_fits(window)
    width = container.winfo_width()
    while width > LAYOUT_TOLERANCE:
        width = width * 3 // 4
        container.configure(width=width)
        window.update()
        try:
            assert_expanded_text_fits(window)
        except VisualSmokeError:
            return
    raise VisualSmokeError("expanded text overflowed its container and the gate passed it")


def _widget_bounds(widget) -> tuple[int, int, int, int]:
    return (
        widget.winfo_rootx(),
        widget.winfo_rooty(),
        widget.winfo_rootx() + widget.winfo_width(),
        widget.winfo_rooty() + widget.winfo_height(),
    )


def assert_widget_inside(window, widget, label: str) -> None:
    """Require a mapped widget to remain inside its top-level client area."""
    window.update_idletasks()
    if not _shown(widget, window) or widget.winfo_width() <= 1 or widget.winfo_height() <= 1:
        raise VisualSmokeError(f"{label} is not mapped with usable geometry")
    window_left, window_top, window_right, window_bottom = _widget_bounds(window)
    widget_left, widget_top, widget_right, widget_bottom = _widget_bounds(widget)
    if not (
        window_left <= widget_left
        and window_top <= widget_top
        and widget_right <= window_right
        and widget_bottom <= window_bottom
    ):
        raise VisualSmokeError(
            f"{label} escapes window: "
            f"({widget_left - window_left},{widget_top - window_top},"
            f"{widget.winfo_width()}x{widget.winfo_height()})"
        )


def assert_widgets_do_not_overlap(first, second, label: str, *, gap: int = 0) -> None:
    """Require two layout regions to have a clear separation."""
    first_left, first_top, first_right, first_bottom = _widget_bounds(first)
    second_left, second_top, second_right, second_bottom = _widget_bounds(second)
    if not (
        first_right + gap <= second_left
        or second_right + gap <= first_left
        or first_bottom + gap <= second_top
        or second_bottom + gap <= first_top
    ):
        raise VisualSmokeError(f"{label} regions overlap")


def assert_graph_labels_visible(dialog) -> None:
    """Require every graph label to fit the scroll region without collisions."""
    labels = dialog.canvas.find_withtag("node-label")
    if len(labels) != len(dialog.graph.nodes):
        raise VisualSmokeError(
            f"graph label count mismatch: {len(labels)} != {len(dialog.graph.nodes)}"
        )
    boxes: list[tuple[int, int, int, int]] = []
    for item in labels:
        bbox = dialog.canvas.bbox(item)
        if not bbox:
            raise VisualSmokeError("graph label has no measurable bounds")
        left, top, right, bottom = bbox
        if left < 4 or top < 4 or right > dialog.graph_width - 4 or bottom > dialog.graph_height - 4:
            raise VisualSmokeError(f"graph label clips at {bbox}")
        for other in boxes:
            if not (
                right <= other[0]
                or other[2] <= left
                or bottom <= other[1]
                or other[3] <= top
            ):
                raise VisualSmokeError(f"graph labels overlap at {bbox} and {other}")
        boxes.append(bbox)


def assert_combobox_uses_theme(combo, theme) -> None:
    """Fail when a combobox falls back to an unthemed white native field."""
    from tkinter import ttk

    style = ttk.Style(combo)
    style_name = combo.cget("style") or "TCombobox"
    field_color = style.lookup(style_name, "fieldbackground")
    expected = {
        str(theme.bg_primary).lower(),
        str(theme.bg_secondary).lower(),
        str(theme.bg_card).lower(),
    }
    if not field_color or str(field_color).lower() not in expected:
        raise VisualSmokeError(
            f"combobox field is not using theme tokens: {field_color!r}"
        )


def _set_scaling(window, baseline: float, multiplier: float) -> None:
    window.tk.call("tk", "scaling", baseline * multiplier)


def _verify_viewport(window, width: int, height: int) -> None:
    window.geometry(f"{width}x{height}")
    window.update_idletasks()
    window.update()
    assert_realized_viewport(window, width, height)
    assert_actionable_controls_inside(window)
    assert_no_horizontal_overflow(window)


def focusable_widgets(window) -> list:
    """Every mapped widget under `window` that opts into keyboard focus."""
    found = []
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if not _shown(widget, window):
            continue
        if widget.winfo_width() <= 1 or widget.winfo_height() <= 1:
            continue
        if "takefocus" not in widget.keys():
            continue
        if str(widget.cget("takefocus")) not in {"1", "true"}:
            continue
        found.append(widget)
    return found


def _tab_ring(start, limit: int) -> set:
    """Widget paths reachable by following Tab from `start` until it cycles."""
    seen: set[str] = set()
    current = start
    for _ in range(limit):
        key = str(current)
        if key in seen:
            return seen
        seen.add(key)
        following = current.tk_focusNext()
        if following is None:
            return seen
        current = following
    raise VisualSmokeError("keyboard traversal did not return to its starting point")


def assert_keyboard_traversal_reaches_every_control(window) -> None:
    """Follow Tab all the way round and prove no control is stranded off the ring.

    The accessibility contract checks controls one at a time: focusable, fires
    once, restores focus. A control can pass all of that and still be
    unreachable, because Tab follows Tk's ring and that ring does not cross
    between toplevels. A control parented onto a leaked or stray toplevel is
    mapped, is focusable, and no amount of tabbing in the main window will ever
    land on it.

    Each toplevel is walked from its own first control, so the failure names
    the widgets that are actually stranded rather than whichever group the walk
    happened not to start in.
    """
    window.update_idletasks()
    controls = focusable_widgets(window)
    if not controls:
        raise VisualSmokeError("no focusable controls found in the main window")

    by_toplevel: dict[str, list] = {}
    for widget in controls:
        by_toplevel.setdefault(str(widget.winfo_toplevel()), []).append(widget)

    stranded: list[str] = []
    for group in by_toplevel.values():
        reached = _tab_ring(group[0], len(group) * 4 + 32)
        stranded.extend(str(widget) for widget in group if str(widget) not in reached)

    extra = sorted(name for name in by_toplevel if name != str(window))
    if extra:
        stranded.extend(
            f"{name} (a separate toplevel, unreachable from the main window)"
            for name in extra
        )

    if stranded:
        shown = sorted(stranded)
        raise VisualSmokeError(
            "Tab never reaches "
            + ", ".join(shown[:5])
            + (f" and {len(shown) - 5} more" if len(shown) > 5 else "")
        )


def _painted_background(window) -> str:
    """The background Tk actually resolved for the window's largest frame.

    Read from the realized widget rather than from the palette, so a theme that
    computes a colour but never applies it is not mistaken for one that does.
    """
    best = ""
    best_area = -1
    stack = list(window.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if not _shown(widget, window) or "background" not in widget.keys():
            continue
        area = widget.winfo_width() * widget.winfo_height()
        if area > best_area:
            best_area = area
            best = str(widget.cget("background"))
    return best or str(window.cget("background"))


def verify_desktop_viewports(
    root, theme_manager, *, collapsible_rail=None, output_dir: Path | None = None
) -> None:
    """Exercise supported desktop sizes and themes without foreground activation."""
    _prepare_background_window(root)
    baseline = float(root.tk.call("tk", "scaling"))
    try:
        for width, height, scaling in DESKTOP_VIEWPORTS:
            for theme_name in DESKTOP_SMOKE_THEMES:
                _set_scaling(root, baseline, scaling)
                _apply_theme(theme_manager, theme_name)
                _verify_viewport(root, width, height)
                if collapsible_rail is not None:
                    rail = collapsible_rail() if callable(collapsible_rail) else collapsible_rail
                    rail_visible = bool(rail.winfo_manager())
                    if width < 1400 and rail_visible:
                        raise VisualSmokeError("right rail did not collapse at laptop width")
                    if width >= 1400 and not rail_visible:
                        raise VisualSmokeError("right rail did not restore at wide viewport")
        sweep_width, sweep_height, sweep_scaling = THEME_SWEEP_VIEWPORT
        painted: dict[str, str] = {}
        for theme_name in theme_sweep_names():
            _set_scaling(root, baseline, sweep_scaling)
            _apply_theme(theme_manager, theme_name)
            _verify_viewport(root, sweep_width, sweep_height)
            painted[theme_name] = _painted_background(root)
            if output_dir is not None:
                # Geometry checks cannot see colour. A capture runs the pixel
                # health check, which is what catches a palette that renders
                # the window blank.
                capture_tk_window(root, output_dir, f"desktop-theme-{theme_name}", ())
                _prepare_background_window(root)
        distinct = len(set(painted.values()))
        if distinct < 2:
            raise VisualSmokeError(
                "every swept theme painted the same background "
                f"({sorted(set(painted.values()))}); the theme is not reaching the window"
            )
        assert_keyboard_traversal_reaches_every_control(root)
    finally:
        _set_scaling(root, baseline, 1.0)
        root.withdraw()


def verify_display_scaling(root, theme_manager, app, output_dir: Path) -> CaptureResult:
    """Text keeps its physical size from 100% to 150%, and the shell still fits at 150%.

    Physical size is pixels over DPI, so body text 1.5 times taller in pixels at
    144 DPI than at 96 DPI is the same height on the glass.
    """
    import tkinter.font as tkfont

    from bookmark_organizer_pro.launcher import _configure_tk_scaling
    from bookmark_organizer_pro.ui.foundation import FONTS
    from bookmark_organizer_pro.ui.management_dialogs import CategoryManagementDialog
    from bookmark_organizer_pro.ui.widget_analytics import AnalyticsDashboard

    baseline = float(root.tk.call("tk", "scaling"))
    _prepare_background_window(root)
    try:
        heights = {}
        for dpi in (96, 144):
            _configure_tk_scaling(root, dpi=dpi)
            heights[dpi] = tkfont.Font(root=root, font=FONTS.body()).metrics("linespace")
        ratio = heights[144] / heights[96]
        if not 1.35 <= ratio <= 1.65:
            raise VisualSmokeError(
                f"body text is {heights[96]} px tall at 96 DPI and {heights[144]} px at 144 DPI "
                f"(ratio {ratio:.2f}, wanted 1.5), so its physical size changed with the display"
            )

        # A theme change rebuilds the shell, so its pixel sizes are worked out at 150%.
        _configure_tk_scaling(root, dpi=144)
        _apply_theme(theme_manager, "github_light")
        _apply_theme(theme_manager, "github_dark")
        _verify_viewport(root, 1920, 1080)
        # Wrap lengths follow <Configure>, which needs one more pass to settle.
        root.update()
        assert_expanded_text_fits(root, every_label=True)
        result = capture_tk_window(root, output_dir, "desktop-scaled-150", ())
        _prepare_background_window(root)

        for build in (
            lambda: CategoryManagementDialog(root, app.category_manager, app.bookmark_manager),
            lambda: AnalyticsDashboard(root, app.bookmark_manager),
        ):
            dialog = build()
            try:
                _prepare_background_window(dialog)
                dialog.update()
                assert_expanded_text_fits(dialog, every_label=True)
            finally:
                destroy_window(dialog)
        return result
    finally:
        root.tk.call("tk", "scaling", baseline)
        _apply_theme(theme_manager, "github_light")
        _apply_theme(theme_manager, "github_dark")
        root.withdraw()


def verify_graph_viewports(root, theme_manager, bookmarks) -> None:
    """Create Graph View in every supported viewport/theme/DPI combination."""
    from bookmark_organizer_pro.ui.graph_view import GraphViewDialog

    baseline = float(root.tk.call("tk", "scaling"))
    try:
        for width, height, scaling in DESKTOP_VIEWPORTS:
            for theme_name in ("github_dark", "github_light"):
                _set_scaling(root, baseline, scaling)
                _apply_theme(theme_manager, theme_name)
                dialog = GraphViewDialog(root, bookmarks)
                try:
                    _prepare_background_window(dialog)
                    _verify_viewport(dialog, width, height)
                    assert_graph_labels_visible(dialog)
                    assert_named_controls_visible(
                        dialog,
                        ("Bookmark Graph", "Legend", "Selected", "Arrow keys navigate"),
                    )
                    assert_widget_inside(dialog, dialog.status, "graph keyboard help")
                finally:
                    destroy_window(dialog)
    finally:
        _set_scaling(root, baseline, 1.0)


def verify_dialog_viewports(root, theme_manager, bookmark) -> None:
    """Exercise editor and About footer contracts at every supported viewport."""
    from bookmark_organizer_pro.ui.about import AboutDialog
    from bookmark_organizer_pro.ui.widget_bookmark_editor import BookmarkEditorDialog
    from bookmark_organizer_pro.theme_runtime import get_theme

    baseline = float(root.tk.call("tk", "scaling"))
    try:
        for width, height, scaling in DESKTOP_VIEWPORTS:
            for theme_name in ("github_dark", "github_light"):
                _set_scaling(root, baseline, scaling)
                _apply_theme(theme_manager, theme_name)
                editor = BookmarkEditorDialog(
                    root,
                    bookmark=bookmark,
                    categories=["Development", "Research"],
                )
                try:
                    _fit_for_capture(
                        editor,
                        640,
                        760,
                        screen_width=width,
                        screen_height=height,
                    )
                    _prepare_background_window(editor)
                    editor.update()
                    assert_actionable_controls_inside(editor)
                    assert_named_controls_visible(
                        editor,
                        ("Edit bookmark", "Save bookmark", "Cancel"),
                    )
                    assert_widget_inside(editor, editor.btn_frame, "bookmark editor footer")
                    assert_widgets_do_not_overlap(
                        editor.content_canvas,
                        editor.btn_frame,
                        "bookmark editor body/footer",
                    )
                    assert_combobox_uses_theme(editor.category_combo, get_theme())
                finally:
                    destroy_window(editor)

                about = AboutDialog(root)
                try:
                    _fit_for_capture(
                        about,
                        700,
                        640,
                        screen_width=width,
                        screen_height=height,
                    )
                    _prepare_background_window(about)
                    about.update()
                    assert_actionable_controls_inside(about)
                    assert_named_controls_visible(
                        about,
                        ("Open Logs", "Copy Diagnostics", "Preview Support Bundle", "Close"),
                    )
                    assert_widget_inside(about, about.footer, "about footer")
                finally:
                    destroy_window(about)
    finally:
        _set_scaling(root, baseline, 1.0)


def _open_windows(widget) -> list:
    """Every dialog open under a widget, each one before the windows it owns."""
    found = []
    for child in widget.winfo_children():
        # A toast comes and goes by itself and isn't part of any surface.
        if child.winfo_class() == "Toplevel" and type(child).__name__ != "ToastNotification":
            found.append(child)
        found.extend(_open_windows(child))
    return found


def _own_dialog_size(window) -> tuple[int, int]:
    """The size a dialog gives itself, before capture prep grows it to fit its content.

    Tk applies a dialog's size only when it maps the dialog, and it maps a dialog
    only while the owner is mapped. With the owner withdrawn, every dialog read
    as 1x1 and was checked at whatever floor Tk allowed (measured 2026-12-25).
    So the dialog is parked off the desktop by position alone, which keeps the
    size it asked for, and the owner is brought back the usual unseen way. Tk
    then maps the dialog where it was parked.
    """
    window.update_idletasks()
    if not window.winfo_ismapped() and os.name == "nt":
        bounds = _virtual_desktop_bounds()
        window.geometry(f"+{bounds[0] - _PARK_DISTANCE}+{bounds[1]}")
        _prepare_background_window(window.master.winfo_toplevel())
        window.update_idletasks()
        window.update()
    if not window.winfo_ismapped() or window.winfo_width() <= 1:
        raise VisualSmokeError(
            f"{window.title()!r} never mapped, so the size it gives itself can't be read"
        )
    return window.winfo_width(), window.winfo_height()


def _render_expanded(window, output_dir: Path, name: str) -> CaptureResult:
    """Check one surface at the laptop size, then capture it whether or not it passed."""
    width, height = PSEUDO_LOCALE_VIEWPORT
    if getattr(window, "master", None) is not None:
        # A dialog keeps its own size unless the laptop screen is smaller. It's
        # read first, because getting a window ready to capture grows it to
        # whatever its content asks for, which would hide a clipped layout.
        own_width, own_height = _own_dialog_size(window)
        width = min(own_width, width - 2 * DIALOG_MARGIN)
        height = min(own_height, height - 2 * DIALOG_MARGIN)
    hwnd = _prepare_background_window(window)
    # Only the size is set, since a position would bring the window on screen.
    window.geometry(f"{width}x{height}")
    window.update()
    _assert_window_unseen(hwnd)

    problems = []
    for check in (
        lambda: assert_realized_viewport(window, width, height),
        lambda: assert_actionable_controls_inside(window),
        lambda: assert_no_horizontal_overflow(window),
        lambda: assert_expanded_text_fits(window),
        # Without this a phase that never switched language would pass.
        lambda: require_text(
            name, f"{window.title()}\n{collect_tk_text(window)}", (EXPANDED_TEXT_MARK,)),
    ):
        try:
            check()
        except VisualSmokeError as exc:
            problems.append(str(exc))
    path = output_dir / f"{name}.png"
    _capture_when_composed(window, hwnd).save(path)
    if problems:
        raise VisualSmokeError("; ".join(problems))
    # Some dialogs are smaller than the usual floor for a capture.
    return CaptureResult(name, path, *assert_image_healthy(path, min_width=1, min_height=1))


def _prove_overflow_gate(root) -> None:
    """Run the overflow gate against a container that really is too narrow."""
    import tkinter as tk

    from bookmark_organizer_pro.i18n import _

    probe = tk.Toplevel(root)
    try:
        container = tk.Frame(probe, width=600, height=80)
        container.pack_propagate(False)
        container.pack()
        tk.Label(container, text=_("Save bookmark")).pack(fill=tk.X)
        _prepare_background_window(probe)
        probe.update()
        assert_gate_sees_overflow(probe, container)
    finally:
        destroy_window(probe)


def verify_pseudo_locale(fixtures, output_dir: Path) -> list[CaptureResult]:
    """Render the main window and every dialog with expanded strings.

    All of them are rendered before anything is reported, so one run lists every
    layout that needs work. The normal language is back when this returns.
    """
    from bookmark_organizer_pro import i18n
    from scripts.pseudo_locale_surfaces import RTL_SURFACES, SURFACES

    root, app = fixtures.root, fixtures.app
    language = i18n.active_language()
    results: list[CaptureResult] = []
    failures: list[str] = []

    def render(window, name: str) -> None:
        try:
            results.append(_render_expanded(window, output_dir, name))
        except VisualSmokeError as exc:
            failures.append(f"{name}: {exc}")

    try:
        for locale_name, prefix, surfaces in (
            (PSEUDO_LOCALE, "desktop-pseudo", SURFACES),
            (PSEUDO_RTL_LOCALE, "desktop-pseudo-rtl", RTL_SURFACES),
        ):
            i18n.setup_locale(locale_name)
            app._apply_theme_live()
            root.update()
            if locale_name == PSEUDO_LOCALE:
                _prove_overflow_gate(root)
            render(root, f"{prefix}-main")
            for surface in surfaces:
                # A dialog stays unmapped while its owner is hidden, so it can't
                # show up on screen before it's moved off it.
                root.withdraw()
                name = f"{prefix}-{surface.name}"
                already_open = {str(window) for window in _open_windows(root)}
                try:
                    surface.open(fixtures)
                except Exception as exc:
                    failures.append(f"{name}: didn't open, {type(exc).__name__}: {exc}")
                opened = [
                    window for window in _open_windows(root) if str(window) not in already_open
                ]
                if opened:
                    render(opened[-1], name)
                else:
                    failures.append(f"{name}: no window opened")
                for window in reversed(opened):
                    destroy_window(window)
    finally:
        i18n.setup_locale(language)
        app._apply_theme_live()
        root.update()
    if failures:
        raise VisualSmokeError(
            f"{len(failures)} surfaces break with expanded strings:\n" + "\n".join(failures)
        )
    return results


def run_desktop_smoke(output_dir: Path, data_dir: Path) -> list[CaptureResult]:
    set_process_dpi_aware()
    os.environ["BOOKMARK_DATA_DIR"] = str(data_dir)
    # The app's mainloop hands a worker thread's Tk calls to the main thread.
    # This smoke pumps with update() instead, so a Tk image or variable that
    # the cyclic collector frees on a worker (the similar-bookmarks lookup
    # sets one off when it imports numpy) waits about a second and fails,
    # hundreds of times over. Collect only here, on the main thread.
    gc.disable()

    import tkinter as tk

    from bookmark_organizer_pro.app import FinalBookmarkOrganizerApp
    from bookmark_organizer_pro.app_mixins.import_export import ImportProgressModal
    from bookmark_organizer_pro.constants import APP_DIR, ensure_directories
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager
    from bookmark_organizer_pro.models import Bookmark
    from bookmark_organizer_pro.services.dead_link_scanner import DeadLinkScanner
    from bookmark_organizer_pro.services.mcp_auth import (
        MCP_READ_SCOPE,
        MCPTokenManager,
    )
    from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore
    from bookmark_organizer_pro.services.saved_searches import SavedSearchStore
    from bookmark_organizer_pro.services.smart_collections import (
        SmartCollectionFilter,
        SmartCollectionManager,
    )
    from bookmark_organizer_pro.services.snapshot import SnapshotBackendAttempt, SnapshotFailureStore
    from bookmark_organizer_pro.theme_runtime import get_theme, get_theme_manager
    from bookmark_organizer_pro.ui.graph_view import GraphViewDialog
    from bookmark_organizer_pro.ui.import_center import ImportCenterDialog, build_import_sources
    from bookmark_organizer_pro.ui.about import AboutDialog
    from bookmark_organizer_pro.ui.cleanup_review import CleanupReviewDialog, CleanupReviewGroup
    from bookmark_organizer_pro.ui.components import ScrollableFrame
    from bookmark_organizer_pro.ui.dead_links import DeadLinksDialog
    from bookmark_organizer_pro.ui.dependencies import DependencyCheckDialog
    from bookmark_organizer_pro.ui.read_later_queue import ReadLaterQueueDialog
    from bookmark_organizer_pro.ui.reader_view import ReaderViewDialog
    from bookmark_organizer_pro.ui.saved_searches import SavedSearchesDialog
    from bookmark_organizer_pro.ui.smart_collections import SmartCollectionsDialog
    from bookmark_organizer_pro.ui.archive_storage import ArchiveStorageDialog
    from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
    from bookmark_organizer_pro.ui.trash import TrashDialog
    from bookmark_organizer_pro.ui.highlight_review import HighlightReviewDialog
    from bookmark_organizer_pro.ui.highlights_workspace import HighlightsWorkspaceDialog
    from bookmark_organizer_pro.ui.organization_rules import OrganizationRulesDialog
    from bookmark_organizer_pro.services.organization_rules import OrganizationRule, OrganizationRulesService
    from bookmark_organizer_pro.ui.treeview import (
        SortableTreeview,
        save_accessible_list_mode,
    )
    from bookmark_organizer_pro.ui.widget_bookmark_editor import BookmarkEditorDialog
    from bookmark_organizer_pro.ui.workflow_selective_export import SelectiveExportDialog
    from bookmark_organizer_pro.utils.dependencies import DependencyManager

    ensure_directories()
    root = tk.Tk()
    root.withdraw()
    root.geometry("1540x980")
    root.title("Bookmark Organizer Pro Visual Smoke")
    app = FinalBookmarkOrganizerApp(root)
    root.update()
    theme_manager = get_theme_manager()
    verify_desktop_viewports(
        root,
        theme_manager,
        collapsible_rail=lambda: app._right_sidebar,
        output_dir=output_dir,
    )
    results: list[CaptureResult] = [verify_display_scaling(root, theme_manager, app, output_dir)]
    root.geometry("1540x980")
    _apply_theme(theme_manager, "github_dark")
    root.update()

    try:
        empty_table = app.tree.semantic_snapshot()
        if empty_table["state"] != "empty" or empty_table["rows"]:
            raise VisualSmokeError("empty library is missing semantic table state")
        results.append(
            capture_tk_window(
                root,
                output_dir,
                "desktop-main-empty-dark",
                (
                    "Bookmark Organizer Pro",
                    "Build a library worth returning to",
                    "Quick start",
                    "Details",
                    "Select a bookmark",
                ),
            )
        )

        editor = BookmarkEditorDialog(
            root,
            bookmark=Bookmark(
                id=504,
                url="https://example.com/editor",
                title="Editor viewport fixture",
                category="Development",
                tags=["viewport"],
                ai_tags=["accessibility", "qa"],
                ai_confidence=0.9,
                description="A long-form fixture that exercises the scrollable editor body.",
            ),
            categories=["Development", "Research"],
        )
        _fit_for_capture(
            editor, 640, 760, screen_width=1280, screen_height=720,
        )
        editor.update()
        _prepare_background_window(editor)
        assert_actionable_controls_inside(editor)
        assert_named_controls_visible(editor, ("Edit bookmark", "Save bookmark", "Cancel"))
        assert_widget_inside(editor, editor.btn_frame, "bookmark editor footer")
        assert_widgets_do_not_overlap(
            editor.content_canvas,
            editor.btn_frame,
            "bookmark editor body/footer",
        )
        assert_combobox_uses_theme(editor.category_combo, get_theme())
        results.append(
            capture_tk_window(
                editor,
                output_dir,
                "desktop-bookmark-editor-1280x720",
                ("Edit bookmark", "BOOKMARK DETAILS", "Save bookmark"),
            )
        )
        editor.destroy()

        about = AboutDialog(root)
        _fit_for_capture(
            about, 700, 640, screen_width=1280, screen_height=720,
        )
        about.update()
        _prepare_background_window(about)
        assert_actionable_controls_inside(about)
        assert_named_controls_visible(
            about,
            ("Open Logs", "Copy Diagnostics", "Preview Support Bundle", "Close"),
        )
        assert_widget_inside(about, about.footer, "about footer")
        results.append(
            capture_tk_window(
                about,
                output_dir,
                "desktop-about-1280x720",
                ("Bookmark Organizer Pro", "Version"),
            )
        )
        _prepare_background_window(about)
        about.update()
        about._export_support_bundle()
        support_preview = next(
            child for child in about.winfo_children()
            if isinstance(child, tk.Toplevel)
        )
        support_preview.update()
        assert_actionable_controls_inside(support_preview)
        assert_named_controls_visible(support_preview, ("Save Bundle", "Cancel"))
        results.append(
            capture_tk_window(
                support_preview,
                output_dir,
                "desktop-support-bundle-preview",
                (
                    "Review the exact files before saving",
                    "diagnostics.json",
                    "Save Bundle",
                ),
            )
        )
        destroy_window(support_preview)
        about.destroy()

        dependencies = DependencyManager()
        dependencies.check_all()
        dependencies.missing_required = ["regex"]
        dependency_dialog = DependencyCheckDialog(root, dependencies)
        _fit_for_capture(
            dependency_dialog, 640, 500, screen_width=1280, screen_height=720,
        )
        _prepare_background_window(dependency_dialog)
        assert_actionable_controls_inside(dependency_dialog)
        assert_named_controls_visible(
            dependency_dialog,
            ("Setup Check", "Required: regex", "exact Python environment", "Close"),
        )
        assert_widget_inside(dependency_dialog, dependency_dialog.footer, "dependency dialog footer")
        assert_widgets_do_not_overlap(
            dependency_dialog.content,
            dependency_dialog.footer,
            "dependency dialog body/footer",
        )
        results.append(
            capture_tk_window(
                dependency_dialog,
                output_dir,
                "desktop-dependency-repair-1280x720",
                ("Setup Check", "Required: regex", "exact Python environment", "Close"),
            )
        )
        dependency_dialog.destroy()

        sample_bookmarks = [
            Bookmark(
                id=501,
                url="https://example.com/visual-regression",
                title="Visual Regression Guide",
                description="A practical handbook for stable desktop screenshot testing.",
                category="Development",
                tags=["qa", "desktop"],
                is_pinned=True,
                read_later=True,
                created_at="2026-07-12T09:00:00",
            ),
            Bookmark(
                id=502,
                url="https://docs.python.org/3/library/tkinter.html",
                title="Tkinter Reference",
                description="Native desktop widgets, layout, events, and accessibility.",
                category="Development",
                tags=["python"],
                visit_count=2,
                created_at="2026-07-10T09:00:00",
            ),
            Bookmark(
                id=503,
                url="https://developer.chrome.com/docs/extensions",
                title="Extension Platform Notes",
                description="Manifest V3 service workers, side panels, and storage contracts.",
                category="Browsers",
                tags=["extension"],
                created_at="2026-07-11T09:00:00",
            ),
        ]
        verify_dialog_viewports(root, theme_manager, sample_bookmarks[0])
        for bookmark in sample_bookmarks:
            app.bookmark_manager.add_bookmark(bookmark, save=False)
        app.bookmark_manager.save_bookmarks()
        app._refresh_all()
        app.tree.selection_set("502", emit=False)
        app.selected_bookmarks = [502]
        app._update_right_rail_selection()
        app.tree.sort_by_column("saved")
        if (
            list(app.tree.get_children()) != ["502", "503", "501"]
            or app.tree.selection() != ("502",)
            or app.selected_bookmarks != [502]
        ):
            raise VisualSmokeError(
                "typed ascending date sort lost order or selection: "
                f"rows={list(app.tree.get_children())!r} "
                f"selection={app.tree.selection()!r} "
                f"app_selection={app.selected_bookmarks!r}"
            )
        app._refresh_bookmark_list()
        if (
            list(app.tree.get_children()) != ["502", "503", "501"]
            or app.tree.selection() != ("502",)
        ):
            raise VisualSmokeError(
                "refresh lost active sort or selected row: "
                f"rows={list(app.tree.get_children())!r} "
                f"selection={app.tree.selection()!r} "
                f"app_selection={app.selected_bookmarks!r}"
            )
        app.tree.sort_by_column("saved")
        semantic_table = app.tree.semantic_snapshot()
        if (
            list(app.tree.get_children()) != ["501", "503", "502"]
            or [header["label"] for header in semantic_table["headers"]]
            != ["Site", "Title", "Collection / Tags", "Saved", "Status", "Pinned"]
            or semantic_table["headers"][3]["sort"] != "descending"
            or semantic_table["rows"][2]["position"] != 3
            or not semantic_table["rows"][2]["selected"]
        ):
            raise VisualSmokeError(
                "virtual table semantic state diverges from sorted visible rows"
            )

        verify_desktop_viewports(
        root,
        theme_manager,
        collapsible_rail=lambda: app._right_sidebar,
        output_dir=output_dir,
    )
        if app.tree.selection() != ("502",) or app.selected_bookmarks != [502]:
            raise VisualSmokeError(
                "theme and viewport reconstruction lost table selection: "
                f"selection={app.tree.selection()!r} "
                f"app_selection={app.selected_bookmarks!r}"
            )
        root.geometry("1540x980")
        _apply_theme(theme_manager, "github_dark")
        root.update()
        results.append(
            capture_tk_window(
                root,
                output_dir,
                "desktop-main-list-dark",
                ("Bookmark Organizer Pro", "Visual Regression Guide", "Details", "Tkinter Reference"),
            )
        )

        app.search_var.set("unknown:value")
        app._refresh_bookmark_list()
        root.update()
        if (
            app.search_frame.cget("highlightbackground")
            != theme_manager.current_theme.colors.accent_error
        ):
            raise VisualSmokeError("invalid search did not expose an error border")
        search_table = app.tree.semantic_snapshot()
        if (
            search_table["state"] != "error"
            or "errors" not in search_table["message"].lower()
        ):
            raise VisualSmokeError("invalid search is missing semantic error state")
        results.append(
            capture_tk_window(
                root,
                output_dir,
                "desktop-search-error-dark",
                (
                    "Bookmark Organizer Pro",
                    "Search error: Column 1: Unknown search field 'unknown'.",
                    "No bookmarks match this view",
                ),
            )
        )
        app._clear_search()
        app.tree.selection_set("502", emit=False)
        app.selected_bookmarks = [502]
        app._update_right_rail_selection()
        root.update()

        _apply_theme(theme_manager, "github_light")
        root.update()
        results.append(
            capture_tk_window(
                root,
                output_dir,
                "desktop-main-list-light",
                ("Bookmark Organizer Pro", "All bookmarks", "Details", "Tkinter Reference"),
            )
        )

        save_accessible_list_mode(True)
        _apply_theme(theme_manager, "github_dark")
        root.update()
        if not isinstance(app.tree, SortableTreeview):
            raise VisualSmokeError(
                "accessible preference did not rebuild the library as a native table"
            )
        native_table = app.tree.semantic_snapshot()
        if (
            [row["id"] for row in native_table["rows"]] != ["501", "503", "502"]
            or native_table["headers"][3]["sort"] != "descending"
            or not native_table["rows"][2]["selected"]
        ):
            raise VisualSmokeError(
                "native table diverges from virtual sort or selection semantics: "
                f"rows={[row['id'] for row in native_table['rows']]!r} "
                f"sort={native_table['headers'][3]['sort']!r} "
                f"selected={[row['id'] for row in native_table['rows'] if row['selected']]!r}"
            )
        results.append(
            capture_tk_window(
                root,
                output_dir,
                "desktop-main-list-accessible-dark",
                (
                    "Bookmark Organizer Pro",
                    "Site",
                    "Pinned",
                    "Saved",
                    "Tkinter Reference",
                ),
            )
        )
        save_accessible_list_mode(False)
        app._apply_theme_live()
        root.update()

        SnapshotFailureStore().record_failure(
            sample_bookmarks[1],
            "All snapshot backends failed",
            (SnapshotBackendAttempt("python", False, "fetch failed: visual smoke"),),
        )
        app._refresh_all()
        root.update()
        app._view_snapshot_failures()
        snapshot_report = root.winfo_children()[-1]
        results.append(
            capture_tk_window(
                snapshot_report,
                output_dir,
                "desktop-snapshot-failures-sidebar",
                ("Snapshot Failure Report", "failed snapshot", "Retry Failed"),
            )
        )
        destroy_window(snapshot_report)

        root.withdraw()
        _apply_theme(theme_manager, "github_dark")
        root.update()
        app._show_ai_settings()
        assistant = root.winfo_children()[-1]
        _prepare_background_window(assistant)
        assistant.update()
        assistant_scrolls = []
        ollama_options = []
        assistant_stack = list(assistant.winfo_children())
        while assistant_stack:
            widget = assistant_stack.pop()
            assistant_stack.extend(widget.winfo_children())
            if isinstance(widget, ScrollableFrame):
                assistant_scrolls.append(widget)
            if (
                widget.winfo_class() == "Radiobutton"
                and str(widget.cget("text")) == "Ollama (Local)"
            ):
                ollama_options.append(widget)
        if len(assistant_scrolls) != 1:
            raise VisualSmokeError(
                "assistant settings must expose one scrollable content frame"
            )
        if len(ollama_options) != 1:
            raise VisualSmokeError(
                "assistant settings must expose one Ollama provider option"
            )
        ollama_options[0].invoke()
        assistant.update()
        assistant_scrolls[0].canvas.yview_moveto(0.2)
        assistant.update()
        results.append(
            capture_tk_window(
                assistant,
                output_dir,
                "desktop-assistant-settings",
                (
                    "Assistant Settings",
                    "Ollama Local",
                    "Open Ollama Setup",
                    "Start Server",
                    "Download model",
                ),
            )
        )
        destroy_window(assistant)

        credential_manager = MCPTokenManager(APP_DIR / "mcp_tokens.json")
        visual_credential = credential_manager.create_credential(
            "Visual smoke reader",
            audience="mcp",
            scopes=[MCP_READ_SCOPE],
            expires_in_seconds=2_592_000,
        )
        credential_manager.validate(
            visual_credential.token,
            "list_bookmarks",
        )
        credential_manager.validate(
            visual_credential.token,
            "delete_bookmark",
        )
        app._credential_manager = credential_manager
        _prepare_background_window(root)
        root.update()
        app._show_credential_security()
        credential_dialog = root.winfo_children()[-1]
        _prepare_background_window(credential_dialog)
        credential_dialog.update()
        assert_actionable_controls_inside(credential_dialog)
        assert_named_controls_visible(
            credential_dialog,
            ("New credential", "Rotate selected", "Revoke selected", "Close"),
        )
        results.append(
            capture_tk_window(
                credential_dialog,
                output_dir,
                "desktop-access-credentials",
                (
                    "Access Credentials",
                    "Visual smoke reader",
                    "Credential inventory",
                    "Recent credential activity",
                ),
            )
        )
        destroy_window(credential_dialog)

        import_modal = ImportProgressModal(root, source_label="visual-smoke.html")
        import_modal.set_progress(12, 40, 8, 4)
        results.append(
            capture_tk_window(
                import_modal,
                output_dir,
                "desktop-import-progress",
                ("Importing from visual-smoke.html", "Processing bookmark", "added"),
            )
        )
        destroy_window(import_modal)

        import_center = ImportCenterDialog(
            root,
            sources=build_import_sources(("chrome", "firefox")),
            on_select=lambda _source: None,
        )
        _fit_for_capture(
            import_center, 900, 680, screen_width=1280, screen_height=720,
        )
        import_center.update()
        assert_actionable_controls_inside(import_center)
        results.append(
            capture_tk_window(
                import_center,
                output_dir,
                "desktop-import-center",
                ("Import Center", "Chrome bookmarks", "Files stay on this device"),
            )
        )
        destroy_window(import_center)

        cleanup_dialog = CleanupReviewDialog(
            root,
            title="Duplicate Review",
            intro="Select duplicate groups to remove. A safepoint is created before changes.",
            groups=[
                CleanupReviewGroup(
                    key="visual-duplicate",
                    title="example.com/article",
                    subtitle="1 duplicate bookmark will be removed; earliest item is kept.",
                    items=(
                        "Keep #501: Visual Regression Guide - https://example.com/visual-regression",
                        "Remove #505: Visual Regression Copy - https://example.com/visual-regression?utm_source=x",
                    ),
                    action_label="Remove 1 duplicate",
                ),
                CleanupReviewGroup(
                    key="visual-tags",
                    title="Normalize to 'python'",
                    subtitle="2 bookmarks affected; 1 variant tag.",
                    items=("Merge 'Python' -> 'python'",),
                    action_label="Merge 1 variant",
                ),
            ],
            on_apply=lambda keys: (
                f"Applied {len(keys)} selected group."
                if len(keys) == 1
                else f"Applied {len(keys)} selected groups."
            ),
            on_restore=lambda: True,
        )
        results.append(
            capture_tk_window(
                cleanup_dialog,
                output_dir,
                "desktop-cleanup-review",
                ("Duplicate Review", "Apply selected", "Restore last safepoint", "Remove #505"),
            )
        )
        destroy_window(cleanup_dialog)

        read_later_dialog = ReadLaterQueueDialog(
            root,
            bookmark_manager=app.bookmark_manager,
            on_changed=app._refresh_all,
            on_open_url=lambda _url: True,
        )
        results.append(
            capture_tk_window(
                read_later_dialog,
                output_dir,
                "desktop-read-later-queue",
                ("Read Later Queue", "Open Next", "Mark Done", "Visual Regression Guide"),
            )
        )
        destroy_window(read_later_dialog)

        trash_root = data_dir / "visual-trash-library"
        trash_root.mkdir(parents=True, exist_ok=True)
        trash_manager = BookmarkManager(
            CategoryManager(filepath=trash_root / "categories.json"),
            TagManager(filepath=trash_root / "tags.json"),
            filepath=trash_root / "master_bookmarks.json",
        )
        archived_trash = trash_manager.add_bookmark(
            Bookmark(
                id=701,
                url="https://example.com/archived-trash-fixture",
                title="Archived research fixture",
                category="Research",
                is_archived=True,
            )
        )
        active_trash = trash_manager.add_bookmark(
            Bookmark(
                id=702,
                url="https://example.com/active-trash-fixture",
                title="Active reading fixture",
                category="Reading",
            )
        )
        trash_manager.move_to_trash(archived_trash.id)
        trash_manager.move_to_trash(active_trash.id)
        trash_dialog = TrashDialog(root, trash_manager, on_change=lambda: None)
        _fit_for_capture(
            trash_dialog, 860, 570, screen_width=1280, screen_height=720,
        )
        trash_dialog.update()
        _prepare_background_window(trash_dialog)
        assert_actionable_controls_inside(trash_dialog)
        assert_named_controls_visible(
            trash_dialog,
            ("Restore Selected", "Purge Selected", "Purge All", "Close"),
        )
        assert_widget_inside(trash_dialog, trash_dialog.footer, "trash footer")
        assert_widgets_do_not_overlap(
            trash_dialog.body,
            trash_dialog.footer,
            "trash body/footer",
        )
        results.append(
            capture_tk_window(
                trash_dialog,
                output_dir,
                "desktop-trash-workspace-1280x720",
                (
                    "Trash",
                    "Archived research fixture",
                    "Archived",
                    "Restore Selected",
                    "Purge Selected",
                    "Purge All",
                    "Close",
                ),
            )
        )
        destroy_window(trash_dialog)

        dead_link = trash_manager.add_bookmark(
            Bookmark(
                id=703,
                url="https://example.com/moved-link-fixture",
                title="Moved reference fixture",
                category="Research",
            )
        )
        dead_link_results = trash_root / "dead_links.json"
        dead_link_results.write_text(
            json.dumps([{
                "bookmark_id": dead_link.id,
                "url": dead_link.url,
                "status": 200,
                "error": "redirect",
                "redirect_to": "https://example.com/new-home-fixture",
                "detected_at": "2026-01-02T09:30:00",
            }]),
            encoding="utf-8",
        )
        dead_links_dialog = DeadLinksDialog(
            root,
            trash_manager,
            scanner=DeadLinkScanner(
                get_bookmarks=trash_manager.get_all_bookmarks,
                results_file=dead_link_results,
            ),
            command_stack=app.command_stack,
            review=lambda *_args: None,
            create_safepoint=lambda _label: None,
            post_to_ui=lambda callback: callback(),
            on_change=lambda: None,
        )
        _fit_for_capture(
            dead_links_dialog, 1040, 700, screen_width=1280, screen_height=720,
        )
        dead_links_dialog.update()
        _prepare_background_window(dead_links_dialog)
        assert_actionable_controls_inside(dead_links_dialog)
        dead_link_actions = (
            "Retry", "Mark good", "Open domain root", "Open archived copy",
            "Use new addresses", "Move to Trash", "Save URL", "Close",
        )
        assert_named_controls_visible(dead_links_dialog, dead_link_actions)
        results.append(
            capture_tk_window(
                dead_links_dialog,
                output_dir,
                "desktop-dead-links-1280x720",
                ("Dead links", "Moved reference fixture", "Moved", *dead_link_actions),
            )
        )
        destroy_window(dead_links_dialog)

        saved_searches = SavedSearchStore(trash_root / "saved_searches.json")
        saved_searches.add("Python guides", "tag:python has:notes")
        saved_searches.add("To read this week", "is:unread after:2026-01-01")
        saved_searches.remember("domain:example.com")
        saved_searches_dialog = SavedSearchesDialog(
            root, saved_searches, run=lambda _query: None,
        )
        saved_searches_dialog.update()
        _prepare_background_window(saved_searches_dialog)
        assert_actionable_controls_inside(saved_searches_dialog)
        saved_search_actions = (
            "Run", "Save as new", "Save changes", "Move up", "Move down", "Delete",
            "Undo delete", "Start a new list", "Clear recent searches", "Close",
        )
        assert_named_controls_visible(saved_searches_dialog, saved_search_actions)
        results.append(
            capture_tk_window(
                saved_searches_dialog,
                output_dir,
                "desktop-saved-searches",
                ("Saved searches", "Python guides", "2 saved searches.", *saved_search_actions),
            )
        )
        destroy_window(saved_searches_dialog)

        smart_collections = SmartCollectionManager(trash_root / "smart_collections.json")
        research = smart_collections.create(
            "Research reading", SmartCollectionFilter(categories=["Research"], after="2020-01-01"),
        )
        smart_collections_dialog = SmartCollectionsDialog(
            root, smart_collections,
            get_bookmarks=trash_manager.get_all_bookmarks,
            post_to_ui=app._post_to_ui,
            apply=lambda _collection: None,
            on_change=lambda: None,
        )
        _fit_for_capture(
            smart_collections_dialog, 1000, 680, screen_width=1280, screen_height=720,
        )
        counted_by = time.monotonic() + 10
        while smart_collections_dialog.tree.set(research.id, "matches") == "…":
            if time.monotonic() > counted_by:
                raise RuntimeError("smart collection matches were never counted")
            root.update()
            time.sleep(0.02)
        smart_collections_dialog.update()
        _prepare_background_window(smart_collections_dialog)
        assert_actionable_controls_inside(smart_collections_dialog)
        smart_collection_actions = (
            "Show in library", "Count matches", "Save as new", "Save changes", "Clear form",
            "Delete", "Undo delete", "Start a new list", "Close",
        )
        assert_named_controls_visible(smart_collections_dialog, smart_collection_actions)
        results.append(
            capture_tk_window(
                smart_collections_dialog,
                output_dir,
                "desktop-smart-collections-1280x720",
                ("Smart collections", "Research reading", "1 smart collection.",
                 *smart_collection_actions),
            )
        )
        destroy_window(smart_collections_dialog)

        archived_copy = trash_manager.get_all_bookmarks()[0]
        snapshot_file = trash_root / "snapshots" / f"{archived_copy.id}.html"
        snapshot_file.parent.mkdir(parents=True, exist_ok=True)
        snapshot_file.write_text("<html><body>Saved page</body></html>", encoding="utf-8")
        trash_manager.update_bookmark(archived_copy.id, snapshot_path=str(snapshot_file))
        archive_storage = ArchiveStorageDialog(
            root, trash_manager,
            package_dir=trash_root / "backups" / "archive",
            save_package_dir=lambda _folder: None,
            post_to_ui=app._post_to_ui,
            on_change=lambda: None,
        )
        apply_screen_aware_geometry(
            archive_storage, 1000, 700, screen_width=1280, screen_height=720,
        )
        measured_by = time.monotonic() + 10
        while not archive_storage.tree.get_children(""):
            if time.monotonic() > measured_by:
                raise RuntimeError("saved copies were never measured")
            root.update()
            time.sleep(0.02)
        archive_storage.update()
        _prepare_background_window(archive_storage)
        assert_actionable_controls_inside(archive_storage)
        archive_storage_actions = (
            "Recapture without media", "Remove saved copies", "Undo last cleanup", "Select all",
            "Restore from a package", "Change package folder", "Close",
        )
        assert_named_controls_visible(archive_storage, archive_storage_actions)
        results.append(
            capture_tk_window(
                archive_storage,
                output_dir,
                "desktop-archive-storage-1280x720",
                ("Archive storage", "1 saved copy", *archive_storage_actions),
            )
        )
        destroy_window(archive_storage)

        export_dialog = SelectiveExportDialog(root, app.bookmark_manager)
        results.append(
            capture_tk_window(
                export_dialog,
                output_dir,
                "desktop-export-dialog",
                ("Export Bookmarks", "Choose a format", "Choose categories"),
            )
        )
        destroy_window(export_dialog)

        article_text = (
            "Visual regression checks keep premium desktop surfaces honest. "
            "They catch blank captures, missing labels, and controls that drift "
            "outside their expected frame before release packaging."
        )
        extracted_path = APP_DIR / "extracted" / "visual-smoke-reader.txt"
        extracted_path.parent.mkdir(parents=True, exist_ok=True)
        extracted_path.write_text(article_text, encoding="utf-8")
        reader_bookmark = Bookmark(
            id=504,
            url="https://example.com/reader",
            title="Reader QA Notes",
            category="Research",
            extracted_text_path=str(extracted_path),
            custom_data={"reader_suitability": {"reason": "readable", "words": 420}},
        )
        reader_store = ReaderAnnotationStore(APP_DIR / "reader_annotations_visual.json")
        reader_store.add_from_text(504, article_text, 0, 25, color="yellow", note="Visual smoke highlight")
        reader_dialog = ReaderViewDialog(root, reader_bookmark, store=reader_store)
        results.append(
            capture_tk_window(
                reader_dialog,
                output_dir,
                "desktop-reader-view",
                ("Reader QA Notes", "Highlights", "Select text in the reader"),
            )
        )
        destroy_window(reader_dialog)
        reader_dialog = ReaderViewDialog(root, reader_bookmark, store=reader_store)
        reader_dialog.highlight_list.selection_set(0)
        reader_dialog._delete_selected_highlight()
        reader_dialog.update()
        results.append(
            capture_tk_window(
                reader_dialog,
                output_dir,
                "desktop-reader-highlight-deleted",
                ("Reader QA Notes", "Undo", "Highlight deleted"),
            )
        )
        reader_dialog._undo_deleted_highlight()
        if reader_store.get(reader_dialog.highlight_ids[0]) is None:
            raise VisualSmokeError("Reader highlight undo did not restore the deleted record")
        destroy_window(reader_dialog)

        reader_store.add_from_text(
            sample_bookmarks[0].id,
            article_text,
            26,
            66,
            color="green",
            note="Review from the collection workspace",
        )
        highlight_review = HighlightReviewDialog(
            root,
            get_bookmarks=app.bookmark_manager.get_all_bookmarks,
            open_reader=lambda _highlight: None,
            show_bookmark=lambda _bookmark_id: None,
            on_change=lambda: None,
            open_store=lambda: reader_store,
        )
        _fit_for_capture(
            highlight_review, 780, 640, screen_width=1280, screen_height=720,
        )
        highlight_review.update()
        _prepare_background_window(highlight_review)
        assert_actionable_controls_inside(highlight_review)
        highlight_review_actions = (
            "Forgot it", "Barely remembered", "Remembered", "Know it well", "Skip for now",
            "Undo last answer", "Show in library", "Open in Reader View", "Close",
        )
        assert_named_controls_visible(highlight_review, highlight_review_actions)
        results.append(
            capture_tk_window(
                highlight_review,
                output_dir,
                "desktop-highlight-review-1280x720",
                ("Review highlights", "Show this highlight again", *highlight_review_actions),
            )
        )
        destroy_window(highlight_review)

        highlights_workspace = HighlightsWorkspaceDialog(
            root,
            app.bookmark_manager,
            store=reader_store,
        )
        _prepare_background_window(highlights_workspace)
        assert_actionable_controls_inside(highlights_workspace)
        assert_named_controls_visible(
            highlights_workspace,
            (
                "Highlights workspace",
                "Apply filters",
                "Open source",
                "Export filtered",
                "Delete selected",
            ),
        )
        results.append(
            capture_tk_window(
                highlights_workspace,
                output_dir,
                "desktop-highlights-workspace",
                (
                    "Highlights workspace",
                    "Search saved passages",
                    "Bookmark",
                    "Highlight",
                    "Review",
                    "Export filtered",
                ),
            )
        )
        destroy_window(highlights_workspace)

        organization_rules = OrganizationRulesService(app.bookmark_manager)
        organization_rules.add_rule(
            OrganizationRule(
                name="Visual smoke tagging",
                conditions=({"field": "domain", "operator": "contains", "value": "example.com"},),
                actions=({"action": "add_tag", "value": "visual-qa"},),
            )
        )
        organization_rules_dialog = OrganizationRulesDialog(root, app.bookmark_manager)
        _prepare_background_window(organization_rules_dialog)
        assert_actionable_controls_inside(organization_rules_dialog)
        assert_named_controls_visible(
            organization_rules_dialog,
            ("Organization rules", "New", "Preview", "Apply preview", "Import", "Export"),
        )
        results.append(
            capture_tk_window(
                organization_rules_dialog,
                output_dir,
                "desktop-organization-rules",
                (
                    "Organization rules",
                    "Preview deterministic",
                    "Conditions",
                    "Actions",
                    "Apply preview",
                ),
            )
        )
        destroy_window(organization_rules_dialog)

        changed_article_text = (
            "The source was re-extracted with a replacement introduction. "
            "Saved notes remain available even when their original passage disappears."
        )
        extracted_path.write_text(changed_article_text, encoding="utf-8")
        reader_dialog = ReaderViewDialog(root, reader_bookmark, store=reader_store)
        reader_dialog.highlight_list.selection_set(0)
        reader_dialog._on_highlight_selected()
        _prepare_background_window(reader_dialog)
        assert_named_controls_visible(
            reader_dialog,
            ("Relink orphan to selection", "Delete highlight", "Undo"),
        )
        results.append(
            capture_tk_window(
                reader_dialog,
                output_dir,
                "desktop-reader-orphaned-highlight",
                (
                    "Reader QA Notes",
                    "ORPHAN",
                    "Orphaned highlight",
                    "Relink orphan to selection",
                    "Undo",
                ),
            )
        )
        destroy_window(reader_dialog)

        verify_graph_viewports(root, theme_manager, sample_bookmarks)
        _apply_theme(theme_manager, "github_dark")
        graph_dialog = GraphViewDialog(root, sample_bookmarks)
        _prepare_background_window(graph_dialog)
        assert_graph_labels_visible(graph_dialog)
        assert_named_controls_visible(
            graph_dialog,
            ("Bookmark Graph", "Legend", "Selected", "Arrow keys navigate"),
        )
        assert_widget_inside(graph_dialog, graph_dialog.status, "graph keyboard help")
        results.append(
            capture_tk_window(
                graph_dialog,
                output_dir,
                "desktop-graph-view",
                ("Bookmark Graph", "Legend", "Selected"),
            )
        )
        destroy_window(graph_dialog)

        # Last, so none of the captures above can pick up an expanded string.
        from scripts.pseudo_locale_surfaces import SurfaceFixtures

        results.extend(verify_pseudo_locale(
            SurfaceFixtures(
                root=root,
                app=app,
                theme_manager=theme_manager,
                bookmarks=sample_bookmarks,
                dependencies=dependencies,
                credentials=credential_manager,
                new_credential=visual_credential,
                library=trash_manager,
                dead_links_file=dead_link_results,
                saved_searches=saved_searches,
                smart_collections=smart_collections,
                reader_bookmark=reader_bookmark,
                reader_store=reader_store,
            ),
            output_dir,
        ))
    finally:
        try:
            app._on_close()
        except Exception:
            destroy_window(root)

    return results


def extension_init_script() -> str:
    return """
(() => {
  const config = { apiPort: 8765, apiToken: "visual-token", defaultCategory: "Research" };
  const activeTab = { id: 42, url: "https://example.com/visual-regression", title: "Visual QA Handbook" };
  const storageArea = {
    get(keys, callback) {
      const values = { ...config };
      if (typeof callback === "function") { callback(values); return undefined; }
      return Promise.resolve(values);
    },
    set(values, callback) {
      Object.assign(config, values || {});
      if (typeof callback === "function") callback();
      return Promise.resolve();
    }
  };
  const api = {
    storage: { local: storageArea },
    tabs: {
      query(queryInfo, callback) {
        if (typeof callback === "function") { callback([activeTab]); return undefined; }
        return Promise.resolve([activeTab]);
      },
      onActivated: { addListener() {} }
    },
    scripting: {
      executeScript(details, callback) {
        const result = [{ result: { exact: "Selected passage from the active page." } }];
        if (typeof callback === "function") { callback(result); return undefined; }
        return Promise.resolve(result);
      }
    },
    readingList: {
      query() {
        return Promise.resolve([{ url: "https://example.com/read-later", title: "Read Later Item", hasBeenRead: false }]);
      }
    },
    runtime: {
      lastError: null,
      getURL(path) { return `http://127.0.0.1:8765/__extension/${path}`; },
      sendMessage(message) {
        if (message && message.type === "bop:get-config") {
          return Promise.resolve({ ok: true, config: { ...config } });
        }
        if (message && message.type === "bop:set-api-token") {
          config.apiToken = String(message.apiToken || "");
          return Promise.resolve({ ok: true });
        }
        return Promise.resolve({ ok: false });
      },
      openOptionsPage(callback) {
        if (typeof callback === "function") callback();
        return Promise.resolve();
      }
    }
  };
  window.chrome = api;
  window.browser = api;
})();
"""


def fulfill_api(route) -> None:
    url = route.request.url
    sample_bookmarks = [
        {
            "id": 501,
            "url": "https://example.com/visual-regression",
            "title": "Visual QA Handbook",
            "category": "Research",
        },
        {
            "id": 502,
            "url": "https://docs.python.org/3/library/tkinter.html",
            "title": "Tkinter Reference",
            "category": "Development",
        },
    ]
    if "/__extension/categories.json" in url:
        payload = ["Research", "Development", "Browsers", "Read Later"]
    elif "/stats" in url:
        payload = {"total_bookmarks": len(sample_bookmarks)}
    elif "/digest" in url:
        payload = {"sections": [{"title": "Rediscover", "bookmarks": sample_bookmarks[:1]}]}
    elif "/search" in url:
        payload = {"results": sample_bookmarks}
    elif "/bookmarks" in url and route.request.method == "POST":
        payload = {"id": 999, "status": "created"}
        route.fulfill(status=201, content_type="application/json", body=json.dumps(payload))
        return
    elif "/bookmarks" in url:
        payload = {"bookmarks": sample_bookmarks}
    else:
        payload = {"name": "Bookmark Organizer Pro", "version": "6.11.0"}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))


def check_browser_layout(page, surface: ExtensionSurface) -> None:
    body_text = page.locator("body").inner_text(timeout=5000)
    require_text(surface.name, body_text, surface.expected_text)
    overflow = page.evaluate(
        """() => ({
            scrollWidth: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth),
            clientWidth: document.documentElement.clientWidth
        })"""
    )
    if overflow["scrollWidth"] > overflow["clientWidth"] + 1:
        raise VisualSmokeError(
            f"{surface.name} has horizontal overflow: {overflow['scrollWidth']} > {overflow['clientWidth']}"
        )
    if surface.html_file == "popup.html":
        hint = page.locator(".choice-group .field-hint").first
        metrics = hint.evaluate(
            """(node) => {
                const style = getComputedStyle(node);
                return {
                    text: node.textContent || '',
                    clientHeight: node.clientHeight,
                    scrollHeight: node.scrollHeight,
                    overflow: style.overflow,
                    textOverflow: style.textOverflow,
                    lineClamp: style.webkitLineClamp,
                };
            }"""
        )
        if metrics["scrollHeight"] > metrics["clientHeight"] + 1:
            raise VisualSmokeError(f"{surface.name} helper text is vertically clipped")
        if metrics["overflow"] == "hidden" or metrics["textOverflow"] == "ellipsis" or metrics["lineClamp"] not in {"none", "normal"}:
            raise VisualSmokeError(f"{surface.name} helper text is still truncated")
        require_text(surface.name, metrics["text"], ("sanitized", "cookies"))


def run_extension_smoke(output_dir: Path) -> list[CaptureResult]:
    from playwright.sync_api import sync_playwright

    results: list[CaptureResult] = []
    errors: list[str] = []
    extension_dir = ROOT / "browser-extension"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for surface in EXTENSION_SURFACES:
                context = browser.new_context(
                    viewport={"width": surface.viewport[0], "height": surface.viewport[1]},
                    color_scheme=surface.color_scheme,
                )
                context.add_init_script(extension_init_script())
                context.route("http://127.0.0.1:8765/**", fulfill_api)
                page = context.new_page()
                page.on("console", lambda message: errors.append(f"{surface.name}: {message.text}") if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(f"{surface.name}: {error}"))
                page.goto((extension_dir / surface.html_file).as_uri(), wait_until="domcontentloaded")
                if surface.click_selector:
                    page.locator(surface.click_selector).click()
                page.wait_for_timeout(350)
                check_browser_layout(page, surface)
                output_path = output_dir / f"{surface.name}.png"
                page.screenshot(path=str(output_path), full_page=False)
                width, height = assert_image_healthy(
                    output_path,
                    min_width=min(240, surface.viewport[0]),
                    min_height=min(180, surface.viewport[1]),
                )
                results.append(CaptureResult(surface.name, output_path, width, height))
                context.close()
        finally:
            browser.close()

    if errors:
        raise VisualSmokeError("Extension console/page errors:\n" + "\n".join(errors))
    return results


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    output_dir = args.output.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    temp_data = None
    if args.data_dir:
        data_dir = args.data_dir.resolve()
    else:
        temp_data = tempfile.TemporaryDirectory(prefix="bop-visual-data-", ignore_cleanup_errors=True)
        data_dir = Path(temp_data.name).resolve()

    watchdog = ScriptWatchdog(
        "visual-smoke",
        total_timeout=args.total_timeout,
        phase_timeout=args.phase_timeout,
        artifact_dir=output_dir,
    )
    background_errors: list[str] = []
    previous_thread_hook = threading.excepthook

    def _record_thread_error(args: threading.ExceptHookArgs) -> None:
        background_errors.append(
            f"{args.thread.name}: {args.exc_type.__name__}: {args.exc_value}"
        )

    threading.excepthook = _record_thread_error
    # Whatever the user is doing must still be in front when this finishes.
    foreground_before = _foreground_window()
    # Some windows map themselves while they are built, before the capture
    # helper parks them, so the lock goes on before the first one.
    lock_foreground()
    focus_checked = False
    try:
        results: list[CaptureResult] = []
        if args.surface in {"all", "desktop"}:
            watchdog.phase("desktop-surfaces")
            results.extend(run_desktop_smoke(output_dir, data_dir))
            if background_errors:
                raise VisualSmokeError(
                    "Desktop background thread errors:\n"
                    + "\n".join(background_errors)
                )
            watchdog.check("desktop surface capture")
        if args.surface in {"all", "extension"}:
            watchdog.phase("extension-surfaces")
            results.extend(run_extension_smoke(output_dir))
            watchdog.check("extension surface capture")

        summary = {
            "output_dir": str(output_dir),
            "captures": [
                {"name": result.name, "path": str(result.path), "width": result.width, "height": result.height}
                for result in results
            ],
        }
        focus_checked = True
        _assert_foreground_unchanged(foreground_before)
        watchdog.finish()
        print(json.dumps(summary, indent=2))
        return 0
    except VisualSmokeError as exc:
        watchdog.fail(exc)
        print(f"visual smoke failed: {exc}", file=sys.stderr)
        return 1
    except BaseException as exc:
        watchdog.fail(exc)
        print(f"visual smoke failed: {exc}", file=sys.stderr)
        return 1
    finally:
        threading.excepthook = previous_thread_hook
        unlock_foreground()
        if temp_data is not None:
            release_log_files_under(temp_data.name)
            temp_data.cleanup()
        # A run that stole focus and then failed is exactly the run the user
        # notices, so this is checked on every exit rather than only on the
        # successful one. It reports rather than raises: the failure that got
        # us here is the more useful thing to keep.
        if not focus_checked:
            try:
                _assert_foreground_unchanged(foreground_before)
            except VisualSmokeError as focus_exc:
                print(f"visual smoke focus contract: {focus_exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
