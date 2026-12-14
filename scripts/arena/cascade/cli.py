"""CLI runner and default safe pool definitions for `arena cascade`."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .approval import TrustedApprovalStore
from .budget import BudgetPolicy, SharedBudgetCoordinator
from .controller import CascadeController
from .executors import HttpTextExecutor, OpenCodeCascadeExecutor
from .models import CascadeTask, ModelCandidate
from .policy import EscalationPolicy, fetch_magpie_quotas
from .verifier import ExternalCommandVerifier

DEFAULT_TRUSTED_CONTROL_DIR = Path.home() / ".config" / "arena-cascade-control"


DEFAULT_TIERS: dict[str, list[ModelCandidate]] = {
    "C0": [
        ModelCandidate(
            model_id="workbuddy/deepseek-v4.1-flash",
            tier="C0",
            base_model_family="deepseek-v4.1-flash",
            effort="standard",
            cost_per_call_units=0.0,
            cost_basis="official_free",
            provider_unit="workbuddy_credits",
            account_window="credits",
            conservative_reserve_units=0.0,
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="zhipu/glm-5.3-flash",
            tier="C0",
            base_model_family="glm-5.3-flash",
            effort="standard",
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            account_window="5h",
            conservative_reserve_units=0.5,
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="qwenwork/deepseek-flash",
            tier="C0",
            base_model_family="deepseek-v4.1-flash",
            effort="standard",
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="qwenwork_credits",
            account_window="credits",
            conservative_reserve_units=0.2,
            free_until="2027-01-08T07:47:43+08:00",
            supports_tools=True,
        ),
    ],
    "C1": [
        ModelCandidate(
            model_id="zhipu/glm-5.3-flash:max",
            tier="C1",
            base_model_family="glm-5.3-flash",
            effort="max",
            effort_verified=True,
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            account_window="5h",
            conservative_reserve_units=1.0,
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="workbuddy/deepseek-v4.1-flash:max",
            tier="C1",
            base_model_family="deepseek-v4.1-flash",
            effort="max",
            effort_verified=True,
            cost_per_call_units=0.0,
            cost_basis="official_free",
            provider_unit="workbuddy_credits",
            account_window="credits",
            conservative_reserve_units=0.0,
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="qwenwork/deepseek-flash:max",
            tier="C1",
            base_model_family="deepseek-v4.1-flash",
            effort="max",
            effort_verified=False,
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="qwenwork_credits",
            account_window="credits",
            conservative_reserve_units=0.4,
            free_until="2027-01-08T07:47:43+08:00",
            supports_tools=True,
        ),
    ],
    "C2": [
        ModelCandidate(
            model_id="zhipu/glm-5.4",
            tier="C2",
            base_model_family="glm-5.4",
            effort="high",
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            account_window="5h",
            conservative_reserve_units=5.0,
            supports_tools=True,
            requires_explicit_approval=True,
        ),
    ],
    "C3": [
        ModelCandidate(
            model_id="stepfun/step-5",
            tier="C3",
            base_model_family="step-5",
            effort="high",
            cost_per_call_units=0.0,
            cost_basis="subscription",
            provider_unit="stepfun_credits",
            account_window="credits",
            conservative_reserve_units=2.0,
            supports_tools=True,
            requires_explicit_approval=True,
        ),
        ModelCandidate(
            model_id="yundu/gpt-6.2-sol",
            tier="C3",
            base_model_family="gpt-6.2-sol",
            effort="high",
            cost_per_call_units=0.0,
            cost_basis="paid",
            provider_unit="usd",
            account_window="usd",
            conservative_reserve_units=5.0,
            supports_tools=True,
            requires_explicit_approval=True,
        ),
    ],
}


def run_cascade_from_spec(
    spec_path: Path,
    *,
    resume: bool = False,
    gateway_key_env: str = "MAGPIE_CASCADE_KEY",
    trusted_control_dir: Path | None = None,
) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    key = os.environ.get(gateway_key_env, "").strip()
    if not key:
        raise RuntimeError(f"Missing gateway key in env var {gateway_key_env}")

    ctrl_dir = (trusted_control_dir or DEFAULT_TRUSTED_CONTROL_DIR).resolve()
    ctrl_dir.mkdir(parents=True, exist_ok=True)
    ws_dir = Path(spec["workspace_dir"]).resolve()
    try:
        spec_path.resolve().relative_to(ws_dir)
        raise PermissionError(f"spec_path_inside_workspace_untrusted:{spec_path}")
    except ValueError:
        pass
    raw_state_dir = spec.get("state_dir")
    # Default state_dir outside workspace_dir if omitted so worker cannot tamper with ledger/approvals
    state_dir = Path(raw_state_dir).resolve() if raw_state_dir else (ctrl_dir / "states" / str(spec["task_id"]))

    # P0-03: Unclassified by default; spec.sensitive_audit=False CANNOT unlock restricted/unclassified channels
    sensitive = bool(spec.get("sensitive_audit", False))
    classification = str(spec.get("data_classification") or "unclassified")
    if sensitive:
        classification = "restricted"

    bp_raw = spec.get("budget_policy") or {}
    budget_policy = BudgetPolicy(
        max_requests=bp_raw.get("max_requests"),
        max_total_tokens=bp_raw.get("max_total_tokens"),
        max_task_elapsed_s=float(spec.get("task_timeout_s", 300.0)),
        per_window_caps=dict(bp_raw.get("per_window_caps") or {}),
        per_window_conservative_reserve=dict(bp_raw.get("per_window_conservative_reserve") or {}),
    )
    shared_budget = SharedBudgetCoordinator(ctrl_dir / "shared_budget.json")
    approval_store = TrustedApprovalStore(ctrl_dir / "approvals")

    task = CascadeTask(
        task_id=str(spec["task_id"]),
        prompt=str(spec["prompt"]),
        acceptance_criteria=list(spec["acceptance_criteria"]),
        workspace_dir=str(ws_dir),
        state_dir=str(state_dir),
        sensitive_audit=sensitive,
        data_classification=classification,
        requires_tools=bool(spec.get("requires_tools", True)),
        max_budget_units=float(spec.get("max_budget_units", 10.0)),
        per_request_timeout_s=float(spec.get("per_request_timeout_s", 120.0)),
        task_timeout_s=float(spec.get("task_timeout_s", 300.0)),
        max_attempts=int(spec.get("max_attempts", 6)),
        max_tier=str(spec.get("max_tier", "C1")),
        approval_token=spec.get("approval_token"),
        budget_policy=bp_raw or None,
        metadata=dict(spec.get("metadata") or {}),
    )
    verifier = ExternalCommandVerifier(
        spec["verifier_script"],
        protected_paths=spec.get("protected_paths") or [],
        timeout_s=float(spec.get("verifier_timeout_s", 60.0)),
    )
    executor = (
        OpenCodeCascadeExecutor(gateway_key=key)
        if task.requires_tools
        else HttpTextExecutor(gateway_key=key)
    )
    quotas = fetch_magpie_quotas()
    policy = EscalationPolicy(
        quota_snapshot=quotas,
        allow_group_targets=False,
        approval_store=approval_store,
        budget_policy=budget_policy,
        shared_budget=shared_budget,
        require_known_provider_quota=True,
    )
    ctrl = CascadeController(
        tiers=DEFAULT_TIERS,
        executor=executor,
        verifier=verifier,
        policy=policy,
        shared_budget=shared_budget,
    )
    res = ctrl.run(task, resume=resume)
    return {
        "task_id": res.task_id,
        "status": res.status.value,
        "failure_type": res.failure_type.value,
        "final_tier": res.final_tier,
        "final_model": res.final_model,
        "attempts_count": res.attempts_count,
        "spent_budget": res.spent_budget,
        "total_elapsed_ms": res.total_elapsed_ms,
        "reason": res.reason,
        "reconciled_notes": res.reconciled_notes or [],
        "budget_ledger": res.budget_ledger or {},
        "handoff": res.handoff,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="arena-cascade", description="Run Adaptive Model Cascade from trusted spec.")
    parser.add_argument("--spec", required=True, type=Path, help="Path to trusted Cascade task spec JSON (outside workspace).")
    parser.add_argument("--resume", action="store_true", help="Resume an interrupted task from ledger/state.")
    parser.add_argument("--trusted-control-dir", type=Path, default=None, help="Override out-of-workspace trusted control dir.")
    args = parser.parse_args(argv)
    result = run_cascade_from_spec(
        args.spec,
        resume=args.resume,
        trusted_control_dir=args.trusted_control_dir,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
