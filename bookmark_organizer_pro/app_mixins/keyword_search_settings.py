"""Pick the keyword search profile from Assistant Settings."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from bookmark_organizer_pro.i18n import _, format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.vector_store import (
    FTS_PROFILES,
    fts_profiles_report,
    language_model_home,
)
from bookmark_organizer_pro.ui.foundation import FONTS
from bookmark_organizer_pro.ui.tk_interactions import accessible
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width


def _profile_label(profile: str) -> str:
    spec = FTS_PROFILES.get(profile)
    return _(spec["label"]) if spec else profile


def keyword_rebuild_message(profile: str, result: dict) -> tuple[str, str]:
    """The toast text and style for a finished keyword index rebuild."""
    label = _profile_label(profile)
    if result.get("ok"):
        return format_message("Keyword search now uses the {profile} profile.", profile=label), "success"
    reason = str(result.get("reason") or "")
    if reason == "model_missing":
        text = format_message(
            "The {profile} profile needs its tokenizer model in {folder}. Nothing is downloaded.",
            profile=label,
            folder=language_model_home() / FTS_PROFILES.get(profile, {}).get("model", ""),
        )
    elif reason == "lancedb_unavailable":
        text = _("Keyword search profiles need LanceDB, which isn't installed.")
    elif reason == "index_not_ready":
        text = _("There's no search index on this PC yet. Run bop embed to build it, then pick a profile here.")
    elif reason == "generation_table_missing":
        text = _("The search index files are missing. Run bop embed to rebuild them.")
    elif reason == "index_changed":
        text = format_message(
            "The search index changed while the {profile} keyword index was being built, "
            "so search keeps using the one it had. Pick it again to retry.",
            profile=label,
        )
    elif reason == "build_failed":
        text = format_message(
            "The {profile} keyword index didn't pass its checks, so search keeps using "
            "the one it had. The log has the details.",
            profile=label,
        )
    else:
        text = format_message(
            "The {profile} keyword index couldn't be built ({reason}), so search keeps using the one it had.",
            profile=label,
            reason=reason,
        )
    return text, "error"


class KeywordProfilePicker:
    """Keep the profile rows, the note under them and a running rebuild in step.

    Every profile is listed. One that can't be built here (a model-backed
    profile without its model, or any profile without LanceDB) stays visible
    but can't be picked. Picking one starts its rebuild at once.
    """

    def __init__(self, variable, rows, note, theme, *, alive: Callable[[], bool] = lambda: True):
        self.variable = variable
        self.rows = rows
        self.note = note
        self.theme = theme
        self.alive = alive
        self.start: Callable[[str], None] = lambda _profile: None
        self.profiles = {entry["profile"]: entry for entry in fts_profiles_report()}
        self.current = ""
        self.state = ""
        self.building = ""

    def pickable(self, profile: str) -> bool:
        entry = self.profiles.get(profile)
        return bool(
            entry
            and entry["available"]
            and self.state not in ("", "not_supported")
            and not self.building
        )

    def show_status(self, status: dict) -> None:
        """Show which profile the index uses, from ``VectorStore.fts_status()``."""
        self.current = str(status.get("profile") or "")
        self.state = str(status.get("state") or "unknown")
        self.variable.set(self.current)
        self.render()

    def show_error(self, error: BaseException) -> None:
        log.warning("Keyword index status check failed: %s", error, exc_info=error)
        self.state = "unknown"
        self.render(note=format_message(
            "The keyword index couldn't be checked, so the profile in use isn't shown. {error}",
            error=error,
        ))

    def pick(self) -> None:
        profile = self.variable.get()
        if profile == self.current or not self.pickable(profile):
            self.variable.set(self.current)
            return
        self.building = profile
        self.render()
        self.start(profile)

    def finish(self, profile: str, result: dict) -> tuple[str, str]:
        """Take a finished rebuild back. Returns the toast text and style."""
        self.building = ""
        if result.get("ok"):
            self.current = profile
            self.state = "ready"
        # A tokenizer model may have been added since the dialog opened.
        self.profiles = {entry["profile"]: entry for entry in fts_profiles_report()}
        if self.alive():
            self.variable.set(self.current)
            self.render()
        return keyword_rebuild_message(profile, result)

    def _detail(self, entry: dict) -> str:
        if entry["available"]:
            return _(entry["summary"])
        return format_message(
            "Not available here. It needs the {model} tokenizer model in {folder}, and nothing is downloaded.",
            model=entry["model"],
            folder=language_model_home() / entry["model"],
        )

    def _note(self) -> tuple[str, bool]:
        if self.building:
            return format_message(
                "Building the {profile} keyword index. Search keeps using the current one until it's ready.",
                profile=_profile_label(self.building),
            ), False
        if not self.state:
            return _("Checking the keyword index…"), False
        if self.state == "not_supported":
            return _("Keyword search profiles need LanceDB, which isn't installed."), True
        if self.state == "unknown":
            return _("Pick a profile to build its keyword index in the background."), False
        label = _profile_label(self.current)
        if self.state == "unavailable":
            return format_message(
                "Keyword search is set to the {profile} profile, but its tokenizer model isn't on "
                "this PC, so keyword matches are off. Pick another profile to switch.",
                profile=label,
            ), True
        return format_message(
            "Keyword search uses the {profile} profile. Picking another builds a new keyword index "
            "in the background, and search keeps using this one until it's ready.",
            profile=label,
        ), False

    def render(self, note: str | None = None) -> None:
        for profile, (radio, detail) in self.rows.items():
            radio.configure(state=tk.NORMAL if self.pickable(profile) else tk.DISABLED)
            entry = self.profiles.get(profile)
            if entry:
                detail.configure(text=self._detail(entry))
        text, warning = (note, True) if note is not None else self._note()
        self.note.configure(text=text, fg=self.theme.accent_warning if warning else self.theme.text_muted)


class KeywordSearchSettingsMixin:
    """The keyword search section of Assistant Settings."""

    def _keyword_search_store(self):
        """A store of its own, so other searches keep their index while it rebuilds."""
        from bookmark_organizer_pro.services.embeddings import EmbeddingService
        from bookmark_organizer_pro.services.vector_store import VectorStore

        return VectorStore(EmbeddingService(), source_digest_resolver=self._bookmark_source_digest)

    def _build_keyword_search_section(self, parent, dialog, theme) -> KeywordProfilePicker:
        tk.Frame(parent, bg=theme.border_muted, height=1).pack(fill=tk.X, pady=10)
        tk.Label(
            parent, text=_("Keyword search"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True), anchor="w",
        ).pack(fill=tk.X, pady=(0, 4))
        intro = tk.Label(
            parent,
            text=_("How words are split when you search by keyword. Pick the profile that fits "
                   "the languages your bookmarks are in."),
            bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
            justify=tk.LEFT, anchor="w",
        )
        intro.pack(fill=tk.X, pady=(0, 6))
        wrap_to_width(intro)

        variable = tk.StringVar(value="")
        rows = {}
        for entry in fts_profiles_report():
            row = tk.Frame(parent, bg=theme.bg_primary)
            row.pack(fill=tk.X, pady=1)
            radio = accessible(tk.Radiobutton(
                row, text=_(entry["label"]), variable=variable, value=entry["profile"],
                state=tk.DISABLED, bg=theme.bg_primary, fg=theme.text_primary,
                activebackground=theme.bg_primary, activeforeground=theme.text_primary,
                disabledforeground=theme.text_muted, selectcolor=theme.bg_secondary,
                font=FONTS.body(), anchor="nw",
            ))
            radio.pack(side=tk.LEFT, anchor="n")
            detail = tk.Label(
                row, text="", bg=theme.bg_primary, fg=theme.text_muted,
                font=FONTS.small(), justify=tk.LEFT, anchor="w",
            )
            detail.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0), pady=(3, 0))
            wrap_to_width(detail)
            rows[entry["profile"]] = (radio, detail)

        note = tk.Label(
            parent, text="", bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(), justify=tk.LEFT, anchor="w",
        )
        note.pack(fill=tk.X, pady=(6, 8))
        wrap_to_width(note)

        picker = KeywordProfilePicker(variable, rows, note, theme, alive=dialog.winfo_exists)
        for radio, _detail in rows.values():
            radio.configure(command=picker.pick)
        picker.render()
        self._start_keyword_picker(picker)
        return picker

    def _start_keyword_picker(self, picker: KeywordProfilePicker) -> None:
        """Wire a picker to the worker thread and read the profile in use there."""
        picker.start = lambda profile: self._rebuild_keyword_index(picker, profile)
        self.task_runner.run_task(
            "keyword-profile-status",
            lambda: self._keyword_search_store().fts_status(),
            on_complete=lambda status: picker.show_status(status) if picker.alive() else None,
            on_error=lambda error: picker.show_error(error) if picker.alive() else None,
        )

    def _rebuild_keyword_index(self, picker: KeywordProfilePicker, profile: str) -> None:
        self._set_status(format_message(
            "Building the {profile} keyword index…", profile=_profile_label(profile)))
        self.task_runner.run_task(
            "keyword-profile-rebuild",
            lambda: self._keyword_search_store().rebuild_fts(profile),
            on_complete=lambda result: self._finish_keyword_rebuild(picker, profile, result),
            on_error=lambda error: self._finish_keyword_rebuild(
                picker, profile, {"ok": False, "reason": "build_failed", "error": error}),
        )

    def _finish_keyword_rebuild(self, picker: KeywordProfilePicker, profile: str, result: dict) -> None:
        message, style = picker.finish(profile, result)
        if not result.get("ok"):
            error = result.get("error")
            log.warning(
                "Keyword index rebuild for the %s profile failed: %s",
                profile, error or result.get("reason"), exc_info=error,
            )
        self._set_status(message)
        self._show_toast(message, style)
