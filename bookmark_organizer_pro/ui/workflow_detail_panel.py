"""Contextual bookmark inspector for the primary library rail."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional
from urllib.parse import urlparse

from bookmark_organizer_pro.i18n import _, format_date, format_datetime, format_message
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.models.bookmark import parse_remind_on
from bookmark_organizer_pro.services.extraction_templates import (
    format_structured_value,
    structured_metadata_fields,
)
from bookmark_organizer_pro.services.processing_timeline import (
    ProcessingTimelineEvent,
    ProcessingTimelineService,
)
from bookmark_organizer_pro.services.reader_suitability import ReaderSuitability

from .drawing import circle_image, favicon_image, is_dark_surface, rounded_rect_image, tile_colors
from .foundation import FONTS, DesignTokens, display_or_fallback, format_size, scaled_px
from .icons import icon_label
from .reader_view import suitability_message
from .shell_widgets import StyledDropdownMenu
from .tk_interactions import accessible, make_keyboard_activatable, route_pointer_to_control
from .widget_controls import ModernButton, ThemedWidget
from .widget_runtime import get_theme
from .workspace_widgets import wrap_to_width


def _rail_text(label: tk.Label) -> tk.Label:
    """Wrap a label to the rail's width without ever asking for more. The rail
    is packed away at laptop widths before its canvas is laid out."""
    return wrap_to_width(label, scrolled=True)


def _bookmark_type(url: str) -> str:
    """Return a calm human label for the inspector metadata."""
    suffix = Path(urlparse(str(url or "")).path).suffix.lower()
    if suffix == ".pdf":
        return _("PDF")
    if suffix in {".epub", ".mobi"}:
        return _("E-book")
    if suffix in {".mp3", ".m4a", ".wav", ".ogg"}:
        return _("Audio")
    if suffix in {".mp4", ".webm", ".mov"}:
        return _("Video")
    return _("Website")


def _format_date(value: str) -> str:
    """Format persisted ISO timestamps without raising on legacy values."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return display_or_fallback(value)
    return format_datetime(parsed, separator=" · ")


def _format_day(value: str) -> str:
    """The saved day alone; the time only adds noise in a property row."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return display_or_fallback(value)
    return format_date(parsed.date())


def _reminder_text(bookmark: Bookmark) -> str:
    """Say when the reminder falls, and whether it's due."""
    if not bookmark.remind_on:
        return _("No reminder set.")
    when = format_date(date.fromisoformat(bookmark.remind_on))
    if bookmark.reminder_due():
        return format_message("Due since {date}.", date=when)
    return format_message("Reminds you on {date}.", date=when)


def _similar_status_text(report: dict) -> str:
    """What to do when there's no similar list, in the reader's language."""
    status = str(report.get("status") or "")
    if status == "missing":
        return _(
            "There's no search index on this PC yet. Run bop embed to build it, "
            "then pick this bookmark again."
        )
    if status == "stale":
        return _("The search index is from an older version. Run bop embed to rebuild it.")
    if status == "not_indexed":
        return format_message(
            "This bookmark isn't in the search index, or it changed since. "
            "Run bop embed {bookmark_id} to add it.",
            bookmark_id=report.get("bookmark_id", ""),
        )
    if status == "empty":
        return _("Nothing else in the search index is close to this bookmark yet.")
    return _("Similar bookmarks couldn't be loaded. The log has the details.")


_TIMELINE_OPERATION_LABELS = {
    "capture": _("Bookmark saved"),
    "metadata": _("Metadata"),
    "link_check": _("Link check"),
    "ingest": _("Content extraction"),
    "extraction": _("Extracted text"),
    "snapshot": _("Offline snapshot"),
    "youtube_transcript": _("YouTube transcript"),
    "youtube_transcript_remove": _("Transcript removal"),
    "embedding": _("Search index"),
}
_TIMELINE_STATE_LABELS = {
    "running": _("Running"),
    "success": _("Complete"),
    "failure": _("Failed"),
    "cancelled": _("Cancelled"),
    "missing": _("Missing artifact"),
    "marginal": _("May not read well"),
    "unsuitable": _("Not an article"),
}


def _timeline_operation_label(operation: str) -> str:
    return _TIMELINE_OPERATION_LABELS.get(str(operation or ""), _("Local processing"))


def _timeline_state_label(state: str) -> str:
    return _TIMELINE_STATE_LABELS.get(str(state or ""), _("Unknown state"))


def _timeline_time_label(timestamp: str) -> str:
    return _format_date(timestamp) if str(timestamp or "").strip() else _("Time unavailable")


def _timeline_artifact_label(event: ProcessingTimelineEvent) -> str:
    details = []
    if event.artifact_size:
        details.append(format_message("{size} bytes", size=f"{event.artifact_size:,}"))
    if event.artifact_digest:
        details.append(format_message("SHA-256 {digest}", digest=event.artifact_digest[:12]))
    return " · ".join(details) or _("No artifact details")


class BookmarkDetailPanel(tk.Frame, ThemedWidget):
    """Selected-bookmark inspector: identity, actions, properties, notes, related."""

    def __init__(
        self,
        parent,
        on_edit: Callable[[Bookmark], None] | None = None,
        on_open: Callable[[Bookmark], None] | None = None,
        on_open_offline: Callable[[Bookmark], None] | None = None,
        on_delete: Callable[[Bookmark], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_retry_processing: Callable[[Bookmark, ProcessingTimelineEvent], None] | None = None,
        on_remove_processing: Callable[[Bookmark, ProcessingTimelineEvent], None] | None = None,
        timeline_service: ProcessingTimelineService | None = None,
        on_set_reminder: Callable[[Bookmark, str], None] | None = None,
        request_similar: Callable[[Bookmark, Callable[[dict], None]], None] | None = None,
        on_select_similar: Callable[[int], None] | None = None,
        on_file_into: Callable[[Bookmark, str], None] | None = None,
        favicon_for: Callable[[Bookmark], str] | None = None,
        collection_color: Callable[[str], str] | None = None,
    ):
        theme = get_theme()
        self._bg = theme.bg_primary
        super().__init__(parent, bg=self._bg, width=DesignTokens.RIGHT_SIDEBAR_WIDTH)
        self.on_edit = on_edit
        self.on_open = on_open
        self.on_open_offline = on_open_offline
        self.on_delete = on_delete
        self.on_close = on_close
        self.on_retry_processing = on_retry_processing
        self.on_remove_processing = on_remove_processing
        self.on_set_reminder = on_set_reminder
        self.request_similar = request_similar
        self.on_select_similar = on_select_similar
        self.on_file_into = on_file_into
        self.favicon_for = favicon_for
        self.collection_color = collection_color
        self._similar_generation = 0
        self.similar_frame: tk.Frame | None = None
        self.timeline_service = timeline_service or ProcessingTimelineService()
        self.current_bookmark: Optional[Bookmark] = None
        self.content = tk.Frame(self, bg=self._bg)
        self.content.pack(fill=tk.BOTH, expand=True, padx=DesignTokens.PANEL_PAD)
        self.clear()

    def _px(self, value: float) -> int:
        return scaled_px(self, value)

    def clear(self, message: str | None = None):
        """Reset the rail to a quiet selection prompt."""
        self.current_bookmark = None
        self._similar_generation += 1
        self.similar_frame = None
        for widget in self.content.winfo_children():
            widget.destroy()
        theme = get_theme()
        empty = tk.Frame(self.content, bg=self._bg)
        empty.pack(fill=tk.X, pady=(self._px(28), 0))
        icon_label(
            empty, "library", size=FONTS.size_title + 4, fg=theme.text_muted, bg=self._bg,
        ).pack(anchor="w", pady=(0, self._px(10)))
        tk.Label(
            empty, text=_("Select a bookmark"), bg=self._bg,
            fg=theme.text_primary, font=FONTS.body(bold=True), anchor="w",
        ).pack(fill=tk.X, pady=(0, self._px(4)))
        _rail_text(tk.Label(
            empty,
            text=message or _("Choose one row to see notes, saved state, and quick actions."),
            bg=self._bg, fg=theme.text_secondary, font=FONTS.small(),
        )).pack(fill=tk.X)

    def show_bookmark(self, bookmark: Bookmark, **_context):
        """Render a selected bookmark without opening another window."""
        theme = get_theme()
        bg = self._bg
        self.current_bookmark = bookmark
        for widget in self.content.winfo_children():
            widget.destroy()

        hero = tk.Frame(self.content, bg=bg)
        hero.pack(fill=tk.X, pady=(self._px(4), self._px(14)))
        self._tile(hero, bookmark, self._px(44)).pack(side=tk.LEFT, anchor="n", padx=(0, self._px(12)))
        identity = tk.Frame(hero, bg=bg)
        identity.pack(side=tk.LEFT, fill=tk.X, expand=True)
        _rail_text(tk.Label(
            identity, text=display_or_fallback(bookmark.title, _("Untitled bookmark")),
            bg=bg, fg=theme.text_primary, font=FONTS.title(bold=True),
        )).pack(fill=tk.X)
        domain = display_or_fallback(bookmark.domain, "")
        if domain:
            link = tk.Frame(identity, bg=bg, cursor="hand2")
            link.pack(anchor="w", pady=(self._px(3), 0))
            link_text = tk.Label(
                link, text=domain, bg=bg, fg=theme.text_link, font=FONTS.small(), cursor="hand2",
            )
            link_text.pack(side=tk.LEFT)
            link_icon = icon_label(
                link, "open", size=FONTS.size_small, fg=theme.text_link, bg=bg, cursor="hand2",
            )
            link_icon.pack(side=tk.LEFT, padx=(self._px(5), 0))
            make_keyboard_activatable(
                link, self._open_bookmark,
                accessible_name=format_message("Open {domain}", domain=domain),
            )
            route_pointer_to_control(link, link_text, link_icon)

        actions = tk.Frame(self.content, bg=bg)
        actions.pack(fill=tk.X, pady=(0, self._px(16)))
        ModernButton(
            actions, text=_("Open"), style="primary", command=self._open_bookmark,
            tooltip=_("Open this bookmark"), padx=20, pady=6, font=FONTS.small(bold=True),
        ).pack(side=tk.LEFT)
        ModernButton(
            actions, text=_("Edit"), command=self._edit_bookmark,
            tooltip=_("Edit title, collection, tags, notes, and URL"), padx=18, pady=6,
        ).pack(side=tk.LEFT, padx=(self._px(8), 0))
        self.more_button = ModernButton(
            actions, text="", icon="more", command=self._show_more_menu,
            tooltip=_("More bookmark actions"), accessible_name=_("More bookmark actions"),
            padx=9, pady=6,
        )
        self.more_button.pack(side=tk.LEFT, padx=(self._px(8), 0))

        description = str(bookmark.description or "").strip()
        if description:
            _rail_text(tk.Label(
                self.content, text=description, bg=bg, fg=theme.text_secondary, font=FONTS.body(),
            )).pack(fill=tk.X, pady=(0, self._px(16)))

        properties = self._property_grid()
        category = str(bookmark.category or "").strip()
        self._property(properties, _("Collection"), lambda cell: self._dot_value(
            cell, display_or_fallback(category.rsplit(" / ", 1)[-1], _("Uncategorized")),
            self.collection_color(category) if self.collection_color and category else theme.text_muted,
        ))
        tags = [*bookmark.tags, *bookmark.ai_tags]
        self._property(properties, _("Tags"), lambda cell: self._tag_chips(cell, tags))
        status_text, status_color = self._status_presentation(bookmark)
        self._property(properties, _("Status"), lambda cell: self._dot_value(cell, status_text, status_color))
        self._property(properties, _("Saved"), lambda cell: self._text_value(cell, _format_day(bookmark.created_at)))
        self._property(properties, _("Visits"), lambda cell: self._text_value(cell, str(bookmark.visit_count or 0)))
        self._property(properties, _("Offline copy"), lambda cell: self._text_value(cell, self._offline_state(bookmark)))
        kind = _bookmark_type(bookmark.url)
        if kind != _("Website"):
            self._property(properties, _("Type"), lambda cell: self._text_value(cell, kind))

        self._section_label(_("Notes"))
        notes = str(bookmark.notes or "").strip()
        note_box = tk.Frame(
            self.content, bg=bg, cursor="hand2",
            highlightbackground=theme.border, highlightthickness=1,
        )
        note_box.pack(fill=tk.X, pady=(0, self._px(18)))
        note_text = _rail_text(tk.Label(
            note_box, text=notes or _("Add a note"), bg=bg,
            fg=theme.text_secondary if notes else theme.text_muted, font=FONTS.small(),
            cursor="hand2",
        ))
        note_text.pack(fill=tk.X, padx=self._px(10), pady=(self._px(8), self._px(8 if notes else 20)))
        make_keyboard_activatable(note_box, self._edit_bookmark, accessible_name=_("Edit notes"))
        route_pointer_to_control(note_box, note_text)

        self._render_similar(bookmark)
        self._render_reminder(bookmark)

        structured_fields = structured_metadata_fields(bookmark)
        if structured_fields:
            self._section_label(_("Extracted details"))
            extracted = self._property_grid()
            for key, value in sorted(structured_fields.items())[:6]:
                label = key.replace("_", " ").title()
                self._property(extracted, label, lambda cell, v=value: self._text_value(cell, format_structured_value(v)))

        self._render_processing_timeline(bookmark)

    # ----- building blocks ----------------------------------------------------

    def _tile(self, parent, bookmark: Bookmark, size: int) -> tk.Canvas:
        """The site icon on a plate, or the first letter on a colored tile."""
        theme = get_theme()
        canvas = accessible(
            tk.Canvas(parent, width=size, height=size, bg=self._bg, highlightthickness=0, bd=0),
            format_message("Site icon for {name}", name=bookmark.domain or bookmark.title or ""),
            role="Canvas",
        )
        canvas.images = []
        path = self.favicon_for(bookmark) if self.favicon_for else ""
        radius = max(4, size // 5)
        icon = favicon_image(canvas, path, max(12, int(size * 0.55))) if path else None
        if icon is not None:
            plate = rounded_rect_image(canvas, size, size, radius, theme.bg_tertiary)
            if plate is not None:
                canvas.images.append(plate)
                canvas.create_image(0, 0, image=plate, anchor="nw")
            canvas.images.append(icon)
            canvas.create_image(size // 2, size // 2, image=icon)
            return canvas
        seed = str(bookmark.domain or bookmark.title or bookmark.id)
        tile_bg, tile_fg = tile_colors(seed, is_dark_surface(self._bg))
        plate = rounded_rect_image(canvas, size, size, radius, tile_bg)
        if plate is not None:
            canvas.images.append(plate)
            canvas.create_image(0, 0, image=plate, anchor="nw")
        else:
            canvas.create_rectangle(0, 0, size, size, fill=tile_bg, outline="")
        letter = (display_or_fallback(bookmark.domain, "") or display_or_fallback(bookmark.title, "?"))[:1].upper()
        canvas.create_text(
            size // 2, size // 2, text=letter, fill=tile_fg,
            font=(FONTS.strong_family or FONTS.family, max(8, int(FONTS.size_title * size / scaled_px(self, 44))), "normal"),
        )
        return canvas

    def _property_grid(self) -> tk.Frame:
        grid = tk.Frame(self.content, bg=self._bg)
        grid.pack(fill=tk.X, pady=(0, self._px(18)))
        grid.columnconfigure(1, weight=1)
        grid.rows = 0
        return grid

    def _property(self, grid: tk.Frame, label: str, fill_value: Callable[[tk.Frame], None]):
        """One label and value row, with a hairline under it."""
        theme = get_theme()
        row = grid.rows
        tk.Label(
            grid, text=label, bg=self._bg, fg=theme.text_muted, font=FONTS.small(), anchor="w",
        ).grid(row=row, column=0, sticky="nw", padx=(0, self._px(12)), pady=self._px(8))
        cell = tk.Frame(grid, bg=self._bg)
        cell.grid(row=row, column=1, sticky="ew", pady=self._px(6))
        fill_value(cell)
        tk.Frame(grid, bg=theme.border_muted, height=1).grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        grid.rows = row + 2

    def _text_value(self, cell: tk.Frame, text: str):
        _rail_text(tk.Label(
            cell, text=display_or_fallback(text), bg=self._bg,
            fg=get_theme().text_primary, font=FONTS.small(),
        )).pack(fill=tk.X, pady=(self._px(2), 0))

    def _dot_value(self, cell: tk.Frame, text: str, color: str):
        theme = get_theme()
        dot = tk.Label(cell, bg=self._bg)
        image = circle_image(cell, self._px(8), color)
        if image is not None:
            dot.configure(image=image)
            dot.image = image
        else:
            dot.configure(text=_("●"), fg=color, font=FONTS.tiny())
        dot.pack(side=tk.LEFT, padx=(0, self._px(8)), pady=(self._px(2), 0))
        tk.Label(
            cell, text=text, bg=self._bg, fg=theme.text_primary, font=FONTS.small(), anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, pady=(self._px(2), 0))

    def _tag_chips(self, cell: tk.Frame, tags: list[str]):
        theme = get_theme()
        if not tags:
            tk.Label(
                cell, text=_("No tags"), bg=self._bg, fg=theme.text_muted, font=FONTS.small(), anchor="w",
            ).pack(side=tk.LEFT, pady=(self._px(2), 0))
            return
        shown = tags[:4]
        for tag in shown:
            tk.Label(
                cell, text=tag, bg=theme.tag_bg, fg=theme.tag_text, font=FONTS.tiny(),
                padx=self._px(7), pady=self._px(2),
            ).pack(side=tk.LEFT, padx=(0, self._px(6)))
        if len(tags) > len(shown):
            tk.Label(
                cell, text=f"+{len(tags) - len(shown)}", bg=self._bg, fg=theme.text_muted, font=FONTS.tiny(),
            ).pack(side=tk.LEFT)

    def _section_label(self, text: str):
        theme = get_theme()
        tk.Label(
            self.content, text=text, bg=self._bg,
            fg=theme.text_primary, font=FONTS.body(bold=True), anchor="w",
        ).pack(fill=tk.X, pady=(0, self._px(8)))

    # ----- sections -----------------------------------------------------------

    def _render_processing_timeline(self, bookmark: Bookmark):
        """Show bounded local processing state without source content."""
        self._section_label(_("Processing"))
        try:
            events = self.timeline_service.list_events(bookmark)
        except Exception:
            events = []
        if not events:
            tk.Label(
                self.content,
                text=_("No local processing events yet."),
                bg=self._bg, fg=get_theme().text_muted,
                font=FONTS.small(), anchor="w", justify=tk.LEFT,
            ).pack(fill=tk.X, pady=(0, self._px(18)))
            return

        for event in events[-20:]:
            self._render_processing_event(bookmark, event)
        tk.Frame(self.content, bg=self._bg, height=self._px(12)).pack(fill=tk.X)

    def _render_processing_event(self, bookmark: Bookmark, event: ProcessingTimelineEvent):
        theme = get_theme()
        surface = theme.bg_card
        row = tk.Frame(
            self.content, bg=surface,
            highlightbackground=theme.border_muted, highlightthickness=1,
        )
        row.pack(fill=tk.X, pady=(0, self._px(6)))
        inset = self._px(10)
        heading = tk.Frame(row, bg=surface)
        heading.pack(fill=tk.X, padx=inset, pady=(self._px(8), self._px(2)))
        tk.Label(
            heading,
            text=_timeline_operation_label(event.operation),
            bg=surface, fg=theme.text_primary,
            font=FONTS.small(bold=True), anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            heading, text=_timeline_state_label(event.state),
            bg=surface, fg=theme.text_secondary,
            font=FONTS.tiny(), anchor="e",
        ).pack(side=tk.RIGHT)
        tk.Label(
            row,
            text=format_message(
                "{backend} · {time}",
                backend=event.backend or _("local"),
                time=_timeline_time_label(event.timestamp),
            ),
            bg=surface, fg=theme.text_muted,
            font=FONTS.tiny(), anchor="w",
        ).pack(fill=tk.X, padx=inset, pady=(0, self._px(2)))
        tk.Label(
            row, text=_timeline_artifact_label(event),
            bg=surface, fg=theme.text_secondary,
            font=FONTS.tiny(), anchor="w",
        ).pack(fill=tk.X, padx=inset, pady=(0, self._px(2)))
        if event.reader_reason and event.state != "success":
            _rail_text(tk.Label(
                row, text=suitability_message(ReaderSuitability(event.reader_reason)),
                bg=surface, fg=theme.text_secondary, font=FONTS.tiny(),
            )).pack(fill=tk.X, padx=inset, pady=(0, self._px(3)))
        elif event.error:
            _rail_text(tk.Label(
                row,
                text=_("Error: {error}").format(error=event.error),
                bg=surface, fg=theme.accent_warning, font=FONTS.tiny(),
            )).pack(fill=tk.X, padx=inset, pady=(0, self._px(3)))
        if event.retryable or event.removable:
            actions = tk.Frame(row, bg=surface)
            actions.pack(fill=tk.X, padx=inset, pady=(self._px(3), self._px(8)))
            if event.retryable and self.on_retry_processing:
                ModernButton(
                    actions, text=_("Retry"), icon="sync",
                    command=lambda bm=bookmark, item=event: self.on_retry_processing(bm, item),
                    tooltip=_("Retry this local processing step"),
                    padx=8, pady=4,
                ).pack(side=tk.LEFT, padx=(0, self._px(6)))
            if event.removable and event.state in {"success", "missing", "marginal", "unsuitable"} and self.on_remove_processing:
                ModernButton(
                    actions, text=_("Remove"), icon="delete",
                    command=lambda bm=bookmark, item=event: self.on_remove_processing(bm, item),
                    tooltip=_("Remove this derived artifact"),
                    padx=8, pady=4,
                ).pack(side=tk.LEFT)

    def _render_reminder(self, bookmark: Bookmark):
        """A remind-on date, set with one click or typed, cleared the same way."""
        theme = get_theme()
        bg = self._bg
        self._section_label(_("Remind me"))
        self.reminder_label = _rail_text(tk.Label(
            self.content, text=_reminder_text(bookmark), bg=bg,
            fg=theme.accent_warning if bookmark.reminder_due() else theme.text_secondary,
            font=FONTS.small(),
        ))
        self.reminder_label.pack(fill=tk.X, pady=(0, self._px(8)))
        quick = tk.Frame(self.content, bg=bg)
        quick.pack(fill=tk.X, pady=(0, self._px(6)))
        for text, days in ((_("Tomorrow"), 1), (_("In a week"), 7), (_("In a month"), 30)):
            ModernButton(
                quick, text=text, padx=8, pady=3, font=FONTS.tiny(),
                command=lambda value=f"+{days}": self._set_reminder(value),
            ).pack(side=tk.LEFT, padx=(0, self._px(6)))
        if bookmark.remind_on:
            ModernButton(
                quick, text=_("Clear"), style="ghost", padx=8, pady=3, font=FONTS.tiny(),
                command=lambda: self._set_reminder(""),
            ).pack(side=tk.LEFT)
        exact = tk.Frame(self.content, bg=bg)
        exact.pack(fill=tk.X, pady=(0, self._px(18)))
        self.reminder_var = tk.StringVar(self, value=bookmark.remind_on)
        self.reminder_entry = accessible(tk.Entry(
            exact, textvariable=self.reminder_var, width=14, font=FONTS.small(),
            bg=theme.bg_secondary, fg=theme.text_primary, insertbackground=theme.text_primary,
            relief=tk.FLAT, bd=0, highlightthickness=1,
            highlightbackground=theme.border, highlightcolor=theme.border_active,
        ), _("Remind on date"))
        self.reminder_entry.bind("<Return>", lambda _event: self._set_reminder(self.reminder_var.get()))
        ModernButton(
            exact, text=_("Set date"), padx=10, pady=3, font=FONTS.tiny(),
            command=lambda: self._set_reminder(self.reminder_var.get()),
            tooltip=_("Type a date like 2027-01-15, or +7 for a week from today"),
        ).pack(side=tk.RIGHT, padx=(self._px(6), 0))
        self.reminder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=self._px(4))

    def _set_reminder(self, value: str) -> None:
        if not self.current_bookmark or not self.on_set_reminder:
            return
        try:
            remind_on = parse_remind_on(value)
        except ValueError:
            self.reminder_label.configure(
                text=_("That isn't a date. Type one like 2027-01-15, or +7 for a week from today."),
                fg=get_theme().accent_warning,
            )
            return
        self.on_set_reminder(self.current_bookmark, remind_on)

    def _render_similar(self, bookmark: Bookmark):
        """Ask for the nearest saved bookmarks; the answer arrives in _show_similar."""
        self._similar_generation += 1
        self.similar_frame = None
        if not self.request_similar:
            return
        theme = get_theme()
        self._section_label(_("Related"))
        self.similar_frame = tk.Frame(self.content, bg=self._bg)
        self.similar_frame.pack(fill=tk.X, pady=(0, self._px(18)))
        _rail_text(tk.Label(
            self.similar_frame, text=_("Comparing with the search index on this PC…"),
            bg=self._bg, fg=theme.text_muted, font=FONTS.small(),
        )).pack(fill=tk.X)
        generation = self._similar_generation
        self.request_similar(bookmark, lambda report: self._show_similar(generation, report))

    def _show_similar(self, generation: int, report: dict) -> None:
        """Fill the section, unless another bookmark was picked meanwhile."""
        frame = self.similar_frame
        if generation != self._similar_generation or frame is None or self.current_bookmark is None:
            return
        try:
            if not frame.winfo_exists():
                return
        except tk.TclError:
            return
        for widget in list(frame.children.values()):
            widget.destroy()
        theme = get_theme()
        bg = self._bg
        if report.get("status") != "ready":
            _rail_text(tk.Label(
                frame, text=_similar_status_text(report), bg=bg,
                fg=theme.text_secondary, font=FONTS.small(),
            )).pack(fill=tk.X)
            return
        for item in report.get("similar") or []:
            row = tk.Frame(frame, bg=bg)
            row.pack(fill=tk.X, pady=(0, self._px(2)))
            url = str(item.get("url") or "")
            neighbor = SimpleNamespace(
                id=item.get("bookmark_id"), title=str(item.get("title") or ""),
                domain=urlparse(url).netloc.removeprefix("www."),
            )
            self._tile(row, neighbor, self._px(28)).pack(side=tk.LEFT, padx=(0, self._px(4)))
            tk.Label(
                row, text=f"{float(item.get('score') or 0):.2f}", bg=bg,
                fg=theme.text_muted, font=FONTS.tiny(), anchor="e",
            ).pack(side=tk.RIGHT, padx=(self._px(6), 0))
            title = display_or_fallback(item.get("title"), _("Untitled bookmark"))
            if len(title) > 90:
                title = title[:89] + "…"
            button = ModernButton(
                row, text=title, style="ghost", fg=theme.text_primary,
                padx=6, pady=4, font=FONTS.small(bold=True),
                command=lambda bookmark_id=int(item["bookmark_id"]): self._select_similar(bookmark_id),
                tooltip=format_message(
                    "{category} · {url}", category=item.get("category") or "", url=url,
                ),
            )
            # The title wraps inside the button. Centered on one line, a narrow
            # rail cut off both its ends.
            button.align_left()
            _rail_text(button.label)
            button.pack(side=tk.LEFT, fill=tk.X, expand=True)
        categories = report.get("categories") or []
        if not categories:
            return
        tk.Label(
            frame, text=_("Where to file it"), bg=bg,
            fg=theme.text_muted, font=FONTS.small(), anchor="w",
        ).pack(fill=tk.X, pady=(self._px(10), self._px(4)))
        for item in categories:
            row = tk.Frame(frame, bg=bg)
            row.pack(fill=tk.X, pady=(0, self._px(3)))
            tk.Label(
                row, text=f"{float(item.get('score') or 0):.0%}", bg=bg,
                fg=theme.text_muted, font=FONTS.tiny(), width=5, anchor="e",
            ).pack(side=tk.RIGHT)
            if item.get("current"):
                tk.Label(
                    row, text=_("Current"), bg=bg,
                    fg=theme.text_muted, font=FONTS.tiny(),
                ).pack(side=tk.RIGHT, padx=(0, self._px(6)))
            elif self.on_file_into:
                ModernButton(
                    row, text=_("File here"), padx=8, pady=2, font=FONTS.tiny(),
                    command=lambda category=str(item["category"]): self._file_into(category),
                    tooltip=format_message("Move this bookmark to {category}", category=item["category"]),
                ).pack(side=tk.RIGHT, padx=(0, self._px(6)))
            _rail_text(tk.Label(
                row, text=display_or_fallback(item.get("category"), _("Uncategorized")),
                bg=bg, fg=theme.text_primary, font=FONTS.small(),
            )).pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _select_similar(self, bookmark_id: int) -> None:
        if self.on_select_similar:
            self.on_select_similar(bookmark_id)

    def _file_into(self, category: str) -> None:
        if self.current_bookmark is not None and self.on_file_into:
            self.on_file_into(self.current_bookmark, category)

    def _status_presentation(self, bookmark: Bookmark) -> tuple[str, str]:
        theme = get_theme()
        if not bookmark.is_valid:
            return _("Needs review"), theme.accent_error
        if bookmark.read_later:
            return _("Read later"), theme.accent_warning
        reader_state = getattr(bookmark, "reader_progress_state", "unread")
        if reader_state == "finished":
            return _("Finished"), theme.accent_success
        if reader_state == "in_progress":
            return _("In progress"), theme.accent_primary
        if bookmark.visit_count:
            return _("Read"), theme.accent_success
        return _("Unread"), theme.accent_primary

    @staticmethod
    def _offline_state(bookmark: Bookmark) -> str:
        path = str(bookmark.snapshot_path or "").strip()
        if not path:
            return _("Not captured")
        try:
            size = Path(path).stat().st_size
        except OSError:
            return _("Capture unavailable")
        rendered = format_size(size)
        mime_label = {
            "application/pdf": _("PDF"),
            "image/png": _("PNG image"),
            "image/jpeg": _("JPEG image"),
            "image/gif": _("GIF image"),
            "image/webp": _("WebP image"),
            "text/html": _("HTML"),
        }.get(str(bookmark.snapshot_mime_type or "").lower())
        if mime_label:
            return _("Available ({kind}, {size})").format(
                kind=mime_label,
                size=rendered,
            )
        return _("Available ({size})").format(size=rendered)

    def _show_more_menu(self):
        items = []
        if (
            self.current_bookmark
            and self.current_bookmark.snapshot_path
            and self.on_open_offline
        ):
            items.append((_("Open offline copy"), self._open_offline_copy))
        items.append((_("Edit bookmark"), self._edit_bookmark))
        items.append((None, None))
        items.append((_("Move bookmark to Trash"), self._delete_bookmark))
        button = self.more_button
        button.update_idletasks()
        StyledDropdownMenu(
            self.winfo_toplevel(), items,
            button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + scaled_px(button, 4),
        )

    def _open_bookmark(self):
        if self.current_bookmark and self.on_open:
            self.on_open(self.current_bookmark)

    def _open_offline_copy(self):
        if self.current_bookmark and self.on_open_offline:
            self.on_open_offline(self.current_bookmark)

    def _edit_bookmark(self):
        if self.current_bookmark and self.on_edit:
            self.on_edit(self.current_bookmark)

    def _delete_bookmark(self):
        if self.current_bookmark and self.on_delete:
            self.on_delete(self.current_bookmark)
