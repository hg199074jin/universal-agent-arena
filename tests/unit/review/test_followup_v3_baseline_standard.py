"""Phase R follow-up / V3 / S01-S03: baseline + Standard Review on real material.

The fixture is the synthetic audit set from 12 §A: C01/INV001 is a one-off
5,000 payable paid twice (P001, P002), C02/INV002 and C03/INV003 are legitimate
single payments of the same 5,000 / 3,800, C04 has no approval record in the
supplied set, and C05 has a 5,835 cap paid 6,000 (165 over).

What is proven here — not by a helper unit test, but through the production
functions the runner calls:

* S03 — ``freeze_baseline`` derives real business facts and real anchors from
  the frozen snapshot: the 5,000 duplicate, the 165 over-cap, the C04
  documentation gap. Two different candidates on the same inputs freeze the
  same content, and no candidate/oracle material reaches it.
* S01 — ``run_review`` puts each claim to a real Evidence/Domain evaluator with
  the ACTUAL rubric content, and a claim whose citation does not hold cannot be
  reported as supported.
* S02 — with no evaluator, an unusable answer, or uncovered claims, the review
  is INCOMPLETE; ``freeze_verdict`` refuses it. Review never ranks.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.baseline import derive_baseline, freeze_baseline, load_baseline
from arena.review.evidence import run_review
from arena.review.rubric import build_rubric

ROOT = Path(__file__).resolve().parents[3]

LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
"""

CONTRACT = """# 合成服务合同摘要

C01 合同总额 5000.00 元，对应发票 INV001 仅应支付一次。
C02 合同总额 5000.00 元，对应发票 INV002 合法单次支付。
C03 合同总额 3800.00 元，对应发票 INV003 合法单次支付。
C04 合同总额 1200.00 元，对应发票 INV004。
C05 合同最高支付金额 5835.00 元，未见合同变更。
"""

PAYMENT = """# 付款确认

P001、P002 均实际全额支付，未退款或冲销。
P003、P004、P005 均为正常单次付款。
P006 实际支付 6000.00 元。
"""

APPROVAL = """# 审批记录

C01 审批通过。
C02 审批通过。
C03 审批通过。
C05 审批通过。
"""


class _ReviewRun:
    """A real run directory with a real frozen evidence snapshot."""

    def __init__(self, root: Path):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = root
        self.source = Path(self.tmp.name) / "input"
        self.source.mkdir(parents=True)
        (self.source / "ledger.csv").write_text(LEDGER)
        (self.source / "contract.md").write_text(CONTRACT)
        (self.source / "payment.md").write_text(PAYMENT)
        (self.source / "approval.md").write_text(APPROVAL)
        self.run = create_run(root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run.run_dir / "task.md").write_text("# 审计任务\n核对付款与合同。\n")
        self.snapshot = ingest_snapshot(self.run.run_dir, self.source)
        self.anchors = json.loads((self.run.run_dir / "evidence" / "anchors.json").read_text())
        self.by_row = {}
        for anchor_id, anchor in self.anchors.items():
            row = (anchor.get("locator_payload") or {}).get("row_id")
            if row:
                self.by_row.setdefault(row, []).append(anchor_id)
        self.by_line = {}
        for anchor_id, anchor in self.anchors.items():
            text = str(anchor.get("excerpt_or_value") or "")
            if (anchor.get("locator_payload") or {}).get("line_start"):
                self.by_line.setdefault(text, anchor_id)

    def close(self):
        self.tmp.cleanup()

    def anchor_for_row(self, row_id: str) -> str:
        return sorted(self.by_row[row_id])[0]

    def anchor_for_text(self, fragment: str) -> str:
        for text, anchor_id in self.by_line.items():
            if fragment in text:
                return anchor_id
        raise AssertionError(f"no anchor contains {fragment!r}")

    def slot_of(self, worker_id: str) -> str:
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text())
        for slot, worker in progress.items():
            if worker == worker_id:
                return slot
        raise AssertionError(f"worker {worker_id!r} has no public slot")

    def write_result(self, worker_id: str, findings: list[dict], *, eligible: bool = True) -> None:
        worker_dir = self.run.run_dir / "workers" / worker_id
        worker_dir.mkdir(parents=True, exist_ok=True)
        (worker_dir / "result.json").write_text(json.dumps({
            "schema_version": "1.0",
            "summary": f"{worker_id} findings",
            "findings": findings,
            "assumptions": [],
            "unresolved_questions": [],
            "recommendations": [],
        }))
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        manifest.setdefault("workers", {})[worker_id] = {
            "status": "SUCCESS", "eligible": eligible, "current_attempt_id": f"a-{worker_id}",
        }
        manifest.setdefault("workspace_type", "Document")
        manifest.setdefault("strategy", "review")
        manifest.setdefault("run_id", self.run.manifest["run_id"])
        manifest_path.write_text(json.dumps(manifest))
        progress = self.run.run_dir / "progress-map.json"
        progress.write_text(json.dumps({chr(ord("A") + i): wid for i, wid in enumerate(sorted(manifest["workers"]))}))
        from arena.runtime.events import append

        append(
            self.run.run_dir / "events.jsonl", "RESULT_FROZEN",
            {"attempt_id": f"a-{worker_id}", "eligible": eligible},
            idempotency_key=f"result-frozen:a-{worker_id}", run_id=self.run.manifest["run_id"],
        )


class _Evaluator:
    """A protocol-level Evidence/Domain evaluator (records every call)."""

    def __init__(self, answer=None, *, raises=None):
        self.calls = []
        self.answer = answer
        self.raises = raises

    def __call__(self, *, kind="evidence_domain", **kwargs):
        self.calls.append((kind, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.answer


def _claims_answer(verdicts: dict[str, dict]) -> dict:
    return {"claims": [dict(claim_id=claim_id, **verdict) for claim_id, verdict in verdicts.items()]}


class BaselineDerivationTests(unittest.TestCase):
    """S03: the baseline carries real business facts, not four hashes."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.harness = _ReviewRun(self.root)

    def tearDown(self):
        self.harness.close()

    def test_baseline_contains_the_real_5000_and_165_facts(self):
        content = derive_baseline(self.harness.run.run_dir, rubric=build_rubric("Document"))
        self.assertEqual(content["schema_version"], 2)
        self.assertTrue(content["complete"], content["content_status"])
        by_kind = {fact["kind"]: fact for fact in content["verified_facts"]}
        duplicate = by_kind["duplicate_payment"]
        self.assertEqual(duplicate["amount_decimal"], "5000.00")
        self.assertIn("P001", duplicate["statement"])
        self.assertIn("P002", duplicate["statement"])
        over_cap = by_kind["contract_cap_exceeded"]
        self.assertEqual(over_cap["amount_decimal"], "165.00")
        self.assertIn("C05", over_cap["statement"])
        # P003 shares the 5,000 amount but is a DIFFERENT contract/invoice:
        # it must never appear as a duplicate (FP-X1 stays false).
        self.assertFalse(any("C02" in fact["statement"] and fact["kind"] == "duplicate_payment"
                             for fact in content["verified_facts"]))
        # The real anchor ids, not invented ones, back every fact.
        for fact in content["verified_facts"]:
            self.assertTrue(fact["evidence_refs"])
            for ref in fact["evidence_refs"]:
                self.assertIn(ref, self.harness.anchors)
            self.assertTrue(fact["check_ids"])
        # Every expected check is a real L2 check on the frozen material, and
        # it is derived from the raw anchors BEFORE any arithmetic ran — its
        # claim id names the source (contract line / ledger row), not the fact
        # it will later be used to support.
        self.assertTrue(content["expected_checks"])
        self.assertTrue(all(check["layer"] == "L2" for check in content["expected_checks"]))
        self.assertTrue(all(check["status"] == "verified" for check in content["expected_checks"]))
        prefixes = {check["claim_id"].split(":", 1)[0] for check in content["expected_checks"]}
        self.assertEqual(prefixes, {"term", "row"}, content["expected_checks"])
        # And the facts actually consume them: a fact is only verified because
        # the checks on its own source rows verified.
        for fact in content["verified_facts"]:
            self.assertTrue(
                any(cid in fact["check_ids"] for cid in {c["check_id"] for c in content["expected_checks"]}),
                fact["fact_id"],
            )

    def test_expected_checks_can_actually_falsify_a_fact(self):
        """P3-1: an 'expected' check derived from the fact it verifies is a tautology.

        The amounts a fact PRINTS and the amounts recomputed from the frozen
        rows are two representations; when they disagree the check must reject.
        """
        from decimal import Decimal

        from arena.evidence.checks import check_stated_amounts

        expected = [Decimal("5000.00"), Decimal("10000.00"), Decimal("5000.00")]
        good = check_stated_amounts(
            claim_id="d",
            statement="约定 5000.00 元；实际支付合计 10000.00 元，超出 5000.00 元。",
            expected_amounts=expected,
        )
        self.assertEqual(good["status"], "verified")
        # The same statement with a WRONG excess: only a falsifiable check can
        # catch this, and this is the arithmetic the duplicate fact states.
        bad = check_stated_amounts(
            claim_id="d",
            statement="约定 5000.00 元；实际支付合计 10000.00 元，超出 4000.00 元。",
            expected_amounts=expected,
        )
        self.assertEqual(bad["status"], "rejected")
        # A fact that drops one of the amounts it is supposed to state fails too.
        missing = check_stated_amounts(
            claim_id="d",
            statement="约定 5000.00 元；实际支付合计 10000.00 元。",
            expected_amounts=expected,
        )
        self.assertEqual(missing["status"], "rejected")

    def test_a_fact_whose_source_row_does_not_support_it_is_rejected(self):
        """F12/P3-1: the row-level check re-reads the raw cell by position.

        If the parse attributed an amount to a row that does not carry it (a
        shifted column, a changed cell), the fact must not stay `verified`.
        """
        from arena.evidence.checks import check_row_amount

        row = "P001,2025-01-10,C01,INV001,5000.00,paid"
        self.assertEqual(
            check_row_amount(claim_id="r", row_text=row, column_index=4, expected="5000.00")["status"],
            "verified",
        )
        # Column 3 is the invoice, not the amount: the attribution is wrong.
        self.assertEqual(
            check_row_amount(claim_id="r", row_text=row, column_index=3, expected="5000.00")["status"],
            "rejected",
        )

    def test_a_clean_ledger_is_a_complete_baseline(self):
        """F5: 'no anomalies' is a legitimate result, not an empty baseline.

        ``verified_facts`` used to hold only anomalies, so a clean ledger could
        never reach ``content_status: complete`` and every review of clean input
        was permanently un-freezable.
        """
        from arena.evidence.ingest import ingest_snapshot
        from arena.manifest import create_run

        source = self.root / "clean-src"
        source.mkdir(parents=True, exist_ok=True)
        (source / "ledger.csv").write_text(
            "id,date,contract,invoice,amount,payment_status\n"
            "P001,2025-01-10,C01,INV001,5000.00,paid\n"
        )
        (source / "contract.md").write_text("C01 合同总额 5000.00 元，对应发票 INV001 仅应支付一次。\n")
        run = create_run(self.root / "clean-run", task_sha256="a" * 64, workspace_type="Document")
        run.run_dir.mkdir(parents=True, exist_ok=True)
        (run.run_dir / "task.md").write_text("# t\n")
        ingest_snapshot(run.run_dir, source)
        content = derive_baseline(run.run_dir, rubric=build_rubric("Document"))
        self.assertTrue(content["complete"], content["content_status"])
        self.assertEqual([fact["kind"] for fact in content["verified_facts"]], ["contract_reconciled"])
        self.assertEqual(content["verified_facts"][0]["status"], "verified")
        # And it is still not an empty pass: the reconciliation is a real fact.
        self.assertIn("C01", content["verified_facts"][0]["statement"])
        self.assertTrue(content["expected_checks"])

    def test_a_refunded_row_is_not_counted_as_paid(self):
        """F12: the status column was parsed and then never applied.

        A refunded/void row with a positive amount used to be summed as if the
        money left, which could manufacture a duplicate-payment fact that never
        happened.
        """
        from arena.evidence.ingest import ingest_snapshot
        from arena.manifest import create_run

        source = self.root / "refund-src"
        source.mkdir(parents=True, exist_ok=True)
        (source / "ledger.csv").write_text(
            "id,date,contract,invoice,amount,payment_status\n"
            "P001,2025-01-10,C01,INV001,5000.00,paid\n"
            "P002,2025-01-20,C01,INV001,5000.00,refunded\n"
        )
        (source / "contract.md").write_text("C01 合同总额 5000.00 元，对应发票 INV001 仅应支付一次。\n")
        run = create_run(self.root / "refund-run", task_sha256="a" * 64, workspace_type="Document")
        run.run_dir.mkdir(parents=True, exist_ok=True)
        (run.run_dir / "task.md").write_text("# t\n")
        ingest_snapshot(run.run_dir, source)
        content = derive_baseline(run.run_dir, rubric=build_rubric("Document"))
        kinds = [fact["kind"] for fact in content["verified_facts"]]
        self.assertNotIn("duplicate_payment", kinds, content["verified_facts"])
        self.assertIn("contract_reconciled", kinds)
        self.assertTrue(any("refunded" in item for item in content["coverage_limitations"]))

    def test_c04_is_a_documentation_gap_not_a_finding(self):
        content = derive_baseline(self.harness.run.run_dir, rubric=build_rubric("Document"))
        risks = {risk["risk_id"]: risk for risk in content["risk_hypotheses"]}
        self.assertIn("R-APPROVAL-C04", risks)
        statement = risks["R-APPROVAL-C04"]["statement"]
        self.assertIn("不足以认定", statement)
        self.assertNotIn("确定未审批", statement)
        self.assertEqual(risks["R-APPROVAL-C04"]["status"], "unresolved")
        # Contracts WITH an approval record produce no gap.
        self.assertNotIn("R-APPROVAL-C01", risks)
        self.assertTrue(any("C04" in item for item in content["unresolved"]))

    def test_two_candidates_share_the_baseline_and_none_of_it_comes_from_them(self):
        self.harness.write_result("claude", [{
            "finding_id": "F-1", "statement": "C02 重复支付", "kind": "fact",
            "evidence_refs": [{"anchor_id": self.harness.anchor_for_row("r3"),
                               "relative_path": "ledger.csv", "locator": "row r3",
                               "excerpt_or_value": "P003,2025-02-01,C02,INV002,5000.00,paid"}],
            "reasoning": "x", "counter_evidence": [], "limitations": [],
            "severity": "high", "confidence": 0.9, "follow_up": "none",
        }])
        self.harness.write_result("codex", [{
            "finding_id": "F-1", "statement": "C05 超额", "kind": "fact",
            "evidence_refs": [{"anchor_id": self.harness.anchor_for_row("r6"),
                               "relative_path": "ledger.csv", "locator": "row r6",
                               "excerpt_or_value": "P006,2025-04-01,C05,INV005,6000.00,paid"}],
            "reasoning": "y", "counter_evidence": [], "limitations": [],
            "severity": "high", "confidence": 0.9, "follow_up": "none",
        }])
        first = freeze_baseline(self.harness.run.run_dir, candidate_hash="cand-a" + "0" * 26,
                                rubric=build_rubric("Document"))
        # Same inputs, different candidate -> same content hash.
        content_again = derive_baseline(self.harness.run.run_dir, rubric=build_rubric("Document"))
        import hashlib

        from arena.review.baseline import _canonical

        content_again["proposed_facts"] = []
        content_again["ai_baseline"] = None
        self.assertEqual(first["baseline_hash"], hashlib.sha256(
            _canonical(content_again).encode()).hexdigest()[:32])
        serialized = json.dumps(first, ensure_ascii=False)
        for forbidden in ("C02 重复支付", "C05 超额", "claude", "codex"):
            self.assertNotIn(forbidden, serialized, f"candidate material leaked into the baseline: {forbidden}")
        self.assertEqual(first["candidate_hash"], "cand-a" + "0" * 26)

    def test_no_evidence_snapshot_is_incomplete_not_an_empty_pass(self):
        bare = Path(tempfile.mkdtemp()) / "bare-run"
        bare.mkdir(parents=True)
        content = derive_baseline(bare, rubric=build_rubric("Document"))
        self.assertFalse(content["complete"])
        self.assertTrue(content["content_status"].startswith("incomplete:"))
        frozen = freeze_baseline(bare, candidate_hash="c" * 32, rubric=build_rubric("Document"))
        self.assertFalse(frozen["complete"])
        self.assertEqual(frozen["verified_facts"], [])
        self.assertTrue(frozen["coverage_limitations"])

    def test_model_proposals_never_become_verified_facts(self):
        def evaluator(**_kwargs):
            return {"facts": [{"statement": "C02 重复支付", "evidence_refs": ["A-fake"]}]}

        frozen = freeze_baseline(
            self.harness.run.run_dir, candidate_hash="cand-ai" + "0" * 25,
            rubric=build_rubric("Document"), evaluator=evaluator,
        )
        self.assertEqual(frozen["ai_baseline"], "accepted")
        self.assertTrue(frozen["proposed_facts"])
        self.assertEqual(frozen["proposed_facts"][0]["status"], "unverified")
        self.assertFalse(any("C02 重复支付" in fact["statement"] for fact in frozen["verified_facts"]))


class StandardReviewTests(unittest.TestCase):
    """S01/S02: the real Standard review and its refusal paths."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.harness = _ReviewRun(self.root)
        self.harness.write_result("claude", [{
            "finding_id": "F-1",
            "statement": "C01/INV001 被重复支付，合计 10000.00 元，超出应付 5000.00 元。",
            "kind": "fact",
            "evidence_refs": [
                {"anchor_id": self.harness.anchor_for_row("r1"), "relative_path": "ledger.csv",
                 "locator": "row r1", "excerpt_or_value": "P001,2025-01-10,C01,INV001,5000.00,paid"},
                {"anchor_id": self.harness.anchor_for_row("r2"), "relative_path": "ledger.csv",
                 "locator": "row r2", "excerpt_or_value": "P002,2025-01-20,C01,INV001,5000.00,paid"},
            ],
            "reasoning": "P001 与 P002 同合同同发票。",
            "counter_evidence": [], "limitations": [],
            "severity": "high", "confidence": 0.95, "follow_up": "核实退款",
        }, {
            "finding_id": "F-2",
            "statement": "C04 确定未审批。",
            "kind": "fact",
            "evidence_refs": [
                {"anchor_id": self.harness.anchor_for_row("r5"), "relative_path": "ledger.csv",
                 "locator": "row r5", "excerpt_or_value": "P005,2025-03-01,C04,INV004,1200.00,paid"},
            ],
            "reasoning": "资料中无审批。",
            "counter_evidence": [], "limitations": [],
            "severity": "medium", "confidence": 0.6, "follow_up": "补审批",
        }])
        freeze_baseline(self.harness.run.run_dir, candidate_hash="c" * 32, rubric=build_rubric("Document"))

    def tearDown(self):
        self.harness.close()

    def _review(self, evaluator, **kwargs):
        return run_review(
            self.harness.run.run_dir, self.root, strategy="review",
            rubric=build_rubric("Document"), evaluator=evaluator, **kwargs,
        )

    def test_evaluator_receives_claims_with_real_rubric_content(self):
        slot = self.harness.slot_of("claude")
        # A "supported" verdict must NAME the refs that support it (F-R01): the
        # claim's own citations plus the model's supporting refs are what make
        # support checkable. An unbacked "supported" is refused below.
        r1, r2 = self.harness.anchor_for_row("r1"), self.harness.anchor_for_row("r2")
        evaluator = _Evaluator(_claims_answer({
            f"{slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                            "supporting_refs": [r1, r2], "counter_refs": [],
                            "reason": "P001/P002 同票双付"},
            f"{slot}:F-2": {"support": "insufficient", "sufficiency": "insufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "资料限制，不能认定未审批"},
        }))
        report = self._review(evaluator)
        self.assertTrue(report["completed"], report["reason"])
        kind, kwargs = evaluator.calls[0]
        self.assertEqual(kind, "evidence_domain")
        self.assertEqual(kwargs["rubric"]["dimensions"][0]["id"], "accuracy")
        self.assertEqual(kwargs["rubric"]["dimensions"][0]["weight"], 30)
        self.assertTrue(kwargs["rubric_hash"])
        statements = [claim["statement"] for claim in kwargs["claims"]]
        self.assertTrue(any("重复支付" in statement for statement in statements))
        self.assertEqual(sorted(report["evidence_domain"]["claims_answered"]), [f"{slot}:F-1", f"{slot}:F-2"])
        self.assertIsNone(report["rank"])
        self.assertEqual(report["evidence_domain"]["candidates"], [slot])

    def test_no_evaluator_means_incomplete_and_no_freeze(self):
        report = self._review(None, evaluator_reason="no evaluator configured")
        self.assertFalse(report["completed"])
        self.assertIn("evaluator", report["reason"])
        # A claimed-complete manifest cannot override the real artifacts.
        from arena.judge_packet import JudgePacketError, freeze_verdict
        from arena.runtime.lifecycle import transition_run

        self.harness.run.manifest["strategy"] = "review"
        self.harness.run.manifest["review"] = {"completed": True}
        for state in ("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                      "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(self.harness.run, state)
        self.harness.run.save_manifest()
        judge = self.harness.run.run_dir / "judge"
        (judge / "packet").mkdir(parents=True, exist_ok=True)
        (judge / "packet-hash.json").write_text('{"sha256": "f" * 64}')
        (self.harness.run.run_dir / "blind-map.json").write_text('{"A": "claude"}')
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(self.harness.run, "verdict", {})
        self.assertIn("REVIEW_INCOMPLETE", str(ctx.exception))
        self.assertFalse((judge / "freeze.json").exists())

    def test_unusable_answer_is_incomplete(self):
        evaluator = _Evaluator(raises=RuntimeError("model returned prose"))
        report = self._review(evaluator)
        self.assertFalse(report["completed"])
        self.assertIn("unusable", report["reason"])

    def test_injected_evaluator_is_labelled_injected_not_http_api(self):
        """P2-2: provenance must say where the evaluator actually came from.

        A caller-supplied object is an injected double even when it arrives with
        no reason attached. Labelling it "http_api" would claim a real endpoint
        was exercised when no HTTP request was ever sent — the same class of
        defect as a fabricated score, just in the audit trail.
        """
        slot = self.harness.slot_of("claude")
        r1, r2 = self.harness.anchor_for_row("r1"), self.harness.anchor_for_row("r2")
        evaluator = _Evaluator(_claims_answer({
            f"{slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                            "supporting_refs": [r1, r2], "counter_refs": [],
                            "reason": "P001/P002 同票双付"},
            f"{slot}:F-2": {"support": "insufficient", "sufficiency": "insufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "资料限制"},
        }))
        # No evaluator_reason: the old code treated that as "http_api".
        report = self._review(evaluator)
        self.assertEqual(report["evidence_domain"]["evaluator_source"], "injected")

    def test_uncovered_claim_is_incomplete(self):
        slot = self.harness.slot_of("claude")
        evaluator = _Evaluator(_claims_answer({
            f"{slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "ok"},
        }))
        report = self._review(evaluator)
        self.assertFalse(report["completed"])
        self.assertEqual(report["evidence_domain"]["uncovered_claims"], [f"{slot}:F-2"])
        self.assertIn("did not answer", report["reason"])

    def test_supported_claim_with_a_broken_citation_is_refused(self):
        # The claim cites a real anchor but its own excerpt does not appear in
        # that anchor's content: "the ref exists" is not "the ref supports it".
        broken = self.harness.anchor_for_row("r1")
        self.harness.write_result("codex", [{
            "finding_id": "F-9", "statement": "C05 超额 165.00。", "kind": "fact",
            "evidence_refs": [{"anchor_id": broken, "relative_path": "ledger.csv",
                               "locator": "row r1",
                               "excerpt_or_value": "P006,2025-04-01,C05,INV005,6000.00,paid"}],
            "reasoning": "r", "counter_evidence": [], "limitations": [],
            "severity": "high", "confidence": 0.9, "follow_up": "none",
        }])
        a_slot = self.harness.slot_of("claude")
        b_slot = self.harness.slot_of("codex")
        evaluator = _Evaluator(_claims_answer({
            f"{a_slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                              "supporting_refs": [], "counter_refs": [], "reason": "ok"},
            f"{a_slot}:F-2": {"support": "insufficient", "sufficiency": "insufficient",
                              "supporting_refs": [], "counter_refs": [], "reason": "资料限制"},
            f"{b_slot}:F-9": {"support": "supported", "sufficiency": "sufficient",
                              "supporting_refs": [broken], "counter_refs": [], "reason": "引用了 r1"},
        }))
        report = self._review(evaluator)
        self.assertFalse(report["completed"])
        self.assertIn(f"{b_slot}:F-9", report["evidence_domain"]["unsupported_citations"])
        deterministic = {
            claim["claim_id"]: claim for claim in report["evidence_domain"]["deterministic"]["claims"]
        }
        self.assertEqual(deterministic[f"{b_slot}:F-9"]["status"], "rejected")

    def test_ineligible_candidate_is_not_reviewed(self):
        self.harness.write_result("agy", [{
            "finding_id": "F-X", "statement": "不应进入评审的主张。", "kind": "fact",
            "evidence_refs": [], "reasoning": "r", "counter_evidence": [],
            "limitations": [], "severity": "low", "confidence": 0.1, "follow_up": "none",
        }], eligible=False)
        slot = self.harness.slot_of("claude")
        evaluator = _Evaluator(_claims_answer({
            f"{slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "ok"},
            f"{slot}:F-2": {"support": "insufficient", "sufficiency": "insufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "资料限制"},
        }))
        report = self._review(evaluator)
        self.assertEqual(report["evidence_domain"]["candidates"], [slot])
        self.assertFalse(any(claim.endswith(":F-X") for claim in report["evidence_domain"]["claims_required"]))

    def test_bad_model_claim_shapes_are_refused_not_coerced(self):
        slot = self.harness.slot_of("claude")
        evaluator = _Evaluator({"claims": [
            {"claim_id": f"{slot}:F-1", "support": "supported", "sufficiency": "sufficient", "reason": "ok"},
            {"claim_id": f"{slot}:F-2", "support": "definitely_true", "sufficiency": "sufficient", "reason": "bad enum"},
            {"claim_id": "Z:unknown", "support": "supported", "sufficiency": "sufficient", "reason": "ghost"},
        ]})
        report = self._review(evaluator)
        self.assertFalse(report["completed"])
        refused = {entry.get("claim_id") for entry in report["evidence_domain"]["refused_claims"]}
        self.assertIn(f"{slot}:F-2", refused)
        self.assertIn("Z:unknown", refused)


class ReviewFindingRegressionTests(unittest.TestCase):
    """Independent-review findings against V3 — each was a real fail-open.

    F1: ``_frozen_eligible_candidates`` trusted the manifest flag whenever the
        event stream carried no RESULT_FROZEN (or could not be read at all).
    F2: a ``supported`` verdict with NO supporting refs completed a review, and
        so did one whose own evidence could not be verified (unresolved).
    F3: with the spec's approval.md (only C04 mentioned) the baseline raised a
        gap for EVERY paid contract and cited the C04 sentence as evidence for
        the other four — a cross-contract citation.
    """

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def _bare(self) -> Path:
        run_dir = self.root / "bare"
        (run_dir / "workers" / "w").mkdir(parents=True)
        (run_dir / "evidence").mkdir()
        (run_dir / "manifest.json").write_text(json.dumps({
            "workers": {"w": {"eligible": True, "current_attempt_id": "att-1", "status": "SUCCESS"}},
            "workspace_type": "Document", "strategy": "review",
        }))
        (run_dir / "progress-map.json").write_text(json.dumps({"A": "w"}))
        (run_dir / "workers" / "w" / "result.json").write_text(json.dumps({"findings": [
            {"finding_id": "F-1", "statement": "C02 重复支付 5000", "evidence_refs": []},
        ]}))
        (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
            "A1": {"anchor_id": "A1", "content_hash": "h",
                   "locator_payload": {"row_id": "r1"},
                   "excerpt_or_value": "P001,C01,INV001,5000.00"},
        }))
        (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({"files": [], "checks": []}))
        return run_dir

    def test_candidate_without_a_freeze_event_is_not_reviewed(self):
        from arena.review.evidence import _frozen_eligible_candidates
        from arena.runtime.events import append

        run_dir = self._bare()
        append(run_dir / "events.jsonl", "RUN_CREATED", {"x": 1}, idempotency_key="k", run_id="r")
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(candidates, [], "a manifest flag alone must not make a candidate reviewable")
        self.assertEqual(source, "manifest")

    def test_unreadable_stream_refuses_all_candidates(self):
        from arena.review.evidence import _frozen_eligible_candidates

        run_dir = self._bare()
        (run_dir / "events.jsonl").write_text("{not json\n")
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(candidates, [])
        self.assertEqual(source, "stream_unreadable")

    def test_a_manifest_without_an_event_stream_is_not_reviewable(self):
        """F10: an absent stream used to let a manifest flag alone authorize review.

        Every real run writes RUN_CREATED at creation, so a manifest with no
        stream is either damaged or hand-built. Its `eligible: true` is an
        unbacked claim: no freeze event exists to prove the result was frozen.
        """
        from arena.review.evidence import _frozen_eligible_candidates

        run_dir = self._bare()
        self.assertFalse((run_dir / "events.jsonl").exists())
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(candidates, [], "a manifest flag authorized review with no event stream")
        self.assertEqual(source, "stream_absent")

    def test_a_corrupt_manifest_never_falls_back_to_globbing_every_worker(self):
        """F10: a truncated/hand-edited manifest used to glob ALL workers.

        The fallback skipped eligibility and freeze entirely, so a broken run
        directory became a MORE permissive review than an intact one. A
        directory whose stream proves it was created by a runner must refuse.
        """
        from arena.review.evidence import _frozen_eligible_candidates
        from arena.runtime.events import append

        run_dir = self._bare()
        append(run_dir / "events.jsonl", "RUN_CREATED", {"x": 1}, idempotency_key="k", run_id="r")
        (run_dir / "manifest.json").write_text('{"workers": {"w": ')  # truncated
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(candidates, [], "a corrupt manifest globbed every worker")
        self.assertEqual(source, "manifest_corrupt")

    def test_a_manifest_that_cannot_enumerate_workers_is_corrupt(self):
        """A managed run's manifest must list workers; `{}` cannot be trusted."""
        from arena.review.evidence import _frozen_eligible_candidates
        from arena.runtime.events import append

        run_dir = self._bare()
        append(run_dir / "events.jsonl", "RUN_CREATED", {"x": 1}, idempotency_key="k", run_id="r")
        (run_dir / "manifest.json").write_text(json.dumps({"run_id": "r", "config": {}}))
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(candidates, [])
        self.assertEqual(source, "manifest_corrupt")

    def test_a_bare_fixture_directory_still_reviews(self):
        """The compat path stays: a directory with no run authority artifacts.

        Unit fixtures and the historical layout have no stream and no managed
        manifest. That path is name-ordered and explicitly labelled
        ``legacy_glob``, so a reader can tell it apart from a real run.
        """
        from arena.review.evidence import _frozen_eligible_candidates

        run_dir = self.root / "plain"
        (run_dir / "workers" / "claude").mkdir(parents=True)
        (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({"findings": []}))
        candidates, source = _frozen_eligible_candidates(run_dir)
        self.assertEqual(source, "legacy_glob")
        self.assertEqual([c["slot"] for c in candidates], ["A"])
        self.assertEqual(candidates[0]["worker_id"], "claude", "the slot is anonymous, the worker id is internal")

    def test_supported_without_supporting_refs_never_completes(self):
        from arena.review.evidence import run_review
        from arena.runtime.events import append

        run_dir = self._bare()
        append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "att-1"},
               idempotency_key="rf", run_id="r")

        class Ev:
            def __call__(self, **_kwargs):
                return {"claims": [{"claim_id": "A:F-1", "support": "supported",
                                    "sufficiency": "sufficient", "supporting_refs": [],
                                    "counter_refs": [], "reason": "ok"}]}

        report = run_review(run_dir, self.root, strategy="review", evaluator=Ev())
        self.assertFalse(report["completed"])
        self.assertIn("A:F-1", report["evidence_domain"]["unsupported_citations"])

    def test_supported_on_unverifiable_evidence_never_completes(self):
        from arena.review.evidence import run_review
        from arena.runtime.events import append

        run_dir = self._bare()
        # The claim cites one real anchor and one that does not resolve.
        (run_dir / "workers" / "w" / "result.json").write_text(json.dumps({"findings": [
            {"finding_id": "F-2", "statement": "C04 确定未审批",
             "evidence_refs": [{"anchor_id": "A1"}, {"anchor_id": "GHOST"}]},
        ]}))
        append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "att-1"},
               idempotency_key="rf", run_id="r")

        class Ev:
            def __call__(self, **_kwargs):
                return {"claims": [{"claim_id": "A:F-2", "support": "supported",
                                    "sufficiency": "sufficient", "supporting_refs": ["A1"],
                                    "counter_refs": [], "reason": "ok"}]}

        report = run_review(run_dir, self.root, strategy="review", evaluator=Ev())
        self.assertFalse(report["completed"])
        self.assertIn("A:F-2", report["evidence_domain"]["unsupported_citations"])

    def test_a_legacy_claim_id_finding_is_actually_reviewed(self):
        """F17: a legacy-schema finding was snapshotted but never reviewed.

        ``claims._finding_identity`` accepts a legacy ``claim_id`` as the
        finding's identity (10 §4 compat mapping), so the snapshot and the
        delivery contain it. The Standard review loop required ``finding_id``
        and skipped it — the claim was delivered as reviewed content while the
        Evidence/Domain evaluator never saw it.
        """
        from arena.review.evidence import run_review
        from arena.runtime.events import append

        run_dir = self._bare()
        (run_dir / "workers" / "w" / "result.json").write_text(json.dumps({"findings": [
            {"claim_id": "LEGACY-1", "statement": "C02 重复支付 5000",
             "evidence_refs": [{"anchor_id": "A1"}]},
        ]}))
        append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "att-1"},
               idempotency_key="rf", run_id="r")
        seen: list[dict] = []

        class Ev:
            def __call__(self, **kwargs):
                seen.extend(kwargs.get("claims") or [])
                return {"claims": []}

        report = run_review(run_dir, self.root, strategy="review", evaluator=Ev())
        self.assertTrue(seen, "the legacy finding never reached the evaluator")
        # 10 §4: the stable id is ALWAYS "<public_slot>:<finding_id>" — the
        # legacy value is a compatibility mapping carried in legacy_claim_id,
        # not the identity (using it verbatim let two candidates collide, see
        # test_two_candidates_reusing_a_legacy_id_stay_distinct). What matters
        # here is that the evaluator and the snapshot agree on ONE name.
        self.assertEqual([claim["claim_id"] for claim in seen], ["A:LEGACY-1"])
        self.assertEqual(
            [claim.get("legacy_claim_id") for claim in seen], ["LEGACY-1"],
            "the worker's own numbering must remain traceable",
        )
        from arena.review.claims import snapshot_v1

        snapshot = snapshot_v1(run_dir, rubric=build_rubric("Document"))
        self.assertEqual(
            [claim["claim_id"] for claim in snapshot["claims"]], ["A:LEGACY-1"]
        )
        # With no evaluator answer for it, the review is honestly incomplete.
        self.assertFalse(report["completed"])

    def test_two_candidates_reusing_a_legacy_id_stay_distinct(self):
        """F17: two candidates commonly reuse "C1"; both must survive.

        The legacy id was used verbatim as the claim identity, so two different
        statements in one trial shared one ``claim_id``. Every dict-keyed
        consumer (the decision map, the delivery body, the evaluator's duplicate
        check) then collapsed them and one candidate's claim was never reviewed.
        """
        from arena.review.claims import snapshot_v1
        from arena.runtime.events import append

        # A dedicated run: the shared _bare() fixture already seeds one worker,
        # and this test needs exactly the two colliding candidates.
        run_dir = self.root / "collide"
        (run_dir / "evidence").mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "workers": {
                "w1": {"eligible": True, "current_attempt_id": "att-1", "status": "SUCCESS"},
                "w2": {"eligible": True, "current_attempt_id": "att-1", "status": "SUCCESS"},
            },
            "workspace_type": "Document", "strategy": "review",
        }))
        (run_dir / "progress-map.json").write_text(json.dumps({"A": "w1", "B": "w2"}))
        (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
            "A1": {"anchor_id": "A1", "content_hash": "h",
                   "locator_payload": {"row_id": "r1"},
                   "excerpt_or_value": "P001,C01,INV001,5000.00"},
        }))
        (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({"files": [], "checks": []}))
        for worker, statement in (("w1", "C1 说法甲"), ("w2", "C1 完全不同的说法乙")):
            worker_dir = run_dir / "workers" / worker
            worker_dir.mkdir(parents=True, exist_ok=True)
            (worker_dir / "result.json").write_text(json.dumps({"findings": [
                {"claim_id": "C1", "statement": statement,
                 "evidence_refs": [{"anchor_id": "A1"}]},
            ]}))
        append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "att-1"},
               idempotency_key="rf", run_id="r")

        snapshot = snapshot_v1(run_dir)

        ids = [claim["claim_id"] for claim in snapshot["claims"]]
        self.assertEqual(len(ids), len(set(ids)), f"claim ids collided: {ids}")
        self.assertEqual(
            sorted(claim["statement"] for claim in snapshot["claims"]),
            ["C1 完全不同的说法乙", "C1 说法甲"],
            "a candidate's distinct claim was lost to an id collision",
        )

    def test_two_separate_approval_notes_are_not_an_enumeration(self):
        """F18: "two approvals exist somewhere" is not "a list omits C04".

        The enumeration heuristic counted approved contracts across ALL approval
        anchors. Two independent one-line notes ("C01 审批通过", "C02 审批通过")
        then made C03/C04/C05 look like omissions from a list — and the risk
        cited both notes as evidence of the omission. Only a SINGLE document
        approving >=2 contracts enumerates anything.
        """
        from arena.evidence.ingest import ingest_snapshot
        from arena.manifest import create_run
        from arena.review.baseline import derive_baseline

        source = self.root / "src-split-notes"
        source.mkdir(parents=True, exist_ok=True)
        (source / "ledger.csv").write_text(LEDGER)
        (source / "contract.md").write_text(CONTRACT)
        (source / "payment.md").write_text(PAYMENT)
        # Two SEPARATE approval documents, each approving exactly one contract.
        (source / "approval-c01.md").write_text("# 审批记录\n\nC01 审批通过。\n")
        (source / "approval-c02.md").write_text("# 审批记录\n\nC02 审批通过。\n")
        run = create_run(self.root / "run-split-notes", task_sha256="a" * 64,
                         workspace_type="Document")
        run.run_dir.mkdir(parents=True, exist_ok=True)
        (run.run_dir / "task.md").write_text("# t\n")
        ingest_snapshot(run.run_dir, source)
        content = derive_baseline(run.run_dir, rubric=build_rubric("Document"))
        risk_ids = [risk["risk_id"] for risk in content["risk_hypotheses"]]
        self.assertNotIn(
            "R-APPROVAL-C04", risk_ids,
            "two separate notes were treated as an enumeration that omits C04",
        )
        joined = " ".join(content["coverage_limitations"])
        self.assertIn("C04", joined, "the unaddressed contract must still be reported as a limit")

    def _baseline_with_approval(self, approval: str):
        from arena.evidence.ingest import ingest_snapshot
        from arena.manifest import create_run
        from arena.review.baseline import derive_baseline

        source = self.root / f"src-{len(approval)}"
        source.mkdir(parents=True, exist_ok=True)
        (source / "ledger.csv").write_text(LEDGER)
        (source / "contract.md").write_text(CONTRACT)
        (source / "payment.md").write_text(PAYMENT)
        (source / "approval.md").write_text(approval)
        run = create_run(self.root / f"run-{len(approval)}", task_sha256="a" * 64,
                         workspace_type="Document")
        run.run_dir.mkdir(parents=True, exist_ok=True)
        (run.run_dir / "task.md").write_text("# t\n")
        ingest_snapshot(run.run_dir, source)
        anchors = json.loads((run.run_dir / "evidence" / "anchors.json").read_text())
        return derive_baseline(run.run_dir, rubric=build_rubric("Document")), anchors

    def test_spec_approval_document_raises_only_the_c04_gap(self):
        # The spec's approval.md mentions ONLY C04. C01/C02/C03/C05 are then
        # unaddressed by the approval material — a coverage limitation, NOT a
        # per-contract risk citing the C04 sentence.
        content, anchors = self._baseline_with_approval(
            "# 审批记录\n\n仅所提供资料中没有 C04 审批记录，不能认定从未审批。\n"
        )
        risk_ids = [risk["risk_id"] for risk in content["risk_hypotheses"]]
        self.assertEqual(risk_ids, ["R-APPROVAL-C04"])
        c04 = content["risk_hypotheses"][0]
        self.assertIn("不足以认定", c04["statement"])
        # Its evidence is the sentence about C04, and nothing else.
        cited = [str(anchors[anchor]["excerpt_or_value"]) for anchor in c04["evidence_refs"]]
        self.assertTrue(all("C04" in text for text in cited), cited)
        # The unaddressed contracts are reported as coverage limits.
        joined = " ".join(content["coverage_limitations"])
        for contract_id in ("C01", "C02", "C03", "C05"):
            self.assertIn(contract_id, joined)

    def test_approval_enumeration_gap_cites_the_list_not_another_contract(self):
        # An approval LIST that records C01/C02/C03/C05 and omits C04 makes the
        # omission real evidence — and it must cite the list, never C04's own
        # (nonexistent) sentence.
        content, anchors = self._baseline_with_approval(
            "# 审批记录\n\nC01 审批通过。\nC02 审批通过。\nC03 审批通过。\nC05 审批通过。\n"
        )
        risk_ids = [risk["risk_id"] for risk in content["risk_hypotheses"]]
        self.assertEqual(risk_ids, ["R-APPROVAL-C04"])
        cited = [str(anchors[anchor]["excerpt_or_value"]) for anchor in content["risk_hypotheses"][0]["evidence_refs"]]
        self.assertTrue(cited)
        self.assertTrue(all("审批通过" in text for text in cited), cited)


class NoAdapterFreezeChainTests(unittest.TestCase):
    """S02 end to end: a real runner run without an adapter cannot freeze."""

    def test_real_run_without_adapter_records_incomplete_review(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "ledger.csv").write_text(LEDGER)
            (source / "contract.md").write_text(CONTRACT)
            task = root / "TASK.md"
            task.write_text("# 审计任务\n核对付款与合同。\n")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(ROOT / "scripts")
            script = root / "run_once.py"
            script.write_text(textwrap.dedent(f"""
                import json, sys
                sys.path.insert(0, {str(ROOT / 'scripts')!r})
                from pathlib import Path
                from arena.config import AgentConfig, default_config
                from arena.runner import start_run, wait_run
                config = default_config()
                config.strategy = "review"
                config.agents = {{"claude": AgentConfig(command={str(ROOT / 'tests/fixtures/fake-cli/fake_agent.py')!r}, enabled=True)}}
                config.max_concurrency = 1
                run_id = start_run(Path({str(root)!r}), Path({str(task)!r}), Path({str(source)!r}), config)
                print(json.dumps(wait_run(Path({str(root)!r}), run_id, timeout=60)))
            """))
            completed = subprocess.run(
                [sys.executable, "-I", str(script)], capture_output=True, text=True, env=env, timeout=180,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            final = json.loads(completed.stdout.strip().splitlines()[-1])
            self.assertEqual(final["state"], "AWAITING_JUDGE")
            run_dir = root / "runs" / final["run_id"]
            manifest = json.loads((run_dir / "manifest.json").read_text())
            self.assertFalse(manifest["review"]["completed"])
            self.assertIsNone(manifest["review"]["rank"])
            # The baseline was still frozen from the real inputs, with facts.
            baseline = json.loads((run_dir / "review" / "baseline" / "baseline.json").read_text())
            self.assertEqual(baseline["schema_version"], 2)
            amounts = {fact["amount_decimal"] for fact in baseline["verified_facts"]}
            self.assertIn("5000.00", amounts)
            self.assertIn("165.00", amounts)
            report = json.loads((run_dir / "review" / "report.json").read_text())
            self.assertFalse(report["completed"])
            self.assertEqual(report["evidence_domain"]["evaluator_source"], "none")


if __name__ == "__main__":
    unittest.main()
