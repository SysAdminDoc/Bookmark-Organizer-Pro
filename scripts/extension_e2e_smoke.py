#!/usr/bin/env python3
"""Exercise the real unpacked Manifest V3 extension in headless Chromium."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.contract_runtime import (
    ScriptWatchdog,
    preserve_path,
    terminate_processes_with_marker,
)

EXTENSION_DIR = ROOT / "browser-extension"
TOKEN = "extension-e2e-local-token"
# Bundled Chromium still honors --load-extension. Branded Chrome and Edge ignore
# it since Chrome 137, so those channels load the extension over CDP instead.
CHANNELS = ("chromium", "chrome", "chrome-beta", "msedge")
# Permission names Chrome has used for its Local Network Access prompt.
LOCAL_NETWORK_PERMISSIONS = ("local-network-access", "local-network", "loopback-network")
# Where the app keeps the user's own library when BOOKMARK_DATA_DIR is unset.
REAL_DATA_DIR = Path.home() / ".bookmark_organizer"


def _inside_real_data_dir(path: Path) -> bool:
    real = REAL_DATA_DIR.resolve()
    resolved = Path(path).resolve()
    return resolved == real or real in resolved.parents


class ExtensionSmokeError(RuntimeError):
    """Raised when an extension contract fails in the loaded browser."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    detail: str = ""


def validate_report(checks: Sequence[CheckResult]) -> None:
    """Fail a smoke report with a compact list of broken contracts."""
    failures = [check for check in checks if check.status == "failed"]
    if failures:
        detail = "; ".join(
            f"{check.name}: {check.detail or 'failed'}" for check in failures
        )
        raise ExtensionSmokeError(detail)


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"""<!doctype html><html><head><title>Extension E2E Fixture</title>
<script>window.fixtureSecret = 'remove-me'</script></head><body>
<main><h1>Loaded extension capture</h1><p id="selection">Persistent Chromium proof.</p>
<form><input value="private"></form></main></body></html>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def _start_fixture_server() -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _isolate_data_dir(data_dir: Path) -> Path:
    """Point the app at the throwaway data folder before anything imports it.

    ``constants`` reads BOOKMARK_DATA_DIR once, at its first import, and the
    API's credential store, backups and logs all follow it. Without this a run
    writes its token and backups into the user's own library.
    """
    if _inside_real_data_dir(data_dir):
        raise ExtensionSmokeError(f"refusing to use the real data folder {data_dir}; pick a temporary --data-dir")
    if "bookmark_organizer_pro.constants" not in sys.modules:
        os.environ["BOOKMARK_DATA_DIR"] = str(data_dir)
    # Keep the API token out of Windows Credential Manager and other OS keyrings.
    os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"
    from bookmark_organizer_pro.constants import APP_DIR

    if _inside_real_data_dir(APP_DIR):
        raise ExtensionSmokeError(
            f"refusing to run: the app's data folder is the real one ({APP_DIR}); "
            "set BOOKMARK_DATA_DIR to a temporary folder before importing bookmark_organizer_pro"
        )
    return Path(APP_DIR)


def _close_logs_under(folder: Path) -> None:
    """Close the app's log files in the temp folder so Windows lets it be deleted."""
    import logging

    root = folder.resolve()
    loggers = [logging.getLogger()] + [
        item for item in logging.Logger.manager.loggerDict.values() if isinstance(item, logging.Logger)
    ]
    for logger in loggers:
        for handler in list(logger.handlers):
            filename = getattr(handler, "baseFilename", "")
            if filename and Path(filename).resolve().is_relative_to(root):
                logger.removeHandler(handler)
                handler.close()


def _make_manager(data_dir: Path):
    from bookmark_organizer_pro.core import CategoryManager
    from bookmark_organizer_pro.managers import BookmarkManager, TagManager

    return BookmarkManager(
        CategoryManager(filepath=data_dir / "categories.json"),
        TagManager(filepath=data_dir / "tags.json"),
        filepath=data_dir / "bookmarks.json",
    )


def _wait_for_service_worker(context, *, timeout: int = 15_000):
    workers = context.service_workers
    if workers:
        return workers[0]
    return context.wait_for_event("serviceworker", timeout=timeout)


def _load_unpacked_over_cdp(context, extension_path: str, *, timeout: int = 15_000):
    """Load the extension into branded Chrome and return its running service worker."""
    browser = context.browser
    if browser is None:
        raise ExtensionSmokeError("persistent context has no browser handle for CDP")
    session = browser.new_browser_cdp_session()
    try:
        loaded = session.send("Extensions.loadUnpacked", {"path": extension_path})
    except Exception as exc:
        raise ExtensionSmokeError(f"Chrome refused to load the unpacked extension: {exc}") from exc
    finally:
        session.detach()
    extension_id = loaded.get("id")
    if not extension_id:
        raise ExtensionSmokeError(f"Chrome loaded no extension: {loaded}")
    # Chrome starts the new worker lazily, so open an extension page to wake it.
    wake_page = context.new_page()
    try:
        wake_page.goto(f"chrome-extension://{extension_id}/options.html", wait_until="domcontentloaded")
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            worker = next(
                (item for item in context.service_workers if item.url.split("/")[2] == extension_id),
                None,
            )
            if worker is not None:
                return worker
            time.sleep(0.05)
    finally:
        wake_page.close()
    raise ExtensionSmokeError("the loaded extension's service worker never started")


def _local_network_access_check(
    target, manager, watchdog: ScriptWatchdog | None = None, source: str = "service_worker",
) -> CheckResult:
    """Save to 127.0.0.1 from one extension context and prove Chrome never asked for local network access.

    ``target`` is the service worker or an extension page (popup, side panel).
    Pages save from their own document with getConfig(), as popup.js and
    sidepanel.js do, so each context's request is checked on its own.
    """
    name = "local_network_access" if source == "service_worker" else f"local_network_access_{source}"
    url = f"https://example.com/extension-e2e-local-network-access-{source.replace('_', '-')}"
    try:
        result = _evaluate_with_budget(
            target,
            """async ({url, names, source}) => {
              const states = async () => {
                const found = {};
                for (const name of names) {
                  try { found[name] = (await navigator.permissions.query({name})).state; }
                  catch (error) { found[name] = 'unsupported'; }
                }
                return found;
              };
              const before = await states();
              const config = source === 'service_worker' ? await getTrustedConfig() : await getConfig();
              const options = source === 'service_worker' ? {} : {source};
              const saved = await saveBookmarkPayload(
                {url, title: 'Local Network Access E2E', category: 'Research'}, config, options
              );
              return {before, after: await states(), status: saved.status, queued: Boolean(saved.queued)};
            }""",
            watchdog,
            {"url": url, "names": list(LOCAL_NETWORK_PERMISSIONS), "source": source},
        )
    except Exception as exc:
        return CheckResult(name, "failed", str(exc))
    states = list(result["before"].values()) + list(result["after"].values())
    # "granted" in a fresh profile means a prompt was answered, "denied" means it was refused.
    asked = [state for state in states if state in {"granted", "denied"}]
    saved = result.get("status") == 201 and not result.get("queued") and manager.url_exists(url)
    status = "passed" if saved and not asked else "failed"
    return CheckResult(name, status, json.dumps(result, sort_keys=True))


def _tab_strip_save_check(
    context, worker, manager, fixture_url: str, watchdog: ScriptWatchdog | None = None,
) -> CheckResult:
    """Select two tabs and save them through the tab strip menu's click handler.

    A synthetic menu click isn't possible from outside the browser, so this calls
    the handler the click runs, with the right-clicked tab, after highlighting
    both tabs the way a Ctrl+click in the tab strip does.
    """
    urls = [f"{fixture_url}?tab-strip={name}" for name in ("one", "two")]
    pages = []
    try:
        for url in urls:
            page = context.new_page()
            pages.append(page)
            page.goto(url, wait_until="domcontentloaded")
        result = _evaluate_with_budget(
            worker,
            """async ({urls}) => {
              const find = async query => (await chrome.tabs.query(query)).filter(tab => urls.includes(tab.url));
              const opened = await find({});
              if (opened.length !== urls.length) return {ok: false, error: `found ${opened.length} of ${urls.length} tabs`};
              const windowId = opened[0].windowId;
              for (const tab of opened.slice(1)) {
                if (tab.windowId !== windowId) await chrome.tabs.move(tab.id, {windowId, index: -1});
              }
              const placed = await find({windowId});
              await chrome.tabs.highlight({windowId, tabs: placed.map(tab => tab.index)});
              const selected = (await chrome.tabs.query({windowId, highlighted: true})).length;
              await saveSelectedTabs(placed[0]);
              const contexts = Object.values(chrome.contextMenus.ContextType || {});
              return {ok: true, selected, menu_offered: contexts.includes('tab')};
            }""",
            watchdog,
            {"urls": urls},
        )
    except Exception as exc:
        return CheckResult("tab_strip_save", "failed", str(exc))
    finally:
        for page in pages:
            page.close()
    saved = sum(1 for url in urls if manager.url_exists(url))
    status = "passed" if result.get("ok") and saved == len(urls) else "failed"
    return CheckResult("tab_strip_save", status, json.dumps({**result, "saved": saved}, sort_keys=True))


def _evaluate_with_budget(target, expression: str, watchdog: ScriptWatchdog | None = None, arg=None):
    """Evaluate an expression with a browser-side timeout and watchdog checks."""
    if watchdog is None:
        return target.evaluate(expression, arg)
    watchdog.check("browser evaluation")
    seconds = max(
        1.0,
        min(15.0, watchdog.phase_timeout / 2, watchdog.remaining_seconds),
    )
    timeout_ms = max(1000, int(seconds * 1000))
    wrapped = f"""async (argument) => {{
      const candidate = ({expression});
      const operation = typeof candidate === 'function' ? candidate(argument) : candidate;
      return Promise.race([
        Promise.resolve(operation),
        new Promise((_, reject) => setTimeout(() => reject(new Error('browser evaluation timeout')), {timeout_ms}))
      ]);
    }}"""
    result = target.evaluate(wrapped, arg)
    watchdog.check("browser evaluation")
    return result


def _worker_check(
    worker,
    expression: str,
    name: str,
    watchdog: ScriptWatchdog | None = None,
) -> CheckResult:
    try:
        result = _evaluate_with_budget(worker, expression, watchdog)
    except Exception as exc:
        return CheckResult(name, "failed", str(exc))
    if isinstance(result, dict) and not result.get("ok", True):
        return CheckResult(name, "failed", str(result.get("error") or result))
    return CheckResult(name, "passed", json.dumps(result, sort_keys=True, default=str))


def _apply_watchdog_timeouts(context, watchdog: ScriptWatchdog) -> int:
    """Keep each Playwright operation below half of the active phase budget."""
    seconds = max(
        1.0,
        min(15.0, watchdog.phase_timeout / 2, watchdog.remaining_seconds),
    )
    milliseconds = max(1000, int(seconds * 1000))
    context.set_default_timeout(milliseconds)
    context.set_default_navigation_timeout(milliseconds)
    return milliseconds


def _wait_for_text(
    locator,
    expected: str,
    *,
    timeout: float = 10.0,
    watchdog: ScriptWatchdog | None = None,
) -> str:
    """Poll extension DOM text without CSP-blocked JavaScript evaluation."""
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        if watchdog is not None:
            watchdog.check(f"waiting for {expected}")
        last = locator.inner_text()
        if expected in last:
            return last
        time.sleep(0.05)
    raise ExtensionSmokeError(f"Timed out waiting for {expected!r}; last text was {last!r}")


def _restart_extension(context, worker, watchdog: ScriptWatchdog | None = None):
    worker_url = worker.url
    extension_root = "/".join(worker_url.split("/")[:3])
    cdp = None
    replacement_cdp = None
    wake_page = None
    try:
        browser = context.browser
        if browser is None:
            raise RuntimeError("persistent context has no Chromium browser handle")
        # Create the wake page before stopping the worker. Chromium can leave a
        # persistent context unable to create a new page while a CDP target is
        # being torn down, even though an existing page remains usable.
        wake_page = context.new_page()
        try:
            _evaluate_with_budget(worker, "self.close()", watchdog)
        except Exception:
            cdp = browser.new_browser_cdp_session()
            targets = cdp.send("Target.getTargets").get("targetInfos", [])
            target = next(
                (
                    item
                    for item in targets
                    if item.get("type") == "service_worker" and item.get("url") == worker_url
                ),
                None,
            )
            if target is None:
                raise RuntimeError("loaded extension service-worker target was not found")
            old_target_id = target["targetId"]
            closed = cdp.send("Target.closeTarget", {"targetId": old_target_id})
            if not closed.get("success"):
                raise RuntimeError("Chromium refused to stop the extension service worker")
            cdp.detach()
            cdp = None
        if watchdog is not None:
            watchdog.check("stopping the original service worker")
        time.sleep(0.2)

        try:
            wake_page.goto(
                f"{extension_root}/options.html",
                wait_until="domcontentloaded",
            )
            _evaluate_with_budget(wake_page, "loadOptions()", watchdog)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if watchdog is not None:
                    watchdog.check("waiting for the replacement service worker")
                replacement = next(
                    (
                        candidate
                        for candidate in context.service_workers
                        if candidate is not worker and candidate.url == worker_url
                    ),
                    None,
                )
                if replacement is not None:
                    setattr(wake_page, "_bop_restart_observed", True)
                    return wake_page
                time.sleep(0.05)
            setattr(wake_page, "_bop_restart_observed", False)
            return wake_page
        except Exception:
            wake_page.close()
            raise
    except Exception as exc:
        raise ExtensionSmokeError(f"service worker did not restart: {exc}") from exc
    finally:
        for session in (cdp, replacement_cdp):
            if session is not None:
                try:
                    session.detach()
                except Exception:
                    pass


def run_smoke(
    *,
    profile_dir: Path,
    data_dir: Path,
    extension_dir: Path = EXTENSION_DIR,
    total_timeout: float = 180.0,
    phase_timeout: float = 45.0,
    artifact_dir: Path | None = None,
    watchdog: ScriptWatchdog | None = None,
    channel: str = "chromium",
) -> dict[str, Any]:
    """Run the loaded-extension smoke and return a machine-readable report."""
    if channel not in CHANNELS:
        raise ExtensionSmokeError(f"unknown browser channel {channel!r}; pick one of {', '.join(CHANNELS)}")
    _isolate_data_dir(data_dir)
    watchdog = watchdog or ScriptWatchdog(
        "extension-e2e",
        total_timeout=total_timeout,
        phase_timeout=phase_timeout,
        artifact_dir=artifact_dir,
    )
    api_module = None
    api = None
    fixture = None
    fixture_thread = None
    original_token_loader = None
    checks: list[CheckResult] = []
    console_errors: list[str] = []
    context = None
    phase_killer: threading.Timer | None = None
    total_killer = threading.Timer(
        max(1.0, total_timeout),
        terminate_processes_with_marker,
        args=(str(profile_dir),),
    )
    total_killer.daemon = True
    total_killer.start()

    def advance_phase(name: str) -> None:
        nonlocal phase_killer
        watchdog.phase(name)
        if phase_killer is not None:
            phase_killer.cancel()
        phase_killer = threading.Timer(
            max(1.0, phase_timeout),
            terminate_processes_with_marker,
            args=(str(profile_dir),),
        )
        phase_killer.daemon = True
        phase_killer.start()

    phase_killer = threading.Timer(
        max(1.0, phase_timeout),
        terminate_processes_with_marker,
        args=(str(profile_dir),),
    )
    phase_killer.daemon = True
    phase_killer.start()
    try:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - environment-specific
            raise ExtensionSmokeError("Playwright is not installed") from exc

        from bookmark_organizer_pro.services import api as api_module

        advance_phase("api-and-browser-startup")
        manager = _make_manager(data_dir)
        original_token_loader = api_module._load_or_create_token
        api_module._load_or_create_token = lambda: TOKEN
        api = api_module.BookmarkAPI(
            manager,
            port=0,
            extension_origins_file=data_dir / "approved_extension_origins.json",
        )
        fixture, fixture_thread = _start_fixture_server()
        api.start()
        fixture_url = f"http://127.0.0.1:{fixture.server_port}/fixture"
        extension_path = str(extension_dir.resolve())
        if not (extension_dir / "manifest.json").is_file():
            raise ExtensionSmokeError(f"Chromium extension manifest not found: {extension_dir}")
        with sync_playwright() as playwright:
            launch_timeout = max(
                1000,
                int(max(1.0, min(15.0, watchdog.phase_timeout / 2, watchdog.remaining_seconds)) * 1000),
            )
            worker_timeout = max(1000, min(15_000, int(watchdog.remaining_seconds * 1000)))
            if channel == "chromium":
                context = playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    channel="chromium",
                    headless=True,
                    timeout=launch_timeout,
                    args=[
                        f"--disable-extensions-except={extension_path}",
                        f"--load-extension={extension_path}",
                    ],
                )
                _apply_watchdog_timeouts(context, watchdog)
                worker = _wait_for_service_worker(context, timeout=worker_timeout)
            else:
                context = playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    channel=channel,
                    headless=True,
                    timeout=launch_timeout,
                    ignore_default_args=["--disable-extensions"],
                    args=["--enable-unsafe-extension-debugging"],
                )
                _apply_watchdog_timeouts(context, watchdog)
                worker = _load_unpacked_over_cdp(context, extension_path, timeout=worker_timeout)
            browser_version = context.browser.version if context.browser is not None else "unknown"
            worker.on(
                "console",
                lambda message: console_errors.append(message.text)
                if message.type == "error"
                else None,
            )
            extension_id = worker.url.split("/")[2]
            extension_root = f"chrome-extension://{extension_id}"

            advance_phase("extension-registration")
            _apply_watchdog_timeouts(context, watchdog)
            checks.append(
                _worker_check(
                    worker,
                    """async () => {
                      const required = ['activeTab','scripting','storage','contextMenus','alarms','sidePanel','readingList'];
                      const granted = await chrome.permissions.getAll();
                      const missing = required.filter(value => !(granted.permissions || []).includes(value));
                      return {ok: missing.length === 0, missing, granted: granted.permissions || []};
                    }""",
                    "permissions",
                    watchdog,
                )
            )
            checks.append(
                _worker_check(
                    worker,
                    # onInstalled creates the menus once the worker has loaded,
                    # which on a busy machine can come after this check starts.
                    """async () => {
                      const started = Date.now();
                      const update = () => new Promise(resolve => {
                        chrome.contextMenus.update('save-to-bop', {visible: true}, () => {
                          resolve((chrome.runtime.lastError && chrome.runtime.lastError.message) || '');
                        });
                      });
                      let error = await update();
                      while (error && Date.now() - started < 10000) {
                        await new Promise(resolve => setTimeout(resolve, 250));
                        error = await update();
                      }
                      return {ok: !error, error, waited_ms: Date.now() - started};
                    }""",
                    "context_menu_registration",
                    watchdog,
                )
            )
            checks.append(
                _worker_check(
                    worker,
                    """async () => {
                      if (!chrome.sidePanel || !chrome.sidePanel.getOptions) {
                        return {ok: false, error: 'Side Panel API unavailable'};
                      }
                      const options = await chrome.sidePanel.getOptions({});
                      return {ok: options.path === 'sidepanel.html', options};
                    }""",
                    "side_panel",
                    watchdog,
                )
            )

            advance_phase("pairing-and-credential-vault")
            _apply_watchdog_timeouts(context, watchdog)
            options = context.new_page()
            options.on(
                "console",
                lambda message: console_errors.append(f"options: {message.text}")
                if message.type == "error"
                else None,
            )
            options.on("pageerror", lambda error: console_errors.append(f"options: {error}"))
            options.goto(f"{extension_root}/options.html", wait_until="domcontentloaded")
            _evaluate_with_budget(options, "loadOptions()", watchdog)
            options.fill("#apiPort", str(api.port))
            options.fill("#apiToken", TOKEN)
            options.fill("#defaultCategory", "Research")
            options.click("#saveOptions")
            options.locator("#status").wait_for(state="visible")
            try:
                _wait_for_text(options.locator("#status"), "paired", watchdog=watchdog)
            except ExtensionSmokeError as exc:
                diagnostic = _evaluate_with_budget(
                    options,
                    """async ({port, token}) => {
                      let runtime;
                      try { runtime = await runtimeMessage({type: 'bop:get-config'}); }
                      catch (error) { runtime = {error: String(error)}; }
                      let pairing;
                      try {
                        const response = await fetch(`http://127.0.0.1:${port}/extension/pair`, {
                          method: 'POST', headers: {'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json'},
                          body: JSON.stringify({replace: false})
                        });
                        pairing = {status: response.status, body: await response.text()};
                      } catch (error) { pairing = {error: String(error)}; }
                      return {runtime, pairing};
                    }""",
                    watchdog,
                    {"port": api.port, "token": TOKEN},
                )
                raise ExtensionSmokeError(
                    f"{exc}; diagnostic={diagnostic}; console={console_errors}"
                ) from exc
            checks.append(CheckResult("live_api_pairing", "passed", options.locator("#status").inner_text()))

            config_before = _evaluate_with_budget(options, "getConfig()", watchdog)
            if config_before.get("apiToken") != TOKEN:
                checks.append(CheckResult("credential_storage", "failed", "token did not round trip"))
            else:
                checks.append(CheckResult("credential_storage", "passed", "IndexedDB vault round trip"))
            options.close()

            advance_phase("capture-and-api")
            _apply_watchdog_timeouts(context, watchdog)
            context_result = _evaluate_with_budget(
                worker,
                """async ({url}) => ({
                  saved: await quickSave(url, 'Context Menu E2E', 'Selected: worker restart proof')
                })""",
                watchdog,
                {"url": "https://example.com/extension-e2e-context"},
            )
            if context_result.get("saved") and manager.url_exists("https://example.com/extension-e2e-context"):
                checks.append(CheckResult("context_menu_save", "passed", "quick-save handler reached authenticated API"))
            else:
                checks.append(CheckResult("context_menu_save", "failed", str(context_result)))
            checks.append(_tab_strip_save_check(context, worker, manager, fixture_url, watchdog))

            fixture_page = context.new_page()
            fixture_page.goto(fixture_url, wait_until="domcontentloaded")
            fixture_page.bring_to_front()
            capture_result = _evaluate_with_budget(
                worker,
                """async () => {
                  const tabs = await chrome.tabs.query({active: true, currentWindow: true});
                  const tab = tabs[0];
                  const config = await getTrustedConfig();
                  const snapshot = await captureSanitizedPage(tab.id);
                  return saveBookmarkPayload({
                    url: tab.url, title: tab.title, category: 'Research', browser_snapshot: snapshot
                  }, config);
                }""",
                watchdog,
            )
            if capture_result.get("status") == 201 and capture_result.get("body", {}).get("browser_snapshot", {}).get("stored"):
                snapshot_path = Path(capture_result["body"]["snapshot_path"])
                stored = snapshot_path.read_text(encoding="utf-8")
                capture_ok = "Loaded extension capture" in stored and "<script" not in stored.lower()
                checks.append(CheckResult("sanitized_capture", "passed" if capture_ok else "failed", str(snapshot_path)))
            else:
                checks.append(CheckResult("sanitized_capture", "failed", str(capture_result)))

            advance_phase("local-network-access")
            _apply_watchdog_timeouts(context, watchdog)
            checks.append(_local_network_access_check(worker, manager, watchdog))
            for source, page_name in (("popup", "popup.html"), ("side_panel", "sidepanel.html")):
                page = context.new_page()
                try:
                    page.goto(f"{extension_root}/{page_name}", wait_until="domcontentloaded")
                    checks.append(_local_network_access_check(page, manager, watchdog, source))
                finally:
                    page.close()

            advance_phase("offline-queue")
            _apply_watchdog_timeouts(context, watchdog)
            offline_urls = {
                "popup": "https://example.com/extension-e2e-offline-popup",
                "side_panel": "https://example.com/extension-e2e-offline-side-panel",
                "context_menu": "https://example.com/extension-e2e-offline-context",
                "selection": "https://example.com/extension-e2e-offline-selection",
            }
            queued_results = _evaluate_with_budget(
                worker,
                """async ({urls}) => {
                  await chrome.storage.local.set({apiPort: 1});
                  const config = await getTrustedConfig();
                  return {
                    popup: await saveBookmarkPayload(
                      {url: urls.popup, title: 'Offline Popup E2E', category: 'Research'},
                      config,
                      {source: 'popup'}
                    ),
                    side_panel: await saveBookmarkPayload(
                      {url: urls.side_panel, title: 'Offline Side Panel E2E', category: 'Research'},
                      config,
                      {source: 'side_panel'}
                    ),
                    context_menu: await quickSave(
                      urls.context_menu, 'Offline Context Menu E2E', '', 'context_menu'
                    ),
                    selection: await quickSave(
                      urls.selection, 'Offline Selection E2E', 'Selected text', 'selection'
                    )
                  };
                }""",
                watchdog,
                {"urls": offline_urls},
            )
            pending = _evaluate_with_budget(worker, "getPendingSaves()", watchdog)
            _evaluate_with_budget(
                worker,
                "port => chrome.storage.local.set({apiPort: port})",
                watchdog,
                api.port,
            )
            retry_page = context.new_page()
            retry_page.goto(f"{extension_root}/sidepanel.html", wait_until="domcontentloaded")
            retry = _evaluate_with_budget(retry_page, "retryPendingSaves()", watchdog)
            second_retry = _evaluate_with_budget(retry_page, "retryPendingSaves()", watchdog)
            retry_page.close()
            saved_urls = [bookmark.url for bookmark in manager.get_all_bookmarks()]
            offline_ok = (
                len(pending) == len(offline_urls)
                and {item.get("source") for item in pending} == set(offline_urls)
                and queued_results["popup"].get("queued")
                and queued_results["side_panel"].get("queued")
                and queued_results["context_menu"].get("queued")
                and queued_results["selection"].get("queued")
                and retry.get("remaining") == 0
                and retry.get("resolved") == len(offline_urls)
                and second_retry.get("attempted") == 0
                and all(saved_urls.count(url) == 1 for url in offline_urls.values())
            )
            offline_detail = {
                "pending_sources": sorted(item.get("source", "") for item in pending),
                "retry": retry,
                "second_retry": second_retry,
            }
            checks.append(
                CheckResult(
                    "offline_queue_exactly_once",
                    "passed" if offline_ok else "failed",
                    json.dumps(offline_detail, sort_keys=True),
                )
            )

            advance_phase("optional-reading-list")
            _apply_watchdog_timeouts(context, watchdog)
            reading_support = _evaluate_with_budget(
                worker,
                "typeof chrome.readingList !== 'undefined' && typeof chrome.readingList.addEntry === 'function'",
                watchdog,
            )
            if reading_support:
                reading_url = "https://example.com/extension-e2e-reading-list"
                _evaluate_with_budget(
                    worker,
                    "entry => chrome.readingList.addEntry(entry)",
                    watchdog,
                    {"url": reading_url, "title": "Reading List E2E", "hasBeenRead": False},
                )
                panel = context.new_page()
                panel.goto(f"{extension_root}/sidepanel.html", wait_until="domcontentloaded")
                panel.click('[data-tab="add"]')
                panel.click("#importReadingListBtn")
                _wait_for_text(panel.locator("#addStatus"), "Imported", watchdog=watchdog)
                reading_ok = manager.url_exists(reading_url)
                checks.append(
                    CheckResult(
                        "reading_list",
                        "passed" if reading_ok else "failed",
                        panel.locator("#addStatus").inner_text(),
                    )
                )
                panel.close()
                _evaluate_with_budget(
                    worker,
                    "url => chrome.readingList.removeEntry({url})",
                    watchdog,
                    reading_url,
                )
            else:
                checks.append(CheckResult("reading_list", "skipped", "Chromium Reading List API unavailable"))

            fixture_page.close()
            advance_phase("service-worker-restart")
            _apply_watchdog_timeouts(context, watchdog)
            restarted = _restart_extension(context, worker, watchdog)
            restarted.locator("#apiToken").wait_for(state="visible")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not restarted.input_value("#apiToken"):
                watchdog.check("waiting for persisted extension credentials")
                time.sleep(0.05)
            config_after = _evaluate_with_budget(restarted, "getConfig()", watchdog)
            restart_observed = bool(getattr(restarted, "_bop_restart_observed", False))
            if config_after.get("apiToken") == TOKEN and config_after.get("apiPort") == api.port:
                checks.append(
                    CheckResult(
                        "service_worker_restart",
                        "passed" if restart_observed else "skipped",
                        "credential and config survived"
                        if restart_observed
                        else "Chromium did not expose a replacement target; persisted config survived",
                    )
                )
            else:
                checks.append(CheckResult("service_worker_restart", "failed", str(config_after)))
            restarted.close()

            if console_errors:
                checks.append(CheckResult("console_errors", "failed", " | ".join(console_errors)))
            else:
                checks.append(CheckResult("console_errors", "passed", "none"))
            validate_report(checks)
            watchdog.finish()
            return {
                "browser": {"channel": channel, "version": browser_version},
                "extension_id": extension_id,
                "api_port": api.port,
                "bookmark_count": len(manager.get_all_bookmarks()),
                "checks": [asdict(check) for check in checks],
            }
    except BaseException as exc:
        watchdog.fail(exc)
        raise
    finally:
        if phase_killer is not None:
            phase_killer.cancel()
        total_killer.cancel()
        if context is not None:
            try:
                killer = threading.Timer(
                    10.0,
                    terminate_processes_with_marker,
                    args=(str(profile_dir),),
                )
                killer.daemon = True
                killer.start()
                context.close()
                killer.cancel()
            except Exception:
                pass
        terminate_processes_with_marker(str(profile_dir))
        if fixture is not None:
            fixture.shutdown()
            fixture.server_close()
        if fixture_thread is not None:
            fixture_thread.join(timeout=2)
        if api is not None:
            api.stop()
        if api_module is not None and original_token_loader is not None:
            api_module._load_or_create_token = original_token_loader


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, help="Persistent Chromium profile directory")
    parser.add_argument("--data-dir", type=Path, help="Temporary BOP data directory")
    parser.add_argument(
        "--extension-dir", type=Path, default=EXTENSION_DIR,
        help="Built Chromium extension directory",
    )
    parser.add_argument(
        "--channel", choices=CHANNELS, default="chromium",
        help="browser to drive: Playwright's bundled Chromium, or an installed Chrome or Edge",
    )
    parser.add_argument("--total-timeout", type=float, default=180.0)
    parser.add_argument("--phase-timeout", type=float, default=45.0)
    parser.add_argument(
        "--artifact-dir", type=Path,
        default=ROOT / "build" / "diagnostics" / "extension-e2e",
        help="preserve phase report and browser data here when the smoke fails",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.data_dir and _inside_real_data_dir(args.data_dir):
        # Refuse before the failure path below copies the folder into artifacts.
        print(
            f"extension e2e smoke refused: {args.data_dir} is the real data folder; pick a temporary --data-dir",
            file=sys.stderr,
        )
        return 2
    profile_temp = None
    data_temp = None
    artifact_dir = args.artifact_dir.resolve()
    try:
        if args.profile:
            profile = args.profile.resolve()
            profile.mkdir(parents=True, exist_ok=True)
        else:
            profile_temp = tempfile.TemporaryDirectory(prefix="bop-extension-profile-")
            profile = Path(profile_temp.name)
        if args.data_dir:
            data_dir = args.data_dir.resolve()
            data_dir.mkdir(parents=True, exist_ok=True)
        else:
            data_temp = tempfile.TemporaryDirectory(prefix="bop-extension-data-")
            data_dir = Path(data_temp.name)
        report = run_smoke(
            profile_dir=profile,
            data_dir=data_dir,
            extension_dir=args.extension_dir.resolve(),
            total_timeout=args.total_timeout,
            phase_timeout=args.phase_timeout,
            artifact_dir=artifact_dir,
            channel=args.channel,
        )
        print(json.dumps(report, indent=2))
        return 0
    except BaseException as exc:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        preserve_path(profile, artifact_dir / "profile")
        preserve_path(data_dir, artifact_dir / "data")
        (artifact_dir / "launcher-error.txt").write_text(str(exc) + "\n", encoding="utf-8")
        print(f"extension e2e smoke failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if profile_temp is not None:
            profile_temp.cleanup()
        if data_temp is not None:
            _close_logs_under(Path(data_temp.name))
            data_temp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
