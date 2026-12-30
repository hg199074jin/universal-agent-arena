"""BA03/BA-T06/BA-T07: HTTP adapter fails closed; canary keys never leak.

Synthetic canary key injected via env (never reads real environments).
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from arena.adapters.base import build_workspace_env
from arena.adapters.http_api import (
    ExternalEgressUnauthorized,
    HttpApiAdapter,
    HttpApiConfig,
    HttpApiError,
)
from arena.config import config_from_dict, default_config

CANARY_KEY = "sk-canary-SYNTHETIC-not-a-real-key"
CANARY_ENDPOINT_ENV = "ARENA_TEST_CANARY_ENDPOINT"
CANARY_KEY_ENV = "ARENA_TEST_CANARY_KEY"


class CanaryHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        response = json.dumps({"choices": [{"message": {"content": "judged"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, *args):
        pass


class CanaryAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), CanaryHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        os.environ[CANARY_ENDPOINT_ENV] = f"http://127.0.0.1:{self.port}"
        os.environ[CANARY_KEY_ENV] = CANARY_KEY

    def tearDown(self):
        self.server.shutdown()
        os.environ.pop(CANARY_ENDPOINT_ENV, None)
        os.environ.pop(CANARY_KEY_ENV, None)
        self.tmp.cleanup()

    def _config(self, extra=None):
        data = {
            "http_api": {
                "endpoint_env": CANARY_ENDPOINT_ENV,
                "api_key_env": CANARY_KEY_ENV,
                "model": "synth-model",
                "provider": "openai",
                "timeout_seconds": 5,
                "max_output_bytes": 1024,
            }
        }
        if extra:
            data["http_api"].update(extra)
        return config_from_dict(data)

    def test_workspace_env_never_carries_canary_key(self):
        config = self._config()
        workspace = Path(self.tmp.name) / "ws"
        workspace.mkdir()
        env = build_workspace_env(config, workspace)
        values = "\n".join(f"{key}={value}" for key, value in env.items()).lower()
        self.assertNotIn(CANARY_KEY.lower(), values)
        self.assertNotIn(CANARY_ENDPOINT_ENV.lower(), values)

    def test_judge_request_reaches_endpoint_and_never_logs_secret(self):
        config = self._config()
        adapter = HttpApiAdapter(config)
        envelope = adapter.judge(messages=[{"role": "user", "content": "evaluate"}])
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertEqual(envelope.final_message, "judged")
        scope = Path(self.tmp.name)
        for path in scope.rglob("*"):
            if path.is_file():
                text = path.read_text(errors="replace").lower()
                self.assertNotIn(CANARY_KEY.lower(), text, f"leaked into {path}")

    def test_missing_credential_env_fails_closed(self):
        os.environ.pop(CANARY_KEY_ENV, None)
        adapter = HttpApiAdapter(self._config())
        with self.assertRaises(HttpApiError):
            adapter.judge(messages=[{"role": "user", "content": "evaluate"}])

    def test_external_endpoint_without_egress_authorization_is_unauthorized(self):
        config = self._config({"allow_external_egress": False})
        config.http_api["endpoint_env"] = CANARY_ENDPOINT_ENV
        # Force a non-loopback host by rewriting the endpoint env.
        os.environ[CANARY_ENDPOINT_ENV] = "https://api.example.test"
        with self.assertRaises(ExternalEgressUnauthorized):
            HttpApiAdapter(config)

    def test_external_plaintext_http_endpoint_is_refused_even_with_egress(self):
        # CR-007: credentials must never cross an unencrypted external hop.
        os.environ[CANARY_ENDPOINT_ENV] = "http://api.example.test"
        with self.assertRaises(HttpApiError) as ctx:
            HttpApiConfig.from_config(self._config({"allow_external_egress": True}))
        self.assertIn("must use https", str(ctx.exception))

    def test_loopback_http_endpoint_still_allowed(self):
        os.environ[CANARY_ENDPOINT_ENV] = f"http://localhost:{self.port}"
        config = HttpApiConfig.from_config(self._config())
        self.assertTrue(config.is_loopback_endpoint)

    def test_loopback_request_ignores_ambient_proxy_env(self):
        # CR-007: HTTP_PROXY/HTTPS_PROXY must be ignored for loopback targets —
        # a proxy would otherwise receive judge payloads and the auth header.
        # Port 1 on loopback has no listener: if the proxy env were honoured,
        # urllib would try to CONNECT through it and the request would fail.
        os.environ[CANARY_ENDPOINT_ENV] = f"http://127.0.0.1:{self.port}"
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
            os.environ[name] = "http://127.0.0.1:1"
        try:
            adapter = HttpApiAdapter(self._config())
            envelope = adapter.judge(messages=[{"role": "user", "content": "evaluate"}])
            self.assertEqual(envelope.status, "SUCCESS")
            self.assertEqual(envelope.final_message, "judged")
        finally:
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
                os.environ.pop(name, None)

    def test_no_egress_config_ignores_ambient_proxy_env(self):
        # Same guarantee for an external https endpoint when external egress
        # is authorized: the default (egress=false) opener pins direct
        # connections. Loopback mock proves the opener never consults a proxy.
        os.environ[CANARY_ENDPOINT_ENV] = f"http://127.0.0.1:{self.port}"
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:1"
        os.environ["https_proxy"] = "http://127.0.0.1:1"
        try:
            adapter = HttpApiAdapter(self._config({"allow_external_egress": False}))
            envelope = adapter.judge(messages=[{"role": "user", "content": "evaluate"}])
            self.assertEqual(envelope.status, "SUCCESS")
        finally:
            os.environ.pop("HTTPS_PROXY", None)
            os.environ.pop("https_proxy", None)

    def test_userinfo_endpoint_rejected(self):
        os.environ[CANARY_ENDPOINT_ENV] = "https://user:pass@api.example.test"
        with self.assertRaises(HttpApiError):
            HttpApiConfig.from_config(self._config())

    def test_worker_argv_is_refused(self):
        adapter = HttpApiAdapter(self._config())
        with self.assertRaises(HttpApiError):
            adapter.build_argv(Path(self.tmp.name), default_config(), "Document")


if __name__ == "__main__":
    unittest.main()
