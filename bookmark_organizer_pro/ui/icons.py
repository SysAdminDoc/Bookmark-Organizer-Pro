"""Line icons drawn from the platform icon font.

Windows 11 ships Segoe Fluent Icons and Windows 10 ships Segoe MDL2 Assets,
with the same code points for everything used here. Anywhere else the icons
fall back to plain symbols, so a label never shows an empty box.
"""

from __future__ import annotations

import tkinter as tk
from typing import Dict, Optional, Tuple

ICON_FONT_FAMILIES = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

# name: (icon font code point, fallback symbol)
ICONS: Dict[str, Tuple[str, str]] = {
    "add": ("\ue710", "+"),
    "bell": ("\uea8f", "◔"),
    "book": ("\ue736", "▣"),
    "check": ("\ue73e", "✓"),
    "chevron_down": ("\ue70d", "⌄"),
    "chevron_right": ("\ue76c", "›"),
    "chevron_up": ("\ue70e", "⌃"),
    "clock": ("\ue823", "◷"),
    "close": ("\ue711", "×"),
    "delete": ("\ue74d", "×"),
    "download": ("\ue896", "↓"),
    "edit": ("\ue70f", "✎"),
    "filter": ("\ue71c", "⌯"),
    "flag": ("\ue7c1", "⚑"),
    "highlight": ("\ue7e6", "✎"),
    "import": ("\ue8b5", "↓"),
    "library": ("\ue8f1", "⌂"),
    "link": ("\ue71b", "⛓"),
    "more": ("\ue712", "⋯"),
    "open": ("\ue8a7", "↗"),
    "pin": ("\ue718", "◆"),
    "search": ("\ue721", "⌕"),
    "settings": ("\ue713", "⚙"),
    "sort": ("\ue8cb", "⇅"),
    "sync": ("\ue895", "↻"),
    "tag": ("\ue8ec", "◇"),
    "warning": ("\ue7ba", "!"),
}

_family_by_interp: Dict[str, Optional[str]] = {}


def icon_family(widget: tk.Misc | None = None) -> Optional[str]:
    """The installed icon font family, or None where there is none."""
    try:
        interp = str(widget.tk) if widget is not None else ""
    except Exception:
        interp = ""
    if interp in _family_by_interp:
        return _family_by_interp[interp]
    family = None
    try:
        from tkinter import font as tkfont

        installed = set(tkfont.families(widget) if widget is not None else tkfont.families())
        family = next((name for name in ICON_FONT_FAMILIES if name in installed), None)
    except Exception:
        family = None
    _family_by_interp[interp] = family
    return family


def icon_text(name: str, widget: tk.Misc | None = None) -> str:
    """The character that draws ``name`` in the font ``icon_font`` returns."""
    glyph, fallback = ICONS.get(name, ("", ""))
    return glyph if icon_family(widget) else fallback


def icon_font(size: int, widget: tk.Misc | None = None, fallback_family: str = "") -> tuple:
    """A font tuple for icons at ``size`` points."""
    family = icon_family(widget)
    if family:
        return (family, size, "normal")
    from .foundation import FONTS

    return (fallback_family or FONTS.family, size, "normal")


def icon_label(parent: tk.Misc, name: str, *, size: int = 11, fg: str, bg: str, **options) -> tk.Label:
    """A label showing one icon."""
    return tk.Label(
        parent,
        text=icon_text(name, parent),
        font=icon_font(size, parent),
        fg=fg,
        bg=bg,
        **options,
    )
