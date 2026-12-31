# Research: Bookmark Organizer Pro

Date: 2026-12-31. Replaces all prior research.

Confidence labels: **Verified** means read in the source at commit `b72d7e2`, or stated by a primary source opened on 2026-12-31. **Reproduced** means a small probe on this machine showed it, each run in its own data folder. **Likely** follows from the source but wasn't exercised. **Needs live validation** depends on a real browser, a real account or a real display.

Method note: code was read at `b72d7e2` (v6.17.0, released 2026-12-26), and every `path:line` below refers to that commit. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file such as `README.md` or `bootstrap_dependencies.py`. The 2026-12-25 pass was followed by 171 commits in one day that closed every item it filed, so this pass read that new code first and then looked at what changed outside since 2026-12-25. Every URL below was opened on 2026-12-31. GitHub, PyPI and Hacker News times were converted to US Eastern.

## Executive Summary

**Verified.** Bookmark Organizer Pro is a local, single-user Windows bookmark and research manager at v6.17.0: a Tkinter desktop app, a `bop` CLI with 74 subcommands, an MCP server with 41 tools, a loopback REST API and an MV3 extension, all over one JSON or SQLite library. The December drain left it in its strongest shape yet. Imports report what landed, saved addresses are kept as typed, captures refuse error pages, servers reload a changed library, and the field's most-asked requests (custom tagging instructions, reminders, already-saved badges, Wayback reads, an address-bar keyword, find similar) all shipped. Raindrop still charges for most of that list, Find similar included (https://blog.raindrop.io/v7/).

The fast drain left a new class of defect behind it. The servers decide whether to reload by comparing a revision number, and a restore or rollback puts an old number back. So an MCP or REST server that missed the restore can save its old copy over it, silently. Two more paths lose another program's edit (a stale object saved whole, and a Trash purge racing a restore), and the "checkpoint of what you had" that every restore writes can't be restored by anything. Around that sit truth-in-labeling gaps: the app tells users to reinstall "the complete signed release" when no release is signed, Firefox gets page text and tab addresses without the consent its policy asks for, a Wayback save can report success when nothing was saved, and Gemini requests are stored by default on new paid projects while the README recommends the free tier without saying Google uses that content.

Outside, little moved in six days. Pond shipped multi-library windows on 2026-12-31, CPython merged signed Tcl/Tk for Windows on 2026-12-30 after Smart App Control blocked the unsigned DLLs this app also bundles, and LanceDB's repository-only advisory sits on the exact version the project pins below.

Top opportunities in priority order:

1. Move the library revision forward on every restore and rollback, and stop a stale object or a running purge from overwriting newer edits.
2. Make the restore checkpoint restorable, pruned and previewed by bookmark count.
3. Ask Firefox for data consent before page text, page copies or tab addresses reach the app.
4. Stop saying the release is signed, send `store=false` to Gemini, and report a Wayback save only once a capture exists.
5. Keep two Gmail messages as two bookmarks, and recheck address collisions when a bulk repair applies.
6. Bring status colors and the light popup to 4.5:1 text contrast and 3:1 focus rings in every theme.
7. Lift the LanceDB pin past its advisory, read direct dependencies' own advisory lists, and ship license notices in the zip.
8. Fix the desktop Zen import, which fails today, then read Zen's spaces, pinned tabs and Essentials for Arc users who moved there.
9. Freeze the next release on Python 3.14.12 (2027-02-02), the first 3.14 with signed Tcl/Tk, and keep pushing the SignPath application.

## Product Map

### Core workflows

- **Verified.** Capture from the desktop, the extension popup, side panel, context and tab-strip menus, pasted link lists, file drops, and more than twenty importers (`importers.py`, `importers_extra.py`, `services/migration.py`).
- **Verified.** Organize with nested categories, tags, versioned rules, a reviewable import filing plan, bulk address repair, duplicate review, smart collections and saved searches.
- **Verified.** Preserve and read through sanitized page copies, reader text with highlights and spaced repetition, Wayback lookups and a changed-links list.
- **Verified.** Recover through safepoints, rolling backups, recovery bundles, Restore Everything, a persistent Trash and toast Undo.
- **Verified.** Automate through the CLI, MCP (stdio and opt-in Streamable HTTP) and the REST API, which the desktop now runs itself for the extension.

### User personas

- **Verified.** People leaving products that ended. Arc's FAQ says "your Easels and Boosts don't come over when you import from Arc" into Dia (https://resources.arc.net/hc/en-us/articles/44413577819159-Arc-Sunset-Frequently-Asked-Questions), and Zen 1.25b added "importing from Dia on Windows" (https://github.com/zen-browser/desktop/releases/tag/1.25b).
- **Verified.** Researchers who lose what they saved: "More than once I ended up redoing research that I had already done because the resource I saved was burried somewhere in my bookmarks or tabs" (https://news.ycombinator.com/item?id=50408438, 2026-11-07).
- **Likely.** Privacy-minded Windows users who pick a local tool on purpose, which is why the consent and disclosure gaps below matter more here than at a hosted rival.

### Platforms and distribution

- **Verified.** Windows desktop as a one-folder PyInstaller zip frozen on CPython 3.14 with Tk 9.0. The shipped 6.17.0 folder carries `python314.dll` 3.14.10, though 3.14.11 shipped on 2026-12-08, and its `tcl90.dll`, `tcl9tk90.dll`, `zlib1.dll` and `libtommath.dll` are unsigned (Authenticode check on `dist/BookmarkOrganizerPro/_internal`).
- **Verified.** Source installs on Python 3.11 to 3.15. The extension is side-loaded for Chromium and Firefox 140 or newer. Store listings, PyPI, MSIX and SignPath remain parked in `Roadmap_Blocked.md`.

### Key integrations and data flows

- **Verified.** Extension to loopback REST to `BookmarkManager`, either from `bop api-server` or from the desktop's own switch.
- **Verified.** Desktop, CLI, MCP and REST each hold a manager over the same files and reload when `current_revision()` differs from what they last saw (`managers/bookmarks.py:587-614`, `:559-573`). That equality test is the root of the first finding below.
- **Verified.** Cloud AI goes through the provider SDKs in `ai.py`. Gemini calls `models.generate_content` with a config that sets no `store` field (`ai.py:1255-1263`).

## Competitive Landscape

### Pond

- **Verified.** v2.13.0, published 2026-12-31: "Open a second Library in its own window, save from your browser while Pond is closed" (https://github.com/raphaelsalaja/pond/releases/tag/v2.13.0). v2.12.10 on 2026-12-25 fixed semantic search freezing the app.
- **Learn.** It is the closest rival and ships fast. Its two-library windows are the one capability this product lacks outright.
- **Avoid.** Pulling saves from signed-in social accounts and iCloud albums.

### Karakeep

- **Verified.** Still at v0.36.0 (2026-12-05). Since 2026-12-25 it merged sharing a highlight as an image (https://github.com/karakeep-app/karakeep/pull/3746) and whitespace-tolerant highlight anchoring (https://github.com/karakeep-app/karakeep/pull/3752). This product already falls back to whitespace-tolerant matching (`services/reader_annotations.py:613`).
- **Learn.** Its open "Basic article TTS" request has 9 reactions (https://github.com/karakeep-app/karakeep/issues/2591), and PDF highlighting has 15 (https://github.com/karakeep-app/karakeep/issues/836).
- **Avoid.** Server operation and mobile clients.

### Linkwarden, linkding, Grimoire, Readeck, ArchiveBox

- **Verified.** No releases after 2026-12-25. Linkwarden 2.18.0 (2026-12-22) is where cookie banners left its copies, which this product matched. Readeck exports a zip of `bookmarks/<id>/info.json` plus each archived page (https://codeberg.org/readeck/readeck/raw/branch/main/internal/portability/export.go), and the importer table here has no Readeck row.
- **Learn.** ArchiveBox's WARC import request still has 21 reactions (https://github.com/ArchiveBox/ArchiveBox/issues/160).
- **Avoid.** A plugin system and a headless browser as a hard dependency.

### Zen and Dia, where Arc users went

- **Verified.** Zen keeps spaces, pinned tabs, folders and Essentials in `zen-sessions.jsonlz4` in the profile (https://raw.githubusercontent.com/zen-browser/desktop/HEAD/src/zen/sessionstore/ZenSessionManager.sys.mjs). Zen 1.25b "Kept the names of tabs renamed in Arc when importing from Arc". This product reads Zen as a Firefox profile, bookmarks only (`importers.py:584-593`).
- **Learn.** Arc users who imported into Zen keep their sidebar outside `places.sqlite`, so a Zen import here misses most of it.
- **Avoid.** Live sync with a browser's session state. A one-time read is enough.

### Raindrop.io

- **Verified.** 7.0 is still beta: "The current web app stays available until the full release, planned for early 2027", and "Find similar is part of Pro" (https://blog.raindrop.io/v7/).
- **Learn.** Find similar, reminders, the broken-link finder and MCP search all sit behind Pro there and are free here. That's the clearest positioning line.
- **Avoid.** Hosted page copies that disappear after a downgrade.

### Commercial read-later apps

- **Verified.** Text-to-speech, Send to Kindle and PDF highlighting are where Matter, Instapaper and Readwise still lead. wallabag's Kindle request has 16 reactions (https://github.com/wallabag/wallabag/issues/770).
- **Learn.** Read-aloud fits a local app, since Windows ships voices. Kindle delivery needs mail credentials and doesn't.

### Hacker News and Reddit, 2026-11-01 onward

- **Archives fail.** "Wayback Machine is very spotty, unfortunately" (https://news.ycombinator.com/item?id=50345974, 2026-11-02). Keeping one's own copy still beats relying on archive.org, and a Wayback save that may not have happened shouldn't say it did.
- **Lost research.** The 2026-11-07 Ask HN above. Reminders, the digest and find similar answer it, and the omnibox keyword answers the "too much friction" complaint other tools draw.

## Reported Issues

**Verified on 2026-12-31.** The tracker is still empty: no issues and no pull requests, open or closed. The two discussions are maintainer posts with no replies. The repository has 12 stars and 2 forks. So every defect here comes from source reading and probes, and demand comes from other projects' trackers.

## Security, Privacy, and Reliability

Bugs and risks found:

- **Reproduced.** A restore reinstalls the bundle's library file byte for byte, revision counter included (`services/recovery_bundle.py:948-961`), and the next save numbers from it (`core/storage_manager.py:240`). `refresh_if_changed` and `_sync_before_write` treat an equal number as an unchanged library (`managers/bookmarks.py:608`, `:568`). In a probe, an MCP-style manager that last saw revision 4 skipped the reload after a restore to 2 plus two adds, then saved its pre-restore copy. The restore and both adds were gone with no error. Safepoint restore (`core/storage_manager.py:638`) and import rollback (`services/import_sessions.py:682`) copy files the same way, and SQLite keeps the same counter (`core/sqlite_storage.py:453`, `:539`). **Likely** the same for the thirteen services built on `services/atomic_document_store.py` (annotations, flows, saved searches, settings and others), whose writes use the same equality check (`:186-199`) and whose files recovery bundles also copy back.
- **Reproduced.** `update_bookmark(obj)` reloads first (`managers/bookmarks.py:980`), the stale object then no longer matches by identity, and lines 1000-1003 deep-copy it over the fresh record. Another process's tag disappeared in the probe. Callers that pass a held object: `app_mixins/selection.py:68-73`, `app_mixins/app_shell.py:989`, `:1069`, `ui/dead_links.py:564`, `:621`, `ui/reader_view.py:529`, `services/category_delete_recovery.py:82`, `:123`.
- **Reproduced.** A Trash purge syncs once (`managers/bookmarks.py:1774`), releases the lock while the bundle is written (`:1842-1858`), compares against stale memory (`:1899-1911`), and on a lost save `_retry_on_newer_library` drops every removed key without checking it's still in Trash (`:850-851`). A bookmark restored by `bop trash restore` during the bundle write was deleted for good, files included (`:1925-1928`), with `errors=()`.
- **Reproduced.** The checkpoint every restore writes uses `rollback-manifest.json` (`services/recovery_bundle.py:31`, `:782-828`), validation requires `recovery-manifest.json` (`:505-507`), and nothing reads the checkpoint format. The dialog still says "What you had before is saved in {name}" (`ui/full_backup.py:209-216`). Checkpoints in `backups/recovery_bundles` are never pruned. The checkpoint also copies files raw (`:795-798`), so a live SQLite library can lose pages still in its write-ahead log, while bundles use SQLite's backup (`:245-255`).
- **Verified.** Importing from a Zen profile in the desktop Import Center fails. The picker gives every browser except Firefox the Chromium `Bookmarks` file (`app_mixins/import_export.py:575`), and the Zen importer accepts only `places.sqlite` (`importers.py:593`, `:901-902`). The test calls the importer directly and never goes through the picker (`tests/test_import_sessions.py:504`).
- **Reproduced.** The match key keeps a fragment only when it starts with `/` or `!` (`utils/url.py:227-235`), so two Gmail links ending `#inbox/<id>` share one key and the second is never saved (`managers/bookmarks.py:2160`). The v6.17.0 CHANGELOG names Gmail as what this release fixed.
- **Reproduced.** Replace Site Address checks for collisions only when it builds the plan (`managers/bookmarks.py:1479`). Apply (`app_mixins/tools_maintenance.py:449-466`) doesn't check again, so a bookmark saved while the preview is open ends up duplicated.
- **Verified.** The Firefox manifest declares `websiteContent` optional and `bookmarksInfo` required (`browser-extension/manifest.firefox.json:63-67`). No code calls `permissions.request` with `data_collection`, yet page copies and selected text go to the app (`browser-extension/shared.js:663-670`, `popup.js:119-121`, `:314-317`, `background.js:342-347`), and the already-saved badge sends each tab's address (`background.js:355-377`) under a `browsingActivity` type the manifest never declares. Mozilla counts anything "handled outside of the add-on or the local browser" as transmission (https://extensionworkshop.com/documentation/publish/add-on-policies/), and optional types must be asked for "by calling permissions.request() in a user-activated event handler" (https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/).
- **Verified.** `bootstrap_dependencies.py:121` and `README.md:1193` tell users to reinstall "the complete signed release". No release is signed.
- **Verified.** Gemini changed the default on 2026-10-26: new paid projects "now store requests by default (`store=true`)" (https://aistudio.google.com/docs/changelog). google-genai 3.12.0's `GenerateContentConfig` has a `store` field that "takes precedence over the project-level logging config" (https://raw.githubusercontent.com/googleapis/python-genai/v3.12.0/google/genai/types.py). The app never sets it. On the free tier, Google "uses the content you submit ... to provide, improve, and develop Google products" and "human reviewers may read, annotate, and process your API input and output" (https://ai.google.dev/gemini-api/terms), while `README.md:1032` lists that free tier under Free Options with no note.
- **Likely, needs live validation.** `wayback_save` sends an anonymous GET to `/save/<url>`, counts any 200 as success and returns `resp.url` when there's no `Content-Location` (`utils/metadata.py:222-243`), and its `except Exception: pass` hides every failure. The SPN2 API "requires authentication" and answers with a `job_id` while the capture runs (https://docs.google.com/document/d/1Nsv52MvSjbLb2PCpHlat0gkzw0EvtSgpKHu4mk0MnrA/export?format=txt). `README.md:771` promises "you'll see whether it worked", and nothing says the copy, query string included, becomes public. Tried live on 2026-12-31 (see Open Questions).
- **Verified.** The MCP HTTP middleware reads the whole POST body into memory before it checks the token, with no size limit and a quadratic `body +=` (`mcp_server.py:599-606`). Its Origin check compares host names and ignores the port (`:640-652`), and `--host 0.0.0.0` sets the allowed hosts to `{"0.0.0.0"}`, so every real request gets 421 (`:716-724`).
- **Verified.** Every accepted request becomes one event in a single 500-event audit list shared with create, rotate and revoke records (`services/mcp_auth.py:34`, `:685-689`, `:776-800`). Refused requests already have their own ring. With the already-saved badge on, a few hundred page loads push the security records out.
- **Verified.** The categorize prompt puts page-derived titles in as raw JSON (`ai.py:862-905`), without the `wrap_untrusted_text` envelope the summary and chat prompts use (`services/ai_context.py:194`). A hostile title can steer its own category and tags.
- **Verified.** LanceDB GHSA-x8v2-vj73-gfwm (high, published 2026-10-29) lets a crafted table's metadata run a remote model's code on open, fixed in 0.41.0 (https://github.com/lancedb/lancedb/security/advisories/GHSA-x8v2-vj73-gfwm). The project pins `lancedb>=0.37,<0.38` and locks 0.37.1, while 0.42.1 is current (https://pypi.org/pypi/lancedb/json). Reachability is low: the chain needs `sentence-transformers` installed, which the release lacks, and a hostile table inside the user's data folder, which recovery bundles never carry (`services/recovery_bundle.py:91`). The advisory itself says apps that open only their own tables aren't affected.
- **Verified.** The lock also holds fastmcp 4.2.11, the exact version in GHSA-fv6q-rxqh-729h, a client-side OAuth token leak fixed in 4.2.12 (https://github.com/PrefectHQ/fastmcp/security/advisories/GHSA-fv6q-rxqh-729h). The app runs only the server, so it isn't reachable. anyio 4.16.0 (GHSA-g36m-r6gw-cj73), python-dotenv 1.2.4 (GHSA-3f4c-pq79-c39p) and setuptools 80.10.2 as a build tool (GHSA-xmj3-9gf7-h52w) sit in ranges for code paths the app never calls. OSV and PyPI's feed list only the already-suppressed Pillow advisory, so the project's audit (`scripts/dependency_vulnerability_audit.py:20`) can't see any of these.
- **Verified.** The 6.17.0 zip ships 18 locked packages with no license file, among them ONNX Runtime, pyarrow, tokenizers, protobuf, pydantic-core and certifi, plus no CPython or Tcl/Tk license and no copy of the app's own LICENSE (zip listing against `pylock.toml`).
- **Verified.** CPython's Windows builds shipped unsigned Tcl/Tk, and with Smart App Control on, `import tkinter` fails with "An application control policy has blocked this file" (https://github.com/python/cpython/issues/163511). The fix, "Update Windows builds to use signed Tcl/Tk 9.0.5", merged to 3.14 on 2026-12-30 (https://github.com/python/cpython/pull/165103), and 3.14.12 is due 2027-02-02 (https://peps.python.org/pep-0745/). The bug report shows it on a plain 3.14.11 install, so a source install hits it as well. This app's own exe is unsigned too. Smart App Control lets an unsigned file run only when Microsoft's reputation service is confident it's safe, "There is currently no way to bypass Smart App Control protection for individual apps", and recent Windows updates let users turn the feature back on without reinstalling (https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions). So signing the exe through SignPath is the only fix in the project's hands.

Missing guardrails:

- No test restores a bundle while a second manager holds the library, and none saves a stale `Bookmark` object after another process changed it.
- No check that the app's status colors meet contrast in every theme. A probe measured Nord's "Needs review" at 2.46:1 on a normal row and 1.80:1 selected, Solarized Dark 3.25, Monokai 3.93, Gruvbox 4.29, and GitHub Light's "In progress" 3.46 (`app_mixins/bookmarks.py:61-71`, palettes in `theme_runtime.py`). The light popup's primary button is 2.97:1 and its focus outline under 3:1 (`browser-extension/popup.css:20`, `:24-45`, `:269-277`, `:370-375`).
- `README.md:1048-1049` says the network list is generated from the inventory, "so a feature cannot reach the network without appearing here". Nothing generates it, and its HTTPS check and Scheduled link check entries aren't in `EGRESS_INVENTORY` (`services/egress.py:81-189`). The Site icons control names a menu item that doesn't exist (`README.md:1070`, `services/egress.py:98`).

Recovery and rollback needs:

- Undoing a delete reports success when `restore_from_trash` returns False because a live bookmark now has that address (`commands.py:206-209`, `managers/bookmarks.py:1678-1697`), and the step leaves history anyway.
- **Likely.** Renaming a category leaves organization rules filing into the old name (`services/organization_rules.py:242`), and changing import choices on an unfinished session skips rows already marked excluded or duplicate (`services/import_sessions.py:38`, `:278-283`).
- `README.md:753` says a purge bundle "restores into an empty folder", and no screen or command lets the user pick one.

## Architecture Assessment

- **Verified.** Revision numbers are doing the job of identity. Every manager trusts "same number, same library", and every path that copies a library file back breaks that. One fix in the storage layer (advance past the highest number ever seen, or add a generation id that every write changes) covers restore, safepoint restore, import rollback, both backends and the atomic document stores. That's R-347, and R-348 and R-349 are the same stale-copy problem in the manager.
- **Verified.** The extension's data flows grew one feature at a time (captures, selections, the badge lookup, tab-strip saves) without a single place that asks Firefox for consent. A small `ensureDataConsent(kind)` in `shared.js`, called from each user action, is the boundary.
- **Verified.** The release check list has two blind spots: repository-only advisories and third-party notices. Both are cheap to add to the existing release scripts.
- **Verified.** Test gaps follow the defects: a two-manager restore test, a stale-object save test, a purge-versus-restore race, a checkpoint round trip, a Gmail key test and a theme contrast test.
- **Verified.** The repo's agent notes list 37 MCP tools and 69 CLI subcommands, while `packaging/product_claims.json` and `README.md:5` say 41 and 74.

## Rejected Ideas

- **A separate throttle bucket for unpaired extensions.** Dropped after review. A page sending refused requests can't slow a valid pairing request, because accepted requests skip the failure delay entirely (`services/api.py:751-761`).
- **Two libraries in separate windows (Pond v2.13.0).** Under consideration. Real, but the library path is process-wide today (`bookmark_organizer_pro/constants.py:16` reads `BOOKMARK_DATA_DIR` once), so it's an XL change for one rival's feature.
- **WARC import.** Still parked, now at 21 reactions (ArchiveBox issue 160). It brings a replay format the app doesn't otherwise read.
- **Send to Kindle.** Rejected. It needs stored mail credentials, and the EPUB export already gives users a file to send (wallabag issue 770).
- **PDF highlighting.** Under consideration. 15 reactions (Karakeep issue 836), but the reader highlights extracted text, and a PDF layer is L or bigger.
- **A Readeck importer.** Under consideration. The export format is known and simple, but no request for it exists anywhere yet.
- **Dia profile import.** Under consideration. Dia is Chromium-based, but no primary source gives its Windows profile path yet.
- **An xBrowserSync importer.** Not needed. The service adminForge ran ended on 2026-12-20, and its notice tells users their bookmarks stay in the browser and to export HTML (https://community.adminforge.de/t/1851), which the browser importers already read.
- **Requesting Markdown with `Accept: text/markdown`.** Under consideration. Cloudflare converts pages for clients that ask (https://developers.cloudflare.com/fundamentals/reference/markdown-for-agents/), but nobody has measured whether it beats trafilatura on a real library, and it adds a second content path.
- **Page watchers for a price or a word.** Rejected. A different product (nexmark). Changed-link detection covers drift.
- **Indexing browser history, mobile clients, cloud sync and store-first distribution.** Still rejected or parked for the reasons recorded on 2026-12-25 and in `Roadmap_Blocked.md`.
- **Sharing a highlight as an image (Karakeep PR 3746, Matter).** Rejected for now. Two reactions, and the existing W3C annotation export already moves quotes out.
- **Setting `persistAcrossSessions` on the retry alarm.** Rejected. `background.js:97-119` already recreates the alarm on start and install.
- **CPU cross-encoder reranking, blending a static embedder, late-interaction retrieval, `embeddinggemma-300m` by default, executable plugins, WACZ output, hosted sync and the rest of the 2026-12-25 rejections.** Nothing in this window changes them.

## Sources

### Project

https://github.com/SysAdminDoc/Bookmark-Organizer-Pro

### Competitors and adjacent projects

https://github.com/raphaelsalaja/pond/releases/tag/v2.13.0
https://github.com/raphaelsalaja/pond/releases/tag/v2.12.10
https://github.com/karakeep-app/karakeep/pull/3746
https://github.com/karakeep-app/karakeep/pull/3752
https://github.com/karakeep-app/karakeep/issues/2591
https://github.com/karakeep-app/karakeep/issues/836
https://github.com/ArchiveBox/ArchiveBox/issues/160
https://github.com/wallabag/wallabag/issues/770
https://codeberg.org/readeck/readeck/raw/branch/main/internal/portability/export.go
https://raw.githubusercontent.com/zen-browser/desktop/HEAD/src/zen/sessionstore/ZenSessionManager.sys.mjs
https://github.com/zen-browser/desktop/releases/tag/1.25b
https://resources.arc.net/hc/en-us/articles/44413577819159-Arc-Sunset-Frequently-Asked-Questions
https://blog.raindrop.io/v7/
https://community.adminforge.de/t/1851

### Community threads

https://news.ycombinator.com/item?id=50408438
https://news.ycombinator.com/item?id=50345974

### Platform and provider policy

https://extensionworkshop.com/documentation/publish/add-on-policies/
https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/
https://developer.chrome.com/docs/extensions/whats-new
https://aistudio.google.com/docs/changelog
https://ai.google.dev/gemini-api/terms
https://raw.githubusercontent.com/googleapis/python-genai/v3.12.0/google/genai/types.py
https://docs.google.com/document/d/1Nsv52MvSjbLb2PCpHlat0gkzw0EvtSgpKHu4mk0MnrA/export?format=txt
https://github.com/modelcontextprotocol/ext-apps/releases/tag/v2.2.0
https://modelcontextprotocol.io/development/roadmap
https://developers.cloudflare.com/fundamentals/reference/markdown-for-agents/

### Python and Windows

https://github.com/python/cpython/issues/163511
https://github.com/python/cpython/pull/165103
https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions
https://peps.python.org/pep-0745/
https://endoflife.date/api/v1/products/python/
https://github.com/python/cpython/blob/v3.16.0a3/PCbuild/get_externals.bat

### Advisories and dependencies

https://github.com/lancedb/lancedb/security/advisories/GHSA-x8v2-vj73-gfwm
https://pypi.org/pypi/lancedb/json
https://github.com/PrefectHQ/fastmcp/security/advisories/GHSA-fv6q-rxqh-729h
https://github.com/PrefectHQ/fastmcp/releases/tag/v4.2.12
https://github.com/agronholm/anyio/security/advisories/GHSA-g36m-r6gw-cj73
https://github.com/theskumar/python-dotenv/security/advisories/GHSA-3f4c-pq79-c39p
https://github.com/pypa/setuptools/security/advisories/GHSA-xmj3-9gf7-h52w
https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9
https://api.osv.dev/v1/vulns/GHSA-rr9w-vmjp-9cg9
https://pypi.org/pypi/tufup/json

## Open Questions

- **Verified live, 2026-12-31.** An anonymous `GET /save/<url>` still creates a capture, so R-355 needed no archive.org key. A fresh address answered 302 to a capture stamped after the request (`/web/20261231214156/...` for a request at 21:40:57 UTC). An address captured a few hours earlier answered 302 to that older capture and made no new one. One captured five times that day answered 429 with "This URL has been already captured 5 times today, which is a daily limit we have set for that Resource type".
- **Needs live validation.** Does Smart App Control block the 6.17.0 exe outright, or only the Tcl DLLs, or neither once Microsoft's reputation service knows the files? Unsigned files run when that service is confident they're safe, and recent Windows 11 updates let the feature be turned back on without reinstalling (https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions), so a test PC can be switched on for the check and back off afterward.
- **Needs live validation.** Do popup and side-panel fetches to `127.0.0.1` skip Chrome's local network prompt the way the service worker's do? `README.md:446-450` claims all of them do, and only the worker was tested (ea04383).
- **Needs live validation.** Is text the right size on a secondary monitor at a different scale? Tk scaling comes once from `GetDpiForSystem()` (`launcher.py:93-116`), while saved window positions can land on any connected monitor (`window_geometry.py:100-160`).
