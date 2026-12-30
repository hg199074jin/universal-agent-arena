from __future__ import annotations

from typing import Any

# Explicit, evidence-backed capability declarations. Unknown models stay unknown;
# callers must not infer support from the requested value.
MODEL_EFFORTS: dict[str, tuple[str, ...]] = {
    "zhipu/glm-5.4": ("low", "high"),
    "stepfun/step-5": ("low", "medium", "high"),
}


def normalize_model(model: str | None) -> str | None:
    if not model:
        return None
    # CR-030: surrounding whitespace made an otherwise exact model name miss
    # its capability declaration.
    lowered = model.strip().lower().replace("_", "-")
    return lowered[7:] if lowered.startswith("magpie/") else lowered


def models_match(requested: str | None, observed: str | None) -> bool:
    left = normalize_model(requested)
    right = normalize_model(observed)
    if not left or not right:
        return False
    if left == right:
        return True
    if "/" not in left or "/" not in right:
        return left.rsplit("/", 1)[-1] == right.rsplit("/", 1)[-1]
    return False


def supported_efforts(model: str | None) -> tuple[str, ...] | None:
    return MODEL_EFFORTS.get(normalize_model(model) or "")


def next_supported_effort(model: str | None, current: str | None) -> str | None:
    efforts = supported_efforts(model)
    if not efforts or current not in efforts:
        return None
    index = efforts.index(current)
    return efforts[index + 1] if index + 1 < len(efforts) else None


def verify_model_evidence(
    requested: dict[str, Any],
    observed: dict[str, Any],
    *,
    downgraded: bool = False,
) -> dict[str, Any]:
    requested_model = normalize_model(requested.get("model"))
    requested_effort = requested.get("effort")
    observed_model = normalize_model(observed.get("model"))
    observed_effort = observed.get("effort")
    if not observed_model or not observed_effort:
        status = "unknown"
        reasons = []
        if not observed_model:
            reasons.append("observed_model_unknown")
        if not observed_effort:
            reasons.append("observed_effort_unknown")
    elif not models_match(requested_model, observed_model) or observed_effort != requested_effort:
        status = "mismatch"
        reasons = ["observed_model_mismatch"] if not models_match(requested_model, observed_model) else []
        if observed_effort != requested_effort:
            reasons.append("observed_effort_mismatch")
    else:
        status = "verified"
        reasons = []
    return {
        "status": status,
        "reasons": reasons,
        "strict_rank_eligible": status == "verified" and not downgraded,
        "business_usable": status == "verified",
        "downgraded": downgraded,
    }
