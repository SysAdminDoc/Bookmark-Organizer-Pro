/* global DEFAULTS, api, storageGet, storageSet, runtimeMessage, pairExtension,
          HIDE_CONSENT_OVERLAYS_KEY, consentOverlaysHidden */

function setStatus(message, tone = "info") {
  const status = document.getElementById("status");
  status.textContent = message;
  status.dataset.tone = tone;
}

async function loadOptions() {
  const stored = normalizeConfig(await storageGet(DEFAULTS));
  const response = await runtimeMessage({ type: "bop:get-config" });
  const values = response && response.ok
    ? normalizeConfig({ ...stored, ...response.config })
    : stored;
  document.getElementById("apiPort").value = values.apiPort;
  document.getElementById("apiToken").value = values.apiToken;
  document.getElementById("defaultCategory").value = values.defaultCategory;
  renderDefaultCategoryAffordance(
    "defaultCategory", "defaultCategoryValue", "defaultCategoryHint", values.defaultCategory,
  );
}

async function currentConfig() {
  const stored = normalizeConfig(await storageGet(DEFAULTS));
  const response = await runtimeMessage({ type: "bop:get-config" });
  if (!response || !response.ok || !response.config) {
    throw new Error("Current credentials could not be read");
  }
  return normalizeConfig({ ...stored, ...response.config });
}

async function writeApiToken(apiToken) {
  const response = await runtimeMessage({ type: "bop:set-api-token", apiToken });
  if (!response || !response.ok) throw new Error("Credential operation failed");
}

async function restoreApiToken(apiToken) {
  const message = apiToken
    ? { type: "bop:set-api-token", apiToken }
    : { type: "bop:clear-api-token" };
  const response = await runtimeMessage(message);
  if (!response || !response.ok) throw new Error("Credential rollback failed");
}

async function persistPairedConfig(candidate, previous) {
  const next = normalizeConfig(candidate);
  const prior = normalizeConfig(previous);
  let tokenChanged = false;
  try {
    await writeApiToken(next.apiToken);
    tokenChanged = true;
    const { apiPort: port, defaultCategory } = next;
    await storageSet({ apiPort: port, defaultCategory });
  } catch (error) {
    const rollbacks = [
      storageSet({
        apiPort: prior.apiPort,
        defaultCategory: prior.defaultCategory
      })
    ];
    if (tokenChanged) rollbacks.push(restoreApiToken(prior.apiToken));
    const outcomes = await Promise.allSettled(rollbacks);
    if (outcomes.some(outcome => outcome.status === "rejected")) {
      throw new Error("Settings could not be stored or restored");
    }
    throw error;
  }
}

async function saveOptions({ replacePairing = false } = {}) {
  const port = Number.parseInt(document.getElementById("apiPort").value, 10);
  const apiToken = document.getElementById("apiToken").value.trim();
  const defaultCategory = normalizeDefaultCategory(document.getElementById("defaultCategory").value);

  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    setStatus(extensionMessage("validPortRequired", [], "Enter a valid TCP port."), "error");
    return;
  }

  if (!apiToken) {
    setStatus(extensionMessage("addTokenBeforeSaving", [], "Add the local API token in Options before saving."), "error");
    return;
  }

  let previous;
  try {
    previous = await currentConfig();
  } catch {
    setStatus(extensionMessage("currentSettingsReadFailed", [], "Could not read the current settings. Nothing was changed."), "error");
    return;
  }

  const candidate = { apiPort: port, apiToken, defaultCategory };
  let pairing;
  try {
    pairing = await pairExtension(candidate, { replace: replacePairing });
  } catch {
    setStatus(extensionMessage("apiUnavailableKeepSettings", [], "Cannot reach the local API. In the app, turn on Settings > Accept saves from the browser, then try again. Previous settings were kept."), "error");
    return;
  }

  if (pairing.status === 409 && pairing.body.replace_required) {
    setStatus(extensionMessage("pairingConflict", [], "This API is paired with another extension ID. Use Replace Pairing to recover this install. Previous settings were kept."), "error");
    return;
  }
  if (pairing.status === 401) {
    setStatus(extensionMessage("serverInvalidTokenKeepSettings", [], "Server reached but token is invalid. Previous settings were kept."), "error");
    return;
  }
  if (pairing.status !== 200 || !pairing.body.paired) {
    const detail = pairing.body.error || `Pairing failed: HTTP ${pairing.status}`;
    setStatus(extensionMessage("pairingFailedKeepSettings", [detail], `${detail} Previous settings were kept.`), "error");
    return;
  }

  try {
    await persistPairedConfig(candidate, previous);
  } catch (error) {
    const restored = error && error.message !== "Settings could not be stored or restored";
    setStatus(restored
      ? extensionMessage("pairingStorageFailedRestored", [], "Pairing succeeded, but settings could not be stored. Previous settings were restored.")
      : extensionMessage("pairingStorageFailed", [], "Pairing succeeded, but settings could not be stored or restored. Reopen Options before saving bookmarks."), "error");
    return;
  }
  await clearRejectedTokenAlert();
  setStatus(replacePairing
    ? extensionMessage("pairingReplaced", [], "Settings saved and pairing replaced.")
    : extensionMessage("settingsSavedPaired", [], "Settings saved and extension paired."), "success");
}

async function testConnection() {
  const port = Number.parseInt(document.getElementById("apiPort").value, 10);
  const token = document.getElementById("apiToken").value.trim();

  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    setStatus(extensionMessage("validPortFirst", [], "Enter a valid TCP port first."), "error");
    return;
  }
  if (!token) {
    setStatus(extensionMessage("addTokenToConnect", [], "Add the local API token in Options to connect."), "error");
    return;
  }

  setStatus(extensionMessage("testingConnection", [], "Testing connection..."));
  const button = document.getElementById("testConnection");
  button.disabled = true;
  button.textContent = extensionMessage("testing", [], "Testing...");

  try {
    const response = await fetch(`http://127.0.0.1:${port}/extension/pair`, {
      headers: token ? { "Authorization": `Bearer ${token}` } : {}
    });
    const body = await response.json().catch(() => ({}));
    if (response.ok && body.paired) {
      setStatus(extensionMessage("connectedPaired", [], "Connected and paired with this extension."), "success");
    } else if (response.ok) {
      setStatus(extensionMessage("connectedUnpaired", [], "Connected, but this extension is not paired. Save Settings to pair it."), "error");
    } else if (response.status === 401) {
      setStatus(extensionMessage("serverInvalidToken", [], "Server reached but token is invalid."), "error");
    } else if (response.status === 429) {
      const seconds = String(body.retry_after || 30);
      setStatus(extensionMessage("tooManyAttempts", [seconds], `Too many refused attempts. Wait ${seconds} seconds, then try again.`), "error");
    } else {
      setStatus(extensionMessage("unexpectedResponse", [String(response.status)], `Unexpected response: ${response.status}`), "error");
    }
  } catch {
    setStatus(extensionMessage("apiUnavailable", [], "Cannot reach the local API. In the app, turn on Settings > Accept saves from the browser, or run: bop api-server"), "error");
  } finally {
    button.disabled = false;
    button.textContent = extensionMessage("testApi", [], "Test API");
  }
}

// Reading every tab's address is an optional permission, asked for only here.
// Firefox also counts those addresses as browsing activity and asks for that
// consent in the same prompt, so declining leaves the mark off.
function tabAddressPermission() {
  const permission = { permissions: ["tabs"] };
  if (optionalDataCollection().includes("browsingActivity")) {
    permission.data_collection = ["browsingActivity"];
  }
  return permission;
}

async function loadMarkSavedPages() {
  const box = document.getElementById("markSavedPages");
  if (!api.permissions) {
    box.disabled = true;
    return;
  }
  box.checked = Boolean(await api.permissions.contains(tabAddressPermission()));
}

function changeMarkSavedPages(event) {
  const box = event.target;
  const wanted = box.checked;
  // A browser grants a permission only from inside the click that asked for it.
  const change = wanted
    ? api.permissions.request(tabAddressPermission())
    : api.permissions.remove(tabAddressPermission());
  Promise.resolve(change).then(done => {
    const on = wanted ? Boolean(done) : !done;
    box.checked = on;
    setStatus(on
      ? extensionMessage("markSavedPagesOn", [], "Pages already in your library get a check mark on the toolbar button.")
      : extensionMessage("markSavedPagesOff", [], "Pages are marked only after you open the extension on them."), on || !wanted ? "success" : "info");
  }).catch(() => {
    box.checked = !wanted;
    setStatus(extensionMessage("markSavedPagesFailed", [], "The browser did not change that permission."), "error");
  });
}

async function loadHideConsentOverlays() {
  document.getElementById("hideConsentOverlays").checked = await consentOverlaysHidden();
}

function changeHideConsentOverlays(event) {
  const box = event.target;
  const hidden = box.checked;
  storageSet({ [HIDE_CONSENT_OVERLAYS_KEY]: hidden }).then(() => {
    setStatus(hidden
      ? extensionMessage("hideConsentOverlaysOn", [], "Page copies leave out cookie banners and scroll again.")
      : extensionMessage("hideConsentOverlaysOff", [], "Page copies keep the page as it was, cookie banners included."), "success");
  }).catch(() => {
    box.checked = !hidden;
    setStatus(extensionMessage("optionsSaveFailed", [], "Could not save options."), "error");
  });
}

document.addEventListener("DOMContentLoaded", () => {
  loadOptions().catch(() => setStatus(extensionMessage("optionsLoadFailed", [], "Could not load options."), "error"));
  loadMarkSavedPages().catch(() => {});
  loadHideConsentOverlays().catch(() => {});
  document.getElementById("markSavedPages").addEventListener("change", changeMarkSavedPages);
  document.getElementById("hideConsentOverlays").addEventListener("change", changeHideConsentOverlays);
  document.getElementById("saveOptions").addEventListener("click", () => {
    saveOptions().catch(() => setStatus(extensionMessage("optionsSaveFailed", [], "Could not save options."), "error"));
  });
  document.getElementById("testConnection").addEventListener("click", () => {
    testConnection().catch(() => setStatus(extensionMessage("connectionTestFailed", [], "Connection test failed."), "error"));
  });
  document.getElementById("replacePairing").addEventListener("click", () => {
    saveOptions({ replacePairing: true }).catch(() => setStatus(extensionMessage("pairingReplaceFailed", [], "Could not replace pairing."), "error"));
  });
});
