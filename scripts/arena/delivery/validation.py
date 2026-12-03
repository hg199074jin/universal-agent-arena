"""Delivery validation: decision -> claim -> check -> evidence -> artifact traceability."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def validate_delivery(context, delivery: dict[str, Any]) -> dict[str, Any]:
    """Every included claim traces to a decision, whose evidence resolves in the
    frozen snapshot. Unresolved claims are reported (not blocking); a broken
    trace on an included claim fails validation."""
    run_dir = context.run_dir
    evidence_dir = run_dir / "evidence"
    anchors: dict[str, Any] = {}
    anchors_path = evidence_dir / "anchors.json"
    if anchors_path.exists():
        try:
            anchors = json.loads(anchors_path.read_text())
        except (OSError, json.JSONDecodeError):
            anchors = {}
    manifest_summary = {}
    summary_path = evidence_dir / "manifest-summary.json"
    if summary_path.exists():
        try:
            manifest_summary = json.loads(summary_path.read_text())
        except (OSError, json.JSONDecodeError):
            manifest_summary = {}
    known_artifacts = {entry.get("file_id") for entry in manifest_summary.get("files", [])}

    report: list[str] = []
    problems: list[str] = []
    unresolved: list[str] = []
    for claim in delivery.get("claims", []):
        claim_id = claim.get("claim_id")
        if claim.get("status") == "unresolved":
            unresolved.append(claim_id)
            report.append(f"{claim_id}: unresolved (re-verification required, not blocking)")
            continue
        decision = claim.get("decision") or {}
        if not decision.get("decision_id"):
            problems.append(f"{claim_id}: no decision record")
            continue
        anchors_referenced = [
            item for item in decision.get("source_hashes", []) if item in anchors
        ]
        if decision.get("source_hashes") and not anchors_referenced:
            problems.append(f"{claim_id}: decision source_hashes do not resolve to frozen anchors")
        for artifact in (decision.get("artifact_ids") or []):
            if artifact not in known_artifacts:
                problems.append(f"{claim_id}: artifact {artifact} not in the frozen manifest")
        report.append(f"{claim_id}: traced decision {decision['decision_id']}")

    return {
        "valid": not problems,
        "problems": problems,
        "unresolved": unresolved,
        "trace_report": report,
    }
