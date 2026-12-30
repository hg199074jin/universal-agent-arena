from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .eligibility import worker_eligible
from .manifest import Run
from .schema import SchemaError, load_worker_schema, validate_worker_result

RESULT_LIMIT_BYTES = 8 * 1024 * 1024  # frozen threshold (g0-closure P1-07)
MAX_JSON_DEPTH = 64


def _normalized_overlap_text(text: str) -> str:
    """Casefold and remove whitespace/punctuation for abstract consistency checks."""
    return re.sub(r"[\W_]+", "", text.casefold())


def _report_matches_summary(summary: str, report: str) -> bool:
    """A JSON summary is usually an abstract, not a verbatim paragraph in report.md.

    Requiring literal substring containment misclassified detailed, consistent
    reports as conflicts and replaced them with the short summary.  Compare
    character-bigram coverage instead: an unrelated report has little overlap,
    while a genuinely related report rephrases the same concepts.  This is only
    a publication-safety heuristic; the JSON remains the authoritative result.
    """
    normalized_summary = _normalized_overlap_text(summary)
    normalized_report = _normalized_overlap_text(report)
    if not normalized_summary or normalized_summary in normalized_report:
        return True
    if len(normalized_summary) == 1:
        return normalized_summary in normalized_report
    summary_bigrams = {
        normalized_summary[index:index + 2]
        for index in range(len(normalized_summary) - 1)
    }
    report_bigrams = {
        normalized_report[index:index + 2]
        for index in range(len(normalized_report) - 1)
    }
    coverage = len(summary_bigrams & report_bigrams) / len(summary_bigrams)
    return coverage >= 0.5


def _json_depth(value, depth: int = 0) -> int:
    if isinstance(value, dict):
        return max([depth] + [_json_depth(child, depth + 1) for child in value.values()])
    if isinstance(value, list):
        return max([depth] + [_json_depth(child, depth + 1) for child in value])
    return depth


@dataclass
class ParsedResult:
    worker_id: str
    parse_status: str
    schema_valid: bool
    parse_degraded: bool = False
    unstructured_fallback: bool = False
    result: dict[str, Any] | None = None
    file_error: str | None = None
    report_conflict: bool = False
    report_warning: str | None = None
    report_present: bool = False
    errors: list[str] = field(default_factory=list)


def _extract_json_candidates(text: str) -> list[Any]:
    candidates: list[Any] = []
    try:
        candidates.append(json.loads(text))
    except json.JSONDecodeError:
        pass
    fenced_pattern = r"```(?:json)?\s*(.*?)```"
    remaining = re.sub(fenced_pattern, "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    if remaining:
        try:
            candidates.append(json.loads(remaining))
        except json.JSONDecodeError:
            pass
    for match in re.finditer(fenced_pattern, text, re.DOTALL | re.IGNORECASE):
        try:
            candidates.append(json.loads(match.group(1).strip()))
        except json.JSONDecodeError:
            continue
    unique = []
    seen = set()
    for candidate in candidates:
        marker = json.dumps(candidate, sort_keys=True, ensure_ascii=False)
        if marker not in seen:
            seen.add(marker)
            unique.append(candidate)
    return unique


def _resolve_snapshot_file(snapshot: Path, name: str, workspace_type: str | None) -> Path:
    """CR-012: resolve one worker output file inside the frozen snapshot.

    Build workers write under ``output/`` inside their worktree, so the frozen
    snapshot carries ``output/result.json`` / ``output/report.md`` first; a
    snapshot-root copy (legacy/synthetic workers) still wins when present.
    Document snapshots keep the files at the snapshot root.
    """
    if workspace_type == "Build":
        candidate = snapshot / "output" / name
        if candidate.exists():
            return candidate
    return snapshot / name


def parse_worker_result(
    run: Run,
    worker_id: str,
    schema_path: str | Path,
    final_message: str = "",
) -> ParsedResult:
    schema = load_worker_schema(schema_path)
    snapshot = run.run_dir / "workers" / worker_id / "snapshot"
    workspace_type = run.manifest.get("workspace_type")
    result_path = _resolve_snapshot_file(snapshot, "result.json", workspace_type)
    parsed = ParsedResult(worker_id=worker_id, parse_status="no_usable_result", schema_valid=False)
    candidate: Any = None
    if result_path.exists():
        try:
            raw_bytes = result_path.read_bytes()
        except OSError as exc:
            parsed.errors.append(f"result_unreadable: {exc}")
            return parsed
        if len(raw_bytes) > RESULT_LIMIT_BYTES:
            parsed.parse_status = "schema_invalid"
            parsed.errors.append(
                f"result_too_large: {len(raw_bytes)} > {RESULT_LIMIT_BYTES} bytes"
            )
            return parsed
        try:
            # utf-8-sig tolerates the BOM Windows PowerShell prepends (main 625637c);
            # v3 keeps the byte-size guard above.
            candidate = json.loads(raw_bytes.decode("utf-8-sig"))
            parsed.parse_status = "file"
        except (json.JSONDecodeError, UnicodeDecodeError):
            parsed.file_error = "invalid_json"
        if candidate is not None and _json_depth(candidate) > MAX_JSON_DEPTH:
            parsed.parse_status = "schema_invalid"
            parsed.errors.append(f"json_too_deep: > {MAX_JSON_DEPTH}")
            candidate = None
    file_schema_error = ""
    if candidate is not None:
        try:
            validate_worker_result(candidate, schema)
            if run.manifest.get("workspace_type") == "Build":
                missing = [name for name in ("changed_files", "tests") if name not in candidate]
                if missing:
                    raise SchemaError(f"Build result missing required fields: {missing}")
        except SchemaError as exc:
            file_schema_error = str(exc)
            parsed.errors.append(file_schema_error)
            candidate = None
    if candidate is None and final_message:
        candidates = [item for item in _extract_json_candidates(final_message) if isinstance(item, dict)]
        if len(candidates) == 1:
            candidate = candidates[0]
            parsed.parse_status = "final_json"
            parsed.parse_degraded = True
        elif len(candidates) > 1:
            parsed.errors.append("multiple_json_candidates")
    if candidate is None:
        if final_message and not file_schema_error:
            parsed.parse_status = "unstructured_fallback"
            parsed.unstructured_fallback = True
        elif file_schema_error:
            parsed.parse_status = "schema_invalid"
        return parsed
    try:
        validate_worker_result(candidate, schema)
        if run.manifest.get("workspace_type") == "Build":
            missing = [name for name in ("changed_files", "tests") if name not in candidate]
            if missing:
                raise SchemaError(f"Build result missing required fields: {missing}")
    except SchemaError as exc:
        parsed.errors.append(str(exc))
        parsed.parse_status = "schema_invalid"
        return parsed
    parsed.result = candidate
    parsed.schema_valid = True
    report_path = _resolve_snapshot_file(snapshot, "report.md", workspace_type)
    if report_path.exists():
        report = report_path.read_text(errors="replace", encoding="utf-8")
        summary = str(candidate.get("summary") or "")
        parsed.report_present = bool(report.strip())
        parsed.report_conflict = bool(summary and parsed.report_present and not _report_matches_summary(summary, report))
        if parsed.report_conflict:
            parsed.report_warning = "summary_report_low_overlap; original report preserved for judge review"
        elif not parsed.report_present:
            parsed.report_warning = "report_empty; original report preserved for judge review"
    else:
        parsed.report_warning = "report_missing"
    return parsed


def determine_quorum(
    valid_count: int,
    requested_count: int,
    *,
    strategy: str = "race",
    integration_ok: bool | None = None,
    candidate_groups: list[list[str]] | None = None,
) -> dict[str, Any]:
    """Strategy-aware quorum (C-T02/C-T03):
    - direct: 1/1 valid -> READY_FOR_VERIFICATION, never "degraded", ranking forbidden.
    - team: heterogeneous subtasks are never ranked; integration acceptance first.
    - hybrid: ranking only among same-baseline candidate groups.
    - review/race/debate keep the standard quorum shape."""
    if valid_count == 0:
        status = "FAILED_NO_VALID_CANDIDATE"
        ranking_allowed = False
    elif strategy == "direct" and valid_count >= 1:
        status = "READY_FOR_VERIFICATION"
        ranking_allowed = False
    elif valid_count == 1:
        status = "DEGRADED_SINGLE_CANDIDATE"
        ranking_allowed = False
    else:
        status = "READY_FOR_JUDGE"
        ranking_allowed = True
    if strategy == "hybrid":
        # Cross-baseline candidates are never compared: ranking needs >= 2
        # valid candidates sharing one (task_ref, baseline_group) group.
        groups = candidate_groups or []
        ranking_allowed = any(len(group) >= 2 for group in groups)
    if strategy == "team":
        ranking_allowed = False
        integration_ok = bool(integration_ok) if integration_ok is not None else None
        if integration_ok is None:
            status = "AWAITING_INTEGRATION"
        elif not integration_ok:
            status = "INTEGRATION_REJECTED"
    return {
        "status": status,
        "valid_count": valid_count,
        "requested_count": requested_count,
        "partial_quorum": valid_count < requested_count,
        "ranking_allowed": ranking_allowed,
        "integration_ok": integration_ok,
        "strategy": strategy,
    }


def finalize_results(run: Run, root: str | Path) -> dict[str, Any]:
    from .runtime import lifecycle

    schema_path = Path(root) / "schemas" / "worker-result.schema.json"
    lifecycle_ok = lifecycle.has_event_stream(run)
    frozen_attempts: set[str] = set()
    if lifecycle_ok:
        from .runtime.events import replay as replay_events

        for record in replay_events(lifecycle.run_stream(run)):
            if record.event["kind"] == "RESULT_FROZEN":
                frozen_attempts.add(str(record.payload.get("attempt_id")))
    valid_count = 0
    # Run-scoped integrity events (setup, interruption, cancel, judge packet) veto
    # the whole race. Worker-scoped events (a single worker's freeze failure) only
    # affect that worker, which is excluded through verification_status below.
    integrity_events = run.manifest.get("integrity_events") or []
    integrity_failed = any("worker" not in event for event in integrity_events)
    for worker_id, worker in run.manifest["workers"].items():
        parsed = parse_worker_result(run, worker_id, schema_path, str(worker.get("final_message") or ""))
        worker["parse_status"] = parsed.parse_status
        worker["schema_valid"] = parsed.schema_valid
        worker["parse_degraded"] = parsed.parse_degraded
        worker["unstructured_fallback"] = parsed.unstructured_fallback
        worker["report_conflict"] = parsed.report_conflict
        worker["report_warning"] = parsed.report_warning
        worker["report_present"] = parsed.report_present
        worker["parse_errors"] = parsed.errors
        verification_status = worker.get("verification_status")
        eligibility = worker_eligible(
            status=worker.get("status"),
            schema_valid=parsed.schema_valid,
            verification_status=verification_status,
            cleanup_verified=worker.get("cleanup_verified"),
            integrity_ok=not integrity_failed and verification_status != "INTEGRITY_FAILED",
            workspace_type=run.manifest.get("workspace_type"),
            postrun_verification=worker.get("postrun_verification"),
        )
        if worker.get("downgraded"):
            evidence = (worker.get("model_evidence") or {}).get("verification") or {}
            if evidence.get("business_usable") is not True:
                eligibility["eligible"] = False
                eligibility["reasons"].append("DOWNGRADE_EVIDENCE_UNQUALIFIED")
        worker["eligible"] = eligibility["eligible"]
        worker["eligibility"] = eligibility
        active_attempt = worker.get("status") in {"PENDING", "STARTING", "RUNNING"}
        attempt_id = worker.get("current_attempt_id") or f"{run.manifest['run_id']}-{worker_id}-1"
        if lifecycle_ok and not active_attempt and attempt_id not in frozen_attempts:
            lifecycle.append_run_event(
                run,
                "RESULT_FROZEN",
                {
                    "attempt_id": attempt_id,
                    "eligible": eligibility["eligible"],
                    "reasons": eligibility["reasons"],
                    "verification": eligibility["verification"],
                    "parse_status": parsed.parse_status,
                },
                key=f"result-frozen:{run.manifest['run_id']}:{attempt_id}",
                attempt_id=attempt_id,
            )
        if parsed.result is not None:
            result_path = run.run_dir / "workers" / worker_id / "result.json"
            result_path.write_text(json.dumps(parsed.result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            result_path.chmod(0o600)
            markdown = run.run_dir / "workers" / worker_id / "result.md"
            source_report = _resolve_snapshot_file(
                run.run_dir / "workers" / worker_id / "snapshot",
                "report.md",
                run.manifest.get("workspace_type"),
            )
            if source_report.exists():
                # CR-012: UTF-8 in, LF-normalized out — a Build report living
                # under snapshot/output/report.md is found like result.json.
                markdown.write_text(
                    source_report.read_text(errors="replace", encoding="utf-8"),
                    encoding="utf-8",
                    newline="\n",
                )
            else:
                markdown.write_text(
                    "# Report missing\n\nThe worker did not provide report.md. The structured result.json is preserved separately; no summary has been substituted as a full report.\n",
                    encoding="utf-8",
                    newline="\n",
                )
            markdown.chmod(0o600)
        if eligibility["eligible"]:
            valid_count += 1
    if lifecycle_ok:
        lifecycle.transition_if(run, "RUNNING", "CANDIDATES_FROZEN", reason="results_frozen")
        lifecycle.transition_if(run, "CANDIDATES_FROZEN", "VERIFYING", reason="eligibility_computed")
    quorum = determine_quorum(
        valid_count,
        len(run.manifest["workers"]),
        strategy=str(run.manifest.get("strategy") or "race"),
        integration_ok=run.manifest.get("team_integration_ok") if run.manifest.get("strategy") == "team" else None,
        candidate_groups=_candidate_baseline_groups(run),
    )
    evidence_entries = [
        (worker.get("model_evidence") or {}).get("verification")
        for worker in run.manifest["workers"].values()
        if worker.get("eligible")
    ]
    if run.manifest.get("model_evidence") is not None or any(evidence_entries):
        strict_count = sum(1 for entry in evidence_entries if entry and entry.get("strict_rank_eligible"))
        strict_groups = set()
        for worker in run.manifest["workers"].values():
            entry = (worker.get("model_evidence") or {}).get("verification") or {}
            observed = (worker.get("model_evidence") or {}).get("observed") or {}
            if worker.get("eligible") and entry.get("strict_rank_eligible"):
                from .runtime.model_evidence import normalize_model

                strict_groups.add((normalize_model(observed.get("model")), observed.get("effort")))
        quorum["strict_rank_candidate_count"] = strict_count
        quorum["ranking_scope"] = "verified_fixed_effort_only"
        if strict_count < valid_count or len(strict_groups) > 1:
            quorum["ranking_allowed"] = False
    run.manifest["quorum"] = quorum
    run.manifest["state"] = "RESULTS_FROZEN"
    run.save_manifest()
    run.save_public_status()
    return quorum


def _candidate_baseline_groups(run: Run) -> list[list[str]]:
    """Valid candidates grouped by their plan node's (task_ref, baseline_group)."""
    plan = run.manifest.get("execution_plan")
    nodes = plan.get("nodes") if isinstance(plan, dict) else None
    if not nodes:
        return []
    node_by_agent = {str(node.get("agent_ref")): node for node in nodes if node.get("agent_ref")}
    groups: dict[tuple, list[str]] = {}
    for worker_id, worker in run.manifest["workers"].items():
        if not worker.get("eligible"):
            continue
        node = node_by_agent.get(str(worker_id))
        if not node:
            continue
        key = (str(node.get("task_ref")), str(node.get("baseline_group") or node.get("node_id")))
        groups.setdefault(key, []).append(worker_id)
    return [members for members in groups.values()]
