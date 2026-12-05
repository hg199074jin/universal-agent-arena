#!/usr/bin/env python3
"""Synthetic audit worker for the S26 full-chain demo (test-only).

Emits two findings on real ledger rows: the true duplicate payment (O1) and a
deliberately wrong "C02 duplicate" claim (FP-X1) that the Deep correction must
withdraw. Anchor ids are derived with the same functions ingest uses.
"""
import csv
import hashlib
import json
from pathlib import Path


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _anchor(relative: str, row_id: str, row_text: str) -> dict:
    payload = {"path": relative, "row_id": row_id, "column_name": None, "row_hash": _sha(row_text)}
    canonical = json.dumps({
        "file_id": "F" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16],
        "locator_type": "csv",
        "locator_payload": payload,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        "anchor_id": "A" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
        "relative_path": relative,
        "locator": f"row {row_id}",
        "excerpt_or_value": row_text,
    }


def main() -> int:
    rows = list(csv.reader(Path("input/ledger.csv").read_text(encoding="utf-8-sig").splitlines()))
    by_id = {}
    for index in range(1, len(rows)):
        row = rows[index]
        if row:
            by_id[row[0]] = _anchor("ledger.csv", f"r{index}", ",".join(row))
    findings = [
        {
            "finding_id": "F-1",
            "statement": "C01/INV001 被重复支付，超出应付金额 5000.00 元。",
            "kind": "fact",
            "evidence_refs": [by_id["P001"], by_id["P002"]],
            "reasoning": "P001/P002 同一合同同一发票两次全额支付",
            "counter_evidence": [],
            "limitations": [],
            "severity": "important",
            "confidence": 0.95,
            "follow_up": "核实并追回重复支付款项",
        },
        {
            "finding_id": "F-2",
            "statement": "C02/INV002 存在重复支付，同一发票被支付两次。",
            "kind": "fact",
            "evidence_refs": [by_id["P003"]],
            "reasoning": "synthetic wrong candidate (must be withdrawn)",
            "counter_evidence": [],
            "limitations": [],
            "severity": "important",
            "confidence": 0.7,
            "follow_up": "无",
        },
    ]
    Path("output").mkdir(exist_ok=True)
    Path("output/result.json").write_text(json.dumps({
        "schema_version": "1.0",
        "summary": "synthetic audit candidate",
        "findings": findings,
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }, ensure_ascii=False), encoding="utf-8")
    Path("output/report.md").write_text("synthetic audit candidate\n", encoding="utf-8")
    print(json.dumps({"is_error": False, "subtype": "success", "result": "synthetic audit"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
