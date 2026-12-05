"""RC07 probe: does a verbatim-but-wrong claim reach the delivered report?

Run against 5708fa4 and the closure worktree. It uses the production Standard
review + delivery path with an evaluator that marks every claim supported (the
"citation exists therefore it is true" failure mode).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from arena.delivery.synthesis import build_delivery
from arena.delivery.version import RunContext, create_decision
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.evidence import run_review
from arena.review.rubric import build_rubric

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
C05 合同最高支付金额 5835.00 元，未见合同变更。
"""
PAYMENT = """# 付款确认
P001、P002 均实际全额支付，未退款或冲销。
P006 实际支付 6000.00 元。
"""
APPROVAL = """# 审批资料
已提供资料中没有 C04 的审批记录；不能据此认定实际未经审批。
"""
ERROR = "C03/INV003 存在重复支付，同一发票被支付两次。"
WRONG_AMOUNT = "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 166.00 元。"
NEVER = "C04 确定从未审批。"


class AllSupported:
    def __call__(self, *, kind="evidence_domain", **kw):
        return {"claims": [{
            "claim_id": claim.get("claim_id"), "support": "supported",
            "sufficiency": "sufficient",
            "supporting_refs": [
                ref.get("anchor_id") for ref in claim.get("refs") or []
                if isinstance(ref, dict) and ref.get("anchor_id")
            ],
            "reason": "the cited rows look real",
        } for claim in kw.get("claims") or []]}


def run(root: Path) -> dict:
    source = root / "input"
    source.mkdir(parents=True)
    (source / "ledger.csv").write_text(LEDGER)
    (source / "contract.md").write_text(CONTRACT)
    (source / "payment.md").write_text(PAYMENT)
    (source / "approval.md").write_text(APPROVAL)
    run_obj = create_run(root, task_sha256="a" * 64, workspace_type="Document")
    run_obj.run_dir.mkdir(parents=True, exist_ok=True)
    (run_obj.run_dir / "task.md").write_text("# audit\n")
    ingest_snapshot(run_obj.run_dir, source)
    anchors = json.loads((run_obj.run_dir / "evidence" / "anchors.json").read_text())
    by_row = {
        (anchor.get("locator_payload") or {}).get("row_id"): anchor_id
        for anchor_id, anchor in anchors.items()
        if (anchor.get("locator_payload") or {}).get("row_id")
    }
    approval_anchor = next(
        anchor_id for anchor_id, anchor in anchors.items()
        if "没有 C04" in str(anchor.get("excerpt_or_value") or "")
    )

    def row_ref(row_id: str) -> dict:
        anchor_id = by_row[row_id]
        return {"anchor_id": anchor_id, "excerpt_or_value": anchors[anchor_id]["excerpt_or_value"]}

    findings = [
        {"finding_id": "F-2", "statement": ERROR, "kind": "fact", "amount_decimal": "3800.00",
         "evidence_refs": [row_ref("r4")], "reasoning": "x", "counter_evidence": [],
         "limitations": [], "severity": "high", "confidence": 0.9, "follow_up": "none"},
        {"finding_id": "F-4", "statement": WRONG_AMOUNT, "kind": "fact", "amount_decimal": "166.00",
         "evidence_refs": [row_ref("r6")], "reasoning": "x", "counter_evidence": [],
         "limitations": [], "severity": "high", "confidence": 0.9, "follow_up": "none"},
        {"finding_id": "F-5", "statement": NEVER, "kind": "fact", "amount_decimal": None,
         "evidence_refs": [{"anchor_id": approval_anchor}], "reasoning": "x",
         "counter_evidence": [], "limitations": [], "severity": "high",
         "confidence": 0.9, "follow_up": "none"},
    ]
    worker = run_obj.run_dir / "workers" / "claude"
    worker.mkdir(parents=True)
    (worker / "result.json").write_text(json.dumps({"summary": "x", "findings": findings}))
    manifest_path = run_obj.run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["workers"] = {"claude": {"status": "SUCCESS", "eligible": True,
                                      "current_attempt_id": "a-claude"}}
    manifest["strategy"] = "review"
    manifest["review_depth"] = "Standard"
    manifest_path.write_text(json.dumps(manifest))
    (run_obj.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
    from arena.runtime.events import append as append_event

    append_event(
        run_obj.run_dir / "events.jsonl", "RESULT_FROZEN",
        {"attempt_id": "a-claude", "eligible": True},
        idempotency_key="result-frozen:a-claude", run_id=run_obj.manifest["run_id"],
    )
    review = run_review(run_obj.run_dir, run_obj.run_dir, strategy="review",
                        evaluator=AllSupported())
    judge = run_obj.run_dir / "judge"
    judge.mkdir(parents=True, exist_ok=True)
    (judge / "verdict.md").write_text("# v\n")
    (judge / "scorecard.json").write_text(json.dumps({"winner_slot": "A"}))
    context = RunContext(run_obj.run_dir)
    for finding_id in ("F-2", "F-4", "F-5"):
        create_decision(context, claim_id=f"A:{finding_id}", decision_type="accept",
                        reason="operator accepted the cited claim")
    delivery = build_delivery(context, delivery_id="probe", delivery_strategy="winner")
    statements = [claim.get("statement") for claim in delivery["body_claims"]]
    return {
        "review_completed": review.get("completed"),
        "body_statements": statements,
        "wrong_duplicate_delivered": ERROR in statements,
        "wrong_amount_delivered": WRONG_AMOUNT in statements,
        "unsupported_approval_delivered": NEVER in statements,
    }


with tempfile.TemporaryDirectory() as tmp:
    print(json.dumps(run(Path(tmp)), ensure_ascii=False, indent=2))
