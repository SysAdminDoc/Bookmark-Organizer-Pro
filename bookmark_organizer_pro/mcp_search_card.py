"""The MCP App card that shows search_bookmarks results.

Hosts that render MCP Apps (the io.modelcontextprotocol/ui extension) read the
``ui://`` resource below and show it in a sandboxed frame next to the tool
result. Hosts without that support ignore the tool's ``_meta.ui`` entry and the
resource, and show the plain result as before.

The card is one static document. Results reach it only as data, through the
host's postMessage bridge, and every title, address, tag and description is
written with ``textContent``, so markup or script saved from a page shows as
text and never runs. Its own Content-Security-Policy blocks every network
request and turns on Trusted Types, so even a mistake that handed a string to
an HTML sink would throw instead of running. Links open only for http and https
addresses, and only through the host's ``ui/open-link`` request.
"""

from __future__ import annotations

from typing import Any, Dict

MCP_UI_EXTENSION = "io.modelcontextprotocol/ui"
SEARCH_CARD_URI = "ui://bookmark-organizer-pro/search-results.html"
SEARCH_CARD_MIME_TYPE = "text/html;profile=mcp-app"
SEARCH_CARD_NAME = "search_results_card"
SEARCH_CARD_DESCRIPTION = "Shows search_bookmarks results as a list of cards."

# No csp entry: the host then applies the spec's restrictive default, which
# allows no outside origins at all. The card needs none.
# Display modes sit on the resource since MCP Apps 2.2.0, so a host knows them
# before it renders the card; the old appCapabilities field is deprecated.
SEARCH_CARD_RESOURCE_META: Dict[str, Any] = {
    "ui": {"prefersBorder": True, "availableDisplayModes": ["inline"], "preferredDisplayMode": "inline"},
}
SEARCH_CARD_TOOL_UI: Dict[str, Any] = {"resourceUri": SEARCH_CARD_URI}

SEARCH_CARD_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src 'none'; connect-src 'none'; media-src 'none'; "
    "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; "
    "require-trusted-types-for 'script'; trusted-types 'none'"
)

SEARCH_CARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bookmark search results</title>
<style>
  :root {
    color-scheme: dark;
    --bg: var(--color-background-primary, #1e1e2e);
    --panel: var(--color-background-secondary, #181825);
    --text: var(--color-text-primary, #cdd6f4);
    --muted: var(--color-text-secondary, #a6adc8);
    --accent: var(--color-text-info, #89b4fa);
    --line: var(--color-border-primary, #313244);
    --danger: var(--color-text-danger, #f38ba8);
    --radius: var(--border-radius-md, 8px);
    --font: var(--font-sans, "Segoe UI", system-ui, sans-serif);
  }
  :root[data-theme="light"] {
    color-scheme: light;
    --bg: var(--color-background-primary, #eff1f5);
    --panel: var(--color-background-secondary, #e6e9ef);
    --text: var(--color-text-primary, #4c4f69);
    --muted: var(--color-text-secondary, #6c6f85);
    --accent: var(--color-text-info, #1e66f5);
    --line: var(--color-border-primary, #ccd0da);
    --danger: var(--color-text-danger, #d20f39);
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 12px; background: var(--bg); color: var(--text);
         font: 14px/1.45 var(--font); }
  #summary { color: var(--muted); margin: 0 0 8px; }
  ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
  li { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius);
       padding: 10px 12px; overflow-wrap: anywhere; }
  .title { font-weight: 600; color: var(--text); }
  a.title { color: var(--accent); text-decoration: none; cursor: pointer; }
  a.title:hover, a.title:focus-visible { text-decoration: underline; }
  .meta { color: var(--muted); font-size: 12px; margin-top: 2px; }
  .desc { margin: 6px 0 0; }
  .tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
  .tag { border: 1px solid var(--line); border-radius: 999px; padding: 0 8px; font-size: 12px;
         color: var(--muted); }
  .badge { color: var(--accent); font-size: 12px; margin-left: 6px; }
  .error { color: var(--danger); }
  button { margin-top: 8px; background: transparent; color: var(--accent);
           border: 1px solid var(--line); border-radius: var(--radius); padding: 4px 10px;
           font: inherit; cursor: pointer; }
</style>
</head>
<body>
<p id="summary">Waiting for results...</p>
<ol id="results"></ol>
<button id="more" type="button" hidden>Show all</button>
<script>
(function () {
  "use strict";
  var FIRST = 10;
  var DESC_CHARS = 280;
  var summary = document.getElementById("summary");
  var list = document.getElementById("results");
  var more = document.getElementById("more");
  var nextId = 1;
  var pending = {};
  var rows = [];

  function post(message) { window.parent.postMessage(message, "*"); }
  function notify(method, params) { post({ jsonrpc: "2.0", method: method, params: params || {} }); }
  function request(method, params) {
    var id = nextId++;
    post({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
    return new Promise(function (resolve, reject) { pending[id] = { resolve: resolve, reject: reject }; });
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }
  function str(value) { return typeof value === "string" ? value : ""; }
  function webAddress(value) {
    var url;
    try { url = new URL(str(value)); } catch (err) { return null; }
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  }
  function clip(text, size) { return text.length > size ? text.slice(0, size - 3) + "..." : text; }

  function reportSize() {
    var root = document.documentElement;
    notify("ui/notifications/size-changed", { width: root.scrollWidth, height: root.scrollHeight });
  }

  function readRows(result) {
    if (!result || typeof result !== "object") { return null; }
    var data = result.structuredContent;
    if (data && typeof data === "object" && !Array.isArray(data) && "result" in data) { data = data.result; }
    if (data === undefined || data === null) {
      var content = Array.isArray(result.content) ? result.content : [];
      for (var i = 0; i < content.length; i++) {
        if (content[i] && content[i].type === "text") {
          try { data = JSON.parse(content[i].text); } catch (err) { data = null; }
          break;
        }
      }
    }
    return data;
  }

  function card(row) {
    var item = el("li");
    var title = str(row.title) || str(row.url) || "Untitled";
    var url = webAddress(row.url);
    var heading;
    if (url) {
      heading = el("a", "title", title);
      heading.href = url.href;
      heading.addEventListener("click", function (event) {
        event.preventDefault();
        request("ui/open-link", { url: url.href }).catch(function () {});
      });
    } else {
      heading = el("span", "title", title);
    }
    item.appendChild(heading);
    if (row.is_pinned === true) { item.appendChild(el("span", "badge", "Pinned")); }
    if (row.read_later === true) { item.appendChild(el("span", "badge", "Read later")); }
    var meta = [];
    if (url) { meta.push(url.hostname); } else if (str(row.url)) { meta.push(str(row.url)); }
    if (str(row.category)) { meta.push(str(row.category)); }
    if (str(row.created_at)) { meta.push("Saved " + str(row.created_at).slice(0, 10)); }
    if (meta.length) { item.appendChild(el("div", "meta", meta.join(" | "))); }
    var description = str(row.description).trim();
    if (description) { item.appendChild(el("p", "desc", clip(description, DESC_CHARS))); }
    var tags = Array.isArray(row.tags) ? row.tags.filter(function (tag) { return typeof tag === "string" && tag; }) : [];
    if (tags.length) {
      var box = el("div", "tags");
      tags.slice(0, 12).forEach(function (tag) { box.appendChild(el("span", "tag", tag)); });
      item.appendChild(box);
    }
    return item;
  }

  function showRows(limit) {
    list.replaceChildren();
    rows.slice(0, limit).forEach(function (row) {
      if (row && typeof row === "object") { list.appendChild(card(row)); }
    });
    more.hidden = rows.length <= limit;
    more.textContent = "Show all " + rows.length;
    reportSize();
  }

  function showError(text, details) {
    list.replaceChildren();
    more.hidden = true;
    summary.className = "error";
    summary.textContent = text;
    (details || []).forEach(function (detail) {
      var message = detail && typeof detail === "object" ? str(detail.message) : str(detail);
      if (message) { list.appendChild(el("li", "error", message)); }
    });
    reportSize();
  }

  function render(result) {
    var data = readRows(result);
    if (result && result.isError) {
      var text = "";
      (Array.isArray(result.content) ? result.content : []).forEach(function (part) {
        if (part && part.type === "text") { text = str(part.text); }
      });
      showError(text || "The search failed.");
      return;
    }
    if (data && !Array.isArray(data) && typeof data === "object" && data.error) {
      showError(str(data.error), Array.isArray(data.diagnostics) ? data.diagnostics : []);
      return;
    }
    rows = Array.isArray(data) ? data : [];
    summary.className = "";
    summary.textContent = rows.length === 1 ? "1 bookmark" : rows.length + " bookmarks";
    if (!rows.length) { summary.textContent = "No bookmarks matched."; }
    showRows(FIRST);
  }

  function applyContext(context) {
    if (!context || typeof context !== "object") { return; }
    if (context.theme === "light" || context.theme === "dark") {
      document.documentElement.setAttribute("data-theme", context.theme);
    }
    var variables = context.styles && context.styles.variables;
    if (variables && typeof variables === "object") {
      Object.keys(variables).forEach(function (name) {
        if (name.indexOf("--") === 0 && typeof variables[name] === "string") {
          document.documentElement.style.setProperty(name, variables[name]);
        }
      });
    }
  }

  more.addEventListener("click", function () { showRows(rows.length); });

  window.addEventListener("message", function (event) {
    if (event.source !== window.parent) { return; }
    var message = event.data;
    if (!message || typeof message !== "object" || message.jsonrpc !== "2.0") { return; }
    if (message.method === undefined && message.id !== undefined && pending[message.id]) {
      var waiter = pending[message.id];
      delete pending[message.id];
      if (message.error) { waiter.reject(message.error); } else { waiter.resolve(message.result); }
      return;
    }
    switch (message.method) {
      case "ui/notifications/tool-result": render(message.params); break;
      case "ui/notifications/tool-cancelled": showError("The search was cancelled."); break;
      case "ui/notifications/host-context-changed": applyContext(message.params); break;
      case "ui/resource-teardown":
      case "ping":
        if (message.id !== undefined) { post({ jsonrpc: "2.0", id: message.id, result: {} }); }
        break;
      default: break;
    }
  });

  request("ui/initialize", {
    appInfo: { name: "Bookmark Organizer Pro search results", version: "1" },
    appCapabilities: {},
    protocolVersion: "2026-01-26"
  }).then(function (result) {
    applyContext(result && result.hostContext);
    notify("ui/notifications/initialized", {});
    reportSize();
  }, function () {
    summary.textContent = "This window couldn't connect to the app showing it.";
    reportSize();
  });

  if (typeof ResizeObserver === "function") {
    new ResizeObserver(reportSize).observe(document.body);
  }
})();
</script>
</body>
</html>
""".replace("__CSP__", SEARCH_CARD_CSP)


def search_card_resource_payload() -> str:
    """The card document, as ``resources/read`` returns it."""
    return SEARCH_CARD_HTML
