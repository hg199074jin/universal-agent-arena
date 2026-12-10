"""BA06/BA-T12 (automated parts): evidence/verify/deliver/decisions web contract."""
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


class EvidenceApiTests(unittest.TestCase):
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
        (self.root / "task.md").write_text("# Task\nReturn the required JSON.\n")
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None, *, csrf=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if csrf and self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        result_headers = dict(response.getheaders())
        connection.close()
        self.last_headers = result_headers
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def test_evidence_verify_deliver_decisions_flow(self):
        self._exchange()
        run_id = self._create_run()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        self.assertEqual(status_body.get("state"), "AWAITING_JUDGE")
        def _version():
            _, meta = self.request("GET", f"/api/v1/runs/{run_id}")
            return meta.get("version")

        version = _version()

        status, evidence = self.request("GET", f"/api/v1/runs/{run_id}/evidence")
        self.assertEqual(status, 200)
        self.assertIn("items", evidence)
        self.assertFalse(evidence.get("legacy_unverified"))
        anchor_id = evidence["items"][0]["anchor_id"]

        status, verify = self.request(
            "POST",
            f"/api/v1/runs/{run_id}/verify",
            {"expected_version": _version(), "anchor_id": anchor_id, "excerpt": "Payment due within 30 days."},
        )
        self.assertEqual(status, 200)
        self.assertTrue(verify["results"])

        status, unknown = self.request(
            "POST", f"/api/v1/runs/{run_id}/verify",
            {"expected_version": _version(), "anchor_id": "A" + "0" * 16},
        )
        self.assertEqual(status, 404)
        self.assertEqual(unknown["error_code"], "UNKNOWN_REF")

        status, preview = self.request("GET", f"/api/v1/artifacts/{evidence['items'][0]['file_id']}/preview")
        self.assertEqual(status, 200)

        judge_dir = self.root / "runs" / run_id / "judge"
        judge_dir.mkdir(parents=True, exist_ok=True)
        (judge_dir / "verdict.md").write_text("# Verdict\n")
        (judge_dir / "scorecard.json").write_text(json.dumps({"winner_slot": "A", "accuracy": 90}))

        status, plan = self.request(
            "POST", f"/api/v1/runs/{run_id}/deliver", {"expected_version": _version(), "key": "k", "mode": "plan"}
        )
        self.assertEqual(status, 200)
        self.assertNotIn("version", plan)
        status, executed = self.request(
            "POST",
            f"/api/v1/runs/{run_id}/deliver",
            {"expected_version": _version(), "key": "k", "mode": "execute", "delivery_strategy": "winner"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(executed["state"], "READY")
        self.assertIn("version", executed)

        status, decision = self.request(
            "POST",
            f"/api/v1/runs/{run_id}/decisions",
            {"expected_version": _version(), "key": "k", "claim_id": "c1", "decision_type": "accept", "reason": "ok"},
        )
        self.assertEqual(status, 201)
        status, amended = self.request(
            "POST",
            f"/api/v1/runs/{run_id}/decisions",
            {"expected_version": _version(), "key": "k-amend", "claim_id": "c1", "decision_type": "amend", "reason": "adjusted", "base_version": 1},
        )
        self.assertEqual(status, 201)
        status, conflict = self.request(
            "POST",
            f"/api/v1/runs/{run_id}/decisions",
            {"expected_version": _version(), "key": "k-stale", "claim_id": "c1", "decision_type": "amend", "reason": "x", "base_version": 1},
        )
        self.assertEqual(status, 409)
        self.assertEqual(conflict["error_code"], "BASE_SUPERSEDED")

    def test_legacy_run_reports_unverified(self):
        self._exchange()
        run_id = self._create_run()
        evidence_dir = self.root / "runs" / run_id / "evidence"
        if evidence_dir.exists():
            import shutil

            shutil.rmtree(evidence_dir)
        status, payload = self.request("GET", f"/api/v1/runs/{run_id}/evidence")
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("legacy_unverified"))
        self.assertEqual(payload["items"], [])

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

    def _exchange(self):
        status, body = self.request(
            "POST", "/api/v1/session/exchange", {"code": self._mint_code(), "landing_path": "/"}
        )
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _mint_code(self):
        return self.server.app.sessions.issue_code()
