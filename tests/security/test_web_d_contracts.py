"""D01 Web contracts: /golden-cases propose/confirm/oracle/tombstone
(session + CSRF; channel-derived actor; oracle hash binding)."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.benchmark.golden import _oracle_content_hash
from arena.web.app import create_server


class WebHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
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

    def _raw_request(self, method, path, body=None):
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.cookie:
            headers["Cookie"] = self.cookie
        # deliberately NO X-CSRF-Token
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        return response.status, (json.loads(raw.decode()) if raw else {}), {}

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
        last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}, last_headers
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}, last_headers

    def _login(self):
        status, _, headers = self.request("POST", "/api/v1/session/exchange",
                                          {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.assertEqual(status, 200)
        self.cookie = headers.get("Set-Cookie", "").split(";")[0]
        _, session, _ = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _propose(self, claim="amounts tie", split="dev", case_id="web-case", project_id=None):
        return self.request("POST", "/api/v1/golden-cases", {
            "case_id": case_id, "version": "1.0.0", "input_hash": "a" * 64,
            "oracle_version": "v1", "split": split, "claim": claim,
            "project_id": project_id,
        })


class WebGoldenTests(WebHarness):
    """D01 Web contracts: propose/confirm/oracle/tombstone (session + CSRF)."""
    def test_propose_confirm_and_oracle_flow(self):
        self._login()
        status, body, _ = self._propose()
        self.assertEqual(status, 201, body)
        self.assertEqual(body["status"], "pending")

        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "auth-1",
            "reason": "web operator reviewed", "oracle_reviewed_hash": _oracle_content_hash({"claim": "amounts tie"}),
        })
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "confirmed")

        status, body, _ = self.request("GET", "/api/v1/golden-cases/web-case/oracle")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["claim"], "amounts tie")

        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/tombstone", {
            "version": "1.0.0", "authorization_ref": "auth-2", "reason": "obsolete",
        })
        self.assertEqual(status, 200, body)

    def test_reasonless_confirm_refused(self):
        self._login()
        self._propose()
        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "auth-1",
            "reason": "", "oracle_reviewed_hash": "0" * 64,
        })
        self.assertEqual(status, 422)
        self.assertEqual(body.get("error_code"), "GOLDEN_ENTRY_REFUSED")

    def test_unauthorized_session_refused(self):
        status, body, _ = self._propose()
        self.assertEqual(status, 401)


    def test_confirm_requires_csrf_and_origin(self):
        self._login()
        # propose first
        status, _, _ = self._propose()
        self.assertEqual(status, 201)
        # no CSRF token -> refused
        connection = self._raw_request("POST", "/api/v1/golden-cases/web-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "a",
            "reason": "r", "oracle_reviewed_hash": "0" * 64,
        })
        self.assertEqual(connection[0], 403)

    def test_tombstone_requires_authorization(self):
        self._login()
        self._propose()
        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/tombstone", {
            "version": "1.0.0", "authorization_ref": "", "reason": "",
        })
        self.assertEqual(status, 422)


    def test_confirm_split_conflict_is_409_not_500(self):
        self._login()
        # first case confirmed; a same-project holdout proposal then confirmed
        # is refused with 409 SPLIT_LEAK_RISK — never a 500 crash.
        from arena.benchmark.golden import _oracle_content_hash

        status, first, _ = self._propose(split="dev", project_id="proj-1")
        self.assertEqual(status, 201)
        status, _, _ = self.request("POST", "/api/v1/golden-cases/web-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "a",
            "reason": "r", "oracle_reviewed_hash": _oracle_content_hash({"claim": "amounts tie"}),
        })
        self.assertEqual(status, 200)
        status, body, _ = self._propose(case_id="web-leak-case", split="holdout", project_id="proj-1")
        self.assertEqual(status, 409)
        self.assertEqual(body.get("error_code"), "SPLIT_LEAK_RISK")

    def test_oracle_endpoint_reads_pending_proposal(self):
        self._login()
        status, body, _ = self._propose(claim="pending oracle text")
        self.assertEqual(status, 201)
        status, oracle, _ = self.request("GET", "/api/v1/golden-cases/web-case/oracle")
        self.assertEqual(status, 200)
        self.assertEqual(oracle["claim"], "pending oracle text")


    def test_confirm_path_conflict_is_409(self):
        # P1-F: the CONFIRM path itself must return 409 on a split conflict.
        # Chain: propose(A dev) -> propose(B holdout, same project: passes at
        # propose because A is unconfirmed) -> confirm(A) -> confirm(B) -> 409.
        from arena.benchmark.golden import _oracle_content_hash

        self._login()
        status, _, _ = self._propose(split="dev", project_id="proj-1")
        self.assertEqual(status, 201)
        status, _, _ = self._propose(case_id="web-conflict-case", split="holdout", project_id="proj-1")
        self.assertEqual(status, 201)
        status, _, _ = self.request("POST", "/api/v1/golden-cases/web-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "a",
            "reason": "r", "oracle_reviewed_hash": _oracle_content_hash({"claim": "amounts tie"}),
        })
        self.assertEqual(status, 200)
        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-conflict-case/confirm", {
            "version": "1.0.0", "redaction_confirmed": True, "authorization_ref": "a2",
            "reason": "r2", "oracle_reviewed_hash": _oracle_content_hash({"claim": "amounts tie"}),
        })
        self.assertEqual(status, 409)
        self.assertEqual(body.get("error_code"), "SPLIT_LEAK_RISK")

    def test_tombstone_client_errors_are_422_not_500(self):
        # N1: empty/unknown version and not-yet-confirmed cases are client
        # errors — the handler must map them to 422, never a raw 500.
        self._login()
        status, record, _ = self._propose(claim="tombstone client error")
        self.assertEqual(status, 201)
        # Empty version -> 422 (client error), not 500.
        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/tombstone", {
            "version": "", "authorization_ref": "a", "reason": "empty version",
        })
        self.assertEqual(status, 422)
        self.assertEqual(body.get("error_code"), "GOLDEN_TOMBSTONE_REFUSED")
        # Unknown version of a still-pending proposal -> 422, not 500.
        status, body, _ = self.request("POST", "/api/v1/golden-cases/web-case/tombstone", {
            "version": "9.9.9", "authorization_ref": "a", "reason": "unknown version",
        })
        self.assertEqual(status, 422)
        self.assertEqual(body.get("error_code"), "GOLDEN_TOMBSTONE_REFUSED")


class HistoryMetricsTests(WebHarness):
    """D04: /history/metrics cohort-split with visible unknowns (session-gated)."""

    def test_history_metrics_requires_session(self):
        status, body, _ = self.request("GET", "/api/v1/history/metrics")
        self.assertEqual(status, 401)

    def test_history_metrics_payload(self):
        self._login()
        status, body, _ = self.request("GET", "/api/v1/history/metrics")
        self.assertEqual(status, 200, body)
        # R11: Web history/metrics consumes the SAME aggregation core as CLI
        # history — one payload shape (tp/fp/pending/precision/recall), no
        # legacy double-wrapping.
        # 1.1: S15 changed the metric SEMANTICS (per-evaluation units, explicit
        # completion, FP = confirmed false claims only), so the version moves
        # with the formula — a 1.0 and a 1.1 number are not comparable.
        # 1.2: S17 added real profiles/leaderboard/trends and moved the ranking
        # gate onto evaluable samples, so the payload is not a 1.1 payload; the
        # assertion reads the module constant below.
        self.assertEqual(body["cohorts"][0]["metric_definition_version"], "1.3")
        cohort = body["cohorts"][0]
        self.assertIn("tp", cohort)
        self.assertIn("fp", cohort)
        self.assertIn("pending", cohort)
        self.assertIsNone(cohort["precision"])
        self.assertIsNone(cohort["recall"])
        # No mappings at all: honestly no verdicts (never invented truth).
        self.assertIn("no_ver", cohort["status"])

    def test_a_scoped_session_only_sees_its_own_runs(self):
        # S16 / 11 §1: "scope 仅授权 Run 数据，不把全量统计给 scoped A". Until the
        # cohort/scope parameters really filtered, a session granted one run
        # received the whole cohort's aggregate numbers — every other run's
        # existence and results leaked through arithmetic.
        from arena.benchmark.mappings import confirm_mapping, propose_mapping

        self._login()
        for run_id in ("run-a", "run-b"):
            mapping = propose_mapping(
                self.root, track_ref="", trial="", run_id=run_id,
                candidate="claude", point_id="P-1",
            )
            confirm_mapping(
                self.root, mapping_id=mapping["mapping_id"], reviewer="op",
                channel="tty", reviewed_hash="h" * 32, reason="checked",
            )
        self.server.app.sessions.grant_run(self.cookie.split("=", 1)[1], "run-a")

        status, body, _ = self.request("GET", "/api/v1/history/metrics")

        self.assertEqual(status, 200, body)
        self.assertTrue(body["scoped"], "a run-granted session was served as unscoped")
        production = next(c for c in body["cohorts"] if c["cohort"] == "production")
        self.assertEqual(production["scope"], ["run-a"])
        self.assertEqual(
            production["active_mappings"], 1,
            "a scoped session received another run's mapping",
        )
        self.assertEqual(production["counts"]["runs"], 0,
                         "a scoped session received another run's catalog facts")


if __name__ == "__main__":
    unittest.main()
