"""CLI runner and default safe pool definitions for `arena cascade`."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .controller import CascadeController
from .executors import HttpTextExecutor, OpenCodeCascadeExecutor
from .models import CascadeTask, ModelCandidate
from .policy import EscalationPolicy, fetch_magpie_quotas
from .verifier import ExternalCommandVerifier


DEFAULT_TIERS: dict[str, list[ModelCandidate]] = {
    "C0": [
        ModelCandidate(
            model_id="workbuddy/deepseek-v4.1-flash",
            tier="C0",
            base_model_family="deepseek-v4.1-flash",
            effort="standard",
            cost_per_call_units=0.02,
            cost_basis="official_free",
            provider_unit="workbuddy_credits",
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="tokenrhythm/xing4.1-preview",
            tier="C0",
            base_model_family="xing4.1",
            effort="standard",
            cost_per_call_units=0.0,
            cost_basis="official_free",
            provider_unit="unknown_post_2026_12_15",
            supports_tools=True,
            free_until="2026-12-15T00:00:00+08:00",
        ),
        ModelCandidate(
            model_id="zhipu/glm-5.3-flash",
            tier="C0",
            base_model_family="glm-5.3-flash",
            effort="standard",
            cost_per_call_units=0.05,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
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
            cost_per_call_units=0.10,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="workbuddy/deepseek-v4.1-flash:max",
            tier="C1",
            base_model_family="deepseek-v4.1-flash",
            effort="max",
            effort_verified=True,
            cost_per_call_units=0.03,
            cost_basis="official_free",
            provider_unit="workbuddy_credits",
            supports_tools=True,
        ),
        ModelCandidate(
            model_id="qwenwork/deepseek-flash:max",
            tier="C1",
            base_model_family="deepseek-v4.1-flash",
            effort="max",
            effort_verified=False,
            cost_per_call_units=0.20,
            cost_basis="subscription",
            provider_unit="qwenwork_credits",
            supports_tools=True,
        ),
    ],
    "C2": [
        ModelCandidate(
            model_id="zhipu/glm-5.4",
            tier="C2",
            base_model_family="glm-5.4",
            effort="high",
            cost_per_call_units=0.50,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            supports_tools=True,
        ),
    ],
    "C3": [
        ModelCandidate(
            model_id="stepfun/step-5",
            tier="C3",
            base_model_family="step-5",
            effort="high",
            cost_per_call_units=2.0,
            cost_basis="subscription",
            provider_unit="stepfun_credits",
            supports_tools=True,
            requires_explicit_approval=True,
        ),
        ModelCandidate(
            model_id="yundu/gpt-6.2-sol",
            tier="C3",
            base_model_family="gpt-6.2-sol",
            effort="high",
            cost_per_call_units=5.0,
            cost_basis="paid",
            provider_unit="usd",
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
) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    key = os.environ.get(gateway_key_env, "").strip()
    if not key:
        raise RuntimeError(f"Missing gateway key in env var {gateway_key_env}")

    task = CascadeTask(
        task_id=str(spec["task_id"]),
        prompt=str(spec["prompt"]),
        acceptance_criteria=list(spec["acceptance_criteria"]),
        workspace_dir=str(spec["workspace_dir"]),
        state_dir=str(spec.get("state_dir") or (Path(spec["workspace_dir"]) / ".cascade")),
        sensitive_audit=bool(spec.get("sensitive_audit", False)),
        requires_tools=bool(spec.get("requires_tools", True)),
        max_budget_units=float(spec.get("max_budget_units", 2.0)),
        per_request_timeout_s=float(spec.get("per_request_timeout_s", 120.0)),
        task_timeout_s=float(spec.get("task_timeout_s", 300.0)),
        max_attempts=int(spec.get("max_attempts", 6)),
        max_tier=str(spec.get("max_tier", "C1")),
        approval_token=spec.get("approval_token"),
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
    policy = EscalationPolicy(quota_snapshot=quotas)
    ctrl = CascadeController(
        tiers=DEFAULT_TIERS,
        executor=executor,
        verifier=verifier,
        policy=policy,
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
        "handoff": res.handoff,
    }
