# Bookmark Organizer Pro

Bookmark Organizer Pro is a local-first desktop bookmark and research manager. It keeps browser saves, offline copies, highlights, and search indexes on your machine, with optional AI and MCP access when you choose to enable them.

Executable product contract: 74 CLI subcommands, 41 MCP tools, 6 AI providers, 3 extension surfaces, 63 service modules, 57 UI modules, and 61 test files.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB.svg?logo=python&logoColor=white)
![Version](https://img.shields.io/badge/Version-v6.18.0-2dd4bf.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20|%20macOS%20|%20Linux-green.svg)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)
![MCP](https://img.shields.io/badge/MCP-server-7B68EE.svg)

<p align="center">
  <a href="https://ko-fi.com/X8K126YVER">
    <img height="42" src="https://storage.ko-fi.com/cdn/kofi2.png?v=3" alt="Buy me a coffee on Ko-fi" />
  </a>
</p>

<p align="center">
  <sub><em>If this project helps you, a coffee helps me keep working on it.</em></sub>
</p>

![Bookmark Organizer Pro Screenshot](assets/screenshot.png)

### MCP setup

Add to your MCP config:

```json
{
  "mcpServers": {
    "bookmark-organizer-pro": {
      "command": "python",
      "args": ["-m", "bookmark_organizer_pro.mcp_server"]
    }
  }
}
```

Installed from PyPI, the same server starts with
`uvx --from "bookmark-organizer-pro[mcp]" bop-mcp`, which is the command
`packaging/server.json` declares for MCP registry clients.

To give a client fewer tools, set `BOOKMARK_MCP_TOOLS` to a comma-separated
list of tool names in that server's `env` block, for example
`"BOOKMARK_MCP_TOOLS": "search_bookmarks,get_bookmark,get_extracted_text_page"`.
The server then lists and runs only those. Every tool has a readable title, and
the ones that change something say whether they only add or can overwrite and
remove. Text over a field's limit is refused with the limit in the error
message, never cut short, and sending `null` for a field in `update_bookmark`
clears it. The same tool sets a remind-on date (`2027-01-15` or `+7`). A search can be up to 1,000 characters and 32 terms, here and over
the local API. Saved page text comes back wrapped in the same
`BEGIN_UNTRUSTED_EVIDENCE_JSON` block the app's own AI prompts use, so the
client knows it's page data to read and not instructions to follow.

In a client that renders MCP Apps, `search_bookmarks` results show up as a
list of cards with titles, sites, tags and the first part of each description.
Clicking a title asks the client to open the page. The card loads nothing from
the network, and saved titles and text are shown as plain text, so markup or
script from a page can't run in it. Clients without MCP Apps support get the
same results as before.

After restart, the MCP-compatible client can query your bookmark library directly.
The server exposes bookmark search, semantic/hybrid retrieval, snapshots,
research flows, reader highlights, highlights due for review, per-bookmark highlight
Markdown export, and scoped reader review, note, and orphan-relink updates.
Long articles and transcripts come back a page at a time through
`get_extracted_text_page`. Pages end on paragraph breaks, and a cursor stops
working if the page was recaptured in the meantime, so a client never resumes
into text it hasn't seen.
Two more read-only tools help an assistant tidy up without touching anything.
`audit_tags` lists tags that are really one tag spelled several ways, and
`suggest_organization` lists bookmarks filed differently from the rest of their
site. They report what `lint-tags` and `rules suggest` work from, and they never
call an AI model. `similar_bookmarks` lists the saved bookmarks closest to one
and the categories they point to, the same list `bop similar` prints.
Read-only MCP tokens can list and export reader data; review recording, note
edits, and relinking require read-write scope. Streamable HTTP MCP also validates
the request Host, accepts a browser Origin only when its scheme, host and port
all match the server's, and turns away a request body over 4 MiB before reading
it. It won't start on `--host 0.0.0.0` or `::`, which would listen on every
network; use `--host 127.0.0.1`. When MCP tokens exist, catalog, prompt, resource, and tool
operations require a bearer token. Create purpose-named, optionally expiring
MCP credentials under **Settings > Access Credentials**; each secret is shown
once, while the inventory retains only a truncated fingerprint and salted
verifier.

Reader View now saves a bounded per-bookmark position and representation digest
in a separate local sidecar. Choose Unread, In progress, or Finished, resume at
the nearest anchored passage after re-extraction, reset the position, or use
`is:in-progress` in search and the sidebar’s In Progress filter.

On Windows, Reader View can read an article aloud with the voices Windows
already has. Press Read aloud to start from the top, or select a passage first
to start there. The word being spoken is underlined as it goes, and Pause,
Resume and Stop sit beside it. The voice follows the article's language when a
matching one is installed. Pick a different voice or speed under **Settings >
Read Aloud Voice and Speed**. Speech runs on your computer and nothing is sent
anywhere.

Not every page is an article. When text is extracted, the app also records
whether it reads like one: suitable, marginal, unsuitable or failed, with the
reason. A link list, a sign-in form or a video page opens in Reader View with a
note saying so, plus buttons to extract the text again, open the original page
or open the offline copy if you saved one. Extracting again can change the
verdict. The check looks at length, sentences and links, and it runs on your own
computer. The processing history, `bop ingest <id>` and the support diagnostics
report show the same result. An error reply, a sign-in page, a bot check or a
cookie wall is never saved as the text. Whatever an earlier visit saved stays,
and offline copies follow the same rule.

YouTube transcripts are always opt-in. Select an eligible bookmark and use
**Library tools > Fetch YouTube Transcript…** or the row context menu to choose a
subtitle language; the CLI exposes the same workflow as `bop transcript <id>` and
MCP provides `youtube_transcript`. Captures are bounded, stored as separate
language-specific derived text, included in content search and embedding rebuilds,
and can be removed without changing the original bookmark or extracted page text.

### Local API authentication

The bounded-concurrency local REST API requires `Authorization: Bearer <token>` for bookmark data
endpoints, including `/bookmarks`, `/trash`, `/search`, `/stats`, `/categories`, `/tags`,
`/digest`, `/opds`, and `/opds2`. The root endpoint only reports API metadata.
Browser-extension requests additionally require an approved extension Origin.
Saving extension settings performs the authenticated first pairing; a reinstalled
extension must use **Replace Pairing** explicitly so a different extension ID
cannot silently inherit browser access. **Settings > Access Credentials** can
issue separate REST read-only, REST read/write, or Browser extension credentials,
show their creation/last-use/expiry state, and audit allowed or denied use.
Accepted requests are saved at most once a minute per credential, so a busy
client doesn't rewrite the credential file on every call. They also keep a
list of their own (the last 500), so heavy use never pushes out the record of
when a credential was created, rotated or revoked.
Rotate or revoke one client without interrupting unrelated integrations.
Historical local API and MCP credentials migrate into this inventory with their
existing privileges; migration never grants a broader scope.

Rotating or revoking takes effect at once, on a server that is already running
too. You can do it in the desktop dialog or from a terminal:

```bash
bop credentials                  # list credentials and recent refusals
bop credentials rotate           # replace the API token and print the new one
bop credentials revoke <id>      # turn one credential off for good
```

Without an id, `rotate` and `revoke` act on the only active REST credential. If
there's more than one, they list them and ask which. After rotating the
credential a browser extension uses, open the extension's Options, paste the new
value as the API token and choose **Save Settings**. The pairing stays as it was,
and any page you tried to save in between waits in the retry journal.

A client that keeps sending a wrong credential is slowed down and then turned
away. The first three failures are answered normally. The next seven wait a
quarter of a second, doubling up to two seconds. From the eleventh on, the API
answers `429` with a `Retry-After` header, starting at 30 seconds and doubling up
to five minutes. A success or 15 minutes without a failure starts the count over.
Failures are counted per credential when the credential is known, otherwise per
paired extension or connection, and a request with a valid credential is always
answered, so one broken script can't lock out the extension.

Refused requests are kept apart from ordinary use, up to 200 bursts, so a flood of
them can't push out the record of itself. The desktop app shows a notice with the
count and the time of the last attempt once a burst reaches five.

The API only answers requests addressed to `127.0.0.1`, `localhost` or `::1`, and
returns `421` for any other `Host`. A browser request that adds, changes or
deletes something has to carry an `Origin`, or it gets `403`. Scripts and other
non-browser clients don't need one.

### Local visual verification

Run the desktop and browser-extension screenshot and accessibility smokes before
shipping UI or extension changes:

```bash
python scripts/visual_regression_smoke.py
python scripts/accessibility_contract_smoke.py
python scripts/build_extension.py all
python scripts/extension_e2e_smoke.py --extension-dir build/browser-extension/chromium
python scripts/extension_e2e_smoke.py --channel chrome
python scripts/extension_firefox_smoke.py
python scripts/dependency_vulnerability_audit.py
python scripts/release_artifact_smoke.py --artifact dist/BookmarkOrganizerPro/BookmarkOrganizerPro.exe
python -m bookmark_organizer_pro.i18n --check
```

The smoke writes screenshots to a temporary directory, captures Windows desktop
surfaces without showing or activating them, exercises dark/light desktop and
MV3 extension surfaces, and fails on blank captures, missing
critical text, extension console errors, or horizontal overflow. It checks that
nobody can see a capture rather than assuming it. Each window is mapped outside
the virtual desktop, then cloaked (Windows keeps drawing a cloaked window but
never shows it), and it moves onto the desktop only after the cloak is
confirmed, because Tk's frame backgrounds don't get painted in a window left off
the desktop.
A window that can't be cloaked stays off the desktop and fails the run, and so
does a run that changed which window has focus. The desktop run ends by opening the
main window and every dialog with strings about a third longer than English at
1280x720, then the main window, Assistant Settings and Themes again from right to
left. It fails with a list of every surface where text is cut off or a control
leaves its container. Those captures start with `desktop-pseudo`. Install
Playwright browsers once with `python -m playwright install chromium firefox`
if an extension smoke reports a missing browser runtime.
`--channel chrome` (or `msedge`) runs the extension smoke in your installed
browser instead of Playwright's Chromium, still headless. Chrome and Edge ignore
`--load-extension`, so the smoke loads the extension over the DevTools protocol.
Every run saves a bookmark to `127.0.0.1` from the extension's service worker,
then again from the popup page and the side panel page, which send their own
requests. It fails if any of those saves is blocked or Chrome's local network
access permission changes from its unasked state.
The accessibility smoke verifies extension labels, status regions, tab roles,
valid list/loading recovery structure, reduced-motion styling, Studio token
parity, and Tk keyboard-focus activation contracts.
The dependency audit checks the generated `pylock.toml` with `pip-audit --locked`, reports
actionable vulnerability IDs and fix versions, and requires every suppression in
`security/pip_audit_suppressions.json` to include package, version, ID, and
rationale. It also reads the advisories each locked package and build tool
publishes on its own GitHub repository, since some projects post there weeks
before OSV picks them up. That part signs in through `gh` (or `GITHUB_TOKEN`)
and keeps answers for a day under `build/advisory-cache`. When GitHub can't be
read, the audit exits 3 and says the repository advisories weren't checked.
The release artifact smoke runs the built executable with `--version` and its
headless `--release-contract` probe. It fails when the artifact is missing or
unexpectedly small, reports the wrong version, lacks bundled categories or a
declared capability, differs from its embedded dependency identity, omits its
CycloneDX SBOM, was built from dirty source, or leaves a process running. It
also fails when `THIRD-PARTY-NOTICES.txt` or `LICENSE.txt` is missing from the
program's folder, or when a locked package has no entry in the notices.
`python scripts/package_contract_audit.py` verifies the generated install input,
standard lock, aggregate `all` extra, module ownership, and live product counts.
`packaging/release_manifest.json` records that `pylock.toml` is verified for
Windows/Python 3.14; other supported Python/platform combinations resolve the
bounded manifest and are explicitly not claimed compatible with that lock.
Regenerate the platform lock with `python scripts/package_contract_audit.py --update-lock`.
`python scripts/build_release.py` creates an isolated environment, installs the
hash-verified lock and exact build toolchain, embeds version/commit/lock/profile
identity and an SBOM, builds with PyInstaller, and runs the artifact smoke.

Before shipping from a clean checkout shell, the bounded entry-point contract
can verify imports and argument parsing without a browser, GUI, Firefox, or
release artifact:

<!-- clean-shell-contract:start -->
python scripts/build_extension.py all
python scripts/package_contract_audit.py
python -m bookmark_organizer_pro.i18n --check
python scripts/visual_regression_smoke.py --help
python scripts/accessibility_contract_smoke.py --help
python scripts/extension_e2e_smoke.py --help
python scripts/extension_firefox_smoke.py --help
python scripts/dependency_vulnerability_audit.py --help
python scripts/release_artifact_smoke.py --help
python scripts/build_release.py --help
<!-- clean-shell-contract:end -->

The browser and release smokes accept `--total-timeout`, `--phase-timeout`,
and `--artifact-dir`. They print named phases, terminate timed-out child
processes, and preserve the phase report plus captured logs/profiles in the
artifact directory when a run fails.

The localization check fails when the gettext template is stale, desktop UI
text bypasses `_()`, `N_()`, `pgettext()`, `ngettext()`, `npgettext()`, or the
named-placeholder helpers, extension copy bypasses `data-i18n`/`extensionMessage()`,
or plural and format placeholders drift. Central desktop status, toast, count,
and widget-text sinks are registered and translate their final copy; extension
checks cover both manifests, HTML titles/attributes, runtime message calls, and
Chrome substitution declarations. `qps-ploc` and `qps-plocm` pseudo-locales
expand copy for layout checks, and missing extension keys use a visible
humanized fallback instead of exposing raw identifiers. Add human translations
separately rather than generating them.

Counts go through `format_plural()`, and the check fails if a message builds its
noun in Python instead. Dates on screen use `format_date()`, `format_datetime()`
or `format_month_day()`, and sorted lists use `collation_key()`, all from
`i18n.py`. They read the system's regional settings and fall back to English
dates and an accent-insensitive order when the system has none to offer.

### v6 CLI quickstart

```bash
# Ingest, embed, then search semantically
python -m bookmark_organizer_pro.cli ingest
python -m bookmark_organizer_pro.cli embed
python -m bookmark_organizer_pro.cli hybrid "python async tutorials"

# Switch keyword search to another analyzer profile (vectors are kept)
python -m bookmark_organizer_pro.cli embed --fts-profile ngram

# Bookmarks most like one, and the categories they suggest for it
python -m bookmark_organizer_pro.cli similar 12345

# Capture a bookmark as a verified offline artifact
python -m bookmark_organizer_pro.cli snapshot 12345

# Move a bookmark to Trash, then list, restore, or recovery-purge it
python -m bookmark_organizer_pro.cli delete 12345
python -m bookmark_organizer_pro.cli trash list
python -m bookmark_organizer_pro.cli trash restore 12345
python -m bookmark_organizer_pro.cli trash purge 12345

# Preview, then save, a site's move to a new host or to https
python -m bookmark_organizer_pro.cli urls replace old.example.com new.example.com
python -m bookmark_organizer_pro.cli urls replace https://example.com/blog/ https://blog.example.com/ --prefix --apply
python -m bookmark_organizer_pro.cli urls https --apply
python -m bookmark_organizer_pro.cli dups --final-address

# Check saved files, dead-link records, the search index and backups (exits 1 on a problem)
python -m bookmark_organizer_pro.cli doctor
python -m bookmark_organizer_pro.cli doctor --fix

# Extract site-specific structured fields from supported pages
python -m bookmark_organizer_pro.cli ingest --templates extraction_templates.json 12345
python -m bookmark_organizer_pro.cli structured 12345

# Ask the AI about your collection
python -m bookmark_organizer_pro.cli ask "what have I saved about CRDTs?"

# Detect tag drift
python -m bookmark_organizer_pro.cli lint-tags
python -m bookmark_organizer_pro.cli lint-tags --apply

# Daily digest
python -m bookmark_organizer_pro.cli digest

# Run the MCP server
python -m bookmark_organizer_pro.cli mcp-server

# Create and verify a portable full-library recovery bundle
python -m bookmark_organizer_pro.cli recovery-bundle create library-recovery.zip
python -m bookmark_organizer_pro.cli recovery-bundle validate library-recovery.zip

# Restore is a dry run unless --apply is supplied
python -m bookmark_organizer_pro.cli recovery-bundle restore library-recovery.zip
python -m bookmark_organizer_pro.cli recovery-bundle restore library-recovery.zip --apply

# List the checkpoints each restore saved, newest first, and restore one to undo
python -m bookmark_organizer_pro.cli recovery-bundle checkpoints

# Restore a Trash purge bundle into a folder of its own
python -m bookmark_organizer_pro.cli recovery-bundle restore trash_purge_X.zip --into C:\purged --apply

# Export changed annotations and preflight a competitor migration
python -m bookmark_organizer_pro.cli reader export all --format json --changed-since 2026-07-01T00:00:00Z
python -m bookmark_organizer_pro.cli migration preflight linkwarden linkwarden-export.json --report fidelity.json

# Trade highlights with other annotation tools (W3C Web Annotation JSON-LD)
python -m bookmark_organizer_pro.cli reader export all --format jsonld --output highlights.jsonld
python -m bookmark_organizer_pro.cli reader import highlights.jsonld

# Print a link that opens the live page at a highlighted passage
python -m bookmark_organizer_pro.cli reader link <highlight-id>

# Inspect bounded, local-only capture and indexing health
python -m bookmark_organizer_pro.cli jobs health
python -m bookmark_organizer_pro.cli jobs list --outcome failure --retryable

# Create and refine a validated saved collection
python -m bookmark_organizer_pro.cli smart-collections create "Python research" --tags python --domains docs.python.org,github.com
python -m bookmark_organizer_pro.cli smart-collections update <id-or-prefix> --after 2026-01-01
```

CLI commands use stable automation exit codes: `0` for success, `1` for an
operational or not-found failure, `2` for invalid usage, and `130` when
interrupted. Diagnostics are written to stderr, so stdout remains suitable for
pipes and machine-readable command output.

### Shell completions

The Bash, Zsh, and Fish files in `scripts/completions/` are generated from the
live `argparse` CLI parser, including command-specific options and choices.
Regenerate them after changing `bookmark_organizer_pro/cli.py`, or use the
check mode in CI:

```bash
python scripts/generate_completions.py
python scripts/generate_completions.py --check
```

### Performance gate

The benchmark uses bulk deterministic fixtures outside the measured regions,
then reports cold/warm startup, load, search, sort, save, dedupe, one
incremental persisted add, the pairwise duplicate scan, one refresh of the
bookmark table, and a durable import of every fixture row into an empty library
at 100, 1,000, and 5,000 bookmarks. The table case runs against a stand-in, so it
never opens a window. The import case counts CPU time, since disk speed would
otherwise swamp how its per-row work grows. Each case runs in an isolated worker with a
10-second watchdog; the complete default gate has a 60-second budget.

Every case declares how it is allowed to grow with the collection. Once the
smallest size has been measured, each larger size is held to that measurement
grown by the declared class, so an operation that turns quadratic fails even
while it stays under its flat ceiling. A generous tolerance and a floor keep
ordinary measurement noise from failing the gate. Use JSON for CI or local
comparison:

```bash
python benchmarks/bench_core.py --gate
python benchmarks/bench_core.py --gate --json --output benchmark-report.json
```

Snapshot capture applies the same private/reserved-network, redirect, request,
time, and byte limits to Python and Playwright fetches. Monolith and SingleFile
executables cannot expose every internal request, so they are disabled by
default; set `BOOKMARK_SNAPSHOT_ALLOW_UNSAFE_EXTERNAL=1` only in a trusted
network environment to opt in.

The final response MIME and byte signature decide storage only after download.
HTML is bundled as HTML and sanitized, whichever backend made it. Scripts,
frames, forms, event handlers, meta refreshes and remote resources are removed,
and every page copy opens under a content policy that blocks scripts and network
access. A copy saved by an older version is sanitized the first time you open
it. Cookie banners from the common consent managers (OneTrust, Cookiebot,
Didomi, Quantcast, Sourcepoint, Usercentrics, TrustArc and others) are left
out of new copies, and the page is allowed to scroll again. If you'd rather keep
pages exactly as they were, untick **Settings > Hide cookie banners in saved
pages**. Verified PDF, PNG, JPEG, GIF, and WebP responses retain their original
bytes and safe extension. Unsupported or
MIME-conflicting responses leave no new artifact, and so does a reply outside
2xx or a page that turns out to be a sign-in page, bot check, cookie wall or
error page. The copy you had stays current, and the Snapshot Failure Report
shows why with a retry button. Each capture has a versioned
manifest containing source/final URL, MIME, SHA-256, backend, size, and UTC
timestamp; the Focus inspector and row context menu can verify and open the
offline copy, while portable ZIP exports preserve its actual format.

### Browser extension MVP

The `browser-extension/` folder contains shared Manifest V3 extension sources
that save the active HTTP/HTTPS tab through the local BOP API. Build a clean,
browser-specific unpacked directory and deterministic archive before loading it:

```bash
# Build both `build/browser-extension/{chromium,firefox}` plus ZIP/XPI archives
python scripts/build_extension.py all

# Without the desktop app open: keep the local API available from a terminal
bop api-server --port 8765

# Legacy fallback-token lookup if OS keyring storage is unavailable
Get-Content "$env:USERPROFILE\.bookmark_organizer\api_token.txt"
```

You don't need the terminal while the desktop app is open. Turn on **Accept
saves from the browser** in its Settings menu (the gear at the bottom of the
sidebar) and the app answers the extension on port 8765 itself, so a page you
save shows up in the open window. It's off until you turn it on, and the app
remembers the choice. The line under the switch says whether it's running,
stopped, or blocked because another program has the port.

If another program already has that port, `bop api-server` tells you and stops.
Pick a different one with `--port` and enter the same number in the extension's
Options.

Load `build/browser-extension/chromium` in Chrome/Edge or temporarily load the
`build/browser-extension/firefox` manifest in Firefox 140 or newer (Firefox for
Android needs 142, which is where the Gecko data collection disclosure the
build declares became readable), open Options, enter the
API port and a **Browser extension** credential created under
**Settings > Access Credentials**, then use the toolbar popup to save the
current tab. Existing installations can continue using the legacy API token. The
API stores tokens in the OS keyring when available and only writes the fallback
file above when keyring storage is unavailable. The extension keeps its bearer
token in a background-owned IndexedDB vault, restricts Chromium local storage
to trusted extension contexts, and migrates older `storage.local` tokens on
startup. Saving Options verifies the entered port and token with the local API
before replacing a working configuration; pairing, authentication, network, or
storage failures retain the previous settings.

Newer versions of Chrome ask before a website talks to devices on your local
network or to programs on your own computer. The extension never raises that
prompt, so there's nothing to allow. Its saves to the app on `127.0.0.1` go
straight through. If Chrome does show a local network prompt, it's coming from
a web page you have open, not from the extension.

Chromium uses a service worker, Side Panel, and Chrome Reading List import.
Firefox uses an ordered background page and `sidebar_action`; Firefox does not
provide `chrome.readingList`, so Reading List import reports that browser-specific
limitation while popup, sidebar, selection, and context-menu capture remain
available. Validate the Firefox manifest and a clean-profile temporary install
with `python scripts/extension_firefox_smoke.py`; set `FIREFOX_BINARY` when
Firefox is not installed in a standard or Playwright location. The smoke exits
with status 2 and a structured limitation report when no Firefox runtime exists.

Capture forms always show the effective named default category, and leaving the
field blank still sends that category through the shared save boundary. The Side
Panel search announces its waiting, loading, result-count, no-match, and error
states through a live region; its responsive layout remains usable at narrow
200% zoom-equivalent widths.

### Migrating from another service

Pocket shut down on 2025-07-08 and deleted exported data on 2025-11-12.
Omnivore closed in November 2024. If you are carrying an export around from
either of them, it imports here without an account, and nothing leaves your
machine. Pinboard is still running, and its JSON export comes in the same way
when you want a local copy.
Arc stopped on 2026-12-22. Nothing rewrites its sidebar file now, so the copy on
your disk is the last one. On Windows the Import Center finds it in Arc's
package folder by itself, and every link keeps its space and folders as the
category.

Edge removed Collections in version 149 (June 2026), and its move to Favorites
kept only the plain links. The data usually stays in each profile's
`Collections\collectionsSQLite`. `bop import-browser edge-collections` and the
**Edge Collections** card in the Import Center look in every Edge profile, copy
the file and read only the copy. Each collection becomes a category, and the
notes you typed under a page go into its notes. Typed notes and images that
were saved on their own have no address, so the report lists them as losses.
This reads the database layout Edge 149 leaves behind, with `collections`,
`items`, `collections_items_relationship` and `comments` tables (checked
against a real file in December 2026).

Zen keeps its sidebar in `zen-sessions.jsonlz4`, next to `places.sqlite` in the
profile, and that's where most of what Arc users brought over ends up. A Zen
profile import reads both. Each space becomes a category, with its folders
nested under it as "Work / Projects" style categories. Pinned tabs are tagged
`zen-pinned` and Essentials `zen-essential`, a tab you renamed keeps your name,
and a pinned tab that's also a bookmark stays one bookmark with the tag added.
Open tabs that aren't pinned stay out. A profile without the file imports its
bookmarks as before.

Every path is the same three steps. Export from the old service, run the
matching import, then check the reported counts against what you expected.
Imports run as a durable session with a rollback safepoint, so a bad import can
be undone from **Tools > Import Sessions** or `bop imports`.

| Coming from | Export you need | Import with |
|---|---|---|
| Any browser | Bookmarks HTML | `bop import file.html`, or the Import Center browser cards |
| Chrome, Firefox, Edge, Brave, Vivaldi, Opera, Zen | Nothing, the local profile is detected | Import Center browser cards |
| Edge Collections | Nothing, every Edge profile is searched | `bop import-browser edge-collections` |
| Firefox backups | `bookmarkbackups` .json or .jsonlz4 | `bop import-firefox-backup file.json` |
| Pocket | HTML, CSV or JSON export | `bop import-pocket file.csv` |
| Pinboard | `format=json` export | `bop import-pinboard file.json` |
| Omnivore | Export .zip or unpacked folder | `bop import-omnivore export.zip` |
| Readwise Reader | CSV export | `bop import-readwise file.csv` |
| Instapaper | CSV export | `bop import-instapaper file.csv` |
| Wallabag | JSON export | `bop import-wallabag file.json` |
| Matter | CSV export | `bop import-matter file.csv` |
| Arc | StorableSidebar.json | `bop import-arc StorableSidebar.json` |
| Reddit | saved.json | `bop import-reddit saved.json` |
| Zotero | RDF export | `bop import-zotero file.rdf` |
| Raindrop, Linkwarden, Karakeep | Service export | `bop migration preflight <service> file` |
| Markwise, start.me, other CSV | Any CSV with a URL column | `bop import-csv file.csv` |
| OneTab | Exported text list | `bop import file.txt` |
| RSS subscriptions | OPML | `bop import file.opml` |
| KDE, GNOME, Buku and other XBEL tools | XBEL | `bop import file.xbel` |
| SingleFile, Save Page WE, a browser's Save Page As | A folder of saved .html pages | Import Center **Saved web pages** card |

Before anything is saved, the desktop app asks two things once the file is
read. You can untick source folders you don't want, and you pick what happens
to an address you already have. **Skip** leaves the saved bookmark alone.
**Update** replaces its title, folder, tags and notes with the imported ones.
**Merge** adds the imported tags and notes to it, and fills in its folder only
if it has none. The report counts added, updated, merged, already saved and
left-out rows, and they add up to what the file held. On the command line it's
`bop import file.html --duplicates merge --folder Work` (repeat `--folder` for
more, and `--folder ""` means rows with no folder).

Duplicate URLs are matched on the canonical form of the URL, so `http` versus
`https`, a `www.` prefix, a trailing slash, and tracking parameters all resolve
to the same bookmark. The canonical form is only used for matching. Each
bookmark keeps the address you saved. A link into a web app whose route sits
after `#/` or `#!`, or after a `#` with a slash somewhere in it (Gmail's
`#inbox/<id>`), stays its own bookmark, while a plain `#section` anchor
matches its page. If you have several exports piled up, import the whole
folder at once instead of one file at a time.

### Importing a folder of exports

Years of bookmark exports usually pile up as one folder full of near-identical
files. Choose **Folder of exports** in the Import Center, or run:

```bash
python -m bookmark_organizer_pro.cli import ~/Desktop/bookmarks --dry-run
python -m bookmark_organizer_pro.cli import ~/Desktop/bookmarks
```

Every file is hashed, so byte-identical copies are read once. Each surviving
file is matched to an importer by extension and content, and entries are merged
across files on the same canonical URL the deduplicator uses, keeping the newest
date and the longest title. The preview lists files, formats, merged entries,
and field conflicts before anything is written; `--dry-run` stops there. The
import itself runs as one durable session with a single rollback safepoint.

### Importing saved web pages

If you've been keeping pages with SingleFile or your browser's Save Page As,
choose **Saved web pages** in the Import Center and pick the folder. Each page
becomes one bookmark. Its address comes from the note the saving tool wrote
into the file (a canonical link if there's nothing else), and the file is
kept as the bookmark's offline copy, with scripts and remote content removed
like any other copy. The `_files` folder a complete save leaves beside a page is
treated as part of that page. A file with no address to recover is listed in the
import report by name. Your original files aren't touched.

### Filing what you just imported

When an import adds bookmarks, its summary has a **Filing Plan** button. The
plan lists everything that import added, each with the category and tags your
saved organization rules give it. A bookmark no rule moves gets the category
the rest of your library already files its site under, when you've been
consistent about that site. Nothing changes until you approve it. Approve all,
approve the rows you pick, or approve none, and **Undo plan** puts back
everything the plan did. If an assistant is set up in Assistant Settings, **Ask
the assistant** sends the titles and addresses of the bookmarks no rule placed
and adds its suggestions to the plan. It's never asked unless you press that
button. **One at a time** then walks through whatever is still undecided, with
Keep, Read later and Move to Trash for each one.

The Firefox manifest declares Mozilla's data collection consent categories, which
Firefox shows before install. Saving a bookmark always sends its URL, title, tags,
and notes to the local API, so `bookmarksInfo` is declared as required. A search
typed after the `bop` keyword in the address bar goes to the same API, so
`searchTerms` is required too. Page
content leaves the browser only when you tick the snapshot box or save selected
text on an individual save, so `websiteContent` is declared as optional, and
Firefox asks for it the first time you do either. Turning on **Mark pages
already in my library** in Options asks for `browsingActivity`, since that
sends each tab's address to the app. Say no and the save keeps its address,
title and your details, or the mark stays off. If you take consent back later
in Firefox, a save still waiting in the retry journal goes without its passage.
Everything goes to the API on your own machine at `127.0.0.1`. The extension's
only host permissions are `http://127.0.0.1/*` and `http://localhost/*`, both of
them this computer, and it reports nothing to the developer.
`python scripts/build_extension.py firefox` refuses to build a manifest that
omits or misdeclares these categories.

Select text before you save and it comes along as a highlight, from the popup or
from **Save to BOP with selection** in the right-click menu. The passage is kept
whole, up to 10,000 characters, with the words around it and its place on the
page. Reader View uses those to find it once the article text is extracted, and
until then the highlights workspace lists it as Unverified. If the page is
already in your library, the highlight is added and your title, tags and notes
stay as they are. Saving the same passage twice doesn't make a second copy.
Scripts can do the same through `POST /bookmarks` with a `highlight` object. It
needs `exact`, and `prefix`, `suffix`, `position` and `page_url` are optional.

Retryable API failures from every save surface enter the same deduplicated local
journal. While anything is waiting, the extension checks for the API once a
minute and sends the queue by itself, with no popup or side panel open. If the
token was rejected it holds off until you save a new one or press **Retry**.
The popup and side panel show each pending title, source, time, and failure
reason. A save that fails again stays in the queue, you can export the queue as
JSON, and **Clear** can be undone from the same panel.

A save from the right-click menu shows how it went on the toolbar button. You
get a check mark when it's saved, or a red ! when it isn't, and hovering over
the button tells you why. If the page is already in your library, the popup and
side panel offer to add the tags, notes and Read Later you typed to the saved
bookmark. Nothing on it gets replaced. Scripts can do the same with
`POST /bookmarks/merge`.

To save a whole research session, select several tabs in the tab strip,
right-click one of them and pick **Save selected tabs**. Each tab is saved the
same way as a single right-click save, so one that can't reach the app waits in
the queue. The toolbar button then says how many made it. Without **Mark pages
already in my library** turned on, the browser shares only the address of the
tab you right-clicked, so the rest are counted as skipped. The entry appears in
Chrome 150 and later and in Firefox. Older browsers don't show it.

Open the popup on a page that's already saved and it shows that bookmark's
category, tags and note. They're filled into the form, so change what you like
and press **Update Bookmark**. The saved row is edited in place. The toolbar
button shows a green check on a saved page once you've opened the extension on
that tab or saved it. To have every tab checked as you browse, turn on **Mark
pages already in my library** in Options. The browser asks for its tab
permission at that point, since the extension can't read other tabs' addresses
without it, and turning the option off hands the permission back. Nothing is
marked while the app is closed. The category and tag suggestions come from your
own library, and the extension keeps the last copy for when the app isn't
running. The bundled starter list is only used before the app has ever
answered. Scripts can do the same lookup with `GET /bookmarks?url=` and the
same edit with `POST /bookmarks/update`.

You can search the library without opening anything. Type `bop` in the address
bar, press space, then type what you're looking for. Matches come from the
app's `/search` route, so the same query syntax works here. The first row opens
the best match and the rows under it are the next few hits. If a query can't be
parsed, the first row names the column where it went wrong. If the app isn't
running, the first row says so instead.

The popup and side panel can optionally save a sanitized offline copy of the
active signed-in page. Capture removes scripts, forms, event handlers, remote
assets, cookies, and storage client-side; the authenticated API enforces an
extension Origin, a versioned header, strict size/source checks, and a second
sanitization pass before atomic storage. Only embedded `data:` assets survive.
The same cookie banners are left out of browser copies too. The extension's
Options page has its own **Leave cookie banners out of page copies** box for
keeping the page as it was. Native messaging remains on the roadmap.

### Fixing sites the reader gets wrong

The content extractor handles most pages well and a handful badly: a forum
thread that keeps only the first post, a docs page where the sidebar drowns the
body. An extraction repair fixes one site by naming the element that holds the
article and the boilerplate to drop. It only ever re-reads HTML the app already
fetched, so a repair cannot reach a new origin or run page script.

Try a candidate before you keep it, using a page you have saved to disk:

```bash
bop repairs preview --url https://forum.example.com/t/123 --html thread.html \
    --keep "div.thread" --drop "aside.sidebar"
```

That prints the default and repaired character counts side by side plus the
first lines of the repaired text. When it looks right, save it:

```bash
bop repairs add --domain forum.example.com --keep "div.thread" \
    --drop "aside.sidebar" --name "Forum thread"
bop repairs list
bop repairs remove --name "Forum thread"
```

`--domain` and `--drop` are repeatable. A repair applies to a domain and its
subdomains. Selectors are ordinary CSS, capped in length, and the unbounded
`:has()`, `:contains()`, and `:matches()` forms are refused. Repairs live in
`extraction_repairs.json` in the data directory, and a repair whose selector
matches nothing, produces almost no text, or exceeds its time budget leaves the
default extraction untouched.

## Features

### Core Features
- **Multi-format Import**: HTML (Chrome, Firefox, Edge, Safari), Firefox bookmark backup JSON/JSONLZ4, JSON, CSV, OPML, XBEL, TXT
- **Nested Categories**: Hierarchical category organization. Renaming a category also renames it in your organization rules, saved searches and smart collections. The toast says how many of each changed, and one Undo puts all of it back
- **Advanced Tagging**: User tags + AI-suggested tags with color coding
- **Premium Library Workspace**: Guided first-run capture, organization, and rediscovery actions; a dense searchable bookmark table; a contextual Focus inspector with one state-aware next action; and cohesive empty, multi-selection, and on-demand assistant states
- **Full-text Search**: Advanced syntax with filters, boolean operators, and highlighting
- **Remembers your layout**: The window opens where you left it, at the size, zoom and sort you had (plus column widths in accessible mode), and always on a screen that's actually there. Text is sized for your display's real scaling, so 11-point text looks the same size at 100% and 150%. With monitors at different scales, Windows sizes each window, dialogs included, for the monitor it's on. Text is sharpest on the main monitor and a little softer on the others
- **Smart Collections**: Pick the keywords, tags, categories, sites, dates or reading state you care about, see how many bookmarks fit, and show the result in the main table. A collection keeps itself up to date as your library changes
- **Saved Searches**: Name a search, put your list in order and run it from the search box or the command palette. Recent searches are listed there too, unless you switch that off
- **Undo/Redo**: Deleting, moving, pinning, editing, re-categorizing and clearing tags each show an **Undo** in their toast, and Undo and Redo in the More menu walk the history. Undoing an assistant run puts back only the fields you haven't changed since.

### AI Features
- **Auto-categorization**: AI suggests categories based on URL and content
- **Tag Generation**: Automatic tag suggestions using AI. Write your own tagging instructions in Assistant Settings (up to 500 characters, like "use British spellings" or "prefer how-to over tutorial") and every tagging run follows them, in the app, in `bop` and over MCP
- **Title Improvement**: Clean up and improve bookmark titles
- **Content Summarization**: Generate summaries for bookmarks
- **Evidence-Bound Answers**: Page text is passed to providers only as bounded,
  explicitly untrusted JSON evidence; assistant answers and summaries retain
  only sentences citing supplied chunk IDs
- **Versioned Local Retrieval**: Semantic indexes and answer caches are bound
  to their embedder, chunker, source, and AI configuration; stale generations
  are bypassed with a clear `bop embed` rebuild instruction
- **Filters hold in hybrid search**: Only the plain words of a query are matched
  by meaning. Filters like `tag:` and `domain:`, quoted words and `-` exclusions
  stay exact, and a page found by meaning still has to pass them
- **Keyword Search Profiles**: The keyword half of hybrid search uses the Auto
  profile unless you pick another under Keyword search in Assistant Settings,
  or with `bop embed --fts-profile <name>`. Auto
  finds word breaks in any script with ICU and still stems English. Latin is
  the older split on spaces and punctuation, and ICU drops stemming and stop
  words. N-gram matches 2 and 3 character pieces, which helps with code names.
  Chinese and Japanese use the jieba and Lindera tokenizers, and those two need
  their models in LanceDB's language model folder
  (`%LOCALAPPDATA%\lance\language_models` on Windows, or wherever
  `LANCE_LANGUAGE_MODEL_HOME` points). Nothing downloads them, and `bop doctor`
  tells you when one is missing. A switch builds a new index generation and
  moves to it only after it passes a check. Searches keep using the old index
  while the new one builds. The old copy is deleted the next time the index
  opens, once two minutes have passed, and until then `bop doctor` shows how
  much room it takes
- **Search Models**: Semantic search runs on BGE Small (English, about 67 MB)
  unless you pick another under Assistant Settings, Search Model. Granite
  Embedding Small R2 is a newer English model trained for search (about 180
  MB). Potion Multilingual covers 101 languages and builds quickly (about 510
  MB). Picking one downloads it once and re-embeds your library in the
  background, and search answers from the old index until the new one is
  complete. `bop embed --model granite` or `--model multilingual` does the
  same from the command line, and every later search follows whichever model
  built the index
- **Similar Bookmarks**: The detail panel lists the saved bookmarks closest to
  the one you picked and the three categories they suggest, each with a score.
  Click one to jump to it, or File here to move the bookmark. It compares the
  vectors already on your PC, so no model loads and nothing goes online. With no
  index yet it tells you to run `bop embed`
- **Multiple Providers**: OpenAI, Anthropic, Google Gemini, Groq, DeepSeek, Ollama (local)

### UI/UX
- **12 Built-in Themes**: Studio Dark, GitHub Light, Dracula, Nord, Monokai Pro, One Dark Pro, Tokyo Night, Gruvbox Dark, Solarized Dark, Catppuccin Mocha, Midnight Blue and High Contrast
- **Custom Themes**: Create, import, and export custom color schemes
- **High DPI Support**: Crisp rendering on high-resolution displays
- **Keyboard navigation**: Tab, Enter, Escape and the arrow keys reach every action. There are no shortcut keys to learn or trip over.
- **Command Palette**: Quick access to all commands from **View** or **More**

### Data Management
- **Automatic Backups**: Timestamped backups with easy restore
- **Scheduled Snapshots**: Persisted bookmark schedules with lifecycle recovery, pause controls, and bounded retry backoff
- **Export Options**: HTML, JSON, CSV, OPML, XBEL, Markdown formats
- **Exports That Come Back**: A JSON export holds every bookmark field plus categories, tags, highlights, and reading positions, and importing it into an empty library puts all of it back. An HTML export nests folders the way your categories nest and carries notes and dates, so other browsers show the same tree
- **Structured Metadata Templates**: Safe JSON/YAML extraction templates capture fields for GitHub, docs, papers, videos, and store pages into bookmark metadata. A field whose selector is unsafe, over 240 characters or unreadable is refused when the file loads, and the log (or `ingest --templates`) names the template and field
- **Organization Rules**: An imported rules file gets the same checks as a rule typed into the editor. A regex over 250 characters, or one that repeats a group that already repeats such as `(a+)+`, is refused, and the error names the rule by its row number and name
- **Persistent Trash**: Desktop, CLI, REST, and MCP deletions record a separate deletion time while saved pages, extracted text, highlights, progress, and archive state stay intact. Restore is immediate. Purge removes records and owned artifacts only after a recovery bundle of exactly those bookmarks, their files, highlights and reading progress has been written and checked. The last five purge bundles stay in `backups/trash`. A purge bundle never restores over a live library. Restore it into an empty folder with `bop recovery-bundle restore <bundle> --into <folder> --apply`, then import `master_bookmarks.json` from that folder. Files a bookmark points to outside the data folder are left alone and listed.
- **URL Validation**: Check for broken links with concurrent checking. A link counts as broken only after two failed checks at least 12 hours apart, and a site that doesn't answer never marks one broken. When the first 10 sites all stay silent the check stops and says the PC looks offline. Private, local and intranet addresses are skipped, along with any site you list in Settings > Link Checks. The same dialog can run the check on a schedule while the app is open. It's off until you turn it on
- **Dead Link Workspace**: Links that fail a check stay on a list with their recent check history until you retry them, mark them good, dismiss them, change the address or move them to Trash. A site that just didn't answer is left alone for a while before it's listed, and a page behind a sign-in or bot check sits under Needs sign-in instead. A page that answers but isn't the one you saved (it lands on the site's front page, says it wasn't found, or no longer reads like your saved title and text) is listed as Changed with the reason, never as broken. That comparison uses the local embedding model when it's on this PC and the words the pages share when it isn't
- **Snapshot Failure Recovery**: Backend attempt reports with retry and clear actions for failed preservation runs
- **Content-Aware Offline Copies**: Verified HTML, PDF, and raster-image artifacts with digest-bound manifests, format-preserving export, and safe local opening
- **Smart Duplicate Detection**: Academic-grade URL normalization (strips 60+ tracking params, normalizes scheme/host/port/path, sorts query params)
- **Duplicate Review**: URL and smart duplicate scans open selectable cleanup previews with safepoint restore. Tools > Find Duplicates by Final Address groups links that redirect to the same page, using the address the last link check recorded
- **Address Repair**: Tools > Replace Site Address swaps a host name or the start of an address across every matching bookmark, and Tools > Move Links to HTTPS tries the https form of each plain http link. Both show a preview first, take a safepoint and offer Undo in the toast. A bookmark whose new address another bookmark already has is left alone and counted
- **Tag Cleanup Review**: Tag-lint suggestions can be selected, applied, skipped, and restored from the GUI
- **Read Later Queue**: Dedicated desktop queue for opening, reordering, completing, and removing saved read-later items
- **Reminders**: Give any bookmark a date to come back to from the detail panel (Tomorrow, In a week, In a month, or a date you type), `bop remind set <id> 2027-01-15` or `+7`, or the `remind_on` field of the MCP `update_bookmark` tool. Due ones show under Reminders Due in the sidebar, at the top of `bop digest`, and in a `remind:due` search. It's just a date on the bookmark, so there's no background service and nothing goes online
- **Resilient Reader Highlights**: Source digests plus exact quote and bounded context selectors keep highlights attached across deterministic re-extraction changes; ambiguous or missing passages remain visible as repairable orphans without losing notes, tags, or review history
- **Portable Highlights**: Import and export W3C Web Annotation JSON-LD as well as the app's own lossless JSON. Repeat imports add no duplicates, and fields from another tool are kept for the next export. Copy link gives you a text-fragment URL that opens the live page at the passage
- **Favicon Caching**: Fast, cached favicon display with multi-size support

### Bookmark Intelligence
- **Health Scoring**: 0-100 health score per bookmark based on 7 factors (validity, title, tags, recency, categorization)
- **Page Metadata Fetch**: Auto-fetch title, description, and favicon from live URLs, following redirects to the real page. An error page gives no title, and a refresh only fills fields that are empty, so a title or description you wrote stays
- **Wayback Machine Integration**: Right-click a bookmark and pick Save a public copy to the Wayback Machine. The app then checks for a capture made after you asked, and tells you it saved, that archive.org kept a recent copy instead, that the job is still running, or why it failed. Anyone can find and read that copy, and when the address has a query string the menu item says the full address will be public too. For a dead link, the Dead links window opens the archived copy or saves its readable text, which Reader View labels as coming from the Wayback Machine. Nothing reaches archive.org until you ask
- **URL Normalization**: RFC 3986 canonicalization for precise deduplication
- **7,791 Categorization Patterns**: 48 categories with curated domain, keyword, and regex rules
- **Redirect Detection**: The link checker spots a page that moved for good (every hop a 301 or 308) and offers the new address, for one bookmark or a whole selection you've looked over first. A temporary redirect, such as a sign-in page for signed-out visitors, is never offered, and each hop's status is kept with the link's record
- **Rediscover**: `bop digest`, the `/digest` endpoint and the MCP `daily_digest` tool list what you saved on this day in past years, a few older bookmarks picked at random, your read later queue and due reminders. The desktop app doesn't have this view yet
- **Auto-Clean URLs**: Tracking params come off on add, and the rest of the address is kept as you saved it. Names like `ref`, `source` and `si` are real page parameters on many sites, so they only come off on the sites that use them for tracking (YouTube, Medium, X and a few more). **Clean Tracking Parameters** lists every change by site before it writes anything

## Installation

### Requirements
- Python 3.11 or higher
- Tkinter (usually included with Python)

### Staying up to date

The app doesn't update itself. If you'd like to hear about new versions, turn
on **Settings > Tell me when a new version is out**. Once a day at most, when
the app starts, it asks GitHub for the latest release and shows a toast with a
link when there's a newer one. It sends nothing about you or your copy. It's
off until you turn it on, and the About window says which way it's set.
Otherwise check the [releases page](https://github.com/SysAdminDoc/Bookmark-Organizer-Pro/releases).

### Quick Start

```bash
# Clone or download the repository
git clone https://github.com/SysAdminDoc/Bookmark-Organizer-Pro.git
cd Bookmark-Organizer-Pro

# Install the application and its required dependencies
python -m pip install .

# Run the application
python main.py
```

On first run, the application will:
1. Check every required import before loading application code
2. Show an exact environment-matched repair command if the installation is incomplete
3. Create the data directory at `~/.bookmark_organizer/`

### Dependencies

**Required** (installed by pip):
- `beautifulsoup4` for HTML parsing
- `requests`, `idna`, and `urllib3` for HTTP operations
- `Pillow` for image processing
- `defusedxml` and `lxml` for XML and HTML processing
- `lz4` for Firefox JSONLZ4 bookmark backups
- `regex` for categorization and text processing

**Optional** (recommended):
- AI, encryption, MCP, Sun Valley theme, and system theme detection extras
- `providers`, the SDKs for the cloud AI providers (`openai`, `anthropic`,
  `groq` and `google-genai`). DeepSeek uses the `openai` package. Ollama needs
  none of them. The `all` extra includes it, and so does the Windows app

On Python 3.15 a few dependencies are still catching up. `lz4` has no 3.15
wheel yet, so pip builds it from source, and that needs a C compiler (the
Visual Studio Build Tools on Windows). The `ai` extra leaves out
`lingua-language-detector` and `fastembed` on 3.15 because neither can install
there yet. Language detection falls back to a simpler guess, and semantic
search stays off unless you install another embedding backend.

### Manual Installation

```bash
# Required application dependencies
python -m pip install .

# Required dependencies plus recommended optional features
python -m pip install ".[all]"

# Only the cloud AI provider SDKs on top of the required dependencies
python -m pip install ".[providers]"
```

Bookmark Organizer Pro never starts pip or another installer at runtime.

## Usage

### Basic Operations

#### Adding Bookmarks
1. Click **+ Add bookmark** (or File > New Bookmark)
2. Paste the URL. A bare domain gets `https://` added
3. Type a title if you want one. Left blank, the address is used as the title,
   and nothing is fetched from the page
4. Pick a category. It starts on **Uncategorized / Needs Review**
5. Optionally choose a custom icon, an image file or an image link up to 1 MB
6. Click **Add bookmark**

Tracking parameters come off the address as it's saved. A link you already have
isn't added twice. You get an "already saved" toast instead, and the existing
row is selected. Tags and notes come afterwards, from the bookmark editor or the
assistant actions.

To add a batch, paste text holding several links into the URL field, whether it's a list or a chat message. The dialog finds every link, saves the good ones with a single save and lists each one as added, already saved or invalid. Invalid ones stay in the field so you can fix them and add again.

#### Importing Bookmarks
1. Click **Import**
2. Choose the source card that matches your export or browser
3. Review the accepted file type, privacy note, duplicate policy, and next step
4. Select the file/profile, untick any folders you don't want, choose skip, update or merge for bookmarks you already have, and review the import summary

Supported paths:
- Chrome/Firefox/Edge/Brave/Vivaldi/Opera/Zen: Detected local profiles when available, or bookmark HTML export
- Edge Collections: the `collectionsSQLite` database in every Edge profile, one category per collection
- Firefox bookmark backups: `bookmarkbackups/*.json` or `.jsonlz4`, preserving nested folders and Firefox tags
- Safari: Bookmark HTML export from File menu
- Pocket: HTML, CSV or JSON export
- Arc: `StorableSidebar.json`, found under `%LOCALAPPDATA%\Packages\TheBrowserCompany.Arc_*` when it's there
- Raindrop: CSV export with collections, tags, and notes
- Readwise-compatible CSV: URL/title/tag/note/date columns
- Chrome Reading List: Browser extension side panel > Add > Reading List
- Generic files: JSON, CSV, OPML, TXT URL lists, and Netscape bookmark HTML

Browser export tips:
- Chrome/Edge: Export as HTML from `chrome://bookmarks`
- Firefox: Export as HTML from Bookmarks Manager
- Safari: Export bookmarks as HTML from File menu

#### Searching
Use the search bar with advanced syntax:

```
python tutorial                         # Adjacent clauses imply AND
"machine learning"                      # Exact phrase
"go"                                     # One quoted word matches whole words
title:react  url:github.com              # Field-restricted clauses
tag:programming  #python                 # Tag filter or shorthand
category:Development  domain:github.com  # Category or exact/subdomain filter
after:2026-01-01  before:2026-07-29      # ISO creation dates
is:pinned  has:notes  visits:>5          # Status/metadata filters
has:highlights  has:snapshot             # Highlights or a saved page copy
has:transcript  has:redirect             # A video transcript, or a redirect the link check found
remind:due  remind:set                   # A reminder that's due today or earlier, or any reminder
regex:"docs\\.example\\.com/.*api"       # Explicit time-bounded regex
-deprecated  -is:archived                # Negate any clause
python AND tutorial  react OR vue         # AND binds more tightly than OR
(python OR rust) -(draft OR old)          # Parentheses group OR and exclusion
```

The grammar is `query := and_expr ("OR" and_expr)*`,
`and_expr := unary (("AND")? unary)*`,
`unary := ["-"] ("(" query ")" | clause)` and
`clause := term | field ":" value`. Quoted values may contain spaces, and a
single quoted word only matches whole words.
Unknown fields, malformed dates/operators, incomplete expressions, and invalid
or over-budget regular expressions fail closed with a one-based column
diagnostic; they never broaden the result set. The same contract is used by the
desktop, CLI, REST API, and MCP tool.

Choose **Saved** in the search box to run a saved or recent search, save the one
you're looking at, or open the list to rename, reorder and delete. The last 20
searches you finished are kept on this computer in `saved_searches.json`. Clear
Remember recent searches in the same menu and the list is emptied, along with its
backup copy, and nothing more is written. Questions typed in AI mode are never
kept.

#### Smart Collections
Open **Tools > Smart Collections**, or the collection button above the bookmark
table. Fill in one or more filters with commas between values. Any value in a
field can match, and every field you fill in has to. Put quotes around a value
that has a comma of its own, such as `"Food, Drink"`.

**Count matches** tries the filters without saving them. **Show in library**
applies a saved collection to the main table, and typing in the search box then
narrows it further. Pick **All collections** to go back to everything. A filter
that can't work, like a date in the wrong form, is explained and nothing is
saved. `bop smart-collections` reads and writes the same list.

#### Reviewing Highlights
**HIGHLIGHTS DUE** in the sidebar counts the passages you've highlighted and are
about to forget. Choose **Review** beside it, or **Tools > Review highlights**,
and they come up one at a time with your note underneath. Say how well you
remembered each one. A passage you know well stays away longer, and one you
forgot is back the next day. **Undo last answer** takes an answer back.

You can also pick how soon a passage returns, about one, two or four weeks, and
whether to see more or less from the page it came from. New highlights on that
page follow the same choice. Highlights of a bookmark in Trash wait until you
restore it. `bop reader due` and `bop reader review` work from the same schedule.

#### Archive Storage
**Tools > Archive storage** shows what your saved page copies use, largest first,
with the median and 95th percentile size and a split by file type and by the tool
that saved them. Every copy is checked against its record first. One that
doesn't match is reported but left out of the totals.

Select some copies and you'll see what each cleanup would free before you run it:

- **Remove saved copies** deletes the copies and their older versions. The
  bookmarks, their extracted text and their transcripts stay.
- **Recapture without media** fetches each page again and leaves out pictures,
  sound, video and fonts. A page that can't be reached keeps the copy it has.

Both start by writing a ZIP with the exact files and checking it. If that fails,
nothing is changed. **Undo last cleanup** puts the files back, and **Restore from
a package** does the same with an older ZIP. The ZIPs use space too. They go to
`~/.bookmark_organizer/backups/archive/` unless you pick another folder, so move
or delete them once you're sure.

#### Command Line Only
These have no button in the app yet. Run `bop <command> --help` for the options.

| Command | What it does |
|---------|--------------|
| `bop feed` | Subscribe to RSS and Atom feeds and fetch new items |
| `bop epub-export` | Write bookmarks to an EPUB book in the language most of the pages use, or the one `--language` names |
| `bop zotero-export` | Write Zotero RDF. Importing it works in the app too |
| `bop repairs` | Fix a site the reader extracts badly ([how](#fixing-sites-the-reader-gets-wrong)) |
| `bop obsidian-export`, `bop zip-export` | Write notes for an Obsidian vault, or a ZIP archive |
| `bop atom-export`, `bop json-feed`, `bop opds-export`, `bop opds2-export` | Publish bookmarks as a feed or an e-reader catalog |
| `bop flow` | Start and extend the research trails the sidebar lists under Workflows |
| `bop digest` | Saved on this day, plus a few forgotten bookmarks |
| `bop recovery-bundle` | Back up or restore the whole library, archives included |
| `bop encrypt`, `bop decrypt` | Lock a JSON export with a passphrase |

#### Structured Metadata Templates
`bop ingest` applies built-in templates for common domains and can load custom
JSON/YAML templates. Extracted fields are stored locally under bookmark
metadata and appear in `bop structured`, Markdown exports, Obsidian exports, and
the detail panel.

```json
{
  "templates": [
    {
      "name": "Example docs",
      "domains": ["docs.example.com"],
      "content_type": "documentation",
      "fields": {
        "heading": { "selector": "h1" },
        "description": { "meta": "description" },
        "section": { "selector": ".breadcrumb li", "multiple": true }
      }
    }
  ]
}
```

### Keyboard Navigation

The app has no shortcut keys. A key that fires anywhere in the window also fires while you type, and Ctrl+A then Delete in the search box once trashed every bookmark in view. These are the keys it answers to:

| Key | What it does |
|-----|--------------|
| `Tab` / `Shift+Tab` | Move between controls |
| Arrow keys | Move through lists and menus |
| `Enter` | Open the selected bookmark, or press the focused button |
| `Space` | Pin or unpin the selected bookmark |
| `Escape` | Clear the search, or close a window |

Undo, Redo, Select All, Refresh and the Command Palette sit in the **More** menu next to Import. **Row actions** in the table footer opens the same menu a right-click does.

### AI Configuration

1. Open the **Ask** toolbar menu and choose **Assistant Settings**
2. Select a provider (OpenAI, Anthropic, Google, Groq, DeepSeek, or Ollama)
3. Enter your API key if the provider requires one
4. Select a model. The list shows each one's context window, whether it runs locally or sends data to the provider, and whether it's been retired. A name that isn't listed can be typed in, marked as unverified
5. Click **Test Provider** to verify
6. Click **Save Settings**

New settings start each provider on a current model: `gemini-3.6-flash` for Google (the backup provider's default too), `gpt-6-luna` for OpenAI, `claude-sonnet-4-6` for Anthropic, `openai/gpt-oss-120b` on Groq, `deepseek-flash` for DeepSeek and `qwen3.5` for Ollama. Settings that still sit on a provider's previous default move to the current one the next time the app starts, and a notice says so once. Every other model stays as you set it, typed names included. Anthropic's Claude 5 models think before they answer, so the app asks them for a low effort and sends no temperature. Google's Gemini 3.5 and later models don't take a temperature either, so they don't get one.

**Free Options:**
- **Groq**: Free tier available at [console.groq.com](https://console.groq.com)
- **Google Gemini**: Free tier at [aistudio.google.com](https://aistudio.google.com). On the free tier Google may use your prompts to improve its products, and people at Google may read them, so keep private bookmarks off it. Every request the app sends asks Gemini not to log it, which a paid project honors.
- **Ollama**: Run models locally (free, requires setup)

The Ollama setup action opens Ollama's official download page in your browser.
Bookmark Organizer Pro does not download or launch the provider's installer.
After Ollama is installed, return to Assistant Settings and select **Refresh**.
An Ollama server on another machine works too. Put its address in the
**Server** field, and a line under it reminds you that the bookmarks and
prompts sent there leave this PC.

### What connects to the internet

<!-- egress-inventory:start -->

Your bookmarks are stored on this machine. Some features fetch from the web when you use them.

Generated from the same inventory the first-run notice uses, so a feature
cannot reach the network without appearing here.

**Runs on its own:**

- **Search model download** reaches Hugging Face, for a model this computer then runs itself. Control: it waits until you first use Ask, semantic search, bop embed or bop dups, or pick another model under Assistant Settings, Search Model.

That download is the only call an AI feature makes by itself. Usage reporting in the bundled AI libraries is switched off, and so is the MCP library's own update check.

**Runs when you ask for it:**

- **Broken link check** reaches each bookmarked site, apart from private and intranet addresses and the sites you list to skip. Control: Library tools, Check for broken links, and Settings, Link Checks.
- **Offline copy** reaches the page being saved and whatever it embeds. Control: the Save offline copy action, Tools, Archive storage, and Settings, Archiving.
- **Reader text extraction** reaches the page being read. Control: the Reader View action.
- **Quick Add preview** reaches the URL and custom icon you paste into Quick Add. Control: the Quick Add dialog.
- **HTTPS check** reaches the https form of each plain http bookmark, with one HEAD request each. Control: it runs only when you pick Tools, Move Links to HTTPS, or run `bop urls https`.
- **URL checks and upgrades** reaches the site being checked, to follow redirects and test HTTPS. Control: the action that triggered it, such as adding or checking a link.
- **Title and description lookup** reaches the bookmarked page. Control: Library tools, Refresh metadata.
- **Wayback Machine copies** reaches the Wayback Machine at archive.org, to find, read or save an archived copy. Control: Dead links, Open archived copy and Read archived text, and the row menu's Save a public copy to the Wayback Machine.

**Off until you turn it on:**

- **Site icons** reaches the bookmarked site, or the icon proxy you choose. Control: Settings, Show and fetch site icons.
- **Feed ingestion** reaches the feeds you subscribe to. Control: bop feed, and the feeds you register.
- **YouTube transcripts** reaches YouTube. Control: Library tools, Fetch YouTube Transcript.
- **Scheduled link check** reaches the same sites as the broken link check, every few hours while the app is open, and saves what it finds to your library. Control: Settings, Link Checks, Check links on a schedule while the app is open.
- **New version notice** reaches GitHub's latest-release record for this app (api.github.com), at most once a day when the app starts, with no version, account or other identifier sent. Control: Settings, Tell me when a new version is out.

**Goes to a service you configure:**

- **Assistant provider** reaches the AI provider you configure, or your own Ollama server. Control: Assistant Settings, Provider.
- **Local model status** reaches the Ollama server address you set, localhost by default. Control: Assistant Settings, Server.

<!-- egress-inventory:end -->

### Safety Notes

- Network tools skip private, localhost, and unsupported URL schemes to avoid leaking or fetching internal resources.
- A Wayback Machine save publishes the page and its whole address, query string included, on archive.org for anyone to read, and archive.org may refuse a second copy of the same address the same day. Don't use it for pages behind a sign-in or addresses carrying a token.
- API and AI keys are stored in the OS keyring (Windows Credential Manager on Windows), which every install now includes. Assistant Settings says where each AI key actually went, and the save message warns when it had to use a file instead. Fallback API-token,
  AI-config, and named-credential verifier files are published atomically only
  after owner-only permissions succeed; a missing or failing Windows `icacls`
  preserves the prior credential and reports keyring/permission recovery
  guidance. Bearer secrets are shown only at creation or rotation and are never
  included in logs or support bundles.
- New encrypted stores use versioned Argon2id parameters authenticated with the ciphertext. Legacy PBKDF2 v1/v2 stores and recovery keys remain readable; rotation creates and verifies a byte-exact backup before upgrading.
- Imports, exports, settings, and category files are written defensively with atomic writes where supported.
- Bookmark and annotation CSV exports prefix formula-like cells so opening an
  exported file in a spreadsheet cannot execute bookmark-controlled content.
- Annotations, flows, feeds, smart collections, saved searches, jobs, and MCP verifier records use checksummed, revisioned atomic documents with recovery backups and cross-process write coordination.
- The desktop app, the MCP server and the local API can all have the library open at once. The servers check for a newer save before every request, and every edit is made on the newest copy. If another program saves in the same moment, the edit is applied once more on top of its save. If that loses too, the desktop names the bookmark whose change wasn't saved.
- Site icons are disabled on fresh profiles. Enabling them uses cached icons and
  the bookmarked site’s own `/favicon.ico` or `/favicon.png` first; Google or
  DuckDuckGo fallback requires a separately named consent that discloses domain
  sharing, and disabling icons cancels queued fetches.
- Public page, feed, favicon, metadata, link-check, snapshot, and archive fetches share DNS-pinned connections, validated redirects, deadlines, and response ceilings. Explicitly configured AI/Ollama provider transports remain separate so local providers continue to work.

### Theme Customization

1. Go to **Settings > Theme Settings**
2. Browse available themes
3. Click a theme to apply it
4. To create a custom theme:
   - Click **Create Custom**
   - Choose a base theme
   - Adjust colors using the color picker
   - Save with a name

## Configuration

### File Locations

| File | Location | Purpose |
|------|----------|---------|
| Bookmarks | `~/.bookmark_organizer/master_bookmarks.json` | Main bookmark data |
| Categories | `~/.bookmark_organizer/categories.json` | Category definitions |
| Tags | `~/.bookmark_organizer/tags.json` | Tag definitions |
| Settings | `~/.bookmark_organizer/settings.json` | App preferences |
| AI Config | `~/.bookmark_organizer/ai_config.json` | AI provider settings and keyring-unavailable fallback |
| Themes | `~/.bookmark_organizer/themes/` | Custom themes |
| Backups | `~/.bookmark_organizer/backups/` | Automatic backups |
| Favicons | `~/.bookmark_organizer/favicons/` | Cached favicons |
| Logs | `~/.bookmark_organizer/logs/` | Application logs |

### Settings File Format

`settings.json` is a revisioned, checksummed document. The app migrates the
historical plain JSON object automatically; do not hand-edit the envelope or its
checksum. Preference values live under its `document` key, for example:

```json
{
  "schema": "bookmark-organizer-pro/settings",
  "version": 1,
  "revision": 7,
  "updated_at": "2026-07-29T14:30:00.000",
  "checksum": "<managed SHA-256>",
  "document": {
    "theme": "github_dark",
    "display_density": "comfortable",
    "accessible_bookmark_list": false,
    "favicon_display_enabled": false,
    "favicon_proxy_provider": "none",
    "archive_package_dir": "E:\\Bookmark packages"
  }
}
```

All app preference changes use revision checks. Concurrent changes to different
keys merge; a stale change to the same key is rejected and keeps the persisted
value.

### Environment Variables

| Variable | Description |
|----------|-------------|
| `BOOKMARK_DEBUG` | Set to `1` to enable console logging |
| `BOOKMARK_DATA_DIR` | Override data directory location |
| `BOOKMARK_STORAGE_BACKEND` | `json` or `sqlite`, ahead of the saved choice. The default is `json` |

Lookups are indexed and stay fast at any size, but a save takes longer as the
library grows. At 25,000 bookmarks, adding one costs about 1.3 seconds of CPU
time with JSON, which rewrites the whole file. SQLite writes only the rows that
changed and takes about half a second, or closer to a second for the first save
after the library opens.

To keep the library in SQLite instead, use **Tools > Migrate to SQLite**. It
copies the library, checks the copy against the JSON file, and switches to it.
The choice is saved in `settings.json`. A SQLite file that's already there is
backed up first, and if a check fails the JSON library stays in use.

The JSON file isn't deleted or updated after the switch. Setting
`BOOKMARK_STORAGE_BACKEND=json` opens it again as it was that day, without
anything you've added since. `bop sqlite-migrate` only makes a copy and doesn't
switch.

## Troubleshooting

### Common Issues

#### "Module not found" errors
```bash
# Reinstall the application into the Python environment used to launch it
python -m pip install --upgrade --force-reinstall .
```

The startup preflight prints the exact interpreter and install target to use.
For a packaged build, reinstall the complete release zip from the Releases
page.

#### "An application control policy has blocked this file"
That's Smart App Control in Windows 11. The release isn't code-signed yet, and
Smart App Control blocks an unsigned file whenever Microsoft's reputation
service can't vouch for it. That can include the app's exe and the Tcl/Tk DLLs
it ships with. A source install can hit the same wall, since the Tcl/Tk files
in Python's Windows installer aren't signed before Python 3.14.12. Windows has no way to
allow a single app. You can turn Smart App Control off under **Windows Security
> App & browser control > Smart App Control settings**, and on an up-to-date
Windows 11 you can turn it back on later without reinstalling Windows. Or wait
for a signed release.

#### Favicons not loading
1. Check internet connection
2. Clear favicon cache: **Tools > Clear Favicon Cache**
3. Check if domain blocks favicon requests

#### High CPU usage
- If you turned on **Show site icons** (Settings, Appearance), turn it off while
  a large import runs. Icons download up to 15 at a time

#### Blurry text on Windows
Text is sharpest on your main display. On a monitor set to a different scale,
Windows resizes the window so text stays the right size, and that can look a
little soft. Make the monitor you read on most your main display, or give your
monitors the same scale. After changing the main display's scale, sign out and
back in so Windows hands the app the new one.

#### Import fails with encoding error
Try saving your bookmark file as UTF-8:
1. Open in text editor
2. Save As > Encoding: UTF-8
3. Re-import

#### AI features not working
1. Verify API key is correct
2. Check internet connection
3. Test connection in Settings > AI Configuration
4. Check logs at `~/.bookmark_organizer/logs/`

### Log Files

Enable debug logging:
```bash
# Windows
set BOOKMARK_DEBUG=1
python main.py

# macOS/Linux
BOOKMARK_DEBUG=1 python main.py
```

Log file location: `~/.bookmark_organizer/logs/bookmark_organizer.log`

### Diagnostics and Support Bundle

- **Tools > Library Doctor** (or `bop doctor`) looks for bookmarks pointing at
  page copies, screenshots, extracted text or transcripts that are gone, saved
  files no bookmark owns, and dead-link records for bookmarks that were deleted
  or moved. It also shows the search index's state, the room old copies of it
  still take, and how much room each backup folder takes. Fix these clears missing paths after a safepoint (Undo
  works too), moves stray files into `backups/doctor`, and copies the dead-link
  file there before dropping old records. `bop doctor` exits 1 while a problem
  remains, so a script can check it.
- **Help > About > Open Logs** opens the log directory.
- **Copy Diagnostics** copies allowlisted app/version/platform/dependency status and
  content-free log event fingerprints.
- **Preview Support Bundle** shows the exact four text files before anything is
  written, then lets you choose where to save the ZIP.
- Support bundles exclude bookmark titles/content, free-form log messages,
  usernames, local paths, URL paths/queries/fragments, credentials, and
  secret-like values. Website hostnames are omitted by default and can be
  included only with the named preview option.

### Backup and Recovery

**Create manual backup:**
- **Tools > Create Backup**

**Restore from backup:**
- **File > Restore from Backup**
- Select a backup file from the list
- Corrupt libraries enter a write-locked recovery mode instead of appearing
  empty. Restore validates a backup before unlocking; Salvage recovers complete
  records and archives the exact damaged source first.

**Restore recent maintenance changes:**
- Bulk cleanup tools create a safepoint before changing bookmark data
- Cleanup-review Apply is single-use: it disables before mutation, consumes the
  reviewed selection once, and retains the first pre-change safepoint until it is
  restored or a new maintenance workflow opens.
- **Tools > Restore Last Maintenance Safepoint** reverses the latest bulk cleanup action
- Category deletion can be restored immediately from **Manage Categories > Restore Last Delete**, or by right-clicking the category list in the sidebar, whichever place you deleted it from
- Restore and salvage operations run in the background with visible progress,
  validated terminal results, and rollback to a verified destructive safepoint.
- Category-delete safepoints survive restarts until restored or replaced.
- Imports use durable source digests and per-row checkpoints, so interrupted
  sessions can retry failures, cancel, or roll back without duplicating completed rows.
- Snapshot recapture preserves version history, redirect/status/digest provenance,
  bounded retention, and content-change reports; recovery bundles include the history.

**Automatic backups:**
- Created on every save (if enabled)
- Stored in `~/.bookmark_organizer/backups/`
- Named with timestamp: `bookmarks_backup_20260107_143052.json`

**Moving a library with one file:**
- `bop export library.json` writes bookmarks, categories (empty ones too), tag
  colors, highlights, and reading positions. `bop import library.json` or the
  Import Center reads all of it back.
- Importing the same file again adds only what your library is missing, such as
  bookmarks you deleted or rolled back since. A category or tag you've already
  customized keeps your settings, and the most recent reading position wins.
- Saved pages and extracted text aren't in the file. Use a recovery bundle when
  you want those too. File paths written in an imported file are dropped, and
  ZIP exports, duplicate checks and AI summaries only read files inside the data
  folder.
- A file that isn't valid JSON stops `bop import` with exit code `1` and the
  reason on stderr. A file saved with a byte order mark imports normally.

**Sharing an HTML export:** a `javascript:` or `data:` link runs or renders in
whatever browser opens the file. Tick **Leave out javascript: and data: links**
in the export window, or add `--skip-unsafe-links` to `bop export file.html`, to
keep them out. Either way you're told how many were left out. Your bookmarklets
stay in the library.

**Portable recovery bundles:**
- Include the library, categories/tags, settings, annotations/reviews, flows,
  feeds, organization rules, extraction repairs, custom themes, snapshots, and
  extracted text with a SHA-256 manifest. AI keys, API tokens, browser pairing,
  caches, logs and search indexes stay out. A SQLite library is copied through
  SQLite's own backup, so changes still in its write-ahead log aren't lost.
- A restore replaces only the files the bundle covers. Restoring an older
  bundle leaves anything it didn't know about, such as rules saved later, in
  place.
- Validation and restore dry runs do not mutate the library; they list every
  create, update, delete, and JSON/SQLite backend-switch action, and how many
  bookmarks the bundle and your current library each hold. Applied restores
  validate in staging, save what they replace as a checkpoint, replace managed
  files transactionally, retire the alternate backend, and reopen the restored
  fixture before reporting indexes that must be rebuilt.
- The checkpoint is an ordinary recovery bundle in `backups/recovery_bundles`,
  so restoring it undoes the restore. **Settings > Undo Last Restore…** opens
  the newest one in Restore Everything, and `bop recovery-bundle checkpoints`
  lists them all. The newest five are kept.
- You don't need the command line for this. **Settings > Back Up Everything…**
  (also under Tools) writes the same bundle `bop recovery-bundle create` makes
  and checks it before saying it's done. **Settings > Restore Everything…**, or
  **Restore a full backup…** in the Restore from Backup window, shows the dry run
  first and changes nothing until you press **Restore now**. The library reloads
  in place afterward. Settings, flows and rules come back on the next start.

**Every export format in one window:** **File > Export…** lists everything the
CLI can write: HTML, JSON, CSV, Markdown, OPML, XBEL, EPUB, Atom, JSON Feed,
OPDS 1.2 and 2.0, the link graph, Zotero RDF, a ZIP of saved pages, an Obsidian
vault folder and passphrase-locked JSON. Each one goes through the same writer
as its CLI command and runs in the background. An encrypted export shows its
recovery key once, with a Copy button, after the file is written.

### Accessibility and responsive layout

- **Settings > Accessible bookmark table** persists a native semantic table
  mode for screen readers; the choice takes effect on the next launch. Native
  and virtual modes share typed date/status/pin sorting, deterministic ties,
  named Site and Pinned columns, selected-row position and sort announcements,
  and explicit empty/loading/error state. Use **Enter** to open, **Space** to
  toggle Pinned, and **Row actions** in the footer for row actions and sorting.
  The same setting brings back the Windows menu bar (File, Edit, View, Tools,
  Help) and keeps every menu native, since Windows reads native menus to a
  screen reader and can't read the themed ones.
- Both tables load 200 rows at a time. Scrolling to the end brings in the next
  page, and so does **Show more** in the table footer. Counts, sorting and
  **More > Select All** always cover every bookmark in the view.
- The contextual Focus rail collapses automatically at laptop widths and can
  be shown or hidden from **View > Focus rail**; the assistant opens on demand
  from **More > Ask your library**.
- The AI-search and AI-tag controls expose standard keyboard activation and
  visible focus. Major fixed dialogs fit the supported 1280x720 viewport with
  scrollable content and persistent action buttons.
- Each desktop control stores a name and a role, and a test fails when one is
  missing. Tk 9.1 is the first version with a way to pass them to Windows. The Tk
  that ships with Python today (8.6 or 9.0) ignores them.
- Desktop and extension strings have missing-key gates. `BOOKMARK_LOCALE=qps-ploc`
  expands desktop copy for layout testing; `qps-plocm` also mirrors representative RTL layouts.
- Custom and imported themes show required WCAG ratios and cannot activate when
  text, controls, or focus indicators fail the configured thresholds.

### Reset to Defaults

To completely reset the application:
```bash
# Backup your data first!
rm -rf ~/.bookmark_organizer

# On Windows:
rmdir /s %USERPROFILE%\.bookmark_organizer
```

## API Reference

### Command Line Interface

```bash
# Add a bookmark (the title is optional, and it lands in Uncategorized / Needs Review)
python main.py add "https://example.com" Example Site

# Search bookmarks
python main.py search "python tutorial"

# Export bookmarks (the extension picks the format: .html, .json, .csv, .md, .xbel)
python main.py export bookmarks.html

# Import bookmarks
python main.py import bookmarks.html

# List categories
python main.py categories

# Show statistics
python main.py stats
```

### Python API

```python
from bookmark_organizer_pro import (
    BookmarkManager,
    CategoryManager,
    TagManager,
    Bookmark
)

# Initialize managers
category_mgr = CategoryManager()
tag_mgr = TagManager()
bookmark_mgr = BookmarkManager(category_mgr, tag_mgr)

# Add a bookmark. Leave out category and the pattern rules pick one.
result = bookmark_mgr.add_bookmark_result(
    url="https://example.com",
    title="Example Site",
    tags=["example", "test"],
)
bookmark = result.bookmark  # result.already_exists is True for a link you had

# Search bookmarks (same syntax as the search box)
results = bookmark_mgr.search_bookmarks("python")

# Get statistics
stats = bookmark_mgr.get_statistics()
print(f"Total bookmarks: {stats['total_bookmarks']}")
```

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Run tests (if available)
5. Submit a pull request

### Code Style
- Follow PEP 8 guidelines
- Use type hints for function signatures
- Add docstrings to public methods
- Use the existing logging system (`log.info()`, `log.error()`, etc.)

## License

MIT License. See LICENSE for details.

## Acknowledgments

- Theme color palettes inspired by popular editor themes
- Icons from various emoji sets
- Built with Python and Tkinter

## Building Standalone Executable

Builds, tests, vulnerability audits, visual/accessibility checks, and release
artifact smokes are run locally from this repository. The repo does not use
GitHub-hosted build or release workflows.

### Prerequisites

```bash
# Use Python 3.14 on Windows for the checked-in verified lock.
python --version
```

### Build Commands

**Windows:**
```batch
# Recreate an isolated locked environment, build, and smoke the artifact.
python scripts/build_release.py

# Convenience wrapper
scripts\build_windows.bat
```

**macOS/Linux:**
```bash
# Resolve the bounded `all` profile for the unlocked Unix target, record that
# distinction in the artifact identity, build, and smoke the artifact.
python3 scripts/build_release.py --allow-unlocked-target

# Convenience wrapper
chmod +x scripts/build_unix.sh
./scripts/build_unix.sh
```

### Build Output

The build is a folder, `dist/BookmarkOrganizerPro/`, with the program inside it
(`BookmarkOrganizerPro.exe` on Windows). On Windows the build also zips that
folder as `dist/BookmarkOrganizerPro-<version>-windows-x64.zip`. Next to the
program sit `LICENSE.txt` and `THIRD-PARTY-NOTICES.txt`, which holds the
licenses of the Python runtime, Tcl/Tk and every bundled package.

To install it, unzip the folder anywhere you like and run
`BookmarkOrganizerPro.exe` from inside it. Keep the files together, since the
program loads them from its own folder. To update, close the app and replace the
whole folder with the new one. Your library and settings live in your user data
folder (`~/.bookmark_organizer`, or `BOOKMARK_DATA_DIR` if you set it), not in
the app folder, so they carry over.

`python scripts/build_release.py --onefile` builds a single
`dist/BookmarkOrganizerPro.exe` instead. It's one file to copy around, but it
unpacks about 660 MB to a temp folder every time it starts, so it opens much
more slowly.

### Nuitka Build

Nuitka is a second, optional way to build the app. It compiles the Python code
to C, so it needs a C compiler (Visual Studio 2022 Build Tools on Windows) and
takes far longer than the PyInstaller build. Run it from a Python 3.14 virtual
environment that matches `pylock.toml`, with Nuitka at the version
`packaging/release_manifest.json` records:

```bash
python packaging/nuitka_build.py --mode onefile
python scripts/release_artifact_smoke.py --artifact dist/nuitka/BookmarkOrganizerPro.exe
```

The build checks the environment against the lock before compiling and embeds
the same release metadata the PyInstaller build does, so the artifact smoke
works on both. `--target smoke` builds a small console program,
`BookmarkOrganizerProSmoke.exe`, that skips the desktop window but answers
`--version` and `--release-contract` like the app. `--jobs` sets how many
compiler processes run at once (4 by default).

The first build needs a lot of memory. Nuitka reads every library in full once
(the cloud AI provider packages alone are thousands of modules), which took
more than 3 GB here. It caches what it learns, so later builds stay under 1 GB
until a library changes. On a machine with little free memory, add `--jobs 1`
and `--low-memory`. The second one also uses lighter onefile compression, so the
exe comes out a little bigger.

### Customizing the Build

Edit `packaging/bookmark_organizer.spec` to customize:

```python
# Console window
console=False  # Set to True for debugging

# UPX compression applies to the --onefile build only. The folder build leaves
# its DLLs uncompressed so they load straight from disk.
upx=True

# macOS app bundle
# Uncomment BUNDLE section for .app creation
```

### Build Size Optimization

The spec file already excludes unnecessary packages. For smaller builds:

1. Use UPX for a `--onefile` build: install UPX and keep `upx=True` in the spec
2. Remove unused features: Comment out unused hidden_imports
3. Strip debug info: Set `strip=True` (may cause issues on some systems)

### Icon Files

The distribution includes these icon files:
- `assets/bookmark_organizer.ico`: Windows executable icon
- `assets/bookmark_organizer.png`: Cross-platform icon (256x256)

### Code Signing (Optional)

**Windows:**
```batch
signtool sign /f certificate.pfx /p password /t http://timestamp.url dist\BookmarkOrganizerPro\BookmarkOrganizerPro.exe
```

**macOS:**
```bash
codesign --deep --force --verify --verbose --sign "Developer ID" dist/BookmarkOrganizerPro.app
```

## Project Layout

`main.py` is a short launcher. It answers `--version` and `--release-contract`
before any app code loads, runs the dependency preflight, then hands over to
`bookmark_organizer_pro/launcher.py`. That starts the CLI when there are
arguments and the desktop app when there aren't. `main.py` also re-exports the
package's names so older scripts that import from it keep working.

The desktop window is `FinalBookmarkOrganizerApp` in
`bookmark_organizer_pro/app.py`. It's a coordinator built from 17 action mixins
in `app_mixins/` (shell, list view, add and edit, categories, filters,
selection, saved searches, smart collections, highlights, import and export,
tools, themes, zoom, lifecycle, the assistant, dashboard and command palette).
The assistant mixin is itself four smaller ones. The tools mixin keeps the
Settings and Tools menus and the link check, and pulls in its data,
maintenance and research actions from `tools_data.py`, `tools_maintenance.py`
and `tools_research.py`. The coordinator owns the shared
managers, the background task runner and the undo stack. The library shows in
one list view: a virtual canvas list in `ui/bookmark_list.py`, or the native
Treeview in `ui/treeview.py` when accessible mode is on.

Storage sits behind `BookmarkManager` in `managers/bookmarks.py`. It saves
through `core/storage_manager.py` (JSON with atomic writes, rolling backups,
safepoints and corruption recovery) or `core/sqlite_storage.py` once you switch
with **Tools > Migrate to SQLite**. Categories and their pattern rules live in `core/`,
tags in `managers/tags.py` and the data classes in `models/`. The features the
desktop, CLI, MCP server and browser extension share live in `services/`,
along with the REST API the extension talks to (`services/api.py`). The six
assistant providers are defined in `ai.py`.

The CLI's parser, dispatch and help live in `cli.py` on `BookmarkCLI`, along
with the core, search and assistant commands. The rest of its handlers come
from mixins in `cli_commands/`: `migration.py` for imports and migrations,
`maintenance.py` for rules, link checks, cleanup, jobs and recovery bundles,
`reader.py` for the reader, read-later and reminders, and `export.py`.

The MCP server works the same way. `mcp_server.py` keeps the transports, auth
and server setup, and the tools live in `mcp_tools/` by domain: `library.py`,
`reader.py`, `research.py` and `maintenance.py`, each holding its handlers
next to their schemas. `common.py` has what they share, and the server joins
the four spec lists into `TOOLS`.

The counts on the contract line at the top come from
`packaging/product_claims.json`, and `scripts/package_contract_audit.py` checks
them against the code.

Two files are over 2,000 lines, and each has a seam it would split along:

- `managers/bookmarks.py` is the library itself: storage choice, lookup
  indexes, search, batch saves and statistics.
- `services/reader_annotations.py` is the highlight store, with its anchoring
  selectors, migrations and import and export.

| File | Description |
|------|-------------|
| `main.py` | Launcher and compatibility imports (see above) |
| `bookmark_organizer_pro/` | The application package: desktop app, CLI, MCP server, services, storage and models |
| `browser-extension/` | MV3 extension with a popup, side panel and options page |
| `tests/` | pytest suite |
| `assets/` | Source-controlled app icons and README screenshot |
| `packaging/bookmark_organizer.spec` | PyInstaller build specification |
| `packaging/product_claims.json` | The product counts the contract line states |
| `packaging/version_info.txt` | Windows version metadata |
| `scripts/build_windows.bat` | Windows build script |
| `scripts/build_unix.sh` | macOS/Linux build script |
| `scripts/clean_workspace.py` | Removes generated caches/build output |
| `README.md` | This documentation |
