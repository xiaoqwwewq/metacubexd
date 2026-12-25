# -*- coding: utf-8 -*-
"""HTTP-level tests for web.py.

These spin up the real ThreadingHTTPServer on 127.0.0.1 with a stub engine so the
access guard, Host check, CORS echo and secret-export gate are covered without
needing a router or mihomo.
"""

import http.client
import json
import os
import socket
import tempfile
import threading
import unittest
from types import SimpleNamespace

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import access as access_mod
from agent.config import DEFAULT_CONFIG, deep_merge
from agent.web import make_server


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class StubEngine:
    """Minimal engine surface used by the endpoints under test."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.lock = threading.RLock()
        data = deep_merge(
            DEFAULT_CONFIG,
            {
                "telegram": {"token": "tg-secret-token", "chat_id": "1"},
                "mihomo": {"secret": "mihomo-secret"},
                "cloudflare": {
                    "accounts": [
                        {
                            "name": "cf456",
                            "account_id": "acc-1",
                            "api_token": "cf-secret-token",
                            "providers": ["cf456"],
                        }
                    ]
                },
            },
        )
        self.cfg = SimpleNamespace(data=data)
        self.proxies = {}
        self.providers = {}

    def status(self):
        return {"mode": "off", "mihomo_ok": True}

    def group_summary(self):
        return []


class WebAccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        static = os.path.join(cls.tmp, "static")
        os.makedirs(static, exist_ok=True)
        with open(os.path.join(static, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html>stub</html>")
        cls.static_dir = static
        cls.engine = StubEngine(os.path.join(cls.tmp, "data"))
        cls.port = _free_port()
        cls.httpd = make_server(
            cls.engine, static, listen="127.0.0.1", port=cls.port
        )
        cls.thread = threading.Thread(
            target=cls.httpd.serve_forever, name="test-http", daemon=True
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    # ---- helpers ------------------------------------------------------
    def request(self, method, path, host="127.0.0.1", origin=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host)
            if origin:
                conn.putheader("Origin", origin)
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(payload)))
            conn.endheaders(payload)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def json_body(self, raw):
        return json.loads(raw.decode("utf-8"))

    def with_access(self, **patch):
        access = self.engine.cfg.data["router"]["access"]
        original = dict(access)
        access.update(patch)

        def restore():
            access.clear()
            access.update(original)

        return restore

    # ---- tests -------------------------------------------------------
    def test_health_reports_loopback_access(self):
        status, _, raw = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        data = self.json_body(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["access"]["source"], "127.0.0.1")
        self.assertTrue(data["access"]["loopback"])
        self.assertTrue(data["access"]["secret_export"])
        self.assertFalse(data["access"]["allow_public"])

    def test_public_host_is_rejected(self):
        status, _, raw = self.request("GET", "/api/health", host="evil.example.com")
        self.assertEqual(status, 403)
        self.assertIn("Host", self.json_body(raw)["error"])

    def test_unknown_path_returns_404(self):
        status, _, _ = self.request("GET", "/api/does-not-exist")
        self.assertEqual(status, 404)

    def test_static_index_served(self):
        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn(b"stub", raw)

    def test_sanitized_export_hides_secrets(self):
        status, _, raw = self.request(
            "GET", "/api/config/export?include_secrets=0"
        )
        self.assertEqual(status, 200)
        cfg = self.json_body(raw)["config"]
        self.assertEqual(cfg["telegram"]["token"], "")
        self.assertEqual(cfg["mihomo"]["secret"], "")
        self.assertEqual(cfg["cloudflare"]["accounts"][0]["api_token"], "")

    def test_secret_export_allowed_on_loopback(self):
        status, _, raw = self.request(
            "GET", "/api/config/export?include_secrets=1"
        )
        self.assertEqual(status, 200)
        data = self.json_body(raw)
        self.assertTrue(data["include_secrets"])
        self.assertEqual(data["config"]["telegram"]["token"], "tg-secret-token")
        self.assertEqual(
            data["config"]["cloudflare"]["accounts"][0]["api_token"],
            "cf-secret-token",
        )

    def test_secret_export_blocked_for_non_loopback(self):
        # A LAN client is simulated by disallowing loopback: the source is still
        # 127.0.0.1, so the guard rejects it before the export handler runs.
        restore = self.with_access(allow_loopback=False)
        try:
            status, _, raw = self.request(
                "GET", "/api/config/export?include_secrets=1"
            )
            self.assertEqual(status, 403)
            self.assertIn("本机", self.json_body(raw)["error"])
        finally:
            restore()

    def test_secret_export_policy_for_lan_source(self):
        restore = self.with_access(
            secret_export_local_only=True,
            allow_secret_export_private=False,
        )
        try:
            ok, reason = access_mod.secret_export_allowed(
                access_mod.parse_ip("10.10.10.5"),
                self.engine.cfg.data["router"]["access"],
            )
            self.assertFalse(ok)
            self.assertIn("本机", reason)
        finally:
            restore()

    def test_guard_rejects_when_loopback_disallowed(self):
        restore = self.with_access(allow_loopback=False)
        try:
            status, _, raw = self.request("GET", "/api/health")
            self.assertEqual(status, 403)
            self.assertIn("本机", self.json_body(raw)["error"])
        finally:
            restore()

    def test_cors_echoes_lan_origin_only(self):
        status, headers, _ = self.request(
            "GET", "/api/health", origin="http://10.10.10.1:9090"
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            headers.get("Access-Control-Allow-Origin"),
            "http://10.10.10.1:9090",
        )
        status, headers, _ = self.request(
            "GET", "/api/health", origin="https://evil.example.com"
        )
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_preflight_returns_204(self):
        status, headers, _ = self.request(
            "OPTIONS", "/api/health", origin="http://10.10.10.1:9090"
        )
        self.assertEqual(status, 204)
        self.assertIn("GET", headers.get("Access-Control-Allow-Methods", ""))

    def test_settings_rejects_invalid_access_network(self):
        status, _, raw = self.request(
            "POST",
            "/api/settings",
            body={"router": {"access": {"allow_networks": ["not-a-cidr"]}}},
        )
        self.assertEqual(status, 400)
        self.assertIn("网段", self.json_body(raw)["error"])

    def test_settings_rejects_enabling_public_access(self):
        status, _, raw = self.request(
            "POST", "/api/settings", body={"router": {"access": {"allow_public": True}}}
        )
        self.assertEqual(status, 400)
        self.assertIn("公网", self.json_body(raw)["error"])


if __name__ == "__main__":
    unittest.main()
