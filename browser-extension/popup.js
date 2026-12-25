/* global DEFAULTS, api, storageGet, queryTabs, captureSelection, getConfig,
          isSaveableUrl, loadCategories, saveBookmarkPayload, captureSanitizedPage, getPendingSaves,
          retryPendingSaves, clearPendingSaves, getClearedPendingSaves, restoreClearedPendingSaves,
          renderPendingSaves, exportPendingSaves, loadTagsForInput, normalizeTagInput,
          onPendingSavesChanged */

let activeTab = null;
let selectedPassage = null;

function openOptionsPage() {
  if (api.runtime.openOptionsPage.length === 0) {
    const result = api.runtime.openOptionsPage();
    return result && typeof result.then === "function" ? result : Promise.resolve();
  }
  return new Promise(resolve => api.runtime.openOptionsPage(resolve));
}

function setStatus(message, tone = "info") {
  const status = document.getElementById("status");
  status.textContent = message;
  status.dataset.tone = tone;
}

function setBusy(isBusy) {
  const button = document.getElementById("saveBookmark");
  button.disabled = isBusy;
  button.textContent = isBusy
    ? extensionMessage("saving", [], "Saving...")
    : extensionMessage("saveBookmark", [], "Save Bookmark");
}

function setUnavailable(message) {
  const button = document.getElementById("saveBookmark");
  button.disabled = true;
  button.textContent = extensionMessage("unavailable", [], "Unavailable");
  setStatus(message, "error");
}

function showSelectedPassage(passage) {
  selectedPassage = passage;
  document.getElementById("highlightPanel").hidden = !passage;
  document.getElementById("highlightPreview").textContent = passage ? passage.exact : "";
  document.getElementById("highlightHint").hidden = !passage?.truncated;
}

function savedMessage(body) {
  // An attach keeps the title, tags, and notes already on the row, so it must
  // not be reported as though this form's fields were saved.
  const attached = body && body.attached_to_existing;
  const preserved = body && body.browser_snapshot;
  const saved = attached
    ? preserved
      ? extensionMessage("offlineCopyAddedToExisting", [], "Already in your library. Offline copy added; the saved details were kept.")
      : extensionMessage("alreadyInLibrary", [], "Already in your library.")
    : preserved
      ? extensionMessage("savedWithOfflineCopy", [], "Saved with a sanitized offline copy. No cookies were sent.")
      : extensionMessage("savedToLibrary", [], "Saved to your library.");
  if (!body || !body.highlight) return saved;
  return `${saved} ${body.highlight.added
    ? extensionMessage("highlightAdded", [], "Highlight added.")
    : extensionMessage("highlightAlreadySaved", [], "That passage was already highlighted.")}`;
}

async function loadPopup() {
  const [tab] = await queryTabs({ active: true, currentWindow: true });
  activeTab = tab || null;
  const values = await getConfig();

  document.getElementById("category").value = values.defaultCategory;
  renderDefaultCategoryAffordance(
    "category", "categoryDefault", "categoryHint", values.defaultCategory,
  );
  document.getElementById("pageTitle").textContent = activeTab?.title ||
    extensionMessage("noActiveTab", [], "No active tab");

  if (!activeTab || !isSaveableUrl(activeTab.url)) {
    setUnavailable(extensionMessage("openWebPage", [], "Open an HTTP or HTTPS page before saving."));
    return;
  }

  if (!values.apiToken) {
    setUnavailable(extensionMessage("addTokenBeforeSaving", [], "Add the local API token in Options before saving."));
    return;
  }

  showSelectedPassage(await captureSelection(activeTab.id));

  await loadCategories("categoryList");
  await loadTagsForInput("tags", values, {
    listId: "tagSuggestions",
    statusId: "tagSuggestionStatus",
  });
}

async function refreshPendingPanel() {
  const panel = document.getElementById("pendingPanel");
  const count = document.getElementById("pendingCount");
  const pending = await getPendingSaves();
  const cleared = await getClearedPendingSaves();
  panel.hidden = pending.length === 0 && !cleared;
  count.textContent = pending.length
    ? pending.length === 1
      ? extensionMessage("onePendingSave", [], "1 pending save")
      : extensionMessage("pendingSavesCount", [String(pending.length)], `${pending.length} pending saves`)
    : cleared
      ? extensionMessage("clearedSavesRestorable", [String(cleared.items.length)], `${cleared.items.length} cleared saves can be restored`)
      : extensionMessage("zeroPendingSaves", [], "0 pending saves");
  renderPendingSaves(document.getElementById("pendingList"), pending);
  document.getElementById("retryPending").disabled = pending.length === 0;
  document.getElementById("exportPending").disabled = pending.length === 0;
  document.getElementById("clearPending").disabled = pending.length === 0;
  document.getElementById("restorePending").hidden = !cleared;
}

async function retryPendingQueue() {
  const result = await retryPendingSaves();
  setStatus(result.busy
    ? extensionMessage("pendingRetryBusy", [], "These saves are already being retried.")
    : extensionMessage(
        "retriedPendingSaves",
        [String(result.attempted), String(result.resolved)],
        `Retried ${result.attempted}; resolved ${result.resolved}.`,
      ), result.busy ? "info" : result.remaining ? "warning" : "success");
  await refreshPendingPanel();
}

async function clearPendingQueue() {
  const cleared = await clearPendingSaves();
  setStatus(cleared === 1
    ? extensionMessage("clearedOnePendingSaveUndo", [], "Cleared 1 pending save. Restore it below.")
    : extensionMessage(
        "clearedPendingSavesUndo", [String(cleared)],
        `Cleared ${cleared} pending saves. Restore them below.`,
      ), "info");
  await refreshPendingPanel();
}

async function restorePendingQueue() {
  const restored = await restoreClearedPendingSaves();
  setStatus(restored === 1
    ? extensionMessage("restoredOnePendingSave", [], "Restored 1 pending save")
    : extensionMessage("restoredPendingSaves", [String(restored)], `Restored ${restored} pending saves`), "success");
  await refreshPendingPanel();
}

async function saveBookmark() {
  if (!activeTab || !isSaveableUrl(activeTab.url)) {
    setStatus(extensionMessage("pageCannotBeSaved", [], "This page cannot be saved."), "error");
    return;
  }

  const values = await getConfig();
  if (!values.apiToken) {
    setStatus(extensionMessage("addTokenBeforeSaving", [], "Add the local API token in Options before saving."), "error");
    return;
  }

  setBusy(true);
  setStatus(extensionMessage("saving", [], "Saving..."));

  const payload = {
    url: activeTab.url,
    title: activeTab.title || activeTab.url,
    category: document.getElementById("category").value.trim() || values.defaultCategory,
    tags: normalizeTagInput(document.getElementById("tags").value),
    notes: document.getElementById("notes").value,
    read_later: document.getElementById("readLater").checked
  };
  if (selectedPassage && document.getElementById("saveHighlight").checked) {
    payload.highlight = selectedPassage;
  }

  try {
    if (document.getElementById("captureSnapshot").checked) {
      setStatus(extensionMessage("sanitizingPage", [], "Sanitizing this page before upload..."));
      payload.browser_snapshot = await captureSanitizedPage(activeTab.id);
    }
    const result = await saveBookmarkPayload(payload, values, { source: "popup" });
    if (result.status === 401) {
      // Checked before the queue outcome: retrying cannot fix a replaced token,
      // so naming the token matters more than naming the journal.
      setStatus(result.queued
        ? extensionMessage("tokenRejectedSaveKept", [], "The API token was rejected. This save is kept in the retry journal. Paste the current token in Options, then retry.")
        : extensionMessage("invalidToken", [], "Invalid API token. Check Options."), "error");
      await refreshPendingPanel();
    } else if (result.queued) {
      setStatus(extensionMessage("queuedSave", [], "API unavailable. Save added to the retry journal."), "warning");
      await refreshPendingPanel();
    } else if (result.dropped) {
      // The queue refused it. Reporting the transport status here would say
      // "Save failed (0)", which names neither what happened nor what to do.
      setStatus(result.message || extensionMessage(
        "queueFull", [], "Offline queue is full. Retry the queued saves to make room."
      ), "error");
      await refreshPendingPanel();
    } else if (isSavedStatus(result.status)) {
      setStatus(savedMessage(result.body), "success");
    } else if (result.status === 409) {
      setStatus(extensionMessage("alreadyInLibrary", [], "Already in your library."), "success");
    } else {
      setStatus(extensionMessage("saveFailed", [String(result.status)], `Save failed (${result.status}).`), "error");
    }
  } catch (error) {
    setStatus(extensionMessage("apiUnavailable", [], "Cannot reach the local API. Start the app or run: bop api-server"), "error");
  } finally {
    setBusy(false);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("saveBookmark").addEventListener("click", () => {
    saveBookmark().catch(() => setStatus(extensionMessage("saveFailedGeneric", [], "Save failed."), "error"));
  });
  document.getElementById("openOptions").addEventListener("click", () => {
    openOptionsPage().catch(() => setStatus(extensionMessage("optionsOpenFailed", [], "Options could not be opened."), "error"));
  });
  document.getElementById("retryPending").addEventListener("click", () => {
    retryPendingQueue().catch(() => setStatus(extensionMessage("pendingRetryFailed", [], "Pending retry failed."), "error"));
  });
  document.getElementById("clearPending").addEventListener("click", () => {
    clearPendingQueue().catch(() => setStatus(extensionMessage("pendingClearFailed", [], "Pending queue could not be cleared."), "error"));
  });
  document.getElementById("restorePending").addEventListener("click", () => {
    restorePendingQueue().catch(() => setStatus(extensionMessage("pendingRestoreFailed", [], "Cleared saves could not be restored."), "error"));
  });
  document.getElementById("exportPending").addEventListener("click", () => {
    exportPendingSaves().then(count => setStatus(count === 1
      ? extensionMessage("exportedOnePendingSave", [], "Exported 1 pending save")
      : extensionMessage("exportedPendingSaves", [String(count)], `Exported ${count} pending saves`), "success"))
      .catch(() => setStatus(extensionMessage("pendingExportFailed", [], "Pending saves could not be exported."), "error"));
  });
  refreshPendingPanel().catch(() => {});
  onPendingSavesChanged(() => refreshPendingPanel().catch(() => {}));
  loadPopup().catch(() => setStatus(extensionMessage("activeTabLoadFailed", [], "Could not load the active tab."), "error"));
});
