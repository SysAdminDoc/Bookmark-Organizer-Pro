# Roadmap: Bookmark Organizer Pro

Actionable incomplete work only. Historical and completed material belongs in `CHANGELOG.md`; blocked work remains in `Roadmap_Blocked.md`.

## Research-Driven Additions

### P2

- [ ] P2: R-166: Add archive storage observability and recovery-backed cleanup
  Why: Snapshot size is recorded, but aggregate archive size has no production caller and users cannot identify costly captures before disk pressure becomes a failure.
  Evidence: `bookmark_organizer_pro/models/bookmark.py:87`; `bookmark_organizer_pro/services/web_tools.py:483`; Karakeep large-archive fix https://github.com/karakeep-app/karakeep/releases/tag/v0.33.2; exact largest-item demand needs live validation from https://www.reddit.com/r/selfhosted/comments/1nq9drl/linkwarden_v213_opensource_collaborative_bookmark/
  Touches: snapshot manifests and history, processing timeline, analytics or tools workspace, cleanup preview, recovery bundle, settings, tests
  Acceptance: The desktop reports total bytes, item count, median, p95, largest captures, MIME family, and backend from verified manifests; users can preview recapture-without-media or local-snapshot removal and see affected bytes before applying; destructive removal first creates and verifies a recovery package containing the exact snapshot, history, extraction, and transcript artifacts, aborting if recovery fails; no action runs automatically or relies on a bookmark-only safepoint.
  Complexity: M
  Note 2026-09-04: The live-validation caveat on this item is settled. Disk growth is an open question users ask and do not get answered ("What's the disk space usage like, average per-day/week additional storage in your usage?", https://news.ycombinator.com/item?id=49351802), and archive size is what breaks self-hosted setups (https://news.ycombinator.com/item?id=44597668). Build it.

- [ ] P2: R-167: Add multilingual FTS analyzer profiles with versioned rebuilds
  Why: Current FTS config exposes English-style stop words and ASCII folding but not the ICU, Chinese, Japanese, or n-gram tokenizers available in the pinned search engine.
  Evidence: `bookmark_organizer_pro/services/vector_store.py:665`; current tokenizer API https://lancedb.github.io/lancedb/python/python/
  Touches: vector-store settings and manifest, FTS creation and query path, index rebuild UI and CLI, diagnostics, language fixtures
  Acceptance: Auto, Latin, ICU, Chinese, Japanese, and n-gram profiles map to documented LanceDB analyzers; profile and analyzer version are stored in the index contract; a change builds a new generation and switches only after validation; index and query analyzers match; model-backed profiles report unavailable until their local model exists and never download during indexing or query; accented Latin, CJK, mixed-script URL, and code-identifier fixtures prove recall without regressing English.
  Complexity: L

- [ ] P2: R-172: Correct architecture and product documentation against live composition
  Why: Architecture docs still call thin `main.py` the large legacy UI entry point, and several product counts and surface claims have drifted.
  Evidence: `docs/ARCHITECTURE.md:4`; `main.py:10`; live composition in `bookmark_organizer_pro/app.py`; current counts in `README.md` and `CLAUDE.md`
  Touches: `docs/ARCHITECTURE.md`, `README.md`, `CLAUDE.md`, `main.py`, documentation contract tests
  Acceptance: Documentation names the 14-mixin coordinator, current storage and service boundaries, actual large-file seams, supported list view, six AI providers, and the real quick-add behavior; product counts come from existing contract sources; a stale-claim test covers view modes, provider names, mixin count, and command and tool counts.
  Complexity: S
  Note 2026-09-04: The README troubleshooting entry for high CPU on large imports is a symptom of R-179 and should be revisited once that lands rather than restated.
  Note 2026-12-25: More claims to correct in the same pass. The README files Pinboard under services that shut down, and it is live and selling accounts (https://pinboard.in/). It says no host permission beyond `127.0.0.1` while both extension manifests also ask for `http://localhost/*`. Four more claims are fixed by their own items and need rewording only if those slip: Wayback submission (R-250), sanitized page copies (R-216), full undo history (R-234) and exit code 1 on a failed import (R-225).

- [ ] P2: R-173: Extract named domain modules from CLI, MCP, and desktop tools
  Why: Three large dispatch files mix unrelated domains, making cross-surface outcome contracts hard to compare and test.
  Evidence: `bookmark_organizer_pro/cli.py`; `bookmark_organizer_pro/mcp_server.py`; `bookmark_organizer_pro/app_mixins/tools.py`; recurring cross-surface fixes in commit history
  Touches: new `bookmark_organizer_pro/cli_commands/` and `bookmark_organizer_pro/mcp_tools/` packages, `bookmark_organizer_pro/app_mixins/tools_data.py`, `bookmark_organizer_pro/app_mixins/tools_maintenance.py`, `bookmark_organizer_pro/app_mixins/tools_research.py`, compatibility facades, packaging contracts
  Acceptance: Migration and import handlers, maintenance handlers, and reader and export handlers move from `cli.py` into named domain modules; library, reader, and maintenance tool specs and handlers move from `mcp_server.py` while transport stays there; data, maintenance, and research desktop actions move from `tools.py` into the named mixins; each original file shrinks by at least 35%, no extracted module exceeds 800 lines, imports remain acyclic, public entry points and generated schemas stay identical, import time does not regress by more than 10%, and the full local gates pass.
  Complexity: L

## Research-Driven Additions (2026-09-04)

### P1

- [ ] P1: R-205: Move provider defaults off retired models
  Why: The default model of four hosted providers no longer answers, and the fifth stops on 2027-01-14. A new install that adds a key and changes nothing fails on its first request. Assistant Settings warns about it since the model catalog landed, but the default itself is still the dead one.
  Evidence: provider lifecycle pages read 2026-12-25: `gemini-2.0-flash` (the app-wide default and the failover default) shut down 2026-06-01, `claude-sonnet-4-20250514` 2026-06-15, `deepseek-chat` 2026-07-24, `llama-3.3-70b-versatile` 2026-08-16 outside enterprise plans, `gpt-4o-mini` 2027-01-14; `bookmark_organizer_pro/model_catalog.json` carries the dates and a working replacement for each; `AnthropicClient` always sends a temperature and reads only the first content block, so it can't call that provider's 5.x models yet
  Touches: `bookmark_organizer_pro/ai.py`, `bookmark_organizer_pro/model_catalog.json`, `tests/test_ai_clients.py`, `README.md`
  Acceptance: Every `default_model`, client constructor default and `AIConfigManager` default is an active catalog entry, held by a test that fails when a default retires; a saved model the user chose is never rewritten; a saved model equal to an old untouched default moves to the new one with a notice; the Messages client leaves out temperature and skips thinking blocks for models that need it, and those models join the catalog; one live request per provider is recorded as checked by hand.
  Recommendation: do it before the next release. Use the replacements the catalog already names. The risk is a price change for people who never picked a model, so show the notice once. If it's declined, the warning in Assistant Settings stays as the fallback.
  Complexity: S

- [ ] P1: R-189: Validate the build against Tk 9.0.4 and Python 3.14 and retire 3.10
  Why: The supported matrix lists a runtime that goes end of life on 2026-10-31 and omits the current stable line, and Tk changed underneath Windows CPython in a way that renames the DLLs the frozen build collects.
  Evidence: `packaging/release_manifest.json` lists `3.10`, `3.12`, `3.13` as unlocked supported environments with the verified lock on 3.11; Python 3.10 end of life 2026-10-31 (https://devguide.python.org/versions/); CPython `PCbuild/tcltk.props` on the 3.14 branch sets `TclVersion` to 9.0.4.0, first shipped in 3.14.7 on 2026-08-05, with DLLs renamed to `tcl90.dll` and `tcl9tk90.dll` plus a new `libtommath.dll` and the Tk script library embedded in the DLL (https://github.com/python/cpython/issues/124111); Nuitka 4.2 on 2026-08-27 adds official 3.14 support
  Touches: `pyproject.toml` `requires-python`, `packaging/release_manifest.json`, `packaging/bookmark_organizer.spec`, `packaging/nuitka_build.py`, `scripts/build_release.py`, `scripts/release_artifact_smoke.py`, README support matrix, `tests/test_packaging.py`
  Acceptance: The full suite, the ruff gate, and the offscreen desktop smoke pass on a 3.14.7 or later interpreter; a frozen artifact built against that interpreter launches and reports its version through the release artifact smoke, proving the Tk 9 DLL set is collected; `requires-python` and the supported-environment list drop 3.10 and add 3.14; a test asserts no supported environment is past its upstream end-of-life date; if the Tk 9 frozen build fails, 3.14 stays out of the matrix and the exact failure is recorded in `Roadmap_Blocked.md` rather than silently omitted.
  Complexity: M
  Note 2026-12-25: Python 3.10 reached end of life on 2026-10-01, not 2026-10-31 (https://peps.python.org/api/release-cycle.json). The suite ran on CPython 3.14.10 with Tk 9.0.4 on 2026-12-25 and three failures remain, none from the interpreter: a fixture that changes under trafilatura 2.4.0 (R-256), a contract test that calls a bare `python`, and a deadline test that races the wall clock (R-257). PyInstaller 6.21.0 can't freeze a Tk 9 build, and support arrived in 6.22.0 (https://raw.githubusercontent.com/pyinstaller/pyinstaller/develop/doc/CHANGES.rst), so the PyInstaller bump in R-198 has to come before the frozen build here.

### P2

- [ ] P2: R-192: Finish or withdraw the desktop spaced-repetition surface
  Why: The dashboard shows a due-review count that the desktop offers no way to act on. Recording a review is reachable only from the CLI and MCP, and the pace and weight controls have no caller anywhere, so a feature the dashboard advertises cannot be used in the application.
  Evidence: `bookmark_organizer_pro/app_mixins/dashboard.py:748` renders the due count; `bookmark_organizer_pro/services/reader_annotations.py:894` `record_review` is called only from `bookmark_organizer_pro/cli.py:2289` and `bookmark_organizer_pro/mcp_server.py:1110`; `set_review_pace:863` and `set_source_weight:879` have no caller; the same pattern applies to RSS feeds (`cli.py:1636`, `:1822`), Zotero interop (`:2829`, `:2844`), EPUB export (`:2757`), and extraction repairs (`:675`), all CLI-only
  Touches: `bookmark_organizer_pro/app_mixins/dashboard.py`, `bookmark_organizer_pro/ui/reader_view.py`, a review workspace under `bookmark_organizer_pro/ui/`, `bookmark_organizer_pro/services/reader_annotations.py`, locale strings, `tests/test_accessibility_contracts.py`
  Acceptance: The due count opens a review surface that presents due highlights, records a grade through `record_review`, and advances the schedule, or the count is removed from the dashboard; review pace and source weight are settable from that surface or deleted; the surface passes the modal dialog contract from R-184 and the theme, focus-order, 200% scaling, and localized-copy checks the existing workspaces pass; the CLI-only features named above are each given a desktop entry point or documented in the README as command-line only, so no capability is silently invisible.
  Complexity: M

- [ ] P2: R-196: Run a pseudo-locale and RTL pass in the visual smoke
  Why: The expansion helper exists and has a unit test, but no gate renders the desktop under it, so nothing proves the Tk layout survives longer translated strings at the supported viewport. This is the same shape as the theme gate already flagged in open item R-156.
  Evidence: `bookmark_organizer_pro/i18n.py:147-166` `is_rtl()` and `pseudo_localize()`; the only caller outside the module is `tests/test_i18n.py:24`; `scripts/visual_regression_smoke.py` contains no pseudo-locale or RTL reference
  Touches: `scripts/visual_regression_smoke.py`, `bookmark_organizer_pro/i18n.py`, `tests/test_visual_regression_smoke.py`
  Acceptance: The smoke gains a pseudo-locale phase rendering the core desktop surfaces and every modal dialog with expanded strings at the supported laptop geometry, failing on clipping, horizontal overflow, or a control pushed outside its container; the RTL variant runs on at least the main window and one dense dialog; the gate is proved by shrinking one container until an expanded string overflows and watching it fail; normal-locale captures are unaffected. Depends on R-185 so the strings being expanded are the ones translators actually see.
  Complexity: M

- [ ] P2: R-197: Cover the modules that carry lint exemptions or no tests at all
  Why: `mcp_server.py` has a file-wide `F821` exemption, so a genuine `NameError` there is invisible to the lint gate. A long tail of modules, concentrated in the Tkinter layer, has no test reference either.
  Evidence: `pyproject.toml` per-file-ignores exempt `bookmark_organizer_pro/mcp_server.py` from `F821`; no test references `services/zotero_interop.py`; all eight AI app_mixins plus `bookmark_crud.py`, `command_palette.py`, `zoom.py`, eleven UI modules including the six `workflow_*` files, and `desktop_bootstrap.py`, `logging_config.py`, `text_format.py` have no test reference
  Touches: `tests/test_services.py`, new test modules, `pyproject.toml` per-file-ignores, `bookmark_organizer_pro/mcp_server.py`
  Acceptance: The `mcp_server.py` exemption is narrowed to the specific dynamically injected global instead of the whole file; `services/zotero_interop.py` gains tests for its public entry points; a smoke test imports every module under `bookmark_organizer_pro/` in a subprocess so an undefined name anywhere fails the suite, proved by planting one and watching it fail.
  Complexity: M
  Note 2026-12-25: Start with the AI mixins. About 3,000 lines of desktop code that edits bookmarks in bulk sit there and in the `ui/workflow_*` modules with no test, and R-232 and R-234 both change them.

- [ ] P2: R-198: Take the build toolchain forward through a frozen-artifact regression
  Why: The recorded PyInstaller version predates a fix for a Windows-only failure in the exact artifact shape this project ships, and the Nuitka release supporting the interpreter R-189 targets is already out.
  Evidence: `packaging/release_manifest.json` `build_tools` records `pyinstaller 6.21.0`; PyInstaller 6.22.2 on 2026-08-17 fixes a spurious security validation error when a onefile executable launches from a symlinked directory or junction (https://raw.githubusercontent.com/pyinstaller/pyinstaller/develop/doc/CHANGES.rst); Nuitka 4.2 on 2026-08-27 adds official Python 3.14 support (https://nuitka.net/changelog/Changelog.html); the 2026-08-23 pass deferred this bump for lack of a concrete reason
  Touches: `pyproject.toml` dev extra, `packaging/release_manifest.json`, `packaging/bookmark_organizer.spec`, `packaging/nuitka_build.py`, `scripts/build_release.py`, `scripts/release_artifact_smoke.py`
  Acceptance: The release rebuilds on PyInstaller 6.22.2 and Nuitka 4.2, the manifest records both, and the artifact smoke passes from a normal directory and from a directory junction; startup time and artifact size are compared against the previous build and any regression beyond ten percent is recorded rather than accepted; runs after R-189 so the interpreter and Tk version are settled first.
  Complexity: M
  Note 2026-12-25: The targets are now PyInstaller 6.22.3 and Nuitka 4.4.4. The order is reversed too. This bump has to land before R-189's frozen build, because 6.21.0 can't freeze Tk 9.

- [ ] P2: R-200: Decide the FastMCP 4 and MCP SDK v2 migration on measured compatibility
  Why: FastMCP 4 is stable and the MCP Python SDK v1 line is on security fixes only, so the current caps pin the server to a maintenance branch. The blocked note recording FastMCP 4 as beta is stale, and the decision needs evidence rather than another deferral.
  Evidence: FastMCP 4.0.0 stable 2026-08-31 with 4.0.2 on 2026-09-02 (https://github.com/jlowin/fastmcp/releases); MCP Python SDK v2.1.1 on 2026-08-25 (https://github.com/modelcontextprotocol/python-sdk/releases); breaking changes at https://gofastmcp.com/getting-started/upgrading/from-fastmcp-3 remove server-initiated sampling and roots, restrict `ctx.elicit()` to the old protocol, move model fields to snake_case, and split background tasks into `fastmcp-tasks`; `pyproject.toml` caps `mcp>=1.28,<2.0` and `fastmcp>=3.4.1,<4.0`; the stale note is the 2026-08-21 update under R-106 in `Roadmap_Blocked.md`
  Touches: `pyproject.toml`, `bookmark_organizer_pro/mcp_server.py`, `bookmark_organizer_pro/services/mcp_auth.py`, `packaging/server.json`, `packaging/product_claims.json`, `tests/test_mcp_tools.py`, `Roadmap_Blocked.md`
  Acceptance: An isolated environment runs the existing MCP contract suite against fastmcp 4.0.2 with SDK v2 and records, per tool, whether schema, annotations, and auth metadata are identical; stdio and Streamable HTTP are exercised against both a current and a pre-2026-07-28 client; the report names every behavioral difference and every tool needing work; the outcome is either a migration landing with all 37 tools passing and the caps raised, or a written keep decision with the measured reasons; either way the stale beta note in `Roadmap_Blocked.md` is corrected. Depends on R-183 so a construction failure during the trial is visible rather than silent.
  Complexity: L
  Note 2026-12-25: FastMCP is at 4.2.11 and the MCP SDK at 2.4.1, and both need Python 3.11 or newer. Test nothing older than 4.2.11, which fixes a session mix-up (GHSA-6hqr-xhrp-282v). The 3.x line still gets fixes, 3.4.17 among them, so staying is a real option. The server has 40 tools now, not 37.

### P3

- [ ] P3: R-201: Give widgets accessible names and roles ahead of Tk 9.1
  Why: Tk widgets are largely invisible to Windows screen readers today, and the accepted Tcl proposal that changes this needs per-widget role and name metadata. Designing that metadata now turns the eventual upgrade into wiring rather than an audit of every surface.
  Evidence: Tcl TIP 733 "Add accessibility/screen reader support to Tk" is state Final, vote 7/0/0, targeted at Tcl-Version 9.1, adding a `tk accessible` command with an MSAA backend on Windows (https://core.tcl-lang.org/tips/doc/trunk/tip/733.md); Tk 9.0.4 only reached CPython Windows builds in 3.14.7 on 2026-08-05 so 9.1 is further out; `bookmark_organizer_pro/ui/tk_interactions.py:75` `_bop_accessible_name` is read only by the smoke test and is invisible to Narrator; the worst surface is `bookmark_organizer_pro/ui/graph_view.py:181`, a `tk.Canvas` with hand-rolled directional navigation and no accessible name
  Touches: `bookmark_organizer_pro/ui/components.py`, `bookmark_organizer_pro/ui/widget_controls.py`, `bookmark_organizer_pro/ui/treeview.py`, `bookmark_organizer_pro/ui/graph_view.py`, the modal helper from R-184, `tests/test_accessibility_contracts.py`
  Acceptance: Every interactive control built through the shared widget factories carries a declared role and an accessible name drawn from its visible label or an explicit override, stored on the widget rather than computed at render time; the graph canvas exposes a name and a role for the canvas and for the selected node; a contract test enumerates interactive widgets across the main window and every dialog and fails naming any without both; the metadata is inert on Tk 8.6 and 9.0 and costs no measurable render time; no behavior changes until a Tk 9.1 interpreter is available, at which point wiring `tk accessible` is a separate item.
  Complexity: M

- [ ] P2: R-204: Stop copying the whole library in memory on every save
  Why: One added bookmark costs about 2 seconds of CPU at 25,000 bookmarks on either backend, and close to half of it is `BookmarkManager` deep-copying every bookmark to keep a rollback copy. It hides the gain from SQLite writing only changed rows, so moving to SQLite doesn't make saves faster.
  Evidence: Measured 2026-12-25 with one `add_bookmark` at 25,000 records: JSON 4.1 s wall and 2.1 s CPU, SQLite 4.8 s and 1.7 s. A profile of the SQLite save put 6.8 of 14.6 profiled seconds in the `copy.deepcopy(mapping)` in `_record_committed_state` (`bookmark_organizer_pro/managers/bookmarks.py`), and most of the rest in `Bookmark.from_dict` and `to_dict` over every record in `SQLiteStorageManager.save`.
  Touches: `bookmark_organizer_pro/managers/bookmarks.py`, `bookmark_organizer_pro/core/sqlite_storage.py`, `benchmarks/bench_core.py`, `README.md`, `tests/test_storage_coordination.py`
  Acceptance: The rollback copy is refreshed only for records that changed since the last save, and a failed add, update, delete or nested batch still restores memory, revision and disk exactly, including when a caller edited a live `Bookmark` before the save; no write is delayed and the per-save backup stays; `incremental_add` is measured on both backends at 25,000 records before and after, and the README's sentence on save time is updated from the result. This is separate from R-179 in `Roadmap_Blocked.md`, which is about the file write itself.
  Complexity: M

## Research-Driven Additions (2026-12-25)

Line numbers refer to commit `7021596`. Check a line before relying on it.

### P0

- [ ] P0: R-206: Make an import report match what reached the library
  Why: A repeat import, a rollback or a failed save can report every row as added while the library holds none of them, which is worse than no count at all.
  Evidence: `bookmark_organizer_pro/services/import_sessions.py:292` returns the earlier report for a completed session, `:195` skips rows marked completed, `rollback()` at `:406` never resets row states, and `:212` marks a row completed before the surrounding `manager.batch()` saves. A probe that imported 3 links, deleted them and imported again got `added=3` with an empty library.
  Touches: `services/import_sessions.py`, the batch commit in `managers/bookmarks.py`, report text in `ui/import_center.py`, `tests/test_import_sessions.py`
  Acceptance: Importing a file, deleting its bookmarks and importing again ends with the bookmarks in the library. The same holds after a rollback, and after a save that fails once and is retried. In every case `added` equals the change in library size, and a row is recorded as done only after the batch has saved.
  Complexity: M

- [ ] P0: R-207: Store the address the user saved and match on a separate key
  Why: Quick Add, the CLI, MCP and the extension all store a rewritten address, so links into single-page apps lose their target and different pages merge into one bookmark.
  Evidence: `bookmark_organizer_pro/managers/bookmarks.py:1486` computes `clean = normalize_url(url)` and `:1510` stores it. `utils/url.py:130` drops the fragment. A probe reduced a Gmail message link to the inbox and an Element room link to the bare host. https://github.com/shaarli/Shaarli/issues/1444 asks only for a warning in the hash-route case, never a skip.
  Touches: add and duplicate paths in `managers/bookmarks.py`, `utils/url.py`, the JSON and SQLite duplicate indexes, importers, `tests/test_core.py`
  Acceptance: Adding a URL through each of the four surfaces stores it exactly as given, apart from known tracking parameters. The normalized form is used only as the duplicate key. Fragments beginning `#/` or `#!` stay in that key, so two routes on one host remain two bookmarks, and a plain in-page anchor still matches its page. Existing libraries are not rewritten.
  Complexity: M

- [ ] P0: R-208: Reject MCP HTTP requests the token check cannot read
  Why: The token check waves through any body it cannot decode as UTF-8, and the SDK then parses the same bytes, so a write tool can be called with no token.
  Evidence: In `bookmark_organizer_pro/mcp_server.py` the request-auth helper returns `None`, meaning allow, from `except (UnicodeDecodeError, json.JSONDecodeError)` and from `if not isinstance(payload, dict)`. A function-level probe got 401 for a UTF-8 `delete_bookmark` call and a pass for the same call in UTF-16. Two other local MCP servers drew DNS rebinding advisories late in 2026 (GHSA-833v-v58w-294h in Todoist's server, GHSA-8wrm-97hg-3347 in FastMCP itself, whose 3.x range of 3.4.3 to 3.4.13 includes the 3.4.7 pinned here).
  Touches: the HTTP auth path in `mcp_server.py`, `tests/test_mcp_tools.py`, `tests/test_hardening.py`
  Acceptance: With a token configured, bodies in utf-16-le, utf-32-le and UTF-8 with a BOM, a batch list and a non-object body all get 400 or 401 and never reach a tool. A well-formed UTF-8 request with the token still works. One test per server, REST and MCP, sends a foreign Host and a foreign Origin and is refused.
  Complexity: S

- [ ] P0: R-209: Keep a category rename from flattening its subcategories
  Why: Renaming "Work" moves every bookmark in "Work / Python" into the renamed parent, and a rename onto an existing name merges two categories without a word.
  Evidence: `bookmark_organizer_pro/app_mixins/categories.py:244` and `ui/management_dialogs.py:308` loop over `get_bookmarks_by_category(old_name)`, which includes rows whose `parent_category` is the old name (`managers/bookmarks.py:857-866`), and set `category = new_name` on each. Both ignore the return value of `rename_category()`. The sidebar delete at `app_mixins/categories.py:265-293` moves nested bookmarks with no recovery, while the Categories dialog uses `services/category_delete_recovery.py`.
  Touches: one rename method in `managers/bookmarks.py`, `app_mixins/categories.py`, `ui/management_dialogs.py`, `services/category_delete_recovery.py`, `tests/test_maintenance_flows.py`
  Acceptance: After renaming a parent, every child category keeps its own name and its `parent_category` follows the rename, in one save. Renaming onto an existing name changes nothing and says why. Both delete paths go through the recovery class and can be undone.
  Complexity: S

- [ ] P0: R-210: Raise the dependency floors that have published fixes
  Why: Seven locked packages sit inside advisory ranges, and the audit the project runs cannot see several of them.
  Evidence: `pylock.toml` pins Pillow 12.3.0 (GHSA-78g4-xqwv-q3g8 and GHSA-9v9v-9qvf-h2hj, fixed in 13.0.0), urllib3 2.7.0 (GHSA-vxq7-64xx-v4gw fixed in 2.8.0, GHSA-3964-798m-7ccq fixed in 2.8.1), certifi 2026.7.22 (GHSA-6q48-6c7w-9gw2, critical, fixed in 2026.10.18), soupsieve 2.9.2 (GHSA-mmhr-3c5m-f64f, fixed in 4.0), mcp 1.29.1 (GHSA-qx49-fqc8-xw99, fixed in 1.30.0), lxml 6.1.3 (GHSA-59qx-3jjv-x996, fixed in 6.2.0) and fastmcp 3.4.7 (GHSA-8wrm-97hg-3347, fixed in 3.4.14). `scripts/dependency_vulnerability_audit.py:62-71` runs `pip_audit --locked` on PyPI's feed, which carries none of the lxml advisories. Pillow 13.0.0 needs Python 3.11 and soupsieve 4.0 needs 3.11.5, so this follows the 3.10 removal in R-189.
  Touches: `pyproject.toml` floors, `pylock.toml` through `scripts/package_contract_audit.py --update-lock`, the floor test in `tests/test_packaging.py`, `scripts/dependency_vulnerability_audit.py`
  Acceptance: The lock and the floors are at or above Pillow 13.0.0, urllib3 2.8.1, certifi 2026.10.19, soupsieve 4.0, lxml 6.2.1, mcp 1.30.0 and fastmcp 3.4.17. The floor test names each one. The audit script also queries OSV, so a fix with no PyPI advisory entry is reported. The touched suites pass on the new lock.
  Complexity: M

- [ ] P0: R-211: Stop bundled libraries from calling out on their own
  Why: The README says nothing reaches the network by itself, and two dependencies do or soon will.
  Evidence: The installed `fastmcp/utilities/version_check.py:16` holds `PYPI_URL = "https://pypi.org/pypi/fastmcp/json"`, reached from the server banner unless `show_banner` is off (`fastmcp/server/mixins/transport.py:88-89`). Neither `run()` call in `mcp_server.py` (`:2544`, `:2571`) sets it. ONNX Runtime defaults its native builds to telemetry from 1.31.0 (https://github.com/microsoft/onnxruntime/pull/32384), and fastembed turned it off for its own users (https://github.com/qdrant/fastembed/pull/892). No file in the repository sets `ORT_DISABLE_TELEMETRY`, `HF_HUB_DISABLE_TELEMETRY` or `FASTMCP_CHECK_FOR_UPDATES`. `README.md:680-709` holds the claim.
  Touches: `mcp_server.py`, `services/embeddings.py`, the desktop, CLI and MCP entry points, the `[ai]` extra in `pyproject.toml`, the README network inventory, `tests/test_egress.py`
  Acceptance: Both FastMCP `run()` calls pass `show_banner=False` and the update check is off. `ORT_DISABLE_TELEMETRY=1` and `HF_HUB_DISABLE_TELEMETRY=1` are set before any AI import in every entry point. A test asserts the environment and the `run()` arguments. The README inventory lists the model download as the only call an AI feature makes by itself. This lands before any onnxruntime bump.
  Complexity: S

### P1

- [ ] P1: R-212: Remove the root-level accelerators
  Why: Ctrl+A then Delete in the search box trashes every visible bookmark, and the product's own input rule allows only Tab, Enter, Escape and the arrow keys.
  Evidence: `bookmark_organizer_pro/app.py:194-209` binds sixteen accelerators on the root window with no focus check, including `<Control-a>` at `:200` and `<Delete>` at `:208`. `_delete_selected` (`app_mixins/bookmark_crud.py:139`) acts at once. Both extension manifests suggest Ctrl+Shift+B (`browser-extension/manifest.json:41-47`), and the README carries a shortcut table.
  Touches: `app.py`, menu labels in `ui/` that print accelerator text, both extension manifests, the README shortcut table, `tests/test_immediate_actions.py`
  Acceptance: With focus in the search box, Ctrl+A and Delete change only the text. No root-level key binding remains apart from Escape and the navigation keys. Every action those keys reached is still reachable by Tab and Enter through a menu or a button. The manifests carry no suggested key. A source test fails on a new root-level accelerator.
  Complexity: S

- [ ] P1: R-213: Keep an offline or blocked link check from marking links broken
  Why: A scan with no internet, or from home against work-only hosts, flips the broken filter and the dashboard count for the whole library.
  Evidence: `bookmark_organizer_pro/link_checker.py:197-205` returns `(False, 0)` for DNS and connection errors and `(False, 408)` for timeouts, and `:137` does the same for private addresses. `services/dead_link_scanner.py:241-245` then writes `is_valid = False` for everything except 429 and 503, although its own docstring says a host that never answered "has not told us the link is dead". A user whose work bookmarks sit behind a VPN reports a home scan that "marks them all as 'dead'" (https://old.reddit.com/r/chrome_extensions/comments/1r19m2f/i_built_a_free_extension_to_find_and_remove_dead/odln3gu/). start.me does not flag timeouts or sign-in pages (https://support.start.me/en/articles/9182823-broken-link-checker-pro).
  Touches: `link_checker.py`, `services/dead_link_scanner.py`, `ui/dead_links.py`, `search.py` status filters, `tests/test_dead_link_workspace.py`
  Acceptance: With every connection refused, no bookmark's `is_valid` changes, and the scan stops after the first ten hosts fail to connect with a message that the PC looks offline. A private or intranet host is skipped with a reason and can be excluded by domain. A link is marked broken only after two failed checks at least twelve hours apart. Replies of 401 and 403 and challenge pages are reported as needing sign-in, never as broken.
  Complexity: M

- [ ] P1: R-214: Offer a new address only for a permanent redirect
  Why: A working bookmark that sends signed-out visitors to a login page is listed with the login page as its suggested new address, and one click applies that to a whole selection.
  Evidence: `bookmark_organizer_pro/link_checker.py:154` follows 301, 302, 303, 307 and 308 alike and keeps only the final URL. `services/dead_link_scanner.py:504` stores any redirect as `replacement_url`, and `ui/dead_links.py:587` applies it.
  Touches: `link_checker.py`, `services/dead_link_scanner.py`, `ui/dead_links.py`, `tests/test_dead_link_workspace.py`
  Acceptance: A 302 to `/login` is neither listed nor offered. A chain made only of 301 and 308 hops produces a suggestion. The status of each hop is stored with the record.
  Complexity: S

- [ ] P1: R-215: Refuse error pages and walls when saving a page copy or reader text
  Why: A 404, a bot check or a sign-in page can replace the last good offline copy and be stored as the article.
  Evidence: `bookmark_organizer_pro/services/snapshot.py:1210-1232` records the HTTP status and never rejects on it, and `_commit_capture` at `:764-860` checks neither status nor content. History keeps ten versions (`services/snapshot_history.py:70`), so repeated walled captures can push out the last good one. `services/ingest.py:242-289` never checks for a 2xx reply, `:263` resolves each redirect against the original URL, and `_store_extracted` at `:301` is not atomic. Karakeep fixed the same class in https://github.com/karakeep-app/karakeep/pull/3494, and https://github.com/linkwarden/linkwarden/issues/907 has 14 reactions.
  Touches: `services/snapshot.py`, `services/snapshot_history.py`, `services/ingest.py`, the wall patterns now private to `services/ai_tools.py`, the reader suitability service, `tests/test_extraction_fixtures.py`
  Acceptance: Re-capturing a URL that now returns 404, 5xx or a known bot or sign-in wall keeps the previous copy current, records the reason and offers retry. Reader extraction stores nothing for a non-2xx reply, follows a two-hop relative redirect to the right host and writes atomically. The wall patterns and the suitability verdict are shared by both paths.
  Complexity: M

- [ ] P1: R-216: Sanitize every saved page before it opens
  Why: Copies made by the Python and Playwright backends open from `file://` with event handlers, iframes, forms and, for Playwright, scripts intact, while the README says saved HTML is sanitized.
  Evidence: `open_snapshot_file` at `bookmark_organizer_pro/services/snapshot.py:343` opens the file in the browser. The Python backend strips only `<script>` tags (`:1302`), the Playwright backend stores raw `page.content()` (`:1222`), and only extension captures get the sanitizer and a CSP (`:870`). `README.md:328` holds the claim. Linkwarden's stored XSS from an uploaded archive is the same class (GHSA-fjvg-mch3-j3vg).
  Touches: `services/snapshot.py`, the extension-capture sanitizer it already contains, `tests/test_hardening.py`
  Acceptance: A page carrying an `onload` handler, an iframe, a form, a meta refresh and a `<script>` keeps none of them, whichever backend made the copy. Every stored copy carries the CSP meta tag. Copies written before this change are sanitized when opened.
  Complexity: M

- [ ] P1: R-217: Decode fetched pages by their real character set
  Why: Pages and feeds that declare no charset in the header are stored as mojibake, and that text then feeds search and embeddings.
  Evidence: `bookmark_organizer_pro/utils/metadata.py:94`, `services/ingest.py:289`, `services/snapshot.py:1254` and `services/rss_feeds.py:336` take the `requests` text default, which is ISO-8859-1 for `text/*` with no charset. A probe turned "Café Zürich" into "CafÃ© ZÃ¼rich".
  Touches: one shared decoder in `utils/`, the four call sites, `tests/test_extraction_fixtures.py`
  Acceptance: One decoder (header charset, BOM, meta or XML declaration, UTF-8, then a fallback) serves all four paths. A UTF-8 page and a UTF-8 feed served with no charset header keep their accents through title, extracted text, page copy and feed import.
  Complexity: S

- [ ] P1: R-218: Follow redirects for page titles and never overwrite a title the user wrote
  Why: A redirect stores "301 Moved Permanently" as the title, and a metadata refresh replaces titles and descriptions the user typed.
  Evidence: `bookmark_organizer_pro/utils/metadata.py:62-63` sets `allow_redirects=False` and then calls `raise_for_status()`, which lets a 3xx through. `app_mixins/app_shell.py:928-938` and `cli.py:2007-2013` assign every fetched field that differs, while the manager's own `fetch_metadata_for_bookmark` (`managers/bookmarks.py:1041`) fills only blanks.
  Touches: `utils/metadata.py`, `app_mixins/app_shell.py`, `cli.py`, `tests/test_core.py`
  Acceptance: A 301 to a page titled "Real" yields "Real". A 404 yields no title. A custom title and description survive a metadata refresh from the timeline and from the CLI.
  Complexity: S

- [ ] P1: R-219: Put every user data file in the recovery bundle
  Why: The "full-library" bundle leaves out the user's organization rules and extraction repairs.
  Evidence: `LIBRARY_FILES` in `bookmark_organizer_pro/services/recovery_bundle.py` lists the retired `smart_tag_rules.json` and omits `organization_rules.json` (`services/organization_rules.py:409`) and `extraction_repairs.json` (`services/extraction_repairs.py:42`).
  Touches: `services/recovery_bundle.py`, a data-file registry beside it, `tests/test_recovery_bundle.py`
  Acceptance: A create and restore round trip into an empty folder brings back rules and repairs. The list comes from one registry in which every data file is marked included or excluded with a reason, and a new unregistered data file fails a test. A SQLite library is captured through `sqlite3.Connection.backup()` so a live write-ahead log cannot be left behind.
  Complexity: S

- [ ] P1: R-220: Keep the MCP and REST servers on the current library
  Why: The servers answer from a stale copy until they write, some of their edits raise a conflict, and the desktop drops a conflicting edit behind a generic crash toast.
  Evidence: Only the desktop starts the file watcher (`bookmark_organizer_pro/app.py:188`). Six MCP tools change a live object and call `save_bookmarks()` with no sync (`mcp_server.py:812`, `:1570`, `:1588`, `:1598`, `:1608`, `:1621`). `add_bookmark_result` checks duplicates before the sync (`managers/bookmarks.py:1502-1516`), so two processes can store one URL twice. No desktop code catches `StorageConflictError`.
  Touches: `managers/bookmarks.py`, `mcp_server.py`, `services/api.py`, the desktop save paths in `app_mixins/`, `tests/test_storage_conflicts.py`
  Acceptance: With two managers on one library file, an add in one appears in a search in the other, a pin toggle from the second succeeds, and adding the same URL in both yields one row. A conflict in the desktop retries once and, if it still fails, tells the user which edit was not saved.
  Complexity: M

- [ ] P1: R-221: Accept browser saves from the desktop app
  Why: The extension tells people to start the app, and starting the app does not start the API it needs, so anyone on the packaged build has to open a terminal.
  Evidence: `BookmarkAPI(` is constructed only at `bookmark_organizer_pro/cli.py:2936`. The extension's messages say "Start the app or run: bop api-server" (`browser-extension/options.js:167`, `popup.js:192`, `sidepanel.js:454`).
  Touches: `services/api.py`, `app_mixins/lifecycle.py`, Settings, the README extension section, `tests/test_browser_extension.py`
  Acceptance: A Settings switch, "Accept saves from the browser", runs the API inside the desktop process on the shared manager. With it on, an extension save appears in the open window with no terminal. A status line shows running, stopped or port in use. The switch is off by default and its state persists.
  Complexity: M

- [ ] P1: R-222: Answer REST failures with JSON and log the cause
  Why: Every handler exception is logged at debug level as a client disconnect, so a storage conflict or a bug just drops the connection.
  Evidence: `handle_error` at `bookmark_organizer_pro/services/api.py:407-409`. `do_GET` (`:778`) and `do_DELETE` (`:1355`) have no outer handler. A BrokenPipe traceback was hidden this way during a test run on 2026-12-25. `:633` and `:1409` send `Access-Control-Allow-Origin: null`, which is the origin of a sandboxed frame.
  Touches: `services/api.py`, `tests/test_core.py` REST cases
  Acceptance: A forced `StorageConflictError` in DELETE returns JSON with status 503 and logs the traceback at error level. Any other handler exception returns 500. A real client disconnect is still logged quietly. No response carries `Access-Control-Allow-Origin: null`.
  Complexity: S

- [ ] P1: R-223: Bind the API port exclusively on Windows
  Why: Another local process can bind the same loopback port and receive the extension's bearer token.
  Evidence: `_BoundedThreadingHTTPServer` at `bookmark_organizer_pro/services/api.py:302` inherits `allow_reuse_address` from the standard library. A probe on Python 3.12 and 3.13 bound a second socket to the live port.
  Touches: `services/api.py`, `tests/test_hardening.py`
  Acceptance: A second bind to the live port fails. A busy port at startup is reported in plain words with the port number.
  Complexity: S

- [ ] P1: R-224: Report every extension save outcome
  Why: A right-click save can fail with no sign at all, a queued save silently loses its page copy, and a duplicate discards the notes and tags the user just typed under a success message.
  Evidence: `browser-extension/background.js:108`, `:111` and `:132` return `not_configured`, `unsupported_url` or `failed`, and the click handler only refreshes the queue badge (`:158-163`). "Save link" stores the tab's title for the linked URL (`:149-150`). `normalizePendingSave` (`shared.js:694`) omits `browser_snapshot`. A failed page capture is reported as an API failure (`popup.js:156`, `sidepanel.js:417`). On 409 the typed notes, tags and read-later flag are dropped (`popup.js:186`, `sidepanel.js:448`).
  Touches: `browser-extension/background.js`, `shared.js`, `popup.js`, `sidepanel.js`, `services/api.py`, `tests/test_browser_extension.py`
  Acceptance: Each context-menu outcome changes the action badge or title, and an unpaired browser opens Options. A saved link never carries the tab's title. A save whose page copy fails is stored without the copy and says so. On 409 the popup offers to add the typed tags and notes to the existing bookmark. One test per case checks the stored record and the message.
  Complexity: M

- [ ] P1: R-225: Fail `bop import` loudly and drop foreign file paths
  Why: The CLI prints a check mark and exits 0 for a file it could not read, and a shared JSON file can point a bookmark at any text file on the PC, which export and AI summaries then read.
  Evidence: `import_json_file` returns `(0, 0)` on a parse error, a UTF-8 BOM included (`bookmark_organizer_pro/managers/bookmarks.py:754-759`), and `cli.py:1236` prints "Imported 0 bookmarks" while `README.md:283` promises exit code 1. The same function keeps `snapshot_path`, `extracted_text_path`, `screenshot_path` and `youtube_transcript_path` (`:785`), and `services/zip_export.py:37`, `services/dup_hybrid.py:75` and `services/citation_summarizer.py:128` follow them without confining them to the data folder.
  Touches: `managers/bookmarks.py`, `cli.py`, one `resolve_owned_artifact()` used by the three readers, `tests/test_cli.py`
  Acceptance: A truncated JSON file exits 1 with the reason on stderr. A file with a BOM imports. Importing a record whose `extracted_text_path` names any existing file leaves the field empty. `zip-export` contains only files under the data folder.
  Complexity: S

- [ ] P1: R-226: Make purge safe and keep the window responsive
  Why: Emptying Trash freezes every screen that reads the library, can leave rows whose files are already gone, and keeps a full-library archive each time with nothing pruning them.
  Evidence: `bookmark_organizer_pro/managers/bookmarks.py:1197` holds the manager lock while the bundle is built and verified (`:1281`). Files are unlinked at `:1332` before the record save at `:1350`. One artifact path outside the data folder makes `_owned_artifact_paths` (`:1178`) raise and blocks "Purge all". Nothing prunes `backups/trash/trash_purge_*.zip`.
  Touches: `managers/bookmarks.py`, `services/recovery_bundle.py`, `ui/trash.py`, `tests/test_recovery_workflows.py`
  Acceptance: Reads from the UI return during a purge of a large library. An injected save failure loses no files. One foreign path is skipped and reported while the rest purge. Only the last five purge bundles are kept, and each holds only the purged records and their files.
  Complexity: M

- [ ] P1: R-227: Read real Arc sidebar files
  Why: Arc has shut down, its users are looking for a way out, and the importer here returns nothing from a real file without saying so.
  Evidence: "Arc was sunset on December 22, 2026" (https://resources.arc.net/hc/en-us/articles/44412972248471-Arc-Sunset-Key-Dates-and-What-to-Expect). A real `StorableSidebar.json` nests links under `sidebar.containers[]`, with items that alternate id strings and objects and folders linked by `parentID` and `childrenIds` (https://dev.to/linkguardtools/arc-shuts-down-on-22-december-and-its-sidebar-is-a-swift-dictionary-dump-not-a-bookmark-file-3ejp, and `main.py` in https://github.com/ivnvxd/arc-export). `bookmark_organizer_pro/importers_extra.py:628` reads only a top-level `sidebarItems` or `items`, and the fixtures in `tests/test_services.py` use invented shapes.
  Touches: `importers_extra.py`, `ui/import_center.py`, `tests/test_services.py`, the README import list
  Acceptance: A fixture built to the documented layout imports every link with its Space and folder as the category. A file that parses to zero links reports that plainly. The Import Center looks for the file under `%LOCALAPPDATA%\Packages\TheBrowserCompany.Arc_*`. The README stops listing Arc among shut-down services with wrong dates.
  Complexity: S

- [ ] P1: R-228: Import Edge Collections
  Why: Microsoft removed Collections and carries only plain URLs into Favorites, and people are asking how to get the rest back.
  Evidence: "Collections is no longer available starting with Microsoft Edge version 149, released on June 04th, 2026" (https://support.microsoft.com/en-us/edge/organize-your-ideas-with-collections-in-microsoft-edge). A recovery question shows "Same question (80+)" (https://learn.microsoft.com/en-us/answers/questions/5912670/how-do-i-recover-all-of-my-collections-in-microsof). The data usually remains in `%LOCALAPPDATA%\Microsoft\Edge\User Data\<profile>\Collections\collectionsSQLite`, with tables `collections`, `items` and `collections_items_relationship` (https://contextbolt.com/blog/edge-collections-gone/, one vendor's inspection). Nothing in this repository reads it.
  Touches: `importers.py` `BrowserProfileImporter`, `importers_extra.py`, `cli.py` `import-browser`, `ui/import_center.py`, `tests/test_import_sessions.py`
  Acceptance: `bop import-browser edge-collections` and an Import Center card copy the database, open the copy read-only and create one category per collection with note text carried into notes. Every Edge profile is searched. A missing or unreadable database gives a clear message. The schema is checked against a real file before the README claims support.
  Complexity: M

- [ ] P1: R-229: Limit image decoding to the formats a favicon uses
  Why: Remote bytes reach every decoder Pillow ships, and that is where its 2026 advisories sit.
  Evidence: `bookmark_organizer_pro/services/favicons.py:461-471` calls `Image.open(BytesIO(raw))` with no `formats=` list. GHSA-9v9v-9qvf-h2hj (WMF and EMF on Windows) and GHSA-78g4-xqwv-q3g8 (JPEG 2000) are both reachable from `Image.open`.
  Touches: `services/favicons.py`, `ui/workflow_quick_add.py`, `ui/management_dialogs.py`, `ui/treeview.py`, `tests/test_hardening.py`
  Acceptance: Every `Image.open` on fetched or imported bytes passes a format list of PNG, ICO, GIF, JPEG, WEBP and BMP. A WMF payload is refused before decoding. Favicons in those six formats still load.
  Complexity: S

- [ ] P1: R-230: Declare keyring and show where keys are stored
  Why: A plain install has no keyring package, so AI keys fall back to a file protected by permissions alone, and nothing on screen says so.
  Evidence: `bookmark_organizer_pro/ai.py:399` and `services/api.py:210` import `keyring`, which `pyproject.toml` never declares. It arrives only through FastMCP. Any keyring failure returns `False` silently (`ai.py:406-416`) and the key goes to `ai_config.json`.
  Touches: `pyproject.toml`, `packaging/` dependency manifests, `ai.py`, Assistant Settings, `tests/test_packaging.py`
  Acceptance: A plain `pip install .` stores an AI key in Windows Credential Manager. Assistant Settings shows "Stored in Windows Credential Manager" or "Stored in a file on this PC" from the real outcome. A forced keyring failure shows the file message.
  Complexity: S

- [ ] P1: R-231: Move the release build to Python 3.14
  Why: The verified lock targets an interpreter line whose last Windows installer is from 2024, so a frozen build cannot receive the standard-library fixes shipped since.
  Evidence: `packaging/release_manifest.json:20` pins the lock to Python 3.11. PEP 664 names 3.11.9 of 2024-04-02 as the "Final regular bugfix release with binary installers" (https://raw.githubusercontent.com/python/peps/main/peps/pep-0664.rst). On 3.11.9 the 6to4 form of loopback, `2002:7f00:1::`, reports `is_global True` and passes the guard at `bookmark_organizer_pro/url_utils.py:44-67`, while 3.13.17 blocks it (reproduced 2026-12-25). Python 3.14 keeps binary installers through 3.14.16, expected on 2027-10-05 (https://raw.githubusercontent.com/python/peps/main/peps/pep-0745.rst). The suite ran on 3.14.10 with Tk 9.0.4 on 2026-12-25.
  Touches: `pylock.toml`, `packaging/release_manifest.json`, `scripts/build_release.py`, `url_utils.py`, README build section, `tests/test_packaging.py`, `tests/test_egress.py`
  Acceptance: `pylock.toml` is regenerated and verified for Python 3.14 on win32, the manifest's lock entry says 3.14, and a frozen artifact built from it passes the artifact smoke. The SSRF guard unwraps 6to4 addresses itself, with a test for `2002:7f00:1::`, so its answer no longer depends on the interpreter. Follows R-198 and R-189. This item cuts no release.
  Complexity: L

- [ ] P1: R-232: Run AI search off the UI thread and show its failures
  Why: With natural-language search on, typing stalls on every keystroke, and a provider error returns the whole library, which looks like everything matched.
  Evidence: `bookmark_organizer_pro/app_mixins/bookmarks.py:165` calls the model on the Tk thread 200 ms after each keystroke (`app_mixins/filters.py:186`). Any error returns the unfiltered list (`filters.py:139-140`).
  Touches: `app_mixins/bookmarks.py`, `app_mixins/filters.py`, the search status line, `tests/test_maintenance_flows.py`
  Acceptance: With a provider that sleeps five seconds the window stays responsive. The query is translated on Enter in a worker and the translation is cached. A provider error shows a message in the search status line, never the full list.
  Complexity: S

- [ ] P1: R-233: Keep large imports linear
  Why: Import time grows faster than the row count and the library stays locked the whole time.
  Evidence: Each row loads the whole session ledger (`bookmark_organizer_pro/services/import_sessions.py:197`), rewrites it with a backup (`:203`, `:212`) and, with progress on, loads it again (`:216`). A probe measured 0.6, 1.5 and 3.7 CPU seconds for 100, 200 and 400 rows. All of it runs inside `manager.batch()`, which holds the manager lock.
  Touches: `services/import_sessions.py`, `benchmarks/bench_core.py`, `tests/test_import_sessions.py`
  Acceptance: Row states are kept in memory and checkpointed every 500 rows. A 5,000-row import case in `benchmarks/bench_core.py` passes the existing linear-growth gate. The UI can read the library while an import runs. Lands with or after R-206, which touches the same ledger.
  Complexity: M

- [ ] P1: R-234: Give every edit an Undo in its toast
  Why: The product acts at once with no confirmation, which only works when the action can be undone, and today only Delete and the dead-link fixes can.
  Evidence: `command_stack.execute` has two callers (`bookmark_organizer_pro/app_mixins/bookmark_crud.py:149`, `ui/dead_links.py:544`), and the bulk command classes in `commands.py` are unused. The README promises "Full command history for all operations". `CommandStack.undo` pops before it runs, so a failed undo loses the step. AI undo (`services/ai_snapshot.py:37-45`) omits `description` and `ai_confidence` and writes old values over later edits, and "Accept suggested tags" (`app_mixins/ai_menu_data.py:88`) takes no snapshot.
  Touches: `commands.py`, `managers/bookmarks.py`, `ui/feedback.py`, `services/ai_snapshot.py`, the AI mixins, `tests/test_immediate_actions.py`
  Acceptance: Moving 50 bookmarks and pressing Undo in the toast restores every category in one save. Move, tag, bulk categorize, edit and pin are all undoable. A failed undo keeps its step. Undoing an AI run restores only fields that still hold the AI's value, so a title edited afterward survives.
  Complexity: M

### P2

- [ ] P2: R-235: Scope ambiguous tracking parameters to named hosts
  Why: Names like `ref`, `source` and `feature` are real page parameters on many sites, so stripping them everywhere merges different pages and rewrites stored addresses.
  Evidence: `TRACKING_PARAMS` in `bookmark_organizer_pro/utils/url.py` strips `ref`, `source`, `feature`, `si` and `pp` on every host. `clean_url()` at `models/bookmark.py:214-231` keeps a second, different list, drops blank parameters and rewrites stored URLs from "Clean Tracking Parameters". ClearURLs and Brave both scope such names per host (https://github.com/ClearURLs/Rules, https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/clean-urls.json).
  Touches: `utils/url.py`, `models/bookmark.py`, `managers/bookmarks.py`, `tests/test_core.py`
  Acceptance: One shared table strips `utm_*`, `fbclid`, `gclid` and their kind everywhere and strips ambiguous names only on listed hosts. Blank parameters are kept. "Clean Tracking Parameters" previews each change before writing. Two repository URLs that differ only in `?ref=` stay two bookmarks. Follows R-207.
  Complexity: M

- [ ] P2: R-236: Back up and restore everything from the desktop
  Why: A full backup and six export formats exist only on the command line, and "an easy way to export everything manually to a file" is what users ask of any bookmark tool (https://news.ycombinator.com/item?id=49630480).
  Evidence: No screen under `bookmark_organizer_pro/app_mixins/` or `ui/` creates or restores a recovery bundle. The desktop restore dialog lists only library-file backups. Atom, JSON Feed, OPDS, graph, Obsidian and ZIP export and `encrypt` have no desktop caller.
  Touches: `services/recovery_bundle.py`, the restore dialog, `ui/workflow_selective_export.py`, Settings, `tests/test_recovery_workflows.py`
  Acceptance: Settings offers "Back up everything" and "Restore" on a worker thread, with the dry-run report shown first. A bundle made and restored from the desktop matches the CLI result. The export dialog lists every format the CLI can write. Follows R-219.
  Complexity: M

- [ ] P2: R-237: Tighten the MCP tool surface
  Why: Write tools truncate silently, several carry no destructive hint, page text goes to a client unmarked, and tools have no titles.
  Evidence: `t_update_bookmark` (`bookmark_organizer_pro/mcp_server.py:1570-1585`) cuts notes to 5,000 and descriptions to 2,000 characters without saying so, cannot clear a field and does not set `modified_at`. `export_to_obsidian` (`:1403`), `export_zip`, `create_flow`, `append_to_flow` and `relink` are missing from the hint list at `:268`. `get_extracted_text` returns page text with no untrusted-content marking. Karakeep added titles and complete annotations to every tool (https://github.com/karakeep-app/karakeep/pull/3650), and a Linkwarden server offers allow and deny lists (https://github.com/ni-c/linkwarden-mcp). A 1.6 KB search string cost another project tens of seconds (GHSA-pm58-g35h-w85q).
  Touches: `mcp_server.py`, `services/mcp_auth.py`, `search.py`, `services/api.py`, `tests/test_mcp_tools.py`
  Acceptance: Over-long input is rejected with the limit named. An explicit null clears a field. Every tool has a title and every writer a hint, checked by a test that lists the tools that write. Page text returned to a client is wrapped the way the AI prompts already wrap it. A setting exposes only named tools. Search input over REST and MCP is capped in length and term count.
  Complexity: M

- [ ] P2: R-238: Replace blocking success boxes with toasts
  Why: The interface rule is immediate action with toast feedback, and success still opens a modal box in many places.
  Evidence: 18 `messagebox.showinfo` calls under `bookmark_organizer_pro/` on 2026-12-25, among them `app_mixins/ai_menu_data.py:111`, `:172`, `:336`, `:393`, `app_mixins/ai_titles.py:146`, `:260` and `ui/workflow_selective_export.py:467`. The favicon proxy consent at `app_mixins/tools.py:198` is a confirmation dialog.
  Touches: the AI mixins, `ui/workflow_selective_export.py`, `app_mixins/tools.py`, `ui/feedback.py`, `tests/test_immediate_actions.py`
  Acceptance: No success path opens a modal box. The favicon proxy choice becomes a setting and the action runs at once. A source test allows only an approved list of `messagebox` calls.
  Complexity: M

- [ ] P2: R-239: Remember the window layout and correct Tk scaling
  Why: The window opens larger than a 1366x768 screen every time, forgets zoom, sort and column widths, and may size text wrongly on scaled displays.
  Evidence: `bookmark_organizer_pro/app.py:115` sets `1540x980` and `:163` resets zoom to 115. Sort and column widths are not saved. `launcher.py:91` computes `dpi / 96.0` for `tk scaling`, whose unit is pixels per point, so the visual effect needs live validation.
  Touches: `app.py`, `launcher.py`, `SettingsStore`, `ui/treeview.py`, `scripts/visual_regression_smoke.py`
  Acceptance: Geometry clamped to the visible screens, zoom, sort column and column widths come back after a restart. Scaling uses `dpi / 72` with zoom starting at 100, and body text measures the same physical height at 100% and 150% in a hidden-desktop capture.
  Complexity: S

- [ ] P2: R-240: Make the scheduled link check reachable and keep its verdicts
  Why: The setting that turns the schedule on is read and never written, and a scheduled scan changes rows in memory without saving them.
  Evidence: `dead_link_scan_interval_hours` is read at `bookmark_organizer_pro/app_mixins/lifecycle.py:262` and written nowhere. The scan it starts changes `is_valid` on live rows from a worker and never saves the library.
  Touches: `app_mixins/lifecycle.py`, Settings, `services/dead_link_scanner.py`, `tests/test_dead_link_workspace.py`
  Acceptance: Settings holds the interval beside the page-copy schedule. A scan started by it saves through the manager and its results survive a restart. Follows R-213.
  Complexity: S

- [ ] P2: R-241: Close the remaining races and unsafe writes
  Why: Four small defects can hand one client another's warnings, kill the reload thread for good, hold a worker past its deadline and leave a half-written export.
  Evidence: `last_diagnostics` is shared state on the search engine, read after the search in threaded servers (`bookmark_organizer_pro/mcp_server.py:684`, `services/api.py:1017`). The file watcher parses the whole library every five seconds, and an exception in `_load_bookmarks` ends its thread (`managers/bookmarks.py:465-479`). The 120-second deadline is not checked while a body streams (`services/egress.py:228-238`). CSV, Markdown, TXT and URL exports write in place (`managers/bookmarks.py:1764`, `:1788`, `:1831`, `:1845`) and the Markdown total counts trashed rows (`:1791`).
  Touches: `search.py`, `mcp_server.py`, `services/api.py`, `managers/bookmarks.py`, `services/egress.py`, `tests/test_egress.py`, `tests/test_core.py`
  Acceptance: Search returns its diagnostics with its results. The watcher checks size and modified time before parsing and survives a load error. A slow-drip body is cut at the deadline. The four exports write through a temporary file and `os.replace`, and the Markdown count leaves out Trash.
  Complexity: M

- [ ] P2: R-242: Start child processes without a console window
  Why: A windowed build can flash a console when it sets file permissions, fetches a transcript or talks to Ollama, and the permission step may fail on work accounts.
  Evidence: `subprocess.run` without `CREATE_NO_WINDOW` at `bookmark_organizer_pro/services/private_files.py:41`, `services/youtube_transcript.py:152` and `services/ollama_manager.py:71`. `services/private_files.py:35-41` grants access to the bare `%USERNAME%`, which `icacls` may not resolve on Entra or domain accounts. Needs live validation.
  Touches: the three services, `tests/test_hardening.py`
  Acceptance: All three calls pass `CREATE_NO_WINDOW` with explicit standard handles on Windows. `icacls` grants to the current user's SID. Saving an AI key from the frozen build shows no console.
  Complexity: S

- [ ] P2: R-243: Honor or refuse a remote Ollama address in plain sight
  Why: Assistant Settings offers a Server field, and any address that is not local is silently replaced with localhost.
  Evidence: `bookmark_organizer_pro/ai.py:326-328` rewrites a non-local URL and only logs it.
  Touches: `ai.py`, Assistant Settings, `tests/test_ai_settings.py`
  Acceptance: Entering `http://192.168.1.20:11434` either works after one plain line saying traffic leaves this PC, or the field refuses it with the reason. Nothing is rewritten silently.
  Complexity: S

- [ ] P2: R-244: Extend the search grammar
  Why: Rivals search by what an item has and by whole words, and "find it again" is the complaint users voice most.
  Evidence: `has:` accepts only `notes` and `tags` (`bookmark_organizer_pro/search.py:373`), and a quoted term is a substring test. https://github.com/sissbruecker/linkding/issues/1510 reports the same substring behavior as a bug. Karakeep added notes and highlights qualifiers (https://github.com/karakeep-app/karakeep/pull/3053), and Linkwarden's search takes parentheses (https://docs.linkwarden.app/usage/advanced-search).
  Touches: `search.py`, search help text, `cli.py`, `services/api.py`, `mcp_server.py`, `tests/test_search.py`
  Acceptance: `has:highlights`, `has:snapshot`, `has:transcript` and `has:redirect` filter correctly. A single quoted word matches whole words only. Parentheses group OR and exclusion. The search help lists each addition. CLI, REST and MCP search share the parser.
  Complexity: M

- [ ] P2: R-245: Show "already saved" and the user's own categories in the extension
  Why: People save a page twice because nothing tells them it is already in the library, and the popup offers a bundled category list in place of their own.
  Evidence: https://github.com/obsidianmd/obsidian-clipper/issues/112 has 17 reactions and https://github.com/karakeep-app/karakeep/issues/3082 asks for the same. The extension's category list is a static file (`browser-extension/shared.js:443`). The manager already has `find_by_url`.
  Touches: `browser-extension/popup.js`, `sidepanel.js`, `background.js`, `shared.js`, `services/api.py`, `tests/test_browser_extension.py`
  Acceptance: Opening the popup on a saved page shows its category, tags and note with an option to update them. The action badge marks saved pages when the API is reachable. Categories and tags come from `GET /categories` and `GET /tags` and are cached for offline use.
  Complexity: M

- [ ] P2: R-246: Search the library from the address bar
  Why: Reaching the library takes more clicks than the browser's own bookmarks, and a typed keyword closes that gap without a hotkey.
  Evidence: Linkwarden v2.17.0 of 2026-11-10 added "type `lw`, press space, then type what you're looking for" (https://github.com/linkwarden/linkwarden/releases). Neither manifest here declares an `omnibox` key.
  Touches: both extension manifests, `browser-extension/background.js`, `services/api.py` search route, `tests/test_browser_extension.py`
  Acceptance: Typing `bop`, a space and a query in the address bar lists matching bookmarks from the local API, and Enter opens the chosen one. With the API unreachable the suggestion row says so. Chromium and Firefox builds both declare the keyword.
  Complexity: S

- [ ] P2: R-247: Find similar bookmarks and suggest where to file
  Why: Raindrop charges for Find similar, DEVONthink is known for it, and this product already has local embeddings to do it with.
  Evidence: Raindrop's 7.0 beta of 2026-12-03 adds Find similar (https://blog.raindrop.io/v7/). DEVONthink lists suggested groups with a relevance score beside similar documents (https://download.devontechnologies.com/download/devonthink/3.8.2/DEVONthink.help/Contents/Resources/pgs/inspectors-seealso.html). Nothing in the app lists the nearest saved items for a bookmark. The hybrid matcher in `bookmark_organizer_pro/services/dup_hybrid.py` only pairs duplicates.
  Touches: `services/vector_store.py`, `ui/workflow_detail_panel.py`, `cli.py`, `mcp_server.py`, `tests/test_vector_store.py`
  Acceptance: The detail panel lists the nearest saved items and the top three category suggestions with scores, from local embeddings. `bop similar <id>` and one read-only MCP tool return the same list. With no vector index it says how to build one. Nothing leaves the PC.
  Complexity: M

- [ ] P2: R-248: Let the user add their own tagging instructions
  Why: It is the most-reacted open request in the closest rival's tracker, and generic AI tags drift from a person's own conventions.
  Evidence: https://github.com/karakeep-app/karakeep/issues/2189 has 33 reactions. Linkwarden v2.17.0 shipped custom tagging prompts. No prompt setting exists in `bookmark_organizer_pro/ai.py` or `services/ai_tools.py`.
  Touches: `ai.py`, `services/ai_tools.py`, Assistant Settings, `tests/test_ai_settings.py`
  Acceptance: Assistant Settings has a short free-text field that is added to the tagging prompt inside the existing untrusted-content wrapper. It is length-capped, stored with the other AI settings and used by desktop, CLI and MCP tagging alike. Leaving it blank changes nothing.
  Complexity: S

- [ ] P2: R-249: Add reminders
  Why: "Bookmarks are a case of 'out of sight, out of mind'" (https://news.ycombinator.com/item?id=50240653), and a date to come back on is the plainest answer.
  Evidence: https://github.com/karakeep-app/karakeep/issues/705 has 18 reactions. No reminder field exists in `bookmark_organizer_pro/models/bookmark.py`.
  Touches: `models/bookmark.py`, storage migrations, `services/digest.py`, `app_mixins/dashboard.py`, `search.py`, `cli.py`, `mcp_server.py`, `tests/test_core.py`
  Acceptance: A bookmark can carry a remind-on date set from the detail panel, the CLI and MCP. Due items appear on the dashboard, in the digest and in a `remind:due` search. Nothing depends on a background service or a network call. The field survives JSON, SQLite and native export round trips.
  Complexity: M

- [ ] P2: R-250: Read and request Wayback copies from the app
  Why: When a page is gone people want the archived text in their library, and the README already claims pages can be submitted for archiving.
  Evidence: https://github.com/karakeep-app/karakeep/issues/1652 has 19 reactions and https://github.com/karakeep-app/karakeep/issues/1522 has 15. `save_to_wayback` at `bookmark_organizer_pro/managers/bookmarks.py:1082` has no caller while `README.md:542` describes it. The dead-link workspace can already look a copy up.
  Touches: `services/ingest.py`, `managers/bookmarks.py`, `ui/dead_links.py`, the row menu, the README network inventory, `tests/test_dead_link_workspace.py`
  Acceptance: For a dead link the user can pull readable text from the archived copy on request, stored and labeled as coming from the Wayback Machine. A row action submits a page for archiving and reports the result. Both are user-started and both appear in the README network inventory.
  Complexity: M

- [ ] P2: R-251: Stop imports from dropping or damaging links
  Why: Long URLs are refused, text imports keep trailing brackets on the address, and one hostile row should never spoil the rest.
  Evidence: `bookmark_organizer_pro/utils/validators.py:21` refuses any URL over 2,048 characters on every path, the limit https://github.com/linkwarden/linkwarden/issues/1942 reports as a bug. `importers.py:933` strips only `.,;:!?` from text imports. Chrome profile dates and HTML import dates are read in different zones (`importers.py:510-513` against `:141`, Likely). https://github.com/jarun/buku/issues/930 shows one rejected row leaking its tags onto every other bookmark.
  Touches: `utils/validators.py`, `importers.py`, `services/import_sessions.py`, `tests/test_import_sessions.py`
  Acceptance: A 3,000-character URL imports whole. Trailing unbalanced punctuation is trimmed while balanced parentheses inside a URL stay. Dates from every importer are stored in one zone. One hostile fixture (empty HREF, missing date, far-future date, apostrophe, long URL, hash route) asserts an outcome per row.
  Complexity: S

- [ ] P2: R-252: Let the user choose what an import does
  Why: Every source can only skip duplicates, so tags, notes and folders in the incoming file are thrown away for anything already saved.
  Evidence: The duplicate branch at `bookmark_organizer_pro/services/import_sessions.py:202` only skips. Raindrop's 7.0 beta adds import choices (https://blog.raindrop.io/v7/), and Zotero's merge keeps "all of the collections and tags of the merged items" (https://www.zotero.org/support/duplicate_detection).
  Touches: `services/import_sessions.py`, `ui/import_center.py`, `cli.py`, `tests/test_import_sessions.py`
  Acceptance: Before anything is written the Import Center offers folder selection and a duplicate choice of skip, update the existing bookmark, or merge tags, notes and folder. The report counts each outcome and the counts add up to the rows read. The same choices exist as `bop import` options. Follows R-206.
  Complexity: M

- [ ] P2: R-253: Repair addresses in bulk
  Why: Sites move hosts and drop plain HTTP, and fixing that one bookmark at a time does not scale.
  Evidence: https://github.com/sissbruecker/linkding/issues/1082 has 12 reactions. `check_https_available` at `bookmark_organizer_pro/url_utils.py:175` has no caller. Duplicate search ignores the `redirect_url` the scanner already stores.
  Touches: `managers/bookmarks.py`, `url_utils.py`, `services/dup_hybrid.py`, the Tools menu, `cli.py`, `tests/test_maintenance_flows.py`
  Acceptance: A tool replaces a hostname or prefix across matching bookmarks with a preview and a safepoint. A second action tests the `https` form of `http://` links and offers the working ones as a previewed batch. Duplicate review can group by final address. All three can be undone.
  Complexity: M

- [ ] P2: R-254: Paste several links into Quick Add
  Why: A list of links copied from a chat or a document has to be added one at a time.
  Evidence: Grimoire v1.3.0 of 2026-09-28 added paste-many-links with a failure list per link (https://github.com/goniszewski/grimoire/releases). `bookmark_organizer_pro/ui/workflow_quick_add.py` takes one URL.
  Touches: `ui/workflow_quick_add.py`, `managers/bookmarks.py` batch add, `tests/test_maintenance_flows.py`
  Acceptance: Pasting text that holds several URLs lists each with its result (added, already saved, invalid) and adds the good ones in one batch.
  Complexity: S

- [ ] P2: R-255: Add a library doctor
  Why: Missing files, orphaned page copies and a stale index are found today only when something else breaks.
  Evidence: No command or screen checks artifact paths against the files on disk. Purge can leave rows whose files are gone (`bookmark_organizer_pro/managers/bookmarks.py:1332-1350`), and JSON import can carry foreign paths (`:785`).
  Touches: a new service beside `services/job_ledger.py`, `cli.py`, Diagnostics, `tests/test_diagnostics.py`
  Acceptance: `bop doctor` and a desktop screen report missing and orphaned page copies, extracted text and transcripts, stale dead-link records, vector index state and backup sizes. Each finding has a fix that goes through Trash or a safepoint. The command exits non-zero when it finds a problem. Pairs with R-166.
  Complexity: M

- [ ] P2: R-256: Take trafilatura 2.4 with the fixtures re-read
  Why: The newest extractor changes what counts as boilerplate, and the range is capped below it until the product's own handling catches up.
  Evidence: On 2026-12-25 a Python 3.14 environment installed without the lock resolved trafilatura 2.4.0 and `tests/test_extraction_fixtures.py` failed its news case because a "Sponsored" line was kept. The lock pins 2.2.0. Version 2.4.0 needs urllib3 2.8 or newer.
  Touches: `pyproject.toml`, `bookmark_organizer_pro/services/ingest.py`, `tests/test_extraction_fixtures.py`
  Acceptance: The news, article, docs and forum fixtures pass on trafilatura 2.4.0, and the cap in `pyproject.toml` is lifted. The lock moves with R-210.
  Complexity: S

- [ ] P2: R-257: Keep the test suite off the real credential store and off wall-clock races
  Why: A test run reads, and can create, the real API token in Windows Credential Manager, and several tests fail only when the PC is busy.
  Evidence: `_api_token` at `tests/test_browser_extension.py:975-987` falls back to `keyring.get_password`, and `bookmark_organizer_pro/services/api.py:211-245` reads and may write the `bookmark-organizer-pro` entry during a run, because `conftest.py` isolates only the data folder. `tests/test_browser_extension.py:1182` waits one second for a handler. It failed three of four runs on a loaded machine and then passed six of six.
  Touches: `conftest.py`, `tests/test_browser_extension.py`, `tests/test_core.py`, the benchmark contract test
  Acceptance: `conftest.py` installs an in-memory keyring backend before collection, and a test proves the real store is untouched. Deadline tests assert on events with generous outer bounds, never on a sub-second wall-clock wait.
  Complexity: S

- [ ] P2: R-258: Check extension saves under Chrome's Local Network Access prompts
  Why: Chrome now asks before a page reaches the local network, and nothing confirms an extension fetch to the local API is exempt.
  Evidence: https://developer.chrome.com/blog/local-network-access describes the prompts. The extension posts to `127.0.0.1` under a host permission (`browser-extension/manifest.json`). Needs live validation.
  Touches: `scripts/extension_e2e_smoke.py`, `browser-extension/options.js`, README extension section
  Acceptance: The extension smoke saves to `127.0.0.1` on the current Chrome stable in a hidden browser with no permission prompt, or the Options page and the README explain the prompt and the manifest requests what Chrome documents.
  Complexity: S

- [ ] P2: R-259: Validate imported rules and templates like edited ones
  Why: Rules and extraction templates carry regexes and selectors, and another project's rule import became remote code execution.
  Evidence: GHSA-2cfc-5mg3-74jc in wallabag, "Remote code execution through tagging-rule import". `import_rules` at `bookmark_organizer_pro/services/organization_rules.py:1102` and the template import in `services/extraction_templates.py` were not traced against the editor's validator, so the first step is to read both paths.
  Touches: `services/organization_rules.py`, `services/extraction_templates.py`, `tests/test_organization_rules.py`
  Acceptance: Imported organization rules and extraction templates pass through the same schema, regex-limit and selector checks as ones typed in the editor. An import holding an oversized or catastrophic regex is refused with the row named.
  Complexity: S

### P3

- [ ] P3: R-260: Review a fresh import as one filing plan
  Why: Upkeep is why people abandon a bookmark tool, and a plan to approve beats filing hundreds of rows by hand.
  Evidence: Raindrop's 7.0 beta adds "Organize Inbox", a filing plan to approve or reject (https://blog.raindrop.io/v7/). Grimoire added short review rounds over saved items (https://github.com/goniszewski/grimoire/releases). Rule suggestions already exist in `bookmark_organizer_pro/services/rule_suggestions.py`.
  Touches: `services/rule_suggestions.py`, `services/import_sessions.py`, a new workspace under `ui/`, `tests/test_rule_suggestions.py`
  Acceptance: After an import the user can open one plan that lists each item with a proposed category and tags from rules, with AI only when enabled. They can approve all, some or none and undo the whole plan. A one-at-a-time mode offers keep, read later and trash for the rest.
  Complexity: L

- [ ] P3: R-261: Hide consent overlays in saved pages
  Why: A page copy covered by a cookie banner is of little use, and it was Linkwarden's most-reacted capture request until it shipped.
  Evidence: https://github.com/linkwarden/linkwarden/issues/138 has 27 reactions, and v2.18.0 of 2026-12-22 hides cookie banners and ads before preserving a page. Nothing in `bookmark_organizer_pro/services/snapshot.py` removes overlays. Needs live validation on real pages.
  Touches: `services/snapshot.py`, the extension capture script, a small bundled selector list, `tests/test_extraction_fixtures.py`
  Acceptance: Extension captures and the Python backend remove known consent-overlay containers and restore page scrolling before the copy is stored. A fixture page with an overlay is saved without it. An option keeps the page as it was.
  Complexity: M

- [ ] P3: R-262: Import a folder of saved HTML pages
  Why: People who already saved pages with SingleFile or the browser want them in one library with their copies attached.
  Evidence: https://github.com/wallabag/wallabag/issues/6847 has 13 reactions.
  Touches: `importers.py`, `services/snapshot.py`, `ui/import_center.py`, `tests/test_import_sessions.py`
  Acceptance: Pointing the importer at a folder creates one bookmark per page with the file attached as its sanitized copy and the URL taken from the file's saved-from marker. The report lists files with no recoverable URL.
  Complexity: M

- [ ] P3: R-263: Flag soft 404s and drifted pages
  Why: A page that answers 200 with an error message, or now shows something else, passes every status check.
  Evidence: Redirect and soft-404 behavior at web scale is studied in https://arxiv.org/abs/2507.22019, and https://arxiv.org/abs/2604.05711 verifies links by comparing meaning. Nothing in `bookmark_organizer_pro/link_checker.py` looks at page content.
  Touches: `link_checker.py`, `services/dead_link_scanner.py`, `services/embeddings.py`, `ui/dead_links.py`, `tests/test_dead_link_workspace.py`
  Acceptance: A check that gets 200 flags a page that redirected to a site root, matches error-page wording, or no longer resembles the saved title and text by local embedding similarity. Flagged links appear in the dead-link workspace as "changed", never as broken, and nothing is removed automatically.
  Complexity: M

- [ ] P3: R-264: Offer long-document and multilingual embedding models
  Why: The default model reads 512 tokens of English, and saved articles and non-English libraries need more.
  Evidence: https://huggingface.co/ibm-granite/granite-embedding-small-english-r2 keeps 384 dimensions with a context of up to 8,192 tokens, and https://huggingface.co/minishlab/potion-multilingual-128M covers 101 languages. Defaults live at `bookmark_organizer_pro/services/embeddings.py:26-29`. Whether the pinned fastembed 0.8.0 can load either is unchecked, and a newer fastembed brings a newer ONNX Runtime, so R-211 comes first.
  Touches: `services/embeddings.py`, the vector store rebuild path, Assistant Settings, `tests/test_vector_store.py`
  Acceptance: Assistant Settings lists the two models beside the default with size and language notes. Choosing one re-embeds in the background, and search keeps working from the old index until that finishes. The default does not change.
  Complexity: M

- [ ] P3: R-265: Save the selected tabs from the tab strip
  Why: Saving a research session means saving several tabs at once.
  Evidence: Chrome's extension notes describe a "tab" context for `contextMenus` in which items receive all selected tabs (https://developer.chrome.com/docs/extensions/whats-new).
  Touches: `browser-extension/background.js`, both manifests, `tests/test_browser_extension.py`
  Acceptance: Right-clicking a tab with several tabs selected offers "Save selected tabs" on a browser that supports the context, and each tab goes through the existing save journal. Older browsers do not show the entry.
  Complexity: S

- [ ] P3: R-266: Validate Python 3.15
  Why: 3.15 has been out since 2026-10-09 and is absent from the supported list.
  Evidence: https://peps.python.org/api/release-cycle.json lists 3.15 with a first release of 2026-10-09 and status bugfix. `packaging/release_manifest.json` names no version above 3.14.
  Touches: `packaging/release_manifest.json`, `pyproject.toml`, `tests/test_packaging.py`
  Acceptance: The suite and the frozen-artifact smoke pass on 3.15 and it joins the supported list, or the exact failure is recorded in `Roadmap_Blocked.md`. Follows R-189.
  Complexity: S

- [ ] P3: R-267: Fix three small export and notes defects
  Why: Each one writes something the user did not ask for.
  Evidence: EPUB export hard-codes `xml:lang="en"` (`bookmark_organizer_pro/services/epub_export.py:42`). HTML export writes any URL scheme (`managers/bookmarks.py:1545`), the pattern behind GHSA-4vx2-9j8p-jg8v in Karakeep. `_mark_as_broken` (`app_mixins/selection.py:355`) appends "[Marked as potentially broken]" to the user's notes on every use.
  Touches: `services/epub_export.py`, `managers/bookmarks.py`, `app_mixins/selection.py`, `tests/test_core.py`
  Acceptance: EPUB export sets the language from the page or a library setting. HTML export has an option that leaves out `javascript:` and `data:` links and reports how many. Marking a link broken sets a state and writes nothing into the notes.
  Complexity: S

- [ ] P3: R-268: Render search results as an MCP App card
  Why: Clients that support MCP Apps can show results as cards, and a small Python bookmark server already does it.
  Evidence: https://raw.githubusercontent.com/rossshannon/pinboard-bookmarks-mcp-server/main/docs/mcp-apps-ui.md shows the pattern, with hosts that lack support ignoring the card. Support by client is listed at https://modelcontextprotocol.io/extensions/client-matrix.
  Touches: `bookmark_organizer_pro/mcp_server.py`, `tests/test_mcp_tools.py`
  Acceptance: After the FastMCP 4 decision in R-200, `search_bookmarks` returns a card that supporting clients render and others ignore. Titles and text in the card are escaped, and nothing from a saved page can run in it.
  Complexity: L
