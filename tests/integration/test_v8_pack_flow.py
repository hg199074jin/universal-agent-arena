"""V8 / S20-S21: the real Web pack flow — preview, confirm, list, and a run
that actually consumes the imported pack hash.

The import goes through the HTTP API (not the loader directly), the run is
created through the Web API with that pack selected, and the frozen manifest
must cite the SAME hash the preview reported. A pack modified after
registration is refused instead of being silently used.
"""
import base64
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import wait_run
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
TASK = "# Task\nReconcile the seeded ledger.\n"


class WebPackImportFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        # Keep the worker alive long enough to observe the injected pack (the
        # runner removes workspaces when the run finalizes).
        os.environ["FAKE_CLAUDE_SLEEP_SECONDS"] = "3"
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_SLEEP_SECONDS", None)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.md").write_text("# Ledger\nSeeded anomaly: 165.00.\n")
        config = default_config()
        config.strategy = "race"
        config.workspace_root = str((self.root / "workspaces").resolve())
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "config.json"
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

    # -- HTTP helpers ------------------------------------------------------ #
    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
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
        return response.status, (json.loads(raw.decode()) if raw else {})

    def login(self):
        status, _ = self.request("POST", "/api/v1/session/exchange", {
            "code": self.server.app.sessions.issue_code(), "landing_path": "/",
        })
        self.assertEqual(status, 200)
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    @staticmethod
    def pack_payload(*, pack_id="p-flow", task="run the synthetic task") -> str:
        doc = {
            "id": pack_id, "version": "1.0.0", "min_core_version": "1.5.0",
            "workspace_type": "Document", "roles": ["worker"], "rubric": "seeded rubric",
            "evidence_rules": "numeric anchors", "assertions": ["amounts tie"],
        }
        return base64.b64encode(json.dumps({
            "pack.yaml": json.dumps(doc),
            "task-template.md": "# Pack task\n",
            "worker-instructions.md": "Do the synthetic task.\n",
            "fixtures/typical/ledger.md": task,
        }).encode()).decode()

    def import_pack_via_web(self, *, pack_id="p-flow") -> dict:
        encoded = self.pack_payload(pack_id=pack_id)
        status, preview = self.request("POST", "/api/v1/packs", {
            "mode": "preview", "pack_id": pack_id, "version": "1.0.0",
            "source_ref": "web-fixture", "authorization_ref": "operator-audit-1",
            "pack_bytes_base64": encoded,
        })
        self.assertEqual(status, 200, preview)
        status, imported = self.request("POST", "/api/v1/packs", {
            "mode": "confirm", "confirm_token": preview["confirm_token"],
            "pack_bytes_base64": encoded, "idempotency_key": f"idem-{pack_id}",
        })
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported["pack_hash"], preview["pack_hash"])
        return {"encoded": encoded, "preview": preview, "confirm": imported}

    # -- tests ------------------------------------------------------------- #
    def test_the_imported_pack_is_frozen_into_a_real_run(self):
        self.login()
        imported = self.import_pack_via_web()
        pack_ref = "p-flow@1.0.0"

        status, plan = self.request("POST", "/api/v1/plans", {
            "task_text": TASK, "input_handle": self.input_handle,
            "config_ref": self.config_handle, "workspace_type": "Document",
            "strategy": "race", "pack_ref": pack_ref,
        })
        self.assertEqual(status, 201, plan)
        plan_doc = json.loads(
            (self.root / "plans" / f"{plan['plan_hash']}.json").read_text()
        )
        self.assertEqual(plan_doc["pack_hash"], imported["preview"]["pack_hash"])

        status, run = self.request("POST", "/api/v1/runs", {
            "task_text": TASK, "input_handle": self.input_handle,
            "config_ref": self.config_handle, "workspace_type": "Document",
            "strategy": "race", "pack_ref": pack_ref,
            "plan_hash": plan["plan_hash"], "create_key": "v8-pack-run",
        })
        self.assertEqual(status, 201, run)
        run_id = run["run_id"]

        manifest_path = self.root / "runs" / run_id / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        # The run froze the EXACT pack the preview/confirm produced.
        self.assertEqual(manifest["pack"]["pack_id"], "p-flow")
        self.assertEqual(manifest["pack"]["pack_hash"], imported["preview"]["pack_hash"])
        self.assertEqual(manifest["pack"]["source"], "runtime")
        self.assertEqual(manifest["execution_plan"]["pack_hash"], imported["preview"]["pack_hash"])

        # Worker inputs were actually injected (pack.yaml/oracle stay sealed).
        pack_dirs = []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            candidates = [path for path in (self.root / "workspaces").rglob("pack") if path.is_dir()]
            candidates += [path for path in (self.root / "runs" / run_id).rglob("pack") if path.is_dir()]
            pack_dirs = [path for path in candidates if path.is_dir()]
            if pack_dirs:
                break
            time.sleep(0.1)
        self.assertTrue(pack_dirs, "no workspace received the pack")
        injected = sorted(p.name for p in pack_dirs[0].iterdir())
        self.assertIn("RUBRIC.md", injected)
        self.assertIn("task-template.md", injected)
        self.assertNotIn("pack.yaml", injected)

        status = wait_run(self.root, run_id, timeout=120)
        # The pack run is a normal race run: workers finish, the judge packet
        # is built, and the run waits for a judge (freeze is a separate step).
        self.assertIn(status["authoritative_state"],
                      {"JUDGING", "AWAITING_JUDGE", "VERDICT_FROZEN", "COMPLETED"})
        worker_result = json.loads(
            (self.root / "runs" / run_id / "workers" / "claude"
             / "snapshot" / "result.json").read_text()
        )
        self.assertEqual(worker_result["summary"], "fake complete")

        # The run is listed through the same registry-verified source.
        status, packs = self.request("GET", "/api/v1/packs")
        row = next(p for p in packs["packs"] if p["pack_id"] == "p-flow")
        self.assertTrue(row["verified"])

    def test_a_pack_modified_after_registration_is_refused(self):
        self.login()
        self.import_pack_via_web()
        target = self.root / "packs" / "p-flow" / "1.0.0" / "task-template.md"
        target.write_text("# tampered\n")

        status, body = self.request("POST", "/api/v1/plans", {
            "task_text": TASK, "input_handle": self.input_handle,
            "config_ref": self.config_handle, "workspace_type": "Document",
            "strategy": "race", "pack_ref": "p-flow@1.0.0",
        })
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error_code"], "PACK_NOT_FOUND")
        self.assertIn("changed on disk", body["message"])

        status, packs = self.request("GET", "/api/v1/packs")
        row = next(p for p in packs["packs"] if p["pack_id"] == "p-flow")
        self.assertFalse(row["verified"])


if __name__ == "__main__":
    unittest.main()
