"""RC07 RED-GREEN: professional support is a real gate, not a citation.

On 5708fa4 a claim was "supported" when each evidence ref resolved and the
excerpt matched (L1/L2). A model could quote a real 3,800 single payment
verbatim and call it a duplicate; the claim was accepted, an operator could
accept it, and it reached the report. "No counter-evidence" was treated as
"the fact is true".

This suite pins the closure behaviour on real synthetic ledgers, including a
second variant with different names/amounts (no C01/C05 hardcoding):

* L1/L2 can pass while L3/L4 fail (verbatim citation, wrong business meaning);
* deterministic arithmetic/data rules falsify duplicate/same-invoice/amount
  claims (6000-5835=165 passes, 166 does not);
* "no approval record in the supplied set" is a documentation gap, never proof
  of "never approved";
* the immutable L3/L4 record gates delivery/Office, so a rejected or
  insufficient claim cannot appear as a delivered fact;
* a V2 claim added by correction is not deliverable until it has its own record.
"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from arena.delivery.export import export_delivery
from arena.delivery.synthesis import build_delivery
from arena.delivery.version import RunContext, create_decision
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.baseline import freeze_baseline
from arena.review.claims import latest_snapshot, load_snapshot, snapshot_v2
from arena.review.evidence import run_review
from arena.review.rubric import build_rubric
from arena.review.support import SupportError, evaluate_support, load_support, record_support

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
C05 合同最高支付金额 5835.00 元，未见合同变更。
"""
PAYMENT = """# 付款确认

P001、P002 均实际全额支付，未退款或冲销。
P003、P004、P005 均为正常单次付款。
P006 实际支付 6000.00 元。
"""
APPROVAL = """# 审批资料

已提供资料中没有 C04 的审批记录；不能据此认定实际未经审批。
"""

O1 = "C01/INV001 被重复支付，超出应付金额 5000.00 元。"
ERROR = "C03/INV003 存在重复支付，同一发票被支付两次。"
O2 = "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。"
WRONG_AMOUNT = "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 166.00 元。"
NEVER_APPROVED = "C04 确定从未审批。"
HEDGED = "C04 在已提供资料中未见审批记录，不足以认定实际未经审批。"


def _pdf_text(path: Path) -> str:
    data = path.read_bytes()
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n", data):
        end = data.find(b"endstream", match.end())
        if end < 0:
            continue
        raw = data[match.end():end]
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw
        chunks.extend(
            bytes.fromhex(item.group(1).decode()).decode("utf-16-be")
            for item in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content)
        )
    return "\n".join(chunks)


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
    return re.sub(r"<[^>]+>", "", xml)


def _xlsx_text(path: Path) -> str:
    texts: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.endswith(".xml") and ("sheet" in name or "sharedStrings" in name):
                xml = archive.read(name).decode("utf-8", errors="replace")
                texts.extend(re.findall(
                    r"<(?:[A-Za-z0-9]+:)?t[^>]*>(.*?)</(?:[A-Za-z0-9]+:)?t>",
                    xml, re.DOTALL,
                ))
    return "\n".join(texts)


class _Audit:
    """Real run, real anchors, real frozen candidates, real Standard review."""

    def __init__(self, root: Path, *, ledger: str = LEDGER, contract: str = CONTRACT,
                 payment: str = PAYMENT, approval: str = APPROVAL,
                 findings: dict[str, list[dict]] | None = None):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        source = Path(self.tmp.name) / "input"
        source.mkdir(parents=True)
        (source / "ledger.csv").write_text(ledger)
        (source / "contract.md").write_text(contract)
        (source / "payment.md").write_text(payment)
        (source / "approval.md").write_text(approval)
        self.run = create_run(root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run.run_dir / "task.md").write_text("# 审计任务\n核对付款、合同与审批。\n")
        ingest_snapshot(self.run.run_dir, source)
        self.anchors = json.loads((self.run.run_dir / "evidence" / "anchors.json").read_text())
        self.by_row: dict[str, str] = {}
        for anchor_id, anchor in sorted(self.anchors.items()):
            row = (anchor.get("locator_payload") or {}).get("row_id")
            if row:
                self.by_row.setdefault(row, anchor_id)
        self.findings = findings if findings is not None else {
            "claude": [
                self.finding("F-1", O1, [self.row_ref("r1"), self.row_ref("r2")], "5000.00"),
                self.finding("F-2", ERROR, [self.row_ref("r4")], "3800.00"),
                self.finding("F-3", O2, [self.row_ref("r6"), self.text_ref("5835.00")], "165.00"),
                self.finding("F-4", WRONG_AMOUNT, [self.row_ref("r6"), self.text_ref("5835.00")], "166.00"),
                self.finding("F-5", NEVER_APPROVED, [self.text_ref("没有 C04 的审批记录")], None),
                self.finding("F-6", HEDGED, [self.text_ref("没有 C04 的审批记录")], None),
            ]
        }
        for worker, rows in self.findings.items():
            self.write_result(worker, rows)
        freeze_baseline(self.run.run_dir, rubric=build_rubric("Document"))

    def close(self):
        self.tmp.cleanup()

    def row_ref(self, row_id: str) -> dict:
        anchor_id = self.by_row[row_id]
        return {
            "anchor_id": anchor_id,
            "relative_path": "ledger.csv",
            "locator": f"row {row_id}",
            "excerpt_or_value": self.anchors[anchor_id]["excerpt_or_value"],
        }

    def text_ref(self, fragment: str) -> dict:
        for anchor_id, anchor in sorted(self.anchors.items()):
            text = str(anchor.get("excerpt_or_value") or "")
            if fragment in text:
                return {
                    "anchor_id": anchor_id,
                    "relative_path": (anchor.get("locator_payload") or {}).get("path"),
                    "locator": f"contains {fragment}",
                    "excerpt_or_value": text,
                }
        raise AssertionError(f"no anchor contains {fragment!r}")

    @staticmethod
    def finding(finding_id: str, statement: str, refs: list[dict], amount: str | None) -> dict:
        return {
            "finding_id": finding_id, "statement": statement, "kind": "fact",
            "amount_decimal": amount, "evidence_refs": refs,
            "reasoning": "synthetic", "counter_evidence": [], "limitations": [],
            "severity": "high", "confidence": 0.9, "follow_up": "none",
        }

    def write_result(self, worker: str, findings: list[dict]) -> None:
        worker_dir = self.run.run_dir / "workers" / worker
        worker_dir.mkdir(parents=True, exist_ok=True)
        (worker_dir / "result.json").write_text(json.dumps({
            "schema_version": "1.0", "summary": "synthetic", "findings": findings,
            "assumptions": [], "unresolved_questions": [], "recommendations": [],
        }))
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest.setdefault("workers", {})[worker] = {
            "status": "SUCCESS", "eligible": True, "current_attempt_id": f"a-{worker}",
        }
        manifest["strategy"] = "review"
        manifest["review_depth"] = "Standard"
        manifest_path.write_text(json.dumps(manifest))
        (self.run.run_dir / "progress-map.json").write_text(
            json.dumps({chr(ord("A") + i): wid for i, wid in enumerate(sorted(manifest["workers"]))})
        )
        from arena.runtime.events import append as append_event

        append_event(
            self.run.run_dir / "events.jsonl", "RESULT_FROZEN",
            {"attempt_id": f"a-{worker}", "eligible": True},
            idempotency_key=f"result-frozen:a-{worker}", run_id=self.run.manifest["run_id"],
        )

    def claim_id(self, finding_id: str, worker: str = "claude") -> str:
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text())
        slot = next(slot for slot, wid in progress.items() if wid == worker)
        return f"{slot}:{finding_id}"

    def review(self, evaluator) -> dict:
        from arena.config import default_config

        budgets = dict(default_config().review)
        budgets["max_tool_rounds"] = 256
        return run_review(
            self.run.run_dir, self.run.run_dir, strategy="review",
            budgets=budgets, evaluator=evaluator,
        )

    def freeze(self) -> None:
        judge = self.run.run_dir / "judge"
        judge.mkdir(parents=True, exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\nsynthetic RC07\n")
        slot = self.claim_id("F-1").split(":", 1)[0]
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": slot, "accuracy": 80}))


class _AllSupported:
    """A model fooled by verbatim citations: says every claim is supported."""

    def __call__(self, *, kind="evidence_domain", **kwargs):
        claims = []
        for claim in kwargs.get("claims") or []:
            refs = [
                ref.get("anchor_id") for ref in claim.get("refs") or []
                if isinstance(ref, dict) and ref.get("anchor_id")
            ]
            claims.append({
                "claim_id": claim.get("claim_id"),
                "support": "supported",
                "sufficiency": "sufficient",
                "supporting_refs": refs,
                "counter_refs": [],
                "reason": "the cited rows look real",
            })
        return {"claims": claims}


class Rc07SupportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.audit = _Audit(self.root)

    def tearDown(self):
        self.audit.close()

    def _records(self) -> dict[str, dict]:
        snapshot = latest_snapshot(self.audit.run.run_dir)
        return {
            claim_id: load_support(self.audit.run.run_dir, claim_id, snapshot["snapshot_sha256"])
            for claim_id in [
                self.audit.claim_id(f"F-{index}") for index in range(1, 7)
            ]
        }

    def test_l1_l2_can_pass_while_l3_l4_fail(self):
        report = self.audit.review(_AllSupported())
        self.assertTrue(report["completed"], report.get("reason"))
        snapshot = latest_snapshot(self.audit.run.run_dir)
        by_id = {claim["claim_id"]: claim for claim in snapshot["claims"]}
        wrong = by_id[self.audit.claim_id("F-2")]
        # L1/L2 passed: the cited P004 row resolves and the excerpt is exact.
        self.assertTrue(wrong["evidence_refs"])
        self.assertFalse(wrong["rejected_refs"])
        self.assertIn("P004", wrong["evidence_refs"][0]["excerpt_or_value"])
        records = self._records()
        self.assertEqual(records[self.audit.claim_id("F-1")]["support_status"], "supported")
        self.assertEqual(records[self.audit.claim_id("F-1")]["sufficiency_status"], "sufficient")
        # L3/L4 failed on the verbatim-but-wrong duplicate claim.
        self.assertEqual(records[self.audit.claim_id("F-2")]["support_status"], "contradicted")
        self.assertEqual(records[self.audit.claim_id("F-2")]["sufficiency_status"], "insufficient")
        self.assertEqual(records[self.audit.claim_id("F-2")]["checks"][0]["layer"], "L3")

    def test_amount_165_passes_and_166_does_not(self):
        self.audit.review(_AllSupported())
        records = self._records()
        right = records[self.audit.claim_id("F-3")]
        wrong = records[self.audit.claim_id("F-4")]
        self.assertEqual(right["support_status"], "supported")
        self.assertEqual(wrong["support_status"], "contradicted")
        self.assertIn("165.00", right["reason"])
        self.assertIn("165.00", wrong["reason"], "the reason states the recomputed excess, not the claimed 166")

    def test_approval_absence_is_not_proof_of_never_approved(self):
        self.audit.review(_AllSupported())
        records = self._records()
        never = records[self.audit.claim_id("F-5")]
        hedged = records[self.audit.claim_id("F-6")]
        self.assertEqual(never["support_status"], "unresolved")
        self.assertEqual(never["sufficiency_status"], "insufficient")
        self.assertIn("cannot prove", never["reason"])
        self.assertEqual(hedged["support_status"], "supported")

    def test_rejected_claims_never_reach_delivery_or_office(self):
        self.audit.review(_AllSupported())
        self.audit.freeze()
        context = RunContext(self.audit.run.run_dir)
        for index in range(1, 7):
            create_decision(
                context, claim_id=self.audit.claim_id(f"F-{index}"),
                decision_type="accept", reason="operator accepted the reviewed claim",
            )
        delivery = build_delivery(context, delivery_id="rc07", delivery_strategy="fusion")
        body_ids = {claim["claim_id"] for claim in delivery["body_claims"]}
        self.assertIn(self.audit.claim_id("F-1"), body_ids)
        self.assertIn(self.audit.claim_id("F-3"), body_ids)
        for failed in ("F-2", "F-4", "F-5"):
            self.assertNotIn(self.audit.claim_id(failed), body_ids, failed)
        log = {entry["claim_id"]: entry for entry in delivery["review_log"]}
        self.assertEqual(log[self.audit.claim_id("F-2")]["status"], "unresolved")
        exports = self.root / "exports"
        readers = {"word": _docx_text, "excel": _xlsx_text, "pdf": _pdf_text}
        for fmt, reader in readers.items():
            result = export_delivery(
                delivery, output_dir=exports, fmt=fmt,
                source_dir=self.audit.run.run_dir / "deliveries",
            )
            path = exports / str(result["path"])
            text = reader(path)
            self.assertNotIn("166.00", text, f"{fmt} carried the wrong amount")
            self.assertNotIn("C03/INV003 存在重复支付", text, f"{fmt} carried the wrong duplicate")
            self.assertNotIn("确定从未审批", text, f"{fmt} carried the unsupported approval claim")
            self.assertIn("165.00", text, f"{fmt} lost the correct over-cap fact")

    def test_repeating_the_same_payment_row_is_not_a_duplicate(self):
        """P1: one payment cited twice is still one payment, not two payments."""
        audit = _Audit(self.root / "duplicate-anchor")
        self.addCleanup(audit.close)
        valid = audit.finding("F-1", O1, [audit.row_ref("r1"), audit.row_ref("r2")], "5000.00")
        repeated = audit.finding(
            "F-2", ERROR, [audit.row_ref("r4"), audit.row_ref("r4")], "3800.00",
        )
        audit.write_result("claude", [valid, repeated])
        report = audit.review(_AllSupported())
        self.assertTrue(report["completed"], report.get("reason"))
        snapshot = latest_snapshot(audit.run.run_dir)
        claim_id = audit.claim_id("F-2")
        record = load_support(audit.run.run_dir, claim_id, snapshot["snapshot_sha256"])
        # The same source row is one payment; the duplicate-payment rule must
        # not count its repeated citation as a second paid row.
        self.assertEqual(record["support_status"], "contradicted")
        self.assertEqual(record["sufficiency_status"], "insufficient")
        self.assertIn("1 paid row", record["reason"])

        audit.freeze()
        context = RunContext(audit.run.run_dir)
        for finding_id in ("F-1", "F-2"):
            create_decision(
                context, claim_id=audit.claim_id(finding_id),
                decision_type="accept", reason="operator accepted the reviewed claim",
            )
        delivery = build_delivery(context, delivery_id="rc07-duplicate", delivery_strategy="fusion")
        body_ids = {claim["claim_id"] for claim in delivery["body_claims"]}
        self.assertIn(audit.claim_id("F-1"), body_ids)
        self.assertNotIn(claim_id, body_ids)
        exports = self.root / "duplicate-exports"
        readers = {"word": _docx_text, "excel": _xlsx_text, "pdf": _pdf_text}
        for fmt, reader in readers.items():
            result = export_delivery(
                delivery, output_dir=exports, fmt=fmt,
                source_dir=audit.run.run_dir / "deliveries",
            )
            text = reader(exports / str(result["path"]))
            self.assertNotIn("C03/INV003 存在重复支付", text, f"{fmt} carried the repeated-row claim")
            self.assertIn("C01/INV001", text, f"{fmt} lost the genuine duplicate")

    def test_tampered_support_record_is_refused(self):
        self.audit.review(_AllSupported())
        snapshot = latest_snapshot(self.audit.run.run_dir)
        from arena.review.support import _support_path

        claim_id = self.audit.claim_id("F-2")
        path = _support_path(self.audit.run.run_dir, claim_id, snapshot["snapshot_sha256"])
        record = json.loads(path.read_text())
        record["support_status"] = "supported"
        record["sufficiency_status"] = "sufficient"
        path.write_text(json.dumps(record))
        with self.assertRaises(SupportError):
            load_support(self.audit.run.run_dir, claim_id, snapshot["snapshot_sha256"])

    def test_a_v2_new_claim_needs_its_own_support_record(self):
        self.audit.review(_AllSupported())
        snapshot_v2(
            self.audit.run.run_dir,
            withdrawn=[],
            new_claims=[{
                "claim_id": "review:NEW-1",
                "statement": O2,
                "amount_decimal": "165.00",
                "evidence_refs": [self.audit.row_ref("r6")],
            }],
            rubric=build_rubric("Document"),
        )
        self.audit.freeze()
        context = RunContext(self.audit.run.run_dir)
        create_decision(
            context, claim_id="review:NEW-1", decision_type="accept", reason="new evidence",
        )
        before = build_delivery(context, delivery_id="v2-before", delivery_strategy="winner")
        self.assertNotIn("review:NEW-1", {claim["claim_id"] for claim in before["body_claims"]})

        snapshot = latest_snapshot(self.audit.run.run_dir)
        claim = next(item for item in snapshot["claims"] if item["claim_id"] == "review:NEW-1")
        outcome = evaluate_support(
            claim, self.audit.anchors, [],
            evaluator_verdict={
                "support": "supported", "sufficiency": "sufficient",
                "supporting_refs": [claim["evidence_refs"][0]["anchor_id"]],
                "reason": "P006 pays 6000 against the 5835 cap",
            },
        )
        record_support(
            self.audit.run.run_dir,
            claim=claim,
            snapshot_sha256=snapshot["snapshot_sha256"],
            support_status=outcome["support_status"],
            sufficiency_status=outcome["sufficiency_status"],
            reason=outcome["reason"],
            supporting_refs=outcome["supporting_refs"],
            checks=outcome["checks"],
            rubric_hash=claim.get("rubric_hash"),
            evaluator_source="deterministic",
        )
        after = build_delivery(context, delivery_id="v2-after", delivery_strategy="winner")
        self.assertIn("review:NEW-1", {claim["claim_id"] for claim in after["body_claims"]})


class Rc07VariantTests(unittest.TestCase):
    """Different names/amounts prove the rules are not hardcoded to C01/C05."""

    def test_variant_ledger_falsifies_the_same_errors(self):
        ledger = """id,date,contract,invoice,amount,payment_status
Q101,2026-03-04,C07,INV007,7200.00,paid
Q102,2026-03-05,C08,INV008,9100.00,paid
Q103,2026-03-06,C09,INV009,9000.00,paid
"""
        contract = """# 不同名称的合同
C07 合同最高支付金额 7000.00 元。
C08 合同总额 9100.00 元，对应发票 INV008 仅应支付一次。
C09 合同总额 9000.00 元，对应发票 INV009 仅应支付一次。
"""
        root = Path(tempfile.mkdtemp())
        wrong_dup = "C08/INV008 存在重复支付，同一发票被支付两次。"
        right_cap = "C07 实际支付 7200.00 元，超出合同上限 7000.00 元共 200.00 元。"
        audit = _Audit(root, ledger=ledger, contract=contract, payment="", findings={})
        findings = [
            _Audit.finding("V-1", wrong_dup, [audit.row_ref("r2")], "9100.00"),
            _Audit.finding("V-2", right_cap, [audit.row_ref("r1"), audit.text_ref("7000.00")], "200.00"),
        ]
        audit.write_result("claude", findings)
        try:
            audit.review(_AllSupported())
            snapshot = latest_snapshot(audit.run.run_dir)
            records = {
                audit.claim_id("V-1"): load_support(audit.run.run_dir, audit.claim_id("V-1"), snapshot["snapshot_sha256"]),
                audit.claim_id("V-2"): load_support(audit.run.run_dir, audit.claim_id("V-2"), snapshot["snapshot_sha256"]),
            }
            self.assertEqual(records[audit.claim_id("V-1")]["support_status"], "contradicted")
            self.assertEqual(records[audit.claim_id("V-2")]["support_status"], "supported")
            self.assertIn("200.00", records[audit.claim_id("V-2")]["reason"])
        finally:
            audit.close()
            import shutil

            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
