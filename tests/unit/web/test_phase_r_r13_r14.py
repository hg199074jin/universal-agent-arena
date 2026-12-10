"""Phase R / R13-R14: scoped Web grant + pack hard-disable switch."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.web.app import create_server


class R13ScopedGrantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.server = create_server(self.root, scoped_run="cli-run-1")
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _request(self, method, path, body=None, cookie=None):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        if cookie:
            headers["Cookie"] = cookie
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw.decode()) if raw else {}, dict(resp.getheaders())
        except json.JSONDecodeError:
            return resp.status, {}, dict(resp.getheaders())

    def test_scoped_run_granted_to_first_session_only(self):
        # R-T41: the explicitly authorized CLI run is granted to the FIRST
        # session; the grant is one-shot (a second session gets nothing extra).
        run_id = "cli-run-1"
        run_dir = self.root / "runs" / run_id
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": run_id, "state": "COMPLETED", "run_state": "COMPLETED",
            "race_type": "Mission", "workspace_type": "Document",
            "review_depth": "Standard", "blind_state": "REVEALED",
            "workers": {}, "integrity_events": [], "quorum": None,
        }))
        (run_dir / "progress-map.json").write_text("{}")
        from arena.runtime.events import append as append_event

        append_event(
            run_dir / "events.jsonl", "RUN_CREATED",
            {"task_hash": "a" * 64, "workspace_type": "Document",
             "race_type": "Mission", "requested_workers": 0, "create_key": f"create:{run_id}"},
            idempotency_key=f"create:{run_id}", stream_id=run_id, run_id=run_id,
        )
        status, _, headers = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.assertEqual(status, 200, "exchange for a registered scoped run")
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        self.assertTrue(self.server.app._scoped_granted, "scoped grant never fired")
        status, body, _ = self._request("GET", f"/api/v1/runs/{run_id}", cookie=cookie)
        self.assertEqual(status, 200, body)


class R14PackSwitchTests(unittest.TestCase):
    def test_unvalidated_packs_hard_disabled_by_switch(self):
        # R-T43: with the operator switch ON, pack injection refuses — even a
        # structurally valid pack never enters a run.
        from arena.strategy.taskpacks import PackInjectionError, resolve_pack

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            with _env({"ARENA_DISABLE_UNVALIDATED_PACKS": "1"}):
                with self.assertRaises(PackInjectionError) as ctx:
                    resolve_pack(Path(self.tmp.name), "financial-reconciliation")
                self.assertIn("hard-disabled", str(ctx.exception))
        finally:
            self.tmp.cleanup()

    def test_switch_off_keeps_validated_packs_working(self):
        # R-T44: with the switch OFF, a validated pack resolves with its hash.
        from arena.strategy.taskpacks import resolve_pack

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            with _env({"ARENA_DISABLE_UNVALIDATED_PACKS": "0"}):
                pack_dir = Path(self.tmp.name) / "packs" / "p" / "1.0.0"
                pack_dir.mkdir(parents=True)
                (pack_dir / "pack.yaml").write_text(json.dumps({
                    "id": "p", "version": "1.0.0", "min_core_version": "1.5.0",
                    "workspace_type": "Document", "roles": ["a"], "rubric": "r",
                }))
                pack, doc = resolve_pack(Path(self.tmp.name), "p@1.0.0")
                self.assertEqual(pack.name, "1.0.0")
                self.assertTrue(doc["pack_hash"])
        finally:
            self.tmp.cleanup()


class R13ScopedGrantNegativeTests(unittest.TestCase):
    """R-T42: replay / expiry / cross-instance / forged landing / read-only write
    are all REFUSED, and the grant never widens beyond the configured run."""

    RUN_ID = "cli-run-1"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.server = create_server(self.root, scoped_run=self.RUN_ID)
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self._seed_run(self.RUN_ID)
        self._seed_run("other-run")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _seed_run(self, run_id):
        run_dir = self.root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": run_id, "state": "COMPLETED", "run_state": "COMPLETED",
            "race_type": "Mission", "workspace_type": "Document",
            "review_depth": "Standard", "blind_state": "REVEALED",
            "workers": {}, "integrity_events": [], "quorum": None,
        }))
        (run_dir / "progress-map.json").write_text("{}")
        from arena.runtime.events import append as append_event

        append_event(
            run_dir / "events.jsonl", "RUN_CREATED",
            {"task_hash": "a" * 64, "workspace_type": "Document",
             "race_type": "Mission", "requested_workers": 0, "create_key": f"create:{run_id}"},
            idempotency_key=f"create:{run_id}", stream_id=run_id, run_id=run_id,
        )

    def _request(self, method, path, body=None, cookie=None, csrf=None):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw.decode()) if raw else {}, dict(resp.getheaders())
        except json.JSONDecodeError:
            return resp.status, {}, dict(resp.getheaders())

    def _exchange(self, landing="/"):
        status, body, headers = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": landing},
        )
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        return status, cookie, body.get("csrf_token")

    def test_second_session_gets_no_grant(self):
        # One-shot: only the FIRST exchange is granted; a second live session
        # on the same instance is refused for the scoped run.
        self.assertEqual(self._exchange()[0], 200)
        status, cookie2, _ = self._exchange()
        self.assertEqual(status, 200)
        code, body, _ = self._request("GET", f"/api/v1/runs/{self.RUN_ID}", cookie=cookie2)
        self.assertEqual(code, 403, body)
        self.assertEqual(body.get("error_code"), "RUN_UNAUTHORIZED")

    def test_scoped_grant_is_read_only_for_writes(self):
        # ADR-R01: minimal read, explicit approval for writes. GET works; a
        # mutation (cancel) on the same run is refused, with no state change.
        _, cookie, csrf = self._exchange()
        code, _, _ = self._request("GET", f"/api/v1/runs/{self.RUN_ID}", cookie=cookie)
        self.assertEqual(code, 200)
        code, body, _ = self._request(
            "POST", f"/api/v1/runs/{self.RUN_ID}/cancel",
            {"expected_version": 0, "key": "k"}, cookie=cookie, csrf=csrf,
        )
        self.assertEqual(code, 403, body)
        self.assertEqual(body.get("error_code"), "RUN_READONLY")
        manifest = json.loads((self.root / "runs" / self.RUN_ID / "manifest.json").read_text())
        self.assertEqual(manifest["state"], "COMPLETED")

    def test_grant_never_widens_to_other_runs(self):
        _, cookie, _ = self._exchange()
        code, body, _ = self._request("GET", "/api/v1/runs/other-run", cookie=cookie)
        self.assertEqual(code, 403, body)
        self.assertEqual(body.get("error_code"), "RUN_UNAUTHORIZED")

    def test_forged_landing_cannot_self_authorize(self):
        # A landing path is validated (origin-relative only) and NEVER grants
        # anything beyond the configured scoped run.
        status, body, _ = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "http://evil.example/"},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body.get("error_code"), "ORIGIN_DENIED")
        _, cookie, _ = self._exchange(landing="/api/v1/runs/other-run")
        code, _, _ = self._request("GET", "/api/v1/runs/other-run", cookie=cookie)
        self.assertEqual(code, 403)

    def test_exchange_code_replay_is_refused(self):
        code = self.server.app.sessions.issue_code()
        first, _, _ = self._request(
            "POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"},
        )
        self.assertEqual(first, 200)
        second, body, _ = self._request(
            "POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"},
        )
        self.assertEqual(second, 409, body)
        self.assertEqual(body.get("error_code"), "CODE_REPLAYED")

    def test_expired_exchange_code_is_refused(self):
        import time

        code = self.server.app.sessions.issue_code()
        with self.server.app.sessions._lock:
            self.server.app.sessions._codes[code] = time.time() - 3600
        status, body, _ = self._request(
            "POST", "/api/v1/session/exchange", {"code": code, "landing_path": "/"},
        )
        self.assertEqual(status, 401, body)
        self.assertEqual(body.get("error_code"), "CODE_EXPIRED")

    def test_cookie_is_instance_bound(self):
        # A session minted on instance A is rejected by instance B.
        import threading

        other = create_server(self.root)
        thread = threading.Thread(target=other.serve_forever, daemon=True)
        thread.start()
        try:
            _, cookie, _ = self._exchange()
            import http.client

            conn = http.client.HTTPConnection("127.0.0.1", other.server_port, timeout=10)
            conn.request(
                "GET", f"/api/v1/runs/{self.RUN_ID}", headers={"Cookie": cookie},
            )
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
            self.assertEqual(resp.status, 401, raw)
            self.assertEqual(json.loads(raw.decode()).get("error_code"), "NO_SESSION")
        finally:
            other.shutdown()
            other.server_close()
            thread.join(timeout=5)

    def test_scoped_session_cannot_create_runs_or_write_instance_state(self):
        # Round-4 review I4 (ADR-R01 / 06 §R13: "creation source must not decide
        # permission"; default minimal read). A CLI-scoped read-only session must
        # not self-grant via create_run nor perform ANY instance-level write.
        _, cookie, csrf = self._exchange()
        cases = [
            ("POST", "/api/v1/runs", {"task": "t"}),
            ("POST", "/api/v1/plans", {}),
            ("POST", "/api/v1/packs", {"source_ref": "s", "authorization_ref": "a", "pack": {}}),
            ("POST", "/api/v1/golden-cases", {"case_id": "c", "version": "1", "claim": "x"}),
            ("POST", "/api/v1/golden-cases/c/confirm", {}),
            ("POST", "/api/v1/golden-cases/c/tombstone", {"reason": "x"}),
        ]
        for method, path, body in cases:
            code, payload, _ = self._request(method, path, body, cookie=cookie, csrf=csrf)
            self.assertEqual(code, 403, f"{path} was not refused: {payload}")
            self.assertEqual(payload.get("error_code"), "RUN_READONLY", path)
        self.assertFalse((self.root / "benchmark" / "golden-catalog.jsonl").exists())
        # The scoped session can still read its run and log out.
        code, _, _ = self._request("GET", f"/api/v1/runs/{self.RUN_ID}", cookie=cookie)
        self.assertEqual(code, 200)
        code, _, _ = self._request("POST", "/api/v1/session/logout", {}, cookie=cookie, csrf=csrf)
        self.assertEqual(code, 204)

    def test_grant_requires_the_run_to_be_registered(self):
        # Round-4 review M16: --run is validated against the registry before the
        # one-shot grant fires (an unknown run id yields NO grant at all).
        import threading

        unknown_root = Path(self.tmp.name) / "unknown"
        unknown_root.mkdir()
        server = create_server(unknown_root, scoped_run="never-registered")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            import http.client

            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn.request("POST", "/api/v1/session/exchange", body=json.dumps({
                "code": server.app.sessions.issue_code(), "landing_path": "/",
            }), headers={"Content-Type": "application/json",
                         "Origin": f"http://127.0.0.1:{server.server_port}"})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertFalse(server.app._scoped_granted, "a grant was issued for an unregistered run")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


from contextlib import contextmanager


@contextmanager
def _env(values: dict[str, str]):
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


if __name__ == "__main__":
    unittest.main()
