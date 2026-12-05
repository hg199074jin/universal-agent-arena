#!/usr/bin/env python3
"""Test-only synthetic agent for the three-arm comparison harness (V7 / S18-19).

This is an EXPLICITLY INJECTED test worker: it writes a real, schema-valid
``result.json`` from the arm's own spec file. It does not pretend to be a model
run — the comparison report marks every sample ``synthetic: true``, and the
harness REFUSES ``/bin/true`` (which produces no business result at all).

Protocol
- Adapters append their own flags; they are ignored here on purpose, so the same
  worker can be injected into the V1 baseline and the V3 product.
- ``--version`` answers the capability probe.
- The arm spec is read from ``$ARENA_SYNTH_SPEC`` (a per-arm file written by the
  wrapper the harness installs in that arm's own root):
  ``{"summary": ..., "findings": [{"statement": ..., "relative_path": ...,
  "locator": ..., "excerpt_or_value": ...}]}``
- The worker runs with cwd = the worker snapshot, so it writes ``result.json``
  and ``report.md`` exactly where both runners read them, and prints the
  claude-style envelope both adapters parse.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    if "--version" in sys.argv:
        print("synthetic-agent 1.0")
        return 0

    spec_path = os.environ.get("ARENA_SYNTH_SPEC")
    if not spec_path:
        print(json.dumps({
            "type": "result", "is_error": True,
            "result": "ARENA_SYNTH_SPEC is unset: this worker only runs under the harness",
        }))
        return 1
    try:
        spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"type": "result", "is_error": True, "result": f"spec unreadable: {exc}"}))
        return 1

    findings = []
    for index, item in enumerate(spec.get("findings") or [], start=1):
        statement = str(item["statement"])
        findings.append({
            "finding_id": f"F-{index:02d}",
            "statement": statement,
            "kind": str(item.get("kind") or "fact"),
            "evidence_refs": [{
                "relative_path": str(item.get("relative_path") or "input.md"),
                "locator": str(item.get("locator") or f"line {index}"),
                "excerpt_or_value": str(item.get("excerpt_or_value") or statement),
            }],
            "reasoning": str(item.get("reasoning") or "synthetic test worker"),
            "counter_evidence": list(item.get("counter_evidence") or []),
            "limitations": list(item.get("limitations") or []),
            "severity": str(item.get("severity") or "important"),
            "confidence": float(item.get("confidence", 0.9)),
            "follow_up": str(item.get("follow_up") or ""),
        })
    result = {
        "schema_version": "1.0",
        "summary": str(spec.get("summary") or "synthetic result"),
        "findings": findings,
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }
    # Both runners archive ONLY ``output/`` and verify every other prepared file
    # is byte-identical, so the business result belongs in output/ — writing it
    # at the workspace root would be rejected as a tampered input (reproduced:
    # "worker-prepared inputs changed during run").
    output = Path("output")
    output.mkdir(exist_ok=True)
    (output / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "report.md").write_text(
        f"# Synthetic report\n\n{result['summary']}\n", encoding="utf-8"
    )
    # Each adapter parses its OWN wire format. Answer in the caller's protocol:
    # codex's adapter reads JSONL `item.completed`/`turn.completed` events,
    # claude's reads one JSON envelope. Answering the wrong one makes a real
    # result invisible (reproduced: the hybrid arm's codex worker FAILED with
    # "no_final_message" while its result.json was perfectly valid).
    argv = sys.argv[1:]
    if "exec" in argv and "--json" in argv:
        print(json.dumps({
            "type": "item.completed",
            "item": {"type": "agent_message", "text": result["summary"]},
        }, ensure_ascii=False))
        print(json.dumps({
            "type": "turn.completed",
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }, ensure_ascii=False))
        return 0
    print(json.dumps({
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": result["summary"],
        "modelUsage": {
            "synthetic": {
                "canonicalModel": "synthetic-agent",
                "provider": "test-only",
            }
        },
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
