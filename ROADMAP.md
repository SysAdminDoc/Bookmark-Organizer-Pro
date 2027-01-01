# Roadmap: Bookmark Organizer Pro

Actionable incomplete work only. Historical and completed material belongs in `CHANGELOG.md`; blocked work remains in `Roadmap_Blocked.md`.

## Research-Driven Additions (2027-01-01)

Line numbers refer to commit `5993be7`. Check a line before relying on it. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file. Evidence for each item is in `RESEARCH.md`.

These hold for every item below, so they aren't repeated in each one. New or changed desktop text goes through `_()` and `format_plural()`, extension text through `extensionMessage()` and `_locales`, and `python -m bookmark_organizer_pro.i18n --check` passes. New controls get a name and role through `accessible()` and pass `scripts/accessibility_contract_smoke.py`. Menus go through `ui/shell_widgets.popup_menu`, so accessible mode keeps them native. Anything the canvas list (`ui/bookmark_list.py`) gains, the accessible table (`SortableTreeview` in `ui/treeview.py`) either gains too or the item says why not. Any README passage that describes the changed behavior is updated in the same change.

### P0

### P1

- [ ] P1: R-376: Start in accessible mode when Windows reports a screen reader
  Why: The accessible table and native menus are the only parts of the app a screen reader can read, and the switch that turns them on sits in a menu it can't.
  Evidence: `ui/treeview.py:430-436` defaults the mode to off. The switch is in the Settings menu (`app_mixins/tools.py:96-98`), which normal mode opens from the themed More menu. NVDA sets the system flag at startup (`nvda.pyw`: `winUser.setSystemScreenReaderFlag(True)`). Microsoft's SystemParametersInfo page says Narrator doesn't set it. TIP 733: the canvas list is never exposed, even on Tk 9.1.
  Touches: `ui/treeview.py` (`accessible_list_mode_enabled`), `ui/shell_widgets.py` (`native_menus_wanted`), a `SPI_GETSCREENREADER` helper beside `ui/system_theme.py`, `app_mixins/tools.py` (the switch records that the user chose), the Accessibility section of `README.md`, tests.
  Acceptance: With the flag on and no choice saved, launch opens the accessible table, native menus and the menu bar, and the status bar says accessible mode is on because a screen reader is running. A saved Off stays off whatever the flag says, and a saved On stays on. The default settings file already writes `"accessible_bookmark_list": false` (`README.md:1201`), so the user's choice is stored in a separate key and an untouched `false` counts as no choice. A test stubs the flag and covers flag on or off against no choice, On and Off. See Open Questions in `RESEARCH.md` for Narrator.
  Complexity: S

- [ ] P1: R-377: Follow Windows contrast themes
  Why: With a Windows contrast theme on, the app keeps its own palette, and the new list paints every color itself, so nothing of the user's theme reaches it.
  Evidence: `ui/system_theme.py:35-44` reads only `AppsUseLightTheme`, and nothing in the app calls `SPI_GETHIGHCONTRAST`. Microsoft's high contrast parameter page says apps should check it "During initialization and when processing WM_SYSCOLORCHANGE messages", and the contrast themes page warns that inner content of selected rows that doesn't invert "can make selected rows unreadable."
  Touches: `ui/system_theme.py` (detection, beside the dark mode monitor at `:77-87`), `theme_runtime.py` (a palette built at runtime from `GetSysColor`: window, window text, highlight, highlight text, hot light, gray text, button face), `ui/bookmark_list.py` (selected rows draw every line in highlight text), `tests/test_theme_contrast.py`.
  Acceptance: With a contrast theme on at launch, the app uses the palette built from the system colors, and Theme Settings shows it as the active theme with the reason. Changing the Windows theme while the app runs repaints within a few seconds. Selected rows draw the title, site line, tags and pin in highlight text on highlight. Turning the contrast theme off restores the theme the user had picked. Needs live validation under Aquatic and Desert.
  Complexity: M

- [ ] P1: R-378: Build and rebuild the search index from the app
  Why: Six messages send desktop users to a terminal to run `bop embed`, though the app can already rebuild the index itself.
  Evidence: `ui/workflow_detail_panel.py:89`, `:93`, `:97`, `app_mixins/keyword_search_settings.py:40`, `:42`, `ui/full_backup.py:86`. `app_mixins/ai_settings.py:98-128` already rebuilds with `rebuild_with_model` off the UI thread and reports progress in the status bar.
  Touches: those files, a shared build action next to `_switch_search_model` in `app_mixins/ai_settings.py`, the Assistant tools menu, `README.md`, tests.
  Acceptance: Each of those messages sits beside a Build search index button that starts the build with the current search model. Progress shows in the status bar, and related bookmarks fill in when it finishes without a restart. Pressing it again while a build runs says one is already running. The messages stop mentioning the terminal, and the README keeps `bop embed` only in the CLI section.
  Complexity: S

### P2

- [ ] P2: R-379: Bulk edit in the details panel when several bookmarks are selected
  Why: Selecting two or more bookmarks turns the details panel into "Select a single bookmark to inspect its details", and the selection bar can't move them, add a tag or mark them Read later.
  Evidence: `app_mixins/app_shell.py:859-870`. The selection bar offers Open, Edit, Organize, Pin, Clear tags and Delete (`app_mixins/dashboard.py:146-152`). Karakeep v0.33.1: "Bulk edit is now one hover away". Microsoft's collection commanding guidance: "make all commands for an item available in the item's context menu."
  Touches: `app_mixins/app_shell.py` (`_update_right_rail_selection`), `ui/workflow_detail_panel.py` (a view for several bookmarks), `app_mixins/selection.py` (reuse Send to), the bulk update path in `managers/bookmarks.py`, tests.
  Acceptance: With two or more bookmarks selected, the panel shows the count, the collections they're in and the tags they share, with Move to collection, Add tag, Remove tag, Read later, Pin and Move to Trash. Each action saves once, is one Undo step and ends with a toast that names the count. Selecting one bookmark again brings back the single view.
  Complexity: M

- [ ] P2: R-380: Move the remaining popups onto the themed menu, with submenus
  Why: In dark themes the row context menu, the collection menus and the Settings, Tools and Assistant menus still open as light Windows menus next to the themed ones.
  Evidence: 12 direct `tk.Menu` popups: `app_mixins/selection.py:131`, `:168`, `:199`, `:217`, `app_mixins/categories.py:85`, `:99`, `app_mixins/saved_searches.py:83`, `app_mixins/tools.py:70`, `:113`, `:516`, `app_mixins/ai_menu_data.py:33`, `ui/components.py:589`. `StyledDropdownMenu` (`ui/shell_widgets.py:350`) has no submenus or check items, and the row menu has Sort, Send to and Assistant submenus. The W3C menubar pattern opens a submenu with Right or Enter and puts focus on its first item.
  Touches: `ui/shell_widgets.py` (submenus and check items in `StyledDropdownMenu` and `popup_menu`), the 12 sites above, tests that fake `tkinter.Menu`.
  Acceptance: In normal mode no `tk.Menu` is posted anywhere in the main window. Submenus open with Right or Enter and close with Left or Escape back to their parent item, and the pointer opens them on hover. Check items, such as Accessible bookmark table, show their state. In accessible mode every one of these menus is still native.
  Complexity: L

- [ ] P2: R-381: Home, End, a mark on the current choice and focus return in the themed menu
  Why: The themed menu answers only Up, Down, Enter and Escape, and the Sort and filter menus don't show which choice is active.
  Evidence: `ui/shell_widgets.py:426-430` binds Escape, Up, Down, Return and KP_Enter. W3C menubar pattern: Home "moves focus to the first item," and Escape should "return focus to the element or context, e.g., menu button or parent menuitem, from which the menu was opened." Fluent 2: "The radio menu option lets people select one menu item that turns a setting on or off, like sorting a list by one criterion".
  Touches: `ui/shell_widgets.py` (`StyledDropdownMenu`, an optional checked flag on `popup_menu` items), `app_mixins/app_shell.py` (`_show_library_sort_menu` and the Collection, Tags and Status menus), tests.
  Acceptance: Home and End move to the first and last item. The Sort, Collection, Tags and Status menus mark the active choice with a check from the icon font. After Escape or a choice, the button that opened the menu is its window's focus (checked with `focus_lastfor()`, since the smoke windows don't hold system focus).
  Complexity: S

- [ ] P2: R-382: Drag column edges in the library list
  Why: The old table let people widen Title or narrow Tags. The canvas list sets every column from the window width alone.
  Evidence: `ui/bookmark_list.py:161-189` places columns from the fixed `_SAVED_WIDTH`, `_TAGS_WIDTH` and `_COLLECTION_WIDTH`. Saved widths only reach the accessible table (`README.md:734`, `app_mixins/zoom.py:29`). The tksheet table the redesign removed resized columns by dragging.
  Touches: `ui/bookmark_list.py` (header hit test, drag, `_compute_layout` taking stored widths), `app_mixins/zoom.py` (`_restore_table_layout`), `README.md:734`, tests.
  Acceptance: The pointer turns into a resize cursor over the edge between two header cells, and dragging resizes those columns. Widths persist across launches for both list modes. Double-clicking an edge resets that column. In a narrow window tags still drop out first, then the collection, and Title never gets narrower than its minimum.
  Complexity: M

- [ ] P2: R-383: A compact one-line density for the library list
  Why: Two-line rows show about half as many bookmarks per screen, and scanning a large library is the main job of the list.
  Evidence: Raindrop's Headlines view is "Text-only, no thumbnails. The fastest way to scan a large number of bookmarks." Karakeep has a `compact` layout, and Pond a Dense preset. The WCAG 2.5.8 understanding page names "a mechanism to control the density of layout" as an accepted approach.
  Touches: `ui/bookmark_list.py` (row height and a one-line draw), the settings store, the More menu, tests. The accessible table is already one line per row.
  Acceptance: A Density choice (Comfortable, Compact) in the More menu. Compact draws one line per bookmark with the pin, title, site, collection and saved date, and no row or pin target is under 24 px tall. The choice persists, and switching keeps the selection and the scroll position on the focused row.
  Complexity: M

### P3

- [ ] P3: R-384: Drag bookmarks onto a sidebar collection to move them
  Why: Filing one bookmark takes the context menu and a submenu, while Raindrop moves bookmarks by dragging them onto a collection.
  Evidence: Raindrop: "Drag a bookmark from the list onto a collection in the sidebar." In this app a drag in the list only extends the selection (`ui/bookmark_list.py:623-646`).
  Touches: `ui/bookmark_list.py` (a drag that starts on a selected row becomes a move), the sidebar collection rows in `app_mixins/app_shell.py`, `app_mixins/selection.py` (Send to), tests.
  Acceptance: Dragging selected rows out of the list highlights the collection row under the pointer, and dropping moves them as one Undo step with a toast. A drag that starts on an unselected row still selects a range, and keyboard users keep Send to.
  Complexity: M

- [ ] P3: R-385: Follow the Windows text size setting
  Why: Windows' Make text bigger setting (up to 225%) doesn't reach Tk, so people who need larger text get it everywhere but here.
  Evidence: Microsoft's text scaling page: "DirectWrite, GDI, and XAML SwapChainPanels do not natively support text scaling, while Win32 support is limited to menus, icons, and toolbars." `UISettings.TextScaleFactor` runs from 1 to 2.25. Notepad++ reads it from `HKCU\Software\Microsoft\Accessibility\TextScaleFactor` (`dpiManagerV2.cpp`). Likely only: no Microsoft page documents that registry value. Nothing in this app reads it.
  Touches: `ui/foundation.py` (font sizes), `app_mixins/zoom.py`, tests.
  Acceptance: At 150% text size, app text is 1.5 times its 100% size and row heights follow, while Fluent icon glyphs keep their size, as Microsoft advises ("disable scaling on these characters"). The app's own zoom multiplies on top. Needs live validation at 100%, 150% and 225%.
  Complexity: M
