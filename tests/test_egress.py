"""Tests for bounded and DNS-pinned public HTTP egress."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from bookmark_organizer_pro.services.egress import (
    BoundedEgressClient,
    EgressPolicy,
    EgressPolicyError,
    EgressResponseTooLarge,
    _PinnedDNSAdapter,
)


class _Response:
    def __init__(self, status=200, body=b"ok", headers=None):
        self.status_code = status
        self.headers = headers or {"content-length": str(len(body))}
        self._body = body
        self.closed = False
        self.url = ""

    def iter_content(self, chunk_size=65_536):
        yield self._body

    def close(self):
        self.closed = True


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.trust_env = True

    def mount(self, *_args):
        return None

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class TestBoundedEgress(unittest.TestCase):
    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.resolve_public_addresses",
        return_value=(["203.0.113.10"], "allowed"),
    )
    def test_adapter_pins_validated_address_and_preserves_host(self, _resolve):
        ip, hostname, port, host = _PinnedDNSAdapter._target("https://example.com:8443/a")
        self.assertEqual((ip, hostname, port), ("203.0.113.10", "example.com", 8443))
        self.assertEqual(host, "example.com:8443")

    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.check_safe_url",
        return_value=(True, "allowed"),
    )
    def test_validates_redirects_and_strips_cross_host_authorization(self, _safe):
        session = _Session([
            _Response(302, headers={"Location": "https://other.example/final"}),
            _Response(200, body=b"done"),
        ])
        client = BoundedEgressClient(EgressPolicy(max_redirects=2), session=session)
        response = client.get(
            "https://example.com/start",
            headers={"Authorization": "Bearer secret"},
        )
        self.assertEqual(response._content, b"done")
        self.assertNotIn("Authorization", session.calls[1][2]["headers"])
        self.assertTrue(all(call[2]["allow_redirects"] is False for call in session.calls))

    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.check_safe_url",
        return_value=(True, "allowed"),
    )
    def test_redirect_credentials_follow_scheme_host_and_effective_port_origin(self, _safe):
        cases = (
            ("https://example.com/start", "/final", True),
            ("https://EXAMPLE.com:443/start", "https://example.com/final", True),
            ("https://example.com/start", "https://example.com:8443/final", False),
            ("http://example.com/start", "https://example.com/final", False),
            ("https://example.com/start", "http://example.com/final", False),
            ("https://example.com/start", "https://other.example/final", False),
        )
        supplied = {
            "authorization": "Bearer lowercase-secret",
            "COOKIE": "session=secret",
            "Proxy-Authorization": "Basic proxy-secret",
            "X-Trace": "keep-me",
        }

        for source, location, same_origin in cases:
            with self.subTest(source=source, location=location):
                session = _Session([
                    _Response(302, headers={"Location": location}),
                    _Response(200, body=b"done"),
                ])
                client = BoundedEgressClient(EgressPolicy(max_redirects=2), session=session)
                client.get(source, headers=supplied)
                redirected_headers = session.calls[1][2]["headers"]

                self.assertEqual(redirected_headers["X-Trace"], "keep-me")
                for name in ("authorization", "COOKIE", "Proxy-Authorization"):
                    if same_origin:
                        self.assertIn(name, redirected_headers)
                    else:
                        self.assertNotIn(name, redirected_headers)

    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.check_safe_url",
        return_value=(True, "allowed"),
    )
    def test_rejects_declared_and_streamed_oversized_responses(self, _safe):
        declared = BoundedEgressClient(
            EgressPolicy(max_bytes=4),
            session=_Session([_Response(headers={"content-length": "5"})]),
        )
        with self.assertRaises(EgressResponseTooLarge):
            declared.get("https://example.com")

        streamed = BoundedEgressClient(
            EgressPolicy(max_bytes=4),
            session=_Session([_Response(body=b"12345", headers={})]),
        )
        with self.assertRaises(EgressResponseTooLarge):
            streamed.get("https://example.com")

    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.resolve_public_addresses",
        return_value=(["127.0.0.1"], "allowed"),
    )
    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.check_safe_url",
        return_value=(True, "allowed"),
    )
    def test_slow_drip_body_is_cut_at_the_total_deadline(self, _safe, _resolve):
        import http.server
        import threading
        import time

        import requests

        stop = threading.Event()

        class Drip(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "400")
                self.end_headers()
                try:
                    # Each byte lands well inside the read timeout, so only the
                    # total deadline can end this.
                    for _byte in range(400):
                        if stop.is_set():
                            return
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.02)
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Drip)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            client = BoundedEgressClient(
                EgressPolicy(total_timeout_seconds=0.6, request_timeout_seconds=5.0),
            )
            started = time.monotonic()
            with self.assertRaises(requests.Timeout):
                client.get(f"http://example.test:{server.server_port}/drip")
            self.assertLess(time.monotonic() - started, 4.0)
        finally:
            stop.set()
            server.shutdown()
            server.server_close()

    @patch(
        "bookmark_organizer_pro.services.egress.URLUtilities.check_safe_url",
        return_value=(False, "blocked network address"),
    )
    def test_blocks_before_transport(self, _safe):
        session = _Session([])
        client = BoundedEgressClient(session=session)
        with self.assertRaises(EgressPolicyError):
            client.get("http://127.0.0.1")
        self.assertEqual(session.calls, [])


class TestLibrariesStayQuiet(unittest.TestCase):
    """Bundled libraries report usage and check for updates unless told not to."""

    SWITCHES = {
        "ORT_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "FASTMCP_CHECK_FOR_UPDATES": "off",
    }

    def test_every_entry_point_sets_the_switches_before_an_ai_library_loads(self):
        root = Path(__file__).resolve().parents[1]
        probe = (
            "import importlib, json, os, sys\n"
            "importlib.import_module(sys.argv[1])\n"
            "loaded = {'fastembed', 'fastmcp', 'huggingface_hub', 'onnxruntime'} & set(sys.modules)\n"
            "print(json.dumps([{name: os.environ.get(name) for name in sys.argv[2:]}, sorted(loaded)]))\n"
        )
        environment = {
            **os.environ,
            "PYTHONPATH": str(root),
            "ORT_DISABLE_TELEMETRY": "0",
            "HF_HUB_DISABLE_TELEMETRY": "0",
            "FASTMCP_CHECK_FOR_UPDATES": "stable",
        }
        for entry_point in ("main", "bookmark_organizer_pro.cli", "bookmark_organizer_pro.mcp_server"):
            with self.subTest(entry_point=entry_point):
                result = subprocess.run(
                    [sys.executable, "-c", probe, entry_point, *self.SWITCHES],
                    cwd=root, env=environment, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=240, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                switches, loaded = json.loads(result.stdout.splitlines()[-1])
                self.assertEqual(switches, self.SWITCHES)
                self.assertEqual(loaded, [])


if __name__ == "__main__":
    unittest.main()
