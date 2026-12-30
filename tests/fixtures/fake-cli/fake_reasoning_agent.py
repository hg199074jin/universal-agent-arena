#!/usr/bin/env python3
"""Synthetic worker that can fail once for downgrade-policy integration tests."""
import json
import os
import sys
from pathlib import Path

if "--version" in sys.argv:
    print("fake-reasoning 0.0")
    raise SystemExit(0)

is_high = any('model_reasoning_effort="high"' in arg for arg in sys.argv)
print(json.dumps({"type": "session", "id": "synthetic-reasoning-high" if is_high else "synthetic-reasoning-low"}))
if os.environ.get("FAKE_REASONING_FAIL") == "1" and is_high:
    reason = os.environ.get("FAKE_REASONING_REASON", "reasoning_timeout: synthetic reasoning token cap")
    Path("reasoning-failure.log").write_text(reason + "\n", encoding="utf-8")
    print(json.dumps({"type": "item.completed", "item": {"type": "error", "message": reason}}))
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
