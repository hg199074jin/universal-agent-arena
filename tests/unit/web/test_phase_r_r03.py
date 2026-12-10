"""Phase R / R03: Build Apply real plan + CLI-only enforcement (ADR-R03).

RED first: Web approve/apply were accepted with authorization; plan mode
fabricated plan_apply(repo, files=[], patches={}) — an empty fake of a real
change plan.
"""
import http.client
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class R03CliOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "repo"
        self.source.mkdir()
        self.source.joinpath("README.md").write_text("# Repo\n")
        # Build workspace type requires a real git repo.
        import subprocess

        subprocess.run(["git", "init", "-q", str(self.source)], check=True)
        subprocess.run(
            ["git", "-C", str(self.source), "add", "."], check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.source), "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "base"], check=True,
        )
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.last_headers = {}
        self.cookie = None
        self.csrf = None
        status, body = self.request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]
        self._create_build_run()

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

    def _create_build_run(self):
        status, body = self.request(
            "POST", "/api/v1/runs",
            {
                "task_text": "# Task\nFix the seeded defect.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Build",
                "create_key": "r03-build-1",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        # Wait for the runner subprocess to finish before patching the
        # compatibility view into a revealed terminal Build run.
        import time

        for _ in range(40):
            status, view = self.request("GET", f"/api/v1/runs/{run_id}")
            if view.get("state") in {"AWAITING_JUDGE", "FAILED", "CANCELLED"}:
                break
            time.sleep(0.5)
        run_dir = self.root / "runs" / run_id
        manifest_path = run_dir / "manifest.json"
        data = json.loads(manifest_path.read_text())
        data["workspace_type"] = "Build"
        data["run_state"] = "COMPLETED"
        data["state"] = "COMPLETED"
        data["blind_state"] = "REVEALED"
        manifest_path.write_text(json.dumps(data))
        self.run_id = run_id
        self.version = view.get("version", 0)

    def _run_apply(self, mode):
        return self.request(
            "POST", f"/api/v1/runs/{self.run_id}/apply",
            {"mode": mode, "plan_hash": "n" * 32, "expected_version": self.version},
        )

    def test_web_approve_and_apply_are_backend_rejected(self):
        # R-T13: an AUTHORIZED Web request must still be refused — the backend
        # rejects approve/apply (CLI-only), not just a hidden button.
        for mode in ("approve", "apply"):
            status, body = self._run_apply(mode)
            self.assertEqual(status, 403, f"{mode} accepted: {body}")
            self.assertEqual(body["error_code"], "CLI_ONLY")

    def test_plan_without_frozen_binding_refuses_fake(self):
        # R-T12: no fabricated empty plan — without a frozen winner diff the
        # Web surface cannot produce a real change plan.
        status, body = self._run_apply("plan")
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error_code"], "PLAN_NOT_FROZEN")

    def test_verify_stays_read_only_available(self):
        # Web verify reads frozen results only — still allowed once a plan
        # exists (it refuses honestly when nothing is stored).
        status, body = self._run_apply("verify")
        self.assertIn(status, {200, 409})


if __name__ == "__main__":
    unittest.main()
