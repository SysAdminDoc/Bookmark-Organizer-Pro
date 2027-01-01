"""Core themed controls used across the Tk desktop UI."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Callable, List, Optional

from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.search import SearchEngine
from bookmark_organizer_pro.tag_suggestions import (
    current_tag_query,
    normalize_tag,
    parse_tag_input,
    rank_tag_suggestions,
    tag_key,
    unique_tags,
)

from .foundation import FONTS, DesignTokens, readable_text_on, scaled_px
from .theme import ThemeColors
from .tk_interactions import accessible, make_keyboard_activatable
from .widget_runtime import get_theme


# =============================================================================
# Themed Widget Base
# =============================================================================
class ThemedWidget:
    """
        Mixin class for theme-aware widgets.
        
        Provides common functionality for widgets that need
        to respond to theme changes.
        
        Attributes:
            theme: Current ThemeColors instance
        
        Methods:
            update_theme(theme): Update widget colors
            get_theme(): Get current theme colors
        """
    
    def apply_theme(self, theme: ThemeColors):
        """Override in subclasses to apply theme"""
        pass
    
    def get_theme(self) -> ThemeColors:
        """Get current theme colors"""
        return get_theme()


# =============================================================================
# Tooltip Helper Class
# =============================================================================
class Tooltip:
    """
        Hover tooltip for widgets.
        
        Displays a tooltip after hovering over a widget for
        a configurable delay period.
        
        Attributes:
            widget: Target widget
            text: Tooltip text
            delay: Delay before showing (ms)
            tooltip_window: The tooltip toplevel window
        
        Features:
            - Configurable delay
            - Auto-positioning near cursor
            - Theme-aware styling
            - Click-to-dismiss
        
        Example:
            >>> Tooltip(button, "Click to save", delay=500)
        """
    
    def __init__(self, widget, text: str, delay: int = 350):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.tooltip_window = None
        self.scheduled_id = None
        
        # Use add='+' to ADD bindings instead of replacing existing ones
        # This prevents overwriting click handlers on buttons
        widget.bind("<Enter>", self._schedule_show, add='+')
        widget.bind("<Leave>", self._hide, add='+')
        widget.bind("<FocusIn>", self._schedule_show, add='+')
        widget.bind("<FocusOut>", self._hide, add='+')
        widget.bind("<Button-1>", self._hide, add='+')
        # A show still pending when the widget is destroyed would leave a Tcl
        # timer pointing at a deleted callback name.
        widget.bind("<Destroy>", self._on_widget_destroy, add='+')

    def _on_widget_destroy(self, event=None):
        if event is None or event.widget is self.widget:
            self._hide()

    def _schedule_show(self, event=None):
        """Schedule tooltip to show after delay"""
        self._hide()
        self.scheduled_id = self.widget.after(self.delay, self._show)
    
    def _show(self, event=None):
        """Display the tooltip"""
        if self.tooltip_window or not self.text:
            return
        
        theme = get_theme()
        
        # Get widget position
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        
        # Create tooltip window
        self.tooltip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        
        try:
            tw.attributes("-topmost", True)
            tw.attributes("-alpha", 0.96)
        except Exception:
            pass

        # Style the tooltip with subtle shadow border
        outer = tk.Frame(tw, bg=theme.text_muted, bd=0, padx=1, pady=1)
        outer.pack()
        frame = tk.Frame(outer, bg=theme.border, bd=0, padx=1, pady=1)
        frame.pack()

        label = tk.Label(
            frame, text=self.text, bg=theme.bg_dark, fg=theme.text_primary,
            font=FONTS.small(), padx=DesignTokens.SPACE_SM, pady=DesignTokens.SPACE_SM,
            justify=tk.LEFT, wraplength=300
        )
        label.pack()
        
        # Keep tooltip on screen
        tw.update_idletasks()
        screen_width = tw.winfo_screenwidth()
        screen_height = tw.winfo_screenheight()
        tip_width = tw.winfo_width()
        tip_height = tw.winfo_height()
        
        if x + tip_width > screen_width:
            x = screen_width - tip_width - 5
        if y + tip_height > screen_height:
            y = self.widget.winfo_rooty() - tip_height - 5
        
        tw.wm_geometry(f"+{x}+{y}")
    
    def _hide(self, event=None):
        """Hide the tooltip"""
        if self.scheduled_id:
            self.widget.after_cancel(self.scheduled_id)
            self.scheduled_id = None
        
        if self.tooltip_window:
            if self.tooltip_window and self.tooltip_window.winfo_exists():
                self.tooltip_window.destroy()
            self.tooltip_window = None
    
    def update_text(self, new_text: str):
        """Update tooltip text"""
        self.text = new_text


def create_tooltip(widget, text: str, delay: int = 350) -> Tooltip:
    """Helper function to create tooltips"""
    return Tooltip(widget, text, delay)


# =============================================================================
# Modern Button (Themed)
# =============================================================================
class ModernButton(tk.Frame, ThemedWidget):
    """
        Themed button with hover, focus and pressed states.

        Attributes:
            text: Button text
            command: Click callback
            style: default (hairline), primary (filled accent), ghost (no chrome),
                success, danger or warning
            icon: An icon name from ``ui.icons.ICONS`` drawn in the system icon
                font before the text, or any short text used as a prefix
            icon_after: An icon name drawn after the text (a menu chevron)
            accessible_name: Screen-reader name; required for icon-only buttons
            state: Button state (normal, disabled)

        Methods:
            set_text(text): Change the label
            set_state(state): Enable or disable
            rescale(scale): Re-pad for the zoom level
        """

    FILLED_STYLES = {"primary", "success", "danger", "warning"}

    def __init__(self, parent, text="", command=None,
                 bg=None, fg=None, hover_bg=None,
                 width=None, font=None, icon=None,
                 state='normal', padx=12, pady=6, style="default",
                 tooltip: str = None, icon_after=None, accessible_name=None):

        theme = get_theme()
        font = font or FONTS.small()

        if style == "primary":
            bg = bg or theme.accent_primary
            hover_bg = hover_bg or theme.selected
            fg = fg or readable_text_on(bg)
        elif style == "success":
            bg = bg or theme.accent_success
            hover_bg = hover_bg or theme.status_success
            fg = fg or readable_text_on(bg)
        elif style == "danger":
            bg = bg or theme.accent_error
            hover_bg = hover_bg or theme.status_error
            fg = fg or readable_text_on(bg)
        elif style == "warning":
            bg = bg or theme.accent_warning
            hover_bg = hover_bg or theme.status_warning
            fg = fg or readable_text_on(bg)
        elif style == "ghost":
            bg = bg or _parent_background(parent, theme.bg_primary)
            hover_bg = hover_bg or theme.bg_hover
            fg = fg or theme.text_secondary
        else:
            bg = bg or theme.bg_secondary
            hover_bg = hover_bg or theme.bg_hover
            fg = fg or theme.text_primary

        self._normal_border = theme.border if style == "default" else bg
        super().__init__(
            parent, bg=bg, takefocus=1 if state == 'normal' else 0,
            bd=0, relief=tk.FLAT,
            highlightthickness=DesignTokens.BORDER_WIDTH,
            highlightbackground=self._normal_border,
            highlightcolor=theme.border_active
        )
        self.command = command
        self.text = text
        self.icon = icon
        self.icon_after = icon_after
        self.default_bg = bg
        self.hover_bg = hover_bg
        self.fg = fg
        if style in self.FILLED_STYLES:
            self.hover_fg = readable_text_on(hover_bg)
        elif style == "ghost":
            self.hover_fg = theme.text_primary
        else:
            self.hover_fg = fg
        self.state = state
        self.style = style
        self.focus_bg = hover_bg
        self._pressed_bg = theme.selection if style in {"default", "ghost"} else hover_bg
        self._is_hovered = False
        self._is_focused = False
        self._is_pressed = False
        self._key_fire_id = None
        self._hover_border = theme.border_active if style == "default" else hover_bg
        self._disabled_bg = bg if style == "ghost" else theme.bg_tertiary
        self._disabled_fg = theme.text_muted
        self._accessible_name = accessible_name
        self._pad = (padx, max(pady, DesignTokens.BUTTON_PAD_Y))
        cursor = "hand2" if state == 'normal' else "arrow"
        label_fg = fg if state == 'normal' else self._disabled_fg

        self._body = tk.Frame(self, bg=bg, cursor=cursor)
        self._body.pack(padx=scaled_px(self, self._pad[0]), pady=scaled_px(self, self._pad[1]))
        self._parts = [self._body]
        icon_size = max(8, int(font[1]) + 1) if isinstance(font, tuple) and len(font) > 1 else 10
        self._icon_label = self._make_icon(icon, icon_size, label_fg, bg, cursor)
        self.label = tk.Label(
            self._body, text=self._display_text(), bg=bg, fg=label_fg,
            font=font, cursor=cursor, anchor="center", padx=0, pady=0,
        )
        if self.label.cget("text") or self._icon_label is None:
            self.label.pack(side=tk.LEFT)
        self._parts.append(self.label)
        self._after_label = self._make_icon(icon_after, max(7, icon_size - 2), label_fg, bg, cursor)
        self._layout_icons()

        if width:
            self.configure(width=width)

        if tooltip:
            self.tooltip = Tooltip(self, tooltip)

        for widget in [self, *self._parts]:
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<ButtonPress-1>", self._on_press)
            widget.bind("<ButtonRelease-1>", self._on_release)
        # Added, not replaced, so the tooltip's own focus handlers still run
        # for keyboard users.
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<Return>", self._on_key_activate)
        self.bind("<KP_Enter>", self._on_key_activate)
        self.bind("<space>", self._on_key_activate)
        self.bind("<Destroy>", self._cancel_key_fire, add="+")
        accessible(self, self._accessible_name or self.text, role="Button")

    def _make_icon(self, name, size, fg, bg, cursor):
        from .icons import ICONS, icon_font, icon_text

        if not name or name not in ICONS:
            return None
        label = tk.Label(
            self._body, text=icon_text(name, self), font=icon_font(size, self),
            bg=bg, fg=fg, cursor=cursor, padx=0, pady=0,
        )
        self._parts.append(label)
        return label

    def _layout_icons(self):
        gap = scaled_px(self, 6)
        text_shown = bool(self.label.winfo_manager())
        if self._icon_label is not None:
            self._icon_label.pack(side=tk.LEFT, before=self.label if text_shown else None,
                                  padx=(0, gap if text_shown else 0))
        if self._after_label is not None:
            self._after_label.pack(side=tk.LEFT, padx=(gap, 0))

    def _display_text(self):
        from .icons import ICONS

        if self.icon and self.icon not in ICONS:
            return f"{self.icon} {self.text}" if self.text else self.icon
        return self.text

    def _paint(self, bg, fg=None):
        self.configure(bg=bg)
        for part in getattr(self, "_parts", (self.label,)):
            options = {"bg": bg}
            if fg is not None and part is not getattr(self, "_body", None):
                options["fg"] = fg
            part.configure(**options)

    def _on_enter(self, e):
        if self.state == 'normal':
            self._is_hovered = True
            self.configure(highlightbackground=self._hover_border)
            self._paint(self.hover_bg, self.hover_fg)

    def _on_leave(self, e):
        if self.state == 'normal':
            self._is_hovered = False
            border = get_theme().border_active if self._is_focused else self._normal_border
            self.configure(highlightbackground=border)
            self._paint(self.default_bg, self.fg)

    def _on_focus_in(self, e):
        if self.state == 'normal':
            theme = get_theme()
            self._is_focused = True
            self.configure(
                highlightbackground=theme.accent_primary,
                highlightthickness=DesignTokens.FOCUS_RING_WIDTH,
            )

    def _on_focus_out(self, e):
        if self.state == 'normal':
            self._is_focused = False
            border = self._hover_border if self._is_hovered else self._normal_border
            self.configure(
                highlightbackground=border,
                highlightthickness=DesignTokens.BORDER_WIDTH,
            )

    def _on_press(self, e):
        if self.state == 'normal':
            self._is_pressed = True
            self._paint(self._pressed_bg, readable_text_on(self._pressed_bg))

    def _on_release(self, e):
        if self.state != 'normal':
            return
        should_invoke = self._is_pressed
        self._is_pressed = False
        self._paint(
            self.hover_bg if self._is_hovered else self.default_bg,
            self.hover_fg if self._is_hovered else self.fg,
        )
        if should_invoke and self.command:
            self.command()

    def _on_key_activate(self, e):
        if self.state == 'normal':
            self._on_press(e)
            self._cancel_key_fire()
            self._key_fire_id = self.after(100, self._on_release_and_fire, e)
        return "break"

    def _cancel_key_fire(self, event=None):
        """Drop a pending keyboard activation when the button goes away.

        Tkinter deletes a destroyed widget's callbacks but Tcl keeps the
        timer, and once Python reuses the callback's id for a new handler the
        timer calls that handler with no event (a TypeError in the log).
        """
        if event is not None and event.widget is not self:
            return
        pending, self._key_fire_id = self._key_fire_id, None
        if pending:
            try:
                self.after_cancel(pending)
            except tk.TclError:
                pass

    def _on_release_and_fire(self, e):
        self._key_fire_id = None
        self._is_pressed = False
        self._paint(
            self.hover_bg if self._is_hovered else self.default_bg,
            self.hover_fg if self._is_hovered else self.fg,
        )
        if self.command:
            self.command()

    def set_state(self, state):
        self.state = state
        theme = get_theme()
        if state == 'normal':
            bg = self.hover_bg if self._is_hovered else self.default_bg
            fg = self.hover_fg if self._is_hovered else self.fg
            border = self._hover_border if self._is_hovered else self._normal_border
            if self._is_focused:
                border = theme.border_active
            self.configure(highlightbackground=border, cursor="hand2", takefocus=1)
            for part in self._parts:
                part.configure(cursor="hand2")
            self._paint(bg, fg)
        else:
            self._is_pressed = False
            self._is_focused = False
            border = theme.border_muted if self.style == "default" else self._disabled_bg
            self.configure(highlightbackground=border, cursor="arrow", takefocus=0)
            for part in self._parts:
                part.configure(cursor="arrow")
            self._paint(self._disabled_bg, self._disabled_fg)

    def set_text(self, text):
        self.text = _(text)
        self.label.configure(text=self._display_text())
        if self.label.cget("text") and not self.label.winfo_manager():
            self.label.pack(side=tk.LEFT)
            self._layout_icons()
        accessible(self, self._accessible_name or self.text, role="Button")

    @property
    def compact(self) -> bool:
        """True while only the icon shows."""
        return self._icon_label is not None and not self.label.winfo_manager()

    def text_room(self) -> int:
        """Pixels the words take next to the icon, the width set_compact frees."""
        if self._icon_label is None:
            return 0
        return self.label.winfo_reqwidth() + scaled_px(self, 6)

    def set_compact(self, compact: bool):
        """Show only the icon, or the icon and the words again.

        A toolbar that runs short drops the words; the accessible name and the
        tooltip still say what the button does.
        """
        if self._icon_label is None or not self.text or compact == self.compact:
            return
        if compact:
            self.label.pack_forget()
        else:
            options = {"before": self._after_label} if self._after_label is not None else {}
            self.label.pack(side=tk.LEFT, **options)
        self._layout_icons()

    def align_left(self):
        """Left-align the label across the full width, for list-like buttons."""
        self._body.pack_configure(fill=tk.X)
        self.label.pack_configure(fill=tk.X, expand=True)
        self.label.configure(anchor="w", justify=tk.LEFT)

    def rescale(self, scale: float):
        """Pad for the zoom level; the fonts themselves scale through FONTS."""
        padx, pady = self._pad
        self._body.pack_configure(
            padx=max(scaled_px(self, 4), int(scaled_px(self, padx) * scale)),
            pady=max(scaled_px(self, 3), int(scaled_px(self, pady) * scale)),
        )


def _parent_background(parent, default: str) -> str:
    try:
        return str(parent.cget("bg")) or default
    except (tk.TclError, AttributeError):
        return default


# =============================================================================
# Search Syntax Help (Help menu and the search bar's ? button)
# =============================================================================
_SYNTAX_INDENT = 12
_SYNTAX_GAP = 18


def syntax_description_tab_stop(example_font: tkfont.Font) -> int:
    """Pixel column where every description starts: past the widest example that has one."""
    widest = max(
        example_font.measure(example)
        for _title, rows in SearchEngine.syntax_help_sections()
        for example, description in rows
        if description
    )
    return _SYNTAX_INDENT + widest + _SYNTAX_GAP


def fill_syntax_help(text: tk.Text) -> None:
    """Write the search syntax help into a Text widget.

    Descriptions sit on one tab stop measured from the example font, and a
    description that wraps carries on at that same column, so a longer
    translation keeps the columns lined up.
    """
    theme = get_theme()
    example_font = tkfont.Font(root=text, font=FONTS.mono(FONTS.size_body))
    tab = syntax_description_tab_stop(example_font)
    text.tag_configure("heading", font=FONTS.body(bold=True), spacing1=10, spacing3=2)
    text.tag_configure("row", lmargin1=_SYNTAX_INDENT, lmargin2=tab, tabs=(tab,), spacing1=1)
    text.tag_configure("example", font=example_font, foreground=theme.accent_primary)
    text.tag_configure("description", font=FONTS.body(), foreground=theme.text_primary)

    text.insert(tk.END, SearchEngine.syntax_help_title() + "\n", ("heading",))
    for title, rows in SearchEngine.syntax_help_sections():
        text.insert(tk.END, title + "\n", ("heading",))
        for example, description in rows:
            text.insert(tk.END, example, ("row", "example"))
            if description:
                text.insert(tk.END, "\t", ("row",), description, ("row", "description"))
            text.insert(tk.END, "\n", ("row",))


def show_search_syntax_help(parent: tk.Misc) -> tk.Toplevel:
    owner = parent.winfo_toplevel()
    win = tk.Toplevel(owner)
    win.title(_("Search Syntax"))
    win.geometry("640x560")
    win.minsize(420, 320)
    win.transient(owner)
    theme = get_theme()
    win.configure(bg=theme.bg_primary)

    frame = tk.Frame(win, bg=theme.bg_primary)
    frame.pack(fill=tk.BOTH, expand=True)
    text = accessible(tk.Text(frame, bg=theme.bg_primary, fg=theme.text_primary,
                              font=FONTS.body(), wrap=tk.WORD, padx=12, pady=12,
                              relief=tk.FLAT, highlightthickness=0), _("Search Syntax"))
    scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
    text.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    fill_syntax_help(text)
    text.configure(state=tk.DISABLED)

    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set()
    win.focus_set()
    return win


# =============================================================================
# Modern Search Bar (Themed)
# =============================================================================
class ModernSearch(tk.Frame, ThemedWidget):
    """
        Modern search input with clear button and icon.
        
        Enhanced search entry with:
            - Search icon prefix
            - Clear (X) button
            - Placeholder text
            - Theme-aware styling
        
        Attributes:
            entry: The actual Entry widget
            placeholder: Placeholder text
            on_search: Callback when search triggered
            on_clear: Callback when cleared
        
        Methods:
            get(): Get current search text
            set(text): Set search text
            clear(): Clear search
            focus(): Focus the entry
        """
    
    def __init__(self, parent, textvariable, placeholder="Search…",
                 on_search=None, on_change=None, show_syntax_help=True):
        theme = get_theme()
        super().__init__(
            parent,
            bg=theme.bg_secondary,
            bd=0,
            highlightthickness=DesignTokens.BORDER_WIDTH,
            highlightbackground=theme.border_muted,
            highlightcolor=theme.border_active,
        )
        
        self.configure(padx=DesignTokens.SPACE_MD, pady=DesignTokens.SPACE_SM)
        self.on_search = on_search
        self.on_change = on_change
        self.placeholder = placeholder
        self.textvariable = textvariable
        self.theme = theme
        
        self.inner = tk.Frame(self, bg=theme.bg_secondary)
        self.inner.pack(fill=tk.BOTH, expand=True)
        
        # Search icon
        self.icon_label = tk.Label(
            self.inner, text=_("Search"), bg=theme.bg_secondary,
            fg=theme.text_muted, font=FONTS.body()
        )
        self.icon_label.pack(side=tk.LEFT, padx=(0, 10))
        
        # Entry
        self.entry = accessible(tk.Entry(
            self.inner, textvariable=textvariable,
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, bd=0,
            font=FONTS.body(), highlightthickness=0
        ), _("Search"))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Help button
        if show_syntax_help:
            self.help_btn = tk.Label(
                self.inner, text=_("?"), bg=theme.bg_secondary,
                fg=theme.text_muted, font=FONTS.small(),
                cursor="hand2"
            )
            self.help_btn.pack(side=tk.RIGHT, padx=(8, 0))
            make_keyboard_activatable(self.help_btn, self._show_help, accessible_name=_("Show search syntax"))
            Tooltip(self.help_btn, "Show Search Syntax")
        
        # Clear button
        self.clear_btn = tk.Label(
            self.inner, text=_("Clear"), bg=theme.bg_secondary,
            fg=theme.text_muted, font=FONTS.body(), cursor="hand2"
        )
        make_keyboard_activatable(self.clear_btn, self._clear, accessible_name=_("Clear search"))
        Tooltip(self.clear_btn, "Clear Search")
        
        # Kept as an attribute for callers that previously inspected the
        # underline; the full control border now communicates focus instead.
        self.border = self
        
        # Bindings
        self.entry.bind("<FocusIn>", self._on_focus)
        self.entry.bind("<FocusOut>", self._on_unfocus)
        self.entry.bind("<Return>", lambda e: self.on_search() if self.on_search else None)
        self.entry.bind("<Escape>", lambda e: self._clear())
        textvariable.trace_add('write', self._on_text_change)
    
    def _on_focus(self, e):
        theme = get_theme()
        self.configure(
            highlightbackground=theme.accent_primary,
            highlightthickness=DesignTokens.FOCUS_RING_WIDTH,
        )
        self.icon_label.configure(fg=theme.accent_primary)

    def _on_unfocus(self, e):
        theme = get_theme()
        self.configure(
            highlightbackground=theme.border_muted,
            highlightthickness=DesignTokens.BORDER_WIDTH,
        )
        self.icon_label.configure(fg=theme.text_muted)
    
    def _on_text_change(self, *args):
        if self.textvariable.get():
            self.clear_btn.pack(side=tk.RIGHT, padx=(8, 0))
        else:
            self.clear_btn.pack_forget()
        
        if self.on_change:
            self.on_change()
    
    def _clear(self, e=None):
        self.textvariable.set("")
        self.entry.focus_set()
    
    def _show_help(self, e=None):
        # The same window as Help > Search Syntax: a message box can't line the
        # descriptions up, and in a proportional font the columns wandered.
        show_search_syntax_help(self)
    
    def focus_set(self):
        self.entry.focus_set()


# =============================================================================
# Tag Widget (for displaying and editing tags)
# =============================================================================
class TagWidget(tk.Frame, ThemedWidget):
    """Visual tag chip displaying a tag name with optional remove button.

    Attributes:
        tag_name: The tag string to display.
        color: Accent color for the tag text.
        on_remove: Callback invoked with the tag name when removed.
    """
    
    def __init__(self, parent, tag_name: str, color: str = None,
                 on_remove: Callable = None, removable: bool = True,
                 show_remove: Optional[bool] = None):
        theme = get_theme()
        if show_remove is not None:
            removable = show_remove
        
        # Generate color if not provided
        if not color:
            colors = [
                theme.accent_primary, theme.accent_success, theme.accent_warning,
                theme.accent_purple, theme.accent_cyan, theme.accent_pink
            ]
            hash_val = sum(ord(c) for c in tag_name)
            color = colors[hash_val % len(colors)]
        
        super().__init__(parent, bg=theme.bg_primary)
        
        self.tag_name = tag_name
        self.color = color
        self.on_remove = on_remove
        
        # Tag label
        self.label = tk.Label(
            self, text=format_message('#{value_0}', value_0=tag_name), bg=theme.bg_secondary,
            fg=color, font=FONTS.small(), padx=6, pady=2
        )
        self.label.pack(side=tk.LEFT)
        
        # Remove button
        if removable and on_remove:
            self.remove_btn = tk.Label(
                self, text=_("×"), bg=theme.bg_secondary,
                fg=theme.text_muted, font=FONTS.small(),
                cursor="hand2", padx=4
            )
            self.remove_btn.pack(side=tk.LEFT)
            make_keyboard_activatable(self.remove_btn, lambda: on_remove(tag_name), accessible_name=format_message("Remove #{tag}", tag=tag_name))
            self.remove_btn.bind("<Enter>", lambda e: self.remove_btn.configure(fg=theme.accent_error))
            self.remove_btn.bind("<Leave>", lambda e: self.remove_btn.configure(fg=theme.text_muted))
            Tooltip(self.remove_btn, f"Remove #{tag_name}")


class TagEditor(tk.Frame, ThemedWidget):
    """Inline tag editor with entry field, add button, and removable tag chips.

    Attributes:
        tags: Current list of tag strings.
        available_tags: Vocabulary used for deterministic autocomplete.
        on_change: Callback invoked with the updated tag list on add/remove.
    """
    
    def __init__(self, parent, tags: List[str] = None, 
                 available_tags: List[str] = None,
                 on_change: Callable = None):
        theme = get_theme()
        super().__init__(parent, bg=theme.bg_primary)
        
        self.tags = unique_tags(tags)
        self.available_tags = unique_tags(available_tags)
        self.on_change = on_change
        self.theme = theme
        self._suggestion_values: List[str] = []
        self._suggestion_index = -1
        
        # Tags display area
        self.tags_frame = tk.Frame(self, bg=theme.bg_primary)
        self.tags_frame.pack(fill=tk.X, pady=(0, 5))
        
        # Add tag entry
        self.entry_frame = tk.Frame(self, bg=theme.bg_primary)
        self.entry_frame.pack(fill=tk.X)
        
        self.entry_var = tk.StringVar()
        self._placeholder = "Add a tag…"
        self._placeholder_active = True
        self.entry = accessible(tk.Entry(
            self.entry_frame, textvariable=self.entry_var,
            bg=theme.bg_secondary, fg=theme.text_muted,
            insertbackground=theme.text_primary, bd=0,
            font=FONTS.small()
        ), _("Add a tag"))
        self.entry.insert(0, self._placeholder)
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.entry.bind("<KeyRelease>", self._on_entry_changed, add="+")
        self.entry.bind("<<Paste>>", self._on_paste, add="+")
        self.entry.bind("<Return>", self._add_tag)
        self.entry.bind("<Down>", self._move_suggestion)
        self.entry.bind("<Up>", self._move_suggestion)
        self.entry.bind("<Escape>", self._dismiss_suggestions)
        self.entry.bind("<Tab>", self._commit_and_traverse)
        self.entry.bind("<Shift-Tab>", self._commit_and_traverse)

        self.add_btn = tk.Label(
            self.entry_frame, text=_("+"), bg=theme.bg_secondary,
            fg=theme.accent_primary, font=FONTS.body(bold=True),
            cursor="hand2", padx=6
        )
        self.add_btn.pack(side=tk.RIGHT)
        make_keyboard_activatable(self.add_btn, self._add_tag, accessible_name=_("Add tag"))
        Tooltip(self.add_btn, "Add tag (Enter)")
        
        # The listbox never takes focus; the entry remains the only keyboard
        # stop, so autocomplete cannot trap focus in the editor.
        self.suggestions_frame = tk.Frame(self, bg=theme.bg_primary)
        self.suggestions_list = accessible(tk.Listbox(
            self.suggestions_frame,
            height=4,
            activestyle="none",
            exportselection=False,
            selectmode=tk.SINGLE,
            takefocus=0,
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            selectbackground=theme.selection,
            selectforeground=theme.text_primary,
            highlightthickness=1,
            highlightbackground=theme.border_muted,
            highlightcolor=theme.border_active,
            relief=tk.FLAT,
            font=FONTS.small(),
        ), _("Tag suggestions"))
        self.suggestions_list.pack(fill=tk.X)
        self.suggestions_list.bind("<Button-1>", self._choose_suggestion_with_mouse)
        self.suggestions_frame.pack_forget()
        self.suggestion_status = tk.Label(
            self,
            text="",
            anchor="w",
            bg=theme.bg_primary,
            fg=theme.text_muted,
            font=FONTS.tiny(),
            takefocus=0,
        )
        self.suggestion_status.pack(fill=tk.X, pady=(3, 0))
        
        self._refresh_tags()
    
    def _on_entry_focus_in(self, event=None):
        if self._placeholder_active:
            self.entry.delete(0, tk.END)
            self.entry.configure(fg=self.theme.text_primary)
            self._placeholder_active = False
        self._on_entry_changed()

    def _on_entry_focus_out(self, event=None):
        if not self.entry_var.get().strip():
            self.entry.insert(0, self._placeholder)
            self.entry.configure(fg=self.theme.text_muted)
            self._placeholder_active = True
        self.after(120, self._hide_suggestions_if_unfocused)

    def _hide_suggestions_if_unfocused(self):
        try:
            if self.focus_get() not in (self.entry, self.suggestions_list):
                self._hide_suggestions()
        except tk.TclError:
            return

    def _on_paste(self, _event=None):
        self.after_idle(self._on_entry_changed)

    def _on_entry_changed(self, _event=None):
        if self._placeholder_active:
            self._hide_suggestions()
            return
        query = current_tag_query(self.entry_var.get())
        self._suggestion_values = rank_tag_suggestions(
            query,
            self.available_tags,
            self.tags,
        )
        self._suggestion_index = 0 if self._suggestion_values and query else -1
        self._render_suggestions(query)

    def _render_suggestions(self, query: str = ""):
        self.suggestions_list.delete(0, tk.END)
        for value in self._suggestion_values:
            self.suggestions_list.insert(tk.END, value)
        if self._suggestion_values:
            self.suggestions_frame.pack(fill=tk.X, pady=(0, 1), before=self.suggestion_status)
            self.suggestions_list.selection_clear(0, tk.END)
            if self._suggestion_index >= 0:
                self.suggestions_list.selection_set(self._suggestion_index)
                self.suggestions_list.activate(self._suggestion_index)
                self.suggestions_list.see(self._suggestion_index)
            self.suggestion_status.configure(
                text=format_message(
                    "{value_0} tag suggestions. Use Up/Down to choose.",
                    value_0=len(self._suggestion_values),
                )
            )
        else:
            self.suggestions_frame.pack_forget()
            self.suggestion_status.configure(
                text=_("No matching tags. Press Enter to add a new tag.") if query else ""
            )

    def _hide_suggestions(self):
        self._suggestion_index = -1
        self._suggestion_values = []
        self.suggestions_frame.pack_forget()

    def _dismiss_suggestions(self, _event=None):
        self._hide_suggestions()
        self.suggestion_status.configure(text="")
        return "break"

    def _move_suggestion(self, event):
        if not self._suggestion_values:
            return None
        delta = 1 if event.keysym == "Down" else -1
        if self._suggestion_index < 0:
            next_index = 0 if delta > 0 else len(self._suggestion_values) - 1
        else:
            next_index = (self._suggestion_index + delta) % len(self._suggestion_values)
        self._suggestion_index = next_index
        self.suggestions_list.selection_clear(0, tk.END)
        self.suggestions_list.selection_set(next_index)
        self.suggestions_list.activate(next_index)
        self.suggestions_list.see(next_index)
        self.suggestion_status.configure(
            text=format_message(
                "{value_0} tag suggestions; selected {value_1}.",
                value_0=len(self._suggestion_values),
                value_1=self._suggestion_values[next_index],
            )
        )
        return "break"

    def _commit_and_traverse(self, event=None):
        self._add_tag(event)
        return None

    def _choose_suggestion_with_mouse(self, event):
        index = self.suggestions_list.nearest(event.y)
        if 0 <= index < len(self._suggestion_values):
            self._suggestion_index = index
            self._add_tag(event)
            self.entry.focus_set()
        return "break"

    def _refresh_tags(self):
        """Refresh the tags display"""
        for widget in self.tags_frame.winfo_children():
            widget.destroy()
        
        for tag in self.tags:
            tag_widget = TagWidget(
                self.tags_frame, tag,
                on_remove=self._remove_tag
            )
            tag_widget.pack(side=tk.LEFT, padx=(0, 5), pady=2)
    
    def _add_tag(self, e=None):
        """Add a new tag"""
        if self._placeholder_active:
            return "break"
        raw = self.entry_var.get()
        values = parse_tag_input(raw)
        if self._suggestion_index >= 0 and self._suggestion_index < len(self._suggestion_values):
            selected = self._suggestion_values[self._suggestion_index]
            if raw.rstrip().endswith((",", "\n")):
                values.append(selected)
            elif values:
                values[-1] = selected
            else:
                values = [selected]
        values = unique_tags(values)
        added: list[str] = []
        duplicates = 0
        existing = {tag_key(tag) for tag in self.tags}
        for value in values:
            tag = normalize_tag(value)
            if not tag:
                continue
            if tag_key(tag) in existing:
                duplicates += 1
                continue
            existing.add(tag_key(tag))
            added.append(tag)
        if added:
            self.tags.extend(added)
            self._refresh_tags()
            if self.on_change:
                self.on_change(self.tags)
        self.entry_var.set("")
        self.entry.configure(fg=self.theme.text_primary)
        self._placeholder_active = False
        self._hide_suggestions()
        if added and duplicates:
            message = format_plural(
                "Added {count} tag; {duplicates} skipped.",
                "Added {count} tags; {duplicates} skipped.",
                len(added),
                count=len(added),
                duplicates=format_plural(
                    "{count} duplicate", "{count} duplicates",
                    duplicates, count=duplicates,
                ),
            )
        elif added:
            message = format_plural(
                "Added {count} tag.", "Added {count} tags.",
                len(added), count=len(added),
            )
        elif duplicates:
            message = format_plural(
                "{count} duplicate tag skipped.",
                "{count} duplicate tags skipped.",
                duplicates, count=duplicates,
            )
        else:
            message = _("Enter a tag to add.")
        self.suggestion_status.configure(text=message)
        return "break"
    
    def _remove_tag(self, tag: str):
        """Remove a tag"""
        key = tag_key(tag)
        remaining = [value for value in self.tags if tag_key(value) != key]
        if len(remaining) != len(self.tags):
            self.tags = remaining
            self._refresh_tags()
            if self.on_change:
                self.on_change(self.tags)
    
    def get_tags(self) -> List[str]:
        """Get current tags"""
        return self.tags.copy()
    
    def set_tags(self, tags: List[str]):
        """Set tags"""
        self.tags = unique_tags(tags)
        self._refresh_tags()
    
    def add_tag(self, tag: str):
        """Add a single tag (public method)"""
        values = unique_tags(parse_tag_input(tag))
        existing = {tag_key(value) for value in self.tags}
        added = [value for value in values if tag_key(value) not in existing]
        if added:
            self.tags.extend(added)
            self._refresh_tags()
            if self.on_change:
                self.on_change(self.tags)

    def set_available_tags(self, tags: List[str]):
        """Replace the vocabulary used by autocomplete."""
        self.available_tags = unique_tags(tags)
        if not self._placeholder_active:
            self._on_entry_changed()
