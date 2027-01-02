# Roadmap: Bookmark Organizer Pro

Actionable incomplete work only. Historical and completed material belongs in `CHANGELOG.md`; blocked work remains in `Roadmap_Blocked.md`.

## Research-Driven Additions (2027-01-01)

Line numbers refer to commit `e75f372`. This section was written at `5993be7`, and none of the lines it cites moved between the two. Check a line before relying on it. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file. Evidence for each item is in `RESEARCH.md`.

These hold for every item below, so they aren't repeated in each one. New or changed desktop text goes through `_()` and `format_plural()`, extension text through `extensionMessage()` and `_locales`, and `python -m bookmark_organizer_pro.i18n --check` passes. New controls get a name and role through `accessible()` and pass `scripts/accessibility_contract_smoke.py`. Menus go through `ui/shell_widgets.popup_menu`, so accessible mode keeps them native. Anything the canvas list (`ui/bookmark_list.py`) gains, the accessible table (`SortableTreeview` in `ui/treeview.py`) either gains too or the item says why not. Any README passage that describes the changed behavior is updated in the same change.

### P0

### P1

- [ ] P1: R-376: Start in accessible mode when Windows reports a screen reader
  Why: The accessible table and native menus are the only parts of the app a screen reader can read, and the switch that turns them on sits in a menu it can't.
  Evidence: `ui/treeview.py:430-436` defaults the mode to off. The switch is in the Settings menu (`app_mixins/tools.py:96-98`), which normal mode opens from the themed More menu. NVDA sets the system flag at startup (`nvda.pyw`: `winUser.setSystemScreenReaderFlag(True)`). Microsoft's SystemParametersInfo page says Narrator doesn't set it. TIP 733: the canvas list is never exposed, even on Tk 9.1.
  Touches: `ui/treeview.py` (`accessible_list_mode_enabled`), `ui/shell_widgets.py` (`native_menus_wanted`), a `SPI_GETSCREENREADER` helper beside `ui/system_theme.py`, `app_mixins/tools.py` (the switch records that the user chose), the Accessibility section of `README.md`, tests.
  Acceptance: With the flag on and no choice saved, launch opens the accessible table, native menus and the menu bar, and the status bar says accessible mode is on because a screen reader is running. A saved Off stays off whatever the flag says, and a saved On stays on. Only the Settings switch writes `accessible_bookmark_list` (`save_accessible_list_mode`, `ui/treeview.py:439-441`, from `app_mixins/tools.py:176`; the key at `README.md:1201` sits in an example document), so a missing key means no choice and a saved `false` is a real Off. The preference is settled once at startup for both the table and the menus. A test stubs the flag and covers flag on or off against no key, On and Off. See Open Questions in `RESEARCH.md` for Narrator.
  Complexity: S

- [ ] P1: R-377: Follow Windows contrast themes
  Why: With a Windows contrast theme on, the app keeps its own palette, and the new list paints every color itself, so nothing of the user's theme reaches it.
  Evidence: `ui/system_theme.py:35-44` reads only `AppsUseLightTheme`, and nothing in the app calls `SPI_GETHIGHCONTRAST`. Microsoft's high contrast parameter page says apps should check it "During initialization and when processing WM_SYSCOLORCHANGE messages", and the contrast themes page warns that inner content of selected rows that doesn't invert "can make selected rows unreadable."
  Touches: `ui/theme.py` (`ThemeManager`, which picks the startup theme at `:234` through `darkdetect`; the contrast palette is applied without `set_theme()`, which saves the choice at `:287`, so the user's saved theme survives), a `SPI_GETHIGHCONTRAST` check in `ui/system_theme.py` (its `SystemThemeDetector.start_monitoring` at `:77` has no caller, and its dark or light comparison at `:92` can't see a switch between two contrast themes), `theme_runtime.py` (a palette built at runtime from `GetSysColor`: window, window text, highlight, highlight text, hot light, gray text, button face), `ui/bookmark_list.py` (selected rows draw every line in highlight text), `tests/test_theme_contrast.py`.
  Acceptance: With a contrast theme on at launch, the app uses the palette built from the system colors, and Theme Settings shows it as the active theme with the reason. Changing the Windows theme while the app runs repaints within a few seconds. Selected rows draw the title, site line, tags and pin in highlight text on highlight. Turning the contrast theme off restores the theme the user had picked. Needs live validation under Aquatic and Desert.
  Complexity: M

- [ ] P1: R-378: Build and rebuild the search index from the app
  Why: Six messages send desktop users to a terminal to run `bop embed`, though the app can already rebuild the index itself.
  Evidence: `ui/workflow_detail_panel.py:89`, `:93`, `:97`, `app_mixins/keyword_search_settings.py:40`, `:42`, `ui/full_backup.py:86`. `app_mixins/ai_settings.py:98-128` already rebuilds with `rebuild_with_model` off the UI thread and reports progress in the status bar.
  Touches: those files, a shared build action next to `_switch_search_model` in `app_mixins/ai_settings.py`, the Assistant tools menu, `README.md`, tests.
  Acceptance: Each of those messages sits beside a Build search index button that starts the build with the current search model. Progress shows in the status bar, and related bookmarks fill in when it finishes without a restart. Pressing it again while a build runs says one is already running. The messages stop mentioning the terminal, and the README keeps `bop embed` only in the CLI section.
  Complexity: S

- [ ] P1: R-383: A compact one-line density for the library list
  Why: The redesign's two-line rows show about half as many bookmarks per screen as v6.18.0's one-line table, and scanning a large library is the main job of the list. Anyone upgrading loses that view unless they find accessible mode, so it belongs in the release that ships the redesign. Raindrop's 7.0 beta drew exactly this complaint.
  Evidence: Raindrop's Headlines view is "Text-only, no thumbnails. The fastest way to scan a large number of bookmarks." Karakeep has a `compact` layout, and Pond a Dense preset. The WCAG 2.5.8 understanding page names "a mechanism to control the density of layout" as an accepted approach.
  Touches: `ui/bookmark_list.py` (row height and a one-line draw), `ui/density.py` (`DensityManager` at `:47` already stores `display_density` with Compact, Comfortable and Spacious and notifies listeners, but nothing uses it yet), the More menu, tests. Every width and gap is scaled by `_unit()` (`ui/bookmark_list.py:152`), which is the row height over the design row, so a shorter row would also shrink the columns unless horizontal scale is taken from the font instead. The accessible table is already one line per row.
  Acceptance: A Density choice in the More menu, stored through `DensityManager` and the existing `display_density` key. Compact draws one line per bookmark with the pin, title, site, collection and saved date, and no row or pin target is under 24 px tall. The choice persists, and switching keeps the selection and the scroll position on the focused row.
  Complexity: M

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
  Touches: `ui/shell_widgets.py` (submenus in `StyledDropdownMenu` and `popup_menu`; check items reuse the checked flag R-381 adds), the 12 sites above, tests that fake `tkinter.Menu`.
  Acceptance: In normal mode no `tk.Menu` is posted anywhere in the main window. Submenus open with Right or Enter and close with Left or Escape back to their parent item, and the pointer opens them on hover. Check items, such as Accessible bookmark table, show their state. In accessible mode every one of these menus is still native.
  Complexity: L

- [ ] P2: R-381: A mark on the current choice and focus return in the themed menu
  Why: The Sort and filter menus don't show which choice is active, and closing a themed menu doesn't hand focus back to the button that opened it.
  Evidence: `ui/shell_widgets.py:426-430` binds Escape, Up, Down, Return and KP_Enter, and Up and Down wrap (`_move_selection`, `:445`). The W3C menubar pattern gives Home and End only "If arrow key wrapping is not supported", so the wrap covers them, and says Escape should "return focus to the element or context, e.g., menu button or parent menuitem, from which the menu was opened." Fluent 2: "The radio menu option lets people select one menu item that turns a setting on or off, like sorting a list by one criterion".
  Touches: `ui/shell_widgets.py` (`StyledDropdownMenu`, an optional checked flag on `popup_menu` items), `app_mixins/app_shell.py` (`_show_library_sort_menu` and the Collection, Tags and Status menus), tests.
  Acceptance: The Sort, Collection, Tags and Status menus mark the active choice with a check from the icon font. After Escape or a choice, the button that opened the menu is its window's focus (checked with `focus_lastfor()`, since the smoke windows don't hold system focus).
  Complexity: S

- [ ] P2: R-382: Drag column edges in the library list
  Why: The old table let people widen Title or narrow Tags. The canvas list sets every column from the window width alone.
  Evidence: `ui/bookmark_list.py:161-189` places columns from the fixed `_SAVED_WIDTH`, `_TAGS_WIDTH` and `_COLLECTION_WIDTH`. Saved widths only reach the accessible table (`README.md:734`, `app_mixins/zoom.py:29`). `_restore_table_layout` does hand them to the canvas, which records them in `column()` (`ui/bookmark_list.py:225`) and never draws with them. The tksheet table the redesign removed resized columns by dragging.
  Touches: `ui/bookmark_list.py` (header hit test, drag, `_compute_layout` taking the widths `column()` already stores), `app_mixins/zoom.py` (`_restore_table_layout`, including how the native table's single Collection / Tags column maps onto the canvas's two), `README.md:734`, tests. Build it with R-383, since both change `_compute_layout`.
  Acceptance: The pointer turns into a resize cursor over the edge between two header cells, and dragging resizes those columns. Widths persist across launches for both list modes. Double-clicking an edge resets that column. In a narrow window tags still drop out first, then the collection, and Title never gets narrower than its minimum.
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

## Research-Driven Additions (2027-01-01, second pass)

Line numbers refer to commit `e75f372`. The path convention and the rules for every item at the top of the first section apply here too. R-376 to R-385 above still stand, and the second pass added evidence to R-379 and R-383 in `RESEARCH.md` rather than new items. Evidence for each item is in `RESEARCH.md`.

### P1

- [ ] P1: R-386: Save an offline copy now, from the details panel and the row menu
  Why: A bookmark without an offline copy shows "Not captured" and nothing to do about it. Scheduling it only adds it to a pass that runs once per interval, 24 hours by default, so someone who wants a copy before a page goes away can't get one from the desktop app.
  Evidence: `ui/workflow_detail_panel.py:686-689` returns "Not captured", and the panel's More menu (`:710-720`) offers Open offline copy only once a copy exists. `_schedule_selected_snapshots` (`app_mixins/tools_research.py:18-56`) adds to the schedule, and `services/auto_snapshot.py:271-281` runs a pass, then sleeps `interval_hours`. `bop snapshot` (`cli_commands/reader.py:186`) and the extension's save (`browser-extension/popup.js:121`) capture at once. "Web archives is my primary use case for Raindrop" (Raindrop 7 beta thread). "Is there an offline mode planned? That's one of the features I miss most from Pocket." (HN). Raindrop keeps permanent copies for Pro, and Pinboard charges $44 a year for its archive.
  Touches: `ui/workflow_detail_panel.py` (Save offline copy next to the Offline copy property and in the More menu, Save again once a copy exists), `app_mixins/selection.py` (`_show_context_menu`, for one bookmark or a selection), `services/snapshot.py` (`SnapshotArchiver.snapshot` at `:961`), the failure list the retry path uses (`app_mixins/tools_research.py:160-206`), tests.
  Acceptance: The capture runs off the UI thread with progress in the status bar, and the Offline copy property changes to Available with its type and size without reselecting the bookmark. A selection captures one bookmark at a time and ends with a toast that counts saved and failed. A failure goes into the same failure list as scheduled captures, with its reason. Capturing again keeps the earlier version, as recapture already does (`README.md:1348`).
  Complexity: S

- [ ] P1: R-391: Time the canvas list's drawing in the benchmark gate
  Why: The redesign replaced the table most people see with a canvas that draws every row itself, and no benchmark times that drawing. Speed decides switches ("linkding is just way faster for daily use", r/selfhosted), so a slow paint on a big library would ship unnoticed. It's the only check on the redesign's speed, so it comes before the release that ships it.
  Evidence: the `table_refresh` case (`benchmarks/bench_core.py:385-395`) drives a stand-in native table through `PagedTableMixin` with no Tk root, and `benchmarks/` never imports `ui/bookmark_list.py`. `BookmarkCanvasList` (`ui/bookmark_list.py:51`) shares that mixin, so paging is timed but `_draw_row` (`:813`), `_draw_tags` (`:949`) and the header are not. `_redraw` returns before drawing anything while the canvas is 1 pixel wide or less (`:794`), which is what an unmapped canvas reports, and otherwise draws only the visible rows (`:807`).
  Touches: `benchmarks/bench_core.py` (a `list_paint` case with its budget and growth class beside `table_refresh` at `:72`), `ui/bookmark_list.py` only if the case finds a hot spot.
  Acceptance: The case gives the canvas an explicit size and updates until `winfo_width()` reports it, never on the visible desktop. It loads each benchmark size (`DEFAULT_SIZES`, `:38`, up to 5,000 bookmarks with tags and collections) and times the first full paint, a scroll of one page and a selection change on `time.process_time()`. It fails unless rows and tags were drawn and the scroll changed the visible range. The first paint gets a growth class no worse than `table_refresh`'s `n_log_n`, and the scroll and the selection change are declared `constant`, since they redraw only the visible rows. Each has a budget in the same tables as the other cases and runs wherever the benchmark gate runs.
  Complexity: S

### P2

- [ ] P2: R-387: Flag parked and for-sale domains in the link check
  Why: A lapsed domain that's been parked answers 200 with an ad page, so the link checker counts it as live. Drift detection can't catch it for bookmarks that saved only a title, which covers every browser import.
  Evidence: `link_checker.py:377-392` flags a redirect to the site's front page, a page that reads like an HTTP error (`services/reader_suitability.py:69-72`) or a page that drifted, and `_drifted` gives up when nothing beyond the title was saved (`link_checker.py:143-146`). "pragmatically checking for link rot is nearly impossible (I tried) because all the parked domains respond as a live site" (r/DataHoarder). linkding #68 (broken link checks) has 40 thumbs up. The NDSS 2015 Parking Sensors paper defines a parked domain as one "which has no content other than automatically computed advertising banners and links", and finds that people who land on them "are exposed to malware, inappropriate content, and elaborate scams".
  Touches: `services/reader_suitability.py` (a `parked-domain` label beside `http-error-page`), `link_checker.py` (a `CHANGE_PARKED` reason in `CHANGE_REASONS`, plus a redirect to a different site that's a domain marketplace), `ui/dead_links.py` (`CHANGE_DETAILS` at `:86-90`), `cli_commands/maintenance.py:231`, tests on saved fixture pages.
  Acceptance: A bookmark whose sampled page reads as parked or for sale gets the reason "the domain is parked or for sale" and lists with the changed pages in the dead links window, with the archived copy offered. The signal is for-sale wording in the title or the main text ("this domain is for sale", "domain may be for sale") or a parking service's script host in the sampled HTML, all in one table. The wording obeys the same limits as the other wall labels: a title counts only when little else is left of it (`WALL_RESIDUE_LIMIT`), and page text only when the page is short (`INTERSTITIAL_TEXT_LIMIT`, `services/reader_suitability.py:88-91`). A full article that quotes "this domain is for sale" isn't flagged, and neither is a registrar's blog post about buying domains (fixtures cover both). A redirect to a domain marketplace on another host gets the same reason (a fixture covers it). Tests use saved fixtures and never fetch a live parked page.
  Complexity: S

- [ ] P2: R-388: A Rediscover view in the desktop app
  Why: Saving things and never finding them again was the complaint heard most in this pass (10 of the threads read). The app already builds a digest of forgotten saves, but only `bop digest`, `GET /digest`, the MCP `daily_digest` tool and five picks in the extension's side panel (`browser-extension/sidepanel.js:227`) show it.
  Evidence: `services/digest.py:42-140` builds Reminders due, On this day, This week one year ago, Rediscover, Read later and Stale but loved. No module under `ui/` or `app_mixins/` uses it. `get_random_bookmark` (`managers/bookmarks.py:2184`) has had no caller since v4.4.0, and `README.md:820` now says the desktop lacks this view. "I add bookmarks from my smartphone, but by the next day, I can no longer remember what I've saved." (r/selfhosted, Karakeep 0.35 thread). "So a bookmark manager where I can open it and it shows me a next up to read" (r/selfhosted).
  Touches: the sidebar's Reading group (`app_mixins/app_shell.py:306-330`), a view that lists each digest section with its bookmarks, `services/digest.py`, `README.md:820`, tests.
  Acceptance: A Rediscover row in the Reading group opens the digest with a header per section, and each bookmark in it opens, pins or goes to Read later like any row. A Shuffle button redraws the Rediscover section with bookmarks it didn't just show while there are any (`_rediscover` samples at `services/digest.py:150`, so a library with five or fewer old saves has nothing new to offer, and the button is disabled then). Section titles and descriptions are translated in the window (`services/digest.py:83` builds them as English literals) while `GET /digest` keeps its current output. Empty sections don't show. Nothing runs in the background, and the digest is built when the view opens.
  Complexity: M

- [ ] P2: R-389: Fold nested collections in the sidebar and find one by name
  Why: The sidebar lists every collection that holds a bookmark, one row each, with nested ones only indented. An auto-organized library fills up to 48 built-in categories plus the user's own, so finding one means scrolling.
  Evidence: `app_mixins/categories.py:47-66` draws each collection with `indent=depth * 12` and nothing to fold a parent or filter the list. That depth is counted from " / " in the name (`:49`), which the Firefox and Arc imports write (`importers.py:492`, `importers_extra.py:846`), while `CategoryManager` keeps real parents (`get_children`, `core/category_manager.py:441`, and `get_tree` at `:469`), so a child made with a parent draws flat. A parent with no bookmarks of its own is hidden even when its children have some (`:42`). `README.md:818` lists the 48 categories. "Please bring back collection groups. I have a lot of collections, and I can't find them easily in the new sidebar." (Raindrop 7 beta thread). Raindrop's web changelog: "Double-clicking a collection in the sidebar now expands or collapses its nested collections." Karakeep: "Lists you unfold in the sidebar now stay unfolded after a refresh or a browser restart".
  Touches: `app_mixins/categories.py` (`_refresh_category_list`, built from `get_tree` with path-named imports read as a hierarchy too), the Collections header in `app_mixins/app_shell.py:287-304` (a filter field), the settings store (folded parents), tests.
  Acceptance: A parent shows whenever any collection under it holds a bookmark, and one with children shows a chevron. A test builds a parent and child through `add_category(name, parent=...)` with no " / " in either name. Clicking the chevron, or Left and Right on the focused row, folds and unfolds it, folded parents stay folded across launches, and a folded parent's count includes its children. Once there are more than 15 collections, the Collections header has a filter field: typing narrows the list to matching names and keeps their parents, and Escape clears it. The active collection always stays visible.
  Complexity: M

- [ ] P2: R-390: One switch that turns the Assistant off and hides it
  Why: Some people choose a bookmark manager because it has no AI. This app shows the Assistant menu and its settings to everyone, with no single way to say no.
  Evidence: `app_mixins/ai_menu_data.py:29-51` builds the Assistant menu every time, and no setting hides it. "Is there an option to turn off all the AI?" (r/selfhosted, Karakeep 0.35 thread). "Its simplicity appeals to me; no featured image, no excerpt, no AI." (r/selfhosted). Dia's free plan is "A better browser, without the AI."
  Touches: the settings store, `app_mixins/tools.py` (the switch), `app_mixins/ai_menu_data.py` and every menu that lists Assistant entries, `ui/workflow_detail_panel.py` (Assistant actions), the command palette's four Assistant entries (`app_mixins/command_palette.py:49-52`), `services/ollama_manager.py` (`_check_server` at `:118` asks the Ollama server for its models whenever Assistant Settings opens with Ollama selected, `app_mixins/ai_settings.py:816` and `:826`, outside `ai.py`), `services/rss_feeds.py` (AI tagging mode), `ai.py` (one gate that every provider call passes, so the CLI, REST API and MCP tools obey it too), the AI section of `README.md`, tests.
  Acceptance: Settings has Assistant features, On or Off. Off hides the Assistant menu and its entries in other menus, stops AI tagging for feeds, and makes every provider call and Ollama check refuse before any request (a test stubs the HTTP layer, not the clients, and counts zero requests across the menus, the palette and the settings window). Tags the Assistant already added stay on bookmarks and stay searchable. Local keyword rules, local meaning search and the MCP server don't change, and the switch's help text says so. Existing installs stay On.
  Complexity: M

### P3

- [ ] P3: R-392: Import a Readeck export
  Why: Readeck has no browser bookmarks export. Its only ways out are EPUB and the ZIP from `readeck export` or the profile page, which its docs say "contains all the instance data, including the bookmark contents." The app reads the exports of Pocket, Omnivore, Wallabag, Linkwarden, Karakeep and others, so a Readeck user is the one self-hoster in that group with no way in. Nobody has asked for it yet, which is why the 2026-12-31 pass held it back and why it's P3.
  Evidence: Readeck's `internal/portability/export.go` writes `data.json` plus `bookmarks/<uid>/info.json` for each bookmark and copies the saved page under `bookmarks/<uid>/container/` (`index.html` and `_resources/`). `info.json` is the Go `Bookmark` struct with no JSON tags, so the keys are `URL`, `Title`, `Labels`, `IsArchived`, `IsMarked`, `Note`, `Created`, `ReadProgress` and `Annotations`. Readeck 0.20.0 added "Profile (one user only for now) export and import". `SUPPORTED_MIGRATION_SOURCES` (`services/migration.py:23`) has no Readeck, and the README's import table doesn't list it.
  Touches: `importers_extra.py` (a `ReadeckImporter` modeled on `OmnivoreImporter` at `:448`, which already reads a ZIP with `MAX_ARCHIVE_MEMBER_BYTES` checked on every member, `:33` and `:489-493`), `cli.py:317` and `:330` plus `cli_commands/migration.py:348` (an `import-readeck` command beside `import-omnivore`), `ui/import_center.py:316` (a source card beside Omnivore's) and `app_mixins/import_export.py:508` (its handler), `services/snapshot.py` for the offline copies, the README import table (`README.md:535-540`).
  Acceptance: `bop import-readeck export.zip` and the Import Center card both import a Readeck ZIP. Labels become tags, `IsArchived` and `IsMarked` map to archived and favorite, `Note` to notes and `Created` to the saved date, and `Annotations` are kept as highlights where the app has them. A bookmark whose `container/index.html` is present gets it as its offline copy through the snapshot service (the one R-386 uses), with its `_resources/` images. Every member obeys the same size cap Omnivore's import does, a multi-user export imports only the user the person picks (or the only one), and a test builds a two-bookmark ZIP in the layout `export.go` writes.
  Complexity: M

- [ ] P3: R-393: Show workflow results at once when Windows animations are off
  Why: With "Animation effects" off in Windows, the Assistant's live workflow window still reveals its results one at a time on a timer and animates its progress bar. People turn animations off because motion bothers them, and the drip makes them wait for results that are already in.
  Evidence: `LiveWorkflowDialog` queues each result and reveals one per `reveal_ms` tick while the backlog is small (`ui/live_workflow.py:347-378`), then scrolls the feed to the end (`:397`). AI categorization opens it (`app_mixins/ai_categorization.py:49`). The indeterminate progress bar redraws every 50 ms (`ui/components.py:104-126`). Microsoft's SystemParametersInfo page: `SPI_GETCLIENTAREAANIMATION` "Determines whether animations are enabled or disabled." Nothing in the app reads it.
  Touches: a `SPI_GETCLIENTAREAANIMATION` helper beside the screen reader one R-376 adds, `ui/live_workflow.py` (`_pump`), `ui/components.py` (`_animate_indeterminate`), tests.
  Acceptance: With animations off, each tick reveals everything queued, and the indeterminate bar shows a still, filled track instead of moving. With animations on, nothing changes. A test stubs the setting both ways and counts how many results one tick reveals.
  Complexity: S
