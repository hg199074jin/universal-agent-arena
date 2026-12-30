"""A04 security acceptance: exchange-code auth, session scope, CSRF/Origin/Host, SSE, projections."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server


FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class WebApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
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

    # ---- helpers ----
    def request(self, method, path, body=None, *, origin=True, csrf=True, headers=None, cookie=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        request_headers = {"Content-Type": "application/json"}
        if origin:
            request_headers["Origin"] = self.base
        if cookie and self.cookie:
            request_headers["Cookie"] = self.cookie
        if csrf and self.csrf:
            request_headers["X-CSRF-Token"] = self.csrf
        request_headers.update(headers or {})
        connection.request(method, path, body=payload, headers=request_headers)
        response = connection.getresponse()
        raw = response.read()
        result_headers = dict(response.getheaders())
        connection.close()
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {"raw": raw.decode(errors="replace")}
        return response.status, data, result_headers

    def login(self, fresh=False):
        code = self.server.app.sessions.issue_code() if fresh else self.server.app.startup_code
        status, data, headers = self.request(
            "POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"}, cookie=False, csrf=False
        )
        self.assertEqual(status, 200, data)
        set_cookie = headers.get("Set-Cookie", "")
        self.cookie = set_cookie.split(";")[0]
        self.csrf = data["csrf_token"]
        return set_cookie

    def create_run(self, key="create-1"):
        status, data, _ = self.request(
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
        return status, data

    def wait_for_judge(self, run_id, timeout=20):
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            status, data, _ = self.request("GET", f"/api/v1/runs/{run_id}")
            if data.get("state") in {"AWAITING_JUDGE", "FAILED", "CANCELLED", "INTERRUPTED"}:
                return data
            time.sleep(0.2)
        raise AssertionError("run did not reach a terminal state")

    # ---- tests ----
    def test_unauthenticated_requests_are_401(self):
        self.assertEqual(self.request("GET", "/api/v1/runs", cookie=False)[0], 401)
        self.assertEqual(self.request("POST", "/api/v1/runs", {}, cookie=False, csrf=False)[0], 401)

    def test_exchange_cookie_attributes_and_replay(self):
        set_cookie = self.login()
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        self.assertIn("Path=/", set_cookie)
        code = self.server.app.startup_code
        status, data, _ = self.request(
            "POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"}, cookie=False, csrf=False
        )
        self.assertEqual(status, 409)
        self.assertEqual(data["error_code"], "CODE_REPLAYED")

    def test_exchange_wrong_origin_denied(self):
        code = self.server.app.sessions.issue_code()
        status, data, _ = self.request(
            "POST",
            "/api/v1/session/exchange",
            {"code": code, "landing_path": "/"},
            cookie=False,
            csrf=False,
            headers={"Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(data["error_code"], "ORIGIN_DENIED")

    def test_create_run_idempotent_and_read_has_no_identity(self):
        self.login()
        status, data = self.create_run()
        self.assertEqual(status, 201, data)
        run_id = data["run_id"]
        self.wait_for_judge(run_id)
        again_status, again = self.create_run()
        self.assertEqual(again_status, 200)
        self.assertEqual(again["run_id"], run_id)
        conflict_status, conflict, _ = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "different task",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "create-1",
            },
        )
        self.assertEqual(conflict_status, 409)
        status, status_body, _ = self.request("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual(status, 200)
        text = json.dumps(status_body)
        self.assertNotIn("claude", text)
        self.assertNotIn(str(self.root), text)

    def test_mutation_requires_csrf_origin_and_authorized_run(self):
        self.login()
        _, data = self.create_run()
        run_id = data["run_id"]
        self.wait_for_judge(run_id)
        status, body, _ = self.request("POST", f"/api/v1/runs/{run_id}/cancel", {"expected_version": 0}, csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "CSRF_DENIED")
        status, body, _ = self.request(
            "POST", f"/api/v1/runs/{run_id}/cancel", {"expected_version": 0}, headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)
        # Another session (fresh login) is refused for run-scoped reads and mutations.
        self.cookie = None
        self.csrf = None
        self.login(fresh=True)
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")
        status, body, _ = self.request("POST", f"/api/v1/runs/{run_id}/cancel", {})
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")

    def test_run_scoped_get_authorization_matrix(self):
        self.login()
        _, data = self.create_run(key="matrix-a")
        run_a = data["run_id"]
        cookie_a, csrf_a = self.cookie, self.csrf
        paths = [
            f"/api/v1/runs/{run_a}",
            f"/api/v1/runs/{run_a}/candidates",
            f"/api/v1/runs/{run_a}/verdict",
        ]
        for path in paths:
            self.assertEqual(self.request("GET", path, cookie=False)[0], 401)
            self.assertEqual(self.request("GET", path)[0], 200)
        # SSE refuses before any stream headers when unauthenticated/unauthorized.
        self.assertEqual(self.request("GET", f"/api/v1/runs/{run_a}/events", cookie=False)[0], 401)
        # Second session owns only its own run.
        self.cookie, self.csrf = None, None
        self.login(fresh=True)
        _, data = self.create_run(key="matrix-b")
        run_b = data["run_id"]
        self.assertNotEqual(run_a, run_b)
        for path in paths:
            status, body, _ = self.request("GET", path)
            self.assertEqual(status, 403, path)
            self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_a}/events")
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")
        self.assertEqual(self.request("GET", f"/api/v1/runs/{run_b}")[0], 200)
        # Original session still owns run A and is refused run B.
        self.cookie, self.csrf = cookie_a, csrf_a
        self.assertEqual(self.request("GET", f"/api/v1/runs/{run_a}")[0], 200)
        self.assertEqual(self.request("GET", f"/api/v1/runs/{run_b}")[0], 403)

    def test_concurrent_identical_create_key_creates_one_run(self):
        self.login()
        barrier = threading.Barrier(2)
        results = []

        def worker():
            barrier.wait()
            status, data = self.create_run(key="race-key")
            results.append((status, data))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, [200, 201])
        run_ids = {data["run_id"] for _, data in results}
        self.assertEqual(len(run_ids), 1)
        run_dirs = [
            path for path in (self.root / "runs").iterdir()
            if path.is_dir() and not path.name.startswith(".") and path.name != "web"
        ]
        self.assertEqual(len(run_dirs), 1)

    def test_pending_candidates_verdict_and_blind_gate(self):
        self.login()
        _, data = self.create_run()
        run_id = data["run_id"]
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}/candidates")
        self.assertEqual(status, 200)
        self.assertIn("pending", body)
        self.wait_for_judge(run_id)
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}/candidates")
        self.assertEqual(status, 200)
        self.assertFalse(body["pending"])
        slots = [item["slot"] for item in body["candidates"]]
        self.assertTrue(slots)
        text = json.dumps(body)
        self.assertNotIn("claude", text)
        self.assertNotIn(str(self.root), text)
        status, version_body, _ = self.request("GET", f"/api/v1/runs/{run_id}")
        status, body, _ = self.request(
            "POST", f"/api/v1/runs/{run_id}/reveal",
            {"expected_version": version_body.get("version", 0)},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error_code"], "REVEAL_REFUSED")
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}/verdict")
        self.assertEqual(status, 200)
        self.assertTrue(body["pending"])

    def test_sse_replays_public_events_only(self):
        self.login()
        _, data = self.create_run()
        run_id = data["run_id"]
        self.wait_for_judge(run_id)
        text = self._read_sse_frames(run_id)
        # Read PAST the first public_state frame: every public frame and every
        # telemetry frame in the stream must stay free of worker identity and
        # private paths.
        self.assertIn("event: public_state", text)
        self.assertNotIn("claude", text)
        self.assertNotIn(str(self.root), text)

    def test_host_origin_and_unknown_paths(self):
        self.login()
        status, body, _ = self.request("GET", "/api/v1/runs", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "HOST_DENIED")
        status, _, _ = self.request("GET", "/api/v1/../../etc/passwd")
        self.assertIn(status, {404, 403})
        status, body, _ = self.request("GET", "/api/v1/artifacts/anything/preview")
        self.assertEqual(status, 404)

    def test_exchange_rejects_external_landing_path(self):
        code = self.server.app.sessions.issue_code()
        status, data, _ = self.request(
            "POST",
            "/api/v1/session/exchange",
            {"code": code, "landing_path": "https://evil.example/"},
            cookie=False,
            csrf=False,
        )
        self.assertEqual(status, 403)

    # ---- CR-003: handle kind confusion ----
    def test_config_handle_as_input_handle_is_unauthorized(self):
        self.login()
        status, body, _ = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\n",
                "input_handle": self.config_handle,  # a config handle, not input
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "kind-1",
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "HANDLE_UNAUTHORIZED")

    def test_input_handle_as_config_ref_is_unauthorized(self):
        self.login()
        status, body, _ = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\n",
                "input_handle": self.input_handle,
                "config_ref": self.input_handle,  # an input handle as config
                "workspace_type": "Document",
                "create_key": "kind-2",
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "HANDLE_UNAUTHORIZED")
        self.assertIn("kind mismatch", body.get("message", "") + body.get("detail", ""))

    def test_directory_input_handle_as_task_handle_is_422(self):
        self.login()
        dir_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        status, body, _ = self.request(
            "POST",
            "/api/v1/runs",
            {
                "input_handle": self.input_handle,
                "task_handle": dir_handle,  # a DIRECTORY, never a task file
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "kind-3",
            },
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["error_code"], "INVALID_TASK")

    def test_resolve_handle_rejects_kind_mismatch_directly(self):
        with self.assertRaises(handles.HandleError) as ctx:
            handles.resolve_handle(self.root, self.input_handle, expected_kind="config")
        self.assertIn("kind mismatch", str(ctx.exception))
        entry = handles.resolve_handle(self.root, self.input_handle, expected_kind="input")
        self.assertEqual(entry["kind"], "input")

    # ---- CR-004: pre-reveal identity redaction ----
    def _read_sse_frames(self, run_id: str) -> str:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(
            "GET",
            f"/api/v1/runs/{run_id}/events",
            headers={"Cookie": self.cookie, "Last-Event-ID": "0", "Origin": self.base},
        )
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        chunks = []
        while True:
            data_bytes = response.read(1024)
            if not data_bytes:
                break
            chunks.append(data_bytes)
        connection.close()
        return b"".join(chunks).decode()

    def test_sse_telemetry_frames_carry_no_worker_identity_pre_reveal(self):
        import time as _time

        self.login()
        _, data = self.create_run()
        run_id = data["run_id"]
        self.wait_for_judge(run_id)
        # Plant a raw-identity telemetry line the way pre-fix runners did: the
        # SSE layer must sanitize it while the blind state is still sealed.
        run_dir = self.root / "runs" / run_id
        with (run_dir / "telemetry.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "run_id": run_id, "slot": "A", "attempt_id": f"{run_id}-claude-1",
                "worker_id": "claude", "kind": "WORKER_STATUS", "observed_at": _time.time(),
                "summary": "RUNNING",
            }) + "\n")
        frames = self._read_sse_frames(run_id)
        self.assertIn("event: telemetry", frames)
        self.assertIn("event: public_state", frames)
        self.assertNotIn("claude", frames)
        self.assertNotIn(f"{run_id}-claude-1", frames)
        self.assertIn(f"{run_id}-slot-A-1", frames)

    def test_usage_payload_redacts_attempt_identity_pre_reveal(self):
        self.login()
        _, data = self.create_run()
        run_id = data["run_id"]
        self.wait_for_judge(run_id)
        run_dir = self.root / "runs" / run_id
        with (run_dir / "usage.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "schema_version": "arena.runtime.usage/1.0", "run_id": run_id,
                "strategy": "race", "scope": "worker", "attempt_id": f"{run_id}-claude-1",
                "tokens_status": "unknown", "cost_status": "unknown",
                "tokens_actual": None, "cost_actual_usd": None, "duration_seconds": 1.5,
                "extra": {"worker_id": "claude", "request_id": "req-1"},
            }) + "\n")
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}/usage")
        self.assertEqual(status, 200)
        self.assertTrue(body["identity_redacted"])
        rendered = json.dumps(body)
        self.assertNotIn("claude", rendered)
        self.assertNotIn(f"{run_id}-claude-1", rendered)
        self.assertNotIn("req-1", rendered)
        planted = body["records"][-1]
        self.assertEqual(planted["duration_seconds"], 1.5)
        self.assertTrue(planted["identity_redacted"])
        self.assertNotIn("attempt_id", planted)
        # After the reveal, the same records keep their identity (by design).
        manifest_path = run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["blind_state"] = "REVEALED"
        manifest["run_state"] = "COMPLETED"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        status, body, _ = self.request("GET", f"/api/v1/runs/{run_id}/usage")
        self.assertEqual(status, 200)
        self.assertFalse(body["identity_redacted"])
        self.assertIn("attempt_id", json.dumps(body))


if __name__ == "__main__":
    unittest.main()
