"""V10/S24: Agent page shows requested/configured/observed as separate facts.

The effective config is read through resolve_config (repo-local here); observed
model/provider only comes from a real attempt's model_evidence in a run
manifest. No run evidence => configured_only, never "verified". Commands and
private paths never appear in the payload.
"""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.web.app import create_server


class AgentEffectiveConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        config_dir = self.root / "config"
        config_dir.mkdir()
        (config_dir / "agents.local.json").write_text(json.dumps({
            "agents": {
                "claude": {
                    "command": "/private/bin/alpha-agent",
                    "model": "alpha-requested",
                    "effort": "high",
                },
                "codex": {
                    "command": "/private/bin/beta-agent",
                    "model": "beta-requested",
                },
            },
            "model_expectations": {
                "claude": {"model": "alpha-expected"},
            },
        }))
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self.last_headers = {}
        self._login()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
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
        return response.status, json.loads(raw.decode()) if raw else {}

    def _login(self):
        status, _ = self.request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.assertEqual(status, 200)
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _run_with_evidence(self, name: str, evidence: dict, *, blind_state: str = "REVEALED"):
        run_dir = self.root / "runs" / name
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": name,
            "run_state": "JUDGING",
            "blind_state": blind_state,
            "model_evidence": evidence,
        }))

    def test_requested_configured_observed_are_separate_and_safe(self):
        self._run_with_evidence("run-alpha", {
            "claude": {
                "requested": {"model": "alpha-requested", "effort": "high", "source": "agent_config"},
                "configured": {
                    "expectation": {"model": "alpha-expected"},
                    "preflight": {"ok": True},
                    "source": "model_expectations",
                },
                "observed": {"model": "alpha-observed", "provider": "local", "source": "cli_envelope"},
            },
            "codex": {
                "requested": {"model": "beta-requested", "effort": None, "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": None, "provider": None, "reason": "cli_envelope_not_exposed"},
            },
        })
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["config_source"], "repo_local")
        self.assertIsNone(body["config_error"])
        agents = {item["agent_id"]: item for item in body["agents"]}
        alpha = agents["claude"]
        self.assertEqual(alpha["requested"]["model"], "alpha-requested")
        self.assertEqual(alpha["configured"]["expectation"], {"model": "alpha-expected"})
        self.assertEqual(alpha["observed"]["model"], "alpha-observed")
        self.assertEqual(alpha["verification"]["status"], "observed")
        self.assertEqual(alpha["verification"]["run_id"], "run-alpha")
        beta = agents["codex"]
        self.assertEqual(beta["verification"]["status"], "configured_only")
        self.assertIsNone(beta["observed"]["model"])
        self.assertEqual(beta["observed"]["reason"], "cli_envelope_not_exposed")
        # Commands and private paths are never projected.
        rendered = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("/private/bin", rendered)
        self.assertNotIn("/Users/", rendered)
        self.assertNotIn(str(self.root), rendered)
        self.assertNotIn("command\":", rendered.replace("command_configured", ""))

    def test_attempt_evidence_wins_over_the_run_start_snapshot(self):
        # The manifest-level copy is captured at run start (observed is not yet
        # known); the worker's attempt record carries the real envelope evidence.
        run_dir = self.root / "runs" / "run-attempt"
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "run-attempt",
            "run_state": "JUDGING",
            "blind_state": "REVEALED",
            "model_evidence": {"claude": {
                "requested": {"model": "browser-test-model", "effort": "high", "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": None, "provider": None, "reason": "not_yet_observed"},
            }},
            "workers": {"claude": {"model_evidence": {
                "requested": {"model": "browser-test-model", "effort": "high", "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": None, "provider": None, "reason": "cli_envelope_not_exposed"},
            }}},
        }))
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        agent = {item["agent_id"]: item for item in body["agents"]}["claude"]
        self.assertEqual(agent["observed"]["reason"], "cli_envelope_not_exposed")
        self.assertEqual(agent["verification"]["status"], "configured_only")

    def test_sealed_run_never_contributes_observed_evidence(self):
        # CR-004: before the blind reveal the slot→agent mapping is sealed —
        # an "observed" model tied to an agent id IS that mapping, so a run
        # whose blind_state is not REVEALED must contribute nothing.
        self._run_with_evidence("run-sealed", {
            "claude": {
                "requested": {"model": "sealed-requested", "effort": None, "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": "sealed-observed", "provider": "local", "source": "cli_envelope"},
            },
        }, blind_state="SEALED")
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        agent = {item["agent_id"]: item for item in body["agents"]}["claude"]
        self.assertNotIn("sealed-observed", json.dumps(body))
        self.assertEqual(agent["verification"]["status"], "configured_only")
        self.assertEqual(agent["observed"]["reason"], "no_run_evidence")

    def test_scoped_session_sees_only_its_granted_run_evidence(self):
        # CR-004/RC05: a SCOPED_READ_ONLY session must never aggregate model
        # evidence from runs outside its explicit grant.
        from arena.runtime.events import append as append_event

        def _seed(name: str) -> None:
            append_event(
                self.root / "runs" / name / "events.jsonl",
                "RUN_CREATED",
                {"task_hash": "a" * 64, "workspace_type": "Document", "race_type": "Mission",
                 "requested_workers": 0, "create_key": f"create:{name}"},
                idempotency_key=f"create:{name}", stream_id=name, run_id=name,
            )

        self._run_with_evidence("granted-run", {
            "claude": {
                "requested": {"model": "granted-requested", "effort": None, "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": "granted-observed", "provider": "local", "source": "cli_envelope"},
            },
        })
        self._run_with_evidence("foreign-run", {
            "claude": {
                "requested": {"model": "foreign-requested", "effort": None, "source": "agent_config"},
                "configured": {"expectation": None, "preflight": None, "source": "not_configured"},
                "observed": {"model": "foreign-observed", "provider": "local", "source": "cli_envelope"},
            },
        })
        _seed("granted-run")
        _seed("foreign-run")
        # Re-login via the scoped endpoint: this server is not scoped, so a
        # plain session would be full-operator. Build a scoped server instead.
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.server = create_server(self.root, scoped_run="granted-run")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self.last_headers = {}
        self._login()
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        self.assertIn("granted-observed", json.dumps(body))
        self.assertNotIn("foreign-observed", json.dumps(body))
        agent = {item["agent_id"]: item for item in body["agents"]}["claude"]
        self.assertEqual(agent["verification"]["observed_model"], "granted-observed")
        self.assertEqual(agent["verification"]["run_id"], "granted-run")

    def test_no_run_evidence_never_claims_verified(self):
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        for agent in body["agents"]:
            self.assertEqual(agent["verification"]["status"], "configured_only")
            self.assertIsNone(agent["observed"]["model"])
            self.assertEqual(agent["observed"]["reason"], "no_run_evidence")

    def test_unreadable_config_is_reported_not_hidden(self):
        (self.root / "config" / "agents.local.json").write_text("{not json")
        status, body = self.request("GET", "/api/v1/agents")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["config_error"], "ConfigError")
        self.assertEqual(body["config_source"], "default")
        self.assertTrue(body["agents"])


if __name__ == "__main__":
    unittest.main()
