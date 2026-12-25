"""Emoji picker dialog for category icons."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from bookmark_organizer_pro.i18n import _

from .foundation import FONTS, scaled_px
from .tk_interactions import accessible, bind_scoped_mousewheel, make_keyboard_activatable
from .widget_controls import ThemedWidget
from .widget_runtime import apply_window_chrome, get_theme
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import flow_buttons


# =============================================================================
# Emoji Picker
# =============================================================================
class EmojiPicker(tk.Toplevel, ThemedWidget):
    """Emoji picker dialog for category icons"""
    
    # Common useful emojis organized by category
    EMOJIS = {
        "Folders": "📁📂🗂️📋📄📑🗃️🗄️💼🎒",
        "Tech": "💻🖥️📱⌨️🖱️💾📀🔌🔋📡🌐🔗",
        "Work": "📧✉️📨📩📝📃✏️🖊️📌📍🔖",
        "Media": "📷📸📹🎬🎥📽️🎵🎶🎤🎧📺📻",
        "Objects": "🔧🔨⚙️🔩🛠️💡🔦🔬🔭📐📏",
        "Symbols": "⭐🌟✨💫🔥❤️💜💙💚💛🧡",
        "Nature": "🌍🌎🌏🌲🌳🌴🌵🌾🌻🌺🌸",
        "Food": "🍕🍔🍟🌭🥪🌮🍜🍝🍣🍱🍩",
        "Travel": "✈️🚀🚁🚂🚃🚌🚎🚐🚗🏠🏢",
        "Finance": "💰💵💶💷💴💸💳📈📉📊💹",
        "Sports": "⚽🏀🏈⚾🎾🏐🏉🎱🏓🏸🥊",
        "Education": "📚📖📕📗📘📙📓📔📒✏️🎓",
        "Health": "💊💉🩺🩹🏥🚑❤️‍🩹🧬🔬💪",
        "Shopping": "🛒🛍️🏪🏬💳🎁📦🏷️💵🛒",
        "Social": "👥👤💬💭🗣️📢📣🔔🔕✋",
    }
    
    def __init__(self, parent, on_select: Callable = None):
        super().__init__(parent)
        self.on_select = on_select
        self.result = None
        
        theme = get_theme()
        
        self.title(_("Choose Emoji"))
        width = apply_screen_aware_geometry(self, 420, 470).width
        # Room for the grid once the scrollbar and padding are taken out.
        self._grid_width = width - scaled_px(self, 60)
        self.configure(bg=theme.bg_primary)
        self.transient(parent)
        self.grab_set()
        self.focus_set()
        self.bind("<Escape>", lambda e: self.destroy())

        apply_window_chrome(self)

        # Search
        search_frame = tk.Frame(self, bg=theme.bg_primary)
        search_frame.pack(fill=tk.X, padx=15, pady=15)

        self.search_var = tk.StringVar()
        self._placeholder = _("Search emojis...")

        search_entry = accessible(tk.Entry(
            search_frame, textvariable=self.search_var,
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, bd=0,
            font=FONTS.body()
        ), self._placeholder)
        search_entry.pack(fill=tk.X, ipady=8)
        search_entry.insert(0, self._placeholder)
        search_entry.bind("<FocusIn>", lambda e: search_entry.delete(0, tk.END)
                          if search_entry.get() == self._placeholder else None)
        self.search_var.trace_add('write', self._filter_emojis)

        # Emoji grid with scrolling
        container = tk.Frame(self, bg=theme.bg_primary)
        container.pack(fill=tk.BOTH, expand=True)

        canvas = tk.Canvas(container, bg=theme.bg_primary, highlightthickness=0, width=1)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self.emoji_frame = tk.Frame(canvas, bg=theme.bg_primary)

        self.emoji_frame.bind("<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        grid_window = canvas.create_window((0, 0), window=self.emoji_frame, anchor="nw")
        # The grid follows the canvas width, so its rows can reflow to fit it.
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(grid_window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        # The scrollbar goes in first so the canvas cannot crowd it out.
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        
        self._wheel_binding = bind_scoped_mousewheel(
            canvas, lambda units, _event: canvas.yview_scroll(units, "units")
        )
        
        self._render_emojis()
        
        self.center_window()
    
    def _render_emojis(self, filter_text: str = ""):
        """Render emoji grid"""
        theme = get_theme()
        
        for widget in self.emoji_frame.winfo_children():
            widget.destroy()
        
        for category, emojis in self.EMOJIS.items():
            if filter_text:
                # Filter by category name or emoji
                if filter_text.lower() not in category.lower():
                    emojis = ''.join(e for e in emojis if filter_text in e)
                    if not emojis:
                        continue
            
            # Category header
            tk.Label(
                self.emoji_frame, text=category, bg=theme.bg_primary,
                fg=theme.text_secondary, font=FONTS.small(bold=True),
                anchor="w"
            ).pack(fill=tk.X, padx=10, pady=(10, 5))
            
            # Emoji grid
            grid_frame = tk.Frame(self.emoji_frame, bg=theme.bg_primary)
            grid_frame.pack(fill=tk.X, padx=10)

            cells = []
            for emoji in emojis:
                btn = tk.Label(
                    grid_frame, text=emoji, bg=theme.bg_primary,
                    font=FONTS.title(bold=False), cursor="hand2"
                )
                make_keyboard_activatable(
                    btn, lambda em=emoji: self._select(em), accessible_name=f"Select {emoji}"
                )

                # Hover effect
                btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=theme.bg_secondary))
                btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=theme.bg_primary))
                cells.append(btn)
            # As many per row as fit; a fixed ten run past the edge on a scaled display.
            flow_buttons(grid_frame, cells, self._grid_width, gap=2)

    def _filter_emojis(self, *args):
        """Filter emojis based on search"""
        search_text = self.search_var.get()
        # The placeholder is translated, so it is matched whole, never by its English start.
        if search_text != self._placeholder:
            self._render_emojis(search_text)
    
    def _select(self, emoji: str):
        """Select an emoji"""
        self.result = emoji
        if self.on_select:
            self.on_select(emoji)
        self.destroy()
    
    def center_window(self):
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (width // 2)
        y = (self.winfo_screenheight() // 2) - (height // 2)
        self.geometry(f'+{x}+{y}')
