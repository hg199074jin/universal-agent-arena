"""P0-4/P1-7: evidence-led Document fusion and honest acceptance reporting."""
import json
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.delivery.synthesis import (
    _apply_legacy_ids,
    assemble_delivery,
    build_delivery,
    default_delivery_strategy,
    resolve_delivery_strategy,
)
from arena.delivery.version import RunContext, create_decision
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.claims import snapshot_v1, snapshot_v2
from arena.review.rubric import build_rubric
from arena.review.support import evaluate_support, record_support
from arena.runtime.events import append
from arena.schema import _validate
from arena.web.app import ApiError, ArenaRequestHandler


LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
"""
CONTRACT = """# 合成合同
C01 合同总额 5000.00 元，对应发票 INV001 仅应支付一次。
C02 合同总额 5000.00 元，对应发票 INV002 合法单次支付。
C03 合同总额 3800.00 元，对应发票 INV003 合法单次支付。
C04 合同总额 1200.00 元，对应发票 INV004。
C05 合同最高支付金额 5835.00 元，未见合同变更。
"""


class VerifiedFusionTests(unittest.TestCase):
    def test_later_legacy_reject_overrides_earlier_canonical_accept(self):
        decided = {
            "A:c1": {"decision_type": "accept", "timestamp": "2026-01-01T00:00:00Z"},
            "c1": {"decision_type": "reject", "timestamp": "2026-01-02T00:00:00Z"},
        }
        resolved = _apply_legacy_ids(decided, {"A:c1": {"legacy_claim_id": "c1"}})
        self.assertEqual(resolved["A:c1"]["decision_type"], "reject")

    def test_same_timestamp_legacy_reject_wins_over_canonical_accept(self):
        timestamp = "2026-01-01T00:00:00Z"
        decided = {
            "A:c1": {"decision_type": "accept", "timestamp": timestamp},
            "c1": {"decision_type": "reject", "timestamp": timestamp},
        }
        resolved = _apply_legacy_ids(decided, {"A:c1": {"legacy_claim_id": "c1"}})
        self.assertEqual(resolved["A:c1"]["decision_type"], "reject")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        source = self.root / "input"
        source.mkdir()
        (source / "ledger.csv").write_text(LEDGER, encoding="utf-8", newline="\n")
        (source / "contract.md").write_text(CONTRACT, encoding="utf-8", newline="\n")
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run.run_dir / "task.md").write_text("# 合成核验任务\n", encoding="utf-8")
        ingest_snapshot(self.run.run_dir, source)
        self.anchors = json.loads((self.run.run_dir / "evidence" / "anchors.json").read_text(encoding="utf-8"))
        self.by_row = {}
        for anchor_id, anchor in self.anchors.items():
            row_id = (anchor.get("locator_payload") or {}).get("row_id")
            if row_id:
                self.by_row[row_id] = anchor_id
        self.context = RunContext(self.run.run_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def row_ref(self, row_id):
        anchor_id = self.by_row[row_id]
        return {
            "anchor_id": anchor_id,
            "relative_path": "ledger.csv",
            "locator": f"row {row_id}",
            "excerpt_or_value": self.anchors[anchor_id]["excerpt_or_value"],
        }

    def text_ref(self, needle):
        anchor_id, anchor = next(
            (key, value) for key, value in self.anchors.items()
            if needle in str(value.get("excerpt_or_value") or "")
        )
        return {
            "anchor_id": anchor_id,
            "relative_path": "contract.md",
            "locator": anchor.get("locator_payload"),
            "excerpt_or_value": anchor["excerpt_or_value"],
        }

    @staticmethod
    def finding(finding_id, statement, refs, *, amount=None, subject=None, period=None, counter=None):
        return {
            "finding_id": finding_id,
            "statement": statement,
            "evidence_refs": refs,
            "amount_decimal": amount,
            "subject": subject,
            "period": period,
            "currency": "CNY",
            "kind": "fact",
            "counter_evidence": counter or [],
        }

    def write_result(self, worker, findings):
        worker_dir = self.run.run_dir / "workers" / worker
        worker_dir.mkdir(parents=True)
        (worker_dir / "result.json").write_text(json.dumps({
            "schema_version": "1.0",
            "summary": worker,
            "findings": findings,
            "assumptions": [],
            "unresolved_questions": [],
            "recommendations": [],
        }), encoding="utf-8")
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.setdefault("workers", {})[worker] = {
            "status": "SUCCESS",
            "eligible": True,
            "current_attempt_id": f"a-{worker}",
        }
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (self.run.run_dir / "progress-map.json").write_text(
            json.dumps({chr(ord("A") + index): wid for index, wid in enumerate(sorted(manifest["workers"]))}),
            encoding="utf-8",
        )
        append(
            self.run.run_dir / "events.jsonl",
            "RESULT_FROZEN",
            {"attempt_id": f"a-{worker}", "eligible": True},
            idempotency_key=f"result-frozen:a-{worker}",
            run_id=self.run.manifest["run_id"],
        )

    def freeze_scorecard(self, *, near_tie=False):
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text(encoding="utf-8"))
        winner = next(slot for slot, worker in progress.items() if worker == "claude")
        other = next(slot for slot, worker in progress.items() if worker == "codex")
        judge = self.run.run_dir / "judge"
        judge.mkdir(exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\nsynthetic\n", encoding="utf-8")
        (judge / "scorecard.json").write_text(json.dumps({
            "winner_slot": winner,
            "scores": {winner: 80, other: 79} if near_tie else {winner: 88, other: 61},
            "near_tie": near_tie,
            "minimum_meaningful_margin": 2,
        }), encoding="utf-8")

    def build_fixture(self, *, near_tie=False):
        duplicate = "C01/INV001 被重复支付，同一发票被支付两次。"
        self.write_result("claude", [
            self.finding("F-1", duplicate, [self.row_ref("r1"), self.row_ref("r2")],
                         amount="5000.00", subject="C01", period="2025-01"),
            self.finding("F-X", "C02/INV002 存在重复支付，同一发票被支付两次。",
                         [self.row_ref("r3"), self.row_ref("r4")],
                         amount="5000.00", subject="C02", period="2025-02",
                         counter=["contract-C02"]),
        ])
        self.write_result("codex", [
            self.finding("F-1", duplicate, [self.row_ref("r1"), self.row_ref("r2")],
                         amount="5000.00", subject="C01", period="2025-01"),
            self.finding("F-2", "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                         [self.row_ref("r6"), self.text_ref("C05 合同最高支付金额")],
                         amount="165.00", subject="C05", period="2025-04"),
            self.finding("F-P", "C04 可能未经审批。", [self.row_ref("r5")],
                         subject="C04", period="2025-03"),
        ])
        snapshot_v1(self.run.run_dir, rubric=build_rubric("Document"))
        snapshot = snapshot_v2(self.run.run_dir, withdrawn=[], new_claims=[], rubric=build_rubric("Document"))
        summary = json.loads((self.run.run_dir / "evidence" / "manifest-summary.json").read_text(encoding="utf-8"))
        for claim in snapshot["claims"]:
            verdict = evaluate_support(claim, self.anchors, summary.get("files") or [])
            record_support(
                self.run.run_dir,
                claim=claim,
                snapshot_sha256=snapshot["snapshot_sha256"],
                support_status=verdict["support_status"],
                sufficiency_status=verdict["sufficiency_status"],
                reason=verdict["reason"],
                supporting_refs=verdict["supporting_refs"],
                counter_refs=verdict["counter_refs"],
                checks=verdict["checks"],
                rubric_hash=claim.get("rubric_hash"),
                evaluator_source="test_fixture",
            )
        self.freeze_scorecard(near_tie=near_tie)
        return snapshot

    def test_document_explicit_fusion_keeps_verified_low_score_unique_claim(self):
        snapshot = self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["delivery_strategy"] = "fusion"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text(encoding="utf-8"))
        a_slot = next(slot for slot, worker in progress.items() if worker == "claude")
        b_slot = next(slot for slot, worker in progress.items() if worker == "codex")
        a_one = f"{a_slot}:F-1"
        a_false = f"{a_slot}:F-X"
        b_one = f"{b_slot}:F-1"
        b_two = f"{b_slot}:F-2"
        b_pending = f"{b_slot}:F-P"
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "fusion")
        doc = build_delivery(self.context, delivery_id="fused")
        body = {claim["claim_id"]: claim for claim in doc["body_claims"]}
        self.assertEqual(set(body), {a_one, b_two})
        self.assertEqual(body[a_one]["corroborated_by"], [b_slot])
        self.assertEqual(body[b_two]["strategy_basis"], "verified_fusion")
        self.assertIsNone(body[b_two]["decision"])
        self.assertEqual(self.context.load_decisions(), [])
        provenance = doc["strategy_report"]["claim_provenance"][b_two]
        self.assertEqual(provenance["source_finding_id"], "F-2")
        expected_ref = "attempt-" + hashlib.sha256(b"a-codex").hexdigest()[:12]
        self.assertEqual(provenance["attempt_ref"], expected_ref)
        self.assertIsNone(provenance["worker"])
        self.assertNotIn("attempt_id", provenance)
        self.assertEqual(provenance["support_status"], "supported")
        self.assertTrue(provenance["support_hash"])
        self.assertIn(b_two, doc["strategy_report"]["added_beyond_winner"])
        self.assertTrue(any(f"来源: {b_slot}、F-2、{expected_ref}" in line for line in body[b_two]["limitations"]))
        self.assertTrue(any("核验:" in line for line in body[b_two]["limitations"]))
        md = (self.run.run_dir / "deliveries" / "fused" / "v1.md").read_text(encoding="utf-8")
        self.assertNotIn("a-codex", md)
        self.assertNotIn("codex", json.dumps(doc["strategy_report"]["claim_provenance"], ensure_ascii=False))
        statuses = {claim["claim_id"]: claim["status"] for claim in doc["claims"]}
        self.assertEqual(statuses[a_false], "unresolved")
        self.assertEqual(statuses[b_pending], "unresolved")
        false_log = next(entry for entry in doc["review_log"] if entry["claim_id"] == a_false)
        self.assertIn("反证: contract-C02", false_log["note"])
        schema = json.loads((Path(__file__).resolve().parents[3] / "schemas" / "delivery.schema.json").read_text(encoding="utf-8"))
        _validate(doc, schema, "$")
        self.assertTrue(snapshot["snapshot_sha256"])

    def test_document_without_explicit_strategy_defaults_to_winner(self):
        self.build_fixture()
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "winner")

    def test_explicit_winner_is_preserved_for_document(self):
        self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["delivery_strategy"] = "winner"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "winner")

    def test_task_pack_can_opt_discovery_document_into_fusion(self):
        self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["pack"] = {"delivery_strategy": "fusion"}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "fusion")

    def test_build_default_remains_winner(self):
        self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["workspace_type"] = "Build"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text(encoding="utf-8"))
        a_slot = next(slot for slot, worker in progress.items() if worker == "claude")
        create_decision(self.context, claim_id=f"{a_slot}:F-1", decision_type="accept", reason="fixture approval")
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "winner")
        doc = build_delivery(self.context, delivery_id="build-winner")
        self.assertEqual(doc["strategy"], "winner")
        b_slot = next(slot for slot, worker in progress.items() if worker == "codex")
        self.assertEqual({claim["claim_id"] for claim in doc["body_claims"]}, {f"{a_slot}:F-1"})
        self.assertNotIn(f"{b_slot}:F-2", {claim["claim_id"] for claim in doc["body_claims"]})
        self.assertIn(f"{b_slot}:F-2", doc["unresolved_claims"])

    def test_build_rejects_explicit_fusion_and_ignores_config_or_pack_fusion(self):
        self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["workspace_type"] = "Build"
        manifest["delivery_strategy"] = "fusion"
        manifest["pack"] = {"delivery_strategy": "fusion"}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(default_delivery_strategy(self.run.run_dir), "winner")
        self.assertEqual(resolve_delivery_strategy(self.run.run_dir), "winner")
        with self.assertRaisesRegex(ValueError, "Build delivery always uses winner"):
            resolve_delivery_strategy(self.run.run_dir, "fusion")
        with self.assertRaisesRegex(ValueError, "Build delivery always uses winner"):
            assemble_delivery(
                self.context,
                delivery_id="build-explicit-fusion",
                delivery_strategy="fusion",
            )
        with self.assertRaisesRegex(ValueError, "Build delivery always uses winner"):
            build_delivery(
                self.context,
                delivery_id="build-explicit-fusion",
                delivery_strategy="fusion",
            )
        with self.assertRaises(ApiError) as caught:
            object.__new__(ArenaRequestHandler)._deliver_impl(
                self.root,
                self.run.manifest["run_id"],
                {"mode": "preview", "delivery_strategy": "fusion"},
            )
        self.assertEqual(caught.exception.status, 422)
        script = Path(__file__).resolve().parents[3] / "scripts" / "arena.py"
        env = dict(os.environ, PYTHONPATH=str(script.parent))
        completed = subprocess.run(
            [
                sys.executable,
                str(script),
                "deliver",
                self.run.manifest["run_id"],
                "--mode",
                "preview",
                "--delivery-strategy",
                "fusion",
                "--root",
                str(self.root),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("Build delivery always uses winner", completed.stdout)
        self.assertFalse((self.run.run_dir / "deliveries" / "build-explicit-fusion").exists())

    def test_real_build_without_support_cannot_emit_empty_ready_delivery(self):
        build_root = self.root / "build-run"
        build_root.mkdir()
        self.run = create_run(build_root, task_sha256="b" * 64, workspace_type="Build")
        self.run.manifest["blind_state"] = "REVEALED"
        self.run.save_manifest()
        (self.run.run_dir / "task.md").write_text("# Build fixture\n", encoding="utf-8")
        self.context = RunContext(self.run.run_dir)
        self.write_result("claude", [self.finding("F-1", "Synthetic unsupported build claim.", [])])
        snapshot_v1(self.run.run_dir, rubric=build_rubric("Build"))
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text(encoding="utf-8"))
        slot = next(slot for slot, worker in progress.items() if worker == "claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="override", reason="fixture approval")
        judge = self.run.run_dir / "judge"
        judge.mkdir(exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\nsynthetic\n", encoding="utf-8")
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": slot, "scores": {slot: 80}}), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "no supported body claims"):
            build_delivery(self.context, delivery_id="build-empty")

    def test_near_tie_scorecard_is_not_reported_as_precise_ranking(self):
        self.build_fixture(near_tie=True)
        doc = build_delivery(self.context, delivery_id="near-tie")
        self.assertTrue(doc["strategy_report"]["scorecard"]["near_tie"])
        self.assertEqual(doc["strategy_report"]["scorecard"]["precision_claim"], "near_tie_no_precise_ranking")
        md = (self.run.run_dir / "deliveries" / "near-tie" / "v1.md").read_text(encoding="utf-8")
        self.assertIn("分差较小", md)
        self.assertIn("不作精确排名宣称", md)

    def test_pack_acceptance_is_exposed_as_pending_fact_checks(self):
        self.build_fixture()
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["delivery_strategy"] = "fusion"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text(encoding="utf-8"))
        b_slot = next(slot for slot, worker in progress.items() if worker == "codex")
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["pack"] = {"acceptance": {"hash": "a" * 64, "files": [{
            "path": "acceptance/checklist.md",
            "content": "# Acceptance\n- every finding cites an anchor\n- unknown stays unknown\n",
            "sha256": "b" * 64,
        }]}}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        doc = build_delivery(self.context, delivery_id="acceptance")
        fact_checks = doc["validation"]["fact_checks"]
        self.assertEqual(fact_checks["status"], "pending")
        self.assertEqual(fact_checks["acceptance_hash"], "a" * 64)
        self.assertEqual(len(fact_checks["criteria"]), 2)
        self.assertTrue(doc["validation"]["structural"]["valid"])
        self.assertEqual(doc["validation"]["content_review"][f"{b_slot}:F-2"]["support_status"], "supported")


if __name__ == "__main__":
    unittest.main()
