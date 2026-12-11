"""CLI runner and default safe pool definitions for `arena cascade`."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from datetime import datetime, timezone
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


def resolve_cascade_config_path(explicit: Path | str | None = None) -> Path | None:
    """Resolve optional local cascade config override without mutating tracked defaults."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    elif os.environ.get("CASCADE_CONFIG"):
        candidates.append(Path(os.environ["CASCADE_CONFIG"]).expanduser())
    repo_local = Path(__file__).resolve().parents[3] / "config" / "cascade.local.json"
    user_local = Path.home() / ".config" / "arena-cascade" / "config.json"
    candidates.extend([repo_local, user_local])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def load_cascade_config(config_path: Path | str | None = None) -> dict[str, Any]:
    path = resolve_cascade_config_path(config_path)
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Cascade config must be a JSON object: {path}")
    return data


def build_tiers_from_config(raw_tiers: dict[str, Any] | None) -> dict[str, list[ModelCandidate]]:
    if not raw_tiers:
        return DEFAULT_TIERS
    tiers: dict[str, list[ModelCandidate]] = {}
    for tier_name, items in raw_tiers.items():
        if not isinstance(items, list):
            continue
        cands: list[ModelCandidate] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cands.append(
                ModelCandidate(
                    model_id=str(item["model_id"]),
                    tier=str(item.get("tier") or tier_name),
                    base_model_family=str(item.get("base_model_family") or item["model_id"]),
                    effort=str(item.get("effort") or "standard"),
                    effort_verified=bool(item.get("effort_verified", False)),
                    cost_per_call_units=float(item.get("cost_per_call_units", 0.0)),
                    cost_basis=str(item.get("cost_basis") or "unknown"),
                    provider_unit=str(item.get("provider_unit") or "unknown"),
                    supports_tools=bool(item.get("supports_tools", True)),
                    approved_for_sensitive_audit=bool(item.get("approved_for_sensitive_audit", False)),
                    free_until=item.get("free_until"),
                    requires_explicit_approval=bool(item.get("requires_explicit_approval", False)),
                    quota_remaining_pct=float(item.get("quota_remaining_pct", 100.0)),
                    enabled=bool(item.get("enabled", True)),
                )
            )
        tiers[str(tier_name)] = cands
    return tiers


def resolve_gateway_key(
    key_env: str = "MAGPIE_CASCADE_KEY",
    keychain_service: str | None = None,
) -> str:
    """Load restricted Magpie gateway key from env var or macOS Keychain (never logged)."""
    key = os.environ.get(key_env, "").strip()
    if key:
        return key
    service = (keychain_service or os.environ.get("CASCADE_KEYCHAIN_SERVICE") or "").strip()
    if sys.platform == "darwin" and service:
        account = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        cmd = ["security", "find-generic-password", "-s", service, "-w"]
        if account:
            cmd.extend(["-a", account])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise RuntimeError(
        f"Missing gateway key in env var {key_env}"
        + (f" or macOS Keychain service '{service}'" if service else "")
    )


def _append_device_log(log_dir: Path, payload: dict[str, Any]) -> None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "runs.jsonl"
        row = {
            "logged_at": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        with log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def run_cascade_from_spec(
    spec_path: Path,
    *,
    resume: bool = False,
    gateway_key_env: str = "MAGPIE_CASCADE_KEY",
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    cfg = load_cascade_config(config_path)
    key = resolve_gateway_key(
        key_env=gateway_key_env,
        keychain_service=cfg.get("keychain_service"),
    )
    gateway_url = str(cfg.get("gateway_url") or "http://127.0.0.1:3425/v1").rstrip("/")
    opencode_bin = cfg.get("opencode_bin")
    tiers = build_tiers_from_config(cfg.get("tiers"))
    device_id = str(cfg.get("device_id") or socket.gethostname())
    default_log_dir = Path.home() / ".config" / "arena-cascade" / "logs" / device_id
    log_dir = Path(str(cfg.get("log_dir") or default_log_dir)).expanduser()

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
        OpenCodeCascadeExecutor(gateway_key=key, gateway_url=gateway_url, opencode_bin=opencode_bin)
        if task.requires_tools
        else HttpTextExecutor(gateway_key=key, gateway_url=gateway_url)
    )
    quotas = fetch_magpie_quotas(url=f"{gateway_url}/magpie/quotas")
    policy = EscalationPolicy(quota_snapshot=quotas)
    ctrl = CascadeController(
        tiers=tiers,
        executor=executor,
        verifier=verifier,
        policy=policy,
    )
    res = ctrl.run(task, resume=resume)
    result = {
        "task_id": res.task_id,
        "device_id": device_id,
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
    _append_device_log(
        log_dir,
        {
            "task_id": result["task_id"],
            "device_id": device_id,
            "status": result["status"],
            "failure_type": result["failure_type"],
            "final_tier": result["final_tier"],
            "final_model": result["final_model"],
            "attempts_count": result["attempts_count"],
            "spent_budget": result["spent_budget"],
            "total_elapsed_ms": result["total_elapsed_ms"],
            "reason": result["reason"],
        },
    )
    return result
