"""Evidence/Domain Judge: independent re-verification of anchors and claims.

Resolves every anchor referenced by frozen worker results against the frozen
anchor dictionary (exact match only), re-runs deterministic checks, and
detects duplicate-payment evidence. Identity/path/Cookie data never enters
the judge context (judge_identity_sealed). Budgets bound the work; exceeding
them is REVIEW_INCOMPLETE, never a silent truncation.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .rule import run_rule_judge


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def review_required(strategy: str) -> bool:
    """R11a: strategy=review (and debate, which reuses the same chain) requires
    completed Rule + Evidence review before verdict freeze."""
    return strategy in {"review", "debate"}


def run_evidence_judge(run_dir: Path, *, max_tool_rounds: int = 8) -> dict[str, Any]:
    run_dir = Path(run_dir)
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    referenced: list[str] = []
    for worker_result in sorted((run_dir / "workers").glob("*/result.json")) if (run_dir / "workers").exists() else []:
        try:
            payload = _load_json(worker_result)
        except (OSError, json.JSONDecodeError):
            continue
        # R06: refs live at BOTH the top level and nested under findings[] —
        # checking only the top level silently drops finding-level evidence.
        batches: list[Any] = []
        if isinstance(payload.get("evidence_refs"), list):
            batches.append(payload["evidence_refs"])
        findings = payload.get("findings")
        if isinstance(findings, list):
            for finding in findings:
                if isinstance(finding, dict) and isinstance(finding.get("evidence_refs"), list):
                    batches.append(finding["evidence_refs"])
        for refs in batches:
            for ref in refs:
                if isinstance(ref, dict):
                    anchor_id = ref.get("anchor_id")
                    if isinstance(anchor_id, str):
                        referenced.append(anchor_id)
                elif isinstance(ref, str) and ref.startswith("anchor:"):
                    referenced.append(ref.split(":", 1)[1])

    rounds = 0
    resolved: list[str] = []
    unresolved: list[str] = []
    for anchor_id in referenced:
        rounds += 1
        if anchor_id in anchors_doc:
            resolved.append(anchor_id)
        else:
            unresolved.append(anchor_id)
        if rounds >= max_tool_rounds:
            break

    incomplete = rounds >= max_tool_rounds and (len(referenced) > rounds or unresolved)
    # Duplicate-payment veto requires a deterministic check result saying so;
    # the mere presence of CSV evidence is not a duplicate finding.
    summary_path = run_dir / "evidence" / "manifest-summary.json"
    checks: list[dict] = []
    if summary_path.exists():
        try:
            checks = [check for check in (json.loads(summary_path.read_text()).get("checks") or []) if isinstance(check, dict)]
        except (OSError, json.JSONDecodeError):
            checks = []
    duplicate_evidence = any(
        check.get("status") == "rejected" and "duplicate" in str(check.get("reason", "")).lower()
        for check in checks
    )

    return {
        "judge": "evidence_domain",
        "referenced_anchors": len(referenced),
        "resolved": resolved,
        "unresolved": unresolved,
        "duplicate_payment_evidence": duplicate_evidence,
        "tool_rounds": rounds,
        "incomplete": incomplete,
        "reason": "review budget exceeded (max_tool_rounds)" if incomplete else None,
    }


def run_review(run_dir: Path, root: Path, *, strategy: str = "race", rubric: dict[str, Any] | None = None, budgets: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run Rule + Evidence/Domain judges and record REVIEW_COMPLETED.

    Returns a report; freeze gates read the manifest record. Race strategy
    records the review as informational (Gate A semantics unchanged).
    """
    run_dir = Path(run_dir)
    # R06: budgets come from the FROZEN RUN config, never a fresh default —
    # a run configured with tighter caps must not silently get defaults.
    # Production writes review budgets under manifest["config"]["review"];
    # manifest["review_budgets"] is accepted for direct test callers. Missing
    # keys merge from config defaults (never a bare KeyError).
    if budgets is None:
        try:
            manifest = json.loads((run_dir / "manifest.json").read_text())
            budgets = manifest.get("review_budgets") or (
                (manifest.get("config") or {}).get("review")
            )
        except (OSError, json.JSONDecodeError):
            budgets = None
    from ..config import default_config

    config = default_config()
    defaults = config.review
    effective_budgets = {
        key: (budgets.get(key, defaults[key]) if isinstance(budgets, dict) else defaults[key])
        for key in defaults
    }
    rubric = rubric or _default_rubric(run_dir)

    rule_report = run_rule_judge(run_dir, rubric, max_judge_requests=int(effective_budgets["max_judge_requests"]))
    evidence_report = run_evidence_judge(run_dir, max_tool_rounds=int(effective_budgets["max_tool_rounds"]))

    completed = not rule_report["incomplete"] and not evidence_report["incomplete"]
    deterministic_failure = bool(rule_report["veto_hit"] or evidence_report["duplicate_payment_evidence"])

    report = {
        "strategy": strategy,
        "completed": completed,
        "incomplete": not completed,
        "deterministic_failure": deterministic_failure,
        "rule": rule_report,
        "evidence_domain": evidence_report,
        "rubric_id": rubric["rubric_id"],
        "rubric_version": rubric["version"],
    }
    review_dir = run_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    (review_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return report


def _default_rubric(run_dir: Path) -> dict[str, Any]:
    from .rubric import build_rubric

    manifest_path = run_dir / "manifest.json"
    workspace_type = "Document"
    if manifest_path.exists():
        try:
            workspace_type = json.loads(manifest_path.read_text()).get("workspace_type", "Document")
        except (OSError, json.JSONDecodeError):
            pass
    return build_rubric(workspace_type)
