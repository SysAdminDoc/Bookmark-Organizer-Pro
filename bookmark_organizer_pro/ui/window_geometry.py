"""Screen-aware geometry helpers for desktop dialogs and the main window."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

from bookmark_organizer_pro.constants import SETTINGS_FILE
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.settings_store import SettingsStore, load_settings
from bookmark_organizer_pro.ui.foundation import pixel_scale

#: Settings key for the main window's size, zoom, sort and column widths.
WINDOW_LAYOUT_SETTING = "window_layout"
_GEOMETRY = re.compile(r"^(\d{2,5})x(\d{2,5})\+(-?\d{1,6})\+(-?\d{1,6})$")
WorkArea = Tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class WindowGeometry:
    width: int
    height: int
    x: int
    y: int


def fit_window_geometry(
    desired_width: int,
    desired_height: int,
    screen_width: int,
    screen_height: int,
    *,
    margin: int = 24,
    minimum_width: int = 320,
    minimum_height: int = 280,
) -> WindowGeometry:
    """Return centered dimensions that never exceed the usable viewport."""
    usable_width = max(minimum_width, int(screen_width) - (2 * margin))
    usable_height = max(minimum_height, int(screen_height) - (2 * margin))
    width = min(max(minimum_width, int(desired_width)), usable_width)
    height = min(max(minimum_height, int(desired_height)), usable_height)
    return WindowGeometry(
        width=width,
        height=height,
        x=max(margin, (int(screen_width) - width) // 2),
        y=max(margin, (int(screen_height) - height) // 2),
    )


def apply_screen_aware_geometry(
    window,
    desired_width: int,
    desired_height: int,
    *,
    margin: int = 24,
    screen_width: int | None = None,
    screen_height: int | None = None,
) -> WindowGeometry:
    """Fit and apply dialog geometry, with optional deterministic smoke dimensions.

    The desired size is in 96 DPI design pixels and grows with the display,
    since text and buttons do too. The fitted size never exceeds the screen.
    """
    scale = pixel_scale(window)
    geometry = fit_window_geometry(
        int(desired_width * scale),
        int(desired_height * scale),
        screen_width if screen_width is not None else window.winfo_screenwidth(),
        screen_height if screen_height is not None else window.winfo_screenheight(),
        margin=margin,
    )
    window.geometry(
        f"{geometry.width}x{geometry.height}+{geometry.x}+{geometry.y}"
    )
    return geometry


def center_over(window, owner) -> None:
    """Center a dialog that takes its size from its content over its owner, kept on screen."""
    window.update_idletasks()
    width, height = window.winfo_reqwidth(), window.winfo_reqheight()
    x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
    y = owner.winfo_rooty() + (owner.winfo_height() - height) // 2
    x = max(0, min(x, window.winfo_screenwidth() - width))
    y = max(0, min(y, window.winfo_screenheight() - height))
    window.geometry(f"+{x}+{y}")


def parse_geometry(text: object) -> Optional[Tuple[int, int, int, int]]:
    """Width, height, x and y from a Tk geometry string like 1540x980+-1600+40."""
    match = _GEOMETRY.match(str(text or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def windows_work_area(x: int, y: int, width: int, height: int) -> Optional[WorkArea]:
    """The work area of the monitor under the window's middle, or None when no monitor is there."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        middle = wintypes.POINT(int(x + width // 2), int(y + height // 2))
        monitor = user32.MonitorFromPoint(middle, 0)  # MONITOR_DEFAULTTONULL
        if not monitor:
            return None
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        work = info.rcWork
        return (work.left, work.top, work.right, work.bottom)
    except (AttributeError, OSError, ValueError) as exc:
        log.debug(f"Monitor lookup failed: {exc}")
        return None


def restore_window_geometry(
    window,
    saved: object,
    desired_width: int,
    desired_height: int,
    *,
    margin: int = 24,
    work_area_for: Callable[[int, int, int, int], Optional[WorkArea]] | None = None,
) -> WindowGeometry:
    """Put the window back where it was, kept on a screen that is there now.

    A saved spot on a monitor that's gone falls back to a centered default.
    The size never exceeds the screen it lands on.
    """
    parsed = parse_geometry(saved)
    if parsed is not None:
        width, height, x, y = parsed
        if work_area_for is None:
            work_area_for = windows_work_area if sys.platform == "win32" else None
        if work_area_for is not None:
            area = work_area_for(x, y, width, height)
        else:
            screen_w, screen_h = window.winfo_screenwidth(), window.winfo_screenheight()
            middle_x, middle_y = x + width // 2, y + height // 2
            on_screen = 0 <= middle_x < screen_w and 0 <= middle_y < screen_h
            area = (0, 0, screen_w, screen_h) if on_screen else None
        if area is not None:
            left, top, right, bottom = area
            width = max(320, min(width, right - left))
            height = max(280, min(height, bottom - top))
            x = min(max(x, left), right - width)
            y = min(max(y, top), bottom - height)
            window.geometry(f"{width}x{height}+{x}+{y}")
            return WindowGeometry(width=width, height=height, x=x, y=y)
    return apply_screen_aware_geometry(window, desired_width, desired_height, margin=margin)


def load_window_layout(settings_file: Path = SETTINGS_FILE) -> dict:
    """The saved main-window layout, or an empty dict."""
    try:
        layout = load_settings(settings_file).get(WINDOW_LAYOUT_SETTING)
    except Exception as exc:
        log.warning(f"Could not read the saved window layout: {exc}")
        return {}
    return dict(layout) if isinstance(layout, dict) else {}


def save_window_layout(layout: dict, settings_file: Path = SETTINGS_FILE) -> bool:
    """Store the main-window layout. A failure is logged, never raised: closing must go on."""
    try:
        SettingsStore(settings_file).set(WINDOW_LAYOUT_SETTING, dict(layout))
        return True
    except Exception as exc:
        log.warning(f"Could not save the window layout: {exc}")
        return False

