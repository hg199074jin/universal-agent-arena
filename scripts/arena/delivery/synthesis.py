"""Delivery synthesis: only decided claims, consistent MD/JSON, blind preview.

Winner/fusion strategies may only carry claims with a recorded Decision;
rejected claims never revive; newly appearing claims are re-verified or
marked unresolved. The blind preview is an anonymous projection — operator
identity is visible to the operator only; ``blind_compromised`` records the
fact ``not_strictly_blind`` without blocking delivery from the anonymous
projection (delivery is refused only when no anonymous projection is
possible).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .version import RunContext, create_delivery_version


def _sha256(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _decided_claims(context: RunContext) -> dict[str, dict]:
    decided: dict[str, dict] = {}
    for decision in context.load_decisions():
        decided[decision["claim_id"]] = decision
    return decided


def _candidate_claims(run_dir: Path) -> set[str]:
    """Claim ids referenced by frozen worker results (for gap detection)."""
    claims: set[str] = set()
    workers = run_dir / "workers"
    if not workers.exists():
        return claims
    for result_path in sorted(workers.glob("*/result.json")):
        try:
            payload = json.loads(result_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for finding in payload.get("findings") or []:
            if isinstance(finding, dict) and finding.get("claim_id"):
                claims.add(str(finding["claim_id"]))
    return claims


def build_delivery(
    context: RunContext,
    *,
    delivery_id: str,
    delivery_strategy: str = "winner",
    expected_version: int | None = None,
) -> dict[str, Any]:
    run_dir = context.run_dir
    from .version import validate_delivery_id

    validate_delivery_id(delivery_id)
    decided = _decided_claims(context)
    candidate_claims = _candidate_claims(run_dir)
    new_undecided = candidate_claims - set(decided)

    claims_md: list[str] = []
    claims_json: list[dict[str, Any]] = []
    for claim_id, decision in sorted(decided.items()):
        action = {
            "accept": "included",
            "amend": "included with amendment",
            "override": "included by override",
            "reject": "excluded — operator rejected this claim",
        }[decision["decision_type"]]
        if decision["decision_type"] == "reject":
            claims_md.append(f"- **{claim_id}**: excluded — {decision['reason']}")
            claims_json.append({"claim_id": claim_id, "status": "excluded", "decision": decision})
            continue
        claims_md.append(f"- **{claim_id}**: {action} — {decision['reason']}")
        claims_json.append({"claim_id": claim_id, "status": "included", "decision": decision})

    for claim_id in sorted(new_undecided):
        claims_md.append(f"- **{claim_id}**: unresolved — no operator decision yet; re-verification required")
        claims_json.append({"claim_id": claim_id, "status": "unresolved", "decision": None})

    blind = _anonymous_projection(run_dir)
    if blind is None:
        raise RuntimeError("delivery refused: no anonymous projection is possible (blind state compromised)")

    doc = {
        "delivery_id": delivery_id,
        "strategy": delivery_strategy,
        "claims": claims_json,
        "blind_compromised": _blind_compromised(run_dir),
        "anonymous_projection": True,
        "unresolved_claims": sorted(new_undecided),
    }
    md = [
        f"# Delivery {delivery_id} ({delivery_strategy})",
        "",
        "## Claims",
        *claims_md,
        "",
        "## Preview scope",
        "- Anonymous projection: candidate identities are sealed; operator identity is operator-visible only.",
        f"- unresolved (re-verification required): {', '.join(sorted(new_undecided)) or 'none'}",
    ]
    md_text = "\n".join(md) + "\n"
    record = create_delivery_version(
        context,
        delivery_id=delivery_id,
        strategy=delivery_strategy,
        expected_version=expected_version,
    )
    version = record["version"]
    delivery_dir = context.deliveries_dir / delivery_id
    delivery_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    md_path = delivery_dir / f"v{version}.md"
    json_path = delivery_dir / f"v{version}.json"
    md_path.write_text(md_text)
    doc["version"] = version
    doc["delivery_md_sha256"] = _sha256(md_text)
    json_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    from .validation import validate_delivery

    validation = validate_delivery(context, doc)
    doc["validation"] = validation
    json_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    if not validation["valid"]:
        raise RuntimeError(f"delivery validation failed: {validation['problems']}")
    context.append_event(
        "DELIVERY_VALIDATED",
        {
            "delivery_id": delivery_id,
            "version": version,
            "valid": validation["valid"],
            "unresolved": validation["unresolved"],
        },
        key=f"delivery-validated:{delivery_id}:{version}",
    )
    return doc


def _blind_compromised(run_dir: Path) -> bool:
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        return False
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return bool(manifest.get("blind_compromised"))


def _anonymous_projection(run_dir: Path) -> dict | None:
    """Return the anonymous verdict projection, or None when impossible."""
    verdict = run_dir / "judge" / "verdict.md"
    scorecard = run_dir / "judge" / "scorecard.json"
    if not verdict.exists() or not scorecard.exists():
        return None
    try:
        payload = json.loads(scorecard.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    anonymous = {
        "slot": payload.get("winner_slot") or payload.get("winner"),
        "scores": {key: value for key, value in payload.items() if key not in {"winner", "winner_slot"}},
    }
    return anonymous
