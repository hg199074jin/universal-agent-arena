"""BB01: L3 support and L4 sufficiency checks — evidence-faithful, never votes.

SupportCheck / SufficiencyCheck entities mirror the Check contract
(schemas/check.schema.json: layer L3/L4, status in the frozen 4-value enum,
semantics carried in support_status / sufficiency_status / claim_kind).
Inferences can never masquerade as facts; contradictions and missing coverage
keep a claim contested rather than resolved.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .checks import (
    CHECK_RULE_VERSION,
    STATUS_REJECTED,
    STATUS_UNSUPPORTED,
    STATUS_UNRESOLVED,
    STATUS_VERIFIED,
    _canonical,
    _check,
    _check_id,
    _inputs_hash,
)

CLAIMS_RULE_VERSION = "arena.evidence.claims/1.0"

SUPPORT_RANK = {"supported": 3, "partial": 2, "unresolved": 1, "contradicted": 0}
_INFERENCE_MARKERS = ("infer", "implies", "likely", "suggests", "probably", "appears to be")


def _reads_as_inference(statement: str) -> bool:
    lowered = (statement or "").lower()
    return any(marker in lowered for marker in _INFERENCE_MARKERS)
SUFFICIENCY = {"sufficient", "insufficient", "disputed"}


def check_support(
    claim: dict,
    *,
    anchors: dict[str, Any],
    evidence_ok: bool,
    anchors_resolved: bool = True,
) -> dict:
    """L3 support check. `evidence_ok` comes from the caller's deterministic
    resolution of every cited anchor (exact match only)."""
    claim_id = claim.get("claim_id", "?")
    kind = claim.get("kind", "fact")
    evidence = claim.get("evidence") or []
    counter = claim.get("counter") or claim.get("counter_evidence") or []
    statement = claim.get("statement", "")

    resolved_evidence = [a for a in evidence if str(a) in anchors]
    resolved_counter = [a for a in counter if str(a) in anchors]
    if evidence_ok and not anchors_resolved:
        status, support, reason = STATUS_UNSUPPORTED, "unresolved", "anchors do not resolve"
    elif not evidence:
        status, support, reason = STATUS_UNSUPPORTED, "unresolved", "claim cites no evidence"
    elif not evidence_ok:
        status, support, reason = STATUS_UNRESOLVED, "unresolved", "cited anchors unresolved"
    elif resolved_counter:
        status, support, reason = STATUS_VERIFIED, "contradicted", "counter-evidence resolves against the claim"
    elif not resolved_evidence:
        status, support, reason = STATUS_UNRESOLVED, "unresolved", "no cited anchor resolves"
    elif kind == "inference":
        # An inference leaning on fact-level evidence can at most be partial;
        # it never masquerades as a supported fact.
        status, support, reason = STATUS_VERIFIED, "partial", "inference over fact-level evidence: partial at most"
    elif _reads_as_inference(statement) and kind == "fact":
        # Deterministic honesty guard: a statement that reads as an inference
        # but is labelled "fact" is rejected, never silently supported.
        status, support, reason = STATUS_VERIFIED, "contradicted", "claim labelled as fact but reads as an inference"
    else:
        status, support, reason = STATUS_VERIFIED, "supported", "evidence resolves and no counter-evidence"

    check = _check(
        claim_id=claim_id,
        layer="L3",
        status=status,
        inputs={
            "claim_kind": kind,
            "statement": statement,
            "evidence_ids": list(evidence),
            "counter_ids": list(counter),
            "resolved_evidence": resolved_evidence,
            "resolved_counter": resolved_counter,
        },
        expected="claim supported by resolved evidence without counter-evidence",
        actual=support,
        reason=reason,
        rule_version=CLAIMS_RULE_VERSION,
    )
    check["support_status"] = support
    check["claim_kind"] = kind
    check["support_status_rank"] = SUPPORT_RANK.get(support, 0)
    check["evidence_refs"] = resolved_evidence
    return check


def check_sufficiency(
    claim: dict,
    *,
    anchors: dict[str, Any],
    coverage_ok: bool = True,
) -> dict:
    """L4 sufficiency check — coverage, counter-evidence, and materiality."""
    claim_id = claim.get("claim_id", "?")
    kind = claim.get("kind", "fact")
    evidence = claim.get("evidence") or []
    counter = claim.get("counter") or claim.get("counter_evidence") or []

    resolved_evidence = [a for a in evidence if str(a) in anchors]
    resolved_counter = [a for a in counter if str(a) in anchors]
    if not evidence:
        status, sufficiency, reason = STATUS_UNSUPPORTED, "insufficient", "claim cites no evidence"
    elif not resolved_evidence:
        status, sufficiency, reason = STATUS_UNRESOLVED, "disputed", "cited anchors unresolved"
    elif kind == "inference" and not counter:
        status, sufficiency, reason = STATUS_VERIFIED, "insufficient", "inference lacks independent corroboration"
    elif not coverage_ok:
        status, sufficiency, reason = STATUS_UNRESOLVED, "disputed", "coverage is incomplete for this claim"
    elif resolved_counter:
        status, sufficiency, reason = STATUS_VERIFIED, "disputed", "counter-evidence disputed"
    else:
        status, sufficiency, reason = STATUS_VERIFIED, "sufficient", "evidence covers the claim without dispute"

    check = _check(
        claim_id=claim_id,
        layer="L4",
        status=status,
        inputs={
            "claim_kind": kind,
            "evidence_ids": list(evidence),
            "counter_ids": list(counter),
            "resolved_evidence": resolved_evidence,
        },
        expected="claim sufficiently evidenced and not disputed",
        actual=sufficiency,
        reason=reason,
        rule_version=CLAIMS_RULE_VERSION,
    )
    check["sufficiency_status"] = sufficiency
    check["claim_kind"] = kind
    # L4 carries the cited refs exactly like L3 so the review projection can
    # surface them (anchor ids only — never excerpt text).
    check["evidence_refs"] = resolved_evidence
    return check
