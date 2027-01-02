# Research: Bookmark Organizer Pro

Date: 2027-01-01, second pass. Replaces all prior research, including the first pass of the same day. Its findings that still hold are carried here.

Confidence labels: **Verified** means read in the source at commit `e75f372`, or stated by a primary source opened on 2027-01-01. **Reproduced** means a test or probe on this machine showed it. **Likely** follows from the source but wasn't exercised. **Needs live validation** depends on a screen reader, a Windows contrast theme or a real display.

Method note: code was read at `e75f372`, which is v6.18.0 (released 2027-01-01 1:26 AM EST) plus the unreleased main window redesign and the fixes both passes made. Every `path:line` refers to that commit. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file. The first pass looked at what the redesign changed. This one went wide: 48 community threads and issues, about 50 competitor and adjacent products, rival pricing pages, and the platform and dependency changes that touch the pins. Every URL below was opened on 2027-01-01 (Anubis's strings on 2027-01-02), and GitHub, PyPI and Hacker News times are US Eastern.

## Executive Summary

**Verified.** Bookmark Organizer Pro is a local, single-user Windows bookmark and research manager: a Tkinter desktop app, the `bop` CLI, an MCP server, a loopback REST API and an MV3 extension over one JSON or SQLite library. Main carries a redesigned window (full-height sidebar, a canvas-drawn two-line list, themed menus) that isn't released yet.

The field's loudest complaints are about trust and recall. People lose years of saves when a service shuts down (Pocket) or find their "permanent" copies are only permanent while they pay (Raindrop). And they save things they never find again, which came up as often as the shutdowns did. The rivals that answer those well charge for it. Raindrop Pro holds its broken link finder, full-text search and permanent copies, and Pinboard charges $44 a year for its archive. This app already gives all of that away locally. What it lacks is a few last steps: capturing a page on demand, spotting links that died into parked domains, and putting its existing digest of forgotten saves in the desktop window.

The first pass found the redesign's costs were mostly in accessibility, and those items (R-376 to R-385) still lead. This pass fixed eight defects (Security, Privacy, and Reliability) and added R-386 to R-393.

Top opportunities, in order:

1. **R-376** Start in accessible mode when Windows reports a screen reader. NVDA sets the system flag at startup, and right now a blind user can't reach the setting that makes the app readable.
2. **R-391** and **R-383** Time the canvas list's drawing in the benchmark gate, and give back a one-line density. Both belong in the release that ships the redesign: the benchmark only times a stand-in table today, and the new two-line rows show about half as many bookmarks as v6.18.0's table did. Raindrop's 7.0 beta drew density complaints this pass.
3. **R-386** Save an offline copy now, from the details panel and the row menu. The desktop app captures only on a schedule (once a day by default) or when it retries a failure. Fewer people raised offline copies (4 threads) than recall (10), but this is a small change that ends a dead end every uncaptured bookmark shows.
4. **R-377** Follow Windows contrast themes. The app reads only the light and dark flag.
5. **R-378** Build the search index from the app instead of sending people to `bop embed`.
6. **R-387** Flag parked and for-sale domains, which answer 200 and pass the link check today.
7. **R-388** A Rediscover view in the desktop app for the digest that only the CLI, REST API, MCP and the extension's side panel show now.
8. **R-379** Bulk edit in the details panel. Karakeep users missed bulk move when its button went away.
9. **R-389** and **R-390** Fold and filter collections in the sidebar (built from the real parent links, which the sidebar ignores today), and one switch that turns the Assistant off.
10. **R-380** to **R-385** The remaining menu, column, drag and text size work from the first pass, then **R-392**, an importer for Readeck's export file, and **R-393**, following Windows' animation setting in the one window that animates.

## Product Map

### Core workflows

- Import from browsers, services and files (Arc's `StorableSidebar.json` included, `README.md:499`), then triage in the inbox, tag, pin and file into collections. Pocket's CSV export now imports too (fixed this pass).
- Search with the operator syntax (`tag:`, `domain:`, `is:`, `has:`, `after:`, `before:`, quoted words, `-` exclusions, `search.py:210-262`), or hybrid search that adds semantic and full-text hits (`services/hybrid_search.py`).
- Read saved pages in Reader View, read them aloud (`services/speech.py`), highlight, annotate and keep offline copies.
- Come back to things through reminders (`README.md:808`), the highlight review and the digest (`services/digest.py`), which only the CLI, REST API and MCP show today (R-388).
- Let tools work on the library through `bop`, MCP (stdio and Streamable HTTP) and the REST API.
- Save from the browser through the extension, which captures the rendered page (`browser-extension/popup.js:121`), imports Chrome's Reading List (`browser-extension/sidepanel.js:544-588`) and answers the `bop` address-bar keyword (`browser-extension/manifest.json:30`).

### User personas

- A Windows user with thousands of bookmarks from several browsers who wants them cleaned and searchable without a cloud account. The r/chrome user with "upwards of 186K bookmarks" is the far end of this.
- Someone leaving a service that shut down or changed (Pocket, Omnivore's cloud, Raindrop's 7.0 redesign) who wants their whole archive, copies included, on their own PC.
- A researcher who reads and highlights saved pages and asks questions across them.
- A developer who drives the library from an AI client over MCP.
- A screen reader user. The app has an accessible mode for them (`README.md:1411-1418`), but the first pass found they can't reach it (R-376).
- Someone who wants no AI at all. The app works without a provider, but nothing lets them hide the Assistant (R-390).

### Platforms and distribution

- Windows desktop, frozen build plus a source install on Python 3.11 or newer (`pyproject.toml:12`).
- Chromium and Firefox 140+ extension, not yet in either store (`Roadmap_Blocked.md`).

### Key integrations and data flows

- Everything stays on the PC. The extension talks to `127.0.0.1` only (`browser-extension/manifest.firefox.json:52-55`), and outside fetches go through one egress guard that refuses non-global addresses (`url_utils.py:53-73`).
- Optional AI providers get bounded page text. Embeddings run locally through fastembed and LanceDB.

## Competitive Landscape

### Pricing: what rivals charge for

This is where the app's local, free model stands out most. Everything in the right column of this list is free here.

- **Raindrop.io Pro** lists the "Duplicate and broken links finder", full-text search and "permanent copies of your bookmarks". Its free MCP tier leaves out text and semantic search (first pass).
- **Pinboard** charges "an annual fee of $44" for its archiving service, and its tour says "The site will also show you which of your bookmarks have dead links".
- **Readwise** is $9.99 a month, billed yearly, for Reader, Highlights and Books, with agent access to the library.
- **Instapaper Premium** keeps "a permanent copy of your articles" and lifts the free plan's "5-note monthly limit".
- **mymind** is $129 a year. **Heptabase** starts at "$8.99/ month". **Capacities** is "$9.99/month Billed yearly, in USD" and lists "Smart search by type, tag, or meaning" and AI chat connectors. **Recall** connects its library to AI tools "with API and MCP".
- **Anybox**'s free tier saves "50 links in total", and a lifetime license costs $39.99. **GoodLinks** is "Buy once, use forever with one year of feature upgrades."
- **Dia**'s free plan is "A better browser, without the AI.", next to $10 and $100 monthly AI plans. That's a price point on the no-AI pitch (R-390).

### Leaflet

Tauri app for Windows, macOS, Linux and Android with an MV3 extension and an MCP server. v0.9.2 shipped at 6:45 PM EST on 2027-01-01, two releases in one day, and its Android build now installs updates by itself. It's the closest thing to this app's architecture. It does well at trust boundaries: the extension talks to the app "only after you approve that browser in Leaflet," and MCP and the local API are "read-only unless you say otherwise." Learn: the per-browser approval step reads better than pasting a token, though it doesn't earn a place here (Rejected Ideas). Avoid: shipping unsigned, which its README admits.

### Raindrop.io

Has List, Grid, Headlines and Moodboard views per collection, and you move a bookmark by dragging it onto a sidebar collection (first pass). Its 7.0 beta thread (r/raindropio) is the best evidence this pass found for the density and sidebar items. One user wrote "Information density has become lower, and it upsets me." Another said the "trend toward making everything oversized and heavily padded" makes it "difficult to use on smaller displays," and a third asked "Please bring back collection groups. I have a lot of collections, and I can't find them easily in the new sidebar." The same thread says "Web archives is my primary use case for Raindrop," and another thread complains "I only have access to my 'permanent copy' as long as I'm paying the subscription." Learn: density and collection grouping (R-383, R-389). The thread also says the redesign's Lighthouse accessibility score "went from 71 to 95," so it fixed some things. Avoid: holding archives hostage to a subscription.

### Karakeep

Grid, list, masonry and compact layouts. v0.33.1 made bulk edit "one hover away," and a later release keeps sidebar folds open "after a refresh or a browser restart" (first pass). In its 0.35 thread a user found "I can't bulk move in one version," and the developer answered "I restored the button in this release." The same thread asked "Is there an option to turn off all the AI?" An r/selfhosted thread on its auto-tagging shows tag sprawl ("Artificial intelligence AI Tools Ai Agent Technology") and asks for "I rather be in charge of naming my own labels and have the AI decide when to use it," which is this app's default (`ai.py:247`, `:448`). Learn: keep bulk actions visible (R-379), and offer an AI off switch (R-390).

### Linkwarden, linkding and Readeck

Their trackers show what self-hosters ask for. Linkwarden #587 (export that another system can import) has 52 thumbs up, #499 (read state) 32 and #1572 (MCP) 16. linkding #68 (broken link checks) has 40 and #1362 (MCP) 13. Readeck #424 is the epic for feed subscriptions. This app ships all of those (HTML, XBEL, JSON, CSV and Markdown export, Read and Unread, MCP, RSS ingest in `services/rss_feeds.py`). linkding #68's demand also backs R-387. Linkwarden #1368, a screen reader user asking about accessibility plans, was closed as not planned. #1963 reports an icon-only button with no accessible name. Readeck has no browser bookmarks export, only EPUB and a ZIP its docs say "contains all the instance data, including the bookmark contents", and 0.20.0 added "Profile (one user only for now) export and import" so users can make one without the server command. This app can't read that ZIP. Nobody has asked for an importer, so R-392 is P3.

### Pocket, Omnivore and the shutdown crowd

Pocket's shutdown still drives people around. "I came to Raindrop when Pocket shuts down. And then I realized I lost mostly all of my bookmarks in Pocket... 5+ years of worth." One YSK commenter put it as "It's like bookmarks but someone else can delete them?" Omnivore is now "a completely Self-Hosted application" after its cloud closed. Shiori 1.8.0 fixed its parser for Pocket's newer CSV layout (`title,url,time_added,tags,status`, where the older one had a `cursor` column), which is what this app's Pocket importer was missing (fixed this pass).

### Shiori, nb, bkmr and other local tools

Shiori (v1.8.0) makes "an offline archive of the webpage" by default. nb keeps "local full-text search of cached page content with regular expression support". bkmr is "Agent-friendly" with "JSON output, non-interactive mode" and runs "database, embeddings, and search" offline, which is this app's pitch in a CLI. Capd answers questions "with clickable citations to the captures behind each claim", and re-capturing an item "updates the existing entry instead of creating a duplicate". Hoardy-Web captures browsing "passively". Tab Stash saves "batches of tabs as bookmarks". bkmr and nb are the closest to this app's local, scriptable design, and both are terminal tools.

### StashDock, OmniBox, Memex and Matter

StashDock opens its library in an AI app's sidebar with "Add to chat". OmniBox added "Local Execution". Memex offers "Custom auto-tagging" from a description, which this app already covers with tag instructions (`ai.py:673-680`). Matter gives "agents access to your library with our API and CLI" and advertises "Award-winning text-to-speech". This app reads aloud with Windows voices already.

### Others checked

- **buku, Shaarli, LinkAce, Hister.** buku 5.2 added `--dead` link detection. Shaarli 0.18.1 fixed session handling after a password change (GHSA-9w53-9vq8-6ffr), and 0.18.0 added CGNAT space to its SSRF block, which this app already refuses (`url_utils.py:73`). LinkAce 2.7.0 scoped API tokens. Hister's "Only unquoted search words" note led to the first pass's hybrid search fix.
- **Linkit and Faved** (first pass): a Go desktop manager with a knowledge graph, and "customisable nested tags."
- **Pond** (first pass): local only, with a Dense layout preset.
- **floccus** 5.15.0 syncs tags over Google Drive, Dropbox, WebDAV and Git. **Konode** writes to "storage you already own". **Betula** 1.9.1 hid followers, which "breaks the Betula social graph services". **Servas** fixed a bug where "Logged-in users could rename or delete other users' tags". **Nextcloud Bookmarks** 17.0.3 finds "a bookmark by URL without walking the whole tree". None changes this app's single-user plan.
- **SingleFile** 1.52.0 uploads saved pages to MCP servers through `get_file_info` and `write_file`, the filesystem server's tools (Rejected Ideas).
- **Zotero 11** (2026-12-21) takes conditions typed into the search bar with "Date and count ranges". This app's `after:` and `before:` cover the date case.
- **Browsers.** Firefox 162 "can now import data from the Arc browser". Edge 153 removed Collections ("this policy is obsolete because the Collections feature was removed"). Chrome manages its reading list from the side panel. Arc users and Edge Collections users both need somewhere to go, and this app imports both already (Arc's sidebar file, and Edge's `collectionsSQLite` at `importers.py:736`).

### Community signal

The community lane counted these themes across the 48 threads and issues it read:

1. **Saving and never finding it again (10).** "The annoying part isn't saving something. It's finding it again weeks or months later." (r/mcp). "I tend to treat bookmarks as a write once read never datastore." (HN). "Every tool I try follows the same arc: excitement → discipline → abandonment." (r/PKMS, 4,200 bookmarks). R-388.
2. **Shutdowns and exports that lose things (10).** "when I export my bookmarks, it messes everything up without folders or tags." "I shouldn't have to hunt for scripts to get a backup that includes their web archives." This app's recovery bundles carry snapshots and annotations (`README.md:1376-1392`).
3. **Link rot (7).** "pragmatically checking for link rot is nearly impossible (I tried) because all the parked domains respond as a live site" and "Modern (garbage) websites load everything through JavaScript, so wget then downloads an empty website" (r/DataHoarder). Pew: "Some 38% of webpages that existed in 2013 are not available today". R-387. The extension already captures the rendered page, which answers the JavaScript half.
4. **Too heavy or too busy (7).** The Raindrop 7.0 quotes above, "linkding is just way faster for daily use," and "I do also much prefer a list-based UI rather than the grids of Linkwarden and Karakeep." R-383.
5. **AI they can't turn off, and AI tag sprawl (6).** The Karakeep quotes above, and "Its simplicity appeals to me; no featured image, no excerpt, no AI." On Lobsters, "Catering for 'AI agents' with an MCP interface was the straw that made me uninstall." This app's MCP server runs only when an AI client's config starts it (`README.md:25-38`). R-390.
6. **Weak search (5).** "you can't search for a substring in the URL" and "Case insensitive should be standard." (Raindrop). This app matches URL substrings without case (`search.py:1026`).
7. **Offline copies (4).** "Is there an offline mode planned? That's one of the features I miss most from Pocket." (HN). R-386.
8. **Neglected browser bookmarks (4).** "The current bookmark UI and features are still kind of trapped in the 1990s." (r/firefox).
9. **Read state (4).** Linkwarden #499: "Difficult to know which links have been read and which not." This app shows Read and Unread (`ui/workflow_detail_panel.py:682-683`).

Reddit's accessibility communities had nothing on bookmark managers (r/Blind showed three posts, none relevant), so the accessibility evidence is the Linkwarden issues above plus the first pass's platform sources.

## Reported Issues

The tracker has no issues or pull requests, open or closed (checked 2027-01-01). The repo has 12 stars and 2 forks, and Discussions are on.

## Security, Privacy, and Reliability

### Fixed during this pass

- **Reproduced, fixed in `84aae59`.** Pocket's CSV export didn't import. `PocketExportImporter` read HTML and JSON only, and the mapped CSV importer didn't know `time_added` or `|`-separated tags. Both layouts now import with their tags and dates, the file picker offers `.csv`, and the README's import table says so. Shiori's PR #1112 (merged 2025-06-27) is the source for both headers.
- **Reproduced, fixed in `84aae59`.** The Import Center's source cards (description, formats, privacy note, duplicate policy, summary, next step and button) were bare English. The literal-string check only looked at widget keywords, so it passed them. The check now covers `ImportSource` fields too. It flagged 89 strings on the old file and none after the fix.
- **Verified, fixed in `e75f372`.** The README listed a "Random Bookmark" feature that no screen ever offered. `get_random_bookmark` has had no caller since v4.4.0. The line now points to the digest that does exist (R-388 adds it to the desktop).
- **Reproduced, fixed in `3cc1c48`.** The release's `THIRD-PARTY-NOTICES.txt` said ONNX Runtime "ships no license file". ONNX Runtime keeps its `LICENSE` and `ThirdPartyNotices.txt` in the package folder, not in `.dist-info`, and `scripts/third_party_notices.py` only read `.dist-info`. It now reads license files at the top of a package folder too, which also brings in pywin32's adodbapi and Pythonwin licenses. Run against the release venv, the notices grew from 940,855 to 1,262,236 characters. The published v6.18.0 ZIP still has the old file, and the next release build fixes it.
- **Verified, fixed in `be89680`.** DeepSeek's API thinks by default ("if reasoning_effort is also omitted, thinking is enabled"), its thinking counts against `max_tokens`, and temperature "Has no effect in thinking mode". The client sent neither, so a short categorize call could spend its limit thinking and return nothing. DeepSeek requests now send `reasoning_effort: "none"` unless the model catalog asks for more. This wasn't run against the live API, since there's no DeepSeek key here (R-290).
- **Verified, fixed in `bf720fa`.** Google's Gemini 3.6 guide says "Gemini 3.5 Flash, Gemini 3.5 Flash-Lite, Gemini 3.6 Flash, Gemini 3.7 Flash, Gemini 3.8 Flash, and all Gemini 4 models deprecate `temperature`", that in-range values are ignored for now, and that "Future models may return HTTP `400` for any custom value." The Gemini client sent `temperature` on every completion (`ai.py:1312` and `:1333`), and three of the catalog's four active Gemini models are on that list, the default `gemini-3.6-flash` among them. Those models now get no temperature, and `gemini-3.1-flash-lite` still does. Not run against the live API (no Google key in this pass).
- **Verified, fixed in `5901bd3`.** Anubis, the proof-of-work wall many wikis and code forges put in front of their pages, titles its challenge "Making sure you're not a bot!" None of the bot-check patterns matched it (`services/reader_suitability.py:75-77`), so a link check could take the challenge for the site and a capture could keep it as the offline copy. It's now a bot check like Cloudflare's, and a title that only discusses Anubis still passes. A test covers both.
- **Verified, fixed in `66054d7`.** The redesigned list answered Ctrl+A with select all, the one shortcut key in an app whose README says it has none (`README.md:1060`). Select All stays in the More menu and the command palette. The list never shipped with it.
- First pass, all fixed: the MCP HTTP header mismatch answer (`ceb09be`), hybrid search ignoring operators (`42e96e1`), the Firefox manifest's missing `searchTerms` consent (`6a4ad1e`), selected-row contrast in three themes (`05df61b`), native menus and a menu bar in accessible mode (`de22cf7`), the quick-start cards' translations (`103bc84`) and the flaky accessibility smoke (`5993be7`).

### Open risks

- **Verified.** Accessible mode is off by default (`ui/treeview.py:430-436`) and its switch lives in a menu a screen reader can't read (`app_mixins/tools.py:96-98`). R-376.
- **Verified.** `ui/system_theme.py:35-44` reads only `AppsUseLightTheme`, so contrast themes don't reach the app. R-377.
- **Verified.** A parked domain passes the link check (`link_checker.py:377-392`, `:143-146`). The NDSS 2015 Parking Sensors paper found people who land on parked pages "are exposed to malware, inappropriate content, and elaborate scams". R-387.
- **Verified, no action.** Pillow GHSA-rr9w-vmjp-9cg9 (ImageMath, `<= 13.0.0`) names 13.1.0 as the fix, and PyPI still lists 13.0.0 as the newest. The app doesn't use ImageMath.
- **Verified, no action.** The pins already carry the fixes for the other advisories checked. starlette is at 1.11.2, the patched version for GHSA-x93w-7jmp-whwp (StaticFiles serving NTFS alternate data streams), and urllib3 is at 2.8.1, above GHSA-8qhf-47q9-4g2j's `<2.8.1`. anyio 4.17.0 is outside GHSA-g36m-r6gw-cj73's `<= 4.16.0`, and FastMCP 4.2.12 is past GHSA-6hqr-xhrp-282v ("Client-supplied Mcp-Session-Id header can select another user's session data", `>= 4.1.2, < 4.2.11`).
- **Verified, refresh at the next release.** The lock pins regex 2026.12.23. regex PR 715 (in 2026.12.32) says the timeout "is measured with `clock()`, which is processor time" and checked only every 256 steps. The app bounds user patterns with that timeout (`search.py:906`, `core/pattern_engine.py:39`), so the next lock refresh should take regex 2027.1.1. openai 3.77.0 and fastembed 0.10.1 are also out (pins 3.76.1 and 0.10.0). fastembed 0.10.1 moves to tokenizers 1.x, which "ignores `TOKENIZERS_PARALLELISM` and `RAYON_NUM_THREADS`", and the app sets neither.
- **Verified, no action.** OpenAI retires gpt-4o, gpt-4o-mini, gpt-4.1 and gpt-4.1-mini on 2027-01-14. The catalog lists all four with that date and a replacement (`model_catalog.json:7-12`), and AI settings warn before the date (`model_catalog.py:232-238`).
### Recovery and rollback

Nothing new. The 2026-12-31 pass's restore, revision and purge fixes all shipped in v6.18.0.

## Architecture Assessment

- **Verified.** Two list widgets exist for one job: `ui/bookmark_list.py` (canvas, normal mode) and `SortableTreeview` in `ui/treeview.py` (accessible mode). TIP 733 says "the canvas widget is not exposed as an accessible object except by name," so the Treeview stays the only list a screen reader will read, even on Tk 9.1. Features added to one (R-382's column drag, R-383's density) have to say what the other does.
- **Verified.** Menus come in three kinds: `popup_menu` in `ui/shell_widgets.py` (themed, or native in accessible mode), 12 direct `tk.Menu` popups, and the accessible menu bar. R-380 folds the popups into `popup_menu`.
- **Verified.** Several features live in services with no desktop surface. The digest (`services/digest.py`) reaches only `bop digest`, `GET /digest`, the MCP `daily_digest` tool and five picks in the extension's side panel (`browser-extension/sidepanel.js:227`). An immediate capture reaches only `bop snapshot` and the extension. R-386 and R-388 bring them to the window, and both reuse the service as it is.
- **Verified.** The link checker's change reasons are one small table (`link_checker.py:41-48`) shared by the dead links window (`ui/dead_links.py:86-90`) and `bop` (`cli_commands/maintenance.py:231`), so R-387 is a new row plus its detector.
- **Verified.** Hybrid search fuses with reciprocal rank fusion at k=60 (`services/hybrid_search.py:105`, `services/vector_store.py:1670`) and no reranker. The Fusion Tax paper (2026-10) found "RRF carries the higher tax wherever the dense retriever is clearly stronger" and that a cross-encoder "recovers part of the tax only where it is itself reliable." That's why a reranker is under Rejected Ideas for now.
- **Test gap, closed this pass.** The literal-string check now reads `ImportSource` fields as well as widget keywords (`i18n.py`, `_UI_LITERAL_CALL_KEYWORDS`). Other dataclasses that carry UI text should be added to that table as they appear.
- **Dependencies, Verified.** numpy 2.5.0 and later need Python 3.12 or newer (2.4.6 is the last for 3.11). numpy isn't a direct dependency, so a 3.11 source install resolves 2.4.x on its own, and the 3.14 release lock's 2.5.5 is fine. CPython merged signed Tcl/Tk 9.0.5 into 3.14 on 2026-12-30, and 3.14.12 (due 2027-02-02) is what `Roadmap_Blocked.md` R-374 waits on. The same change went into 3.15 (PR 165102, merged that day), and PEP 790 puts 3.15.4 on 2027-02-02 too (R-340). Tcl/Tk 9.1.0 came out on 2026-09-29 with "Initial support for bidirectional text / RTL languages," and the tkinter wrapper for its accessibility API is in Python 3.16 only (R-269).
- **Not covered.** Mobile and multi-user stay out by design (phone access waits on R-02 and R-03 in `Roadmap_Blocked.md`). Observability got no new findings. Performance wasn't measured, and the benchmark can't measure the redesign yet: its `table_refresh` case (`benchmarks/bench_core.py:385-395`) drives a stand-in table through the shared paging mixin, so the canvas list's drawing goes untimed. R-391 adds that case, and it has to size the canvas, since an unmapped canvas draws nothing (`ui/bookmark_list.py:794`) and would time as fast. v6.18.0's benchmark gate didn't run at all. "linkding is just way faster for daily use" is the kind of comparison that decides a switch.

## Rejected Ideas

- A cross-encoder reranker over hybrid results (fastembed has shipped `BAAI/bge-reranker-v2-m3` since 0.9.0). The Fusion Tax paper finds it recovers only part of the loss and only where it's reliable itself, the model adds hundreds of megabytes, and no one has reported ranking problems here. Revisit if users do.
- A SingleFile upload target. SingleFile 1.52.0 sends pages to MCP servers through `write_file` and `get_file_info`. Exposing those on a bookmark server would make AI clients treat it as a filesystem. The extension already captures the rendered page, and SingleFile files import with their address (`importers.py:1074-1180`).
- EmbeddingGemma 2 and Granite's multilingual R2 model as search models. fastembed 0.10.1 lists only `google/embeddinggemma-300m` and `ibm-granite/granite-embedding-small-english-r2`, and the app's model choice goes through fastembed (`services/embeddings.py:31-76`, which already offers a multilingual model).
- Zotero-style count ranges in search ("number of tags between 2 and 5"). Dates are covered by `after:` and `before:`, and nobody asked for counts.
- WACZ export of offline copies (py-wacz 0.6.0). No user asked for it, and the recovery bundle already carries every copy.
- Grid, Moodboard or masonry views (Raindrop, Linkwarden, Karakeep). Density (R-383) answers the scanning need, and the Raindrop and r/selfhosted users quoted above prefer lists.
- Type-ahead by first letter in the list and menus. The app answers only navigation keys by design (`app_mixins/app_shell.py:86-87`), and native menus in accessible mode do it on their own.
- A Reduce Motion setting of the app's own (Pond). Windows already has one, and R-393 follows it. The motion is in one window: the Assistant's live workflow reveals results on a timer (`ui/live_workflow.py:347-378`), and the indeterminate progress bar (`ui/components.py:104`) moves.
- A pixel baseline in the visual smoke. Font and DPI differences would churn it.
- Driving the extension popup through Chrome's experimental `Extensions.triggerAction` CDP command. `scripts/extension_e2e_smoke.py` already loads the popup page itself.
- An in-app browser (BloodmarQ) or a social feed (Betula). Both break the single-user, local design.
- Syncing the library through storage the user owns (floccus over WebDAV or Git, Konode). Two PCs writing one library would need merge rules, and nobody in this pass asked to share a library between Windows PCs. Phone capture, which people did ask for, waits on R-02 and R-03 in `Roadmap_Blocked.md`.
- Leaflet's "approve that browser" step in place of a pasted token. The extension already pairs on its first authenticated save, and a different extension ID has to use Replace Pairing (`README.md:125-127`), so approval would trade one paste for one click and add a second pairing path to secure.
- A read-only default for MCP, as Leaflet has. The server runs only when an AI client's config starts it (`README.md:25-38`), HTTP MCP refuses to listen beyond loopback without tokens (`mcp_server.py:1311`), and read-only tokens already exist (`README.md:77`).
- Features already shipped that sources suggested this pass: a bookmark graph of tags, collections and sites (Linkit and Minne's knowledge graph; `services/bookmark_graph.py:85`, drawn by `ui/graph_view.py`), Edge Collections import (`importers.py:736`), bot-check detection in link checks and captures (`services/reader_suitability.py:75-77`, `link_checker.py:103`), reminders (Karakeep #705), backup and restore (Karakeep #75), feed subscriptions (Readeck #424), read state (Linkwarden #499), MCP (Linkwarden #1572, linkding #1362), read aloud (a Karakeep user's "the one massive feature I'm missing is native text-to-speech"), tag instructions (Memex), Chrome Reading List import, the tab context menu in Chrome 150+ (`browser-extension/background.js:258`) and the already-saved badge.
- Honoring the IETF AI usage preference vocabulary (draft -09), and WebMCP (a W3C Community Group draft). Nothing to build until they settle.
- Asking sites for Markdown with `Accept: text/markdown` (Cloudflare's Markdown for Agents). Only Cloudflare zones on paid plans that turned it on answer that way, and the app's own extractor already turns pages into text for search and the reader. A second content path would need its own tests for a small share of pages.

## Sources

### Project

- https://github.com/SysAdminDoc/Bookmark-Organizer-Pro

### Competitors and adjacent projects

- https://raw.githubusercontent.com/VanguardArts/Leaflet/HEAD/README.md
- https://api.github.com/repos/VanguardArts/Leaflet/releases/tags/v0.9.2
- https://help.raindrop.io/collections
- https://help.raindrop.io/bookmarks
- https://help.raindrop.io/integrations/mcp
- https://help.raindrop.io/changelog/web
- https://raindrop.io/pro
- https://raindrop.io/pro/buy
- https://api.github.com/repos/karakeep-app/karakeep/releases
- https://api.github.com/repos/karakeep-app/karakeep/issues/705
- https://api.github.com/repos/karakeep-app/karakeep/issues/75
- https://api.github.com/repos/linkwarden/linkwarden/issues/587
- https://api.github.com/repos/linkwarden/linkwarden/issues/499
- https://api.github.com/repos/linkwarden/linkwarden/issues/1572
- https://api.github.com/repos/linkwarden/linkwarden/issues/1368
- https://api.github.com/repos/linkwarden/linkwarden/issues/1963
- https://api.github.com/repos/sissbruecker/linkding/issues/68
- https://api.github.com/repos/sissbruecker/linkding/issues/1362
- https://codeberg.org/api/v1/repos/readeck/readeck/issues/424
- https://readeck.org/en/docs/backups
- https://codeberg.org/readeck/readeck/raw/branch/main/CHANGELOG.md
- https://codeberg.org/readeck/readeck/raw/branch/main/internal/portability/export.go
- https://codeberg.org/readeck/readeck/raw/branch/main/internal/bookmarks/bookmarks.go
- https://api.github.com/repos/go-shiori/shiori/releases/latest
- https://api.github.com/repos/go-shiori/shiori/pulls/1112
- https://raw.githubusercontent.com/go-shiori/shiori/HEAD/testdata/pocket-new.csv
- https://raw.githubusercontent.com/go-shiori/shiori/HEAD/testdata/pocket-old.csv
- https://raw.githubusercontent.com/go-shiori/shiori/HEAD/README.md
- https://raw.githubusercontent.com/omnivore-app/omnivore/HEAD/README.md
- https://raw.githubusercontent.com/xwmx/nb/HEAD/README.md
- https://raw.githubusercontent.com/sysid/bkmr/HEAD/README.md
- https://raw.githubusercontent.com/jamiedavenport/capd/HEAD/README.md
- https://raw.githubusercontent.com/Own-Data-Privateer/hoardy-web/HEAD/README.md
- https://raw.githubusercontent.com/josh-berry/tab-stash/HEAD/README.md
- https://raw.githubusercontent.com/StashDock/StashDock/HEAD/README.md
- https://api.github.com/repos/import-ai/omnibox/releases/latest
- https://raw.githubusercontent.com/WorldBrain/Memex/HEAD/README.md
- https://www.getmatter.com/
- https://github.com/jarun/buku/releases/tag/v5.2
- https://api.github.com/repos/shaarli/Shaarli/releases/tags/v0.18.1
- https://github.com/shaarli/Shaarli/releases/tag/v0.18.0
- https://github.com/Kovah/LinkAce/releases/tag/v2.7.0
- https://github.com/asciimoo/hister/releases/tag/v0.23.0
- https://api.github.com/repos/blue-idea/linkit
- https://api.github.com/repos/denho/faved
- https://raw.githubusercontent.com/raphaelsalaja/pond/HEAD/README.md
- https://api.github.com/repos/floccusaddon/floccus/releases/latest
- https://raw.githubusercontent.com/konabe-studio/konode/HEAD/README.md
- https://joinbetula.org/v1.9.1.html
- https://api.github.com/repos/beromir/Servas/releases/latest
- https://api.github.com/repos/nextcloud/bookmarks/releases/latest
- https://api.github.com/repos/gildas-lormeau/SingleFile/releases/tags/v1.52.0
- https://raw.githubusercontent.com/gildas-lormeau/SingleFile/HEAD/src/lib/mcp/mcp.js
- https://www.zotero.org/support/changelog
- https://raw.githubusercontent.com/SwonDev/BloodmarQ/HEAD/README.md
- https://raw.githubusercontent.com/perstarkse/minne/HEAD/README.md

### Pricing

- https://pinboard.in/tour/
- https://readwise.io/pricing
- https://www.instapaper.com/premium
- https://mymind.com/pricing
- https://heptabase.com/pricing
- https://capacities.io/pricing
- https://www.recall.it/pricing
- https://anybox.app/
- https://goodlinks.app/
- https://www.diabrowser.com/plans

### Browsers

- https://www.mozilla.org/en-US/firefox/162.0/releasenotes/
- https://learn.microsoft.com/en-us/deployedge/microsoft-edge-browser-policies/edgecollectionsenabled
- https://support.google.com/chrome/answer/7343019?hl=en&co=GENIE.Platform%3DDesktop
- https://developer.chrome.com/docs/extensions/whats-new

### Community threads

- https://old.reddit.com/r/raindropio/comments/1yfstg5/raindrop_70_beta/
- https://old.reddit.com/r/raindropio/comments/1uvibsk/so_the_permanent_copies_are_only_permanent_as/
- https://old.reddit.com/r/raindropio/comments/1u1wxvl/the_search_function_on_this_thing_is_hilarious/
- https://old.reddit.com/r/raindropio/comments/1r66r7n/lets_say_raindrop_goes_down_permanently_what/
- https://old.reddit.com/r/selfhosted/comments/1xx04an/karakeep_035_release_security_polish_and_30k_stars/
- https://old.reddit.com/r/selfhosted/comments/1qe2uvl/karakeep_ai_auto_tagging_problems/
- https://old.reddit.com/r/selfhosted/comments/1q3giqc/best_selfhosted_bookmark_manager/
- https://old.reddit.com/r/selfhosted/comments/1sc0vpd/what_bookmark_manager_are_you_currently_using/
- https://old.reddit.com/r/selfhosted/comments/1x6kbyg/opinions_about_bookmark_apps/
- https://old.reddit.com/r/PKMS/comments/1vd6otx/i_have_4200_bookmarks_i_cant_find_something_i/
- https://old.reddit.com/r/mcp/comments/1w5ft76/how_do_you_actually_manage_things_you_save_from/
- https://old.reddit.com/r/DataHoarder/comments/1vra2hf/link_rot/
- https://old.reddit.com/r/chrome/comments/1snobmk/186k_bookmarks_in_chrome_browser_on_desktop_help/
- https://old.reddit.com/r/firefox/comments/1v78427/when_will_we_get_a_proper_updated_bookmark_manager/
- https://old.reddit.com/r/YouShouldKnow/comments/1mp8266/ysk_pocket_app_is_fully_shutting_down_in_2_months/
- https://old.reddit.com/r/karakeep/comments/1x5m9do/how_are_you_handling_texttospeech_tts_in_karakeep/
- https://hn.algolia.com/api/v1/items/48745735
- https://hn.algolia.com/api/v1/items/47016058
- https://lobste.rs/s/dyxeyu.json

### Accessibility and platform

- https://core.tcl-lang.org/tips/doc/trunk/tip/733.md
- https://www.tcl-lang.org/software/tcltk/9.1.html
- https://www.tcl-lang.org/software/tcltk/9.0.html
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
- https://learn.microsoft.com/en-us/windows/apps/develop/windows-integration/integrate-sharesheet-receive
- https://learn.microsoft.com/en-us/windows/ai/mcp/servers/mcp-server-overview
- https://fluent2.microsoft.design/components/web/react/core/menu/usage
- https://raw.githubusercontent.com/nvaccess/nvda/master/source/nvda.pyw
- https://raw.githubusercontent.com/nvaccess/nvda/master/source/winUser.py
- https://raw.githubusercontent.com/notepad-plus-plus/notepad-plus-plus/89d99ca709cc0f9bc1092f220bc1841bd4d6d7d3/PowerEditor/src/dpiManagerV2.cpp
- https://www.w3.org/WAI/ARIA/apg/patterns/menubar/
- https://www.w3.org/WAI/ARIA/apg/patterns/menu-button/
- https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html
- https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html

### Protocols and extension policy

- https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
- https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/docs/development/roadmap.mdx
- https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/
- https://datatracker.ietf.org/doc/draft-ietf-aipref-vocab/
- https://webmachinelearning.github.io/webmcp/

### Link rot and retrieval research

- https://www.ndss-symposium.org/ndss2015/ndss-2015-programme/parking-sensors-analyzing-and-detecting-parked-domains/
- https://www.pewresearch.org/data-labs/2024/05/17/when-online-content-disappears/
- https://arxiv.org/abs/2610.30612
- https://raw.githubusercontent.com/TecharoHQ/anubis/main/lib/localization/locales/en.json

### Advisories and dependencies

- https://api.github.com/repos/python-pillow/Pillow/security-advisories/GHSA-rr9w-vmjp-9cg9
- https://pypi.org/pypi/pillow/json
- https://api.github.com/repos/Kludex/starlette/security-advisories/GHSA-x93w-7jmp-whwp
- https://api.github.com/repos/urllib3/urllib3/security-advisories/GHSA-8qhf-47q9-4g2j
- https://api.github.com/repos/agronholm/anyio/security-advisories/GHSA-g36m-r6gw-cj73
- https://api.github.com/repos/mrabarnett/mrab-regex/pulls/715
- https://raw.githubusercontent.com/mrabarnett/mrab-regex/HEAD/changelog.txt
- https://pypi.org/pypi/openai/json
- https://api.github.com/repos/qdrant/fastembed/releases/tags/v0.10.1
- https://api.github.com/repos/qdrant/fastembed/releases/tags/v0.9.0
- https://raw.githubusercontent.com/qdrant/fastembed/v0.10.1/fastembed/text/builtin_sentence_embedding.py
- https://pypi.org/pypi/numpy/2.6.0/json
- https://pypi.org/pypi/numpy/2.5.0/json
- https://pypi.org/pypi/numpy/2.4.6/json
- https://developers.openai.com/api/docs/deprecations
- https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.6
- https://api-docs.deepseek.com/guides/thinking_mode
- https://api-docs.deepseek.com/api/create-chat-completion
- https://api.github.com/repos/python/cpython/pulls/165102
- https://raw.githubusercontent.com/python/peps/main/peps/pep-0790.rst
- https://api.github.com/repos/PrefectHQ/fastmcp/security-advisories/GHSA-6hqr-xhrp-282v
- https://blog.cloudflare.com/markdown-for-agents/

## Open Questions

- Whether R-376 should also start accessible mode for Narrator, which doesn't set the screen reader flag. Recommend: yes, by also checking for a running `Narrator.exe`, because a Narrator user hits the same locked door and the check costs one process scan at startup. The risk is a sighted user who tried Narrator once and left it running, and a saved Off choice covers them. If you'd rather not scan processes, fall back to the flag alone, which still covers NVDA.
- Whether the MCP server's two transports should become one. MCP's roadmap lists "HTTP over stdio" as work for "this roadmap period," with Streamable HTTP "spoken over stdin/stdout for local servers." The roadmap names no SEP for it yet. Recommend: change nothing until a SEP is accepted and the Python SDK ships it, because the server's transports come from the SDK and FastMCP (`Roadmap_Blocked.md`, top note) and a guess now would be rework. Fallback: keep both transports as they are.
- Whether R-390 should start Off for new installs. Recommend: no, keep the Assistant on by default, because it does nothing until a provider key is entered and hiding it would bury a feature new users came for. The switch is for the people who ask. If you'd rather lead with privacy, start new installs Off and show a one-line note in the Assistant settings.
