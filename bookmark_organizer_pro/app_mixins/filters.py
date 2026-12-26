"""Search, category selection, and quick-filter actions for the app coordinator."""

from __future__ import annotations

import tkinter as tk
from collections import OrderedDict

from bookmark_organizer_pro.i18n import _, format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.processing_timeline import sanitize_processing_error
from bookmark_organizer_pro.ui import build_filter_counts
from bookmark_organizer_pro.ui.foundation import FONTS, format_compact_count
from bookmark_organizer_pro.ui.widgets import get_theme

SEARCH_FILTER_HINTS = [
    ("tag:", "tag:python for bookmarks with that tag"),
    ("category:", "category:Dev for bookmarks in a category"),
    ("cat:", "cat:AI is the short form of category"),
    ("domain:", "domain:github.com to filter by domain"),
    ("title:", "title:react searches the title"),
    ("url:", "url:docs searches the URL"),
    ("content:", "content:keyword searches page text"),
    ("before:", "before:2025-01-01 for anything created before that date"),
    ("after:", "after:2025-01-01 for anything created after that date"),
    ("is:", "is:pinned  is:in-progress  is:finished  is:unread  is:broken  is:stale  is:archived  is:recent  is:untagged"),
    ("has:", "has:notes  has:tags  has:highlights  has:snapshot  has:transcript  has:redirect"),
    ("visits:", "visits:>5 for anything visited more than N times"),
    ("remind:", "remind:due  remind:set"),
    ("regex:", "regex:pattern runs a time-bounded regular expression"),
    ("#", "#python is shorthand for a tag"),
]


class FilterActionsMixin:
    """Search box, sidebar quick-filter, and category-selection behavior."""

    _filter_hint_popup = None

    def _on_search_focus_in(self, e):
        """Clear placeholder when search entry gains focus"""
        theme = get_theme()
        if hasattr(self, 'search_frame') and self.search_frame:
            border = (
                theme.accent_error
                if getattr(self, "_search_diagnostics", [])
                else theme.accent_primary
            )
            self.search_frame.configure(highlightbackground=border)
        if hasattr(self, '_search_icon_label') and self._search_icon_label:
            self._search_icon_label.configure(fg=theme.accent_primary)
        if self.search_entry.get() == self._search_placeholder:
            self._suppress_search_callback = True
            self.search_entry.delete(0, tk.END)
            self._suppress_search_callback = False
            self.search_entry.configure(fg=theme.text_primary)

    def _on_search_focus_out(self, e):
        """Restore placeholder when search entry loses focus and is empty"""
        self._dismiss_filter_hints()
        theme = get_theme()
        if hasattr(self, 'search_frame') and self.search_frame:
            border = (
                theme.accent_error
                if getattr(self, "_search_diagnostics", [])
                else theme.border_muted
            )
            self.search_frame.configure(highlightbackground=border)
        if hasattr(self, '_search_icon_label') and self._search_icon_label:
            self._search_icon_label.configure(fg=theme.text_muted)
        self._remember_search()
        if not self.search_entry.get():
            self._suppress_search_callback = True
            self.search_entry.insert(0, self._search_placeholder)
            self._suppress_search_callback = False
            self.search_entry.configure(fg=theme.text_muted)
            if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
                self.clear_search_btn.pack_forget()

    def _show_filter_hints(self, text: str):
        """Show a filter-hint popup when the user types a recognized prefix."""
        self._dismiss_filter_hints()
        if not text or text == getattr(self, '_search_placeholder', ''):
            return

        last_token = text.rsplit(None, 1)[-1] if text else ""
        if not last_token:
            return

        lower = last_token.lower()
        matches = [desc for prefix, desc in SEARCH_FILTER_HINTS if prefix.startswith(lower)]
        if not matches or lower in {p for p, _ in SEARCH_FILTER_HINTS}:
            return

        theme = get_theme()
        popup = tk.Toplevel(self.root)
        popup.overrideredirect(True)
        popup.configure(bg=theme.border_muted)
        popup.attributes("-topmost", True)

        inner = tk.Frame(popup, bg=theme.bg_secondary, padx=1, pady=1)
        inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        for hint in matches[:6]:
            tk.Label(
                inner, text=hint, bg=theme.bg_secondary, fg=theme.text_secondary,
                font=FONTS.small(), anchor="w", padx=8, pady=2,
            ).pack(fill=tk.X)

        self.search_entry.update_idletasks()
        x = self.search_entry.winfo_rootx()
        y = self.search_entry.winfo_rooty() + self.search_entry.winfo_height() + 2
        popup.geometry(f"+{x}+{y}")
        self.__class__._filter_hint_popup = popup

    def _toggle_nl_search(self):
        """Toggle between standard keyword search and AI natural-language search."""
        self._nl_search_mode = not getattr(self, '_nl_search_mode', False)
        theme = get_theme()
        btn = getattr(self, '_nl_toggle_btn', None)
        if btn:
            if self._nl_search_mode:
                btn.configure(bg=theme.accent_primary, fg="#ffffff", text=_("AI on"))
            else:
                btn.configure(bg=theme.bg_tertiary, fg=theme.text_muted, text=_("AI"))
        placeholder = "Ask anything about your bookmarks..." if self._nl_search_mode else "Search bookmarks…"
        self._search_placeholder = placeholder
        if not self.search_entry.get() or self.search_entry.get() in (
            "Search bookmarks…", "Ask anything about your bookmarks..."
        ):
            self._suppress_search_callback = True
            self.search_entry.delete(0, tk.END)
            self.search_entry.insert(0, self._search_placeholder)
            self.search_entry.configure(fg=theme.text_muted)
            self._suppress_search_callback = False
        elif self._current_nl_query():
            # Typed text switches between a keyword match and the Enter prompt.
            self._refresh_bookmark_list()

    # The model is asked once per question, on Enter, never on a keystroke.
    NL_CACHE_SIZE = 64

    def _on_search_submit(self, _event=None):
        """Enter in a search box: ask the assistant in AI mode, else keep the search."""
        if getattr(self, "_nl_search_mode", False):
            self._submit_nl_search()
        else:
            self._remember_search()

    def _nl_cache(self) -> OrderedDict:
        cache = getattr(self, "_nl_translations", None)
        if cache is None:
            cache = self._nl_translations = OrderedDict()
        return cache

    def _current_nl_query(self) -> str:
        query = str(getattr(self, "search_query", "") or "").strip()
        return "" if query == getattr(self, "_search_placeholder", "") else query

    def _submit_nl_search(self):
        """Translate the question on a worker and filter when the answer is back."""
        query = self._current_nl_query()
        if not query:
            return
        if query in self._nl_cache():
            self._refresh_bookmark_list()
            return
        if getattr(self, "_nl_pending_query", None) == query:
            return
        self._nl_pending_query = query
        self._nl_failure = None
        self._set_status(_("Asking the assistant to read your search…"))
        self.task_runner.run_task(
            "nl-search",
            lambda: self._translate_nl_query(query),
            on_complete=lambda structured: self._finish_nl_search(query, structured, None),
            on_error=lambda exc: self._finish_nl_search(query, None, exc),
        )

    def _translate_nl_query(self, query):
        """Worker thread. A provider error is raised so the user hears about it."""
        from bookmark_organizer_pro.services.nl_query import NLQueryTranslator

        config = getattr(self, "ai_config", None)
        if config is None:
            from bookmark_organizer_pro.ai import AIConfigManager

            config = AIConfigManager()
        return NLQueryTranslator(config).translate(query, raise_errors=True)

    def _finish_nl_search(self, query, structured, error):
        """Tk thread: keep the translation, or remember why there isn't one."""
        if getattr(self, "_nl_pending_query", None) == query:
            self._nl_pending_query = None
        if error is not None:
            log.warning("Assistant search failed: %s", type(error).__name__)
            self._nl_failure = (query, sanitize_processing_error(error))
        else:
            cache = self._nl_cache()
            cache[query] = structured
            cache.move_to_end(query)
            while len(cache) > self.NL_CACHE_SIZE:
                cache.popitem(last=False)
        if getattr(self, "_nl_search_mode", False) and self._current_nl_query() == query:
            self._refresh_bookmark_list()

    def _nl_search_results(self, query, bookmarks):
        """Filter by the cached translation. A refresh never calls the model.

        A failed translation shows the reason and no rows. It used to return
        the whole library, which read as everything matching.
        """
        structured = self._nl_cache().get(query)
        if structured is not None:
            from bookmark_organizer_pro.services.nl_query import execute_query

            self._set_search_validation([])
            return execute_query(structured, bookmarks)
        failure = getattr(self, "_nl_failure", None)
        if failure and failure[0] == query:
            self._set_search_validation([format_message(
                "The assistant couldn't read this search. {error}", error=failure[1],
            )])
            return []
        self._set_search_validation([])
        if getattr(self, "_nl_pending_query", None) == query:
            self._set_status(_("Asking the assistant to read your search…"))
        else:
            self._set_status(_("Press Enter to ask the assistant"))
        return bookmarks

    def _dismiss_filter_hints(self, event=None):
        popup = self.__class__._filter_hint_popup
        if popup is not None:
            try:
                popup.destroy()
            except Exception:
                pass
            self.__class__._filter_hint_popup = None

    def _on_search_change(self, *args):
        """Handle search change with debounce"""
        # Skip if suppressed (programmatic change) or placeholder is showing
        if getattr(self, '_suppress_search_callback', False):
            return

        if not self.search_var:
            return

        val = self.search_var.get()
        # Ignore placeholder text as a real query
        if val == getattr(self, '_search_placeholder', ''):
            if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
                self.clear_search_btn.pack_forget()
            return
        self._show_filter_hints(val)
        self.search_query = val
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
            if val:
                if not self.clear_search_btn.winfo_ismapped():
                    self.clear_search_btn.pack(side=tk.RIGHT, padx=(5, 0), before=self.search_entry)
            else:
                self.clear_search_btn.pack_forget()
        
        # When user types in search, clear quick filter and reset filter buttons
        if self.search_query:
            self.quick_filter = None
            self.active_filter = None
            for name in self.filter_buttons:
                self._set_filter_visual(name, False)
        
        # Cancel any pending refresh
        self._cancel_search_debounce()
        
        # Schedule debounced refresh
        self._search_after = self.root.after(200, self._refresh_bookmark_list)

    def _set_search_validation(self, diagnostics) -> None:
        """Render search diagnostics without broadening the entered query."""
        self._search_diagnostics = list(diagnostics or [])
        theme = get_theme()
        frame = getattr(self, "search_frame", None)
        if frame:
            focused = (
                getattr(self, "search_entry", None) is not None
                and self.search_entry.focus_get() == self.search_entry
            )
            border = (
                theme.accent_error
                if self._search_diagnostics
                else theme.accent_primary if focused else theme.border_muted
            )
            frame.configure(highlightbackground=border)
        if self._search_diagnostics:
            first = self._search_diagnostics[0]
            message = getattr(first, "display", str(first))
            self._set_status(_("Search error: {message}").format(message=message))

    def _set_filter_visual(self, filter_name: str, active: bool, hover: bool = False):
        """Apply one consistent visual state to a quick-filter row."""
        parts = getattr(self, 'filter_button_parts', {}).get(filter_name)
        if not parts:
            return
        theme = get_theme()
        row, name_lbl, count_lbl = parts
        bg = theme.bg_tertiary if active else (theme.bg_hover if hover else theme.bg_dark)
        count_fg = theme.text_primary if active or hover else theme.text_muted
        for widget in (row, name_lbl):
            try:
                widget.configure(bg=bg)
            except Exception:
                pass
        try:
            row.configure(highlightbackground=bg)
            count_lbl.configure(bg=bg, fg=count_fg)
        except Exception:
            pass
        marker = getattr(self, 'filter_markers', {}).get(filter_name)
        if marker is not None:
            try:
                marker.configure(bg=theme.accent_primary if active else bg)
            except tk.TclError:
                pass

    def _refresh_filter_counts(self, library=None):
        """Refresh quick-filter badges so the sidebar feels alive and trustworthy.

        ``library`` lets the caller pass the snapshot it already holds. Taking a
        fresh one here copied the whole library a second time on every refresh.
        """
        if not getattr(self, 'filter_button_parts', None):
            return
        if library is None:
            library = self.bookmark_manager.get_all_bookmarks()
        counts = build_filter_counts(library).as_dict()
        for name, count in counts.items():
            parts = self.filter_button_parts.get(name)
            if parts:
                parts[2].configure(text=format_compact_count(count))

    def _clear_search(self):
        """Clear search bar and show all bookmarks"""
        # Cancel any pending search refresh
        self._cancel_search_debounce()
        
        # Set suppress flag
        self._suppress_search_callback = True
        
        # Clear search entry directly (belt and suspenders)
        if self.search_entry:
            self.search_entry.delete(0, tk.END)
        if self.search_var:
            self.search_var.set("")
        
        # Clear search state
        self.search_query = ""
        self._set_search_validation([])
        self.quick_filter = None
        self.current_category = None
        self.smart_collection = None
        self.active_filter = "All"
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
            self.clear_search_btn.pack_forget()
        
        # Reset filter button highlighting
        for name in self.filter_buttons:
            self._set_filter_visual(name, name == "All")
        
        # Reset suppress flag after a brief delay
        def reset_flag():
            self._suppress_search_callback = False
        self.root.after(50, reset_flag)
        
        self._refresh_bookmark_list()
        self._set_status("Showing all bookmarks")
    
    def _show_only(self, *, query: str = "", collection=None) -> None:
        """Replace everything the main table is filtered by with one search or collection."""
        self.quick_filter = None
        self.active_filter = None
        self.current_category = None
        self.smart_collection = collection
        for name in self.filter_buttons:
            self._set_filter_visual(name, False)
        self._set_search_silent(query)
        self.search_entry.configure(fg=get_theme().text_primary)
        self.search_query = query
        self._refresh_category_list()
        self._refresh_bookmark_list()

    def _filter_by_domain(self, domain: str):
        """Filter bookmarks by domain"""
        # Cancel any pending search refresh
        self._cancel_search_debounce()
        
        # Set suppress flag
        self._suppress_search_callback = True
        
        # Clear quick filter
        self.quick_filter = None
        self.active_filter = None
        self.current_category = None
        self.smart_collection = None
        
        # Update filter buttons
        for name in self.filter_buttons:
            self._set_filter_visual(name, False)
        
        # Set search query directly in entry
        if self.search_entry:
            self.search_entry.delete(0, tk.END)
            self.search_entry.insert(0, f"domain:{domain}")
        if self.search_var:
            self.search_var.set(f"domain:{domain}")
        self.search_query = f"domain:{domain}"
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn and not self.clear_search_btn.winfo_ismapped():
            self.clear_search_btn.pack(side=tk.RIGHT, padx=(5, 0), before=self.search_entry)
        
        # Reset suppress flag after a brief delay
        def reset_flag():
            self._suppress_search_callback = False
        self.root.after(50, reset_flag)
        
        self._refresh_bookmark_list()
        self._set_status(format_message("Filtering by domain: {domain}", domain=domain))
    
    def _select_category(self, category: str):
        """Select category"""
        # Cancel pending search and set suppress flag
        self._cancel_search_debounce()
        self._suppress_search_callback = True
        
        # Clear search bar directly
        if self.search_entry:
            self.search_entry.delete(0, tk.END)
        if self.search_var:
            self.search_var.set("")
        self.search_query = ""
        self.quick_filter = None
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
            self.clear_search_btn.pack_forget()
        
        # Clear quick filter button highlighting
        for name in self.filter_buttons:
            self._set_filter_visual(name, False)
        self.active_filter = None
        
        # Toggle category selection
        self.current_category = category if category != self.current_category else None
        self.smart_collection = None
        self._refresh_category_list()
        self._refresh_bookmark_list()
        
        # Reset suppress flag after a brief delay
        def reset_flag():
            self._suppress_search_callback = False
        self.root.after(50, reset_flag)
        
        if self.current_category:
            self._set_status(format_message("Category: {category}", category=category))
        else:
            self._set_status("Showing all bookmarks")
    
    def _apply_filter(self, filter_name: str):
        """Apply quick filter - clean and direct"""
        # Cancel any pending search refresh first
        self._cancel_search_debounce()
        
        # Set suppress flag
        self._suppress_search_callback = True
        
        # Update active filter tracking
        self.active_filter = filter_name
        
        # Update all button states immediately
        for name in self.filter_buttons:
            self._set_filter_visual(name, name == filter_name)
        
        # Clear the search bar directly
        if self.search_entry:
            self.search_entry.delete(0, tk.END)
        if self.search_var:
            self.search_var.set("")
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
            self.clear_search_btn.pack_forget()
        
        # Set the quick filter type
        if filter_name == "All":
            self.quick_filter = None
        elif filter_name == "Pinned":
            self.quick_filter = "pinned"
        elif filter_name == "Recent":
            self.quick_filter = "recent"
        elif filter_name == "Broken":
            self.quick_filter = "broken"
        elif filter_name == "Untagged":
            self.quick_filter = "untagged"
        elif filter_name == "In Progress":
            self.quick_filter = "in_progress"
        elif filter_name == "Reminders":
            self.quick_filter = "reminders"
        
        # Clear category selection (so All shows ALL bookmarks)
        self.current_category = None
        self.smart_collection = None
        self.search_query = ""
        
        # Reset suppress flag after a brief delay
        def reset_flag():
            self._suppress_search_callback = False
        self.root.after(50, reset_flag)
        
        # Refresh both category list (to clear selection) and bookmark list
        self._refresh_category_list()
        self._refresh_bookmark_list()
        
        # Update status with count
        if filter_name == "All":
            self._set_status("Showing all bookmarks")
        else:
            self._set_status(format_message("Filter: {filter}", filter=filter_name))
    
    def _cancel_search_debounce(self):
        """Cancel any pending search debounce"""
        if hasattr(self, '_search_after') and self._search_after is not None:
            try:
                self.root.after_cancel(self._search_after)
            except (ValueError, tk.TclError):
                pass
            self._search_after = None
    
    def _set_search_silent(self, text: str):
        """Set search bar text without triggering search callback"""
        self._suppress_search_callback = True
        
        # Clear any pending callbacks first
        self._cancel_search_debounce()
        
        if self.search_entry:
            self.search_entry.delete(0, tk.END)
            if text:
                self.search_entry.insert(0, text)
        if hasattr(self, 'clear_search_btn') and self.clear_search_btn:
            if text and not self.clear_search_btn.winfo_ismapped():
                self.clear_search_btn.pack(side=tk.RIGHT, padx=(5, 0), before=self.search_entry)
            elif not text:
                self.clear_search_btn.pack_forget()
        
        # Set StringVar - this will trigger trace but flag is set
        if self.search_var:
            self.search_var.set(text)
        
        # Keep flag set for a brief moment to catch any queued callbacks
        def reset_flag():
            self._suppress_search_callback = False
        self.root.after(50, reset_flag)
