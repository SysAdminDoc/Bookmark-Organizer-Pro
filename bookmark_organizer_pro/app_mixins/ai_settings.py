"""AI settings dialog with integrated Ollama management."""

from __future__ import annotations

import copy
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from bookmark_organizer_pro.ai import (
    AI_PROVIDERS,
    KEY_STORE_KEYRING,
    TAG_INSTRUCTIONS_MAX_CHARS,
    TAG_VOCABULARY_MODES,
    api_key_store_text,
    create_ai_client,
    ollama_address_note,
)
from bookmark_organizer_pro.i18n import _, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.model_catalog import ModelChoice
from bookmark_organizer_pro.services.embeddings import (
    DEFAULT_MODEL,
    SEARCH_MODEL_CHOICES,
    indexed_model_name,
    search_model_label,
)
from bookmark_organizer_pro.services.ollama_manager import (
    OLLAMA_DEFAULT_URL,
    OLLAMA_DOWNLOAD_URL,
    OllamaManager,
    OllamaStatus,
)
from bookmark_organizer_pro.ui.components import ScrollableFrame
from bookmark_organizer_pro.ui.feedback import ToastNotification
from bookmark_organizer_pro.ui.foundation import FONTS
from bookmark_organizer_pro.ui.widgets import ModernButton, apply_window_chrome, get_theme
from bookmark_organizer_pro.ui.tk_interactions import accessible
from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width


def _provider_name(provider: str) -> str:
    info = AI_PROVIDERS.get(provider)
    return info.display_name if info else provider


class ModelPicker:
    """Keep the model list, the free-text box and the note under them in step."""

    def __init__(self, choice, combo, label_var, typed_var, note, theme):
        self.choice = choice
        self._combo = combo
        self._label_var = label_var
        self._typed_var = typed_var
        self._note = note
        self._theme = theme
        self._refreshing = False
        combo.bind("<<ComboboxSelected>>", self.on_pick)
        typed_var.trace_add("write", self.on_type)

    def refresh(self, *, keep_typed: bool = False) -> None:
        self._combo["values"] = self.choice.labels()
        self._label_var.set(self.choice.label)
        if not keep_typed:
            self._refreshing = True
            try:
                self._typed_var.set(self.choice.typed)
            finally:
                self._refreshing = False
        text, warning = self.choice.details()
        self._note.configure(
            text=text, fg=self._theme.accent_warning if warning else self._theme.text_muted)

    def on_pick(self, _event=None) -> None:
        self.choice.pick(self._label_var.get())
        self.refresh()

    def on_type(self, *_args) -> None:
        if not self._refreshing:
            self.choice.type_name(self._typed_var.get())
            self.refresh(keep_typed=True)


class AiSettingsMixin:
    """AI settings UI and provider connection testing workflow."""

    def _announce_model_notice(self):
        """Say once that a retired default model was swapped for its replacement."""
        notice = self.ai_config.take_model_notice()
        if not notice:
            return
        self._set_status(notice)
        ToastNotification.show(
            self.root, notice, "info", duration=12000,
            action=self._show_ai_settings, action_label=_("Assistant Settings"))

    def _switch_search_model(self, model_name: str) -> bool:
        """Re-embed the library with another search model off the UI thread."""
        from bookmark_organizer_pro.services.vector_store import rebuild_with_model

        if getattr(self, "_search_model_switch", None):
            self._show_toast(_("A search model switch is already running."), "info")
            return False
        bookmarks = list(self.bookmark_manager.get_all_bookmarks())
        total = len(bookmarks)
        label = search_model_label(model_name)
        self._search_model_switch = {"model": model_name}
        self._set_status(format_message(
            "Re-embedding {total} bookmarks with {model}. Search keeps using the current model until it's done.",
            total=total, model=label))

        def progress(done: int) -> None:
            if done % 25 == 0 or done == total:
                self._post_to_ui(lambda: self._set_status(format_message(
                    "Re-embedding for search with {model}: {done} of {total}",
                    model=label, done=done, total=total)))

        def worker() -> None:
            result, error = None, ""
            try:
                result = rebuild_with_model(model_name, bookmarks, progress=progress)
            except Exception as exc:
                log.warning("Search model switch failed", exc_info=True)
                error = str(exc)[:200]
            self._post_to_ui(lambda: self._finish_search_model_switch(model_name, result, error))

        threading.Thread(target=worker, name="search-model-switch", daemon=True).start()
        return True

    def _finish_search_model_switch(self, model_name: str, result, error: str) -> None:
        self._search_model_switch = None
        label = search_model_label(model_name)
        status = (result or {}).get("status")
        if status == "published":
            # Every cached store reopens on the new index, and with it the new model.
            self._chat_service = None
            self._similar_vector_store = None
            indexed = set(result.get("bookmark_ids") or ())
            for bookmark in self.bookmark_manager.get_all_bookmarks():
                if bookmark.id in indexed:
                    bookmark.embedding_model = result["embedder_id"]
                    bookmark.embedding_dim = result["dimension"]
                elif bookmark.embedding_model:
                    bookmark.embedding_model = ""
                    bookmark.embedding_dim = 0
            self.bookmark_manager.save_bookmarks()
            message = format_plural(
                "Search now uses {model}. {count} bookmark was re-embedded.",
                "Search now uses {model}. {count} bookmarks were re-embedded.",
                len(indexed), model=label, count=len(indexed))
            self._set_status(message)
            self._show_toast(message, "success")
            return
        if status == "unsupported":
            message = format_message(
                "{model} couldn't be loaded, so search keeps using the current model. "
                "It needs fastembed 0.10 or newer, and a connection for its first download.",
                model=label)
        elif status == "empty":
            message = _("Nothing in the library could be embedded, so search keeps using the current model.")
        else:
            message = format_message(
                "Switching the search model failed, so search keeps using the current model. {error}",
                error=error or _("The log has the details."))
        self._set_status(message)
        self._show_toast(message, "error" if status not in ("unsupported", "empty") else "warning")

    def _show_ai_settings(self):
        theme = get_theme()

        dialog = tk.Toplevel(self.root)
        dialog.title(_("Assistant Settings"))
        dialog.configure(bg=theme.bg_primary)
        # Sized for the display, so the fields keep their room at 125% and up.
        apply_screen_aware_geometry(dialog, 660, 720)
        dialog.minsize(600, 620)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.focus_set()
        apply_window_chrome(dialog)

        # ── Header ──
        header = tk.Frame(dialog, bg=theme.bg_secondary, padx=24, pady=16)
        header.pack(fill=tk.X)

        tk.Label(
            header, text=_("Assistant Settings"), bg=theme.bg_secondary,
            fg=theme.text_primary, font=FONTS.title(bold=True),
        ).pack(anchor="w")

        tk.Label(
            header,
            text=_("Choose how bookmark categorization, tag suggestions, summaries, and library chat should run."),
            bg=theme.bg_secondary, fg=theme.text_secondary,
            font=FONTS.small(), wraplength=600, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 0))

        # ── Scrollable content ──
        scroll = ScrollableFrame(dialog, bg=theme.bg_primary)
        scroll.pack(fill=tk.BOTH, expand=True)
        body = tk.Frame(scroll.inner, bg=theme.bg_primary, padx=24, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        # ── Provider selection ──
        tk.Label(
            body, text=_("Provider"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(8, 6))

        provider_var = tk.StringVar(value=self.ai_config.get_provider())
        provider_frame = tk.Frame(body, bg=theme.bg_primary)
        provider_frame.pack(fill=tk.X, pady=(0, 8))

        for pname, info in AI_PROVIDERS.items():
            row = tk.Frame(provider_frame, bg=theme.bg_primary)
            row.pack(fill=tk.X, pady=1)

            rb = accessible(tk.Radiobutton(
                row, text=info.display_name, variable=provider_var, value=pname,
                bg=theme.bg_primary, fg=theme.text_primary,
                activebackground=theme.bg_primary, activeforeground=theme.text_primary,
                selectcolor=theme.bg_secondary, font=FONTS.body(),
            ))
            rb.pack(side=tk.LEFT)

            badge = ""
            if info.free_tier:
                badge = " · Free" if not info.local else " · Free · Local"
            tk.Label(
                row, text=format_message('  {value_0}{value_1}', value_0=info.description, value_1=badge),
                bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
                wraplength=430, justify=tk.LEFT,
            ).pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
            if pname == "google":
                tk.Label(
                    provider_frame,
                    text=_(
                        "On Gemini's free tier, Google may use your prompts to improve its "
                        "products, and people at Google may read them."
                    ),
                    bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
                    wraplength=430, justify=tk.LEFT,
                ).pack(anchor="w", padx=(28, 0), pady=(0, 2))

        # ── Separator ──
        tk.Frame(body, bg=theme.border_muted, height=1).pack(fill=tk.X, pady=10)

        # ── Model selection ──
        tk.Label(
            body, text=_("Model"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(0, 4))

        model_choice = ModelChoice(
            provider_var.get(), _provider_name(provider_var.get()), self.ai_config.get_model())
        model_choice.server_url = self.ai_config.get_ollama_url()
        model_label_var = tk.StringVar()
        model_combo = accessible(ttk.Combobox(body, textvariable=model_label_var, state="readonly", width=70), _("Model"))
        model_combo.pack(anchor="w", pady=(0, 6), ipady=3)

        typed_row = tk.Frame(body, bg=theme.bg_primary)
        typed_row.pack(fill=tk.X, pady=(0, 4))
        tk.Label(
            typed_row, text=_("Or type a model name (unverified)"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 8))
        typed_model_var = tk.StringVar()
        accessible(tk.Entry(
            typed_row, textvariable=typed_model_var,
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, font=FONTS.small(),
            relief=tk.FLAT, width=34, highlightthickness=1,
            highlightbackground=theme.border_muted, highlightcolor=theme.accent_primary,
        ), _("Or type a model name (unverified)")).pack(side=tk.LEFT, ipady=3)

        model_note = tk.Label(
            body, text="", bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        )
        model_note.pack(anchor="w", pady=(0, 2))
        model_picker = ModelPicker(
            model_choice, model_combo, model_label_var, typed_model_var, model_note, theme)

        age_text, age_warning = model_choice.catalog_age()
        tk.Label(
            body, text=age_text, bg=theme.bg_primary,
            fg=theme.accent_warning if age_warning else theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 8))

        # ── API key section ──
        api_key_frame = tk.Frame(body, bg=theme.bg_primary)

        tk.Label(
            api_key_frame, text=_("API key"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(0, 4))

        api_key_var = tk.StringVar(value=self.ai_config.get_api_key())
        api_entry = accessible(tk.Entry(
            api_key_frame, textvariable=api_key_var, show="•",
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, font=FONTS.body(),
            relief=tk.FLAT, width=52, highlightthickness=1,
            highlightbackground=theme.border_muted, highlightcolor=theme.accent_primary,
        ), _("API key"))
        api_entry.pack(anchor="w", ipady=5, pady=(0, 4))

        key_row = tk.Frame(api_key_frame, bg=theme.bg_primary)
        key_row.pack(anchor="w")

        def toggle_key():
            if api_entry.cget("show") == "•":
                api_entry.configure(show="")
                show_btn.set_text(_("Hide"))
            else:
                api_entry.configure(show="•")
                show_btn.set_text(_("Show"))

        show_btn = ModernButton(key_row, text=_("Show"), command=toggle_key, padx=8, pady=3, font=FONTS.small())
        show_btn.pack(side=tk.LEFT, padx=(0, 8))

        provider_info = AI_PROVIDERS.get(provider_var.get())
        if provider_info and provider_info.api_key_url:
            def _open_key_url():
                import webbrowser
                info = AI_PROVIDERS.get(provider_var.get())
                if info and info.api_key_url:
                    webbrowser.open(info.api_key_url)

            get_key_btn = ModernButton(key_row, text=_("Get API key"), command=_open_key_url, padx=8, pady=3, font=FONTS.small())
            get_key_btn.pack(side=tk.LEFT)

        key_store_var = tk.StringVar()
        tk.Label(
            api_key_frame, textvariable=key_store_var, bg=theme.bg_primary,
            fg=theme.text_muted, font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 0))

        # ── Ollama management panel ──
        ollama_panel = tk.Frame(body, bg=theme.bg_secondary, padx=16, pady=14,
                                highlightbackground=theme.border_muted, highlightthickness=1)

        OllamaManager(self.ai_config.get_ollama_url())

        # Status line
        ollama_status_var = tk.StringVar(value=_("Checking Ollama…"))
        ollama_status_label = tk.Label(
            ollama_panel, textvariable=ollama_status_var,
            bg=theme.bg_secondary, fg=theme.text_secondary, font=FONTS.body(),
        )

        # Status indicator dot
        ollama_dot = tk.Label(
            ollama_panel, text=_("●"), bg=theme.bg_secondary,
            fg=theme.text_muted, font=FONTS.body(),
        )

        # Header row
        ollama_header = tk.Frame(ollama_panel, bg=theme.bg_secondary)
        ollama_header.pack(fill=tk.X, pady=(0, 8))

        tk.Label(
            ollama_header, text=_("Ollama Local"), bg=theme.bg_secondary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(side=tk.LEFT)

        ollama_dot.pack(in_=ollama_header, side=tk.RIGHT)
        ollama_status_label.pack(in_=ollama_header, side=tk.RIGHT, padx=(0, 6))

        # URL field
        url_row = tk.Frame(ollama_panel, bg=theme.bg_secondary)
        url_row.pack(fill=tk.X, pady=(0, 8))

        tk.Label(
            url_row, text=_("Server"), bg=theme.bg_secondary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 6))

        ollama_url_var = tk.StringVar(value=self.ai_config.get_ollama_url())
        ollama_url_entry = accessible(tk.Entry(
            url_row, textvariable=ollama_url_var,
            bg=theme.bg_primary, fg=theme.text_primary,
            insertbackground=theme.text_primary, font=FONTS.small(),
            relief=tk.FLAT, width=30, highlightthickness=1,
            highlightbackground=theme.border_muted, highlightcolor=theme.accent_primary,
        ), _("Server"))
        ollama_url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3)

        server_note_var = tk.StringVar(value="")
        server_note = tk.Label(
            ollama_panel, textvariable=server_note_var, bg=theme.bg_secondary,
            fg=theme.accent_warning, font=FONTS.small(), wraplength=540,
            justify=tk.LEFT, anchor="w",
        )

        def _show_server_note():
            note = ollama_address_note(ollama_url_var.get())
            server_note_var.set(note)
            if note:
                server_note.pack(fill=tk.X, pady=(0, 8), after=url_row)
            else:
                server_note.pack_forget()

        def _on_server_change(*_args):
            model_choice.server_url = ollama_url_var.get().strip()
            model_picker.refresh(keep_typed=True)
            _show_server_note()

        _show_server_note()
        ollama_url_var.trace_add("write", _on_server_change)

        # Action buttons row
        action_row = tk.Frame(ollama_panel, bg=theme.bg_secondary)
        action_row.pack(fill=tk.X, pady=(0, 8))

        setup_btn = ModernButton(
            action_row,
            text=_("Open Ollama Setup"),
            style="primary",
            padx=10,
            pady=4,
            font=FONTS.small(),
        )
        setup_btn.pack(side=tk.LEFT, padx=(0, 6))

        start_btn = ModernButton(action_row, text=_("Start Server"), padx=10, pady=4, font=FONTS.small())
        start_btn.pack(side=tk.LEFT, padx=(0, 6))

        refresh_btn = ModernButton(action_row, text=_("Refresh"), padx=10, pady=4, font=FONTS.small())
        refresh_btn.pack(side=tk.LEFT)

        # Model download section
        download_frame = tk.Frame(ollama_panel, bg=theme.bg_secondary)
        download_frame.pack(fill=tk.X, pady=(0, 4))

        tk.Label(
            download_frame, text=_("Download model"), bg=theme.bg_secondary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).pack(side=tk.LEFT, padx=(0, 6))

        popular = OllamaManager.get_popular_models()
        model_names_for_pull = [f"{m[0]}  ({m[1]}): {m[2]}" for m in popular]

        pull_var = tk.StringVar(value=model_names_for_pull[0] if model_names_for_pull else "")
        pull_combo = accessible(ttk.Combobox(download_frame, textvariable=pull_var, values=model_names_for_pull, state="readonly", width=40), _("Download model"))
        pull_combo.pack(side=tk.LEFT, padx=(0, 6), ipady=2)

        # Progress label for downloads
        progress_var = tk.StringVar(value="")
        progress_label = tk.Label(
            ollama_panel, textvariable=progress_var,
            bg=theme.bg_secondary, fg=theme.accent_primary, font=FONTS.small(),
        )
        # Local models list
        local_models_frame = tk.Frame(ollama_panel, bg=theme.bg_secondary)
        local_models_label = tk.Label(
            local_models_frame, text="", bg=theme.bg_secondary,
            fg=theme.text_secondary, font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        local_models_label.pack(anchor="w")

        def _update_ollama_status(status: OllamaStatus):
            if not dialog.winfo_exists():
                return
            if not status.installed:
                ollama_status_var.set(_("Not installed"))
                ollama_dot.configure(fg=theme.accent_error)
                setup_btn.set_state("normal")
                start_btn.set_state("disabled")
            elif not status.running:
                ollama_status_var.set(_("Installed (v{version}), server stopped").format(version=status.version))
                ollama_dot.configure(fg=theme.accent_warning)
                setup_btn.set_state("disabled")
                start_btn.set_state("normal")
            else:
                n = len(status.models)
                ollama_status_var.set(format_plural(
                    "Running, {count} model available",
                    "Running, {count} models available",
                    n, count=n,
                ))
                ollama_dot.configure(fg=theme.accent_success)
                setup_btn.set_state("disabled")
                start_btn.set_state("disabled")

                # List installed models first, unless another provider was picked meanwhile
                if model_choice.provider == "ollama":
                    model_choice.set_installed([m["name"] for m in status.models])
                    model_picker.refresh(keep_typed=True)

                # Show local models list
                if status.models:
                    lines = [_("Installed models:")]
                    for m in status.models:
                        lines.append(f"  • {m['name']}  ({m.get('size', '')})")
                    local_models_label.configure(text="\n".join(lines))
                    local_models_frame.pack(fill=tk.X, pady=(6, 0))
                else:
                    local_models_frame.pack_forget()

        def _refresh_ollama():
            ollama_status_var.set(_("Checking…"))
            ollama_dot.configure(fg=theme.text_muted)
            ollama_url = ollama_url_var.get().strip() or OLLAMA_DEFAULT_URL

            def worker():
                mgr = OllamaManager(ollama_url)
                status = mgr.detect()
                self._post_to_ui(lambda: _update_ollama_status(status))

            threading.Thread(target=worker, daemon=True).start()

        def _open_ollama_setup():
            import webbrowser

            if webbrowser.open(OLLAMA_DOWNLOAD_URL):
                progress_var.set(
                    _(
                        "Ollama setup opened in your browser. Return here and "
                        "select Refresh when installation is complete."
                    )
                )
            else:
                progress_var.set(
                    _("Could not open Ollama setup. Visit {url}").format(
                        url=OLLAMA_DOWNLOAD_URL
                    )
                )
            progress_label.pack(fill=tk.X, pady=(4, 0))

        def _start_ollama():
            start_btn.set_state("disabled")
            start_btn.set_text(_("Starting…"))
            progress_var.set(_("Starting Ollama server…"))
            progress_label.pack(fill=tk.X, pady=(4, 0))

            def on_done(ok, msg):
                def update():
                    if not dialog.winfo_exists():
                        return
                    start_btn.set_text(_("Start Server"))
                    if ok:
                        progress_var.set(_("Server is running!"))
                        _refresh_ollama()
                    else:
                        progress_var.set(f"Start failed: {msg[:80]}")
                        start_btn.set_state("normal")
                self._post_to_ui(update)

            ollama_url = ollama_url_var.get().strip() or OLLAMA_DEFAULT_URL
            OllamaManager(ollama_url).start_server(on_done=on_done)

        def _pull_model():
            selected = pull_var.get()
            if not selected:
                return
            model_name = selected.split("  (")[0].strip()
            pull_btn.set_state("disabled")
            pull_btn.set_text(_("Downloading…"))
            progress_var.set(_("Pulling {model}…").format(model=model_name))
            progress_label.pack(fill=tk.X, pady=(4, 0))

            def on_progress(msg):
                self._post_to_ui(lambda: progress_var.set(msg[:80]))

            def on_done(ok, msg):
                def update():
                    if not dialog.winfo_exists():
                        return
                    pull_btn.set_text(_("Download"))
                    pull_btn.set_state("normal")
                    if ok:
                        progress_var.set(_("{model} ready!").format(model=model_name))
                        _refresh_ollama()
                    else:
                        progress_var.set(f"Pull failed: {msg[:80]}")
                self._post_to_ui(update)

            ollama_url = ollama_url_var.get().strip() or OLLAMA_DEFAULT_URL
            OllamaManager(ollama_url).pull_model(
                model_name, on_progress=on_progress, on_done=on_done,
            )

        pull_btn = ModernButton(download_frame, text=_("Download"), style="primary", padx=10, pady=4, font=FONTS.small())
        pull_btn.pack(side=tk.LEFT)

        setup_btn.command = _open_ollama_setup
        start_btn.command = _start_ollama
        refresh_btn.command = _refresh_ollama

        # ── Failover settings ──
        reliability_separator = tk.Frame(
            body,
            bg=theme.border_muted,
            height=1,
        )
        reliability_separator.pack(fill=tk.X, pady=10)

        tk.Label(
            body, text=_("Reliability"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(0, 4))
        tk.Label(
            body,
            text=_("Use a second provider only when the first result has low confidence."),
            bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        failover_frame = tk.Frame(body, bg=theme.bg_primary)
        failover_frame.pack(fill=tk.X, pady=(0, 8))

        failover_enabled_var = tk.BooleanVar(value=self.ai_config.get_failover_enabled())
        accessible(tk.Checkbutton(
            failover_frame,
            text=_("Retry uncertain results with a second provider"),
            variable=failover_enabled_var,
            bg=theme.bg_primary, fg=theme.text_primary,
            activebackground=theme.bg_primary, activeforeground=theme.text_primary,
            selectcolor=theme.bg_secondary, font=FONTS.body(),
        )).pack(anchor="w")

        failover_detail = tk.Frame(failover_frame, bg=theme.bg_primary, padx=20)
        failover_detail.pack(fill=tk.X, pady=(4, 0))
        failover_detail.grid_columnconfigure(3, weight=1)

        tk.Label(
            failover_detail, text=_("Failover provider:"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).grid(row=0, column=0, sticky="w", pady=2)

        fo_providers = [n for n in AI_PROVIDERS if n != "ollama"]
        fo_provider_var = tk.StringVar(value=self.ai_config.get_failover_provider())
        fo_combo = accessible(ttk.Combobox(failover_detail, textvariable=fo_provider_var,
                                values=fo_providers, state="readonly", width=16), _("Failover provider:"))
        fo_combo.grid(row=0, column=1, padx=8, pady=2)

        tk.Label(
            failover_detail, text=_("Model:"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).grid(row=1, column=0, sticky="w", pady=2)

        fo_choice = ModelChoice(
            fo_provider_var.get(), _provider_name(fo_provider_var.get()),
            self.ai_config.get_failover_model())
        fo_model_var = tk.StringVar(value=fo_choice.model)
        # Stretched to the width left beside the labels, rather than 56
        # characters that run past the window on a scaled display.
        fo_model_combo = accessible(ttk.Combobox(failover_detail, textvariable=fo_model_var, width=1), _("Failover model"))
        fo_model_combo.grid(row=1, column=1, columnspan=3, sticky="ew", padx=8, pady=2)
        fo_note = tk.Label(
            failover_detail, text="", bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=540, justify=tk.LEFT,
        )
        fo_note.grid(row=2, column=0, columnspan=4, sticky="w", pady=2)

        def _show_fo_note(*_args):
            fo_choice.type_name(fo_model_var.get())
            text, warning = fo_choice.details()
            fo_note.configure(
                text=text,
                fg=theme.accent_warning if warning and failover_enabled_var.get() else theme.text_muted)

        def _pick_fo_model(_event=None):
            fo_choice.pick(fo_model_var.get())
            fo_model_var.set(fo_choice.model)

        def _change_fo_provider(*_args):
            provider = fo_provider_var.get()
            info = AI_PROVIDERS.get(provider)
            if info:
                fo_choice.set_provider(provider, info.display_name, info.default_model)
                fo_model_combo["values"] = fo_choice.labels()
                fo_model_var.set(fo_choice.model)

        fo_model_combo["values"] = fo_choice.labels()
        fo_model_combo.bind("<<ComboboxSelected>>", _pick_fo_model)
        fo_model_var.trace_add("write", _show_fo_note)
        failover_enabled_var.trace_add("write", _show_fo_note)
        fo_provider_var.trace_add("write", _change_fo_provider)
        _show_fo_note()

        tk.Label(
            failover_detail, text=_("Threshold:"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ).grid(row=3, column=0, sticky="w", pady=2)

        fo_thresh_var = tk.DoubleVar(value=self.ai_config.get_failover_confidence_threshold())
        accessible(ttk.Spinbox(failover_detail, from_=0.1, to=1.0, increment=0.1,
                     textvariable=fo_thresh_var, width=6, format="%.1f"), _("Threshold:")).grid(row=3, column=1, sticky="w", padx=8, pady=2)

        wrap_to_width(tk.Label(
            failover_detail, text=_("Results below this confidence retry with the failover provider"),
            bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
        )).grid(row=4, column=0, columnspan=4, sticky="ew", pady=2)

        # ── Pacing settings ──
        tk.Frame(body, bg=theme.border_muted, height=1).pack(fill=tk.X, pady=10)

        tk.Label(
            body, text=_("Processing Limits"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(0, 4))
        tk.Label(
            body,
            text=_("Keep batch size and request rate conservative for steadier long runs."),
            bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        settings_frame = tk.Frame(body, bg=theme.bg_primary)
        settings_frame.pack(fill=tk.X, pady=(0, 8))
        settings_frame.grid_columnconfigure(1, weight=1)

        tk.Label(
            settings_frame, text=_("Batch size"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(),
        ).grid(row=0, column=0, sticky="w", pady=4)

        batch_var = tk.IntVar(value=self.ai_config.get_batch_size())
        accessible(ttk.Spinbox(settings_frame, from_=5, to=50, textvariable=batch_var, width=8), _("Batch size")).grid(row=0, column=1, padx=10, pady=4)

        tk.Label(
            settings_frame, text=_("Rate limit (req/min)"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(),
        ).grid(row=1, column=0, sticky="w", pady=4)

        rate_var = tk.IntVar(value=self.ai_config.get_rate_limit())
        accessible(ttk.Spinbox(settings_frame, from_=1, to=120, textvariable=rate_var, width=8), _("Rate limit (req/min)")).grid(row=1, column=1, padx=10, pady=4)

        tk.Label(
            settings_frame, text=_("Tag vocabulary"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(),
        ).grid(row=2, column=0, sticky="w", pady=4)

        vocabulary_labels = {
            "existing-only": _("Only tags already in my library"),
            "prefer-existing": _("Prefer existing tags"),
            "free": _("Let the model invent tags"),
        }
        vocabulary_var = tk.StringVar(value=vocabulary_labels[self.ai_config.get_tag_vocabulary_mode()])
        accessible(ttk.Combobox(
            settings_frame, textvariable=vocabulary_var, width=1, state="readonly",
            values=[vocabulary_labels[m] for m in TAG_VOCABULARY_MODES],
        ), _("Tag vocabulary")).grid(row=2, column=1, padx=10, pady=4, sticky="ew")

        tk.Label(
            settings_frame, text=_("Max tags per bookmark"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(),
        ).grid(row=3, column=0, sticky="w", pady=4)

        max_tags_var = tk.IntVar(value=self.ai_config.get_max_suggested_tags())
        accessible(ttk.Spinbox(settings_frame, from_=1, to=5, textvariable=max_tags_var, width=8), _("Max tags per bookmark")).grid(row=3, column=1, padx=10, pady=4)

        tk.Label(
            body,
            text=_("Reusing existing tags keeps the library searchable. Unbounded tagging "
                   "creates thousands of single-use tags."),
            bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        tk.Label(
            body, text=_("Your tagging instructions"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(),
        ).pack(anchor="w", pady=(4, 2))
        instructions_text = accessible(tk.Text(
            body, height=3, width=64, wrap=tk.WORD, undo=True,
            bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary, font=FONTS.small(),
            relief=tk.FLAT, highlightthickness=1,
            highlightbackground=theme.border_muted, highlightcolor=theme.accent_primary,
        ), _("Your tagging instructions"))
        instructions_text.insert("1.0", self.ai_config.get_tag_instructions())
        instructions_text.pack(anchor="w", fill=tk.X, pady=(0, 2))
        # Tab moves on to the next field instead of typing a tab character.
        instructions_text.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus_set(), "break")[1])
        instructions_count_var = tk.StringVar()

        def update_instructions_count(_event=None):
            # <<Modified>> fires once until the flag is cleared, for typing and pasting alike.
            instructions_text.edit_modified(False)
            used = len(instructions_text.get("1.0", "end-1c").strip())
            instructions_count_var.set(format_message(
                "Used by every tagging request, here and in bop and MCP. {used} of {limit} characters.",
                used=used, limit=TAG_INSTRUCTIONS_MAX_CHARS,
            ))

        instructions_text.bind("<<Modified>>", update_instructions_count, add="+")
        update_instructions_count()
        tk.Label(
            body, textvariable=instructions_count_var, bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        # ── Provider change handler ──
        def on_provider_change(*_args):
            provider = provider_var.get()
            info = AI_PROVIDERS.get(provider)
            if info:
                if model_choice.provider != provider:
                    model_choice.set_provider(provider, info.display_name, info.default_model)
                api_key_var.set(self.ai_config.get_api_key(provider))
                key_store_var.set(api_key_store_text(self.ai_config.get_api_key_store(provider)))
            model_picker.refresh()

            if provider == "ollama":
                ollama_panel.pack(
                    fill=tk.X,
                    pady=(8, 4),
                    before=reliability_separator,
                )
                api_key_frame.pack_forget()
                _refresh_ollama()
            else:
                ollama_panel.pack_forget()
                api_key_frame.pack(
                    fill=tk.X,
                    pady=(0, 8),
                    before=reliability_separator,
                )

        provider_var.trace_add("write", on_provider_change)
        on_provider_change()

        # ── Test connection ──
        def test_connection():
            provider = provider_var.get()
            model = model_choice.model
            key = api_key_var.get()

            if not key and provider not in ("ollama",):
                pl = AI_PROVIDERS.get(provider)
                messagebox.showwarning(
                    _("API Key Required"),
                    _("Enter an API key for {provider} before testing.").format(provider=pl.display_name if pl else provider),
                    parent=dialog,
                )
                return

            if test_btn.state != "normal":
                return
            # The test runs on a copy of the settings, so nothing the rest of
            # the app reads changes while it waits, and an unsaved Ollama
            # address doesn't stay behind afterwards.
            trial = copy.copy(self.ai_config)
            trial._config = copy.deepcopy(self.ai_config._config)
            trial._config["provider"] = provider
            trial._config["model"] = model
            trial._config.setdefault("api_keys", {})[provider] = key
            if provider == "ollama":
                trial._config["ollama_url"] = ollama_url_var.get().strip() or OLLAMA_DEFAULT_URL

            def finish(success: bool, message: str) -> None:
                if not dialog.winfo_exists():
                    return
                test_btn.set_text(_("Test Provider"))
                test_btn.set_state("normal")
                if success:
                    self._show_toast(message, "success")
                else:
                    messagebox.showerror(_("Connection Failed"), message, parent=dialog)

            def worker() -> None:
                try:
                    success, message = create_ai_client(trial).test_connection()
                except Exception as exc:
                    success, message = False, str(exc)[:300]
                self._post_to_ui(lambda: finish(success, message))

            test_btn.set_text(_("Testing…"))
            test_btn.set_state("disabled")
            threading.Thread(target=worker, daemon=True).start()

        test_btn = ModernButton(
            body, text=_("Test Provider"), command=test_connection,
            style="primary", padx=14, pady=6,
        )
        test_btn.pack(anchor="w", pady=(8, 4))

        self._build_keyword_search_section(body, dialog, theme)

        # ── Search model ──
        tk.Frame(body, bg=theme.border_muted, height=1).pack(fill=tk.X, pady=10)
        tk.Label(
            body, text=_("Search Model"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True),
        ).pack(anchor="w", pady=(0, 4))
        tk.Label(
            body,
            text=_("Semantic search, Ask and Similar bookmarks run on this model, on this PC. "
                   "Switching downloads it once and re-embeds your library in the background. "
                   "Search keeps using the current model until that's done."),
            bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))
        current_search_model = indexed_model_name() or DEFAULT_MODEL
        search_model_var = tk.StringVar(value=current_search_model)
        search_notes = {
            "default": _("English. The model search starts with."),
            "granite": _("English. A newer model trained for search, slower to build."),
            "multilingual": _("101 languages. Quick to build, so it suits large libraries."),
        }
        for choice in SEARCH_MODEL_CHOICES:
            row = tk.Frame(body, bg=theme.bg_primary)
            row.pack(fill=tk.X, pady=1)
            accessible(tk.Radiobutton(
                row, text=choice["label"], variable=search_model_var, value=choice["model"],
                bg=theme.bg_primary, fg=theme.text_primary,
                activebackground=theme.bg_primary, activeforeground=theme.text_primary,
                selectcolor=theme.bg_secondary, font=FONTS.body(),
            )).pack(side=tk.LEFT)
            tk.Label(
                row, text=format_message(
                    "{note} About {size} MB.", note=search_notes[choice["key"]], size=choice["size_mb"]),
                bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
                wraplength=380, justify=tk.LEFT,
            ).pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
        switching = getattr(self, "_search_model_switch", None)
        if switching:
            search_status = format_message(
                "Switching to {model}. Search uses {current} until it's done.",
                model=search_model_label(switching["model"]), current=search_model_label(current_search_model))
        else:
            search_status = format_message("In use: {model}.", model=search_model_label(current_search_model))
        tk.Label(
            body, text=search_status, bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), wraplength=590, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 6))

        # ── Footer buttons ──
        footer = tk.Frame(dialog, bg=theme.bg_secondary, padx=20, pady=14)
        footer.pack(fill=tk.X, side=tk.BOTTOM)

        def save():
            self.ai_config.set_provider(provider_var.get())
            self.ai_config.set_model(model_choice.model)
            key_store = self.ai_config.set_api_key(provider_var.get(), api_key_var.get())
            self.ai_config.set_batch_size(batch_var.get())
            self.ai_config.set_rate_limit(rate_var.get())
            selected_label = vocabulary_var.get()
            for mode, label in vocabulary_labels.items():
                if label == selected_label:
                    self.ai_config.set_tag_vocabulary_mode(mode)
                    break
            self.ai_config.set_max_suggested_tags(max_tags_var.get())
            self.ai_config.set_tag_instructions(instructions_text.get("1.0", "end-1c"))
            if provider_var.get() == "ollama":
                url = ollama_url_var.get().strip().rstrip("/")
                if url:
                    self.ai_config._config["ollama_url"] = url
            # Failover
            self.ai_config._config["failover_enabled"] = failover_enabled_var.get()
            self.ai_config._config["failover_provider"] = fo_provider_var.get()
            self.ai_config._config["failover_model"] = fo_choice.model
            self.ai_config._config["failover_confidence_threshold"] = fo_thresh_var.get()
            self.ai_config.save_config()
            dialog.destroy()
            if search_model_var.get() != current_search_model:
                self._switch_search_model(search_model_var.get())
            if key_store and provider_var.get() != "ollama":
                self._show_toast(
                    _("Assistant settings saved. {where}.").format(where=api_key_store_text(key_store)),
                    "success" if key_store == KEY_STORE_KEYRING else "warning",
                )
            else:
                self._show_toast(_("Assistant settings saved"), "success")

        ModernButton(footer, text=_("Save Settings"), command=save, style="success", padx=20, pady=7).pack(side=tk.RIGHT)
        ModernButton(footer, text=_("Cancel"), command=dialog.destroy, padx=16, pady=7).pack(side=tk.RIGHT, padx=(0, 8))
        dialog.bind("<Escape>", lambda e: dialog.destroy())
