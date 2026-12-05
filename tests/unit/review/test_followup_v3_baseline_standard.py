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
        self.tmp = tempfile.TemporaryDirectory()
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
        # Every expected check is an actual L2 decimal recomputation.
        self.assertTrue(content["expected_checks"])
        self.assertTrue(all(check["layer"] == "L2" for check in content["expected_checks"]))
        self.assertTrue(all(check["status"] == "verified" for check in content["expected_checks"]))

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
        evaluator = _Evaluator(_claims_answer({
            f"{slot}:F-1": {"support": "supported", "sufficiency": "sufficient",
                            "supporting_refs": [], "counter_refs": [], "reason": "P001/P002 同票双付"},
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


class NoAdapterFreezeChainTests(unittest.TestCase):
    """S02 end to end: a real runner run without an adapter cannot freeze."""

    def test_real_run_without_adapter_records_incomplete_review(self):
        with tempfile.TemporaryDirectory() as tmp:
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
