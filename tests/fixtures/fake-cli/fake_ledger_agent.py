#!/usr/bin/env python3
"""Synthetic Document worker for the browser workbench test (test-only).

It reads the frozen ``input/ledger.csv`` and emits one finding that cites the
two real payment rows. Anchor ids are derived with the SAME public functions
the ingest uses, so the review's ClaimSnapshot resolves them as genuine
anchors — nothing points at a nonexistent source.

This is a test double. It proves the software chain (workspace -> result ->
snapshot -> evidence -> delivery), not model intelligence.
"""
import csv
import hashlib
import json
import os
from pathlib import Path


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _anchor(relative: str, row_id: str, row_text: str) -> dict:
    payload = {
        "path": relative,
        "row_id": row_id,
        "column_name": None,
        "row_hash": _sha(row_text),
    }
    canonical = json.dumps(
        {
            "file_id": "F" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16],
            "locator_type": "csv",
            "locator_payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return {
        "anchor_id": "A" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
        "relative_path": relative,
        "locator": f"row {row_id}",
        "excerpt_or_value": row_text,
    }


def main() -> int:
    ledger = Path("input/ledger.csv")
    rows = list(csv.reader(ledger.read_text(encoding="utf-8-sig").splitlines()))
    wanted = {"P001": "r1", "P002": "r2"}
    refs = []
    for index in range(1, len(rows)):
        row = rows[index]
        if row and row[0] in wanted:
            refs.append(_anchor("ledger.csv", wanted[row[0]], ",".join(row)))
    Path("output").mkdir(exist_ok=True)
    Path("output/result.json").write_text(json.dumps({
        "schema_version": "1.0",
        "summary": "synthetic duplicate-payment finding",
        "findings": [{
            "finding_id": "F-1",
            "statement": "P001/P002 重复支付 5000.00 元。",
            "kind": "fact",
            "evidence_refs": refs,
            "counter_evidence": [],
            "limitations": [],
            "severity": "important",
            "confidence": 0.9,
            "follow_up": "核实并追回重复支付款项",
            "reasoning": "test-only deterministic worker",
        }],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }, ensure_ascii=False), encoding="utf-8")
    Path("output/report.md").write_text("synthetic duplicate payment\n", encoding="utf-8")
    print(json.dumps({"is_error": False, "subtype": "success", "result": "synthetic"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
