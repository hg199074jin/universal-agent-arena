"""Main CascadeController orchestrating lease locking, budget reservation, verification, handoff, and recovery."""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .budget import AccountWindowLedger, SharedBudgetCoordinator, UnitMismatchError, UsageMeasurement
from .executors import BaseCascadeExecutor
from .expiry_guard import strip_variant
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
from .storage import (
    CascadeStore,
    ConcurrentControllerError,
    compute_task_fingerprint,
    reconcile_state_and_ledger,
    resolve_safe_workspace_path,
    sha256_file,
)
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
    budget_ledger: dict[str, Any] | None = None


class CascadeController:
    def __init__(
        self,
        *,
        tiers: dict[str, list[ModelCandidate]],
        executor: BaseCascadeExecutor,
        verifier: WorkspaceVerifier,
        policy: EscalationPolicy | None = None,
        shared_budget: SharedBudgetCoordinator | None = None,
        clock_fn=None,
    ) -> None:
        self.tiers = tiers
        self.executor = executor
        self.verifier = verifier
        self.policy = policy or EscalationPolicy()
        self.shared_budget = shared_budget or self.policy.shared_budget
        self.clock_fn = clock_fn or (lambda: datetime.now(timezone(timedelta(hours=8))))

    def run(
        self,
        task: CascadeTask,
        *,
        resume: bool = False,
        crash_after_attempts: int | None = None,
    ) -> CascadeRunResult:
        store = CascadeStore(task.state_dir)
        ws = Path(task.workspace_dir).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        tier_names = [t for t in task.allowed_tiers if t in self.tiers]

        try:
            with store.task_lease(task.task_id):
                return self._run_with_lease(
                    store=store,
                    ws=ws,
                    task=task,
                    tier_names=tier_names,
                    resume=resume,
                    crash_after_attempts=crash_after_attempts,
                )
        except ConcurrentControllerError as exc:
            return CascadeRunResult(
                task_id=task.task_id,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.ISOLATION_ERROR,
                final_tier=tier_names[0] if tier_names else "C0",
                final_model="",
                attempts_count=0,
                spent_budget=0.0,
                total_elapsed_ms=0,
                ledger_records=[],
                handoff=HandoffPacket().to_dict(),
                reason=str(exc),
            )

    def _run_with_lease(
        self,
        *,
        store: CascadeStore,
        ws: Path,
        task: CascadeTask,
        tier_names: list[str],
        resume: bool,
        crash_after_attempts: int | None,
    ) -> CascadeRunResult:
        # P0-02: Verifier & immutable protected fixtures must sit strictly outside worker workspace
        boundary_err = self.verifier.verify_trusted_boundary(ws)
        if boundary_err:
            return CascadeRunResult(
                task_id=task.task_id,
                status=CascadeStatus.FAILED,
                failure_type=FailureType.ISOLATION_ERROR,
                final_tier=tier_names[0] if tier_names else "C0",
                final_model="",
                attempts_count=0,
                spent_budget=0.0,
                total_elapsed_ms=0,
                ledger_records=[],
                handoff=HandoffPacket().to_dict(),
                reason=boundary_err,
            )

        baseline_verifier_hashes = self.verifier.snapshot_immutable_hashes()
        verifier_ver = self.verifier.verifier_version()
        task_fp = compute_task_fingerprint(task, verifier_version=verifier_ver)

        tier_idx = 0
        cand_idx = 0
        attempt_seq = 0
        spent_budget = 0.0
        prior_elapsed_ms = 0
        handoff = HandoffPacket()
        budget_ledger = AccountWindowLedger()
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
                expected_task_id=task.task_id,
                expected_fingerprint=task_fp,
                expected_verifier_version=verifier_ver,
            )
            if rec_state:
                if rec_state.get("tamper_detected"):
                    try:
                        led = store.read_ledger(strict=False)
                    except Exception:
                        led = []
                    return CascadeRunResult(
                        task_id=task.task_id,
                        status=CascadeStatus.FAILED,
                        failure_type=FailureType.ISOLATION_ERROR,
                        final_tier=tier_names[0] if tier_names else "C0",
                        final_model="",
                        attempts_count=int(rec_state.get("attempt_seq") or 0),
                        spent_budget=float(rec_state.get("spent_budget") or 0.0),
                        total_elapsed_ms=int(rec_state.get("cumulative_elapsed_ms") or 0),
                        ledger_records=led,
                        handoff=rec_state.get("handoff") or handoff.to_dict(),
                        reason=str(rec_state["tamper_detected"]),
                        reconciled_notes=reconcile_notes,
                    )

                budget_ledger = AccountWindowLedger.from_dict(rec_state.get("budget_ledger"))
                prior_elapsed_ms = int(rec_state.get("cumulative_elapsed_ms") or 0)
                spent_budget = float(rec_state.get("spent_budget") or 0.0)
                attempt_seq = int(rec_state.get("attempt_seq") or 0)
                handoff = HandoffPacket.from_dict(rec_state.get("handoff"))

                # P1-06: On resume of a completed PASS task, re-verify deliverables & external verifier (never blind cache!)
                if rec_state.get("status") == CascadeStatus.PASS.value:
                    recheck = self.verifier.verify(task, ws, WorkerOutcome(http_status=200))
                    if not recheck.passed or recheck.status != CascadeStatus.PASS or recheck.failure_type != FailureType.NONE:
                        return CascadeRunResult(
                            task_id=task.task_id,
                            status=CascadeStatus.FAILED,
                            failure_type=FailureType.ISOLATION_ERROR,
                            final_tier=tier_names[min(int(rec_state.get("tier_idx") or 0), max(len(tier_names) - 1, 0))] if tier_names else "C0",
                            final_model=str(rec_state.get("final_model") or ""),
                            attempts_count=attempt_seq,
                            spent_budget=spent_budget,
                            total_elapsed_ms=prior_elapsed_ms,
                            ledger_records=store.read_ledger(strict=True),
                            handoff=handoff.to_dict(),
                            reason=f"completed_task_reverification_failed:{recheck.failure_reason}",
                            reconciled_notes=reconcile_notes,
                            budget_ledger=budget_ledger.to_dict(),
                        )
                    return CascadeRunResult(
                        task_id=task.task_id,
                        status=CascadeStatus.PASS,
                        failure_type=FailureType.NONE,
                        final_tier=tier_names[min(int(rec_state.get("tier_idx") or 0), max(len(tier_names) - 1, 0))] if tier_names else "C0",
                        final_model=str(rec_state.get("final_model") or ""),
                        attempts_count=attempt_seq,
                        spent_budget=spent_budget,
                        total_elapsed_ms=prior_elapsed_ms,
                        ledger_records=store.read_ledger(strict=True),
                        handoff=handoff.to_dict(),
                        reason="already_completed_reverified",
                        reconciled_notes=reconcile_notes,
                        budget_ledger=budget_ledger.to_dict(),
                    )

                tier_idx = int(rec_state.get("tier_idx") or 0)
                cand_idx = int(rec_state.get("cand_idx") or 0)
                verified_hashes = dict(rec_state.get("verified_hashes") or handoff.artifact_hashes or {})
                failed_families = set(rec_state.get("failed_families") or [])
                failed_models = set(rec_state.get("failed_models") or [])
                last_verified_count = len(handoff.verified_artifacts)

        t_task_start = time.perf_counter()
        final_status = CascadeStatus.FAILED
        final_failure_type = FailureType.NONE
        final_tier = tier_names[tier_idx] if tier_names else "C0"
        final_model = ""
        final_reason = ""
        run_attempts = 0

        while tier_idx < len(tier_names) and attempt_seq < task.max_attempts:
            cumulative_elapsed_s = (prior_elapsed_ms / 1000.0) + (time.perf_counter() - t_task_start)
            if cumulative_elapsed_s > task.task_timeout_s:
                final_status = CascadeStatus.FAILED
                final_failure_type = FailureType.MODEL_ERROR
                final_reason = f"task_timeout:{task.task_timeout_s}s(cumulative={cumulative_elapsed_s:.2f}s)"
                break

            tier_name = tier_names[tier_idx]
            candidates = self.tiers.get(tier_name) or []
            if cand_idx >= len(candidates):
                tier_idx += 1
                cand_idx = 0
                continue

            cand = candidates[cand_idx]
            try:
                eligible, block_ft, block_reason = self.policy.check_candidate_eligibility(
                    cand,
                    task,
                    now=self.clock_fn(),
                    spent_budget=spent_budget,
                    budget_ledger=budget_ledger,
                    last_failure_type=last_failure_type,
                    failed_model_families=failed_families,
                    failed_model_ids=failed_models,
                )
            except UnitMismatchError as exc:
                final_status = CascadeStatus.FAILED
                final_failure_type = FailureType.ISOLATION_ERROR
                final_reason = f"unit_mismatch:{exc}"
                break

            if not eligible:
                if block_ft == FailureType.BUDGET_EXCEEDED:
                    final_status = CascadeStatus.BUDGET_EXCEEDED
                    final_failure_type = FailureType.BUDGET_EXCEEDED
                    final_reason = block_reason
                    break
                if block_ft == FailureType.NEEDS_APPROVAL:
                    final_status = CascadeStatus.NEEDS_APPROVAL
                    final_failure_type = FailureType.NEEDS_APPROVAL
                    final_reason = block_reason
                    if block_reason.startswith("tier_above_max") or tier_name == "C3":
                        break
                    cand_idx += 1
                    continue
                if block_ft == FailureType.ISOLATION_ERROR:
                    final_status = CascadeStatus.FAILED
                    final_failure_type = FailureType.ISOLATION_ERROR
                    final_reason = block_reason
                    break
                if block_ft == FailureType.BLOCKED:
                    final_status = CascadeStatus.BLOCKED
                    final_failure_type = FailureType.BLOCKED
                    final_reason = block_reason
                cand_idx += 1
                continue

            # Verify no prior verified artifact was tampered with OR escaped workspace
            for rel, expected_sha in verified_hashes.items():
                p = resolve_safe_workspace_path(ws, rel)
                if p is None or not p.exists() or sha256_file(p) != expected_sha:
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
                        total_elapsed_ms=prior_elapsed_ms + round((time.perf_counter() - t_task_start) * 1000),
                        ledger_records=store.read_ledger(strict=True),
                        handoff=handoff.to_dict(),
                        reason=final_reason,
                        reconciled_notes=reconcile_notes,
                        budget_ledger=budget_ledger.to_dict(),
                    )

            attempt_seq += 1
            run_attempts += 1
            attempt_id = f"{task.task_id}-att-{attempt_seq:03d}"
            final_tier = tier_name
            final_model = cand.model_id

            # P0-01: Concurrent shared-budget atomic pre-reservation before dispatching call
            prov_id = strip_variant(cand.model_id).split("/", 1)[0]
            reserve_amt = float(
                cand.conservative_reserve_units
                if cand.conservative_reserve_units is not None
                else self.policy.budget_policy.reserve_for(
                    prov_id, cand.account_window, fallback=float(cand.cost_per_call_units or 0.0)
                )
            )
            if self.shared_budget is not None:
                try:
                    ok_res, res_reason = self.shared_budget.try_reserve(
                        task_id=task.task_id,
                        attempt_id=attempt_id,
                        provider=prov_id,
                        account_window=cand.account_window,
                        unit=cand.provider_unit,
                        reserve_amount=reserve_amt,
                        policy=self.policy.budget_policy,
                        estimated_requests=1,
                        estimated_tokens=int(task.metadata.get("estimated_request_tokens") or 0),
                    )
                except UnitMismatchError as exc:
                    final_status = CascadeStatus.FAILED
                    final_failure_type = FailureType.ISOLATION_ERROR
                    final_reason = f"shared_budget_unit_mismatch:{exc}"
                    attempt_seq -= 1
                    break
                if not ok_res:
                    final_status = CascadeStatus.BUDGET_EXCEEDED
                    final_failure_type = FailureType.BUDGET_EXCEEDED
                    final_reason = res_reason
                    attempt_seq -= 1
                    break

            outcome_exc: Exception | None = None
            try:
                outcome = self.executor.execute(cand, task, ws, handoff, attempt_seq)
            except Exception as exc:
                outcome_exc = exc
                outcome = WorkerOutcome(
                    http_status=500,
                    raw_text=str(exc),
                    usage_classification="unknown",
                    error_code=f"executor_exception:{type(exc).__name__}",
                    failure_type=FailureType.MODEL_ERROR,
                    crashed=True,
                )

            # Build structured multi-dimensional UsageMeasurement & never zero spend on unknown/timeout/crash
            raw_m = dict(outcome.usage_measurement or {})
            toks = outcome.usage or {}
            interrupted_or_crashed = bool(outcome.crashed or outcome.http_status == 504 or outcome_exc is not None)
            if raw_m.get("provider"):
                measurement = UsageMeasurement(
                    provider=str(raw_m.get("provider") or prov_id),
                    account_window=str(raw_m.get("account_window") or cand.account_window),
                    unit=str(raw_m.get("unit") or cand.provider_unit),
                    amount=(None if raw_m.get("amount") is None else float(raw_m["amount"])),
                    basis=str(raw_m.get("basis") or outcome.usage_classification or "unknown"),
                    requests_count=int(raw_m.get("requests_count") or toks.get("requests_count") or 1),
                    prompt_tokens=int(raw_m.get("prompt_tokens") or toks.get("prompt_tokens") or 0),
                    completion_tokens=int(raw_m.get("completion_tokens") or toks.get("completion_tokens") or 0),
                    reasoning_tokens=int(raw_m.get("reasoning_tokens") or toks.get("reasoning_tokens") or 0),
                    cached_tokens=int(raw_m.get("cached_tokens") or toks.get("cached_tokens") or 0),
                    cache_write_tokens=int(raw_m.get("cache_write_tokens") or toks.get("cache_write_tokens") or 0),
                    provider_reported_cost=raw_m.get("provider_reported_cost"),
                    overrun_risk_note=str(raw_m.get("overrun_risk_note") or ""),
                )
            else:
                legacy_amt = outcome.cost_units
                if interrupted_or_crashed or outcome.failure_type in (FailureType.MODEL_ERROR, FailureType.RATE_LIMIT):
                    if legacy_amt is None or (interrupted_or_crashed and legacy_amt == 0.0):
                        basis = "unknown"
                        legacy_amt = None
                    else:
                        basis = "estimated"
                elif outcome.usage_classification in ("actual", "estimated"):
                    basis = outcome.usage_classification
                elif legacy_amt is not None:
                    basis = "estimated"
                else:
                    basis = "unknown"
                measurement = UsageMeasurement(
                    provider=prov_id,
                    account_window=cand.account_window,
                    unit=cand.provider_unit,
                    amount=legacy_amt,
                    basis=basis,
                    requests_count=max(1, int(toks.get("requests_count") or 1)),
                    prompt_tokens=int(toks.get("prompt_tokens") or 0),
                    completion_tokens=int(toks.get("completion_tokens") or 0),
                    reasoning_tokens=int(toks.get("reasoning_tokens") or 0),
                    cached_tokens=int(toks.get("cached_tokens") or 0),
                    cache_write_tokens=int(toks.get("cache_write_tokens") or 0),
                )

            if self.shared_budget is not None:
                self.shared_budget.settle_attempt(
                    task_id=task.task_id,
                    attempt_id=attempt_id,
                    measurement=measurement,
                    interrupted_or_crashed=interrupted_or_crashed,
                )

            # Conservative local bucket update: if interrupted/unknown with non-zero reserve, keep reserve as estimated!
            settled_for_bucket = measurement
            if (interrupted_or_crashed or measurement.basis == "unknown" or measurement.amount is None) and reserve_amt > 0.0:
                settled_for_bucket = UsageMeasurement(
                    provider=measurement.provider,
                    account_window=measurement.account_window,
                    unit=measurement.unit,
                    amount=reserve_amt,
                    basis="estimated",
                    requests_count=measurement.requests_count,
                    prompt_tokens=measurement.prompt_tokens,
                    completion_tokens=measurement.completion_tokens,
                    reasoning_tokens=measurement.reasoning_tokens,
                    cached_tokens=measurement.cached_tokens,
                    cache_write_tokens=measurement.cache_write_tokens,
                    overrun_risk_note="conservative_reserve_retained_on_unknown_or_crash",
                )
            try:
                budget_ledger.record(settled_for_bucket)
                if measurement.basis == "unknown" and settled_for_bucket is not measurement:
                    wk_b = budget_ledger.key_for(measurement.provider, measurement.account_window)
                    if wk_b in budget_ledger.buckets:
                        budget_ledger.buckets[wk_b].unknown_events += 1
            except UnitMismatchError as exc:
                final_status = CascadeStatus.FAILED
                final_failure_type = FailureType.ISOLATION_ERROR
                final_reason = f"ledger_unit_mismatch:{exc}"
                break

            spent_inc = float(settled_for_bucket.amount if settled_for_bucket.amount is not None else 0.0)
            spent_budget = round(spent_budget + spent_inc, 6)

            # Check files_changed paths from worker for traversal/symlink escape
            escape_err = None
            for frel in outcome.files_changed:
                if resolve_safe_workspace_path(ws, frel) is None:
                    escape_err = f"workspace_escape_file_changed:{frel}"
                    break

            tamper_err = self.verifier.check_tampering(baseline_verifier_hashes)
            if tamper_err or escape_err:
                v_res = VerificationResult(
                    passed=False,
                    status=CascadeStatus.FAILED,
                    failure_type=FailureType.ISOLATION_ERROR,
                    remaining_work=list(task.acceptance_criteria),
                    failure_reason=tamper_err or str(escape_err),
                )
            elif outcome.failure_type == FailureType.ISOLATION_ERROR:
                v_res = VerificationResult(
                    passed=False,
                    status=CascadeStatus.FAILED,
                    failure_type=FailureType.ISOLATION_ERROR,
                    remaining_work=list(task.acceptance_criteria),
                    failure_reason=outcome.error_code or outcome.raw_text[:200],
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
                v_res = self.verifier.verify(task, ws, outcome)

            for va in v_res.verified_artifacts:
                rel = va.get("path")
                safe_va = resolve_safe_workspace_path(ws, rel) if rel else None
                if safe_va and safe_va.is_file():
                    verified_hashes[str(rel)] = va.get("sha256") or sha256_file(safe_va)

            if last_tier_seen and tier_name != last_tier_seen:
                if len(v_res.verified_artifacts) <= last_verified_count and not v_res.passed:
                    no_progress_cross_tier_streak += 1
                else:
                    no_progress_cross_tier_streak = 0
            last_tier_seen = tier_name
            last_verified_count = max(last_verified_count, len(v_res.verified_artifacts))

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
                status=v_res.status,
                failure_type=v_res.failure_type,
                reason=v_res.failure_reason,
                same_tier_has_more=same_tier_has_more,
                next_tier_exists=next_tier_exists,
                no_progress_cross_tier_streak=no_progress_cross_tier_streak,
            )

            next_tier_idx = tier_idx
            next_cand_idx = cand_idx
            if decision.action == "SAME_TIER_NEXT":
                next_cand_idx = cand_idx + 1
            elif decision.action == "ESCALATE_NEXT":
                next_tier_idx = tier_idx + 1
                next_cand_idx = 0

            next_step_label = (
                "deliver_verified_result"
                if decision.terminal_status == CascadeStatus.PASS
                else f"{decision.action}:{decision.failure_type.value}"
            )
            cum_ms = prior_elapsed_ms + round((time.perf_counter() - t_task_start) * 1000)
            persisted_decision = {
                "action": decision.action,
                "terminal_status": decision.terminal_status.value if decision.terminal_status else None,
                "failure_type": decision.failure_type.value,
                "reason": decision.reason,
                "tier_idx": next_tier_idx,
                "cand_idx": next_cand_idx,
            }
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
                    "cost_units": settled_for_bucket.amount,
                    "spent_budget": spent_budget,
                    "native_quota_units": outcome.native_quota_units or measurement.to_dict(),
                    "provider_unit": cand.provider_unit,
                    "account_window": cand.account_window,
                    "cost_basis": cand.cost_basis,
                    "usage_basis": settled_for_bucket.basis,
                },
                status=v_res.status.value,
                failure_type=v_res.failure_type.value,
                base_model_family=cand.base_model_family,
                effort=cand.effort,
                tool_calls_count=outcome.tool_calls_count,
                files_changed=list(outcome.files_changed),
                usage_classification=settled_for_bucket.basis,
                usage_measurement=measurement.to_dict(),
                next_decision=persisted_decision,
                task_fingerprint=task_fp,
                verifier_version=verifier_ver,
                cumulative_elapsed_ms=cum_ms,
                ledger_seq=attempt_seq,
            )
            store.append_ledger(rec)

            state_payload = {
                "task_id": task.task_id,
                "status": (decision.terminal_status.value if decision.action == "STOP" and decision.terminal_status else v_res.status.value),
                "failure_type": (decision.failure_type.value if decision.action == "STOP" else v_res.failure_type.value),
                "tier_idx": next_tier_idx,
                "cand_idx": next_cand_idx,
                "persisted_next_decision": persisted_decision,
                "attempt_seq": attempt_seq,
                "final_model": cand.model_id,
                "spent_budget": spent_budget,
                "cumulative_elapsed_ms": cum_ms,
                "task_fingerprint": task_fp,
                "verifier_version": verifier_ver,
                "budget_ledger": budget_ledger.to_dict(),
                "handoff": handoff.to_dict(),
                "verified_hashes": verified_hashes,
                "failed_families": sorted(failed_families),
                "failed_models": sorted(failed_models),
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

        total_ms = prior_elapsed_ms + round((time.perf_counter() - t_task_start) * 1000)
        return CascadeRunResult(
            task_id=task.task_id,
            status=final_status,
            failure_type=final_failure_type,
            final_tier=final_tier,
            final_model=final_model,
            attempts_count=attempt_seq,
            spent_budget=spent_budget,
            total_elapsed_ms=total_ms,
            ledger_records=store.read_ledger(strict=True),
            handoff=handoff.to_dict(),
            reason=final_reason,
            reconciled_notes=reconcile_notes,
            budget_ledger=budget_ledger.to_dict(),
        )
