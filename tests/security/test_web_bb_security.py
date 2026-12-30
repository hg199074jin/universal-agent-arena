"""BB03 security negatives: every B-b endpoint refuses missing session (401),
wrong Origin (403 ORIGIN_DENIED), bad CSRF (403 CSRF_DENIED) and cross-session
run access (403 RUN_UNAUTHORIZED) — for /review, /exports, /apply, /verify,
/deliver. Round-3 P1-3 closure.
"""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class BbEndpointSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nPayment due within 30 days.\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    # Explicit header control: no implicit cookie/csrf/origin injection.
    def raw(self, method, path, body=None, *, cookie=None, csrf=None, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _login(self):
        """A fresh session: returns (cookie, csrf)."""
        code = self.server.app.sessions.issue_code()
        status, _ = self.raw("POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"}, origin=self.base)
        self.assertEqual(status, 200)
        cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        self.assertTrue(cookie, "exchange must set a session cookie")
        _, session = self.raw("GET", "/api/v1/session", cookie=cookie)
        return cookie, session["csrf_token"]

    def _create_run(self, cookie, csrf, key):
        status, body = self.raw(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": key,
            },
            cookie=cookie,
            csrf=csrf,
            origin=self.base,
        )
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def test_review_without_session_is_401(self):
        status, body = self.raw("GET", "/api/v1/runs/any-run/review")
        self.assertEqual(status, 401)
        self.assertEqual(body["error_code"], "NO_SESSION")

    def test_mutation_endpoints_without_session_are_401(self):
        for path, body in (
            ("/api/v1/runs/any-run/verify", {}),
            ("/api/v1/runs/any-run/deliver", {"mode": "preview"}),
            ("/api/v1/runs/any-run/exports", {"format": "pdf"}),
            ("/api/v1/runs/any-run/apply", {"mode": "preview"}),
            ("/api/v1/runs/any-run/decisions", {"claim_id": "c", "decision_type": "accept", "reason": "r", "base_version": 0}),
        ):
            status, payload = self.raw("POST", path, body, origin=self.base)
            self.assertEqual(status, 401, (path, payload))
            self.assertEqual(payload["error_code"], "NO_SESSION", path)

    def test_wrong_origin_is_403_on_every_mutation_endpoint(self):
        cookie, csrf = self._login()
        run_id = self._create_run(cookie, csrf, "sec-origin-1")
        for path, body in (
            (f"/api/v1/runs/{run_id}/verify", {}),
            (f"/api/v1/runs/{run_id}/deliver", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/exports", {"format": "pdf"}),
            (f"/api/v1/runs/{run_id}/apply", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/decisions", {"claim_id": "c", "decision_type": "accept", "reason": "r", "base_version": 0}),
        ):
            status, payload = self.raw("POST", path, body, cookie=cookie, csrf=csrf, origin="http://evil.example")
            self.assertEqual(status, 403, (path, payload))
            self.assertEqual(payload["error_code"], "ORIGIN_DENIED", path)

    def test_bad_csrf_is_403_on_every_mutation_endpoint(self):
        cookie, csrf = self._login()
        run_id = self._create_run(cookie, csrf, "sec-csrf-1")
        for path, body in (
            (f"/api/v1/runs/{run_id}/verify", {}),
            (f"/api/v1/runs/{run_id}/deliver", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/exports", {"format": "pdf"}),
            (f"/api/v1/runs/{run_id}/apply", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/decisions", {"claim_id": "c", "decision_type": "accept", "reason": "r", "base_version": 0}),
        ):
            status, payload = self.raw("POST", path, body, cookie=cookie, csrf="not-the-token", origin=self.base)
            self.assertEqual(status, 403, (path, payload))
            self.assertEqual(payload["error_code"], "CSRF_DENIED", path)
            status, payload = self.raw("POST", path, body, cookie=cookie, origin=self.base)
            self.assertEqual(status, 403, (path, payload))
            self.assertEqual(payload["error_code"], "CSRF_DENIED", path)

    def test_cross_session_run_access_is_403_on_every_endpoint(self):
        owner_cookie, owner_csrf = self._login()
        run_id = self._create_run(owner_cookie, owner_csrf, "sec-cross-1")
        other_cookie, other_csrf = self._login()
        status, payload = self.raw("GET", f"/api/v1/runs/{run_id}/review", cookie=other_cookie)
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error_code"], "RUN_UNAUTHORIZED")
        for path, body in (
            (f"/api/v1/runs/{run_id}/verify", {}),
            (f"/api/v1/runs/{run_id}/deliver", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/exports", {"format": "pdf"}),
            (f"/api/v1/runs/{run_id}/apply", {"mode": "preview"}),
            (f"/api/v1/runs/{run_id}/decisions", {"claim_id": "c", "decision_type": "accept", "reason": "r", "base_version": 0}),
        ):
            status, payload = self.raw("POST", path, body, cookie=other_cookie, csrf=other_csrf, origin=self.base)
            self.assertEqual(status, 403, (path, payload))
            self.assertEqual(payload["error_code"], "RUN_UNAUTHORIZED", path)


if __name__ == "__main__":
    unittest.main()


class ArtifactPreviewAuthTests(unittest.TestCase):
    """D2: GET /artifacts/{id}/preview is run-scoped — a second session must
    not read another session's run artifact by deterministic file id."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "secret.md").write_text("# SECRET\nvictim content\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def raw(self, method, path, body=None, *, cookie=None, csrf=None, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _login(self):
        code = self.server.app.sessions.issue_code()
        status, _ = self.raw("POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"}, origin=self.base)
        self.assertEqual(status, 200)
        cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.raw("GET", "/api/v1/session", cookie=cookie)
        return cookie, session["csrf_token"]

    def _create_run(self, cookie, csrf, key):
        status, body = self.raw(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": key,
            },
            cookie=cookie,
            csrf=csrf,
            origin=self.base,
        )
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def test_second_session_cannot_preview_foreign_artifact(self):
        owner_cookie, owner_csrf = self._login()
        run_id = self._create_run(owner_cookie, owner_csrf, "artifact-owner-1")
        other_cookie, other_csrf = self._login()
        # Deterministic file id for secret.md (F + sha256[:16]).
        import hashlib

        artifact_id = "F" + hashlib.sha256("secret.md".encode()).hexdigest()[:16]
        status, payload = self.raw("GET", f"/api/v1/artifacts/{artifact_id}/preview", cookie=other_cookie)
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error_code"], "RUN_UNAUTHORIZED")


if __name__ == "__main__":
    unittest.main()
