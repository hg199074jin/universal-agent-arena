"""RC05 RED-GREEN: scoped Web sessions are explicit, deny-by-default capability.

On 5708fa4 an invalid scoped_run still produced a full-capability session, a
scoped session could read golden-case Oracle text through a bare GET, an empty
scope fell back to global aggregation, and the raw session bearer was used as a
persisted idempotency key.
"""
from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.runtime.events import append as append_event
from arena.storage.catalog import register_run
from arena.storage.projection import rebuild_index
from arena.web.app import create_server


def _seed_run(root: Path, run_id: str) -> None:
    run_dir = root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "state": "COMPLETED", "run_state": "COMPLETED",
        "race_type": "Mission", "workspace_type": "Document",
        "review_depth": "Standard", "blind_state": "REVEALED",
        "workers": {}, "integrity_events": [], "quorum": None,
    }))
    (run_dir / "progress-map.json").write_text("{}")
    record = append_event(
        run_dir / "events.jsonl", "RUN_CREATED",
        {"task_hash": "a" * 64, "workspace_type": "Document", "race_type": "Mission",
         "requested_workers": 0, "create_key": f"create:{run_id}"},
        idempotency_key=f"create:{run_id}", stream_id=run_id, run_id=run_id,
    )
    register_run(
        root / "runs", run_id,
        create_key=f"create:{run_id}",
        initial_event_hash=record.event["sha256"],
        controlled_path=run_id,
    )
    rebuild_index(root / "runs", root / "runs" / "index.db")


class ScopedWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _server(self, scoped_run: str | None):
        server = create_server(self.root, scoped_run=scoped_run)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        return server

    def _request(self, server, method, path, body=None, cookie=None, csrf=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json",
                   "Origin": f"http://127.0.0.1:{server.server_port}"}
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        try:
            parsed = json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        return response.status, parsed, dict(response.getheaders())

    def _exchange(self, server, cookie_box: dict | None = None):
        status, body, headers = self._request(
            server, "POST", "/api/v1/session/exchange",
            {"code": server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.assertEqual(status, 200, body)
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        if cookie_box is not None:
            cookie_box["cookie"] = cookie
        return cookie, body["csrf_token"]

    def test_invalid_scoped_run_never_becomes_a_full_session(self):
        server = self._server("never-registered")
        cookie, csrf = self._exchange(server)
        status, body, _ = self._request(server, "GET", "/api/v1/session", cookie=cookie)
        self.assertEqual(status, 200)
        # Pre-closure responses have no mode: defaulting to FULL_OPERATOR makes
        # the regression explicit instead of raising a KeyError.
        self.assertEqual(body.get("mode", "FULL_OPERATOR"), "SCOPED_READ_ONLY")
        self.assertTrue(body["readonly"])
        status, body, _ = self._request(server, "POST", "/api/v1/runs", {}, cookie=cookie, csrf=csrf)
        self.assertEqual(status, 403, body)  # instance write refused
        status, body, _ = self._request(server, "GET", "/api/v1/runs", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(body["items"], [])
        status, body, _ = self._request(
            server, "GET", "/api/v1/history/metrics", cookie=cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["scoped"])
        for cohort in body["cohorts"]:
            self.assertEqual(cohort.get("scope") or [], [])

    def test_empty_scoped_metrics_does_not_leak_global_oracle_count(self):
        from arena.benchmark import aggregation

        original = aggregation.resolve_oracle_points
        aggregation.resolve_oracle_points = lambda _root: ["O1", "O2", "O3"]
        self.addCleanup(setattr, aggregation, "resolve_oracle_points", original)
        server = self._server("never-registered")
        cookie, _ = self._exchange(server)
        status, body, _ = self._request(
            server, "GET", "/api/v1/history/metrics", cookie=cookie,
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["scoped"])
        for cohort in body["cohorts"]:
            self.assertEqual(cohort["oracle_points"], 0)
            self.assertEqual(cohort["caller_oracle_points"], 0)
            self.assertEqual(cohort["quality"]["coverage"]["oracle_points"], 0)
            self.assertEqual(cohort["oracle_state"], "not_available")

    def test_valid_scoped_session_is_read_only_and_cannot_read_oracle(self):
        _seed_run(self.root, "cli-run-1")
        _seed_run(self.root, "other-run")
        server = self._server("cli-run-1")
        cookie, csrf = self._exchange(server)
        status, body, _ = self._request(server, "GET", "/api/v1/runs/cli-run-1", cookie=cookie)
        self.assertEqual(status, 200, body)
        # Foreign run is refused.
        status, body, _ = self._request(server, "GET", "/api/v1/runs/other-run", cookie=cookie)
        self.assertEqual(status, 403, body)
        # Oracle truth is not readable by a scoped session (checked before the
        # list assertions so this exact leak is pinned independently).
        status, body, _ = self._request(
            server, "GET", "/api/v1/golden-cases/any-case/oracle", cookie=cookie,
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error_code"], "ORACLE_FORBIDDEN")
        # Run listing is scoped to the authorized run only.
        status, body, _ = self._request(server, "GET", "/api/v1/runs", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertTrue(body.get("scoped", False))
        self.assertEqual({item.get("run_id") for item in body["items"]}, {"cli-run-1"})
        # Writes are refused even for its own run.
        status, body, _ = self._request(
            server, "POST", "/api/v1/runs/cli-run-1/decisions",
            {"claim_id": "c1", "decision_type": "accept", "reason": "x"},
            cookie=cookie, csrf=csrf,
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error_code"], "RUN_READONLY")

    def test_scoped_session_cannot_list_instance_handles(self):
        _seed_run(self.root, "cli-run-1")
        server = self._server("cli-run-1")
        cookie, _ = self._exchange(server)
        status, body, _ = self._request(server, "GET", "/api/v1/handles", cookie=cookie)
        self.assertEqual(status, 403, body)


if __name__ == "__main__":
    unittest.main()
