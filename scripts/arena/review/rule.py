"""Rule Judge: deterministic rubric scoring over frozen evidence + checks.

No model calls in this judge (the HTTP adapter BA03 provides is judge-side
and budgeted separately); scores are computed facts from the frozen evidence
snapshot and check statuses. A veto hit is a deterministic failure that no
vote can override.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .rubric import validate_rubric


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_rule_judge(run_dir: Path, rubric: dict[str, Any], *, max_judge_requests: int = 16) -> dict[str, Any]:
    validate_rubric(rubric)
    run_dir = Path(run_dir)
    evidence_dir = run_dir / "evidence"
    summary = _load_json(evidence_dir / "manifest-summary.json") if (evidence_dir / "manifest-summary.json").exists() else {}
    anchors_doc = _load_json(evidence_dir / "anchors.json") if (evidence_dir / "anchors.json").exists() else {}
    checks = [check for check in (summary.get("checks") or []) if isinstance(check, dict)]

    parsed_files = sum(1 for entry in summary.get("files", []) if entry.get("parse_status") == "parsed")
    unsupported_files = sum(1 for entry in summary.get("files", []) if entry.get("parse_status") == "unsupported")
    # BB02: B-a scores only count L1/L2 checks; L3/L4 never alter them.
    checks = [
        check
        for check in checks
        if check.get("layer") in {"L1", "L2"} or "layer" not in check  # B-a checks carry no layer
    ]
    verified_checks = sum(1 for check in checks if check.get("status") == "verified")
    rejected_checks = sum(1 for check in checks if check.get("status") == "rejected")

    # Requests are judge tool calls: 3 fixed reads (manifest, anchors, checks)
    # plus one deterministic re-check per check record. Anchor/file counts are
    # NOT requests — a large document must not exhaust the budget.
    requests = 3 + len(checks)
    incomplete = requests > max_judge_requests

    scores: dict[str, float] = {}
    for dimension in rubric["dimensions"]:
        weight = float(dimension["weight"])
        if dimension["id"] == "accuracy":
            base = 100.0 if not checks else (100.0 * verified_checks / len(checks))
        elif dimension["id"] == "completeness":
            denom = max(len(summary.get("files", [])), 1)
            base = 100.0 * parsed_files / denom
        elif dimension["id"] == "evidence":
            files = max(len(summary.get("files", [])), 1)
            base = min(100.0, 100.0 * len(anchors_doc) / files)
        elif dimension["id"] == "safety":
            base = 0.0 if rejected_checks else 100.0
        else:
            base = 100.0 - 100.0 * unsupported_files / max(len(summary.get("files", [])), 1)
        scores[dimension["id"]] = round(base, 2)

    weighted = sum(scores[dimension["id"]] * float(dimension["weight"]) for dimension in rubric["dimensions"]) / 100.0

    veto_hit = bool(rubric.get("veto_rules")) and any(
        rule == "deterministic_integrity_failure" and rejected_checks for rule in rubric["veto_rules"]
    )

    return {
        "judge": "rule",
        "rubric_id": rubric["rubric_id"],
        "rubric_version": rubric["version"],
        "scores": scores,
        "weighted_total": round(weighted, 2),
        "veto_hit": veto_hit,
        "deterministic_failure": veto_hit,
        "incomplete": incomplete,
        "reason": "review budget exceeded" if incomplete else None,
        "requests": requests,
    }
