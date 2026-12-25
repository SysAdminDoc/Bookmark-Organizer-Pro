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

- [ ] P2: R-198: Take the build toolchain forward through a frozen-artifact regression
  Why: The recorded PyInstaller version predates a fix for a Windows-only failure in the exact artifact shape this project ships, and the Nuitka release supporting the interpreter R-189 targets is already out.
  Evidence: `packaging/release_manifest.json` `build_tools` records `pyinstaller 6.21.0`; PyInstaller 6.22.2 on 2026-08-17 fixes a spurious security validation error when a onefile executable launches from a symlinked directory or junction (https://raw.githubusercontent.com/pyinstaller/pyinstaller/develop/doc/CHANGES.rst); Nuitka 4.2 on 2026-08-27 adds official Python 3.14 support (https://nuitka.net/changelog/Changelog.html); the 2026-08-23 pass deferred this bump for lack of a concrete reason
  Touches: `pyproject.toml` dev extra, `packaging/release_manifest.json`, `packaging/bookmark_organizer.spec`, `packaging/nuitka_build.py`, `scripts/build_release.py`, `scripts/release_artifact_smoke.py`
  Acceptance: The release rebuilds on PyInstaller 6.22.2 and Nuitka 4.2, the manifest records both, and the artifact smoke passes from a normal directory and from a directory junction; startup time and artifact size are compared against the previous build and any regression beyond ten percent is recorded rather than accepted; runs after R-189 so the interpreter and Tk version are settled first.
  Complexity: M

- [ ] P2: R-200: Decide the FastMCP 4 and MCP SDK v2 migration on measured compatibility
  Why: FastMCP 4 is stable and the MCP Python SDK v1 line is on security fixes only, so the current caps pin the server to a maintenance branch. The blocked note recording FastMCP 4 as beta is stale, and the decision needs evidence rather than another deferral.
  Evidence: FastMCP 4.0.0 stable 2026-08-31 with 4.0.2 on 2026-09-02 (https://github.com/jlowin/fastmcp/releases); MCP Python SDK v2.1.1 on 2026-08-25 (https://github.com/modelcontextprotocol/python-sdk/releases); breaking changes at https://gofastmcp.com/getting-started/upgrading/from-fastmcp-3 remove server-initiated sampling and roots, restrict `ctx.elicit()` to the old protocol, move model fields to snake_case, and split background tasks into `fastmcp-tasks`; `pyproject.toml` caps `mcp>=1.28,<2.0` and `fastmcp>=3.4.1,<4.0`; the stale note is the 2026-08-21 update under R-106 in `Roadmap_Blocked.md`
  Touches: `pyproject.toml`, `bookmark_organizer_pro/mcp_server.py`, `bookmark_organizer_pro/services/mcp_auth.py`, `packaging/server.json`, `packaging/product_claims.json`, `tests/test_mcp_tools.py`, `Roadmap_Blocked.md`
  Acceptance: An isolated environment runs the existing MCP contract suite against fastmcp 4.0.2 with SDK v2 and records, per tool, whether schema, annotations, and auth metadata are identical; stdio and Streamable HTTP are exercised against both a current and a pre-2026-07-28 client; the report names every behavioral difference and every tool needing work; the outcome is either a migration landing with all 37 tools passing and the caps raised, or a written keep decision with the measured reasons; either way the stale beta note in `Roadmap_Blocked.md` is corrected. Depends on R-183 so a construction failure during the trial is visible rather than silent.
  Complexity: L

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
