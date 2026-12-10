"""V9 / S22: the evidence workbench over a REAL ClaimSnapshot.

The run directory is built from a real ingest + frozen candidate + snapshot_v1.
The HTTP server is the real one. The tests click through the same endpoints the
page uses: claims -> anchored preview -> L1-L4 checks -> a versioned decision,
with the forbidden legacy worker glob and cross-run leakage checked as
negatives.
"""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.evidence.ingest import ingest_snapshot
from arena.review.claims import snapshot_v1
from arena.runtime.events import append
from arena.web.app import create_server

LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
"""


def _finding(finding_id: str, statement: str, refs: list[dict], *, amount: str | None = None) -> dict:
    return {
        "finding_id": finding_id,
        "statement": statement,
        "kind": "fact",
        "subject": statement[:20],
        "period": None,
        "amount_decimal": amount,
        "evidence_refs": refs,
        "reasoning": "synthetic",
        "counter_evidence": [],
        "limitations": [],
        "severity": "high",
        "confidence": 0.9,
        "follow_up": "none",
    }


def build_run(root: Path, name: str, files: dict[str, bytes], findings: list[dict]) -> tuple[Path, dict, dict]:
    """A real run directory: frozen source -> anchors -> frozen candidate -> v1."""
    run_dir = root / "runs" / name
    run_dir.mkdir(parents=True)
    source = root / f"source-{name}"
    source.mkdir()
    for relative, payload in files.items():
        destination = source / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    snapshot = ingest_snapshot(run_dir, source)
    anchors = snapshot.anchors
    by_row = {
        (anchor.get("locator_payload") or {}).get("row_id"): anchor_id
        for anchor_id, anchor in anchors.items()
        if (anchor.get("locator_payload") or {}).get("row_id")
    }
    resolved_findings = []
    for finding in findings:
        item = json.loads(json.dumps(finding))
        for ref in item["evidence_refs"]:
            if ref.get("row_id"):
                anchor_id = by_row[ref["row_id"]]
                anchor = anchors[anchor_id]
                ref.update({
                    "anchor_id": anchor_id,
                    "relative_path": anchor["locator_payload"]["path"],
                    "locator": f"row {ref['row_id']}",
                    "excerpt_or_value": anchor["excerpt_or_value"],
                })
                ref.pop("row_id", None)
        resolved_findings.append(item)
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "schema_version": "1.0", "summary": "synthetic",
        "findings": resolved_findings,
        "assumptions": [], "unresolved_questions": [], "recommendations": [],
    }))
    (run_dir / "manifest.json").write_text(json.dumps({
        "run_id": name, "state": "AWAITING_JUDGE", "run_state": "JUDGING",
        "race_type": "Mission", "workspace_type": "Document", "review_depth": "Standard",
        "blind_state": "SEALED", "strategy": "review", "source_root": str(source),
        "workers": {"claude": {
            "status": "SUCCESS", "eligible": True, "current_attempt_id": "a-claude",
        }},
        "integrity_events": [],
    }))
    (run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
    append(
        run_dir / "events.jsonl", "RESULT_FROZEN",
        {"attempt_id": "a-claude", "eligible": True},
        idempotency_key="result-frozen:a-claude", run_id=name,
    )
    claims = snapshot_v1(run_dir)
    return run_dir, anchors, claims


class EvidenceWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        find_refs = [{"row_id": "r1"}, {"row_id": "r2"}]
        self.run_dir, self.anchors, self.claims = build_run(
            self.root, "run-a",
            {"ledger.csv": LEDGER.encode(), "notes.md": b"# Notes\nPayment due within 30 days.\n"},
            [_finding("F001", "P001/P002 重复支付 5000.00 元。", find_refs, amount="5000.00")],
        )
        self.row_anchor = {
            (anchor.get("locator_payload") or {}).get("row_id"): anchor_id
            for anchor_id, anchor in self.anchors.items()
        }
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self._login()
        self._grant("run-a")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------- #
    def request(self, method, path, body=None, cookie=None, csrf=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        token = cookie if cookie is not None else self.cookie
        if token:
            headers["Cookie"] = token
        csrf_token = csrf if csrf is not None else self.csrf
        if csrf_token:
            headers["X-CSRF-Token"] = csrf_token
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

    def _grant(self, run_id: str):
        self.server.app.sessions.grant_run(self.cookie.split("=", 1)[1], run_id)

    def _run_version(self, run_id: str) -> int:
        status, body = self.request("GET", f"/api/v1/runs/{run_id}")
        self.assertEqual(status, 200, body)
        return int(body.get("version") or 0)

    # -- S22 -------------------------------------------------------------- #
    def test_claims_come_from_the_snapshot_with_real_amounts_and_anchors(self):
        status, body = self.request("GET", "/api/v1/runs/run-a/claims")
        self.assertEqual(status, 200, body)
        self.assertFalse(body["legacy_unverified"])
        self.assertEqual(body["snapshot"]["snapshot_sha256"], self.claims["snapshot_sha256"])
        claim = body["claims"][0]
        self.assertEqual(claim["claim_id"], "A:F001")
        self.assertEqual(claim["amount_decimal"], "5000.00")
        anchor_ids = [ref["anchor_id"] for ref in claim["evidence_refs"]]
        self.assertEqual(anchor_ids, [self.row_anchor["r1"], self.row_anchor["r2"]])
        self.assertTrue(all(ref["content_hash"] for ref in claim["evidence_refs"]))

    def test_clicking_the_claim_previews_p001_and_p002_with_context(self):
        for row_id, expected in (("r1", "P001"), ("r2", "P002")):
            anchor_id = self.row_anchor[row_id]
            anchor = self.anchors[anchor_id]
            url = (
                f"/api/v1/runs/run-a/artifacts/{anchor['file_id']}/preview"
                f"?anchor_id={anchor_id}"
            )
            status, body = self.request("GET", url)
            self.assertEqual(status, 200, body)
            self.assertTrue(body["supported"], body)
            self.assertEqual(body["locator_payload"]["row_id"], row_id)
            self.assertIn(expected, body["text"])
            self.assertIn("5000.00", body["text"])
            self.assertIn("header:", body["context"])
            self.assertEqual(body["content_hash"], anchor["content_hash"])

    def test_the_right_pane_has_l1_to_l4_with_real_reasons(self):
        _, body = self.request("GET", "/api/v1/runs/run-a/claims")
        checks = body["claims"][0]["checks"]
        by_layer = {check["layer"]: check for check in checks}
        self.assertEqual(set(by_layer), {"L1", "L2", "L3", "L4"})
        self.assertEqual(by_layer["L1"]["status"], "verified")
        self.assertEqual(by_layer["L2"]["status"], "verified")
        self.assertEqual(by_layer["L3"]["support_status"], "supported")
        self.assertEqual(by_layer["L4"]["sufficiency_status"], "sufficient")
        self.assertTrue(by_layer["L3"]["reason"])
        self.assertTrue(by_layer["L1"]["rule_version"])

    def test_a_decision_is_versioned_idempotent_and_evented(self):
        snapshot_sha = self.claims["snapshot_sha256"]
        version = self._run_version("run-a")
        payload = {
            "claim_id": "A:F001",
            "decision_type": "accept",
            "reason": "操作员核对 P001/P002 后接受",
            "snapshot_sha256": snapshot_sha,
            "base_version": 0,
            "expected_version": version,
            "idempotency_key": "decide-key-1",
        }
        status, first = self.request("POST", "/api/v1/runs/run-a/decisions", payload)
        self.assertEqual(status, 201, first)
        self.assertEqual(first["version"], 1)
        self.assertEqual(first["snapshot_sha256"], snapshot_sha)

        # A retry with the SAME key returns the original record even though the
        # run seq moved on (the request's expected_version is now stale).
        status, replay = self.request("POST", "/api/v1/runs/run-a/decisions", payload)
        self.assertEqual(status, 201, replay)
        self.assertEqual(replay["decision_id"], first["decision_id"])
        self.assertEqual(replay["version"], 1)

        # The same key with different content is a conflict, not a new version.
        conflict = dict(payload, reason="different reason")
        status, body = self.request("POST", "/api/v1/runs/run-a/decisions", conflict)
        self.assertEqual(status, 409)
        self.assertEqual(body["error_code"], "IDEMPOTENCY_CONFLICT")

        # A new key advances the version.
        advanced = dict(
            payload, reason="修订理由", base_version=1,
            expected_version=self._run_version("run-a"), idempotency_key="decide-key-2",
        )
        status, second = self.request("POST", "/api/v1/runs/run-a/decisions", advanced)
        self.assertEqual(status, 201, second)
        self.assertEqual(second["version"], 2)

        decisions = [
            json.loads(line) for line in
            (self.run_dir / "decisions.jsonl").read_text().splitlines() if line.strip()
        ]
        self.assertEqual(len(decisions), 2)
        kinds = [
            json.loads(line)["kind"] for line in
            (self.run_dir / "events.jsonl").read_text().splitlines() if line.strip()
        ]
        self.assertEqual(kinds.count("DECISION_RECORDED"), 2)

        _, claims = self.request("GET", "/api/v1/runs/run-a/claims")
        claim = claims["claims"][0]
        self.assertEqual(claim["decision"]["version"], 2)
        self.assertEqual(claim["decision"]["reason"], "修订理由")

    def test_a_pack_of_pdf_xlsx_is_reported_unsupported_not_fabricated(self):
        import io
        import zipfile

        pdf_bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")
        runt, _, _ = build_run(
            self.root, "run-binary",
            {"blob.pdf": pdf_bytes, "book.xlsx": buffer.getvalue(), "notes.md": b"# ok\nfine\n"},
            [],
        )
        self._grant("run-binary")
        summary = json.loads((runt / "evidence" / "manifest-summary.json").read_text())
        for relative in ("blob.pdf", "book.xlsx"):
            entry = next(item for item in summary["files"] if item["relative_path"] == relative)
            self.assertEqual(entry["parse_status"], "unsupported")
            status, body = self.request(
                "GET", f"/api/v1/runs/run-binary/artifacts/{entry['file_id']}/preview"
            )
            self.assertEqual(status, 200, body)
            self.assertFalse(body["supported"])
            self.assertEqual(body["parse_status"], "unsupported")
            self.assertNotIn("locator_payload", body)
            self.assertTrue(body["coverage_limitations"])

    def test_cross_run_same_anchor_id_never_mixes_content(self):
        # Same relative path, same line length -> the SAME anchor id, but the
        # preview must resolve against the requested run's frozen copy.
        _, _, _ = build_run(
            self.root, "run-alpha", {"notes.md": b"alpha 1234\n"}, [],
        )
        _, _, _ = build_run(
            self.root, "run-bravo", {"notes.md": b"bravo 1234\n"}, [],
        )
        self._grant("run-alpha")
        self._grant("run-bravo")

        def first_anchor(run_id: str) -> tuple[str, str]:
            summary = json.loads(
                (self.root / "runs" / run_id / "evidence" / "manifest-summary.json").read_text()
            )
            anchors = json.loads(
                (self.root / "runs" / run_id / "evidence" / "anchors.json").read_text()
            )
            anchor_id = sorted(anchors)[0]
            return anchor_id, summary["files"][0]["file_id"]

        anchor_a, file_a = first_anchor("run-alpha")
        anchor_b, file_b = first_anchor("run-bravo")
        self.assertEqual(anchor_a, anchor_b)
        self.assertEqual(file_a, file_b)
        _, alpha = self.request("GET", f"/api/v1/runs/run-alpha/artifacts/{file_a}/preview?anchor_id={anchor_a}")
        _, bravo = self.request("GET", f"/api/v1/runs/run-bravo/artifacts/{file_b}/preview?anchor_id={anchor_b}")
        self.assertIn("alpha", alpha["text"])
        self.assertIn("bravo", bravo["text"])
        self.assertNotIn("bravo", alpha["text"])


if __name__ == "__main__":
    unittest.main()
