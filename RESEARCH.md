# Research: Bookmark Organizer Pro

Date: 2027-01-01. Replaces all prior research.

Confidence labels: **Verified** means read in the source at commit `5993be7`, or stated by a primary source opened on 2027-01-01. **Reproduced** means a test or probe on this machine showed it. **Likely** follows from the source but wasn't exercised. **Needs live validation** depends on a screen reader, a Windows contrast theme or a real display.

Method note: code was read at `5993be7`, which is v6.18.0 (released 2027-01-01 1:26 AM EST) plus the unreleased main window redesign and the fixes this pass made. Every `path:line` refers to that commit. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file. The last pass ran on 2026-12-31, so this one looked at what the redesign changed and what moved outside in the two days since. Every URL below was opened on 2027-01-01, and GitHub, PyPI and Hacker News times are US Eastern.

## Executive Summary

**Verified.** Bookmark Organizer Pro is a local, single-user Windows bookmark and research manager: a Tkinter desktop app, the `bop` CLI, an MCP server, a loopback REST API and an MV3 extension over one JSON or SQLite library. Main now carries a redesigned window (full-height sidebar, a canvas-drawn two-line list, themed menus) that isn't released yet. The field barely moved in two days. The one new direct competitor, Leaflet (v0.9.1, 2027-01-01), copies the same shape of local app, extension and MCP server. Raindrop now keeps text and semantic search out of its free MCP tier, and this app gives both away.

This pass found the redesign's costs were mostly in accessibility. Tk draws the new list on a canvas that even Tk 9.1 will never expose to a screen reader (TIP 733), and the themed menus replaced the only surfaces Windows could read. Five defects were fixed during the pass (listed under Security, Privacy, and Reliability). What's left is about reaching the people the redesign made it harder for, then giving back the two things the old table did better.

Top opportunities, in order:

1. **R-376** Start in accessible mode when Windows reports a screen reader. NVDA sets the system flag at startup, and right now a blind user can't reach the setting that makes the app readable.
2. **R-377** Follow Windows contrast themes. The app reads only the light and dark flag.
3. **R-378** Build the search index from the app. Six messages tell desktop users to run `bop embed` in a terminal, though the app already rebuilds the index off the UI thread when the search model changes.
4. **R-379** Bulk edit in the details panel when several bookmarks are selected, with Move, tags and Read later.
5. **R-380** and **R-381** Bring the remaining native popups onto the themed menu with submenus, and give that menu Home, End and a radio mark for the current sort.
6. **R-382** Drag column edges to resize them again, which the old table allowed.
7. **R-383** A compact one-line list density.
8. **R-384** and **R-385** Drag bookmarks onto sidebar collections, and follow the Windows text size setting.

## Product Map

### Core workflows

- Import from browsers, services and files (Arc's `StorableSidebar.json` included, `README.md:499`), then triage in the inbox, tag, pin and file into collections.
- Search with the operator syntax (`tag:`, `domain:`, `is:`, `has:`, quoted words, `-` exclusions, `search.py:210-262`), or hybrid search that adds semantic and full-text hits (`services/hybrid_search.py`).
- Read saved pages in Reader View, highlight, annotate and keep snapshots.
- Let tools work on the library through `bop`, MCP (stdio and Streamable HTTP) and the REST API.
- Save from the browser through the extension and its `bop` address-bar keyword (`browser-extension/manifest.json:30`).

### User personas

- A Windows user with thousands of bookmarks from several browsers who wants them cleaned and searchable without a cloud account.
- A researcher who reads and highlights saved pages and asks questions across them.
- A developer who drives the library from an AI client over MCP.
- A screen reader user. The app has an accessible mode for them (`README.md:1411-1418`), but this pass found they can't reach it (R-376).

### Platforms and distribution

- Windows desktop, frozen build plus a source install on Python 3.11 or newer (`pyproject.toml:12`).
- Chromium and Firefox 140+ extension, not yet in either store (`Roadmap_Blocked.md`).

### Key integrations and data flows

- Everything stays on the PC. The extension talks to `127.0.0.1` only, and outside fetches go through one egress guard that refuses non-global addresses (`url_utils.py:53-73`).
- Optional AI providers get bounded page text. Embeddings run locally through fastembed and LanceDB.

## Competitive Landscape

### Leaflet

Tauri app for Windows, macOS, Linux and Android with an MV3 extension and an MCP server, v0.9.1 on 2027-01-01. It's the closest thing to this app's architecture. It does well at trust boundaries: the extension talks to the app "only after you approve that browser in Leaflet," and MCP and the local API are "read-only unless you say otherwise." It also reads PDFs and EPUBs with highlights and imports from Instapaper, Readwise Reader, Diigo, Toby and Omnivore. Learn: the per-browser approval step reads better than pasting a token. Avoid: shipping unsigned, which its README admits.

### Raindrop.io

Has List, Grid, Headlines and Moodboard views per collection. Headlines is "Text-only, no thumbnails. The fastest way to scan a large number of bookmarks." You move a bookmark by dragging it onto a sidebar collection. Its MCP server is limited on the free plan: "text and semantic search are not available." Learn: drag to collection, and a text-only density. Avoid: holding search back from AI clients. This app's MCP server gives them keyword, semantic and hybrid search.

### Karakeep

Grid, list, masonry and compact layouts. v0.33.1 made bulk edit "one hover away," and v0.36.0 added Move to list and kept sidebar folding across sessions. PR #3775 (merged 2027-01-01) hardens MCP client registration against SSRF, and PR #3752 measured whitespace-tolerant highlight anchoring at 99.8%. Learn: keep bulk actions visible. This app already anchors highlights with whitespace tolerance (`services/reader_annotations.py:613`).

### Linkwarden

Card, List and Masonry views. v2.17.0 renders only what's on screen, v2.18.0 (2026-12-22) gives links without a preview a placeholder, and v2.16.0 moved the navbar into the sidebar. Issue #1970 (2026-12-25) reports AI tags losing acronym casing ("REST API" saved as "Rest Api"). This app keeps a tag's casing as given (`tag_suggestions.py:14-15`), so it doesn't share that bug.

### Pond

Local-only ("There's no Pond account and no Pond cloud"), with layout presets that include Dense and a three-way Reduce Motion setting. Learn: density as a named preset. Reduce Motion doesn't carry over, because this app animates almost nothing (Rejected Ideas).

### buku, Shaarli, LinkAce, Hister

buku 5.2 (2027-01-01) added `--dead` link detection and refuses IP-literal fetches by default. Shaarli 0.18.0 added CGNAT space (100.64.0.0/10) to its SSRF block, which this app already refuses through `not ip.is_global` (`url_utils.py:73`, checked with 100.64.0.1). LinkAce 2.7.0 scoped API tokens by ability. Hister 0.23.0 sends "Only unquoted search words" to its embedding service, which led to the hybrid search fix below.

### Linkit and Faved

Linkit (v0.6.5, 2026-12-12, 450 stars) is a Go and Wails desktop bookmark manager with semantic search, summaries and a knowledge graph. Faved (v2.10.2, 2026-12-19, 1,401 stars) stores data locally and sells on "customisable nested tags." This app's `tag:x` already matches `x/child` (`search.py:811-815`), but nothing shows tags as a tree.

### Anybox, GoodLinks, Instapaper, Readwise

Anybox offers cards, list and icons views. GoodLinks 4.2.1 (2026-12-23) sorts by publication date, website and author. Instapaper's latest post (2026-12-02) covers Markdown and plain-text files, and Readwise's changelog last moved on 2026-12-25 with an MCP search fix. None of these change this app's plan.

### Community signal

Arc users can't reach their own bookmarks ("today when I opened Arc I couldn't even access my bookmarks!", Show HN, 2026-12-22), which the shipped Arc import covers. On HN, one person said bookmark management "is too high friction for my brain to willingly engage in it."

## Reported Issues

The tracker has no issues or pull requests, open or closed (checked 2027-01-01). The two Discussions are the maintainer's own and have no replies. The repo has 12 stars, and both forks are 0 commits ahead.

## Security, Privacy, and Reliability

### Fixed during this pass

- **Verified, fixed in `ceb09be`.** The MCP HTTP middleware answered a header mismatch with a plain-text 400 and compared `Mcp-Name` without decoding the spec's `=?base64?...?=` form. The 2026-07-28 Streamable HTTP spec requires a JSON-RPC error with code -32020, and a client that gets any other 400 body is told to "fall back to initialize and continue with the legacy version." Names that aren't plain ASCII were rejected outright.
- **Reproduced, fixed in `42e96e1`.** Hybrid search embedded the raw query, operators included, passed the same string to LanceDB's full-text parser, and fused the hits without checking them. `tag:python docker` returned untagged bookmarks, and `-word` kept nothing out. Only the plain words now reach the meaning search, and every hit must pass the rest of the query.
- **Verified, fixed in `6a4ad1e`.** The Firefox manifest didn't declare `searchTerms`, though the `bop` keyword sends what the user types to the local API. Mozilla counts data "handled outside the add-on or the local browser" as transmission, and the manifest already required `bookmarksInfo` on those grounds.
- **Reproduced, fixed in `05df61b`.** Selected rows in the new list draw muted text, an accent bar and the focus ring on the selection fill. Nord's bar and ring measured 2.74:1 there, under the 3:1 non-text minimum, and the muted site line measured 4.14:1 in Tokyo Night and 4.02:1 in Midnight Blue. The theme contract only checked the page background.
- **Verified, fixed in `de22cf7`.** The redesign dropped the Windows menu bar and moved every menu to a drawn Toplevel. TIP 733 says native menus "already support accessibility" on Windows, and Tk 9.0 exposes nothing else. Accessible mode now keeps native menus and a File, Edit, View, Tools and Help menu bar. Needs live validation with NVDA.
- Also fixed: the quick-start cards' text never reached the translation catalog (`103bc84`), and the accessibility contract smoke failed about one run in five because a locked-foreground window may never hold the system focus (`5993be7`).

### Open risks

- **Verified.** Accessible mode is off by default (`ui/treeview.py:430-436`) and its switch lives in the Settings menu, which normal mode opens from the themed More menu (`app_mixins/tools.py:96-98`). A screen reader can't read that menu, so the person who needs the setting can't find it. Microsoft notes Narrator doesn't set `SPI_SETSCREENREADER`, but NVDA does at startup (`nvda.pyw`, `winUser.setSystemScreenReaderFlag(True)`). R-376.
- **Verified.** `ui/system_theme.py:35-44` reads only `AppsUseLightTheme`. Nothing calls `SPI_GETHIGHCONTRAST` or reacts to `WM_SYSCOLORCHANGE`, which Microsoft says Win32 apps should check "during initialization and when processing WM_SYSCOLORCHANGE messages." The built-in High Contrast theme is a fixed palette, not the user's. R-377.
- **Verified, no action.** Pillow GHSA-rr9w-vmjp-9cg9 (low, 2026-12-21) covers ImageMath divide and modulo in 13.0.0 and older. The app doesn't use ImageMath, and the fixed 13.1.0 isn't on PyPI yet. The December urllib3 advisory is already fixed in the pins.
- **Verified, no action.** OpenAI retires gpt-4o, gpt-4o-mini, gpt-4.1 and gpt-4.1-mini on 2027-01-14. The catalog lists all four with that date and a replacement (`model_catalog.json:7-12`), and AI settings warn before the date (`model_catalog.py:232-238`).

### Recovery and rollback

Nothing new. The 2026-12-31 pass's restore, revision and purge fixes all shipped in v6.18.0.

## Architecture Assessment

- **Verified.** Two list widgets now exist for one job: `ui/bookmark_list.py` (canvas, normal mode) and `SortableTreeview` in `ui/treeview.py` (accessible mode). TIP 733 says "the canvas widget is not exposed as an accessible object except by name," so the Treeview stays the only list a screen reader will ever read, even after Tk 9.1. Both need the same sort, paging and selection behavior, and the shared `PagedTableMixin` carries most of it. Features added to one (R-382's column drag, R-383's density) have to say what the other does.
- **Verified.** Menus come in three kinds: `popup_menu` in `ui/shell_widgets.py` (themed, or native in accessible mode), the 12 direct `tk.Menu` popups (`app_mixins/selection.py:131`, `:168`, `:199`, `:217`, `categories.py:85`, `:99`, `saved_searches.py:83`, `tools.py:70`, `:113`, `:516`, `ai_menu_data.py:33`, `ui/components.py:589`), and the accessible menu bar. R-380 folds the direct popups into `popup_menu`.
- **Verified.** The column layout is fixed per view width (`ui/bookmark_list.py:161-189`). Saved column widths only reach the accessible Treeview (`README.md:734`).
- **Test gap, Verified.** The i18n check passes a string that never went through `_()` (the quick-start cards sat bare until `103bc84`). A check for bare string literals in `tk.Label(text=...)` calls would catch the next one.
- **Dependencies, Verified.** fastembed 0.10.1 (2026-12-30) moves new installs to tokenizers 1.x, which "ignores TOKENIZERS_PARALLELISM and RAYON_NUM_THREADS." The app sets neither, so the upgrade changes nothing. numpy 2.6.0 needs Python 3.12 or newer, so a lock refresh has to keep numpy 2.5 for the 3.11 floor. CPython merged signed Tcl/Tk 9.0.5 into 3.14 on 2026-12-30 (PR #165103), and 3.14.12 is due 2027-02-02, which is what `Roadmap_Blocked.md` R-374 waits on. The tkinter wrapper for Tk 9.1's accessibility API (PR #153247, merged 2026-11-24) is in 3.16 only, and Windows builds on main still pin `tcltk-9.0.5.1` (R-269).

- **Not covered this pass.** Mobile and multi-user stay out by design (the app is single-user Windows, and phone access waits on R-02 and R-03 in `Roadmap_Blocked.md`). Observability got no new findings: the crash log, log panel and status bar paths didn't change in the redesign.

## Rejected Ideas

- Grid, Moodboard or masonry views (Raindrop, Linkwarden, Karakeep). The prior pass rejected Grid view, and the density option (R-383) answers the scanning need without thumbnails.
- Type-ahead by first letter in the list and menus (W3C APG listbox pattern). The app answers only navigation keys by design (`app_mixins/app_shell.py:86-87`), and Search already jumps by title. Native Windows menus in accessible mode do first-letter jumps on their own.
- A Reduce Motion setting (Pond). The app animates one indeterminate progress bar (`ui/components.py:104`) and nothing else, so there's nothing to turn down.
- A pixel baseline in the visual smoke. Font and DPI differences would churn it, and the smoke's layout contracts already catch clipping.
- Driving the extension popup through Chrome's `Extensions.triggerAction` CDP command. It's experimental, and `scripts/extension_e2e_smoke.py` already loads the popup page itself.
- A knowledge graph view (Linkit). Nothing in the field shows people finding bookmarks through graphs, and it would need a second layout engine in Tk.
- An in-app browser (BloodmarQ) or a social bookmark feed (an HN ask on 2026-12-01). Both break the single-user, local design.
- An Arc sidebar importer, whitespace-tolerant highlight anchoring, a CGNAT SSRF block, acronym-safe AI tags, a retiring-model warning and a Certifi source notice. All were suggested by sources or reviewers this pass, and all already exist (see the paths above, plus `scripts/third_party_notices.py:81-87` for the notice).
- Honoring the IETF AI usage preference vocabulary before page text goes to a provider. It's draft -09 (2026-12-14) and no header is settled. Revisit when it's an RFC.
- WebMCP. A W3C Community Group draft (2026-12-29) for pages to offer tools to browser agents. Nothing to build until a browser ships it.

## Sources

### Project

- https://github.com/SysAdminDoc/Bookmark-Organizer-Pro

### Competitors and adjacent projects

- https://raw.githubusercontent.com/VanguardArts/Leaflet/HEAD/README.md
- https://github.com/VanguardArts/Leaflet/releases/tag/v0.9.1
- https://help.raindrop.io/collections
- https://help.raindrop.io/bookmarks
- https://help.raindrop.io/integrations/mcp
- https://api.github.com/repos/karakeep-app/karakeep/releases
- https://github.com/karakeep-app/karakeep/pull/3775
- https://github.com/karakeep-app/karakeep/pull/3752
- https://api.github.com/repos/linkwarden/linkwarden/releases
- https://api.github.com/repos/linkwarden/linkwarden/issues/1970
- https://raw.githubusercontent.com/raphaelsalaja/pond/HEAD/README.md
- https://github.com/raphaelsalaja/pond/wiki/Layouts-and-View-Options
- https://github.com/jarun/buku/releases/tag/v5.2
- https://github.com/shaarli/Shaarli/releases/tag/v0.18.0
- https://github.com/Kovah/LinkAce/releases/tag/v2.7.0
- https://github.com/asciimoo/hister/releases/tag/v0.23.0
- https://api.github.com/repos/blue-idea/linkit
- https://api.github.com/repos/denho/faved
- https://raw.githubusercontent.com/SwonDev/BloodmarQ/HEAD/README.md
- https://anybox.app/
- https://goodlinks.app/
- https://www.zotero.org/blog/zotero-11/

### Community threads

- https://hn.algolia.com/api/v1/items/51010140
- https://hn.algolia.com/api/v1/items/46530296

### Accessibility and platform

- https://core.tcl-lang.org/tips/doc/trunk/tip/733.md
- https://www.tcl-lang.org/software/tcltk/9.1.html
- https://www.tcl-lang.org/software/tcltk/9.0.html
- https://github.com/python/cpython/issues/145578
- https://raw.githubusercontent.com/python/cpython/main/Platforms/Windows/get_externals.bat
- https://github.com/python/cpython/pull/165103
- https://peps.python.org/pep-0826/
- https://raw.githubusercontent.com/python/peps/main/peps/pep-0745.rst
- https://learn.microsoft.com/en-us/windows/win32/winauto/high-contrast-parameter
- https://learn.microsoft.com/en-us/windows/apps/design/accessibility/high-contrast-themes
- https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-systemparametersinfow
- https://learn.microsoft.com/en-us/windows/apps/develop/input/text-scaling
- https://learn.microsoft.com/en-us/uwp/api/windows.ui.viewmanagement.uisettings.textscalefactor
- https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/collection-commanding
- https://fluent2.microsoft.design/components/web/react/core/menu/usage
- https://raw.githubusercontent.com/nvaccess/nvda/master/source/nvda.pyw
- https://raw.githubusercontent.com/nvaccess/nvda/master/source/winUser.py
- https://raw.githubusercontent.com/notepad-plus-plus/notepad-plus-plus/89d99ca709cc0f9bc1092f220bc1841bd4d6d7d3/PowerEditor/src/dpiManagerV2.cpp
- https://www.w3.org/WAI/ARIA/apg/patterns/menubar/
- https://www.w3.org/WAI/ARIA/apg/patterns/menu-button/
- https://www.w3.org/WAI/ARIA/apg/patterns/listbox/
- https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html
- https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html

### Protocols and extension policy

- https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
- https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/
- https://datatracker.ietf.org/doc/draft-ietf-aipref-vocab/
- https://webmachinelearning.github.io/webmcp/
- https://developer.chrome.com/blog/debug-extensions-puppeteer-devtools-agents

### Advisories and dependencies

- https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9
- https://github.com/qdrant/fastembed/releases/tag/v0.10.1
- https://pypi.org/pypi/numpy/2.6.0/json
- https://developers.openai.com/api/docs/deprecations

## Open Questions

- Whether R-376 should also start accessible mode for Narrator, which doesn't set the screen reader flag. Recommend: yes, by also checking for a running `Narrator.exe`, because a Narrator user hits the same locked door and the check costs one process scan at startup. The risk is a sighted user who tried Narrator once and left it running, and a saved Off choice covers them. If you'd rather not scan processes, fall back to the flag alone, which still covers NVDA.
