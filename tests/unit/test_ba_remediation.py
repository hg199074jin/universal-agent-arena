"""Gate B-a remediation regressions: P1-2..P1-5 and gating P2 fixes."""
import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from arena.eligibility import worker_eligible
from arena.evidence.anchors import render_readable_view
from arena.evidence.checks import check_existence, record_check, resolve_evidence_root
from arena.evidence.formats import MAX_PDF_PAGES, csv_reader, pdf_text, read_xlsx
from arena.evidence.ingest import ingest_snapshot
from arena.review.evidence import run_evidence_judge
from arena.review.rule import run_rule_judge
from arena.review.rubric import build_rubric
from arena.schema import validate_worker_result
from arena.verification import inject_acceptance_fixture


class ReviewBudgetTests(unittest.TestCase):
    """P1-2: anchors are not judge requests; csv presence is not a duplicate."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        self.files = [{"file_id": f"F{i}", "parse_status": "parsed", "type": "text"} for i in range(40)]
        self.files.append({"file_id": "Fcsv", "parse_status": "parsed", "type": "csv"})
        self.anchors = {f"A{i:016x}": {"anchor_id": f"A{i:016x}", "locator_type": "text"} for i in range(40)}
        self.anchors["Acsv"] = {"anchor_id": "Acsv", "locator_type": "csv"}
        self.summary = {"input_snapshot_id": "snap", "files": self.files, "checks": []}
        (evidence / "manifest-summary.json").write_text(json.dumps(self.summary))
        (evidence / "anchors.json").write_text(json.dumps(self.anchors))

    def tearDown(self):
        self.tmp.cleanup()

    def test_large_document_does_not_exhaust_judge_request_budget(self):
        report = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=16)
        self.assertFalse(report["incomplete"])
        self.assertLessEqual(report["requests"], 16)

    def test_csv_evidence_alone_is_not_a_duplicate_finding(self):
        report = run_evidence_judge(self.run_dir, max_ref_checks=8)
        self.assertFalse(report["duplicate_payment_evidence"])

    def test_rejected_duplicate_check_is_the_duplicate_finding(self):
        self.summary["checks"] = [
            {"status": "rejected", "reason": "identical transaction identity repeated (duplicate payment)"}
        ]
        (self.run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps(self.summary))
        report = run_evidence_judge(self.run_dir, max_ref_checks=8)
        self.assertTrue(report["duplicate_payment_evidence"])


class PostrunEligibilityTests(unittest.TestCase):
    """P1-3: isolated post-run failure/timeout overrides an earlier pass."""

    def _eligible(self, postrun):
        return worker_eligible(
            status="SUCCESS",
            schema_valid=True,
            verification_status="PASSED",
            cleanup_verified=True,
            integrity_ok=True,
            workspace_type="Build",
            postrun_verification=postrun,
        )

    def test_postrun_failure_is_ineligible(self):
        result = self._eligible({"status": "FAILED"})
        self.assertFalse(result["eligible"])
        self.assertIn("POSTRUN_ACCEPTANCE_FAILED", result["reasons"])

    def test_postrun_timeout_is_ineligible(self):
        result = self._eligible({"status": "TIMEOUT"})
        self.assertFalse(result["eligible"])
        self.assertIn("POSTRUN_TIMEOUT", result["reasons"])

    def test_postrun_pass_keeps_eligibility(self):
        self.assertTrue(self._eligible({"status": "PASSED"})["eligible"])


class DeliveryVersioningTests(unittest.TestCase):
    """P1-4: re-decision yields a new immutable version, supersedes the old,
    and emits DELIVERY_VALIDATED."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        judge = self.run_dir / "judge"
        judge.mkdir()
        (judge / "verdict.md").write_text("# Verdict\n")
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": "A", "accuracy": 90}))
        self.run_dir.joinpath("manifest.json").write_text(json.dumps({"workspace_type": "Document"}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_build_supersedes_first_and_validates(self):
        from arena.delivery.synthesis import build_delivery
        from arena.delivery.version import RunContext

        context = RunContext(self.run_dir)
        first = build_delivery(context, delivery_id="d1", delivery_strategy="winner")
        second = build_delivery(context, delivery_id="d1", delivery_strategy="fusion")
        self.assertEqual(first["version"], 1)
        self.assertEqual(second["version"], 2)
        self.assertTrue((self.run_dir / "deliveries" / "d1-v1-superseded.json").exists())
        self.assertTrue((self.run_dir / "deliveries" / "d1" / "v1.md").exists())
        self.assertTrue((self.run_dir / "deliveries" / "d1" / "v2.json").exists())
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        kinds = [event["kind"] for event in events]
        self.assertEqual(kinds.count("DELIVERY_VALIDATED"), 2)
        self.assertEqual(kinds.count("DELIVERY_VERSION_SUPERSEDED"), 1)


class WorkerResultAnchorTests(unittest.TestCase):
    """P1-5: evidence_refs[].anchor_id is schema-legal in schema 1.0."""

    def test_anchor_id_reference_validates(self):
        schema_path = Path(__file__).resolve().parents[2] / "schemas" / "worker-result.schema.json"
        schema = json.loads(schema_path.read_text())
        result = {
            "schema_version": "1.0",
            "summary": "ok",
            "findings": [
                {
                    "finding_id": "f1",
                    "statement": "s",
                    "kind": "fact",
                    "evidence_refs": [
                        {
                            "relative_path": "notes.md",
                            "locator": "anchor:A0123456789abcdef",
                            "excerpt_or_value": "x",
                            "anchor_id": "A0123456789abcdef",
                            "input_snapshot_id": "snap",
                        }
                    ],
                    "reasoning": "r",
                    "counter_evidence": [],
                    "limitations": [],
                    "severity": "minor",
                    "confidence": 0.9,
                    "follow_up": "",
                }
            ],
            "assumptions": [],
            "unresolved_questions": [],
            "recommendations": [],
        }
        validate_worker_result(result, schema)


class FormatHonestyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_xlsx_cached_kind_selects_formula_cached_values(self):
        import zipfile

        path = self.root / "book.xlsx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<sheetData><row r="2"><c r="A2"><f>SUM(B1)</f><v>10</v></c></row></sheetData></worksheet>',
            )
        parsed = read_xlsx(path, sheet=None, a1_range="A2", cell_kind="cached")
        self.assertTrue(parsed.ok)
        self.assertIn("A2=10", parsed.text)
        self.assertNotIn("SUM", parsed.text)

    def test_pdf_marks_document_wide_scope_as_limitation(self):
        import zlib

        path = self.root / "doc.pdf"
        stream = zlib.compress(b"BT (Hello) Tj ET")
        payload = ("%%PDF-1.4\n1 0 obj<</Type/Page>>endobj\n2 0 obj<</Length %d>>stream\n" % len(stream)).encode()
        path.write_bytes(payload + stream + b"\nendstream\nendobj\n%%EOF")
        parsed = pdf_text(path, page=1)
        self.assertTrue(parsed.ok)
        self.assertTrue(any("document-wide" in limitation for limitation in parsed.coverage_limitations))

    def test_pdf_page_cap_is_enforced(self):
        path = self.root / "many.pdf"
        path.write_bytes(b"%PDF-1.4\n" + b"/Type/Page " * (MAX_PDF_PAGES + 1) + b"\n%%EOF")
        parsed = pdf_text(path, page=1)
        self.assertFalse(parsed.ok)
        self.assertEqual(parsed.parse_status, "unsupported")

    def test_view_is_0600_and_capped(self):
        view_dir = self.root / "view"
        sources = [
            {"file_id": "F1", "relative_path": "big.txt", "view_kind": "text", "text": "x" * (3 * 1024 * 1024)}
        ]
        render_readable_view(view_dir, sources)
        view = view_dir / "F1.md"
        if os.name != "nt":  # POSIX mode bits are not enforced on Windows
            self.assertEqual(stat.S_IMODE(view.stat().st_mode), 0o600)
        self.assertLessEqual(view.stat().st_size, 2 * 1024 * 1024)
        self.assertTrue(any("truncated" in limitation for limitation in sources[0]["coverage_limitations"]))

    def test_csv_row_id_parity_with_ingest(self):
        source = self.root / "src"
        source.mkdir()
        (source / "t.csv").write_text("name,amount\nalice,10\nbob,20\n")
        snapshot = ingest_snapshot(self.root / "runs" / "r1", source)
        anchor = next(a for a in snapshot.anchors.values() if a["locator_payload"]["row_id"] == "r1")
        parsed = csv_reader(source / "t.csv", row_id="r1")
        self.assertEqual(parsed.excerpt_or_value, anchor["excerpt_or_value"])

    def test_fixture_hash_binds_contents_not_names(self):
        one = self.root / "one"
        two = self.root / "two"
        one.mkdir()
        two.mkdir()
        (one / "acceptance.sh").write_text("exit 0\n")
        (two / "acceptance.sh").write_text("exit 1\n")
        target_one = self.root / "t1"
        target_two = self.root / "t2"
        target_one.mkdir()
        target_two.mkdir()
        first = inject_acceptance_fixture(target_one, one)
        second = inject_acceptance_fixture(target_two, two)
        self.assertNotEqual(first["fixture_hash"], second["fixture_hash"])


class EvidenceRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_resolves_against_frozen_snapshot(self):
        run_dir = self.root / "runs" / "run-1"
        snapshot = run_dir / "workers" / "claude" / "snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "module.py").write_text("x = 1\n")
        (run_dir / "manifest.json").write_text(json.dumps({"workspace_type": "Build", "source_root": "/nonexistent"}))
        self.assertEqual(resolve_evidence_root(run_dir, "module.py"), snapshot)

    def test_check_recording_persists_and_emits_event(self):
        run_dir = self.root / "runs" / "run-2"
        (run_dir / "evidence").mkdir(parents=True)
        (run_dir / "events.jsonl").write_text("")
        check = check_existence(anchor_id="A1", relative_path="x.csv", source_hash="0" * 64, root=self.root)
        record_check(run_dir, check)
        self.assertTrue((run_dir / "evidence" / "checks.jsonl").exists())
        events = [json.loads(line) for line in (run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["kind"], "CHECK_COMPLETED")
        self.assertEqual(events[-1]["visibility"], "private")


if __name__ == "__main__":
    unittest.main()
