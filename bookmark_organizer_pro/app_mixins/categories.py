"""Category sidebar actions for the desktop app coordinator."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from bookmark_organizer_pro.i18n import _, collation_key, format_message, format_plural
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.ui.foundation import FONTS, format_compact_count, scaled_px, truncate_middle
from bookmark_organizer_pro.ui.tk_interactions import (
    accessible,
    make_keyboard_activatable,
    route_pointer_to_control,
)
from bookmark_organizer_pro.ui.widgets import ModernButton, Tooltip, apply_window_chrome, get_theme
from bookmark_organizer_pro.ui.window_geometry import center_over


class CategoryActionsMixin:
    """Category sidebar rendering and category-management actions."""

    def _refresh_category_list(self):
        """Refresh category list in sidebar with right-click support"""
        if not hasattr(self, 'categories_frame') or not self.categories_frame:
            return
        
        theme = get_theme()
        
        for widget in self.categories_frame.winfo_children():
            widget.destroy()
        
        counts = self.bookmark_manager.get_category_counts()
        categories = sorted(
            set(self.category_manager.get_sorted_categories()) |
            {cat for cat, count in counts.items() if count > 0},
            key=collation_key,
        )
        self.categories_frame.bind("<Button-3>", self._show_add_category_menu)

        total_bookmarks = len(self.bookmark_manager.get_all_bookmarks())
        if total_bookmarks == 0:
            tk.Label(
                self.categories_frame,
                text=_("Categories appear after you import or add bookmarks."),
                bg=theme.bg_dark, fg=theme.text_muted,
                font=FONTS.small(), wraplength=185, justify=tk.LEFT, anchor="w",
            ).pack(fill=tk.X, padx=10, pady=8)
            return

        categories = [cat for cat in categories if counts.get(cat, 0) > 0 or cat == self.current_category]
        if not categories:
            tk.Label(
                self.categories_frame,
                text=_("No active categories yet."),
                bg=theme.bg_dark, fg=theme.text_muted,
                font=FONTS.small(), wraplength=185, justify=tk.LEFT, anchor="w",
            ).pack(fill=tk.X, padx=10, pady=8)
            return
        
        for cat in categories:
            count = counts.get(cat, 0)
            is_selected = (cat == self.current_category)
            bg = theme.bg_tertiary if is_selected else theme.bg_dark

            depth = cat.count(" / ")
            indent = depth * 16
            display_name = cat.rsplit(" / ", 1)[-1] if " / " in cat else cat

            row = tk.Frame(
                self.categories_frame, bg=bg, cursor="hand2",
                highlightthickness=1, highlightbackground=bg,
            )
            row.pack(fill=tk.X, pady=1)
            # Same selection language as the library filters above: a thin
            # accent bar on a neutral fill.
            marker = tk.Frame(
                row, width=3, bg=theme.accent_primary if is_selected else bg,
            )
            marker.pack(side=tk.LEFT, fill=tk.Y)

            name_lbl = tk.Label(
                row, text=truncate_middle(display_name, 20 - depth * 2),
                bg=bg, fg=theme.text_primary if is_selected else theme.text_secondary,
                font=FONTS.body(bold=is_selected), anchor="w",
                padx=4, pady=6, cursor="hand2"
            )
            name_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10 + indent, 0))

            if count > 0:
                count_lbl = tk.Label(
                    row, text=format_compact_count(count),
                    bg=bg, fg=theme.text_primary if is_selected else theme.text_muted,
                    font=FONTS.tiny(bold=True), padx=4, pady=1,
                    cursor="hand2"
                )
                count_lbl.pack(side=tk.RIGHT, padx=(4, 8), pady=6)
            else:
                count_lbl = None

            for w in [row, name_lbl] + ([count_lbl] if count_lbl else []):
                w.bind("<Button-3>", lambda e, c=cat: self._show_category_context_menu(e, c))

            def on_enter(e, r=row, n=name_lbl, cl=count_lbl, c=cat, m=marker):
                if c != self.current_category:
                    for w in [r, n, m] + ([cl] if cl else []):
                        w.configure(bg=theme.bg_hover)
                    r.configure(highlightbackground=theme.bg_hover)
                    n.configure(fg=theme.text_primary)
                    if cl:
                        cl.configure(fg=theme.text_primary)
            def on_leave(e, r=row, n=name_lbl, cl=count_lbl, c=cat, m=marker):
                if c != self.current_category:
                    bg_ = theme.bg_dark
                    for w in [r, n, m]:
                        w.configure(bg=bg_)
                    r.configure(highlightbackground=bg_)
                    n.configure(fg=theme.text_secondary)
                    if cl:
                        cl.configure(bg=bg_, fg=theme.text_muted)

            for w in [row, name_lbl] + ([count_lbl] if count_lbl else []):
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)

            make_keyboard_activatable(
                row,
                lambda c=cat: self._select_category(c),
                accessible_name=_("Show category: {category}").format(category=cat),
            )
            route_pointer_to_control(row, name_lbl, count_lbl)
            row.bind("<FocusIn>", lambda e, r=row, n=name_lbl, cl=count_lbl, c=cat: on_enter(e, r, n, cl, c), add="+")
            row.bind("<FocusOut>", lambda e, r=row, n=name_lbl, cl=count_lbl, c=cat: on_leave(e, r, n, cl, c), add="+")
            Tooltip(row, format_plural(
                "Show {category} ({count} bookmark)",
                "Show {category} ({count} bookmarks)",
                count, category=cat, count=count,
            ))
        
        # Also bind right-click on empty space for "Add Category"
        self.categories_frame.bind("<Button-3>", self._show_add_category_menu)
    
    def _show_category_context_menu(self, event, category: str):
        """Show context menu for category"""
        theme = get_theme()
        
        menu = tk.Menu(self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                      activebackground=theme.bg_hover, activeforeground=theme.text_primary)
        menu.add_command(label=_("Add New Category"), command=self._add_new_category_dialog)
        menu.add_command(label=_("Rename Category"), command=lambda: self._rename_category_dialog(category))
        menu.add_separator()
        menu.add_command(label=_("Delete Category"), command=lambda: self._delete_category_confirm(category))
        self._add_restore_deleted_category_item(menu)

        menu.tk_popup(event.x_root, event.y_root)
    
    def _show_add_category_menu(self, event):
        """Show menu for adding new category"""
        theme = get_theme()
        
        menu = tk.Menu(self.root, tearoff=0, bg=theme.bg_secondary, fg=theme.text_primary,
                      activebackground=theme.bg_hover, activeforeground=theme.text_primary)
        menu.add_command(label=_("Add New Category"), command=self._add_new_category_dialog)
        self._add_restore_deleted_category_item(menu)

        menu.tk_popup(event.x_root, event.y_root)

    def _add_new_category_dialog(self):
        """Show dialog to add new category"""
        theme = get_theme()
        
        dialog = tk.Toplevel(self.root)
        dialog.title(_("Add Category"))
        dialog.configure(bg=theme.bg_primary)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)
        apply_window_chrome(dialog)

        # The dialog takes the size its content asks for, so longer text or a
        # scaled display grows it instead of cutting the buttons off.
        line = scaled_px(dialog, 320)
        tk.Label(
            dialog, text=_("Add category"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.header(bold=True),
            wraplength=line, justify=tk.LEFT,
        ).pack(anchor="w", padx=24, pady=(20, 2))

        tk.Label(
            dialog, text=_("Create a reusable destination for future bookmark organization."),
            bg=theme.bg_primary, fg=theme.text_secondary,
            font=FONTS.small(), wraplength=line, justify=tk.LEFT
        ).pack(anchor="w", padx=24, pady=(0, 10))
        
        entry = accessible(tk.Entry(
            dialog, bg=theme.bg_secondary, fg=theme.text_primary,
            insertbackground=theme.text_primary,
            font=FONTS.body(), relief=tk.FLAT, width=34,
            highlightthickness=1, highlightbackground=theme.border_muted,
            highlightcolor=theme.accent_primary
        ), _("Collection name"))
        entry.pack(anchor="w", padx=24, ipady=6)
        entry.focus_set()
        
        def add():
            name = entry.get().strip()
            if name:
                if self.category_manager.add_category(name):
                    dialog.destroy()
                    self._refresh_category_list()
                    self._set_status(_("Added category: {name}").format(name=name))
                else:
                    messagebox.showerror(
                        _("Category Not Added"),
                        _("Use a unique category name with at least one visible character."),
                        parent=dialog
                    )
            else:
                dialog.destroy()
        
        entry.bind("<Return>", lambda e: add())

        actions = tk.Frame(dialog, bg=theme.bg_primary)
        actions.pack(fill=tk.X, padx=24, pady=(14, 20))
        ModernButton(actions, text=_("Add"), command=add, style="success", padx=20, pady=7).pack(side=tk.RIGHT)
        ModernButton(actions, text=_("Cancel"), command=dialog.destroy, padx=16, pady=7).pack(side=tk.RIGHT, padx=(0, 8))
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        center_over(dialog, self.root)
    
    def _rename_category_everywhere(self, old_name: str, new_name: str) -> tuple[bool, str]:
        """Rename a category with its rules, saved searches and smart collections.

        One undoable step. Returns ``(renamed, reason)``; the reason is empty
        when the failure was already shown.
        """
        from bookmark_organizer_pro.services.category_rename import RenameCategoryCommand
        from bookmark_organizer_pro.services.organization_rules import OrganizationRulesService

        refusal = self.bookmark_manager.category_rename_refusal(old_name, new_name)
        if refusal:
            return False, refusal
        command = RenameCategoryCommand(
            self.bookmark_manager, old_name, new_name,
            rules=lambda: OrganizationRulesService(self.bookmark_manager),
            searches=self._saved_searches,
            collections=self._smart_collections,
        )

        def refresh():
            self._refresh_all()
            self._smart_collections_changed()

        return self._run_undoable(command, command.summary, refresh=refresh), ""

    def _rename_category_dialog(self, old_name: str):
        """Show dialog to rename category"""
        theme = get_theme()
        
        dialog = tk.Toplevel(self.root)
        dialog.title(_("Rename Category"))
        dialog.configure(bg=theme.bg_primary)
        dialog.transient(self.root)
        dialog.grab_set()

        # Sized by its content, like Add Category.
        tk.Label(
            dialog, text=_("New Name:"), bg=theme.bg_primary,
            fg=theme.text_primary, font=FONTS.body(),
            wraplength=scaled_px(dialog, 300), justify=tk.LEFT,
        ).pack(padx=24, pady=(20, 5))

        entry = accessible(tk.Entry(
            dialog, bg=theme.bg_secondary, fg=theme.text_primary,
            font=FONTS.body(), relief=tk.FLAT, width=30
        ), _("New Name:"))
        entry.pack(padx=24, pady=5, ipady=5)
        entry.insert(0, old_name)
        entry.select_range(0, tk.END)
        entry.focus_set()
        
        def rename():
            new_name = entry.get().strip()
            if not new_name or new_name == old_name:
                dialog.destroy()
                return
            renamed, reason = self._rename_category_everywhere(old_name, new_name)
            if not renamed:
                # The dialog stays open so another name can be tried.
                if reason:
                    self._show_toast(reason, "error")
                    self._set_status(reason)
                return
            dialog.destroy()

        entry.bind("<Return>", lambda e: rename())
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

        ModernButton(
            dialog, text=_("Rename"), style="primary",
            font=FONTS.body(), command=rename, padx=20
        ).pack(pady=(10, 16))
        center_over(dialog, self.root)

    def _category_delete_recovery(self):
        from bookmark_organizer_pro.services.category_delete_recovery import CategoryDeleteRecovery

        return CategoryDeleteRecovery(self.category_manager, self.bookmark_manager)

    def _delete_category_confirm(self, category: str):
        """Delete a category immediately (no prompt); its bookmarks move to
        Uncategorized. The recovery record lets the category menu restore it,
        after a restart too."""
        if category == "Uncategorized / Needs Review":
            self._set_status(_("The default review category cannot be deleted."))
            return
        try:
            record = self._category_delete_recovery().delete(category)
        except Exception as exc:
            log.error(f"Category delete failed: {exc}")
            self._show_toast(str(exc), "error")
            self._set_status(str(exc))
            return
        count = len(record["bookmark_ids"])

        self._refresh_category_list()
        self._refresh_bookmark_list()
        if count:
            message = format_plural(
                "Deleted category '{category}' ({count} bookmark → Uncategorized)",
                "Deleted category '{category}' ({count} bookmarks → Uncategorized)",
                count, category=category, count=count,
            )
        else:
            message = format_message("Deleted category '{category}'", category=category)
        self._show_toast(
            format_message(
                "{deleted}. Right-click the category list to restore it.", deleted=message,
            ),
            "info",
        )
        self._set_status(_("Deleted category: {category}").format(category=category))

    def _restore_deleted_category(self):
        """Undo the last category delete from either delete path."""
        try:
            name, restored = self._category_delete_recovery().restore()
        except Exception as exc:
            log.error(f"Category restore failed: {exc}")
            self._show_toast(str(exc), "error")
            self._set_status(str(exc))
            return False
        self._refresh_category_list()
        self._refresh_bookmark_list()
        message = format_plural(
            "Restored '{name}' and {count} bookmark.",
            "Restored '{name}' and {count} bookmarks.",
            restored, name=name, count=restored,
        )
        self._show_toast(message, "success")
        self._set_status(message)
        return True

    def _add_restore_deleted_category_item(self, menu):
        try:
            pending = self._category_delete_recovery().pending()
        except Exception as exc:
            log.warning(f"Could not read the category delete record: {exc}")
            return
        if pending:
            menu.add_separator()
            menu.add_command(
                label=format_message("Restore Deleted Category '{name}'", name=pending["name"]),
                command=self._restore_deleted_category,
            )
