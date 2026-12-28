#!/usr/bin/env python3
"""Synthetic worker that can fail once for downgrade-policy integration tests."""
import json
import os
import sys
from pathlib import Path

if "--version" in sys.argv:
    print("fake-reasoning 0.0")
    raise SystemExit(0)

if os.environ.get("FAKE_REASONING_FAIL") == "1":
    Path("reasoning-failure.log").write_text("reasoning_timeout: synthetic reasoning token cap\n", encoding="utf-8")
    print(json.dumps({"type": "item.completed", "item": {"type": "error", "message": "reasoning_timeout: synthetic reasoning token cap"}}))
    raise SystemExit(1)

Path("output").mkdir(exist_ok=True)
result = {
    "schema_version": "1.0",
    "summary": "synthetic success",
    "findings": [],
    "assumptions": [],
    "unresolved_questions": [],
    "recommendations": [],
}
Path("output/result.json").write_text(json.dumps(result), encoding="utf-8")
Path("output/report.md").write_text("synthetic success\n", encoding="utf-8")
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "synthetic success"}}))
print(json.dumps({"type": "turn.completed", "usage": {}}))
