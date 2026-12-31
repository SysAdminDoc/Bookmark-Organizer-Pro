"""Desktop bootstrap helpers for DPI, optional dependencies, icons, and window chrome."""

from __future__ import annotations

import base64
import ctypes
import sys
import tkinter as tk
from pathlib import Path
from typing import Optional

from bookmark_organizer_pro.constants import APP_DIR, IS_WINDOWS
from bookmark_organizer_pro.logging_config import log

SOURCE_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
ASSETS_DIR = BUNDLE_ROOT / "assets"


# =============================================================================
# DPI AWARENESS - Windows High DPI support
# =============================================================================
PROCESS_SYSTEM_DPI_AWARE = 1


def setup_dpi_awareness(windll=None) -> str:
    """Make the process system DPI aware, so Windows sizes each window for its monitor.

    Tk sets its scaling once, from the system DPI, and never follows a window
    onto a monitor at another scale. Measured with Tk 9.0.5: per-monitor aware,
    11-point text on a 100% monitor beside a 125% primary drew 25% too big.
    System aware, Windows scales the window for that monitor, so text keeps its
    real size on every screen (a little softer off the primary one) and a
    dialog on another monitor is sized for that monitor too.

    Returns the mode that took effect: "system", "legacy" or "unchanged".
    """
    if windll is None:
        if not IS_WINDOWS:
            return "unchanged"
        windll = ctypes.windll
    try:
        result = windll.shcore.SetProcessDpiAwareness(PROCESS_SYSTEM_DPI_AWARE)
    except (AttributeError, OSError):
        result = None  # shcore arrived in Windows 8.1
    if result == 0:
        log.debug("DPI awareness set: system DPI aware")
        return "system"
    if result is not None:
        # E_ACCESSDENIED: a manifest or an earlier call already chose the mode.
        log.debug(f"DPI awareness left as it was: SetProcessDpiAwareness returned {result & 0xFFFFFFFF:#010x}")
        return "unchanged"
    try:
        if windll.user32.SetProcessDPIAware():
            log.debug("DPI awareness set: DPI aware (legacy)")
            return "legacy"
    except (AttributeError, OSError) as e:
        log.warning(f"Could not set DPI awareness: {e}")
    return "unchanged"

# =============================================================================
# DEPENDENCY MANAGEMENT - Professional first-run experience
# =============================================================================
# IMPORT DEPENDENCIES (after check)
# =============================================================================
def import_dependencies():
    """Import dependencies after they've been checked/installed"""
    global BeautifulSoup, requests, HAS_PIL, Image, ImageTk, ImageDraw, ImageFont
    
    from bs4 import BeautifulSoup
    import requests
    
    try:
        from PIL import Image, ImageTk, ImageDraw, ImageFont
        Image.MAX_IMAGE_PIXELS = 20_000_000
        HAS_PIL = True
    except ImportError:
        HAS_PIL = False
        log.warning("Pillow not available - some image features disabled")
    

# Placeholder globals until import
BeautifulSoup = None
requests = None
HAS_PIL = False
Image = None
ImageTk = None
ImageDraw = None
ImageFont = None

# =============================================================================
# DISTRIBUTION - Application Icon and About Dialog
# =============================================================================

# Base64 encoded application icon (64x64 PNG)
APP_ICON_BASE64 = """iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAABz0lEQVR4nO2bSXICMQxFnVTOAAtYwak4IadKVmGRXIKsXNWleJA1urHtsHW//4W9JRSEAQr82Y52eF0eWI/+/v4MqlNdZIRwT20DFEZVFI4RNoI0cE0hUOkjBAZxFI4hGvEO7cAT/ES87MM8Baf4dRBis8swkuMbolhA1rif74/R4cjcTxfm8dHTBjaAjOv/JaROtlNcO+gDdjL6mew9aIM2Jv4DKbuD4lBStzulG/Vud9o3zucLs9WU4we0Dq41+hDWjoiAbUDr7L6mZqe5RNQ7I7U1Z/lr3AL+IuwfALCAO8CvPlnwKt1fwjUFwnwnFz6fIFCJMC7AG/cDMjx994Gyyege0FEitZKw2PUix8UzAyAoraiLQVDlt8CbgbkVfdc/ZQKBlg9meFFnA4DXA3wjn9KkYCyAVZ9gHNpi0JJl1sCsvjj+WpuxJaqAVopqAnWNqGmxzQBPZEeSWgaIJkCrDiNLeF+c5QiyCoNXQO4KeAIkTChVz8qARQTpKIseReoBHoLjJggHV+Kmdh6xXuA5t7VGFv0OcFZUHtOcHRwD9SfFN0yUxqoC8PqAbOkgVMHuwl6m8CdP94YkRgEsuw7Q5Bl3xqrMeN7g0GwOH9PBaSF+GcDqAAAAABJRU5ErkJggg=="""

def get_embedded_icon() -> Optional[bytes]:
    """
    Get the embedded application icon as PNG bytes.
    
    Returns:
        Optional[bytes]: PNG icon data or None if unavailable
    """
    try:
        return base64.b64decode(APP_ICON_BASE64.strip())
    except Exception:
        return None


def set_window_icon(window: tk.Tk) -> bool:
    """
    Set the application icon on a Tk window.
    
    Tries multiple methods in order:
    1. Embedded base64 icon (cross-platform)
    2. External .ico file (Windows)
    3. External .png file (all platforms)
    
    Args:
        window: Tk or Toplevel window
        
    Returns:
        bool: True if icon was set successfully
    """
    # Method 1: Try embedded icon with PIL
    if HAS_PIL:
        try:
            icon_data = get_embedded_icon()
            if icon_data:
                from PIL import Image, ImageTk
                from io import BytesIO
                
                img = Image.open(BytesIO(icon_data))
                photo = ImageTk.PhotoImage(img)
                window.iconphoto(True, photo)
                window._app_icon_ref = photo  # Prevent garbage collection
                log.debug("Set window icon from embedded data")
                return True
        except Exception as e:
            log.debug(f"Could not set embedded icon: {e}")
    
    # Method 2: Try external .ico file (Windows)
    if IS_WINDOWS:
        ico_paths = [
            ASSETS_DIR / "bookmark_organizer.ico",
            Path(sys.executable).parent / "bookmark_organizer.ico",
            Path(sys.executable).parent / "assets" / "bookmark_organizer.ico",
            APP_DIR / "bookmark_organizer.ico",
        ]
        for ico_path in ico_paths:
            if ico_path.exists():
                try:
                    window.iconbitmap(str(ico_path))
                    log.debug(f"Set window icon from {ico_path}")
                    return True
                except Exception as e:
                    log.debug(f"Could not load ico from {ico_path}: {e}")
    
    # Method 3: Try external .png file
    if HAS_PIL:
        png_paths = [
            ASSETS_DIR / "bookmark_organizer.png",
            Path(sys.executable).parent / "bookmark_organizer.png",
            Path(sys.executable).parent / "assets" / "bookmark_organizer.png",
            APP_DIR / "bookmark_organizer.png",
        ]
        for png_path in png_paths:
            if png_path.exists():
                try:
                    from PIL import Image, ImageTk
                    img = Image.open(png_path)
                    photo = ImageTk.PhotoImage(img)
                    window.iconphoto(True, photo)
                    window._app_icon_ref = photo
                    log.debug(f"Set window icon from {png_path}")
                    return True
                except Exception as e:
                    log.debug(f"Could not load png from {png_path}: {e}")
    
    log.debug("Could not set window icon")
    return False


# =============================================================================
# Helper: Dark Title Bar (Windows 10/11)
# =============================================================================
def set_dark_title_bar(window, is_dark: Optional[bool] = None):
    """Match Windows title-bar chrome to the active application theme."""
    if not IS_WINDOWS:
        return
    try:
        if is_dark is None:
            try:
                from bookmark_organizer_pro.theme_runtime import get_theme_manager

                is_dark = get_theme_manager().current_theme.is_dark
            except Exception:
                is_dark = True
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1 if is_dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), 4)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(value), 4)
    except Exception:
        pass
