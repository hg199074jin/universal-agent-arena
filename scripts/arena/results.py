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


def parse_worker_result(
    run: Run,
    worker_id: str,
    schema_path: str | Path,
    final_message: str = "",
) -> ParsedResult:
    schema = load_worker_schema(schema_path)
    snapshot = run.run_dir / "workers" / worker_id / "snapshot"
    if run.manifest.get("workspace_type") == "Build":
        result_path = snapshot / "output" / "result.json"
        if not result_path.exists():
            result_path = snapshot / "result.json"
    else:
        result_path = snapshot / "result.json"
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
    report_path = snapshot / "report.md"
    if report_path.exists():
        report = report_path.read_text(errors="replace", encoding="utf-8")
        summary = str(candidate.get("summary") or "")
        parsed.report_conflict = bool(summary and summary not in report)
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
            source_report = run.run_dir / "workers" / worker_id / "snapshot" / "report.md"
            if source_report.exists() and not parsed.report_conflict:
                markdown.write_text(source_report.read_text(errors="replace", encoding="utf-8"))
            else:
                markdown.write_text(f"# {parsed.result.get('summary', 'Result')}\n", encoding="utf-8", newline="\n")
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
