#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path


def main():
    if os.environ.get("FAKE_MODE") == "sleep":
        time.sleep(30)
    if os.environ.get("FAKE_SLEEP_SECONDS"):
        time.sleep(float(os.environ["FAKE_SLEEP_SECONDS"]))
    if os.environ.get("FAKE_CLAUDE_SLEEP_SECONDS"):
        time.sleep(float(os.environ["FAKE_CLAUDE_SLEEP_SECONDS"]))
    Path("output").mkdir(exist_ok=True)
    result = {
        "schema_version": "1.0",
        "summary": "fake complete",
        "findings": [],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }
    if os.environ.get("FAKE_BUILD") == "1":
        result["changed_files"] = []
        result["tests"] = {"summary": "fake tests", "commands": ["python3 -m unittest"], "self_reported": True}
    Path("output/result.json").write_text(json.dumps(result) if os.environ.get("FAKE_INVALID") != "1" else {})
    Path("output/report.md").write_text("fake complete\n")
    # The fake CLI speaks BOTH adapter shapes (chosen by argv[1]: claude
    # uses "-p", codex uses "exec"). Real CLIs are unaffected.
    if len(sys.argv) > 1 and sys.argv[1] == "exec":
        print(json.dumps({
            "type": "item.completed",
            "item": {"type": "agent_message", "text": "fake complete"},
        }))
        print(json.dumps({"type": "turn.completed", "usage": {"total_tokens": 10}}))
        return
    payload = {"is_error": False, "subtype": "success", "result": "fake complete"}
    model = os.environ.get("FAKE_MODEL")
    if model:
        payload["modelUsage"] = {"fake": {"canonicalModel": model}}
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
