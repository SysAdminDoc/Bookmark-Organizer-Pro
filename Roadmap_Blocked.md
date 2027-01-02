# Blocked Roadmap Items

Work that can't move until something outside the code changes. Every entry was re-tested on 2026-12-25 and ends with a recommendation. The entries that wait on a package or a Python release were checked again on 2026-12-31. Two entries from earlier passes are gone: MCP Apps and the R-106 specification prototype no longer wait on SDK support (FastMCP 4.2.11 and the MCP SDK 2.4.1 are stable). The R-268 search card and the server itself now run on that FastMCP 4 and SDK 2 line.

## R-41: Apply downloaded updates with tufup

**Blocker:** Two things. Applying an update needs a design for replacing a running Windows executable, rolling back a build that won't start, and showing the user what is about to happen. The updater library is also stuck: tufup 0.10.0 (2025-10-04) is still the newest release and still pins `tuf==4.0.*`, which GHSA-qp9x-wp8f-qgjj affects on Windows. The fix is in tuf 7.0.0, outside tufup's range. The non-mutating parts (policy, check, download, staging, preflight, cleanup) exist, and `apply_preflight()` refuses on purpose. tufup stays out of the release extras.

**Re-tested 2026-12-31:** PyPI still lists tufup 0.10.0 as latest with the same `tuf==4.0.*` pin.

**Recommendation:** Keep applying updates blocked, and don't wait on tufup for the rest. The plain "a new version is out" notice wasn't blocked and now exists (Settings, Tell me when a new version is out, off by default). It reads the GitHub releases feed at most once a day and is listed in the README network inventory, which fits the no-tracking rule. If tufup ships a release on tuf 7, revisit the apply stage then. Risk of waiting: users on old builds miss fixes, which the notice covers. Fallback if the notice is refused too: the README tells people to check the releases page.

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

**Recommendation:** Do it with the next release you approve. Publish the wheel to PyPI with a trusted-publisher setup, then run `mcp-publisher` once. It puts the 41-tool server in front of every MCP client that browses the registry, which is the cheapest reach this project has. Risk: a public package name is permanent, so the name has to be right first. Fallback: list the install-from-GitHub command in the README.

## Submit to awesome lists

**Blocker:** Pull requests to other people's repositories (awesome-mcp-servers, awesome-selfhosted and similar), which is public posting under your account.

**Re-tested 2026-12-25:** Unchanged.

**Recommendation:** Submit to awesome-mcp-servers right after the next release, since its readers are the audience for the MCP server. Skip awesome-selfhosted, which expects a server people host. Fallback: none needed, this is pure reach.

## MSIX packaging and SignPath code signing

**Blocker:** The SignPath Foundation application for free code signing, an MSIX manifest with an app identity, and a signed build pipeline.

**Re-tested 2026-12-25:** Microsoft now states there are no registration fees for individual Store developers, so the old $19 fee is gone. The SignPath application is still the open step.

**New on 2026-12-31:** Unsigned files now cost more than a SmartScreen warning. With Smart App Control on, Windows 11 blocks unsigned code whenever Microsoft's reputation service can't vouch for it, with no per-app exception, and CPython issue 163511 shows `import tkinter` failing that way on the unsigned Tcl/Tk DLLs this app bundles too. The 6.17.0 folder's `python314.dll` is signed, but `tcl90.dll`, `tcl9tk90.dll`, `zlib1.dll`, `libtommath.dll` and the app's own exe aren't. The Python side gets fixed by R-374 below. The exe needs this entry.

**New on 2027-01-01:** Package identity now gates two Windows features this app could use. Microsoft's Share Target page says "To register as a Share Target, your app needs package identity", so other apps' Share buttons can't send a link here until the app is packaged. And Windows registers an MCP server with its on-device agent registry only from a package: an MCP bundle installed directly "can't run in the securely contained agent process and will not be accessible from the Windows on-device agent registry" unless the user turns on Reduce protections for agent connectors. MSIX with an external location grants identity without repackaging the app.

**Recommendation:** Apply to SignPath now. Unsigned builds raise SmartScreen warnings and can be blocked under Smart App Control, and signing helps every download, MSIX or not. Package MSIX only after signing works. Fallback: ship the signed onefile build alone. Once a signed release ships, say "signed" again in `bootstrap_dependencies.repair_message`, the README's "Module not found" entry and their three tests, and trim the README's Smart App Control entry to the Python side.

## sqlite-vec as a vector backend beside LanceDB

**Blocker:** It only makes sense once SQLite is the default library format, which is the decision in R-179 below.

**Re-tested 2026-12-25:** The old reason (no Windows build) is gone, since sqlite-vec 0.1.9 ships Windows wheels. Upstream has been quiet since 2026-05-18.

**Recommendation:** Keep blocked behind R-179, and even then prefer LanceDB unless its install size becomes a real complaint. A quiet upstream is a risk for a storage dependency. Fallback: the in-memory JSON index already covers small libraries.

## Free-threaded Python 3.14 for embedding generation

**Blocker:** The AI stack has no free-threaded wheels. Python 3.14t itself is available.

**Re-tested 2026-12-31:** onnxruntime 1.32.0 still publishes no `cp314t` wheels, and lancedb 0.42.1 ships one `abi3` wheel, which free-threaded Python can't load. Everything else this feature needs installs.

**Recommendation:** Keep blocked and check again when onnxruntime ships `cp314t` wheels. The gain is faster batch embedding on many cores, which matters little next to model download time. Fallback: the process pool the embedder can already use.

## R-179: Stop rewriting the whole library on every single-record change

**Blocker:** The item asks that the cost of adding one bookmark stop growing with library size. On the JSON backend that can't happen by coalescing, because a JSON array can't be partly rewritten. There are three ways out, and each changes how user data is kept:

1. **Delay the write.** `BookmarkManager.batch()` already coalesces. But a delay means edits the app has acknowledged aren't on disk for a while, which reverses every other durability choice in this repo (atomic replace, revision checks, safepoints, a verified bundle before purge). A benchmark that times one add would also show zero, which games the measure.
2. **Add a write-ahead journal.** Append each change to a small file, replay it on load, fold it in later. Cost no longer grows with size and nothing is lost. It's also a new on-disk format that every recovery path has to learn.
3. **Make SQLite the default for new libraries.** SQLite now writes only the rows a save changed, and moving an existing library is one desktop action.

Bulk work isn't affected. Imports already run inside a batch.

**Re-tested 2026-12-25:** SQLite saves write only changed rows since commit `00dbb99`. Measured the same day, one add at 25,000 bookmarks still costs about 1.7 seconds of CPU on SQLite because the manager deep-copies the library for rollback. R-204 in `ROADMAP.md` removes that copy.

**Recommendation:** Option 3, after R-204 lands. New libraries start on SQLite, existing JSON libraries stay where they are with the one-click move offered once, and JSON stays fully supported for people who read or edit the file by hand. It removes the growth without a loss window or a new format. Risk: a SQLite file can't be read in a text editor, which matters to some users, hence keeping JSON as a choice. Fallback if you'd rather keep JSON as the default: option 1 for the desktop only with a two-second window, flushed on exit and before any backup, with CLI, REST and MCP still writing at once.

**When it lands:** the README "High CPU usage" troubleshooting entry is a symptom of this. Rewrite it then to match the new save cost.

## R-269: Check control names with Narrator on Tk 9.1

**Blocker:** No Python for Windows carries Tk 9.1. The 3.14 and 3.15 installers bundle Tk 9.0.5, and Python 3.16 is the first planned release with the newer one (checked 2026-12-25).

**Re-tested 2026-12-31:** Python 3.16.0a3 (2026-12-15) still fetches `tk-9.0.5.0` in `PCbuild/get_externals.bat`.

**Re-tested 2027-01-01:** That file moved to `Platforms/Windows/get_externals.bat` on CPython main, which still pins `tcltk-9.0.5.1` (commit 1fb2a2715d, 2026-12-30). The tkinter wrapper for the API (issue 145578, PR 153247, merged 2026-11-24) is in 3.16 only, with no 3.15 or 3.14 backport. TIP 733 adds two limits. Tk uses MSAA on Windows, so "Narrator will not provide as good of an experience because it is primarily based on UIA", and "the canvas widget is not exposed as an accessible object except by name". The redesigned library list is a canvas, so only accessible mode's table will ever be readable.

Every control already stores its name and role, and `accessible()` in `bookmark_organizer_pro/ui/tk_interactions.py` sends them through `tk accessible` when `tk.TkVersion` is 9.1 or newer. That path has only run against a stand-in.

**To unblock:** install a Python with Tk 9.1, run `python scripts/accessibility_contract_smoke.py`, then turn on Settings > Accessible bookmark table and walk the main window, Quick Add, Assistant Settings and the bookmark graph with NVDA first and Narrator second. Each control should read its own name and role, and moving between graph nodes should read the new node.

**Recommendation:** wait for the first Python 3.16 beta rather than building Tk by hand. Nothing changes for users until then, and the README makes no screen reader claim that depends on it.

**Source:** Tcl TIP 733; Tk 9.1.0 release, 2026-09-29.

## R-340: Build the release on Python 3.15

**Blocker:** The release is frozen from a hash-verified lock of the `all` profile, and two packages in it have nothing that installs on Python 3.15. lingua-language-detector 2.2.0 publishes wheels for CPython 3.12 to 3.14 and no sdist. fastembed 0.10 needs onnxruntime 1.24.2 or newer, and onnxruntime 1.32.0 publishes cp311 to cp314 wheels with no cp315 build. A 3.15 lock without them fails `scripts/package_contract_audit.py`, because the release manifest declares `language_detection` (lingua) and `local_embeddings` (fastembed) as runtime capabilities. lz4 4.4.5 has no cp315 wheel either, but its sdist builds with a C compiler. Source installs on 3.15 aren't affected, since the `ai` extra skips lingua and fastembed there.

**Re-tested 2026-12-25:** On CPython 3.15.3 for Windows x64, a wheels-only install of every runtime, release and dev requirement stops at exactly those three. PyInstaller 6.22.3 imports on 3.15.3 and its Tk is 9.0, so nothing known blocks the freeze itself.

**Re-tested 2026-12-31:** lingua-language-detector 2.2.0 and onnxruntime 1.32.0 are still the latest, and neither has a `cp315` wheel.

**New on 2027-01-01:** The signed Tcl/Tk 9.0.5 change that R-374 waits on went into 3.15 as well (CPython PR 165102, merged 2026-12-30), and PEP 790 schedules 3.15.4 for 2027-02-02. So once the wheels above exist, freeze on 3.15.4 or later to get signed Tcl/Tk DLLs there too.

**Recommendation:** Keep freezing the release on 3.14. Its lock stays verified, and the 3.14 build runs everywhere a 3.15 one would, so users lose nothing while this waits. Don't drop the two capabilities from the manifest just to get a 3.15 lock. At the next dependency refresh, check PyPI for cp315 wheels of lingua-language-detector, onnxruntime and lz4. Once all three exist, regenerate the lock on 3.15 with `python scripts/package_contract_audit.py --update-lock`, build with `python scripts/build_release.py` and run the artifact smoke. Fallback if a 3.15 build is wanted sooner: a release profile without `ai`, which gives up local embeddings and lingua's language detection in the packaged app.

## R-290: Check one live request per provider on the new default models

**Blocker:** No API key for OpenAI, Anthropic, Google or Groq is on this PC. Checked 2026-12-25: the app's keyring entries, `ai_config.json`, the provider environment variables and the local account store hold none (the store has website logins only, not API keys). OpenAI and Anthropic API access needs prepaid credit on top of a key.

**Done 2026-12-25:** DeepSeek passes on its default `deepseek-flash`. `test_connection()` answered "Connected to DeepSeek (deepseek-flash)", and one categorize run returned parsed categories, tags and confidence for 3 of 3 bookmarks.

**Still unproven:** a real request on `gpt-6-luna`, `claude-sonnet-4-6` and `claude-opus-5-6` (no temperature, `output_config.effort` low, thinking blocks skipped), `gemini-3.6-flash` (now through the google-genai SDK, ported the same day) and `openai/gpt-oss-120b` on Groq with JSON mode on categorize. The unit tests fake every SDK.

**To unblock:** put a key per provider in Assistant Settings, press Test Provider, and run one categorize on a few bookmarks. A provider that refuses a field gets its request shape fixed and a test that pins it.

**Recommendation:** create free keys for Google (aistudio.google.com) and Groq (console.groq.com) under the personal Google account and check those two first. Both have free tiers, and Google's client is the one that just moved to a new SDK, so it carries the most risk. Add $5 of API credit to OpenAI and Anthropic only if you want those two proven before the next release. Otherwise check them in the release walk with whatever key exists, and leave any claim that they're verified out of the release notes. Risk of waiting: a request-shape change on one of those four ships unseen, and users would get an error from Test Provider rather than wrong results.

## R-374: Freeze the release on Python 3.14.12 for signed Tcl/Tk

**Blocker:** A Python release. CPython's Windows builds have shipped unsigned Tcl/Tk, and with Smart App Control on, `import tkinter` fails with "An application control policy has blocked this file" (CPython issue 163511). The fix, "Update Windows builds to use signed Tcl/Tk 9.0.5" (PR 165103), merged to the 3.14 branch on 2026-12-30. The first release carrying it is 3.14.12, scheduled for 2027-02-02 by PEP 745. The 6.17.0 folder was frozen on 3.14.10 and bundles Tcl/Tk 9.0.4, where `tcl90.dll`, `tcl9tk90.dll`, `zlib1.dll` and `libtommath.dll` are all unsigned.

**Re-tested 2027-01-01:** PR 165103 and its 3.15 backport are merged, and PEP 745 still lists "3.14.12: Tuesday, 2027-02-02".

**To unblock:** once 3.14.12 is out, install it, regenerate the lock if any wheel changed, build with `python scripts/build_release.py` and run the artifact smoke. Then check every DLL under `_internal` with `Get-AuthenticodeSignature` and confirm the Tcl/Tk files report Valid.

**Recommendation:** Freeze the first release after 2027-02-02 on 3.14.12 or newer, and don't hand-sign or swap in Tcl/Tk builds before then, because a home-made DLL swap is what the lock and the artifact smoke exist to prevent. This fixes only half the Smart App Control problem, since the app's own exe stays unsigned until the SignPath entry above lands, so do both. Until then R-354 tells users plainly what's blocked. Fallback if a release is needed sooner: ship on 3.14.11, the newest 3.14 today, with the README entry from R-354.
