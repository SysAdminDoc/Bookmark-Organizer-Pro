# Research: Bookmark Organizer Pro

Date: 2026-12-25. Replaces all prior research.

Confidence labels: **Verified** means read end to end in the source, reproduced on this machine, or stated by a primary source opened on 2026-12-25. **Likely** follows from verified signals but was not exercised. **Needs live validation** depends on a measurement or a real file nobody has tried yet.

Method note: code was read at commit `7021596`, and every `path:line` below refers to that commit. Main has moved since, so check a line before trusting it. About 300 external pages and API records were opened, and every URL in this file was opened or queried again on 2026-12-25. GitHub and PyPI times were converted to US Eastern. Reddit was reachable this time through `old.reddit.com`, but only three threads were read, so community evidence still leans toward Hacker News and self-hosters. Web search was down for part of the standards work, which ran from known primary sources, so gaps there are possible.

## Executive Summary

**Verified.** Bookmark Organizer Pro is a local, single-user Windows bookmark and research manager at `APP_VERSION = "6.16.0"`: a Tkinter desktop app, a `bop` CLI, an MCP server, a loopback REST API and an MV3 extension over one JSON or SQLite library, with page copies, reader highlights, hybrid search and wide import and export. Its strongest shape is the breadth of what it gives away. Full-text search, saved page copies, dead-link and duplicate checks, annotations, backups and search over MCP are all paid tiers at Raindrop, Instapaper, Pinboard or start.me (https://help.raindrop.io/premium-features, https://help.raindrop.io/integrations/mcp).

The September pass found the product correct at small sizes and quietly wrong above them, and most of that is now fixed. This pass found a different class of problem. The guarded paths are sound, and the copies that skip them are not. Imports can report rows that never reached the library. Every save path stores a rewritten address in place of the one the user gave. The MCP token check can be skipped with a UTF-16 body. A category rename flattens its subcategories. The desktop never starts the API its own extension tells people to start. Around that sit dependency pins inside published advisory ranges that the project's audit cannot see, and two library defaults that call out to the network while the README says nothing does.

The field also woke up. Karakeep, Linkwarden, Grimoire and ArchiveBox all shipped major releases since September, two direct desktop rivals appeared (Pond and Linkit), and Arc and Edge Collections both ended, leaving users with files this product could read and currently cannot.

The highest-value direction is trust first, then migration, then the handful of requests the whole field keeps asking for.

Top opportunities in priority order:

1. Make import reports match the library, and store the address the user saved.
2. Close the MCP token bypass and bind the API port exclusively.
3. Raise the dependency floors with published fixes, and stop bundled libraries calling out on their own.
4. Fix the category rename, the recovery bundle's missing files and the stale library in the MCP and REST servers.
5. Stop error pages, sign-in walls and unsanitized HTML from becoming the saved copy.
6. Keep an offline link check from marking the library broken.
7. Run the browser API from the desktop app, and report every extension save outcome.
8. Read real Arc sidebar files and import Edge Collections while people still have the files.
9. Move the release build off Python 3.11, whose last Windows installer was 3.11.9.
10. Then build what the field asks for most: "already saved" in the extension, an address-bar keyword, find similar, custom tagging instructions, reminders and reading the Wayback copy of a dead page.

## Product Map

### Core workflows

- **Verified.** Capture through desktop forms, the extension popup, context menu and side panel, file drops, and more than twenty importers in `bookmark_organizer_pro/importers.py` and `importers_extra.py`.
- **Verified.** Organize with nested categories, tags, versioned rules with preview and undo, a tag linter, duplicate review, smart collections and saved searches.
- **Verified.** Preserve and read through page copies, extracted text, reader highlights with quote and position selectors, and W3C annotation import and export.
- **Verified.** Recover through safepoints, rolling backups, recovery bundles, a persistent Trash and a dead-link workspace with retry, mark good, new address and archived copy.
- **Verified.** Automate through about 70 CLI subcommands, 40 MCP tools and the loopback API (`packaging/product_claims.json`).

### User personas

- **Verified.** People leaving a product that is ending. Arc shut down on 2026-12-22 and Edge Collections was removed on 2026-06-04, and a Microsoft Q&A thread on recovering Collections shows "Same question (80+)" (https://learn.microsoft.com/en-us/answers/questions/5912670/how-do-i-recover-all-of-my-collections-in-microsof).
- **Verified.** Privacy-minded desktop users who distrust hosted tools: "I no longer trust hosted or commercial products" (https://news.ycombinator.com/item?id=50437704).
- **Likely.** Researchers who need durable sources and quotations, served by the reader, highlights, Zotero and Obsidian paths.
- **Verified.** CLI and MCP users. The 40-tool server is wider than the community Raindrop server, which lists its tools in its README (https://github.com/adeze/raindrop-mcp).

### Platforms and distribution

- **Verified.** Windows desktop, built locally with PyInstaller. The verified lock targets Python 3.11 on win32 (`packaging/release_manifest.json:20`), and `requires-python` still admits 3.10, which reached end of life on 2026-10-01 (https://peps.python.org/api/release-cycle.json).
- **Verified.** The extension targets Chromium MV3 and Firefox and is side-loaded. Store publication, MSIX, a signed updater and the MCP registry remain parked in `Roadmap_Blocked.md`.

### Key integrations and data flows

- **Verified.** Extension to loopback REST to `BookmarkManager`. `bop api-server` starts that server, and so does the desktop app's **Accept saves from the browser** switch, which runs it on the window's own manager.
- **Verified.** Desktop, CLI, MCP and REST each hold their own manager over the same files. Only the desktop reloads on change (`bookmark_organizer_pro/app.py:188`).
- **Verified.** Page copies come from `services/snapshot.py`. In a normal install only the pure-Python backend runs: Playwright is a development dependency and Monolith and SingleFile stay off unless `BOOKMARK_SNAPSHOT_ALLOW_UNSAFE_EXTERNAL=1` is set.

## Competitive Landscape

### Karakeep

- **Verified.** v0.36.0, published 2026-12-05 Eastern (https://github.com/karakeep-app/karakeep/releases). Since September it added a broken-links page grouped by cause (https://github.com/karakeep-app/karakeep/pull/3105), a smart-list builder with a live match count (https://github.com/karakeep-app/karakeep/pull/3340), `has:` qualifiers for notes and highlights (https://github.com/karakeep-app/karakeep/pull/3053), and wall detection so that "a recrawl no longer overwrites a good earlier capture" (https://github.com/karakeep-app/karakeep/pull/3494). Titles and full annotations on every MCP tool merged on 2026-12-24 (https://github.com/karakeep-app/karakeep/pull/3650).
- **Learn.** Refuse a wall or an error page at the moment a capture is committed. Give every MCP tool a title.
- **Avoid.** Server operation, mobile clients and OAuth for a single-user desktop tool.

### Linkwarden

- **Verified.** v2.17.0 on 2026-11-10 added address-bar search with an `lw` keyword and custom tagging prompts. v2.18.0 on 2026-12-22 hides cookie banners and ads before preserving a page (https://github.com/linkwarden/linkwarden/releases). Search now takes phrases, OR, exclusion and parentheses (https://docs.linkwarden.app/usage/advanced-search).
- **Learn.** The cookie-banner request had 27 reactions and was open since 2023 (https://github.com/linkwarden/linkwarden/issues/138). An address-bar keyword is typed text, so it fits a no-hotkeys product.
- **Avoid.** Shared collections and accounts. Its exports frustrate users: "the JSON isn't in a universal format so no other app will accept it" (https://old.reddit.com/r/selfhosted/comments/1nq9drl/linkwarden_v213_opensource_collaborative_bookmark/ngem4r5/).

### Grimoire

- **Verified.** v1.6.2 on 2026-12-23, eight releases since September (https://github.com/goniszewski/grimoire/releases). It added short review rounds over saved items and paste-many-links with a result per link, and it stopped trashing suspected duplicates automatically (https://github.com/goniszewski/grimoire/pull/284).
- **Learn.** Duplicates go to review, never to automatic removal. This product already works that way.
- **Avoid.** Public demo mode and object storage.

### ArchiveBox

- **Verified.** The 0.9 line shipped on 2026-09-22 with native desktop builds and an MCP server (https://github.com/ArchiveBox/ArchiveBox/releases/tag/v0.9.36).
- **Learn.** It is now a desktop competitor for the preservation-first user, so capture quality here needs to be honest about what one backend can do.
- **Avoid.** A plugin system and a headless browser as a hard dependency.

### Pond, Linkit and StashDock

- **Verified.** Pond is the closest match to this product's pitch: an MIT desktop app for Windows, macOS and Linux with no account, a local API, MCP and a CLI, 619 stars, created 2026-04-22, v2.12.9 on 2026-12-25 (https://github.com/raphaelsalaja/pond). Linkit is a closed-source desktop manager with local SQLite, local models and link health, 442 stars since 2026-07-31 (https://github.com/blue-idea/linkit). StashDock reached 1,206 stars in two months by treating bookmarks as context for chat tools (https://github.com/StashDock/StashDock).
- **Learn.** A local desktop library with MCP is no longer a unique position. Reliability and migration are where this product can stay ahead.
- **Avoid.** Pulling saves from signed-in social accounts, optional cloud sync and global quick-search hotkeys.

### Raindrop.io

- **Verified.** The 7.0 beta of 2026-12-03 adds Find similar, an "Organize Inbox" filing plan to approve or reject, import choices and a sortable table (https://blog.raindrop.io/v7/). On the free plan "text and semantic search are not available" over MCP (https://help.raindrop.io/integrations/mcp), and after a downgrade archive copies are "permanently deleted after about a month" (https://help.raindrop.io/premium-features).
- **Learn.** Find similar and a reviewable filing plan are the two features it charges for that this product lacks.
- **Avoid.** Hosted storage of page copies.

### Zotero, DEVONthink, Calibre

- **Verified.** Zotero 11 shipped on 2026-12-21. Plugins "can now be blocked between releases" (https://www.zotero.org/support/changelog), which is a cost this product avoids by having no executable plugins. Its duplicate merge keeps "all of the collections and tags of the merged items" (https://www.zotero.org/support/duplicate_detection). DEVONthink lists suggested groups with a relevance score beside similar documents (https://download.devontechnologies.com/download/devonthink/3.8.2/DEVONthink.help/Contents/Resources/pgs/inspectors-seealso.html). A Calibre virtual library also restricts the Tag browser, so counts match the scope (https://manual.calibre-ebook.com/virtual_libraries.html).
- **Learn.** Suggest a place to file with a score, and keep sidebar counts in step with the active collection.
- **Avoid.** A plugin API.

### Hister

- **Verified.** A private full-text index of visited pages with MCP, 6,469 stars, 741 points on Hacker News on 2026-09-17 (https://github.com/asciimoo/nogon, https://news.ycombinator.com/item?id=49743097).
- **Learn.** It answers "find that page again" without anyone bookmarking, which is the complaint users voice most: "when you remember there was something useful but can't remember enough to search for it" (https://news.ycombinator.com/item?id=49630874).
- **Avoid.** Indexing all browsing. That is a different product with a heavy privacy surface.

### Windows desktop incumbents

- **Verified.** Linkman's maker posted "Outertech is awake again" on 2026-09-24 (https://www.outertech.com/en/blog). AM-DeadLink 7.2 is alive and advertises better handling of Cloudflare-protected pages (https://www.aignes.com/deadlink.htm). Pinboard is live and sells accounts at $27 a year (https://pinboard.in/), so `README.md:379` is wrong to file it under services that shut down.
- **Learn.** start.me never flags timeouts or sign-in pages as broken (https://support.start.me/en/articles/9182823-broken-link-checker-pro).

### Community signal

- **Find it again.** "it never seems to find it - not by name, not by URL - until it gets a 100% unique match" (https://news.ycombinator.com/item?id=49751227).
- **Out of sight.** "Bookmarks are a case of 'out of sight, out of mind'" (https://news.ycombinator.com/item?id=50240653). Reminders and review rounds answer this.
- **Keep my own copy.** "many times there is nothing on Archive.org" (https://news.ycombinator.com/item?id=50338928).
- **A way out.** "an easy way to export everything manually to a file" (https://news.ycombinator.com/item?id=49630480).
- **Dead-link checks that know my network.** "All my work bookmarks are only reachable from my work computer or if I'm on the VPN" and a home scan "marks them all as 'dead'" (https://old.reddit.com/r/chrome_extensions/comments/1r19m2f/i_built_a_free_extension_to_find_and_remove_dead/odln3gu/).

Most-reacted open requests this product does not meet, counted on 2026-12-25: custom tagging prompt, 33 (https://github.com/karakeep-app/karakeep/issues/2189). Cookie banners, 27. Read the archive.org copy of a dead page, 19 and 15 (https://github.com/karakeep-app/karakeep/issues/1652, https://github.com/karakeep-app/karakeep/issues/1522). "Remind me of this", 18 (https://github.com/karakeep-app/karakeep/issues/705). Show that a page is already saved, 17 (https://github.com/obsidianmd/obsidian-clipper/issues/112). Import a folder of saved pages, 13 (https://github.com/wallabag/wallabag/issues/6847). Rewrite a hostname across bookmarks, 12 (https://github.com/sissbruecker/linkding/issues/1082).

## Reported Issues

**Verified on 2026-12-25.** The tracker is empty: 0 open issues, 0 closed issues, 0 pull requests. The two discussions are maintainer posts from 2026-07-30 with no replies. The repository has 12 stars and 2 forks, and neither fork has a commit of its own. There is no `KNOWN_ISSUES.md`. No item in this pass claims demand from this repository. Defects come from source tracing and small probes, and demand comes from other projects' trackers and the threads above.

## Security, Privacy, and Reliability

Bugs and risks found:

- **Reproduced in a probe.** A second import of the same file can add nothing and report every row as added. `services/import_sessions.py:292` returns the old report for a completed session, `:195` skips rows already marked completed, and `rollback()` at `:406` never resets them. Rows are marked completed at `:212` before the surrounding batch saves, so a failed save leaves the ledger saying done.
- **Reproduced in a probe.** Every save path stores the normalized address. `managers/bookmarks.py:1486` computes `clean = normalize_url(url)` and stores it at `:1510`. `utils/url.py:130` drops the fragment and the tracking list drops `ref`, `source` and `feature` on every host. A Gmail or Element link loses its target, and two hash-routed pages become one bookmark. ClearURLs and Brave scope such names per host (https://github.com/ClearURLs/Rules, https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/clean-urls.json).
- **Reproduced at function level.** The MCP HTTP token check returns "allow" when the body does not decode as UTF-8 (`mcp_server.py`, the `except (UnicodeDecodeError, json.JSONDecodeError): return None` branch), while the SDK goes on to parse UTF-16 bytes. Not tried against a running server.
- **Verified.** Renaming a category rewrites every bookmark whose parent is that category (`app_mixins/categories.py:244`, `ui/management_dialogs.py:308`), so "Work / Python" lands in the renamed parent. A rename onto an existing name merges silently.
- **Verified.** `services/recovery_bundle.py:48` lists the retired `smart_tag_rules.json` and omits `organization_rules.json` and `extraction_repairs.json`.
- **Verified.** The MCP and REST processes never reload before a read, six MCP tools save a live object with no sync, and no desktop code catches `StorageConflictError`, so a conflicting edit is dropped behind a generic crash toast.
- **Verified.** Page copies made by the Python and Playwright backends are opened from `file://` without the sanitizer and CSP that extension captures get (`services/snapshot.py:343`, `:870`, `:1222`, `:1302`). Linkwarden's stored XSS from an uploaded archive is the same class (GHSA-fjvg-mch3-j3vg).
- **Verified.** A capture is committed whatever the HTTP status, so a 404 or bot check replaces the current copy (`services/snapshot.py:1210-1232`). Reader extraction never checks for a 2xx status (`services/ingest.py:242-289`).
- **Verified.** Connection errors and timeouts set `is_valid = False` (`link_checker.py:197-205`, `services/dead_link_scanner.py:241-245`), so a scan with no internet flips the broken filter and the dashboard count for the whole library. The scanner's own docstring says such a host "has not told us the link is dead".
- **Verified.** The dead-link workspace stores any redirect target as the suggested new address, including a 302 to a sign-in page (`link_checker.py:154`, `services/dead_link_scanner.py:504`).
- **Reproduced in a probe.** Pages with no declared charset decode as Latin-1 in four fetch paths, and the damage is stored and indexed (`utils/metadata.py:94`, `services/ingest.py:289`, `services/snapshot.py:1254`, `services/rss_feeds.py:336`).
- **Reproduced in a probe.** The API server inherits `allow_reuse_address`, which on Windows lets a second local process bind the same loopback port and receive the extension's token (`services/api.py:302`).
- **Verified.** `handle_error` logs every handler exception at debug level as a client disconnect (`services/api.py:407-409`). A BrokenPipe traceback was hidden this way during this pass.
- **Verified.** `bop import` trusts artifact paths in a JSON file, and three readers follow them outside the data folder, one of which sends the text to the configured AI provider (`managers/bookmarks.py:785`, `services/zip_export.py:37`, `services/citation_summarizer.py:128`).
- **Verified.** Pins inside published advisory ranges: Pillow 12.3.0 (GHSA-78g4-xqwv-q3g8, GHSA-9v9v-9qvf-h2hj, fixed in 13.0.0), urllib3 2.7.0 (GHSA-vxq7-64xx-v4gw fixed in 2.8.0, GHSA-3964-798m-7ccq fixed in 2.8.1), certifi 2026.7.22 (GHSA-6q48-6c7w-9gw2, critical, fixed in 2026.10.18), soupsieve 2.9.2 (GHSA-mmhr-3c5m-f64f, fixed in 4.0), mcp 1.29.1 (GHSA-qx49-fqc8-xw99, fixed in 1.30.0) and lxml 6.1.3 (GHSA-59qx-3jjv-x996, fixed in 6.2.0). FastMCP 3.4.7 is inside GHSA-8wrm-97hg-3347 (DNS rebinding, fixed in 3.4.14), which the server's own Host and Origin checks cover. Favicon bytes reach `Image.open` with no format list (`services/favicons.py:461-471`).
- **Verified.** The project's audit runs `pip_audit --locked` against PyPI's feed, which carries none of the lxml advisories and not the urllib3 2.8.1 fixes (`scripts/dependency_vulnerability_audit.py:62-71`).
- **Verified by source, not by packet capture.** FastMCP's startup banner checks `pypi.org` for a newer version unless `show_banner` is off, and neither `run()` call in `mcp_server.py` sets it. ONNX Runtime sends telemetry by default on Windows from 1.31.0 (https://github.com/microsoft/onnxruntime/pull/32384), fastembed opted its own users out (https://github.com/qdrant/fastembed/pull/892), and the `[ai]` extra puts no cap on onnxruntime. `README.md:680-709` says nothing runs by itself.
- **Reproduced.** The SSRF guard's answer depends on the interpreter: on Python 3.11.9 the 6to4 forms of loopback and private addresses pass `url_utils.py:44-67`, and on 3.13 they are blocked.

Missing guardrails:

- No test sends a non-UTF-8 body, a foreign Host or a foreign Origin to the MCP server.
- Imported rules and extraction templates are code-like input. wallabag's tagging-rule import led to remote code execution (GHSA-2cfc-5mg3-74jc). Whether `services/organization_rules.py:1102` `import_rules` runs the editor's validator was not traced. **Needs live validation.**
- REST and MCP search accept unbounded query strings. FreshRSS burned tens of seconds on a 1.6 KB query (GHSA-pm58-g35h-w85q).
- The test suite reads the real Windows Credential Manager entry for the API token (`tests/test_browser_extension.py:975-987`), because nothing in `conftest.py` isolates `keyring`.

Recovery and rollback needs:

- Purge holds the manager lock while it builds and verifies a bundle, deletes files before the record save, and never prunes old purge bundles (`managers/bookmarks.py:1197-1350`).
- Undo covers Delete and the dead-link fixes only (`commands.py`, two callers of `command_stack.execute`), while `README.md:498` promises a full command history.
- A full recovery bundle can be made and restored only from the CLI.

## Architecture Assessment

- **Verified.** The pattern "change a live object, then call `save_bookmarks()`" appears at about 60 call sites outside the manager. Category rename, metadata refresh and field edits each exist two or three times with different behavior, and most of the bugs above sit in the copy that skipped the guarded manager method. Supports R-173.
- **Verified.** About 3,000 lines of desktop code that edits bookmarks in bulk have no test: the AI mixins, `zoom.py`, four `ui/workflow_*` modules and `services/zotero_interop.py`. Supports R-197.
- **Verified.** README claims with nothing behind them: drag and drop (`app_mixins/lifecycle.py:138` is a stub), submitting pages to the Wayback Machine (`managers/bookmarks.py:1082` has no caller), sanitized HTML snapshots, a full undo history, exit code 1 for a failed `bop import`, and no host permission beyond `127.0.0.1` (both manifests also ask for `http://localhost/*`). Supports R-172 and R-191.
- **Verified.** Standing interface rules are broken in places: root-level accelerators at `app.py:194-209` (Delete and Ctrl+A fire while the search box has focus), a suggested Ctrl+Shift+B in both manifests, a consent dialog at `app_mixins/tools.py:198`, and about 15 blocking success boxes.
- **Reproduced on 2026-12-25.** The suite on CPython 3.14.10 with Tk 9.0.4 ran 1,276 passed and 12 failed at `cc03b2e`. On current main the failures reduce to three causes, none of them the interpreter: trafilatura 2.4.0 keeps a sponsored line that 2.2.0 dropped (`tests/test_extraction_fixtures.py`), one test starts `python` from `PATH` and finds the base interpreter inside a venv (`tests/test_script_contracts.py:49`), and deadline tests with sub-second waits fail when the machine is busy (`tests/test_browser_extension.py:1182`).
- **Verified.** PyInstaller 6.21.0, the pinned build tool, cannot freeze a python.org Tk 9 build. Support for "Tcl/Tk 9 builds with embedded data archives" arrived in 6.22.0 (https://raw.githubusercontent.com/pyinstaller/pyinstaller/develop/doc/CHANGES.rst). R-198 therefore has to land before R-189, not after it.
- **Verified.** The release lock sits on Python 3.11, whose final release with binary installers was 3.11.9 on 2024-04-02 (https://raw.githubusercontent.com/python/peps/main/peps/pep-0664.rst). A frozen Windows build cannot pick up the parser and `http.client` fixes shipped in source-only 3.11 releases since. Python 3.14 keeps binary installers through 3.14.16 (https://raw.githubusercontent.com/python/peps/main/peps/pep-0745.rst).
- **Verified.** Tk 9.1.0 shipped on 2026-09-29 with `tk accessible` (https://www.tcl-lang.org/software/tcltk/9.1.html). The tkinter wrapper merged on 2026-11-24 for Python 3.16 only (https://github.com/python/cpython/pull/153247), so no python.org build reaches it yet. R-201 can prepare names and roles now.
- **Verified.** FastMCP is at 4.2.11 and the MCP SDK at 2.4.1, both stable and both needing Python 3.11 or newer. The safe 4.x floor is 4.2.11 (GHSA-6hqr-xhrp-282v). The next MCP specification is targeted for 2027-03-30 (https://modelcontextprotocol.io/development/roadmap). MCP Apps already works in a small Python bookmark server, where hosts without support "ignore the card entirely" (https://raw.githubusercontent.com/rossshannon/pinboard-bookmarks-mcp-server/main/docs/mcp-apps-ui.md).
- **Verified.** Blockers in `Roadmap_Blocked.md` whose recorded reason is stale: sqlite-vec ships Windows wheels (0.1.9), MCP Apps and the 2026-07-28 prototype no longer wait on SDK support, and Microsoft states there are "no registration fees" for a developer account (https://learn.microsoft.com/en-us/windows/apps/publish/partner-center/open-a-developer-account). Still blocked: tufup pins `tuf==4.0.*`, and Chrome's Prompt API needs 22 GB of free disk (https://developer.chrome.com/docs/ai/prompt-api).
- **Needs live validation.** Chrome's Local Network Access prompts widened during 2026 (https://developer.chrome.com/blog/local-network-access). No source says an extension fetch to `127.0.0.1` under a host permission is exempt.

## Rejected Ideas

- **CPU cross-encoder reranking.** Still rejected, now with figures. A December 2026 benchmark reports seconds per query on a desktop CPU for 50 candidates (https://arxiv.org/abs/2612.08384), and an off-the-shelf cross-encoder hurt first-hit accuracy on personal-memory search (https://arxiv.org/abs/2606.04194). Tiny English models are the exception (https://arxiv.org/abs/2403.20222) and are not worth a second stack.
- **Blending a static embedder into the hybrid ranker.** Rejected. Adding one to BM25 plus a transformer brought nothing (https://arxiv.org/abs/2608.02112). Keep it as the fallback.
- **Late-interaction retrieval and embedding quantization.** Still parked for the reasons recorded on 2026-09-04. No measured bottleneck exists.
- **Bundling the ClearURLs rule file.** Rejected. It is LGPL-3.0 data, and fetching it at run time would be a new background call (https://github.com/ClearURLs/Rules). Write a small host-scoped table instead.
- **Applying redirects without review.** Rejected. A 302 to a sign-in page looks like a move.
- **Turning Monolith and SingleFile on by default.** Rejected. They bypass the network guard.
- **Binding the REST API beyond loopback for phones or a LAN.** Rejected. Single-user desktop, and the auth is not ready for it.
- **Indexing every visited page, pulling saves from signed-in social accounts, team spaces, OIDC, Postgres.** Rejected as different products (Hister, Pond, Toby, wallabag issue 4205, Karakeep issue 1782).
- **A command palette, global quick-search and more accelerators.** Rejected by the no-hotkeys rule. The existing root-level accelerators are on the roadmap for removal.
- **The Windows agent registry for local MCP servers.** Rejected for now. It needs package identity, which this project does not have.
- **`embeddinggemma-300m` as a default model.** Rejected. The download is gated, so an unattended first run fails.
- **WARC import.** Parked. 21 reactions on ArchiveBox issue 160, but it brings a replay format this product does not otherwise read.
- **Year in review, tag descriptions, a watched inbox folder, a browser choice per bookmark, an update notice.** Parked as low-evidence. Each has one source and no reaction count behind it.
- **WACZ or WARC output, OPDS as interchange, JSON Feed, ActivityPub bookmarks, Data Transfer Project adapters, Memento server support, the W3C Web Annotation Protocol, Safari, Notion and Diigo importers, hosted sync, multi-user, live two-way browser sync, executable plugins, cloud AI or telemetry by default.** All still rejected for the reasons recorded on 2026-09-04. Nothing in this window changes them. Zotero now needing a remote block list for plugins strengthens the plugin decision.

## Sources

### Project

https://github.com/SysAdminDoc/Bookmark-Organizer-Pro

### Competitors and adjacent projects

https://github.com/karakeep-app/karakeep/releases
https://github.com/karakeep-app/karakeep/pull/3494
https://github.com/karakeep-app/karakeep/pull/3650
https://github.com/karakeep-app/karakeep/pull/3105
https://github.com/karakeep-app/karakeep/pull/3340
https://github.com/karakeep-app/karakeep/pull/3053
https://github.com/linkwarden/linkwarden/releases
https://docs.linkwarden.app/usage/advanced-search
https://github.com/goniszewski/grimoire/releases
https://github.com/goniszewski/grimoire/pull/284
https://github.com/ArchiveBox/ArchiveBox/releases/tag/v0.9.36
https://github.com/raphaelsalaja/pond
https://github.com/blue-idea/linkit
https://github.com/StashDock/StashDock
https://github.com/asciimoo/nogon
https://github.com/Harshitjoc/Bookmark-Manager
https://github.com/tjchester/Cairn
https://github.com/adeze/raindrop-mcp
https://github.com/ni-c/linkwarden-mcp
https://github.com/punkpeye/awesome-mcp-servers
https://blog.raindrop.io/v7/
https://help.raindrop.io/premium-features
https://help.raindrop.io/integrations/mcp
https://www.zotero.org/support/changelog
https://www.zotero.org/support/duplicate_detection
https://manual.calibre-ebook.com/virtual_libraries.html
https://download.devontechnologies.com/download/devonthink/3.8.2/DEVONthink.help/Contents/Resources/pgs/inspectors-seealso.html
https://support.start.me/en/articles/9182823-broken-link-checker-pro
https://www.outertech.com/en/blog
https://www.aignes.com/deadlink.htm
https://pinboard.in/

### Requests and bug reports in other trackers

https://github.com/linkwarden/linkwarden/issues/138
https://github.com/linkwarden/linkwarden/issues/907
https://github.com/linkwarden/linkwarden/issues/1942
https://github.com/linkwarden/linkwarden/issues/1882
https://github.com/karakeep-app/karakeep/issues/2189
https://github.com/karakeep-app/karakeep/issues/705
https://github.com/karakeep-app/karakeep/issues/1652
https://github.com/karakeep-app/karakeep/issues/1522
https://github.com/karakeep-app/karakeep/issues/3082
https://github.com/karakeep-app/karakeep/issues/3050
https://github.com/obsidianmd/obsidian-clipper/issues/112
https://github.com/wallabag/wallabag/issues/6847
https://github.com/sissbruecker/linkding/issues/68
https://github.com/sissbruecker/linkding/issues/1082
https://github.com/sissbruecker/linkding/issues/1510
https://github.com/shaarli/Shaarli/issues/1444
https://github.com/jarun/buku/issues/930
https://github.com/ArchiveBox/ArchiveBox/issues/1890

### Migration sources

https://resources.arc.net/hc/en-us/articles/44412972248471-Arc-Sunset-Key-Dates-and-What-to-Expect
https://dev.to/linkguardtools/arc-shuts-down-on-22-december-and-its-sidebar-is-a-swift-dictionary-dump-not-a-bookmark-file-3ejp
https://github.com/ivnvxd/arc-export
https://support.microsoft.com/en-us/edge/organize-your-ideas-with-collections-in-microsoft-edge
https://learn.microsoft.com/en-us/answers/questions/5912670/how-do-i-recover-all-of-my-collections-in-microsof
https://contextbolt.com/blog/edge-collections-gone/

### Community threads

https://news.ycombinator.com/item?id=49630874
https://news.ycombinator.com/item?id=49751227
https://news.ycombinator.com/item?id=50338928
https://news.ycombinator.com/item?id=50240653
https://news.ycombinator.com/item?id=50437704
https://news.ycombinator.com/item?id=49630480
https://news.ycombinator.com/item?id=49743097
https://news.ycombinator.com/item?id=50907488
https://old.reddit.com/r/selfhosted/comments/1nq9drl/linkwarden_v213_opensource_collaborative_bookmark/ngem4r5/
https://old.reddit.com/r/chrome_extensions/comments/1r19m2f/i_built_a_free_extension_to_find_and_remove_dead/odln3gu/

### Advisories

https://github.com/advisories/GHSA-78g4-xqwv-q3g8
https://github.com/advisories/GHSA-9v9v-9qvf-h2hj
https://github.com/advisories/GHSA-vxq7-64xx-v4gw
https://github.com/urllib3/urllib3/security/advisories/GHSA-3964-798m-7ccq
https://github.com/advisories/GHSA-6q48-6c7w-9gw2
https://github.com/advisories/GHSA-mmhr-3c5m-f64f
https://github.com/advisories/GHSA-qx49-fqc8-xw99
https://github.com/lxml/lxml/security/advisories/GHSA-59qx-3jjv-x996
https://github.com/PrefectHQ/fastmcp/security/advisories/GHSA-8wrm-97hg-3347
https://github.com/PrefectHQ/fastmcp/security/advisories/GHSA-6hqr-xhrp-282v
https://github.com/wallabag/wallabag/security/advisories/GHSA-2cfc-5mg3-74jc
https://github.com/karakeep-app/karakeep/security/advisories/GHSA-4vx2-9j8p-jg8v
https://github.com/karakeep-app/karakeep/security/advisories/GHSA-r2p4-9phf-453g
https://github.com/FreshRSS/FreshRSS/security/advisories/GHSA-pm58-g35h-w85q
https://github.com/linkwarden/linkwarden/security/advisories/GHSA-fjvg-mch3-j3vg
https://github.com/advisories/GHSA-833v-v58w-294h

### Dependencies and platform

https://peps.python.org/api/release-cycle.json
https://raw.githubusercontent.com/python/peps/main/peps/pep-0664.rst
https://raw.githubusercontent.com/python/peps/main/peps/pep-0745.rst
https://raw.githubusercontent.com/pyinstaller/pyinstaller/develop/doc/CHANGES.rst
https://www.tcl-lang.org/software/tcltk/9.1.html
https://github.com/python/cpython/pull/153247
https://github.com/microsoft/onnxruntime/pull/32384
https://github.com/qdrant/fastembed/pull/892
https://pypi.org/pypi/pillow/json
https://pypi.org/pypi/urllib3/json
https://pypi.org/pypi/certifi/json
https://pypi.org/pypi/soupsieve/json
https://pypi.org/pypi/lxml/json
https://pypi.org/pypi/mcp/json
https://pypi.org/pypi/fastmcp/json
https://pypi.org/pypi/trafilatura/json
https://pypi.org/pypi/pyinstaller/json
https://pypi.org/pypi/nuitka/json
https://pypi.org/pypi/sqlite-vec/json
https://pypi.org/pypi/tufup/json
https://github.com/ClearURLs/Rules
https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/clean-urls.json

### MCP and browser platform

https://modelcontextprotocol.io/development/roadmap
https://modelcontextprotocol.io/extensions/client-matrix
https://raw.githubusercontent.com/rossshannon/pinboard-bookmarks-mcp-server/main/docs/mcp-apps-ui.md
https://developer.chrome.com/docs/extensions/whats-new
https://developer.chrome.com/docs/ai/prompt-api
https://developer.chrome.com/blog/local-network-access
https://learn.microsoft.com/en-us/windows/apps/publish/partner-center/open-a-developer-account

### Retrieval and link-rot research

https://arxiv.org/abs/2612.08384
https://arxiv.org/abs/2606.04194
https://arxiv.org/abs/2608.02112
https://arxiv.org/abs/2403.20222
https://arxiv.org/abs/2507.22019
https://arxiv.org/abs/2604.05711
https://huggingface.co/ibm-granite/granite-embedding-small-english-r2
https://huggingface.co/minishlab/potion-multilingual-128M
https://raw.githubusercontent.com/adbar/trafilatura/master/docs/evaluation.rst

## Open Questions

- **Needs live validation.** Does a real Arc `StorableSidebar.json` import as expected once the reader follows `sidebar.containers[]`? The layout is known from two independent parsers, and no real file was available here.
- **Needs live validation.** Does Edge's `collectionsSQLite` keep note text and deleted-row flags the way one vendor's write-up describes? The schema comes from a single source.
- **Needs live validation.** Do extension saves to `127.0.0.1` still work on current Chrome without a Local Network Access prompt?
- **Needs live validation.** Is body text the same physical size at 100% and 150% display scaling? `launcher.py:91` divides the DPI by 96 where Tk's unit is points, and the fixed 115% starting zoom may be hiding it.
- **Owner decision.** Should the release build move to Python 3.14 in the next release, or stay on the 3.11 lock one more cycle? The evidence favors moving, and a move changes what users download.
