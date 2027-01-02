"""Guided migration center for desktop bookmark imports."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from bookmark_organizer_pro.i18n import N_, _, format_message, format_plural

from .foundation import FONTS
from .tk_interactions import accessible, bind_scoped_mousewheel
from .widgets import ModernButton, apply_window_chrome, get_theme
from .window_geometry import apply_screen_aware_geometry
from .workspace_widgets import wrap_to_width


@dataclass(frozen=True)
class ImportSource:
    """One source-specific import path shown in the migration center."""

    key: str
    title: str
    description: str
    accepted_formats: str
    privacy_note: str
    duplicate_policy: str
    import_summary: str
    next_action: str
    action_label: str
    action_kind: str
    action_arg: str = ""
    enabled: bool = True


@dataclass(frozen=True)
class ImportChoices:
    """What the user picked before an import writes anything."""

    duplicate_policy: str = "skip"
    #: Source folders to bring in ("" is rows with no folder); None is all.
    folders: Optional[frozenset] = None

    def run_options(self) -> dict:
        return {"duplicate_policy": self.duplicate_policy, "folders": self.folders}


#: The three answers to "this address is already saved", in the order shown.
DUPLICATE_CHOICES = (
    ("skip", N_("Skip it and leave the saved bookmark as it is")),
    ("update", N_("Update it with the imported title, folder, tags and notes")),
    ("merge", N_("Merge in the imported tags and notes, and the folder if it has none")),
)


def folder_choice_label(name: str, count: int) -> str:
    return format_plural(
        "{folder} ({count} bookmark)", "{folder} ({count} bookmarks)", count,
        folder=name or _("No folder"), count=count,
    )


def resolve_import_choices(policy: str, selected: Mapping[str, bool]) -> Optional[ImportChoices]:
    """The choices for the run, or None when every folder was unticked."""
    chosen = frozenset(name for name, ticked in selected.items() if ticked)
    if selected and not chosen:
        return None
    known = {key for key, _label in DUPLICATE_CHOICES}
    return ImportChoices(
        duplicate_policy=policy if policy in known else "skip",
        folders=None if len(chosen) == len(selected) else chosen,
    )


class ImportChoicesDialog(tk.Toplevel):
    """Folder picks and the duplicate choice, asked once the file is read."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        source_label: str,
        total: int,
        folders: Sequence[Tuple[str, int]],
        on_choose: Callable[[ImportChoices], None],
        on_cancel: Callable[[], None],
    ):
        super().__init__(parent)
        self._theme = get_theme()
        self._on_choose = on_choose
        self._on_cancel = on_cancel
        self._policy = tk.StringVar(value="skip")
        self._ticks = {name: tk.BooleanVar(value=True) for name, _count in folders}

        self.title(_("Import options"))
        self.configure(bg=self._theme.bg_primary)
        apply_screen_aware_geometry(self, 640, 580)
        self.minsize(520, 420)
        self.transient(parent)
        self.grab_set()
        self.focus_set()
        apply_window_chrome(self)

        self._build(source_label, total, folders)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())
        self.bind("<Return>", lambda _event: self._choose())

    def _build(self, source_label: str, total: int, folders: Sequence[Tuple[str, int]]) -> None:
        theme = self._theme
        # The buttons go in first, at the bottom, so a short window shrinks the
        # folder list and never the Import and Cancel buttons.
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=(6, 18))
        ModernButton(footer, text=_("Cancel"), command=self._cancel, padx=16, pady=8).pack(side=tk.RIGHT)
        self._import_button = ModernButton(
            footer, text=_("Import"), command=self._choose, style="primary", padx=18, pady=8,
        )
        self._import_button.pack(side=tk.RIGHT, padx=(0, 8))

        wrap_to_width(tk.Label(
            self,
            text=format_plural(
                "{count} bookmark read from {source}. Nothing is saved until you choose.",
                "{count} bookmarks read from {source}. Nothing is saved until you choose.",
                total, count=total, source=source_label,
            ),
            bg=theme.bg_primary, fg=theme.text_primary, font=FONTS.body(bold=True),
        )).pack(fill=tk.X, padx=20, pady=(18, 10))

        wrap_to_width(tk.Label(
            self, text=_("Folders to bring in"), bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(bold=True),
        )).pack(fill=tk.X, padx=20)
        body = tk.Frame(self, bg=theme.bg_secondary, highlightthickness=1,
                        highlightbackground=theme.border_muted)
        body.pack(fill=tk.BOTH, expand=True, padx=20, pady=(4, 12))
        canvas = tk.Canvas(body, bg=theme.bg_secondary, highlightthickness=0, height=180)
        scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=canvas.yview)
        rows = tk.Frame(canvas, bg=theme.bg_secondary)
        rows.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        rows_window = canvas.create_window((0, 0), window=rows, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(rows_window, width=event.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._wheel_binding = bind_scoped_mousewheel(
            canvas, lambda units, _event: canvas.yview_scroll(units, "units")
        )
        for name, count in folders:
            wrap_to_width(accessible(tk.Checkbutton(
                rows, text=folder_choice_label(name, count), variable=self._ticks[name],
                bg=theme.bg_secondary, fg=theme.text_primary,
                activebackground=theme.bg_secondary, activeforeground=theme.text_primary,
                selectcolor=theme.bg_primary, font=FONTS.body(),
            ))).pack(fill=tk.X, padx=10, pady=1)

        # Packed bottom-up above the footer, so they keep their room before the
        # folder list does.
        self._message = wrap_to_width(tk.Label(
            self, text="", bg=theme.bg_primary, fg=theme.accent_error, font=FONTS.small(),
        ))
        self._message.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=(8, 0), before=body)
        for value, text in reversed(DUPLICATE_CHOICES):
            wrap_to_width(accessible(tk.Radiobutton(
                self, text=_(text), variable=self._policy, value=value,
                bg=theme.bg_primary, fg=theme.text_primary,
                activebackground=theme.bg_primary, activeforeground=theme.text_primary,
                selectcolor=theme.bg_secondary, font=FONTS.body(),
            ))).pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=1, before=body)
        wrap_to_width(tk.Label(
            self, text=_("When a bookmark is already saved"), bg=theme.bg_primary,
            fg=theme.text_secondary, font=FONTS.small(bold=True),
        )).pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=(6, 0), before=body)

    def _choose(self) -> None:
        choices = resolve_import_choices(
            self._policy.get(), {name: var.get() for name, var in self._ticks.items()}
        )
        if choices is None:
            self._message.configure(text=_("Tick at least one folder to import."))
            return
        self.grab_release()
        self.destroy()
        self._on_choose(choices)

    def _cancel(self) -> None:
        self.grab_release()
        self.destroy()
        self._on_cancel()


# Browsers whose local profile can be read directly when it is present.
_PROFILE_BROWSERS = ("chrome", "firefox", "edge", "brave", "vivaldi", "opera", "zen")


def _browser_source(browser: str, detected: bool) -> ImportSource:
    browser_title = browser.title()
    if browser == "edge":
        browser_title = "Edge"
    if browser == "safari":
        browser_title = "Safari"

    description = _("Bring over browser folders and saved pages.")
    if browser == "zen":
        description = _(
            "Bring over Zen's bookmarks, plus the spaces, folders, pinned tabs and Essentials in its sidebar."
        )
    if detected and browser in _PROFILE_BROWSERS:
        accepted = _("Detected local profile")
        action_label = format_message("Import {browser} Profile", browser=browser_title)
        action_kind = "browser_profile"
        next_action = _("Review imported folders, then run duplicate and tag checks.")
    else:
        if browser in _PROFILE_BROWSERS:
            description = format_message(
                "{browser} was not found on this computer. Export its bookmarks to HTML and choose that file.",
                browser=browser_title,
            )
        accepted = _("Bookmark HTML export (.html/.htm)")
        action_label = _("Choose Export File")
        action_kind = "file"
        next_action = _("Export bookmarks from the browser, then choose the HTML file here.")

    return ImportSource(
        key=f"browser-{browser}",
        title=format_message('{value_0} bookmarks', value_0=browser_title),
        description=description,
        accepted_formats=accepted,
        privacy_note=_("Processed locally; source browser data is read-only and never uploaded."),
        duplicate_policy=_("Existing normalized URLs are skipped before saving."),
        import_summary=_("Progress shows bookmarks added and duplicates skipped."),
        next_action=next_action,
        action_label=action_label,
        action_kind=action_kind,
        action_arg=browser,
    )


def _arc_source(sidebars: List[str]) -> ImportSource:
    if sidebars:
        description = format_message(
            "Arc's sidebar file was found on this computer: {path}", path=sidebars[0]
        )
        accepted = _("Detected StorableSidebar.json")
        action_label = _("Import Arc Sidebar")
    else:
        description = _(
            "Arc's sidebar file wasn't found under "
            "%LOCALAPPDATA%\\Packages\\TheBrowserCompany.Arc_*. Choose a copy of StorableSidebar.json."
        )
        accepted = _("StorableSidebar.json")
        action_label = _("Choose Arc JSON")
    return ImportSource(
        key="arc",
        title=_("Arc Browser sidebar"),
        description=description,
        accepted_formats=accepted,
        privacy_note=_("The local JSON file is parsed without modifying Arc data."),
        duplicate_policy=_("Existing normalized URLs are skipped."),
        import_summary=_("Result shows added bookmarks, skipped duplicates and tabs that weren't web pages."),
        next_action=_("Each link lands in a category named after its space and folders. Review them."),
        action_label=action_label,
        action_kind="service",
        action_arg="arc",
    )


def _edge_collections_source(profiles: List[str]) -> ImportSource:
    if profiles:
        description = format_message(
            "Edge kept your Collections after removing them. Found in: {profiles}",
            profiles=", ".join(profiles),
        )
        action_label = _("Import Edge Collections")
    else:
        description = _(
            "No Edge profile on this computer has a Collections database. "
            "Choose a copied collectionsSQLite file instead."
        )
        action_label = _("Choose collectionsSQLite")
    return ImportSource(
        key="edge-collections",
        title=_("Edge Collections"),
        description=description,
        accepted_formats=_("Collections\\collectionsSQLite from any Edge profile"),
        privacy_note=_("The database is copied and the copy is read; Edge's own file is never opened for writing."),
        duplicate_policy=_("Existing normalized URLs are skipped."),
        import_summary=_("Result shows added pages, duplicates, and notes or images that had no web address."),
        next_action=_("Each collection is a category now, with the notes you typed under a page in its notes."),
        action_label=action_label,
        action_kind="service",
        action_arg="edge-collections",
    )


def build_import_sources(
    detected_browsers: Iterable[str] = (),
    arc_sidebars: Iterable[str] = (),
    edge_collections: Iterable[str] = (),
) -> List[ImportSource]:
    """Return the source cards shown by the import center."""
    detected = {str(name).lower() for name in detected_browsers}
    sources = [
        _browser_source("chrome", "chrome" in detected),
        _browser_source("firefox", "firefox" in detected),
        _browser_source("edge", "edge" in detected),
        _browser_source("brave", "brave" in detected),
        _browser_source("vivaldi", "vivaldi" in detected),
        _browser_source("opera", "opera" in detected),
        _browser_source("zen", "zen" in detected),
        _browser_source("safari", False),
        _edge_collections_source([str(name) for name in edge_collections]),
        ImportSource(
            key="omnivore",
            title=_("Omnivore export"),
            description=_("Import an Omnivore export archive after the service shut down."),
            accepted_formats=_("Export .zip, unpacked folder, or a metadata_*.json file"),
            privacy_note=_("The archive is read locally; no Omnivore connection is attempted."),
            duplicate_policy=_("Repeated URLs across metadata batches are collapsed, then existing library URLs are skipped."),
            import_summary=_("Result shows added bookmarks, duplicates, and unusable entries."),
            next_action=_("Review imported labels as tags and check the Read Later queue."),
            action_label=_("Choose Omnivore Export"),
            action_kind="service",
            action_arg="omnivore",
        ),
        ImportSource(
            key="csv",
            title=_("CSV export"),
            description=_("Import any CSV with a URL column, including Markwise and start.me."),
            accepted_formats=_("CSV with a URL column (.csv)"),
            privacy_note=_("The file is parsed locally; no service connection is made."),
            duplicate_policy=_("Existing normalized URLs are skipped."),
            import_summary=_("Result shows added bookmarks, duplicates, and rows without a URL."),
            next_action=_("Review mapped categories, then run tag cleanup if needed."),
            action_label=_("Choose CSV File"),
            action_kind="service",
            action_arg="csv",
        ),
        ImportSource(
            key="export-folder",
            title=_("Folder of exports"),
            description=_("Import a whole folder of accumulated exports in one pass."),
            accepted_formats=_("Directory of .html, .json, .csv, .txt, .opml, or .xbel exports"),
            privacy_note=_("Every file is read locally; nothing is uploaded."),
            duplicate_policy=_(
                "Byte-identical files are skipped by digest, entries are merged on the "
                "canonical URL keeping the newest date and longest title, then existing "
                "library URLs are skipped."
            ),
            import_summary=_("A preview shows files, formats, merged entries, and conflicts before importing."),
            next_action=_("Review merged categories, then run duplicate and tag checks."),
            action_label=_("Choose Folder"),
            action_kind="service",
            action_arg="export-folder",
        ),
        ImportSource(
            key="saved-pages",
            title=_("Saved web pages"),
            description=_(
                "Bring in pages saved with SingleFile or a browser's Save Page As. "
                "Each file becomes the bookmark's offline copy."
            ),
            accepted_formats=_("Folder of saved .html or .htm pages"),
            privacy_note=_("The files are read where they are, never changed and never uploaded."),
            duplicate_policy=_("Existing normalized URLs are skipped unless you choose update or merge."),
            import_summary=_("The report names every file whose web address couldn't be found."),
            next_action=_("Open a few offline copies to check them, then file the new bookmarks."),
            action_label=_("Choose Folder"),
            action_kind="service",
            action_arg="saved-pages",
        ),
        ImportSource(
            key="firefox-backup",
            title=_("Firefox bookmark backup"),
            description=_("Import Firefox bookmarkbackups JSON with folders and tags preserved."),
            accepted_formats=_("Firefox bookmarkbackups .json or .jsonlz4"),
            privacy_note=_("The backup is parsed locally and the Firefox profile is not modified."),
            duplicate_policy=_("Existing normalized URLs are skipped; tag-only references are merged."),
            import_summary=_("Result shows added, duplicate, and invalid/missing URL counts."),
            next_action=_("Review imported folder categories, then run tag cleanup if needed."),
            action_label=_("Choose Firefox Backup"),
            action_kind="service",
            action_arg="firefox-backup",
        ),
        ImportSource(
            key="pocket",
            title=_("Pocket export"),
            description=_("Migrate saved Pocket links after exporting from Pocket."),
            accepted_formats=_("Pocket HTML, CSV or JSON export"),
            privacy_note=_("The export file is parsed locally; no Pocket account connection is made."),
            duplicate_policy=_("Normalized duplicate URLs are skipped."),
            import_summary=_("Result shows added bookmarks and skipped duplicates."),
            next_action=_("Review imported tags and add items to Read Later when useful."),
            action_label=_("Choose Pocket File"),
            action_kind="service",
            action_arg="pocket",
        ),
        _arc_source([str(path) for path in arc_sidebars]),
        ImportSource(
            key="linkwarden",
            title=_("Linkwarden export"),
            description=_("Preflight Linkwarden links, collections, tags, notes, and state before import."),
            accepted_formats=_("Linkwarden JSON export"),
            privacy_note=_("The export is analyzed locally and never uploaded."),
            duplicate_policy=_("The preflight identifies normalized URL duplicates before apply."),
            import_summary=_("A field-fidelity report lists preserved, transformed, and unsupported values."),
            next_action=_("Review the report, then apply from its restorable safepoint."),
            action_label=_("Preflight JSON"),
            action_kind="migration",
            action_arg="linkwarden",
        ),
        ImportSource(
            key="karakeep",
            title=_("Karakeep export"),
            description=_("Preflight Karakeep bookmarks, lists, tags, notes, and state before import."),
            accepted_formats=_("Karakeep JSON export"),
            privacy_note=_("The export is analyzed locally and never uploaded."),
            duplicate_policy=_("The preflight identifies normalized URL duplicates before apply."),
            import_summary=_("A field-fidelity report lists preserved, transformed, and unsupported values."),
            next_action=_("Review the report, then apply from its restorable safepoint."),
            action_label=_("Preflight JSON"),
            action_kind="migration",
            action_arg="karakeep",
        ),
        ImportSource(
            key="raindrop",
            title=_("Raindrop CSV"),
            description=_("Bring over Raindrop collections, tags, notes, and saved dates."),
            accepted_formats=_("Raindrop CSV export"),
            privacy_note=_("CSV content stays on this machine."),
            duplicate_policy=_("Existing URLs are skipped; imported tags and notes are preserved."),
            import_summary=_("Result shows added bookmarks and skipped duplicates."),
            next_action=_("Run tag cleanup to normalize imported tag names."),
            action_label=_("Preflight CSV"),
            action_kind="migration",
            action_arg="raindrop",
        ),
        ImportSource(
            key="readwise",
            title=_("Readwise-compatible CSV"),
            description=_("Import Readwise Reader document exports and compatible CSV files."),
            accepted_formats=_("CSV with URL, Title, Tags, and note/date columns"),
            privacy_note=_("CSV content is parsed locally and not sent to Readwise."),
            duplicate_policy=_("Existing normalized URLs are skipped."),
            import_summary=_("Result shows added bookmarks and skipped duplicates."),
            next_action=_("Open the reader view for saved articles that need highlights or review."),
            action_label=_("Preflight CSV"),
            action_kind="migration",
            action_arg="readwise",
        ),
        ImportSource(
            key="chrome-reading-list",
            title=_("Chrome Reading List"),
            description=_("Use the browser extension side panel to save Reading List entries."),
            accepted_formats=_("Chrome Reading List API through the MV3 extension"),
            privacy_note=_("The extension sends URLs only to the local API using your bearer token."),
            duplicate_policy=_("The local API rejects URLs already in the library."),
            import_summary=_("The side panel reports how many Reading List items were imported."),
            next_action=_("Start the local API, open the extension side panel, then use Add > Reading List."),
            action_label=_("Show Steps"),
            action_kind="reading_list_help",
        ),
    ]
    return sources


class ImportCenterDialog(tk.Toplevel):
    """Source-specific import launcher with migration guidance."""

    def __init__(
        self,
        parent: tk.Widget,
        sources: Iterable[ImportSource],
        on_select: Callable[[ImportSource], None],
        intro: Optional[str] = None,
    ):
        super().__init__(parent)
        self._sources = list(sources)
        self._on_select = on_select
        self._theme = get_theme()

        self.title(_("Import Center"))
        self.configure(bg=self._theme.bg_primary)
        apply_screen_aware_geometry(self, 900, 680)
        self.minsize(760, 520)
        self.transient(parent)
        self.grab_set()
        self.focus_set()
        apply_window_chrome(self)

        self._build(intro)
        self.bind("<Escape>", lambda _event: self.destroy())

    def _build(self, intro: Optional[str]) -> None:
        theme = self._theme
        header = tk.Frame(self, bg=theme.bg_dark)
        header.pack(fill=tk.X, padx=0, pady=(0, 14))
        title_stack = tk.Frame(header, bg=theme.bg_dark)
        title_stack.pack(fill=tk.X, padx=24, pady=(18, 16))

        wrap_to_width(tk.Label(
            title_stack,
            text=_("Import Center"),
            bg=theme.bg_dark,
            fg=theme.text_primary,
            font=FONTS.title(bold=True),
        )).pack(fill=tk.X)

        wrap_to_width(tk.Label(
            title_stack,
            text=intro or _("Choose a source to start a private, local migration. Existing links are protected from duplicates."),
            bg=theme.bg_dark,
            fg=theme.text_secondary,
            font=FONTS.body(),
        )).pack(fill=tk.X, pady=(7, 0))

        # The footer goes in before the cards, so a short window shrinks the
        # card list and never the Close button.
        footer = tk.Frame(self, bg=theme.bg_primary)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=(0, 18))
        ModernButton(footer, text=_("Close Import Center"), command=self.destroy, padx=18, pady=8).pack(side=tk.RIGHT)
        wrap_to_width(tk.Label(
            footer,
            text=_("{count} migration paths • Files stay on this device").format(count=len(self._sources)),
            bg=theme.bg_primary,
            fg=theme.text_muted,
            font=FONTS.small(),
        )).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))

        body = tk.Frame(self, bg=theme.bg_primary)
        body.pack(fill=tk.BOTH, expand=True, padx=24, pady=(0, 12))

        canvas = tk.Canvas(body, bg=theme.bg_primary, highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=canvas.yview)
        self._cards = tk.Frame(canvas, bg=theme.bg_primary)
        self._cards.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        cards_window = canvas.create_window((0, 0), window=self._cards, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(cards_window, width=event.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._wheel_binding = bind_scoped_mousewheel(
            canvas, lambda units, _event: canvas.yview_scroll(units, "units")
        )

        for source in self._sources:
            self._add_card(source)

    def _add_card(self, source: ImportSource) -> None:
        theme = self._theme
        card = tk.Frame(
            self._cards,
            bg=theme.bg_secondary,
            highlightthickness=1,
            highlightbackground=theme.border_muted,
            padx=16,
            pady=14,
        )
        card.pack(fill=tk.X, pady=(0, 10))

        top = tk.Frame(card, bg=theme.bg_secondary)
        top.pack(fill=tk.X)

        # The button goes in first, so the title and description wrap around it.
        ModernButton(
            top,
            text=source.action_label,
            command=lambda s=source: self._select(s),
            style="primary" if source.enabled else "default",
            state="normal" if source.enabled else "disabled",
            padx=14,
            pady=7,
        ).pack(side=tk.RIGHT, anchor="n", padx=(14, 0))
        title_col = tk.Frame(top, bg=theme.bg_secondary)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        wrap_to_width(tk.Label(
            title_col,
            text=source.title,
            bg=theme.bg_secondary,
            fg=theme.text_primary,
            font=FONTS.subtitle(bold=True),
        )).pack(fill=tk.X)
        wrap_to_width(tk.Label(
            title_col,
            text=source.description,
            bg=theme.bg_secondary,
            fg=theme.text_secondary,
            font=FONTS.small(),
        )).pack(fill=tk.X, pady=(3, 0))

        details = [
            (_("Accepts"), source.accepted_formats),
            (_("Privacy"), source.privacy_note),
            (_("Duplicates"), source.duplicate_policy),
            (_("Summary"), source.import_summary),
            (_("Next step"), source.next_action),
        ]
        grid = tk.Frame(card, bg=theme.bg_secondary)
        grid.pack(fill=tk.X, pady=(12, 0))
        for row, (label, value) in enumerate(details):
            # The label column is as wide as its longest label, not a fixed
            # number of characters, so a longer translation isn't cut off.
            tk.Label(
                grid,
                text=format_message('{value_0}:', value_0=label),
                bg=theme.bg_secondary,
                fg=theme.text_muted,
                font=FONTS.tiny(bold=True),
                anchor="w",
            ).grid(row=row, column=0, sticky="nw", pady=2, padx=(0, 10))
            wrap_to_width(tk.Label(
                grid,
                text=value,
                bg=theme.bg_secondary,
                fg=theme.text_secondary,
                font=FONTS.tiny(),
            )).grid(row=row, column=1, sticky="ew", pady=2)
        grid.columnconfigure(1, weight=1)

    def _select(self, source: ImportSource) -> None:
        self.grab_release()
        self.destroy()
        self._on_select(source)
