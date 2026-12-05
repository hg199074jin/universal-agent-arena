"""Phase R / R15-R17: evidence claims pane, delivery Web, workbench data."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.web.app import create_server


class R15R17WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.server = create_server(self.root)
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.last_headers = {}
        self.cookie = None
        self.csrf = None
        self.run_id = self._seed_run()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _request(self, method, path, body=None):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        self.last_headers = dict(resp.getheaders())
        conn.close()
        try:
            return resp.status, json.loads(raw.decode()) if raw else {}, dict(resp.getheaders())
        except json.JSONDecodeError:
            return resp.status, {}, {}

    def _seed_run(self):
        status, _, headers = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.cookie = headers.get("Set-Cookie", "").split(";")[0]
        _, session, _ = self._request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]
        run_id = "run-claims-1"
        run_dir = self.root / "runs" / run_id
        (run_dir / "workers" / "claude").mkdir(parents=True)
        (run_dir / "evidence").mkdir(parents=True)
        (run_dir / "evidence" / "anchors.json").write_text(json.dumps({"A1": {"file_id": "f1"}}))
        (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
            "files": [{"file_id": "f1", "parse_status": "ok"}],
            "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "pass", "layer": "L1"}],
            "extractor_version": "1.0",
        }))
        (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok",
            "findings": [
                {"finding_id": "F-1", "subject": "payments", "statement": "dup",
                 "evidence_refs": [{"anchor_id": "A1"}]},
            ],
        }))
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": run_id, "state": "AWAITING_JUDGE", "run_state": "JUDGING",
            "race_type": "Mission", "workspace_type": "Document", "review_depth": "Standard",
            "blind_state": "SEALED", "workers": {}, "integrity_events": [],
        }))
        (run_dir / "progress-map.json").write_text("{}")
        self.server.app.sessions.grant_run(self.cookie.split("=", 1)[1], run_id)
        return run_id

    def test_claims_pane_binds_claims_to_anchors_to_checks(self):
        # R-T45: three-pane claim graph — claim -> anchor refs -> checks.
        status, body, _ = self._request("GET", f"/api/v1/runs/{self.run_id}/claims")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["anchor_count"], 1)
        claim = body["claims"][0]
        self.assertEqual(claim["claim_id"], "F-1")
        self.assertEqual(claim["anchor_refs"], ["A1"])
        self.assertEqual(claim["anchors"], [{"anchor_id": "A1"}])
        self.assertEqual(claim["checks"], [{"check_id": "c1", "status": "pass"}])

    def test_app_js_renders_claims_pane(self):
        # The evidence page binds the claims pane in the frontend.
        js = Path(__file__).resolve().parents[3] / "scripts" / "arena" / "web" / "static" / "app.js"
        self.assertIn('claims-pane', js.read_text(encoding="utf-8"))

    def test_history_web_hits_unified_aggregation(self):
        # R-T47: CLI history and Web history/metrics share one aggregation.
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[3] / "scripts" / "arena.py"),
             "history", "--cohort", "production", "--root", str(self.root)],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[3],
            env={"PYTHONPATH": "scripts", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["cohort"], "production")
        for key in ("tp", "fp", "pending", "metric_definition_version"):
            self.assertIn(key, payload)


    def test_document_delivery_preview_via_web(self):
        # R-T46: Document delivery/export stays available read-only via Web
        # (plan + preview); generate/execute flows stay CLI (BB03 contract).
        status, view, _ = self._request("GET", f"/api/v1/runs/{self.run_id}")
        version = view.get("version", 0)
        status, plan, _ = self._request(
            "POST", f"/api/v1/runs/{self.run_id}/deliver",
            {"expected_version": version, "key": "k", "mode": "plan"},
        )
        self.assertEqual(status, 200, plan)
        status, preview, _ = self._request(
            "POST", f"/api/v1/runs/{self.run_id}/deliver",
            {"expected_version": version, "key": "k", "mode": "preview",
             "delivery_strategy": "winner"},
        )
        self.assertEqual(status, 200, preview)
        self.assertIn("claims_preview", preview)


class R11WebCliParityTests(unittest.TestCase):
    """R11 C3: Web /history/metrics and CLI `arena history` must return the
    SAME payload on the same fixture — one aggregation, one truth."""

    def setUp(self):
        import threading

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.last_headers = {}
        self.cookie = None
        self.csrf = None
        self._seed_fixture()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _request(self, method, path, body=None):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        self.last_headers = dict(resp.getheaders())
        conn.close()
        try:
            return resp.status, json.loads(raw.decode()) if raw else {}, dict(resp.getheaders())
        except json.JSONDecodeError:
            return resp.status, {}, {}

    def _seed_fixture(self):
        from arena.benchmark.golden import _oracle_content_hash, confirm, propose

        proposed = propose(
            self.root, case_id="case-a", version="1.0", input_hash="i" * 64,
            oracle_version="o1", split="dev", claim="The ledger total is 165.00.",
        )
        confirm(
            self.root, case_id="case-a", version="1.0", redaction_confirmed=True,
            authorization_ref="auth-1", reason="human reviewed",
            oracle_reviewed_hash=_oracle_content_hash(proposed),
            channel="cli_tty", actor="human", human_reviewer="operator",
        )
        from arena.benchmark.mappings import confirm_mapping, propose_mapping

        mapping = propose_mapping(
            self.root, track_ref="t1", trial="trial-1", run_id="r1",
            candidate="claude", point_id="case-a@1.0",
        )
        confirm_mapping(
            self.root, mapping_id=mapping["mapping_id"], reviewer="op",
            channel="tty", reviewed_hash="h" * 32, reason="checked",
        )

    def test_web_and_cli_history_payloads_are_identical(self):
        import subprocess
        import sys

        status, _, headers = self._request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.cookie = headers.get("Set-Cookie", "").split(";")[0]
        status, web, _ = self._request("GET", "/api/v1/history/metrics")
        self.assertEqual(status, 200, web)
        # S16: parity must hold for EVERY cohort, not just whichever one happens
        # to be populated. Comparing only one side would let the two surfaces
        # agree on an empty view while disagreeing about the real numbers.
        for cohort_name in ("production", "track"):
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve().parents[3] / "scripts" / "arena.py"),
                 "history", "--cohort", cohort_name, "--root", str(self.root)],
                capture_output=True, text=True, cwd=Path(__file__).resolve().parents[3],
                env={"PYTHONPATH": "scripts", "PATH": "/usr/bin:/bin"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cli = json.loads(proc.stdout)
            web_cohort = next(c for c in web["cohorts"] if c["cohort"] == cohort_name)
            self.assertEqual(
                web_cohort, cli,
                f"Web/CLI diverged for cohort {cohort_name!r}:\nweb={web_cohort}\ncli={cli}",
            )
        # The fixture is a CONTROLLED trial (it names a track and a trial), so
        # its work belongs to the track cohort and must be absent from
        # production — a cohort is a filter, not an output label.
        track = next(c for c in web["cohorts"] if c["cohort"] == "track")
        production = next(c for c in web["cohorts"] if c["cohort"] == "production")
        self.assertEqual(track["tp"], 1)
        self.assertEqual(track["fp"], 0)
        self.assertEqual(track["precision"], 1.0)
        self.assertEqual(
            production["tp"], 0,
            "a controlled trial leaked into the production cohort",
        )
        self.assertEqual(production["active_mappings"], 0)

    def test_confirmed_mapping_without_oracle_is_not_a_false_positive(self):
        # R11 C3b: with no oracle set at all, confirmed mappings are NOT FP.
        from arena.benchmark.aggregation import evaluate
        from arena.benchmark.mappings import confirm_mapping, propose_mapping

        empty = Path(self.tmp.name) / "empty-root"
        empty.mkdir()
        mapping = propose_mapping(
            empty, track_ref="t1", trial="t1", run_id="r1",
            candidate="claude", point_id="P-1",
        )
        confirm_mapping(
            empty, mapping_id=mapping["mapping_id"], reviewer="op",
            channel="tty", reviewed_hash="h" * 32, reason="ok",
        )
        evaluation = evaluate(empty)
        self.assertEqual(evaluation["tp"], 0)
        self.assertEqual(evaluation["fp"], 0, "confirmed mapping became a false positive")
        self.assertIsNone(evaluation["recall"])


if __name__ == "__main__":
    unittest.main()
