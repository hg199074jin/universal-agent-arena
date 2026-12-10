"""Delivery validation: decision -> claim -> check -> evidence -> artifact traceability."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def validate_delivery(context, delivery: dict[str, Any]) -> dict[str, Any]:
    """Every included claim traces to a decision AND to resolving evidence.

    F16: the docstring promised the claim's evidence resolves in the frozen
    snapshot, but the code only re-read the decision's ``source_hashes`` — so a
    body row could cite an anchor that does not exist, or quote a sentence the
    anchor never contained, and still validate. Both are re-proved here against
    the frozen anchor dictionary (L1 resolution + L2 excerpt containment), from
    the DELIVERY document rather than from the snapshot it was built from, so a
    tampered or hand-written delivery cannot borrow the snapshot's credibility.
    """
    run_dir = context.run_dir
    evidence_dir = run_dir / "evidence"
    anchors: dict[str, Any] = {}
    anchors_path = evidence_dir / "anchors.json"
    if anchors_path.exists():
        try:
            anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            anchors = {}
    if not isinstance(anchors, dict):
        anchors = {}
    manifest_summary = {}
    summary_path = evidence_dir / "manifest-summary.json"
    if summary_path.exists():
        try:
            manifest_summary = json.loads(summary_path.read_text(encoding="utf-8"))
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
        if claim.get("status") != "included":
            # Rejected / withdrawn / excluded-by-strategy rows are review-log
            # entries: they carry no fact into the body, so they need no trace.
            report.append(f"{claim_id}: {claim.get('status')} (not part of the report body)")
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
        for problem in _evidence_problems(claim_id, claim.get("evidence_refs"), anchors):
            problems.append(problem)
        report.append(f"{claim_id}: traced decision {decision['decision_id']}")

    return {
        "valid": not problems,
        "problems": problems,
        "unresolved": unresolved,
        "trace_report": report,
    }


def _evidence_problems(claim_id: str, refs: Any, anchors: dict[str, Any]) -> list[str]:
    """L1+L2 re-proof of one body row's citations against the frozen anchors.

    A body row must cite at least one anchor; each cited anchor must resolve;
    each quoted excerpt must actually occur in the anchored text. A row whose
    citations are ALL rejected is not traceable and fails validation.
    """
    problems: list[str] = []
    if not isinstance(refs, list) or not refs:
        return [f"{claim_id}: body claim carries no evidence refs"]
    verified = 0
    for ref in refs:
        if not isinstance(ref, dict):
            problems.append(f"{claim_id}: evidence ref is not an object")
            continue
        anchor_id = ref.get("anchor_id")
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if not isinstance(anchor, dict):
            problems.append(f"{claim_id}: evidence anchor {anchor_id!r} does not resolve")
            continue
        excerpt = ref.get("excerpt")
        text = str(anchor.get("excerpt_or_value") or "")
        if not isinstance(excerpt, str) or not excerpt.strip():
            problems.append(f"{claim_id}: evidence ref {anchor_id} quotes no excerpt")
            continue
        if excerpt not in text:
            problems.append(
                f"{claim_id}: evidence ref {anchor_id} quotes text the anchor does not contain"
            )
            continue
        recorded = ref.get("content_hash")
        if recorded and anchor.get("content_hash") and recorded != anchor.get("content_hash"):
            problems.append(f"{claim_id}: evidence ref {anchor_id} content hash does not match the anchor")
            continue
        verified += 1
    if not verified and not problems:
        problems.append(f"{claim_id}: no evidence ref could be verified")
    return problems
