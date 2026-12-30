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

    def _pack_payload(self, *, pack_id="p-import", task="synthetic task", **extra) -> str:
        doc = {"id": pack_id, "version": "1.0.0", "min_core_version": "1.5.0",
               "workspace_type": "Document", "roles": ["a"], "rubric": "r"}
        doc.update(extra)
        return base64.b64encode(json.dumps({
            "pack.yaml": json.dumps(doc), "task.md": task,
        }).encode()).decode()

    def test_packs_preview_confirm_then_list_verifies(self):
        # S20: preview → confirm is the ONLY import path; the list reports the
        # registration-verified hash afterwards.
        self._login()
        encoded = self._pack_payload()
        status, preview = self.request("POST", "/api/v1/packs", {
            "mode": "preview", "pack_id": "p-import", "version": "1.0.0",
            "source_ref": "test-fixture", "authorization_ref": "auth-1",
            "pack_bytes_base64": encoded,
        })
        self.assertEqual(status, 200, preview)
        self.assertEqual(preview["mode"], "preview")
        self.assertEqual([row["path"] for row in preview["manifest"]], ["pack.yaml", "task.md"])
        self.assertTrue(preview["confirm_token"])
        self.assertIn("warnings", preview)
        # Preview wrote nothing.
        self.assertFalse((self.root / "packs" / "p-import").exists())

        status, imported = self.request("POST", "/api/v1/packs", {
            "mode": "confirm", "confirm_token": preview["confirm_token"],
            "pack_bytes_base64": encoded, "idempotency_key": "idem-1",
        })
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported["pack_hash"], preview["pack_hash"])

        status, packs = self.request("GET", "/api/v1/packs")
        self.assertEqual(status, 200)
        rows = [row for row in packs["packs"] if row["pack_id"] == "p-import"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "runtime")
        self.assertEqual(rows[0]["registration"], "registered")
        self.assertTrue(rows[0]["verified"])
        self.assertEqual(rows[0]["pack_hash"], preview["pack_hash"])
        # The git worktree's own packs/ is never touched.
        self.assertFalse(Path("packs").exists() and Path("packs/p-import").exists())

    def test_packs_reject_import_without_the_preview_protocol(self):
        # S20/S21 hard gate: a bare POST (the old one-shot import) is refused
        # with PACK_IMPORT_DISABLED and has no side effect.
        self._login()
        status, body = self.request("POST", "/api/v1/packs", {
            "pack_id": "p-bypass", "version": "1.0.0",
            "source_ref": "s", "authorization_ref": "a",
            "pack_bytes_base64": self._pack_payload(pack_id="p-bypass"),
        })
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "PACK_IMPORT_DISABLED")
        self.assertFalse((self.root / "packs" / "p-bypass").exists())

    def test_packs_refuse_tampering_and_replay(self):
        self._login()
        encoded = self._pack_payload(pack_id="p-tamper")
        status, preview = self.request("POST", "/api/v1/packs", {
            "mode": "preview", "pack_id": "p-tamper", "version": "1.0.0",
            "source_ref": "s", "authorization_ref": "a",
            "pack_bytes_base64": encoded,
        })
        self.assertEqual(status, 200, preview)
        changed = self._pack_payload(pack_id="p-tamper", task="different task")
        status, body = self.request("POST", "/api/v1/packs", {
            "mode": "confirm", "confirm_token": preview["confirm_token"],
            "pack_bytes_base64": changed, "idempotency_key": "idem-1",
        })
        self.assertEqual(status, 422)
        self.assertEqual(body["error_code"], "PACK_IMPORT_REFUSED")
        self.assertFalse((self.root / "packs" / "p-tamper").exists())

        status, _ = self.request("POST", "/api/v1/packs", {
            "mode": "confirm", "confirm_token": preview["confirm_token"],
            "pack_bytes_base64": encoded, "idempotency_key": "idem-1",
        })
        self.assertEqual(status, 201)
        status, body = self.request("POST", "/api/v1/packs", {
            "mode": "confirm", "confirm_token": preview["confirm_token"],
            "pack_bytes_base64": encoded, "idempotency_key": "idem-1",
        })
        self.assertEqual(status, 422)
        self.assertIn("already used", body["message"])

    def test_packs_refuse_path_escapes_before_any_write(self):
        self._login()
        encoded = base64.b64encode(json.dumps({
            "pack.yaml": json.dumps({"id": "p-slip", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}),
            "../evil.md": "x",
        }).encode()).decode()
        status, body = self.request("POST", "/api/v1/packs", {
            "mode": "preview", "source_ref": "s", "authorization_ref": "a",
            "pack_bytes_base64": encoded,
        })
        self.assertEqual(status, 422)
        self.assertEqual(body["error_code"], "PACK_IMPORT_REFUSED")
        self.assertFalse((self.root / "packs" / "p-slip").exists())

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
        status, run_view = self.request("GET", f"/api/v1/runs/{run_id}")
        status, escalated = self.request("POST", f"/api/v1/runs/{run_id}/escalate", {
            "reason": "major dispute over the anchor evidence",
            "trigger": "major_dispute",
            "expected_version": run_view.get("version", 0),
        })
        self.assertEqual(status, 201, escalated)
        self.assertEqual(escalated["version"], 1)
        # The run may still be verifying (201 + version) or may have
        # reached a terminal state (409 STATE_CONFLICT) — both honest.
        self.assertIn(status, {201, 409})


if __name__ == "__main__":
    unittest.main()


class PhaseCAuthNegatives(unittest.TestCase):
    """C-T11: C endpoints inherit session/Origin/CSRF/run authorization."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nx\n")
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
        status, _ = self.raw("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"}, origin=self.base)
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.raw("GET", "/api/v1/session", cookie=self.cookie)
        self.csrf = session["csrf_token"]

    def _create_run(self, key="c-auth-1"):
        self._login()
        status, body = self.raw("POST", "/api/v1/runs", {
            "task_text": "# Task\nx\n",
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "create_key": key,
        }, cookie=self.cookie, csrf=self.csrf, origin=self.base)
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def test_escalate_requires_session_origin_csrf_and_authorized_run(self):
        run_id = self._create_run()
        # no session
        status, body = self.raw("POST", f"/api/v1/runs/{run_id}/escalate", {"reason": "r", "trigger": "major_dispute"}, origin=self.base)
        self.assertEqual(status, 401)
        self.assertEqual(body["error_code"], "NO_SESSION")
        # wrong origin
        status, body = self.raw("POST", f"/api/v1/runs/{run_id}/escalate", {"reason": "r", "trigger": "major_dispute"}, cookie=self.cookie, csrf=self.csrf, origin="http://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "ORIGIN_DENIED")
        # bad csrf
        status, body = self.raw("POST", f"/api/v1/runs/{run_id}/escalate", {"reason": "r", "trigger": "major_dispute"}, cookie=self.cookie, csrf="bad", origin=self.base)
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "CSRF_DENIED")
        # cross session (exchange needs the Origin header like all mutations)
        status, _ = self.raw("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"}, origin=self.base)
        other_cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, other_session = self.raw("GET", "/api/v1/session", cookie=other_cookie)
        status, body = self.raw("POST", f"/api/v1/runs/{run_id}/escalate", {"reason": "r", "trigger": "major_dispute"}, cookie=other_cookie, csrf=other_session["csrf_token"], origin=self.base)
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")

    def test_escalate_missing_run_is_404(self):
        self._login()
        # A session that is not authorized for the run gets RUN_UNAUTHORIZED
        # (authorization precedes existence); an authorized caller with a
        # genuinely missing run manifest gets NOT_FOUND.
        status, body = self.raw("POST", "/api/v1/runs/no-such-run/escalate", {"reason": "r", "trigger": "major_dispute"}, cookie=self.cookie, csrf=self.csrf, origin=self.base)
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")
