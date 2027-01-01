"""Centralized ttk styling for the desktop UI."""

from __future__ import annotations

import importlib
import tkinter as tk
from tkinter import ttk
from types import ModuleType
from typing import Any, Dict

from bookmark_organizer_pro.logging_config import log

from .foundation import FONTS, DesignTokens, readable_text_on


def _load_sv_ttk() -> ModuleType | None:
    try:
        return importlib.import_module("sv_ttk")
    except ImportError:
        return None
    except Exception as exc:
        log.warning(f"sv-ttk import failed: {exc}")
        return None


def _hex_luminance(value: str) -> float:
    text = str(value or "").lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return 0.0
    try:
        red = int(text[0:2], 16) / 255.0
        green = int(text[2:4], 16) / 255.0
        blue = int(text[4:6], 16) / 255.0
    except ValueError:
        return 0.0
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _sv_ttk_mode_for_colors(colors) -> str:
    return "dark" if _hex_luminance(getattr(colors, "bg_primary", "#000000")) < 0.5 else "light"


# sv-ttk binds a <<ThemeChanged>> handler (configure_colors) that calls
# tk_setPalette. Tk 8.6's palette pass recolours only widgets still on a default
# colour, but Tk 9's recolours every classic widget and pins the palette into the
# option database, which paints the sv-ttk grey over the app's own theme colours.
# This wraps the handler so its palette pass keeps the Tk 8.6 rule on any Tk.
# Returns 1 once the wrapper is in place, 0 when sv-ttk's handler is missing.
_SV_TTK_PALETTE_GUARD = """
namespace eval ::bop_palette {
    proc recolor_defaults_only {w colors} {
        upvar $colors c
        foreach dbOption [array names c] {
            set option -[string tolower $dbOption]
            if {[catch {$w configure $option} spec]} {
                continue
            }
            set current [lindex $spec 4]
            if {$current eq ""} {
                continue
            }
            set current [winfo rgb . $current]
            set class [string toupper $dbOption 0 0]
            foreach fallback [list [lindex $spec 3] [option get $w $dbOption $class]] {
                if {$fallback ne "" && ![catch {winfo rgb . $fallback} rgb] && $rgb eq $current} {
                    $w configure $option $c($dbOption)
                    break
                }
            }
        }
        foreach child [winfo children $w] {
            recolor_defaults_only $child c
        }
        return ""
    }

    # sv-ttk's original handler stays in the global namespace: its body reads
    # $ttk::theme::sv_dark::colors(...) by relative name, which Tcl 9 resolves
    # only from the namespace the proc lives in.
    proc install {} {
        if {[info procs ::bop_palette_sv_configure_colors] ne ""} {
            return 1
        }
        if {[info procs ::configure_colors] eq ""} {
            return 0
        }
        # auto_load sources palette.tcl again even when it is already loaded.
        if {[info procs ::tk::RecolorTree] eq ""} {
            auto_load ::tk::RecolorTree
        }
        if {[info procs ::tk::RecolorTree] eq ""} {
            return 0
        }
        rename ::configure_colors ::bop_palette_sv_configure_colors
        proc ::configure_colors {} {
            set stock [info body ::tk::RecolorTree]
            proc ::tk::RecolorTree {w colors} {
                tailcall ::bop_palette::recolor_defaults_only $w $colors
            }
            try {
                ::bop_palette_sv_configure_colors
            } finally {
                proc ::tk::RecolorTree {w colors} $stock
            }
        }
        return 1
    }
}
::bop_palette::install
"""


# =============================================================================
# STYLE MANAGER - Centralized ttk styling
# =============================================================================
class StyleManager:
    """
        Centralized ttk.Style configuration manager.
        
        Implements singleton pattern to manage all ttk widget styling
        consistently across the application. Applies theme colors to
        all standard and custom ttk styles.
        
        Attributes:
            style: The ttk.Style instance
            _current_theme_colors: Currently applied theme colors
        
        Methods:
            initialize(root): Initialize with root window
            apply_theme(colors): Apply theme colors to all styles
            get_treeview_tag_config(colors): Get treeview tag configuration
        
        Styled Widgets:
            - Treeview (rows, headings, selection)
            - TButton (default, Primary, Success, Danger)
            - TEntry, TCombobox (with focus states)
            - TScrollbar (vertical and horizontal)
            - TNotebook (tabs)
            - TCheckbutton, TRadiobutton
            - TProgressbar, TSeparator, TLabelframe
            - Custom: Sidebar, Card, StatusBar, Toolbar styles
        
        Example:
            >>> style_manager.initialize(root)
            >>> style_manager.apply_theme(theme.colors)
        """
    
    _instance = None
    
    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self, root: tk.Tk = None):
        if hasattr(self, '_initialized') and self._initialized:
            return
        
        self._initialized = True
        self.root = root
        self.style = ttk.Style() if root else None
        self._current_theme_colors = None
        self._sv_ttk = None
        self._sv_ttk_enabled = False
        self._base_theme_name = ""
        self._base_theme_error = ""
    
    def initialize(self, root: tk.Tk):
        """Initialize with root window"""
        self.root = root
        self.style = ttk.Style(root)
        self._sv_ttk = _load_sv_ttk()
        self._apply_fallback_base_theme()
        if self._current_theme_colors is not None:
            self.apply_theme(self._current_theme_colors)

    def _apply_fallback_base_theme(self, clear_error: bool = True):
        """Use the most customizable built-in ttk theme when sv-ttk is unavailable."""
        if not self.style:
            return
        try:
            self.style.theme_use('clam')
            self._base_theme_name = "clam"
            if clear_error:
                self._base_theme_error = ""
        except tk.TclError:
            try:
                self.style.theme_use('default')
                self._base_theme_name = "default"
                if clear_error:
                    self._base_theme_error = ""
            except tk.TclError:
                pass

    def _apply_platform_base_theme(self, colors):
        if not self.style:
            return
        if self._sv_ttk is None:
            self._sv_ttk_enabled = False
            self._apply_fallback_base_theme()
            return
        mode = _sv_ttk_mode_for_colors(colors)
        try:
            self._sv_ttk.set_theme(mode)
            self._guard_sv_ttk_palette()
            self._sv_ttk_enabled = True
            self._base_theme_name = f"sv-ttk:{mode}"
            self._base_theme_error = ""
        except Exception as exc:
            self._sv_ttk_enabled = False
            self._base_theme_error = str(exc)[:200]
            log.warning(f"sv-ttk theme application failed: {exc}")
            self._apply_fallback_base_theme(clear_error=False)

    def _guard_sv_ttk_palette(self):
        """Keep sv-ttk's palette pass off widgets the app coloured itself.

        sv-ttk sources its Tcl on the first set_theme call and its handler runs
        at the next idle, so installing the wrapper right after set_theme is in
        time. A missing handler (another sv-ttk version) is logged, not fatal.
        """
        interp = self.root.tk if self.root is not None else self.style.tk
        try:
            installed = str(interp.eval(_SV_TTK_PALETTE_GUARD)) == "1"
        except tk.TclError as exc:
            log.warning(f"sv-ttk palette guard failed: {exc}")
            return
        if not installed:
            log.warning("sv-ttk palette guard not installed: configure_colors not found")

    @property
    def native_theme_status(self) -> Dict[str, Any]:
        """Return diagnostics for the optional native ttk base theme."""
        return {
            "sv_ttk_available": self._sv_ttk is not None,
            "sv_ttk_enabled": self._sv_ttk_enabled,
            "base_theme": self._base_theme_name,
            "error": self._base_theme_error,
        }
    
    def apply_theme(self, colors):
        """Apply theme colors to all ttk widgets"""
        self._current_theme_colors = colors
        if not self.style:
            return

        self._apply_platform_base_theme(colors)
        
        # ===== GENERAL WIDGET STYLING =====
        self.style.configure(".",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            fieldbackground=colors.bg_secondary,
            font=FONTS.body(),
            borderwidth=0,
            focuscolor=colors.accent_primary,
            troughcolor=colors.bg_tertiary
        )
        
        # ===== TREEVIEW STYLING =====
        self.style.configure("Treeview",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            fieldbackground=colors.bg_primary,
            borderwidth=DesignTokens.BORDER_WIDTH,
            bordercolor=colors.border_muted,
            lightcolor=colors.border_muted,
            darkcolor=colors.border_muted,
            rowheight=DesignTokens.TREEVIEW_ROW_HEIGHT,
            font=FONTS.body(),
            relief="flat"
        )
        
        self.style.configure("Treeview.Heading",
            background=colors.bg_secondary,
            foreground=colors.text_secondary,
            borderwidth=0,
            font=FONTS.small(bold=True),
            padding=(DesignTokens.SPACE_LG, DesignTokens.SPACE_MD),
            relief="flat"
        )
        
        self.style.map("Treeview",
            background=[
                ("selected", colors.selection),
                ("disabled", colors.bg_tertiary),
                ("active", colors.bg_hover),
                ("!selected", colors.bg_primary)
            ],
            foreground=[
                ("selected", colors.text_primary),
                ("disabled", colors.text_muted),
                ("!selected", colors.text_primary)
            ],
            bordercolor=[
                ("focus", colors.border_active),
                ("!focus", colors.border_muted),
            ]
        )
        
        self.style.map("Treeview.Heading",
            background=[
                ("active", colors.bg_tertiary),
                ("!active", colors.bg_secondary)
            ],
            foreground=[
                ("active", colors.text_primary),
                ("!active", colors.text_secondary)
            ]
        )
        
        # ===== BUTTON STYLING =====
        self.style.configure("TButton",
            background=colors.bg_secondary,
            foreground=colors.text_primary,
            borderwidth=1,
            bordercolor=colors.border_muted,
            focusthickness=DesignTokens.FOCUS_RING_WIDTH,
            focuscolor=colors.border_active,
            padding=(DesignTokens.BUTTON_PAD_X, DesignTokens.BUTTON_PAD_Y),
            font=FONTS.small(bold=True)
        )
        
        self.style.map("TButton",
            background=[
                ("pressed", colors.bg_tertiary),
                ("active", colors.bg_hover),
                ("disabled", colors.bg_tertiary)
            ],
            foreground=[
                ("disabled", colors.text_muted)
            ],
            bordercolor=[
                ("focus", colors.border_active),
                ("active", colors.border_active),
                ("!focus", colors.border_muted)
            ]
        )
        
        # Primary button style
        self.style.configure("Primary.TButton",
            background=colors.accent_primary,
            foreground=readable_text_on(colors.accent_primary),
            borderwidth=DesignTokens.BORDER_WIDTH,
            bordercolor=colors.accent_primary,
            padding=(DesignTokens.SPACE_LG, DesignTokens.SPACE_SM),
            font=FONTS.small(bold=True)
        )
        
        self.style.map("Primary.TButton",
            background=[
                ("pressed", colors.selected),
                ("active", colors.selected),
                ("disabled", colors.bg_tertiary)
            ],
            foreground=[
                ("disabled", colors.text_muted),
                # Hover and press swap the background to `selected`, so the ink
                # has to be recomputed for it; keeping the resting ink here is
                # what drops the label under AA on most themes.
                ("pressed", readable_text_on(colors.selected)),
                ("active", readable_text_on(colors.selected)),
            ],
            bordercolor=[
                ("focus", colors.border_active),
                ("disabled", colors.border_muted),
                ("!focus", colors.accent_primary),
            ]
        )
        
        # Success button style
        self.style.configure("Success.TButton",
            background=colors.accent_success,
            foreground=readable_text_on(colors.accent_success),
            borderwidth=0,
            font=FONTS.small(bold=True)
        )
        
        self.style.map("Success.TButton",
            background=[
                ("pressed", colors.status_success),
                ("active", colors.status_success),
                ("disabled", colors.bg_tertiary),
            ],
            foreground=[
                ("disabled", colors.text_muted),
            ]
        )
        
        # Danger button style
        self.style.configure("Danger.TButton",
            background=colors.accent_error,
            foreground=readable_text_on(colors.accent_error),
            borderwidth=0,
            font=FONTS.small(bold=True)
        )
        
        self.style.map("Danger.TButton",
            background=[
                ("pressed", colors.status_error),
                ("active", colors.status_error),
                ("disabled", colors.bg_tertiary),
            ],
            foreground=[
                ("disabled", colors.text_muted),
                # Same reason as Primary: hover and press change the
                # background, so the ink has to be recomputed for it.
                ("pressed", readable_text_on(colors.status_error)),
                ("active", readable_text_on(colors.status_error)),
            ]
        )
        
        # ===== ENTRY STYLING =====
        self.style.configure("TEntry",
            fieldbackground=colors.bg_secondary,
            foreground=colors.text_primary,
            borderwidth=1,
            bordercolor=colors.border_muted,
            padding=DesignTokens.SPACE_SM,
            font=FONTS.body()
        )
        
        self.style.map("TEntry",
            fieldbackground=[
                ("disabled", colors.bg_tertiary),
                ("focus", colors.bg_secondary),
                ("!focus", colors.bg_secondary)
            ],
            bordercolor=[
                ("focus", colors.accent_primary),
                ("!focus", colors.border)
            ],
            foreground=[
                ("disabled", colors.text_muted),
                ("!disabled", colors.text_primary)
            ]
        )
        
        # ===== COMBOBOX STYLING =====
        self.style.configure("TCombobox",
            fieldbackground=colors.bg_secondary,
            background=colors.bg_secondary,
            foreground=colors.text_primary,
            arrowcolor=colors.text_secondary,
            borderwidth=1,
            bordercolor=colors.border_muted,
            padding=DesignTokens.SPACE_SM,
            font=FONTS.body()
        )
        
        self.style.map("TCombobox",
            fieldbackground=[
                ("disabled", colors.bg_tertiary),
                ("readonly", colors.bg_secondary),
                ("focus", colors.bg_secondary)
            ],
            selectbackground=[("!focus", colors.selection)],
            selectforeground=[("!focus", colors.text_primary)],
            bordercolor=[
                ("focus", colors.border_active),
                ("!focus", colors.border_muted)
            ],
            foreground=[
                ("disabled", colors.text_muted),
                ("!disabled", colors.text_primary),
            ],
            arrowcolor=[
                ("disabled", colors.text_muted),
                ("!disabled", colors.text_secondary),
            ]
        )
        
        # ===== SCROLLBAR STYLING =====
        self.style.configure("Vertical.TScrollbar",
            background=colors.scrollbar_bg,
            troughcolor=colors.bg_primary,
            borderwidth=0,
            arrowsize=0,
            width=10
        )
        
        self.style.map("Vertical.TScrollbar",
            background=[
                ("pressed", colors.scrollbar_thumb_hover),
                ("active", colors.scrollbar_thumb_hover),
                ("!active", colors.scrollbar_thumb)
            ]
        )
        
        # The same bar on the sidebar's darker surface.
        self.style.configure("Sidebar.Vertical.TScrollbar",
            background=colors.scrollbar_bg,
            troughcolor=colors.bg_dark,
            borderwidth=0,
            arrowsize=0,
            width=8
        )
        self.style.map("Sidebar.Vertical.TScrollbar",
            background=[
                ("pressed", colors.scrollbar_thumb_hover),
                ("active", colors.scrollbar_thumb_hover),
                ("!active", colors.scrollbar_thumb)
            ]
        )

        self.style.configure("Horizontal.TScrollbar",
            background=colors.scrollbar_bg,
            troughcolor=colors.bg_primary,
            borderwidth=0,
            arrowsize=0,
            height=10
        )
        
        self.style.map("Horizontal.TScrollbar",
            background=[
                ("pressed", colors.scrollbar_thumb_hover),
                ("active", colors.scrollbar_thumb_hover),
                ("!active", colors.scrollbar_thumb)
            ]
        )
        
        # ===== NOTEBOOK (TAB) STYLING =====
        self.style.configure("TNotebook",
            background=colors.bg_primary,
            borderwidth=0,
            tabmargins=[0, 0, 0, 0]
        )
        
        self.style.configure("TNotebook.Tab",
            background=colors.bg_secondary,
            foreground=colors.text_secondary,
            padding=(DesignTokens.SPACE_LG, DesignTokens.SPACE_SM),
            font=FONTS.small(bold=True)
        )
        
        self.style.map("TNotebook.Tab",
            background=[
                ("selected", colors.bg_primary),
                ("active", colors.bg_hover),
                ("!selected", colors.bg_secondary)
            ],
            foreground=[
                ("selected", colors.text_primary),
                ("active", colors.text_primary),
                ("!selected", colors.text_secondary)
            ],
            expand=[("selected", [0, 0, 0, 2])]
        )
        
        # ===== CHECKBUTTON STYLING =====
        self.style.configure("TCheckbutton",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            font=FONTS.body(),
            indicatorbackground=colors.bg_secondary,
            indicatorforeground=colors.accent_primary,
            focuscolor=colors.border_active
        )
        
        self.style.map("TCheckbutton",
            background=[
                ("active", colors.bg_hover),
                ("!active", colors.bg_primary)
            ],
            foreground=[
                ("disabled", colors.text_muted),
                ("!disabled", colors.text_primary)
            ],
            indicatorbackground=[
                ("selected", colors.accent_primary),
                ("!selected", colors.bg_secondary)
            ]
        )
        
        # ===== RADIOBUTTON STYLING =====
        self.style.configure("TRadiobutton",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            font=FONTS.body(),
            indicatorbackground=colors.bg_secondary,
            focuscolor=colors.border_active
        )
        
        self.style.map("TRadiobutton",
            background=[
                ("active", colors.bg_hover),
                ("!active", colors.bg_primary)
            ],
            indicatorbackground=[
                ("selected", colors.accent_primary),
                ("!selected", colors.bg_secondary)
            ]
        )
        
        # ===== PROGRESSBAR STYLING =====
        self.style.configure("TProgressbar",
            background=colors.accent_primary,
            troughcolor=colors.bg_tertiary,
            borderwidth=0,
            thickness=6
        )
        
        self.style.configure("Horizontal.TProgressbar",
            background=colors.accent_primary,
            troughcolor=colors.bg_tertiary
        )
        
        # ===== SEPARATOR STYLING =====
        self.style.configure("TSeparator",
            background=colors.border
        )
        
        # ===== LABELFRAME STYLING =====
        self.style.configure("TLabelframe",
            background=colors.bg_primary,
            borderwidth=1,
            bordercolor=colors.border_muted,
            relief="solid"
        )
        
        self.style.configure("TLabelframe.Label",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            font=FONTS.small(bold=True)
        )
        
        # ===== SPINBOX STYLING =====
        self.style.configure("TSpinbox",
            fieldbackground=colors.bg_secondary,
            background=colors.bg_tertiary,
            foreground=colors.text_primary,
            arrowcolor=colors.text_secondary,
            borderwidth=1,
            padding=DesignTokens.SPACE_SM
        )
        
        # ===== SCALE STYLING =====
        self.style.configure("TScale",
            background=colors.bg_primary,
            troughcolor=colors.bg_tertiary,
            sliderthickness=16
        )
        
        # ===== PANEDWINDOW STYLING =====
        self.style.configure("TPanedwindow",
            background=colors.bg_primary
        )
        
        # ===== CUSTOM STYLES =====
        
        # Sidebar style
        self.style.configure("Sidebar.TFrame",
            background=colors.bg_secondary
        )
        
        # Card style
        self.style.configure("Card.TFrame",
            background=colors.card_bg,
            borderwidth=DesignTokens.ELEVATION_BORDER_WIDTH,
            bordercolor=colors.card_border,
            relief="solid"
        )
        
        # Status bar style
        self.style.configure("StatusBar.TFrame",
            background=colors.bg_secondary
        )
        
        self.style.configure("StatusBar.TLabel",
            background=colors.bg_secondary,
            foreground=colors.text_secondary,
            font=FONTS.small()
        )
        
        # Toolbar style
        self.style.configure("Toolbar.TFrame",
            background=colors.bg_secondary
        )
        
        self.style.configure("Toolbar.TButton",
            background=colors.bg_secondary,
            foreground=colors.text_primary,
            borderwidth=DesignTokens.BORDER_WIDTH,
            bordercolor=colors.border_muted,
            focusthickness=DesignTokens.FOCUS_RING_WIDTH,
            focuscolor=colors.border_active,
            padding=(DesignTokens.SPACE_SM, DesignTokens.SPACE_SM)
        )
        
        self.style.map("Toolbar.TButton",
            background=[
                ("pressed", colors.bg_hover),
                ("active", colors.bg_tertiary),
                ("disabled", colors.bg_tertiary),
            ],
            foreground=[
                ("disabled", colors.text_muted),
            ],
            bordercolor=[
                ("focus", colors.border_active),
                ("active", colors.border_active),
                ("!focus", colors.border_muted),
            ]
        )
        
        # Header label style
        self.style.configure("Header.TLabel",
            background=colors.bg_primary,
            foreground=colors.text_primary,
            font=FONTS.header()
        )
        
        # Muted label style
        self.style.configure("Muted.TLabel",
            background=colors.bg_primary,
            foreground=colors.text_muted,
            font=FONTS.small()
        )
        
        self.style.configure("Section.TLabel",
            background=colors.bg_primary,
            foreground=colors.text_muted,
            font=FONTS.tiny(bold=True)
        )

        # Link label style
        self.style.configure("Link.TLabel",
            background=colors.bg_primary,
            foreground=colors.text_link,
            font=FONTS.body()
        )
        
        log.debug("Theme styles applied successfully")
    
    def get_treeview_tag_config(self, colors) -> Dict[str, Dict]:
        """Get tag configuration for treeview alternating rows and states"""
        return {
            "oddrow": {"background": colors.bg_primary},
            "evenrow": {"background": colors.bg_primary},
            "hover": {"background": colors.bg_hover},
            "focused": {"background": colors.bg_hover},
            "selected": {"background": colors.selection},
            "pinned": {"foreground": colors.accent_warning},
            "broken": {"foreground": colors.accent_error},
            "ai_processed": {"foreground": colors.ai_accent}
        }


# Global style manager instance
style_manager = StyleManager()
