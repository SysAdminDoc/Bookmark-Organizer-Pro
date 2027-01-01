"""Design-system primitives and display helpers.

These helpers are deliberately independent of Tkinter widgets. UI classes can
import them, tests can exercise them quickly, and future Qt/web frontends can
reuse the same product formatting rules.
"""

from __future__ import annotations

import colorsys
import functools
import os
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from bookmark_organizer_pro.constants import IS_MAC, IS_WINDOWS
from bookmark_organizer_pro.text_format import plural_of, pluralize

# Point sizes at 100% zoom. Zoom scales from these, so the two never drift.
BASE_FONT_SIZES: Dict[str, int] = {
    "display": 20,
    "hero": 17,
    "title": 15,
    "subtitle": 12,
    "header": 11,
    "body": 10,
    "small": 9,
    "tiny": 8,
}

# Sizes from here up use the display cut of a family that has one.
_DISPLAY_FROM_POINTS = 14


@dataclass
class FontConfig:
    """Centralized font configuration for consistent typography.

    ``strong_family`` names a semibold face. Bold text uses it at normal
    weight when the platform has one, since a true bold reads heavy at the
    small sizes a dense library uses.
    """

    family: str
    mono_family: str = ""
    display_family: str = ""
    strong_family: str = ""
    display_strong_family: str = ""
    size_display: int = BASE_FONT_SIZES["display"]
    size_hero: int = BASE_FONT_SIZES["hero"]
    size_title: int = BASE_FONT_SIZES["title"]
    size_subtitle: int = BASE_FONT_SIZES["subtitle"]
    size_header: int = BASE_FONT_SIZES["header"]
    size_body: int = BASE_FONT_SIZES["body"]
    size_small: int = BASE_FONT_SIZES["small"]
    size_tiny: int = BASE_FONT_SIZES["tiny"]
    base_sizes: Dict[str, int] = field(default_factory=lambda: dict(BASE_FONT_SIZES))

    def _font(self, size: int, bold: bool) -> Tuple[str, int, str]:
        large = size >= _DISPLAY_FROM_POINTS
        if bold:
            strong = (self.display_strong_family if large else "") or self.strong_family
            if strong:
                return (strong, size, "normal")
        regular = (self.display_family if large else "") or self.family
        return (regular, size, "bold" if bold else "normal")

    def scale(self, factor: float) -> None:
        """Set every size from its 100% base, with a floor that stays legible."""
        floors = {"display": 12, "hero": 11, "title": 10, "subtitle": 9, "header": 8,
                  "body": 8, "small": 7, "tiny": 7}
        for name, base in self.base_sizes.items():
            setattr(self, f"size_{name}", max(floors[name], int(round(base * factor))))

    def display(self, bold: bool = True) -> Tuple[str, int, str]:
        return self._font(self.size_display, bold)

    def hero(self, bold: bool = True) -> Tuple[str, int, str]:
        return self._font(self.size_hero, bold)

    def title(self, bold: bool = True) -> Tuple[str, int, str]:
        return self._font(self.size_title, bold)

    def subtitle(self, bold: bool = True) -> Tuple[str, int, str]:
        return self._font(self.size_subtitle, bold)

    def header(self, bold: bool = True) -> Tuple[str, int, str]:
        return self._font(self.size_header, bold)

    def body(self, bold: bool = False) -> Tuple[str, int, str]:
        return self._font(self.size_body, bold)

    def small(self, bold: bool = False) -> Tuple[str, int, str]:
        return self._font(self.size_small, bold)

    def tiny(self, bold: bool = False) -> Tuple[str, int, str]:
        return self._font(self.size_tiny, bold)

    def mono(self, size: Optional[int] = None) -> Tuple[str, int, str]:
        return (self.mono_family or "Consolas", size or self.size_small, "normal")

    def custom(self, size: int, bold: bool = False) -> Tuple[str, int, str]:
        return self._font(size, bold)


def _windows_font_installed(file_name: str) -> bool:
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    return os.path.exists(os.path.join(fonts, file_name))


def _system_font_families() -> Dict[str, str]:
    """The UI faces for this platform: text, display and their semibold cuts."""
    if IS_WINDOWS:
        # Windows 11 ships Segoe UI Variable with optical sizes. GDI names
        # faces by at most 31 characters, hence the cut-off display semibold.
        if _windows_font_installed("SegUIVar.ttf"):
            return {
                "family": "Segoe UI Variable Text",
                "display_family": "Segoe UI Variable Display",
                "strong_family": "Segoe UI Variable Text Semibold",
                "display_strong_family": "Segoe UI Variable Display Semib",
            }
        return {"family": "Segoe UI", "strong_family": "Segoe UI Semibold"}
    if IS_MAC:
        return {"family": "SF Pro Text", "display_family": "SF Pro Display"}
    return {"family": "DejaVu Sans"}


def get_system_font() -> str:
    """Get the best available system font for the platform."""
    return _system_font_families()["family"]


def get_mono_font() -> str:
    if IS_WINDOWS:
        return "Cascadia Mono"
    if IS_MAC:
        return "SF Mono"
    return "JetBrains Mono"


FONTS = FontConfig(mono_family=get_mono_font(), **_system_font_families())


class DesignTokens:
    """Centralized desktop design tokens.

    The scale deliberately stops at an 8 px corner radius. Text controls use
    restrained rectangular geometry rather than pill/oval treatments.
    """

    SPACE_XS = 4
    SPACE_SM = 8
    SPACE_MD = 12
    SPACE_LG = 16
    SPACE_XL = 24
    SPACE_XXL = 32
    SPACE_XXXL = 40

    RADIUS_SM = 3
    RADIUS_MD = 5
    RADIUS_LG = 8

    BORDER_WIDTH = 1
    ELEVATION_BORDER_WIDTH = 1
    ELEVATION_INSET = 1

    # Controls are 32 px tall: a 17 px line of body text plus 5 px above and
    # below and a 1 px hairline, the height desktop tools settle on.
    BUTTON_HEIGHT = 32
    BUTTON_PAD_X = 12
    BUTTON_PAD_Y = 5
    INPUT_HEIGHT = 32
    ROW_HEIGHT = 32
    TREEVIEW_ROW_HEIGHT = 56
    TABLE_HEADER_HEIGHT = 34
    HEADER_HEIGHT = 60
    SUMMARY_STRIP_HEIGHT = 112
    STATUS_BAR_HEIGHT = 28
    TOUCH_TARGET_MIN = 44
    FOCUS_RING_WIDTH = 2

    ICON_SM = 16
    ICON_MD = 20
    ICON_LG = 24

    SIDEBAR_WIDTH = 248
    SIDEBAR_MIN_WIDTH = 232
    RIGHT_SIDEBAR_WIDTH = 360
    CONTENT_PAD_X = 20
    CONTENT_PAD_Y = 16
    PANEL_PAD = 16
    CARD_PAD = 16
    SECTION_GAP = 24
    CONTROL_GAP = 8
    TOOLBAR_GAP = 8

    LINE_HEIGHT_FACTOR = 1.5

    ANIMATION_FAST = 100
    ANIMATION_NORMAL = 200
    ANIMATION_SLOW = 300

    # Desktop controls stay compact, while primary actions meet the larger
    # target used by the first-run and import flows.
    PRIMARY_TARGET_MIN = 44


# The token sizes above are pixels on a 96 DPI display. Fonts are points, and
# Tk's scaling is pixels per point, so on a scaled display text grows while a
# fixed pixel box doesn't. scaled_px grows a token by the same factor as text.
_DESIGN_PIXELS_PER_POINT = 96.0 / 72.0


def pixel_scale(widget) -> float:
    """How much larger than the 96 DPI design the display draws text."""
    from tkinter import TclError

    try:
        return max(1.0, float(widget.tk.call("tk", "scaling")) / _DESIGN_PIXELS_PER_POINT)
    except (AttributeError, TypeError, ValueError, TclError):
        # A stand-in without Tk, or a destroyed window, keeps the design size.
        return 1.0


def scaled_px(widget, value: float) -> int:
    """A design size in pixels for this display."""
    return int(round(float(value) * pixel_scale(widget)))


# Re-exported so existing UI imports keep working; the helpers live in
# text_format so non-UI callers do not have to import this package.
plural_of = plural_of
pluralize = pluralize


def format_compact_count(value: int) -> str:
    """Format count badges without creating noisy wide pills."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return "0"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if value >= 10_000:
        return f"{value // 1_000}K"
    if value >= 1_000:
        return f"{value / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(value)


def format_size(size: int) -> str:
    """Write a number of bytes the way a file manager does."""
    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{max(1, round(size / 1024)) if size else 0} KB"


def truncate_middle(text: str, max_length: int = 48) -> str:
    """Keep both ends of long URLs visible in dense rows."""
    text = str(text or "").strip()
    if len(text) <= max_length:
        return text
    if max_length <= 8:
        return text[:max_length]
    head = max(4, (max_length - 1) // 2)
    tail = max(4, max_length - head - 1)
    return f"{text[:head]}…{text[-tail:]}"


def display_or_fallback(value, fallback: str = "—") -> str:
    """Normalize blank user data before it reaches labels and table cells."""
    text = str(value or "").strip()
    return text if text else fallback


def readable_text_on(hex_color: str) -> str:
    """Pick dark or light foreground text for maximum contrast on a background.

    Uses WCAG relative-luminance contrast ratio comparison against both
    candidates and returns whichever gives the higher ratio.
    """
    try:
        color = str(hex_color or "").lstrip("#")
        if len(color) == 3:
            color = "".join(ch * 2 for ch in color)
        r, g, b = (int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except Exception:
        return "#ffffff"

    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    bg_lum = 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    # Contrast ratio against dark (#07100f ~ 0.012) and light (#ffffff = 1.0)
    dark_lum = 0.012
    light_lum = 1.0
    contrast_dark = (max(bg_lum, dark_lum) + 0.05) / (min(bg_lum, dark_lum) + 0.05)
    contrast_light = (max(bg_lum, light_lum) + 0.05) / (min(bg_lum, light_lum) + 0.05)
    return "#07100f" if contrast_dark >= contrast_light else "#ffffff"


def contrast_ratio(first: str, second: str) -> float:
    """Return the WCAG contrast ratio for two hex colors."""
    def luminance(value: str) -> float:
        text = str(value or "").lstrip("#")
        if len(text) == 3:
            text = "".join(character * 2 for character in text)
        if len(text) != 6:
            return 1.0
        try:
            channels = [int(text[index:index + 2], 16) / 255 for index in (0, 2, 4)]
        except ValueError:
            return 1.0
        linear = [
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
            for channel in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    first_luminance = luminance(first)
    second_luminance = luminance(second)
    lighter = max(first_luminance, second_luminance)
    darker = min(first_luminance, second_luminance)
    return (lighter + 0.05) / (darker + 0.05)


@functools.lru_cache(maxsize=512)
def readable_on(color: str, backgrounds: tuple[str, ...], minimum: float = 4.5) -> str:
    """``color`` made lighter or darker, keeping its hue, until it reads on every background.

    A theme's accent can be fine for a dot and too dim for text, worst on a
    selected row. Dark backgrounds lighten the color, light ones darken it.
    A color that already passes comes back unchanged.
    """
    if not backgrounds or all(contrast_ratio(color, bg) >= minimum for bg in backgrounds):
        return color
    text = str(color or "").lstrip("#")
    if len(text) == 3:
        text = "".join(character * 2 for character in text)
    try:
        red, green, blue = (int(text[index:index + 2], 16) / 255 for index in (0, 2, 4))
    except ValueError:
        return color
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    dark = sum(contrast_ratio(bg, "#000000") for bg in backgrounds) < sum(
        contrast_ratio(bg, "#ffffff") for bg in backgrounds
    )
    step = 0.01 if dark else -0.01
    while 0.0 <= lightness <= 1.0:
        lightness += step
        channels = colorsys.hls_to_rgb(hue, min(1.0, max(0.0, lightness)), saturation)
        candidate = "#" + "".join(f"{round(channel * 255):02x}" for channel in channels)
        if all(contrast_ratio(candidate, bg) >= minimum for bg in backgrounds):
            return candidate
    return "#ffffff" if dark else "#000000"
