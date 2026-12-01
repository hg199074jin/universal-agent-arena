#!/usr/bin/env python3
import json
import os
import time
from pathlib import Path


def main():
    if os.environ.get("FAKE_MODE") == "sleep":
        time.sleep(30)
    Path("output").mkdir(exist_ok=True)
    Path("output/result.json").write_text(json.dumps({
        "schema_version": "1.0",
        "summary": "fake complete",
        "findings": [],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }) if os.environ.get("FAKE_INVALID") != "1" else {})
    Path("output/report.md").write_text("fake complete\n")
    print(json.dumps({"is_error": False, "subtype": "success", "result": "fake complete"}))


if __name__ == "__main__":
    main()
