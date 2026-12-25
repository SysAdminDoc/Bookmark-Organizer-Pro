"""AI title improvement workflow and preview dialog."""

from __future__ import annotations

import json
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import Dict, List, Tuple

from bookmark_organizer_pro.i18n import _, format_message, format_plural

try:
    import requests
except ImportError:  # pragma: no cover - optional runtime dependency
    requests = None

from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.services.ai_audit_log import log_title_improvement
from bookmark_organizer_pro.services.ai_snapshot import create_snapshot, record_snapshot_result
from bookmark_organizer_pro.services.ai_operation import (
    AIBudgetExceeded,
    AIOperation,
    AIOperationCancelled,
    call_ai,
)
from bookmark_organizer_pro.ui.foundation import FONTS
from bookmark_organizer_pro.ui.live_workflow import LiveWorkflowDialog
from bookmark_organizer_pro.ui.widgets import ModernButton, apply_window_chrome, get_theme
from bookmark_organizer_pro.ui.tk_interactions import accessible
from bookmark_organizer_pro.ui.window_geometry import apply_screen_aware_geometry
from bookmark_organizer_pro.ui.workspace_widgets import wrap_to_width


class AiTitleImprovementMixin:
    """AI title suggestion and preview workflow."""

    def _ai_improve_titles(self):
        """AI improve bookmark titles to be more descriptive"""
        if not self._ensure_ai_ready("AI title improvements"):
            return
        
        bookmarks = self._get_selected_bookmarks_for_action(
            "Select Bookmarks",
            "Select one or more bookmarks, then ask AI to suggest cleaner titles."
        )
        if not bookmarks:
            return
        
        if len(bookmarks) > 20 and hasattr(self, "_show_toast"):
            self._show_toast("Title suggestions started; you will preview changes before applying", "info")
        
        self._set_status("Improving bookmark titles with AI…")

        client = self._get_ai_client()
        if not client:
            self._show_ai_client_error("AI title improvements")
            return

        bm_list = []
        for bm in bookmarks[:30]:
            bm_list.append({"url": bm.url, "current_title": bm.title, "domain": bm.domain})

        prompt = f"""Analyze these bookmarks and suggest better, more descriptive titles.
The new titles should be:
- Clear and descriptive (explain what the page is about)
- Concise (under 60 characters ideally)
- Remove unnecessary prefixes like "Home |" or "Welcome to"
- Remove trailing site names if redundant with domain
- Fix capitalization issues
- Keep technical terms accurate

Bookmarks:
{json.dumps(bm_list, indent=2)}

Respond with ONLY valid JSON in this exact format:
{{"titles": [{{"url": "https://example.com", "new_title": "Improved Title Here"}}]}}"""

        live_dialog = LiveWorkflowDialog(
            self.root,
            title=_("AI Title Suggestions"),
            total=1,
            width=680,
            height=360,
        )

        def _worker():
            operation = AIOperation(
                "title_improvement",
                token=live_dialog.cancel_token,
                backend=str(self.ai_config.get_provider() or ""),
            )
            try:
                with operation:
                    operation.check()
                    text = call_ai(
                        client.complete,
                        prompt,
                        system="You improve bookmark titles to be more descriptive and useful. Respond only with valid JSON.",
                        max_tokens=2048,
                        temperature=0.3,
                        operation=operation,
                    )
                    operation.check()
                self._post_to_ui(lambda: _on_done(text, None))
            except AIOperationCancelled:
                self._post_to_ui(lambda: _on_done(None, AIOperationCancelled("cancelled")))
            except AIBudgetExceeded as exc:
                self._post_to_ui(lambda error=exc: _on_done(None, error))
            except Exception as exc:
                self._post_to_ui(lambda error=exc: _on_done(None, error))

        def _on_done(text, error):
            live_dialog.close()
            if error:
                if isinstance(error, AIOperationCancelled):
                    self._set_status(_("Title suggestions stopped; no changes were applied"))
                    return
                log.warning("AI title improvement failed", exc_info=True)
                messagebox.showerror(_("Title Improvement Failed"), format_message('AI title suggestions could not be completed.\n\n{value_0}', value_0=str(error)[:240]), parent=self.root)
                self._set_status("Title improvement failed")
                return
            json_text = self._extract_json_object_text(text)
            if json_text:
                data = json.loads(json_text)
                titles = data.get("titles", [])
                self._show_title_preview(bookmarks, titles)
            else:
                messagebox.showerror(_("AI Response Not Applied"), _("The AI response was not valid JSON, so no bookmark titles were changed."), parent=self.root)
                self._set_status("Title suggestions could not be applied")

        live_dialog.run(_worker)
    
    def _show_title_preview(self, bookmarks: List[Bookmark], titles: List[Dict]):
        """Show preview of title changes before applying"""
        theme = get_theme()
        
        # Create title mapping
        title_map = {t["url"]: t["new_title"] for t in titles}
        
        # Find bookmarks with actual changes
        changes = []
        for bm in bookmarks:
            new_title = title_map.get(bm.url)
            if new_title and new_title != bm.title:
                changes.append((bm, new_title))
        
        if not changes:
            self._show_toast(_("The assistant had no better titles for the selected bookmarks"), "info")
            return
        
        # Create preview dialog
        dialog = tk.Toplevel(self.root)
        dialog.title(_("Preview Title Changes"))
        dialog.configure(bg=theme.bg_primary)
        # Sized for the display, so the buttons keep their room at 125% and up.
        apply_screen_aware_geometry(dialog, 700, 500)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.focus_set()
        apply_window_chrome(dialog)

        # Header
        header = tk.Frame(dialog, bg=theme.bg_secondary, padx=20, pady=15)
        header.pack(fill=tk.X)

        wrap_to_width(tk.Label(
            header, text=_("Preview title changes"), bg=theme.bg_secondary,
            fg=theme.text_primary, font=FONTS.title(bold=True)
        )).pack(fill=tk.X)
        wrap_to_width(tk.Label(
            header,
            text=format_plural(
                'Review {count} suggested title update before applying it.',
                'Review {count} suggested title updates before applying them.',
                len(changes),
                count=len(changes),
            ),
            bg=theme.bg_secondary, fg=theme.text_secondary,
            font=FONTS.small(),
        )).pack(fill=tk.X, pady=(4, 0))

        # Buttons go in before the list, so a long list cannot push them off.
        btn_frame = tk.Frame(dialog, bg=theme.bg_secondary, pady=15)
        btn_frame.pack(fill=tk.X, side=tk.BOTTOM)

        # Scrollable list of changes
        canvas = tk.Canvas(dialog, bg=theme.bg_primary, highlightthickness=0, width=1)
        scrollbar = ttk.Scrollbar(dialog, orient="vertical", command=canvas.yview)
        scroll_frame = tk.Frame(canvas, bg=theme.bg_primary)

        scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        list_window = canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
        # The list follows the canvas width, so the titles wrap inside it.
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(list_window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=20, pady=10)
        
        # Track which changes to apply
        check_vars = []
        
        for bm, new_title in changes:
            frame = tk.Frame(scroll_frame, bg=theme.bg_tertiary, padx=10, pady=8)
            frame.pack(fill=tk.X, pady=3, padx=5)
            
            var = tk.BooleanVar(value=True)
            check_vars.append((bm, new_title, var))
            
            cb = accessible(ttk.Checkbutton(frame, variable=var), new_title)
            cb.pack(side=tk.LEFT, padx=(0, 10))
            
            text_frame = tk.Frame(frame, bg=theme.bg_tertiary)
            text_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)
            
            # Domain
            tk.Label(text_frame, text=bm.domain, bg=theme.bg_tertiary,
                    fg=theme.text_muted, font=FONTS.tiny()).pack(anchor="w")

            # Old title
            wrap_to_width(tk.Label(
                text_frame, text=format_message('Current: {value_0}', value_0=bm.title[:90]), bg=theme.bg_tertiary,
                fg=theme.text_secondary, font=FONTS.small(),
            )).pack(fill=tk.X)

            # New title
            wrap_to_width(tk.Label(
                text_frame, text=format_message('Suggested: {value_0}', value_0=new_title[:90]), bg=theme.bg_tertiary,
                fg=theme.accent_success, font=FONTS.small(bold=True),
            )).pack(fill=tk.X, pady=(2, 0))

        def apply_changes():
            applied = self._apply_title_changes(
                [(bm, new_title) for bm, new_title, var in check_vars if var.get()]
            )
            self._refresh_bookmark_list()
            dialog.destroy()
            
            self._show_toast(format_plural(
                'Updated {count} bookmark title.',
                'Updated {count} bookmark titles.',
                applied,
                count=applied,
            ), "success")
            self._set_status(format_plural(
                "Updated {count} title", "Updated {count} titles", applied, count=applied,
            ))
        
        def select_all():
            for _old_title, _new_title, var in check_vars:
                var.set(True)
        
        def select_none():
            for _old_title, _new_title, var in check_vars:
                var.set(False)
        
        ModernButton(btn_frame, text=_("Select all"), command=select_all, padx=12, pady=6).pack(side=tk.LEFT, padx=(20, 8))
        ModernButton(btn_frame, text=_("Select none"), command=select_none, padx=12, pady=6).pack(side=tk.LEFT)
        ModernButton(btn_frame, text=_("Apply selected"), command=apply_changes, style="success", padx=20, pady=8).pack(side=tk.RIGHT, padx=20)
        ModernButton(btn_frame, text=_("Cancel"), command=dialog.destroy, padx=16, pady=8).pack(side=tk.RIGHT)
        dialog.bind("<Escape>", lambda e: dialog.destroy())

    def _apply_title_changes(self, changes: List[Tuple[Bookmark, str]]) -> int:
        """Write the accepted titles in one save, with an undo snapshot first."""
        if not changes:
            return 0
        touched = [bm for bm, _new_title in changes]
        snap_id = None
        # Undo Last Assistant Action has to reach this change, not the run before it.
        try:
            snap_id = create_snapshot("ai_titles", touched)
        except Exception as snap_err:
            log.warning(f"AI snapshot failed (continuing): {snap_err}")
        provider = self.ai_config.get_provider()
        model = self.ai_config.get_model()
        for bm, new_title in changes:
            old_title = bm.title
            bm.title = new_title
            bm.modified_at = datetime.now().isoformat()
            log_title_improvement(
                provider=provider, model=model,
                bookmark_id=bm.id, url=bm.url,
                old_title=old_title, new_title=new_title,
                applied=True,
            )
        self.bookmark_manager.save_bookmarks()
        if snap_id:
            record_snapshot_result(snap_id, touched)
        return len(changes)
