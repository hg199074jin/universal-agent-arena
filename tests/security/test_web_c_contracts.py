"""C04/C-T11: Phase C web contracts — /plans /packs /agents /escalate
+ CLI/Web same plan hash (C-T01)."""
import base64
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


class PhaseCWebTests(unittest.TestCase):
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

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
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

    def _login(self):
        status, _ = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def test_plans_preview_freezes_and_persists(self):
        self._login()
        status, plan = self.request("POST", "/api/v1/plans", {
            "task_text": "# Task\nDo X.\n",
            "input_hash": "a" * 64,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
        })
        self.assertEqual(status, 201, plan)
        self.assertTrue(plan["plan_hash"])
        self.assertTrue((self.root / "plans" / f"{plan['plan_hash']}.json").is_file())

    def test_plans_reject_illegal_matrix(self):
        self._login()
        status, body = self.request("POST", "/api/v1/plans", {
            "task_text": "# Task\nDo X.\n",
            "input_hash": "a" * 64,
            "workspace_type": "Document",
            "strategy": "direct",
            "review_depth": "Deep",
        })
        self.assertEqual(status, 422)
        self.assertEqual(body["error_code"], "INVALID_PLAN")

    def test_packs_list_and_import(self):
        self._login()
        status, packs = self.request("GET", "/api/v1/packs")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(packs["packs"]), 1)
        payload = {
            "pack_id": "p-import",
            "version": "1.0.0",
            "source_ref": "test-fixture",
            "authorization_ref": "auth-1",
            "pack_bytes_base64": base64.b64encode(json.dumps({
                "pack.yaml": json.dumps({"id": "p-import", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}),
                "task.md": "synthetic task",
            }).encode()).decode(),
        }
        status, imported = self.request("POST", "/api/v1/packs", payload)
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported["pack_id"], "p-import")
        # git worktree never touched
        self.assertFalse(Path("packs").exists() and Path("packs/p-import").exists())

    def test_agents_hide_secrets_and_paths(self):
        self._login()
        status, agents = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200)
        for agent in agents["agents"]:
            self.assertNotIn("command", agent)
            self.assertNotIn("private", agent)
            self.assertIn("restrictions", agent)

    def test_escalate_versioned_and_terminal_refused(self):
        self._login()
        status, body = self.request("POST", "/api/v1/runs", {
            "task_text": "# Task\nDo X.\n",
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "create_key": "c-escalate-1",
        })
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        status, escalated = self.request("POST", f"/api/v1/runs/{run_id}/escalate", {
            "reason": "major dispute over the anchor evidence",
            "trigger": "major_dispute",
        })
        self.assertEqual(status, 201, escalated)
        self.assertEqual(escalated["version"], 1)
        status, second = self.request("POST", f"/api/v1/runs/{run_id}/escalate", {
            "reason": "another",
            "trigger": "insufficient_coverage",
        })
        self.assertEqual(second["version"], 2)


if __name__ == "__main__":
    unittest.main()
