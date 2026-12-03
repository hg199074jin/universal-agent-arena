#!/usr/bin/env python3
"""Fake worker that returns one evidence-backed finding (CLI compatibility tests)."""
import json
import os
import sys
from pathlib import Path

if "--version" in sys.argv:
    print("fake-findings 0.0")
    raise SystemExit(0)

Path("output").mkdir(exist_ok=True)
input_file = Path("input/input.md")
excerpt = input_file.read_text().splitlines()[0] if input_file.exists() else "synthetic input"
result = {
    "schema_version": "1.0",
    "summary": "synthetic finding",
    "findings": [
        {
            "finding_id": "F-1",
            "statement": "The supplied input contains the synthetic marker.",
            "kind": "fact",
            "evidence_refs": [
                {
                    "relative_path": "input/input.md",
                    "locator": "line 1",
                    "excerpt_or_value": excerpt,
                }
            ],
            "reasoning": "The excerpt matches the supplied input.",
            "counter_evidence": [],
            "limitations": [],
            "severity": "info",
            "confidence": 0.9,
            "follow_up": "none",
        }
    ],
    "assumptions": [],
    "unresolved_questions": [],
    "recommendations": [],
}
Path("output/result.json").write_text(json.dumps(result))
Path("output/report.md").write_text("synthetic finding\n")
print(json.dumps({"is_error": False, "subtype": "success", "result": "synthetic finding"}))
