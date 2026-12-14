"""Preflight policy, recursive group expansion, conservative quota/expiry gates, and state transitions."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .approval import TrustedApprovalStore
from .budget import AccountWindowLedger, BudgetPolicy, SharedBudgetCoordinator, UnitMismatchError
from .expiry_guard import (
    DEFAULT_EXPIRY_CUTOFFS,
    DEFAULT_PROVIDERS_PATH,
    UNAPPROVED_AUTO_EXACT,
    UNAPPROVED_AUTO_PREFIXES,
    check_member_expiry,
    expand_group_refs,
    parse_iso_dt,
    strip_variant,
)
from .models import CascadeStatus, CascadeTask, FailureType, ModelCandidate

DEFAULT_EXPIRY_MAP = DEFAULT_EXPIRY_CUTOFFS
DEFAULT_UNAPPROVED_EXPOSURE_PREFIXES = UNAPPROVED_AUTO_PREFIXES


def expand_group_members(
    model_or_group: str,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
) -> tuple[list[str], list[list[str]]]:
    """Recursively expand group/<id> into concrete provider/model references, detecting cycles."""
    res = expand_group_refs(model_or_group, groups_data, providers_path, include_classifier=True)
    return res.concrete_leaves, res.cycles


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


SAFE_DATA_CLASSIFICATIONS = {"synthetic", "public", "internal_sanitized"}


class EscalationPolicy:
    """Enforces preflight hard gates (P0-01..P0-05) and unified state machine transitions."""

    def __init__(
        self,
        *,
        groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
        providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
        quota_snapshot: QuotaSnapshot | None = None,
        max_quota_age_s: float = 1800.0,
        allow_unknown_cost_in_auto: bool = False,
        allow_group_targets: bool | None = None,
        allow_c3_execution: bool = False,
        allow_c2_live_execution: bool = False,
        require_known_provider_quota: bool = False,
        valid_approval_tokens: set[str] | None = None,
        approval_store: TrustedApprovalStore | None = None,
        budget_policy: BudgetPolicy | None = None,
        shared_budget: SharedBudgetCoordinator | None = None,
        expiry_cutoffs: dict[str, str] | None = None,
    ) -> None:
        self.groups_data = groups_data
        self.providers_path = providers_path
        self.quota_snapshot = quota_snapshot
        self.max_quota_age_s = max_quota_age_s
        self.allow_unknown_cost_in_auto = allow_unknown_cost_in_auto
        self.allow_group_targets = (groups_data is not None) if allow_group_targets is None else bool(allow_group_targets)
        self.allow_c3_execution = allow_c3_execution
        self.allow_c2_live_execution = allow_c2_live_execution
        self.require_known_provider_quota = require_known_provider_quota
        self.valid_approval_tokens = set(valid_approval_tokens or set())
        self.approval_store = approval_store
        self.budget_policy = budget_policy or BudgetPolicy()
        self.shared_budget = shared_budget
        self.expiry_cutoffs = expiry_cutoffs if expiry_cutoffs is not None else DEFAULT_EXPIRY_CUTOFFS

    def _check_provider_quota(
        self,
        prov_id: str,
        candidate: ModelCandidate,
        current_time: datetime,
    ) -> tuple[bool, FailureType, str]:
        snap = self.quota_snapshot
        if snap is None:
            if self.require_known_provider_quota:
                return False, FailureType.BLOCKED, f"missing_quota_snapshot:{prov_id}"
            return True, FailureType.NONE, "no_snapshot_configured"

        if snap.stale or snap.error:
            if candidate.cost_basis != "official_free" or candidate.free_until or strip_variant(candidate.model_id) in self.expiry_cutoffs:
                return False, FailureType.BLOCKED, f"quota_snapshot_fetch_failed:{prov_id}:{snap.error or 'stale'}"

        pq = snap.providers.get(prov_id)
        if not pq:
            if self.require_known_provider_quota or prov_id in ("opencode-go", "qwenwork", "zhipu"):
                return False, FailureType.BLOCKED, f"missing_provider_quota:{prov_id}"
            return True, FailureType.NONE, "provider_not_in_snapshot"

        if pq.get("error"):
            return False, FailureType.BLOCKED, f"provider_quota_error:{prov_id}:{pq.get('error')}"

        read_dt = parse_iso_dt(pq.get("readAt"))
        if read_dt is None and (candidate.cost_basis != "official_free" or strip_variant(candidate.model_id) in self.expiry_cutoffs):
            return False, FailureType.BLOCKED, f"missing_quota_readAt:{prov_id}"
        if read_dt:
            age_s = (current_time.astimezone(timezone.utc) - read_dt.astimezone(timezone.utc)).total_seconds()
            if age_s > self.max_quota_age_s:
                if candidate.cost_basis != "official_free" or strip_variant(candidate.model_id) in self.expiry_cutoffs:
                    return False, FailureType.BLOCKED, f"stale_quota_snapshot:{prov_id}:{round(age_s)}s"

        until_dt = parse_iso_dt(pq.get("until"))
        if until_dt and current_time >= until_dt:
            return False, FailureType.BLOCKED, f"provider_expired:{prov_id}>={until_dt.isoformat()}"

        windows = pq.get("windows") or []
        if not windows and prov_id in ("opencode-go", "zhipu", "workbuddy", "qwenwork"):
            return False, FailureType.BLOCKED, f"empty_quota_windows:{prov_id}"

        for w in windows:
            if not isinstance(w, dict):
                continue
            rem = w.get("remaining")
            if w.get("error") or (rem is None and not w.get("aside") and prov_id in ("opencode-go", "zhipu", "workbuddy")):
                return False, FailureType.BLOCKED, f"window_quota_unknown:{prov_id}:{w.get('name')}"
            if isinstance(rem, (int, float)) and rem <= 0 and not w.get("aside"):
                return False, FailureType.BLOCKED, f"quota_exhausted:{prov_id}:{w.get('name')}"
            if prov_id == "opencode-go" and w.get("name") == "Month" and isinstance(rem, (int, float)):
                if rem < self.budget_policy.stop_when_opencode_month_remaining_below_pct:
                    return False, FailureType.BLOCKED, f"opencode_go_month_below_15pct:{rem}"
            if prov_id == "zhipu" and "5" in str(w.get("name") or "") and isinstance(rem, (int, float)):
                if rem < self.budget_policy.stop_when_zhipu_5h_remaining_below_pct:
                    return False, FailureType.BLOCKED, f"zhipu_5h_below_15pct:{rem}"
        return True, FailureType.NONE, "quota_ok"

    def check_candidate_eligibility(
        self,
        candidate: ModelCandidate,
        task: CascadeTask,
        *,
        now: datetime | None = None,
        spent_budget: float = 0.0,
        budget_ledger: AccountWindowLedger | None = None,
        last_failure_type: FailureType = FailureType.NONE,
        failed_model_families: set[str] | None = None,
        failed_model_ids: set[str] | None = None,
    ) -> tuple[bool, FailureType, str]:
        current_time = now or datetime.now(timezone(timedelta(hours=8)))
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone(timedelta(hours=8)))

        if not candidate.enabled:
            return False, FailureType.BLOCKED, f"disabled:{candidate.model_id}"

        # P0-03: Controller executes concrete provider/model IDs only unless explicitly allowed
        if not self.allow_group_targets and (candidate.model_id.startswith("group/") or "*" in candidate.model_id):
            return False, FailureType.ISOLATION_ERROR, f"direct_group_or_wildcard_forbidden:{candidate.model_id}"

        # 1. Tool requirement check
        if task.requires_tools and not candidate.supports_tools:
            return False, FailureType.BLOCKED, f"no_tool_support:{candidate.model_id}"

        # 2. Sensitive / unclassified default-deny gate BEFORE tier gating (P0-03)
        classification = str(task.data_classification or "unclassified").strip().lower()
        is_sensitive = bool(task.sensitive_audit) or classification not in SAFE_DATA_CLASSIFICATIONS
        if is_sensitive and not candidate.approved_for_sensitive_audit:
            return False, FailureType.BLOCKED, f"sensitive_or_unclassified_data_blocked:{classification}:{candidate.model_id}"

        # 3. Tier & trusted explicit approval / C3 gate (P0-05)
        tier_order = ["C0", "C1", "C2", "C3"]
        if candidate.tier in tier_order and task.max_tier in tier_order:
            if tier_order.index(candidate.tier) > tier_order.index(task.max_tier):
                if candidate.tier == "C3":
                    return False, FailureType.NEEDS_APPROVAL, f"c3_requires_approval:{candidate.model_id}"
                return False, FailureType.NEEDS_APPROVAL, f"tier_above_max:{candidate.tier}>{task.max_tier}"

        if candidate.tier == "C3" and not self.allow_c3_execution:
            return False, FailureType.NEEDS_APPROVAL, f"c3_isolated_in_v1_0:{candidate.model_id}"

        if candidate.tier == "C2" and strip_variant(candidate.model_id) == "zhipu/glm-5.4" and not self.allow_c2_live_execution:
            if not self.approval_store and not self.valid_approval_tokens:
                return False, FailureType.NEEDS_APPROVAL, f"c2_requires_authorization:{candidate.model_id}"

        needs_approval = candidate.tier == "C3" or candidate.requires_explicit_approval or (
            candidate.tier in ("C0", "C1", "C2") and candidate.cost_basis == "paid"
        )
        if needs_approval:
            if self.approval_store is not None:
                ok_apr, apr_reason = self.approval_store.verify(
                    approval_id=task.approval_token,
                    task_id=task.task_id,
                    model_id=candidate.model_id,
                    requested_budget=float(candidate.conservative_reserve_units or candidate.cost_per_call_units or 0.0),
                    requested_unit=candidate.provider_unit,
                    workspace_dir=task.workspace_dir,
                    now=current_time,
                )
                if not ok_apr:
                    return False, FailureType.NEEDS_APPROVAL, f"untrusted_or_invalid_approval:{apr_reason}"
            elif self.valid_approval_tokens:
                if not task.approval_token or task.approval_token not in self.valid_approval_tokens:
                    return False, FailureType.NEEDS_APPROVAL, f"explicit_approval_required:{candidate.model_id}"
            else:
                # Never trust arbitrary non-empty spec.json approval_token without TrustedApprovalStore or allowlist
                return False, FailureType.NEEDS_APPROVAL, f"trusted_approval_store_required:{candidate.model_id}"

        # 3. Recursive expansion check (catches nested group leaks & :effort variants on expired models)
        expanded, cycles = expand_group_members(
            candidate.model_id, self.groups_data, self.providers_path
        )
        if cycles:
            return False, FailureType.ISOLATION_ERROR, f"group_cycle:{cycles[0]}"

        members_to_check = expanded if expanded else [candidate.model_id]
        for member in members_to_check:
            base = strip_variant(member)
            if candidate.tier in ("C0", "C1", "C2") and (
                any(base.startswith(p) for p in UNAPPROVED_AUTO_PREFIXES) or base in UNAPPROVED_AUTO_EXACT
            ):
                if not (candidate.tier == "C2" and (self.allow_c2_live_execution or self.approval_store)):
                    return False, FailureType.NEEDS_APPROVAL, f"protected_leak_blocked:{member}"

            # Expiry check covering exact member + :effort variant + conservative cutoff
            exp_status, _, norm_cutoff = check_member_expiry(
                member,
                expiry_cutoffs={**self.expiry_cutoffs, **({base: candidate.free_until} if candidate.free_until and member == candidate.model_id else {})},
                now=current_time,
                warn_within_hours=0.0,
            )
            if exp_status == "EXPIRED":
                return False, FailureType.BLOCKED, f"expired:{member}>={norm_cutoff}"

            prov_id = base.split("/", 1)[0]
            q_ok, q_ft, q_reason = self._check_provider_quota(prov_id, candidate, current_time)
            if not q_ok:
                return False, q_ft, q_reason

        # 4. Candidate static quota & unknown cost checks
        if candidate.quota_remaining_pct <= 0.0:
            return False, FailureType.BLOCKED, f"candidate_quota_exhausted:{candidate.model_id}"
        if candidate.cost_basis == "unknown" and not self.allow_unknown_cost_in_auto:
            return False, FailureType.BLOCKED, f"unknown_cost_blocked:{candidate.model_id}"

        # 5. Multi-dimensional budget guard (P0-01)
        reserve_amt = float(
            candidate.conservative_reserve_units
            if candidate.conservative_reserve_units is not None
            else self.budget_policy.reserve_for(
                strip_variant(candidate.model_id).split("/", 1)[0],
                candidate.account_window,
                fallback=float(candidate.cost_per_call_units or 0.0),
            )
        )
        if budget_ledger is not None:
            if not self.budget_policy.allow_unknown_basis and budget_ledger.has_unknown():
                # Do not allow silent zero-cost runaway when prior usage classification is unknown
                if candidate.cost_basis != "official_free":
                    return False, FailureType.BUDGET_EXCEEDED, "prior_usage_unknown_blocks_non_free_escalation"
            if self.budget_policy.max_requests is not None and budget_ledger.total_requests() + 1 > self.budget_policy.max_requests:
                return False, FailureType.BUDGET_EXCEEDED, (
                    f"max_requests_exceeded:{budget_ledger.total_requests()}+1>{self.budget_policy.max_requests}"
                )
            if self.budget_policy.max_total_tokens is not None and budget_ledger.total_tokens() >= self.budget_policy.max_total_tokens:
                return False, FailureType.BUDGET_EXCEEDED, (
                    f"max_tokens_exceeded:{budget_ledger.total_tokens()}>={self.budget_policy.max_total_tokens}"
                )
            prov = strip_variant(candidate.model_id).split("/", 1)[0]
            cap = self.budget_policy.cap_for(prov, candidate.account_window)
            if cap is not None:
                existing_bucket = budget_ledger.buckets.get(budget_ledger.key_for(prov, candidate.account_window))
                if existing_bucket and existing_bucket.unit != candidate.provider_unit:
                    raise UnitMismatchError(
                        f"Unit mismatch in policy check for {prov}:{candidate.account_window}: "
                        f"{existing_bucket.unit!r} vs {candidate.provider_unit!r}"
                    )
                cur_committed = budget_ledger.window_committed(prov, candidate.account_window)
                if cur_committed + reserve_amt > cap + 1e-9:
                    return False, FailureType.BUDGET_EXCEEDED, (
                        f"window_budget_exceeded:{prov}:{candidate.account_window}:"
                        f"spent={cur_committed:.3f}+next={reserve_amt:.3f}>cap={cap:.3f}"
                    )
        if spent_budget + float(candidate.cost_per_call_units or 0.0) > task.max_budget_units + 1e-9:
            return False, FailureType.BUDGET_EXCEEDED, (
                f"budget_exceeded:spent={spent_budget:.3f}+next={candidate.cost_per_call_units:.3f}>cap={task.max_budget_units:.3f}"
            )

        # 7. Capability-failure smart routing: avoid re-running same model or fruitless same-family provider hop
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
        status: CascadeStatus,
        failure_type: FailureType,
        reason: str,
        same_tier_has_more: bool,
        next_tier_exists: bool,
        no_progress_cross_tier_streak: int,
        max_no_progress_cross_tier: int = 3,
    ) -> TransitionDecision:
        if status == CascadeStatus.PASS and failure_type == FailureType.NONE:
            return TransitionDecision(action="STOP", terminal_status=CascadeStatus.PASS, reason="verified_pass")
        if status == CascadeStatus.PASS and failure_type != FailureType.NONE:
            return TransitionDecision(
                action="STOP",
                terminal_status=CascadeStatus.FAILED,
                failure_type=FailureType.VERIFIER_ERROR,
                reason=f"inconsistent_pass_with_failure:{failure_type.value}",
            )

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

        if failure_type in (FailureType.RATE_LIMIT, FailureType.MODEL_ERROR) or status == CascadeStatus.RETRYABLE:
            if same_tier_has_more:
                return TransitionDecision(action="SAME_TIER_NEXT", failure_type=failure_type, reason=reason)
            if next_tier_exists:
                return TransitionDecision(action="ESCALATE_NEXT", failure_type=failure_type, reason=reason)
            return TransitionDecision(action="STOP", terminal_status=CascadeStatus.FAILED, failure_type=failure_type, reason=reason)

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
