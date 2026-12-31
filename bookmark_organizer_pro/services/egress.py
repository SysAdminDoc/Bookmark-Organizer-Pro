"""Bounded, DNS-pinned HTTP egress for public internet resources."""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests as _requests
from requests.adapters import HTTPAdapter
from urllib3 import exceptions as _urllib3_errors
from urllib3.response import HTTPResponse as _RawHTTPResponse

from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.url_utils import URLUtilities


class EgressPolicyError(_requests.RequestException):
    """Raised when a request violates the local outbound-network policy."""


class EgressResponseTooLarge(EgressPolicyError):
    """Raised when response headers or body exceed the configured ceiling."""


class _PinnedDNSAdapter(HTTPAdapter):
    """Connect to a prevalidated IP while preserving HTTP Host and TLS SNI."""

    @staticmethod
    def _target(url: str) -> tuple[str, str, int | None, str]:
        parsed = urlsplit(url)
        addresses, reason = URLUtilities.resolve_public_addresses(url)
        if not addresses:
            raise EgressPolicyError(f"Blocked outbound request to {url}: {reason}")
        hostname = parsed.hostname or ""
        host_header = hostname
        if ":" in hostname and not hostname.startswith("["):
            host_header = f"[{hostname}]"
        default_port = 443 if parsed.scheme == "https" else 80
        if parsed.port and parsed.port != default_port:
            host_header = f"{host_header}:{parsed.port}"
        return addresses[0], hostname, parsed.port, host_header

    def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
        if proxies:
            raise EgressPolicyError("Outbound proxy settings are disabled for protected requests")
        ip, hostname, port, host_header = self._target(request.url)
        request.headers["Host"] = host_header
        host_params, pool_kwargs = self.build_connection_pool_key_attributes(
            request, verify, cert,
        )
        host_params["host"] = ip
        host_params["port"] = port
        if host_params["scheme"] == "https":
            pool_kwargs["assert_hostname"] = hostname
            pool_kwargs["server_hostname"] = hostname
        return self.poolmanager.connection_from_host(
            **host_params, pool_kwargs=pool_kwargs,
        )


@dataclass(frozen=True)
class EgressFeature:
    """One feature that can reach the network, and how a user governs it."""

    key: str
    name: str
    # "automatic" runs without being asked, "user" runs only on an explicit
    # action, "opt-in" stays off until switched on, "provider" goes to a
    # third party the user configured.
    trigger: str
    destination: str
    control: str
    module: str


# The inventory the first-run copy and the README privacy section are both
# built from (scripts/egress_readme.py writes the README part). It lists every
# module that can make a request, and nothing else.
EGRESS_TRIGGERS = ("automatic", "user", "opt-in", "provider")
EGRESS_TRIGGER_HEADINGS = {
    "automatic": "Runs on its own",
    "user": "Runs when you ask for it",
    "opt-in": "Off until you turn it on",
    "provider": "Goes to a service you configure",
}
EGRESS_TRIGGER_NOTES = {
    "automatic": (
        "That download is the only call an AI feature makes by itself. Usage reporting "
        "in the bundled AI libraries is switched off, and so is the MCP library's own "
        "update check."
    ),
}

EGRESS_INVENTORY = (
    EgressFeature(
        key="search_model",
        name="Search model download",
        trigger="automatic",
        destination="Hugging Face, for a model this computer then runs itself",
        control=(
            "it waits until you first use Ask, semantic search, bop embed or bop dups, "
            "or pick another model under Assistant Settings, Search Model"
        ),
        module="bookmark_organizer_pro.services.embeddings",
    ),
    EgressFeature(
        key="favicons",
        name="Site icons",
        trigger="opt-in",
        destination="the bookmarked site, or the icon proxy you choose",
        control="Settings, Show and fetch site icons",
        module="bookmark_organizer_pro.services.favicons",
    ),
    EgressFeature(
        key="link_check",
        name="Broken link check",
        trigger="user",
        destination=(
            "each bookmarked site, apart from private and intranet addresses and the "
            "sites you list to skip"
        ),
        control="Library tools, Check for broken links, and Settings, Link Checks",
        module="bookmark_organizer_pro.link_checker",
    ),
    EgressFeature(
        key="snapshot",
        name="Offline copy",
        trigger="user",
        destination="the page being saved and whatever it embeds",
        control="the Save offline copy action, Tools, Archive storage, and Settings, Archiving",
        module="bookmark_organizer_pro.services.snapshot",
    ),
    EgressFeature(
        key="extraction",
        name="Reader text extraction",
        trigger="user",
        destination="the page being read",
        control="the Reader View action",
        module="bookmark_organizer_pro.services.ingest",
    ),
    EgressFeature(
        key="feeds",
        name="Feed ingestion",
        trigger="opt-in",
        destination="the feeds you subscribe to",
        control="bop feed, and the feeds you register",
        module="bookmark_organizer_pro.services.rss_feeds",
    ),
    EgressFeature(
        key="transcripts",
        name="YouTube transcripts",
        trigger="opt-in",
        destination="YouTube",
        control="Library tools, Fetch YouTube Transcript",
        module="bookmark_organizer_pro.services.youtube_transcript",
    ),
    EgressFeature(
        key="scheduled_link_check",
        name="Scheduled link check",
        trigger="opt-in",
        destination=(
            "the same sites as the broken link check, every few hours while the app is "
            "open, and saves what it finds to your library"
        ),
        control="Settings, Link Checks, Check links on a schedule while the app is open",
        module="bookmark_organizer_pro.link_checker",
    ),
    EgressFeature(
        key="release_notice",
        name="New version notice",
        trigger="opt-in",
        destination=(
            "GitHub's latest-release record for this app (api.github.com), at most once a "
            "day when the app starts, with no version, account or other identifier sent"
        ),
        control="Settings, Tell me when a new version is out",
        module="bookmark_organizer_pro.services.release_notice",
    ),
    EgressFeature(
        key="quick_add_preview",
        name="Quick Add preview",
        trigger="user",
        destination="the URL and custom icon you paste into Quick Add",
        control="the Quick Add dialog",
        module="bookmark_organizer_pro.ui.workflow_quick_add",
    ),
    EgressFeature(
        key="https_check",
        name="HTTPS check",
        trigger="user",
        destination="the https form of each plain http bookmark, with one HEAD request each",
        control="it runs only when you pick Tools, Move Links to HTTPS, or run `bop urls https`",
        module="bookmark_organizer_pro.url_utils",
    ),
    EgressFeature(
        key="url_probe",
        name="URL checks and upgrades",
        trigger="user",
        destination="the site being checked, to follow redirects and test HTTPS",
        control="the action that triggered it, such as adding or checking a link",
        module="bookmark_organizer_pro.url_utils",
    ),
    EgressFeature(
        key="metadata",
        name="Title and description lookup",
        trigger="user",
        destination="the bookmarked page",
        control="Library tools, Refresh metadata",
        module="bookmark_organizer_pro.utils.metadata",
    ),
    EgressFeature(
        key="wayback",
        name="Wayback Machine copies",
        trigger="user",
        destination="the Wayback Machine at archive.org, to find, read or save an archived copy",
        control="Dead links, Open archived copy and Read archived text, and the row menu's Save a public copy to the Wayback Machine",
        module="bookmark_organizer_pro.utils.metadata",
    ),
    EgressFeature(
        key="assistant",
        name="Assistant provider",
        trigger="provider",
        destination="the AI provider you configure, or your own Ollama server",
        control="Assistant Settings, Provider",
        module="bookmark_organizer_pro.ai",
    ),
    EgressFeature(
        key="ollama_status",
        name="Local model status",
        trigger="provider",
        destination="the Ollama server address you set, localhost by default",
        control="Assistant Settings, Server",
        module="bookmark_organizer_pro.services.ollama_manager",
    ),
)


def egress_summary_line() -> str:
    """One accurate sentence for first-run copy.

    The old banner said no data leaves the machine without an AI key, which was
    not true: icons, link checks, offline copies, reader extraction, feeds and
    transcripts all reach the network without any AI provider configured.
    """
    return (
        "Your bookmarks are stored on this machine. "
        "Some features fetch from the web when you use them."
    )


@dataclass(frozen=True)
class EgressPolicy:
    max_redirects: int = 5
    max_bytes: int = 25_000_000
    request_timeout_seconds: float = 15.0
    total_timeout_seconds: float = 120.0


class BoundedEgressClient:
    """Requests-compatible client enforcing one public-network policy."""

    exceptions = _requests.exceptions
    _SENSITIVE_REDIRECT_HEADERS = frozenset(
        {"authorization", "proxy-authorization", "cookie"}
    )

    def __init__(self, policy: EgressPolicy | None = None, *, session=None):
        self.policy = policy or EgressPolicy()
        self.session = session or _requests.Session()
        self.session.trust_env = False
        adapter = _PinnedDNSAdapter(pool_connections=10, pool_maxsize=20, max_retries=0)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    @staticmethod
    def _bounded_timeout(value, remaining: float, policy_limit: float):
        limit = max(0.1, min(float(remaining), float(policy_limit)))
        if isinstance(value, tuple):
            return tuple(max(0.1, min(float(part), limit)) for part in value)
        if value is None:
            return limit
        return max(0.1, min(float(value), limit))

    @staticmethod
    def _body_pieces(response):
        """Yield the body as it arrives, at most one socket read per piece.

        ``iter_content`` asks urllib3 for 64 KiB at a time, and that read
        blocks until 64 KiB has come in. A server sending a byte every few
        seconds never trips the per-read timeout, so the total deadline went
        unchecked. ``read1`` returns whatever one read brought.
        """
        raw = getattr(response, "raw", None)
        if not isinstance(raw, _RawHTTPResponse):
            yield from response.iter_content(chunk_size=65_536)
            return
        # The same translation iter_content does, so callers keep catching
        # requests exceptions.
        try:
            while True:
                piece = raw.read1(65_536, decode_content=True)
                if not piece:
                    return
                yield piece
        except _urllib3_errors.ProtocolError as exc:
            raise _requests.exceptions.ChunkedEncodingError(exc) from exc
        except _urllib3_errors.DecodeError as exc:
            raise _requests.exceptions.ContentDecodingError(exc) from exc
        except _urllib3_errors.ReadTimeoutError as exc:
            raise _requests.exceptions.ConnectionError(exc) from exc
        except _urllib3_errors.SSLError as exc:
            raise _requests.exceptions.SSLError(exc) from exc

    @classmethod
    def _read_bounded(cls, response, max_bytes: int, deadline: float | None = None) -> bytes:
        chunks = bytearray()
        for chunk in cls._body_pieces(response):
            if chunk:
                chunks.extend(chunk)
            if len(chunks) > max_bytes:
                raise EgressResponseTooLarge(
                    f"Response exceeded the {max_bytes}-byte egress ceiling"
                )
            if deadline is not None and time.monotonic() > deadline:
                raise _requests.Timeout("Outbound response exceeded its total deadline")
        return bytes(chunks)

    @staticmethod
    def _origin(url: str) -> tuple[str, str, int | None]:
        """Return the RFC 9110 protection-space origin for a URL."""
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        default_port = 443 if scheme == "https" else 80 if scheme == "http" else None
        return scheme, (parsed.hostname or "").lower(), parsed.port or default_port

    @classmethod
    def _strip_cross_origin_credentials(cls, headers: dict, source: str, target: str) -> None:
        """Remove caller credentials whenever a redirect leaves its origin."""
        if cls._origin(source) == cls._origin(target):
            return
        for name in list(headers):
            if str(name).lower() in cls._SENSITIVE_REDIRECT_HEADERS:
                headers.pop(name, None)

    def request(self, method: str, url: str, **kwargs):
        allow_redirects = bool(kwargs.pop("allow_redirects", method.upper() != "HEAD"))
        caller_stream = bool(kwargs.pop("stream", False))
        max_bytes = int(kwargs.pop("max_bytes", self.policy.max_bytes))
        timeout = kwargs.pop("timeout", None)
        deadline = time.monotonic() + self.policy.total_timeout_seconds
        current_url = str(url)
        current_method = method.upper()
        headers = dict(kwargs.pop("headers", {}) or {})

        for redirect_count in range(self.policy.max_redirects + 1):
            allowed, reason = URLUtilities.check_safe_url(current_url)
            if not allowed:
                log.warning("Blocked outbound request to %s: %s", current_url, reason)
                raise EgressPolicyError(f"Blocked outbound request to {current_url}: {reason}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _requests.Timeout("Outbound request exceeded its total deadline")
            response = self.session.request(
                current_method,
                current_url,
                headers=headers,
                timeout=self._bounded_timeout(
                    timeout, remaining, self.policy.request_timeout_seconds,
                ),
                allow_redirects=False,
                stream=True,
                **kwargs,
            )
            try:
                declared = int(response.headers.get("content-length", 0) or 0)
            except (TypeError, ValueError):
                declared = 0
            if declared > max_bytes:
                response.close()
                raise EgressResponseTooLarge(
                    f"Response declared {declared} bytes; limit is {max_bytes}"
                )

            if response.status_code not in (301, 302, 303, 307, 308) or not allow_redirects:
                response.url = current_url
                if not caller_stream and current_method != "HEAD":
                    try:
                        response._content = self._read_bounded(response, max_bytes, deadline)
                        response._content_consumed = True
                    except Exception:
                        response.close()
                        raise
                    response.close()
                return response

            location = response.headers.get("Location", "")
            response.close()
            if not location:
                raise EgressPolicyError("Redirect response omitted the Location header")
            if redirect_count >= self.policy.max_redirects:
                raise _requests.TooManyRedirects(
                    f"Exceeded {self.policy.max_redirects} validated redirects"
                )
            next_url = urljoin(current_url, location)
            self._strip_cross_origin_credentials(headers, current_url, next_url)
            if response.status_code == 303 or (
                response.status_code in (301, 302) and current_method == "POST"
            ):
                current_method = "GET"
                kwargs.pop("data", None)
                kwargs.pop("json", None)
            current_url = next_url

        raise _requests.TooManyRedirects("Validated redirect limit exceeded")

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs):
        return self.request("HEAD", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)


public_egress = BoundedEgressClient()
# A Wayback save answers only once the capture is done, often after a minute or more.
wayback_egress = BoundedEgressClient(EgressPolicy(
    max_bytes=5_000_000, request_timeout_seconds=150.0, total_timeout_seconds=180.0,
))
