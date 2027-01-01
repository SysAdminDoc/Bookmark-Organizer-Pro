"""Antialiased rounded shapes and stable accent colors for Tk surfaces.

Tk's canvas draws polygons without antialiasing, so small rounded corners come
out ragged. These shapes are drawn once with Pillow at four times the size,
scaled down, and cached as photo images per Tk interpreter.
"""

from __future__ import annotations

import colorsys
import hashlib
from collections import OrderedDict
from typing import Dict, Tuple

from .foundation import contrast_ratio

_SUPERSAMPLE = 4
_CACHE_LIMIT = 1024
_image_cache: "OrderedDict[tuple, object]" = OrderedDict()

# Collection dots cycle through these hues, picked to stay apart from each
# other on both dark and light surfaces.
_CATEGORY_HUES = (
    268,  # violet
    212,  # blue
    135,  # green
    26,   # orange
    330,  # pink
    44,   # amber
    186,  # cyan
    215,  # slate (low saturation below)
    168,  # teal
    84,   # lime
    4,    # red
    236,  # indigo
)


def _hex(rgb: Tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(channel * 255))):02x}" for channel in rgb)


def _stable_index(text: str, modulo: int) -> int:
    digest = hashlib.blake2s(str(text or "").casefold().encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big") % modulo


def is_dark_surface(color: str) -> bool:
    """True when light text reads better than dark text on ``color``."""
    return contrast_ratio(color, "#ffffff") > contrast_ratio(color, "#000000")


def category_color(name: str, is_dark: bool) -> str:
    """A stable dot color for a collection name."""
    index = _stable_index(name, len(_CATEGORY_HUES))
    hue = _CATEGORY_HUES[index] / 360
    saturation = 0.12 if index == 7 else 0.72
    lightness = 0.64 if is_dark else 0.44
    return _hex(colorsys.hls_to_rgb(hue, lightness, saturation))


def tile_colors(seed: str, is_dark: bool) -> Tuple[str, str]:
    """Background and letter colors for a site's letter tile."""
    hue = _stable_index(seed, 360) / 360
    if is_dark:
        background = colorsys.hls_to_rgb(hue, 0.24, 0.42)
        letter = colorsys.hls_to_rgb(hue, 0.82, 0.70)
    else:
        background = colorsys.hls_to_rgb(hue, 0.92, 0.62)
        letter = colorsys.hls_to_rgb(hue, 0.34, 0.62)
    return _hex(background), _hex(letter)


def _rgba(color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    text = str(color or "").lstrip("#")
    if len(text) == 3:
        text = "".join(character * 2 for character in text)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), alpha)
    except ValueError:
        return (0, 0, 0, 0)


def _remember(key: tuple, image):
    _image_cache[key] = image
    _image_cache.move_to_end(key)
    while len(_image_cache) > _CACHE_LIMIT:
        _image_cache.popitem(last=False)
    return image


def rounded_rect_image(
    master,
    width: int,
    height: int,
    radius: int,
    fill: str,
    outline: str = "",
    outline_width: int = 1,
):
    """A rounded rectangle as a Tk photo image, or None without Pillow.

    Corners outside the shape are transparent, so the image sits on any
    background. ``outline`` draws a hairline border inside the bounds.
    """
    width, height = max(1, int(width)), max(1, int(height))
    radius = max(0, min(int(radius), width // 2, height // 2))
    key = (str(master.tk), width, height, radius, fill, outline, outline_width)
    cached = _image_cache.get(key)
    if cached is not None:
        _image_cache.move_to_end(key)
        return cached
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        return None
    scale = _SUPERSAMPLE
    big = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    box = (0, 0, width * scale - 1, height * scale - 1)
    if outline:
        draw.rounded_rectangle(box, radius=radius * scale, fill=_rgba(outline))
        inset = max(1, int(outline_width)) * scale
        inner = (inset, inset, width * scale - 1 - inset, height * scale - 1 - inset)
        draw.rounded_rectangle(
            inner, radius=max(0, (radius - outline_width) * scale), fill=_rgba(fill) if fill else (0, 0, 0, 0),
        )
        if not fill:
            # Punch the middle back out for an outline-only shape.
            mask = Image.new("L", big.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                inner, radius=max(0, (radius - outline_width) * scale), fill=255,
            )
            big.paste((0, 0, 0, 0), (0, 0), mask)
    else:
        draw.rounded_rectangle(box, radius=radius * scale, fill=_rgba(fill))
    small = big.resize((width, height), Image.Resampling.LANCZOS)
    return _remember(key, ImageTk.PhotoImage(small, master=master))


def circle_image(master, diameter: int, fill: str):
    """A filled antialiased circle, or None without Pillow."""
    return rounded_rect_image(master, diameter, diameter, diameter // 2, fill)


def favicon_image(master, path: str, size: int):
    """A site icon scaled to ``size`` pixels with rounded corners, or None."""
    key = (str(master.tk), "favicon", str(path), int(size))
    cached = _image_cache.get(key)
    if cached is not None:
        _image_cache.move_to_end(key)
        return cached
    try:
        from PIL import Image, ImageDraw, ImageTk

        from bookmark_organizer_pro.services.favicons import FAVICON_IMAGE_FORMATS

        with Image.open(path, formats=FAVICON_IMAGE_FORMATS) as source:
            icon = source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        mask = Image.new("L", (size * _SUPERSAMPLE, size * _SUPERSAMPLE), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size * _SUPERSAMPLE - 1, size * _SUPERSAMPLE - 1),
            radius=max(2, size // 5) * _SUPERSAMPLE, fill=255,
        )
        mask = mask.resize((size, size), Image.Resampling.LANCZOS)
        alpha = Image.new("L", (size, size), 0)
        alpha.paste(icon.getchannel("A"), (0, 0), mask)
        icon.putalpha(alpha)
        return _remember(key, ImageTk.PhotoImage(icon, master=master))
    except Exception:
        return None


def clear_image_cache() -> Dict[str, int]:
    """Drop every cached image, for a theme change or a test."""
    count = len(_image_cache)
    _image_cache.clear()
    return {"cleared": count}
