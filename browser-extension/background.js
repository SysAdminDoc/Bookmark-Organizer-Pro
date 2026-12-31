// Chromium runs this file as a service worker and needs importScripts.
// Firefox loads the same dependencies first through background.scripts.
if (typeof importScripts === "function") {
  importScripts("i18n.js", "shared.js");
  importScripts("credential-vault.js");
}

function storageRemove(keys) {
  if (api.storage.local.remove.length === 1) {
    return api.storage.local.remove(keys);
  }
  return new Promise((resolve, reject) => api.storage.local.remove(keys, () => {
    const error = api.runtime.lastError;
    if (error) { reject(new Error("Legacy credentials could not be removed")); return; }
    resolve();
  }));
}

async function restrictLocalStorageAccess() {
  if (!api.storage.local.setAccessLevel) return;
  try {
    await api.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" });
  } catch {
    // Firefox does not currently expose setAccessLevel. The credential is kept
    // in background-owned IndexedDB there, never in extension local storage.
  }
}

async function initializeCredentialVault() {
  await restrictLocalStorageAccess();
  const legacy = await storageGet({ apiToken: "" });
  const legacyToken = typeof legacy.apiToken === "string" ? legacy.apiToken.trim() : "";
  if (!legacyToken) return;
  await CredentialVault.setToken(legacyToken);
  await storageRemove("apiToken");
}

const credentialReady = initializeCredentialVault();

async function getTrustedConfig() {
  await credentialReady;
  const publicDefaults = {
    apiPort: DEFAULTS.apiPort,
    defaultCategory: DEFAULTS.defaultCategory
  };
  const stored = await storageGet(publicDefaults);
  return normalizeConfig({ ...stored, apiToken: await CredentialVault.getToken() });
}

async function handleTrustedMessage(message) {
  if (!message || typeof message !== "object") return null;
  if (message.type === "bop:get-config") {
    return { ok: true, config: await getTrustedConfig() };
  }
  if (message.type === "bop:set-api-token") {
    await credentialReady;
    await CredentialVault.setToken(message.apiToken);
    await storageRemove("apiToken");
    // Waiting saves stop replaying on a rejected token, and this is a new one.
    await clearRejectedTokenAlert();
    return { ok: true };
  }
  if (message.type === "bop:clear-api-token") {
    await credentialReady;
    await CredentialVault.clearToken();
    await storageRemove("apiToken");
    return { ok: true };
  }
  return null;
}

api.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const trustedRoot = api.runtime.getURL("");
  if (!sender || sender.id !== api.runtime.id || !String(sender.url || "").startsWith(trustedRoot)) return false;
  if (!message || ![
    "bop:get-config", "bop:set-api-token", "bop:clear-api-token"
  ].includes(message.type)) return false;
  handleTrustedMessage(message)
    .then(result => sendResponse(result))
    .catch(() => sendResponse({ ok: false, error: "Credential operation failed" }));
  return true;
});

async function isApiReachable(config) {
  try {
    const response = await fetch(`${baseUrl(config)}/health`, {
      ...(typeof AbortSignal === "function" ? { signal: AbortSignal.timeout(5000) } : {})
    });
    return response.ok;
  } catch {
    return false;
  }
}

// Replays the queue with no page open. The alarm that calls this is only set
// while something is waiting.
async function replayWaitingSaves() {
  // Also restores the alarm after an update or a browser that dropped it.
  const waiting = await withQueueLock(async () => {
    const count = (await getPendingSaves()).length;
    await matchReplayAlarm(count);
    return count;
  });
  if (!waiting || (await getPendingAlert())?.kind === "token") return null;
  const config = await getTrustedConfig();
  // One quick check, so a closed app costs one refused request a minute
  // instead of one for every waiting save.
  if (!config.apiToken || !(await isApiReachable(config))) return null;
  return retryPendingSaves(getTrustedConfig);
}

// Registered while the script loads, or a woken worker misses the event.
api.alarms?.onAlarm.addListener(alarm => (
  alarm.name === REPLAY_ALARM ? replayWaitingSaves().catch(() => null) : null
));
api.runtime.onStartup?.addListener(() => replayWaitingSaves().catch(() => null));

api.runtime.onInstalled.addListener(() => {
  replayWaitingSaves().catch(() => null);
  api.contextMenus.create({
    id: "save-to-bop",
    title: extensionMessage("popupTitle", [], "Save to Bookmark Organizer Pro"),
    contexts: ["page", "link"]
  });
  api.contextMenus.create({
    id: "save-to-bop-selection",
    title: extensionMessage("saveWithSelection", [], "Save to BOP with selection"),
    contexts: ["selection"]
  });
  api.contextMenus.create({
    id: "open-bop-sidepanel",
    title: extensionMessage("openSidePanel", [], "Open BOP Side Panel"),
    contexts: ["page"]
  });
  createTabStripMenu();

  if (api.sidePanel && api.sidePanel.setPanelBehavior) {
    api.sidePanel.setPanelBehavior({ openPanelOnActionClick: false })
      .catch(() => {});
  }
});

async function quickSave(url, title, notes, source = "context_menu", highlight = null) {
  const values = await getTrustedConfig();
  if (!values.apiToken) {
    return { outcome: "not_configured", saved: false, queued: false, dropped: false };
  }
  if (!/^https?:\/\//i.test(url || "")) {
    return { outcome: "unsupported_url", saved: false, queued: false, dropped: false };
  }
  const payload = {
    url,
    title: title || url,
    category: values.defaultCategory,
    tags: [],
    notes: notes || ""
  };
  if (highlight) payload.highlight = highlight;

  // The shared client owns enqueuePendingSave so every capture surface deduplicates identically.
  const result = await saveBookmarkPayload(payload, values, { source });
  const saved = isSavedStatus(result.status) || result.status === 409;
  // Every capture surface reports the same three outcomes. Returning a bare
  // boolean here meant a context-menu save that was queued, or refused because
  // the queue was full, looked exactly like a failure that had been recorded.
  if (saved) {
    const existing = result.status === 409 || Boolean(result.body?.attached_to_existing);
    return { outcome: "saved", saved: true, queued: false, dropped: false, existing };
  }
  if (result.queued) return { outcome: "queued", saved: false, queued: true, dropped: false };
  if (result.dropped) {
    return { outcome: "dropped", saved: false, queued: false, dropped: true, message: result.message };
  }
  // The API refuses an Origin it has not paired, and pairing happens in Options.
  if (result.status === 403) {
    return { outcome: "unpaired", saved: false, queued: false, dropped: false, status: 403 };
  }
  return { outcome: "failed", saved: false, queued: false, dropped: false, status: result.status };
}

const OUTCOME_FLASH_MS = 5000;

async function openOptions() {
  try {
    await api.runtime.openOptionsPage();
  } catch { /* the badge still names the fix */ }
}

// A short-lived badge for an outcome that needs nothing more from the user.
async function flashOutcome(text, color, message) {
  const action = actionApi();
  if (!action) return;
  try {
    if (action.setBadgeText) await action.setBadgeText({ text });
    if (action.setBadgeBackgroundColor) await action.setBadgeBackgroundColor({ color });
    if (action.setTitle) await action.setTitle({ title: `Bookmark Organizer Pro: ${message}` });
  } catch { return; }
  // The waiting count, or an alert that still stands, comes back afterward.
  setTimeout(() => { refreshPendingBadge().catch(() => {}); }, OUTCOME_FLASH_MS);
}

// A badge that stays until a save succeeds or Options holds a working token.
async function raiseSaveAlert(kind, message, url) {
  try {
    await setPendingAlert({
      schema: "bookmark-organizer-pro/pending-alert",
      kind,
      message,
      url,
      at: new Date().toISOString()
    });
    await refreshPendingBadge();
  } catch {
    await flashOutcome("!", "#b42318", message);
  }
}

// A context-menu save has no panel to report into, so the toolbar button is
// the only place its outcome can land, whichever outcome it is.
async function reportQuickSave(result, url) {
  if (result.outcome === "saved") {
    return flashOutcome("\u2713", "#15803d", result.existing
      ? extensionMessage("alreadyInLibrary", [], "Already in your library.")
      : extensionMessage("savedToLibrary", [], "Saved to your library."));
  }
  if (result.outcome === "unsupported_url") {
    return flashOutcome("\u00d7", "#6b7280", extensionMessage(
      "openWebPage", [], "Open an HTTP or HTTPS page before saving."
    ));
  }
  if (result.outcome === "not_configured" || result.outcome === "unpaired") {
    await raiseSaveAlert("setup", result.outcome === "unpaired"
      ? extensionMessage("pairBeforeSaving", [], "This browser is not paired with the app yet. Pair it in Options, then save again.")
      : extensionMessage("addTokenBeforeSaving", [], "Add the local API token in Options before saving."), url);
    return openOptions();
  }
  if (result.outcome === "failed") {
    return raiseSaveAlert("failed", extensionMessage(
      "saveFailed", [String(result.status)], `Save failed (${result.status}).`
    ), url);
  }
  // A queued save shows the waiting count, and a refused one its alert.
  return refreshPendingBadge();
}

const SAVE_TABS_MENU = "save-selected-tabs";

// Chrome 150 and Firefox put items on a tab's own menu in the tab strip. A
// browser without the "tab" context leaves it out of ContextType and refuses
// it when the item is created, so it never shows the entry.
function createTabStripMenu() {
  const known = api.contextMenus.ContextType;
  if (known && typeof known === "object" && !Object.values(known).includes("tab")) return false;
  try {
    api.contextMenus.create({
      id: SAVE_TABS_MENU,
      title: extensionMessage("saveSelectedTabs", [], "Save selected tabs"),
      contexts: ["tab"]
    }, () => void api.runtime.lastError);
    return true;
  } catch {
    return false;
  }
}

// The click hands over only the tab that was right-clicked. Right-clicking a
// tab outside the selection acts on that tab alone, as the browser's own tab
// menu does.
async function selectedTabs(clicked) {
  if (!clicked) return [];
  let highlighted = [];
  try {
    highlighted = await api.tabs.query({ windowId: clicked.windowId, highlighted: true });
  } catch { /* the right-clicked tab still counts */ }
  if (!Array.isArray(highlighted) || !highlighted.some(tab => tab.id === clicked.id)) return [clicked];
  return highlighted;
}

// One badge for the batch: a save that needs the user speaks for it, then a
// save left waiting, then the count.
async function reportTabSaves(saves) {
  if (!saves.length) return null;
  if (saves.length === 1) return reportQuickSave(saves[0].result, saves[0].url);
  const settled = ["saved", "queued", "unsupported_url"];
  const problem = saves.find(({ result }) => !settled.includes(result.outcome));
  if (problem) return reportQuickSave(problem.result, problem.url);
  if (saves.some(({ result }) => result.outcome === "queued")) return refreshPendingBadge();
  const saved = String(saves.filter(({ result }) => result.saved).length);
  const total = String(saves.length);
  if (saved === total) {
    return flashOutcome("\u2713", "#15803d", extensionMessage(
      "savedSelectedTabs", [total], `Saved ${total} tabs to your library.`
    ));
  }
  // Without the optional "tabs" permission only the right-clicked tab's
  // address is readable, so the rest arrive with none.
  return flashOutcome(saved === "0" ? "\u00d7" : "\u2713", saved === "0" ? "#6b7280" : "#15803d", extensionMessage(
    "savedSomeSelectedTabs", [saved, total],
    `Saved ${saved} of ${total} tabs. The rest aren't web pages, or need "Mark pages already in my library" turned on in Options.`
  ));
}

// Each tab takes the same path as a single context-menu save, journal included.
async function saveSelectedTabs(clicked) {
  const saves = [];
  for (const tab of await selectedTabs(clicked)) {
    const url = tab.url || "";
    const result = await quickSave(url, tab.title || url, "", "context_menu");
    saves.push({ url, result });
    // Every other tab would be refused the same way.
    if (result.outcome === "not_configured" || result.outcome === "unpaired") break;
    if (result.saved) await markSavedTab(tab.id, true);
  }
  await reportTabSaves(saves);
  return saves.map(({ result }) => result);
}

api.contextMenus.onClicked.addListener(async (info, tab) => {
  // Asked inside the menu click, before anything waits, or Firefox ignores it.
  const passageConsent = info.menuItemId === "save-to-bop-selection"
    ? requestDataConsent("websiteContent") : Promise.resolve(true);
  if (info.menuItemId === SAVE_TABS_MENU) return saveSelectedTabs(tab);
  if (info.menuItemId === "open-bop-sidepanel") {
    if (api.sidePanel && api.sidePanel.open) {
      try {
        await api.sidePanel.open({ windowId: tab.windowId });
      } catch { /* sidePanel API unavailable in this browser */ }
    } else if (api.sidebarAction && api.sidebarAction.open) {
      try {
        await api.sidebarAction.open();
      } catch { /* Firefox sidebar could not be opened for this window */ }
    }
    return;
  }

  const isSelection = info.menuItemId === "save-to-bop-selection";
  const pageUrl = info.pageUrl || (tab && tab.url) || "";
  // A passage belongs to the page it was read on, even when the click landed
  // on a link inside it.
  const savingLink = !isSelection && Boolean(info.linkUrl);
  const url = savingLink ? info.linkUrl : pageUrl;
  // The tab's title names the page the link sits on, not the link. Firefox
  // passes the link's own text; Chromium passes nothing, so the address stands in.
  const title = savingLink ? String(info.linkText || "").trim() || url : tab && tab.title || url;
  // Without consent the page is still saved, just without the passage.
  const highlight = isSelection && await passageConsent
    ? await captureSelection(tab && tab.id, { frameId: info.frameId, fallbackText: info.selectionText })
    : null;

  const source = isSelection ? "selection" : "context_menu";
  const result = await quickSave(url, title, "", source, highlight);
  // Ignoring the outcome was how a failed, queued or refused capture became
  // invisible.
  await reportQuickSave(result, url);
  if (result.saved && url === pageUrl && tab) await markSavedTab(tab.id, true);
  return result;
});

// Without the optional "tabs" permission a tab's address is only readable once
// the user has opened the extension on it, so other tabs are left alone.
async function markTabFromUrl(tabId, url) {
  if (!url) return;
  // Every tab's address is browsing activity to Firefox, asked for in Options.
  if (!(await hasDataConsent("browsingActivity"))) return;
  const config = await getTrustedConfig();
  if (!config.apiToken) return;
  const lookup = await lookupSavedBookmark(url, config);
  // An unreachable API leaves no mark, rather than a stale one.
  await markSavedTab(tabId, lookup.reachable && Boolean(lookup.bookmark));
}

api.tabs?.onActivated?.addListener(({ tabId }) => {
  Promise.resolve(api.tabs.get(tabId))
    .then(tab => markTabFromUrl(tabId, tab && tab.url))
    .catch(() => null);
});
api.tabs?.onUpdated?.addListener((tabId, changeInfo, tab) => {
  if (!changeInfo.url && changeInfo.status !== "loading") return;
  const url = changeInfo.url || (tab && tab.url);
  // A new page drops the old page's mark. Without the address to look up,
  // the tab stays unmarked until the extension is opened on it.
  (url ? markTabFromUrl(tabId, url) : markSavedTab(tabId, false)).catch(() => null);
});

// Typing "bop", a space and a query in the address bar searches the library.
const OMNIBOX_LIMIT = 6;
let omniboxRequest = 0;
// The best match for the latest query. The first row stands for it, but the
// browser hands back only the typed text when that row is chosen.
let omniboxTopHit = null;

function omniboxUsesMarkup() {
  // Chromium reads a description as XML. Firefox shows it as plain text.
  return !String(api.runtime.getURL("")).startsWith("moz-extension:");
}

function omniboxText(value) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  if (!omniboxUsesMarkup()) return text;
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&apos;");
}

function omniboxRow(bookmark) {
  const title = omniboxText(bookmark.title || bookmark.url);
  const url = omniboxText(bookmark.url);
  return {
    content: bookmark.url,
    description: omniboxUsesMarkup() ? `${title} <url>${url}</url>` : `${title} (${url})`
  };
}

async function searchFromOmnibox(text) {
  const query = String(text || "").trim();
  if (!query) return { status: "empty", hits: [] };
  const config = await getTrustedConfig();
  if (!config.apiToken) return { status: "not_configured", hits: [] };
  let response;
  try {
    response = await fetch(
      `${baseUrl(config)}/search?q=${encodeURIComponent(query)}&limit=${OMNIBOX_LIMIT}`,
      { headers: authHeaders(config) },
    );
  } catch {
    return { status: "unreachable", hits: [] };
  }
  let body = {};
  try { body = await response.json(); } catch { /* the status still says what happened */ }
  if (response.status === 400) {
    const problem = (body.diagnostics || [])[0] || {};
    return { status: "invalid", hits: [], problem };
  }
  if (response.status === 401) return { status: "rejected", hits: [] };
  if (response.status === 403) return { status: "unpaired", hits: [] };
  if (!response.ok) return { status: "failed", hits: [] };
  // Only a web address is opened from the address bar.
  const hits = (body.results || []).filter(item => item && isSaveableUrl(item.url));
  return { status: hits.length ? "found" : "none", hits, query };
}

function omniboxSummary(result) {
  switch (result.status) {
    case "found": {
      const title = result.hits[0].title || result.hits[0].url;
      return extensionMessage("omniboxOpenTopMatch", [title], `Open ${title}`);
    }
    case "none":
      return extensionMessage("searchNoMatches", [result.query], `No bookmarks matched "${result.query}".`);
    case "unreachable":
      return extensionMessage("apiUnavailable", [], "Cannot reach the local API. In the app, turn on Settings > Accept saves from the browser, or run: bop api-server");
    case "not_configured":
      return extensionMessage("addTokenToConnect", [], "Add the local API token in Options to connect.");
    case "rejected":
      return extensionMessage("invalidToken", [], "Invalid API token. Check Options.");
    case "unpaired":
      return extensionMessage("pairBeforeSearching", [], "This browser is not paired with the app yet. Pair it in Options to search.");
    case "invalid": {
      const column = String(result.problem.column || 1);
      const problem = String(result.problem.message || "");
      return extensionMessage("omniboxInvalidQuery", [column, problem], `That search can't be read. Column ${column}: ${problem}`);
    }
    case "failed":
      return extensionMessage("searchError", [], "Search could not be completed. Check the local API and try again.");
    default:
      return extensionMessage("searchReady", [], "Enter a query to search bookmarks.");
  }
}

function setOmniboxDefault(message) {
  try {
    api.omnibox.setDefaultSuggestion({ description: omniboxText(message) });
  } catch { /* the row keeps its last text */ }
}

async function suggestFromOmnibox(text, suggest) {
  const request = ++omniboxRequest;
  const result = await searchFromOmnibox(text);
  // A later keystroke owns the list now.
  if (request !== omniboxRequest) return;
  omniboxTopHit = result.hits.length ? { query: String(text).trim(), url: result.hits[0].url } : null;
  setOmniboxDefault(omniboxSummary(result));
  // The first row already names the best match, so the list starts after it.
  suggest(result.hits.slice(1).map(omniboxRow));
}

async function openFromOmnibox(url, disposition) {
  if (disposition === "currentTab") return api.tabs.update({ url });
  return api.tabs.create({ url, active: disposition !== "newBackgroundTab" });
}

async function enterFromOmnibox(text, disposition) {
  const chosen = String(text || "").trim();
  // A suggestion row carries its bookmark's address.
  if (isSaveableUrl(chosen)) return openFromOmnibox(chosen, disposition);
  // The first row carries the typed text. Enter can come before the answer.
  const top = omniboxTopHit && omniboxTopHit.query === chosen
    ? omniboxTopHit.url
    : (await searchFromOmnibox(chosen)).hits[0]?.url;
  if (top) return openFromOmnibox(top, disposition);
  return null;
}

api.omnibox?.onInputStarted?.addListener(() => {
  setOmniboxDefault(omniboxSummary({ status: "empty", hits: [] }));
});
api.omnibox?.onInputChanged?.addListener((text, suggest) => {
  suggestFromOmnibox(text, suggest).catch(() => setOmniboxDefault(omniboxSummary({ status: "failed", hits: [] })));
});
api.omnibox?.onInputEntered?.addListener((text, disposition) => {
  enterFromOmnibox(text, disposition).catch(() => null);
});
