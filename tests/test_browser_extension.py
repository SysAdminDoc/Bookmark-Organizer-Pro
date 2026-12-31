"""Static checks for the bundled browser extension scaffold."""

import concurrent.futures
import http.server
import importlib.util
import json
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from tests import SharedExtensionRegistryGuard

from bookmark_organizer_pro.constants import APP_VERSION


ROOT = Path(__file__).resolve().parents[1]
EXT_DIR = ROOT / "browser-extension"


def extract_js_object_literal(source: str, marker: str) -> str:
    """Return the object literal that starts after marker."""
    marker_index = source.index(marker)
    start = source.index("{", marker_index)
    depth = 0
    quote = ""
    escaped = False
    for index in range(start, len(source)):
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"', "`"}:
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f"Object literal not found after marker: {marker}")


class TestBrowserExtensionManifest(unittest.TestCase):
    def test_manifest_declares_mv3_popup_and_permissions(self):
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))

        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["version"], APP_VERSION)
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        self.assertEqual(manifest["options_page"], "options.html")
        self.assertIn("activeTab", manifest["permissions"])
        self.assertIn("scripting", manifest["permissions"])
        self.assertIn("storage", manifest["permissions"])
        self.assertIn("http://127.0.0.1/*", manifest["host_permissions"])

    def test_popup_posts_to_local_bookmark_api_with_bearer_token(self):
        popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        combined = shared_js + "\n" + popup_js

        self.assertIn("baseUrl(", shared_js)
        self.assertIn("saveBookmarkPayload", popup_js)
        self.assertIn("/bookmarks", shared_js)
        self.assertIn("http://127.0.0.1:", shared_js)
        self.assertIn("Bearer", shared_js)
        self.assertIn('"Content-Type": "application/json"', shared_js)
        self.assertIn("api.scripting.executeScript", shared_js)
        self.assertNotIn("apiToken: \"secret", combined)

    def test_options_persists_public_settings_and_delegates_token_to_background(self):
        options_js = (EXT_DIR / "options.js").read_text(encoding="utf-8")
        options_html = (EXT_DIR / "options.html").read_text(encoding="utf-8")
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")

        self.assertIn("apiPort", options_js)
        self.assertIn("apiToken", options_js)
        self.assertIn("defaultCategory", options_js)
        self.assertIn("storageSet({ apiPort: port, defaultCategory })", options_js)
        self.assertIn('{ type: "bop:set-api-token", apiToken }', options_js)
        self.assertNotIn("storageSet({ apiPort: port, apiToken", options_js)
        self.assertIn("pairExtension", options_js)
        self.assertIn('id="replacePairing"', options_html)
        self.assertIn('`${baseUrl(config)}/extension/pair`', shared_js)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pairing client harness")
    def test_shared_pairing_client_sends_explicit_rotation_contract(self):
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const calls = [];
const chrome = {
  storage: { local: { get: async values => values, set: async () => {} } },
  runtime: { sendMessage: async () => ({}), getURL: path => path }
};
const context = vm.createContext({
  chrome,
  console,
  fetch: async (url, options) => {
    calls.push({ url, options });
    return { status: 200, json: async () => ({ paired: true }) };
  }
});
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  globalThis.result = await pairExtension({ apiPort: 9876, apiToken: "secret" }, { replace: true });
})()`, context).then(() => {
  process.stdout.write(JSON.stringify({ calls, result: context.result }));
});
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        call = result["calls"][0]
        self.assertEqual(call["url"], "http://127.0.0.1:9876/extension/pair")
        self.assertEqual(call["options"]["method"], "POST")
        self.assertEqual(json.loads(call["options"]["body"]), {"replace": True})
        self.assertEqual(call["options"]["headers"]["Authorization"], "Bearer secret")
        self.assertTrue(result["result"]["body"]["paired"])

    def test_token_vault_migrates_legacy_storage_and_restricts_untrusted_access(self):
        background_js = (EXT_DIR / "background.js").read_text(encoding="utf-8")
        vault_js = (EXT_DIR / "credential-vault.js").read_text(encoding="utf-8")

        self.assertIn('importScripts("credential-vault.js")', background_js)
        self.assertIn('setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" })', background_js)
        self.assertIn('storageGet({ apiToken: "" })', background_js)
        self.assertIn('CredentialVault.setToken(legacyToken)', background_js)
        self.assertIn('storageRemove("apiToken")', background_js)
        self.assertIn('indexedDB.open(DATABASE_NAME, 1)', vault_js)
        self.assertNotIn("console.", background_js + vault_js)

    def test_extension_assets_share_runtime_and_sidepanel_styles(self):
        background_js = (EXT_DIR / "background.js").read_text(encoding="utf-8")
        options_html = (EXT_DIR / "options.html").read_text(encoding="utf-8")
        options_js = (EXT_DIR / "options.js").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        popup_css = (EXT_DIR / "popup.css").read_text(encoding="utf-8")

        self.assertIn('importScripts("i18n.js", "shared.js")', background_js)
        self.assertLess(options_html.index('src="shared.js"'), options_html.index('src="options.js"'))
        self.assertNotIn("<style", sidepanel_html)
        self.assertIn('class="sidepanel-body"', sidepanel_html)
        self.assertIn(".sidepanel-body", popup_css)
        for source in (background_js, options_js):
            self.assertNotIn("const DEFAULTS =", source)
            self.assertNotIn("function storageGet(", source)
            self.assertNotIn("function storageSet(", source)
        self.assertNotIn("async function enqueuePendingSave(", background_js)

    def test_extension_surfaces_share_premium_workspace_hierarchy_and_states(self):
        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        options_html = (EXT_DIR / "options.html").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        popup_css = (EXT_DIR / "popup.css").read_text(encoding="utf-8")

        for html in (popup_html, options_html, sidepanel_html):
            self.assertIn('class="product-header"', html)
            self.assertIn('class="brand-copy"', html)
        for html in (popup_html, sidepanel_html):
            self.assertIn('class="workspace-card form-card"', html)
            self.assertIn('aria-atomic="true"', html)

        self.assertIn("--selected:", popup_css)
        self.assertIn(".workspace-card", popup_css)
        self.assertIn('.status[data-tone="success"]', popup_css)
        self.assertIn('.status[data-tone="error"]', popup_css)
        self.assertIn("button:disabled", popup_css)
        self.assertIn("@media (max-width: 310px)", popup_css)
        self.assertNotIn("border-radius: 999", popup_css)

    def test_sidepanel_bookmark_rows_render_domain_glyphs_and_navigation_cues(self):
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('glyph.className = "bookmark-glyph"', sidepanel_js)
        self.assertIn('arrow.className = "bookmark-arrow"', sidepanel_js)
        self.assertIn('glyph.setAttribute("aria-hidden", "true")', sidepanel_js)
        self.assertIn('arrow.setAttribute("aria-hidden", "true")', sidepanel_js)

    def test_settings_popup_and_sidepanel_round_trip_through_background_vault(self):
        background_js = (EXT_DIR / "background.js").read_text(encoding="utf-8")
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        options_js = (EXT_DIR / "options.js").read_text(encoding="utf-8")

        self.assertIn('message.type === "bop:get-config"', background_js)
        self.assertIn('message.type === "bop:set-api-token"', background_js)
        self.assertIn("sender.id !== api.runtime.id", background_js)
        self.assertIn('String(sender.url || "").startsWith(trustedRoot)', background_js)
        self.assertIn('apiToken: await CredentialVault.getToken()', background_js)
        self.assertIn('runtimeMessage({ type: "bop:get-config" })', shared_js)
        self.assertIn('runtimeMessage({ type: "bop:get-config" })', options_js)
        self.assertIn('{ ...DEFAULTS, ...response.config }', shared_js)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the category boundary harness")
    def test_blank_capture_category_is_replaced_by_the_effective_default(self):
        shared = EXT_DIR / "shared.js"
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const calls = [];
const chrome = {
  storage: { local: {
    get: async values => values,
    set: async () => {}
  } },
  runtime: {
    getURL: path => path,
    sendMessage: async () => ({ ok: true, config: { apiPort: 8765, apiToken: "token", defaultCategory: "Research" } })
  }
};
    const context = vm.createContext({
      chrome,
      calls,
      fetch: async (url, options) => {
    calls.push({ url, options });
    return { status: 201, json: async () => ({}) };
  },
  console, URL, Date, Math
});
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  const config = { apiPort: 8765, apiToken: "token", defaultCategory: "Research" };
  await saveBookmarkPayload({ url: "https://example.com", title: "Example", category: "" }, config);
  globalThis.result = {
    payload: JSON.parse(calls[0].options.body),
    fallback: normalizeConfig({ defaultCategory: "" }).defaultCategory
  };
})()`, context).then(() => process.stdout.write(JSON.stringify(context.result)));
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(shared)],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["payload"]["category"], "Research")
        self.assertEqual(result["fallback"], "Uncategorized / Needs Review")

    def test_extension_category_and_search_states_are_named_and_responsive(self):
        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        options_html = (EXT_DIR / "options.html").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")
        options_js = (EXT_DIR / "options.js").read_text(encoding="utf-8")
        popup_css = (EXT_DIR / "popup.css").read_text(encoding="utf-8")

        for html, input_id, hint_id in (
            (popup_html, "category", "categoryHint"),
            (sidepanel_html, "addCategory", "addCategoryHint"),
        ):
            self.assertIn(f'id="{input_id}"', html)
            self.assertIn(f'aria-describedby="{hint_id}"', html)
            self.assertIn('class="category-default"', html)
        self.assertIn('id="defaultCategoryHint"', options_html)
        self.assertIn("normalizeDefaultCategory", options_js)
        for marker in (
            'id="searchStatus"',
            'aria-busy="false"',
            'data-i18n-aria-label="searchResults"',
        ):
            self.assertIn(marker, sidepanel_html)
        for marker in (
            "searchDebounceTimer",
            "searchRequestId",
            "searchLoading",
            "searchResultCount",
            "searchNoMatches",
            "searchError",
            "setTimeout",
        ):
            self.assertIn(marker, sidepanel_js)
        self.assertIn("min-width: 0", popup_css)
        self.assertIn("@media (max-width: 310px)", popup_css)

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is required for search state coverage")
    def test_sidepanel_search_announces_success_no_match_and_error_states(self):
        from scripts import visual_regression_smoke as visual
        from playwright.sync_api import expect, sync_playwright

        def route_handler(route):
            url = route.request.url
            if "/search?" in url and "missing" in url:
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"results": []}),
                )
            elif "/search?" in url and "error" in url:
                route.abort()
            else:
                visual.fulfill_api(route)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 430, "height": 760})
            context.add_init_script(visual.extension_init_script())
            context.route("http://127.0.0.1:8765/**", route_handler)
            page = context.new_page()
            page.goto((EXT_DIR / "sidepanel.html").as_uri(), wait_until="domcontentloaded")
            page.locator('[data-tab="search"]').click()
            status = page.locator("#searchStatus")

            page.fill("#searchInput", "Visual")
            expect(status).to_contain_text("2 bookmarks found")

            page.fill("#searchInput", "missing")
            expect(status).to_contain_text("No bookmarks matched")

            page.fill("#searchInput", "error")
            expect(status).to_contain_text("Search could not be completed")
            context.close()
            browser.close()

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is required for selection capture")
    def test_a_selection_is_captured_with_its_context_and_position(self):
        from playwright.sync_api import sync_playwright

        html = (
            "<body><h1>Title</h1><script>var hidden = 1;</script>"
            "<p id=one>First   paragraph.</p><p id=two>Second <b>bold</b> text.</p><p>Last.</p></body>"
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.set_content(html)
            page.add_script_tag(path=str(EXT_DIR / "shared.js"))
            captured = page.evaluate("""() => {
              const range = document.createRange();
              range.setStart(document.querySelector("#one").firstChild, 8);
              range.setEnd(document.querySelector("b").firstChild, 4);
              getSelection().removeAllRanges();
              getSelection().addRange(range);
              return captureSelectionInDocument(64, 10000);
            }""")
            shortened = page.evaluate("() => captureSelectionInDocument(64, 9)")
            browser.close()

        self.assertEqual(captured["exact"].split(), ["paragraph.", "Second", "bold"])
        self.assertEqual(captured["prefix"], "Title\nFirst ")
        self.assertEqual(captured["suffix"], " text.\nLast.")
        self.assertEqual(captured["position"], {"start": 12, "end": 34})
        self.assertNotIn("truncated", captured)
        self.assertEqual((shortened["exact"], shortened["truncated"]), ("paragraph", True))
        self.assertTrue(shortened["suffix"].startswith("."))

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_background_vault_migration_and_trusted_message_round_trip(self):
        harness = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const state = { apiPort: 8765, defaultCategory: "Research", apiToken: "legacy-secret" };
let vaultToken = "";
let accessLevel = "";
let messageListener;
const noopEvent = { addListener() {} };

const local = {
  async get(keys) {
    if (Array.isArray(keys)) return Object.fromEntries(keys.map(key => [key, state[key]]));
    if (typeof keys === "string") return { [keys]: state[keys] };
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return result;
  },
  async set(values) { Object.assign(state, values); },
  async remove(keys) { for (const key of [].concat(keys)) delete state[key]; },
  async setAccessLevel(details) { accessLevel = details.accessLevel; }
};

const chrome = {
  storage: { local },
  runtime: {
    id: "test-extension",
    getURL(path) { return `chrome-extension://test-extension/${path}`; },
    onInstalled: noopEvent,
    onMessage: { addListener(listener) { messageListener = listener; } }
  },
  contextMenus: { create() {}, onClicked: noopEvent },
  sidePanel: { setPanelBehavior: async () => {}, open: async () => {} }
};

const context = vm.createContext({
  chrome,
  fetch: async () => ({ status: 201 }),
  console,
  setTimeout,
  clearTimeout
});
context.globalThis = context;
context.importScripts = (...names) => {
  for (const name of names) {
    if (name === "shared.js" || name === "i18n.js") {
      vm.runInContext(fs.readFileSync(path.join(path.dirname(process.argv[1]), name), "utf8"), context);
      continue;
    }
    if (name === "credential-vault.js") {
      context.CredentialVault = {
        async getToken() { return vaultToken; },
        async setToken(value) {
          const token = typeof value === "string" ? value.trim() : "";
          if (!token) throw new Error("A token is required");
          vaultToken = token;
        }
      };
    }
  }
};

vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

function send(message, url = "chrome-extension://test-extension/popup.html") {
  return new Promise(resolve => {
    const accepted = messageListener(message, { id: "test-extension", url }, resolve);
    if (!accepted) resolve({ rejected: true });
  });
}

(async () => {
  await new Promise(resolve => setImmediate(resolve));
  const migrated = await send({ type: "bop:get-config" });
  const updated = await send({ type: "bop:set-api-token", apiToken: "replacement-secret" }, "chrome-extension://test-extension/options.html");
  const roundTrip = await send({ type: "bop:get-config" }, "chrome-extension://test-extension/sidepanel.html");
  const untrusted = await send({ type: "bop:get-config" }, "https://example.com/page");
  process.stdout.write(JSON.stringify({ accessLevel, state, vaultToken, migrated, updated, roundTrip, untrusted }));
})().catch(error => { process.stderr.write(error.message); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "background.js")],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["accessLevel"], "TRUSTED_CONTEXTS")
        self.assertNotIn("apiToken", result["state"])
        self.assertEqual(result["migrated"]["config"]["apiToken"], "legacy-secret")
        self.assertTrue(result["updated"]["ok"])
        self.assertEqual(result["vaultToken"], "replacement-secret")
        self.assertEqual(result["roundTrip"]["config"]["apiToken"], "replacement-secret")
        self.assertTrue(result["untrusted"]["rejected"])


    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the shared extension harness")
    def test_a_full_queue_is_refused_even_when_recording_the_refusal_also_fails(self):
        """Storage being full is exactly the condition the alert write hits too."""
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) result[key] = fallback;
    return result;
  },
  async set(_values) { throw new Error("QUOTA_BYTES quota exceeded"); }
};
const chrome = { storage: { local }, runtime: { sendMessage: async () => ({}), getURL: path => path } };
const context = vm.createContext({ chrome, console, fetch: async () => ({ status: 201 }), Date, Math });
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  globalThis.result = await enqueuePendingSave({ url: "https://example.com", title: "One" }, "offline");
})()`, context).then(() => process.stdout.write(JSON.stringify(context.result)));
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True, text=True, check=False, timeout=10,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        outcome = json.loads(completed.stdout)
        self.assertTrue(outcome["dropped"])
        self.assertFalse(outcome["queued"])
        self.assertIn("queue is full", outcome["message"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the shared extension harness")
    def test_a_replay_persists_after_every_entry_not_once_at_the_end(self):
        """A popup is torn down the moment it closes, mid-replay included."""
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const state = {};
const writes = [];
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return result;
  },
  async set(values) {
    Object.assign(state, values);
    if (Array.isArray(values.pendingSaves)) {
      writes.push(values.pendingSaves.map(item => item.payload.url));
    }
  }
};
const chrome = {
  storage: { local },
  runtime: {
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } }),
    getURL: path => path
  },
  action: {
    setBadgeText: async () => {},
    setBadgeBackgroundColor: async () => {},
    setTitle: async () => {}
  }
};
let call = 0;
const fetchStub = async () => {
  call += 1;
  if (call === 2) throw new Error("network down");
  return { status: 201, json: async () => ({}) };
};
const context = vm.createContext({ chrome, console, fetch: fetchStub, Date, Math, writes });
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  await enqueuePendingSave({ url: "https://a.example", title: "A" }, "offline");
  await enqueuePendingSave({ url: "https://b.example", title: "B" }, "offline");
  await enqueuePendingSave({ url: "https://c.example", title: "C" }, "offline");
  globalThis.enqueued = writes.length;
  globalThis.summary = await retryPendingSaves();
})()`, context).then(
  () => process.stdout.write(JSON.stringify({
    writes, enqueued: context.enqueued, summary: context.summary
  })),
  // Without this a rejection leaves stdout empty and the failure says only
  // "Expecting value", which hides the actual cause.
  (error) => process.stdout.write(JSON.stringify({ rejected: String(error && error.stack) }))
);
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True, text=True, check=False, timeout=15,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertNotIn("rejected", result, result.get("rejected"))
        replay_writes = result["writes"][result["enqueued"]:]
        # One write per entry, so closing the panel after any entry leaves the
        # queue matching what has actually been posted.
        self.assertGreaterEqual(len(replay_writes), 3)
        # After the first entry succeeded it is gone, and the untried entries
        # are still queued rather than lost.
        self.assertEqual(
            ["https://b.example", "https://c.example"], replay_writes[0]
        )
        # The one that failed stays; the two that succeeded do not.
        self.assertEqual(["https://b.example"], replay_writes[-1])
        self.assertEqual(2, result["summary"]["resolved"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the shared extension harness")
    def test_shared_pending_queue_normalizes_and_deduplicates(self):
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const state = {};
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return result;
  },
  async set(values) { Object.assign(state, values); }
};
const chrome = { storage: { local }, runtime: { sendMessage: async () => ({}), getURL: path => path } };
const context = vm.createContext({ chrome, console, fetch: async () => ({ status: 201 }), Date, Math });
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  await enqueuePendingSave({ url: "https://example.com", title: "First", tags: "one" }, "offline");
  await enqueuePendingSave({ url: "https://example.com", title: "Updated", tags: ["two"] }, "HTTP 503");
  globalThis.result = await getPendingSaves();
})()`, context).then(() => process.stdout.write(JSON.stringify(context.result)));
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        pending = json.loads(completed.stdout)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["payload"]["title"], "Updated")
        self.assertEqual(pending[0]["payload"]["tags"], ["two"])
        self.assertEqual(pending[0]["reason"], "HTTP 503")
        self.assertEqual(pending[0]["source"], "context_menu")

    def test_manifest_declares_sidepanel(self):
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))

        self.assertIn("sidePanel", manifest["permissions"])
        self.assertEqual(manifest["side_panel"]["default_path"], "sidepanel.html")

    def test_sidepanel_fetches_bookmarks_with_auth(self):
        sp_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")

        self.assertIn("/bookmarks", sp_js)
        self.assertIn("/search?q=", sp_js)
        self.assertIn("Bearer", shared_js)

    def test_sidepanel_uses_paginated_recent_load_more(self):
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('id="loadMoreRecent"', sidepanel_html)
        self.assertIn("RECENT_PAGE_SIZE", sidepanel_js)
        self.assertIn("offset=${recentOffset}", sidepanel_js)
        self.assertIn("data.next_offset", sidepanel_js)
        self.assertIn("data.has_more", sidepanel_js)
        self.assertIn("append: true", sidepanel_js)

    def test_sidepanel_pages_search_results_and_reports_the_real_total(self):
        """The panel rendered the first 50 hits and called that the total, with
        no way to reach the rest."""
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('id="loadMoreSearch"', sidepanel_html)
        self.assertIn("SEARCH_PAGE_SIZE", sidepanel_js)
        self.assertIn("offset=${searchOffset}", sidepanel_js)
        self.assertIn("data.count", sidepanel_js)
        self.assertNotIn("hits.slice(0, 50)", sidepanel_js)

    def test_extension_save_payloads_include_read_later_state(self):
        popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('read_later: document.getElementById("readLater").checked', popup_js)
        self.assertIn('read_later: document.getElementById("addReadLater").checked', sidepanel_js)
        self.assertIn("read_later: !item.hasBeenRead", sidepanel_js)

    def test_optional_browser_snapshot_contract_is_sanitized_and_cookie_free(self):
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn("async function captureSanitizedPage", shared_js)
        self.assertIn("async function capturePageInDocument", shared_js)
        self.assertIn('headers["X-BOP-Capture-Version"] = "1"', shared_js)
        self.assertIn('source_url: location.href', shared_js)
        self.assertIn('selection,', shared_js)
        self.assertIn('document.title.slice(0, 500)', shared_js)
        self.assertIn('element.removeAttribute(attribute.name)', shared_js)
        self.assertIn("per_resource_bytes: 524288", shared_js)
        self.assertIn("total_resource_bytes: 3000000", shared_js)
        self.assertIn('credentials: "include"', shared_js)
        self.assertIn('omit("cross-origin")', shared_js)
        self.assertIn('omit("per-resource-limit")', shared_js)
        self.assertIn('omit("total-resource-limit")', shared_js)
        self.assertNotIn("document.cookie", shared_js)
        self.assertNotIn("localStorage", shared_js)
        self.assertIn('id="captureSnapshot"', popup_html)
        self.assertIn('id="addCaptureSnapshot"', sidepanel_html)
        self.assertIn("payload.browser_snapshot = await captureSanitizedPage(activeTab.id)", popup_js)
        self.assertIn("payload.browser_snapshot = await captureSanitizedPage(tabs[0].id)", sidepanel_js)
        for html in (popup_html, sidepanel_html):
            self.assertIn("cookies are never sent", html)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the capture harness")
    def test_capture_leaves_consent_banners_out_unless_options_keep_the_page(self):
        from bookmark_organizer_pro.services.snapshot import CONSENT_OVERLAY_SELECTORS

        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        listed = re.search(r"const CONSENT_OVERLAY_SELECTORS = (\[.*?\]);", shared_js, re.DOTALL)
        self.assertEqual(json.loads(listed.group(1)), list(CONSENT_OVERLAY_SELECTORS))

        harness = r"""
const fs = require("fs");
const vm = require("vm");
// Just enough of the DOM for the capture code, with a small selector matcher.
let doc;
class El {
  constructor(tag, attrs = {}, children = [], text = "") {
    this.localName = tag;
    this.attrs = { ...attrs };
    this.children = [];
    this.parent = null;
    this.text = text;
    for (const child of children) this.appendChild(child);
  }
  get ownerDocument() { return doc; }
  get attributes() { return Object.entries(this.attrs).map(([name, value]) => ({ name, value })); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  get textContent() { return this.text; }
  set textContent(value) { this.text = String(value); }
  appendChild(child) { child.parent = this; this.children.push(child); return child; }
  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter(child => child !== this);
    this.parent = null;
  }
  contains(other) { for (let node = other; node; node = node.parent) if (node === this) return true; return false; }
  cloneNode() { return new El(this.localName, this.attrs, this.children.map(child => child.cloneNode()), this.text); }
  descendants() { return this.children.flatMap(child => [child, ...child.descendants()]); }
  matches(selector) {
    let rest = selector;
    const tag = /^([a-zA-Z][\w-]*|\*)/.exec(rest);
    if (tag) {
      if (tag[1] !== "*" && tag[1].toLowerCase() !== this.localName) return false;
      rest = rest.slice(tag[0].length);
    }
    while (rest) {
      let match;
      if ((match = /^#([\w-]+)/.exec(rest))) {
        if (this.attrs.id !== match[1]) return false;
      } else if ((match = /^\.([\w-]+)/.exec(rest))) {
        if (!String(this.attrs.class || "").split(/\s+/).includes(match[1])) return false;
      } else if ((match = /^\[([\w-]+)(?:([~^]?=)"?([^"\]]*)"?)?\]/.exec(rest))) {
        const value = this.getAttribute(match[1]);
        if (value === null) return false;
        if (match[2] === "=" && value !== match[3]) return false;
        if (match[2] === "^=" && !value.startsWith(match[3])) return false;
        if (match[2] === "~=" && !value.split(/\s+/).includes(match[3])) return false;
      } else {
        throw new Error("selector not supported by the stand-in: " + selector);
      }
      rest = rest.slice(match[0].length);
    }
    return true;
  }
  querySelectorAll(selector) {
    const parts = selector.split(",").map(part => part.trim());
    return this.descendants().filter(element => parts.some(part => element.matches(part)));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  get outerHTML() {
    const attrs = Object.entries(this.attrs).map(([name, value]) => ` ${name}="${value}"`).join("");
    return `<${this.localName}${attrs}>${this.text}${this.children.map(child => child.outerHTML).join("")}</${this.localName}>`;
  }
}
const page = new El("html", {}, [
  new El("head", {}, [new El("title", {}, [], "Story")]),
  new El("body", { style: "overflow:hidden" }, [
    new El("article", {}, [new El("p", {}, [], "Kept article text")]),
    new El("div", { id: "onetrust-consent-sdk" }, [new El("p", {}, [], "We value your privacy")]),
    new El("div", { id: "sp_message_container_991" }, [new El("p", {}, [], "Accept to continue")])
  ])
]);
doc = {
  documentElement: page,
  title: "Story",
  querySelectorAll: selector => page.querySelectorAll(selector),
  createElement: tag => new El(tag)
};
const state = {};
const chrome = {
  storage: { local: {
    async get(keys) {
      const result = {};
      for (const [key, fallback] of Object.entries(keys || {})) {
        result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
      }
      return result;
    },
    async set(values) { Object.assign(state, values); }
  } },
  runtime: { sendMessage: async () => ({}), getURL: path => path },
  scripting: { executeScript: async details => [{ result: await details.func(...details.args) }] }
};
const context = vm.createContext({
  chrome, console, document: doc, window: { getSelection: () => "" },
  location: { href: "https://news.example/story", origin: "https://news.example" },
  TextEncoder, URL, Date, Math, setTimeout, clearTimeout, AbortController, btoa,
  fetch: async () => { throw new Error("no network in this harness"); }
});
context.globalThis = context;
context.state = state;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  const hidden = await captureSanitizedPage(1, { inlineResources: false });
  state.hideConsentOverlays = false;
  const kept = await captureSanitizedPage(1, { inlineResources: false });
  globalThis.result = { hidden: hidden.html, hiddenCount: hidden.resources.removed_overlays,
                        kept: kept.html, keptCount: kept.resources.removed_overlays };
})()`, context).then(
  () => process.stdout.write(JSON.stringify(context.result)),
  error => process.stdout.write(JSON.stringify({ rejected: String(error && error.stack) }))
);
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True, text=True, check=False, timeout=15,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertNotIn("rejected", result, result.get("rejected"))
        self.assertEqual((result["hiddenCount"], result["keptCount"]), (2, 0))
        self.assertIn("Kept article text", result["hidden"])
        self.assertNotIn("We value your privacy", result["hidden"])
        self.assertNotIn("Accept to continue", result["hidden"])
        self.assertIn("html,body{overflow:auto!important}", result["hidden"])
        self.assertIn("We value your privacy", result["kept"])
        self.assertNotIn("overflow:auto!important", result["kept"])

    @unittest.skipUnless(
        importlib.util.find_spec("playwright"),
        "Playwright is required for the authenticated capture fixture",
    )
    def test_authenticated_fixture_capture_is_bounded_and_offline_renderable(self):
        from playwright.sync_api import sync_playwright

        image = b"\x89PNG\r\n\x1a\n" + (b"i" * 64)
        large_image = b"\x89PNG\r\n\x1a\n" + (b"x" * 524_281)
        aggregate_image = b"\x89PNG\r\n\x1a\n" + (b"a" * 449_992)
        font = b"wOF2" + (b"f" * 64)
        unauthorized_assets = []

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/":
                    aggregate = "".join(
                        f'<img class="aggregate" src="/aggregate-{index}.png">'
                        for index in range(7)
                    )
                    body = (
                        "<!doctype html><html><head>"
                        '<link rel="stylesheet" href="/style.css">'
                        "<script>document.documentElement.dataset.active='yes'</script>"
                        "</head><body onload=steal()>"
                        '<img id="hero" src="/hero.png">'
                        '<img id="large" src="/large.png">'
                        '<img id="foreign" src="http://localhost:9/private.png">'
                        f"{aggregate}<form><input value=secret></form><p>Private fixture</p>"
                        "</body></html>"
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Set-Cookie", "fixture_session=allowed; SameSite=Strict")
                else:
                    if "fixture_session=allowed" not in self.headers.get("Cookie", ""):
                        unauthorized_assets.append(self.path)
                        self.send_error(401)
                        return
                    if self.path == "/style.css":
                        body = (
                            "@font-face{font-family:fixture;src:url('/font.woff2')}"
                            "body{font-family:fixture;background-image:url('/background.png')}"
                        ).encode()
                        content_type = "text/css"
                    elif self.path in {"/hero.png", "/background.png"}:
                        body, content_type = image, "image/png"
                    elif self.path == "/large.png":
                        body, content_type = large_image, "image/png"
                    elif self.path.startswith("/aggregate-"):
                        body, content_type = aggregate_image, "image/png"
                    elif self.path == "/font.woff2":
                        body, content_type = font, "font/woff2"
                    else:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        fixture = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        fixture_thread = threading.Thread(target=fixture.serve_forever, daemon=True)
        fixture_thread.start()
        fixture_url = f"http://127.0.0.1:{fixture.server_port}/"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(fixture_url, wait_until="networkidle")
                page.evaluate("window.chrome = {}")
                page.add_script_tag(path=str(EXT_DIR / "shared.js"))
                disabled_capture = page.evaluate(
                    "capturePageInDocument({inlineResources: false})"
                )
                capture = page.evaluate("capturePageInDocument({inlineResources: true})")
                browser.close()
        finally:
            fixture.shutdown()
            fixture.server_close()
            fixture_thread.join(timeout=2)

        self.assertNotIn("error", capture)
        self.assertFalse(unauthorized_assets)
        self.assertEqual(disabled_capture["resources"]["inlined"], 0)
        self.assertGreater(
            disabled_capture["resources"]["omitted_by_reason"]["inlining-disabled"],
            0,
        )
        self.assertGreaterEqual(capture["resources"]["inlined"], 3)
        reasons = capture["resources"]["omitted_by_reason"]
        self.assertGreaterEqual(reasons["cross-origin"], 1)
        self.assertGreaterEqual(reasons["per-resource-limit"], 1)
        self.assertGreaterEqual(reasons["total-resource-limit"], 1)
        self.assertLessEqual(capture["resources"]["inlined_bytes"], 3_000_000)
        self.assertNotIn("<script", capture["html"].lower())
        self.assertNotIn("<form", capture["html"].lower())
        self.assertNotIn("onload=", capture["html"].lower())
        self.assertIn("data:image/png;base64,", capture["html"])
        self.assertIn("data:font/woff2;base64,", capture["html"])
        self.assertNotIn("/hero.png", capture["html"])
        self.assertNotIn("/style.css", capture["html"])
        self.assertNotRegex(capture["html"], r'(?:src|href)=["\']https?://')
        self.assertNotRegex(capture["html"], r'url\(["\']?https?://')

    def test_popup_save_payload_contract_maps_form_fields(self):
        popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        payload = extract_js_object_literal(popup_js, "const payload =")

        self.assertIn("url: activeTab.url", payload)
        self.assertIn("title: activeTab.title || activeTab.url", payload)
        self.assertIn('category: document.getElementById("category").value.trim() || values.defaultCategory', payload)
        self.assertIn('tags: normalizeTagInput(document.getElementById("tags").value)', payload)
        self.assertIn('loadTagsForInput("tags"', popup_js)
        self.assertIn("rankTagSuggestions", shared_js)
        self.assertIn('notes: document.getElementById("notes").value', payload)
        self.assertIn('read_later: document.getElementById("readLater").checked', payload)

    def test_sidepanel_save_payload_contract_maps_form_fields(self):
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")
        payload = extract_js_object_literal(sidepanel_js, "const payload =")

        self.assertIn("url,", payload)
        self.assertIn("title: titleEl.dataset.tabTitle || url", payload)
        self.assertIn('category: document.getElementById("addCategory").value.trim() || config.defaultCategory', payload)
        self.assertIn('tags: normalizeTagInput(document.getElementById("addTags").value)', payload)
        self.assertIn('loadTagsForInput("addTags"', sidepanel_js)
        self.assertIn('notes: document.getElementById("addNotes").value', payload)
        self.assertIn('read_later: document.getElementById("addReadLater").checked', payload)

    def test_tag_autocomplete_contract_covers_keyboard_mouse_and_live_region(self):
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")

        for source in (popup_html, sidepanel_html):
            self.assertIn('role="listbox"', source)
            self.assertIn('aria-expanded="false"', source)
            self.assertIn('role="status" aria-live="polite"', source)
            self.assertIn('data-i18n="tagsHint"', source)
        for marker in (
            "normalizeTagInput",
            "uniqueTagValues",
            "tagInputQuery",
            "rankTagSuggestions",
            'event.key === "ArrowDown"',
            'event.key === "ArrowUp"',
            'event.key === "Enter"',
            'event.key === "Escape"',
            'event.key === "Tab"',
            "mousedown",
            "NFKC",
        ):
            self.assertIn(marker, shared_js)

    def test_reading_list_import_payload_contract_maps_read_state(self):
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")
        payload = extract_js_object_literal(sidepanel_js, "saveBookmarkPayload({")

        self.assertIn("url: item.url", payload)
        self.assertIn("title: item.title || item.url", payload)
        self.assertIn("category: config.defaultCategory", payload)
        self.assertIn("read_later: !item.hasBeenRead", payload)

    def test_background_quick_save_payload_contract_maps_context_fields(self):
        background_js = (EXT_DIR / "background.js").read_text(encoding="utf-8")
        payload = extract_js_object_literal(background_js, "const payload =")

        self.assertIn("url,", payload)
        self.assertIn("title: title || url", payload)
        self.assertIn("category: values.defaultCategory", payload)
        self.assertIn("tags: []", payload)
        self.assertIn('notes: notes || ""', payload)

    def test_extension_pending_save_queue_contract(self):
        shared_js = (EXT_DIR / "shared.js").read_text(encoding="utf-8")
        background_js = (EXT_DIR / "background.js").read_text(encoding="utf-8")
        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        sidepanel_html = (EXT_DIR / "sidepanel.html").read_text(encoding="utf-8")
        popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
        sidepanel_js = (EXT_DIR / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('PENDING_SAVES_KEY = "pendingSaves"', shared_js)
        self.assertIn("enqueuePendingSave", background_js)
        self.assertIn("saveBookmarkPayload(payload, values, { source })", background_js)
        self.assertIn("HTTP ${response.status}", shared_js)
        self.assertIn("API unavailable", shared_js)
        self.assertIn("isSavedStatus(result.status) || result.status === 409", shared_js)
        for html in (popup_html, sidepanel_html):
            self.assertIn('id="pendingPanel"', html)
            self.assertIn('id="pendingCount"', html)
            self.assertIn('id="retryPending"', html)
            self.assertIn('id="clearPending"', html)
            self.assertIn('id="exportPending"', html)
            self.assertIn('id="restorePending"', html)
        for js in (popup_js, sidepanel_js):
            self.assertIn("refreshPendingPanel", js)
            self.assertIn("retryPendingSaves", js)
            self.assertIn("clearPendingSaves", js)

    def test_a_replayed_capture_answered_200_counts_as_saved(self):
        """R-143. A capture retried against a row the first attempt already
        persisted comes back 200, not 201. Every save surface used to compare
        against 201 alone, so the drain would have kept requeueing a save the
        server had just stored."""
        harness = """
const fs = require("fs");
const vm = require("vm");
const chrome = {
  storage: { local: { get: async values => values, set: async () => {} } },
  runtime: { sendMessage: async () => ({}), getURL: path => path }
};
const context = vm.createContext({ chrome, console, fetch: async () => ({}) });
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`globalThis.result = {
  saved: [200, 201].map(isSavedStatus),
  notSaved: [400, 403, 409, 422, 500, 503, 0].map(isSavedStatus),
  retryable: [408, 425, 429, 500, 503].map(isRetryableSaveStatus),
  notRetryable: [200, 201, 400, 409, 422].map(isRetryableSaveStatus)
}`, context);
process.stdout.write(JSON.stringify(context.result));
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["saved"], [True, True])
        self.assertEqual(result["notSaved"], [False] * 7)
        self.assertEqual(result["retryable"], [True] * 5)
        self.assertEqual(result["notRetryable"], [False] * 5)

        for name in ("background.js", "popup.js", "sidepanel.js"):
            source = (EXT_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("status === 201", source, f"{name} still gates on 201 alone")

    def test_extension_assets_exist(self):
        for name in [
            "manifest.json",
            "popup.html",
            "popup.js",
            "popup.css",
            "i18n.js",
            "options.html",
            "options.js",
            "shared.js",
            "credential-vault.js",
            "sidepanel.html",
            "sidepanel.js",
        ]:
            self.assertTrue((EXT_DIR / name).is_file(), name)

    def test_release_metadata_versions_match_app_version(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
        main_text = (ROOT / "main.py").read_text(encoding="utf-8")
        spec_text = (ROOT / "packaging" / "bookmark_organizer.spec").read_text(encoding="utf-8")
        version_info = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")

        self.assertRegex(pyproject_text, re.compile(rf'^version = "{re.escape(APP_VERSION)}"$', re.MULTILINE))
        self.assertEqual(manifest["version"], APP_VERSION)
        self.assertIn(f'BOOTSTRAP_APP_VERSION = "{APP_VERSION}"', main_text)
        self.assertIn(f'APP_VERSION = "{APP_VERSION}"', spec_text)

        file_version = ".".join((*APP_VERSION.split("."), "0"))
        tuple_version = ", ".join((*APP_VERSION.split("."), "0"))
        self.assertIn(f"filevers=({tuple_version})", version_info)
        self.assertIn(f"prodvers=({tuple_version})", version_info)
        self.assertRegex(version_info, re.compile(rf"FileVersion'.*{re.escape(file_version)}"))
        self.assertRegex(version_info, re.compile(rf"ProductVersion'.*{re.escape(file_version)}"))


class TestBrowserExtensionApiRoundTrip(SharedExtensionRegistryGuard, unittest.TestCase):
    # Outer bound for anything these tests wait on. Each wait ends on an event,
    # so a fast run never sits it out; a slow PC only needs it to be generous.
    EVENT_BOUND = 30.0

    def _hold_deadlines(self):
        """Hand the server's request deadlines to the test to expire.

        A real 0.2 second deadline races the assertions on a busy PC: it can
        expire before the test looks, or cut off the health check itself.
        Returns the list of deadline timers the server has armed.
        """
        from bookmark_organizer_pro.services import api as api_module

        real_timer = api_module.threading.Timer
        armed = []

        class HeldTimer:
            def __init__(self, interval, function, args=None, kwargs=None):
                self.interval = interval
                self.function = function
                self.args = tuple(args or ())
                self.kwargs = dict(kwargs or {})
                self.cancelled = False
                self.daemon = True

            def start(self):
                armed.append(self)

            def cancel(self):
                self.cancelled = True

        def make_timer(interval, function, args=None, kwargs=None):
            if getattr(function, "__name__", "") != "_expire_deadline":
                return real_timer(interval, function, args=args, kwargs=kwargs)
            return HeldTimer(interval, function, args, kwargs)

        patcher = mock.patch.object(api_module.threading, "Timer", make_timer)
        patcher.start()
        self.addCleanup(patcher.stop)
        return armed

    def _expire_deadline(self, armed, interval: float, message: str):
        """Wait for the one live deadline of this length, then let it pass."""
        def live():
            return [
                timer for timer in list(armed)
                if not timer.cancelled and timer.interval == interval
            ]

        self._wait_for(lambda: len(live()) == 1, timeout=self.EVENT_BOUND, message=message)
        timer = live()[0]
        timer.cancelled = True
        timer.function(*timer.args, **timer.kwargs)

    def _wait_for(self, predicate, timeout=EVENT_BOUND, message=""):
        """Poll until predicate() is true. A fixed sleep assumes the server's
        deadline timer has already run, which is exactly what fails under load."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if predicate():
                    return True
            except Exception:
                pass
            time.sleep(0.02)
        self.fail(message or "condition was not met before the timeout")

    def _make_manager(self, tmp: str):
        import main

        root = Path(tmp)
        return main.BookmarkManager(
            main.CategoryManager(filepath=root / "categories.json"),
            main.TagManager(filepath=root / "tags.json"),
            filepath=root / "bookmarks.json",
        )

    def _api_token(self) -> str:
        from bookmark_organizer_pro.services.api import _KEYRING_KEY, _KEYRING_SERVICE, _TOKEN_FILE

        if _TOKEN_FILE.exists():
            token = _TOKEN_FILE.read_text(encoding="utf-8").strip()
            if token:
                return token
        try:
            import keyring

            return keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY) or ""
        except Exception:
            return ""

    def _post_json(
        self,
        base_url: str,
        payload,
        token: str = "",
        extra_headers=None,
        path: str = "/bookmarks",
        timeout: float = 10.0,
    ):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        headers.update(extra_headers or {})
        request = urllib.request.Request(
            f"{base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def _pair_extension(self, base_url: str, token: str, origin: str, *, replace: bool = False):
        return self._post_json(
            base_url,
            {"replace": replace},
            token,
            {"Origin": origin},
            path="/extension/pair",
        )

    def _get_json(self, base_url: str, path: str, token: str = "", timeout: float = 10.0):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        request = urllib.request.Request(f"{base_url}{path}", headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_bounded_server_keeps_health_and_save_responsive_during_snapshot(self):
        import main
        from bookmark_organizer_pro.services.snapshot import SnapshotArchiver

        origin = f"chrome-extension://{'c' * 32}"
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
                max_workers=4,
            )
            slow_client = socket.socket()
            release_snapshot = threading.Event()
            snapshot_entered = threading.Event()
            original_import = SnapshotArchiver.import_browser_snapshot

            def delayed_import(archiver, *args, **kwargs):
                snapshot_entered.set()
                if not release_snapshot.wait(self.EVENT_BOUND * 2):
                    raise RuntimeError("test snapshot release timed out")
                return original_import(archiver, *args, **kwargs)

            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                status, body = self._pair_extension(base_url, token, origin)
                self.assertEqual(status, 200, body)

                slow_client.connect(("127.0.0.1", api.port))
                slow_client.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1")
                capture = {
                    "url": "https://example.com/concurrent-capture",
                    "title": "Concurrent capture",
                    "browser_snapshot": {
                        "html": "<html><body>captured</body></html>",
                        "source_url": "https://example.com/concurrent-capture",
                    },
                }
                headers = {"Origin": origin, "X-BOP-Capture-Version": "1"}
                with mock.patch.object(SnapshotArchiver, "import_browser_snapshot", delayed_import):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                        snapshot_future = executor.submit(
                            self._post_json, base_url, capture, token, headers,
                        )
                        self.assertTrue(snapshot_entered.wait(self.EVENT_BOUND))
                        health_future = executor.submit(self._get_json, base_url, "/health")
                        save_future = executor.submit(
                            self._post_json,
                            base_url,
                            {"url": "https://example.com/concurrent-save"},
                            token,
                        )
                        # The snapshot is held for longer than these waits, so
                        # a health check or save queued behind it times out.
                        self.assertEqual(health_future.result(timeout=self.EVENT_BOUND)[1]["status"], "ok")
                        self.assertEqual(save_future.result(timeout=self.EVENT_BOUND)[0], 201)
                        release_snapshot.set()
                        snapshot_status, snapshot_body = snapshot_future.result(timeout=self.EVENT_BOUND)
                self.assertEqual(snapshot_status, 201, snapshot_body)
                self.assertTrue(snapshot_body["browser_snapshot"]["stored"])
                self.assertEqual(len(manager.get_all_bookmarks()), 2)
            finally:
                release_snapshot.set()
                slow_client.close()
                api.stop()

    def test_slow_headers_and_bodies_expire_and_release_the_worker(self):
        import main

        header_deadline = self.EVENT_BOUND + 1
        request_deadline = self.EVENT_BOUND + 2
        armed = self._hold_deadlines()
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                extension_origins_file=Path(tmp) / "approved-origins.json",
                port=0,
                max_workers=1,
                header_deadline_seconds=header_deadline,
                request_deadline_seconds=request_deadline,
                # Longer than any wait here, so only an expired deadline frees
                # the worker.
                io_timeout_seconds=self.EVENT_BOUND * 3,
            )
            header_client = socket.socket()
            body_client = socket.socket()
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"

                header_client.connect(("127.0.0.1", api.port))
                header_client.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1")
                self._wait_for(
                    lambda: api._server.at_capacity,
                    message="the slow client never took the only worker",
                )
                with self.assertRaises(urllib.error.HTTPError) as busy:
                    self._get_json(base_url, "/health")
                self.assertEqual(busy.exception.code, 503)
                # The header deadline must release the admission slot.
                self._expire_deadline(
                    armed, header_deadline, "the slow client's header deadline was never armed",
                )
                self._wait_for(
                    lambda: self._get_json(base_url, "/health")[0] == 200,
                    message="the header deadline never released the worker",
                )
                # Let the health checks finish, so the only deadline left to
                # expire below is the slow body's.
                self._wait_for(
                    lambda: not [timer for timer in list(armed) if not timer.cancelled],
                    message="a finished request kept its deadline armed",
                )

                body_client.connect(("127.0.0.1", api.port))
                request_headers = (
                    "POST /bookmarks HTTP/1.1\r\n"
                    "Host: 127.0.0.1\r\n"
                    f"Authorization: Bearer {token}\r\n"
                    "Content-Type: application/json\r\n"
                    "Content-Length: 100\r\n\r\n"
                ).encode("ascii")
                body_client.sendall(request_headers + b"{")
                self._expire_deadline(
                    armed, request_deadline, "the slow body's request deadline was never armed",
                )
                self._wait_for(
                    lambda: self._get_json(base_url, "/health")[1]["status"] == "ok",
                    message="the body deadline never released the worker",
                )
                self.assertEqual(manager.get_all_bookmarks(), [])
            finally:
                header_client.close()
                body_client.close()
                api.stop()

    def test_handler_deadline_disconnects_a_stalled_request_without_blocking_health(self):
        import main

        request_deadline = self.EVENT_BOUND + 2
        armed = self._hold_deadlines()
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                extension_origins_file=Path(tmp) / "approved-origins.json",
                port=0,
                max_workers=2,
                request_deadline_seconds=request_deadline,
                io_timeout_seconds=self.EVENT_BOUND * 3,
            )
            release_handler = threading.Event()
            handler_entered = threading.Event()
            original_stats = manager.get_statistics

            def delayed_stats():
                handler_entered.set()
                release_handler.wait(self.EVENT_BOUND * 3)
                return original_stats()

            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                with mock.patch.object(manager, "get_statistics", delayed_stats):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                        stalled = executor.submit(
                            self._get_json, base_url, "/stats", token, self.EVENT_BOUND,
                        )
                        self.assertTrue(handler_entered.wait(self.EVENT_BOUND))
                        self.assertEqual(self._get_json(base_url, "/health")[1]["status"], "ok")
                        self._expire_deadline(
                            armed, request_deadline, "the stalled request's deadline was never armed",
                        )
                        with self.assertRaises((OSError, urllib.error.URLError)) as cut_off:
                            stalled.result(timeout=self.EVENT_BOUND * 2)
                        # The server hung up on it. A client that gave up on its
                        # own would show a timeout instead.
                        self.assertNotIsInstance(cut_off.exception, TimeoutError)
                        self.assertNotIsInstance(getattr(cut_off.exception, "reason", None), TimeoutError)
                        release_handler.set()
            finally:
                release_handler.set()
                api.stop()

    def test_extension_origin_pairing_rejects_unpaired_and_supports_explicit_rotation(self):
        import main

        first_origin = f"chrome-extension://{'a' * 32}"
        second_origin = f"chrome-extension://{'b' * 32}"
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"

                preflight = urllib.request.Request(
                    f"{base_url}/bookmarks",
                    headers={"Origin": first_origin, "Access-Control-Request-Method": "POST"},
                    method="OPTIONS",
                )
                with self.assertRaises(urllib.error.HTTPError) as rejected_preflight:
                    urllib.request.urlopen(preflight, timeout=3)
                self.assertEqual(rejected_preflight.exception.code, 403)
                self.assertNotIn("Access-Control-Allow-Origin", rejected_preflight.exception.headers)

                status, body = self._post_json(
                    base_url,
                    {"url": "https://example.com/unpaired"},
                    token,
                    {"Origin": first_origin},
                )
                self.assertEqual(status, 403)
                self.assertIn("not paired", body["error"])

                status, body = self._pair_extension(base_url, token, first_origin)
                self.assertEqual(status, 200, body)
                self.assertTrue(body["paired"])
                self.assertTrue(body["changed"])

                with urllib.request.urlopen(preflight, timeout=3) as allowed_preflight:
                    self.assertEqual(allowed_preflight.status, 204)
                    self.assertEqual(allowed_preflight.headers["Access-Control-Allow-Origin"], first_origin)

                status, body = self._post_json(
                    base_url,
                    {"url": "https://example.com/paired"},
                    token,
                    {"Origin": first_origin},
                )
                self.assertEqual(status, 201, body)

                status, body = self._pair_extension(base_url, token, second_origin)
                self.assertEqual(status, 409)
                self.assertTrue(body["replace_required"])

                status, body = self._pair_extension(base_url, token, second_origin, replace=True)
                self.assertEqual(status, 200, body)
                self.assertTrue(body["paired"])

                status, _ = self._post_json(
                    base_url,
                    {"url": "https://example.com/old-extension"},
                    token,
                    {"Origin": first_origin},
                )
                self.assertEqual(status, 403)

                status, body = self._post_json(
                    base_url,
                    {"url": "https://example.com/non-browser-client"},
                    token,
                )
                self.assertEqual(status, 201, body)

                persisted = json.loads((Path(tmp) / "approved-origins.json").read_text(encoding="utf-8"))
                self.assertEqual(persisted["origins"], [second_origin])
            finally:
                api.stop()

    def test_extension_save_paths_round_trip_through_local_api(self):
        import main

        extension_payloads = [
            (
                "popup",
                {
                    "url": "https://example.com/popup-save",
                    "title": "Popup Save",
                    "category": "Research",
                    "tags": "ai, browser, ai",
                    "notes": "Selected: Popup passage",
                    "read_later": True,
                },
                {
                    "title": "Popup Save",
                    "category": "Research",
                    "tags": ["ai", "browser"],
                    "notes": "Selected: Popup passage",
                    "read_later": True,
                    "read_later_position": 0,
                },
            ),
            (
                "sidepanel_add",
                {
                    "url": "https://example.com/sidepanel-save",
                    "title": "Side Panel Save",
                    "category": "Development",
                    "tags": "extension, local",
                    "notes": "Saved from side panel",
                    "read_later": False,
                },
                {
                    "title": "Side Panel Save",
                    "category": "Development",
                    "tags": ["extension", "local"],
                    "notes": "Saved from side panel",
                    "read_later": False,
                },
            ),
            (
                "reading_list_import",
                {
                    "url": "https://example.com/reading-list",
                    "title": "Reading List Item",
                    "category": "Uncategorized / Needs Review",
                    "read_later": True,
                },
                {
                    "title": "Reading List Item",
                    "category": "Uncategorized / Needs Review",
                    "tags": [],
                    "notes": "",
                    "read_later": True,
                    "read_later_position": 1,
                },
            ),
            (
                "context_menu_quick_save",
                {
                    "url": "https://example.com/context-menu",
                    "title": "Context Menu Save",
                    "category": "Uncategorized / Needs Review",
                    "tags": [],
                    "notes": "Selected: Context passage",
                },
                {
                    "title": "Context Menu Save",
                    "category": "Uncategorized / Needs Review",
                    "tags": [],
                    "notes": "Selected: Context passage",
                    "read_later": False,
                },
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager, port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"

                status, body = self._post_json(base_url, {"url": "https://example.com/unauthorized"})
                self.assertEqual(status, 401)
                self.assertIn("Unauthorized", body["error"])

                for label, payload, expected in extension_payloads:
                    with self.subTest(label=label):
                        status, body = self._post_json(base_url, payload, token=token)
                        self.assertEqual(status, 201)
                        self.assertEqual(body["url"], payload["url"])
                        for key, value in expected.items():
                            self.assertEqual(body[key], value)

                status, body = self._post_json(base_url, extension_payloads[0][1], token=token)
                self.assertEqual(status, 409)
                self.assertIn("exists", body["error"])

                status, body = self._post_json(base_url, {"url": "file:///tmp/not-saveable"}, token=token)
                self.assertEqual(status, 400)
                self.assertIn("http", body["error"])
            finally:
                api.stop()

    def _post_json_with_headers(self, base_url, payload, token=""):
        """POST and return (status, body, headers) so Retry-After is visible."""
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            f"{base_url}/bookmarks",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read().decode("utf-8")), response.headers
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8")), error.headers

    def test_a_selected_passage_becomes_one_highlight_and_keeps_the_saved_details(self):
        import main
        from bookmark_organizer_pro.services.reader_annotations import ReaderAnnotationStore

        page = "https://example.com/article"
        highlight = {
            "exact": "Second paragraph.\n\nThird one",
            "prefix": "First paragraph.\n",
            "suffix": " ends here.",
            "position": {"start": 17, "end": 45},
            "page_url": page,
        }
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.add_bookmark_clean(
                url=page, title="Mine", category="Research", tags=["kept"], notes="My notes",
            )
            api = main.BookmarkAPI(
                manager, port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                payload = {
                    "url": page, "title": "Other", "tags": ["new"], "notes": "", "highlight": highlight,
                }
                status, first = self._post_json(base_url, payload, token)
                self.assertEqual(status, 200, first)
                replay_status, replay = self._post_json(base_url, payload, token)
                bare_status, bare = self._post_json(
                    base_url,
                    {"url": "https://example.com/new", "highlight": {"exact": "No offsets"}},
                    token,
                )
                bad_status, _ = self._post_json(
                    base_url, {"url": "https://example.com/bad", "highlight": {"exact": " "}}, token,
                )
            finally:
                api.stop()

            self.assertTrue(first["highlight"]["added"])
            self.assertEqual((replay_status, replay["highlight"]["added"]), (200, False))
            self.assertEqual((first["title"], first["tags"], first["notes"]), ("Mine", ["kept"], "My notes"))
            self.assertEqual((bare_status, bare["highlight"]["anchor_status"]), (201, "unverified"))
            self.assertEqual(bad_status, 400)
            self.assertIsNone(manager.find_by_url("https://example.com/bad"))

            store = ReaderAnnotationStore(Path(tmp) / "reader_annotations.json")
            [saved] = store.list_for_bookmark(first["id"])
            self.assertEqual(
                (saved.quote_exact, saved.quote_prefix, saved.quote_suffix, saved.char_start, saved.char_end),
                (highlight["exact"], highlight["prefix"], highlight["suffix"], 17, 45),
            )
            self.assertEqual(saved.provenance["page_url"], page)

            # No text yet leaves it waiting. The extracted article then has one
            # newline where the browser put a blank line.
            [waiting] = store.reconcile_for_bookmark(first["id"], "")
            self.assertEqual(waiting.anchor_status, "unverified")
            text = "Heading\nFirst paragraph.\nSecond paragraph.\nThird one ends here."
            [found] = store.reconcile_for_bookmark(first["id"], text)
            self.assertEqual(found.anchor_status, "reanchored")
            self.assertEqual(text[found.char_start:found.char_end], "Second paragraph.\nThird one")

    def test_search_endpoint_pages_and_reports_the_full_count(self):
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            for index in range(7):
                manager.add_bookmark_clean(
                    url=f"https://paging{index}.example.com",
                    title=f"Pageable marker {index}",
                    category="Testing",
                )
            api = main.BookmarkAPI(
                manager, port=0,
                extension_origins_file=Path(tmp) / "approved_extension_origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"

                _status, first = self._get_json(
                    base_url, "/search?q=Pageable&limit=3&offset=0", token,
                )
                _status, second = self._get_json(
                    base_url, "/search?q=Pageable&limit=3&offset=3", token,
                )

                self.assertEqual(first["count"], 7)
                self.assertEqual(first["returned"], 3)
                self.assertTrue(first["has_more"])
                self.assertEqual(first["next_offset"], 3)
                self.assertEqual(len(second["results"]), 3)
                self.assertFalse(
                    {bm["id"] for bm in first["results"]}
                    & {bm["id"] for bm in second["results"]},
                    "pages must not overlap",
                )
            finally:
                api.stop()

    def test_storage_failure_is_retryable_rather_than_a_client_error(self):
        """A save that fails because the library could not be written must not
        come back as 400: `isRetryableSaveStatus` in the extension only journals
        408/425/429/5xx, so a 400 silently discards the captured page."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager, port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"

                with mock.patch.object(
                    manager.storage, "save", side_effect=OSError("disk is full"),
                ):
                    status, body, headers = self._post_json_with_headers(
                        base_url, {"url": "https://storage-failure.example.com/a"}, token,
                    )

                self.assertEqual(status, 503)
                self.assertEqual(headers.get("Retry-After"), "5")
                self.assertIn("retried", body["error"])
                self.assertEqual(manager.get_all_bookmarks(), [])

                # A genuinely bad payload is still an unretryable client error.
                status, body, _headers = self._post_json_with_headers(
                    base_url, {"url": "file:///tmp/not-saveable"}, token,
                )
                self.assertEqual(status, 400)
            finally:
                api.stop()

    def test_a_snapshot_save_that_fails_on_storage_is_also_retryable(self):
        """The capture branch has its own handler; a storage failure there used
        to answer 422, which the extension treats as unretryable."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            origins_file = Path(tmp) / "approved_extension_origins.json"
            api = main.BookmarkAPI(manager, port=0, extension_origins_file=origins_file)
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'c' * 32}"
                status, _body = self._pair_extension(base_url, token, origin)
                self.assertEqual(status, 200)

                payload = {
                    "url": "https://snapshot-storage.example.com/a",
                    "title": "Capture",
                    "browser_snapshot": {
                        "html": "<html><body><p>Captured page body.</p></body></html>",
                        "source_url": "https://snapshot-storage.example.com/a",
                    },
                }
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                    "Origin": origin,
                    "X-BOP-Capture-Version": "1",
                }
                request = urllib.request.Request(
                    f"{base_url}/bookmarks",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with mock.patch.object(
                    manager.storage, "save", side_effect=OSError("disk is full"),
                ):
                    try:
                        with urllib.request.urlopen(request, timeout=5) as response:
                            status, response_headers = response.status, response.headers
                    except urllib.error.HTTPError as error:
                        status, response_headers = error.code, error.headers

                self.assertEqual(status, 503)
                self.assertEqual(response_headers.get("Retry-After"), "5")
                self.assertEqual(manager.get_all_bookmarks(), [])
            finally:
                api.stop()

    def test_a_snapshot_storage_failure_after_the_row_is_saved_still_answers_503(self):
        """The failing write can be the SECOND one, after add_bookmark_clean has
        already persisted the row. The rollback then fails too, and letting that
        exception escape used to skip the 503 entirely."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            origins_file = Path(tmp) / "approved_extension_origins.json"
            api = main.BookmarkAPI(manager, port=0, extension_origins_file=origins_file)
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'d' * 32}"
                self._pair_extension(base_url, token, origin)

                real_save = manager.storage.save
                calls = {"count": 0}

                def fail_after_first(*args, **kwargs):
                    calls["count"] += 1
                    if calls["count"] == 1:
                        return real_save(*args, **kwargs)
                    raise OSError("disk filled up mid-save")

                payload = {
                    "url": "https://snapshot-late.example.com/a",
                    "title": "Late failure",
                    "browser_snapshot": {
                        "html": "<html><body><p>Captured body.</p></body></html>",
                        "source_url": "https://snapshot-late.example.com/a",
                    },
                }
                request = urllib.request.Request(
                    f"{base_url}/bookmarks",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {token}",
                        "Origin": origin,
                        "X-BOP-Capture-Version": "1",
                    },
                    method="POST",
                )
                with mock.patch.object(manager.storage, "save", side_effect=fail_after_first):
                    try:
                        with urllib.request.urlopen(request, timeout=5) as response:
                            status, headers = response.status, response.headers
                            body = json.loads(response.read().decode("utf-8"))
                    except urllib.error.HTTPError as error:
                        status, headers = error.code, error.headers
                        body = json.loads(error.read().decode("utf-8"))

                self.assertEqual(status, 503)
                self.assertEqual(headers.get("Retry-After"), "5")
                # The snapshot handler must be the one that answered. Before,
                # the rollback raised and the generic outer handler replied,
                # so the failure was reported as a plain library write error.
                self.assertIn("Snapshot", body["error"])
            finally:
                api.stop()

    def test_the_retry_after_a_late_snapshot_failure_attaches_to_the_existing_row(self):
        """R-143. The first attempt persists the row and then fails to write the
        archive, so the bookmark survives the failed rollback. The extension
        retries as the 503 told it to, and that retry used to hit the duplicate
        check and get a terminal 409, discarding the page it had captured."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'e' * 32}"
                self._pair_extension(base_url, token, origin)

                url = "https://snapshot-retry.example.com/a"
                payload = {
                    "url": url,
                    "title": "Retried capture",
                    "browser_snapshot": {
                        "html": "<html><body><p>Captured body.</p></body></html>",
                        "source_url": url,
                    },
                }
                capture_headers = {"Origin": origin, "X-BOP-Capture-Version": "1"}

                real_save = manager.storage.save
                calls = {"count": 0}

                def fail_after_first(*args, **kwargs):
                    calls["count"] += 1
                    if calls["count"] == 1:
                        return real_save(*args, **kwargs)
                    raise OSError("disk filled up mid-save")

                with mock.patch.object(
                    manager.storage, "save", side_effect=fail_after_first
                ):
                    status, body = self._post_json(
                        base_url, payload, token, capture_headers
                    )
                self.assertEqual(status, 503, body)
                self.assertEqual(len(manager.get_all_bookmarks()), 1)

                # Storage recovers and the extension replays the same payload.
                status, body = self._post_json(
                    base_url, payload, token, capture_headers
                )
                self.assertEqual(status, 200, body)
                self.assertTrue(body["browser_snapshot"]["stored"])
                self.assertTrue(Path(body["snapshot_path"]).exists())
                self.assertEqual(len(manager.get_all_bookmarks()), 1)

                # A duplicate save carrying no capture is still a plain 409.
                status, body = self._post_json(
                    base_url, {"url": url, "title": "Plain duplicate"}, token
                )
                self.assertEqual(status, 409, body)
            finally:
                api.stop()

    def test_a_capture_never_overwrites_an_archive_that_is_already_there(self):
        """The attach path answers 200 for a URL already in the library. Without
        a guard, anyone holding a write token and a paired Origin could replace
        the saved copy of any bookmark just by knowing its URL, and the first
        version of this fix let them."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'f' * 32}"
                self._pair_extension(base_url, token, origin)
                capture_headers = {"Origin": origin, "X-BOP-Capture-Version": "1"}

                url = "https://curated.example.com/page"
                good = {
                    "url": url,
                    "title": "Curated",
                    "browser_snapshot": {
                        "html": "<html><body><p>The copy the user kept.</p></body></html>",
                        "source_url": url,
                    },
                }
                status, body = self._post_json(base_url, good, token, capture_headers)
                self.assertEqual(status, 201, body)
                kept = Path(body["snapshot_path"])
                self.assertTrue(kept.exists())
                original = kept.read_bytes()

                attacker = dict(good, title="Replaced")
                attacker["browser_snapshot"] = {
                    "html": "<html><body><p>Replacement content.</p></body></html>",
                    "source_url": url,
                }
                status, body = self._post_json(base_url, attacker, token, capture_headers)
                self.assertEqual(status, 409, body)
                self.assertEqual(kept.read_bytes(), original)
                self.assertEqual(len(manager.get_all_bookmarks()), 1)
                self.assertEqual(manager.get_all_bookmarks()[0].title, "Curated")
            finally:
                api.stop()

    def test_a_damaged_manifest_does_not_make_an_archive_replaceable(self):
        """The guard used to ask SnapshotArchiver.has_snapshot, which answers
        "is this readable" and turns a corrupt sidecar into a plain False. A
        damaged manifest therefore made a perfectly good artifact replaceable
        by anyone who knew the URL. The guard now asks whether a file is there,
        which is the question that decides who owns the bytes."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'g' * 32}"
                self._pair_extension(base_url, token, origin)
                capture_headers = {"Origin": origin, "X-BOP-Capture-Version": "1"}

                url = "https://keepme.example.com/page"
                payload = {
                    "url": url,
                    "title": "Keep me",
                    "browser_snapshot": {
                        "html": "<html><body><p>Worth keeping.</p></body></html>",
                        "source_url": url,
                    },
                }
                status, body = self._post_json(base_url, payload, token, capture_headers)
                self.assertEqual(status, 201, body)
                kept = Path(body["snapshot_path"])
                original = kept.read_bytes()

                for damage in ("corrupt-manifest", "missing-manifest", "truncated-artifact"):
                    with self.subTest(damage=damage):
                        manifest = kept.with_name(kept.name + ".manifest.json")
                        if damage == "corrupt-manifest":
                            manifest.write_text("{ not json", encoding="utf-8")
                        elif damage == "missing-manifest":
                            manifest.unlink(missing_ok=True)
                        else:
                            kept.write_bytes(original[: len(original) // 2])

                        replacement = dict(payload, title="Replacement")
                        replacement["browser_snapshot"] = {
                            "html": "<html><body><p>Replacement content.</p></body></html>",
                            "source_url": url,
                        }
                        before = kept.read_bytes()
                        status, body = self._post_json(
                            base_url, replacement, token, capture_headers
                        )
                        self.assertEqual(status, 409, body)
                        self.assertEqual(kept.read_bytes(), before)
                        self.assertEqual(len(manager.get_all_bookmarks()), 1)

                        # Put the artifact back for the next round.
                        kept.write_bytes(original)
            finally:
                api.stop()

    def test_an_attach_says_the_saved_details_were_kept(self):
        """The attach path does not write the request's title, tags, or notes
        over the row that is already there, so the response has to say so and
        every save surface has to report it differently from a fresh save."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                origin = f"chrome-extension://{'h' * 32}"
                self._pair_extension(base_url, token, origin)

                url = "https://plain.example.com/page"
                status, body = self._post_json(
                    base_url, {"url": url, "title": "Original", "tags": ["keep"]}, token
                )
                self.assertEqual(status, 201, body)

                status, body = self._post_json(
                    base_url,
                    {
                        "url": url,
                        "title": "Ignored",
                        "tags": ["ignored"],
                        "browser_snapshot": {
                            "html": "<html><body><p>Late capture.</p></body></html>",
                            "source_url": url,
                        },
                    },
                    token,
                    {"Origin": origin, "X-BOP-Capture-Version": "1"},
                )
                self.assertEqual(status, 200, body)
                self.assertTrue(body["attached_to_existing"])
                self.assertEqual(body["title"], "Original")
                self.assertEqual(body["tags"], ["keep"])
                self.assertTrue(body["browser_snapshot"]["stored"])
            finally:
                api.stop()

        for name in ("popup.js", "sidepanel.js"):
            source = (EXT_DIR / name).read_text(encoding="utf-8")
            self.assertIn("attached_to_existing", source, f"{name} reports an attach as a fresh save")
            self.assertIn("offlineCopyAddedToExisting", source)
        messages = json.loads(
            (EXT_DIR / "_locales/en/messages.json").read_text(encoding="utf-8")
        )
        self.assertIn("offlineCopyAddedToExisting", messages)

    def test_typed_details_merge_into_the_saved_row_without_replacing_it(self):
        """A 409 leaves the row as it was, and the merge route adds what was typed."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                url = "https://merge.example.com/page"
                status, body = self._post_json(
                    base_url,
                    {"url": url, "title": "Original", "tags": ["keep"], "notes": "First note"},
                    token,
                )
                self.assertEqual(status, 201, body)
                status, body = self._post_json(base_url, {"url": url, "tags": ["new"]}, token)
                self.assertEqual(status, 409, body)

                typed = {"url": url, "tags": "Keep, new", "notes": "Typed", "read_later": True}
                status, body = self._post_json(base_url, typed, token, path="/bookmarks/merge")
                self.assertEqual(status, 200, body)
                self.assertEqual(
                    (body["added_tags"], body["notes_added"], body["read_later_added"]),
                    (["new"], True, True),
                )
                stored = manager.find_by_url(url)
                self.assertEqual(stored.title, "Original")
                self.assertEqual(stored.tags, ["keep", "new"])
                self.assertEqual(stored.notes, "First note\n\nTyped")
                self.assertTrue(stored.read_later)

                # The same details sent again change nothing.
                status, body = self._post_json(base_url, typed, token, path="/bookmarks/merge")
                self.assertEqual((status, body["added_tags"], body["notes_added"]), (200, [], False))
                self.assertEqual(manager.find_by_url(url).notes, "First note\n\nTyped")

                status, _ = self._post_json(
                    base_url, {"url": "https://missing.example.com/"}, token, path="/bookmarks/merge"
                )
                self.assertEqual(status, 404)
            finally:
                api.stop()

    def test_a_saved_page_is_found_by_url_and_its_details_replaced(self):
        """R-245: the popup looks a page up by URL and edits what it holds."""
        import main

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager, port=0, extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                url = "https://saved.example.com/page?a=1&b=2"
                status, body = self._post_json(
                    base_url,
                    {"url": url, "title": "Kept title", "category": "Reading", "tags": ["old"], "notes": "Old"},
                    token,
                )
                self.assertEqual(status, 201, body)

                quoted = urllib.parse.quote(url, safe="")
                status, found = self._get_json(base_url, f"/bookmarks?url={quoted}", token)
                self.assertEqual((status, found["count"]), (200, 1))
                self.assertEqual(
                    (found["bookmarks"][0]["category"], found["bookmarks"][0]["tags"]), ("Reading", ["old"])
                )
                status, missing = self._get_json(
                    base_url, "/bookmarks?url=" + urllib.parse.quote("https://new.example.com/", safe=""), token
                )
                self.assertEqual((status, missing["bookmarks"]), (200, []))

                status, body = self._post_json(
                    base_url,
                    {"url": url, "category": "Work", "tags": "fresh, Fresh, two", "notes": "", "read_later": True},
                    token,
                    path="/bookmarks/update",
                )
                self.assertEqual(status, 200, body)
                stored = manager.find_by_url(url)
                self.assertEqual(
                    (stored.title, stored.category, stored.tags, stored.notes, stored.read_later),
                    ("Kept title", "Work", ["fresh", "two"], "", True),
                )
                self.assertEqual(body["category"], "Work")

                status, _ = self._post_json(
                    base_url, {"url": url, "category": "  "}, token, path="/bookmarks/update"
                )
                self.assertEqual((status, manager.find_by_url(url).category), (400, "Work"))
                status, _ = self._post_json(
                    base_url, {"url": "https://missing.example.com/", "tags": []}, token, path="/bookmarks/update"
                )
                self.assertEqual(status, 404)
            finally:
                api.stop()

    def test_authenticated_browser_snapshot_is_sanitized_and_stored(self):
        import main

        malicious_html = """<!doctype html><html><head>
        <script>document.cookie='stolen=1'</script>
        <style>@import url(https://tracker.example/a.css);
        @font-face{font-family:safe;src:url(data:font/woff2;base64,d09GMg==)}
        body{color:red;background:url(data:image/png;base64,iVBORw0KGgo=)}
        .unsafe{background:url(data:image/svg+xml;base64,PHN2Zz4=)}</style>
        </head><body onload="steal()">
        <iframe src="https://private.example/account"></iframe>
        <img src="https://private.example/avatar" onerror="steal()">
        <img id="embedded" src="data:image/png;base64,iVBORw0KGgo=">
        <img id="unsafe" src="data:image/svg+xml;base64,PHN2Zz4=">
        <a href="javascript:steal()">bad</a><a href="https://example.com/next">next</a>
        <form action="https://evil.example"><input value="secret"></form>
        <p>Authenticated account content</p></body></html>"""
        url = "https://example.com/account?session-page=1"
        payload = {
            "url": url,
            "title": "Account",
            "browser_snapshot": {
                "html": malicious_html,
                "source_url": url,
                "title": "Account",
                "selection": "private selection",
                "resources": {
                    "count": 9,
                    "inlined": 3,
                    "inlined_bytes": 128,
                    "omitted": 6,
                    "omitted_by_reason": {"cross-origin": 4, "per-resource-limit": 2},
                },
            },
        }
        capture_headers = {
            "Origin": f"chrome-extension://{'a' * 32}",
            "X-BOP-Capture-Version": "1",
        }

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                status, body = self._pair_extension(
                    f"http://127.0.0.1:{api.port}", token, capture_headers["Origin"],
                )
                self.assertEqual(status, 200, body)
                status, body = self._post_json(
                    f"http://127.0.0.1:{api.port}", payload, token, capture_headers,
                )
                self.assertEqual(status, 201, body)
                self.assertTrue(body["browser_snapshot"]["stored"])
                self.assertEqual(body["browser_snapshot"]["resource_count"], 9)
                self.assertEqual(body["browser_snapshot"]["resources"]["inlined"], 3)
                self.assertEqual(
                    body["browser_snapshot"]["resources"]["omitted_by_reason"],
                    {"cross-origin": 4, "per-resource-limit": 2},
                )
                snapshot_path = Path(body["snapshot_path"])
                self.assertTrue(snapshot_path.is_file())
                self.assertEqual(snapshot_path.parent, Path(tmp) / "snapshots")
                stored = snapshot_path.read_text(encoding="utf-8")
                self.assertIn("Authenticated account content", stored)
                self.assertIn("cookies were never transferred", stored)
                self.assertIn("Content-Security-Policy", stored)
                self.assertNotIn("<script", stored.lower())
                self.assertNotIn("<iframe", stored.lower())
                self.assertNotIn("onload=", stored.lower())
                self.assertNotIn("javascript:", stored.lower())
                self.assertNotIn("https://private.example/avatar", stored)
                self.assertNotIn("tracker.example", stored)
                self.assertIn("data:image/png;base64,iVBORw0KGgo=", stored)
                self.assertIn("data:font/woff2;base64,d09GMg==", stored)
                self.assertNotIn("data:image/svg+xml", stored)
                self.assertFalse(list(snapshot_path.parent.glob(".*.tmp")))
            finally:
                api.stop()

    def test_browser_snapshot_rejects_untrusted_origin_and_source_mismatch(self):
        import main

        payload = {
            "url": "https://example.com/account",
            "browser_snapshot": {
                "html": "<html><body>account</body></html>",
                "source_url": "https://example.com/account",
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            api = main.BookmarkAPI(
                manager,
                port=0,
                extension_origins_file=Path(tmp) / "approved-origins.json",
            )
            try:
                api.start()
                token = self._api_token()
                base_url = f"http://127.0.0.1:{api.port}"
                status, body = self._post_json(
                    base_url, payload, token, {"X-BOP-Capture-Version": "1"},
                )
                self.assertEqual(status, 403)
                self.assertIn("Origin", body["error"])

                paired_origin = f"chrome-extension://{'b' * 32}"
                status, body = self._pair_extension(base_url, token, paired_origin)
                self.assertEqual(status, 200, body)

                payload["browser_snapshot"]["source_url"] = "https://evil.example/account"
                status, body = self._post_json(
                    base_url,
                    payload,
                    token,
                    {"Origin": paired_origin, "X-BOP-Capture-Version": "1"},
                )
                self.assertEqual(status, 400)
                self.assertIn("source URL", body["error"])
                self.assertEqual(manager.get_all_bookmarks(), [])

                payload["browser_snapshot"]["source_url"] = payload["url"]
                payload["browser_snapshot"]["html"] = "x" * 5_000_001
                status, body = self._post_json(
                    base_url,
                    payload,
                    token,
                    {"Origin": paired_origin, "X-BOP-Capture-Version": "1"},
                )
                self.assertEqual(status, 422)
                self.assertIn("5 MB", body["error"])
                self.assertEqual(manager.get_all_bookmarks(), [])
            finally:
                api.stop()


if __name__ == "__main__":
    unittest.main()


class TestPendingQueueIsLossless(unittest.TestCase):
    """R-153: an offline capture must not be dropped to make room for a newer one."""

    HARNESS_PRELUDE = r"""
const fs = require("fs");
const vm = require("vm");
const state = {};
const badge = { text: null, title: null, colors: [] };
let quotaAfter = Infinity;
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return JSON.parse(JSON.stringify(result));
  },
  async set(values) {
    for (const [key, value] of Object.entries(values)) {
      if (key === "pendingSaves" && Array.isArray(value) && value.length > quotaAfter) {
        throw new Error("QUOTA_BYTES quota exceeded");
      }
    }
    Object.assign(state, JSON.parse(JSON.stringify(values)));
  }
};
const action = {
  async setBadgeText({ text }) { badge.text = text; },
  async setBadgeBackgroundColor({ color }) { badge.colors.push(color); },
  async setTitle({ title }) { badge.title = title; }
};
// sendMessage MUST take one argument: runtimeMessage() branches on its arity,
// and a zero-arg stub sends it down the callback path, where a stub that
// returns a promise instead of calling the callback hangs forever.
const chrome = {
  storage: { local },
  action,
  runtime: {
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "test-token" } }),
    getURL: path => path
  }
};
const context = vm.createContext({
  chrome, console, Date, Math, JSON,
  fetch: async () => { throw new Error("offline"); }
});
context.globalThis = context;
context.setQuotaAfter = n => { quotaAfter = n; };
context.readBadge = () => badge;
context.readState = () => state;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
"""

    def _run(self, body):
        harness = self.HARNESS_PRELUDE + (
            'vm.runInContext(`(async () => {\n%s\n})()`, context)'
            '.then(() => process.stdout.write(JSON.stringify(context.result)),'
            ' err => { console.error(err); process.exit(1); });' % body
        )
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_a_rejected_token_keeps_the_capture_and_names_the_fix(self):
        result = self._run("""
  globalThis.fetch = async (_url, _options) => ({ status: 401, json: async () => ({}) });
  const saved = await saveBookmarkPayload(
    { url: "https://example.com/kept" }, { apiPort: 8765, apiToken: "old" }, { source: "selection" }
  );
  const rejected = { queue: (await getPendingSaves()).length, ...readBadge() };
  await clearRejectedTokenAlert();
  globalThis.result = { saved, rejected, afterPairing: { ...readBadge() } };
""")
        self.assertTrue(result["saved"]["queued"])
        self.assertEqual(result["rejected"]["queue"], 1)
        self.assertEqual(result["rejected"]["text"], "!")
        self.assertIn("Options", result["rejected"]["title"])
        self.assertEqual(result["afterPairing"]["text"], "1")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_more_than_fifty_distinct_captures_stay_queued_in_order(self):
        result = self._run("""
  for (let i = 0; i < 120; i += 1) {
    await enqueuePendingSave({ url: 'https://example.com/page-' + i, title: 'P' + i }, 'offline', 'popup');
  }
  const pending = await getPendingSaves();
  globalThis.result = {
    count: pending.length,
    first: pending[0].payload.url,
    last: pending[pending.length - 1].payload.url,
    ordered: pending.every((item, index) => item.payload.url === 'https://example.com/page-' + index)
  };
""")
        self.assertEqual(120, result["count"], "the queue evicted captures")
        self.assertEqual("https://example.com/page-0", result["first"])
        self.assertEqual("https://example.com/page-119", result["last"])
        self.assertTrue(result["ordered"], "queue order was not preserved")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_a_full_queue_refuses_the_new_capture_and_keeps_the_old_ones(self):
        result = self._run("""
  setQuotaAfter(3);
  for (let i = 0; i < 3; i += 1) {
    await enqueuePendingSave({ url: 'https://example.com/keep-' + i, title: 'K' + i }, 'offline', 'popup');
  }
  const refused = await enqueuePendingSave(
    { url: 'https://example.com/overflow', title: 'Overflow' }, 'offline', 'context_menu'
  );
  const pending = await getPendingSaves();
  globalThis.result = {
    refused,
    kept: pending.map(item => item.payload.url),
    alert: await getPendingAlert(),
    badge: readBadge()
  };
""")
        self.assertFalse(result["refused"]["queued"])
        self.assertTrue(result["refused"]["dropped"])
        self.assertEqual(
            ["https://example.com/keep-0", "https://example.com/keep-1", "https://example.com/keep-2"],
            result["kept"],
            "a full queue evicted entries instead of refusing the new capture",
        )
        self.assertEqual("quota", result["alert"]["kind"])
        self.assertEqual("https://example.com/overflow", result["alert"]["url"])
        self.assertEqual("!", result["badge"]["text"], "no visible badge for a refused capture")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_the_badge_counts_what_is_waiting(self):
        result = self._run("""
  for (let i = 0; i < 4; i += 1) {
    await enqueuePendingSave({ url: 'https://example.com/b-' + i, title: 'B' + i }, 'offline', 'popup');
  }
  globalThis.result = { badge: readBadge() };
""")
        self.assertEqual("4", result["badge"]["text"])
        self.assertIn("waiting to retry", result["badge"]["title"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_a_replay_that_runs_twice_at_once_does_not_double_post(self):
        result = self._run("""
  await enqueuePendingSave({ url: 'https://example.com/replay', title: 'R' }, 'offline', 'popup');
  let posts = 0;
  globalThis.fetch = async () => { posts += 1; return { status: 201, json: async () => ({}) }; };
  const [first, second] = await Promise.all([retryPendingSaves(), retryPendingSaves()]);
  globalThis.result = {
    posts,
    first, second,
    remaining: (await getPendingSaves()).length,
    badge: readBadge()
  };
""")
        self.assertEqual(1, result["posts"], "a concurrent replay re-posted the same capture")
        self.assertEqual(0, result["remaining"])
        self.assertEqual("", result["badge"]["text"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_a_successful_save_clears_a_previous_quota_alert(self):
        result = self._run("""
  setQuotaAfter(0);
  await enqueuePendingSave({ url: 'https://example.com/refused', title: 'X' }, 'offline', 'popup');
  const before = await getPendingAlert();
  setQuotaAfter(Infinity);
  globalThis.fetch = async () => ({ status: 201, json: async () => ({}) });
  await saveBookmarkPayload({ url: 'https://example.com/ok', title: 'OK' }, { apiToken: 't' }, { source: 'popup' });
  globalThis.result = { before: Boolean(before), after: await getPendingAlert(), badge: readBadge() };
""")
        self.assertTrue(result["before"], "the refused capture never raised an alert")
        self.assertIsNone(result["after"], "a successful save left the alert showing")
        self.assertEqual("", result["badge"]["text"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_selected_passages_wait_and_replay_without_losing_typed_details(self):
        harness = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = path.dirname(process.argv[1]);
const state = {};
let clicked;
const passage = { exact: "Exact words", prefix: "before ", suffix: " after", position: { start: 7, end: 18 } };
const chrome = {
  storage: { local: {
    async get(keys) {
      return JSON.parse(JSON.stringify(Object.fromEntries(
        Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
      )));
    },
    async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); },
    async remove(_keys) {}
  } },
  runtime: {
    getURL: name => name,
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } }),
    onInstalled: { addListener() {} },
    onMessage: { addListener() {} }
  },
  contextMenus: { create() {}, onClicked: { addListener(listener) { clicked = listener; } } },
  scripting: { executeScript: async (details) => {
    if (details.target.frameIds) throw new Error("Cannot access contents of the page");
    return [{ result: passage }];
  } }
};
const context = vm.createContext({
  chrome, console, fetch: async () => { throw new Error("offline"); },
  CredentialVault: { getToken: async () => "t" }
});
context.importScripts = (...names) => names.filter(name => name !== "credential-vault.js")
  .forEach(name => vm.runInContext(fs.readFileSync(path.join(folder, name), "utf8"), context));
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

(async () => {
  const tab = { id: 1, url: "https://example.com/page", title: "Page" };
  const click = extra => clicked({
    menuItemId: "save-to-bop-selection", pageUrl: tab.url, linkUrl: "https://example.com/link",
    selectionText: " Framed words ", ...extra
  }, tab);
  const queued = await click({});
  await click({});
  await click({ frameId: 3 });
  await vm.runInContext(`enqueuePendingSave({
    url: "https://example.com/page", title: "Page", category: "Research", tags: ["typed"], notes: "Mine"
  }, "offline", "popup")`, context);
  await click({});

  const posted = [];
  context.fetch = async (_url, options) => {
    posted.push(JSON.parse(options.body));
    return { status: posted.length === 1 ? 201 : 200, json: async () => ({}) };
  };
  const replay = await vm.runInContext("retryPendingSaves()", context);
  process.stdout.write(JSON.stringify({ queued, posted, replay }));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "background.js")],
            capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)

        self.assertEqual(result["queued"]["outcome"], "queued")
        self.assertEqual(result["replay"], {"attempted": 2, "resolved": 2, "remaining": 0})
        first, second = result["posted"]
        self.assertEqual(first["highlight"]["exact"], "Exact words")
        self.assertEqual(first["highlight"]["position"], {"start": 7, "end": 18})
        # A frame that refuses the script still gives up the menu's own text.
        self.assertEqual(second["highlight"], {"exact": "Framed words"})
        self.assertEqual({first["url"], second["url"]}, {"https://example.com/page"})
        self.assertEqual((first["category"], first["tags"], first["notes"]), ("Research", ["typed"], "Mine"))

    def test_firefox_without_data_consent_sends_no_passage_and_no_tab_addresses(self):
        harness = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = path.dirname(process.argv[1]);
const state = {};
const requested = [];
let clicked;
let activated;
const passage = { exact: "Exact words", prefix: "before ", suffix: " after" };
const browser = {
  storage: { local: {
    async get(keys) {
      return JSON.parse(JSON.stringify(Object.fromEntries(
        Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
      )));
    },
    async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); },
    async remove(_keys) {}
  } },
  runtime: {
    getURL: name => name,
    getManifest: () => ({ browser_specific_settings: { gecko: { data_collection_permissions: {
      required: ["bookmarksInfo"], optional: ["websiteContent", "browsingActivity"]
    } } } }),
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } }),
    onInstalled: { addListener() {} },
    onMessage: { addListener() {} }
  },
  permissions: {
    contains: async () => false,
    request: async (permission) => { requested.push(permission); return false; }
  },
  tabs: {
    onActivated: { addListener(listener) { activated = listener; } },
    onUpdated: { addListener() {} },
    get: async id => ({ id, url: "https://example.com/other-tab" })
  },
  contextMenus: { create() {}, onClicked: { addListener(listener) { clicked = listener; } } },
  scripting: { executeScript: async () => [{ result: passage }] }
};
const fetched = [];
const context = vm.createContext({
  browser, console,
  fetch: async (url, options) => {
    fetched.push({ url, body: options && options.body ? JSON.parse(options.body) : null });
    return { status: 201, ok: true, json: async () => ({ bookmarks: [] }) };
  },
  CredentialVault: { getToken: async () => "t" }
});
context.importScripts = (...names) => names.filter(name => name !== "credential-vault.js")
  .forEach(name => vm.runInContext(fs.readFileSync(path.join(folder, name), "utf8"), context));
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

(async () => {
  const tab = { id: 1, url: "https://example.com/page", title: "Page" };
  await clicked({ menuItemId: "save-to-bop-selection", pageUrl: tab.url, selectionText: "Exact words" }, tab);
  const menuPost = fetched.find(item => item.body)?.body;

  await vm.runInContext(`enqueuePendingSave({
    url: "https://example.com/queued", title: "Queued", tags: ["typed"],
    highlight: { exact: "Given before consent was taken back" }
  }, "offline", "popup")`, context);
  fetched.length = 0;
  await vm.runInContext("retryPendingSaves()", context);
  const replayPost = fetched.find(item => item.body)?.body;

  fetched.length = 0;
  activated({ tabId: 5 });
  await new Promise(resolve => setTimeout(resolve, 50));
  process.stdout.write(JSON.stringify({ requested, menuPost, replayPost, lookups: fetched.map(item => item.url) }));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "background.js")],
            capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)

        self.assertEqual(result["requested"], [{"data_collection": ["websiteContent"]}])
        self.assertEqual(result["menuPost"]["url"], "https://example.com/page")
        self.assertNotIn("highlight", result["menuPost"])
        self.assertEqual(result["replayPost"]["url"], "https://example.com/queued")
        self.assertEqual(result["replayPost"]["tags"], ["typed"])
        self.assertNotIn("highlight", result["replayPost"])
        self.assertEqual(result["lookups"], [])

    REALMS_PRELUDE = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = process.argv[1];
const state = {};
const alarms = new Map();
const copy = value => JSON.parse(JSON.stringify(value));
// One lock manager and one store for every realm, the way the browser has it.
let turn = Promise.resolve();
const navigator = { locks: { request(_name, task) {
  const run = turn.then(task);
  turn = run.catch(() => {});
  return run;
} } };

function realm(files, fetch) {
  const heard = {};
  const event = name => ({ addListener(listener) { heard[name] = listener; } });
  const chrome = {
    storage: { local: {
      async get(keys) {
        return copy(Object.fromEntries(
          Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
        ));
      },
      async set(values) { Object.assign(state, copy(values)); },
      async remove(_keys) {}
    } },
    alarms: {
      async get(name) { return alarms.get(name); },
      async create(name, info) { alarms.set(name, info); },
      async clear(name) { return alarms.delete(name); },
      onAlarm: event("alarm")
    },
    runtime: {
      getURL: name => name,
      sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } }),
      onInstalled: event("installed"), onStartup: event("startup"), onMessage: event("message")
    },
    contextMenus: { create() {}, onClicked: event("clicked") }
  };
  const context = vm.createContext({
    chrome, console, navigator, fetch, CredentialVault: { getToken: async () => "t" }
  });
  for (const file of files) vm.runInContext(fs.readFileSync(path.join(folder, file), "utf8"), context);
  return { heard, run: code => vm.runInContext(`(async () => { ${code} })()`, context) };
}
const queue = url => `return enqueuePendingSave({ url: "${url}", title: "T" }, "offline", "popup")`;
const waiting = () => (state.pendingSaves || []).map(item => item.payload.url);
"""

    def _run_realms(self, body):
        harness = self.REALMS_PRELUDE + (
            "(async () => {\n%s\n})().then("
            "result => process.stdout.write(JSON.stringify(result)),"
            " error => { console.error(error.stack); process.exit(1); });" % body
        )
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR)],
            capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the pending-queue harness")
    def test_two_surfaces_post_each_save_once_and_keep_what_arrives_meanwhile(self):
        result = self._run_realms(r"""
  const posts = [];
  let answer;
  const answered = new Promise(resolve => { answer = resolve; });
  let started;
  const firstPost = new Promise(resolve => { started = resolve; });
  const slow = async (_url, options) => {
    posts.push(JSON.parse(options.body).url);
    started();
    await answered;
    return { status: 201, json: async () => ({}) };
  };
  const popup = realm(["shared.js"], slow);
  const panel = realm(["shared.js"], slow);
  await popup.run(queue("https://a.example"));
  await popup.run(queue("https://b.example"));

  const first = popup.run("return retryPendingSaves()");
  await firstPost;
  const second = await panel.run("return retryPendingSaves()");
  // Typed again while its first copy is being posted, and a page nobody had yet.
  await panel.run(
    `return enqueuePendingSave({ url: "https://a.example", title: "A", notes: "Later" }, "offline", "side_panel")`
  );
  await panel.run(queue("https://c.example"));
  const during = waiting();
  answer();
  const finished = await first;
  return { posts, during, second, finished, after: waiting(), claim: state.pendingReplayClaim };
""")
        self.assertTrue(result["second"]["busy"])
        self.assertEqual(
            result["during"], ["https://a.example", "https://b.example", "https://c.example"]
        )
        # The first page goes twice because its details changed after it was sent.
        self.assertEqual(
            sorted(result["posts"]),
            ["https://a.example", "https://a.example", "https://b.example", "https://c.example"],
        )
        self.assertEqual(result["finished"], {"attempted": 4, "resolved": 4, "remaining": 0})
        self.assertEqual((result["after"], result["claim"]), ([], None))

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_the_worker_replays_the_queue_by_itself_when_the_api_comes_back(self):
        result = self._run_realms(r"""
  const posts = [];
  let api = "closed";
  const fetch = async (url, options) => {
    if (api === "closed") throw new Error("offline");
    if (url.endsWith("/health")) return { ok: true, status: 200 };
    posts.push(JSON.parse(options.body).url);
    return { status: api === "rejecting" ? 401 : 201, json: async () => ({}) };
  };
  const files = ["i18n.js", "shared.js", "background.js"];
  await realm(files, fetch).run(queue("https://a.example"));
  await realm(files, fetch).run(queue("https://b.example"));
  const [name, schedule] = [...alarms][0];

  // Every wake-up is a new worker that only knows what is stored.
  const wake = () => realm(files, fetch).heard.alarm({ name });
  await wake();
  const closed = { posts: posts.length, waiting: waiting(), alarm: alarms.has(name) };

  api = "rejecting";
  await wake();
  await wake();
  const rejected = { posts: posts.length, waiting: waiting().length };

  // A worker stopped mid-replay leaves its claim behind.
  state.pendingSavesAlert = null;
  api = "open";
  state.pendingReplayClaim = { owner: "stopped worker", expires_at: Date.now() + 30000 };
  await wake();
  const claimed = waiting().length;
  state.pendingReplayClaim.expires_at = Date.now() - 1;
  await wake();
  return { schedule, closed, rejected, claimed, posts, after: waiting(), alarms: alarms.size };
""")
        self.assertEqual(result["schedule"], {"periodInMinutes": 1})
        self.assertEqual(
            result["closed"],
            {"posts": 0, "waiting": ["https://a.example", "https://b.example"], "alarm": True},
        )
        # A rejected token stops the pass, and the next one waits for a new token.
        self.assertEqual(result["rejected"], {"posts": 1, "waiting": 2})
        self.assertEqual(result["claimed"], 2)
        self.assertEqual(result["posts"][1:], ["https://a.example", "https://b.example"])
        self.assertEqual((result["after"], result["alarms"]), ([], 0))

    def test_no_capture_path_caps_the_queue(self):
        shared = (EXT_DIR / "shared.js").read_text(encoding="utf-8")

        # Report the offending line, not the whole file.
        capped = [
            line.strip() for line in shared.splitlines() if "slice(-50)" in line
        ]
        self.assertEqual([], capped, f"the pending queue is capped again: {capped}")
        self.assertIn("const PENDING_ALERT_KEY", shared)

    def test_every_capture_surface_reports_the_same_outcomes(self):
        background = (EXT_DIR / "background.js").read_text(encoding="utf-8")

        # A bare boolean made a queued save and a refused one indistinguishable.
        self.assertNotIn("return isSavedStatus(result.status) || result.status === 409;", background)
        for outcome in ('"saved"', '"queued"', '"dropped"', '"failed"'):
            self.assertIn(outcome, background)
        self.assertIn("await refreshPendingBadge();", background)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the shared extension harness")
    def test_a_cleared_queue_restores_in_order_after_the_worker_restarts(self):
        """MV3 tears the worker down; only chrome.storage.local survives it."""
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const state = {};
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return result;
  },
  async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); }
};
const chrome = {
  storage: { local },
  runtime: {
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } }),
    getURL: path => path
  },
  action: {
    setBadgeText: async () => {},
    setBadgeBackgroundColor: async () => {},
    setTitle: async () => {}
  }
};
const source = fs.readFileSync(process.argv[1], "utf8");

function newWorker() {
  const context = vm.createContext({
    chrome, console, fetch: async () => { throw new Error("offline"); }, Date, Math
  });
  context.globalThis = context;
  vm.runInContext(source, context);
  return context;
}

const first = newWorker();
vm.runInContext(`(async () => {
  await enqueuePendingSave({ url: "https://a.example", title: "A" }, "offline");
  await enqueuePendingSave({ url: "https://b.example", title: "B" }, "HTTP 503");
  await enqueuePendingSave({ url: "https://c.example", title: "C" }, "offline");
  globalThis.before = await getPendingSaves();
  globalThis.cleared = await clearPendingSaves();
  globalThis.emptied = await getPendingSaves();
})()`, first).then(async () => {
  // The worker dies here. A fresh module instance sees only stored state.
  const second = newWorker();
  await vm.runInContext(`(async () => {
    globalThis.restored = await restoreClearedPendingSaves();
    globalThis.after = await getPendingSaves();
    globalThis.snapshotGone = (await getClearedPendingSaves()) === null;
  })()`, second);
  process.stdout.write(JSON.stringify({
    before: first.before, cleared: first.cleared, emptied: first.emptied,
    restored: second.restored, after: second.after, snapshotGone: second.snapshotGone
  }));
}, error => process.stdout.write(JSON.stringify({ rejected: String(error && error.stack) })));
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(EXT_DIR / "shared.js")],
            capture_output=True, text=True, check=False, timeout=15,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertNotIn("rejected", result, result.get("rejected"))
        self.assertEqual(3, result["cleared"])
        self.assertEqual([], result["emptied"])
        self.assertEqual(3, result["restored"])
        # Order is preserved across the restart.
        self.assertEqual(
            ["https://a.example", "https://b.example", "https://c.example"],
            [item["payload"]["url"] for item in result["after"]],
        )
        # So is the retry metadata, not just the URL.
        self.assertEqual(
            [item["reason"] for item in result["before"]],
            [item["reason"] for item in result["after"]],
        )
        self.assertEqual(result["before"], result["after"])
        self.assertTrue(result["snapshotGone"])


class TestEverySaveOutcomeIsReported(unittest.TestCase):
    """R-224: no save ends without telling the user what happened to it."""

    CONTEXT_MENU_HARNESS = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = path.dirname(process.argv[1]);
const state = {};
const badge = { text: "", title: "" };
const tabBadges = {};
const posted = [];
let token = "t";
let optionsOpened = 0;
let answer = null;
let clicked;
const chrome = {
  storage: { local: {
    async get(keys) {
      return JSON.parse(JSON.stringify(Object.fromEntries(
        Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
      )));
    },
    async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); },
    async remove(_keys) {}
  } },
  action: {
    async setBadgeText({ tabId, text }) {
      if (tabId === undefined) badge.text = text;
      else tabBadges[tabId] = text;
    },
    async setBadgeBackgroundColor(_details) {},
    async setTitle({ title }) { badge.title = title; }
  },
  runtime: {
    getURL: name => name,
    sendMessage: async (_message) => ({}),
    openOptionsPage: async () => { optionsOpened += 1; },
    onInstalled: { addListener() {} },
    onMessage: { addListener() {} }
  },
  contextMenus: { create() {}, onClicked: { addListener(listener) { clicked = listener; } } }
};
const context = vm.createContext({
  chrome, console, setTimeout: () => 0,
  fetch: async (_url, request) => { posted.push(JSON.parse(request.body)); return answer(); },
  CredentialVault: { getToken: async () => token }
});
context.importScripts = (...names) => names.filter(name => name !== "credential-vault.js")
  .forEach(name => vm.runInContext(fs.readFileSync(path.join(folder, name), "utf8"), context));
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

const tab = { id: 1, url: "https://example.com/article", title: "The article" };
const reply = status => async () => ({ status, json: async () => ({}) });
const results = {};
async function run(name, info, respond, tokenValue = "t") {
  token = tokenValue;
  optionsOpened = 0;
  posted.length = 0;
  answer = respond;
  const outcome = await clicked({ menuItemId: "save-to-bop", pageUrl: tab.url, ...info }, tab);
  results[name] = {
    outcome: outcome.outcome, badge: { ...badge }, optionsOpened, tabBadge: tabBadges[tab.id] ?? null,
    posted: posted.map(item => ({ url: item.url, title: item.title })),
    alert: state.pendingSavesAlert ? state.pendingSavesAlert.kind : null
  };
}
(async () => {
  await run("link", { linkUrl: "https://other.example/linked" }, reply(201));
  await run("namedLink", { linkUrl: "https://other.example/named", linkText: " Named link " }, reply(201));
  await run("existing", {}, reply(409));
  await run("unsupported", { pageUrl: "chrome://extensions/" }, reply(201));
  await run("failed", {}, reply(422));
  await run("unpaired", {}, reply(403));
  await run("unconfigured", {}, reply(201), "");
  await run("queued", {}, async () => { throw new Error("offline"); });
  process.stdout.write(JSON.stringify(results));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""

    SURFACE_HARNESS = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = process.argv[1];
const surface = process.argv[2];
const elements = {};
function element(id) {
  if (!elements[id]) {
    elements[id] = {
      id, value: "", checked: false, hidden: false, disabled: false, textContent: "", innerHTML: "",
      dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      addEventListener() {}, setAttribute() {}, appendChild() {}, querySelectorAll: () => []
    };
  }
  return elements[id];
}
let created = 0;
const document = {
  getElementById: element,
  createElement: () => element(`created-${created++}`),
  querySelectorAll: () => [],
  addEventListener() {}
};
const tab = { id: 1, url: "https://example.com/article", title: "The article" };
const requests = [];
let respond = null;
const chrome = {
  storage: { local: { async get(keys) { return { ...keys }; }, async set(_values) {} }, onChanged: { addListener() {} } },
  runtime: {
    getURL: name => name,
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } })
  },
  tabs: { query: async (_info) => [tab] },
  scripting: { executeScript: async (_details) => { throw new Error("Cannot access contents of the page"); } }
};
const fetch = async (url, request = {}) => {
  const entry = { path: new URL(url).pathname, body: request.body ? JSON.parse(request.body) : null };
  requests.push(entry);
  const { status, body } = respond(entry);
  return { status, ok: status < 400, json: async () => body };
};
const context = vm.createContext({ chrome, console, document, fetch, URL, setTimeout: () => 0, clearTimeout() {} });
for (const file of ["i18n.js", "shared.js", surface]) {
  vm.runInContext(fs.readFileSync(path.join(folder, file), "utf8"), context);
}
const run = code => vm.runInContext(`(async () => { ${code} })()`, context);
const popup = surface === "popup.js";
const ids = popup
  ? { tags: "tags", notes: "notes", later: "readLater", copy: "captureSnapshot", status: "status", merge: "mergeDetails" }
  : { tags: "addTags", notes: "addNotes", later: "addReadLater", copy: "addCaptureSnapshot", status: "addStatus", merge: "addMergeDetails" };
(async () => {
  if (popup) await run(`activeTab = ${JSON.stringify(tab)};`);
  else Object.assign(element("addPageTitle").dataset, { url: tab.url, tabTitle: tab.title, tabId: "1" });
  element(ids.tags).value = "alpha, beta";
  element(ids.notes).value = "Mine";
  element(ids.later).checked = true;
  element(ids.copy).checked = true;

  respond = () => ({ status: 201, body: {} });
  await run("await saveBookmark();");
  const copyFailed = {
    posted: requests.find(item => item.path === "/bookmarks").body,
    status: element(ids.status).textContent,
    offered: !element(ids.merge).hidden
  };

  element(ids.copy).checked = false;
  respond = item => item.path === "/bookmarks" && item.body
    ? { status: 409, body: { error: "Bookmark already exists" } }
    : { status: 200, body: {} };
  await run("await saveBookmark();");
  const duplicate = { status: element(ids.status).textContent, offered: !element(ids.merge).hidden };

  requests.length = 0;
  respond = item => item.path === "/bookmarks/merge"
    ? { status: 200, body: { added_tags: ["alpha"], notes_added: true, read_later_added: true } }
    : { status: 200, body: {} };
  await run("await mergeIntoExisting();");
  const merged = {
    request: requests.find(item => item.path === "/bookmarks/merge").body,
    status: element(ids.status).textContent,
    offered: !element(ids.merge).hidden
  };
  process.stdout.write(JSON.stringify({ copyFailed, duplicate, merged }));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_each_context_menu_outcome_reaches_the_toolbar_button(self):
        completed = subprocess.run(
            ["node", "-e", self.CONTEXT_MENU_HARNESS, str(EXT_DIR / "background.js")],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        results = json.loads(completed.stdout)

        link = results["link"]
        self.assertEqual((link["outcome"], link["badge"]["text"]), ("saved", "\u2713"))
        self.assertIn("Saved to your library", link["badge"]["title"])
        # The tab's title names the page the link sits on, never the link.
        self.assertEqual(
            link["posted"], [{"url": "https://other.example/linked", "title": "https://other.example/linked"}]
        )
        self.assertEqual(results["namedLink"]["posted"][0]["title"], "Named link")

        self.assertEqual(results["existing"]["badge"]["text"], "\u2713")
        self.assertIn("Already in your library", results["existing"]["badge"]["title"])
        # R-245: the saved page's tab keeps a mark, a saved link marks nothing,
        # and an alert takes the mark away again.
        self.assertEqual(
            (link["tabBadge"], results["existing"]["tabBadge"], results["failed"]["tabBadge"]),
            (None, "\u2713", None),
        )

        unsupported = results["unsupported"]
        self.assertEqual((unsupported["badge"]["text"], unsupported["posted"]), ("\u00d7", []))
        self.assertIn("HTTP or HTTPS", unsupported["badge"]["title"])

        failed = results["failed"]
        self.assertEqual((failed["badge"]["text"], failed["alert"]), ("!", "failed"))
        self.assertIn("Save failed (422)", failed["badge"]["title"])

        unpaired = results["unpaired"]
        self.assertEqual((unpaired["optionsOpened"], unpaired["alert"]), (1, "setup"))
        self.assertIn("Pair it in Options", unpaired["badge"]["title"])

        unconfigured = results["unconfigured"]
        self.assertEqual((unconfigured["optionsOpened"], unconfigured["posted"]), (1, []))
        self.assertEqual(unconfigured["badge"]["text"], "!")
        self.assertIn("API token in Options", unconfigured["badge"]["title"])

        queued = results["queued"]
        self.assertEqual((queued["outcome"], queued["badge"]["text"], queued["alert"]), ("queued", "1", None))
        self.assertIn("waiting to retry", queued["badge"]["title"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension surface harness")
    def test_a_failed_page_copy_still_saves_and_a_duplicate_offers_the_typed_details(self):
        for surface in ("popup.js", "sidepanel.js"):
            with self.subTest(surface=surface):
                completed = subprocess.run(
                    ["node", "-e", self.SURFACE_HARNESS, str(EXT_DIR), surface],
                    capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)

                copy_failed = result["copyFailed"]
                self.assertNotIn("browser_snapshot", copy_failed["posted"])
                self.assertEqual(copy_failed["posted"]["url"], "https://example.com/article")
                self.assertIn("Saved to your library", copy_failed["status"])
                self.assertIn("did not allow an offline copy", copy_failed["status"])
                self.assertFalse(copy_failed["offered"])

                self.assertIn("tags and notes were not added", result["duplicate"]["status"])
                self.assertTrue(result["duplicate"]["offered"])

                merged = result["merged"]
                self.assertEqual(
                    merged["request"],
                    {
                        "url": "https://example.com/article",
                        "tags": ["alpha", "beta"],
                        "notes": "Mine",
                        "read_later": True,
                    },
                )
                self.assertIn("Added your tags and notes", merged["status"])
                self.assertFalse(merged["offered"])


class TestSaveSelectedTabs(unittest.TestCase):
    """R-265: the tab strip's menu saves every selected tab, where the browser has one."""

    HARNESS = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const script = process.argv[1];
const browser = process.argv[2];
const state = {};
const badge = { text: "", title: "" };
const posted = [];
const created = [];
let installed;
let clicked;
const selection = [
  { id: 1, windowId: 7, highlighted: true, url: "https://example.com/one", title: "One" },
  { id: 2, windowId: 7, highlighted: true, url: "https://example.com/two", title: "Two" },
  // Without the optional "tabs" permission the browser shares no address.
  { id: 3, windowId: 7, highlighted: true }
];
const outside = { id: 4, windowId: 7, highlighted: false, url: "https://example.com/four", title: "Four" };
const contexts = { ALL: "all", PAGE: "page", LINK: "link", SELECTION: "selection" };
if (browser === "current") contexts.TAB = "tab";
const chrome = {
  storage: { local: {
    async get(keys) {
      return JSON.parse(JSON.stringify(Object.fromEntries(
        Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
      )));
    },
    async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); },
    async remove(_keys) {}
  } },
  action: {
    async setBadgeText({ tabId, text }) { if (tabId === undefined) badge.text = text; },
    async setBadgeBackgroundColor(_details) {},
    async setTitle({ title }) { badge.title = title; }
  },
  runtime: {
    getURL: name => name,
    sendMessage: async (_message) => ({}),
    openOptionsPage: async () => {},
    onInstalled: { addListener(listener) { installed = listener; } },
    onMessage: { addListener() {} }
  },
  tabs: { query: async ({ windowId, highlighted }) => (
    highlighted && windowId === 7 ? selection.map(tab => ({ ...tab })) : []
  ) },
  contextMenus: {
    create(item) {
      if (item.contexts.some(name => !Object.values(contexts).includes(name))) {
        throw new TypeError(`Error at property 'contexts': Value must be one of ${Object.values(contexts)}`);
      }
      created.push({ id: item.id, contexts: item.contexts, title: item.title });
    },
    onClicked: { addListener(listener) { clicked = listener; } }
  }
};
// An older browser that lists no ContextType at all still refuses the context.
if (browser !== "unlisted") chrome.contextMenus.ContextType = contexts;
const context = vm.createContext({
  chrome, console, setTimeout: () => 0,
  fetch: async (_url, request) => { posted.push(JSON.parse(request.body)); return { status: 201, json: async () => ({}) }; },
  CredentialVault: { getToken: async () => "t" }
});
context.importScripts = (...names) => names.filter(name => name !== "credential-vault.js")
  .forEach(name => vm.runInContext(fs.readFileSync(path.join(path.dirname(script), name), "utf8"), context));
vm.runInContext(fs.readFileSync(script, "utf8"), context);
(async () => {
  installed({ reason: "install" });
  const menu = created.find(item => item.id === "save-selected-tabs") || null;
  const result = { menu, ids: created.map(item => item.id) };
  if (menu) {
    const outcomes = await clicked({ menuItemId: "save-selected-tabs", pageUrl: selection[0].url }, selection[0]);
    result.selected = { outcomes: outcomes.map(item => item.outcome), posted: posted.map(item => [item.url, item.title]), badge: { ...badge } };
    posted.length = 0;
    await clicked({ menuItemId: "save-selected-tabs", pageUrl: outside.url }, outside);
    result.outside = { posted: posted.map(item => item.url), badge: { ...badge } };
  }
  process.stdout.write(JSON.stringify(result));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""

    def _run(self, browser):
        completed = subprocess.run(
            ["node", "-e", self.HARNESS, str(EXT_DIR / "background.js"), browser],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_selected_tabs_save_through_the_queue_and_older_browsers_never_list_it(self):
        current = self._run("current")
        self.assertEqual(current["menu"]["contexts"], ["tab"])
        self.assertEqual(current["menu"]["title"], "Save selected tabs")
        selected = current["selected"]
        self.assertEqual(
            selected["posted"],
            [["https://example.com/one", "One"], ["https://example.com/two", "Two"]],
        )
        self.assertEqual(selected["outcomes"], ["saved", "saved", "unsupported_url"])
        self.assertEqual(selected["badge"]["text"], "\u2713")
        self.assertIn("Saved 2 of 3 tabs", selected["badge"]["title"])
        # A right-click outside the selection saves that tab alone.
        self.assertEqual(current["outside"]["posted"], ["https://example.com/four"])
        self.assertIn("Saved to your library", current["outside"]["badge"]["title"])

        for browser in ("older", "unlisted"):
            with self.subTest(browser=browser):
                older = self._run(browser)
                self.assertIsNone(older["menu"])
                self.assertIn("save-to-bop", older["ids"], "the other menu items still appear")

        for name in ("manifest.json", "manifest.firefox.json"):
            with self.subTest(manifest=name):
                manifest = json.loads((EXT_DIR / name).read_text(encoding="utf-8"))
                self.assertIn("contextMenus", manifest["permissions"])
                self.assertIn("tabs", manifest["optional_permissions"])


class TestSavedPageInTheExtension(unittest.TestCase):
    """R-245: a saved page shows its details, and the lists are the user's own."""

    POPUP_HARNESS = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = process.argv[1];
const elements = {};
function element(id) {
  if (!elements[id]) {
    elements[id] = {
      id, value: "", checked: false, hidden: false, disabled: false, textContent: "", children: [],
      set innerHTML(_value) { this.children = []; },
      dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      addEventListener() {}, setAttribute() {}, replaceChildren() { this.children = []; },
      appendChild(child) { this.children.push(child); }, querySelectorAll: () => []
    };
  }
  return elements[id];
}
let created = 0;
const document = {
  getElementById: element,
  createElement: () => element(`created-${created++}`),
  querySelectorAll: () => [],
  addEventListener() {}
};
const tab = { id: 7, url: "https://example.com/article", title: "The article" };
const state = {};
const tabBadges = {};
const requests = [];
let offline = false;
const saved = { url: tab.url, category: "Reading", tags: ["old", "two"], notes: "A note", read_later: false };
const chrome = {
  storage: {
    local: {
      async get(keys) {
        return JSON.parse(JSON.stringify(Object.fromEntries(
          Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
        )));
      },
      async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); }
    },
    onChanged: { addListener() {} }
  },
  action: {
    async setBadgeText({ tabId, text }) { if (tabId !== undefined) tabBadges[tabId] = text; },
    async setBadgeBackgroundColor(_details) {},
    async setTitle(_details) {}
  },
  runtime: {
    getURL: name => name,
    sendMessage: async (_message) => ({ ok: true, config: { apiPort: 8765, apiToken: "t" } })
  },
  tabs: { query: async (_info) => [tab] },
  scripting: { executeScript: async (_details) => [] }
};
const fetch = async (url, request = {}) => {
  if (!url.startsWith("http")) {
    const text = fs.readFileSync(path.join(folder, url), "utf8");
    return { status: 200, ok: true, json: async () => JSON.parse(text) };
  }
  if (offline) throw new TypeError("Failed to fetch");
  const parsed = new URL(url);
  const body = request.body ? JSON.parse(request.body) : null;
  requests.push({ method: request.method || "GET", path: parsed.pathname, query: parsed.search, body });
  const reply = (status, value) => ({ status, ok: status < 400, json: async () => value });
  if (parsed.pathname === "/bookmarks" && !body) return reply(200, { count: 1, bookmarks: [saved] });
  if (parsed.pathname === "/categories") {
    return reply(200, { count: 2, categories: [{ name: "Reading", count: 1 }, { name: "Work", count: 0 }] });
  }
  if (parsed.pathname === "/tags") return reply(200, { count: 1, tags: [{ name: "old", count: 1 }] });
  if (parsed.pathname === "/bookmarks/update") return reply(200, { ...saved, ...body });
  return reply(500, {});
};
const context = vm.createContext({ chrome, console, document, fetch, URL, setTimeout: () => 0, clearTimeout() {} });
for (const file of ["i18n.js", "shared.js", "popup.js"]) {
  vm.runInContext(fs.readFileSync(path.join(folder, file), "utf8"), context);
}
const run = code => vm.runInContext(`(async () => { ${code} })()`, context);
const names = id => element(id).children.map(option => option.value);
(async () => {
  await run("await loadPopup();");
  const opened = {
    lookup: requests.find(item => item.path === "/bookmarks").query,
    panelShown: !element("savedPanel").hidden,
    summary: element("savedSummary").textContent,
    form: [element("category").value, element("tags").value, element("notes").value],
    button: element("saveBookmark").textContent,
    tabBadge: tabBadges[tab.id] ?? null,
    categories: names("categoryList"),
    cached: [state.cachedCategories, state.cachedTags]
  };

  requests.length = 0;
  element("category").value = "Work";
  element("tags").value = "fresh";
  element("notes").value = "New note";
  element("readLater").checked = true;
  await run("await saveBookmark();");
  const updated = {
    requests: requests.map(item => [item.method, item.path]),
    body: requests.find(item => item.path === "/bookmarks/update").body,
    status: element("status").textContent,
    summary: element("savedSummary").textContent
  };

  offline = true;
  const config = "{ apiPort: 8765, apiToken: 't' }";
  const fromCache = await run(`return [await loadCategoryNames(${config}), await loadTagVocabulary(${config})];`);
  delete state.cachedCategories;
  const firstRun = await run(`return await loadCategoryNames(${config});`);
  process.stdout.write(JSON.stringify({ opened, updated, offline: { fromCache: [...fromCache], firstRun: [...firstRun] } }));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension popup harness")
    def test_the_popup_shows_and_updates_a_saved_page_and_keeps_the_lists_offline(self):
        completed = subprocess.run(
            ["node", "-e", self.POPUP_HARNESS, str(EXT_DIR)],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)

        opened = result["opened"]
        self.assertEqual(opened["lookup"], "?url=https%3A%2F%2Fexample.com%2Farticle")
        self.assertTrue(opened["panelShown"])
        for part in ("Reading", "old, two", "A note"):
            self.assertIn(part, opened["summary"])
        self.assertEqual(opened["form"], ["Reading", "old, two", "A note"])
        self.assertEqual(opened["button"], "Update Bookmark")
        self.assertEqual(opened["tabBadge"], "\u2713")
        self.assertEqual(opened["categories"], ["Reading", "Work"])
        self.assertEqual(opened["cached"], [["Reading", "Work"], ["old"]])

        updated = result["updated"]
        # The row is edited in place. Nothing is posted as a new bookmark.
        self.assertEqual(updated["requests"], [["POST", "/bookmarks/update"]])
        self.assertEqual(
            updated["body"],
            {"url": "https://example.com/article", "category": "Work", "tags": ["fresh"],
             "notes": "New note", "read_later": True},
        )
        self.assertIn("Bookmark updated", updated["status"])
        self.assertIn("Work", updated["summary"])

        offline = result["offline"]
        self.assertEqual(offline["fromCache"], [["Reading", "Work"], ["old"]])
        # The bundled starter list only stands in before the app ever answered.
        bundled = json.loads((EXT_DIR / "categories.json").read_text(encoding="utf-8"))
        self.assertEqual(offline["firstRun"], bundled)


class TestAddressBarSearch(unittest.TestCase):
    """R-246: "bop" and a query in the address bar searches the library."""

    OMNIBOX_HARNESS = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const folder = path.dirname(process.argv[1]);
const firefox = process.argv[2] === "firefox";
const state = {};
const listeners = {};
const defaults = [];
const opened = [];
const requests = [];
let answer = null;
const chrome = {
  storage: { local: {
    async get(keys) {
      return JSON.parse(JSON.stringify(Object.fromEntries(
        Object.entries(keys).map(([key, fallback]) => [key, key in state ? state[key] : fallback])
      )));
    },
    async set(values) { Object.assign(state, JSON.parse(JSON.stringify(values))); },
    async remove(_keys) {}
  } },
  action: { async setBadgeText(_details) {}, async setBadgeBackgroundColor(_details) {}, async setTitle(_details) {} },
  runtime: {
    getURL: name => `${firefox ? "moz-extension" : "chrome-extension"}://abc/${name}`,
    sendMessage: async (_message) => ({}),
    openOptionsPage: async () => {},
    onInstalled: { addListener() {} },
    onMessage: { addListener() {} }
  },
  contextMenus: { create() {}, onClicked: { addListener() {} } },
  tabs: {
    async update(details) { opened.push({ how: "update", ...details }); },
    async create(details) { opened.push({ how: "create", ...details }); }
  },
  omnibox: {
    setDefaultSuggestion(details) { defaults.push(details.description); },
    onInputStarted: { addListener(listener) { listeners.started = listener; } },
    onInputChanged: { addListener(listener) { listeners.changed = listener; } },
    onInputEntered: { addListener(listener) { listeners.entered = listener; } }
  }
};
const context = vm.createContext({
  chrome, console, setTimeout: () => 0,
  fetch: async (url, _request) => { requests.push(url); return answer(); },
  CredentialVault: { getToken: async () => "t" }
});
context.importScripts = (...names) => names.filter(name => name !== "credential-vault.js")
  .forEach(name => vm.runInContext(fs.readFileSync(path.join(folder, name), "utf8"), context));
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

const settle = () => new Promise(resolve => setImmediate(resolve));
const suggestions = text => new Promise(resolve => listeners.changed(text, rows => resolve([...rows])));
const reply = (status, body) => async () => ({ status, ok: status < 400, json: async () => body });
const hits = [
  { title: "Rust <Book> & more", url: "https://doc.rust-lang.org/book/" },
  { title: "Not a web page", url: "javascript:alert(1)" },
  { title: "Rust by Example", url: "https://doc.rust-lang.org/rust-by-example/" }
];
(async () => {
  listeners.started();
  const ready = defaults[defaults.length - 1];
  answer = reply(200, { count: 3, results: hits });
  const rows = await suggestions("  rust book ");
  const found = { request: requests[requests.length - 1], first: defaults[defaults.length - 1], rows };
  listeners.entered("rust book", "currentTab");
  await settle();
  listeners.entered("https://doc.rust-lang.org/rust-by-example/", "newBackgroundTab");
  await settle();

  answer = async () => { throw new TypeError("Failed to fetch"); };
  const offlineRows = await suggestions("rust");
  const offline = { first: defaults[defaults.length - 1], rows: offlineRows };
  answer = reply(400, { error: "Invalid search query", diagnostics: [{ column: 5, message: "Unclosed quote" }] });
  await suggestions('tag:"x');
  const invalid = defaults[defaults.length - 1];
  process.stdout.write(JSON.stringify({ ready, found, opened, offline, invalid }));
})().catch(error => { console.error(error.stack); process.exit(1); });
"""

    def _run(self, browser):
        completed = subprocess.run(
            ["node", "-e", self.OMNIBOX_HARNESS, str(EXT_DIR / "background.js"), browser],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension service-worker harness")
    def test_the_keyword_lists_matches_opens_the_choice_and_names_an_unreachable_api(self):
        for name in ("manifest.json", "manifest.firefox.json"):
            manifest = json.loads((EXT_DIR / name).read_text(encoding="utf-8"))
            self.assertEqual(manifest.get("omnibox"), {"keyword": "bop"}, name)

        chromium = self._run("chromium")
        self.assertEqual(chromium["ready"], "Enter a query to search bookmarks.")
        found = chromium["found"]
        self.assertEqual(found["request"], "http://127.0.0.1:8765/search?q=rust%20book&limit=6")
        # Chromium parses the row as XML, so the title is escaped.
        self.assertEqual(found["first"], "Open Rust &lt;Book&gt; &amp; more")
        # The first row is the best match. The list holds the rest, web pages only.
        self.assertEqual(found["rows"], [{
            "content": "https://doc.rust-lang.org/rust-by-example/",
            "description": "Rust by Example <url>https://doc.rust-lang.org/rust-by-example/</url>",
        }])
        self.assertEqual(chromium["opened"], [
            {"how": "update", "url": "https://doc.rust-lang.org/book/"},
            {"how": "create", "url": "https://doc.rust-lang.org/rust-by-example/", "active": False},
        ])
        self.assertIn("Cannot reach the local API", chromium["offline"]["first"])
        self.assertIn("Accept saves from the browser", chromium["offline"]["first"])
        self.assertEqual(chromium["offline"]["rows"], [])
        self.assertIn("Column 5: Unclosed quote", chromium["invalid"])

        firefox = self._run("firefox")
        # Firefox shows the text as written.
        self.assertEqual(firefox["found"]["first"], "Open Rust <Book> & more")
        self.assertEqual(
            firefox["found"]["rows"][0]["description"],
            "Rust by Example (https://doc.rust-lang.org/rust-by-example/)",
        )


class TestDesktopAcceptsBrowserSaves(SharedExtensionRegistryGuard, unittest.TestCase):
    """R-221: the desktop runs the extension's API itself, behind a Settings switch."""

    def setUp(self):
        super().setUp()
        import functools

        import main
        from bookmark_organizer_pro.app_mixins import lifecycle
        from bookmark_organizer_pro.services import api as api_module
        from bookmark_organizer_pro.services import settings_store

        tmp = tempfile.mkdtemp(prefix="bop_browser_saves_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.root_dir = Path(tmp)
        self.settings_file = self.root_dir / "settings.json"
        self.manager = main.BookmarkManager(
            main.CategoryManager(filepath=self.root_dir / "categories.json"),
            main.TagManager(filepath=self.root_dir / "tags.json"),
            filepath=self.root_dir / "bookmarks.json",
        )
        for patcher in (
            mock.patch.object(
                lifecycle, "load_settings",
                functools.partial(settings_store.load_settings, self.settings_file),
            ),
            mock.patch.object(
                lifecycle, "update_settings",
                lambda changes: settings_store.update_settings(changes, self.settings_file),
            ),
            mock.patch.object(
                api_module, "_EXTENSION_ORIGINS_FILE", self.root_dir / "approved-origins.json",
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.load_settings = functools.partial(settings_store.load_settings, self.settings_file)

    def _window(self, port=0):
        """A stand-in for the app window: no Tk root, the real lifecycle code."""
        from bookmark_organizer_pro.app_mixins import lifecycle

        manager = self.manager

        class Window(lifecycle.LifecycleActionsMixin):
            BROWSER_API_PORT = port

            def __init__(self):
                self.bookmark_manager = manager
                self.task_runner = self
                self.root = self
                self.statuses, self.toasts, self.posted = [], [], []
                self.refreshes = 0

            def run_task(self, _name, work, on_complete=None, on_error=None):
                try:
                    result = work()
                except Exception as exc:
                    if on_error:
                        on_error(exc)
                    return
                if on_complete:
                    on_complete(result)

            def _post_to_ui(self, callback):
                # The Tk dispatcher's job: hand the callback to the UI thread.
                self.posted.append(callback)
                return True

            def _refresh_all(self):
                self.refreshes += 1

            def _set_status(self, message):
                self.statuses.append(message)

            def _show_toast(self, message, style):
                self.toasts.append((message, style))

            def destroy(self):
                self.destroyed = True

        window = Window()
        self.addCleanup(lambda: window._browser_api and window._browser_api.stop())
        return window

    def _token(self):
        return TestBrowserExtensionApiRoundTrip._api_token(self)

    def test_the_switch_serves_the_window_library_persists_and_stops_on_close(self):
        window = self._window()
        window._set_browser_api_enabled(True)

        self.assertEqual(window._browser_api_state, "running")
        port = window._browser_api.port
        self.assertEqual(window.statuses[-1], f"Browser saves: running on port {port}")
        self.assertTrue(self.load_settings()["browser_api_enabled"])

        url = "https://desktop-save.example.com/page"
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/bookmarks",
            data=json.dumps({"url": url, "title": "From the browser"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._token()}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as reply:
            self.assertEqual(reply.status, 201)
        # Same manager as the window, and the refresh is handed to the UI thread.
        self.assertEqual(self.manager.find_by_url(url).title, "From the browser")
        self.assertIn(window._refresh_all, window.posted)

        window._set_browser_api_enabled(False)
        self.assertEqual(window.statuses[-1], "Browser saves: stopped")
        self.assertFalse(self.load_settings()["browser_api_enabled"])
        with self.assertRaises(OSError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)

        # The switch comes back on with the next launch, and closing stops it.
        window._set_browser_api_enabled(True)
        relaunched = self._window()
        relaunched._restore_browser_api()
        self.assertEqual(relaunched._browser_api_state, "running")
        relaunched_port = relaunched._browser_api.port
        relaunched._on_close()
        self.assertIsNone(relaunched._browser_api)
        self.assertTrue(relaunched.destroyed)
        with self.assertRaises(OSError):
            urllib.request.urlopen(f"http://127.0.0.1:{relaunched_port}/health", timeout=2)

    def test_a_port_in_use_is_named_and_the_switch_stays_on(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other_program:
            other_program.bind(("127.0.0.1", 0))
            other_program.listen()
            window = self._window(port=other_program.getsockname()[1])
            window._set_browser_api_enabled(True)

        self.assertEqual(window._browser_api_state, "port_in_use")
        self.assertIsNone(window._browser_api)
        message, style = window.toasts[-1]
        self.assertEqual(style, "error")
        self.assertIn("is in use by another program", message)
        self.assertTrue(self.load_settings()["browser_api_enabled"])

