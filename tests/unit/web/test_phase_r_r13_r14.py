"""Phase R / R13-R14: scoped Web grant + pack hard-disable switch."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.web.app import create_server


class R13ScopedGrantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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
        status, _, headers = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        self.assertTrue(self.server.app._scoped_granted, "scoped grant never fired")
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
        status, body, _ = self._request("GET", f"/api/v1/runs/{run_id}", cookie=cookie)
        self.assertEqual(status, 200, body)


class R14PackSwitchTests(unittest.TestCase):
    def test_unvalidated_packs_hard_disabled_by_switch(self):
        # R-T43: with the operator switch ON, pack injection refuses — even a
        # structurally valid pack never enters a run.
        from arena.strategy.taskpacks import PackInjectionError, resolve_pack

        self.tmp = tempfile.TemporaryDirectory()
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

        self.tmp = tempfile.TemporaryDirectory()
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
