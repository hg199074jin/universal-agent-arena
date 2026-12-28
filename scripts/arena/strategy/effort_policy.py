"""Pure policy for one explicitly authorized effort downgrade.

The policy never launches a worker or changes configuration. It only decides
whether a failed high-effort attempt may be retried at the next supported lower
effort. Callers must create a new attempt and enforce the budget separately.
"""
from __future__ import annotations

from typing import Any


EFFORT_ORDER = ("low", "medium", "high", "xhigh")
DEFAULT_SUPPORTED_EFFORTS = ("low", "medium", "high")
GLM54_SUPPORTED_EFFORTS = ("low", "high")
REASONING_FAILURE_REASONS = frozenset({
    "reasoning_timeout",
    "reasoning_token_cap",
    "reasoning_budget_cap",
})


def _normalized_model(model: str) -> str:
    return model.strip().lower().replace("_", "-")


def supported_efforts(model: str) -> tuple[str, ...]:
    """Return the fixed capability ladder for ``model``.

    GLM 5.4 exposes only low and high. It must never acquire a synthetic medium
    tier merely because the generic ladder contains one.
    """
    normalized = _normalized_model(model)
    from arena.runtime.model_evidence import supported_efforts as declared_efforts

    return declared_efforts(model) or ()


def _has_evidence(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return bool(value)
    return False


def _refused(reason: str, detail: str) -> dict[str, Any]:
    return {"status": "refused", "reason": reason, "detail": detail}


def plan_effort_downgrade(
    model: str,
    current_effort: str,
    failure_reason: str,
    failure_evidence: Any,
    prior_downgrades: int,
    authorized: bool,
    budget_ok: bool,
) -> dict[str, Any]:
    """Plan at most one high-to-next-supported effort downgrade.

    ``authorized=True`` represents explicit authorization for the business-only
    downgrade mode. A bare timeout is insufficient: ``failure_reason`` must be
    a reasoning-specific code and ``failure_evidence`` must be non-empty.
    """
    if not isinstance(model, str) or not model.strip():
        return _refused("invalid_model", "model must be a non-empty string")
    if current_effort != "high":
        return _refused("not_high_effort", "only a high-effort attempt may be downgraded")
    if authorized is not True:
        return _refused("not_authorized", "business downgrade mode requires explicit authorization")
    if failure_reason not in REASONING_FAILURE_REASONS:
        return _refused("unsupported_reason", "failure is not an allowed reasoning-specific reason")
    if not _has_evidence(failure_evidence):
        return _refused("missing_evidence", "reasoning-specific failure evidence is required")
    if type(prior_downgrades) is not int or prior_downgrades != 0:
        return _refused("already_downgraded", "at most one automatic downgrade is allowed per worker")
    if budget_ok is not True:
        return _refused("budget_not_ok", "downgrade retry requires remaining authorized budget")

    ladder = supported_efforts(model)
    if not ladder:
        return _refused("unknown_capability", "model effort capabilities are not declared")
    if current_effort not in ladder:
        return _refused("unsupported_effort", "current effort is not supported by this model")
    current_index = ladder.index(current_effort)
    if current_index == 0:
        return _refused("no_lower_supported_effort", "model has no lower supported effort")

    next_effort = ladder[current_index - 1]
    return {
        "status": "planned",
        "model": model,
        "from_effort": current_effort,
        "to_effort": next_effort,
        "supported_efforts": list(ladder),
        "reason": failure_reason,
        "evidence": failure_evidence,
        "prior_downgrades": prior_downgrades,
    }
