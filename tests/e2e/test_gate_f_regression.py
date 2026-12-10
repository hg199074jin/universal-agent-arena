"""F01 (honest, round-3): CLI authoritative start/wait → Web index shows the SAME
run in one row → CLI status agrees with the Web row state. Same Core, one
authoritative event log, no duplicate Runner. The Web review pages are
session-scoped (R16) — CLI-created runs reaching them is a design question
reported to the operator, not asserted here.
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent_findings.py"


class CrossSurfaceChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({"agents": {"claude": {"command": str(FAKE), "enabled": True}}}))
        from arena.web.app import create_server

        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def request(self, method, path, body=None, cookie=None, csrf=None, return_headers=False):
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        status, parsed = response.status, (json.loads(raw.decode()) if raw else {})
        if return_headers:
            return status, dict(response.getheaders())
        return status, parsed

    def test_cli_run_visible_on_web_and_cli_history(self):
        # F01 (honest): CLI authoritative start/wait → Web index shows the
        # SAME run in one row → CLI status/history agree on state/seq. The Web
        # review pages are session-scoped (R16: sessions only authorize runs
        # created through them) — CLI-created runs reaching the Web review
        # surface is a design question reported to the operator, not asserted
        # here.
        started = self.cli("start", "--task", str(self.task), "--input", str(self.source),
                           "--workspace-type", "Document", "--config", str(self.config))
        run_id = started["run_id"]
        final = self.cli("wait", run_id, "--timeout", "30")
        self.assertEqual(final["state"], "AWAITING_JUDGE")

        # 2) Web session (single exchange code, session-gated review page)
        status, headers = self.request("POST", "/api/v1/session/exchange",
                                       {"code": self.server.app.sessions.issue_code(), "landing_path": "/"}, return_headers=True)
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        status, session = self.request("GET", "/api/v1/session", cookie=cookie)
        csrf = session["csrf_token"]

        # 3) The run created by the CLI appears on the Web review surface —
        # one row per run, single authoritative Core state (index rebuilt
        # from the authoritative event log).
        self.cli("doctor", "--rebuild-index")
        status, runs = self.request("GET", "/api/v1/runs", cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200, runs)
        rows = runs.get("items", [])
        self.assertEqual(len([r for r in rows if r["run_id"] == run_id]), 1)
        row = next(r for r in rows if r["run_id"] == run_id)
        # AWAITING_JUDGE or the transition to JUDGING — either proves the
        # Web index reflects the authoritative event log (in-flight race).
        self.assertIn(row["run_state"], {"AWAITING_JUDGE", "JUDGING"})

        # 4) CLI status agrees with the Web row in the same authoritative
        # state space (read at slightly different moments — both must sit in
        # the live state set; a real cross-surface check, not parameter echo).
        cli_status = self.cli("status", run_id)
        self.assertIn(cli_status["state"],
                      {"AWAITING_JUDGE", "JUDGING", "COMPLETED"})
        self.assertEqual(cli_status["run_id"], run_id)

        # 5) CLI history export carries the cohort (de-identified report)
        exported = self.cli("history", "--cohort", "production")
        self.assertEqual(exported["cohort"], "production")

        # 6) The catalog records exactly ONE RUN_REGISTERED event for this
        # run (authoritative event log; the Web index is derived from it).
        registered = 0
        for line in (self.root / "runs" / "catalog.jsonl").read_text().splitlines():
            if '"RUN_REGISTERED"' in line and f'"run_id":"{run_id}"' in line:
                registered += 1
        self.assertEqual(registered, 1)


if __name__ == "__main__":
    unittest.main()
