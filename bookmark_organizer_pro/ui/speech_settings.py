"""Pick the Windows voice and speed Reader View reads aloud with."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, List, Optional

from bookmark_organizer_pro.i18n import _
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.speech import (
    MAX_RATE,
    MIN_RATE,
    Voice,
    list_voices,
    save_speech_settings,
    speech_settings,
)

from .foundation import FONTS
from .tk_interactions import accessible
from .widget_controls import ModernButton
from .widgets import apply_window_chrome, get_theme
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import wrap_to_width


class SpeechSettingsDialog(tk.Toplevel):
    """The default voice and the reading speed. Saving is the only action."""

    def __init__(
        self,
        parent,
        *,
        voices: Optional[List[Voice]] = None,
        on_saved: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(parent)
        theme = get_theme()
        self.voices = list_voices() if voices is None else list(voices)
        self.on_saved = on_saved
        preferred, rate = speech_settings()
        self.title(_("Read Aloud"))
        self.configure(bg=theme.bg_primary)
        apply_screen_aware_geometry(self, 520, 300)
        self.minsize(420, 260)
        self.transient(parent)
        apply_window_chrome(self)

        body = tk.Frame(self, bg=theme.bg_primary, padx=20, pady=16)
        body.pack(fill=tk.BOTH, expand=True)
        wrap_to_width(tk.Label(
            body,
            text=_(
                "Reader View reads with a voice that speaks the article's language when "
                "Windows has one, and with this voice otherwise."
            ),
            bg=theme.bg_primary, fg=theme.text_secondary, font=FONTS.small(), justify=tk.LEFT,
        )).pack(fill=tk.X, pady=(0, 10))

        tk.Label(body, text=_("Voice"), bg=theme.bg_primary, fg=theme.text_primary,
                 font=FONTS.body(bold=True), anchor="w").pack(fill=tk.X)
        self.default_label = _("Windows default voice")
        names = [self.default_label] + [voice.name for voice in self.voices]
        self.voice_var = tk.StringVar(value=preferred if preferred in names else self.default_label)
        self.voice_combo = accessible(ttk.Combobox(
            body, textvariable=self.voice_var, values=names, state="readonly",
        ), _("Voice"))
        self.voice_combo.pack(fill=tk.X, pady=(4, 12))

        tk.Label(body, text=_("Speed"), bg=theme.bg_primary, fg=theme.text_primary,
                 font=FONTS.body(bold=True), anchor="w").pack(fill=tk.X)
        self.rate_var = tk.IntVar(value=rate)
        self.rate_scale = accessible(tk.Scale(
            body, from_=MIN_RATE, to=MAX_RATE, orient=tk.HORIZONTAL, variable=self.rate_var,
            bg=theme.bg_primary, fg=theme.text_primary, highlightthickness=0,
            troughcolor=theme.bg_secondary, showvalue=True,
        ), _("Speed"))
        self.rate_scale.pack(fill=tk.X)

        footer = tk.Frame(self, bg=theme.bg_secondary, padx=16, pady=12)
        footer.pack(fill=tk.X, side=tk.BOTTOM, before=body)
        ModernButton(footer, text=_("Save"), command=self._save, style="primary").pack(side=tk.RIGHT)
        ModernButton(footer, text=_("Cancel"), command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))
        self.error_label = tk.Label(footer, text="", bg=theme.bg_secondary, fg=theme.accent_error,
                                    font=FONTS.small(), anchor="w")
        self.error_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._save())

    def _save(self) -> None:
        name = self.voice_var.get()
        voice = "" if name == self.default_label else name
        try:
            save_speech_settings(voice, int(self.rate_var.get()))
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            log.warning("Could not save the read aloud settings: %s", exc)
            self.error_label.configure(text=_("The voice and speed could not be saved. See the log."))
            return
        if self.on_saved:
            self.on_saved(voice)
        self.destroy()
