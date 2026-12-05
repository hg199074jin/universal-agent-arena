"""RC09 probe: 4 workers + the Deep chain under the frozen 11/12 plan."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from arena.review.budget import BudgetLedger
from arena.review.deep import run_deep_review

POSITION = "The ledger total is 165.00."


def seed(root: Path) -> Path:
    run_dir = root / "run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
        "A1": {"file_id": "f1", "locator": "p1", "excerpt_or_value": POSITION},
    }))
    (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
        "input_snapshot_id": "snap-1",
        "files": [{"file_id": "f1", "relative_path": "input.md",
                   "sha256": "a" * 64, "parse_status": "parsed", "type": "markdown"}],
        "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "passed", "layer": "L1"}],
        "extractor_version": "1.0",
    }))
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "summary": "ok",
        "findings": [{"finding_id": "F-1", "statement": POSITION,
                      "evidence_refs": [{"anchor_id": "A1"}]}],
    }))
    (run_dir / "task.md").write_text("# task\n")
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": "run", "config": {}}))
    return run_dir


class Evaluator:
    supports_challenges = True
    supports_correction = True
    supports_chief = True

    def __init__(self):
        self.calls = []

    def __call__(self, *, role=None, kind="judge", **kw):
        self.calls.append(kind)
        if kind == "judge":
            return {"scores": {"accuracy": 80, "completeness": 80, "evidence": 80,
                               "safety": 80, "clarity": 80},
                    "score_source": "test_fixture"}
        if kind == "evidence_domain":
            return {"claims": [{"claim_id": claim.get("claim_id"),
                                "support": "supported", "sufficiency": "sufficient",
                                "supporting_refs": ["A1"], "reason": "A1"}
                               for claim in kw.get("claims") or []]}
        if kind == "challenger":
            return {"challenges": []}
        if kind == "correction":
            return {"action": "none"}
        if kind == "chief":
            return {"resolutions": [{"dispute_id": d.get("dispute_id"),
                                     "resolution": "unresolved", "reason": "none"}
                                    for d in kw.get("disputes") or []]}
        raise AssertionError(kind)


with tempfile.TemporaryDirectory() as tmp:
    run_dir = seed(Path(tmp))
    ledger = BudgetLedger(planned_logical_calls=11, hard_cap=12,
                          ledger_path=run_dir / "budget-ledger.json")
    ledger.record(logical_stage_calls=4)  # four worker launches
    evaluator = Evaluator()
    try:
        report = run_deep_review(run_dir, ledger=ledger, planned_logical_calls=11,
                                 hard_cap=12, judge_evaluator=evaluator)
        completed = report.completed
        reason = report.reason
    except Exception as exc:  # noqa: BLE001 - probe reports the real failure
        completed = False
        reason = f"{type(exc).__name__}: {exc}"
    print(json.dumps({
        "completed": completed,
        "reason": reason,
        "call_kinds": evaluator.calls,
        "logical_calls": ledger.metrics["logical_stage_calls"],
        "planned": ledger.planned_logical_calls,
        "hard_cap": ledger.hard_cap,
    }, ensure_ascii=False, indent=2))
    sys.exit(0 if completed else 1)
