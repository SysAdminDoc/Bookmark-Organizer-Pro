# Blocked Roadmap Items

Work that can't move until something outside the code changes. Every entry was re-tested on 2026-12-25 and ends with a recommendation. Two entries from earlier passes are gone: MCP Apps and the R-106 specification prototype no longer wait on SDK support (FastMCP 4.2.11 and the MCP SDK 2.4.1 are stable). The R-268 search card builds on the FastMCP 3.4 line in use, and the FastMCP 4 decision from R-200 is the first entry below.

## R-200: Move the MCP server to FastMCP 4 and the MCP SDK 2

**Blocker:** The version caps live in `pyproject.toml`, `pylock.toml`, `packaging/release_manifest.json` and `bootstrap_dependencies.json`, and those are being relocked in a change that hasn't landed. FastMCP 4.2.11 and SDK 2.4.1 also need Python 3.11, while the project still allows 3.10, so the MCP extra needs a `python_version >= "3.11"` marker. That's a packaging call to make with the relock, not on its own.

**Measured 2026-12-25:** A separate Python 3.13 venv with fastmcp 4.2.11, mcp 2.4.1 and pydantic 2.14.4, against the current fastmcp 3.4.7 and mcp 1.29.1.

- Tool surface: all 40 tools match on both the FastMCP and raw lists, in title, description, input schema, output schema and annotations. The only difference is the protocol version in each tool's `_meta`, which follows the SDK (2025-11-25 on SDK 1, 2026-07-28 on SDK 2). The auth tests in the suite pass on both lines.
- Contract suite (`tests/test_mcp_tools.py`, `tests/test_storage_coordination.py`, `tests/test_egress.py`): 112 passed and 2 failed on 4.x. Both failures read `app._mcp_server.request_handlers`, a private map SDK 2 removed.
- Transports: 16 sessions, each running initialize, tools/list, add, search, an over-long refusal, a null clear, a resource read and prompts/list. Every FastMCP session passed: both server lines, over stdio and Streamable HTTP, with an SDK 1.29.1 client (2025-11-25), an SDK 2.4.1 handshake client (2025-11-25) and SDK 2.4.1's `Client` in auto mode, which negotiated 2026-07-28 with the 4.x server and fell back to 2025-11-25 with the 3.x one.
- Tool list caching: 3.x sends `ttlMs` 300000 and `cacheScope` public on tools/list. On 4.x that drops to 0 and private, because the hook in `_patch_fastmcp_list_tools_cache` uses `list_tools()` on the low-level server and SDK 2 removed it. FastMCP 4's own `cache_ttl` applies to every cacheable method, `resources/read` included, which would serve a five-minute-old library summary.
- Raw fallback (installs without FastMCP): `serve_stdio` won't start on SDK 2 (`AttributeError: 'Server' object has no attribute 'list_tools'`), since SDK 2 takes handlers in the `Server(...)` constructor (`on_list_tools`, `on_call_tool` and so on) instead of decorators.
- New Windows dependencies on 4.x: pywin32, httpx2, opentelemetry-api and mcp-types.
- Found on the way and fixed on 3.x: the stdio server froze on Windows at the first tool call that loaded numpy (SDK 2 avoids it on its own), the raw fallback couldn't read resources, and serverInfo reported FastMCP's version.

**Recommendation:** Stay on FastMCP 3.4 and SDK 1.29 until the relock lands, then move in one change: caps of `fastmcp>=4.2.11,<5` and `mcp>=2.4.1,<3` under a `python_version >= "3.11"` marker (3.10 has been out of support since October 2026), the raw fallback ported to the constructor handlers, the tools/list cache hint set through SDK 2's per-method `cache_hints`, and the two tests moved to `fastmcp.Client`. Run the contract suite on both lines before switching. Waiting costs little: users see the same 40 tools, and SDK 1.29 still gets security fixes. The risk is a client that speaks only 2026-07-28 and can't reach a 3.x server. SDK 2.4.1's own client falls back to the handshake, as measured above. Fallback if the Python 3.10 drop is refused: keep the 3.x caps for 3.10 with a marker and use 4.x on 3.11 and up, which means testing both lines on every release.

## R-41: Apply downloaded updates with tufup

**Blocker:** Two things. Applying an update needs a design for replacing a running Windows executable, rolling back a build that won't start, and showing the user what is about to happen. The updater library is also stuck: tufup 0.10.0 (2025-10-04) is still the newest release and still pins `tuf==4.0.*`, which GHSA-qp9x-wp8f-qgjj affects on Windows. The fix is in tuf 7.0.0, outside tufup's range. The non-mutating parts (policy, check, download, staging, preflight, cleanup) exist, and `apply_preflight()` refuses on purpose. tufup stays out of the release extras.

**Re-tested 2026-12-25:** PyPI still lists tufup 0.10.0 as latest with the same `tuf` pin.

**Recommendation:** Keep applying updates blocked, and don't wait on tufup for the rest. A plain "a new version is out" notice is not blocked. It can read the GitHub releases feed, be disclosed in the README network inventory and be switched off in Settings, which fits the no-tracking rule. If tufup ships a release on tuf 7, revisit the apply stage then. Risk of waiting: users on old builds miss fixes, which the notice covers. Fallback if the notice is refused too: the README tells people to check the releases page.

## R-02: Web client (FastAPI, HTMX, installable web app)

**Blocker:** One to two weeks of new architecture: routing, templates, sign-in, a service worker and a security model for a server that today only listens on loopback. Nothing exists to build on.

**Re-tested 2026-12-25:** Still true. The local REST API and the extension cover saving and searching from a browser on the same PC, and R-221 adds browser saves straight into the desktop app.

**Recommendation:** Leave it parked. The product's promise is a single-user Windows app with nothing hosted, and a web client weakens that while competing with Karakeep and Linkwarden on their home ground. Revisit only if people ask for phone access in numbers. Fallback if you want it anyway: a read-only search page served by the existing API on loopback, which is days, not weeks.

## R-03: Share to the app from a phone

**Blocker:** Needs the web client in R-02, since the Web Share Target API works only from an installed web app.

**Re-tested 2026-12-25:** Still depends on R-02.

**Recommendation:** Same as R-02. Keep parked with it.

## Publish the browser extension to the Chrome Web Store and Firefox Add-ons

**Blocker:** Store accounts, listing screenshots, a privacy policy page and human review. The Chrome account costs $5 once. Publishing is an outward-facing release step that waits for your word.

**Re-tested 2026-12-25:** Unchanged. The extension builds and its smokes run locally.

**Recommendation:** Publish to Firefox Add-ons first. It's free, Firefox needs a signed build for a permanent install anyway, and its review is the stricter one, so passing it de-risks Chrome. Then Chrome. The privacy policy can be a page in the repo that says nothing leaves the PC. Risk: store reviewers may question the `localhost` host permissions, which a short justification in the listing answers. Fallback: keep the unpacked install steps in the README.

## Extension native messaging for saving without the API server

**Blocker:** Native messaging needs a registered host manifest per browser (registry keys on Windows), and it only pays off once the extension is installed from a store with a fixed ID.

**Re-tested 2026-12-25:** Still tied to store publication. Most of the need is covered by R-221, which lets the desktop app accept browser saves itself.

**Recommendation:** Build R-221 first and drop this unless saves fail in practice with the app's own API running. Fallback: revisit after store publication, when the extension ID is stable.

## Chrome Prompt API for free on-device categorization in the extension

**Blocker:** Hardware. Chrome's built-in model needs 16 GB of RAM or more than 4 GB of video memory and 22 GB free on the profile drive, desktop only.

**Re-tested 2026-12-25:** The requirements page still lists 22 GB of free disk. The API itself is stable for extensions.

**Recommendation:** Keep blocked as a default and don't build it as an option either for now. The desktop app already categorizes locally with rules, and with Ollama or fastembed when the user wants AI, so the extension gains little. Fallback: if extension-only users appear, add it as an opt-in accelerator that falls back to the desktop app.

## First community translation (Spanish or Chinese)

**Blocker:** A fluent translator. Every desktop string goes through gettext, the POT file is generated, and since R-186 every build path ships compiled catalogs, so a finished `.po` file would load.

**Re-tested 2026-12-25:** Only the translator is missing.

**Recommendation:** Open a GitHub discussion asking for a Spanish translator, link the POT file and a two-line how-to. Machine translation isn't worth shipping for a UI this dense. Fallback: R-196's pseudo-locale pass keeps the layout ready for whenever one arrives.

## Publish the MCP server to the official registry

**Blocker:** The registry entry points at a PyPI package, and `bookmark-organizer-pro` isn't on PyPI. Publishing a package is a release step that waits for your word.

**Re-tested 2026-12-25:** `packaging/server.json` still validates against the live app. The registry's `mcp-publisher` tool can now publish from a script, so GitHub namespace sign-in is no longer the hard part.

**Recommendation:** Do it with the next release you approve. Publish the wheel to PyPI with a trusted-publisher setup, then run `mcp-publisher` once. It puts the 40-tool server in front of every MCP client that browses the registry, which is the cheapest reach this project has. Risk: a public package name is permanent, so the name has to be right first. Fallback: list the install-from-GitHub command in the README.

## Submit to awesome lists

**Blocker:** Pull requests to other people's repositories (awesome-mcp-servers, awesome-selfhosted and similar), which is public posting under your account.

**Re-tested 2026-12-25:** Unchanged.

**Recommendation:** Submit to awesome-mcp-servers right after the next release, since its readers are the audience for the MCP server. Skip awesome-selfhosted, which expects a server people host. Fallback: none needed, this is pure reach.

## MSIX packaging and SignPath code signing

**Blocker:** The SignPath Foundation application for free code signing, an MSIX manifest with an app identity, and a signed build pipeline.

**Re-tested 2026-12-25:** Microsoft now states there are no registration fees for individual Store developers, so the old $19 fee is gone. The SignPath application is still the open step.

**Recommendation:** Apply to SignPath now. Unsigned builds raise SmartScreen warnings, and signing helps every download, MSIX or not. Package MSIX only after signing works. Fallback: ship the signed onefile build alone.

## sqlite-vec as a vector backend beside LanceDB

**Blocker:** It only makes sense once SQLite is the default library format, which is the decision in R-179 below.

**Re-tested 2026-12-25:** The old reason (no Windows build) is gone, since sqlite-vec 0.1.9 ships Windows wheels. Upstream has been quiet since 2026-05-18.

**Recommendation:** Keep blocked behind R-179, and even then prefer LanceDB unless its install size becomes a real complaint. A quiet upstream is a risk for a storage dependency. Fallback: the in-memory JSON index already covers small libraries.

## Free-threaded Python 3.14 for embedding generation

**Blocker:** The AI stack has no free-threaded wheels. Python 3.14t itself is available.

**Re-tested 2026-12-25:** onnxruntime and lancedb still publish no `cp314t` wheels. Everything else this feature needs installs.

**Recommendation:** Keep blocked and check again when onnxruntime ships `cp314t` wheels. The gain is faster batch embedding on many cores, which matters little next to model download time. Fallback: the process pool the embedder can already use.

## R-179: Stop rewriting the whole library on every single-record change

**Blocker:** The item asks that the cost of adding one bookmark stop growing with library size. On the JSON backend that can't happen by coalescing, because a JSON array can't be partly rewritten. There are three ways out, and each changes how user data is kept:

1. **Delay the write.** `BookmarkManager.batch()` already coalesces. But a delay means edits the app has acknowledged aren't on disk for a while, which reverses every other durability choice in this repo (atomic replace, revision checks, safepoints, a verified bundle before purge). A benchmark that times one add would also show zero, which games the measure.
2. **Add a write-ahead journal.** Append each change to a small file, replay it on load, fold it in later. Cost no longer grows with size and nothing is lost. It's also a new on-disk format that every recovery path has to learn.
3. **Make SQLite the default for new libraries.** SQLite now writes only the rows a save changed, and moving an existing library is one desktop action.

Bulk work isn't affected. Imports already run inside a batch.

**Re-tested 2026-12-25:** SQLite saves write only changed rows since commit `00dbb99`. Measured the same day, one add at 25,000 bookmarks still costs about 1.7 seconds of CPU on SQLite because the manager deep-copies the library for rollback. R-204 in `ROADMAP.md` removes that copy.

**Recommendation:** Option 3, after R-204 lands. New libraries start on SQLite, existing JSON libraries stay where they are with the one-click move offered once, and JSON stays fully supported for people who read or edit the file by hand. It removes the growth without a loss window or a new format. Risk: a SQLite file can't be read in a text editor, which matters to some users, hence keeping JSON as a choice. Fallback if you'd rather keep JSON as the default: option 1 for the desktop only with a two-second window, flushed on exit and before any backup, with CLI, REST and MCP still writing at once.

## R-269: Check control names with Narrator on Tk 9.1

**Blocker:** No Python for Windows carries Tk 9.1. The 3.14 and 3.15 installers bundle Tk 9.0.5, and Python 3.16 is the first planned release with the newer one (checked 2026-12-25).

Every control already stores its name and role, and `accessible()` in `bookmark_organizer_pro/ui/tk_interactions.py` sends them through `tk accessible` when `tk.TkVersion` is 9.1 or newer. That path has only run against a stand-in.

**To unblock:** install a Python with Tk 9.1, run `python scripts/accessibility_contract_smoke.py`, then walk the main window, Quick Add, Assistant Settings and the bookmark graph with Narrator on. Each control should read its own name and role, and moving between graph nodes should read the new node.

**Recommendation:** wait for the first Python 3.16 beta rather than building Tk by hand. Nothing changes for users until then, and the README makes no screen reader claim that depends on it.

**Source:** Tcl TIP 733; Tk 9.1.0 release, 2026-09-29.
