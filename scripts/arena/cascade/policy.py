"""Preflight policy, recursive group expansion, and unified cascade transition state machine."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import ApprovalGrant, CascadeStatus, CascadeTask, FailureType, ModelCandidate

DEFAULT_PROVIDERS_PATH = Path.home() / ".config" / "magpie" / "providers.json"
DEFAULT_EXPIRY_MAP: dict[str, str] = {
    # Conservative cutoffs for expiring free/trial models (verified across all runtime paths)
    "tokenrhythm/xing4.1-preview": "2026-12-15T00:00:00+08:00",
    "aws-quick/smart": "2026-12-22T14:36:10+00:00",
    "doubao/deepseek-v4-1-flash": "2026-12-25T09:26:41+00:00",
}
DEFAULT_UNAPPROVED_EXPOSURE_PREFIXES = ("stepfun/", "stepfun-cn/", "yundu/", "aihubmix/", "grok/", "aws-quick/")
DEFAULT_STRICT_STALE_QUOTA_PREFIXES = ("opencode-go/", "dumate/")
DEFAULT_UNIT_CAPS: dict[str, float] = {
    "workbuddy_credits": 1.0,
    "zhipu_5h_pct": 2.0,
    "qwenwork_credits": 1.0,
    "xing_free": 100.0,
    "unknown_post_2026_12_15": 1.0,
    "usd": 0.0,
}


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        s = s + "T00:00:00+08:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return dt
    except ValueError:
        return None


def strip_variant(model_id: str) -> str:
    # Strip Magpie :effort / #variant suffixes while preserving provider/model
    base = model_id.split("#", 1)[0]
    if ":" in base:
        prefix, suffix = base.rsplit(":", 1)
        if suffix in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "fast"}:
            return prefix
    return base


def expand_group_members(
    model_or_group: str,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    _stack: tuple[str, ...] = (),
) -> tuple[list[str], list[list[str]]]:
    """Recursively expand group/<id> into concrete provider/model references, detecting cycles."""
    if not model_or_group.startswith("group/"):
        return [model_or_group], []

    if groups_data is None and providers_path and providers_path.exists():
        try:
            raw = json.loads(providers_path.read_text(encoding="utf-8"))
            groups_data = raw.get("groups") or []
        except (OSError, json.JSONDecodeError):
            groups_data = []

    if isinstance(groups_data, list):
        by_id = {g.get("id"): g for g in groups_data if isinstance(g, dict) and g.get("id")}
    elif isinstance(groups_data, dict):
        by_id = groups_data
    else:
        by_id = {}

    gid = model_or_group[len("group/"):]
    if gid in _stack:
        return [], [list(_stack) + [gid]]
    g = by_id.get(gid)
    if not g:
        return [model_or_group], []

    next_stack = _stack + (gid,)
    refs = list(g.get("members") or [])
    for rule in g.get("rules") or []:
        if isinstance(rule, dict) and rule.get("use") and rule["use"] not in refs:
            refs.append(rule["use"])
    if g.get("review") and g["review"] not in refs:
        refs.append(g["review"])

    leaves: list[str] = []
    cycles: list[list[str]] = []
    for ref in refs:
        sub_leaves, sub_cycles = expand_group_members(ref, by_id, None, next_stack)
        leaves.extend(sub_leaves)
        cycles.extend(sub_cycles)
    dedup = list(dict.fromkeys(leaves))
    return dedup, cycles


@dataclass
class QuotaSnapshot:
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    fetched_at: datetime | None = None
    stale: bool = False
    error: str = ""


def fetch_magpie_quotas(url: str = "http://127.0.0.1:3425/v1/magpie/quotas", timeout_s: float = 5.0) -> QuotaSnapshot:
    now = datetime.now(timezone.utc)
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data if isinstance(data, list) else data.get("data") or data.get("providers") or []
        by_prov: dict[str, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict) or not item.get("provider"):
                continue
            by_prov[item["provider"]] = item
        return QuotaSnapshot(providers=by_prov, fetched_at=now, stale=False)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return QuotaSnapshot(providers={}, fetched_at=now, stale=True, error=str(exc))


@dataclass
class TransitionDecision:
    action: str  # "RUN" | "SAME_TIER_NEXT" | "ESCALATE_NEXT" | "STOP"
    terminal_status: CascadeStatus | None = None
    failure_type: FailureType = FailureType.NONE
    reason: str = ""


def check_expiry_and_protected(
    candidate: ModelCandidate,
    *,
    now: datetime | None = None,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    approval_verified: bool = False,
) -> tuple[bool, FailureType, str]:
    """Runtime guard shared by EscalationPolicy and executors to enforce expiry and protected-model blocks."""
    current_time = now or datetime.now(timezone(timedelta(hours=8)))
    expanded, cycles = expand_group_members(candidate.model_id, groups_data, providers_path)
    if cycles:
        return False, FailureType.ISOLATION_ERROR, f"group_cycle:{cycles[0]}"

    members_to_check = expanded if expanded else [candidate.model_id]
    for member in members_to_check:
        base = strip_variant(member)
        is_protected = any(base.startswith(p) for p in DEFAULT_UNAPPROVED_EXPOSURE_PREFIXES)
        if is_protected and (candidate.tier in ("C0", "C1", "C2") or not approval_verified):
            return False, FailureType.NEEDS_APPROVAL, f"protected_leak_blocked:{member}"
        exp_str = candidate.free_until if member == candidate.model_id else None
        exp_str = exp_str or DEFAULT_EXPIRY_MAP.get(base)
        exp_dt = parse_iso_dt(exp_str)
        if exp_dt is not None and current_time >= exp_dt:
            return False, FailureType.BLOCKED, f"expired:{member}>={exp_dt.isoformat()}"
    return True, FailureType.NONE, "ok"


class EscalationPolicy:
    """Enforces preflight hard gates, per-unit budget caps, conservative quota rules, and unified transitions."""

    def __init__(
        self,
        *,
        groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
        providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
        quota_snapshot: QuotaSnapshot | None = None,
        max_quota_age_s: float = 1800.0,
        allow_unknown_cost_in_auto: bool = False,
        valid_approval_tokens: set[str] | None = None,
        approval_grants: list[ApprovalGrant] | None = None,
        strict_quota_verification: bool = True,
        default_unit_caps: dict[str, float] | None = None,
    ) -> None:
        self.groups_data = groups_data
        self.providers_path = providers_path
        self.quota_snapshot = quota_snapshot
        self.max_quota_age_s = max_quota_age_s
        self.allow_unknown_cost_in_auto = allow_unknown_cost_in_auto
        self.valid_approval_tokens = set(valid_approval_tokens or set())
        self.approval_grants = list(approval_grants or [])
        self.strict_quota_verification = strict_quota_verification
        self.default_unit_caps = dict(DEFAULT_UNIT_CAPS)
        if default_unit_caps:
            self.default_unit_caps.update({str(k): float(v) for k, v in default_unit_caps.items()})

    def verify_approval(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        *,
        now: datetime,
    ) -> tuple[bool, str]:
        token = (task.approval_token or "").strip()
        if not token:
            return False, "missing_approval_token"
        if not self.valid_approval_tokens and not self.approval_grants:
            return False, "no_configured_approval_verifier"
        if self.approval_grants:
            for grant in self.approval_grants:
                if grant.token != token:
                    continue
                if grant.task_id and grant.task_id != task.task_id:
                    continue
                if grant.allowed_tiers and candidate.tier not in grant.allowed_tiers:
                    continue
                if grant.allowed_models and candidate.model_id not in grant.allowed_models and strip_variant(candidate.model_id) not in grant.allowed_models:
                    continue
                exp_dt = parse_iso_dt(grant.expires_at)
                if exp_dt is not None and now >= exp_dt:
                    return False, "approval_grant_expired"
                return True, "grant_verified"
            return False, "approval_grant_mismatch"
        if token in self.valid_approval_tokens:
            return True, "token_verified"
        return False, "invalid_approval_token"

    def check_candidate_eligibility(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        *,
        now: datetime | None = None,
        spent_budget: float = 0.0,
        spent_by_unit: dict[str, float] | None = None,
        spent_tokens_total: int = 0,
        last_failure_type: FailureType = FailureType.NONE,
        failed_model_families: set[str] | None = None,
        failed_model_ids: set[str] | None = None,
    ) -> tuple[bool, FailureType, str]:
        current_time = now or datetime.now(timezone(timedelta(hours=8)))
        if not candidate.enabled:
            return False, FailureType.BLOCKED, f"disabled:{candidate.model_id}"

        # 1. Tool requirement check
        if task.requires_tools and not candidate.supports_tools:
            return False, FailureType.BLOCKED, f"no_tool_support:{candidate.model_id}"

        # 2. Fail-closed data classification & sensitive_audit gate BEFORE tier/C3 gates
        is_sensitive_or_unclassified = task.sensitive_audit or (
            task.data_classification not in ("public_synthetic", "internal_non_sensitive")
        )
        if is_sensitive_or_unclassified and not candidate.approved_for_sensitive_audit:
            return False, FailureType.BLOCKED, f"sensitive_audit_unapproved:{candidate.model_id}"

        # 3. Tier & explicit approval gate (C2/C3 closed by default without verified approval)
        approval_verified, approval_reason = self.verify_approval(candidate, task, now=current_time)
        tier_order = ["C0", "C1", "C2", "C3"]
        if candidate.tier in tier_order and task.max_tier in tier_order:
            if tier_order.index(candidate.tier) > tier_order.index(task.max_tier):
                if candidate.tier == "C3":
                    return False, FailureType.NEEDS_APPROVAL, f"c3_requires_approval:{candidate.model_id}"
                return False, FailureType.NEEDS_APPROVAL, f"tier_above_max:{candidate.tier}>{task.max_tier}"
        if candidate.tier in ("C2", "C3") or candidate.requires_explicit_approval or candidate.cost_basis == "paid":
            if not approval_verified:
                return False, FailureType.NEEDS_APPROVAL, f"explicit_approval_required:{candidate.model_id}:{approval_reason}"

        # 4. Recursive expansion check (catches nested group leaks & expired inner members)
        expanded, cycles = expand_group_members(
            candidate.model_id, self.groups_data, self.providers_path
        )
        if cycles:
            return False, FailureType.ISOLATION_ERROR, f"group_cycle:{cycles[0]}"

        members_to_check = expanded if expanded else [candidate.model_id]
        for member in members_to_check:
            base = strip_variant(member)
            # Protected models cannot leak inside C0/C1/C2 or without verified approval
            if any(base.startswith(p) for p in DEFAULT_UNAPPROVED_EXPOSURE_PREFIXES) and (
                candidate.tier in ("C0", "C1", "C2") or not approval_verified
            ):
                return False, FailureType.NEEDS_APPROVAL, f"protected_leak_blocked:{member}"

            # Direct or nested expiry cutoff check
            exp_str = candidate.free_until if member == candidate.model_id else None
            exp_str = exp_str or DEFAULT_EXPIRY_MAP.get(base)
            exp_dt = parse_iso_dt(exp_str)
            if exp_dt is not None and current_time >= exp_dt:
                return False, FailureType.BLOCKED, f"expired:{member}>={exp_dt.isoformat()}"

            # Live Magpie quota checks (stale snapshot / exhausted / OpenCode Go <15% floor)
            prov_id = base.split("/", 1)[0]
            pq = self.quota_snapshot.providers.get(prov_id) if (self.quota_snapshot and self.quota_snapshot.providers) else None
            if pq:
                read_dt = parse_iso_dt(pq.get("readAt"))
                is_stale_entry = bool(
                    read_dt
                    and (current_time.astimezone(timezone.utc) - read_dt.astimezone(timezone.utc)).total_seconds() > self.max_quota_age_s
                )
                if is_stale_entry and (
                    candidate.cost_basis == "unknown"
                    or (self.strict_quota_verification and (candidate.free_until or any(base.startswith(p) for p in DEFAULT_STRICT_STALE_QUOTA_PREFIXES)))
                ):
                    return False, FailureType.BLOCKED, f"stale_quota_blocked:{prov_id}"
                until_dt = parse_iso_dt(pq.get("until"))
                if until_dt and current_time >= until_dt:
                    return False, FailureType.BLOCKED, f"provider_expired:{prov_id}"
                for w in pq.get("windows") or []:
                    rem = w.get("remaining")
                    if isinstance(rem, (int, float)) and rem <= 0 and not w.get("aside"):
                        return False, FailureType.BLOCKED, f"quota_exhausted:{prov_id}:{w.get('name')}"
                    if prov_id == "opencode-go" and w.get("name") == "Month" and isinstance(rem, (int, float)) and rem < 15.0:
                        return False, FailureType.BLOCKED, f"opencode_go_month_below_15pct:{rem}"
            elif self.quota_snapshot is not None and self.quota_snapshot.stale and self.strict_quota_verification:
                if candidate.free_until or candidate.cost_basis in ("unknown", "paid") or any(
                    base.startswith(p) for p in DEFAULT_STRICT_STALE_QUOTA_PREFIXES
                ):
                    return False, FailureType.BLOCKED, f"unconfirmed_quota_blocked:{prov_id}"

        # 5. Candidate static quota & cost checks
        if candidate.quota_remaining_pct <= 0.0:
            return False, FailureType.BLOCKED, f"candidate_quota_exhausted:{candidate.model_id}"
        if candidate.cost_basis == "unknown" and not self.allow_unknown_cost_in_auto:
            return False, FailureType.BLOCKED, f"unknown_cost_blocked:{candidate.model_id}"

        # 6. Per-task real-time token cap + heterogeneous-unit-isolated budget guard
        if task.max_total_tokens > 0 and spent_tokens_total >= task.max_total_tokens:
            return False, FailureType.BUDGET_EXCEEDED, (
                f"token_budget_exceeded:spent={spent_tokens_total}>=cap={task.max_total_tokens}"
            )
        unit = candidate.provider_unit or "unknown"
        unit_spent = float((spent_by_unit or {}).get(unit, 0.0))
        if unit in task.max_budget_by_unit:
            unit_cap = float(task.max_budget_by_unit[unit])
        elif unit == "usd" and not approval_verified:
            unit_cap = 0.0
        elif task.max_budget_units is not None:
            unit_cap = float(task.max_budget_units)
            # Backward compat if single-unit spent_budget was passed without spent_by_unit
            if spent_by_unit is None:
                unit_spent = float(spent_budget)
        else:
            unit_cap = float(self.default_unit_caps.get(unit, 0.0))

        if unit_spent + candidate.cost_per_call_units > unit_cap + 1e-9:
            return False, FailureType.BUDGET_EXCEEDED, (
                f"budget_exceeded[{unit}]:spent={unit_spent:.3f}+next={candidate.cost_per_call_units:.3f}>cap={unit_cap:.3f}"
            )

        # 7. Capability-failure smart routing: avoid re-running exact same model or fruitless same-family provider hop
        if failed_model_ids and candidate.model_id in failed_model_ids:
            return False, FailureType.QUALITY_FAIL, f"already_failed:{candidate.model_id}"
        if (
            last_failure_type == FailureType.QUALITY_FAIL
            and failed_model_families
            and candidate.base_model_family in failed_model_families
            and not (candidate.effort == "max" and candidate.effort_verified)
        ):
            return (
                False,
                FailureType.QUALITY_FAIL,
                f"skip_same_family_without_verified_effort:{candidate.model_id}({candidate.base_model_family})",
            )

        return True, FailureType.NONE, "eligible"

    def decide_after_attempt(
        self,
        *,
        passed: bool = False,
        status: CascadeStatus,
        failure_type: FailureType,
        reason: str,
        same_tier_has_more: bool,
        next_tier_exists: bool,
        no_progress_cross_tier_streak: int,
        max_no_progress_cross_tier: int = 3,
    ) -> TransitionDecision:
        if passed is True and status == CascadeStatus.PASS and failure_type == FailureType.NONE:
            return TransitionDecision(action="STOP", terminal_status=CascadeStatus.PASS, reason="verified_pass")
        if status == CascadeStatus.PASS and not passed:
            return TransitionDecision(
                action="STOP",
                terminal_status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                reason="inconsistent_pass_without_passed_true",
            )

        # Hard terminal failures NEVER trigger blind escalation
        if failure_type in (
            FailureType.VERIFIER_ERROR,
            FailureType.FIXTURE_ERROR,
            FailureType.ISOLATION_ERROR,
            FailureType.BLOCKED,
            FailureType.BUDGET_EXCEEDED,
            FailureType.NEEDS_APPROVAL,
        ) or status in (
            CascadeStatus.BLOCKED,
            CascadeStatus.BUDGET_EXCEEDED,
            CascadeStatus.NEEDS_APPROVAL,
        ):
            term = status
            if failure_type == FailureType.BUDGET_EXCEEDED:
                term = CascadeStatus.BUDGET_EXCEEDED
            elif failure_type == FailureType.NEEDS_APPROVAL:
                term = CascadeStatus.NEEDS_APPROVAL
            elif failure_type == FailureType.BLOCKED:
                term = CascadeStatus.BLOCKED
            elif failure_type in (FailureType.VERIFIER_ERROR, FailureType.FIXTURE_ERROR, FailureType.ISOLATION_ERROR):
                term = CascadeStatus.FAILED
            return TransitionDecision(action="STOP", terminal_status=term, failure_type=failure_type, reason=reason)

        # Transient channel/rate-limit failure -> prefer same-tier failover first
        if failure_type in (FailureType.RATE_LIMIT, FailureType.MODEL_ERROR) or status == CascadeStatus.RETRYABLE:
            if same_tier_has_more:
                return TransitionDecision(action="SAME_TIER_NEXT", failure_type=failure_type, reason=reason)
            if next_tier_exists:
                return TransitionDecision(action="ESCALATE_NEXT", failure_type=failure_type, reason=reason)
            return TransitionDecision(action="STOP", terminal_status=CascadeStatus.FAILED, failure_type=failure_type, reason=reason)

        # Capability/quality failure -> check no-progress circuit breaker, then escalate cross-tier
        if no_progress_cross_tier_streak >= max_no_progress_cross_tier:
            return TransitionDecision(
                action="STOP",
                terminal_status=CascadeStatus.FAILED,
                failure_type=failure_type,
                reason=f"no_progress_circuit_breaker:{no_progress_cross_tier_streak}",
            )
        if next_tier_exists:
            return TransitionDecision(action="ESCALATE_NEXT", failure_type=failure_type, reason=reason)
        if same_tier_has_more:
            return TransitionDecision(action="SAME_TIER_NEXT", failure_type=failure_type, reason=reason)
        return TransitionDecision(action="STOP", terminal_status=CascadeStatus.FAILED, failure_type=failure_type, reason=reason)
