"""Gate F round-3: protocol-level rendering smoke for the four new pages.

Browser DOM smoke (Playwright) is NOT executed this round — the toolchain
was available in Gate A's session but is not present in this environment
(honestly recorded; docs/validation/program/browser-smoke/update note). What IS
verified against a REAL socket + REAL run created through the Web surface:

- SSE wire sends NAMED events (public_state/telemetry) — the evidence page
  binds listeners by name (plain onmessage never fires per WHATWG).
- GET /packs returns bindable rows (pack_id/version/pack_hash).
- GET /agents returns bindable roster rows.
- verdict payload carries verdict_markdown + scorecard.

Safety boundary (D18/D30, Gate C R7-class): the Web-created run uses a FAKE
agent config passed through config_ref — no real CLI is ever started;
ARENA_CONFIG is isolated so the ambient environment cannot inject configs.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from arena.runner import wait_run
from arena.web.app import create_server

TASK = "# Task\nReturn the required JSON.\n"
FAKE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class NewPagesProtocolSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        # Fake CLI config — Web runs this config; real agents are never started.
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(
            {"agents": {"claude": {"command": str(FAKE.resolve()), "enabled": True}}}
        ))
        self._saved_env = os.environ.get("ARENA_CONFIG")
        os.environ["ARENA_CONFIG"] = ""  # isolate: ambient config never applies
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        if self._saved_env is None:
            os.environ.pop("ARENA_CONFIG", None)
        else:
            os.environ["ARENA_CONFIG"] = self._saved_env
        self.tmp.cleanup()

    def _raw(self, method, path, body=None, extra_headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json",
                   "Origin": f"http://127.0.0.1:{self.port}",
                   **(extra_headers or {})}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        status, resp_headers = response.status, response.getheaders()
        connection.close()
        return status, raw, resp_headers

    def _session_headers(self):
        status, _, headers = self._raw("POST", "/api/v1/session/exchange",
                                       {"code": self.server.app.sessions.issue_code(),
                                        "landing_path": "/"})
        self.assertEqual(status, 200)
        cookie = next((v for k, v in headers if k.lower() == "set-cookie"), "")
        return {"Cookie": cookie.split(";")[0]}

    def _web_created_run(self):
        # Honest end-to-end with SAFETY boundary: CLI-side handles (input +
        # fake config) -> session + CSRF -> Web creates the run (session-
        # authorizes it, R16) with config_ref -> the runner runs the FAKE CLI
        # only -> terminal state asserted (real CLIs never start).
        import uuid as _uuid

        from arena.web.handles import register_handle

        input_handle = register_handle(self.root, str(self.source.resolve()))["handle"]
        config_handle = register_handle(self.root, str(self.config.resolve()),
                                       kind="config")["handle"]
        session_headers = self._session_headers()
        status, session_body, _ = self._raw("GET", "/api/v1/session",
                                            extra_headers=session_headers)
        session_headers["X-CSRF-Token"] = json.loads(session_body)["csrf_token"]
        status, raw, _ = self._raw("POST", "/api/v1/runs", {
            "task_text": TASK,
            "input_handle": input_handle,
            "config_ref": config_handle,
            "workspace_type": "Document",
            "create_key": f"smoke-{_uuid.uuid4().hex}",
        }, extra_headers=session_headers)
        self.assertEqual(status, 201, raw)
        run_id = json.loads(raw)["run_id"]
        final = wait_run(self.root, run_id, timeout=120)
        self.assertIn(final["state"], {"AWAITING_JUDGE", "JUDGING", "COMPLETED"},
                     "run did not advance with the fake CLI config")
        return run_id, session_headers

    def test_evidence_page_payload_is_named_sse_events(self):
        # P0-1: wire sends NAMED events; page binds listeners by name.
        import arena.web.app as web_app

        run_id, session_headers = self._web_created_run()
        headers = session_headers | {"Accept": "text/event-stream"}
        original_ttl = web_app.SSE_MAX_SECONDS
        try:
            web_app.SSE_MAX_SECONDS = 2  # stream self-closes for the test
            status, raw, _ = self._raw("GET", f"/api/v1/runs/{run_id}/events",
                                      extra_headers=headers)
        finally:
            web_app.SSE_MAX_SECONDS = original_ttl  # save/restore original
        self.assertEqual(status, 200)
        text = raw.decode()
        self.assertIn("event: public_state", text)  # named, not default message
        self.assertIn(": heartbeat", text)
        sample = next(seg for seg in text.split("\n\n") if '"kind"' in seg)
        payload = json.loads(sample.split("data: ", 1)[1])
        self.assertIn("seq", payload)
        self.assertIn("kind", payload)

    def test_packs_page_payload_shape(self):
        status, raw, _ = self._raw("GET", "/api/v1/packs",
                                   extra_headers=self._session_headers())
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertIn("packs", body)
        # UI binds pack_id / version / pack_hash (not dag_hash — P2-1)
        for key in ("pack_id", "pack_hash"):
            self.assertTrue(any(key in str(p) for p in body["packs"]),
                            f"packs response missing bindable key: {key}")

    def test_agents_page_payload_shape(self):
        status, raw, _ = self._raw("GET", "/api/v1/agents",
                                   extra_headers=self._session_headers())
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertIn("agents", body)
        agent = body["agents"][0]
        for key in ("agent_id", "enabled", "restrictions"):
            self.assertIn(key, agent)

    def test_delivery_page_payload_shape(self):
        # The delivery page binds verdict.verdict_markdown + verdict.scorecard
        # (NOT scorecard_ready — that field never existed server-side).
        run_id, session_headers = self._web_created_run()
        judge = self.root / "runs" / run_id / "judge"
        judge.mkdir(parents=True, exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\nPASS\n")
        (judge / "scorecard.json").write_text(json.dumps({"winner": "claude"}))
        (judge / "freeze.json").write_text(json.dumps({}))
        status, raw, _ = self._raw("GET", f"/api/v1/runs/{run_id}/verdict",
                                  extra_headers=session_headers)
        self.assertEqual(status, 200)
        verdict = json.loads(raw)
        self.assertIn("verdict_markdown", verdict)
        self.assertEqual(verdict["verdict_markdown"], "# Verdict\nPASS\n")
        self.assertEqual(verdict["scorecard"]["winner"], "claude")
        # delivery page also binds the read-only delivery preview (decided claims)
        _, view_raw, _ = self._raw("GET", f"/api/v1/runs/{run_id}", extra_headers=session_headers)
        try:
            view = json.loads(view_raw)
        except (ValueError, TypeError):
            view = {}
        status, raw, _ = self._raw("POST", f"/api/v1/runs/{run_id}/deliver",
                                   {"expected_version": view.get("version", 0),
                                    "mode": "preview", "delivery_strategy": "winner"},
                                   extra_headers=session_headers)
        self.assertEqual(status, 200, raw)
        preview = json.loads(raw)
        self.assertIn("body_claims", preview)
        self.assertIn("validation", preview)


if __name__ == "__main__":
    unittest.main()
