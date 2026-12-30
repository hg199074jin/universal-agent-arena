"""Phase R / R02: atomic version CAS + scoped idempotency (audit J05/J07).

RED first: mutations may omit expected_version (check optional, check/write
separated), create_key replays across sessions, and concurrent same-version
writes both apply side effects.
"""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class R02AtomicVersionTests(unittest.TestCase):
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
        self.last_headers = {}
        self.cookie = None
        self.csrf = None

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

    def _exchange(self):
        status, body = self.request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _create_run(self, key="create-1"):
        status, body = self.request(
            "POST", "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": key,
            },
        )
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def _escalate(self, run_id, body):
        return self.request("POST", f"/api/v1/runs/{run_id}/escalate", body)

    def test_mutation_requires_strict_expected_version(self):
        # R-T08: missing / non-integer expected_version must 422 with NO side
        # effects — never a silent apply on a stale read.
        self._exchange()
        run_id = self._create_run()
        for bad_version in (None, True, 1.5, "3", ""):
            status, body = self._escalate(run_id, {"reason": "r02", "expected_version": bad_version})
            self.assertEqual(status, 422, f"bad expected_version accepted: {bad_version} -> {body}")
        status, body = self._escalate(run_id, {"reason": "r02"})
        self.assertEqual(status, 422, f"missing expected_version accepted: {body}")

    def test_version_drift_is_409_without_side_effects(self):
        self._exchange()
        run_id = self._create_run()
        status, body = self._escalate(run_id, {"reason": "r02", "expected_version": 999999})
        self.assertEqual(status, 409, body)
        events = [
            json.loads(line)
            for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        self.assertNotIn("ESCALATION_RECORDED", kinds)

    def test_concurrent_same_version_mutation_applies_once(self):
        # R-T10: two writers at the same expected_version — exactly one CAS
        # wins; the loser gets 409, no duplicated side effects.
        #
        # The run is LIVE here (the fake agent keeps appending events), so the
        # version read before the race can legitimately advance between that
        # read and the two writes. When it does, BOTH writers correctly get
        # VERSION_CONFLICT — the CAS is right and the test's "quiescent run"
        # precondition is what was wrong (observed as [409, 409] under load).
        # Retry until the race is actually observed at one stable version. A
        # CAS that can never be won still fails this test, and a run that went
        # terminal fails it loudly instead of looping.
        self._exchange()
        run_id = self._create_run()
        attempts = []
        for _ in range(20):
            _, run_view = self.request("GET", f"/api/v1/runs/{run_id}")
            version = run_view.get("version", 0)
            results = []
            barrier = threading.Barrier(2)

            def writer():
                barrier.wait()
                results.append(self._escalate(run_id, {"reason": "race", "expected_version": version}))

            threads = [threading.Thread(target=writer) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            statuses = [status for status, _ in results]
            attempts.append({"version": version, "results": results})
            if statuses.count(201) > 1:
                self.fail(f"both writers applied at version {version}: {results}")
            if sorted(statuses) == [201, 409]:
                return
            for status, body in results:
                self.assertNotEqual(
                    # CR-029: the API error body carries error_code (not code);
                    # the old key never matched, so a terminal run silently
                    # passed the "race observed" assertion.
                    body.get("error_code"), "STATE_CONFLICT",
                    f"the run went terminal before the race could be observed: {results}",
                )
        self.fail(f"never observed a won CAS in 20 attempts: {attempts}")

    def test_create_key_scope_isolation_between_sessions(self):
        # R-T09: the same create_key from a DIFFERENT session must not replay
        # the original run (no cross-session leakage); re-authorization creates
        # its own run.
        self._exchange()
        first = self._create_run("shared-key")
        cookie_a, csrf_a = self.cookie, self.csrf
        # second session: fresh exchange, same create_key, same request body
        self.cookie = None
        self.csrf = None
        status, body = self.request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]
        status, body = self.request(
            "POST", "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "shared-key",
            },
        )
        self.assertNotEqual(
            status, 200,
            f"cross-session create_key replayed run {first}: {body}",
        )
        self.assertNotEqual(body.get("run_id"), first)


if __name__ == "__main__":
    unittest.main()
