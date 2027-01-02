# Changelog

All notable changes to Bookmark-Organizer-Pro will be documented in this file.

## Unreleased

### Changed

- The main window has a new design. The sidebar runs the full height of the
  window with your views on top and your collections under them, each with its
  own color dot. The library shows two lines per bookmark: the title with its
  pin and status, then the site and a short description. Collection, tags and
  the saved date get their own columns, and tags drop out first when the window
  gets narrow. In a narrow window, Import and New bookmark shrink to their
  icons so the search box keeps its room.
- The library reads newest first, with pinned bookmarks on top. A Sort menu
  above the list switches to oldest first, title, site, collection or status.
- Collection, Tags and Status menus sit under the title, so the second search
  box that used to sit above the list is gone. The toolbar search does the same
  job.
- The details panel was rebuilt around the selected bookmark. It shows the site
  icon and title with a link that opens the page, then Open and Edit, a list of
  properties, a notes box you can click to edit, and related bookmarks from the
  search index.
- Read later has its own place in the sidebar next to Pinned and Inbox.
- Studio Dark and GitHub Light now use the blue from the app icon as their
  accent, and the browser extension's popup uses the same colors.
- Every menu in the main window follows the theme. The Windows menu bar stayed
  light in dark mode, so its commands moved into the More menu next to New
  bookmark. With Settings > Accessible bookmark table turned on, the app keeps
  the Windows menu bar and native menus, because those are what a screen
  reader can read.
- Buttons are smaller and calmer, and the app uses Segoe UI Variable and the
  Fluent icon font on Windows when they're installed.

### Fixed

- Sites behind Anubis, the proof-of-work check in front of many wikis and code
  forges, weren't recognized as a bot check. A link check could count the
  challenge page as the site, and saving an offline copy could keep the
  challenge instead of the page. They're now treated like any other bot check.
- A Pocket export in CSV, the format Pocket's last exports used, imported
  nothing. It now brings in every link with its tags and saved date, from the
  Pocket card, `bop import-pocket` or the plain CSV importer.
- The Import Center's source cards showed their descriptions, accepted formats,
  privacy and duplicate notes, next steps and buttons in English whatever
  language the app was set to.
- The release's `THIRD-PARTY-NOTICES.txt` said ONNX Runtime ships no license
  file and left out its license and third-party notices, along with pywin32's
  adodbapi and Pythonwin licenses. Those packages keep the files beside their
  code rather than in their metadata, and the notices now include them.
- DeepSeek requests ran in DeepSeek's default thinking mode, which spends the
  reply's token limit on reasoning first, so tags, categories and summaries
  could come back cut short or empty, and the temperature setting did
  nothing. They now ask for a direct answer.
- Gemini 3.5 Flash and later models, the default `gemini-3.6-flash` included,
  were still sent a temperature. Google has deprecated it for those models and
  says newer ones may refuse the request, so they no longer get one.
- Side panels show a scrollbar only when there's something to scroll.
- Picking a bookmark while the window was still opening scrolled the list until
  that row sat at the very top.
- Muted text in Studio Dark was a little too dim to read on raised surfaces.
- Sidebar counts of zero show nothing instead of a 0.
- Reader View squeezed the article title into a thin column when the window was
  too narrow for the title and the buttons side by side. The buttons now move
  under the title.
- The Trash window's buttons could be cut off when the status line was long.
- The first-run quick start cards couldn't be translated, and their buttons
  used stand-in symbols instead of the app's icons. Their text, and the wrap
  width of toasts and the no-results message, now follow display scaling.
- Hybrid search (`bop hybrid` and the MCP `hybrid_search` tool) ignored filters
  for pages it found by meaning, so `tag:python docker` could return bookmarks
  without the tag, and `-word` didn't keep them out. Filters, quoted words and
  exclusions now hold for every result, and only the plain words are matched by
  meaning. A query of filters alone no longer goes to the meaning search.
- The Firefox extension's data collection list left out search terms, though a
  search typed after `bop` in the address bar goes to the app. Firefox now
  lists it at install.
- The MCP server over HTTP turned away a tool or resource name sent in the
  Base64 form the MCP spec uses for names that aren't plain ASCII. When a
  request's headers don't match its body, the server now answers with the
  spec's HeaderMismatch error instead of plain text, which newer clients read
  as a sign to fall back to the old handshake.
- In Nord, the bar and focus ring that mark the selected bookmark were too
  faint against the selection. In Tokyo Night and Midnight Blue, the site line
  on a selected bookmark was too dim to read comfortably.

## [v6.18.0] - 2027-01-01

### Added

- Settings has a "Tell me when a new version is out" switch, off by default.
  When it's on, the app asks GitHub for the latest release once a day at most
  when it starts and shows a toast with a link when there's a newer one. The
  request sends no version, account or other identifier, and the About window
  shows whether it's on.
- Importing a Zen profile also reads its sidebar. Spaces become categories with
  their folders nested under them, pinned tabs are tagged `zen-pinned` and
  Essentials `zen-essential`, and tabs you renamed keep the name you gave
  them. `bop import-browser zen` does the same.
- Renaming a category, a parent one included, now carries the new name into
  organization rules that file into it or test for it, saved searches that
  filter on it with `category:` or `cat:`, and smart collections that list it.
  The toast says how many rules, saved searches and smart collections changed,
  and its Undo reverses the whole rename. Before, those kept the old name and
  stopped matching anything without a word.
- Reader View can read an article aloud on Windows, from the top or from the
  passage you selected, underlining each word as it's spoken. Pause, Resume and
  Stop sit next to it. It uses a voice in the article's language when one is
  installed, and Settings > Read Aloud Voice and Speed picks the voice and pace.

### Fixed

- With monitors set to different scales, text on any monitor that didn't match
  the main display came out the wrong size. It was 25% too big on a 100%
  monitor next to a 125% main one, and too small on a monitor scaled
  higher. Windows now sizes each window for the monitor it's on, dialogs
  included.
- The search results card for MCP Apps clients now says on the card resource
  that it shows inline, where hosts look since MCP Apps 2.2.0, instead of in
  the startup message that version deprecated.
- AI categorizing and tag suggestions now hand page titles, addresses and
  notes to the model marked as untrusted data, the way summaries and chat
  already did, so a page can't pick its own category or tags by writing
  instructions into its title. Page text that copies the end marker of that
  data block can no longer close it early.
- Running a stopped import again with a different duplicate choice or other
  folder picks now applies them to the whole file. Before, rows the first
  pass had skipped as duplicates or left out with their folder stayed that
  way, so the new choice only reached the rows it hadn't got to yet.
- Restoring a backup, a safepoint or a full recovery bundle could be undone
  silently by another program that had the library open, such as the MCP
  server or the local API. The restored file kept its older revision number,
  so after a couple of saves that program thought nothing had changed and
  saved its old copy over the restore. A restored library, and every
  document restored with it, is now numbered above the one it replaced, so
  every open program reloads first. A program that had the library open in
  SQLite also follows a restore that brings it back as JSON.
- Editing a bookmark on the desktop no longer erases a change another
  program made to the same bookmark a moment before. Opening a link, saving
  extracted text or reverifying a saved copy used to write the desktop's
  whole copy of the record back, so a tag added from the CLI, the extension
  or an MCP client vanished. Only the fields the desktop changed are written
  now. When both changed the same field, the later edit wins and the log
  says so.
- Purging Trash no longer deletes a bookmark someone restored while the
  purge was writing its recovery copy. The purge checks Trash again right
  before it removes anything, so a `bop trash restore` from another window
  keeps that bookmark live with its saved page, text and highlights. The
  result, the CLI and the Trash window list it as skipped.
- The checkpoint every restore saves can now be restored. It used to be
  written in a format nothing could read back, could miss SQLite changes
  still in the write-ahead log, and could hold both library formats at once.
  It's an ordinary recovery bundle now. **Settings > Undo Last Restore…**
  opens the newest one, `bop recovery-bundle checkpoints` lists them, and
  only the newest five are kept.
- The restore preview, in the desktop and the CLI, says how many bookmarks
  the backup holds and how many your library holds now.
- `bop recovery-bundle restore --into <folder>` restores a bundle into a
  folder you pick, which is how a Trash purge bundle comes back.
- Two Gmail message links no longer count as one bookmark. The duplicate
  check kept a link's `#` part only when it started with `/` or `!`, so
  `#inbox/<id>` was cut off and the second message was dropped as a
  duplicate of the first. A `#` part with a slash anywhere in it now counts
  as a page of its own, while a plain `#section-2` anchor still matches its
  page. Nothing in an existing library is merged.
- Undoing a delete said it worked even when a bookmark stayed in Trash
  because another one now had its address, and the step left history as if
  it had. Undo now brings back the rest, says which bookmark stayed and
  why, and keeps the step so a second Undo can finish once the copy is
  gone. A bookmark that was emptied from Trash since the delete is named
  too.
- The Windows zip now carries the licenses of everything it bundles.
  `THIRD-PARTY-NOTICES.txt` sits next to the program with an entry for
  each bundled package (its declared license and every license file its
  wheel ships), plus the CPython and Tcl/Tk licenses, and `LICENSE.txt`
  holds the app's own. Before, 18 packages, ONNX Runtime and pyarrow among
  them, shipped with no license text at all.
- The release now ships LanceDB 0.42.1, past a code-execution advisory in
  0.40 and older that only LanceDB's own repository lists. It also moves to
  fastmcp 4.2.12, python-dotenv 1.2.5 and anyio 4.17.0, each past a
  published advisory, and builds with setuptools 84.2.1. Search indexes made
  with the old LanceDB open as they are, with no rebuild. httpx2 and
  httpcore2 move to 2.18.4 too, since a server could stall the MCP SDK's
  HTTP client with a crafted Punycode host name before that.
- Every accepted API or MCP request went into the same 500-entry list as the
  records of a credential being created, rotated or revoked, so a few
  hundred page loads with the already-saved badge on pushed those records
  out. Accepted requests now keep a list of their own, older files move
  theirs over on the next write, and Access Credentials shows the changes
  alongside the newest traffic.
- The MCP HTTP server read a whole request body into memory before checking
  anything, so a huge upload could eat the PC's RAM. A body over 4 MiB is now
  turned away with 413, by its declared size when it has one and by counting
  as it arrives otherwise. A browser Origin has to match the server's scheme,
  host and port, where before any port on the same host passed. And
  `--host 0.0.0.0` (or `::`) now stops at start with a pointer to
  `--host 127.0.0.1`, instead of answering every request with 421.
- A Wayback Machine save used to say it worked when nothing new was
  captured, and its read limit of 15 seconds cut off every fresh capture,
  which takes a minute or more. The app now waits for the answer and checks
  that a capture made after you asked exists. It tells you it saved, that
  archive.org kept the copy it made earlier, that the job is still running,
  that the address hit the archive's daily limit, or why it failed, and
  failures reach the log. The menu item now reads Save a public copy to the
  Wayback Machine, and for an address with a query string it says the full
  address will be public too.
- Every Gemini request now asks Google not to log it. Paid Gemini projects
  made since late October 2026 keep requests by default, and the app never
  opted out. Assistant Settings and the README also say what the free tier
  means. Google may use those prompts to improve its products, and people
  at Google may read them.
- In Firefox, the extension now asks for your consent before page content
  or tab addresses leave the browser, as Mozilla's data collection rules
  require. Saving a page copy or a selected passage asks the first time,
  and turning on **Mark pages already in my library** asks to share
  browsing activity. Saying no still saves the address, title and your
  details, and leaves the mark off. A save waiting in the retry journal
  drops its passage if consent was taken back before it went out. Chrome
  and Edge work as before.
- Status text in the bookmark table is readable in every built-in theme,
  selected rows included. "Needs review" in Nord was 1.8:1 on a selected
  row. Each status color is now made lighter or darker, in its own hue,
  until it reaches 4.5:1 on both a normal and a selected row.
- In the extension's light popup, the main button's text, the small grey
  text and the keyboard focus ring are easier to see. The focus ring was a
  faint tint in both themes and is a solid color now.
- Importing a Zen profile from the Import Center works. The profile picker
  handed every browser except Firefox the Chromium bookmarks file, so a Zen
  profile, which keeps Firefox's `places.sqlite`, failed to open.
- Replace Site Address no longer makes a duplicate when another window saves
  a bookmark at one of the new addresses while the preview is open. Each
  change is checked again right before it applies, and the result says how
  many were skipped and why.
- The missing-component message in a packaged build no longer calls the
  release signed. It points to the complete release zip, and the README's
  troubleshooting section explains the Smart App Control block on Windows 11
  and what you can do about it.
- A CLI command with its output sent to `NUL` on Windows, such as
  `bop add <url> > NUL` in a script, no longer fails with a "charmap" error
  after doing its work.

## [v6.17.0] - 2026-12-26

### Changed

- Studio Dark has a new look. The base is a neutral graphite instead of deep
  blue, and teal is kept for the main button, links and the current
  selection. The selected sidebar row gets a thin teal bar on a soft fill
  instead of a solid teal block. The bookmark list drops its column lines
  and header band, uses quiet capital labels for its columns, and shows each
  status in its own color (amber for read later, green for read). Secondary
  buttons have a fine outline, the Focus panel's headings match the
  sidebar's, and "Add a note" no longer competes with Open. The browser
  extension uses the same colors.
- The Export dialog puts the category list and the included-data options side
  by side, and shows each format's own option only when that format is
  picked: the passphrase box for Encrypted JSON, and leaving out javascript:
  and data: links for HTML. Everything fits on a 720-pixel-tall screen at
  125% scaling now, in longer languages too.
- Assistant categorize, tag and summary runs on a handful of bookmarks write
  the library once instead of twice. The save after the last batch was
  followed straight away by the final one.
- The MCP server now runs on FastMCP 4 and version 2 of the MCP Python SDK.
  Clients that speak the newer 2026-07-28 protocol get it, and older clients
  still connect over the handshake. The tool list stays cacheable for five
  minutes, while resource reads such as the library summary are never cached,
  so a client always sees the current counts. Installs without FastMCP still
  fall back to the plain SDK server, rebuilt for version 2.
- Saving one change in a big library is quicker. The app used to copy every
  bookmark in memory after each save, so it could put the library back if a
  later save failed. Now it copies only what changed. SQLite libraries also
  skip re-reading rows that haven't changed. At 25,000 bookmarks, adding one
  went from about 2.3 to 1.3 seconds of CPU time with JSON, and from about 1.8
  to half a second with SQLite.
- The main window remembers its size and position, zoom, sort column and
  column widths between sessions, and it always opens on a screen that's
  still connected. The first start no longer opens a window bigger than a
  1366x768 laptop screen.
- Text now follows Windows display scaling properly. At 125% or 150% it used
  to be drawn a quarter smaller than it should, with zoom set to 115% to make
  up part of it. Zoom starts at 100% now, and dialogs, the sidebars, header
  and table rows grow with the text instead of cutting it off. Close buttons
  and the status bar no longer get squeezed out when a window is short.
- Page text extraction moves to trafilatura 2.4. Ad and sponsored blocks are
  taken out before extraction, since the newer extractor would otherwise keep
  lines like "Sponsored: buy boats now" in reader view, content search and
  embeddings. A sponsored post's own article is never removed.
- AI keys go to Windows Credential Manager (or the macOS Keychain, or the
  system keyring) on every install now. A plain install used to leave the
  keyring package out, so keys ended up in a settings file unannounced. Assistant
  Settings shows where the selected provider's key is kept, and saving warns
  you when the keyring wasn't available and a file was used.
- Finished exports, accepted tags, new titles, imported themes and patterns,
  and a passed connection test now say so in a toast. They used to stop you
  with a box you had to click away. Picking a fallback icon proxy takes effect
  right away, and its toast says what gets shared and has an Undo.
- The Windows download is a zip with a folder inside instead of one big
  .exe. The single file unpacked about 660 MB into a temp folder on every
  start, so on a busy PC even `--version` could take a minute or more. From
  the unpacked folder it answers in under 3 seconds and the window shows in
  about 12, measured on a busy PC. Unzip it anywhere and run
  BookmarkOrganizerPro.exe. The zip is about 395 MB against 274 MB for the old
  file, mostly because the cloud AI provider packages are bundled again.
- The Windows build is made with Python 3.14 now. The 3.11 line it used has had
  no Windows installer since 2024, so the build was missing the standard
  library's fixes from the last two years.
- Moving, pinning, editing, re-categorizing, clearing tags and marking a
  bookmark broken now show an **Undo** in their toast, as Delete already did.
  Undoing a move of 50 bookmarks puts every one back with a single save. If an
  undo fails, it stays in the history so you can try again. Undo Last Assistant
  Action now covers the description and confidence too, and it leaves alone any
  field you've edited since the run. Accepting suggested tags can be undone the
  same way.
- Search with **AI on** asks the assistant when you press Enter, not on every
  keystroke, and the work happens in the background so typing never stalls. Ask
  the same question again and the earlier answer is reused. If the provider
  fails, the status bar says why and the list stays empty. It used to show your
  whole library, which looked like everything matched.
- The desktop app has no shortcut keys anymore. They fired anywhere in the
  window, so Ctrl+A and then Delete while typing in the search box sent every
  bookmark in view to the Trash. Tab, Enter, Escape and the arrow keys still do
  what you'd expect. Undo, Redo, Select All, Refresh and the Command Palette are
  in the **More** menu, and a **Row actions** button in the table footer opens the
  right-click menu. Delete in Highlights or Organization Rules no longer removes
  the selected row while you're typing in a filter box. The browser extension
  stops suggesting Ctrl+Shift+B.
- Python 3.14 is supported, and Python 3.10 isn't anymore. 3.10 stopped getting security fixes on 2026-10-01, so the app now needs 3.11 or newer. The test suite and a packaged build both run on 3.14 with Tk 9.
- Python 3.15 is supported for installs from source, and the whole test suite
  passes on it. Two optional pieces are missing there until they publish 3.15
  builds: `lingua-language-detector` (language detection uses a simpler guess)
  and `fastembed` (semantic search needs another embedding backend). The
  Windows app is still built on 3.14.
- The built-in categories drop a batch of niche vendor, clinic and benefits-portal domains that came in with a personal bookmark export. The general health sites and keywords are still there.
- The bookmarklet script is gone. The local API turns away requests that come
  from web pages, so the bookmarklet couldn't save anything, and it carried your
  API token inside a browser bookmark. The extension saves pages instead.
- About 3,100 lines of old Python classes that no part of the app used are gone,
  such as the first page archiver, the settings profiles and an AI cost tracker
  that never recorded anything. If you import one of them from
  `bookmark_organizer_pro` in your own script, that import will fail now. The app
  also stops creating an empty `screenshots` folder. One you already have is left
  alone and still goes into recovery bundles.
- Every button, field, list and table in the desktop app now keeps a name and a
  role, and the bookmark graph keeps the name of the selected node. You won't
  notice a difference yet. Tk 9.1 is the first version that can pass them on, and
  no Python for Windows comes with it so far.
- The filters in Highlights are labelled Color, Review and Anchor instead of
  repeating what's already picked.
- MCP tools refuse text that's over a field's limit and say what the limit is.
  Before, a long note or description was cut short without a word and still
  reported as saved. Sending `null` for a field in `update_bookmark` now clears
  it, and the edit updates the bookmark's modified time.
- Saved page text from `get_extracted_text` and `get_extracted_text_page` comes
  wrapped in the same untrusted-data block the app's own AI prompts use, so an
  assistant reads it as page content and not as instructions.
- A search over MCP or the local API can be up to 1,000 characters and 32
  terms. Longer ones get an error naming the limit instead of tying up the
  server.
- The repository no longer carries the old design mockup images, so a fresh
  clone is about 6.8 MB smaller.

### Added

- Assistant Settings has a Keyword search section that lists every keyword
  profile. Pick one and the app builds its index in the background, then a
  toast tells you how it went. Searches keep answering from the old index
  until the new one is ready. Chinese and Japanese show as unavailable, and
  can't be picked, until their tokenizer models are on this PC.
- Assistant Settings has a Search Model choice. Beside the default BGE Small
  you can pick Granite Embedding Small R2, a newer English model trained for
  search (about 180 MB), or Potion Multilingual for 101 languages (about 510
  MB). Picking one downloads it once and re-embeds your library in the
  background, and search answers from the old index until the new one is
  complete. `bop embed --model granite` or `--model multilingual` does the
  same, and every later search follows the model that built the index, so
  searching after `bop embed --model` no longer reports the index as stale.
- Keyword search can use an analyzer that fits your languages. The default,
  Auto, now breaks Chinese and Japanese text into words, so a search for 東京
  or 北京 finds pages written that way, while English searches still match
  "running" for "run" and skip words like "the". `bop embed --fts-profile`
  switches to Latin, ICU, N-gram (it finds pieces of words and code names like
  getUserName), Chinese or Japanese. The last two need their tokenizer models
  on this PC first. Nothing ever downloads them, and until a model is there
  the profile reports it's unavailable and search keeps the index it had. A
  switch builds a new copy of the index and moves to it only after it passes
  a check, and nothing gets re-embedded. `bop doctor` shows the profile in
  use, and the keyword index no longer rebuilds itself on the first search
  after every start.
- Right-click a tab with several tabs selected and pick **Save selected tabs**
  to save them all. Each one goes through the same queue as a single save, and
  the toolbar button says how many made it. The entry shows in Chrome 150 and
  later and in Firefox, and older browsers leave it out.
- An import's summary now offers a filing plan for everything it added. Each
  bookmark is listed with the category and tags your saved rules give it, or
  the category the rest of your library files its site under. Approve all of
  it, the rows you pick or none, and one Undo plan puts it all back. With an
  assistant set up you can ask it about the bookmarks no rule placed, and a
  one at a time mode offers Keep, Read later and Move to Trash for whatever's
  left.
- Full backups work from the desktop now. Settings and Tools have Back Up
  Everything, which writes the same checked bundle as `bop recovery-bundle
  create`, and Restore Everything, which lists every file the restore would
  touch before anything changes. The Restore from Backup window links to it
  too. The restore runs in the background and keeps a checkpoint of what you
  had, and the library reloads in place when it's done. A bundle made on
  either side restores on the other with the same result.
- The export window lists every format the command line can write. EPUB,
  Atom, JSON Feed, OPDS 1.2 and 2.0, the link graph, Zotero RDF, ZIP, an
  Obsidian folder and passphrase-locked JSON joined the six it had. Each uses
  the CLI's own writer and runs off the main thread. An encrypted export
  shows its recovery key once, with a Copy button.
- The link check now spots a page that answers fine but isn't the one you
  saved. A link that lands on the site's front page, a page that says it
  wasn't found, or a page that no longer reads like your saved title and text
  is listed in Dead links as Changed, with the reason. It's never counted as
  broken and nothing is removed. The comparison uses the local embedding model
  when it's already on this PC (nothing is downloaded for it) and falls back
  to the words the two pages share.
- Assistant Settings has a box for your own tagging instructions, up to 500
  characters. Whatever you write there goes into every tagging request, from
  the app, `bop` and MCP alike. Leave it empty and tagging works as before.
- Saved page copies leave out cookie banners from the common consent managers
  and let the page scroll again, both in the app and in the browser
  extension's copies. Settings > Hide cookie banners in saved pages turns it
  off for the app, and the extension's Options page has its own box.
- The Import Center can bring in a folder of saved web pages. Pages saved with
  SingleFile, Save Page WE or a browser's Save Page As each become a bookmark,
  with the address read from the note the saving tool left in the file and the
  file itself kept as the bookmark's offline copy, cleaned like any other copy.
  The import report names each file that had no address to recover. The
  originals are never changed.
- Similar bookmarks. The detail panel lists the saved bookmarks closest to the
  one you picked, each with a score, and the three categories they suggest for
  it. Click a neighbor to jump to it, or File here to move the bookmark, with
  Undo in the toast. `bop similar <id>` and the read-only MCP tool
  `similar_bookmarks` return the same list. It compares the vectors already
  saved on your PC, so no model loads and nothing goes online, and with no
  index yet it tells you to run `bop embed`.
- Tools > Library Doctor and `bop doctor` check the library against its files.
  They list bookmarks whose saved page, screenshot, text or transcript is gone,
  saved files no bookmark owns and dead-link records for bookmarks that were
  deleted or moved, along with the search index's state and backup sizes. The
  fix clears missing paths after a safepoint, and it moves stray files and a
  copy of the dead-link file into `backups/doctor` instead of deleting them.
  `bop doctor` exits 1 while anything is left to fix.
- Reminders. Give a bookmark a date to come back to from the detail panel
  (Tomorrow, In a week, In a month, or a date you type), with
  `bop remind set <id> 2027-01-15` or `+7`, or through the MCP
  `update_bookmark` tool. When the day comes it shows under Reminders Due in
  the sidebar, at the top of the digest and in a `remind:due` search. The
  date lives on the bookmark, so it survives a move to SQLite and a JSON
  export, and nothing runs in the background.
- When a site moves, Tools > Replace Site Address swaps its host name, or the
  start of its addresses, in every bookmark at once. Tools > Move Links to
  HTTPS tries the https form of each plain http link and offers the ones that
  answer. Both show a preview, take a safepoint and can be undone from the
  toast, and `bop urls` does the same from the command line. Duplicate review
  can also group links by where they redirect (Tools > Find Duplicates by
  Final Address, or `bop dups --final-address`).
- The Wayback Machine is wired into the app now. Right-click a bookmark and
  pick Save to the Wayback Machine to ask archive.org to keep a copy. A toast
  tells you whether it did. In the Dead links window, Read archived text pulls
  the readable text out of the archived copy and saves it, and Reader View
  says the text came from the Wayback Machine and when it was captured. Both
  only run when you click them.
- Quick Add takes several links at once. Paste a list, or a chat message with
  links in it, and every good link is added with one save. The dialog then
  lists each one as added, already saved or invalid, and leaves the invalid
  ones in the field to fix.
- Search takes parentheses, so `(python OR rust) -beta` and
  `-(draft OR old)` work. A single quoted word like `"go"` matches whole
  words now instead of finding "google". `has:highlights`, `has:snapshot`,
  `has:transcript` and `has:redirect` join `has:notes` and `has:tags`. The
  desktop, CLI, REST API and MCP tool all read the same grammar.
- Imports ask before they save anything. Once the file is read you can untick
  the source folders you don't want, and choose what happens to a bookmark you
  already have: skip it, update it with the imported title, folder, tags and
  notes, or merge in the imported tags and notes (plus the folder, if it has
  none). The report counts each outcome, and they add up to what the file held.
  `bop import` takes the same choices as `--duplicates skip|update|merge` and
  `--folder NAME`. A resumed or retried import keeps the choices it started with.
- Edge Collections come back. Edge 149 removed them and moved only plain links
  into Favorites, but each profile usually still holds the database.
  `bop import-browser edge-collections` and the new **Edge Collections** card in
  the Import Center search every Edge profile, copy the database and read the
  copy without touching Edge's file. Every collection becomes a category, and
  the notes you typed under a saved page land in that bookmark's notes. If no
  profile has one, or the file can't be read, you're told which.
- An HTML export can leave out `javascript:` and `data:` links, which run in
  whatever browser opens the file. There's a check box for it in the export
  window and `--skip-unsafe-links` on `bop export`, and both tell you how many
  links stayed out.
- Every MCP tool has a readable title, and every tool that changes something
  says whether it only adds or can overwrite and remove. Set
  `BOOKMARK_MCP_TOOLS` to a list of tool names and the server offers only those.
- MCP clients that render MCP Apps show `search_bookmarks` results as cards,
  with a link that asks the client to open each page. Saved titles and text
  show as plain text, and the card loads nothing from the network. Other
  clients get the same results as before.
- The desktop app can take saves from the browser extension by itself. Turn on
  **Accept saves from the browser** in the Settings menu and a page you save
  shows up in the open window, with no terminal and no `bop api-server`. It's
  off until you switch it on, it stays the way you left it, and the line under
  it says whether it's running, stopped, or blocked because another program
  has the port. The extension's "can't reach the app" messages now point to
  the switch.
- Links can be checked on a schedule while the app is open. Turn it on in
  **Settings > Link Checks** and pick how many hours apart. It's off until you
  do. Each pass checks links that weren't checked within that time and saves
  what it finds, so the results are still there after a restart. The old
  setting for this could never be turned on, and a scheduled pass never saved.
- Open the extension on a page you've already saved and it says so. The popup
  shows that bookmark's category, tags and note, fills them into the form, and
  the button turns into **Update Bookmark**, which edits the saved row in place
  instead of being turned away. The toolbar button gets a green check on saved
  pages. That happens after you open the extension on a tab or save it, and on
  every tab once you turn on **Mark pages already in my library** in Options
  (the browser asks for its tab permission first). The category and tag lists
  are now your own from the app, and the extension keeps a copy so they still
  show while the app is closed.
- Search your library from the address bar. Type `bop`, a space and what
  you're after, and matching bookmarks show up as suggestions. The first row
  opens the best match and Enter opens whichever row you pick. If the app
  isn't reachable, that row says so and tells you how to turn it on. Works in
  both the Chrome and Firefox builds.
- The visual smoke opens the main window and every dialog with stretched text,
  the way a longer language would fill them, and again from right to left. It
  lists each place where text is cut off or a button is pushed out of view.
- See what your saved page copies use, and free some of it. **Tools > Archive
  storage** lists every copy by size with totals by file type. You can remove
  copies, or fetch pages again without their pictures, sound, video and fonts, and
  you see how much each would free first. The exact files go into a checked ZIP
  before anything is deleted, so you can undo a cleanup or restore one later.
- Assistant Settings has a real model list. Every model shows its context window,
  whether it runs locally or sends data to the provider, and whether it's been
  retired. Pick a retired one and you're told the date and what to use instead
  before you save. You can still type a name that isn't listed, marked as
  unverified. The list ships with the app, says when it was last checked, and
  never goes online by itself. It also adds current models for every hosted provider.
- Highlights that are due can be reviewed in the app. The sidebar counts them and
  opens a review that shows one passage at a time, takes your answer and tells you
  when it comes back. You can undo an answer, choose how soon a passage returns, and
  see more or less from one page. Until now only the command line and MCP could
  record a review. Highlights of a bookmark in Trash no longer count as due.
- Smart collections can be built in the app. The Tools menu entry used to list them
  and send you to the command line. Now you can create, edit and delete them, count
  what a filter matches before you save it, undo a delete, and show a collection in
  the main table, where a search narrows it further. The collection button above the
  table lists them too.
- Searches can be saved. The search box has a Saved menu that runs a named search
  or one of your recent ones, and a small workspace where you rename, reorder,
  edit and delete them. Saved searches are in the command palette too. The list
  survives a restart and goes into recovery bundles. Turn off recent searches and
  the ones already kept are erased, backup copy included.
- Dead links have a real workspace now. View Dead Links in the Tools menu used to
  print a short report. It lists every link that failed a check, with its recent
  results, and lets you retry it, mark it good, dismiss it for 30 days, fix the
  address, open the site's front page or an archived copy, or move the bookmark
  to Trash. Pick several and you get a preview first. Every address change and
  move can be undone. Links that only timed out wait 1, 6 and then 24 hours
  before they're listed, and `bop scan --list` prints the same list in a terminal.
- **Tools > Migrate to SQLite** now finishes the job. It copies the library,
  checks the copy against the original, switches to it on the spot and opens it
  from then on. You used to have to set an environment variable yourself. A
  SQLite file that's already there is backed up first, so there's nothing to
  rename. If any check fails, your JSON library stays in use and both files are
  left as they were. An MCP server or local API that's running at the time
  carries on in the new file the next time it saves.
- Text you select on a page is saved as a real highlight. The popup and the
  right-click menu both keep the whole passage, up to 10,000 characters, with the
  words around it. They used to put the first 500 characters in the notes. If the
  page is already in your library, the highlight is added and your title, tags
  and notes stay as they were. Saving the same passage again doesn't make a
  second copy, even when the save was waiting for the app to open.
- XBEL works from the places you'd look for it. `bop import file.xbel` and
  `bop export file.xbel` read and write it, the desktop import area and folder
  import accept `.xbel` files, and the export dialog lists XBEL beside OPML.
  Exports now write real nested folders, so a category like
  `Research / Papers / 2024` comes back in the same place, with its dates,
  description and tags.
- Reader View tells you when a page isn't really an article. Each extraction now
  records whether the text is suitable, marginal, unsuitable or failed, and why.
  A list of links, a sign-in form, a video page or an empty page gets a plain
  note at the top, with buttons to extract the text again, open the original
  page or open the offline copy. A new extraction can change the verdict. The
  processing history, `bop ingest` and the support diagnostics report show it too.
- Vivaldi, Opera and Zen profiles import straight from disk, the same way
  Chrome and Firefox do. Each one lists every profile it finds, and Brave gets
  an Import Center card too. When a browser isn't on the computer, the card says
  so and offers its HTML export instead, and `bop import-browser vivaldi` prints
  "not installed" in place of a bare "no profiles found".
- MCP clients can read a long article or transcript in pages. The new
  `get_extracted_text_page` tool returns one page that ends on a paragraph
  break, plus a cursor for the next one, the total length, and a SHA-256 of the
  source. A cursor only works for the bookmark and the exact text it came from,
  so a recapture between pages gets a clear "start again" answer. The older
  `get_extracted_text` still returns short text whole and points to the paging
  tool once the text passes 20,000 characters.
- MCP clients can check a library for tag and filing cleanup. `audit_tags` lists
  tags that look like one tag spelled several ways, says which spelling to keep
  and why, and counts the bookmarks a merge would change. `suggest_organization`
  lists bookmarks filed differently from most others on the same site, with the
  counts behind each suggestion. Both only read, and neither calls an AI model.
- `lint-tags` now says why each group of tags belongs together. It also shows
  how many bookmarks a merge would change, and Tag Cleanup Review shows that
  number too. It used to count bookmarks that already had the right tag.
- The local API credential can be replaced or turned off, from **Settings >
  Access Credentials** or with the new `bop credentials` command. The old value
  stops working right away, even on a server that's already running, and both
  tell you how to give the browser extension the new one.
- The desktop app now tells you when something keeps getting refused by the local
  API or the MCP server. The notice says how many requests were turned away and
  when the last one came in.
- Deletion now has one persistent Trash contract in the desktop app, command
  line, REST API, and MCP server. A deleted bookmark gets its own timestamp and
  disappears from normal views, while its archive state, saved pages, extracted
  text, highlights, and reading progress stay unchanged through restart and
  restore.
- Trash purge first creates and verifies a full recovery bundle containing the
  selected records and every owned artifact. A bundle or coverage failure stops
  the purge before anything is unlinked. The desktop does this work in the
  background and shows the verified bundle path when it finishes.
- A crash after the window is up now leaves a record. Failures in the interface,
  in a background thread, and at the top of the program all write a timestamped
  crash file next to the log, holding the traceback, the thread, and the build
  it happened on. A message appears in the corner naming the file, and clicking
  it shows the file. Hard interpreter faults get their own file. Crash files are
  never rotated away with the log, and a support bundle carries them in full
  with the same redaction the log gets.
- Highlights can now move between this app and other annotation tools. Export
  them as W3C Web Annotation JSON-LD, or import a file another tool wrote, from
  the Highlights workspace or with `reader import`. Notes, tags, and quoted
  text carry over. Anything the app has no field for is kept and written back
  on the next JSON-LD export. Importing the same file twice adds nothing, and
  annotations on pages you haven't bookmarked are listed instead of guessed at.
- Any highlight on a web page has a link you can share. It opens the live page
  scrolled to the passage in browsers that support text fragments. Use Copy
  link in the Highlights workspace, or `reader link`.
- The app's own annotation JSON now includes each highlight's position and full
  review schedule, and it can be imported again. It used to be export only.
- A JSON export can now rebuild the library it came from. It carries your
  highlights and reading positions, and importing it brings back category colors
  and nesting, empty categories, and tag colors and icons. The file already held
  some of that, but the import never read it. Importing the same file twice adds
  nothing, and a category or tag you've changed keeps your version. Scheduled
  backups use the same file, so they gain all of this too.

### Fixed

- The bookmark list's columns now fit the window. On a laptop-sized window
  with the Focus panel open, Status was cut off and the Pinned column
  couldn't be seen at all. Columns now give up room down to a minimum width,
  and wider windows give the extra room to the title and the other flexible
  columns.
- Pressing Enter or Space on a button just before its window closed could
  later throw a stray error into the log and skip an unrelated click. The
  pending press is now dropped with the button. Button tooltips also show
  again when you reach a button with Tab.
- A migration preflight that was never closed left its working copy of the
  export behind in your temp folder. The copy is now deleted when the plan is
  dropped, closed or not.
- The Nuitka build works again, on Python 3.14 with Nuitka 4.4.4. It used to
  leave out the release metadata and the cloud AI provider packages, so a
  Nuitka build couldn't pass the `--release-contract` check the PyInstaller
  build passes. It now bundles everything that check looks at, and it checks
  the build environment against the lock before it starts. Only the app's own
  code is compiled to C. Libraries ship as bytecode, so the compile covers
  about 200 modules instead of thousands. `--target smoke` builds a small
  console program that answers `--release-contract` too.
- The Windows app couldn't use any of the cloud AI providers since 6.14.
  Every request stopped with "Required package 'openai' is not installed" (or
  the same for the provider's own package), and only Ollama worked. The cloud provider packages are bundled again, a new
  `providers` extra installs them, and `all` includes it. Google Gemini now
  runs on Google's current `google-genai` package in place of the retired
  `google-generativeai` one. A release build also checks that all four
  packages load before it ships.
- Semantic search kept its fastembed models in the system temp folder, so
  Disk Cleanup could delete them. They downloaded again on the next index,
  and offline search found nothing until they came back. Models now live in the
  `embeddings/models` folder beside the index, and ones already in the temp
  folder are copied over once. Set `FASTEMBED_CACHE_PATH` to keep them
  somewhere else.
- Every switch of the keyword search profile or the search model left a full
  copy of the old search index, vectors and all, in the embeddings folder. The
  old copy is now deleted the next time the index opens. It waits two minutes
  after the switch first, so a search already running on it can finish, and
  `bop doctor` shows how much room is waiting to be freed. A program that still
  had the old index open, like the desktop's chat panel, moves to the new one at
  its next search instead of coming up empty. Copies left by earlier switches
  or by a build that crashed go too, once nothing has touched them for a day.
- Installing the `ai` extra (or `all`, which `requirements.txt` uses) on
  Python 3.15 stopped with "no solution found", because lingua and fastembed's
  ONNX Runtime don't publish 3.15 builds yet. On 3.15 the extra now installs
  without those two. Language detection falls back to a simpler guess, and
  semantic search needs another embedding backend until they catch up.
- On Windows a settings save could fail with "Access is denied" when the
  desktop app and the CLI or MCP server saved at the same moment, because
  Windows won't swap a file another program has open. The save now waits up
  to two seconds for the other program to let go. If it still can't, the old
  settings file stays as it was and the half-written copy is cleaned up.
- The library, categories and the other files the app keeps beside them
  (saved page copies, annotations, the snapshot schedule, themes, exports and
  recovery bundles) get the same two-second wait. A virus scanner or a second
  copy of the app reading the library at the wrong moment no longer fails a
  save with "Access is denied". That covers SQLite restores and the move into
  SQLite too.
- `python main.py add ... > log.txt` on Windows saved the bookmark and then
  stopped with a "charmap" error and exit code 1 over the check mark it
  prints. Commands run through `main.py` now write UTF-8 to pipes and files,
  the way `bop` already did.
- A search index left from before the versioned format is reported as one to
  rebuild with `bop embed` again, instead of as missing. The check for it
  read LanceDB's table list the wrong way and never found the old table.
- Undo Last Assistant Action takes back assistant summaries and accepted title
  suggestions now. Neither kept an undo record, so the undo skipped past them
  and reverted the assistant run before instead.
- `bop zip-export` writes to the path you give it. It used to ignore the path
  and always save into the exports folder.
- Windows and dialogs fit their text in longer languages and at 125% display
  scaling. Labels wrap to the room they're given instead of a fixed width,
  rows of buttons and check boxes move onto a second line when they run out
  of room, and small dialogs size themselves around what they hold. The
  sidebar's Highlights due row shows its whole Review link again, and the
  bookmark details panel no longer cuts off the end of its notes, tags and
  next-step text at 100% scaling. Long titles under Similar bookmarks wrap
  onto a second line instead of losing both ends. Restore Everything and the
  recovery key window keep their buttons in view when the text runs long.
- The emoji picker shows its emojis in every language. It told its search
  hint apart from a real search by the English word "Search", so in any other
  language the hint itself was searched for and the grid came up empty.
- Assistant Activity's labels and the Export dialog's Select All and Select
  None tips are translated now. They were the only English left on those
  screens.
- The command palette scrolls to follow the arrow keys. It showed the first
  ten matches only, so arrowing past the tenth selected commands you couldn't
  see. On a short screen it also shows fewer rows rather than running off the
  bottom.
- Importing a Zotero RDF file keeps each item's abstract and date now, and
  Zotero's automatic tags come in with the manual ones. The abstract and date
  were dropped, so even a file the app exported lost them on the way back.
- Two programs saving a new library or settings file at the same moment, say
  the desktop and a browser save, could make one of them fail with "Permission
  denied". The second one now waits its turn and saves.
- Switching themes no longer adds another window resize handler each time,
  and the right panel no longer logs an error when a resize lands in the
  middle of the rebuild.
- An Ollama server on another machine now works. Typing an address like
  `http://192.168.1.20:11434` in Assistant Settings used to be swapped for
  localhost without a word, so requests went to a server you didn't pick.
  The app now sends to the address as typed, and a line under the Server
  field says the bookmarks and prompts sent to it leave this PC. An address
  without `http://` or `https://` gets a line asking for one.
- Tracking cleanup no longer merges different pages. Names like `ref`,
  `source`, `feature` and `si` are real parameters on plenty of sites (on
  GitHub, `?ref=` picks a branch), and they used to come off everywhere. Now
  `utm_` parameters and click IDs like `fbclid` and `gclid` come off on every
  site, and the ambiguous names only on the sites that use them for tracking,
  such as YouTube, Medium and X. Two repository links that differ only in
  `?ref=` stay two bookmarks. Blank parameters are kept, and **Clean Tracking
  Parameters** now lists every address it would change, grouped by site, so
  you pick what gets cleaned before anything is written.
- Importing organization rules now runs the checks a rule typed into the editor
  gets. A regex that repeats a group that already repeats, like `(a+)+`, can
  hang matching, so both the editor and an import refuse it. An import error
  names the rule by row and name. Extraction templates refuse a field with an
  unsafe or unreadable selector when the file loads instead of failing on every
  page, and the log names the template and field.
- Four small races and unsafe writes are gone. When two clients searched the
  local API or MCP server at once, one could get the other's "invalid query"
  answer. Each search now carries its own. The desktop's library watcher used
  to read the whole file every five seconds and stopped for good after one
  failed reload. It now looks at size and modified time first, and a failed
  reload is tried again on the next check. A server that dribbles a page out a
  byte at a time is cut off at the two-minute limit instead of holding a
  worker forever. CSV, Markdown, text and URL-list exports are written to a
  temporary file first, so a failure leaves your earlier export alone, and the
  Markdown total no longer counts bookmarks in Trash.
- The Windows build no longer flashes a console window when it locks down a
  credential file, fetches a YouTube transcript with yt-dlp, checks the Ollama
  version or saves a page with monolith or single-file. Locking a credential
  file now grants access by your account's SID instead of its name, so it
  works for Entra ID and domain accounts whose name `icacls` couldn't look up.
- A busy extension or script no longer slows the local API and MCP server
  down. Each accepted request used to rewrite the credential file and start
  `icacls` to lock it down again, which could take seconds on a loaded PC.
  Last-use times and audit entries are now written at most once a minute for
  each credential, and the Credentials screen still shows every use when you
  open it. A rewrite of a file that's already owner-only keeps its permissions
  without starting `icacls` at all.
- Emptying Trash no longer freezes the main window while the recovery copy is
  written. That copy now holds only the purged bookmarks and their files instead
  of the whole library, and only the last five are kept. The records are saved
  before any file is removed, so a failed save can't leave a bookmark pointing
  at files that are gone. A saved file outside the library folder no longer
  blocks "Purge all". It's left where it is and listed when the purge finishes.
- Test Provider in Assistant Settings froze the whole window until the
  provider answered, and an Ollama address you were only trying out stayed
  in the settings afterwards. The test now runs in the background on a copy
  of your settings, and the button reads "Testing…" until it's done.
- The search syntax help was English in every language, and its columns
  drifted in the app's font. Section titles and descriptions are now in the
  translation catalog while the query examples stay as typed, every
  description starts in one column (a long one wraps back to it), and the
  search box's ? button opens the same window instead of a message box.
- On Windows the MCP server over stdio could stop answering for good at the
  first tool call, when loading the search libraries waited on the same pipe
  the server was reading its requests from. It now reads requests from its own
  copy of that pipe.
- The MCP server told clients its version was FastMCP's. It reports Bookmark
  Organizer Pro's version now.
- Reading a resource such as `bookmarks://library` failed on the MCP server's
  fallback for installs without FastMCP. It returns the resource now.
- Seven bundled libraries had security fixes out that the app didn't require
  yet. It now needs Pillow 13.0.0, urllib3 2.8.1, certifi 2026.10.19, soupsieve
  4.0, lxml 6.2.1, mcp 1.30.0 and fastmcp 3.4.17 or newer.
- EPUB exports said every book was English. Each chapter now carries its page's
  language, the book takes the language most pages share, and
  `bop epub-export --language` sets it outright.
- Marking a bookmark as needing review used to add "[Marked as potentially
  broken]" to its notes every time. It sets the flag and leaves your notes alone.
- Arc imports read the sidebar file Arc really writes. Before, a real
  `StorableSidebar.json` imported nothing and didn't say so. Each link now lands
  in a category named after its space and folders (Today tabs go under
  "Space / Today"), and a file with no links in it says that plainly. On
  Windows the Import Center finds the file in Arc's package folder and imports
  it without asking where it is.
- The MCP server and the local API now answer from the library as it is on
  disk. Before, they kept answering from the copy they read at startup until
  they saved something, so a bookmark added in the desktop app didn't show up
  in their searches, and pinning or tagging from them failed once the desktop
  had saved. The same address saved from two places at once makes one
  bookmark, not two.
- When another program saves the library at the moment you make a change,
  your change is applied once more on top of what it saved. If that loses too,
  a notice names the bookmark whose change wasn't saved, instead of the
  generic "something went wrong" crash message.
- Addresses longer than 2,048 characters are accepted now, from imports, the
  extension, the local API and the Add dialog alike. Map routes and signed share
  links run that long, and they used to be refused. A plain text import no longer
  keeps a closing bracket or quote from the sentence around a link, while a
  Wikipedia address like `Python_(language)` keeps its own brackets. Dates are
  stored in your local time whatever the source wrote. Chrome dates used to land
  in UTC, hours off from the same bookmark imported as HTML, and a date years in
  the future is replaced with the import time. A link in an HTML export with an
  empty or non-web address is counted in the import report with its reason
  instead of vanishing.
- A new install that added an API key and changed nothing else failed on its
  first request, because four providers' default models were retired and
  OpenAI's retires in January. Each provider now starts on a current model
  (`gemini-3.6-flash`, `gpt-6-luna`, Sonnet 4.6, `openai/gpt-oss-120b` and
  `deepseek-flash`). Settings still on an old default move to the new one
  at the next start, with a one-time notice that prices can differ. A model you
  typed yourself is no longer reset to the default when you save. Sonnet 5.6,
  Opus 5.6 and Haiku 5.5 join the model list, and the app asks them for a
  low effort, sends no temperature and reads their answer past the thinking.
  With version 2.0 or later of their SDK, no model gets a temperature.
- A bookmark whose address redirects used to get "301 Moved Permanently" as its
  title. Page titles now come from the page the redirects lead to, and an error
  page gives no title at all. Refreshing metadata from the processing timeline
  or with `bop jobs retry` also replaced titles and descriptions you had typed.
  It only fills empty fields now, the way the batch refresh already did.
- A full-library recovery bundle now brings back your organization rules,
  extraction repairs, custom themes and deleted-category recovery data. Before,
  restoring one lost them without a word. A SQLite library is copied through SQLite's
  own backup, so recent changes still in its write-ahead log make it in, and
  restoring a bundle from before this change leaves files it never covered
  where they are.
- A page or feed sent without a character set in its headers came out garbled,
  so "Café Zürich" was saved as "CafÃ© ZÃ¼rich" in titles, reader text, offline
  copies and feed imports, and search and AI features read the garbled text.
  Fetched pages and feeds are now decoded the way a browser does it, from a
  byte order mark, the header, the page's own declaration or the bytes
  themselves.
- Offline copies made by the built-in and Playwright backends used to keep
  event handlers, frames and forms, and Playwright copies kept their scripts
  too, so a hostile page could run when you opened its copy. Every page copy
  now goes through the same sanitizer as extension captures and opens under a
  policy that blocks scripts and network access. Copies saved earlier are
  sanitized the first time you open them.
- A save from the right-click menu always shows its result on the toolbar button
  now. A check mark means it's saved. A red ! means it failed, and hovering over
  the button says why. With no token, or a browser the app hasn't paired yet,
  Options opens. A saved link is titled with its own address instead of the
  title of the page it sat on. When a page won't allow an offline copy, the
  popup and side panel save the bookmark without one and tell you, where they
  used to claim the app couldn't be reached. A save that has to wait in the
  retry journal says its offline copy won't come along. And when the page is
  already in your library, you get a button that adds the tags, notes and Read
  Later you typed to the saved bookmark instead of silently dropping them.
- The About window describes what the app actually does, in your language, and
  no longer shows a build date stuck at April 2026. The sidebar footer stopped
  naming a "Library.db" file that doesn't exist. Hover "Saved locally" to see
  the real library file.
- With Python 3.14 (or any Python that ships Tk 9), the window stayed the same
  dark grey whatever theme you picked. The native widget theme was repainting
  every classic panel with its own palette, right over your theme's colors.
  Now it only touches the parts that don't set a color of their own, which is
  how it always behaved on Tk 8.6.
- On a display scaled to 125% or more, the app name in the top left isn't cut
  off at both ends anymore, and the line under it shows in full. The settings
  button at the bottom of the sidebar used to vanish at that size too. It stays
  put now, and the file name next to it gets shortened instead.
- `bop import` with a damaged JSON file used to print a check mark, say it
  imported 0 bookmarks and exit 0. Now it exits 1 and says what was wrong on
  stderr. A JSON file saved with a byte order mark, which some Windows tools
  add, imports instead of failing. A shared JSON file can't point a bookmark at
  a file on your PC anymore either. File paths in imported records are dropped,
  and ZIP exports, duplicate checks and AI summaries read only files inside the
  data folder.
- Renaming a category no longer flattens it. Renaming "Work" used to pull every
  bookmark from its subcategories into the renamed parent. Now subcategories keep
  their names and simply move with it, in one save. Renaming onto a name that's
  already taken changes nothing and tells you why, where it used to merge the
  two. Deleting a category from the sidebar can now be undone like a delete in
  Manage Categories, and a restore puts bookmarks from a subcategory back in that
  subcategory.
- A bookmark keeps the address you saved. Quick Add, `bop add`, the MCP server
  and the browser extension all used to store a cleaned-up copy that dropped
  everything after `#`, so a Gmail message link turned into the inbox and a chat
  room link into the bare site. Now only tracking parameters come off. The
  cleaned-up form is still how duplicates are found, and it keeps routes after
  `#/` or `#!`, so two pages of one web app stay two bookmarks. Bookmarks you
  already have aren't changed.
- A link check run with no internet, or from home against sites you only reach at
  work, no longer marks your links broken. A site that doesn't answer leaves the
  link as it was. If the first 10 sites all fail to answer, the check stops and
  tells you the PC looks offline, without changing a thing. Private, local and
  intranet addresses aren't checked at all, and Settings > Link Checks takes a
  list of other sites to skip. A link now counts as broken only after it fails
  two checks at least 12 hours apart. Pages that ask you to sign in or put up a
  bot check are listed as needing sign-in and never as broken.
- The dead-link list only suggests a new address when a page has moved for good.
  A bookmark that sends signed-out visitors to a login page used to show the login
  page as its new address, and Use new addresses would point a whole selection
  there. Now only a chain of 301 and 308 redirects counts, and the list shows the
  status of each hop.
- Saving a page again can't replace a good offline copy with a 404, a server
  error, a sign-in page or a bot check anymore. The copy you had stays current,
  and the Snapshot Failure Report says why and offers a retry. Reader text gets
  the same check, so a wall is never stored as the article. Reader extraction
  also follows a redirect that points somewhere relative from a second site
  correctly, and writes its text file in one step so a crash can't leave half of it.
- An import report now matches what reached your library. Importing a file a
  second time used to hand back the first report, so a file whose bookmarks you'd
  deleted or rolled back said everything was added while nothing came back. Now
  it's checked against the library again and the missing bookmarks return. A
  save that fails no longer marks its rows as done, so trying again adds them.
  A rolled-back import also stops showing up as unfinished at startup.
- Big imports don't slow down as they go anymore, and the library stays readable
  while one runs. Each row used to reread and rewrite the whole import record,
  so 400 rows took about six times as long as 100. Now rows are saved and
  recorded 500 at a time, and the app can show the library between those
  steps. A 5,000-row import joins the performance gate.
- Link checks, title lookups and page saves refuse 6to4 addresses (the ones
  starting with 2002:). On Python 3.11 one of these could point back at your own
  PC or at a cloud metadata address and get past the private address check.
  Newer Pythons already refused them, and now every version does.
- The list in Help > Keyboard Shortcuts can be translated. Its rows used to
  stay in English in every language.
- Read Later and Workflows in the sidebar are filled in when the app opens. They
  said nothing was there until something else refreshed the window.
- Picking a Read Later bookmark that a search or a filter hides now clears the
  filter and selects it. Nothing happened before.
- The browser extension sends its waiting saves by itself once the app is back.
  You used to have to open the popup or side panel and press Retry. It checks
  once a minute, only while something is waiting, so it now asks the browser for
  the alarms permission.
- A page saved while the extension was working through its offline queue could
  vanish from the queue. Retrying from the popup and the side panel at the same
  time also sent every waiting page twice.
- HTML exports keep your folders inside each other. Every category used to come
  out at the top level, with notes and dates missing. Notes, the added date and
  the last change are written now, and the import reads them back, including
  notes in files from other browsers.
- A highlight finds its passage again when only the spacing changed, which is
  what happens when a selection runs across two paragraphs.
- A right-click save made while the app is closed no longer wipes the tags and
  notes you typed for the same page and hadn't sent yet.
- Right-clicking a link inside selected text saves the page you're reading. It
  used to save the page the link points to.
- Automatic filing puts a bookmark in the nested category you made. It used to
  file it under a combined "Parent / Child" name that no list or filter showed.
  Bookmarks that were filed that way move to the right category on their own.
- Exporting two categories where one sits inside the other no longer lists the
  same bookmark twice.
- Exporting highlights from Reader View to a folder it can't write to, or over a
  file that's open elsewhere, now says so. It used to look like nothing happened.
- Extracting text from a page that has none no longer counts as a success. The
  job reports "The page has no readable text" and can be retried.
- Sending command line output to a file or another program no longer ends in a
  "charmap codec" error on Windows. `add` saved the bookmark and then failed on
  the check mark it prints. Redirected output is UTF-8 now.
- Tag cleanup now pairs plurals like `libraries` and `library`, or `boxes` and
  `box`. It only ever dropped the final "s", so it missed them.
- `bop import file.txt` and `bop import file.opml` work as the README says.
  Both were turned away as unsupported unless they sat in a folder import.
- A OneTab export keeps its page titles. Text imports read OneTab's
  `url | title` lines as bare links before, so every title came in as the URL.
- A bookmark titled `CON`, `NUL`, `LPT1` or any other Windows device name no
  longer stops an export partway. Obsidian notes, feed files, highlight exports,
  ZIP bundles and cached favicons all name their files through one helper now.
  It puts an underscore in front of a device name, drops trailing dots and
  spaces, and falls back to a plain name when nothing usable is left.
- The MCP HTTP server refuses any request it can't read as one plain UTF-8 JSON
  message. A request in another text encoding used to skip the token check, so a
  program on this computer could change bookmarks without a token.
- `bop mcp-http-server` answers its clients again. The first call that got a streamed
  reply sent the server into a loop, so it used a full processor core and stopped
  answering anyone until you restarted it.
- Starting the MCP server no longer asks PyPI whether a newer library is out, and
  usage reporting in the bundled AI libraries is off everywhere. The README's
  network list now names the one call an AI feature makes by itself, which is the
  search model download the first time you use it.
- When something goes wrong inside the local API, the extension or script gets a
  real error reply and the log records the cause. The connection used to drop
  without a word. If another program changed the library first, the reply says to
  try again and how long to wait. The API also stops sending a header that
  named sandboxed web frames as allowed readers.
- On Windows, no other program can listen on the local API's port while it's
  running. One could before, and it would've received the token your browser
  extension sends. If the port is already taken when you start `bop api-server`,
  you get a plain message with the port number. `bop mcp-http-server` now exits
  with an error code when it can't start.
- Site icons are only read as PNG, ICO, GIF, JPEG, WebP or BMP, the formats
  browsers use. A website could hand the app any image type before, including
  Windows metafiles. If you pick another kind of file as a custom icon, the
  dialog tells you which ones work.
- Someone guessing at the local API's credential is now slowed down, then refused
  with a wait time. Each client is counted on its own, so a broken script can't
  lock the browser extension out.
- A flood of refused requests no longer erases its own trail or rewrites the
  credential file every time. Refusals are kept in their own list, one entry per
  burst.
- The local API now ignores requests that weren't addressed to this computer, and
  turns down browser requests that change your library without saying where they
  came from. Both close off a way for a web page to reach it.
- Rotating or revoking a credential in the desktop app happens as soon as you
  click. There's no second question first.
- Saving a page while the browser extension holds an old token keeps the page in
  the retry journal and says the token needs replacing. A save from the
  right-click menu used to vanish.
- Clearing the browser extension's offline queue no longer stops to ask. It
  clears, says how many it cleared, and points at the Restore button sitting
  right below it.
- An import now tells you whether all of it arrived. Every import reports how
  many records the file held, how many were added, how many were already
  saved, how many failed, and how many could not be read, and it says so
  plainly if those do not add up. The rows that did not land can be saved to a
  spreadsheet from the import summary or with
  `bop imports rejected <session> --out rejected.csv`, so you can fix them and
  re-import only those.
- A truncated or damaged bookmarks file is now called out instead of importing
  as a smaller library with no warning. A half-written export used to look like a
  successful import of everything it contained.
- Migrating from Linkwarden, Karakeep, Raindrop, or Readwise now reads the
  export as a stream. A 250 MB file used to be loaded whole, parsed whole, and
  then read a second time to hash it; it now goes past once and costs about
  2 MB of memory. Exports that are too large, hold too many records, carry an
  absurdly long field, or nest too deeply are refused by name before anything
  reaches the library.
- A migration preflight no longer leaves a copy of the export behind. Closing
  the review window or finishing a dry run deletes the temporary database that
  held every converted record. An export larger than 512 MB is refused by name
  before it is read.
- The browser extension now says what happened when the offline queue is full.
  It used to report "Save failed (0)", which named neither the cause nor the
  fix, and a reading list import counted refused items as failures.
- Retrying queued saves records progress after each entry instead of once at
  the end, so closing the popup partway through no longer re-sends everything
  it had already saved.

- Startup now checks every required Python import before loading the application
  package. If the environment is incomplete, the error names each missing
  import and gives a reinstall command for that exact Python interpreter.
  PyInstaller and Nuitka builds direct users to the complete signed release
  instead, and both bundles include the generated dependency manifest.
- The dependency setup screen no longer runs pip or any other installer inside
  the application. It reports the missing components and shows repair guidance,
  so source and packaged builds never change their own runtime environment.
- Assistant Settings no longer downloads or starts the Ollama installer. Its
  setup action opens Ollama's official download page, then lets the user refresh
  the local provider status after installation.
- Annotation CSV exports now protect every selected field from spreadsheet
  formula execution, including rendered tag and anchor-history lists. JSON and
  Markdown annotation exports are unchanged.
- Importing a plain HTML page, a bookmarks file written without line breaks,
  or one that closes a folder on the same line as its last bookmark now
  reads every link in it. Favicons stored in the file are kept.
- The duplicate scan now says how much of the library it actually compared. Its
  slower passes stop after a fixed number of records, and until now a large
  library could be told no duplicates were found when most of it was never
  looked at. The desktop and command line both report the count that was
  compared and the count that was skipped, an empty result on a partial scan no
  longer reads as a clean bill of health, and you can scan one collection at a
  time to cover the rest. `bop dups` takes `--category` and `--json`.
- The desktop duplicate scan now covers the collection you have selected rather
  than always scanning the whole library.
- Saves made while the app is unreachable are no longer thrown away. The
  browser extension queued them but kept only the newest 50, so anything
  older vanished without a word. The queue now keeps everything in order
  until it replays or you clear it. If storage really is full the newest
  capture is refused rather than an old one being discarded, and the toolbar
  icon says so. Saves from the right-click menu report the same outcome as
  the popup and side panel instead of failing silently.
- The screenshot check no longer puts windows on your screen. It was supposed
  to position them off the desktop, but skipped that for any window that was
  already showing, so a run interrupted whatever you were doing. Every window
  is now placed off the desktop before it is shown, checked to be there, and a
  run that changes which window has focus fails.
- The first-run notice no longer claims nothing leaves your machine unless
  you set an AI key. That was untrue: site icons, link checks, offline
  copies, reader extraction, feeds and transcripts all reach the web with no
  AI provider configured. It now says your bookmarks are stored locally and
  that some features fetch from the web when you use them, and the README
  lists every one of those features with the setting that governs it.
- Saving a bookmark you already have no longer reports it as newly added.
  The desktop selects the row you already have and says so, and fetches no
  favicon for it; `bop add` prints the existing entry and its ID, and takes
  `--json`, which reports `already_exists`.
- The screenshot check now fails when a theme does not actually apply. It
  asked the app to switch themes and ignored the answer, so a capture could
  pass while still showing the previous palette.
- The vector store uses the current LanceDB call for listing tables. The old
  one still works as a fallback for older installs, but it printed a
  deprecation warning on every connection.
- Pinned LanceDB to the versions the tests actually cover. A routine lock
  refresh had already pulled in a newer release that changes how table
  existence is decided, without anything flagging it.
- Translations can now actually load. The app only ever looked for message
  catalogs in a folder that exists in a source checkout, and no build shipped
  that folder, so a finished translation would have had nowhere to load from
  in an installed copy or a release build. Catalogs now resolve from the
  installed package, a packaged build and a checkout alike, and all three
  builds ship them. A translator is still the only thing missing.
- Every dialog that takes over the window can now be closed with Escape and
  starts with the keyboard already inside it. The Trash window, the assistant
  activity window and the rename prompt could be opened and not dismissed
  without a mouse. Escape on the live workflow window asks the running job to
  cancel, the same as its close button, rather than closing over the top of it.
- `bop mcp-status` reports which MCP transport the server would use. If FastMCP
  is installed but cannot be used, the server now says so with a warning naming
  the reason and what the fallback loses, instead of silently starting on the
  raw SDK without automatic tool schemas, tool annotations, or cache hints. A
  FastMCP that is simply not installed is still an ordinary, quiet fallback.
- Refreshing the bookmark table is cheaper on a large library. It used to copy
  the whole library four times per refresh, once more again to filter by
  collection, and re-lowercase every title on every comparison while sorting.
  It now takes one copy and lowercases each title once. Ordering, collection
  filtering and the sidebar counts are unchanged.
- A large library no longer makes the app freeze while the table fills. The
  table builds the first 200 rows and brings in more as you scroll, or when you
  press Show more under the list. The footer still counts every match, sorting
  a column still sorts all of them, and Ctrl+A still selects the whole view.
  The accessible table gains the most, since it used to add rows one by one.
- Refreshing the table while zoomed in keeps the zoomed row height.
- Saving a SQLite library writes only the bookmarks that changed. It used to
  delete and write back every one of them. With 25,000 bookmarks a save takes a
  bit over half as long as it did.
- Restoring a recovery bundle made from a SQLite library opens that library the
  next time you start. It used to come up empty until you set an environment
  variable.
- Titles with accents and other alphabets sort where you'd look for them. `Étude`
  used to land after `Zebra`. The list now follows your system's own sort order,
  or a built-in one that ignores accents and case when the system doesn't have
  one. The first view and a click on the Title header agree now, and so do the
  collection, tag and highlight lists.
- Dates follow your region. A German PC shows `5 Dez 2026` with a 24-hour clock,
  Trash, credentials and reports included. Exported files and backup names keep
  their fixed format.
- Messages with a count can be translated properly now, and they're worded right
  for one item. "Selected 1 bookmarks" and "Cleared tags from 1 bookmarks" are
  gone.
- The import summary no longer says "3 duplicates duplicates skipped", and
  `bop imports rejected --out` no longer says "Wrote 3 rejected 3 rows".
- When a command line import leaves rows behind, the hint it prints now names a
  command that exists, `bop imports rejected`.
- The performance gate can now catch an operation that gets slower than it
  should as the library grows. It held every collection size to the same
  stopwatch limit, so a change that made something scale badly still passed as
  long as it stayed under that limit at the largest size tested. Each measured
  operation now says how it is allowed to grow, and larger sizes are checked
  against what the smallest size actually measured. The duplicate scan is now
  measured too.
- Raised the minimum versions of three dependencies that fixed real problems
  without ever getting a CVE, so the vulnerability audit had nothing to report.
  lxml 6.1.3 stops external entities being parsed by default in a mode that
  promised not to, regex 2026.8.31 fixes four memory-safety bugs including an
  out-of-bounds write while compiling a pattern, and mcp 1.29.1 puts a size
  limit on two more request paths. This app parses bookmark files and compiles
  patterns you can edit, so all three are reachable.
- Importing a browser bookmarks file from the command line now keeps the folder
  each bookmark came from and the tags stored alongside it. The command line and
  the desktop read the file with two different parsers, and only the desktop one
  understood folders and tags, so exporting a library and importing it back
  through `bop import` flattened it without telling you. Both now use the same parser, and
  the URL is only used to guess a collection when the file itself places the
  bookmark outside every folder.
- Bookmarks carrying a pre-1970 date, which real browser exports do, now keep
  that date instead of losing it on Windows.
- The startup dependency check no longer runs when the package is imported, so
  importing the library, or collecting the test suite, cannot terminate the
  process. The check still runs at the desktop launcher, the command line, the
  MCP server, and the packaged executable, with the same missing-import list and
  interpreter-matched repair command.

## [v6.16.0] - 2026-08-22

### Fixed

- Changing your encryption passphrase no longer leaves a copy the old one can
  still open. The pre-rotation backup is written and read back so a failure
  between the two writes is recoverable, then deleted once the new file is
  verified. If rotation does fail, the backup stays and the log says plainly
  that the old passphrase still opens it.
- Libraries written under the two oldest encrypted formats are rewritten under
  the current one the first time you decrypt them. Those formats only signed
  the file's magic bytes, so the version and salt were not covered.
- The Firefox build failed validation. v6.14.0 added the Gecko data collection
  disclosure, which Firefox only reads from version 140 and Firefox for Android
  from 142, while the manifest still claimed 121 as its floor. The pinned
  web-ext was old enough to reject the key outright, so the Firefox gate had
  been failing since the key landed and nothing in the test suite ran it. The
  floors now match the key, Android has its own, the builder refuses a manifest
  that gets this wrong again, and the extension installs into a real Firefox
  with a clean lint. Firefox 121 through 139 are no longer supported.

- A capture that reached the library but failed to write its offline archive
  can now be retried. The first attempt saves the bookmark and then hits the
  storage error, so the row survives; the retry used to collide with that row
  and get "Bookmark already exists", which the extension treats as final, so
  the captured page was thrown away. A retry that carries a snapshot now
  attaches it to the bookmark already there and answers 200. Only a bookmark
  with no offline copy yet qualifies, so a capture can never replace one you
  already have, and the title, tags, and notes on the saved row are left as
  they are. The extension says so rather than reporting a fresh save. A
  duplicate save with no capture is still refused the same way it always was.
  A bookmark whose archive is on disk but whose sidecar is damaged counts as
  having one, so a broken sidecar cannot make a good copy replaceable.

### Changed

- Roughly fifty messages, labels, and help entries were rewritten to drop the
  em dashes the project's writing rule bans. Status lines now read "Done: 12
  processed", the search-syntax help reads "title:react searches the title",
  and the credential scopes read "MCP, read only". Nothing changed except the
  wording.
- Actions you can undo no longer stop to ask first. Deleting highlights,
  deleting an organization rule, applying rules over a conflict, and both
  import paths now just run, and say what they did. The undo behind each one
  is a stack, so a second delete does not throw the first one away, and a
  restore that cannot go through keeps what it was holding rather than losing
  it. A restored rule goes back to its original position, and is refused
  outright if another rule has taken its name in the meantime. Replace or
  merge on a rules import moved out of a popup and into a checkbox, and
  because replacing discards every rule at once, the previous set goes on that
  same undo stack. Every import still ends on the summary with Roll Back. Four
  prompts remain only when sharing domains with a favicon proxy or changing a
  credential in a way that cannot be taken back.

- Everything a person reads now says "1 bookmark" and "5 bookmarks" instead of
  "1 bookmark(s)". v6.15.0 fixed four dialogs; this covers the Tools menu, bulk
  selection toasts, the dashboard badges, the tag editor, Reader View, the
  command line, the undo history, and the recovery workflow. Twenty-eight of
  those messages now carry both wordings into the translation catalogue rather
  than pasting finished English into a translatable slot.

## [v6.15.0] - 2026-08-22

### Added

- Extraction repairs can now be written from the command line instead of by
  hand-editing JSON. `bop repairs add --domain <site> --keep <selector> --drop
  <selector>` saves one, `bop repairs remove --name <name>` deletes it, and
  `bop repairs preview` accepts the same `--keep` and `--drop` arguments so a
  candidate can be judged against a real page before anything is stored.
  README now documents the workflow and the selector rules. The v6.14.0 entry
  described a preview-before-save flow that had no save step; this is it.

### Fixed

- The side panel's Save button no longer sits below the fold. On the Add tab the
  form is taller than the panel, so the button the tab exists for was only
  reachable by scrolling; it is pinned to the bottom now, like the popup.

- Side panel search stops pretending 50 results is the whole answer. It reported
  the size of the first page as the total and offered no way to see the rest;
  it now shows the real count and pages through with Load More. The local API's
  `/search` endpoint takes `limit` and `offset` to match.

- Counts in the interface read properly now. The export dialog said "51
  categorys", and several dialogs showed "(s)" instead of choosing a form, so
  cleanup review, the highlights workspace, organization rules, and reader view
  now say "2 duplicates" and "1 highlight" like everywhere else.

- Tidied the assistant provider descriptions, which repeated the price already
  shown on the badge beside them ("Free tier available, fast · Free") and used
  dashes the rest of the interface avoids.

- The extension said the same thing five ways when the API token was missing.
  There are now two messages, one for saving and one for connecting, used
  consistently by the popup, the side panel, and the options page.

- The export dialog no longer cuts off its own subtitle. Its header was a fixed
  76 pixels tall, so at 125% display scaling the second line of wrapped text
  disappeared behind the format options.

- A CSV export with a very long cell no longer loses the whole file. Python
  refuses a field over 131,072 characters, and exports that put article text in
  a column (Readwise "Document note", Instapaper "Selection") hit that ceiling
  and aborted the import mid-file. The ceiling is raised for every CSV
  importer, and a file that still cannot be read reports what was lost instead
  of raising.

- An Omnivore zip is now checked against the declared size of each metadata
  member before reading it, so a small archive holding a huge compressed member
  is reported rather than loaded into memory.

### Changed

- Hybrid search paging is reachable at last. `bop hybrid` takes `--limit` and
  `--offset`, and the MCP `hybrid_search` tool takes an offset, so long result
  sets can be walked a page at a time. Semantic and full-text candidates now
  scale with the requested page, so a later page no longer quietly falls back
  to keyword-only ranking.

- Removed the cross-encoder re-ranking path and its `enable_reranker` setting.
  No caller ever enabled it, so the setting did nothing, and the code would
  have downloaded a 90 MB model on first use.

- Duplicate detection no longer re-reads the whole library on every save. Each
  lookup used to normalize every stored URL in turn, which on a 50,000 bookmark
  library took about 0.4 seconds and ran twice per save from the extension or
  the MCP server; it is now served from an index and is effectively instant.
  Saving itself is unchanged, so very large libraries are still better off on
  the SQLite backend, which the README now recommends explicitly.

### Fixed

- Every built-in theme now meets the WCAG AA 4.5:1 text floor on the surfaces
  it actually draws on. Muted text over hover and card backgrounds, status and
  link colours over panels, and menu labels over the selection highlight were
  all below the line in eleven of the twelve themes, worst in Solarized Dark,
  whose panel colours had drifted well away from the palette it is named after
  and are now back on it. Colours moved as little as the floor allowed, so each
  theme keeps its character. The primary button also recomputes its label
  colour when hovered or pressed, instead of keeping the resting colour against
  a different background.

- A save that fails because the library itself could not be written now returns
  a retryable error instead of looking like a bad request. The browser
  extension only queues a failed save for retry on 408, 425, 429, and 5xx
  responses, so a full disk or a locked library used to come back as 400 and
  the captured page was dropped from the pending queue. Storage failures now
  answer 503 with `Retry-After`, and the underlying error is written to the log
  instead of being swallowed.

- **Check All Links** in the Tools menu and `bop check` on the command line now
  use the same polite scanner as scheduled scanning. Both used to run their own
  bare request loop that recorded a `429` or `503` as a dead link, so a host
  asking you to slow down showed up as broken in the Dead Links badge, the
  `is:broken` search filter, and the broken quick filter. They now cap requests
  per host, honour `Retry-After`, retry with backoff, and leave a bookmark's
  status alone when a host never gives an answer. The command line reports
  rate-limited links separately from broken ones, and a long scan can still be
  cancelled from the status bar.

## [v6.14.0] - 2026-08-21

### Changed

- Reader highlights now resurface on estimated recall rather than SM-2 card
  scheduling, which suits reading material: a highlight has no answer to grade,
  so it returns when the chance of still remembering it falls to half. Choose
  **Soon**, **Later**, or **Someday** per highlight (7, 14, and 28 day
  half-lives) and up- or down-weight a source to see it more or less often.
  Highlights scheduled by the previous algorithm keep their history and their
  cadence: the old interval seeds the half-life and the old next-review date is
  honoured, so nothing jumps forward or backward on upgrade. The 0-5 review
  API used by the CLI and MCP still works and now stretches or collapses the
  half-life instead of an interval.

### Added

- Hybrid search accepts an offset, so long result sets page without re-ranking
  the whole candidate set on each request. Fusion and reranking both complete
  before paging, so page two continues page one instead of being cut from a
  different ordering. The LanceDB full-text index is now built with stop-word
  removal and ASCII folding (so "cafe" finds "café"), falling back to a plain
  index on builds that predate those options.

- Added declarative extraction repairs for the handful of sites a generic
  extractor reads badly: a forum thread that keeps only the first post, a page
  whose sidebar drowns the body. A repair names the element holding the article
  and the boilerplate to drop, using the same allowlisted selectors the
  structured templates use. It runs on HTML already fetched, so it cannot reach
  a new origin or execute page script, and `bop repairs preview` compares
  default against repaired output before anything is saved. A repair whose
  selector matches nothing, produces almost no text, exceeds its time budget,
  or fails validation leaves the default extraction untouched.

### Changed

- Refreshed locked dependencies: trafilatura 2.2.0 (its extraction overhaul),
  lancedb 0.37.1, cryptography 50.0.0, and mcp 1.29.0 on the pre-2.0
  maintenance line. `lingua-language-detector` now carries a Python marker
  because 2.2 requires Python 3.12 while the verified release lock is built on
  3.11; without it a regenerated lock either fails or silently pins an older
  version. New extraction fixtures pin what representative article, news, docs,
  forum, and stub pages must keep and must drop, so a future extractor bump
  cannot quietly degrade reader view, content search, and embeddings.

### Added

- Added rule suggestions derived from the library itself. The shipped patterns
  cannot know about an employer intranet or a local council site, but the way
  those hosts are already filed says exactly where they belong. Where enough
  bookmarks on one host agree on a category, **Suggest from library** in the
  organization rules dialog (or `bop rules suggest`) proposes a rule, showing
  the supporting bookmarks and any competing categories. Hosts the bundled
  patterns already route, hosts an existing rule already covers, and
  placeholder categories such as Imported or Uncategorized are all left out.
  Nothing is applied until the usual preview and apply steps run.

- Made dead-link scanning polite so large libraries stop producing false
  positives. Requests to one host are capped (two at a time by default) while
  separate hosts still run in parallel, `429` and `503` responses honour
  `Retry-After` or an exponential backoff before a bounded retry, and a host
  that never answers is recorded as rate limited rather than dead. Verdicts are
  cached with an optional TTL so a rescan skips links already checked, and a
  rate-limited result is never cached.

- Added an Omnivore importer for the export archive as downloaded: a zip, an
  unpacked folder, or a single `metadata_*.json` file. Entries are merged
  across every metadata batch with repeated URLs collapsed, labels become tags,
  and archived items land outside the Read Later queue.

- Added a CSV importer that works with any export carrying a URL column.
  Headers are matched case-insensitively against known aliases, so Markwise
  (`Title,URL,Main Category,Sub Category,Added At`), start.me, and Pinboard CSV
  import without configuration, and `bop import-csv --show-columns` prints the
  detected mapping. Unusual headers can be mapped explicitly with repeatable
  `--map field=column` arguments, and rows without a URL are reported as import
  losses rather than dropped silently.

- Added folder import for the way migrations actually arrive: point the Import
  Center (or `bop import <directory>`) at a folder of accumulated exports and
  every file is hashed, byte-identical copies are skipped, each surviving file
  gets its own importer by extension and content sniff, and entries are merged
  across files on the canonical URL keeping the newest date and the longest
  title. A preview reports files, formats, merged entries, and field conflicts
  before anything is written, `--dry-run` stops after the preview, and the
  whole batch commits through one durable session with a single rollback
  safepoint. Netscape HTML, Firefox backups, JSON exports, CSV exports, plain
  URL lists, and OPML are recognized.

- Bounded AI tag suggestions so a library cannot fill with single-use tags. A
  new **Tag vocabulary** setting chooses between using only tags already in the
  library, preferring existing tags (default), or letting the model invent
  freely, and a **Max tags per bookmark** setting caps every suggestion between
  1 and 5 (default 3). Suggestions are normalized through the tag linter, so
  separators and canonical aliases collapse instead of creating near-duplicates.
  Pages that cannot carry topical tags (HTTP error pages, login walls, CAPTCHA
  interstitials, and cookie consent walls) are detected from the title or
  extracted text and skipped before any model call, recording the reason in the
  job ledger.

### Fixed

- Fixed the first import into a library that has never been saved. The rollback
  safepoint could not be created because no library file existed yet, so the
  durable import session refused every import with "a rollback safepoint could
  not be created", which is exactly the first-run migration case. The session now
  persists the empty library first so the safepoint is a real restore target,
  and still refuses the import when a populated library cannot be snapshotted.

- Declared Mozilla's data collection consent categories in the Firefox
  extension manifest: `bookmarksInfo` is required because every save transmits
  URL, title, tags, and notes to the local API, and `websiteContent` is
  optional because page content is only sent when snapshot capture is ticked on
  an individual save. The extension build now refuses a manifest that omits the
  declaration, combines `none` with a data type, marks
  `technicalAndInteraction` as required, or names an unknown category.

## [v6.13.0] - 2026-08-21

### Added

- Added 276 curated domain categorization patterns (7,550 -> 7,826) sourced
  from a large-scale real-world organization pass over 131,005 bookmark
  entries spanning 89 browser exports: MSP/RMM platforms, medical imaging and
  DICOM vendors, broadcast production gear, ad-block filter lists, Android
  ROM/modding resources, private trackers and media-downloader tools, Reddit
  archive utilities, hurricane tracking, 3D printing, retro emulation, and
  Discord ecosystem services; raised the release-manifest pattern floor to
  7,800.
- Added a shared AI operation contract with Stop propagation through desktop
  workflows, provider retries, streaming clients, caches, and job history;
  operations now enforce bounded attempts, elapsed time, input/output size,
  resource cleanup, distinct cancellation outcomes, and partial-result safety.
- Added lifecycle-managed scheduled snapshots with persisted enable/interval
  settings, restart recovery, pause/shutdown cancellation, overlapping-pass
  coalescing, and bounded retry backoff with visible failure metadata.
- Added explicit extension category defaults and debounced Side Panel search
  states with live loading, result-count, no-match, and error announcements;
  capture payloads now normalize blank categories at the shared boundary.
- Added parser-derived Bash, Zsh, and Fish completion generation with a
  deterministic `--check` drift gate covering all 64 CLI commands, options,
  choices, and path-valued arguments.
- Added an explicit, opt-in YouTube transcript workflow across the desktop
  bookmark actions, CLI, and MCP: language selection, bounded and atomic
  language-specific artifacts, provenance metadata, searchable/rebuildable
  derived text, removal, durable job history, and classified retryable failures.
- Added durable Reader View progress with an atomic sidecar, source digest and
  bounded quote anchors for re-anchoring after content changes; explicit
  Unread/In progress/Finished states, reset, optimistic stale-write protection,
  restart hydration, sidebar/search/smart-collection filters, and a compact
  accessible reader control are now available.
- Added deterministic, case-insensitive tag autocomplete to desktop bookmark and
  bulk editors plus the browser extension popup and side panel, with ranked
  suggestions, duplicate-safe arbitrary input, keyboard/mouse/paste support,
  non-ASCII handling, and live selection announcements.
- Replaced the monolithic performance gate with deterministic bulk fixtures,
  named cold/warm and core-operation cases at 100/1,000/5,000 bookmarks,
  per-case worker watchdogs, a 60-second total budget, and JSON reports.
- Added an isolated release builder that installs the verified Python 3.11/Windows lock, pins the packaging toolchain, embeds commit/lock/profile identity plus a CycloneDX SBOM, and runs the frozen artifact contract before publishing.
- Added a headless `--release-contract` executable probe covering bundled category data, declared runtime capabilities, dependency versions, lock integrity, and SBOM parity.
- Added deterministic Chromium ZIP and Firefox XPI extension builds with shared-manifest parity checks, Firefox `sidebar_action`/background-page support, web-ext lint, and a clean-profile temporary-install smoke.
- Added one deduplicated extension save journal for popup, side-panel, selection, context-menu, and Reading List captures, with failure details, JSON export, confirmed clearing, and one-step clear recovery.
- Added an Access Credentials workspace for named MCP, REST, and browser-extension credentials with purpose presets, optional expiry, one-time secret display, truncated fingerprints, per-client rotation/revocation, and a bounded success/denial audit.
- Added a redacted per-bookmark processing timeline that joins capture jobs,
  snapshot history/failures, extracted artifacts, transcripts, and embeddings;
  the Focus inspector now exposes bounded retry/remove actions, while support
  diagnostics report aggregate processing health without bookmark content.
- Added a collection-wide highlights workspace with metadata-only filtering and
  pagination, bookmark/review/anchor facets, batch export, safe delete/undo,
  anchored Reader View opening, and shared CLI/MCP query adapters.
- Added versioned, allowlisted organization rules with deterministic previews,
  conflict reporting, atomic batch apply, exact undo, desktop/CLI workflows,
  SmartTagManager migration, and portable import/export.

### Changed

- Made documented package and extension entry points hermetic from a clean
  checkout shell; literal README command checks now run without `PYTHONPATH`,
  and browser, Firefox, visual, and release smokes report named phases with
  bounded per-phase/total watchdogs, child cleanup, and failure artifacts.
- Unified the virtual and native bookmark tables behind typed, deterministic
  source-value sorting that survives data and theme refreshes; replaced
  unexplained initial/star cells with named Site/Pinned columns, added
  inspectable row/selection/sort/state/action semantics, and provided Enter,
  Space, and Shift+F10 keyboard parity.
- Hardened the shared bookmark-table contract against duplicate IDs, phantom
  cells, blank headers, and stale focus state; live accessibility and visual
  smokes now inspect native Treeview headings and Site cells as well as the
  virtual adapter.
- Turned the visual smoke matrix into a defect gate for graph label bounds and
  keyboard help, reserved editor/About footers, themed combobox fields, and
  fully visible extension helper text across supported desktop themes and
  viewports.
- Made local API deadline cleanup deterministic on Windows by using an
  unbuffered request reader, closing expired sockets, and releasing admission
  leases idempotently when a timed-out handler is still unwinding.
- Versioned semantic indexes and collection-answer caches by embedder/model
  revision, vector dimension, chunker contract, normalized source digest, AI
  configuration, and generation; incompatible, legacy, or source-stale rows
  now fail closed with content-free rebuild diagnostics.
- Replaced permissive advanced-search token handling with one explicit
  OR-of-AND AST and positional diagnostics across desktop, CLI, REST, and MCP;
  malformed filters now fail closed, saved slash-regex queries migrate to the
  explicit `regex:` prefix, and regex evaluation has hard length and time
  budgets.
- Routed application preferences through one versioned, checksummed settings
  store with legacy migration, unknown-key preservation, bounded optimistic
  retries, disjoint-write merging, and deterministic same-key conflict errors;
  theme, density, accessibility, privacy, scheduler, reranker, and screenshot
  consumers no longer perform independent file read-modify-write cycles.
- Versioned reader-highlight anchors now combine source digests, exact quotes,
  and bounded context: unchanged content keeps its offsets, uniquely moved
  passages re-anchor deterministically, ambiguous or missing passages surface
  as visible orphans, and desktop/MCP repair preserves notes, tags, and review
  history.
- Made offline snapshots content-aware and transactional: final MIME plus byte
  signatures select bundled HTML or byte-exact PDF/raster storage, unsupported
  content leaves no artifact, and a versioned SHA-256 manifest now drives
  history, recovery, export, reader guidance, and verified local opening.
- Made site icons private by default: fresh profiles perform no favicon egress or display, enabled fetching tries cache/same-origin paths first, Google/DuckDuckGo fallback requires named consent with domain-sharing disclosure, and disabling the preference cancels queued work.
- Replaced unpinned Ollama setup with an explicitly confirmed, cancellable `v0.32.5` install contract: allowlisted HTTPS redirects, bounded downloads, SHA-256 verification before Windows execution, fail-closed cleanup, and verify-before-install guidance for macOS/Linux.
- Reworked the desktop library toward the v6.14 focus-workspace design target: a laptop-safe command bar, clearer My Library/Inbox navigation, two-line sortable bookmark rows with direct favorite controls, a contextual Focus inspector with one state-aware next action, an on-demand assistant, and Ctrl+K search focus.
- Declared the maintained BSD-3-Clause `lz4` runtime dependency for Firefox JSONLZ4 imports and made PyInstaller collect all release-profile modules, binaries, data, and metadata explicitly.
- Made recovery-bundle dry runs report exact-state mutations and made apply stage, checkpoint, transactionally replace, and reopen one declared JSON or SQLite backend while removing stale managed files.
- Unified API-token, AI-config, and MCP-verifier persistence behind fail-closed atomic owner-only writes that preserve prior credentials when Windows ACL hardening is unavailable or fails.
- Made cleanup-review Apply single-use and pre-disabled, with explicit safe-retry outcomes and first-safepoint retention until restore or a newly opened maintenance workflow.
- Routed generic files, explicitly selected browser profiles, Firefox backups, Zotero, and service imports through one preflighted durable session with multi-file identity, parse-loss/field-fidelity reporting, cancellation, resume/retry, rollback, and startup recovery.
- Made retryable extension saves survive API outages across every capture surface; reconnect retries retain remaining failures and resolve each queued URL exactly once.
- Enforced the documented 1280x720 desktop contract with a collapsing right rail, exact realized-size and overflow gates, 125% scaling coverage, and screen-fitted Graph View geometry.
- Made custom rows, citations, emoji choices, and recovery lists keyboard-operable with named focus targets and focus restoration, while replacing global wheel hooks with scoped Windows/macOS/Linux scrolling across canvas-based dialogs.
- Made dependency setup cancellation terminate the active pip process, prevent subsequent packages from starting, keep the dialog visible through terminal cancellation, and report packages changed before cancellation.
- Made localization coverage executable: desktop UI literals and named/plural placeholders now fail a local gate when they bypass gettext, while extension HTML/JavaScript copy, catalog keys, and Chrome substitutions are audited together.
- Extended localization coverage through desktop status, toast, count, and widget-text sinks; contextual/plural POT entries, Firefox manifest keys, HTML title/attribute markers, extension runtime messages, pseudo-locale expansion, and humanized missing-key fallbacks are now covered by the contract tests.
- Added one-step reader-highlight deletion recovery with a focusable Undo action, Ctrl/Cmd+Z, and exact persisted restoration of the highlight identity, range, color, note, and review metadata.
- Made bookmark batches and mutable sidecar managers transactional: failed saves, conflicts, and nested batch exceptions restore committed memory/revisions, while bookmark IDs can no longer be changed through update calls.
- Routed worker completion and progress through one teardown-safe Tk event dispatcher; shutdown cancels polling and discards late callbacks without worker-thread Tcl/Tk calls.
- Standardized all CLI commands on automation-safe success, operational, usage, and interruption exit codes; diagnostics now use stderr and recovery-key decryption publishes atomically.
- Made extension Options pair entered credentials before persistence and restore the prior port, category, and vault token if authentication, pairing, network, or storage fails.
- Consolidated feed redirects onto bounded egress, resolved relative entries through XML Base, Content-Location, and the final response URL, and rejected unsafe or identity-changing registry updates.
- Bounded embedding chunks to validated integer size/overlap parameters, exact source offsets, monotonic forward progress, and a hard caller-declared character ceiling.
- Validated smart-collection creation and updates, quarantined malformed saved rules with CLI diagnostics, made date comparisons UTC-deterministic, and restricted domains to exact hosts and subdomains.
- Synced the executable product contract to the five new focused CLI, extension, feed, embedding, and smart-collection test suites.

### Security

- Replaced single-purpose bearer checks with owner-private, salted credential
  verifiers and audience-specific least-privilege scopes; existing MCP and local
  API credentials migrate without privilege expansion, failed uses are audited
  without attempted secrets, and authorization fails closed when audit
  persistence or credential recovery is unavailable.
- Added one bounded, JSON-encoded untrusted-evidence boundary for retrieved page
  text across collection chat and both summarizers; out-of-scope chunks,
  uncited claims, unknown citation IDs, and unsafe pre-validation stream events
  now fail closed, including explicit empty collection scopes.
- Replaced free-form diagnostic export with an allowlisted, preview-before-save
  support bundle that excludes bookmark content, local paths, usernames, URL
  details, credentials, and raw log messages; hostname retention is explicit.
- Stripped authorization, proxy-authorization, and cookie headers case-insensitively whenever a validated redirect changes scheme, host, or effective port, including HTTPS downgrades.

## [v6.12.0] - 2026-07-12

Portable capture, migration, and product-contract release.

### Added

- Added optional bounded same-origin CSS, image, and font inlining for authenticated extension captures with omission diagnostics and inert offline output.
- Added a real persistent headless Chromium MV3 smoke covering pairing, permissions, context menus, Side Panel, Reading List, IndexedDB credentials, offline retry, capture, and service-worker restart.
- Added durable resumable import sessions with source digests, per-row checkpoints, retries, cancellation, revision-guarded rollback, and CLI/API/desktop diagnostics.
- Added immutable snapshot versions with status/redirect/digest provenance, retention, content/metadata change reports, detail-panel visibility, MCP listing, and portable recovery.
- Added desktop pseudo-LTR/pseudo-RTL localization gates and MV3 `chrome.i18n` catalogs with active document language/direction.
- Added a checksum-bound release manifest that derives module ownership and product counts and states truthful lock compatibility exclusions.

### Changed

- Replaced mislabeled plain-HTML `.mhtml` output with bounded RFC 2557 multipart archives that embed referenced CSS, images, fonts, imports, and `srcset` resources while removing active navigation/content.
- Enforced WCAG contrast requirements for created, imported, and persisted custom themes with ratio previews, rejection reasons, and safe built-in fallback.
- Included `themedetect` in the aggregate `all` extra and made local package checks fail on lock, extras, ownership, or product-claim drift.
- Hardened overload responses on Windows by boundedly draining queued request bytes before returning HTTP 503 and half-closing the socket.

## [v6.11.3] - 2026-07-12

Concurrent recovery and accessible-dialog release.

### Added

- Added a bounded eight-worker loopback API with admission control, request deadlines, exact body limits, disconnect-safe responses, and an unauthenticated health endpoint.
- Added background restore and salvage workflows with visible terminal validation, verified rollback safepoints, and restart-durable category-delete recovery.
- Added screen-aware dialog geometry and offscreen 1280x720 regression coverage for the bookmark editor, About, and dependency setup surfaces.

### Changed

- Made AI-search and AI-tag actions keyboard-operable semantic controls with visible focus and announced state.
- Hardened JSON-to-SQLite migration with source-version rejection, verified safepoints, staged activation, canonical source/destination equivalence checks, and source revalidation under lock.

## [v6.11.2] - 2026-07-12

Shared trust-boundary release.

### Added

- Added a checksummed, revisioned atomic-document store with backups, corrupt-source quarantine, verified recovery, ordered migration, and cross-process locking for annotations, flows, feeds, smart collections, and job records.
- Added authenticated browser-extension origin pairing, explicit replacement for reinstalled extension IDs, owner-private registry recovery, and fail-closed CORS enforcement.
- Added one bounded public-resource egress client with DNS-pinned connections, Host/TLS-SNI preservation, per-hop redirect validation, deadlines, byte ceilings, and cross-origin credential stripping.

### Security

- Replaced plaintext MCP bearer-token keys with one-time tokens backed by salted verifier records, owner-only permissions, corruption lockout, transparent legacy migration, and cross-process revocation.

## [v6.11.1] - 2026-07-12

Integrity and packaged-runtime safety release.

### Fixed

- Upgraded Pillow to 12.3.0 and hardened favicon decoding with byte, pixel, and format validation for untrusted image payloads.
- Made SQLite integrity, schema, metadata, and row failures enter write-locked recovery mode with damaged-source preservation, verified backup restore, and explicit salvage.
- Prevented frozen executables from relaunching themselves through runtime `pip`, added deterministic repair guidance, and installed an early multiprocessing runtime hook.
- Replaced the dashboard's incomplete exception fallback with a typed safe-default view model and visible degraded-data state.

## [v6.11.0] - 2026-07-12

Portable research workflows and local observability release.

### Added

- Added opt-in browser-origin snapshots for signed-in pages: the extension sends bounded sanitized DOM without cookies, and the authenticated API re-sanitizes, applies CSP/disclosure metadata, and stores atomically.
- Added template-driven Markdown/CSV/JSON reader-annotation export with stable source fragments, review fields, safe data-only templates, and deterministic changed-since mode.
- Added dry-run migration fidelity reports and reversible/idempotent apply for Linkwarden, Karakeep, Raindrop, and Readwise exports.
- Added a bounded local capture/index job ledger with redacted errors, retry/clear/filter CLI controls, aggregate dashboard health, and no telemetry or page-content persistence.
- Added a standard `pylock.toml`, executable dependency/product-count audit, and locked vulnerability audit; release extras now derive from `pyproject.toml`.
- Added Argon2id v3/v4 encrypted-store envelopes with authenticated bounded parameters, verified backup rotation, legacy PBKDF2 reads, and recovery-key continuity.

### Changed

- Consolidated extension CSS and shared runtime/storage helpers while preserving the background-owned credential vault.
- Standardized primary dialog headers on `DesignTokens.HEADER_HEIGHT`.
- Applied explicit embedding model names to model2vec and sentence-transformers fallbacks.
- Replaced the stdlib RSS fallback's incomplete declaration stripping with fail-closed DTD/entity rejection.

### Security

- Removed the optional `tufup` release extra because its latest version pins vulnerable `tuf 4.0.*` on Windows; updater code remains dormant until upstream supports the fixed TUF release.

## [v6.10.2] - 2026-07-12

Concurrent-storage, portable recovery, and accessibility release.

### Added

- Added persisted JSON/SQLite revisions, cross-process writer coordination, stale-write conflict handling, and lifecycle-managed file watching so independent GUI/API/MCP managers do not silently lose updates.
- Added explicit, idempotent JSON/SQLite schema migrations with verified pre-migration safepoints and read-only guards for unknown future versions.
- Added checksummed full-library recovery bundles with safe-path validation, non-mutating dry-run restore, rollback bundles, portable snapshot/extraction paths, and CLI create/validate/restore commands.
- Added a persistent native `ttk.Treeview` bookmark-table mode for assistive technologies, including semantic headings, selection, and sorting behavior.

### Security

- Moved the browser-extension bearer token from content-accessible local storage into a background-owned IndexedDB vault, restricted Chromium local storage to trusted contexts, and rejected untrusted credential messages.

### Changed

- Added responsive right-rail collapse and desktop action-bound checks across 1280×720, 1540×980, and 1920×1080 in both shipped themes.

## [v6.10.1] - 2026-07-12

Trust, recovery, and runtime reliability release.

### Fixed

- Enforced bearer scopes plus Host/Origin validation across FastMCP HTTP catalogs, resources, prompts, and tool calls so HTTP and raw MCP transports share one authorization policy.
- Applied one fail-closed egress policy to snapshot redirects and subresources, with request, redirect, time, and byte caps; external snapshot executables now require explicit unsafe opt-in.
- Added corrupt-library recovery mode that preserves the damaged source and live memory, blocks writes, validates restores, and provides explicit salvage with source archival.
- Made SQLite replacement saves validate every row before deletion, own their transaction explicitly, reject duplicate IDs, verify persisted counts, and roll back atomically.
- Replaced process-global `SIGALRM` regex guards with concurrent per-call timeouts and reduced statistics generation to one bookmark snapshot.

### Changed

- Added keyboard node traversal and activation to graph view and cross-platform wheel handling for scrollable frames.

## [v6.10.0] - 2026-07-09

Premium workspace redesign and interaction-quality release.

### Changed

- Rebuilt the desktop first-run workspace with a guided library hero, import and single-link actions, practical Capture/Organize/Rediscover cards, and an intentional recent-activity empty state.
- Replaced the empty right-rail signal feed with a compact collection pulse, mutually exclusive health signals, trustworthy zero-state metrics, and a state-aware next best action.
- Refined the assistant rail with a visible send action, reusable prompt starters, keyboard-accessible clearing, and a compact conversation state.
- Added local-first trust copy to the application brand, an accessible Collections action, larger primary targets, and responsive search sizing.
- Made live theme changes repaint the full shell while preserving filters, selection, scroll position, search, and assistant conversation state; Windows title bars now follow light and dark themes.
- Raised muted-copy contrast to WCAG AA across every built-in theme and added regression coverage for palette contrast and semantic secondary accents.
- Reworked desktop visual verification to capture offscreen, non-activating HWNDs directly, including transient dialogs, so QA no longer steals focus or captures occluding windows.
- Aligned the browser extension with Studio Dark tokens, reduced-motion preferences, clearer unavailable/loading/recovery states, valid list semantics, and a focused options layout.
- Fixed the custom-theme dark/light choice, disabled-button tab stops, focus-triggered tooltips, keypad activation, and icon preservation when button labels change.

## [v6.9.0] - 2026-06-30

Deep engineering and product-quality audit pass.

### Fixed

- Fixed file watcher reloading its own saves, silently discarding concurrent in-memory edits.
- Fixed SM-2 spaced repetition ease factor incorrectly penalized on failed recalls (quality < 3), causing accelerating review intervals.
- Fixed HTML snapshot sanitizer bypass for unquoted event handlers (`onload=alert(1)`) and `javascript:` URIs.
- Fixed MCP `t_get_extracted_text` reading arbitrary file paths outside the data directory (path confinement).
- Fixed CLI `encrypt` command file descriptor leak and broken error cleanup on write failure.
- Fixed launcher silently discarding CLI exit codes (always returned 0).
- Fixed cross-encoder model initialization race condition with double-checked locking.
- Fixed LanceDB FTS search O(n^2) list membership check (now uses a set).
- Fixed `FlowManager.project_onto` iterating dict without lock (RuntimeError on concurrent mutation).
- Fixed `SmartCollectionManager._save()` file write outside lock (race on concurrent create/delete).
- Fixed `FeedRegistry._save()` file write outside lock; `list_feeds`/`get` now lock-protected.
- Fixed `BookmarkManager.fetch_metadata_for_bookmark`, `check_wayback`, and `save_to_wayback` reading without lock.
- Fixed 10 vacuous test assertions in `test_cli.py` that passed regardless of actual output.
- Fixed stale "v4" string in HTML bookmark export (now uses `APP_VERSION`).
- Fixed `DashboardPanel` crashing on statistics error (now catches and shows empty state).
- Made `cli.py` `import requests` lazy so the CLI works without the optional dependency.
- Removed dead `_parse_position` function from digest service.
- Removed dead `ModernButton._on_click` and `TagEditor._on_key` methods.
- Removed unused `get_theme()` calls in `EnhancedProgressBar` and `DragDropImportArea`.

### Changed

- Graph view node colors now adapt to the active theme (were hardcoded hex).
- Primary/Success/Danger button foreground now uses `readable_text_on()` (was hardcoded `#ffffff`).
- Theme preview canvas button text now uses `readable_text_on()` for contrast.
- Search highlighter now derives colors from the active theme (was hardcoded yellow/black).
- Privacy banner accent now uses the active theme's primary accent.
- Added `<Escape>`-to-close on `AnalyticsDashboard` and `ThemeSelectorDialog`.

## [v6.8.5] - 2026-06-28

### Added

- Added a local visual regression smoke gate that captures desktop and browser-extension surfaces, then fails on blank, missing-text, console-error, or horizontal-overflow regressions.
- Added local accessibility contract checks for extension labels/status/tab semantics and Tk keyboard-focus activation helpers.
- Added a local `pip-audit` vulnerability wrapper with explicit suppression metadata and regression tests.
- Added a local release artifact smoke helper that executes the built distributable and verifies version output before publishing.
- Added behavioral extension-to-local-API round-trip tests for popup, side-panel, Reading List, and context-menu save payloads.
- Synced distribution documentation to local-only build/release commands and added a drift test for removed workflow references.
- Added `/bookmarks` REST pagination and filter parity for tag, read-later, pinned, offset, and deterministic list responses, plus side-panel load-more behavior.
- Added an extension pending-save queue for failed context-menu quick saves, with popup/side-panel pending counts plus Retry and Clear actions.
- Added a packaging regression check that prevents empty placeholder UI modules, no-op visual-mode hotkeys, and unshipped tray dependency claims from returning.
- Added a guided Import Center with source-specific cards for Chrome, Firefox, Edge, Safari, Pocket, Arc, Raindrop, Readwise-compatible CSV, and Chrome Reading List migration.
- Added a reusable cleanup review dialog for URL duplicates, smart duplicate groups, and tag-lint suggestions with selectable groups, Apply, Skip, safepoint creation, and Restore controls.
- Added a dedicated desktop Read Later Queue with open-next, open-selected, reorder, mark-done, remove, and empty-state handling.
- Added persisted snapshot backend failure reports with per-backend diagnostics, retry eligibility, dashboard visibility, and Tools-menu Retry/Clear actions.
- Added Firefox bookmark-backup JSON/JSONLZ4 import with nested folder categories, tag-folder preservation, invalid URL skip counts, GUI Import Center routing, and CLI support.
- Added MCP reader-highlight and SM-2 review tools/resources for listing highlights, listing due reviews, exporting highlight Markdown, updating highlight notes, and recording review quality with read-only/read-write auth separation.
- Added safe site-specific structured extraction templates with built-in GitHub/docs/paper/video/store patterns, optional JSON/YAML custom templates, ingest persistence, CLI display, detail-panel display, and Markdown/Obsidian export rendering.

### Changed

- Removed dead UI placeholder modules and the bound no-op Vim `v` command; installer, package, and diagnostics surfaces no longer advertise tray integration without a shipped tray workflow.
- Fixed `reader due` and `reader review` CLI parser choices so the existing SM-2 review commands are reachable.
- Import entry points now route through the guided center first, with accepted file types, privacy notes, duplicate policy, import summaries, and next actions shown in the desktop flow.
- Duplicate and tag-lint cleanup no longer drops users into report-only or CLI-handoff flows; successful GUI scans can be reviewed and applied in place.

### Fixed

- Required the local API bearer token for OPDS 1.2 and OPDS 2.0 catalog endpoints, matching the other bookmark-data read endpoints.
- Added regression coverage for unauthorized and authorized OPDS catalog access.
- Drained unauthenticated POST request bodies before returning 401 JSON so local API clients receive stable error responses on Windows.

## [v6.8.4] - 2026-06-27

Trust and metadata repair pass.

### Fixed

- Preserved `read_later` from extension and local API saves, including ordered queue positions for new read-later bookmarks.
- Added API and extension contract coverage for popup saves, side-panel saves, Chrome Reading List imports, context-menu quick saves, auth failures, duplicate handling, and field preservation.
- Refreshed README, working notes, and MCP tool metadata to match the live 56 CLI commands, 452 collected tests, 48 categories, 7,550 rules, keyring-first secret storage, and optional tray availability.
- Replaced blocking maintenance confirmations/results with immediate toast/status/report flows, automatic safepoints, and a Tools-menu restore command for bulk cleanup changes.
- Added in-dialog restore for category deletion so the category manager can delete immediately without a confirmation modal.
- Added About/System diagnostics actions for opening logs, copying a redacted diagnostics summary, and exporting a redacted support bundle without bookmark contents or secrets.
- Regenerated the gettext template and added a local `python -m bookmark_organizer_pro.i18n --check` plus pytest freshness gate so source-string drift fails locally.
- Added an early `main.py --version` exit path and entry-point `freeze_support()` so packaged artifact smoke checks do not start the GUI.
- Documented and collected the `jaraco.text` packaging helper required by PyInstaller's `pkg_resources` runtime hook.
- Stopped `run_with_timeout()` from retaining executor resources after timeout and hardened its regression test against scheduler noise.

## [v6.8.3] - 2026-06-26

Secondary premium-polish pass for dialogs and assistant workflows.

### Changed: UX/UI polish

- Refined Assistant Settings with clearer product language, stronger section hierarchy, and consistent provider/save/test actions.
- Brought reader highlights, graph view, dependency setup, export, assistant activity, category/context menus, and live workflow feedback closer to the shared desktop component language.
- Replaced several raw Tk buttons and decorative emoji/status glyphs with shared ModernButton controls and text-first labels.
- Simplified assistant undo into immediate action plus toast/status feedback, matching the app's no-blocking-confirmation interaction rule.
- Updated README screenshot metadata/version copy for v6.8.3.

## [v6.8.2] - 2026-06-26

Premium-polish pass for the desktop workspace and browser extension.

### Changed: UX/UI polish

- Reworked the default Studio Dark palette so OS dark-mode auto-detection opens a true dark workspace with neutral surfaces, crisp contrast, and mint action accents.
- Tightened shared ttk and custom control states: stronger focus rings, clearer disabled states, calmer hover/selection behavior, and more consistent button/input treatment.
- Refined the main shell, sidebars, selection bar, chat panel, empty states, toasts, bookmark editor, analytics, theme dialogs, category management, quick-add/detail/tag/filter workflows, and About dialog with text-first labels, cleaner hierarchy, and less decorative visual noise.
- Added inline URL validation to the bookmark editor and improved first-run/chat/filtered-empty copy for clearer guidance.
- Brought the MV3 popup, options page, and side panel onto the same Studio visual language with improved status panels, focus states, action hierarchy, empty states, and save/connection feedback.

## [v6.8.0] - 2026-06-08

Default-category expansion, AI-learning loop, and a robustness/security hardening pass.

### Added: Categories & defaults

- **5 new built-in categories** with curated, de-duplicated domain sets and icons:
  Music & Audio, Communication, Cryptocurrency, Maps & Navigation, and
  Books & Literature. 98 previously mis-bucketed sites were relocated into them
  (e.g. all music out of Entertainment, all crypto out of Finance, chat/email
  tools out of Forums/SysAdmin/Social Media) plus 61 new domains. Now 48
  categories / 6,232 domain rules, with the invariant that no domain rule
  appears in two categories.
- **AI-learning loop:** the AI audit log now records the local default-pattern
  prediction next to each AI categorization, and `bop ai-audit learn-defaults`
  mines concrete default improvements (add/fix/confirm) with category-
  concentration weighting and a suspect-case guard that flags search-engine/
  portal artifacts (so e.g. `yandex.com -> Adult Content` isn't auto-applied).
- Verified default corrections derived from a real run (e.g. `frontier.com`
  News->Technology, `gab.com` Forums->Social Media, `themeforest.net`
  Media Production->Design).

### Added: Reliability & UX

- Reusable `LiveWorkflowDialog` with a bounded, drip-revealed activity feed for
  AI categorize/tag/summary runs (memory-safe on very large jobs).
- AI clients gain per-request timeouts and retry/backoff; OpenAI/Groq/DeepSeek
  share one implementation; clearer "model not found" guidance.
- New CI workflow (tests on 3.10-3.13 + ruff) and a focused lint config.

### Fixed: Robustness & security

- Thread-safety in the bookmark store (snapshot-under-lock reads, locked
  merge/empty-trash + dedup), `CategoryManager` lock, SQLite skip-and-log on a
  bad row.
- SSRF IP hardening (IPv4-mapped/NAT64); refuse unsafe XML parsing fallback;
  strip XML-illegal control chars in exporters; constant-time MCP token compare;
  Windows ACL on the AI config file.
- CLI exit codes + stderr errors + delete confirmation; pattern-engine ReDoS
  input cap; teardown/`after()` guards; ScrollableFrame mouse-wheel binding
  leak fixed; `default_categories` moved to a JSON asset.

## [v6.7.0] - 2026-06-08

AI-in-build and bookmark-list interaction release.

### Fixed: AI

- **DeepSeek / OpenAI-compatible providers work in the packaged executable.**
  The `openai` SDK is lazy-imported at runtime via `ensure_package`, which
  PyInstaller could not detect, so the Windows build raised
  `Required package 'openai' is not installed.` for DeepSeek categorization.
  Added `openai` (and its `resources`/`types`/`_streaming` submodules) to the
  PyInstaller hidden imports so the bundled `.exe` can categorize, tag, and
  summarize with DeepSeek out of the box.

### Fixed: Bookmark list (tksheet backend)

- **Row selection is actionable again.** A single click creates a tksheet
  *cell* selection, but `_sync_selection_from_sheet` only read fully-selected
  *rows*, so toolbar/right-click actions saw an empty selection. Now syncs via
  `get_selected_rows(get_cells_as_rows=True)` with a `get_currently_selected`
  fallback, and a button-release safety net.
- **Right-click context menu restored.** Mouse bindings (`<Button-3>`,
  `<Double-1>`, etc.) are now routed to tksheet's internal table canvas (`MT`)
  instead of the outer frame, and `identify_row` resolves rows through
  `MT.identify_row`. Header clicks are routed separately to drive column sort.
- **Selection highlight no longer masked.** Decorative `oddrow`/`evenrow`
  zebra tags are excluded from per-row highlighting so the selection color is
  visible.

### Changed: Packaging / privacy

- Verified the release executable contains no API keys and none of the user's
  bookmark data (all user data lives in `~/.bookmark_organizer/`, outside the
  bundle). Removed a stale local Nuitka smoke-build artifact that had captured
  environment variables; it was gitignored and never committed.

## [v6.6.30] - 2026-06-06

MCP HTTP compatibility release.

### Changed: MCP (R-15/R-58 hardening)

- **Optional mirrored headers**: Streamable HTTP requests no longer require
  `Mcp-Method` and `Mcp-Name` headers, matching standard MCP clients.
- **Validation preserved**: when mirrored headers are present, they still must
  match the JSON-RPC method and tool/resource/prompt name.

### Tests

- Added middleware coverage proving missing mirrored headers replay to the
  downstream MCP app, while existing mismatched-header rejection remains intact.

## [v6.6.29] - 2026-06-06

MCP stdio contract smoke release.

### Added: MCP (R-15 partial)

- **Subprocess stdio smoke**: added a real MCP stdio client test that launches
  the server with `python -m bookmark_organizer_pro.mcp_server`.
- **Contract validation**: the stdio smoke initializes `ClientSession`, lists
  tools, and verifies `chat_with_collection_stream` stream contract metadata.

### Tests

- Extended MCP runtime coverage from in-process FastMCP to subprocess stdio
  metadata validation.

## [v6.6.28] - 2026-06-06

MCP stream contract release.

### Added: MCP (R-15 partial)

- **Stream contract marker**: added `CHAT_STREAM_CONTRACT_VERSION` and
  `CHAT_STREAM_EVENT_TYPES` for the `chat_with_collection_stream` payload.
- **Tool metadata**: raw MCP and FastMCP tool catalogs now expose the stream
  contract version and event types under Bookmark Organizer metadata keys.
- **Client validation**: FastMCP client smoke coverage now verifies the final
  stream payload carries the same contract marker.

### Tests

- Extended MCP streaming/runtime tests for raw payloads, raw tool metadata,
  FastMCP tool metadata, and FastMCP client responses.

## [v6.6.27] - 2026-06-06

Updater apply plan release.

### Added: Distribution (R-41 partial)

- **Apply plan model**: added `UpdateManager.build_apply_plan()` and
  `UpdateApplyPlan` for non-mutating install/rollback planning.
- **CLI plan output**: added `updates plan` to print install directory,
  rollback directory, staged paths, planned actions, and blockers.
- **Rollback design surface**: the plan records a deterministic rollback
  directory without creating, extracting, or replacing files.

### Tests

- Added updater service coverage for unstaged and staged apply plans.
- Added CLI coverage for the default `updates plan` blocker output.

## [v6.6.26] - 2026-06-06

Updater staged cleanup release.

### Added: Distribution (R-41 partial)

- **Staged cleanup**: added `UpdateManager.clear_staged_update()` to remove
  the staged manifest and cached staged target files only.
- **CLI cleanup**: added `updates clean-staged` for removing staged updater
  artifacts without touching trusted metadata or app files.
- **Cleanup reporting**: cleanup now reports whether the manifest was removed,
  which staged targets were deleted, and any errors.

### Tests

- Added updater service coverage for cleanup success and empty cleanup state.
- Added CLI coverage for the default `updates clean-staged` output.

## [v6.6.25] - 2026-06-06

Updater apply preflight release.

### Added: Distribution (R-41 partial)

- **Apply preflight**: added `UpdateManager.apply_preflight()` to report staged
  update readiness and blockers without mutating files.
- **CLI dry run**: `updates apply --dry-run` and `updates apply --preflight`
  now print target details, staged paths, and explicit blockers.
- **Persistent apply gate**: real `updates apply` remains blocked while the
  dry-run path makes missing staged updates and disabled application visible.

### Tests

- Added updater service coverage for unstaged and staged preflight results.
- Added CLI coverage for `updates apply --dry-run` blocker output.

## [v6.6.24] - 2026-06-06

Updater staging manifest release.

### Added: Distribution (R-41 partial)

- **Staged update manifest**: successful `download_update()` calls now write
  `updates/staged_update.json` with current version, latest version, target
  metadata, channel, staged paths, and timestamp.
- **Readback status**: added `UpdateManager.staged_update()` to validate the
  manifest and confirm staged target files still exist inside the update cache.
- **CLI readback**: added `updates staged` to report no staged update,
  incomplete staged files, or present staged targets without applying them.

### Notes

- Update application remains blocked; the manifest is an audit and preflight
  layer for the future apply workflow.

### Tests

- Added updater service coverage for manifest creation and missing staged
  target detection, plus CLI coverage for the default `updates staged` output.

## [v6.6.23] - 2026-06-06

Updater download staging release.

### Added: Distribution (R-41 partial)

- **Trusted target staging**: `UpdateManager.download_update()` now runs the
  same tufup trusted metadata check as `updates check`, then stages the selected
  target files in the update cache with `Client.download_target()`.
- **CLI staging path**: `updates download` now reports staged target paths
  when readiness gates pass, while preserving disabled/not-ready output for
  default installs.
- **Cache boundary guard**: staged target paths are validated to stay under
  the update target cache before they are reported.

### Notes

- `updates apply` remains an explicit refusal gate until install directory
  isolation, rollback, and user confirmation are implemented and tested.

### Tests

- Added updater service coverage for staged target downloads and cache-escape
  rejection, plus CLI coverage for the new `updates download` default output.

## [v6.6.22] - 2026-06-06

Desktop graph view release.

### Added: Graph (R-22)

- **Graph canvas**: added a Tk-native graph dialog that renders bookmarks,
  tags, categories, and domains from the graph service.
- **Navigation**: added canvas pan/zoom, node selection details, and
  double-click opening for bookmark nodes.
- **App entry points**: added Graph View to the Tools menu and command
  palette.
- **GUI export**: graph JSON export is available from the desktop graph
  dialog.

### Tests

- Extended UI import coverage for the graph dialog alongside existing graph
  service and CLI export tests.

## [v6.6.21] - 2026-06-06

Graph foundation release.

### Added: Graph (R-22 partial)

- **Graph model**: added bookmark graph nodes and edges linking bookmarks to
  tags, categories, and domains.
- **Force layout**: added deterministic force-directed layout coordinates for
  graph exports.
- **Graph export**: added `graph-export` CLI command for JSON graph export
  with output path and bookmark limit controls.

### Notes

- R-22 remains open for the desktop canvas graph view and interactive graph
  navigation.

### Tests

- Added graph construction, force layout, JSON export, and CLI export coverage.

## [v6.6.20] - 2026-06-06

Desktop reader pane release.

### Added: Reader (R-21)

- **Reader dialog**: added a Tk-native reader view for selected bookmarks with
  extracted text, saved highlight rendering, highlight list, and note editor.
- **Selection highlights**: users can select text, choose one of four
  highlight colors, and persist the highlight through the reader annotation
  store.
- **GUI export**: reader highlights can now be exported to Markdown from the
  desktop dialog.
- **App entry points**: added reader access through the Tools menu, bookmark
  context menu, and command palette.

### Tests

- Added import coverage for the reader dialog UI surface alongside the reader
  service and CLI tests from v6.6.19.

## [v6.6.19] - 2026-06-06

Reader annotation foundation release.

### Added: Reader (R-21 partial)

- **Reader highlight storage**: added durable JSON-backed reader highlights
  with bookmark ID, selected text range, selected text, note, timestamps, and
  four supported colors.
- **Markdown export**: reader highlights can be exported per bookmark as
  Markdown with source URL, ranges, quotes, colors, and notes.
- **CLI workflow**: added `reader list`, `reader add`, `reader note`,
  `reader delete`, and `reader export` commands against existing extracted
  text.

### Notes

- R-21 remains open for the desktop reader pane, in-text selection UI, and
  interactive highlight editing.

### Tests

- Added service coverage for highlight persistence, range validation, Markdown
  export, and CLI add/list/export routing.

## [v6.6.18] - 2026-06-06

Sun Valley ttk theme release.

### Added: UI (R-18)

- **Optional Sun Valley base theme**: the desktop style manager now uses
  `sv-ttk` when installed, selecting light or dark mode from the active theme
  background before applying BOP's theme color overrides.
- **Installer extra**: added the `sunvalley` optional dependency group for
  users who want the Windows 11-style ttk base without making it a hard
  dependency.
- **Theme diagnostics**: the style manager now exposes the active native base
  theme and fallback/error status for troubleshooting.

### Compatibility

- When `sv-ttk` is not installed or cannot apply, the app keeps the previous
  `clam`/`default` fallback path.
- Existing custom theme colors remain authoritative over widget foreground,
  background, selection, and accent styling.

### Tests

- Added coverage for Sun Valley light/dark mode selection and optional
  dependency metadata.

## [v6.6.17] - 2026-06-06

Live MCP progress bridge release.

### Added: MCP (R-15 partial)

- **Live progress bridge**: `CollectionChat.stream_answer()` now accepts a
  chunk event callback, and the FastMCP tool wrapper bridges those callbacks to
  progress notifications while `chat_with_collection_stream` is running.
- **Threaded FastMCP runner**: chat stream tool execution can run in a worker
  thread while the async FastMCP wrapper forwards chunk progress to the client.
- **Client smoke**: added an in-process FastMCP client test that calls
  `chat_with_collection_stream` with a progress handler and verifies progress
  notifications plus the final result.

### Notes

- The raw MCP path still returns the event payload without FastMCP progress
  notifications.
- R-15 remains open for broader transport/client matrix validation and any
  native streaming adapters beyond OpenAI-compatible providers and Ollama.

### Tests

- Added end-to-end FastMCP client progress coverage for chat stream calls.

## [v6.6.16] - 2026-06-06

MCP progress notification release.

### Added: MCP (R-15 partial)

- **FastMCP progress notifications**: `chat_with_collection_stream` now accepts
  FastMCP's injected context and reports progress for each ordered chunk event
  when the client provides a progress token.
- **Progress replay helper**: added a tested helper that maps stream events to
  bounded progress messages and a final `complete` notification.
- **Schema guard**: FastMCP catalog coverage now verifies the injected context
  is not exposed as a user-provided tool argument.

### Notes

- The final MCP tool result remains unchanged for clients that do not consume
  progress notifications.
- End-to-end client progress smoke testing remains open until a local MCP client
  harness can assert notifications over the transport.

### Tests

- Added MCP coverage for progress reporting and FastMCP context schema hygiene.

## [v6.6.15] - 2026-06-06

Provider streaming release.

### Added: MCP (R-15 partial)

- **Provider streaming adapters**: `AIClient` now exposes `stream_complete()`
  while preserving the existing `complete()` contract.
- **OpenAI-compatible streaming**: OpenAI, Groq, and DeepSeek clients now yield
  chat completion deltas from native streaming responses.
- **Ollama streaming**: local Ollama completions now read line-delimited
  streamed `/api/generate` responses.
- **RAG stream propagation**: `CollectionChat.stream_answer()` now builds MCP
  response events from provider deltas when the selected provider supports
  native streaming.

### Notes

- `chat_with_collection_stream` now reports `mode=provider_stream_events` and
  `provider_streaming=true` when events came from a native provider stream.
- FastMCP progress notifications remain open as the next R-15 transport slice.

### Tests

- Added provider adapter tests and service/MCP coverage for provider-streamed
  chat events.

## [v6.6.14] - 2026-06-06

MCP chat response event release.

### Added: MCP (R-15 partial)

- **Stream-shaped chat tool**: added `chat_with_collection_stream` for RAG
  answers returned as ordered `chunk` events followed by a `complete` metadata
  event.
- **Shared chat scoping**: streamed and non-streamed chat tools now share the
  same bookmark ID, tag, and category scope resolution.
- **Service event helpers**: RAG chat now exposes bounded chunk sizing and
  answer-to-event conversion helpers for future transport-level streaming.

### Notes

- This release provides deterministic client response events from the current
  completed-answer RAG path. Provider-native token streaming remains open under
  R-15.

### Tests

- Added service and MCP tool coverage for chat event reconstruction, metadata,
  scoping, and tool catalog annotations.

## [v6.6.13] - 2026-06-06

OPDS serving release.

### Added: Export (R-26)

- **Loopback OPDS route**: the local API now serves `GET /opds` as an OPDS
  1.2 acquisition feed.
- **Catalog filters**: `/opds` supports `tag`, `category`, `title`, and
  bounded `limit` query parameters.
- **Shared renderer**: OPDS file export and HTTP serving now use the same
  `render_opds()` output path.

### Tests

- Added local API coverage for the OPDS route, content type, media type
  inference, and open-access acquisition links.

## [v6.6.12] - 2026-06-06

OPDS export foundation release.

### Added: Export (R-26 partial)

- **OPDS 1.2 acquisition feed export**: added `export_opds()` to generate
  Atom-based OPDS XML with open-access acquisition links to bookmark URLs.
- **CLI export command**: added `opds-export` with `--output`, `--title`,
  `--tag`, and `--catalog-url` options.
- **Media type inference**: OPDS acquisition links infer EPUB, PDF, or HTML
  media types from bookmark metadata and URL extensions.

### Tests

- Added service coverage for OPDS XML output and CLI coverage for
  `opds-export`.

## [v6.6.11] - 2026-06-06

Updater bootstrap and safety-gate release.

### Added: Distribution (R-41 partial)

- **Updater bootstrap guide**: added `docs/distribution/updater-bootstrap.md`
  with client policy paths, trusted `root.json` placement, optional dependency
  install, HTTPS repository configuration, target naming, repository owner
  checklist, and safety gates.
- **Download/apply refusal gates**: `updates download` and `updates apply`
  now exist as explicit non-mutating commands that refuse to run and point users
  back to `updates check`.

### Tests

- Added CLI coverage for the download/apply gates and documentation coverage for
  trusted root placement and target naming.

## [v6.6.10] - 2026-06-06

Updater availability-check release.

### Added: Distribution (R-41 partial)

- **Non-applying tufup adapter**: `UpdateManager.check_for_updates()` now
  constructs `tufup.client.Client` only when updates are enabled, repositories
  are configured, tufup is importable, and local trusted `root.json` metadata is
  present.
- **Structured availability result**: update checks return current version,
  latest version, target name/path, readiness reason, and error details without
  downloading targets or applying updates.
- **CLI check behavior**: `updates check` now reports update availability,
  no-update, not-ready, or check-failed status from the adapter.
- **Trusted root readiness**: `updates status` now shows whether local trusted
  root metadata is present.

### Tests

- Added fake-client coverage proving the update check path calls
  `check_for_updates()` without invoking download/apply behavior.

## [v6.6.9] - 2026-06-06

Updater policy foundation release.

### Added: Distribution (R-41 partial)

- **Optional updater dependency**: added `bookmark-organizer-pro[updates]`
  with `tufup>=0.10,<0.11`; live package verification confirmed 0.10.0 is the
  current tufup release.
- **Disabled-by-default update policy**: added `UpdateManager`,
  `UpdatePolicy`, and `UpdateStatus` to persist update repository settings
  without downloading or applying binaries automatically.
- **CLI update surface**: added `updates status`, `updates check`, and
  `updates configure` commands. The check path reports readiness only; actual
  download/apply remains gated.
- **HTTPS repository guard**: update metadata and target URLs must use HTTPS
  before they can be persisted.

### Tests

- Added service and CLI coverage for default-disabled status, HTTPS validation,
  tufup readiness, version comparison, and `updates status`.

## [v6.6.8] - 2026-06-06

Nuitka compile-smoke release.

### Added: Distribution (R-40)

- **Smoke compile target**: `packaging/nuitka_build.py` now accepts
  `--target smoke` to build a small console executable that exercises Nuitka
  metadata, icon, asset, report, output, and job-control flags without pulling
  in the full GUI import graph.
- **Smoke entrypoint**: added `packaging/nuitka_smoke.py`, a self-contained
  version-printing executable entrypoint kept in sync with app metadata by
  tests.
- **Artifact validation**: the local standalone smoke compile completed with
  Nuitka 4.1.2/MSVC, emitted `compilation-report.xml`, included icon assets,
  and the generated `BookmarkOrganizerProSmoke.exe --version` reported
  `Bookmark Organizer Pro v6.6.8`.

### Tests

- Added packaging-helper coverage for smoke target command generation and
  smoke entrypoint version sync.

## [v6.6.7] - 2026-06-06

Nuitka build-control release.

### Improved: Distribution (R-40 partial)

- **Compiler job control**: `packaging/nuitka_build.py` now emits
  `--jobs=4` by default and accepts `--jobs N` for bounded local compile
  attempts.
- **Toolchain verification**: active environment verification confirmed
  Nuitka 4.1.2 and MSVC `cl 14.3` availability.
- **Compile-smoke evidence**: an unthrottled full-app standalone compile
  attempt ran past 15 minutes, so the next R-40 pass should use the bounded
  jobs path.

### Tests

- Added packaging-helper coverage for custom `--jobs` values.

## [v6.6.6] - 2026-06-06

Nuitka build-path release.

### Added: Distribution (R-40 partial)

- **Nuitka build helper**: added `packaging/nuitka_build.py` with onefile and
  standalone modes plus dry-run command generation.
- **Tkinter and asset flags**: the generated command enables the Tkinter
  plugin, includes package imports, includes app icons, and writes a
  compilation report.
- **Windows metadata**: the command emits icon, no-console, version,
  product, company, and file-description flags on Windows.
- **Optional packaging extra**: added `bookmark-organizer-pro[nuitka]` for
  installing Nuitka 4.1+ build tooling.

### Tests

- Added packaging-helper tests for command flags, dry-run behavior, and the
  optional dependency declaration.

## [v6.6.5] - 2026-06-06

SQLite runtime selection release.

### Improved: Storage (R-31)

- **Opt-in active backend**: `BookmarkManager` can now use SQLite through
  `storage_backend="sqlite"`, `.sqlite`/`.db` file paths, or
  `BOOKMARK_STORAGE_BACKEND=sqlite`.
- **JSON remains default**: unknown backend names fall back to JSON and the
  default app path still uses the existing JSON storage manager.
- **Large ID compatibility**: SQLite stores bookmark IDs as text columns while
  preserving integer IDs inside bookmark payloads.

### Tests

- Added manager-level backend selection coverage and unsigned bookmark ID
  persistence coverage.

## [v6.6.4] - 2026-06-06

SQLite migration foundation release.

### Added: Storage (R-31 partial)

- **SQLite storage backend**: added `SQLiteStorageManager`, a WAL-enabled
  backend with the same `load()`/`save()` shape as the JSON storage manager.
- **Opt-in migration command**: added `sqlite-migrate [--source JSON]
  [--dest DB]` to copy the current JSON library into SQLite.
- **Indexed payload rows**: SQLite rows preserve the full bookmark JSON payload
  while indexing URL, category, created-at, and modified-at fields.

### Tests

- Added SQLite WAL, round-trip, corrupt-row tolerance, JSON-to-SQLite
  migration, and CLI parser coverage.

## [v6.6.3] - 2026-06-06

MCP Streamable HTTP release.

### Added: MCP (R-58)

- **Streamable HTTP server**: added `mcp-http-server` with `--host`,
  `--port`, and `--path` options. It binds to loopback by default.
- **Stateless HTTP**: the FastMCP HTTP runner starts with stateless HTTP
  enabled.
- **Mirrored header validation**: POST requests are rejected when
  `Mcp-Method` or `Mcp-Name` headers do not match the JSON-RPC body.

### Tests

- Added CLI coverage for the HTTP server command and unit coverage for
  header mismatch rejection/body replay.

## [v6.6.2] - 2026-06-06

MCP stateless-readiness release.

### Improved: MCP (R-58 partial)

- **Stateless stdio mode**: raw SDK and FastMCP transports now run with the
  SDK stateless flag enabled.
- **Cacheable tool catalog**: `tools/list` results now expose `ttlMs` and
  `cacheScope` hints in both raw SDK and FastMCP paths.
- **Tool behavior metadata**: raw SDK and FastMCP tool catalogs now expose
  read-only, destructive, idempotent, open-world, and stateless metadata.
- **Client-neutral server docs**: MCP server module docs no longer name
  specific clients.

### Tests

- Added raw SDK and FastMCP catalog assertions for cache hints, stateless
  metadata, and tool annotations.

## [v6.6.1] - 2026-06-06

MCP dependency compatibility release.

### Improved: MCP (R-59)

- **FastMCP 3.4 floor**: optional MCP dependencies now require
  `fastmcp>=3.4,<4` and `mcp>=1.24,<2`, aligning BOP with the current stable
  FastMCP 3.x line.
- **FastMCP packaging**: PyInstaller hidden imports include `fastmcp` alongside
  the MCP SDK fallback.
- **Runtime verification**: `_build_fastmcp_server()` was verified against
  FastMCP 3.4.2 and MCP 1.27.2.

### Tests

- Added MCP dependency metadata and FastMCP builder compatibility checks.

## [v6.6.0] - 2026-06-06

List performance and release metadata sync release.

### Added: Performance (R-16)

- **Virtualized bookmark list**: the main desktop list now uses a
  `tksheet`-backed table for visible-row rendering instead of fully rebuilding
  a `ttk.Treeview` widget for every refresh.
- **Treeview-compatible adapter**: selection, context menus, sorting,
  sidebar/chat bookmark selection, zoom, and row styling continue to use the
  existing app integration surface.
- **Fallback renderer**: the legacy sortable `ttk.Treeview` remains available
  if `tksheet` cannot be imported.

### Fixed

- Sidebar bookmark deep links now select rows by bookmark ID instead of
  comparing the title column to the bookmark ID.
- Release metadata is synchronized across package metadata, extension manifest,
  PyInstaller spec, Windows version resource, README badge, and runtime
  `APP_VERSION`.

### Tests

- Added a release metadata sync check covering pyproject, extension manifest,
  PyInstaller spec, and Windows version resource.

## [v6.5.2] - 2026-06-05

GUI chat, sidebar surfaces, tree view, keyboard accessibility, and i18n scaffolding. 5 roadmap items shipped.

### Added: AI / RAG (R-60)

- **GUI chat panel**: `widget_chat_panel.ChatPanel` in right sidebar. Conversation
  bubbles (user/assistant), cited source links to bookmarks, threaded async ask
  via `CollectionChat.ask()`, clear conversation, placeholder text, auto-scroll.

### Added: GUI Surfaces (R-67)

- **Read Later sidebar section**: shows READ LATER header with count badge and
  up to 8 queued items. Click to select bookmark in tree. Refreshes with all data.
- **Flows sidebar section**: shows FLOWS header with count badge and up to 8
  research flows with icons. Refreshes with all data.

### Added: UI (R-17)

- **Category tree indentation**: categories with "/" separators now render with
  tree-like indentation. Leaf names shown with depth-based padding for visual
  hierarchy. No collapse or expand yet, just a flat indented list.

### Added: Accessibility (R-48)

- **F6 section cycling**: cycles keyboard focus between search, sidebar filters,
  bookmark tree, and chat panel. Standard Windows convention.
- **Theme-aware focus rings**: `make_keyboard_activatable` now uses
  `get_theme().accent_primary` for focus indicator instead of hardcoded blue.
- **Tab order**: sidebar filter buttons have `takefocus=1` via
  `make_keyboard_activatable`.

### Added: i18n (R-50)

- **gettext scaffolding**: `bookmark_organizer_pro/i18n.py` with `_()`,
  `ngettext()`, `setup_locale()`, and `_generate_pot()` for template extraction.
  `locale/` directory with translator README. No translations yet, infrastructure
  only.

## [v6.5.1] - 2026-06-05

UI polish, importers, test coverage, and developer experience release. 11 roadmap items shipped.

### Added: Import/Export (R-75, R-76, R-68)

- **Wallabag JSON importer**: `WallabagJSONImporter` parses Wallabag exports,
  maps `is_starred` to pinned, extracts tag objects. CLI: `import-wallabag`.
- **Arc Browser importer**: `ArcBrowserImporter` parses `StorableSidebar.json`
  with recursive folder walk. CLI: `import-arc`.
- **GUI import parity**: 9 service importers (Pocket, Readwise, Pinboard,
  Instapaper, Reddit, Matter, Wallabag, Arc, Zotero) now accessible from the
  Import menu with file choosers.

### Added: AI & Embeddings (R-61)

- **Nomic Embed v2 model support**: `NOMIC_MODEL` constant + `RECOMMENDED_MODELS`
  dict with default/nomic/minilm profiles. CLI: `embed --model=nomic`.

### Added: CLI & DX (R-77)

- **Shell completion scripts**: bash, zsh, and fish completions covering all 41
  subcommands + flow/feed/read-later/embed sub-arguments. In `scripts/completions/`.

### Added: Architecture (R-74)

- **File-change watching**: `BookmarkManager.start_file_watcher()` polls mtime
  every 5s and reloads on external change. Enables MCP + GUI co-existence.

### Improved: UI (R-69, R-70, R-71, R-72)

- **Command palette expanded** from 19 to 35 commands: Toggle Pin, Copy URL,
  Delete, Zoom, Flatten, Clear Categories/Tags, AI Improve Titles, Organize,
  Search Syntax Help, Keyboard Shortcuts, About.
- **Bookmark editor**: added read-later checkbox alongside pinned/archived.
- **DependencyCheckDialog**: all ~40 hardcoded Catppuccin Mocha colors replaced
  with `get_theme()` tokens. Now follows active theme.
- **Escape-to-close** on 4 remaining dialogs: DependencyCheckDialog,
  ThemeSelectorDialog, BulkTagEditorDialog, EmojiPicker.

### Improved: Testing (R-78)

- 16 new test methods across 8 test classes: HybridSearchFallback, NLQueryHeuristic,
  DeadLinkScanner, WallabagImporter, ArcImporter, BatchSave, SnapshotArchiver,
  EmbeddingModels.

## [v6.5.0] - 2026-06-05

Security hardening, MCP expansion, browser extension production, and UI polish.

### Security (R-51, R-52, R-53, R-54, R-55, R-56)

- **Bump `cryptography` to ≥46.0.7**: fixes CVE-2026-39892 (buffer overflow)
  and CVE-2026-34073 (certificate validation bypass).
- **Wire MCP authentication**: MCPTokenManager now enforced in mcp_server.py.
  Open mode when no tokens configured; read-only/read-write scopes otherwise.
- **Fix XXE in OPML/XBEL importers**: defusedxml integrated in importers.py
  and xbel.py. Added to core dependencies.
- **Sanitize LocalArchiver HTML**: strip `<script>` tags and `on*` handlers.
  CSP `script-src 'none'` meta header on all archives.
- **Windows ACL on API token**: icacls restricts api_token.txt to current user
  on Windows (was world-readable).
- **REST API GET auth**: all GET endpoints except `/` now require Bearer token.

### Added: MCP (R-57)

- **6 new MCP write tools** (26 total): `delete_bookmark`, `update_bookmark`,
  `toggle_pin`, `mark_read_later`, `add_tags`, `remove_tags`. Registered in
  both raw MCP and FastMCP server builders.

### Added: Browser Extension (R-01)

- **Extension icons**: 16/32/48/128px PNGs generated from app icon.
- **Context menu**: "Save to BOP" on pages/links, "Save with selection" on
  selected text. Background service worker.
- **Keyboard shortcut**: Ctrl+Shift+B (configurable) opens popup.
- **Category autocomplete**: bundled categories.json (39 categories) populates
  `<datalist>` in popup.
- **Read-later toggle**: checkbox in popup; sends `read_later` in POST payload.
- **Test Connection**: button in Options page validates port + token against
  live API, shows version or specific error.
- **Improved error messages**: popup now shows actionable guidance for 401
  (invalid token), network errors (start API), etc.

### Added: UI (R-62, R-72)

- **Help menu**: Search Syntax (renders all 15+ filter docs), Keyboard
  Shortcuts reference, and About dialog. All dialogs support Escape-to-close.

### Fixed: UI (R-63, R-64, R-65, R-66)

- **About dialog false claims**: removed System Tray and drag-and-drop from
  features list. Clarified Undo/Redo scope.
- **24 hardcoded Segoe UI fonts replaced** across 9 UI files with FONTS system
  calls. macOS/Linux now render correctly.
- **4 dead UI view classes removed**: secondary_views.py deleted (~670 lines):
  KanbanView, TimelineView, ReadingListView, TagCloudView.

### Improved: Performance (R-73)

- **Batch save context manager**: `BookmarkManager.batch()` suppresses
  per-mutation saves; single flush on exit. Nestable.

## [v6.4.2] - 2026-06-06

Browser capture foundation release.

### Added

- **Browser extension MVP**: `browser-extension/` now contains a Manifest V3
  popup/options scaffold for saving the active tab to the local BOP API.
- **Extension options page**: stores localhost API port, API token, and default
  category in browser extension local storage.
- **`api-server` CLI command**: runs the existing localhost HTTP API for
  bookmarklet and extension workflows.

### Improved

- Added static extension validation tests for manifest permissions, popup API
  posting, options persistence, and asset presence.
- Added CLI coverage for `api-server` invalid-port handling and start/stop.
- Hardened an async batch-processor regression test to wait for actual worker
  completion instead of relying on a fixed short join timeout.

## [v6.4.1] - 2026-06-06

CLI reliability release.

### Fixed

- `scan --hours N` now honors the documented space-separated argument form.
  The existing `--hours=N` form remains supported.
- Invalid `scan --hours` values now print usage and do not start an
  unrestricted dead-link scan.
- `bookmark_organizer_pro.cli:main` now exists, so the `bop` console script and
  `python -m bookmark_organizer_pro.cli` entrypoint work.
- Package-level `BookmarkCLI` export is lazy-loaded so `python -m
  bookmark_organizer_pro.cli` runs without a `runpy` pre-import warning.

### Improved

- Added regression coverage for both accepted `scan --hours` forms, invalid
  input handling, the CLI entrypoint, and the package-level CLI export.

## [v6.4.0] - 2026-06-05

Usability & bulk operations release.

### Added

- **Settings gear button**: toolbar button opens quick-access settings menu
  (AI provider, categories, flatten, tags, backup)
- **Bulk operations**: Flatten All Folders, Clear All Categories, Clear All Tags
  available from Tools menu and Settings menu
- **Selection bar "Organize" button**: one-click auto-categorize selected
  bookmarks using the pattern engine
- **Selection bar "Clear Tags" button**: strip tags from selected bookmarks
- **Full GUI scaling**: zoom buttons (and Ctrl+Scroll) now scale fonts, button
  padding, sidebar width, and all layout elements (not just text)
- **Sidebar scroll fix**: mousewheel events propagate from all child widgets
  so the left panel scrolls reliably everywhere

### Changed

- Theme dropdown button now reads "Themes" (was showing the active theme name,
  which confused new users who didn't know what the button did)
- Selection bar buttons now have tooltips explaining each action
- All bulk cleanup operations work on selected bookmarks when a selection exists,
  otherwise on the full library

## [v6.3.0] - 2026-06-05

Feature release. 12 roadmap items shipped, 255 tests passing.

### Added: Features

- **Answer caching** (R-11): LRU cache (128 entries) for RAG `ask()`.
  `clear_cache()` + `cache_stats`. Skips multi-turn conversations.
- **YouTube transcript capture** (R-12): `services/youtube_transcript.py`.
  Detects YouTube URLs, fetches via yt-dlp CLI or library, parses VTT.
- **Atom + JSON Feed export** (R-29): `services/feed_export.py`. CLI:
  `atom-export`, `json-feed`. Atom 1.0 (RFC 4287) + JSON Feed 1.1.
- **Matter CSV importer** (R-28): `MatterImporter` in `importers_extra.py`.
  CLI: `import-matter`. Reads Title/URL/Tags/Status/Date Saved.
- **Zotero RDF import/export** (R-27): `services/zotero_interop.py`. CLI:
  `import-zotero`, `zotero-export`. dc:title, dc:subject, dcterms:abstract.
- **Scheduled auto-snapshot** (R-24): `services/auto_snapshot.py`.
  Background daemon thread with add/remove/run_once/start/stop.
- **Cross-encoder re-rank** (R-07): optional `_try_rerank()` using
  ms-marco-MiniLM after RRF. `rerank=True` param in HybridSearch.
- **Chunk-level RAG provenance** (R-08): `ChatTurn.chunk_provenance` with
  citation_id, bookmark_id, char_start, char_end, text_preview.
- **Collections as retrieval scopes** (R-10): `restrict_tag` and
  `restrict_category` params on MCP `chat_with_collection`.
- **MCP auth scopes** (R-14): `services/mcp_auth.py` with
  `MCPTokenManager`. Create/revoke tokens, read-only vs read-write scope.
- **Passphrase rotation** (R-38): `EncryptedStore.rotate_passphrase()`
  with audit log.

### Improved: Security

- **API key storage via keyring** (R-35): `get_api_key` checks OS keyring
  first, falls back to JSON. `set_api_key` stores in keyring when available.
- **SSRF allow-list** (R-37): `URLUtilities.set_ssrf_allow_list(patterns)`
  adds regex whitelist for trusted internal domains.

### Improved: Testing

- **21 CLI smoke tests** (R-45): dispatch routing, --version, help, list,
  add, search, categories, tags, stats, exports, imports. 255 total tests.

## [v6.2.1] - 2026-06-05

Bugfix + hardening release. Fixes 2 crash bugs, 6 data-corruption risks,
4 security gaps, 4 CLI parity gaps, and adds 34 new tests (222 total).

### Fixed: Critical

- **High-contrast theme crash**: `card_shadow` field added to `ThemeColors`
  dataclass. Missing ~11 fields in high-contrast palette filled with dark
  values. (A-01, B-06)
- **MCP `export_to_obsidian` NameError**: `Path` now imported at module
  level in `mcp_server.py`. (A-02)

### Fixed: Data Integrity

- **YAML frontmatter injection** in Obsidian export. All scalar values now
  properly escaped via `_yaml_escape()`. (B-01)
- **Smart Collections domain filter**: lowercased for case-insensitive
  matching. (B-02)
- **Smart Collections category filter**: changed from substring `in` to
  exact `==` match. "AI" no longer matches "Email". (B-03)
- **SingleFile backend MAX_BYTES**: now enforces 25MB limit like all other
  backends. (B-04)
- **EPUB mimetype extra field**: cleared after write for epubcheck
  compliance. (B-05)

### Fixed: Security

- **SSRF via redirect in snapshot fallback**: now follows redirects manually
  with `_is_safe_url()` check on each hop. (C-01)
- **Filesystem write sandboxing**: MCP `export_to_obsidian` vault_path must
  be under user's home directory. (C-02)
- **Bookmarklet token warning**: prints sync-risk warning after generating
  the bookmarklet URL. (C-03)
- **Path traversal in exported text**: EPUB and Obsidian export now validate
  `extracted_text_path` is under the data directory. (C-04)

### Added

- **4 CLI subcommands**: `smart-collections`, `nl-query`, `obsidian-export`,
  `epub-export`. All v6.2 features now accessible via CLI. (D-01..D-04)
- **CLI `--version` flag**: `bop --version` / `bop -V`. (E-10)
- **CLI `list --all`**: shows full list with count message when capped. (E-05)
- **CLI `check` multi-threading**: 5 concurrent workers instead of
  single-threaded. (E-06)
- **CLI help filename corrected**: references `main.py` instead of old
  `bookmark_organizer.py`. (E-01)
- **34 new tests** for SmartCollections (18), EPUB export (4), and Obsidian
  export (12). Total: 222 tests passing.

### Fixed: Cosmetic

- `main.py` docstring version updated to v6.2.0. (E-02)
- `CategoryColorManager` copy-pasted docstring replaced. (F-08)
- ROADMAP MCP tool count corrected to 20. (F-02)

## [v6.2.0] - 2026-06-05

Feature release with 22 roadmap items shipped. Consolidated ROADMAP v3 with
68 sourced references, then implemented all 19 Now-tier items plus 5 Next-tier
items. Total test suite: 188 methods across 3 files.

### Added: Features

- **Smart Collections** (`services/smart_collections.py`): saved filter
  rules (tags, domains, dates, content types, keywords) that auto-populate
  dynamically. CRUD + evaluate API. (R-13)
- **EPUB export** (`services/epub_export.py`): export bookmark collections
  as EPUB 3.0 e-books. Each bookmark = chapter with extracted text. No
  external deps, just manual ZIP construction. (R-25)
- **Obsidian vault export** (`services/obsidian_export.py`): Markdown files
  with YAML frontmatter (URL, tags, category, dates). Supports tag/category/
  date filtering. Also available as MCP tool `export_to_obsidian`. (R-30)
- **4 new MCP tools**: `create_flow`, `append_to_flow`, `export_zip`,
  `list_snapshots`, `export_to_obsidian` (20 total). (R-06, R-30)
- **FastMCP migration**: auto-schema from type hints when FastMCP is
  installed, raw `mcp` SDK fallback otherwise. (R-05)
- **Playwright snapshot backend**: headless Chromium for JS-heavy SPAs.
  4-backend chain: monolith → singlefile → playwright → Python BS4. (R-23)
- **Bookmarklet generator**: `scripts/generate_bookmarklet.py` creates a JS
  bookmark with auth token. Sends URL+title+selection to localhost API with
  toast feedback. (R-04)
- **Time-weighted recall**: exponential decay factor with configurable
  half-life in hybrid search. (R-09)
- **High-contrast theme**: WCAG AA accessible: yellow accents on black,
  maximum contrast. (R-49)
- **First-run privacy banner**: one-time notice confirming local-first
  operation. (R-39)

### Fixed: Quality

- **Pillow upgraded to ≥12.2.0**: fixes CVE-2026-25990, CVE-2026-40192,
  CVE-2026-42308. (R-36b)
- **ReDoS timeout on pattern engine regex**: `signal.alarm` guard on Unix,
  RecursionError/MemoryError catch on Windows. (R-36)
- **37 duplicate patterns removed**: 8 within-category + 29 cross-category.
  25+ overly broad plain patterns converted to typed. (R-33, R-34)
- **1,409 lines dead code removed**: GridView, BookmarkListView,
  MiniAnalyticsDashboard, SystemTray, BookmarkCard,
  CategoryDragDropManager. 9 UI files cleaned. (R-46)
- **Copy-pasted model docstrings** fixed in 5 files. (R-47)
- **Command palette FocusOut**: 150ms delay + child-focus check prevents
  premature close on click. (R-19)
- **GridView scroll stealing**: `bind_all` replaced with widget-scoped
  binding. (R-20)
- **Per-backup SHA-256 integrity hash**: verified on restore. (R-32)

### Improved: Infrastructure

- **Python version matrix in CI**: tests on 3.10, 3.11, 3.12, 3.13. (R-42)
- **26 new service layer tests**: embeddings, encryption, tag_linter,
  flows, digest, rss_feeds, zip_export, read_later. (R-43)
- **20 MCP server integration tests**: all 20 tools, schema validation,
  flows CRUD, dedup detection. (R-44)
- **4 broken test expectations fixed**: search-empty, cost tracker month,
  API auth, AI batch FakeConfig. 188 total tests green.

## [v6.1.0] - 2026-06-05

Hardening and reliability release. 35 fixes across 30+ files, informed by an
multi-pass deep-audit research plan (`docs/research/research-feature-plan-2026-06-05.md`).

### Fixed: Critical (P0)

- **AIBatchProcessor was dead code at runtime**: `.settings` attr and
  `categorize_bookmark()` method did not exist. Replaced with
  `get_batch_size()`/`get_rate_limit()` and `client.complete()`.
  (`services/ai_tools.py`)
- **Embedding chunk overlap infinite-loop**: `max(end-overlap, end)` always
  returned `end`, producing zero overlap. Fixed to `end - overlap` with an
  end-backward guard. (`services/embeddings.py`)
- **MCP server had no typed tool schemas**: all 15 tools used
  `additionalProperties: true`. Added proper JSON Schema for every tool with
  parameter types, descriptions, and required markers. (`mcp_server.py`)
- **PyInstaller spec missing all v6.0 hidden imports**: shipped binary
  couldn't use any v6 feature. Added 25+ service modules and optional deps.
  (`packaging/bookmark_organizer.spec`)
- **CI release upload failed**: `gh release upload` ran before the release
  existed. Added a `create-release` job before the matrix build.
  (`.github/workflows/build.yml`)

### Fixed: Reliability (P1)

- **AI/link-check blocked the main thread**: moved all AI enrichment, title
  improvement, and link checking to background threads with
  `root.after(0, callback)` UI updates. (`app_mixins/ai_enrichment.py`,
  `ai_titles.py`, `tools.py`)
- **AI enrichment/titles duplicated provider switch blocks**: replaced with
  `client.complete()` abstraction. (`app_mixins/ai_enrichment.py`, `ai_titles.py`)
- **LinkChecker had no rate limiting**: added per-domain 1s delay with proper
  `BookmarkOrganizerPro/6.0 LinkChecker` User-Agent. (`link_checker.py`)
- **`batch_refresh_metadata` mutated bookmarks from worker threads**: now
  collects results as data, applies under lock. (`managers/bookmarks.py`)
- **Dead-link scanner mutated bookmarks without lock**: wrapped mutations
  in `self._lock`. (`services/dead_link_scanner.py`)
- **VectorStore and DeadLinkScanner non-atomic writes**: replaced with
  tempfile + `os.replace`. (`services/vector_store.py`, `dead_link_scanner.py`)
- **Log file grew unbounded**: replaced `FileHandler` with
  `RotatingFileHandler(5MB, 3 backups)` + stderr fallback.
  (`logging_config.py`)
- **AICostTracker reported $0 for all models**: updated pricing table to
  mid-2026 models. (`services/ai_tools.py`)
- **API server had no auth**: added auto-generated bearer token for
  POST/DELETE + CORS deny headers. (`services/api.py`)
- **Analytics panel rebuilt all widgets every 30s**: now skips rebuild when
  stats are unchanged. (`app_mixins/dashboard.py`)
- **RSS parser vulnerable to XML bomb**: uses `defusedxml` when available.
  (`services/rss_feeds.py`)
- **Added `pyproject.toml`** with `[project]` table, optional dependency
  groups (`[ai]`, `[encryption]`, `[mcp]`, `[all]`), and entry points.

### Fixed: Data Safety (P2)

- **`save_bookmarks` lock race**: lock now held through `storage.save()`.
  (`managers/bookmarks.py`)
- **`remove_tag` was case-sensitive** while `add_tag` was not. Now both are
  case-insensitive. (`models/bookmark.py`)
- **`get_stale_bookmarks` ignored its `days` parameter**. (`managers/bookmarks.py`)
- **Search returned all bookmarks for empty query**. Now returns `[]`.
  (`search.py`)
- **Date filter included bookmarks with unparseable timestamps**. Now
  excludes them. (`search.py`)
- **`restore_backup` destroyed current data without safety net**: now
  creates a pre-restore backup. (`core/storage_manager.py`)
- **`decrypt_file` could overwrite source**: added src≠dst validation.
  (`services/encryption.py`)
- **TagManager had no thread safety**: added `RLock`. (`managers/tags.py`)
- **Importers allowed intra-file duplicates**: added `_dedup_bookmarks`.
  (`importers.py`)

### Fixed: Security

- **Snapshot banner HTML injection**: URL now escaped with `html.escape()`.
  (`services/snapshot.py`)
- **Prompt injection via unsanitized bookmark data**: added
  `sanitize_for_prompt()` utility. (`utils/safe.py`, `services/ai_tools.py`)
- **Ollama URL SSRF**: non-localhost URLs now rejected. (`ai.py`)
- **Runtime pip install supply chain risk**: `ensure_package` no longer
  auto-installs; shows clear install instruction. (`ai.py`)
- **thum.io screenshot API privacy**: now opt-in via
  `screenshot_api_enabled` setting. (`services/web_tools.py`)

### Improved

- **Duplicate-at-save-time detection**: `add_bookmark_clean` and MCP
  `add_bookmark` now return the existing bookmark with `already_exists: true`
  instead of silently returning None. (`managers/bookmarks.py`, `mcp_server.py`)
- **RAG citation validation**: hallucinated `[#cN]` tokens referencing
  non-existent chunks are stripped. (`services/rag_chat.py`)
- **Constants side-effect cleanup**: directory creation deferred to
  `ensure_directories()` called from entry points only. (`constants.py`,
  `launcher.py`, `cli.py`, `mcp_server.py`)
- **Tag linter no-op line removed**. (`services/tag_linter.py`)
- **Dead `_extract_text` conditional fixed**. (`services/web_tools.py`)
- **ROADMAP consolidated** as single source of truth with 60 prioritized
  items. Old `ROADMAP.md` + research plan merged.

## [v6.0.0] - 2026-04-19

Major release. Adds 18 new backend service modules and 20 new CLI
subcommands, informed by a competitive landscape analysis of the OSS
bookmark ecosystem (see `docs/COMPETITIVE_RESEARCH.md`). Every new
capability is gated behind optional dependencies that degrade gracefully
when missing, so the existing v5.x feature set keeps working with no
extra installs.

### Added: AI / search

- **Local semantic search** (`services/embeddings.py`,
  `services/vector_store.py`). Three-backend embedder chain: fastembed →
  model2vec → sentence-transformers. Vector store prefers LanceDB; falls
  back to in-memory JSON cosine. Stores chunked text with char-offset
  anchors for citation-aware summaries.
- **Hybrid keyword + semantic search via Reciprocal Rank Fusion**
  (`services/hybrid_search.py`). Fuses BOP's existing FTS-style
  SearchEngine with the vector store using k=60 RRF. Falls back to
  keyword-only when no embeddings.
- **Citation-aware AI summarizer** (`services/citation_summarizer.py`).
  LLM emits inline `[#cN]` citation tokens that resolve to specific text
  spans within the source. Each citation carries `chunk_id` plus
  `char_start`/`char_end` offsets so the UI can deep-link to the
  supporting span. Trust-building, deeply differentiated.
- **Conversational RAG over collections** (`services/rag_chat.py`).
  Single-turn first; multi-turn history capped to keep prompts bounded.
  Supports restricting retrieval to a subset of bookmark IDs.
- **NL → structured query translator** (`services/nl_query.py`). Schema-
  bounded LLM call fills a typed `StructuredQuery` (tags, dates, content
  type, domains, semantic seed); validated and executed locally against
  the bookmark manager. Never runs LLM-generated SQL. Falls back to a
  small heuristic when no AI is configured.
- **All 5 AI clients gained a `complete(prompt, system, max_tokens,
  temperature)` method** (OpenAI, Anthropic, Google Gemini, Groq,
  Ollama) so the new RAG / summarization / NL-query features can use the
  user's existing provider config.
- **Hybrid duplicate detector** (`services/dup_hybrid.py`). Three-pass
  layered detection: URL canonical → 64-bit SimHash (k=3 Hamming) →
  embedding cosine ≥ 0.92. Surfaces a review queue with method and
  confidence per group; never auto-merges.

### Added: Content & preservation

- **Trafilatura-based ingest pipeline** (`services/ingest.py`). At save
  time extracts main article text, computes reading time, language
  (lingua), and content type (article / video / code / paper / audio /
  social / discussion). Falls back to BS4 + heuristics when trafilatura
  is unavailable. Stores extracted text per-bookmark for reuse by
  embedding, summarization, and chat.
- **Single-file HTML snapshot archiver** (`services/snapshot.py`).
  Three-backend chain: `monolith` Rust binary → `single-file` Node CLI →
  pure-Python BS4 inliner that embeds CSS, images (as data URIs), and
  fonts. 25 MB hard ceiling per snapshot. Records `snapshot_path`,
  `snapshot_size`, `snapshot_at` on the Bookmark.
- **Per-bookmark ZIP exporter** (`services/zip_export.py`,
  Readeck-style). Each bookmark exports as a portable ZIP containing
  `metadata.json` + `notes.md` + `snapshot.html` (if captured) +
  `extracted.txt` (if ingested). Whole-collection mode bundles every
  per-bookmark ZIP into one file for easy backup.
- **Encrypted-DB toggle** (`services/encryption.py`). Optional AES-256-GCM
  with PBKDF2-HMAC-SHA256 (480 000 iterations, NIST SP 800-132 floor)
  over arbitrary JSON files. Adds `encrypt`/`decrypt` CLI subcommands.

### Added: Organization

- **Tag normalization linter** (`services/tag_linter.py`). Detects near-
  duplicate tags, casing drift, and singular/plural variants. Knows 14
  canonical aliases (`py`/`py3`/`python3` → `python`, `js` → `javascript`,
  `k8s` → `kubernetes`, etc.). Surfaces a review queue with suggested
  merges; `--apply` merges with one command. Goes beyond Karakeep's
  enforcement-only approach by working retrospectively on already-
  imported tag chaos. Tested on 4 840 real bookmarks.
- **Read-later queue** as a first-class boolean field on the Bookmark
  model (not a tag). New `read_later`, `read_later_position` fields.
  `services/read_later.py` exposes enqueue / dequeue / reorder / peek /
  complete operations.
- **Flows / research-trail manager** (`services/flows.py`). Ordered,
  annotated bookmark sequences (Grimoire-inspired). Each Flow has steps
  with per-step notes; bookmarks are stamped with `flow_id` and
  `flow_position`. Persisted to `~/.bookmark_organizer/flows.json`.
- **Daily digest service** (`services/digest.py`). Five-section view:
  on-this-day, this-week-last-year, rediscover (random older saves),
  read-later top, stale-but-loved (frequently visited but unopened
  recently). Shaarli-inspired.
- **RSS / Atom feed ingestor** (`services/rss_feeds.py`) with per-feed
  AI tagging modes (PREDEFINED / EXISTING / AUTO_GENERATE / DISABLED) +
  default static tags. Solves the missing layer that both Karakeep #833
  and Linkwarden #956 have open. Stdlib-only XML parser; tracks seen
  GUIDs to avoid re-import.

### Added: Reliability

- **Scheduled dead-link scanner** (`services/dead_link_scanner.py`).
  Background daemon that periodically scans the library and persists
  broken/redirected URLs to a queue. Configurable interval and
  "only-unchecked-for-N-hours" filter. Brings BOP up to LinkAce parity.
- **5 new importers** (`importers_extra.py`): Pocket export
  (HTML + JSON), Readwise Reader CSV, Pinboard JSON, Instapaper CSV,
  Reddit Saved JSON. Positions BOP as the universal landing pad after
  Pocket's July 2025 shutdown.

### Added: Integration

- **MCP server** (`mcp_server.py`). Stdio transport. Exposes 15 tools:
  list_bookmarks, get_bookmark, search_bookmarks, semantic_search,
  hybrid_search, add_bookmark, list_tags, list_categories,
  get_extracted_text, chat_with_collection, summarize_bookmark,
  daily_digest, list_dead_links, list_flows, get_flow. Run with
  `python -m bookmark_organizer_pro.mcp_server`. **No OSS bookmark
  manager exposes itself as MCP today**, so this is a first mover. Makes BOP a
  first-class citizen for MCP-compatible clients.

### Added: CLI

- 20 new subcommands: `ingest`, `snapshot`, `embed`, `semantic`,
  `hybrid`, `summarize`, `chat`, `ask`, `lint-tags`, `dups`, `scan`,
  `digest`, `flow`, `feed`, `import-pocket`, `import-readwise`,
  `import-pinboard`, `import-instapaper`, `import-reddit`, `zip-export`,
  `encrypt`, `decrypt`, `read-later`, `mcp-server`.

### Changed: Bookmark model

Extended with v6 fields (all default-empty, fully backward-compatible
with v5.x JSON): `read_later`, `read_later_position`, `snapshot_path`,
`snapshot_size`, `snapshot_at`, `extracted_text_path`, `content_type`,
`sentiment`, `flow_id`, `flow_position`, `embedding_model`,
`embedding_dim`. `from_dict` round-trips all new fields with defensive
coercion.

### Changed: Storage

New per-feature directories under `~/.bookmark_organizer/`:
`snapshots/`, `extracted/`, `embeddings/`, `exports/`. New JSON files:
`flows.json`, `feeds.json`, `dead_links.json`. Existing bookmark files
unchanged.

### Documentation

- `docs/COMPETITIVE_RESEARCH.md`: 2 200-word competitive landscape
  analysis covering Karakeep, Linkwarden, Linkding, Shiori, Wallabag,
  Readeck, Buku, Floccus, Tab Stash, Stash, Reor, KaraKeep HomeDash, plus
  AI/RAG state-of-the-art (EmbeddingGemma, model2vec, lancedb, MCP,
  citation-aware RAG). Top-20 prioritized improvement list informed v6.
- `requirements.txt` extended with optional v6 deps (trafilatura,
  fastembed, lancedb, cryptography, mcp) using Python version markers.
- Local working notes rewritten for v6.

## Repository reorganization before v6.0.0 - 2026-04-19

### Changed
- **Repository organization**: moved source assets to `assets/`, build helpers to
  `scripts/`, PyInstaller metadata to `packaging/`, and added
  `docs/REPOSITORY_STRUCTURE.md` as the canonical layout guide.
- **Build hygiene**: PyInstaller, local build scripts, CI, and README build
  instructions now use `packaging/bookmark_organizer.spec`; generated
  `build/`, `dist/`, pytest cache, and bytecode outputs are ignored and safe to
  delete.
- **Developer workflow**: added `.gitattributes`, pytest configuration, a safe
  `scripts/clean_workspace.py` cleanup helper, and architecture notes that make
  the next `main.py` extractions explicit.
- **Architecture cleanup**: moved dependency discovery/install logic and shared
  runtime helpers out of `main.py` into package utilities, keeping the desktop
  entry point focused on UI orchestration.
- **Dead-code cleanup**: removed unused legacy dialog and dictionary helpers
  from `main.py`.

## [v5.2.2] - 2026-04-19

### Changed: Reliability & UX Hardening Pass
Large audit across backend and UI. 14 files touched, 2,116 insertions, 633
deletions.

- **Data/config validation**: stricter input validation across AI configs,
  bookmark and category models, and search queries. Defensive `from_dict`
  paths reject malformed payloads without crashing the app.
- **Atomic persistence**: storage writes hardened against partial writes and
  concurrent access; safer path handling.
- **Network safety**: additional SSRF and open-redirect guards in
  `url_utils`, `utils/metadata`, and `link_checker`. Timeouts and bounds
  tightened.
- **Import/export escaping**: importers re-audited for entity handling and
  field sanitization across all supported formats.
- **Category repair**: `CategoryManager` now recovers from corrupted or
  inconsistent category trees instead of failing to load.
- **Search edge cases**: query parser hardened against malformed tokens and
  pathological inputs.
- **Premium UI feedback paths**: UI reliably surfaces success/error state
  through the embedded log/toast paths instead of silent failures.
- **Regression coverage**: `tests/test_core.py` expanded (+166 lines)
  covering the new hardening paths.

### Build
- Version bumped to 5.2.2 across `main.py`, `bookmark_organizer_pro/constants.py`,
  `bookmark_organizer.spec`, and `version_info.txt`.

## [v5.2.1] - 2026-04-19

### Changed
- **Repo cleanup**: Renamed `bookmark_organizer_pro_v4.py` → `main.py`. The `_v4`
  suffix was legacy from the v4.x line and implied the existence of v1/v2/v3
  variants that never existed in the current tree. The modular
  `bookmark_organizer_pro/` package is the canonical backend; `main.py` is a
  thin(-ish) UI entry point that imports from it.
- `bookmark_organizer.spec` now points at `main.py` and carries the current
  `APP_VERSION = "5.2.0"` (was stuck at `4.1.0`).
- `version_info.txt` bumped from `4.6.0.0` → `5.2.0.0` so PyInstaller-built
  binaries report the correct Windows version metadata.
- README, local working notes, and all docs updated to reference `main.py`.

## [v5.2.0] - 2026-04-19

### Fixed
- **HTML entity decode in imports**: Titles like `Love, Death &amp; Robots` now
  display correctly as `Love, Death & Robots`. Applied `html.unescape()` to
  titles, URLs, folder names, and tags in all HTML-parsing importers
  (Netscape, Pocket, Raindrop, OPML).
- Right Analytics sidebar widened 300 → 360px to prevent header clipping at
  115% default zoom.
- Left sidebar widened 280 → 320px for consistent breathing room.

## [v5.1.0] - 2026-04-19

### Added
- Ollama local LLM support: server URL field + auto-detect models in AI
  settings dialog. Model catalog expanded to include llama3.3, qwen3, phi4,
  gemma3, deepseek-r1, mixtral, codellama, command-r.

### Changed
- Default zoom bumped 100% → 115% for better readability on high-DPI displays.
- Zoom scaling now applies to ALL text (Tk named fonts + custom FONTS system)
  so default launch is no longer cramped.

## [v4.10.0] - 2026-04-18

### Removed
- **2,558 lines of dead code**: `BookmarkOrganizerApp` (1,566 lines) and
  `EnhancedBookmarkOrganizerApp` (992 lines), neither of which was instantiated.
  `FinalBookmarkOrganizerApp` is the sole production class.
- Main file: 21,127 → 18,569 lines.

### Added
- **`requirements.txt`**: Standard dependency file for pip/venv workflows.
- **GitHub Actions CI/CD** (`.github/workflows/build.yml`): PyInstaller builds
  for Windows/macOS/Linux triggered on tag push and manual dispatch. Auto-uploads
  release artifacts.
- **Import from Browser**: Import button now shows a menu with "Import from
  File..." plus auto-detected browsers (Chrome, Firefox, Edge, Brave). Imports
  bookmarks directly from the browser's profile data.
- **Search placeholder text**: "Search bookmarks... (Ctrl+F)" shown in muted
  text, clears on focus, restores on blur if empty.

### Changed
- **Theme dropdown**: Shows display names (e.g., "GitHub Dark") with dark/light
  indicators and active checkmark instead of raw internal keys.
- **Drag-drop import area**: Collapses to a compact "Import more..." link after
  first successful import, saving sidebar space.

## [v4.9.0] - 2026-04-18

### Changed -- Premium UX Polish Pass

**Empty State**
- Beautiful centered empty state when 0 bookmarks exist: large icon, heading,
  subtitle, two CTA buttons (Import Bookmarks / Add Bookmark), and a tip about
  drag-and-drop. Replaces the previous blank treeview.
- Empty state auto-hides when bookmarks are loaded, auto-shows when all removed.

**Toast Notification System**
- New `ToastNotification` class: non-blocking, auto-dismissing, stacking toasts
  that appear top-right with colored icon strips (success=green, error=red,
  warning=amber, info=blue).
- Import completion, link check results, and duplicate check feedback now use
  toasts instead of modal `messagebox.showinfo()` dialogs.

**Category Sidebar**
- Category items now use frame-based rows with separate name label and count
  badge (pill-style, `bg_tertiary` background).
- Hover effect applies to the entire row including the count badge.
- Count badges only shown when count > 0 (cleaner zero state).

**Font Consistency**
- Replaced all hardcoded `("Segoe UI", ...)` font references with the
  centralized `FONTS` system (FONTS.header, FONTS.small, FONTS.body).
- Search icon, clear button, sidebar headers, treeview headings all unified.

**Build Metadata**
- Author: "Bookmark Organizer Team" -> "SysAdminDoc"
- Website: placeholder URL -> actual GitHub repo URL
- Build date: "January 2026" -> "April 2026"

### Fixed
- `Image.Image` type hints quoted to prevent `AttributeError` when Pillow is
  not yet imported at class definition time (startup crash on fresh installs).

## [v4.8.0] - 2026-04-18

### Changed: Categorization Coverage Expansion Phase 3
Expanded DEFAULT_CATEGORIES from 1,583 → **1,963 patterns** (+380, +24%).

**Categories expanded:**
| Category | Before | After | Added |
|----------|--------|-------|-------|
| Sports | 10 | 60 | Pro leagues, fantasy, betting, stats, soccer |
| Automotive | 9 | 60 | 15 brands, parts stores, reviews, EV sites |
| Food & Dining | 11 | 62 | Recipes, grocery chains, meal kits, delivery |
| Education | 17 | 64 | MOOCs, .edu catch-all, textbooks, K-12, certs |
| Social Media | 17 | 36 | Messaging, photo social, link-in-bio |
| Gaming | 39 | 58 | Mod sites, retro, reviews, keywords |
| Entertainment | 107 | 130 | Podcasts, anime/manga, streaming keywords |
| Travel | 37 | 54 | Car rental, cruises, keywords |
| Reference | 53 | 68 | Calculators, converters, keywords |
| + 10 more cats | n/a | n/a | Keyword fallbacks added |

**Keyword fallback additions (~100):**
Added `keyword:` patterns to 20+ categories that previously relied only on
domain matching. Covers: shopping intent (coupon, promo code, deal), health
(symptoms, treatment, fitness), education (how to, learn, study guide),
entertainment (podcast, stream, anime), government (legislation, public
record), development (open source, npm package, source code), and more.

## [v4.7.0] - 2026-04-18

### Changed: Modular Extraction Phase 2
Extracted ~2,010 lines from the 22,924-line main file into 5 new package modules:

**New modules:**
```
bookmark_organizer_pro/
├── ai.py           # AI providers: OpenAI, Anthropic, Google, Groq, Ollama
│                   #   AIConfigManager, AIClient hierarchy, ensure_package
├── search.py       # SearchQuery, SearchEngine, FuzzySearchEngine
│                   #   levenshtein_distance, fuzzy_match
├── importers.py    # BrowserProfileImporter (Chrome/Firefox/Edge/Brave)
│                   #   PocketImporter, RaindropImporter, OPMLExporter
│                   #   TextURLImporter, OPMLImporter, OneTabImporter
│                   #   NetscapeBookmarkImporter
├── link_checker.py # LinkChecker with redirect detection
└── url_utils.py    # URLUtilities (redirect resolver, HTTPS upgrade,
                    #   affiliate detection, canonical URL)
```

**Migration impact:**
- Main file: 22,924 → 20,914 lines (~2,010 lines extracted)
- Package exports: 57 → 83 public names
- Zero behavioral changes. All imports resolved via package

### Fixed
- README clone URL (was `yourusername`, now `SysAdminDoc`)
- `.gitignore` removed `*.spec` that was blocking PyInstaller spec tracking
- AI client `print()` calls replaced with `log.error()`
- Importer `print()` calls replaced with `log.error()`

## [v4.6.0] - 2026-04-18

### Changed: Massive Categorization Coverage Expansion
Expanded DEFAULT_CATEGORIES from 892 → **1,583 patterns** (+77%). Measured
against a real-world export of 5,293 bookmarks:

- **Before**: 31.4% uncategorized (1,660 bookmarks)
- **After**: 15.7% uncategorized (832 bookmarks)
- **Improvement**: coverage jumped from 68.6% → **84.3%**

Added ~700 new patterns covering:
- **AI**: grok, notebooklm, openrouter, klingai, tattooai, prompts.chat,
  bitlife, otter, lenso, copyseeker, apollo, jobo.world, venice, phind, you.com
- **SysAdmin & IT**: cisco, juniper, fortinet, sonicwall, sophos, meraki,
  nirsoft, ntlite, autoit, autohotkey, christitus, nexttechconsultants,
  teamlogicit, zoom, webex, logmein, netgate, pfsense, avast forums
- **News**: local stations (whio), alternative (infogalactic,
  bellingcat, dailywire, mises), science (nuclearsecrecy, phys.org)
- **Weather**: cira.colostate, weatherwise, velocityweather, pivotalweather
- **Health**: 2020imaging, compassphs, covid19criticalcare,
  anthem, mymoffitt, weasis, osirix, radiant
- **Shopping**: rei, kuhl, patagonia, thefurniturewarehouse, secretlab,
  laserpointerpro, extraspace storage, northerner
- **Finance**: wpcuonline, achievacu, creditonebank, tiaa, geico, anthem,
  kraken, binance, bitbo, finviz, marketwatch, coingecko
- **Career**: careerplug, jobs.net, kellycareernetwork, workday, greenhouse,
  lever, angel.co, wellfound, weworkremotely, flexjobs
- **Downloads**: fmhy, lookmovie, couchtuner, filenext, rapidgator,
  getintopc, igg-games, skidrow, downr, audfree
- **Entertainment**: uflix, thetvapp, m4uhd, publiciptv, kapwing, storyblocks,
  pandora, bensound, groovedrumming
- **Forums**: patriots.win, kiwifarms, 16chan, ar15.com, forum.avast
- **Real Estate**: hotpads, appfolio, forrent, homes.com, loopnet, costar
- **Google/Microsoft catch-alls**: `domain:google.com` as Productivity
  fallback (specific subdomains still match their proper categories first),
  chrome.google.com for extensions
- **Keyword fallbacks**: remote desktop, web hosting, VPS, backup solution,
  file sharing, cloud storage, virtual machine, pfsense, print driver,
  bitcoin price, crypto, stock price, mortgage, zestimate, careers at,
  ai generator, prompt engineering, and more

### Fixed
- `whio.com`, `kuhl.com`, `covid19criticalcare.com`, `grok.com`, `arcgis.com`,
  `sysadmindoc.github.io` and many others now categorize correctly (were
  falling through to uncategorized)

## [v4.5.0] - 2026-04-18

### Changed: Modular Architecture Refactor
Broke the 25,310-line monolithic file into a proper Python package plus a
thinner UI + wiring file. Backend infrastructure now lives in `bookmark_organizer_pro/`.

**New package structure:**
```
bookmark_organizer_pro/
├── __init__.py            # Package-level re-exports (57 public names)
├── constants.py           # APP_NAME, paths, platform detection
├── logging_config.py      # AppLogger singleton + global `log`
├── utils/
│   ├── safe.py            # safe_int, safe_float, safe_json_loads, clamp, etc.
│   ├── validators.py      # validate_url, validate_path
│   ├── url.py             # normalize_url + TRACKING_PARAMS (60+ entries)
│   ├── metadata.py        # fetch_page_metadata, wayback_check, wayback_save
│   └── health.py          # calculate_health_score, merge_duplicate_bookmarks
├── models/
│   ├── bookmark.py        # Bookmark dataclass
│   ├── category.py        # Category dataclass
│   └── tag.py             # Tag dataclass
├── core/
│   ├── pattern_engine.py  # PatternEngine
│   ├── storage_manager.py # StorageManager (atomic writes, backups)
│   ├── category_manager.py # CategoryManager + CATEGORY_ICONS + get_category_icon
│   └── default_categories.py # DEFAULT_CATEGORIES (892 patterns, 32 categories)
└── io_formats/
    └── xbel.py            # XBELHandler
```

**Migration impact:**
- Main file: 25,310 → 22,923 lines (~2,400 lines extracted)
- Main file now imports from the package; all existing UI code unchanged
- External consumers can `from bookmark_organizer_pro import Bookmark, normalize_url, ...`
- 892 categorization patterns preserved
- Zero behavioral changes. All tests pass, all pattern matches identical

**Kept in main file (intentionally, due to tight UI coupling):**
- UI classes (BookmarkOrganizerApp, dialogs, views, ~100 classes)
- BookmarkManager, TagManager (reference UI callbacks)
- FaviconManager, LinkChecker (tied to UI progress callbacks)
- AI provider clients (tied to UI cost tracker)

## [v4.4.0] - 2026-04-18

### Added
- **Soft Delete / Trash**: `soft_delete_bookmark()`, `restore_from_trash()`, `get_trash()`, `empty_trash()`. Bookmarks go to a recoverable trash instead of permanent deletion. Inspired by LinkAce (1K+ stars)
- **LinkChecker Redirect Detection**: Detects HTTP redirects during link checking, stores final URL + redirect chain in custom_data. `get_redirected_bookmarks()` lists affected bookmarks, `fix_redirect()` updates URL to final destination. Inspired by bookmarks-organizer (209 stars) and TidyMark (196 stars)
- **Random Bookmark Rediscovery**: `get_random_bookmark()` returns a random bookmark for rediscovering forgotten saves. Inspired by Buku (7.1K stars)
- **Batch Metadata Refresh**: `batch_refresh_metadata()` re-fetches titles/descriptions/favicons for all bookmarks using ThreadPoolExecutor (configurable 1-10 workers). Progress callback support. Inspired by Buku's multi-threaded DB refresh
- **Auto-Clean URL on Add**: `add_bookmark_clean()` strips tracking params, normalizes URL, auto-categorizes, and checks for duplicates in one call. Inspired by Shaarli's transparent UTM stripping
- **XBEL Import/Export**: `XBELHandler.export()` and `XBELHandler.import_from_xbel()` support XML Bookmark Exchange Language, a standard interchange format. Round-trip preserves titles, URLs, categories, tags, descriptions, and dates. Atomic file writes. Inspired by Buku (supports 7 formats)

### Changed
- LinkChecker now tracks redirect chains (stores redirect_url, redirect_count, redirect_chain per bookmark)
- Netscape importer error logging uses `log.error()` instead of `print()`

## [v4.3.0] - 2026-04-18

### Added
- **URL Normalization Engine**: Academic-grade URL canonicalization (RFC 3986 + web heuristics). Strips 60+ tracking parameters, normalizes scheme/host/port/path, removes fragments, sorts query params, strips www prefix, removes default index files. Based on ACM CIKM 2009 research on URL normalization for de-duplication
- **Page Metadata Fetcher**: `fetch_page_metadata(url)` auto-fetches title, meta description, and favicon URL from live pages. Handles both `name` and `property` meta attributes, resolves relative favicon paths
- **Wayback Machine Integration**: `wayback_check(url)` queries archive.org API for existing snapshots; `wayback_save(url)` submits pages for archival. Inspired by Linkwarden/Shiori
- **Bookmark Health Scoring**: `calculate_health_score(bookmark)` returns 0-100 score based on 7 factors: link validity (40pts), title quality (10pts), description/notes (10pts), tags (10pts), recency (10pts), staleness (10pts), categorization (10pts). Inspired by Hoarder's health monitoring
- **Smart Duplicate Merger**: `merge_duplicate_bookmarks()` combines duplicate entries keeping best title, earliest created date, latest visit, combined tags (union), longest description, summed visit counts, and best favicon. Inspired by BrowserBookmarkChecker and Buku
- **BookmarkManager.merge_duplicates()**: One-call method to find and merge all duplicates with dry-run support
- **BookmarkManager.get_health_scores()**: Returns all bookmarks with health scores, sorted worst-first
- **BookmarkManager.fetch_metadata_for_bookmark()**: Updates a bookmark's title/description/favicon from the live URL
- **BookmarkManager.check_wayback()** / **save_to_wayback()**: Wayback Machine check and save per bookmark

### Changed
- `find_duplicates()` now uses the new `normalize_url()` canonicalization instead of simple path-only stripping. Catches far more duplicates (http vs https, www vs non-www, tracking params, sorted query params)
- `import_html_file()` now normalizes URLs before duplicate checking
- `import_json_file()` now normalizes URLs before duplicate checking

## [v4.2.0] - 2026-04-18

### Added
- 5 new categories: SysAdmin & IT, Weather & Meteorology, Downloads & Torrents, Media Production & Design, Software & Customization, Productivity & Tools
- 894 categorization patterns (up from ~150) across 32 categories
- Expanded icon mapping with 65+ keyword-to-emoji associations
- Domain patterns for 500+ popular websites derived from real-world bookmark analysis

### Changed
- PatternEngine domain matching now uses proper suffix matching instead of substring (fixes false positives like `t.co` matching inside `reddit.com`)
- Government & Legal `.gov` pattern uses regex to prevent false matches
- Redirects & Shorteners patterns converted to `domain:` type for precision
- Categories expanded from 27 to 32 with comprehensive pattern coverage

### Fixed
- Domain matching bug: `domain:t.co` no longer falsely matches `reddit.com`
- Plain pattern `redirect.` no longer catches unrelated URLs
- StorageManager: atomic write via os.replace() prevents data loss on Windows
- Bookmark ID: os.urandom() for true uniqueness instead of collision-prone time+hash
- Bookmark.from_dict(): validates URL is non-empty
- StorageManager.load(): skips individual corrupt entries instead of failing entire load
- SearchQuery: domain filter uses suffix matching, tag filter uses exact match
- HTML import: decodes HTML entities in titles, normalizes URLs for dedup
- JSON import: per-item error handling with logging
- HTML export: escapes tag values in TAGS attribute
- JSON export: atomic write via temp file + os.replace()
- Backup rotation: handles unlink failures gracefully
- Replaced print() error calls with structured log.error()

## [v4.1.0] - 2026-01

- Initial public release
- Multi-format import (HTML, JSON, CSV, OPML, TXT)
- AI-powered categorization (OpenAI, Anthropic, Google, Groq, Ollama)
- 10+ built-in themes
- Advanced search with boolean operators
- Undo/redo command stack
- System tray integration
- Favicon caching
- Automatic backups

## Roadmap archive: 2026-08-10 (ROADMAP.md)

<details>
<summary>Original roadmap snapshot</summary>

```markdown
# Roadmap: Bookmark Organizer Pro

Date: 2026-07-29

## Research-Driven Additions

### P1: Next

- [ ] R-89 (P1): Make the bookmark table correct and semantically accessible
  Why: The default virtual table lacks native-table semantics and currently exposes render/sort defects including a stray glyph and display-string date ordering.
  Evidence: `bookmark_organizer_pro/ui/treeview.py::VirtualBookmarkSheet`, `bookmark_organizer_pro/ui/treeview.py::SortableTreeview`, bookmark-list presenters; WCAG 2.2; WAI-ARIA table pattern; Windows accessibility testing guidance.
  Touches: virtual/native table adapters, row model and sort keys, keyboard/focus/status announcements, accessibility and visual tests.
  Acceptance: Sorts use typed source values with deterministic tie-breakers; no phantom cells/glyphs appear; row/column headers, selection, position, sort state, empty/loading/error state, and available actions are exposed through an inspectable semantic fallback; all table operations work keyboard-only and match native-table results.
  Complexity: L

- [ ] R-90 (P1): Turn visual captures into defect-detecting assertions
  Why: The 22-case matrix completes while graph, editor, popup-helper, About-footer, and theme defects remain visible in its own captures.
  Evidence: `tests/test_visual_regression_smoke.py`, `bookmark_organizer_pro/ui/graph_view.py`, `bookmark_organizer_pro/ui/widget_bookmark_editor.py`, `bookmark_organizer_pro/ui/about.py`, `browser-extension/popup.css`, and 2026-07-29 dark/light/DPI captures.
  Touches: affected UI components, layout/theme tokens, visual test assertions/baselines, screenshot documentation.
  Acceptance: Graph label/help clipping, bookmark-editor/footer overlap, dark-combobox mismatch, popup-helper truncation, and missing About footer actions are fixed at 1280×720, 1540×980 at 125%, and 1920×1080 in light/dark themes; tests assert critical geometry, contrast/token use, and visible labels before any baseline comparison. R-89 owns virtual-table correctness; R-96 owns extension category/search states.
  Complexity: M

- [ ] R-91 (P1): Make documented scripts hermetic and observable
  Why: Direct clean-shell invocations of package and extension scripts fail on package imports, and long end-to-end runs lack bounded phase feedback.
  Evidence: `scripts/package_contract_audit.py`, `scripts/build_extension.py`, extension E2E scripts, README/release commands.
  Touches: script entry points/import bootstrap or module wrappers, command documentation, subprocess contract tests, CI timeouts/progress.
  Acceptance: Every documented command succeeds from a clean checkout shell without manual `PYTHONPATH`; subprocess tests execute the literal documentation; long tests print named phases, enforce per-phase and total watchdogs, preserve failure artifacts, and terminate child processes cleanly.
  Complexity: M

- [ ] R-92 (P1): Align runtime, updater, About, and release documentation with shipped behavior
  Why: dependency/runtime claims, updater installation text, hard-coded About metadata, screenshots, and signing language do not consistently match the package or governing unsigned-release policy.
  Evidence: `README.md`, `pyproject.toml`, verified requirements lock, updater docs, About UI, release checklist/assets, `Roadmap_Blocked.md`.
  Touches: README/release/update docs, About metadata provider, screenshot generation, packaging/release contract tests.
  Acceptance: One generated metadata source supplies version/build/runtime facts to package, About, and release docs; optional dependency names match install extras; updater docs describe only informational checks while application remains blocked; all signing instructions/gates are removed; after R-90, fresh screenshots pass the visual matrix; a docs test runs every supported command.
  Complexity: M

- [ ] R-93 (P1): Audit all user-visible strings through the localization pipeline
  Why: the current i18n check passes while visible Python and extension JavaScript strings can bypass registered translation sinks.
  Evidence: `bookmark_organizer_pro/i18n.py`, `locale/bop.pot`, `tests/test_i18n.py`, browser-extension sources; Chrome i18n API.
  Touches: i18n extractor/audit, Python UI strings, extension `_locales` and runtime messages, translator guidance, tests.
  Acceptance: Static auditing recognizes every approved desktop and extension translation API and fails on unregistered visible literals; catalogs include context/placeholders/plurals, pseudolocalization runs in both surfaces, layout tests cover expansion, and missing keys fall back visibly without raw identifiers.
  Complexity: L

- [ ] R-94 (P1): Add end-to-end assistant cancellation and failure budgets
  Why: long AI operations have no uniform Stop contract across UI workers, streaming clients, retries, caches, and job history.
  Evidence: AI UI/client services and `bookmark_organizer_pro/services/job_ledger.py`; Joplin PR #15946 and PR #15944.
  Touches: provider interfaces, AI workers/dialogs, retry policy, job ledger, partial-output/cache handling, cancellation tests.
  Acceptance: Every AI operation exposes Stop, propagates one cancellation token through network/stream/retry layers, closes resources within a tested deadline, records `cancelled` separately from failure, never caches partial output, and caps attempts, elapsed time, input tokens/characters, and output size with actionable UI errors.
  Complexity: L

- [ ] R-95 (P1): Wire scheduled snapshots into lifecycle and recovery
  Why: The former R-24 completion claim is not reachable: `auto_snapshot.py` and its saved interval exist without a verified application lifecycle that restores, runs, pauses, and recovers the scheduler.
  Evidence: `bookmark_organizer_pro/services/auto_snapshot.py`, snapshot settings, lifecycle mixins, snapshot failure/history services, `CHANGELOG.md`.
  Touches: lifecycle/settings UI, scheduler, job ledger, snapshot history/failure UI, shutdown and clock-control tests.
  Acceptance: Enabling a schedule persists and starts one scheduler; restart restores it; disable/shutdown cancels it; overlapping runs are coalesced; offline/retryable failures use bounded backoff and remain visible; deterministic-clock tests prove due selection, restart, pause, retry, and no duplicate capture.
  Complexity: M

### P2: Later

- [ ] R-96 (P2): Clarify extension category and search states
  Why: capture can show a blank default-category affordance, while search lacks explicit loading/no-results/error announcements and robust accessible state.
  Evidence: `browser-extension/popup.html`, `browser-extension/popup.js`, `browser-extension/sidepanel.html`, `browser-extension/sidepanel.js`, visual captures; Chrome bookmarks/storage/i18n APIs.
  Touches: extension popup/options/shared scripts and styles, locale catalogs, browser-extension tests.
  Acceptance: The effective default category is always named and distinguishable from “no category”; category changes persist atomically; debounced search exposes loading, result count, no-results, and error states via live regions; controls have names/descriptions/focus order and remain usable at 200% zoom.
  Complexity: M

- [ ] R-97 (P2): Generate shell completions from CLI parser truth
  Why: The former R-77 completion claim has drifted: hand-maintained files omit 15 parser commands and advertise an invalid `flow delete` command.
  Evidence: `bookmark_organizer_pro/cli.py`, `scripts/completions/bop.bash`, `scripts/completions/bop.zsh`, `scripts/completions/bop.fish`, `CHANGELOG.md`.
  Touches: CLI command model, Bash/Zsh/Fish completion generation, docs, generated-file contract tests.
  Acceptance: One parser-derived command/option model generates all supported shells; a contract test compares every parser path and choice to generated completions, rejects nonexistent paths, and verifies quoting for spaces/non-ASCII values.
  Complexity: S

- [ ] R-98 (P2): Replace the benchmark gate with bounded realistic workloads
  Why: the documented direct command fails on imports and the repaired 500-add case exceeds two minutes, so it cannot provide timely regression signal.
  Evidence: `benchmarks/bench_core.py --gate` execution on 2026-07-29; bookmark manager/storage APIs.
  Touches: benchmark seeding/fixtures, per-operation timers, thresholds, command docs, optional CI performance job.
  Acceptance: Setup uses bulk deterministic fixtures outside measured regions; startup, load, search, sort, save, dedupe, and incremental add are reported separately at named collection sizes; each case has a watchdog and machine-readable output; a warm/cold baseline completes within an explicitly documented local budget.
  Complexity: M

- [ ] R-99 (P2): Expose YouTube transcript ingestion as an explicit workflow
  Why: The former R-12 completion claim is not reachable: a transcript service exists but users cannot discover, consent to, diagnose, or retry it as part of bookmark enrichment.
  Evidence: `bookmark_organizer_pro/services/youtube_transcript.py`, ingest/reader/job-ledger services, `CHANGELOG.md`.
  Touches: bookmark actions and settings, transcript service, content provenance/model, job history, CLI/MCP parity, tests.
  Acceptance: Eligible YouTube bookmarks offer an opt-in transcript action with language choice and provenance; fetched text is bounded, stored as a distinct derived representation, searchable/rebuildable, and removable; unavailable/private/captionless/rate-limited cases are distinguished and retryable without corrupting existing content.
  Complexity: M

- [ ] R-100 (P2): Persist reader progress and add an in-progress queue
  Why: competing readers make resumption a core state, while this reader does not persist a stable location across sessions/content revisions.
  Evidence: `bookmark_organizer_pro/ui/reader_view.py`; Karakeep PR #2302; Readeck and Readwise Reader.
  Touches: reader-state schema/store, reader UI, bookmark filters/smart collections, migration/export tests.
  Acceptance: Using R-83’s selector contract, the app stores per-bookmark progress with representation digest and update time, restores the nearest valid anchored location, marks unread/in-progress/finished explicitly, offers an in-progress filter, and lets users reset progress; updates are throttled and never overwrite newer state.
  Complexity: M

- [ ] R-101 (P2): Complete accessible tag autocomplete
  Why: `TagEditor.available_tags` is documented as not wired, forcing exact free-text entry despite an existing tag vocabulary.
  Evidence: `bookmark_organizer_pro/ui/widget_controls.py::TagEditor`, bookmark/bulk editor call sites, extension tag input.
  Touches: shared tag suggestion model, desktop TagEditor, bulk/bookmark editors, extension popup, keyboard/accessibility tests.
  Acceptance: Suggestions are case-insensitive, ranked deterministically, exclude selected tags, preserve arbitrary new tags, and announce count/selection; arrow, Enter, Escape, Tab, mouse, paste, non-ASCII, and duplicate handling work consistently in desktop and extension without trapping focus.
  Complexity: M

- [ ] R-102 (P2): Add a per-bookmark local processing timeline
  Why: capture, metadata, snapshot, transcript, embedding, and retry state is spread across stores, making failures hard to diagnose or reverse.
  Evidence: `bookmark_organizer_pro/services/job_ledger.py`, snapshot history/failure stores, local diagnostics; ArchiveBox extractor status; linkding issue #797.
  Touches: read-only timeline projection, bookmark details UI, retry/remove actions, diagnostics, job/history migration tests.
  Acceptance: Bookmark details show chronological local events with operation, backend, state, timestamp, artifact size/digest, and sanitized error; users can retry eligible steps or remove derived artifacts without deleting the bookmark; projection tolerates missing/legacy records and never exposes credentials/content in diagnostics.
  Complexity: L

- [ ] R-103 (P2): Add a global highlights workspace
  Why: annotation CRUD and review scheduling exist per bookmark, but users cannot search, filter, export, or repair highlights across the collection.
  Evidence: `bookmark_organizer_pro/services/reader_annotations.py`, reader UI; Zotero 8; Readwise Reader.
  Touches: highlight query/projection service, desktop workspace, export/CLI/MCP adapters, orphan/review integration, accessibility tests.
  Acceptance: After R-83, a keyboard-accessible workspace filters highlights by text, note, tag, color, bookmark, review status, and orphan status; opens the anchored source; supports batch export and safe delete/undo; and paginates without loading all page content.
  Complexity: L

- [ ] R-104 (P2): Productize organization rules with preview and undo
  Why: `SmartTagManager` contains reusable rule logic but is not a discoverable, auditable product workflow.
  Evidence: `bookmark_organizer_pro/services/organization.py::SmartTagManager`, bulk-tag and recovery infrastructure.
  Touches: versioned declarative rule schema, rule evaluator, preview UI, bulk transaction/undo, import/export, tests.
  Acceptance: Users can define enabled rules from allowlisted predicates/actions, preview exact affected bookmarks and conflicts, apply one atomic batch with undo, inspect last-run counts/errors, and export/import versioned rules; evaluation is deterministic, bounded, and never runs arbitrary code.
  Complexity: L

- [ ] R-105 (P2): Add safe declarative extraction repair rules
  Why: site-specific extraction failures need a repair path, but arbitrary scripts would undermine the existing egress and content-safety boundaries.
  Evidence: `bookmark_organizer_pro/services/extraction_templates.py`, ingest/snapshot services; ArchiveBox configuration; Readeck extraction workflows.
  Touches: extraction-template schema/evaluator, preview UI, per-domain matching, import/export, safety and regression tests.
  Acceptance: A versioned rule can match a normalized host and use allowlisted CSS selectors/attribute/text transforms with strict size/time limits; preview compares default and repaired output before save; invalid selectors fail closed; rules cannot execute code or trigger new origins; fixtures lock repairs to representative pages.
  Complexity: L

### P3: Under Consideration

- [ ] R-106 (P3): Prototype the 2026-07-28 MCP specification and MCP Apps
  Why: `Roadmap_Blocked.md` treats MCP Apps as draft-only, but the final 2026-07-28 specification is published and current FastMCP documentation exposes spec-level UI configuration.
  Evidence: MCP 2026-07-28 specification and security guidance; FastMCP changelog; `pyproject.toml` MCP/FastMCP ranges; `bookmark_organizer_pro/mcp_server.py`.
  Touches: dependency compatibility matrix, MCP server resources/tools, optional AppConfig UI, capability negotiation, fallback and security tests, then the stale blocked entry if validation succeeds.
  Acceptance: An isolated prototype runs the existing MCP contract suite against the minimum and latest allowed dependency versions, negotiates capabilities with both pre-2026-07-28 and final-spec clients, renders one read-only bookmark-search app without broadening scopes or exposing content unexpectedly, and documents a keep/reject decision with measured compatibility evidence.
  Complexity: L
```

</details>
