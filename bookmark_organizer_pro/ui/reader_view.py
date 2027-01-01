"""Desktop reader dialog with highlight and note editing."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, ttk
from typing import Callable, List

from bookmark_organizer_pro.i18n import _, format_date, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.speech import (
    ReadAloud,
    list_voices,
    pick_voice,
    speech_available,
    speech_settings,
)
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.ingest import (
    TEXT_SOURCE_KEY,
    WAYBACK_SOURCE,
    ContentIngestor,
    IngestResult,
)
from bookmark_organizer_pro.services.reader_annotations import (
    HIGHLIGHT_COLORS,
    ReaderAnnotationStore,
    ReaderHighlight,
    annotation_format_for_path,
    export_annotations,
    read_extracted_text,
)
from bookmark_organizer_pro.services.reader_progress import (
    DEFAULT_PROGRESS_STATE,
    ReaderProgress,
    ReaderProgressStore,
)
from bookmark_organizer_pro.services.reader_suitability import (
    MARGINAL,
    SUITABLE,
    UNSUITABLE,
    ReaderSuitability,
    bookmark_suitability,
)
from bookmark_organizer_pro.services.snapshot import open_snapshot_file
from bookmark_organizer_pro.utils.runtime import open_external_url

from .foundation import FONTS, readable_text_on, scaled_px
from .widget_controls import ModernButton
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import flow_wrap, wrap_to_width
from .widgets import apply_window_chrome, get_theme
from .tk_interactions import accessible


def text_index_offset(text_widget: tk.Text, index: str) -> int:
    """Return the zero-based character offset for a Tk text index."""
    count = text_widget.count("1.0", index, "chars")
    return int(count[0]) if count else 0


def reader_empty_message(bookmark: Bookmark) -> str:
    mime_type = str(bookmark.snapshot_mime_type or "").lower()
    if mime_type == "application/pdf":
        return _(
            "This bookmark has a verified PDF offline copy. Open the offline copy "
            "to read it; highlights require separately extracted text."
        )
    if mime_type.startswith("image/"):
        return _(
            "This bookmark has a verified image offline copy. Open the offline copy "
            "to view it; highlights require separately extracted text."
        )
    return _(
        "There's no text to read here yet.\n\n"
        "Use the buttons above to extract the text or open the page itself."
    )


def reader_notice(verdict: ReaderSuitability | None) -> tuple[str, str] | None:
    """Return a headline and a reason to show above the text, or None if it reads fine."""
    if verdict is None:
        return (
            _("This page hasn't been extracted yet."),
            _("Extract its text to read and highlight it here."),
        )
    if verdict.state == SUITABLE:
        return None
    headline = {
        MARGINAL: _("This page may not read well here."),
        UNSUITABLE: _("This doesn't look like an article."),
    }.get(verdict.state, _("There's no text to read from this page."))
    reason = {
        "short": _("Only a little text was found."),
        "many_links": _("A lot of the text is links to other pages."),
        "little_prose": _("Most of the text is lists, tables, or short fragments."),
        "too_short": _("Only a few words were found."),
        "mostly_links": _("It's mostly links to other pages."),
        "sign_in": _("The site showed a sign-in form instead of the page."),
        "bot_check": _("The site showed a bot check instead of the page."),
        "cookie_wall": _("The site showed a cookie notice instead of the page."),
        "error_page": _("The site answered with an error page."),
        "media": _("It's mainly video, audio, or images."),
        "no_text": _("The page loaded, but no readable text came out of it."),
        "fetch_failed": _("The page couldn't be loaded for reading."),
        "no_extractor": _("No text extractor is installed."),
        "missing_text": _("The saved text file is missing."),
    }[verdict.reason]
    return headline, reason


def reader_subtitle(bookmark: Bookmark) -> str:
    """The line under the title, which says so when the text is an archived copy."""
    source = (bookmark.custom_data or {}).get(TEXT_SOURCE_KEY)
    if not isinstance(source, dict) or source.get("kind") != WAYBACK_SOURCE:
        return _("Highlight important passages and save notes for later review.")
    try:
        captured = datetime.strptime(str(source.get("captured") or "")[:8], "%Y%m%d").date()
    except ValueError:
        return _("This text comes from the Wayback Machine's copy of the page, not the live site.")
    return format_message(
        "This text comes from the Wayback Machine's copy of the page from {date}, not the live site.",
        date=format_date(captured),
    )


def suitability_message(verdict: ReaderSuitability) -> str:
    """Describe a verdict in one line for the status bar and the timeline."""
    notice = reader_notice(verdict)
    return " ".join(notice) if notice else _("This page reads well in Reader View.")


#: How often Reader View moves the spoken-word mark while reading aloud.
_SPEECH_POLL_MS = 150


class ReaderViewDialog(tk.Toplevel):
    """Read extracted bookmark text and manage persisted highlights."""

    # Nothing is being read aloud until Play is pressed; _build gives each
    # window its own button map.
    _speech = None
    speech_buttons: dict = {}

    def __init__(
        self,
        parent,
        bookmark: Bookmark,
        store: ReaderAnnotationStore | None = None,
        progress_store: ReaderProgressStore | None = None,
        on_progress_changed: Callable[[Bookmark], None] | None = None,
        highlight_id: str | None = None,
        library=None,
        ingest: Callable[[Bookmark], IngestResult] | None = None,
    ):
        theme = get_theme()
        super().__init__(parent)
        self.bookmark = bookmark
        self.store = store or ReaderAnnotationStore()
        self.progress_store = progress_store or ReaderProgressStore()
        self.on_progress_changed = on_progress_changed
        self.highlight_id = str(highlight_id or "").strip()
        self.library = library
        self._ingest = ingest or (lambda item: ContentIngestor().ingest_bookmark(item))
        self._extracting = False
        self.text_content = read_extracted_text(bookmark)
        self.suitability = bookmark_suitability(bookmark, self.text_content)
        self._progress: ReaderProgress | None = self.progress_store.restore(
            int(bookmark.id), self.text_content,
        )
        if self._progress is None and bookmark.reader_progress_updated_at:
            self._progress = ReaderProgress(
                bookmark_id=int(bookmark.id),
                state=bookmark.reader_progress_state,
                position=bookmark.reader_progress_position,
                content_length=len(self.text_content),
                source_sha256=bookmark.reader_progress_source_sha256,
                updated_at=bookmark.reader_progress_updated_at,
            )
        self.progress_store.apply_to_bookmark(self.bookmark, self._progress)
        self._progress_after: str | None = None
        self._restoring_progress = False
        self.highlight_ids: List[str] = []
        self._deleted_highlight: ReaderHighlight | None = None

        self.title(_("Reader: {title}").format(title=bookmark.title))
        apply_screen_aware_geometry(self, 980, 720)
        self.minsize(720, 520)
        self.configure(bg=theme.bg_primary)
        self.transient(parent)
        apply_window_chrome(self)

        self._build()
        self._load_highlights(select_id=self.highlight_id or None)
        self._update_progress_display()
        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(50, self.text.focus_set)
        self.after_idle(self._restore_reader_position)

    def _build(self) -> None:
        theme = get_theme()

        header = tk.Frame(self, bg=theme.bg_secondary, padx=16, pady=8)
        header.pack(fill=tk.X)
        # The controls on the right go in before the title, so they keep their
        # room and a long title wraps in what is left. When the title would get
        # less than a short line, the controls move under it instead.
        tools = tk.Frame(header, bg=theme.bg_secondary)
        tools.pack(side=tk.RIGHT)
        self._header_tools = tools
        self._header_stacked = False
        self.export_button = ModernButton(
            tools,
            text=_("Export highlights"),
            command=self._export_highlights,
            style="primary",
        )
        self.export_button.pack(side=tk.RIGHT, padx=(12, 0))
        self._build_speech_controls(tools)
        title_stack = tk.Frame(header, bg=theme.bg_secondary)
        title_stack.pack(side=tk.LEFT, fill=tk.X, expand=True)
        wrap_to_width(tk.Label(
            title_stack,
            text=self.bookmark.title or self.bookmark.url,
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            font=FONTS.header(bold=True),
        )).pack(fill=tk.X)
        self.subtitle_label = wrap_to_width(tk.Label(
            title_stack,
            text=reader_subtitle(self.bookmark),
            bg=theme.bg_secondary,
            fg=theme.text_secondary,
            font=FONTS.small(),
        ))
        self.subtitle_label.pack(fill=tk.X, pady=(3, 0))
        header.bind("<Configure>", lambda _event: self._fit_header(header, title_stack), add="+")

        self._build_notice()

        body = tk.PanedWindow(self, orient=tk.HORIZONTAL, bg=theme.bg_primary, sashwidth=4)
        body.pack(fill=tk.BOTH, expand=True, padx=12, pady=6)
        self.reader_body = body

        text_frame = tk.Frame(body, bg=theme.bg_primary)
        self.text = accessible(tk.Text(
            text_frame,
            wrap=tk.WORD,
            bg=theme.bg_primary,
            fg=theme.text_primary,
            insertbackground=theme.text_primary,
            selectbackground=theme.selection,
            selectforeground=theme.text_primary,
            relief=tk.FLAT,
            padx=14,
            pady=14,
            font=FONTS.body(),
            # The default 80 columns asks for more width than a laptop window
            # has, and the paned window then cuts the highlights panel off.
            width=1,
        ), _("Article text"))
        scrollbar = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.text.yview)
        self.reader_scrollbar = scrollbar
        self.text.configure(yscrollcommand=self._on_text_scroll)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.insert(
            "1.0",
            self.text_content or reader_empty_message(self.bookmark),
        )
        self.text.configure(state=tk.DISABLED)
        body.add(text_frame, minsize=scaled_px(self, 360), stretch="always")

        side = tk.Frame(body, bg=theme.bg_secondary, padx=12, pady=12)
        # Wide enough for the note buttons to sit two to a line in longer languages.
        side_width = scaled_px(self, 380)
        body.add(side, minsize=scaled_px(self, 300), width=side_width, stretch="never")
        side.grid_columnconfigure(0, weight=1)
        # The list and the note grow into any spare height. Their minimums are
        # small so a short window keeps every note button in view instead.
        side.grid_rowconfigure(3, weight=3, minsize=scaled_px(self, 44))
        side.grid_rowconfigure(6, weight=1, minsize=scaled_px(self, 28))

        progress_frame = tk.Frame(self._header_tools, bg=theme.bg_secondary)
        progress_frame.pack(side=tk.RIGHT, padx=(8, 0))
        tk.Label(
            progress_frame,
            text=_("Reading progress"),
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            font=FONTS.body(bold=True),
            anchor="w",
        ).pack(fill=tk.X)
        self.progress_label = tk.Label(
            progress_frame,
            text="",
            bg=theme.bg_secondary,
            fg=theme.text_secondary,
            font=FONTS.small(),
            anchor="w",
        )
        self.progress_label.pack(side=tk.LEFT, padx=(0, 5))
        self.progress_state_var = tk.StringVar(value="unread")
        self.progress_combo = accessible(ttk.Combobox(
            progress_frame,
            textvariable=self.progress_state_var,
            values=[_("Unread"), _("In progress"), _("Finished")],
            state="readonly",
            width=11,
        ), _("Reading progress"))
        self.progress_combo.pack(side=tk.LEFT, padx=(0, 5))
        self.progress_combo.bind("<<ComboboxSelected>>", self._on_progress_combo)
        self.reset_progress_button = ModernButton(
            progress_frame,
            text=_("Reset"),
            command=self._reset_progress,
            padx=3,
            pady=1,
            font=FONTS.tiny(),
        )
        self.reset_progress_button.pack(side=tk.LEFT)

        tk.Label(
            side,
            text=_("Highlights"),
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            font=FONTS.body(bold=True),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")
        wrap_to_width(tk.Label(
            side,
            text=_("Select text in the reader, choose a color, then add a highlight."),
            bg=theme.bg_secondary,
            fg=theme.text_muted,
            font=FONTS.small(),
        )).grid(row=1, column=0, sticky="ew", pady=(2, 6))

        self.status = wrap_to_width(tk.Label(
            side,
            text="",
            bg=theme.bg_secondary,
            fg=theme.text_muted,
            font=FONTS.small(),
        ))
        self.status.grid(row=2, column=0, sticky="ew", pady=(0, 6))

        self.highlight_list = accessible(tk.Listbox(
            side,
            bg=theme.bg_primary,
            fg=theme.text_primary,
            selectbackground=theme.selection,
            selectforeground=theme.text_primary,
            relief=tk.FLAT,
            height=4,
            font=FONTS.small(),
        ), _("Highlights"))
        self.highlight_list.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
        self.highlight_list.bind("<<ListboxSelect>>", self._on_highlight_selected)

        controls = tk.Frame(side, bg=theme.bg_secondary)
        controls.grid(row=4, column=0, sticky="ew")
        self.color_var = tk.StringVar(value="yellow")
        self.color_combo = accessible(ttk.Combobox(
            controls,
            textvariable=self.color_var,
            values=list(HIGHLIGHT_COLORS.keys()),
            width=8,
            state="readonly",
        ), _("Highlight color"))
        self.add_button = ModernButton(
            controls,
            text=_("Add highlight"),
            command=self._add_highlight_from_selection,
            style="success",
            padx=10,
            pady=4,
            font=FONTS.small(),
        )
        # Side by side, which leaves the short panel room for the note buttons.
        self.add_button.pack(side=tk.RIGHT, fill=tk.Y, padx=(7, 0))
        self.color_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        tk.Label(
            side,
            text=_("Note"),
            bg=theme.bg_secondary,
            fg=theme.text_secondary,
            font=FONTS.small(),
            anchor="w",
        ).grid(row=5, column=0, sticky="ew", pady=(9, 4))
        self.note_text = accessible(tk.Text(
            side,
            height=2,
            wrap=tk.WORD,
            bg=theme.bg_primary,
            fg=theme.text_primary,
            relief=tk.FLAT,
            font=FONTS.small(),
            padx=8,
            pady=8,
        ), _("Note"))
        self.note_text.grid(row=6, column=0, sticky="nsew")

        note_actions = tk.Frame(side, bg=theme.bg_secondary)
        note_actions.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        self.save_note_button = ModernButton(
            note_actions,
            text=_("Save note"),
            command=self._save_selected_note,
            style="primary",
            padx=10,
            pady=4,
            font=FONTS.small(),
        )
        self.delete_button = ModernButton(
            note_actions,
            text=_("Delete highlight"),
            command=self._delete_selected_highlight,
            style="danger",
            padx=10,
            pady=4,
            font=FONTS.small(),
        )
        self.relink_button = ModernButton(
            note_actions,
            text=_("Relink orphan to selection"),
            command=self._relink_selected_highlight,
            state="disabled",
            padx=10,
            pady=4,
            font=FONTS.small(),
            tooltip=_("Attach the selected orphan to a new passage"),
        )
        self.undo_delete_button = ModernButton(
            note_actions,
            text=_("Undo"),
            command=self._undo_deleted_highlight,
            state="disabled",
            padx=10,
            pady=4,
            font=FONTS.small(),
            tooltip=_("Restore the last deleted highlight"),
        )
        # As many to a line as the panel has room for, so no button is squeezed
        # to nothing when the labels run long.
        flow_wrap(
            note_actions,
            (self.save_note_button, self.delete_button, self.relink_button, self.undo_delete_button),
            side_width - scaled_px(self, 24),
        )
        self._show_notice()

    def _fit_header(self, header, title_stack) -> None:
        """Put the header controls beside the title, or under it when it is cramped."""
        tools = self._header_tools
        room = header.winfo_width() - tools.winfo_reqwidth() - scaled_px(header, 32)
        stacked = room < scaled_px(header, 260)
        if stacked == self._header_stacked:
            return
        self._header_stacked = stacked
        if stacked:
            tools.pack_configure(side=tk.BOTTOM, anchor="w", pady=(scaled_px(header, 8), 0))
        else:
            tools.pack_configure(side=tk.RIGHT, anchor="center", pady=0)
        tools.pack_configure(before=title_stack)

    # ---- read aloud -----------------------------------------------------------
    def _build_speech_controls(self, header) -> None:
        """Play, Pause and Stop, shown only where Windows voices can be used."""
        self._speech: ReadAloud | None = None
        self._speech_events: "queue.Queue[tuple]" = queue.Queue()
        self.speech_buttons: dict[str, ModernButton] = {}
        if not speech_available() or not self.text_content:
            return
        theme = get_theme()
        controls = tk.Frame(header, bg=theme.bg_secondary)
        controls.pack(side=tk.RIGHT, padx=(12, 0))
        for key, label, command in (
            ("play", _("Read aloud"), self._speech_play),
            ("pause", _("Pause"), self._speech_pause),
            ("stop", _("Stop"), self._speech_stop),
        ):
            button = ModernButton(controls, text=label, command=command, padx=8, pady=4)
            button.pack(side=tk.LEFT, padx=(0, 4))
            self.speech_buttons[key] = button
        self._sync_speech_buttons()

    def _sync_speech_buttons(self) -> None:
        if not self.speech_buttons:
            return
        speaking = self._speech is not None and self._speech.running
        paused = speaking and self._speech.paused
        self.speech_buttons["play"].set_text(_("Resume") if paused else _("Read aloud"))
        for key, enabled in (
            ("play", not speaking or paused),
            ("pause", speaking and not paused),
            ("stop", speaking),
        ):
            self.speech_buttons[key].set_state("normal" if enabled else "disabled")

    def _speech_start_position(self) -> int:
        """Where to begin: the selection if there is one, else the first visible line."""
        try:
            first = self.text.index(tk.SEL_FIRST) if self.text.tag_ranges(tk.SEL) else self.text.index("@0,0")
            counted = self.text.count("1.0", first, "chars")
            return max(0, min(len(self.text_content), int(counted[0]) if counted else 0))
        except (tk.TclError, TypeError, ValueError):
            return self._visible_position()

    def _speech_play(self) -> None:
        if self._speech is not None and self._speech.running:
            if self._speech.paused:
                self._speech.resume()
            self._sync_speech_buttons()
            return
        preferred, rate = speech_settings()
        language = self.bookmark.language or ""
        voice = pick_voice(list_voices(), language, preferred)
        # A queue per run, so a stopped run's last events can't end this one.
        events: "queue.Queue[tuple]" = queue.Queue()
        self._speech_events = events
        self._speech = ReadAloud(
            self.text_content,
            start=self._speech_start_position(),
            voice_name=voice.name if voice else "",
            rate=rate,
            on_word=lambda start, end: events.put(("word", start, end)),
            on_finished=lambda reason: events.put(("finished", reason)),
        )
        self._speech.start()
        self._sync_speech_buttons()
        self.after(_SPEECH_POLL_MS, self._drain_speech_events, events)

    def _speech_pause(self) -> None:
        if self._speech is not None and self._speech.running and not self._speech.paused:
            self._speech.pause()
        self._sync_speech_buttons()

    def _speech_stop(self) -> None:
        if self._speech is not None:
            self._speech.stop()

    def _drain_speech_events(self, events: "queue.Queue[tuple]") -> None:
        """Follow the spoken word on the UI thread; the speech thread only queues."""
        finished = False
        word = None
        while True:
            try:
                event = events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "word":
                word = event[1:]
            elif event[0] == "finished":
                finished = True
        # A stopped run's queue drains out quietly once a new run has begun.
        current = events is self._speech_events
        try:
            if word is not None and current:
                start, end = f"1.0 + {word[0]} chars", f"1.0 + {word[1]} chars"
                self.text.tag_remove("reader-speaking", "1.0", tk.END)
                self.text.tag_add("reader-speaking", start, end)
                self.text.tag_configure("reader-speaking", underline=True)
                self.text.see(start)
            if finished and current:
                self.text.tag_remove("reader-speaking", "1.0", tk.END)
                self._speech = None
            self._sync_speech_buttons()
        except tk.TclError:
            return  # The window closed between polls.
        if not finished:
            self.after(_SPEECH_POLL_MS, self._drain_speech_events, events)

    def _build_notice(self) -> None:
        """Build the strip that says why a page may not be readable, and what to try."""
        theme = get_theme()
        self.notice = tk.Frame(self, bg=theme.bg_card, padx=14, pady=10)
        self.notice_title = wrap_to_width(tk.Label(
            self.notice, bg=theme.bg_card, fg=theme.text_primary,
            font=FONTS.body(bold=True),
        ))
        self.notice_title.pack(fill=tk.X)
        self.notice_detail = wrap_to_width(tk.Label(
            self.notice, bg=theme.bg_card, fg=theme.text_secondary,
            font=FONTS.small(),
        ))
        self.notice_detail.pack(fill=tk.X, pady=(2, 8))
        actions = tk.Frame(self.notice, bg=theme.bg_card)
        actions.pack(fill=tk.X)
        self.extract_button = ModernButton(
            actions, text=_("Extract text"), command=self._extract_text,
            tooltip=_("Load the page again and read its text, using any repair rule saved for the site"),
        )
        self.extract_button.pack(side=tk.LEFT, padx=(0, 8))
        self.open_original_button = ModernButton(
            actions, text=_("Open original page"), command=self._open_original,
        )
        self.open_original_button.pack(side=tk.LEFT, padx=(0, 8))
        self.open_snapshot_button = ModernButton(
            actions, text=_("Open offline copy"), command=self._open_snapshot,
        )
        self.open_snapshot_button.pack(side=tk.LEFT)

    def _show_notice(self) -> None:
        notice = reader_notice(self.suitability)
        if notice is None:
            self.notice.pack_forget()
            return
        self.notice_title.configure(text=notice[0])
        self.notice_detail.configure(text=notice[1])
        has_snapshot = bool(str(self.bookmark.snapshot_path or "").strip())
        self.open_snapshot_button.set_state("normal" if has_snapshot else "disabled")
        self.notice.pack(fill=tk.X, padx=12, pady=(6, 0), before=self.reader_body)

    def _open_original(self) -> None:
        if not open_external_url(self.bookmark.url):
            self.status.configure(text=_("The original page could not be opened."))

    def _open_snapshot(self) -> None:
        opened, detail = open_snapshot_file(self.bookmark)
        self.status.configure(text=_("Opened the offline copy.") if opened else detail)

    def _extract_text(self) -> None:
        """Extract again off the UI thread, then show whatever that produced."""
        if self._extracting:
            return
        self._extracting = True
        self.extract_button.set_state("disabled")
        self.status.configure(text=_("Extracting text…"))
        # The result is saved even if this window closes first, so it's delivered
        # through the window that opened the reader.
        host = self.master

        def worker() -> None:
            result = None
            error = ""
            try:
                result = self._ingest(self.bookmark)
            except Exception as exc:  # last-resort GUI boundary
                log.warning(f"Reader View extraction failed: {exc}")
                error = str(exc) or type(exc).__name__

            def deliver() -> None:
                problem = error or self._save_extraction(result)
                try:
                    if self.winfo_exists():
                        self._finish_extraction(result, problem)
                except tk.TclError:
                    return

            try:
                host.after(0, deliver)
            except (RuntimeError, tk.TclError):
                return

        threading.Thread(target=worker, name="reader-extraction", daemon=True).start()

    def _save_extraction(self, result: IngestResult) -> str:
        """Store the result on the current library record. Returns an error, if any."""
        if self.library is None:
            result.apply_to(self.bookmark)
            return ""
        # The record may have been edited since this window opened.
        current = self.library.get_bookmark(self.bookmark.id)
        if current is None:
            return _("This bookmark is no longer available")
        try:
            if result.apply_to(current):
                self.library.update_bookmark(current)
        except (OSError, ValueError) as exc:
            log.warning(f"Could not save extracted text details: {exc}")
            return str(exc)
        self.bookmark = self.library.get_bookmark(self.bookmark.id) or current
        return ""

    def _finish_extraction(self, result: IngestResult | None, error: str) -> None:
        self._extracting = False
        self.extract_button.set_state("normal")
        self._show_text(read_extracted_text(self.bookmark))
        if error:
            message = format_message("Extraction failed: {error}", error=error)
        elif result.suitability is None or result.suitability.state == SUITABLE:
            message = _("Text extracted.")
        else:
            message = suitability_message(result.suitability)
            if self.text_content and not result.text:
                message += " " + _("The text saved earlier is still here.")
        self.status.configure(text=message)
        if self.on_progress_changed:
            self.on_progress_changed(self.bookmark)

    def _show_text(self, text: str) -> None:
        """Swap in newly extracted text, keeping highlights and reading position."""
        self.suitability = bookmark_suitability(self.bookmark, text)
        self.subtitle_label.configure(text=reader_subtitle(self.bookmark))
        self._show_notice()
        if text == self.text_content:
            return
        # The spoken word's offsets belong to the old text.
        self._speech_stop()
        if self._progress_after is not None:
            self.after_cancel(self._progress_after)
            self._progress_after = None
        self.text_content = text
        self._restoring_progress = True
        try:
            self.text.configure(state=tk.NORMAL)
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", text or reader_empty_message(self.bookmark))
            self.text.configure(state=tk.DISABLED)
        finally:
            self._restoring_progress = False
        self._progress = self.progress_store.restore(int(self.bookmark.id), text) or self._progress
        self.progress_store.apply_to_bookmark(self.bookmark, self._progress)
        self._load_highlights()
        self._update_progress_display()
        self.after_idle(self._restore_reader_position)

    def _on_text_scroll(self, first: str, last: str) -> None:
        self.reader_scrollbar.set(first, last)
        self._schedule_progress_save()

    def _on_progress_combo(self, _event=None) -> None:
        selected = self.progress_state_var.get()
        state = {
            _("Unread"): "unread",
            _("In progress"): "in_progress",
            _("Finished"): "finished",
        }.get(selected)
        if state:
            self._set_progress_state(state)

    def _schedule_progress_save(self) -> None:
        if not self.text_content or self._restoring_progress:
            return
        if self._progress_after is not None:
            try:
                self.after_cancel(self._progress_after)
            except tk.TclError:
                pass
        self._progress_after = self.after(500, self._save_progress_position)

    def _visible_position(self) -> int:
        try:
            first, _last = self.text.yview()
            return max(0, min(len(self.text_content), round(float(first) * len(self.text_content))))
        except (tk.TclError, TypeError, ValueError):
            return 0

    def _save_progress_position(self) -> None:
        self._progress_after = None
        if not self.text_content or self._restoring_progress:
            return
        position = self._visible_position()
        state = self._progress.state if self._progress else getattr(
            self.bookmark, "reader_progress_state", DEFAULT_PROGRESS_STATE,
        )
        if state == "unread" and position > 0:
            state = "in_progress"
        expected = self._progress.updated_at if self._progress else ""
        write = self.progress_store.save(
            int(self.bookmark.id),
            self.text_content,
            position,
            state=state,
            expected_updated_at=expected,
        )
        if write.progress is not None:
            self._progress = write.progress
            self.progress_store.apply_to_bookmark(self.bookmark, write.progress)
            self._update_progress_display()
            if write.applied and self.on_progress_changed:
                self.on_progress_changed(self.bookmark)
        if write.conflict:
            self.status.configure(text=_("Reader progress changed elsewhere; kept the newer position."))

    def _set_progress_state(self, state: str) -> None:
        if state not in {"unread", "in_progress", "finished"}:
            return
        self._save_progress_position()
        position = self._visible_position() if self.text_content else 0
        expected = self._progress.updated_at if self._progress else ""
        write = self.progress_store.save(
            int(self.bookmark.id),
            self.text_content,
            position,
            state=state,
            expected_updated_at=expected,
        )
        if write.progress is not None:
            self._progress = write.progress
            self.progress_store.apply_to_bookmark(self.bookmark, write.progress)
            self._update_progress_display()
            if write.applied and self.on_progress_changed:
                self.on_progress_changed(self.bookmark)
        self.status.configure(
            text=_("Reader state set to {state}.").format(
                state={
                    "unread": _("unread"),
                    "in_progress": _("in progress"),
                    "finished": _("finished"),
                }[state],
            )
        )

    def _reset_progress(self) -> None:
        expected = self._progress.updated_at if self._progress else None
        if self.progress_store.reset(int(self.bookmark.id), expected_updated_at=expected):
            self._progress = None
            self.progress_store.apply_to_bookmark(self.bookmark, None)
            self._restoring_progress = True
            try:
                self.text.yview_moveto(0)
            finally:
                self._restoring_progress = False
            self._update_progress_display()
            if self.on_progress_changed:
                self.on_progress_changed(self.bookmark)
            self.status.configure(text=_("Reader progress reset."))
        else:
            self.status.configure(text=_("Reader progress changed elsewhere; reset was not applied."))

    def _restore_reader_position(self) -> None:
        progress = self._progress
        if progress is None or not self.text_content:
            return
        position = max(0, min(len(self.text_content), progress.position))
        fraction = position / max(1, len(self.text_content))
        self._restoring_progress = True
        try:
            self.text.yview_moveto(fraction)
        finally:
            self._restoring_progress = False
        self._update_progress_display()

    def _update_progress_display(self) -> None:
        state = self._progress.state if self._progress else getattr(
            self.bookmark, "reader_progress_state", DEFAULT_PROGRESS_STATE,
        )
        state_label = {
            "unread": _("Unread"),
            "in_progress": _("In progress"),
            "finished": _("Finished"),
        }.get(state, _("Unread"))
        self.progress_state_var.set(state_label)
        position = self._progress.position if self._progress else getattr(
            self.bookmark, "reader_progress_position", 0,
        )
        percent = round(100 * position / max(1, len(self.text_content)))
        self.progress_label.configure(
            text=_("{state} · {percent}% read").format(
                state=state_label,
                percent=max(0, min(100, percent)),
            )
        )

    def _close(self):
        self._speech_stop()
        if self._progress_after is not None:
            try:
                self.after_cancel(self._progress_after)
            except tk.TclError:
                pass
            self._progress_after = None
        self._save_progress_position()
        self.destroy()

    def _load_highlights(self, select_id: str | None = None) -> None:
        self._clear_highlight_tags()
        self.highlight_list.delete(0, tk.END)
        self.highlight_ids = []
        highlights = self.store.reconcile_for_bookmark(
            int(self.bookmark.id),
            self.text_content,
        )
        orphan_count = 0
        for highlight in highlights:
            if highlight.anchor_status == "orphaned":
                orphan_count += 1
            else:
                self._apply_text_tag(highlight)
            preview = " ".join(highlight.text.split())[:64]
            state = (
                _("ORPHAN")
                if highlight.anchor_status == "orphaned"
                else highlight.color
            )
            self.highlight_list.insert(
                tk.END,
                f"{state} {highlight.char_start}-{highlight.char_end}: {preview}",
            )
            self.highlight_ids.append(highlight.id)
        if self.highlight_ids:
            if orphan_count:
                self.status.configure(
                    text=_(
                        "{count} saved · {orphans} orphaned; select one to relink or delete"
                    ).format(
                        count=len(self.highlight_ids),
                        orphans=orphan_count,
                    )
                )
            else:
                self.status.configure(
                    text=format_plural(
                        "{count} highlight saved locally",
                        "{count} highlights saved locally",
                        len(self.highlight_ids),
                        count=len(self.highlight_ids),
                    )
                )
        else:
            self.status.configure(text=_("No highlights yet. Select a passage to create the first one."))
        self.export_button.set_state("normal" if self.highlight_ids else "disabled")
        if select_id in self.highlight_ids:
            index = self.highlight_ids.index(select_id)
            self.highlight_list.selection_set(index)
            self.highlight_list.activate(index)
            self.highlight_list.see(index)
        self._sync_selection_actions()

    def _sync_selection_actions(self) -> None:
        highlight_id = self._selected_highlight_id()
        selected = bool(highlight_id)
        highlight = self.store.get(highlight_id) if highlight_id else None
        self.save_note_button.set_state("normal" if selected else "disabled")
        self.delete_button.set_state("normal" if selected else "disabled")
        can_relink = bool(
            highlight
            and highlight.anchor_status == "orphaned"
            and self.text_content
        )
        self.relink_button.set_state("normal" if can_relink else "disabled")

    def _clear_highlight_tags(self) -> None:
        self.text.configure(state=tk.NORMAL)
        for tag in self.text.tag_names():
            if tag.startswith("reader-highlight-"):
                self.text.tag_delete(tag)
        self.text.configure(state=tk.DISABLED)

    def _apply_text_tag(self, highlight: ReaderHighlight) -> None:
        if highlight.anchor_status == "orphaned" or not self.text_content:
            return
        theme = get_theme()
        tag = f"reader-highlight-{highlight.id}"
        start = f"1.0 + {highlight.char_start} chars"
        end = f"1.0 + {highlight.char_end} chars"
        bg = HIGHLIGHT_COLORS.get(highlight.color, HIGHLIGHT_COLORS["yellow"])
        self.text.configure(state=tk.NORMAL)
        self.text.tag_add(tag, start, end)
        self.text.tag_configure(
            tag,
            background=bg,
            foreground=readable_text_on(bg),
            selectbackground=theme.selection,
        )
        self.text.configure(state=tk.DISABLED)

    def _selected_highlight_id(self) -> str | None:
        selection = self.highlight_list.curselection()
        if not selection:
            return None
        index = int(selection[0])
        return self.highlight_ids[index] if index < len(self.highlight_ids) else None

    def _on_highlight_selected(self, _event=None) -> None:
        highlight_id = self._selected_highlight_id()
        if not highlight_id:
            self._sync_selection_actions()
            return
        highlight = self.store.get(highlight_id)
        if not highlight:
            return
        self.note_text.delete("1.0", tk.END)
        self.note_text.insert("1.0", highlight.note)
        if highlight.anchor_status == "orphaned":
            self.status.configure(
                text=_("Orphaned highlight: {reason}").format(
                    reason=highlight.orphan_reason or _("source passage changed")
                )
            )
        else:
            self.text.see(f"1.0 + {highlight.char_start} chars")
        self._sync_selection_actions()

    def _add_highlight_from_selection(self) -> None:
        try:
            start_index, end_index = self.text.tag_ranges(tk.SEL)
        except ValueError:
            self.status.configure(text=_("Select a passage in the reader before adding a highlight."))
            return
        if not start_index or not end_index:
            self.status.configure(text=_("Select a passage in the reader before adding a highlight."))
            return
        start = text_index_offset(self.text, str(start_index))
        end = text_index_offset(self.text, str(end_index))
        note = self.note_text.get("1.0", tk.END).strip()
        try:
            self.store.add_from_text(
                int(self.bookmark.id),
                self.text_content,
                start,
                end,
                color=self.color_var.get(),
                note=note,
            )
        except ValueError as exc:
            self.status.configure(text=_("Could not save this highlight: {error}").format(error=str(exc)))
            return
        self.note_text.delete("1.0", tk.END)
        self._load_highlights()

    def _save_selected_note(self) -> None:
        highlight_id = self._selected_highlight_id()
        if not highlight_id:
            self.status.configure(text=_("Choose a saved highlight before editing its note."))
            return
        self.store.set_note(highlight_id, self.note_text.get("1.0", tk.END).strip())
        self._load_highlights()

    def _relink_selected_highlight(self) -> None:
        highlight_id = self._selected_highlight_id()
        highlight = self.store.get(highlight_id) if highlight_id else None
        if not highlight or highlight.anchor_status != "orphaned":
            self.status.configure(
                text=_("Choose an orphaned highlight before relinking it.")
            )
            return
        ranges = self.text.tag_ranges(tk.SEL)
        if len(ranges) != 2:
            self.status.configure(
                text=_("Select the replacement passage in the reader first.")
            )
            return
        start = text_index_offset(self.text, str(ranges[0]))
        end = text_index_offset(self.text, str(ranges[1]))
        try:
            repaired = self.store.relink(
                highlight_id,
                self.text_content,
                start,
                end,
            )
        except ValueError as exc:
            self.status.configure(
                text=_("Could not relink this highlight: {error}").format(
                    error=str(exc)
                )
            )
            return
        if repaired is None:
            self._load_highlights()
            self.status.configure(text=_("That highlight no longer exists."))
            return
        self._load_highlights(select_id=repaired.id)
        self._on_highlight_selected()
        self.status.configure(
            text=_("Highlight relinked; its note, tags, and review history were preserved.")
        )

    def _delete_selected_highlight(self) -> None:
        highlight_id = self._selected_highlight_id()
        if not highlight_id:
            self.status.configure(text=_("Choose a saved highlight before deleting it."))
            return
        deleted = self.store.delete_and_return(highlight_id)
        if deleted is None:
            self._load_highlights()
            self.status.configure(text=_("That highlight no longer exists."))
            return
        self._deleted_highlight = deleted
        self.note_text.delete("1.0", tk.END)
        self._load_highlights()
        self.undo_delete_button.set_state("normal")
        self.undo_delete_button.focus_set()
        self.status.configure(text=_("Highlight deleted. Press Undo to restore it."))

    def _undo_deleted_highlight(self, _event=None):
        deleted = self._deleted_highlight
        if deleted is None:
            self.status.configure(text=_("No deleted highlight is available to restore."))
            return "break"
        if not self.store.restore(deleted):
            self._deleted_highlight = None
            self.undo_delete_button.set_state("disabled")
            self.highlight_list.focus_set()
            self.status.configure(text=_("The highlight already exists and was not replaced."))
            return "break"

        self._deleted_highlight = None
        self.undo_delete_button.set_state("disabled")
        self._load_highlights()
        if deleted.id in self.highlight_ids:
            index = self.highlight_ids.index(deleted.id)
            self.highlight_list.selection_clear(0, tk.END)
            self.highlight_list.selection_set(index)
            self.highlight_list.activate(index)
            self.highlight_list.see(index)
            self.highlight_list.focus_set()
            self._on_highlight_selected()
        self.status.configure(text=_("Highlight restored."))
        return "break"

    def _export_highlights(self) -> None:
        stem = f"{self.bookmark.id}-reader-highlights"
        output_path = filedialog.asksaveasfilename(
            parent=self,
            title=_("Export Reader Highlights"),
            initialfile=f"{stem}.md",
            defaultextension=".md",
            filetypes=[
                (_("Markdown"), "*.md"),
                (_("CSV"), "*.csv"),
                (_("JSON"), "*.json"),
                (_("W3C Web Annotation (JSON-LD)"), "*.jsonld"),
            ],
        )
        if not output_path:
            return
        try:
            path = export_annotations(
                [self.bookmark],
                self.store.list_for_bookmark(int(self.bookmark.id)),
                output_path,
                output_format=annotation_format_for_path(output_path),
            )
        except (OSError, ValueError) as exc:
            log.warning("Reader highlight export failed", exc_info=True)
            self.status.configure(
                text=_("Could not export the highlights: {error}").format(error=str(exc))
            )
            return
        self.status.configure(text=_("Exported {name}").format(name=path.name))
