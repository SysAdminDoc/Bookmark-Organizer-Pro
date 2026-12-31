/* global DEFAULTS, api, storageGet, queryTabs, captureSelection, getConfig,
          isSaveableUrl, loadCategories, saveBookmarkPayload, captureSanitizedPage, getPendingSaves,
          typedDetailsFor, mergeBookmarkDetails, lookupSavedBookmark, updateSavedBookmark, markSavedTab,
          retryPendingSaves, clearPendingSaves, getClearedPendingSaves, restoreClearedPendingSaves,
          renderPendingSaves, exportPendingSaves, loadTagsForInput, normalizeTagInput,
          onPendingSavesChanged */

let activeTab = null;
let selectedPassage = null;
let pendingMerge = null;
// The library's row for this page, when it is already saved.
let savedBookmark = null;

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
    : savedBookmark
      ? extensionMessage("updateBookmark", [], "Update Bookmark")
      : extensionMessage("saveBookmark", [], "Save Bookmark");
}

// Shows what the library already holds for this page and puts it in the form,
// so saving again edits those details instead of being turned away.
function showSavedBookmark(bookmark) {
  savedBookmark = bookmark || null;
  document.getElementById("savedPanel").hidden = !savedBookmark;
  setBusy(false);
  if (!savedBookmark) return;
  const tags = (savedBookmark.tags || []).join(", ");
  const note = String(savedBookmark.notes || "").replace(/\s+/g, " ").trim();
  document.getElementById("savedSummary").textContent = extensionMessage(
    "savedBookmarkSummary",
    [
      savedBookmark.category || "",
      tags || extensionMessage("noneSaved", [], "none"),
      note ? (note.length > 140 ? `${note.slice(0, 140)}...` : note) : extensionMessage("noneSaved", [], "none")
    ],
    `Category: ${savedBookmark.category || ""}. Tags: ${tags || "none"}. Note: ${note || "none"}.`,
  );
  document.getElementById("category").value = savedBookmark.category || "";
  document.getElementById("tags").value = tags;
  document.getElementById("notes").value = savedBookmark.notes || "";
  document.getElementById("readLater").checked = Boolean(savedBookmark.read_later);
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
  return `${saved} ${highlightNote(body.highlight)}`;
}

function highlightNote(highlight) {
  return highlight.added
    ? extensionMessage("highlightAdded", [], "Highlight added.")
    : extensionMessage("highlightAlreadySaved", [], "That passage was already highlighted.");
}

// Writes the form over the saved row's details. A selected passage or a page
// copy then goes through the usual save, which attaches either one to the row.
// Returns false when the row is gone and the page should be saved as new.
async function updateSavedDetails(payload, values, wantsCopy) {
  const updated = await updateSavedBookmark(payload, values);
  if (updated.status === 404) {
    showSavedBookmark(null);
    return false;
  }
  if (!isSavedStatus(updated.status)) {
    setStatus(extensionMessage(
      "detailsNotAdded", [String(updated.status)], `The saved bookmark could not be updated (${updated.status}).`
    ), "error");
    return true;
  }
  showSavedBookmark(updated.body);
  await markSavedTab(activeTab.id, true);
  const parts = [extensionMessage("bookmarkUpdated", [], "Bookmark updated.")];
  const extra = { url: payload.url, title: payload.title, category: payload.category };
  let copy = "";
  if (payload.highlight) extra.highlight = payload.highlight;
  if (wantsCopy) {
    try {
      extra.browser_snapshot = await captureSanitizedPage(activeTab.id);
    } catch {
      copy = "failed";
    }
  }
  if (extra.highlight || extra.browser_snapshot) {
    const result = await saveBookmarkPayload(extra, values, { source: "popup" });
    if (isSavedStatus(result.status)) {
      if (result.body?.browser_snapshot) {
        parts.push(extensionMessage("offlineCopyAdded", [], "Offline copy added."));
      }
      if (result.body?.highlight) parts.push(highlightNote(result.body.highlight));
    } else if (result.status === 409) {
      parts.push(extensionMessage(
        "offlineCopyAlreadyKept", [], "It already has an offline copy, so this one was not kept."
      ));
    } else if (result.queued) {
      if (extra.browser_snapshot) copy = "not_queued";
      parts.push(extensionMessage("queuedSave", [], "API unavailable. Save added to the retry journal."));
      await refreshPendingPanel();
    } else {
      parts.push(extensionMessage("saveFailed", [String(result.status)], `Save failed (${result.status}).`));
    }
  }
  setStatus(withCopyNote(parts.join(" "), copy), copy ? "warning" : "success");
  return true;
}

// Says what became of an offline copy that was asked for.
function withCopyNote(message, copy) {
  if (copy === "failed") {
    return `${message} ${extensionMessage("offlineCopyFailed", [], "The page did not allow an offline copy, so none was kept.")}`;
  }
  if (copy === "not_queued") {
    return `${message} ${extensionMessage("offlineCopyNotQueued", [], "The offline copy cannot wait in the journal, so this save goes through without it.")}`;
  }
  if (copy === "declined") {
    return `${message} ${extensionMessage("pageContentDeclined", [], "Firefox wasn't allowed to send page content, so only the address and your details were saved.")}`;
  }
  return message;
}

// Shows or hides the offer to add the typed details to the bookmark already saved.
function offerMerge(details) {
  pendingMerge = details;
  document.getElementById("mergeDetails").hidden = !details;
}

async function mergeIntoExisting() {
  const details = pendingMerge;
  if (!details) return;
  const button = document.getElementById("mergeDetails");
  button.disabled = true;
  try {
    const result = await mergeBookmarkDetails(details, await getConfig());
    if (isSavedStatus(result.status)) {
      offerMerge(null);
      if (result.body && result.body.url) showSavedBookmark(result.body);
      const changed = result.body && (
        (result.body.added_tags || []).length || result.body.notes_added || result.body.read_later_added
      );
      setStatus(changed
        ? extensionMessage("detailsAddedToSaved", [], "Added your tags and notes to the saved bookmark.")
        : extensionMessage("detailsAlreadyOnSaved", [], "The saved bookmark already has these tags and notes."), "success");
    } else if (result.status === 404) {
      offerMerge(null);
      setStatus(extensionMessage("savedBookmarkGone", [], "That bookmark is no longer in your library. Save the page again."), "error");
    } else {
      setStatus(extensionMessage("detailsNotAdded", [String(result.status)], `The saved bookmark could not be updated (${result.status}).`), "error");
    }
  } catch {
    setStatus(extensionMessage("apiUnavailable", [], "Cannot reach the local API. In the app, turn on Settings > Accept saves from the browser, or run: bop api-server"), "error");
  } finally {
    button.disabled = false;
  }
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

  const lookup = await lookupSavedBookmark(activeTab.url, values);
  if (lookup.reachable) {
    showSavedBookmark(lookup.bookmark);
    await markSavedTab(activeTab.id, Boolean(lookup.bookmark));
  }

  await loadCategories("categoryList", values);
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
  // Asked inside the click, before anything waits, or Firefox ignores it.
  const sendsContent = document.getElementById("captureSnapshot").checked
    || Boolean(selectedPassage && document.getElementById("saveHighlight").checked);
  const contentConsent = sendsContent ? requestDataConsent("websiteContent") : Promise.resolve(true);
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
  offerMerge(null);

  const payload = {
    url: activeTab.url,
    title: activeTab.title || activeTab.url,
    category: document.getElementById("category").value.trim() || values.defaultCategory,
    tags: normalizeTagInput(document.getElementById("tags").value),
    notes: document.getElementById("notes").value,
    read_later: document.getElementById("readLater").checked
  };
  const contentAllowed = await contentConsent;
  if (contentAllowed && selectedPassage && document.getElementById("saveHighlight").checked) {
    payload.highlight = selectedPassage;
  }
  const wantsCopy = contentAllowed && document.getElementById("captureSnapshot").checked;

  try {
    if (savedBookmark && await updateSavedDetails(payload, values, wantsCopy)) return;
    let copy = sendsContent && !contentAllowed ? "declined" : "";
    if (wantsCopy) {
      setStatus(extensionMessage("sanitizingPage", [], "Sanitizing this page before upload..."));
      try {
        payload.browser_snapshot = await captureSanitizedPage(activeTab.id);
      } catch {
        // The bookmark matters more than its copy, so it is saved without one.
        copy = "failed";
      }
    }
    const result = await saveBookmarkPayload(payload, values, { source: "popup" });
    // The journal keeps no page copies, so a queued save goes without its copy.
    if (result.queued && payload.browser_snapshot) copy = "not_queued";
    if (result.status === 401) {
      // Checked before the queue outcome: retrying cannot fix a replaced token,
      // so naming the token matters more than naming the journal.
      setStatus(withCopyNote(result.queued
        ? extensionMessage("tokenRejectedSaveKept", [], "The API token was rejected. This save is kept in the retry journal. Paste the current token in Options, then retry.")
        : extensionMessage("invalidToken", [], "Invalid API token. Check Options."), copy), "error");
      await refreshPendingPanel();
    } else if (result.queued) {
      setStatus(withCopyNote(extensionMessage("queuedSave", [], "API unavailable. Save added to the retry journal."), copy), "warning");
      await refreshPendingPanel();
    } else if (result.dropped) {
      // The queue refused it. Reporting the transport status here would say
      // "Save failed (0)", which names neither what happened nor what to do.
      setStatus(result.message || extensionMessage(
        "queueFull", [], "Offline queue is full. Retry the queued saves to make room."
      ), "error");
      await refreshPendingPanel();
    } else if (isSavedStatus(result.status)) {
      const typed = result.body && result.body.attached_to_existing ? typedDetailsFor(payload) : null;
      setStatus(withCopyNote(savedMessage(result.body), copy), copy ? "warning" : "success");
      offerMerge(typed);
      await markSavedTab(activeTab.id, true);
    } else if (result.status === 409) {
      // The row stays as it was, so what was typed here would be lost unless
      // the user chooses to add it.
      const typed = typedDetailsFor(payload);
      setStatus(withCopyNote(typed
        ? extensionMessage("alreadyInLibraryDetailsNotAdded", [], "Already in your library. Your tags and notes were not added to it.")
        : extensionMessage("alreadyInLibrary", [], "Already in your library."), copy), "success");
      offerMerge(typed);
      await markSavedTab(activeTab.id, true);
    } else {
      setStatus(extensionMessage("saveFailed", [String(result.status)], `Save failed (${result.status}).`), "error");
    }
  } catch (error) {
    setStatus(extensionMessage("apiUnavailable", [], "Cannot reach the local API. In the app, turn on Settings > Accept saves from the browser, or run: bop api-server"), "error");
  } finally {
    setBusy(false);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("saveBookmark").addEventListener("click", () => {
    saveBookmark().catch(() => setStatus(extensionMessage("saveFailedGeneric", [], "Save failed."), "error"));
  });
  document.getElementById("mergeDetails").addEventListener("click", () => {
    mergeIntoExisting().catch(() => setStatus(extensionMessage("saveFailedGeneric", [], "Save failed."), "error"));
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
