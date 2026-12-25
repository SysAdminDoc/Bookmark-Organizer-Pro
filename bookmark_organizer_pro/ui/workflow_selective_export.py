"""Selective bookmark export dialog."""

from __future__ import annotations

import csv
import json
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from bookmark_organizer_pro.constants import APP_VERSION
from bookmark_organizer_pro.i18n import N_, _, collation_key, format_message, format_plural
from bookmark_organizer_pro.importers import OPMLExporter
from bookmark_organizer_pro.io_formats import XBELHandler
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.managers import BookmarkManager
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.utils.runtime import atomic_json_write, csv_safe_cell

from .feedback import ToastNotification
from .foundation import FONTS, format_compact_count, scaled_px
from .quick_add import DEFAULT_CATEGORY
from .tk_interactions import accessible, bind_scoped_mousewheel, make_keyboard_activatable
from .widget_controls import ModernButton, ThemedWidget, Tooltip
from .widget_runtime import apply_window_chrome, get_theme
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import flow_wrap, workspace_checkbutton, wrap_to_width


class ExportFormat(NamedTuple):
    """One format the export dialog writes."""

    key: str
    label: str
    #: (description, pattern) for the save dialog; None means a folder.
    filetype: Optional[tuple[str, str]]
    #: The CLI command that writes the same thing, or "" when only the desktop does.
    cli_command: str
    hint: str


#: Every format the dialog writes, in the order it lists them. The graph keeps
#: the CLI's default of 300 bookmarks.
EXPORT_FORMATS = (
    ExportFormat("html", "HTML", ("HTML files", "*.html"), "export",
                 N_("Any browser can import it.")),
    ExportFormat("json", "JSON", ("JSON files", "*.json"), "export",
                 N_("Keeps everything this app stores about each bookmark.")),
    ExportFormat("csv", "CSV", ("CSV files", "*.csv"), "export",
                 N_("Opens in a spreadsheet.")),
    ExportFormat("md", "Markdown", ("Markdown files", "*.md"), "export",
                 N_("Plain text with links, grouped by category.")),
    ExportFormat("opml", "OPML", ("OPML files", "*.opml"), "",
                 N_("An outline that feed readers and outliners open.")),
    ExportFormat("xbel", "XBEL", ("XBEL files", "*.xbel"), "export",
                 N_("The XML bookmark format many browsers and tools read.")),
    ExportFormat("epub", "EPUB", ("EPUB books", "*.epub"), "epub-export",
                 N_("An ebook with the saved text of each page.")),
    ExportFormat("atom", "Atom", ("Atom feeds", "*.xml"), "atom-export",
                 N_("A feed any reader app can follow.")),
    ExportFormat("jsonfeed", "JSON Feed", ("JSON Feed files", "*.json"), "json-feed",
                 N_("A feed any reader app can follow, written as JSON.")),
    ExportFormat("opds", "OPDS 1.2", ("OPDS catalogs", "*.xml"), "opds-export",
                 N_("A catalog that ebook reader apps can browse.")),
    ExportFormat("opds2", "OPDS 2.0", ("OPDS 2.0 catalogs", "*.json"), "opds2-export",
                 N_("The newer OPDS catalog, written as JSON.")),
    ExportFormat("graph", "Graph", ("Graph JSON", "*.json"), "graph-export",
                 N_("Up to 300 bookmarks and the links between them, for a graph viewer.")),
    ExportFormat("zotero", "Zotero RDF", ("Zotero RDF", "*.rdf"), "zotero-export",
                 N_("Zotero imports it into a library.")),
    ExportFormat("zip", "ZIP", ("ZIP archives", "*.zip"), "zip-export",
                 N_("Each bookmark with its saved page, text and screenshot.")),
    ExportFormat("obsidian", "Obsidian", None, "obsidian-export",
                 N_("One note per bookmark, written into a vault folder you pick.")),
    ExportFormat("encrypted", "Encrypted JSON", ("Encrypted files", "*.enc"), "encrypt",
                 N_("The JSON export locked with a passphrase, plus a recovery key.")),
)
FORMATS_BY_KEY = {spec.key: spec for spec in EXPORT_FORMATS}


class RecoveryKeyWindow(tk.Toplevel):
    """Shows an encrypted export's recovery key once, ready to copy."""

    def __init__(self, parent, key: str, filename: str):
        super().__init__(parent)
        theme = get_theme()
        self.title(_("Save Your Recovery Key"))
        self.configure(bg=theme.bg_primary)
        apply_screen_aware_geometry(self, 520, 250)
        self.transient(parent)
        apply_window_chrome(self)
        # The buttons go in first, so longer text squeezes the message and never
        # pushes Done and Copy out of a 250-pixel window.
        buttons = tk.Frame(self, bg=theme.bg_primary)
        buttons.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=14)
        ModernButton(buttons, text=_("Done"), style="primary", command=self.destroy).pack(side=tk.RIGHT)
        ModernButton(buttons, text=_("Copy"), command=self._copy).pack(side=tk.RIGHT, padx=(0, 10))
        wrap_to_width(tk.Label(
            self,
            text=format_message(
                "{name} is encrypted. Keep this recovery key somewhere safe. It opens "
                "the file if you forget the passphrase, and it won't be shown again.",
                name=filename,
            ),
            bg=theme.bg_primary, fg=theme.text_primary, font=FONTS.body(),
        )).pack(fill=tk.X, padx=20, pady=(18, 10))
        self.key_var = tk.StringVar(self, value=key)
        self.key_entry = accessible(
            ttk.Entry(self, textvariable=self.key_var, state="readonly", font=FONTS.mono()),
            _("Recovery key"),
        )
        self.key_entry.pack(fill=tk.X, padx=20)
        self.status = wrap_to_width(tk.Label(
            self, text="", bg=theme.bg_primary, fg=theme.text_muted, font=FONTS.small(),
        ))
        self.status.pack(fill=tk.X, padx=20, pady=(6, 0))
        self.bind("<Escape>", lambda _event: self.destroy())
        self.key_entry.focus_set()

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.key_var.get())
        self.status.configure(text=_("Copied. Paste it somewhere safe."))


# =============================================================================
# Selective Export Dialog
# =============================================================================
class SelectiveExportDialog(tk.Toplevel, ThemedWidget):
    """Dialog for selecting what to export"""

    def __init__(self, parent, bookmark_manager: BookmarkManager,
                 on_export: Callable = None,
                 post_to_ui: Callable[[Callable[[], None]], Any] | None = None):
        super().__init__(parent)
        self.bookmark_manager = bookmark_manager
        self.on_export = on_export
        self.post_to_ui = post_to_ui
        self.result = None
        
        theme = get_theme()
        
        self.title(_("Export Bookmarks"))
        # Fit within the screen so the bottom action buttons are never pushed
        # off-screen on smaller displays.
        _h = min(680, max(480, self.winfo_screenheight() - 96))
        content_width = apply_screen_aware_geometry(self, 640, _h).width - scaled_px(self, 40)
        self.minsize(520, min(560, _h))
        self.configure(bg=theme.bg_primary)
        self.transient(parent)
        self.grab_set()
        self.focus_set()
        
        apply_window_chrome(self)
        
        # Header. No fixed height: at 125% scaling the subtitle wraps to a
        # second line, and a 76px frame with pack_propagate off cut it off
        # mid-sentence behind the content below.
        header = tk.Frame(self, bg=theme.bg_dark)
        header.pack(fill=tk.X)

        title_stack = tk.Frame(header, bg=theme.bg_dark)
        title_stack.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=20, pady=10)
        wrap_to_width(tk.Label(
            title_stack, text=_("Export Bookmarks"), bg=theme.bg_dark,
            fg=theme.text_primary, font=FONTS.header(bold=True),
        )).pack(fill=tk.X)

        wrap_to_width(tk.Label(
            title_stack,
            text=_("Choose what to include and preview the result before creating a portable file."),
            bg=theme.bg_dark, fg=theme.text_secondary,
            font=FONTS.small(),
        )).pack(fill=tk.X, pady=(3, 0))
        
        # Action buttons — packed BEFORE the content so they are pinned to the
        # bottom of the window and stay visible even when the dialog is short.
        btn_frame = tk.Frame(self, bg=theme.bg_primary)
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=15)
        ModernButton(btn_frame, text=_("Cancel"), command=self.destroy).pack(side=tk.RIGHT, padx=(10, 0))
        self.export_button = ModernButton(
            btn_frame, text=_("Export Bookmarks"), command=self._export,
            style="primary"
        )
        self.export_button.pack(side=tk.RIGHT)

        # Content
        content = tk.Frame(self, bg=theme.bg_primary)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=15)
        
        # Format selection
        wrap_to_width(tk.Label(
            content, text=_("1. Choose a format"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True)
        )).pack(fill=tk.X)

        self.format_hint_label = wrap_to_width(tk.Label(
            content, text="", bg=theme.bg_primary, fg=theme.text_muted,
            font=FONTS.small(),
        ))
        self.format_hint_label.pack(fill=tk.X, pady=(2, 0))

        self.format_var = tk.StringVar(self, value="html")
        formats_frame = tk.Frame(content, bg=theme.bg_primary)
        formats_frame.pack(fill=tk.X, pady=(5, 8))
        self.format_buttons: Dict[str, ttk.Radiobutton] = {}
        for spec in EXPORT_FORMATS:
            self.format_buttons[spec.key] = accessible(ttk.Radiobutton(
                formats_frame, text=spec.label, variable=self.format_var, value=spec.key
            ))
        # At their own widths the sixteen formats take three lines, not four.
        flow_wrap(formats_frame, list(self.format_buttons.values()), content_width,
                  gap=scaled_px(self, 12), line_gap=scaled_px(self, 2))

        # The categories and the options sit side by side, in columns that
        # keep an even split whatever the text length, so longer languages
        # wrap the text instead of pushing the options (and the list) off a
        # short window.
        middle = tk.Frame(content, bg=theme.bg_primary)
        middle.pack(fill=tk.BOTH, expand=True)
        middle.grid_columnconfigure(0, weight=1, uniform="export_middle")
        middle.grid_columnconfigure(1, weight=1, uniform="export_middle")
        middle.grid_rowconfigure(0, weight=1)
        categories_column = tk.Frame(middle, bg=theme.bg_primary)
        categories_column.grid(row=0, column=0, sticky="nsew")
        opts_frame = tk.Frame(middle, bg=theme.bg_primary)
        opts_frame.grid(row=0, column=1, sticky="new", padx=(15, 0))

        def column_text(widget):
            """Wrap in a column: a narrow first wrap lets the column's share,
            not the longest caption, set its width, and wrap_to_width then
            widens the wrap to whatever the column gets."""
            widget.configure(wraplength=scaled_px(self, 120))
            wrap_to_width(widget).pack(fill=tk.X)
            return widget

        # Category selection
        column_text(tk.Label(
            categories_column, text=_("2. Choose categories"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(bold=True)
        )).pack_configure(pady=(4, 4))

        self.export_summary_label = column_text(tk.Label(
            categories_column, text="", bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ))
        self.export_summary_label.pack_configure(pady=(0, 6))

        # Category checkboxes with scroll
        cat_frame = tk.Frame(
            categories_column, bg=theme.bg_secondary,
            highlightbackground=theme.border_muted, highlightthickness=1,
        )
        cat_frame.pack(fill=tk.BOTH, expand=True)

        # A small requested height; the list grows into whatever room is free.
        canvas = tk.Canvas(
            cat_frame, bg=theme.bg_secondary, highlightthickness=0,
            height=scaled_px(self, 60), width=1,
        )
        scrollbar = ttk.Scrollbar(cat_frame, orient="vertical", command=canvas.yview)
        cat_inner = tk.Frame(canvas, bg=theme.bg_secondary)

        cat_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        cat_window = canvas.create_window((0, 0), window=cat_inner, anchor="nw")
        # The list is as wide as its column, and long category names wrap.
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(cat_window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._wheel_binding = bind_scoped_mousewheel(
            canvas, lambda units, _event: canvas.yview_scroll(units, "units")
        )
        
        # Select all / none buttons
        select_frame = tk.Frame(cat_inner, bg=theme.bg_secondary)
        select_frame.pack(fill=tk.X, padx=10, pady=10)
        
        select_all_btn = tk.Label(
            select_frame, text=_("Select All"), bg=theme.bg_secondary,
            fg=theme.accent_primary, font=FONTS.small(),
            cursor="hand2"
        )
        select_all_btn.pack(side=tk.LEFT, padx=(0, 15))
        
        select_none_btn = tk.Label(
            select_frame, text=_("Select None"), bg=theme.bg_secondary,
            fg=theme.accent_primary, font=FONTS.small(),
            cursor="hand2"
        )
        select_none_btn.pack(side=tk.LEFT)

        make_keyboard_activatable(select_all_btn, lambda: self._select_all(True))
        make_keyboard_activatable(select_none_btn, lambda: self._select_all(False))
        Tooltip(select_all_btn, _("Select every category"))
        Tooltip(select_none_btn, _("Clear category selection"))
        
        # Category checkboxes
        self.cat_vars: Dict[str, tk.BooleanVar] = {}
        categories = list(bookmark_manager.category_manager.get_sorted_categories())
        category_names = {cat for cat in categories if cat}
        for bookmark in bookmark_manager.get_all_bookmarks():
            category_names.add(bookmark.category or DEFAULT_CATEGORY)
        categories = sorted(category_names, key=collation_key)
        counts = bookmark_manager.get_category_counts()

        if not categories:
            column_text(tk.Label(
                cat_inner,
                text=_("No categories yet. Add or import bookmarks first."),
                bg=theme.bg_secondary, fg=theme.text_secondary,
                font=FONTS.body(), padx=10, pady=20,
            ))

        for cat in categories:
            count = counts.get(cat, 0)
            var = tk.BooleanVar(self, value=True)
            self.cat_vars[cat] = var

            cb = workspace_checkbutton(
                cat_inner,
                format_message('{value_0} ({value_1})', value_0=cat, value_1=format_compact_count(count)),
                var, command=self._update_export_summary,
            )
            cb.configure(bg=theme.bg_secondary, activebackground=theme.bg_secondary,
                         highlightbackground=theme.bg_secondary)
            column_text(cb).pack_configure(padx=10, pady=2)
        
        # Options

        column_text(tk.Label(
            opts_frame, text=_("Included Data"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.small(bold=True)
        )).pack_configure(pady=(0, 4))

        self.include_tags_var = tk.BooleanVar(self, value=True)
        column_text(workspace_checkbutton(opts_frame, _("Include tags"), self.include_tags_var))

        self.include_notes_var = tk.BooleanVar(self, value=True)
        column_text(workspace_checkbutton(opts_frame, _("Include notes"), self.include_notes_var))

        self.include_metadata_var = tk.BooleanVar(self, value=False)
        column_text(workspace_checkbutton(
            opts_frame, _("Include metadata (dates, visit count)"), self.include_metadata_var))

        self.skip_unsafe_links_var = tk.BooleanVar(self, value=False)
        self.skip_unsafe_links_check = column_text(workspace_checkbutton(
            opts_frame, _("Leave out javascript: and data: links (HTML)"), self.skip_unsafe_links_var))
        self.left_out_links = 0

        self.passphrase_label = column_text(tk.Label(
            opts_frame, text=_("Passphrase (Encrypted JSON)"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(),
        ))
        self.passphrase_label.pack_configure(pady=(8, 2))
        self.passphrase_var = tk.StringVar(self, value="")
        self.passphrase_entry = accessible(
            ttk.Entry(opts_frame, textvariable=self.passphrase_var, show="•", width=1),
            _("Passphrase for the encrypted export"),
        )
        self.passphrase_entry.pack(fill=tk.X)
        # Options that apply to one format show only while it's chosen.
        self._format_options = {
            widget: (key, widget.pack_info())
            for widget, key in (
                (self.skip_unsafe_links_check, "html"),
                (self.passphrase_label, "encrypted"),
                (self.passphrase_entry, "encrypted"),
            )
        }

        self.format_var.trace_add('write', lambda *args: self._update_export_summary())
        self.passphrase_var.trace_add('write', lambda *args: self._update_export_summary())
        self.bind("<Escape>", lambda e: self.destroy())
        self._update_export_summary()
        
        self.center_window()
    
    def _select_all(self, select: bool):
        """Select all or none"""
        for var in self.cat_vars.values():
            var.set(select)
        self._update_export_summary()

    def _selected_bookmarks(self) -> List[Bookmark]:
        selected_cats = {cat for cat, var in self.cat_vars.items() if var.get()}
        if not selected_cats:
            return []
        # A bookmark can match both its own category and that category's parent.
        bookmarks: Dict[int, Bookmark] = {}
        for cat in selected_cats:
            for bm in self.bookmark_manager.get_bookmarks_by_category(cat):
                bookmarks[bm.id] = bm
        return list(bookmarks.values())

    def _show_format_options(self, key: str) -> None:
        """Show the HTML-only and encryption-only options for their own format only."""
        for widget, (wanted_key, packing) in self._format_options.items():
            shown = bool(widget.winfo_manager())
            if wanted_key == key and not shown:
                widget.pack(**packing)
            elif wanted_key != key and shown:
                widget.pack_forget()

    def _update_export_summary(self):
        """Keep export scope visible before the user writes a file."""
        selected_cats = [cat for cat, var in self.cat_vars.items() if var.get()]
        bookmark_count = len(self._selected_bookmarks())
        spec = FORMATS_BY_KEY.get(self.format_var.get(), EXPORT_FORMATS[0])
        fmt = spec.label
        self.format_hint_label.configure(text=_(spec.hint))
        encrypting = spec.key == "encrypted"
        self._show_format_options(spec.key)
        if not selected_cats:
            summary = _("Choose at least one category before exporting.")
            button_text = _("Choose Categories")
            state = "disabled"
        elif bookmark_count == 0:
            summary = format_plural(
                "{count} category selected, but no bookmarks match.",
                "{count} categories selected, but no bookmarks match.",
                len(selected_cats), count=len(selected_cats),
            )
            button_text = _("Nothing to Export")
            state = "disabled"
        else:
            summary = format_message(
                "{bookmarks} selected across {categories} as {format}.",
                bookmarks=format_plural(
                    "{count} bookmark", "{count} bookmarks", bookmark_count, count=bookmark_count,
                ),
                categories=format_plural(
                    "{count} category", "{count} categories",
                    len(selected_cats), count=len(selected_cats),
                ),
                format=fmt,
            )
            button_text = format_message(
                "Export {count}", count=format_compact_count(bookmark_count),
            )
            state = "normal"
            if encrypting and not self.passphrase_var.get():
                summary = _("Type a passphrase to lock the encrypted export with.")
                state = "disabled"
        self.export_summary_label.configure(text=summary)
        if getattr(self, "export_button", None):
            self.export_button.set_text(button_text)
            self.export_button.set_state(state)

    def _option(self, name: str) -> bool:
        """An Included Data choice, read from the copy taken when the export began."""
        frozen = getattr(self, "_frozen_options", None)
        if frozen is not None:
            return bool(frozen[name])
        return bool(getattr(self, f"{name}_var").get())

    def _bookmark_export_dict(self, bookmark: Bookmark) -> Dict[str, Any]:
        """Serialize one bookmark according to selected export options."""
        data = bookmark.to_dict()
        if not self._option("include_tags"):
            data.pop("tags", None)
            data.pop("ai_tags", None)
        if not self._option("include_notes"):
            data.pop("notes", None)
        if not self._option("include_metadata"):
            for key in (
                "created_at", "updated_at", "modified_at", "visited_at",
                "last_visited", "last_checked", "visit_count", "http_status",
                "ai_confidence"
            ):
                data.pop(key, None)
        return data

    def _group_bookmarks(self, bookmarks: List[Bookmark]) -> Dict[str, List[Bookmark]]:
        grouped: Dict[str, List[Bookmark]] = {}
        for bm in bookmarks:
            grouped.setdefault(bm.category or "Uncategorized", []).append(bm)
        return grouped

    def _export_selected_html(self, bookmarks: List[Bookmark], filepath: str):
        self.left_out_links = self.bookmark_manager.export_html(
            filepath,
            bookmarks=bookmarks,
            include_tags=self._option("include_tags"),
            include_notes=self._option("include_notes"),
            include_metadata=self._option("include_metadata"),
            skip_unsafe_links=self._option("skip_unsafe_links"),
        )

    def _export_selected_json(self, bookmarks: List[Bookmark], filepath: str):
        target = Path(filepath)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_json_write(target, self._json_payload(bookmarks))

    def _json_payload(self, bookmarks: List[Bookmark]) -> Dict[str, Any]:
        data = {
            "version": 4,
            "exported_at": datetime.now().isoformat(),
            "app_version": APP_VERSION,
            **self.bookmark_manager.library_extras(bookmarks),
            "bookmarks": [self._bookmark_export_dict(bm) for bm in bookmarks],
        }
        if not self._option("include_tags"):
            data.pop("tags")
        if not self._option("include_notes"):
            data.pop("highlights")
        if not self._option("include_metadata"):
            data.pop("reading_progress")
        return data

    def _export_selected_csv(self, bookmarks: List[Bookmark], filepath: str):
        columns = ["Title", "URL", "Category"]
        if self._option("include_tags"):
            columns.append("Tags")
        if self._option("include_notes"):
            columns.append("Notes")
        if self._option("include_metadata"):
            columns.extend(["Created", "Visits", "Is Pinned"])

        target = Path(filepath)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            for bm in bookmarks:
                row = [csv_safe_cell(bm.title), csv_safe_cell(bm.url), csv_safe_cell(bm.category)]
                if self._option("include_tags"):
                    row.append(csv_safe_cell(",".join(bm.tags)))
                if self._option("include_notes"):
                    row.append(csv_safe_cell(bm.notes))
                if self._option("include_metadata"):
                    row.extend([bm.created_at, bm.visit_count, bm.is_pinned])
                writer.writerow(row)

    @staticmethod
    def _markdown_text(value) -> str:
        """Escape text for Markdown labels and inline code-ish content."""
        text = str(value or "").replace("\\", "\\\\")
        return (
            text.replace("[", "\\[")
                .replace("]", "\\]")
                .replace("(", "\\(")
                .replace(")", "\\)")
                .replace("`", "\\`")
        )

    @staticmethod
    def _markdown_url(value) -> str:
        """Keep Markdown link destinations on one line and avoid closing parens."""
        return str(value or "").replace("\r", "").replace("\n", "").replace("(", "%28").replace(")", "%29")

    def _export_selected_markdown(self, bookmarks: List[Bookmark], filepath: str):
        grouped = self._group_bookmarks(bookmarks)
        target = Path(filepath)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write("# Bookmarks\n\n")
            f.write(f"Exported: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n")
            f.write(f"Total: {len(bookmarks)} bookmarks\n\n---\n\n")
            for category in sorted(grouped):
                f.write(f"## {self._markdown_text(category)}\n\n")
                for bm in grouped[category]:
                    f.write(f"- [{self._markdown_text(bm.title)}]({self._markdown_url(bm.url)})")
                    if self._option("include_tags") and bm.tags:
                        f.write(" " + " ".join(f"`{self._markdown_text(tag)}`" for tag in bm.tags))
                    f.write("\n")
                    if self._option("include_notes") and bm.notes:
                        note = self._markdown_text(bm.notes).replace("\n", "\n  > ")
                        f.write(f"  > {note}\n")
                    if self._option("include_metadata"):
                        created = self._markdown_text(bm.created_at or "Unknown")
                        f.write(f"  - Added: {created}; Visits: {bm.visit_count}\n")
                f.write("\n")
    
    def _write_selected(self, fmt: str, bookmarks: List[Bookmark], filepath: str,
                        passphrase: str = "") -> tuple[int, int, str]:
        """Write one export. Returns (written, left out, recovery key).

        Each format goes through the same service writer as its CLI command,
        so the desktop and the CLI produce the same file.
        """
        path = Path(filepath)
        left_out = 0
        written = len(bookmarks)
        recovery_key = ""
        if fmt == "html":
            self._export_selected_html(bookmarks, filepath)
            left_out = self.left_out_links
            written -= left_out
        elif fmt == "json":
            self._export_selected_json(bookmarks, filepath)
        elif fmt == "csv":
            self._export_selected_csv(bookmarks, filepath)
        elif fmt == "md":
            self._export_selected_markdown(bookmarks, filepath)
        elif fmt == "opml":
            OPMLExporter.export(bookmarks, filepath)
        elif fmt == "xbel":
            XBELHandler.export(bookmarks, filepath)
        elif fmt == "epub":
            from bookmark_organizer_pro.services.epub_export import export_epub
            # The writers' default titles are the CLI's defaults too.
            export_epub(bookmarks, output_path=path)
        elif fmt in ("atom", "jsonfeed", "opds", "opds2"):
            from bookmark_organizer_pro.services import feed_export
            writer = {
                "atom": feed_export.export_atom,
                "jsonfeed": feed_export.export_json_feed,
                "opds": feed_export.export_opds,
                "opds2": feed_export.export_opds2,
            }[fmt]
            writer(bookmarks, output_path=path)
        elif fmt == "graph":
            from bookmark_organizer_pro.services.bookmark_graph import export_bookmark_graph_json
            export_bookmark_graph_json(bookmarks, output_path=path, max_bookmarks=300)
            written = min(written, 300)
        elif fmt == "zotero":
            from bookmark_organizer_pro.services.zotero_interop import export_zotero_rdf
            export_zotero_rdf(bookmarks, output_path=path)
        elif fmt == "zip":
            from bookmark_organizer_pro.services.zip_export import ZipExporter
            ok, detail = ZipExporter().export_collection(bookmarks, out_path=path)
            if not ok:
                raise OSError(detail)
        elif fmt == "obsidian":
            from bookmark_organizer_pro.services.obsidian_export import export_collection
            written = len(export_collection(bookmarks, path))
        elif fmt == "encrypted":
            from bookmark_organizer_pro.services.encryption import encrypt_to_file
            payload = json.dumps(self._json_payload(bookmarks), ensure_ascii=False, indent=2)
            recovery_key = encrypt_to_file(passphrase, payload.encode("utf-8"), path)
        else:
            raise ValueError(format_message("Unknown export format: {fmt}", fmt=fmt))
        return written, left_out, recovery_key

    def _ask_target(self, spec: ExportFormat) -> str:
        if spec.filetype is None:
            return filedialog.askdirectory(
                title=_("Choose a folder to export into"), mustexist=False, parent=self,
            )
        pattern = spec.filetype[1]
        return filedialog.asksaveasfilename(
            title=_("Export Bookmarks"),
            defaultextension=pattern.lstrip("*"),
            filetypes=[spec.filetype, ("All files", "*.*")],
            parent=self,
        )

    def _export(self):
        """Ask where to write, then write the export off the UI thread."""
        selected_cats = [cat for cat, var in self.cat_vars.items() if var.get()]

        if not selected_cats:
            messagebox.showwarning(
                _("Choose a category"),
                _("Select at least one category to export."),
                parent=self
            )
            return

        bookmarks = self._selected_bookmarks()

        if not bookmarks:
            messagebox.showwarning(
                _("Nothing to export"),
                _("The selected categories do not contain any bookmarks."),
                parent=self
            )
            return

        spec = FORMATS_BY_KEY.get(self.format_var.get(), EXPORT_FORMATS[0])
        passphrase = self.passphrase_var.get() if spec.key == "encrypted" else ""
        if spec.key == "encrypted" and not passphrase:
            self._update_export_summary()
            return
        filepath = self._ask_target(spec)
        if not filepath:
            return

        # The worker reads these copies, never the Tk variables.
        self._frozen_options = {
            name: bool(getattr(self, f"{name}_var").get())
            for name in ("include_tags", "include_notes", "include_metadata", "skip_unsafe_links")
        }
        self.export_button.set_text(_("Exporting…"))
        self.export_button.set_state("disabled")

        if self.post_to_ui is None:
            try:
                outcome = self._write_selected(spec.key, bookmarks, filepath, passphrase)
            except Exception as exc:
                log.warning("Selective export failed", exc_info=True)
                self._export_failed(exc)
            else:
                self._export_done(spec, filepath, outcome)
            return

        def work():
            try:
                outcome = self._write_selected(spec.key, bookmarks, filepath, passphrase)
            except Exception as exc:
                log.warning("Selective export failed", exc_info=True)
                # ``exc`` is unbound once the except block ends, so bind it now.
                self.post_to_ui(lambda error=exc: self._export_failed(error))
            else:
                self.post_to_ui(lambda: self._export_done(spec, filepath, outcome))

        threading.Thread(target=work, name="selective-export", daemon=True).start()

    def _export_done(self, spec: ExportFormat, filepath: str, outcome: tuple[int, int, str]) -> None:
        written, left_out, recovery_key = outcome
        self._frozen_options = None
        self.result = {
            "filepath": filepath,
            "format": spec.key,
            "count": written,
            "left_out": left_out,
        }
        name = Path(filepath).name
        message = format_plural(
            "Exported {count} bookmark to {name}.",
            "Exported {count} bookmarks to {name}.",
            written,
            count=written,
            name=name,
        )
        if left_out:
            message += " " + format_plural(
                "Left out {count} javascript: or data: link.",
                "Left out {count} javascript: or data: links.",
                left_out,
                count=left_out,
            )
        # The toast outlives this dialog, so it belongs to the window underneath.
        owner = self.master.winfo_toplevel()
        ToastNotification.show(owner, message, "success", duration=6000)
        if callable(self.on_export):
            self.on_export(self.result)
        if recovery_key:
            RecoveryKeyWindow(owner, recovery_key, name)
        if self.winfo_exists():
            self.destroy()

    def _export_failed(self, error: Exception) -> None:
        self._frozen_options = None
        if not self.winfo_exists():
            ToastNotification.show(
                self.master.winfo_toplevel(),
                format_message("Could not export bookmarks: {error}", error=error),
                "error", duration=8000,
            )
            return
        messagebox.showerror(
            _("Export failed"),
            format_message('Could not export bookmarks:\n\n{value_0}', value_0=error),
            parent=self
        )
        self._update_export_summary()

    def center_window(self):
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (width // 2)
        y = (self.winfo_screenheight() // 2) - (height // 2)
        self.geometry(f'+{x}+{y}')
