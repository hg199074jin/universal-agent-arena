"""BB03/BB-T09/T10: review projection API + exports + apply web contract."""
import http.client
import json
import unittest
import tempfile
import threading
import time
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class DeepReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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
        self.cookie = None
        self.csrf = None
        self.last_headers = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _exchange(self):
        status, body = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _create_run(self, key="create-1"):
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": key,
            },
        )
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def test_review_projection_and_exports(self):
        self._exchange()
        run_id = self._create_run()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        status, review = self.request("GET", f"/api/v1/runs/{run_id}/review")
        self.assertEqual(status, 200)
        for key in ("disputes", "arbitration_versions", "judge_reviews", "pending"):
            self.assertIn(key, review)

    def test_exports_returns_202_for_existing_delivery(self):
        self._exchange()
        run_id = self._create_run()
        run_dir = self.root / "runs" / run_id
        delivery_dir = run_dir / "deliveries" / run_id
        delivery_dir.mkdir(parents=True)
        (delivery_dir / "v1.json").write_text(json.dumps({"delivery_id": run_id, "version": 1, "claims": [{"claim_id": "c1", "status": "included"}]}))
        _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
        status, exported = self.request("POST", f"/api/v1/runs/{run_id}/exports", {"expected_version": status_body.get("version"), "key": "k", "format": "pdf"})
        self.assertEqual(status, 202)
        self.assertIn("sha256", exported)

    def test_apply_refuses_document_run(self):
        self._exchange()
        run_id = self._create_run()
        # Document runs: apply is Build-only and refuses honestly (P0-1).
        _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
        version = status_body.get("version")
        status, body = self.request("POST", f"/api/v1/runs/{run_id}/apply", {"expected_version": version, "key": "k", "mode": "plan"})
        self.assertEqual(status, 409)
        self.assertEqual(body["error_code"], "STATE_CONFLICT")

