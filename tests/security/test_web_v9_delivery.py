"""V9 / S23: delivery versions, READY gating, real exports and downloads.

This is the end-to-end contract over the real HTTP server and a real
ClaimSnapshot: preview (no version) -> execute (READY v1) -> Word/Excel/PDF
exports parsed by independent tools -> authenticated download whose bytes match
the recorded hash -> a second version whose predecessor is SUPERSEDED and can
no longer be exported.
"""
import hashlib
import http.client
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from arena.web.app import create_server

from tests.security.test_web_v9_evidence import LEDGER, _finding, build_run

PANDOC = shutil.which("pandoc")
PDFTOTEXT = shutil.which("pdftotext")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DeliveryWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir, self.anchors, self.claims = build_run(
            self.root, "run-v9",
            {"ledger.csv": LEDGER.encode(), "notes.md": b"# Notes\nPayment due within 30 days.\n"},
            [_finding("F001", "P001/P002 \u91cd\u590d\u652f\u4ed8 5000.00 \u5143\u3002",
                      [{"row_id": "r1"}, {"row_id": "r2"}], amount="5000.00")],
        )
        # The frozen scorecard the winner strategy reads.
        judge = self.run_dir / "judge"
        judge.mkdir(parents=True, exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\naccepted\n")
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": "A", "accuracy": 95}))
        # RC07: the delivery gate requires an immutable L3/L4 record. This
        # suite exercises the Web delivery/export mechanics, so it publishes an
        # explicit test_fixture verdict for the reviewed snapshot.
        from arena.review.claims import latest_snapshot
        from arena.review.support import record_support

        snapshot = latest_snapshot(self.run_dir)
        for claim in snapshot["claims"]:
            record_support(
                self.run_dir,
                claim=claim,
                snapshot_sha256=snapshot["snapshot_sha256"],
                support_status="supported",
                sufficiency_status="sufficient",
                reason="explicit test fixture support (delivery mechanics)",
                supporting_refs=[
                    ref.get("anchor_id") for ref in claim.get("evidence_refs") or []
                    if isinstance(ref, dict) and ref.get("anchor_id")
                ],
                checks=[],
                rubric_hash=claim.get("rubric_hash"),
                evaluator_source="test_fixture",
            )
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self.last_headers = {}
        self._login()
        self.server.app.sessions.grant_run(self.cookie.split("=", 1)[1], "run-v9")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    # -- transport -------------------------------------------------------- #
    def request(self, method, path, body=None, cookie=None, csrf=None):
        status, raw = self.request_raw(method, path, body, cookie=cookie, csrf=csrf)
        return status, json.loads(raw.decode()) if raw else {}

    def request_raw(self, method, path, body=None, cookie=None, csrf=None):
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
        return response.status, raw

    def _login(self, grant: bool = True):
        status, _ = self.request(
            "POST", "/api/v1/session/exchange",
            {"code": self.server.app.sessions.issue_code(), "landing_path": "/"},
        )
        self.assertEqual(status, 200)
        cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session", cookie=cookie)
        if grant:
            self.cookie = cookie
            self.csrf = session["csrf_token"]
        return cookie, session["csrf_token"]

    def _run_version(self) -> int:
        _, run = self.request("GET", "/api/v1/runs/run-v9")
        return int(run.get("version") or 0)

    def _decide(self):
        _, claims = self.request("GET", "/api/v1/runs/run-v9/claims")
        claim = claims["claims"][0]
        self.assertEqual(claim["claim_id"], "A:F001")
        status, decision = self.request(
            "POST", "/api/v1/runs/run-v9/decisions",
            {
                "claim_id": "A:F001",
                "decision_type": "accept",
                "reason": "\u64cd\u4f5c\u5458\u6838\u5bf9 P001/P002 \u540e\u63a5\u53d7",
                "snapshot_sha256": claims["snapshot"]["snapshot_sha256"],
                "base_version": 0,
                "expected_version": self._run_version(),
                "idempotency_key": "v9-decide-1",
            },
        )
        self.assertEqual(status, 201, decision)
        return decision

    def _deliver(self, mode: str):
        status, body = self.request(
            "POST", "/api/v1/runs/run-v9/deliver",
            {
                "mode": mode,
                "delivery_strategy": "winner",
                "expected_version": self._run_version(),
                "key": f"deliver-{mode}",
            },
        )
        return status, body

    def _export(self, fmt: str, version: int | None = None) -> dict:
        payload = {
            "expected_version": self._run_version(),
            "key": f"export-{fmt}-{version or 'latest'}",
            "format": fmt,
        }
        if version is not None:
            payload["version"] = version
        status, record = self.request("POST", "/api/v1/runs/run-v9/exports", payload)
        self.assertEqual(status, 201, record)
        return record

    def _download(self, record: dict, cookie=None) -> tuple[int, bytes, str]:
        status, raw = self.request_raw(
            "GET", record["download_url"], cookie=cookie
        )
        return status, raw, self.last_headers.get("Content-Type", "")

    # -- S23 -------------------------------------------------------------- #
    def test_preview_allocates_no_version_and_execute_produces_ready_v1(self):
        self._decide()
        versions_before = self.root / "runs" / "run-v9" / "deliveries"
        status, preview = self._deliver("preview")
        self.assertEqual(status, 200, preview)
        self.assertNotIn("version", preview)
        self.assertFalse((versions_before / "run-v9-v1.json").exists())
        statement = json.dumps(preview["body_claims"], ensure_ascii=False)
        self.assertIn("P001", statement)
        self.assertIn("5000.00", statement)
        self.assertIn("P001", preview["markdown"])
        self.assertEqual(preview["validation"]["valid"], True, preview["validation"])

        status, executed = self._deliver("execute")
        self.assertEqual(status, 201, executed)
        self.assertEqual(executed["state"], "READY")
        self.assertEqual(executed["version"], 1)
        hashes = executed["artifact_hashes"]
        json_artifact = self.run_dir / "deliveries" / "run-v9" / "v1.json"
        md_artifact = self.run_dir / "deliveries" / "run-v9" / "v1.md"
        self.assertEqual(_sha(json_artifact.read_bytes()), hashes["json_file_sha256"])
        self.assertEqual(_sha(md_artifact.read_bytes()), hashes["md_file_sha256"])
        self.assertIn("P001", md_artifact.read_text())
        self.assertIn("5000.00", md_artifact.read_text())

        _, inventory = self.request("GET", "/api/v1/runs/run-v9/deliveries")
        self.assertEqual(len(inventory["versions"]), 1)
        self.assertEqual(inventory["versions"][0]["state"], "READY")
        self.assertTrue(inventory["versions"][0]["exportable"])

        # The version registry also says READY, and the document hash is stable.
        record = json.loads((self.run_dir / "deliveries" / "run-v9-v1.json").read_text())
        self.assertEqual(record["state"], "READY")
        self.assertEqual(record["artifact_hashes"], hashes)

    def test_word_excel_pdf_exports_parse_real_business_content(self):
        self._decide()
        _, executed = self._deliver("execute")
        self.assertEqual(executed["state"], "READY")
        out = self.root / "downloads"
        out.mkdir()
        expected = ("P001", "P002", "5000.00")
        records = {}
        for fmt in ("word", "excel", "pdf"):
            record = self._export(fmt)
            records[fmt] = record
            status, data, content_type = self._download(record)
            self.assertEqual(status, 200, (fmt, data[:200]))
            self.assertEqual(_sha(data), record["sha256"], fmt)
            target = out / record["path"]
            target.write_bytes(data)
            if fmt == "word":
                self.assertIn("wordprocessingml", content_type)
            elif fmt == "excel":
                self.assertIn("spreadsheetml", content_type)
            else:
                self.assertEqual(content_type, "application/pdf")

        if PANDOC:
            text = subprocess.run(
                [PANDOC, str(out / records["word"]["path"]), "-f", "docx", "-t", "plain"],
                check=True, capture_output=True, text=True,
            ).stdout
        else:
            import zipfile

            with zipfile.ZipFile(out / records["word"]["path"]) as archive:
                text = archive.read("word/document.xml").decode()
        for value in expected:
            self.assertIn(value, text, "word export lost the business content")

        import openpyxl

        workbook = openpyxl.load_workbook(out / records["excel"]["path"], read_only=True)
        cells = " ".join(
            str(value) for sheet in workbook.worksheets
            for row in sheet.iter_rows(values_only=True) for value in row if value is not None
        )
        workbook.close()
        for value in expected:
            self.assertIn(value, cells, "excel export lost the business content")

        if PDFTOTEXT:
            pdf_text = subprocess.run(
                [PDFTOTEXT, "-layout", str(out / records["pdf"]["path"]), "-"],
                check=True, capture_output=True, text=True,
            ).stdout
        else:
            import re
            import zlib

            data = (out / records["pdf"]["path"]).read_bytes()
            chunks = []
            for match in re.finditer(rb"stream\r?\n", data):
                end = data.find(b"endstream", match.end())
                raw = data[match.end():end]
                try:
                    content = zlib.decompress(raw)
                except zlib.error:
                    content = raw
                chunks.extend(
                    bytes.fromhex(item.group(1).decode()).decode("utf-16-be")
                    for item in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content)
                )
            pdf_text = "\n".join(chunks)
        for value in expected:
            self.assertIn(value, pdf_text, "pdf export lost the business content")

    def test_a_second_version_supersedes_the_first_and_stale_export_is_refused(self):
        self._decide()
        _, first = self._deliver("execute")
        self.assertEqual(first["version"], 1)
        _, second = self._deliver("execute")
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["state"], "READY")

        _, inventory = self.request("GET", "/api/v1/runs/run-v9/deliveries")
        states = {item["version"]: item["state"] for item in inventory["versions"]}
        self.assertEqual(states, {1: "SUPERSEDED", 2: "READY"})
        self.assertFalse([item["exportable"] for item in inventory["versions"] if item["version"] == 1][0])

        status, body = self.request(
            "POST", "/api/v1/runs/run-v9/exports",
            {
                "expected_version": self._run_version(),
                "key": "export-stale-v1",
                "format": "pdf",
                "version": 1,
            },
        )
        self.assertIn(status, {409, 422}, body)
        self.assertEqual(body["error_code"], "EXPORT_REFUSED")
        self.assertIn("superseded", body["message"])

        record = self._export("pdf", version=2)
        self.assertEqual(record["version"], 2)
        _, data, _ = self._download(record)
        target = self.root / "downloads-v2"
        target.mkdir()
        (target / record["path"]).write_bytes(data)
        if PDFTOTEXT:
            text = subprocess.run(
                [PDFTOTEXT, "-layout", str(target / record["path"]), "-"],
                check=True, capture_output=True, text=True,
            ).stdout
            self.assertIn("P001", text)

    def test_draft_versions_never_become_exportable(self):
        self._decide()
        self._deliver("execute")
        record_path = self.run_dir / "deliveries" / "run-v9-v1.json"
        record = json.loads(record_path.read_text())
        record["state"] = "DRAFT"
        record_path.write_text(json.dumps(record))
        _, inventory = self.request("GET", "/api/v1/runs/run-v9/deliveries")
        # RC03: rewriting the READY record without its frozen event makes the
        # version unverifiable; it is reported CORRUPT, never as a usable DRAFT.
        self.assertEqual(inventory["versions"][0]["state"], "CORRUPT")
        self.assertFalse(inventory["versions"][0]["exportable"])
        status, body = self.request(
            "POST", "/api/v1/runs/run-v9/exports",
            {"expected_version": self._run_version(), "key": "draft-export", "format": "word"},
        )
        self.assertEqual(status, 422, body)
        self.assertIn("record does not match", body["message"].lower())

    def test_download_is_authorized_and_hash_checked(self):
        self._decide()
        self._deliver("execute")
        record = self._export("word")
        status, data, _ = self._download(record)
        self.assertEqual(status, 200)
        self.assertEqual(_sha(data), record["sha256"])

        # A session without a grant to this run cannot download it — or even
        # list its delivery versions.
        other_cookie, _ = self._login(grant=False)
        status, body = self.request("GET", record["download_url"], cookie=other_cookie)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")
        status, body = self.request("GET", "/api/v1/runs/run-v9/deliveries", cookie=other_cookie)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error_code"], "RUN_UNAUTHORIZED")

        # A tampered export artifact is refused instead of being served.
        artifact = self.run_dir / "deliveries" / record["path"]
        artifact.write_bytes(artifact.read_bytes() + b"tamper")
        status, body = self.request("GET", record["download_url"])
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error_code"], "EXPORT_HASH_MISMATCH")

        # The version inventory independently reports the damaged artifact
        # instead of continuing to advertise READY.
        _, inventory = self.request("GET", "/api/v1/runs/run-v9/deliveries")
        self.assertEqual(inventory["versions"][0]["state"], "READY")
        artifact_json = self.run_dir / "deliveries" / "run-v9" / "v1.json"
        artifact_json.write_bytes(artifact_json.read_bytes() + b"tamper")
        _, inventory = self.request("GET", "/api/v1/runs/run-v9/deliveries")
        self.assertEqual(inventory["versions"][0]["state"], "TAMPERED")
        self.assertFalse(inventory["versions"][0]["exportable"])

    def test_export_record_with_traversing_path_is_refused(self):
        self._decide()
        self._deliver("execute")
        exports_dir = self.run_dir / "deliveries" / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        payload = b"escaped"
        (self.root / "escape.bin").write_bytes(payload)
        forged = {
            "export_id": "Xforged",
            "run_id": "run-v9",
            "delivery_id": "run-v9",
            "version": 1,
            "format": "pdf",
            "path": "../../escape.bin",
            "sha256": _sha(payload),
        }
        (exports_dir / "Xforged.json").write_text(json.dumps(forged))
        status, body = self.request("GET", "/api/v1/runs/run-v9/exports/Xforged")
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error_code"], "EXPORT_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
