"""Small local HTTP API for bookmark access.

Security: requires a Bearer token for bookmark data reads and all mutating
requests. The root metadata endpoint remains public.
Token is auto-generated on first start and stored in the data directory.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import math
import os
import re
import secrets
import socket
import socketserver
import sqlite3
import sys
import threading
import time
import urllib.parse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING

from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION, DATA_DIR
from bookmark_organizer_pro.core import StorageConflictError
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.feed_export import render_opds, render_opds2
from bookmark_organizer_pro.services.mcp_auth import (
    REST_EXTENSION_SCOPE,
    REST_READ_SCOPE,
    REST_WRITE_SCOPE,
    AuthFailureThrottle,
    CreatedCredential,
    MCPTokenManager,
)
from bookmark_organizer_pro.services.private_files import (
    atomic_write_private_bytes,
    atomic_write_private_text,
    restrict_private_file,
)
from bookmark_organizer_pro.utils import validate_url

if TYPE_CHECKING:
    from bookmark_organizer_pro.managers import BookmarkManager

_TOKEN_FILE = DATA_DIR / "api_token.txt"
_EXTENSION_ORIGINS_FILE = DATA_DIR / "approved_extension_origins.json"

# Serializes the attach path's check-then-write. Attaching is rare and the
# work inside is a single archive import, so one process-wide lock costs
# nothing and removes the interleaving entirely.
_ATTACH_LOCK = threading.Lock()
# Each request opens the highlight file afresh, so its read and write must not
# interleave with another request's.
_HIGHLIGHT_LOCK = threading.Lock()
_KEYRING_SERVICE = "bookmark-organizer-pro"
_KEYRING_KEY = "api_token"
_MAX_BOOKMARK_BODY_BYTES = 65_536
_MAX_BROWSER_SNAPSHOT_BODY_BYTES = 5_500_000
_DEFAULT_API_WORKERS = 8
_DEFAULT_HEADER_DEADLINE_SECONDS = 5.0
_DEFAULT_REQUEST_DEADLINE_SECONDS = 30.0
_DEFAULT_IO_TIMEOUT_SECONDS = 5.0
_EXTENSION_ORIGIN_RE = re.compile(
    r"^(?:chrome-extension://[a-p]{32}|moz-extension://[0-9a-f-]{8,64})$",
    re.IGNORECASE,
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _host_is_loopback(value: str) -> bool:
    """Whether a Host header names this machine, whatever the port.

    A page on a hostile domain can point its own DNS name at 127.0.0.1 and then
    talk to this server as same-origin. The address it connects to is ours, but
    the Host it sends is still its own name.
    """
    host = str(value or "").strip().lower()
    name = host[1:].partition("]")[0] if host.startswith("[") else host.partition(":")[0]
    return name in _LOOPBACK_HOSTS


def _write_private_file(path: Path, payload: bytes) -> None:
    """Atomically write a local credential-adjacent file with owner-only access."""
    atomic_write_private_bytes(path, payload)


class ExtensionOriginRegistry:
    """Persist the single browser-extension identity trusted by the local API."""

    VERSION = 1

    def __init__(self, path: Path = _EXTENSION_ORIGINS_FILE):
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(f"{self.path.suffix}.bak")
        self._lock = threading.RLock()
        self._origins: set[str] = set()
        self._integrity_error = ""
        self._load()

    @staticmethod
    def _normalize(origin: str) -> str:
        value = str(origin or "").strip().lower()
        return value if _EXTENSION_ORIGIN_RE.fullmatch(value) else ""

    @classmethod
    def _decode(cls, payload: bytes) -> set[str]:
        document = json.loads(payload.decode("utf-8"))
        if not isinstance(document, dict) or document.get("version") != cls.VERSION:
            raise ValueError("Unsupported extension-origin registry")
        raw_origins = document.get("origins")
        if not isinstance(raw_origins, list) or len(raw_origins) > 8:
            raise ValueError("Invalid extension-origin registry")
        origins = {cls._normalize(item) for item in raw_origins}
        if "" in origins or len(origins) != len(raw_origins):
            raise ValueError("Invalid extension-origin registry")
        return origins

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            self._origins = self._decode(self.path.read_bytes())
            return
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
            self._integrity_error = str(exc) or "Extension-origin registry is unreadable"
        try:
            self._origins = self._decode(self.backup_path.read_bytes())
            self._integrity_error = ""
            log.warning("Recovered approved extension origins from the verified backup")
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            self._origins = set()
            log.error("Approved extension-origin registry is corrupt; browser access is locked")

    def _save(self, origins: set[str]) -> None:
        payload = json.dumps(
            {"version": self.VERSION, "origins": sorted(origins)},
            ensure_ascii=True,
            indent=2,
        ).encode("utf-8") + b"\n"
        if self.path.exists():
            _write_private_file(self.backup_path, self.path.read_bytes())
        _write_private_file(self.path, payload)
        if self._decode(self.path.read_bytes()) != origins:
            raise OSError("Approved extension-origin registry verification failed")

    def is_approved(self, origin: str) -> bool:
        normalized = self._normalize(origin)
        with self._lock:
            return bool(normalized and normalized in self._origins and not self._integrity_error)

    def status(self, origin: str) -> dict[str, object]:
        normalized = self._normalize(origin)
        with self._lock:
            return {
                "paired": bool(normalized and normalized in self._origins and not self._integrity_error),
                "pairing_count": len(self._origins),
                "recovery_required": bool(self._integrity_error),
            }

    def pair(self, origin: str, *, replace: bool = False) -> bool:
        normalized = self._normalize(origin)
        if not normalized:
            raise ValueError("Pairing requires a valid browser extension Origin")
        with self._lock:
            if self._integrity_error and not replace:
                raise RuntimeError("Pairing registry recovery requires explicit replacement")
            if normalized in self._origins and not self._integrity_error:
                return False
            if self._origins and not replace:
                raise FileExistsError("The API is already paired with another extension identity")
            origins = {normalized}
            self._save(origins)
            self._origins = origins
            self._integrity_error = ""
            return True

    def clear(self) -> bool:
        with self._lock:
            if not self._origins and not self._integrity_error:
                return False
            self._save(set())
            self._origins = set()
            self._integrity_error = ""
            return True


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
        if normalized in {"false", "0", "no", "n", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _clamp_int(value, default: int, *, minimum: int = 0, maximum: int = 100_000) -> int:
    try:
        return max(minimum, min(maximum, int(value)))
    except (TypeError, ValueError):
        return default


def _load_or_create_token() -> str:
    # 1. Try keyring first
    try:
        import keyring
        stored = keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY)
        if stored:
            # Migrate: remove legacy plaintext file if keyring holds the token
            if _TOKEN_FILE.exists():
                _TOKEN_FILE.unlink(missing_ok=True)
                log.info("Migrated API token from plaintext file to OS keyring")
            return stored
    except Exception:
        pass

    # 2. Fall back to legacy file (auto-migrate to keyring if possible)
    if _TOKEN_FILE.exists():
        restrict_private_file(_TOKEN_FILE)
        token = _TOKEN_FILE.read_text(encoding="utf-8").strip()
        if token:
            try:
                import keyring
                keyring.set_password(_KEYRING_SERVICE, _KEYRING_KEY, token)
                _TOKEN_FILE.unlink(missing_ok=True)
                log.info("Migrated API token from plaintext file to OS keyring")
                return token
            except Exception:
                return token

    # 3. Generate new token — store in keyring, fall back to file
    token = secrets.token_urlsafe(32)
    _store_token(token)
    return token


def _store_token(token: str) -> None:
    """Save the original API token in the OS keyring, or the fallback file."""
    try:
        import keyring
        keyring.set_password(_KEYRING_SERVICE, _KEYRING_KEY, token)
        log.info("API token stored in OS keyring")
    except Exception:
        atomic_write_private_text(_TOKEN_FILE, token)
        log.info(f"API token written to {_TOKEN_FILE} (keyring unavailable)")
        return
    _TOKEN_FILE.unlink(missing_ok=True)


def _forget_token() -> None:
    """Drop the saved copy of a revoked API token from both places it can be."""
    with contextlib.suppress(Exception):
        import keyring
        keyring.delete_password(_KEYRING_SERVICE, _KEYRING_KEY)
    _TOKEN_FILE.unlink(missing_ok=True)


def credential_store_path(bookmark_manager) -> Path:
    """Where the credentials for one library live."""
    filepath = getattr(bookmark_manager, "filepath", None)
    return (Path(filepath).parent if filepath else DATA_DIR) / "mcp_tokens.json"


def rotate_local_credential(
    manager: MCPTokenManager, identifier: str,
) -> tuple[CreatedCredential, bool]:
    """Replace one credential's secret; the old value is dead on return.

    The original API token also has a copy in the OS keyring or the fallback
    file, which is where the README sends people to look it up, so that copy
    moves with it. The flag is False when it could not be updated: the rotation
    still happened, and the caller holds the only copy of the new value.
    """
    is_legacy = manager.legacy_rest_credential()[0] == identifier
    created = manager.rotate_credential(identifier)
    if is_legacy:
        try:
            _store_token(created.token)
        except OSError as exc:
            log.error(f"The saved API token copy could not be updated: {type(exc).__name__}")
            return created, False
    return created, True


def revoke_local_credential(manager: MCPTokenManager, identifier: str) -> bool:
    """Turn one credential off for good, along with any saved copy of it."""
    is_legacy = manager.legacy_rest_credential()[0] == identifier
    changed = manager.revoke_credential(identifier)
    if changed and is_legacy:
        try:
            _forget_token()
        except OSError as exc:
            # The credential is already dead; what is left is a useless string.
            log.warning(f"The revoked API token file could not be removed: {type(exc).__name__}")
    return changed


class APIPortBusyError(OSError):
    """The local API's port cannot be opened because something else holds it."""


class _BoundedThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    """Thread-per-request HTTP server with a hard admission ceiling."""

    daemon_threads = True
    block_on_close = False
    request_queue_size = 32
    # On Windows, address reuse lets a second program bind a port that is
    # already serving and receive the tokens meant for it. Elsewhere it only
    # skips the wait after a restart.
    allow_reuse_address = os.name != "nt"

    def __init__(self, server_address, handler_class, *, max_workers: int):
        self.max_workers = max(1, int(max_workers))
        self._worker_slots = threading.BoundedSemaphore(self.max_workers)
        self._worker_lock = threading.Lock()
        self._active_workers: set[int] = set()
        super().__init__(server_address, handler_class)

    def server_bind(self) -> None:
        if os.name == "nt":
            # Without this a program that asks for reuse can still share the port.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        if not self._worker_slots.acquire(blocking=False):
            self._reject_busy(request)
            return
        request_key = id(request)
        with self._worker_lock:
            self._active_workers.add(request_key)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.release_worker(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.release_worker(request)

    def release_worker(self, request) -> None:
        """Release a request lease exactly once, including deadline aborts."""
        request_key = id(request)
        with self._worker_lock:
            if request_key not in self._active_workers:
                return
            self._active_workers.remove(request_key)
        self._worker_slots.release()

    @property
    def at_capacity(self) -> bool:
        """Return whether a new request would be rejected at this instant."""
        acquired = self._worker_slots.acquire(blocking=False)
        if acquired:
            self._worker_slots.release()
            return False
        return True

    def _reject_busy(self, request) -> None:
        body = b'{"error":"Local API is busy; retry shortly"}'
        response = (
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: application/json; charset=utf-8\r\n"
            b"X-Content-Type-Options: nosniff\r\n"
            b"Connection: close\r\n"
            b"Retry-After: 1\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            + body
        )
        try:
            # Winsock can reset a connection closed with unread request bytes,
            # discarding the already-sent 503 before urllib receives it. Drain
            # the bounded request headers (and any small body already in the
            # socket) before replying so overload is a deterministic HTTP
            # response rather than a platform-dependent connection abort.
            request.settimeout(0.01)
            received = bytearray()
            deadline = time.monotonic() + 0.05
            expected = None
            while len(received) < 65_536 and time.monotonic() < deadline:
                try:
                    chunk = request.recv(min(4096, 65_536 - len(received)))
                except (socket.timeout, BlockingIOError):
                    continue
                if not chunk:
                    break
                received.extend(chunk)
                header_end = received.find(b"\r\n\r\n")
                if header_end >= 0 and expected is None:
                    header_bytes = bytes(received[:header_end]).lower()
                    content_length = 0
                    for line in header_bytes.split(b"\r\n"):
                        if line.startswith(b"content-length:"):
                            try:
                                content_length = max(0, int(line.split(b":", 1)[1].strip()))
                            except ValueError:
                                content_length = 0
                            break
                    expected = min(65_536, header_end + 4 + content_length)
                if expected is not None and len(received) >= expected:
                    break
            request.settimeout(0.25)
            request.sendall(response)
            try:
                request.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        except OSError:
            pass
        finally:
            self.shutdown_request(request)

    def handle_error(self, request, client_address) -> None:
        _ = request, client_address
        # Handlers answer their own failures, so an OSError that gets this far
        # came from the socket: the client went away or ran out its deadline.
        if isinstance(sys.exc_info()[1], OSError):
            log.debug("Local API client disconnected before the request completed")
        else:
            log.exception("Local API connection failed outside a request handler")


def _refresh_library(bookmark_manager) -> None:
    """Pick up another program's save before answering from the library."""
    refresh = getattr(bookmark_manager, "refresh_if_changed", None)
    if callable(refresh):
        refresh()


def _answers_failures(handle):
    """Turn an unexpected failure in a request handler into a JSON reply."""
    @functools.wraps(handle)
    def handle_or_report(self) -> None:
        try:
            handle(self)
        except ConnectionError:
            # The client hung up. The server logs that quietly.
            raise
        except Exception as exc:
            self._report_failure(exc)
    return handle_or_report


# =============================================================================
# REST API (Simple Flask-like API using built-in http.server)
# =============================================================================
class BookmarkAPI:
    """Local HTTP API server for bookmark CRUD operations."""
    
    def __init__(
        self,
        bookmark_manager: BookmarkManager,
        port: int = 8765,
        *,
        extension_origins_file: Path | None = None,
        max_workers: int = _DEFAULT_API_WORKERS,
        header_deadline_seconds: float = _DEFAULT_HEADER_DEADLINE_SECONDS,
        request_deadline_seconds: float = _DEFAULT_REQUEST_DEADLINE_SECONDS,
        io_timeout_seconds: float = _DEFAULT_IO_TIMEOUT_SECONDS,
        credential_manager: MCPTokenManager | None = None,
        bootstrap_legacy_token: bool = True,
        auth_throttle: AuthFailureThrottle | None = None,
        on_change=None,
    ):
        self.bookmark_manager = bookmark_manager
        self.port = port
        # Called on a server thread after a request changed the library, so a
        # desktop window sharing the manager can refresh. It must not block.
        self.on_change = on_change
        self._server = None
        self._thread = None
        self.max_workers = max(1, int(max_workers))
        self.header_deadline_seconds = max(0.1, float(header_deadline_seconds))
        self.request_deadline_seconds = max(0.1, float(request_deadline_seconds))
        self.io_timeout_seconds = max(0.1, float(io_timeout_seconds))
        self.credential_manager = (
            credential_manager or MCPTokenManager(credential_store_path(bookmark_manager))
        )
        # A delayed refusal holds a worker, so fewer than half may ever be
        # spent on delays. The rest always answer clients that are doing fine.
        self.auth_throttle = auth_throttle or AuthFailureThrottle(
            max_waiters=(self.max_workers - 1) // 2,
        )
        self.bootstrap_legacy_token = bool(bootstrap_legacy_token)
        self.extension_origins = ExtensionOriginRegistry(
            extension_origins_file or _EXTENSION_ORIGINS_FILE
        )
    
    def start(self):
        """Start the API server"""
        if self._server:
            return
        bookmark_manager = self.bookmark_manager
        credential_manager = self.credential_manager
        auth_throttle = self.auth_throttle
        if (
            self.bootstrap_legacy_token
            # Once revoked, this token never comes back, so minting another
            # would only leave a saved copy that opens nothing.
            and credential_manager.legacy_rest_credential()[1] != "revoked"
        ):
            credential_manager.import_legacy_rest_token(_load_or_create_token())
        extension_origins = self.extension_origins
        on_change = self.on_change
        header_deadline_seconds = self.header_deadline_seconds
        request_deadline_seconds = self.request_deadline_seconds
        io_timeout_seconds = self.io_timeout_seconds

        class APIHandler(BaseHTTPRequestHandler):
            def setup(self) -> None:
                super().setup()
                # BaseHTTPRequestHandler uses a buffered reader by default.
                # On Windows a timer-driven socket close can leave that
                # buffer blocked in read(), retaining the bounded worker slot.
                # Keep header parsing semantics but make body reads observe
                # the deadline close directly.
                buffered_rfile = self.rfile
                try:
                    buffered_rfile.close()
                except OSError:
                    pass
                self.rfile = self.connection.makefile("rb", buffering=0)
                self._deadline_lock = threading.Lock()
                self._deadline_generation = 0
                self._deadline_timer: threading.Timer | None = None
                self._request_deadline = time.monotonic() + header_deadline_seconds
                self.connection.settimeout(io_timeout_seconds)
                self._arm_deadline(header_deadline_seconds)

            def finish(self) -> None:
                self._cancel_deadline()
                try:
                    super().finish()
                except OSError:
                    pass

            def end_headers(self) -> None:
                self._reply_started = True
                super().end_headers()

            def _report_failure(self, exc: Exception) -> None:
                """Log what broke a request, and answer it if nothing was sent."""
                path_parts, _ = self._parse_path()
                log.exception(
                    "Local API request failed: %s %s",
                    self.command, self._route_template(path_parts),
                )
                self.close_connection = True
                if self._reply_started:
                    return
                self._headers_buffer = []
                if isinstance(exc, StorageConflictError):
                    self._send_json(
                        {"error": "Another program changed the library first; try again"},
                        503,
                        {"Retry-After": 5},
                    )
                else:
                    self._send_json(
                        {"error": "The local API hit an unexpected error; its log has the details"},
                        500,
                    )

            def parse_request(self) -> bool:
                self._reply_started = False
                parsed = super().parse_request()
                if parsed:
                    self._request_deadline = time.monotonic() + request_deadline_seconds
                    self._arm_deadline(request_deadline_seconds)
                    hosts = self.headers.get_all("Host") or []
                    if len(hosts) != 1 or not _host_is_loopback(hosts[0]):
                        self.close_connection = True
                        self._discard_request_body()
                        self._send_json(
                            {"error": "Host header must name this computer"}, 421,
                        )
                        return False
                return parsed

            def _arm_deadline(self, seconds: float) -> None:
                with self._deadline_lock:
                    self._deadline_generation += 1
                    generation = self._deadline_generation
                    previous = self._deadline_timer
                    timer = threading.Timer(seconds, self._expire_deadline, args=(generation,))
                    timer.daemon = True
                    self._deadline_timer = timer
                if previous is not None:
                    previous.cancel()
                timer.start()

            def _cancel_deadline(self) -> None:
                with self._deadline_lock:
                    self._deadline_generation += 1
                    timer = self._deadline_timer
                    self._deadline_timer = None
                if timer is not None:
                    timer.cancel()

            def _expire_deadline(self, generation: int) -> None:
                with self._deadline_lock:
                    if generation != self._deadline_generation:
                        return
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                finally:
                    self.server.release_worker(self.connection)
                    # A shutdown alone does not reliably interrupt a buffered
                    # rfile.read() on Windows. Closing the timed-out socket is
                    # safe because the request has already exceeded its hard
                    # deadline and guarantees the admission slot is released.
                    try:
                        self.connection.close()
                    except OSError:
                        pass

            def _read_request_body(self, maximum: int, *, label: str) -> bytes | None:
                if self.headers.get("Transfer-Encoding"):
                    self._send_json({"error": "Transfer-Encoding is not supported"}, 400)
                    return None
                try:
                    content_length = int(self.headers.get("Content-Length", 0))
                except (TypeError, ValueError):
                    self._send_json({"error": "Invalid Content-Length"}, 400)
                    return None
                if content_length <= 0 or content_length > maximum:
                    self.close_connection = True
                    self._send_json({"error": f"{label} is empty or too large"}, 413)
                    return None

                body = bytearray()
                remaining = content_length
                try:
                    while remaining:
                        deadline_remaining = self._request_deadline - time.monotonic()
                        if deadline_remaining <= 0:
                            raise TimeoutError
                        self.connection.settimeout(min(io_timeout_seconds, deadline_remaining))
                        chunk = self.rfile.read(min(remaining, 65_536))
                        if not chunk:
                            self.close_connection = True
                            self._send_json({"error": "Request body ended before Content-Length"}, 400)
                            return None
                        body.extend(chunk)
                        remaining -= len(chunk)
                except (socket.timeout, TimeoutError):
                    self.close_connection = True
                    try:
                        self._send_json({"error": "Request body deadline exceeded"}, 408)
                    except OSError:
                        pass
                    return None
                finally:
                    try:
                        self.connection.settimeout(io_timeout_seconds)
                    except OSError:
                        pass
                return bytes(body)

            def _is_pairing_path(self) -> bool:
                return urllib.parse.urlparse(self.path).path.rstrip('/') == '/extension/pair'

            def _send_cors_origin(self) -> None:
                """Name the extension allowed to read this reply, if there is one.

                Everyone else gets no header. Sending "null" would let a
                sandboxed frame in, because that is the Origin it reports.
                """
                self.send_header('Vary', 'Origin')
                origin = self.headers.get('Origin', '').strip()
                if _EXTENSION_ORIGIN_RE.fullmatch(origin) and (
                    self._is_pairing_path() or extension_origins.is_approved(origin)
                ):
                    self.send_header('Access-Control-Allow-Origin', origin)

            def _finish_reply(self, body: bytes) -> None:
                """Send the buffered headers and the body, if anyone is there."""
                try:
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    self.close_connection = True

            def _send_json(self, data, status=200, extra_headers=None):
                body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(len(body)))
                self._send_cors_origin()
                for name, value in (extra_headers or {}).items():
                    self.send_header(name, str(value))
                # Before the reply, so the window has queued its refresh by the
                # time the browser hears the save went through.
                if (
                    on_change is not None
                    and self.command in ("POST", "DELETE")
                    and 200 <= status < 300
                    and not self._is_pairing_path()
                ):
                    try:
                        on_change()
                    except Exception:
                        log.warning("The library change notice failed", exc_info=True)
                self._finish_reply(body)

            def _send_xml(self, xml: str, status=200):
                body = xml.encode("utf-8")
                self.send_response(status)
                self.send_header(
                    'Content-Type',
                    'application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8',
                )
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(len(body)))
                self._finish_reply(body)

            def _check_auth(
                self,
                required_scope: str,
                operation: str,
                *,
                discard_body: bool = False,
            ) -> bool:
                auth = self.headers.get('Authorization', '')
                scheme, separator, token = auth.partition(" ")
                bearer = (
                    token.strip()
                    if separator and scheme.lower() == "bearer"
                    else ""
                )
                connection = self._connection_peer()
                result = credential_manager.authorize(
                    bearer,
                    required_scope,
                    operation=operation,
                    audience="rest",
                    peer=connection,
                )
                known = f"credential:{result.credential_id}" if result.credential_id else ""
                if result.allowed:
                    auth_throttle.succeeded(known, connection)
                    return True
                if discard_body:
                    self._discard_request_body()
                if not result.reason.startswith("credential_store_"):
                    peer = known or connection
                    decision = auth_throttle.failed(peer)
                    retry_after = decision.retry_after_seconds
                    if decision.delay_seconds and not auth_throttle.wait(
                        peer, decision.delay_seconds,
                    ):
                        retry_after = max(1, math.ceil(decision.delay_seconds))
                    if retry_after:
                        self._send_json(
                            {
                                "error": (
                                    "Too many refused requests from this client. "
                                    f"Try again in {retry_after} seconds."
                                ),
                                "retry_after": retry_after,
                            },
                            429,
                            {"Retry-After": retry_after},
                        )
                        return False
                if result.reason == "insufficient_scope":
                    status = 403
                    message = "Credential scope does not permit this operation"
                elif result.reason in {
                    "credential_store_recovery_required",
                    "credential_store_unavailable",
                }:
                    status = 503
                    message = "Credential store is unavailable; local recovery is required"
                else:
                    status = 401
                    message = "Unauthorized. Provide a valid, active Bearer credential"
                self._send_json({"error": message}, status)
                return False

            def _connection_peer(self) -> str:
                """Name the client behind a request, as finely as it allows.

                Everything local arrives from 127.0.0.1, so the address alone
                would put a runaway script and the extension in one bucket. A
                request whose credential is known is throttled under that
                credential instead of under this name.
                """
                origin = self.headers.get('Origin', '').strip().lower()
                if extension_origins.is_approved(origin):
                    return origin
                if origin or self._sent_by_browser():
                    return "browser"
                return f"client:{self.client_address[0]}"

            def _sent_by_browser(self) -> bool:
                """Whether a browser made this request.

                Pages cannot remove these headers. Sec-Fetch-Mode is left out on
                purpose, since Node sends it from ordinary scripts.
                """
                return bool(
                    self.headers.get('Sec-Fetch-Site') or self.headers.get('Referer')
                )

            def _check_browser_origin(
                self, *, discard_body: bool = False, mutating: bool = False,
            ) -> bool:
                origin = self.headers.get('Origin', '').strip()
                if not origin and not (mutating and self._sent_by_browser()):
                    return True
                if origin and extension_origins.is_approved(origin):
                    return True
                if discard_body:
                    self._discard_request_body()
                self._send_json({
                    "error": (
                        "Browser extension Origin is not paired with this API"
                        if origin
                        else "Browser requests that change the library must send an Origin"
                    ),
                }, 403)
                return False

            def _discard_request_body(self) -> None:
                try:
                    content_length = int(self.headers.get('Content-Length', 0))
                except (TypeError, ValueError):
                    return
                if content_length <= 0:
                    return
                try:
                    self.rfile.read(min(content_length, 65_536))
                except OSError:
                    self.close_connection = True

            def _parse_path(self):
                """Parse URL path and query params"""
                parsed = urllib.parse.urlparse(self.path)
                path_parts = parsed.path.strip('/').split('/')
                query_params = urllib.parse.parse_qs(parsed.query)
                return path_parts, query_params

            @staticmethod
            def _route_template(path_parts):
                if not path_parts:
                    return "/"
                if path_parts in (["bookmarks", "merge"], ["bookmarks", "update"]):
                    return "/" + "/".join(path_parts)
                if path_parts[0] == "bookmarks" and len(path_parts) > 1:
                    return "/bookmarks/:id"
                if path_parts[0] == "trash" and len(path_parts) > 1:
                    suffix = f"/{path_parts[2]}" if len(path_parts) > 2 else ""
                    return f"/trash/:id{suffix}"
                if path_parts[0] == "imports" and len(path_parts) > 1:
                    suffix = f"/{path_parts[2]}" if len(path_parts) > 2 else ""
                    return f"/imports/:id{suffix}"
                return "/" + "/".join(path_parts[:2])
            
            @_answers_failures
            def do_GET(self):
                path_parts, params = self._parse_path()

                if not path_parts or path_parts[0] == '':
                    self._send_json({
                        "name": APP_NAME,
                        "version": APP_VERSION,
                        "endpoints": [
                            "GET /bookmarks",
                            "GET /bookmarks/:id",
                            "POST /bookmarks",
                            "POST /bookmarks/merge",
                            "POST /bookmarks/update",
                            "DELETE /bookmarks/:id",
                            "GET /trash",
                            "POST /trash/:id/restore",
                            "DELETE /trash/:id",
                            "DELETE /trash",
                            "GET /categories",
                            "GET /tags",
                            "GET /stats",
                            "GET /search?q=query",
                            "GET /digest",
                            "GET /imports",
                            "GET /imports/:id",
                            "POST /imports/:id/retry|cancel|rollback",
                            "GET /opds",
                            "GET /opds2",
                            "GET|POST|DELETE /extension/pair"
                        ]
                    })
                    return

                if path_parts[0] == 'health':
                    self._send_json({"status": "ok", "version": APP_VERSION})
                    return

                is_pairing = (
                    path_parts[0] == 'extension'
                    and len(path_parts) > 1
                    and path_parts[1] == 'pair'
                )
                required_scope = (
                    REST_EXTENSION_SCOPE if is_pairing else REST_READ_SCOPE
                )
                if not self._check_auth(
                    required_scope,
                    f"GET {self._route_template(path_parts)}",
                ):
                    return

                if is_pairing:
                    origin = self.headers.get('Origin', '').strip()
                    if not _EXTENSION_ORIGIN_RE.fullmatch(origin):
                        self._send_json({"error": "Pairing requires a valid browser extension Origin"}, 403)
                        return
                    self._send_json(extension_origins.status(origin))
                    return

                if not self._check_browser_origin():
                    return
                # Answer from what's on disk now, not from the last write here.
                _refresh_library(bookmark_manager)

                if path_parts[0] == 'opds':
                    bookmarks = bookmark_manager.get_all_bookmarks()
                    category = params.get('category', [''])[0]
                    tag = params.get('tag', [''])[0]
                    title = params.get('title', ['Bookmarks'])[0] or "Bookmarks"
                    try:
                        limit = max(1, min(1000, int(params.get('limit', [200])[0])))
                    except (TypeError, ValueError):
                        limit = 200
                    if category:
                        bookmarks = [bm for bm in bookmarks if bm.category == category]
                    if tag:
                        tag_l = tag.lower()
                        bookmarks = [bm for bm in bookmarks if any(t.lower() == tag_l for t in bm.tags)]
                    catalog_url = f"http://127.0.0.1:{self.server.server_port}{self.path}"
                    self._send_xml(render_opds(bookmarks[:limit], title=title, catalog_url=catalog_url))
                    return

                if path_parts[0] == 'imports':
                    from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

                    sessions = ImportSessionManager()
                    if len(path_parts) == 1:
                        limit = _clamp_int(params.get('limit', [50])[0], 50, minimum=1, maximum=200)
                        reports = [report.to_dict() for report in sessions.list(limit)]
                        self._send_json({"count": len(reports), "sessions": reports})
                        return
                    session = sessions.get(path_parts[1])
                    report = sessions.report(path_parts[1])
                    if not session or not report:
                        self._send_json({"error": "Import session not found or prefix is ambiguous"}, 404)
                        return
                    self._send_json({
                        **report.to_dict(),
                        "rows": [
                            {
                                "index": row.get("index"),
                                "key": row.get("key"),
                                "state": row.get("state"),
                                "cause": row.get("cause", ""),
                            }
                            for row in session.get("rows", [])
                        ],
                    })
                    return

                if path_parts[0] == 'opds2':
                    bookmarks = bookmark_manager.get_all_bookmarks()
                    tag = params.get('tag', [''])[0]
                    title = params.get('title', ['Bookmarks'])[0] or "Bookmarks"
                    try:
                        limit = max(1, min(1000, int(params.get('limit', [200])[0])))
                    except (TypeError, ValueError):
                        limit = 200
                    if tag:
                        tag_l = tag.lower()
                        bookmarks = [bm for bm in bookmarks if any(t.lower() == tag_l for t in bm.tags)]
                    catalog_url = f"http://127.0.0.1:{self.server.server_port}{self.path}"
                    body = render_opds2(bookmarks[:limit], title=title, catalog_url=catalog_url)
                    self._send_json(json.loads(body))
                    return

                if path_parts[0] == 'trash':
                    if len(path_parts) != 1:
                        self._send_json({"error": "Not found"}, 404)
                        return
                    trash = bookmark_manager.get_trash()
                    self._send_json({
                        "count": len(trash),
                        "bookmarks": [asdict(bookmark) for bookmark in trash],
                    })

                elif path_parts[0] == 'bookmarks':
                    if len(path_parts) > 1:
                        # Get single bookmark
                        try:
                            bm_id = int(path_parts[1])
                        except ValueError:
                            self._send_json({"error": "Invalid ID"}, 400)
                            return
                        bm = bookmark_manager.get_bookmark(bm_id)
                        if bm:
                            self._send_json(asdict(bm))
                        else:
                            self._send_json({"error": "Not found"}, 404)
                    elif params.get('url', [''])[0]:
                        # The extension asks whether the page it is on is saved.
                        found = bookmark_manager.find_by_url(params['url'][0].strip())
                        matches = [asdict(found)] if found is not None else []
                        self._send_json({
                            "count": len(matches),
                            "returned": len(matches),
                            "next_offset": None,
                            "has_more": False,
                            "bookmarks": matches,
                        })
                    else:
                        # List bookmarks
                        category = params.get('category', [None])[0]
                        tag = params.get('tag', [None])[0]
                        limit = _clamp_int(params.get('limit', [100])[0], 100, minimum=1, maximum=500)
                        offset = _clamp_int(params.get('offset', [0])[0], 0, minimum=0, maximum=100_000)
                        read_later_only = _coerce_bool(params.get('read_later_only', [False])[0])
                        pinned_only = _coerce_bool(params.get('pinned_only', [False])[0])
                        reader_state = str(params.get('reader_state', [''])[0] or '').strip().lower()
                        if reader_state not in {'', 'unread', 'in_progress', 'finished'}:
                            self._send_json({
                                "error": "reader_state must be unread, in_progress, or finished",
                            }, 400)
                            return

                        if category:
                            bookmarks = [
                                bm for bm in bookmark_manager.get_all_bookmarks()
                                if bm.category == category or bm.parent_category == category
                            ]
                        else:
                            bookmarks = bookmark_manager.get_all_bookmarks()
                        if tag:
                            tag_l = tag.lower()
                            bookmarks = [bm for bm in bookmarks if any(t.lower() == tag_l for t in bm.tags)]
                        if read_later_only:
                            bookmarks = [bm for bm in bookmarks if bm.read_later]
                        if pinned_only:
                            bookmarks = [bm for bm in bookmarks if bm.is_pinned]
                        if reader_state:
                            bookmarks = [
                                bm for bm in bookmarks
                                if getattr(bm, 'reader_progress_state', 'unread') == reader_state
                            ]
                        bookmarks.sort(key=lambda bm: (bm.created_at, bm.id or 0), reverse=True)
                        page = bookmarks[offset: offset + limit]
                        next_offset = offset + len(page)

                        self._send_json({
                            "count": len(bookmarks),
                            "returned": len(page),
                            "next_offset": next_offset if next_offset < len(bookmarks) else None,
                            "has_more": next_offset < len(bookmarks),
                            "bookmarks": [asdict(bm) for bm in page]
                        })
                
                elif path_parts[0] == 'categories':
                    counts = bookmark_manager.get_category_counts()
                    self._send_json({
                        "count": len(counts),
                        "categories": [
                            {"name": name, "count": count}
                            for name, count in sorted(counts.items())
                        ]
                    })
                
                elif path_parts[0] == 'tags':
                    counts = bookmark_manager.get_tag_counts()
                    self._send_json({
                        "count": len(counts),
                        "tags": [
                            {"name": name, "count": count}
                            for name, count in sorted(counts.items(), key=lambda x: -x[1])
                        ]
                    })
                
                elif path_parts[0] == 'stats':
                    stats = bookmark_manager.get_statistics()
                    self._send_json(stats)
                
                elif path_parts[0] == 'digest':
                    from bookmark_organizer_pro.services.digest import DailyDigestService
                    svc = DailyDigestService()
                    all_bm = bookmark_manager.get_all_bookmarks()
                    try:
                        count = max(1, min(20, int(params.get('count', [5])[0])))
                    except (TypeError, ValueError):
                        count = 5
                    digest = svc.build(all_bm, rediscover_count=count, read_later_count=count)
                    self._send_json({
                        "generated_at": digest.generated_at,
                        "sections": [
                            {
                                "title": sec.title,
                                "description": sec.description,
                                "bookmarks": [asdict(bm) for bm in sec.bookmarks],
                            }
                            for sec in digest.sections
                        ],
                    })

                elif path_parts[0] == 'search':
                    query = params.get('q', [''])[0]
                    if query:
                        results = bookmark_manager.search_bookmarks(query)
                        diagnostics = bookmark_manager.search_engine.last_diagnostics
                        if diagnostics:
                            self._send_json({
                                "error": "Invalid search query",
                                "query": query,
                                "diagnostics": [
                                    diagnostic.to_dict()
                                    for diagnostic in diagnostics
                                ],
                            }, 400)
                        else:
                            limit = _clamp_int(
                                params.get('limit', [50])[0], 50, minimum=1, maximum=500,
                            )
                            offset = _clamp_int(
                                params.get('offset', [0])[0], 0, minimum=0, maximum=100_000,
                            )
                            page = results[offset: offset + limit]
                            next_offset = offset + len(page)
                            self._send_json({
                                "query": query,
                                "count": len(results),
                                "returned": len(page),
                                "next_offset": next_offset if next_offset < len(results) else None,
                                "has_more": next_offset < len(results),
                                "results": [asdict(bm) for bm in page],
                            })
                    else:
                        self._send_json({"error": "Query parameter 'q' required"}, 400)
                
                else:
                    self._send_json({"error": "Not found"}, 404)
            
            def _has_snapshot(self, bookmark, bookmark_manager) -> bool:
                """Whether this row already has an archive worth protecting.

                Deliberately not `SnapshotArchiver.has_snapshot`. That answers
                "is the archive readable", and it swallows a corrupt manifest
                into a plain False. Routing the guard through it meant a
                damaged sidecar made a good artifact replaceable by anyone who
                knew the URL. The question here is "is there a file on disk
                that is not this request's to overwrite", so it asks that.
                """
                from pathlib import Path

                recorded = str(getattr(bookmark, "snapshot_path", "") or "")
                if not recorded:
                    return False
                try:
                    return Path(recorded).is_file()
                except OSError:
                    # A path that cannot even be interrogated is not a path to
                    # write over on a guess.
                    return True

            def _store_capture(self, bookmark, capture, bookmark_manager, *, created):
                """Archive ``capture`` against ``bookmark`` and persist the row.

                Returns the archiver's report, or ``None`` once it has already
                answered the request. ``created`` says whether this request is
                what put the row in the library: only then may a failure roll
                the row back, because on the attach path the bookmark predates
                the request and has to survive a failed capture.
                """
                from pathlib import Path

                from bookmark_organizer_pro.services.snapshot import SnapshotArchiver

                archiver = None
                # Whatever archive this row already had is not this request's
                # to remove. Deleting on failure regardless of that is how a
                # failed attach used to destroy a good offline copy.
                had_snapshot = bool(getattr(bookmark, "snapshot_path", ""))
                try:
                    snapshots_dir = Path(bookmark_manager.filepath).parent / "snapshots"
                    archiver = SnapshotArchiver(snapshots_dir=snapshots_dir)
                    report = archiver.import_browser_snapshot(
                        bookmark,
                        str(capture.get('html') or ''),
                        source_url=str(capture.get('source_url') or ''),
                        selection=str(capture.get('selection') or '')[:500],
                        resource_summary=capture.get('resources'),
                    )
                    bookmark_manager.save_bookmarks()
                    return report
                except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
                    if archiver is not None and not had_snapshot:
                        with contextlib.suppress(Exception):
                            archiver.delete_snapshot(bookmark)
                    # True means nothing half-written is left behind: either
                    # the row was rolled back, or it predates this request and
                    # was never this request's to remove.
                    rolled_back = True
                    if created:
                        # When the failure IS the library write, the rollback
                        # write fails too. Letting it raise skipped the 503
                        # below and left a half-created bookmark persisted.
                        try:
                            bookmark_manager.discard_uncommitted_bookmark(bookmark.id)
                        except Exception as rollback_error:
                            rolled_back = False
                            log.error(
                                "Could not roll back the partial snapshot bookmark "
                                f"{bookmark.id}: {rollback_error}"
                            )
                    if isinstance(exc, ValueError) and rolled_back:
                        # The capture itself is unusable, so retrying it would
                        # fail the same way.
                        self._send_json({"error": str(exc)}, 422)
                        return None
                    # Storage failed, not the capture. 422 would tell the
                    # extension to discard the page it just captured instead
                    # of queueing a retry.
                    log.error(f"Browser snapshot save failed against storage: {exc}")
                    self._send_json(
                        {"error": "Snapshot could not be stored; the save will be retried"},
                        503,
                        {"Retry-After": 5},
                    )
                    return None

            def _add_highlight(self, bookmark, selection, bookmark_manager) -> dict:
                """Save the selected passage and report whether it was new."""
                from pathlib import Path

                from bookmark_organizer_pro.services.highlight_workspace import (
                    HighlightWorkspaceService,
                )
                from bookmark_organizer_pro.services.reader_annotations import (
                    ReaderAnnotationStore,
                )

                annotations = Path(bookmark_manager.filepath).parent / "reader_annotations.json"
                with _HIGHLIGHT_LOCK:
                    highlight, added = HighlightWorkspaceService(
                        store=ReaderAnnotationStore(annotations),
                    ).add_browser_selection(bookmark.id, selection)
                return {
                    "id": highlight.id,
                    "added": added,
                    "anchor_status": highlight.anchor_status,
                }

            def _read_saved_row_request(self, bookmark_manager):
                """Read a JSON body naming a saved page by URL.

                Returns ``(data, bookmark)``, or ``None`` once the request has
                been answered with the reason it cannot go on.
                """
                body = self._read_request_body(_MAX_BOOKMARK_BODY_BYTES, label="Request body")
                if body is None:
                    return None
                try:
                    data = json.loads(body)
                except json.JSONDecodeError:
                    self._send_json({"error": "Invalid JSON"}, 400)
                    return None
                if not isinstance(data, dict):
                    self._send_json({"error": "JSON body must be an object"}, 400)
                    return None
                existing = bookmark_manager.find_by_url(str(data.get('url') or '').strip())
                if existing is None:
                    self._send_json({"error": "Bookmark not found"}, 404)
                    return None
                return data, existing

            @staticmethod
            def _tags_from(value) -> list[str]:
                if isinstance(value, str):
                    value = value.split(',')
                elif not isinstance(value, list):
                    value = []
                tags, seen = [], set()
                for tag in (str(item).strip() for item in value):
                    if tag and tag.casefold() not in seen:
                        seen.add(tag.casefold())
                        tags.append(tag)
                return tags

            def _update_saved_details(self, bookmark_manager) -> None:
                """Replace a saved row's category, tags, notes or read-later flag.

                The extension shows these for a page that is already saved and
                lets the user change them. Fields the request leaves out stay.
                """
                request = self._read_saved_row_request(bookmark_manager)
                if request is None:
                    return
                data, existing = request
                changes = {}
                if 'category' in data:
                    category = str(data.get('category') or '').strip()
                    if not category:
                        self._send_json({"error": "Category cannot be blank"}, 400)
                        return
                    changes['category'] = category[:500]
                if 'tags' in data:
                    changes['tags'] = self._tags_from(data.get('tags'))
                if 'notes' in data:
                    changes['notes'] = str(data.get('notes') or '')[:5000]
                if 'read_later' in data:
                    read_later = _coerce_bool(data.get('read_later'))
                    if read_later and not existing.read_later:
                        changes['read_later'] = True
                        changes['read_later_position'] = sum(
                            1 for bookmark in bookmark_manager.get_all_bookmarks()
                            if bookmark.read_later
                        )
                    elif not read_later and existing.read_later:
                        changes['read_later'] = False
                        changes['read_later_position'] = 0
                updated = (
                    bookmark_manager.update_bookmark(existing.id, **changes)
                    if changes else existing
                )
                if updated is None:
                    self._send_json({"error": "Bookmark not found"}, 404)
                    return
                self._send_json(asdict(updated))

            def _merge_typed_details(self, bookmark_manager) -> None:
                """Add a form's tags, notes and read-later flag to a saved row.

                A save of a page that is already in the library leaves the row
                as it was, so the extension offers this afterward. Nothing on
                the row is replaced: tags are added, notes are appended once.
                """
                request = self._read_saved_row_request(bookmark_manager)
                if request is None:
                    return
                data, existing = request
                tags = list(existing.tags or [])
                known = {tag.casefold() for tag in tags}
                added_tags = []
                for tag in self._tags_from(data.get('tags', [])):
                    if tag.casefold() not in known:
                        known.add(tag.casefold())
                        tags.append(tag)
                        added_tags.append(tag)
                notes = str(data.get('notes') or '').strip()[:5000]
                current_notes = str(existing.notes or '')
                notes_added = bool(notes) and notes not in current_notes
                read_later_added = (
                    _coerce_bool(data.get('read_later')) and not existing.read_later
                )
                changes = {}
                if added_tags:
                    changes['tags'] = tags
                if notes_added:
                    changes['notes'] = (
                        f"{current_notes.rstrip()}\n\n{notes}" if current_notes.strip() else notes
                    )
                if read_later_added:
                    changes['read_later'] = True
                    changes['read_later_position'] = sum(
                        1 for bookmark in bookmark_manager.get_all_bookmarks() if bookmark.read_later
                    )
                updated = (
                    bookmark_manager.update_bookmark(existing.id, **changes)
                    if changes else existing
                )
                if updated is None:
                    self._send_json({"error": "Bookmark not found"}, 404)
                    return
                self._send_json({
                    **asdict(updated),
                    "added_tags": added_tags,
                    "notes_added": notes_added,
                    "read_later_added": read_later_added,
                })

            @_answers_failures
            def do_POST(self):
                path_parts, _ = self._parse_path()
                is_pairing = path_parts[:2] == ['extension', 'pair']
                required_scope = (
                    REST_EXTENSION_SCOPE if is_pairing else REST_WRITE_SCOPE
                )
                if not self._check_auth(
                    required_scope,
                    f"POST {self._route_template(path_parts)}",
                    discard_body=True,
                ):
                    return

                if is_pairing:
                    origin = self.headers.get('Origin', '').strip()
                    body = self._read_request_body(4096, label="Pairing request body")
                    if body is None:
                        return
                    try:
                        data = json.loads(body)
                        if not isinstance(data, dict):
                            raise ValueError("Pairing request must be a JSON object")
                        changed = extension_origins.pair(
                            origin,
                            replace=_coerce_bool(data.get('replace')),
                        )
                    except json.JSONDecodeError:
                        self._send_json({"error": "Invalid JSON"}, 400)
                        return
                    except FileExistsError as exc:
                        self._send_json({"error": str(exc), "replace_required": True}, 409)
                        return
                    except (ValueError, RuntimeError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 422)
                        return
                    self._send_json({**extension_origins.status(origin), "changed": changed})
                    return

                if not self._check_browser_origin(discard_body=True, mutating=True):
                    return
                _refresh_library(bookmark_manager)

                if path_parts == ['bookmarks', 'merge']:
                    self._merge_typed_details(bookmark_manager)
                    return

                if path_parts == ['bookmarks', 'update']:
                    self._update_saved_details(bookmark_manager)
                    return

                if (
                    len(path_parts) == 3
                    and path_parts[0] == 'trash'
                    and path_parts[2] == 'restore'
                ):
                    try:
                        bookmark_id = int(path_parts[1])
                    except ValueError:
                        self._send_json({"error": "Invalid ID"}, 400)
                        return
                    if bookmark_manager.restore_from_trash(bookmark_id):
                        self._send_json({"success": True, "restored": bookmark_id})
                    else:
                        self._send_json({"error": "Trashed bookmark not found or URL conflicts"}, 404)
                    return

                if path_parts and path_parts[0] == 'imports' and len(path_parts) == 3:
                    from bookmark_organizer_pro.services.import_sessions import ImportSessionManager

                    sessions = ImportSessionManager()
                    session_id, action = path_parts[1], path_parts[2]
                    try:
                        if action == 'retry':
                            report = sessions.retry(bookmark_manager, session_id)
                        elif action == 'cancel':
                            if not sessions.request_cancel(session_id):
                                self._send_json({"error": "Import session not found"}, 404)
                                return
                            report = sessions.report(session_id)
                        elif action == 'rollback':
                            report = sessions.rollback(bookmark_manager, session_id)
                        else:
                            self._send_json({"error": "Unsupported import session action"}, 404)
                            return
                    except RuntimeError as exc:
                        self._send_json({"error": str(exc)}, 409)
                        return
                    self._send_json(report.to_dict() if report else {"error": "Import session not found"},
                                    200 if report else 404)
                    return

                if path_parts and path_parts[0] == 'bookmarks':
                    body = self._read_request_body(
                        _MAX_BROWSER_SNAPSHOT_BODY_BYTES,
                        label="Request body",
                    )
                    if body is None:
                        return
                    content_length = len(body)
                    
                    try:
                        data = json.loads(body)
                        if not isinstance(data, dict):
                            self._send_json({"error": "JSON body must be an object"}, 400)
                            return

                        capture = data.get('browser_snapshot')
                        if capture is not None:
                            if not isinstance(capture, dict):
                                self._send_json({"error": "browser_snapshot must be an object"}, 400)
                                return
                            if self.headers.get('X-BOP-Capture-Version') != '1':
                                self._send_json({"error": "Unsupported browser snapshot contract"}, 400)
                                return
                            origin = self.headers.get('Origin', '').strip()
                            if not extension_origins.is_approved(origin):
                                self._send_json({"error": "Browser snapshots require a paired extension Origin"}, 403)
                                return
                        elif content_length > _MAX_BOOKMARK_BODY_BYTES:
                            self._send_json({"error": "Request body is too large"}, 413)
                            return

                        raw_url = str(data.get('url') or '').strip()
                        if not raw_url:
                            self._send_json({"error": "URL required"}, 400)
                            return
                        is_valid_url, error = validate_url(raw_url)
                        if not is_valid_url or not raw_url.startswith(('http://', 'https://')):
                            if not error:
                                error = "URL must start with http:// or https://"
                            self._send_json({"error": error}, 400)
                            return
                        if capture is not None and str(capture.get('source_url') or '') != raw_url:
                            self._send_json({"error": "Snapshot source URL does not match the request URL"}, 400)
                            return
                        selection = None
                        if data.get('highlight') is not None:
                            from bookmark_organizer_pro.services.highlight_workspace import (
                                BrowserSelection,
                            )

                            try:
                                selection = BrowserSelection.from_payload(data['highlight'], raw_url)
                            except ValueError as exc:
                                self._send_json({"error": str(exc)}, 400)
                                return
                        existing = bookmark_manager.find_by_url(raw_url)
                        if existing is not None:
                            # A capture whose URL is already in the library can
                            # attach to that row instead of colliding with it.
                            # This is the retry path: an earlier attempt
                            # persisted the bookmark and then failed to write
                            # the archive, and answering 409 would make the
                            # extension discard the page it captured.
                            #
                            # Only a row with no archive qualifies. Attaching
                            # over an existing one would let any caller replace
                            # the saved copy of any bookmark just by knowing its
                            # URL, and that is what 409 is for.
                            # The check and the write are one critical section.
                            # This server is thread per request, so two captures
                            # for the same archiveless URL could otherwise both
                            # pass the guard and interleave their writes.
                            report = None
                            with _ATTACH_LOCK:
                                attachable = capture is not None and not self._has_snapshot(
                                    existing, bookmark_manager
                                )
                                if not attachable and selection is None:
                                    self._send_json({"error": "Bookmark already exists"}, 409)
                                    return
                                if attachable:
                                    report = self._store_capture(
                                        existing, capture, bookmark_manager, created=False
                                    )
                                    if report is None:
                                        return
                            response = asdict(existing)
                            if report is not None:
                                response['browser_snapshot'] = report
                            if selection is not None:
                                response['highlight'] = self._add_highlight(
                                    existing, selection, bookmark_manager
                                )
                            # The row is the user's, so the request's title,
                            # tags, and notes are not written over it. Say so
                            # rather than reporting this as a fresh save.
                            response['attached_to_existing'] = True
                            self._send_json(response, 200)
                            return

                        tags = data.get('tags', [])
                        if isinstance(tags, str):
                            tags = [t.strip() for t in tags.split(',') if t.strip()]
                        elif not isinstance(tags, list):
                            tags = []
                        
                        bookmark = bookmark_manager.add_bookmark_clean(
                            url=raw_url,
                            title=str(data.get('title') or raw_url).strip()[:500],
                            category=str(data.get('category') or 'Uncategorized / Needs Review').strip(),
                            tags=[str(t).strip() for t in tags if str(t).strip()],
                            notes=str(data.get('notes') or '')[:5000],
                            read_later=_coerce_bool(data.get('read_later', False)),
                        )
                        if bookmark is None:
                            existing = bookmark_manager.find_by_url(raw_url)
                            if existing is not None and selection is not None:
                                # Another request saved this page a moment ago.
                                response = asdict(existing)
                                response['highlight'] = self._add_highlight(
                                    existing, selection, bookmark_manager
                                )
                                response['attached_to_existing'] = True
                                self._send_json(response, 200)
                                return
                            status = 409 if bookmark_manager.url_exists(raw_url) else 400
                            self._send_json({"error": "Could not add bookmark"}, status)
                            return
                        response = asdict(bookmark)
                        if capture is not None:
                            report = self._store_capture(
                                bookmark, capture, bookmark_manager, created=True
                            )
                            if report is None:
                                return
                            response = asdict(bookmark)
                            response['browser_snapshot'] = report
                        if selection is not None:
                            # A failure here answers 503, and the retry finds
                            # the row just created and adds only the highlight.
                            response['highlight'] = self._add_highlight(
                                bookmark, selection, bookmark_manager
                            )
                        self._send_json(response, 201)
                    
                    except json.JSONDecodeError:
                        self._send_json({"error": "Invalid JSON"}, 400)
                    except (OSError, RuntimeError, sqlite3.Error) as exc:
                        # The request was fine and the library could not be
                        # written. Answering 400 would tell the extension the
                        # save is unretryable and drop it from the pending
                        # journal, losing the page.
                        log.error(f"Bookmark save failed against storage: {exc}")
                        self._send_json(
                            {"error": "Library could not be written; the save will be retried"},
                            503,
                            {"Retry-After": 5},
                        )
                    except ValueError as exc:
                        # The payload itself is unusable; retrying it verbatim
                        # would fail the same way, so this stays a client error.
                        log.info(f"Rejected bookmark payload: {exc}")
                        self._send_json({"error": "Could not add bookmark"}, 400)
                    except Exception:
                        log.exception("Unexpected failure while adding a bookmark")
                        self._send_json({"error": "Could not add bookmark"}, 500)
                else:
                    self._send_json({"error": "Not found"}, 404)
            
            @_answers_failures
            def do_DELETE(self):
                path_parts, _ = self._parse_path()
                is_pairing = path_parts[:2] == ['extension', 'pair']
                required_scope = (
                    REST_EXTENSION_SCOPE if is_pairing else REST_WRITE_SCOPE
                )
                if not self._check_auth(
                    required_scope,
                    f"DELETE {self._route_template(path_parts)}",
                ):
                    return

                if not self._check_browser_origin(mutating=True):
                    return
                _refresh_library(bookmark_manager)

                if is_pairing:
                    changed = extension_origins.clear()
                    self._send_json({"paired": False, "pairing_count": 0, "changed": changed})
                    return

                if path_parts and path_parts[0] == 'bookmarks' and len(path_parts) > 1:
                    try:
                        bm_id = int(path_parts[1])
                    except ValueError:
                        self._send_json({"error": "Invalid ID"}, 400)
                        return
                    if bookmark_manager.delete_bookmark(bm_id):
                        self._send_json({
                            "success": True,
                            "deleted": bm_id,
                            "moved_to_trash": True,
                        })
                    else:
                        self._send_json({"error": "Not found"}, 404)
                elif path_parts and path_parts[0] == 'trash' and len(path_parts) <= 2:
                    try:
                        bookmark_ids = None if len(path_parts) == 1 else [int(path_parts[1])]
                    except (TypeError, ValueError):
                        self._send_json({"error": "Invalid ID"}, 400)
                        return
                    result = bookmark_manager.purge_trash(bookmark_ids)
                    if result.success:
                        self._send_json(result.to_dict())
                    else:
                        status = 404 if not result.recovery_bundle else 503
                        self._send_json(result.to_dict(), status)
                else:
                    self._send_json({"error": "Not found"}, 404)
            
            @_answers_failures
            def do_OPTIONS(self):
                origin = self.headers.get('Origin', '').strip()
                pairing = self._is_pairing_path()
                approved = extension_origins.is_approved(origin)
                if origin and not ((pairing and _EXTENSION_ORIGIN_RE.fullmatch(origin)) or approved):
                    self.send_response(403)
                    self._send_cors_origin()
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self._finish_reply(b"")
                    return
                self.send_response(204)
                self._send_cors_origin()
                self.send_header('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS')
                self.send_header(
                    'Access-Control-Allow-Headers',
                    'Authorization, Content-Type, X-BOP-Capture-Version',
                )
                self.send_header('Access-Control-Max-Age', '86400')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self._finish_reply(b"")
            
            def log_message(self, format, *args):
                pass  # Suppress logging
        
        try:
            self._server = _BoundedThreadingHTTPServer(
                ('127.0.0.1', self.port),
                APIHandler,
                max_workers=self.max_workers,
            )
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES):
                raise
            raise APIPortBusyError(
                f"Port {self.port} is busy: another program is using it, "
                "or the system has reserved it."
            ) from exc
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        
        log.info(f"API server started at http://127.0.0.1:{self.port}")
    
    def stop(self):
        """Stop the API server"""
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None
        self.credential_manager.flush_failures()
        self.credential_manager.flush_uses()
