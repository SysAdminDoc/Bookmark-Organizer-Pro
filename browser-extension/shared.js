const DEFAULTS = {
  apiPort: 8765,
  apiToken: "",
  defaultCategory: "Uncategorized / Needs Review"
};
const PENDING_SAVES_KEY = "pendingSaves";
const PENDING_ALERT_KEY = "pendingSavesAlert";
const CLEARED_SAVES_KEY = "lastClearedPendingSaves";
const REPLAY_CLAIM_KEY = "pendingReplayClaim";
const CATEGORY_CACHE_KEY = "cachedCategories";
const TAG_CACHE_KEY = "cachedTags";
const SAVED_TABS_KEY = "savedTabMarks";
const QUEUE_LOCK = "bop-pending-saves";
const REPLAY_ALARM = "bop-replay-pending-saves";
const REPLAY_ALARM_MINUTES = 1;
// Chromium stops a worker whose fetch goes 30 seconds without an answer, and a
// claim has to outlive the slowest single entry it covers.
const REPLAY_ENTRY_TIMEOUT_MS = 25000;
const REPLAY_CLAIM_MS = 60000;
// Both limits match what the local API accepts for a highlight.
const SELECTION_CONTEXT_CHARS = 64;
const SELECTION_MAX_CHARS = 10000;
// Containers of the consent managers most sites use, left out of page copies
// unless Options says to keep the page as it was. Keep in step with
// CONSENT_OVERLAY_SELECTORS in bookmark_organizer_pro/services/snapshot.py.
const HIDE_CONSENT_OVERLAYS_KEY = "hideConsentOverlays";
const CONSENT_OVERLAY_SELECTORS = [
  "#onetrust-consent-sdk",
  "#onetrust-banner-sdk",
  "#CybotCookiebotDialog",
  "#CybotCookiebotDialogBodyUnderlay",
  "#didomi-host",
  "#qc-cmp2-container",
  "#usercentrics-root",
  "#usercentrics-cmp-ui",
  "[id^=sp_message_container_]",
  "#truste-consent-track",
  "#consent_blackbar",
  ".truste_overlay",
  ".truste_box_overlay",
  "#iubenda-cs-banner",
  "#cmplz-cookiebanner-container",
  ".cky-consent-container",
  ".cky-overlay",
  ".osano-cm-window",
  ".cc-window",
  "#cookie-law-info-bar",
  "#cookie-notice",
  "#BorlabsCookieBox",
  "#cmpbox",
  "#cmpbox2",
  ".fc-consent-root",
  "#axeptio_overlay",
  "#termly-code-snippet-support",
  "#_evidon_banner",
  "#klaro",
  "#lanyard_root",
  "#shopify-pc__banner"
];

function normalizeDefaultCategory(value) {
  const category = typeof value === "string" ? value.trim() : "";
  return category || DEFAULTS.defaultCategory;
}

function normalizeConfig(config) {
  const values = {
    ...DEFAULTS,
    ...config
  };
  values.defaultCategory = normalizeDefaultCategory(values.defaultCategory);
  return values;
}

const api = globalThis.browser ?? globalThis.chrome;

function storageGet(keys) {
  if (api.storage.local.get.length === 1) {
    return api.storage.local.get(keys);
  }
  return new Promise(resolve => api.storage.local.get(keys, resolve));
}

function storageSet(values) {
  if (api.storage.local.set.length === 1) {
    return api.storage.local.set(values);
  }
  return new Promise((resolve, reject) => api.storage.local.set(values, () => {
    const error = api.runtime.lastError;
    if (error) { reject(new Error("Extension settings could not be stored")); return; }
    resolve();
  }));
}

function runtimeMessage(message) {
  if (api.runtime.sendMessage.length === 1) {
    return api.runtime.sendMessage(message);
  }
  return new Promise((resolve, reject) => {
    api.runtime.sendMessage(message, response => {
      const error = api.runtime.lastError;
      if (error) { reject(new Error("Extension service unavailable")); return; }
      resolve(response);
    });
  });
}

function queryTabs(queryInfo) {
  if (api.tabs.query.length === 1) {
    return api.tabs.query(queryInfo);
  }
  return new Promise(resolve => api.tabs.query(queryInfo, resolve));
}

function executeScript(tabId, func, args = [], frameId = 0) {
  if (!api.scripting || !api.scripting.executeScript) return Promise.resolve([]);
  const target = frameId ? { tabId, frameIds: [frameId] } : { tabId };
  const details = { target, func, args };
  if (api.scripting.executeScript.length === 1) {
    return api.scripting.executeScript(details);
  }
  return new Promise((resolve, reject) => {
    api.scripting.executeScript(details, result => {
      const error = api.runtime.lastError;
      if (error) { reject(new Error(error.message)); return; }
      resolve(result);
    });
  });
}

async function getConfig() {
  const response = await runtimeMessage({ type: "bop:get-config" });
  if (!response || !response.ok || !response.config) {
    throw new Error("Extension credential service unavailable");
  }
  return normalizeConfig({ ...DEFAULTS, ...response.config });
}

function baseUrl(config) {
  return `http://127.0.0.1:${config.apiPort}`;
}

function authHeaders(config) {
  return {
    "Authorization": `Bearer ${config.apiToken}`,
    "Content-Type": "application/json"
  };
}

async function pairExtension(config, { replace = false } = {}) {
  const response = await fetch(`${baseUrl(config)}/extension/pair`, {
    method: "POST",
    headers: authHeaders(config),
    body: JSON.stringify({ replace })
  });
  let body = {};
  try { body = await response.json(); } catch { /* response body is optional */ }
  return { status: response.status, body };
}

// A capture replayed against a bookmark the previous attempt already
// persisted comes back 200, not 201: the row was updated, not created.
function isSavedStatus(status) {
  return status === 200 || status === 201;
}

// 401 is here because a rotated token says nothing about the page being saved.
// The capture waits in the journal until Options holds the current token.
function isRetryableSaveStatus(status) {
  return status === 401 || status === 408 || status === 425 || status === 429 || status >= 500;
}

async function saveBookmarkPayload(
  payload, config, { source = "unknown", journal = true, timeoutMs = 0 } = {}
) {
  const normalizedPayload = {
    ...payload,
    category: normalizeDefaultCategory(payload.category || config?.defaultCategory)
  };
  const headers = authHeaders(config);
  if (normalizedPayload.browser_snapshot) headers["X-BOP-Capture-Version"] = "1";
  try {
    const response = await fetch(`${baseUrl(config)}/bookmarks`, {
      method: "POST",
      headers,
      body: JSON.stringify(normalizedPayload),
      ...(timeoutMs && typeof AbortSignal === "function"
        ? { signal: AbortSignal.timeout(timeoutMs) } : {})
    });
    let body = {};
    try { body = await response.json(); } catch { /* response body is optional */ }
    const retryable = journal && isRetryableSaveStatus(response.status);
    let outcome = { queued: false, dropped: false, message: "" };
    if (retryable) {
      outcome = await enqueuePendingSave(normalizedPayload, `HTTP ${response.status}`, source);
      if (response.status === 401 && outcome.queued) await flagRejectedToken(normalizedPayload.url);
    } else if (isSavedStatus(response.status) || response.status === 409) {
      // Only write when there is something to clear. A successful save is the
      // common path and should not touch storage just to rewrite a null.
      if (await getPendingAlert()) {
        await clearPendingAlert();
        await refreshPendingBadge();
      }
    }
    return {
      status: response.status, body,
      queued: outcome.queued, dropped: outcome.dropped, message: outcome.message
    };
  } catch {
    if (!journal) return { status: 0, body: {}, queued: false, dropped: false, message: "" };
    const outcome = await enqueuePendingSave(normalizedPayload, "API unavailable", source);
    return {
      status: 0, body: {},
      queued: outcome.queued, dropped: outcome.dropped, message: outcome.message
    };
  }
}

// What the form held beyond the page itself, or null when nothing was typed.
// A save that finds the page already saved keeps that row as it was, so these
// are what the user would lose without an offer to add them.
function typedDetailsFor(payload) {
  const tags = uniqueTagValues(payload.tags || []);
  const notes = String(payload.notes || "").trim();
  if (!tags.length && !notes && !payload.read_later) return null;
  return { url: payload.url, tags, notes, read_later: Boolean(payload.read_later) };
}

// Asks the library whether a page is saved. `reachable` is false when the API
// could not answer, which is not the same as the page being new.
async function lookupSavedBookmark(url, config, { timeoutMs = 5000 } = {}) {
  if (!config || !config.apiToken || !isSaveableUrl(url)) return { reachable: false, bookmark: null };
  try {
    const response = await fetch(`${baseUrl(config)}/bookmarks?url=${encodeURIComponent(url)}`, {
      headers: authHeaders(config),
      ...(timeoutMs && typeof AbortSignal === "function" ? { signal: AbortSignal.timeout(timeoutMs) } : {})
    });
    if (!response.ok) return { reachable: false, bookmark: null };
    const body = await response.json();
    return { reachable: true, bookmark: (body.bookmarks || [])[0] || null };
  } catch {
    return { reachable: false, bookmark: null };
  }
}

// Replaces the saved category, tags, notes and read-later flag of a page.
async function updateSavedBookmark(details, config) {
  const response = await fetch(`${baseUrl(config)}/bookmarks/update`, {
    method: "POST",
    headers: authHeaders(config),
    body: JSON.stringify({
      url: details.url,
      category: normalizeDefaultCategory(details.category || config?.defaultCategory),
      tags: uniqueTagValues(details.tags || []),
      notes: details.notes || "",
      read_later: Boolean(details.read_later)
    })
  });
  let body = {};
  try { body = await response.json(); } catch { /* response body is optional */ }
  return { status: response.status, body };
}

async function mergeBookmarkDetails(details, config) {
  const response = await fetch(`${baseUrl(config)}/bookmarks/merge`, {
    method: "POST",
    headers: authHeaders(config),
    body: JSON.stringify({
      url: details.url,
      tags: details.tags || [],
      notes: details.notes || "",
      read_later: Boolean(details.read_later)
    })
  });
  let body = {};
  try { body = await response.json(); } catch { /* response body is optional */ }
  return { status: response.status, body };
}

// Runs inside the page, so it cannot use anything else in this file.
function captureSelectionInDocument(contextChars, maxChars) {
  const selection = window.getSelection();
  const raw = String(selection || "");
  if (!raw.trim()) return null;
  // Code points, so a cut never lands in the middle of an emoji.
  const all = Array.from(raw.trim());
  const captured = { exact: all.slice(0, maxChars).join(""), page_url: location.href };
  if (all.length > maxChars) captured.truncated = true;

  const range = selection.rangeCount ? selection.getRangeAt(0) : null;
  const root = document.body;
  // Text selected inside a form field has no range in the page itself.
  if (!range || range.collapsed || !root || !root.contains(range.commonAncestorContainer)) return captured;

  const skipped = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "TEXTAREA"]);
  const blocks = "address,article,aside,blockquote,dd,div,dl,dt,figcaption,figure,footer,form,h1,h2,h3,h4,h5,h6,"
    + "header,hr,li,main,nav,ol,p,pre,section,table,td,th,tr,ul,body";
  const squash = text => text.replace(/\s+/g, " ");
  const tidy = text => text.replace(/ +/g, " ").replace(/ ?\n[ \n]*/g, "\n");
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
    acceptNode: node => skipped.has(node.nodeName.toUpperCase())
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT
  });
  let before = "";
  let after = "";
  let started = false;
  let chosen = false;
  let broken = false;
  let lastBlock = null;
  let node;
  while ((node = walker.nextNode())) {
    if (node.nodeType !== Node.TEXT_NODE) {
      if (node.nodeName.toUpperCase() === "BR") broken = true;
      continue;
    }
    // A line break marks each new paragraph, because context only helps to
    // find a passage while it stays inside the same one.
    const block = node.parentElement ? node.parentElement.closest(blocks) : null;
    const gap = broken || (lastBlock && block !== lastBlock) ? "\n" : "";
    broken = false;
    lastBlock = block;
    if (range.intersectsNode(node)) {
      const from = node === range.startContainer ? range.startOffset : 0;
      const to = node === range.endContainer ? range.endOffset : node.data.length;
      // A range can begin at the very end of one paragraph or finish at the
      // very start of another, and that paragraph break is not part of it.
      if (!started) before += gap + squash(node.data.slice(0, from));
      else if (!chosen) before += gap;
      started = true;
      chosen = chosen || node.data.slice(from, to).trim() !== "";
      after = (to === 0 ? gap : "") + squash(node.data.slice(to));
    } else if (!started && range.comparePoint(node, 0) < 0) {
      before += gap + squash(node.data);
    } else {
      after += gap + squash(node.data);
      if (after.length > contextChars * 8) break;
    }
  }
  if (/^\s/.test(raw)) before += " ";
  if (/\s$/.test(raw)) after = ` ${after}`;

  const lead = Array.from(tidy(before).trimStart());
  const rest = captured.truncated ? all.slice(maxChars) : Array.from(tidy(after));
  captured.prefix = lead.slice(-contextChars).join("");
  captured.suffix = rest.slice(0, contextChars).join("");
  captured.position = {
    start: lead.length,
    end: lead.length + Array.from(tidy(squash(captured.exact))).length
  };
  return captured;
}

async function captureSelection(tabId, { frameId = 0, fallbackText = "" } = {}) {
  let captured = null;
  try {
    const frames = await executeScript(
      tabId, captureSelectionInDocument, [SELECTION_CONTEXT_CHARS, SELECTION_MAX_CHARS], frameId
    );
    captured = frames?.[0]?.result || null;
  } catch { /* the page refused the script, so only the menu's own text is left */ }
  if (captured && captured.exact) return captured;
  const text = Array.from(String(fallbackText || "").trim());
  if (!text.length) return null;
  const highlight = { exact: text.slice(0, SELECTION_MAX_CHARS).join("") };
  if (text.length > SELECTION_MAX_CHARS) highlight.truncated = true;
  return highlight;
}

async function capturePageInDocument(options = {}) {
    const limits = {
      per_resource_bytes: 524288,
      total_resource_bytes: 3000000,
      resource_count: 48,
      html_bytes: 4500000,
      fetch_timeout_ms: 4000,
      capture_timeout_ms: 12000
    };
    const captureStartedAt = Date.now();
    const inlineResources = options.inlineResources !== false;
    const diagnostics = {
      count: 0,
      inlined: 0,
      inlined_bytes: 0,
      omitted: 0,
      omitted_by_reason: {},
      limits
    };
    const fetched = new Map();
    let fetchedResources = 0;

    function omit(reason) {
      diagnostics.omitted += 1;
      diagnostics.omitted_by_reason[reason] = (diagnostics.omitted_by_reason[reason] || 0) + 1;
    }

    function bytesToBase64(bytes) {
      let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 32768) {
        binary += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
      }
      return btoa(binary);
    }

    function acceptedMime(kind, mime) {
      if (kind === "css") return mime === "text/css";
      if (kind === "image") {
        return /^image\/(?:png|jpeg|gif|webp|avif|bmp|x-icon|vnd\.microsoft\.icon)$/.test(mime);
      }
      if (kind === "font") {
        return /^(?:font\/(?:woff2?|ttf|otf)|application\/(?:font-woff|font-sfnt|vnd\.ms-fontobject|octet-stream))$/.test(mime);
      }
      return acceptedMime("image", mime) || acceptedMime("font", mime);
    }

    async function fetchResource(rawUrl, kind, baseUrl = location.href) {
      diagnostics.count += 1;
      if (!inlineResources) {
        omit("inlining-disabled");
        return null;
      }
      let url;
      try { url = new URL(rawUrl, baseUrl); } catch {
        omit("invalid-url");
        return null;
      }
      if (!/^https?:$/.test(url.protocol)) {
        omit("unsupported-scheme");
        return null;
      }
      if (url.origin !== location.origin) {
        omit("cross-origin");
        return null;
      }
      const key = `${kind}:${url.href}`;
      if (fetched.has(key)) return fetched.get(key);
      if (fetchedResources >= limits.resource_count) {
        omit("resource-count-limit");
        return null;
      }
      const captureRemaining = limits.capture_timeout_ms - (Date.now() - captureStartedAt);
      if (captureRemaining <= 0) {
        omit("capture-time-limit");
        return null;
      }
      fetchedResources += 1;
      const pending = (async () => {
        const controller = new AbortController();
        const timeout = setTimeout(
          () => controller.abort(),
          Math.min(limits.fetch_timeout_ms, captureRemaining)
        );
        try {
          const response = await fetch(url.href, {
            credentials: "include",
            cache: "force-cache",
            redirect: "follow",
            signal: controller.signal
          });
          if (!response.ok) {
            omit("http-error");
            return null;
          }
          const finalUrl = new URL(response.url || url.href);
          if (finalUrl.origin !== location.origin) {
            omit("cross-origin-redirect");
            return null;
          }
          const mime = String(response.headers.get("content-type") || "")
            .split(";", 1)[0].trim().toLowerCase();
          if (!acceptedMime(kind, mime)) {
            omit("unsupported-type");
            return null;
          }
          const declared = Number(response.headers.get("content-length") || 0);
          if (declared > limits.per_resource_bytes) {
            omit("per-resource-limit");
            return null;
          }
          const chunks = [];
          let size = 0;
          const reader = response.body && response.body.getReader ? response.body.getReader() : null;
          if (!reader) {
            const bytes = new Uint8Array(await response.arrayBuffer());
            chunks.push(bytes);
            size = bytes.byteLength;
          } else {
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              size += value.byteLength;
              if (size > limits.per_resource_bytes) {
                await reader.cancel();
                omit("per-resource-limit");
                return null;
              }
              chunks.push(value);
            }
          }
          if (size > limits.per_resource_bytes) {
            omit("per-resource-limit");
            return null;
          }
          if (diagnostics.inlined_bytes + size > limits.total_resource_bytes) {
            omit("total-resource-limit");
            return null;
          }
          const bytes = new Uint8Array(size);
          let offset = 0;
          for (const chunk of chunks) {
            bytes.set(chunk, offset);
            offset += chunk.byteLength;
          }
          diagnostics.inlined += 1;
          diagnostics.inlined_bytes += size;
          if (kind === "css") return { text: new TextDecoder().decode(bytes), url: finalUrl.href };
          return { dataUri: `data:${mime};base64,${bytesToBase64(bytes)}`, url: finalUrl.href };
        } catch (error) {
          omit(error && error.name === "AbortError" ? "fetch-timeout" : "fetch-failed");
          return null;
        } finally {
          clearTimeout(timeout);
        }
      })();
      fetched.set(key, pending);
      return pending;
    }

    async function replaceAsync(value, regex, replacer) {
      const matches = [...value.matchAll(regex)];
      let output = "";
      let cursor = 0;
      for (const match of matches) {
        output += value.slice(cursor, match.index);
        output += await replacer(match);
        cursor = match.index + match[0].length;
      }
      return output + value.slice(cursor);
    }

    async function inlineCss(css, baseUrl, depth = 0) {
      let safeCss = String(css || "")
        .replace(/expression\s*\([^)]*\)/gi, "")
        .replace(/-moz-binding\s*:[^;]+;?/gi, "")
        .replace(/(?:-webkit-)?image-set\([^)]*\)/gi, () => {
          omit("unsupported-css-image-set");
          return "none";
        });
      safeCss = await replaceAsync(
        safeCss,
        /@import\s+(?:url\(\s*)?["']?([^"')\s;]+)["']?\s*\)?[^;]*;/gi,
        async match => {
          if (depth >= 1) {
            omit("css-import-depth");
            return "";
          }
          const resource = await fetchResource(match[1], "css", baseUrl);
          return resource ? await inlineCss(resource.text, resource.url, depth + 1) : "";
        }
      );
      return replaceAsync(
        safeCss,
        /url\(\s*(["']?)(?!data:|#)([^"')]+)\1\s*\)/gi,
        async match => {
          const extension = match[2].split(/[?#]/, 1)[0].toLowerCase();
          const kind = /\.(?:woff2?|ttf|otf|eot)$/.test(extension) ? "font" : "asset";
          const resource = await fetchResource(match[2].trim(), kind, baseUrl);
          return resource ? `url("${resource.dataUri}")` : "none";
        }
      );
    }

    const clone = document.documentElement.cloneNode(true);
    let removedElements = 0;
    let removedAttributes = 0;
    const originalImages = [...document.querySelectorAll("img")];
    const clonedImages = [...clone.querySelectorAll("img")];
    for (let index = 0; index < originalImages.length; index += 1) {
      const source = originalImages[index].currentSrc || originalImages[index].getAttribute("src");
      if (!source || !clonedImages[index]) continue;
      const resource = await fetchResource(source, "image");
      if (resource) clonedImages[index].setAttribute("src", resource.dataUri);
    }
    for (const stylesheet of document.querySelectorAll('link[rel~="stylesheet"][href]')) {
      const resource = await fetchResource(stylesheet.href, "css");
      if (!resource) continue;
      const style = clone.ownerDocument.createElement("style");
      style.textContent = await inlineCss(resource.text, resource.url);
      (clone.querySelector("head") || clone).appendChild(style);
    }
    for (const style of clone.querySelectorAll("style")) {
      style.textContent = await inlineCss(style.textContent, location.href);
    }
    for (const element of clone.querySelectorAll("[style]")) {
      element.setAttribute("style", await inlineCss(element.getAttribute("style"), location.href));
    }
    // After the image pass, which pairs live and cloned images by position.
    let removedOverlays = 0;
    for (const selector of Array.isArray(options.consentSelectors) ? options.consentSelectors : []) {
      let matches = [];
      try { matches = [...clone.querySelectorAll(selector)]; } catch { continue; }
      for (const element of matches) {
        if (!clone.contains(element)) continue;
        element.remove();
        removedOverlays += 1;
      }
    }
    if (removedOverlays) {
      // Consent managers lock scrolling while their banner is up. CSS, not UI text.
      const restoreScrolling = "html,body{overflow:auto!important}";
      const scrolling = clone.ownerDocument.createElement("style");
      scrolling.textContent = restoreScrolling;
      (clone.querySelector("head") || clone).appendChild(scrolling);
      removedElements += removedOverlays;
    }
    const blocked = "script,iframe,frame,frameset,object,embed,applet,portal,base,meta,link,form,input,button,select,textarea";
    for (const element of clone.querySelectorAll(blocked)) {
      element.remove();
      removedElements += 1;
    }
    const remoteAttrs = new Set(["src", "srcset", "poster", "background", "action", "formaction", "ping"]);
    for (const element of clone.querySelectorAll("*")) {
      for (const attribute of [...element.attributes]) {
        const name = attribute.name.toLowerCase();
        const value = attribute.value.trim().toLowerCase();
        if (name.startsWith("on") || name === "srcdoc" || name === "nonce" || name === "integrity" || name === "srcset" ||
            (remoteAttrs.has(name) && !value.startsWith("data:")) ||
            (name.endsWith("href") && element.localName !== "a" && !value.startsWith("data:")) ||
            (name === "href" && /^(javascript:|data:|file:|blob:)/.test(value))) {
          element.removeAttribute(attribute.name);
          removedAttributes += 1;
        }
      }
    }
    const selection = String(window.getSelection() || "").slice(0, 500);
    const html = "<!doctype html>\n" + clone.outerHTML;
    const byteLength = new TextEncoder().encode(html).byteLength;
    if (byteLength > limits.html_bytes) {
      return { error: "This page is larger than the 4.5 MB browser capture limit." };
    }
    return {
      html,
      source_url: location.href,
      title: document.title.slice(0, 500),
      selection,
      resources: {
        ...diagnostics,
        removed_elements: removedElements,
        removed_attributes: removedAttributes,
        removed_overlays: removedOverlays
      }
    };
}

async function consentOverlaysHidden() {
  try {
    const stored = await storageGet({ [HIDE_CONSENT_OVERLAYS_KEY]: true });
    return stored[HIDE_CONSENT_OVERLAYS_KEY] !== false;
  } catch {
    return true;
  }
}

async function captureSanitizedPage(tabId, options = {}) {
  const consentSelectors = await consentOverlaysHidden() ? CONSENT_OVERLAY_SELECTORS : [];
  const frames = await executeScript(tabId, capturePageInDocument, [{ consentSelectors, ...options }]);
  const result = frames && frames[0] ? frames[0].result : null;
  if (!result) throw new Error("The page did not allow browser capture.");
  if (result.error) throw new Error(result.error);
  return result;
}

// Firefox treats whatever an add-on hands to another program, the app on this
// computer included, as collected data, and asks before an optional type goes
// out. Only the Firefox manifest lists optional types, so on Chromium every
// check below passes without asking.
function optionalDataCollection() {
  try {
    const gecko = api.runtime.getManifest().browser_specific_settings?.gecko;
    const optional = gecko?.data_collection_permissions?.optional;
    return Array.isArray(optional) ? optional : [];
  } catch {
    return [];
  }
}

async function hasDataConsent(type) {
  if (!optionalDataCollection().includes(type)) return true;
  try {
    return Boolean(await api.permissions.contains({ data_collection: [type] }));
  } catch {
    return false;
  }
}

// Call this first thing in the click or menu handler that needs the consent,
// before anything awaits: Firefox ignores a request made outside a user action.
// An already granted type resolves true without a prompt.
function requestDataConsent(types) {
  const wanted = (Array.isArray(types) ? types : [types])
    .filter(type => optionalDataCollection().includes(type));
  if (!wanted.length) return Promise.resolve(true);
  try {
    return Promise.resolve(api.permissions.request({ data_collection: wanted }))
      .then(Boolean, () => false);
  } catch {
    return Promise.resolve(false);
  }
}

// A page copy and a selected passage are page content. Without consent the
// save keeps its address, title and typed details and loses only those.
function withoutPageContent(payload) {
  const trimmed = { ...payload };
  delete trimmed.browser_snapshot;
  delete trimmed.highlight;
  return trimmed;
}

function isSaveableUrl(url) {
  return /^https?:\/\//i.test(url || "");
}

async function readCachedList(key) {
  try {
    const stored = await storageGet({ [key]: null });
    return Array.isArray(stored[key]) ? stored[key] : null;
  } catch {
    return null;
  }
}

async function cacheList(key, values) {
  try { await storageSet({ [key]: values }); } catch { /* the live list is still shown */ }
}

// The user's own categories from the app, the last copy of them while the app
// is closed, and the bundled starter list only before the app has ever answered.
async function loadCategoryNames(config) {
  if (config && config.apiToken) {
    try {
      const response = await fetch(`${baseUrl(config)}/categories`, { headers: authHeaders(config) });
      if (response.ok) {
        const body = await response.json();
        const names = (body.categories || [])
          .map(item => typeof item === "string" ? item : item && item.name)
          .filter(Boolean);
        await cacheList(CATEGORY_CACHE_KEY, names);
        return names;
      }
    } catch { /* offline, so the cached copy below */ }
  }
  const cached = await readCachedList(CATEGORY_CACHE_KEY);
  if (cached) return cached;
  try {
    const resp = await fetch(api.runtime.getURL("categories.json"));
    return await resp.json();
  } catch {
    return [];
  }
}

async function loadCategories(datalistId, config) {
  const names = await loadCategoryNames(config);
  const datalist = document.getElementById(datalistId);
  if (!datalist) return names;
  datalist.innerHTML = "";
  for (const name of names) {
    const opt = document.createElement("option");
    opt.value = name;
    datalist.appendChild(opt);
  }
  return names;
}

function normalizeTagText(value) {
  const text = String(value ?? "").trim();
  return text.normalize ? text.normalize("NFKC") : text;
}

function tagKey(value) {
  const text = normalizeTagText(value);
  try { return text.toLocaleLowerCase("und"); } catch { return text.toLowerCase(); }
}

function splitTagInput(value) {
  return String(value ?? "").split(/[,\n]/).map(normalizeTagText).filter(Boolean);
}

function uniqueTagValues(values) {
  const source = typeof values === "string" ? splitTagInput(values) : (Array.isArray(values) ? values : [values]);
  const result = [];
  const seen = new Set();
  for (const value of source) {
    const tag = normalizeTagText(value);
    const key = tagKey(tag);
    if (tag && !seen.has(key)) {
      seen.add(key);
      result.push(tag);
    }
  }
  return result;
}

function normalizeTagInput(value) {
  return uniqueTagValues(splitTagInput(value)).join(", ");
}

function tagInputQuery(value) {
  const chunks = String(value ?? "").split(/[,\n]/);
  return normalizeTagText(chunks[chunks.length - 1] || "");
}

function rankTagSuggestions(query, availableTags, selectedTags = [], limit = 8) {
  const selected = new Set(uniqueTagValues(selectedTags).map(tagKey));
  const queryKey = tagKey(query);
  const ranked = [];
  for (const value of uniqueTagValues(availableTags)) {
    const key = tagKey(value);
    if (selected.has(key)) continue;
    let rank = 3;
    if (queryKey) {
      if (key === queryKey) rank = 0;
      else if (key.startsWith(queryKey)) rank = 1;
      else if (key.split(/\s+/).some(token => token.startsWith(queryKey))) rank = 2;
      else if (!key.includes(queryKey)) continue;
    }
    ranked.push({ value, key, rank });
  }
  const safeLimit = Math.max(1, Math.min(50, Number.parseInt(limit, 10) || 8));
  ranked.sort((left, right) => (
    left.rank - right.rank
    || (queryKey ? left.key.length - right.key.length : 0)
    || (left.key < right.key ? -1 : left.key > right.key ? 1 : 0)
    || (left.value < right.value ? -1 : left.value > right.value ? 1 : 0)
  ));
  return ranked.slice(0, safeLimit).map(item => item.value);
}

function replaceCurrentTagInput(value, replacement) {
  const raw = String(value ?? "");
  const match = /^(.*[,\n])[^,\n]*$/.exec(raw);
  return match ? `${match[1]} ${replacement}` : replacement;
}

async function loadTagVocabulary(config) {
  if (config && config.apiToken) {
    try {
      const response = await fetch(`${baseUrl(config)}/tags`, {
        headers: authHeaders(config)
      });
      if (response.ok) {
        const body = await response.json();
        const tags = uniqueTagValues((body.tags || []).map(item => typeof item === "string" ? item : item.name));
        await cacheList(TAG_CACHE_KEY, tags);
        return tags;
      }
    } catch { /* offline, so the cached copy below */ }
  }
  return (await readCachedList(TAG_CACHE_KEY)) || [];
}

function attachTagAutocomplete(inputId, availableTags, { listId, statusId } = {}) {
  const input = document.getElementById(inputId);
  const list = document.getElementById(listId);
  const status = document.getElementById(statusId);
  if (!input || !list || !status) return null;

  const state = { availableTags: uniqueTagValues(availableTags), suggestions: [], activeIndex: -1 };
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("autocomplete", "off");

  function announce(key, substitutions, fallback) {
    status.textContent = typeof extensionMessage === "function"
      ? extensionMessage(key, substitutions, fallback)
      : fallback;
  }

  function hide() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    state.activeIndex = -1;
  }

  function render({ announceCount = true } = {}) {
    state.suggestions = rankTagSuggestions(
      tagInputQuery(input.value),
      state.availableTags,
      splitTagInput(input.value),
    );
    list.replaceChildren();
    state.suggestions.forEach((value, index) => {
      const option = document.createElement("div");
      option.className = "tag-suggestion-option";
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(index === state.activeIndex));
      option.tabIndex = -1;
      option.textContent = value;
      option.addEventListener("mousedown", event => {
        event.preventDefault();
        choose(index);
      });
      list.appendChild(option);
    });
    if (!state.suggestions.length) {
      hide();
      if (announceCount && tagInputQuery(input.value)) {
        announce("tagNoMatches", [], "No matching tags. Press Enter to keep a new tag.");
      }
      return;
    }
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    if (state.activeIndex >= 0 && state.activeIndex < state.suggestions.length) {
      const selected = list.children[state.activeIndex];
      selected.setAttribute("aria-selected", "true");
      announce(
        "tagSuggestionSelected",
        [state.suggestions[state.activeIndex]],
        `Selected tag ${state.suggestions[state.activeIndex]}.`,
      );
    } else if (announceCount) {
      announce(
        "tagSuggestionsCount",
        [String(state.suggestions.length)],
        `${state.suggestions.length} tag suggestions. Use Arrow Down to choose.`,
      );
    }
  }

  function choose(index) {
    if (index < 0 || index >= state.suggestions.length) return;
    const value = state.suggestions[index];
    input.value = replaceCurrentTagInput(input.value, value);
    hide();
    announce("tagSuggestionChosen", [value], `Tag ${value} selected.`);
    input.focus();
  }

  input.addEventListener("input", () => {
    state.activeIndex = -1;
    render();
  });
  input.addEventListener("focus", () => render());
  input.addEventListener("blur", () => setTimeout(() => {
    if (document.activeElement !== input) hide();
  }, 120));
  input.addEventListener("keydown", event => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!state.suggestions.length) return;
      const direction = event.key === "ArrowDown" ? 1 : -1;
      state.activeIndex = state.activeIndex < 0
        ? (direction > 0 ? 0 : state.suggestions.length - 1)
        : (state.activeIndex + direction + state.suggestions.length) % state.suggestions.length;
      render({ announceCount: false });
      event.preventDefault();
      return;
    }
    if (event.key === "Enter") {
      if (state.activeIndex >= 0) choose(state.activeIndex);
      else {
        input.value = normalizeTagInput(input.value);
        hide();
        announce("tagsReadyToSave", [], "Tags are ready to save.");
      }
      event.preventDefault();
      return;
    }
    if (event.key === "Escape") {
      hide();
      announce("tagSuggestionsDismissed", [], "Tag suggestions dismissed.");
      event.preventDefault();
      return;
    }
    if (event.key === "Tab") {
      if (state.activeIndex >= 0) choose(state.activeIndex);
      else input.value = normalizeTagInput(input.value);
      hide();
      // Do not preventDefault: Tab must continue to the next control.
    }
  });
  render({ announceCount: false });
  return state;
}

async function loadTagsForInput(inputId, config, ids) {
  const vocabulary = await loadTagVocabulary(config);
  return attachTagAutocomplete(inputId, vocabulary, ids);
}

function renderDefaultCategoryAffordance(inputId, defaultId, hintId, category) {
  if (typeof document === "undefined") return;
  const effective = normalizeDefaultCategory(category);
  const input = document.getElementById(inputId);
  const defaultLabel = document.getElementById(defaultId);
  const hint = document.getElementById(hintId);
  if (input) {
    input.dataset.defaultCategory = effective;
    input.setAttribute("placeholder", typeof extensionMessage === "function"
      ? extensionMessage("categoryBlankPlaceholder", [effective], "Use the default category")
      : "Use the default category");
  }
  if (defaultLabel) {
    defaultLabel.textContent = typeof extensionMessage === "function"
      ? extensionMessage("categoryDefaultValue", [effective], `Default: ${effective}`)
      : `Default: ${effective}`;
  }
  if (hint) {
    hint.textContent = typeof extensionMessage === "function"
      ? extensionMessage(
        "categoryBlankHint",
        [effective],
        `Leave blank to use ${effective}. A blank category is never saved.`,
      )
      : `Leave blank to use ${effective}. A blank category is never saved.`;
  }
}

function uniqueId() {
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function normalizePendingSave(payload, reason = "API unavailable", source = "context_menu") {
  const entry = {
    id: uniqueId(),
    source,
    reason,
    attempts: 0,
    created_at: new Date().toISOString(),
    payload: {
      url: payload.url,
      title: payload.title || payload.url,
      category: normalizeDefaultCategory(payload.category),
      tags: Array.isArray(payload.tags) ? payload.tags : (payload.tags || []),
      notes: payload.notes || "",
      read_later: Boolean(payload.read_later)
    }
  };
  if (payload.highlight?.exact) entry.payload.highlight = payload.highlight;
  return entry;
}

function highlightKey(payload) {
  const highlight = payload?.highlight;
  if (!highlight) return "";
  return JSON.stringify([highlight.exact, highlight.prefix || "", highlight.suffix || ""]);
}

function mergeQueuedDetails(older, newer, source) {
  // The newest details win, except that a quick save from the context menu
  // carries no details of its own and must not blank the ones already typed.
  const quick = source === "context_menu" || source === "selection";
  const merged = {
    ...newer,
    title: newer.title && newer.title !== newer.url ? newer.title : older.title || newer.title,
    category: quick ? older.category || newer.category : newer.category,
    tags: newer.tags && newer.tags.length ? newer.tags : older.tags || [],
    notes: newer.notes || older.notes || "",
    read_later: Boolean(newer.read_later || older.read_later)
  };
  delete merged.highlight;
  if (older.highlight) merged.highlight = older.highlight;
  return merged;
}

function mergeIntoQueue(pending, entry) {
  const incoming = entry.payload || {};
  const waiting = pending.filter(item => item.payload && item.payload.url === incoming.url);
  const key = highlightKey(incoming);
  // An entry holds one passage. A second passage from the same page waits in
  // an entry of its own, behind the one that will create the bookmark.
  const target = waiting.find(item => highlightKey(item.payload) === key)
    || waiting.find(item => !key || !item.payload.highlight);
  for (const item of new Set([waiting[0], target])) {
    if (!item) continue;
    item.payload = mergeQueuedDetails(item.payload, incoming, entry.source);
    // A replay may be posting the older details right now. It removes what it
    // posted by ID, so a new ID keeps these waiting for their own turn.
    item.id = uniqueId();
  }
  if (!target) {
    pending.push(entry);
    return;
  }
  if (key) target.payload.highlight = incoming.highlight;
  target.reason = entry.reason;
  target.source = entry.source;
  target.created_at = entry.created_at;
}

async function getPendingSaves() {
  const stored = await storageGet({ [PENDING_SAVES_KEY]: [] });
  return Array.isArray(stored[PENDING_SAVES_KEY]) ? stored[PENDING_SAVES_KEY] : [];
}

let localQueueTurn = Promise.resolve();

function withQueueLock(task) {
  // The popup, the side panel and the worker each run their own copy of this
  // file, so only a browser-wide lock keeps one from writing over another.
  const locks = globalThis.navigator?.locks;
  if (locks) return locks.request(QUEUE_LOCK, task);
  const turn = localQueueTurn.then(task);
  localQueueTurn = turn.catch(() => {});
  return turn;
}

// Every change to the queue goes through here: read what is stored now, change
// it, write it back, all inside the lock. Writing from an earlier copy erases
// whatever another surface queued in between.
async function changePendingSaves(change, extra = {}) {
  return withQueueLock(async () => {
    const items = change(await getPendingSaves());
    // No cap. A queue that silently drops its oldest entries loses captures the
    // user was told were saved, so the only limit is what storage will hold, and
    // hitting that limit is reported rather than absorbed.
    await storageSet({ [PENDING_SAVES_KEY]: items, ...extra });
    await matchReplayAlarm(items.length);
    return items;
  });
}

// The alarm exists exactly while something is waiting. It outlives the worker,
// so the queue drains without a popup or side panel open.
async function matchReplayAlarm(waiting) {
  if (!api.alarms) return;
  try {
    if (!waiting) {
      await api.alarms.clear(REPLAY_ALARM);
    } else if (!(await api.alarms.get(REPLAY_ALARM))) {
      // Creating it again would restart the countdown on every new save.
      await api.alarms.create(REPLAY_ALARM, { periodInMinutes: REPLAY_ALARM_MINUTES });
    }
  } catch { /* the queue is stored, and Retry or the next change sets the alarm */ }
}

async function getPendingAlert() {
  const stored = await storageGet({ [PENDING_ALERT_KEY]: null });
  return stored[PENDING_ALERT_KEY] || null;
}

async function setPendingAlert(alert) {
  await storageSet({ [PENDING_ALERT_KEY]: alert });
}

async function flagRejectedToken(url) {
  // A context-menu save has no panel to report into, and retrying cannot fix a
  // replaced token, so the badge has to say what will.
  try {
    await setPendingAlert({
      schema: "bookmark-organizer-pro/pending-alert",
      kind: "token",
      message: "The API token was rejected. Paste the current token in Options, then retry the waiting saves.",
      url,
      at: new Date().toISOString()
    });
    await refreshPendingBadge();
  } catch { /* the capture itself is already in the journal */ }
}

async function clearRejectedTokenAlert() {
  // A pairing that just succeeded proved the new token, so the warning about
  // the old one, or about having none, is stale. Anything else still stands.
  try {
    const alert = await getPendingAlert();
    if (alert?.kind !== "token" && alert?.kind !== "setup") return;
    await clearPendingAlert();
    await refreshPendingBadge();
  } catch { /* the next successful save clears it instead */ }
}

async function clearPendingAlert() {
  await storageSet({ [PENDING_ALERT_KEY]: null });
}

function actionApi() {
  return api.action || api.browserAction || null;
}

async function refreshPendingBadge() {
  const action = actionApi();
  if (!action) return;
  const pending = await getPendingSaves();
  const alert = await getPendingAlert();
  const count = pending.length;
  const text = alert ? "!" : (count ? String(Math.min(count, 999)) : "");
  const title = alert
    ? `Bookmark Organizer Pro: ${alert.message}`
    : (count ? `Bookmark Organizer Pro: ${count} save(s) waiting to retry` : "Bookmark Organizer Pro");
  try {
    if (action.setBadgeText) await action.setBadgeText({ text });
    if (action.setBadgeBackgroundColor) {
      // Green while idle is the color a tab's saved mark shows in.
      await action.setBadgeBackgroundColor({ color: alert ? "#b42318" : count ? "#b45309" : "#15803d" });
    }
    if (action.setTitle) await action.setTitle({ title });
    // A tab's saved mark would hide a waiting count or an alert, so it goes.
    if (alert || count) await clearSavedTabMarks(action);
  } catch { /* the action surface is unavailable in this context */ }
}

async function clearSavedTabMarks(action) {
  const marked = (await readCachedList(SAVED_TABS_KEY)) || [];
  if (!marked.length) return;
  for (const tabId of marked) {
    try { await action.setBadgeText({ tabId, text: null }); } catch { /* the tab is gone */ }
  }
  await cacheList(SAVED_TABS_KEY, []);
}

// Marks the toolbar button on a tab whose page is in the library. Only while
// nothing waits and no alert stands, since those matter more.
async function markSavedTab(tabId, saved) {
  const action = actionApi();
  if (!action || !action.setBadgeText || typeof tabId !== "number") return;
  try {
    const show = Boolean(saved) && !(await getPendingAlert()) && !(await getPendingSaves()).length;
    const marked = new Set((await readCachedList(SAVED_TABS_KEY)) || []);
    if (!show && !marked.has(tabId)) return;
    // null hands the tab back to the shared badge.
    await action.setBadgeText({ tabId, text: show ? "\u2713" : null });
    if (show) marked.add(tabId);
    else marked.delete(tabId);
    await cacheList(SAVED_TABS_KEY, [...marked]);
  } catch { /* the action surface is unavailable in this context */ }
}

async function enqueuePendingSave(payload, reason = "API unavailable", source = "context_menu") {
  const normalized = normalizePendingSave(payload, reason, source);
  let pending;
  try {
    pending = await changePendingSaves(items => {
      mergeIntoQueue(items, normalized);
      return items;
    });
  } catch (error) {
    // The write failed, so the stored queue is still whatever it was before
    // this capture. Refuse the NEW entry rather than evicting older ones, and
    // make the refusal visible instead of losing it silently.
    const message = "Offline queue is full. This capture was not saved.";
    // Recording the refusal is itself a storage write, and storage being full
    // is the condition that got us here. If it fails too, the returned outcome
    // is still correct and the caller still reports it; letting the throw
    // escape would land in the caller's network catch and enqueue a second
    // time, which is how a full queue turned into "cannot reach the API".
    let pendingCount = 0;
    try {
      await setPendingAlert({
        schema: "bookmark-organizer-pro/pending-alert",
        kind: "quota",
        message,
        url: normalized.payload.url,
        at: new Date().toISOString()
      });
      await refreshPendingBadge();
      pendingCount = (await getPendingSaves()).length;
    } catch { /* the refusal is reported through the return value regardless */ }
    return { queued: false, dropped: true, pending: pendingCount, message };
  }
  await clearPendingAlert();
  await refreshPendingBadge();
  return { queued: true, dropped: false, pending: pending.length, message: "" };
}

// One replay at a time across the popup, the side panel and the worker. The
// claim is stored because those are separate realms, and it expires because any
// of them can be torn down before it hands the claim back.
async function claimReplay(owner) {
  return withQueueLock(async () => {
    const stored = await storageGet({ [REPLAY_CLAIM_KEY]: null });
    const claim = stored[REPLAY_CLAIM_KEY];
    const left = (claim?.expires_at || 0) - Date.now();
    // More time left than a claim ever gets means the clock moved back.
    if (claim && claim.owner !== owner && left > 0 && left <= REPLAY_CLAIM_MS) return false;
    try {
      await storageSet({ [REPLAY_CLAIM_KEY]: { owner, expires_at: Date.now() + REPLAY_CLAIM_MS } });
    } catch { /* storage is full, and replaying the queue is what frees it */ }
    return true;
  });
}

async function releaseReplay(owner) {
  await withQueueLock(async () => {
    const stored = await storageGet({ [REPLAY_CLAIM_KEY]: null });
    if (stored[REPLAY_CLAIM_KEY]?.owner === owner) await storageSet({ [REPLAY_CLAIM_KEY]: null });
  });
}

// The worker passes its own loadConfig, since a message it sends never reaches
// its own listener.
async function retryPendingSaves(loadConfig = getConfig) {
  const owner = uniqueId();
  if (!(await claimReplay(owner))) {
    return { attempted: 0, resolved: 0, remaining: (await getPendingSaves()).length, busy: true };
  }
  try {
    return await runPendingReplay(owner, await loadConfig());
  } finally {
    await releaseReplay(owner);
  }
}

async function runPendingReplay(owner, config) {
  const tried = new Set();
  let resolved = 0;
  // Claiming again before each entry renews the expiry, and stops this pass if
  // it stalled long enough for another one to take over.
  while (await claimReplay(owner)) {
    const item = (await getPendingSaves()).find(entry => !tried.has(entry.id));
    if (!item) break;
    tried.add(item.id);
    // Consent can be withdrawn in Firefox while a save waits, so it's checked
    // again here and a queued passage goes without it when it's gone.
    const payload = (item.payload?.highlight || item.payload?.browser_snapshot)
      && !(await hasDataConsent("websiteContent"))
      ? withoutPageContent(item.payload) : item.payload;
    const result = await saveBookmarkPayload(payload, config, {
      source: item.source || "retry", journal: false, timeoutMs: REPLAY_ENTRY_TIMEOUT_MS
    });
    const saved = isSavedStatus(result.status) || result.status === 409;
    if (saved) resolved += 1;
    // Persist after every entry rather than once at the end. A popup or side
    // panel is torn down the moment it closes, and a single write after the
    // loop meant a mid-replay close left every already-posted entry queued to
    // be posted again.
    try {
      await changePendingSaves(items => saved
        ? items.filter(entry => entry.id !== item.id)
        : items.map(entry => entry.id !== item.id ? entry : {
          ...entry,
          attempts: (entry.attempts || 0) + 1,
          reason: result.status ? `HTTP ${result.status}` : "API unavailable"
        }));
    } catch { /* a failed write leaves the entry queued, which is the safe way to fail */ }
    // The rest would be refused for the same reason, and the API slows down a
    // client that keeps sending a bad token.
    if (result.status === 401) await flagRejectedToken(item.payload.url);
    if (result.status === 401 || result.status === 429) break;
  }
  const remaining = (await getPendingSaves()).length;
  if (!remaining) await clearPendingAlert();
  await refreshPendingBadge();
  return { attempted: tried.size, resolved, remaining };
}

async function getClearedPendingSaves() {
  const stored = await storageGet({ [CLEARED_SAVES_KEY]: null });
  const snapshot = stored[CLEARED_SAVES_KEY];
  return snapshot && Array.isArray(snapshot.items) ? snapshot : null;
}

async function clearPendingSaves() {
  // No confirmation. The cleared journal is kept whole and Restore sits in the
  // same panel, so asking first buys nothing a single click cannot undo.
  const snapshot = {
    schema: "bookmark-organizer-pro/pending-saves",
    cleared_at: new Date().toISOString(),
    items: []
  };
  await changePendingSaves(items => {
    snapshot.items = items;
    return [];
  }, { [CLEARED_SAVES_KEY]: snapshot });
  await clearPendingAlert();
  await refreshPendingBadge();
  return snapshot.items.length;
}

async function restoreClearedPendingSaves() {
  const snapshot = await getClearedPendingSaves();
  if (!snapshot) return 0;
  await changePendingSaves(items => {
    const merged = [...items];
    for (const item of snapshot.items) mergeIntoQueue(merged, item);
    return merged;
  }, { [CLEARED_SAVES_KEY]: null });
  await refreshPendingBadge();
  return snapshot.items.length;
}

// The worker drains the queue while a panel is open, so the panel follows the
// stored queue instead of only its own buttons.
function onPendingSavesChanged(listener) {
  api.storage.onChanged?.addListener((changes, area) => {
    if (area === "local" && changes[PENDING_SAVES_KEY]) listener();
  });
}

function renderPendingSaves(container, pending) {
  if (!container) return;
  container.innerHTML = "";
  for (const item of pending) {
    const row = document.createElement("li");
    const page = item.payload?.title || item.payload?.url
      || extensionMessage("untitledSave", [], "Untitled save");
    const passage = Array.from(String(item.payload?.highlight?.exact || "").replace(/\s+/g, " "));
    const title = passage.length
      ? `${page} · "${passage.slice(0, 60).join("")}${passage.length > 60 ? "..." : ""}"`
      : page;
    const when = item.created_at ? new Date(item.created_at).toLocaleString()
      : extensionMessage("unknownTime", [], "Unknown time");
    const source = item.source || extensionMessage("unknownSource", [], "unknown");
    const reason = item.reason || extensionMessage("retryPending", [], "retry pending");
    row.textContent = `${title} · ${source} · ${when} · ${reason}`;
    container.appendChild(row);
  }
}

async function exportPendingSaves() {
  const pending = await getPendingSaves();
  const payload = JSON.stringify({
    schema: "bookmark-organizer-pro/pending-saves",
    exported_at: new Date().toISOString(),
    items: pending
  }, null, 2);
  const url = URL.createObjectURL(new Blob([payload], { type: "application/json" }));
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = `bookmark-organizer-pro-pending-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
  } finally {
    URL.revokeObjectURL(url);
  }
  return pending.length;
}
