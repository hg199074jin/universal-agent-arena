#!/usr/bin/env python3
"""Replay-test worker: succeeds unless FAKE_TOGGLE=fail (codex-style envelope)."""
import json
import os
import sys
import time
from pathlib import Path

if "--version" in sys.argv:
    print("fake-toggle 0.0")
    raise SystemExit(0)

if os.environ.get("FAKE_MODE") == "sleep":
    time.sleep(30)
if os.environ.get("FAKE_SLEEP_SECONDS"):
    time.sleep(float(os.environ["FAKE_SLEEP_SECONDS"]))
if os.environ.get("FAKE_TOGGLE_SLEEP_SECONDS"):
    time.sleep(float(os.environ["FAKE_TOGGLE_SLEEP_SECONDS"]))

Path("output").mkdir(exist_ok=True)
invalid = os.environ.get("FAKE_TOGGLE") == "fail"
result = {
    "schema_version": "1.0",
    "summary": "toggle complete",
    "findings": [],
    "assumptions": [],
    "unresolved_questions": [],
    "recommendations": [],
}
Path("output/result.json").write_text(json.dumps({} if invalid else result))
Path("output/report.md").write_text("toggle complete\n")
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "toggle complete"}}))
print(json.dumps({"type": "turn.completed", "usage": {}}))
