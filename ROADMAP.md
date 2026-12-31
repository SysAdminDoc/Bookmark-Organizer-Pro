# Roadmap: Bookmark Organizer Pro

Actionable incomplete work only. Historical and completed material belongs in `CHANGELOG.md`; blocked work remains in `Roadmap_Blocked.md`.

## Research-Driven Additions (2026-12-31)

Line numbers refer to commit `b72d7e2`. Check a line before relying on it. Code paths sit under `bookmark_organizer_pro/` unless they start with `browser-extension/`, `scripts/`, `tests/` or `packaging/`, or name a root file. Evidence for each item is in `RESEARCH.md`.

These hold for every item below, so they aren't repeated in each one. New or changed desktop text goes through `_()` and `format_plural()`, extension text through `extensionMessage()` and `_locales`, and `python -m bookmark_organizer_pro.i18n --check` passes. New controls get a name and role through `accessible()` and pass `scripts/accessibility_contract_smoke.py`. Any README passage that describes the changed behavior is updated in the same change.

### P0

- [ ] P0: R-347: Move the library revision forward on every restore and rollback
  Why: The desktop, CLI, MCP and REST managers reload only when the stored revision differs from the one they last saw. A restore copies an old revision back, so a server that missed the restore saves its old copy over it and nobody is told.
  Evidence: Reproduced 2026-12-31. `services/recovery_bundle.py:948-961` reinstalls the bundle's library file with its revision, `core/storage_manager.py:240` numbers the next save from it, and `managers/bookmarks.py:568` and `:608` skip the reload on a match. In the probe an MCP-style manager at revision 4 skipped the reload after a restore to 2 plus two adds, then saved, and the restore and both adds were gone. Safepoint restore (`core/storage_manager.py:638`), import rollback (`services/import_sessions.py:682`) and the SQLite backend (`core/sqlite_storage.py:453`, `:539`) copy back the same way.
  Likely the same: `services/atomic_document_store.py:186-199` guards annotations, flows, feeds, smart collections and saved searches with the same equality check, and recovery bundles copy those documents back too.
  Touches: `core/storage_manager.py`, `core/sqlite_storage.py`, `services/atomic_document_store.py`, `services/recovery_bundle.py`, `services/import_sessions.py`, `managers/bookmarks.py`, tests.
  Acceptance: Before a copy-back replaces a file, it reads that file's current revision and writes the restored content at one above the higher of the two, so old bundles and safepoints need no migration. The test restores to a bundle two revisions older and then adds twice, which brings a plain counter back to the number the second manager saw. That manager still reloads before its next save, and the restore and both adds survive. The same test passes for safepoint restore, import rollback, a JSON-to-SQLite and a SQLite-to-JSON restore, and one atomic document store (flows).
  Complexity: L

- [ ] P0: R-348: Stop a held bookmark object from overwriting another program's edit
  Why: Saving a `Bookmark` the caller has held for a while replaces the whole fresh record, so a tag the CLI or the extension just added disappears when the desktop saves a different field.
  Evidence: Reproduced 2026-12-31. `managers/bookmarks.py:980` reloads first, the held object then no longer matches by identity, and `:1000-1003` deep-copies it over the fresh record. Callers that pass a held object: `app_mixins/selection.py:68-73`, `app_mixins/app_shell.py:989`, `:1069`, `ui/dead_links.py:564`, `:621`, `ui/reader_view.py:529`, `services/category_delete_recovery.py:82`, `:123`.
  Touches: `managers/bookmarks.py` (`update_bookmark`), the callers above, tests.
  Acceptance: An update writes only the fields the caller changed, worked out against the state the object was loaded with or passed as named changes. A tag added by `bop` while the desktop holds the same bookmark survives the desktop's next edit to its title. When both sides changed the same field, the later write wins and the log says so.
  Complexity: M

- [ ] P0: R-349: Never let a Trash purge delete a bookmark restored while it runs
  Why: A purge drops the lock while it writes its recovery bundle, then removes every key it planned to remove. A bookmark restored in that window is deleted for good, files included, and the purge reports no errors.
  Evidence: Reproduced 2026-12-31. `managers/bookmarks.py:1774` syncs once, `:1842-1858` writes the bundle without the lock, `:1899-1911` compares against stale memory, `:850-851` drops every removed key on a lost save without checking Trash, and `:1925-1928` deletes the files. The run returned `errors=()`.
  Touches: `managers/bookmarks.py` (purge, `_retry_on_newer_library`), tests.
  Acceptance: Under the lock, right before removal, the purge rechecks that each bookmark is still in Trash and skips any that aren't. A `bop trash restore` landing during the bundle write keeps that bookmark live with its saved page, text and highlights, and the purge result lists it as skipped.
  Complexity: M

### P1

- [ ] P1: R-350: Make the restore checkpoint restorable, pruned and previewed
  Why: Every restore writes a checkpoint of what the user had and the dialog says it's saved, but nothing can read it back. Checkpoints also pile up forever, and the preview never says how many bookmarks each side holds.
  Evidence: Reproduced 2026-12-31. The checkpoint uses `rollback-manifest.json` (`services/recovery_bundle.py:31`, `:782-828`) while validation requires `recovery-manifest.json` (`:505-507`). The dialog promise is at `ui/full_backup.py:209-216` and the CLI's at `cli_commands/maintenance.py:631`. `README.md:753` says a purge bundle restores into an empty folder, but no screen or command lets the user choose one. Two more problems sit in the checkpoint itself. It copies files raw (`:795-798`), so a live SQLite library can miss pages still in its write-ahead log, while bundles go through SQLite's backup (`_sqlite_snapshot`, `:245-255`). It can also hold both backends, which restore validation refuses (`:576-579`, `:841-844`).
  Touches: `services/recovery_bundle.py`, `ui/full_backup.py`, `cli_commands/maintenance.py`, `README.md`, tests.
  Acceptance: A checkpoint copies SQLite through `_sqlite_snapshot`, keeps only the active backend, shows up in Restore Everything and in the CLI restore, and restoring it brings back the pre-restore library exactly, on both backends. Only the newest five checkpoints are kept. The restore preview shows the bookmark count of the bundle and of the current library. A purge bundle can be restored into a folder the user picks, or the README stops saying it can.
  Complexity: L

- [ ] P1: R-351: Keep Gmail-style hash routes in the duplicate check
  Why: Two Gmail message links collapse into one bookmark, so the second save is silently dropped. The 6.17.0 changelog names this case as fixed.
  Evidence: Reproduced 2026-12-31. `utils/url.py:227-235` keeps a fragment only when it starts with `/` or `!`, so `#inbox/<id>` is cut. `managers/bookmarks.py:2160` then treats the second link as a duplicate. Claim at `CHANGELOG.md:682`.
  Touches: `utils/url.py`, `managers/bookmarks.py`, `README.md:532`, tests.
  Acceptance: A fragment that holds a slash anywhere (`#inbox/<id>`, `#label/x/<id>`) stays in the match key, plain anchors such as `#section-2` still collapse, and two Gmail message links save as two bookmarks. Existing libraries rebuild their keys on load without merging anything.
  Complexity: S

- [ ] P1: R-352: Ask Firefox for data consent before page content or tab addresses leave the browser
  Why: Mozilla's policy treats anything the add-on hands to the desktop app as transmitted data, and optional types must be requested from a user action. The extension declares `websiteContent` as optional but never asks for it, and the already-saved badge sends tab addresses under a type it never declares.
  Evidence: `browser-extension/manifest.firefox.json:63-67` declares `bookmarksInfo` required and `websiteContent` optional. Page copies and selections go out from `shared.js:663-670`, `popup.js:119-121`, `:314-317`, `sidepanel.js:424` and `background.js:342-347`. Saves that couldn't reach the app wait in a queue and are sent later by `retryPendingSaves` (`shared.js:1244-1265`). The badge lookup at `background.js:355-377` sends each tab's address. `options.js:184-192` requests the tabs permission only. `README.md:577-582` describes the consent categories as if they were enforced.
  Touches: `browser-extension/manifest.firefox.json`, `shared.js`, `popup.js`, `sidepanel.js`, `background.js`, `options.js`, `scripts/build_extension.py`, `README.md`, the extension smoke.
  Acceptance: The Firefox manifest declares `browsingActivity` as optional too. Saving a page copy or a selection from the popup, the sidebar or the context menu calls `permissions.request({ data_collection: [...] })` from the user action the first time, and turning the badge on in Options asks for `browsingActivity`. Declining saves the address and title only and leaves the badge off. Since Firefox lets users withdraw consent later, the retry queue checks it again before sending a queued page copy or selection and drops that part if consent is gone. The Chromium build behaves as it does today.
  Complexity: M

- [ ] P1: R-353: Send `store=false` to Gemini and say what the free tier means
  Why: Since 2026-10-26, new paid Gemini projects keep requests by default, and the app never opts out. The README recommends the free tier, whose terms let Google use the content and have people read it, without saying so.
  Evidence: `ai.py:1255-1263` builds the config with no `store`, and the stream call at `:1320` uses the same. google-genai 3.12.0's `GenerateContentConfig.store` overrides the project setting. Free-tier listing at `README.md:1032`. Provider sign-up hint at `ai.py:179`.
  Touches: `ai.py`, `README.md`, the Gemini hint in Assistant Settings, tests.
  Acceptance: Every Gemini generate and stream request carries `store=False`, and a test pins it on the config. The README's Free Options entry and the Assistant Settings hint for Gemini say free-tier prompts may be used to improve Google's products and read by reviewers.
  Complexity: S

- [ ] P1: R-354: Stop calling the release signed, and explain Smart App Control
  Why: The dependency check tells users to reinstall "the complete signed release", and no release is signed. Windows 11 with Smart App Control on blocks an unsigned file whenever Microsoft's reputation service can't vouch for it, and that can include this app's exe and its Tcl/Tk DLLs. The README doesn't mention it.
  Evidence: `bootstrap_dependencies.py:121` and `README.md:1193`, asserted by `tests/test_core.py:1655` and `tests/test_packaging.py:518`, `:544`. CPython issue 163511 shows the "An application control policy has blocked this file" failure on the same unsigned Tcl/Tk, on a plain Python 3.14.11 install, so a source install hits it too. Microsoft's Smart App Control FAQ says there's no way to allow one app, and that recent Windows updates let users turn the feature back on without reinstalling.
  Touches: `bootstrap_dependencies.py`, `README.md`, the three tests.
  Acceptance: The message and the README say "the complete release zip". A README troubleshooting entry names the Smart App Control error, says the release isn't signed yet and that Windows has no per-app exception, and gives the two real choices: turn Smart App Control off in Windows Security (it can be turned back on later on an updated Windows 11) or wait for a signed release. The word "signed" comes back once SignPath signing ships (see `Roadmap_Blocked.md`).
  Complexity: S

- [ ] P1: R-355: Report a Wayback save only once a capture exists, and say the copy is public
  Why: The save counts any 200 as success and hides every failure, while archive.org's save API wants a key and runs captures as jobs. Users also aren't told the copy and its full address, query string included, become public.
  Evidence: `utils/metadata.py:222-243`, with `except Exception: pass` at `:243`. The SPN2 document says `/save` "requires authentication". `README.md:771` promises "you'll see whether it worked", and `CHANGELOG.md:223-224` describes the same toast.
  Touches: `utils/metadata.py`, the Wayback menu action and its toast, `README.md` (the feature entry and Safety Notes), tests.
  Acceptance: After asking for a save, the app checks for a capture newer than the request (availability API or the returned job) and reports saved, still running or failed with the reason. Failures reach the log. The warning comes before the action without a dialog: the menu item reads "Save a public copy to the Wayback Machine", and for an address with a query string it adds that the full address will be public. First settle the Open Question in `RESEARCH.md` on whether an anonymous save still works. If it doesn't, add an optional archive.org key in Settings, stored through the same keyring path and file fallback as the AI provider keys.
  Complexity: M

- [ ] P1: R-356: Recheck address collisions when Replace Site Address applies
  Why: The collision check runs when the plan is built. A bookmark saved at a target address while the preview is open ends up duplicated when the plan applies.
  Evidence: Reproduced 2026-12-31. Plan-time check at `managers/bookmarks.py:1479`. Apply at `app_mixins/tools_maintenance.py:449-466` and `managers/bookmarks.py:1009-1027` doesn't check again.
  Touches: `managers/bookmarks.py`, `app_mixins/tools_maintenance.py`, tests.
  Acceptance: Apply rechecks each target under the lock, skips any that now collide, and the result names how many were skipped and why.
  Complexity: S

- [ ] P1: R-357: Meet text contrast for status colors and the light popup in every theme
  Why: Status text in several built-in themes is hard to read, worst on a selected row, and the light popup's main button and focus ring fall below the usual minimums.
  Evidence: Measured 2026-12-31 from the palettes. "Needs review" in Nord is 2.46:1 on a normal row and 1.80:1 selected. Solarized Dark is 3.25 and 2.91, Monokai 3.93 and 2.43, Gruvbox 4.29 and 2.56, and GitHub Light's "In progress" is 3.46. Colors come from `app_mixins/bookmarks.py:61-71` and the palettes in `theme_runtime.py`. In the light popup the primary button is 2.97:1, `--subtle` is 4.43 and 4.11, and the focus outline is 2.06 and 1.38 (`browser-extension/popup.css:20`, `:24-45`, `:269-277`, `:370-375`).
  Touches: `app_mixins/bookmarks.py`, `theme_runtime.py`, `browser-extension/popup.css`, tests.
  Acceptance: A test computes every theme's status colors against its normal and selected row colors and requires 4.5:1. The light popup's button text and `--subtle` reach 4.5:1 and its focus ring 3:1 against what surrounds it.
  Complexity: M

- [ ] P1: R-373: Fix the desktop import from a Zen profile
  Why: Picking a Zen profile in the Import Center fails. The picker hands every browser except Firefox the Chromium `Bookmarks` file, and the Zen importer accepts only `places.sqlite`.
  Evidence: Verified in source. `app_mixins/import_export.py:575` chooses `places.sqlite` only when `browser == "firefox"`, while `importers.py:593` puts Zen in `FIREFOX_FAMILY` and `:901-902` refuses any other file name. The test calls the importer with `places.sqlite` directly and skips the picker (`tests/test_import_sessions.py:504`). `README.md:498` lists Zen as detected.
  Touches: `app_mixins/import_export.py`, tests.
  Acceptance: The picker asks `BrowserProfileImporter.is_firefox_family()` which file to use, and a test drives the picker path with a Zen profile and gets its bookmarks.
  Complexity: S

### P2

- [ ] P2: R-358: Cap the MCP HTTP body and tighten its Origin and host checks
  Why: The HTTP transport reads a whole POST body into memory before checking the token, compares Origin hosts without ports, and a wildcard bind answers every request with 421.
  Evidence: `mcp_server.py:599-606` grows `body +=` with no limit, before `_validate` at `:662-669`. `:640-652` compares host names only. `:716-724` sets the allowed hosts to the bind address, so `--host 0.0.0.0` allows only the literal `0.0.0.0`.
  Touches: `mcp_server.py`, `README.md:78-80`, tests.
  Acceptance: A body over a fixed cap (4 MiB is plenty for MCP) gets 413 before it's buffered, judged from Content-Length when sent and counted while reading otherwise, into a `bytearray`. Origin must match scheme, host and port. A wildcard bind is refused at start with a message pointing to `--host 127.0.0.1`, since the README documents loopback use only.
  Complexity: S

- [ ] P2: R-359: Keep credential security events apart from routine use
  Why: Every accepted request adds one event to the same 500-event list that holds credential create, rotate and revoke records. With the already-saved badge on, a few hundred page loads push those records out.
  Evidence: `services/mcp_auth.py:34`, `:685-689`, `:776-800`. Refused requests already have their own burst ring (`:909-928`).
  Touches: `services/mcp_auth.py`, the audit list in the CLI and Settings, tests.
  Acceptance: Successful uses are folded into per-credential counts with first and last times, or kept in their own ring. Create, rotate and revoke events survive 10,000 accepted requests, and the audit view still shows recent use.
  Complexity: S

- [ ] P2: R-360: Lift the LanceDB pin past its code-execution advisory and refresh the lock
  Why: The project pins `lancedb>=0.37,<0.38` and locks 0.37.1, inside GHSA-x8v2-vj73-gfwm (fixed in 0.41.0). Reach is low today, but the pin also blocks every later fix. The lock also holds fastmcp 4.2.11, anyio 4.16.0 and python-dotenv 1.2.4 inside published advisories, and the build uses setuptools 80.10.2.
  Evidence: `pyproject.toml:48`, `pylock.toml`. PyPI lists lancedb 0.42.1 with a `cp311-abi3-win_amd64` wheel, Python 3.11 and up, and one new dependency (`lance-namespace`). fastmcp 4.2.12 fixes GHSA-fv6q-rxqh-729h. Calls the app makes: `services/vector_store.py:435`, `:1558`.
  Touches: `pyproject.toml`, `pylock.toml`, the `build_tools` pins in `packaging/release_manifest.json`, `services/vector_store.py` if an API moved, tests.
  Acceptance: The pin reads `lancedb>=0.42.1,<0.43` and fastmcp is at least 4.2.12. The lock is regenerated with hashes, python-dotenv moves to 1.2.5 or newer, anyio to the first fixed release once one exists, and the build's setuptools to 84.1 or newer, the vector store tests pass on the new LanceDB, and an existing index opens without a rebuild.
  Complexity: M

- [ ] P2: R-361: Read each locked package's own advisory list in the audit
  Why: LanceDB published its advisory on its repository only. OSV and PyPI's feed still don't list it, so the project's audit can't see it, and the same was true for four other packages in the lock or the build.
  Evidence: `scripts/dependency_vulnerability_audit.py:20` queries `pypi` and `osv` only. The 2026-12-31 OSV query over all 125 locked packages returned only the already-suppressed Pillow advisory. anyio and python-dotenv are transitive, and setuptools comes from the `build_tools` pins in `packaging/release_manifest.json`, installed by `scripts/build_release.py:111-116`, not from the runtime lock.
  Touches: `scripts/dependency_vulnerability_audit.py`, `security/pip_audit_suppressions.json` if the format grows, tests.
  Acceptance: For every package in `pylock.toml` and the `build_tools` pins whose PyPI metadata names a GitHub repository, the audit reads `repos/<owner>/<repo>/security-advisories` and matches the affected ranges against the pinned version. It authenticates through `gh` or `GITHUB_TOKEN` (125 packages is past the 60-an-hour anonymous limit), caches answers for a day, and when GitHub can't be reached it reports "repository advisories not checked" rather than clean. A run on today's lock names the LanceDB, fastmcp, anyio, python-dotenv and setuptools advisories, and the existing suppressions still apply.
  Complexity: M

- [ ] P2: R-362: Ship third-party license notices in the Windows zip
  Why: 18 bundled packages ship with no license file, among them ONNX Runtime, pyarrow, tokenizers, protobuf, pydantic-core and certifi. The zip also lacks the CPython and Tcl/Tk licenses and the app's own LICENSE.
  Evidence: Zip listing of 6.17.0 checked against `pylock.toml` on 2026-12-31. The spec collects package data at `packaging/bookmark_organizer.spec:218-234`.
  Touches: `packaging/bookmark_organizer.spec`, `scripts/build_release.py`, `scripts/release_artifact_smoke.py`.
  Acceptance: The build writes a `THIRD-PARTY-NOTICES.txt` at the zip root from each locked package's license metadata and files, adds the CPython and Tcl/Tk licenses and copies `LICENSE`. The artifact smoke fails when a locked runtime package has no entry.
  Complexity: M

- [ ] P2: R-363: Make the README network list match the inventory it claims to come from
  Why: The README says its network list is generated from the same inventory as the first-run notice, so nothing can reach the network unlisted. Nothing generates it, two README entries aren't in the inventory, and one control names a setting that doesn't exist.
  Evidence: `README.md:1048-1049`. `services/egress.py:81-189` has no entry for the HTTPS check or the scheduled link check that the README lists. `README.md:1070` and `services/egress.py:98` say "Settings, Appearance, Show site icons", while the control is "Show and fetch site icons" (`app_mixins/tools.py:101`).
  Touches: `services/egress.py`, `README.md`, a small generator script under `scripts/`, tests.
  Acceptance: The two missing features join `EGRESS_INVENTORY`, the site icons control names the real setting, and a script writes the README section between markers from the inventory. A test fails when the README section and the inventory differ.
  Complexity: S

- [ ] P2: R-364: Tell the truth when undoing a delete can't bring the bookmark back
  Why: Undo reports success when the restore is refused because a live bookmark now has the same address, and the step leaves history as if it worked.
  Evidence: `commands.py:206-209` ignores the return value of `restore_from_trash` (`managers/bookmarks.py:1678-1697`).
  Touches: `commands.py`, the Undo toast, tests.
  Acceptance: A refused restore keeps the step in history, and the toast says which bookmark couldn't come back and why. Restores that succeed behave as today.
  Complexity: S

- [ ] P2: R-365: Carry a category rename into rules, saved searches and smart collections
  Why: Rules file bookmarks into categories by name, so after a rename they keep filing into the old name, and searches that filter on it stop matching.
  Evidence: Likely, from the source. `services/organization_rules.py:242` stores `set_category` by name. Renames happen in `managers/bookmarks.py:1301` and `core/category_manager.py:355`, neither of which touches rules, `services/saved_searches.py` or `services/smart_collections.py`.
  Touches: the two rename paths, `services/organization_rules.py`, `services/saved_searches.py`, `services/smart_collections.py`, tests.
  Acceptance: Renaming a category, nested ones included, rewrites every rule action, saved search and smart collection that names it, as one undoable step. The rename result says how many of each changed.
  Complexity: M

- [ ] P2: R-366: Apply changed import choices to rows already marked excluded or duplicate
  Why: On an unfinished import, changing a choice such as the duplicate handling skips rows the first pass already settled, so the new choice applies to only part of the file.
  Evidence: Likely, from the source. `services/import_sessions.py:38`, `:278-283`, `:515-520`, `:804-810`.
  Touches: `services/import_sessions.py`, the import review screen, tests.
  Acceptance: Changing a choice re-evaluates every row it affects that hasn't been written yet, and the review counts update to match.
  Complexity: M

- [ ] P2: R-367: Import Zen's spaces, pinned tabs, folders and Essentials
  Why: Arc users who moved to Zen keep their sidebar in `zen-sessions.jsonlz4`, not in `places.sqlite`, and the Zen import reads bookmarks only. Zen 1.25b also imports from Arc and keeps renamed tab names.
  Evidence: `importers.py:584-593` reads Zen as a Firefox profile. Zen's session manager writes `zen-sessions.jsonlz4` with the sidebar's tabs, groups, folders and split views. JSONLZ4 readers already exist in `importers.py`, `batch_import.py`, `import_center.py` and `cli_commands/migration.py`.
  Touches: `importers.py`, `import_center.py`, `cli_commands/migration.py`, `README.md:498`, a sample fixture, tests.
  Acceptance: Lands after R-373. Importing a Zen profile offers its spaces as categories, with folders nested, and pinned tabs and Essentials tagged so they're easy to find. Renamed tab titles are kept. A profile without the session file imports as today.
  Complexity: M

- [ ] P2: R-368: Wrap page titles in the untrusted envelope when categorizing
  Why: The categorize prompt puts page-derived titles in raw, so a hostile title can steer its own category and tags. The summary and chat prompts already wrap page text.
  Evidence: `ai.py:862-905`, compared with `wrap_untrusted_text` at `services/ai_context.py:194`.
  Touches: `ai.py`, tests.
  Acceptance: Titles, descriptions and any other page-derived field in the categorize and tag prompts go through `wrap_untrusted_text`. A test with a title that says to file it under a made-up category gets a normal result from the stub provider and shows the envelope in the prompt.
  Complexity: S

### P3

- [ ] P3: R-369: Declare the MCP search card's display modes on the resource
  Why: MCP Apps v2.2.0 deprecated `appCapabilities.availableDisplayModes`. Hosts still fall back to it, but only when the resource itself declares nothing.
  Evidence: `mcp_search_card.py:29` declares `{"ui": {"prefersBorder": True}}` and `:268` still sends `availableDisplayModes: ["inline"]`.
  Touches: `mcp_search_card.py`, tests.
  Acceptance: The resource's `_meta.ui` lists `inline` as its display mode, and the deprecated field is gone from the card.
  Complexity: S

- [ ] P3: R-370: Add a switchable "a new version is out" notice, off by default
  Why: Users on old builds miss fixes because the only update path is the blocked tufup apply stage. A plain notice is allowed by the no-tracking rule when it's disclosed and can be turned off.
  Evidence: `services/updates.py` holds only the tufup path. The R-41 entry in `Roadmap_Blocked.md` recommends this notice.
  Touches: `services/updates.py`, Settings, the About window, `services/egress.py`, `README.md`, tests.
  Acceptance: With the setting on, the app reads the GitHub releases feed at most once a day, compares versions and shows one dismissible toast with the release link. The request sends no identifiers. It's listed in the network inventory, and it stays off until the user turns it on.
  Complexity: M

- [ ] P3: R-371: Read articles aloud in Reader View with Windows voices
  Why: Text-to-speech is one of the most-asked read-later features (Karakeep's request has 9 reactions), and Windows ships voices, so it can run with nothing sent anywhere.
  Evidence: No speech code exists in the app. pywin32 is already in the lock (`pylock.toml:1056`), which gives access to SAPI voices.
  Touches: `ui/reader_view.py`, a small speech service under `services/`, Settings for voice and rate, `README.md`, tests.
  Acceptance: Reader View gets Play, Pause and Stop. Speech runs on its own thread with COM initialized there, starts at the reading position, follows the text it reads, and stops when the window closes. It picks an installed voice for the article's language (lingua already detects it) and falls back to the chosen default. It never starts by itself, so it can't talk over Narrator. Source installs without pywin32 hide the controls.
  Complexity: M

- [ ] P3: R-372: Size text right on a second monitor with a different scale
  Why: Tk scaling is set once from the system DPI, so a window opened or moved onto a monitor at another scale may show text too small or too big.
  Evidence: Needs live validation. `launcher.py:93-116` sets Tk scaling once from `GetDpiForSystem()`. `desktop_bootstrap.py:28` declares per-monitor DPI awareness, so Windows won't rescale the window either, and `ui/window_geometry.py:100-160` restores windows onto any connected monitor.
  Tk 9.0 sets `tk scaling` for the whole app and its manual says it's undefined whether existing widgets resize after a change. `README.md:692` promises that 11-point text looks the same size at 100% and 150%.
  Touches: `launcher.py`, `desktop_bootstrap.py`, `ui/window_geometry.py`, `app_mixins/zoom.py` (named fonts), `ui/treeview.py` (row heights), `README.md:692`, tests.
  Acceptance: First confirm on two monitors at 100% and 150%, with the main window and a dialog open on different monitors. If text is wrong, the app follows the monitor the main window sits on: on a DPI change it updates the named fonts and the table's row height rather than relying on `tk scaling` alone, and the README says what happens to a dialog on the other monitor.
  Complexity: L

- [ ] P3: R-375: Prove popup and side-panel saves skip Chrome's local network prompt
  Why: The README says no extension save to `127.0.0.1` raises Chrome's local network prompt. Only the service worker's save is tested, and the popup and side panel send their own requests.
  Evidence: Needs live validation. `README.md:446-450` makes the claim. `_local_network_access_check` in `scripts/extension_e2e_smoke.py:179-211` saves from the service worker only (ea04383), and even the smoke's "popup" and "side panel" saves run inside the worker (`:684-707`). The real popup and side panel pages call `saveBookmarkPayload` (`shared.js:183`) from their own documents.
  Touches: `scripts/extension_e2e_smoke.py`, `README.md:446-450` if a prompt appears.
  Acceptance: The smoke also saves once from the popup page and once from the side panel page and fails if either is blocked or changes the local network permission from its unasked state. If Chrome does prompt for either, the README says so and the save moves to the service worker.
  Complexity: S
