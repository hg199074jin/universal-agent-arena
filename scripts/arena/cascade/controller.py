"""Main CascadeController orchestrating preflight, execution, independent verification, handoff, and recovery."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .executors import BaseCascadeExecutor
from .models import (
    AttemptRecord,
    CascadeStatus,
    CascadeTask,
    FailureType,
    HandoffPacket,
    ModelCandidate,
    VerificationResult,
    WorkerOutcome,
)
from .policy import EscalationPolicy
from .storage import CascadeStore, reconcile_state_and_ledger
from .verifier import WorkspaceVerifier


@dataclass
class CascadeRunResult:
    task_id: str
    status: CascadeStatus
    failure_type: FailureType
    final_tier: str
    final_model: str
    attempts_count: int
    spent_budget: float
    total_elapsed_ms: int
    ledger_records: list[dict[str, Any]]
    handoff: dict[str, Any]
    reason: str = ""
    reconciled_notes: list[str] | None = None
    spent_by_unit: dict[str, float] = field(default_factory=dict)
    spent_tokens_total: int = 0


class CascadeController:
    def __init__(
        self,
        *,
        tiers: dict[str, list[ModelCandidate]],
        executor: BaseCascadeExecutor,
        verifier: WorkspaceVerifier,
        policy: EscalationPolicy | None = None,
        clock_fn=None,
    ) -> None:
        self.tiers = tiers
        self.executor = executor
        self.verifier = verifier
        self.policy = policy or EscalationPolicy()
        self.clock_fn = clock_fn or (lambda: datetime.now(timezone(timedelta(hours=8))))

    def run(
        self,
        task: CascadeTask,
        *,
        resume: bool = False,
        crash_after_attempts: int | None = None,
    ) -> CascadeRunResult:
        store = CascadeStore(task.state_dir)
        ws = Path(task.workspace_dir)
        ws.mkdir(parents=True, exist_ok=True)
        tier_names = [t for t in task.allowed_tiers if t in self.tiers]

        baseline_verifier_hashes = self.verifier.snapshot_immutable_hashes()
        expected_spec_hash = task.spec_hash()

        tier_idx = 0
        cand_idx = 0
        attempt_seq = 0
        spent_budget = 0.0
        spent_by_unit: dict[str, float] = {}
        spent_tokens_total = 0
        handoff = HandoffPacket()
        verified_hashes: dict[str, str] = {}
        failed_families: set[str] = set()
        failed_models: set[str] = set()
        last_failure_type = FailureType.NONE
        last_tier_seen = ""
        no_progress_cross_tier_streak = 0
        last_verified_count = 0
        reconcile_notes: list[str] = []

        if resume:
            rec_state, reconcile_notes = reconcile_state_and_ledger(
                task.state_dir,
                workspace_dir=ws,
                expected_task_spec_hash=expected_spec_hash,
                allowed_tiers=task.allowed_tiers,
                tiers=self.tiers,
            )
            if rec_state:
                if rec_state.get("tamper_detected"):
                    return CascadeRunResult(
                        task_id=task.task_id,
                        status=CascadeStatus.FAILED,
                        failure_type=FailureType.ISOLATION_ERROR,
                        final_tier=tier_names[0] if tier_names else "C0",
                        final_model="",
                        attempts_count=int(rec_state.get("attempt_seq") or 0),
                        spent_budget=float(rec_state.get("spent_budget") or 0.0),
                        spent_by_unit=dict(rec_state.get("spent_by_unit") or {}),
                        spent_tokens_total=int(rec_state.get("spent_tokens_total") or 0),
                        total_elapsed_ms=0,
                        ledger_records=store.read_ledger(),
                        handoff=rec_state.get("handoff") or handoff.to_dict(),
                        reason=str(rec_state["tamper_detected"]),
                        reconciled_notes=reconcile_notes,
                    )
                if rec_state.get("status") == CascadeStatus.PASS.value:
                    return CascadeRunResult(
                        task_id=task.task_id,
                        status=CascadeStatus.PASS,
                        failure_type=FailureType.NONE,
                        final_tier=tier_names[min(int(rec_state.get("tier_idx") or 0), max(len(tier_names) - 1, 0))] if tier_names else "C0",
                        final_model=str(rec_state.get("final_model") or ""),
                        attempts_count=int(rec_state.get("attempt_seq") or 0),
                        spent_budget=float(rec_state.get("spent_budget") or 0.0),
                        spent_by_unit=dict(rec_state.get("spent_by_unit") or {}),
                        spent_tokens_total=int(rec_state.get("spent_tokens_total") or 0),
                        total_elapsed_ms=0,
                        ledger_records=store.read_ledger(),
                        handoff=rec_state.get("handoff") or handoff.to_dict(),
                        reason="already_completed",
                        reconciled_notes=reconcile_notes,
                    )
                tier_idx = int(rec_state.get("tier_idx") or 0)
                cand_idx = int(rec_state.get("cand_idx") or 0)
                attempt_seq = int(rec_state.get("attempt_seq") or 0)
                spent_budget = float(rec_state.get("spent_budget") or 0.0)
                spent_by_unit = dict(rec_state.get("spent_by_unit") or {})
                spent_tokens_total = int(rec_state.get("spent_tokens_total") or 0)
                handoff = HandoffPacket.from_dict(rec_state.get("handoff"))
                verified_hashes = dict(rec_state.get("verified_hashes") or handoff.artifact_hashes or {})
                failed_families = set(rec_state.get("failed_families") or [])
                failed_models = set(rec_state.get("failed_models") or [])
                last_tier_seen = str(rec_state.get("last_tier_seen") or "")
                last_verified_count = int(rec_state.get("last_verified_count") or len(handoff.verified_artifacts))
                no_progress_cross_tier_streak = int(rec_state.get("no_progress_cross_tier_streak") or 0)

        t_task_start = time.perf_counter()
        final_status = CascadeStatus.FAILED
        final_failure_type = FailureType.NONE
        final_tier = tier_names[tier_idx] if tier_names else "C0"
        final_model = ""
        final_reason = ""
        run_attempts = 0

        while tier_idx < len(tier_names) and attempt_seq < task.max_attempts:
            if (time.perf_counter() - t_task_start) > task.task_timeout_s:
                final_status = CascadeStatus.FAILED
                final_failure_type = FailureType.MODEL_ERROR
                final_reason = f"task_timeout:{task.task_timeout_s}s"
                break

            tier_name = tier_names[tier_idx]
            candidates = self.tiers.get(tier_name) or []
            if cand_idx >= len(candidates):
                tier_idx += 1
                cand_idx = 0
                continue

            cand = candidates[cand_idx]
            eligible, block_ft, block_reason = self.policy.check_candidate_eligibility(
                cand,
                task,
                now=self.clock_fn(),
                spent_budget=spent_budget,
                spent_by_unit=spent_by_unit,
                spent_tokens_total=spent_tokens_total,
                last_failure_type=last_failure_type,
                failed_model_families=failed_families,
                failed_model_ids=failed_models,
            )
            if not eligible:
                # If budget exceeded, C3 approval required, or no remaining eligible candidate in higher tiers, stop/skip appropriately
                if block_ft == FailureType.BUDGET_EXCEEDED:
                    final_status = CascadeStatus.BUDGET_EXCEEDED
                    final_failure_type = FailureType.BUDGET_EXCEEDED
                    final_reason = block_reason
                    break
                if block_ft == FailureType.NEEDS_APPROVAL:
                    final_status = CascadeStatus.NEEDS_APPROVAL
                    final_failure_type = FailureType.NEEDS_APPROVAL
                    final_reason = block_reason
                    if block_reason.startswith("tier_above_max") or tier_name in ("C2", "C3"):
                        break
                    cand_idx += 1
                    continue
                if block_ft == FailureType.ISOLATION_ERROR:
                    final_status = CascadeStatus.FAILED
                    final_failure_type = FailureType.ISOLATION_ERROR
                    final_reason = block_reason
                    break
                if block_ft == FailureType.BLOCKED and block_reason.startswith("sensitive_audit"):
                    # Keep checking if another candidate in pool is approved; halt once no approved channel exists
                    final_status = CascadeStatus.BLOCKED
                    final_failure_type = FailureType.BLOCKED
                    final_reason = block_reason
                    any_approved_left = any(
                        c.approved_for_sensitive_audit
                        for t in tier_names[tier_idx:]
                        for c in (self.tiers.get(t) or [])
                    )
                    if not any_approved_left:
                        break
                elif block_ft == FailureType.BLOCKED:
                    final_status = CascadeStatus.BLOCKED
                    final_failure_type = FailureType.BLOCKED
                    final_reason = block_reason
                cand_idx += 1
                continue

            # Check tampered verified artifacts BEFORE handing off workspace
            for rel, expected_sha in verified_hashes.items():
                p = ws / rel
                if not p.exists() or self._sha256_safe(p) != expected_sha:
                    final_status = CascadeStatus.FAILED
                    final_failure_type = FailureType.ISOLATION_ERROR
                    final_reason = f"verified_artifact_tampered_before_attempt:{rel}"
                    return CascadeRunResult(
                        task_id=task.task_id,
                        status=final_status,
                        failure_type=final_failure_type,
                        final_tier=tier_name,
                        final_model=cand.model_id,
                        attempts_count=attempt_seq,
                        spent_budget=spent_budget,
                        total_elapsed_ms=round((time.perf_counter() - t_task_start) * 1000),
                        ledger_records=store.read_ledger(),
                        handoff=handoff.to_dict(),
                        reason=final_reason,
                        reconciled_notes=reconcile_notes,
                    )

            attempt_seq += 1
            run_attempts += 1
            attempt_id = f"{task.task_id}-att-{attempt_seq:03d}"
            final_tier = tier_name
            final_model = cand.model_id

            outcome: WorkerOutcome = self.executor.execute(cand, task, ws, handoff, attempt_seq)
            unit_key = cand.provider_unit or "unknown"
            unit_delta = float(outcome.cost_units or 0.0)
            spent_by_unit[unit_key] = round(spent_by_unit.get(unit_key, 0.0) + unit_delta, 6)
            spent_tokens_total += int((outcome.usage or {}).get("total_tokens") or 0)
            if len(spent_by_unit) <= 1:
                spent_budget = spent_by_unit.get(unit_key, 0.0)
            else:
                spent_budget = 0.0  # Heterogeneous units must not be summed into one scalar!

            # Check immutable external verifier/fixture tampering AFTER worker execution
            tamper_err = self.verifier.check_tampering(baseline_verifier_hashes)
            if tamper_err:
                v_res = VerificationResult(
                    passed=False,
                    status=CascadeStatus.FAILED,
                    failure_type=FailureType.ISOLATION_ERROR,
                    remaining_work=list(task.acceptance_criteria),
                    failure_reason=tamper_err,
                )
            elif outcome.missing_prerequisite:
                v_res = VerificationResult(
                    passed=False,
                    status=CascadeStatus.BLOCKED,
                    failure_type=FailureType.BLOCKED,
                    remaining_work=list(task.acceptance_criteria),
                    failure_reason=f"missing_prerequisite:{outcome.missing_prerequisite}",
                )
            elif outcome.failure_type in (FailureType.RATE_LIMIT, FailureType.MODEL_ERROR, FailureType.BLOCKED):
                v_res = VerificationResult(
                    passed=False,
                    status=CascadeStatus.RETRYABLE if outcome.failure_type in (FailureType.RATE_LIMIT, FailureType.MODEL_ERROR) else CascadeStatus.BLOCKED,
                    failure_type=outcome.failure_type,
                    remaining_work=list(handoff.remaining_work or task.acceptance_criteria),
                    verified_artifacts=list(handoff.verified_artifacts),
                    unverified_artifacts=list(handoff.unverified_artifacts),
                    artifact_hashes=dict(handoff.artifact_hashes),
                    failure_reason=outcome.error_code or outcome.raw_text[:200],
                )
            else:
                # Independent deterministic end-to-end verifier runs regardless of worker self-report!
                v_res = self.verifier.verify(task, ws, outcome)

            # Lock verified artifacts by SHA-256
            for va in v_res.verified_artifacts:
                rel = va.get("path")
                if rel and (ws / rel).is_file():
                    verified_hashes[rel] = va.get("sha256") or self._sha256_safe(ws / rel)

            if last_tier_seen and tier_name != last_tier_seen:
                if len(v_res.verified_artifacts) <= last_verified_count and not v_res.passed:
                    no_progress_cross_tier_streak += 1
                else:
                    no_progress_cross_tier_streak = 0
            last_tier_seen = tier_name
            last_verified_count = max(last_verified_count, len(v_res.verified_artifacts))

            # Update HandoffPacket
            handoff = HandoffPacket(
                verified_artifacts=list(v_res.verified_artifacts),
                unverified_artifacts=list(v_res.unverified_artifacts),
                remaining_work=list(v_res.remaining_work),
                artifact_hashes={**verified_hashes, **v_res.artifact_hashes},
                prior_test_results=dict(v_res.test_results),
                last_failure_type=v_res.failure_type.value,
                last_failure_reason=v_res.failure_reason,
            )
            last_failure_type = v_res.failure_type
            if v_res.failure_type == FailureType.QUALITY_FAIL:
                failed_families.add(cand.base_model_family)
                failed_models.add(cand.model_id)

            same_tier_has_more = (cand_idx + 1) < len(candidates)
            next_tier_exists = (tier_idx + 1) < len(tier_names)
            decision = self.policy.decide_after_attempt(
                passed=v_res.passed,
                status=v_res.status,
                failure_type=v_res.failure_type,
                reason=v_res.failure_reason,
                same_tier_has_more=same_tier_has_more,
                next_tier_exists=next_tier_exists,
                no_progress_cross_tier_streak=no_progress_cross_tier_streak,
            )

            next_step_label = (
                "deliver_verified_result"
                if decision.terminal_status == CascadeStatus.PASS
                else f"{decision.action}:{decision.failure_type.value}"
            )
            rec = AttemptRecord(
                task_id=task.task_id,
                attempt_id=attempt_id,
                tier=tier_name,
                model=cand.model_id,
                input_task=task.prompt,
                acceptance_criteria=list(task.acceptance_criteria),
                completed_work=list(v_res.completed_work),
                remaining_work=list(v_res.remaining_work),
                artifact_paths=[va.get("path", "") for va in v_res.verified_artifacts]
                + [ua.get("path", "") for ua in v_res.unverified_artifacts],
                test_results={**v_res.test_results, "artifact_hashes": v_res.artifact_hashes},
                failure_reason=v_res.failure_reason,
                next_step=next_step_label,
                elapsed_ms=outcome.elapsed_ms,
                usage=outcome.usage,
                cost_or_quota={
                    "cost_units": outcome.cost_units,
                    "spent_budget_unit": spent_by_unit.get(cand.provider_unit or "unknown", 0.0),
                    "spent_by_unit": dict(spent_by_unit),
                    "spent_tokens_total": spent_tokens_total,
                    "native_quota_units": outcome.native_quota_units,
                    "provider_unit": cand.provider_unit,
                    "cost_basis": cand.cost_basis,
                    "cost_estimation_mode": outcome.cost_estimation_mode,
                },
                status=v_res.status.value,
                failure_type=v_res.failure_type.value,
                base_model_family=cand.base_model_family,
                effort=cand.effort,
                tool_calls_count=outcome.tool_calls_count,
                files_changed=list(outcome.files_changed),
                usage_classification=outcome.usage_classification,
                cost_estimation_mode=outcome.cost_estimation_mode,
            )
            store.append_ledger(rec)

            # Determine next pointer
            next_tier_idx = tier_idx
            next_cand_idx = cand_idx
            if decision.action == "SAME_TIER_NEXT":
                next_cand_idx = cand_idx + 1
            elif decision.action == "ESCALATE_NEXT":
                next_tier_idx = tier_idx + 1
                next_cand_idx = 0

            state_payload = {
                "task_id": task.task_id,
                "task_spec_hash": expected_spec_hash,
                "status": (decision.terminal_status.value if decision.action == "STOP" and decision.terminal_status else v_res.status.value),
                "failure_type": (decision.failure_type.value if decision.action == "STOP" else v_res.failure_type.value),
                "tier_idx": next_tier_idx,
                "cand_idx": next_cand_idx,
                "attempt_seq": attempt_seq,
                "final_model": cand.model_id,
                "spent_budget": spent_budget,
                "spent_by_unit": dict(spent_by_unit),
                "spent_tokens_total": spent_tokens_total,
                "handoff": handoff.to_dict(),
                "verified_hashes": verified_hashes,
                "failed_families": sorted(failed_families),
                "failed_models": sorted(failed_models),
                "last_tier_seen": last_tier_seen,
                "last_verified_count": last_verified_count,
                "no_progress_cross_tier_streak": no_progress_cross_tier_streak,
            }
            store.save_state(state_payload)

            if crash_after_attempts and run_attempts >= crash_after_attempts and not v_res.passed:
                raise RuntimeError(f"simulated_crash_after_attempt:{run_attempts}")

            if decision.action == "STOP":
                final_status = decision.terminal_status or CascadeStatus.FAILED
                final_failure_type = decision.failure_type
                final_reason = decision.reason
                break

            tier_idx = next_tier_idx
            cand_idx = next_cand_idx

        total_ms = round((time.perf_counter() - t_task_start) * 1000)
        return CascadeRunResult(
            task_id=task.task_id,
            status=final_status,
            failure_type=final_failure_type,
            final_tier=final_tier,
            final_model=final_model,
            attempts_count=attempt_seq,
            spent_budget=spent_budget,
            spent_by_unit=spent_by_unit,
            spent_tokens_total=spent_tokens_total,
            total_elapsed_ms=total_ms,
            ledger_records=store.read_ledger(),
            handoff=handoff.to_dict(),
            reason=final_reason,
            reconciled_notes=reconcile_notes,
        )

    @staticmethod
    def _sha256_safe(p: Path) -> str:
        from .storage import sha256_file
        return sha256_file(p)
