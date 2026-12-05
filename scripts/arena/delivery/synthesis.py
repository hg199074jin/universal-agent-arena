"""Delivery synthesis: only decided claims, consistent MD/JSON, blind preview.

Winner/fusion strategies may only carry claims with a recorded Decision;
rejected claims never revive; newly appearing claims are re-verified or
marked unresolved. The blind preview is an anonymous projection — operator
identity is visible to the operator only; ``blind_compromised`` records the
fact ``not_strictly_blind`` without blocking delivery from the anonymous
projection (delivery is refused only when no anonymous projection is
possible).

10-core-contracts §5: the delivery is NOT a review log. Its body carries the
real business content — statement, amount, period, subject, evidence anchors
with their locators — read from the REVIEWED ClaimSnapshot, never from a
re-globbed ``workers/`` directory and never only the operator's reason.
``decision.reason`` is the review note; it never replaces the statement.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .version import RunContext, create_delivery_version

#: How much of an anchor's grounded excerpt the report body quotes.
EVIDENCE_EXCERPT_CHARS = 120


def _sha256(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _decided_claims(context: RunContext) -> dict[str, dict]:
    decided: dict[str, dict] = {}
    for decision in context.load_decisions():
        decided[decision["claim_id"]] = decision
    return decided


def _reviewed_snapshot(run_dir: Path) -> dict | None:
    """The reviewed claim set: V2 when a correction happened, else V1.

    Read through ``load_snapshot`` so the content hash is PROVEN against the
    file (a tampered snapshot raises rather than being delivered).

    A run whose strategy never ran a review stage (direct/race/hybrid) has no
    snapshot yet, but it does have FROZEN candidates. Delivery materialises V1
    with the same deterministic normalizer the review uses — that is not a
    fabricated claim set, it is the same hash-bound document, built on demand.
    ``snapshot_source`` records which of the two happened.
    """
    from ..review.claims import ClaimSnapshotError, latest_snapshot, snapshot_v1
    from ..review.rubric import build_rubric

    existing = latest_snapshot(run_dir)
    if existing is not None:
        existing = dict(existing)
        existing.setdefault("snapshot_source", "review")
        return existing
    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text())
    except (OSError, ValueError, RecursionError):
        manifest = {}
    if not isinstance(manifest, dict):
        manifest = {}
    try:
        materialised = snapshot_v1(
            run_dir, rubric=build_rubric(str(manifest.get("workspace_type") or "Document"))
        )
    except ClaimSnapshotError:
        return None
    materialised = dict(materialised)
    materialised["snapshot_source"] = "materialised_for_delivery"
    return materialised


def _claim_content(claim: dict) -> dict[str, Any]:
    """The business content a delivery row must carry (10 §5).

    Every field comes from the reviewed snapshot; nothing is re-derived from
    worker output or from the decision text.
    """
    refs = []
    for ref in claim.get("evidence_refs") or []:
        if not isinstance(ref, dict):
            continue
        refs.append(
            {
                "anchor_id": ref.get("anchor_id"),
                "file_id": ref.get("file_id"),
                "relative_path": ref.get("relative_path") or (ref.get("locator_payload") or {}).get("path"),
                "locator_type": ref.get("locator_type"),
                "locator": ref.get("locator_payload"),
                "excerpt": ref.get("excerpt_or_value"),
                "content_hash": ref.get("content_hash"),
                "check_id": ref.get("check_id"),
                "check_status": ref.get("check_status"),
            }
        )
    return {
        "statement": claim.get("statement"),
        "subject": claim.get("subject"),
        "period": claim.get("period"),
        "amount": claim.get("amount_decimal"),
        "amount_decimal": claim.get("amount_decimal"),
        "currency": claim.get("currency"),
        "unit": claim.get("currency"),
        "kind": claim.get("kind"),
        "severity": claim.get("severity"),
        "evidence_refs": refs,
        "check_ids": list(claim.get("check_ids") or []),
        "limitations": list(claim.get("limitations") or []),
        "recommendation": claim.get("recommendation"),
        "claim_status": claim.get("status"),
        "public_slot": claim.get("public_slot"),
    }


def _claim_markdown(claim: dict) -> list[str]:
    """One delivered claim as the report body (facts first, note last)."""
    lines = [f"### {claim['claim_id']} — {claim.get('statement') or '(no statement)'}"]
    facts = []
    if claim.get("amount"):
        facts.append(f"金额 {claim['amount']}{(' ' + claim['currency']) if claim.get('currency') else ''}")
    if claim.get("period"):
        facts.append(f"期间 {claim['period']}")
    if claim.get("subject"):
        facts.append(f"对象 {claim['subject']}")
    if facts:
        lines.append("- " + "；".join(facts))
    if claim.get("evidence_refs"):
        anchors = []
        for ref in claim["evidence_refs"]:
            locator = ref.get("locator")
            where = json.dumps(locator, ensure_ascii=False, sort_keys=True) if locator else (ref.get("relative_path") or "")
            piece = f"{ref.get('anchor_id')}（{where}）" if where else str(ref.get("anchor_id"))
            excerpt = str(ref.get("excerpt") or "").strip()
            if excerpt:
                # The grounded source text, not just an anchor id: a reader must
                # be able to see WHICH payment row or clause the claim rests on
                # (10 §5 "证据及定位"), and it is what makes the report auditable
                # without the anchor dictionary.
                piece += f"「{excerpt[:EVIDENCE_EXCERPT_CHARS]}」"
            anchors.append(piece)
        lines.append("- 证据: " + "、".join(anchors))
    if claim.get("limitations"):
        lines.append("- 限制: " + "；".join(str(item) for item in claim["limitations"]))
    recommendation = claim.get("recommendation")
    if isinstance(recommendation, str) and recommendation.strip() and recommendation.strip().lower() not in {"none", "n/a", "null"}:
        lines.append(f"- 建议: {recommendation.strip()}")
    decision = claim.get("decision") or {}
    if decision.get("reason"):
        lines.append(f"- 复核理由（操作员 {decision.get('decision_id')}）: {decision['reason']}")
    return lines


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
    snapshot = _reviewed_snapshot(run_dir)
    snapshot_claims = {
        claim["claim_id"]: claim for claim in (snapshot or {}).get("claims") or []
        if isinstance(claim, dict) and claim.get("claim_id")
    }
    # A claim the reviewed snapshot marks withdrawn was retracted by the review:
    # it can never re-enter the body as a fact, even if an operator accepted it
    # earlier (the operator sees the retraction in the review log instead).
    withdrawn = {
        claim_id for claim_id, claim in snapshot_claims.items()
        if claim.get("status") == "withdrawn"
    }
    # Gap detection reads the REVIEWED claim set — never a workers/ glob.
    undecided = set(snapshot_claims) - set(decided)

    claims_md: list[str] = []
    claims_json: list[dict[str, Any]] = []
    review_log: list[dict[str, Any]] = []
    for claim_id, decision in sorted(decided.items()):
        source = snapshot_claims.get(claim_id)
        if claim_id in withdrawn:
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "withdrawn_by_review",
                    "decision": decision,
                    "note": "the review retracted this claim; it is excluded from the report body",
                }
            )
            claims_md.append(
                f"- **{claim_id}**: 已由复核撤回，未进入正文（操作员决定 {decision.get('decision_id')}）"
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "withdrawn",
                    "statement": (source or {}).get("statement"),
                    "decision": decision,
                }
            )
            continue
        if decision["decision_type"] == "reject":
            review_log.append({"claim_id": claim_id, "status": "excluded", "decision": decision})
            claims_md.append(f"- **{claim_id}**: excluded — {decision['reason']}")
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "excluded",
                    "statement": (source or {}).get("statement"),
                    "decision": decision,
                }
            )
            continue
        if source is None:
            # A decision without a reviewed claim cannot be delivered as a fact:
            # there is no verified content behind it.
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": "no reviewed claim with this id exists in the claim snapshot",
                }
            )
            claims_json.append(
                {"claim_id": claim_id, "status": "unresolved", "decision": decision}
            )
            continue
        content = _claim_content(source)
        content["claim_id"] = claim_id
        content["status"] = "included"
        content["decision"] = decision
        content["strategy_basis"] = delivery_strategy
        claims_json.append(content)
        claims_md.extend(_claim_markdown(content))
        review_log.append({"claim_id": claim_id, "status": "included", "decision": decision})

    for claim_id in sorted(undecided):
        source = snapshot_claims.get(claim_id) or {}
        if source.get("status") == "withdrawn":
            continue  # retracted by the review: not an undecided delivery item
        claims_md.append(
            f"- **{claim_id}**: unresolved — no operator decision yet; re-verification required"
        )
        claims_json.append(
            {
                "claim_id": claim_id,
                "status": "unresolved",
                "statement": source.get("statement"),
                "decision": None,
            }
        )
        review_log.append(
            {"claim_id": claim_id, "status": "unresolved", "note": "no operator decision recorded"}
        )

    blind = _anonymous_projection(run_dir)
    if blind is None:
        raise RuntimeError("delivery refused: no anonymous projection is possible (blind state compromised)")

    doc = {
        "delivery_id": delivery_id,
        "strategy": delivery_strategy,
        "snapshot_sha256": (snapshot or {}).get("snapshot_sha256"),
        "snapshot_id": (snapshot or {}).get("snapshot_id"),
        "snapshot_version": (snapshot or {}).get("version"),
        "claims": claims_json,
        # 10 §5: the REPORT BODY is the accepted, evidenced claim set. Rejected,
        # withdrawn and still-undecided records are a REVIEW LOG, not facts. The
        # split is materialised here, in the one document model every renderer
        # reads, so no format can reintroduce a retracted statement into the body
        # (the Office exports used to iterate ``claims`` and did exactly that).
        "body_claims": [
            claim for claim in claims_json if claim.get("status") == "included"
        ],
        "review_log": review_log,
        "blind_compromised": _blind_compromised(run_dir),
        "anonymous_projection": True,
        "unresolved_claims": sorted(undecided - withdrawn),
    }
    md = [
        f"# Delivery {delivery_id} ({delivery_strategy})",
        "",
        f"Reviewed claim snapshot: {(snapshot or {}).get('snapshot_id') or 'none'}"
        f" (sha256 {(snapshot or {}).get('snapshot_sha256') or 'none'})",
        "",
        "## Claims",
        *claims_md,
        "",
        "## Review log",
        *[
            f"- {entry['claim_id']}: {entry['status']}"
            + (f" ({entry['note']})" if entry.get("note") else "")
            for entry in review_log
        ],
        "",
        "## Preview scope",
        "- Anonymous projection: candidate identities are sealed; operator identity is operator-visible only.",
        f"- unresolved (re-verification required): {', '.join(sorted(undecided - withdrawn)) or 'none'}",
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
