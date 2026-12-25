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
  if (saved) return { outcome: "saved", saved: true, queued: false, dropped: false };
  if (result.queued) return { outcome: "queued", saved: false, queued: true, dropped: false };
  if (result.dropped) {
    return { outcome: "dropped", saved: false, queued: false, dropped: true, message: result.message };
  }
  return { outcome: "failed", saved: false, queued: false, dropped: false };
}

api.contextMenus.onClicked.addListener(async (info, tab) => {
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
  const url = isSelection ? pageUrl : info.linkUrl || pageUrl;
  const title = tab && tab.title || url;
  const highlight = isSelection
    ? await captureSelection(tab && tab.id, { frameId: info.frameId, fallbackText: info.selectionText })
    : null;

  const source = isSelection ? "selection" : "context_menu";
  const result = await quickSave(url, title, "", source, highlight);
  // A context-menu save has no panel to report into, so the badge is the only
  // place the outcome can land. Ignoring it was how a queued or refused capture
  // became invisible.
  await refreshPendingBadge();
  return result;
});
