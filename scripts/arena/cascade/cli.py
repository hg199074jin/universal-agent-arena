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
from .models import VALID_DATA_CLASSIFICATIONS, ApprovalGrant, CascadeTask, ModelCandidate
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
    """Resolve optional local cascade config override; fail closed if an explicit path is missing."""
    if explicit:
        cand = Path(explicit).expanduser()
        if not cand.is_file():
            raise FileNotFoundError(f"Explicit cascade config not found: {cand}")
        return cand
    env_cfg = os.environ.get("CASCADE_CONFIG", "").strip()
    if env_cfg:
        cand = Path(env_cfg).expanduser()
        if not cand.is_file():
            raise FileNotFoundError(f"CASCADE_CONFIG file not found: {cand}")
        return cand
    repo_local = Path(__file__).resolve().parents[3] / "config" / "cascade.local.json"
    user_local = Path.home() / ".config" / "arena-cascade" / "config.json"
    for cand in (repo_local, user_local):
        if cand.is_file():
            return cand
    return None


def validate_config_schema(data: Any, source: Path) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"Cascade config must be a JSON object: {source}")
    if "tiers" in data and data["tiers"] is not None:
        tiers = data["tiers"]
        if not isinstance(tiers, dict):
            raise ValueError(f"Cascade config 'tiers' must be an object: {source}")
        for tier_name, items in tiers.items():
            if not isinstance(items, list):
                raise ValueError(f"Cascade config tier '{tier_name}' must be a list: {source}")
            for idx, item in enumerate(items):
                if not isinstance(item, dict) or not item.get("model_id"):
                    raise ValueError(f"Cascade config tier '{tier_name}[{idx}]' missing model_id: {source}")
    return data


def validate_config_security(config_path: Path, workspace_dir: Path | str) -> None:
    """Ensure execution agents in workspace_dir cannot modify local policy/tier config."""
    cfg_resolved = config_path.resolve()
    ws_resolved = Path(workspace_dir).resolve()
    try:
        cfg_resolved.relative_to(ws_resolved)
        raise PermissionError(f"Refusing cascade config inside worker workspace: {cfg_resolved}")
    except ValueError:
        pass
    if os.name != "nt":
        mode = cfg_resolved.stat().st_mode
        if mode & 0o022:
            raise PermissionError(
                f"Refusing group/world-writable cascade config ({oct(mode & 0o777)}): {cfg_resolved}"
            )


def load_cascade_config(config_path: Path | str | None = None) -> dict[str, Any]:
    path = resolve_cascade_config_path(config_path)
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return validate_config_schema(data, path)


def load_approval_grants(grants_path: Path | str | None, workspace_dir: Path | str) -> list[ApprovalGrant]:
    if not grants_path:
        return []
    p = Path(grants_path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Approval grants file not found: {p}")
    validate_config_security(p, workspace_dir)
    raw = json.loads(p.read_text(encoding="utf-8"))
    items = raw.get("grants") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError(f"Approval grants must be a list or {{'grants': [...]}}: {p}")
    grants: list[ApprovalGrant] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("token"):
            continue
        grants.append(
            ApprovalGrant(
                token=str(item["token"]),
                task_id=str(item["task_id"]) if item.get("task_id") else None,
                allowed_tiers=tuple(str(t) for t in (item.get("allowed_tiers") or ())),
                allowed_models=tuple(str(m) for m in (item.get("allowed_models") or ())),
                expires_at=str(item["expires_at"]) if item.get("expires_at") else None,
            )
        )
    return grants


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
    resolved_cfg_path = resolve_cascade_config_path(config_path)
    cfg = load_cascade_config(resolved_cfg_path) if resolved_cfg_path else {}
    if resolved_cfg_path is not None:
        validate_config_security(resolved_cfg_path, spec["workspace_dir"])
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

    data_classification = str(spec.get("data_classification") or "unclassified")
    if data_classification not in VALID_DATA_CLASSIFICATIONS:
        raise ValueError(f"Invalid data_classification '{data_classification}': expected one of {VALID_DATA_CLASSIFICATIONS}")
    if "sensitive_audit" in spec:
        sensitive_audit = bool(spec["sensitive_audit"])
    else:
        sensitive_audit = data_classification not in ("public_synthetic", "internal_non_sensitive")

    default_by_unit = cfg.get("default_max_budget_by_unit") or {}
    spec_by_unit = spec.get("max_budget_by_unit") or {}
    merged_by_unit = {
        **{str(k): float(v) for k, v in default_by_unit.items()},
        **{str(k): float(v) for k, v in spec_by_unit.items()},
    }
    max_total_tokens = int(spec.get("max_total_tokens") or cfg.get("default_max_total_tokens") or 200_000)

    task = CascadeTask(
        task_id=str(spec["task_id"]),
        prompt=str(spec["prompt"]),
        acceptance_criteria=list(spec["acceptance_criteria"]),
        workspace_dir=str(spec["workspace_dir"]),
        state_dir=str(spec.get("state_dir") or (Path(spec["workspace_dir"]) / ".cascade")),
        data_classification=data_classification,
        sensitive_audit=sensitive_audit,
        requires_tools=bool(spec.get("requires_tools", True)),
        max_budget_units=float(spec["max_budget_units"]) if "max_budget_units" in spec and spec["max_budget_units"] is not None else None,
        max_budget_by_unit=merged_by_unit,
        max_total_tokens=max_total_tokens,
        per_request_timeout_s=float(spec.get("per_request_timeout_s", 120.0)),
        task_timeout_s=float(spec.get("task_timeout_s", 300.0)),
        max_attempts=int(spec.get("max_attempts", 6)),
        max_tier=str(spec.get("max_tier", "C1")),
        approval_token=spec.get("approval_token"),
        metadata=dict(spec.get("metadata") or {}),
    )
    protected_paths = list(spec.get("protected_paths") or [])
    if resolved_cfg_path is not None:
        protected_paths.append(str(resolved_cfg_path))
    grants = load_approval_grants(cfg.get("approval_grants_file"), task.workspace_dir)
    verifier = ExternalCommandVerifier(
        spec["verifier_script"],
        protected_paths=protected_paths,
        timeout_s=float(spec.get("verifier_timeout_s", 60.0)),
    )
    executor = (
        OpenCodeCascadeExecutor(gateway_key=key, gateway_url=gateway_url, opencode_bin=opencode_bin)
        if task.requires_tools
        else HttpTextExecutor(gateway_key=key, gateway_url=gateway_url)
    )
    quotas = fetch_magpie_quotas(url=f"{gateway_url}/magpie/quotas")
    policy = EscalationPolicy(
        quota_snapshot=quotas,
        approval_grants=grants,
        default_unit_caps=default_by_unit or None,
    )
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
        "spent_by_unit": res.spent_by_unit,
        "spent_tokens_total": res.spent_tokens_total,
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
            "spent_by_unit": result["spent_by_unit"],
            "spent_tokens_total": result["spent_tokens_total"],
            "total_elapsed_ms": result["total_elapsed_ms"],
            "reason": result["reason"],
        },
    )
    return result
