"""Delivery synthesis: verified claims, consistent MD/JSON, blind preview.

Winner keeps the winning slot; Document fusion also admits reviewed claims
whose frozen L3/L4 record is supported and sufficient, without inventing an
operator Decision. Rejected claims never revive; newly appearing claims are
re-verified or marked unresolved. The blind preview is an anonymous projection — operator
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


def _apply_legacy_ids(
    decided: dict[str, dict], snapshot_claims: dict[str, dict]
) -> dict[str, dict]:
    """Map decisions recorded against a LEGACY claim id onto the canonical id.

    10 §4 keeps the legacy ``claim_id`` as a compatibility mapping
    (``legacy_claim_id`` on the snapshot row). Since F17 the canonical id is
    always ``<slot>:<finding_id>``, so an operator who decided on ``C1`` — the
    id they saw in a single-candidate run — would otherwise have their decision
    silently detached from the claim it is about.

    The mapping is applied only when it is UNAMBIGUOUS: exactly one reviewed
    claim carries that legacy id. Two candidates reusing ``C1`` is precisely
    the ambiguity F17 exists for, and 11 §1 forbids guessing there — those
    decisions stay unmatched (the delivery reports them as unresolved) rather
    than being attached to a claim the operator may never have seen.
    """
    by_legacy: dict[str, list[str]] = {}
    for claim_id, claim in snapshot_claims.items():
        legacy = claim.get("legacy_claim_id")
        if isinstance(legacy, str) and legacy:
            by_legacy.setdefault(legacy, []).append(claim_id)
    resolved: dict[str, dict] = {}
    # Exact canonical ids are resolved first. When a legacy mapping targets the
    # same claim, the later authoritative timestamp wins; a same-timestamp reject
    # fails closed over an accept.
    for claim_id, decision in decided.items():
        if claim_id in snapshot_claims:
            resolved[claim_id] = decision
    for claim_id, decision in decided.items():
        if claim_id in snapshot_claims:
            continue
        candidates = by_legacy.get(claim_id, [])
        if len(candidates) == 1:
            canonical = candidates[0]
            existing = resolved.get(canonical)
            decision_time = str(decision.get("timestamp") or "")
            existing_time = str((existing or {}).get("timestamp") or "")
            same_time_reject = (
                decision_time == existing_time
                and decision.get("decision_type") == "reject"
                and (existing or {}).get("decision_type") != "reject"
            )
            if existing is None or decision_time > existing_time or same_time_reject:
                resolved[canonical] = decision
        elif len(candidates) != 1:
            resolved[claim_id] = decision  # ambiguous or unknown: reported as-is
    return resolved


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
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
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


def _workspace_type(run_dir: Path) -> str:
    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return "Document"
    if not isinstance(manifest, dict):
        return "Document"
    return str(manifest.get("workspace_type") or "Document")


def default_delivery_strategy(run_dir: Path) -> str:
    """Explicit strategy wins; discovery work opts into fusion, else winner."""
    if _workspace_type(run_dir) == "Build":
        return "winner"
    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    explicit = manifest.get("delivery_strategy") if isinstance(manifest, dict) else None
    if explicit in {"winner", "fusion"}:
        return explicit
    pack = manifest.get("pack") if isinstance(manifest, dict) else None
    pack_strategy = pack.get("delivery_strategy") if isinstance(pack, dict) else None
    if pack_strategy in {"winner", "fusion"}:
        return pack_strategy
    return "winner"


def resolve_delivery_strategy(run_dir: Path, requested: str | None = None) -> str:
    """Single delivery-strategy gate shared by config, packs, CLI and Web."""
    if requested is not None and requested not in {"winner", "fusion"}:
        raise ValueError("delivery_strategy must be winner or fusion")
    if _workspace_type(run_dir) == "Build":
        if requested == "fusion":
            raise ValueError("Build delivery always uses winner; fusion is not allowed")
        return "winner"
    if requested is not None:
        return requested
    return default_delivery_strategy(run_dir)


def _claim_provenance(run_dir: Path, claim: dict, support: dict | None = None) -> dict[str, Any]:
    """Source and verification metadata without extending the delivery schema."""
    from ..review.support import SupportError, load_support

    snapshot_hash = ""
    try:
        from ..review.claims import latest_snapshot

        snapshot = latest_snapshot(run_dir)
        snapshot_hash = str((snapshot or {}).get("snapshot_sha256") or "")
    except Exception:
        snapshot_hash = ""
    if support is None:
        try:
            support = load_support(run_dir, str(claim.get("claim_id") or ""), snapshot_hash)
        except SupportError:
            support = None
    slot = claim.get("public_slot")
    attempt_id = claim.get("source_attempt_id")
    support = support or {}
    attempt_ref = None
    if attempt_id:
        attempt_ref = "attempt-" + hashlib.sha256(str(attempt_id).encode("utf-8")).hexdigest()[:12]
    return {
        "public_slot": slot,
        "worker": None,
        "source_finding_id": claim.get("source_finding_id"),
        "attempt_ref": attempt_ref,
        "snapshot_sha256": snapshot_hash,
        "support_status": support.get("support_status"),
        "sufficiency_status": support.get("sufficiency_status"),
        "support_hash": support.get("support_hash"),
        "evaluator_source": support.get("evaluator_source"),
        "counter_evidence": list(claim.get("counter_evidence") or []),
        "rejected_refs": list(claim.get("rejected_refs") or []),
        "unresolved_refs": list(claim.get("unresolved_refs") or []),
    }


def _provenance_limitations(provenance: dict[str, Any] | None) -> list[str]:
    if not provenance:
        return []
    lines = []
    source = "、".join(
        str(value) for value in (
            provenance.get("public_slot"),
            provenance.get("source_finding_id"),
            provenance.get("attempt_ref"),
        ) if value
    )
    if source:
        lines.append(f"来源: {source}")
    verification = "、".join(
        str(value) for value in (
            provenance.get("support_status"),
            provenance.get("sufficiency_status"),
            provenance.get("evaluator_source"),
            provenance.get("support_hash"),
        ) if value
    )
    if verification:
        lines.append(f"核验: {verification}")
    if provenance.get("counter_evidence"):
        lines.append("反证: " + "、".join(str(item) for item in provenance["counter_evidence"]))
    return lines


def _claim_content(claim: dict, provenance: dict[str, Any] | None = None) -> dict[str, Any]:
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
    limitations = list(claim.get("limitations") or [])
    limitations.extend(_provenance_limitations(provenance))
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
        "limitations": limitations,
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
    if claim.get("corroborated_by"):
        # Fusion only: the same claim was independently reached by these slots
        # and merged into this row (10 §5 去重归组). The corroboration is a real
        # property of the reviewed set, not a vote count.
        lines.append(
            "- 其他候选的相同主张（已合并，不重复列示）: "
            + "、".join(str(slot) for slot in claim["corroborated_by"])
        )
    recommendation = claim.get("recommendation")
    if isinstance(recommendation, str) and recommendation.strip() and recommendation.strip().lower() not in {"none", "n/a", "null"}:
        lines.append(f"- 建议: {recommendation.strip()}")
    decision = claim.get("decision") or {}
    if decision.get("reason"):
        lines.append(f"- 复核理由（操作员 {decision.get('decision_id')}）: {decision['reason']}")
    return lines


def assemble_delivery(
    context: RunContext,
    *,
    delivery_id: str,
    delivery_strategy: str | None = None,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Assemble the document + markdown + validation WITHOUT allocating a version."""
    run_dir = context.run_dir
    from .version import validate_delivery_id

    validate_delivery_id(delivery_id)
    delivery_strategy = resolve_delivery_strategy(run_dir, delivery_strategy)
    decided = _decided_claims(context)
    snapshot = _reviewed_snapshot(run_dir)
    snapshot_claims = {
        claim["claim_id"]: claim for claim in (snapshot or {}).get("claims") or []
        if isinstance(claim, dict) and claim.get("claim_id")
    }
    # A decision may be recorded against the legacy id the operator actually
    # saw; map it onto the canonical id when that mapping is unambiguous.
    decided = _apply_legacy_ids(decided, snapshot_claims)
    # A claim the reviewed snapshot marks withdrawn was retracted by the review:
    # it can never re-enter the body as a fact, even if an operator accepted it
    # earlier (the operator sees the retraction in the review log instead).
    withdrawn = {
        claim_id for claim_id, claim in snapshot_claims.items()
        if claim.get("status") == "withdrawn"
    }
    # F8: a claim a chief verdict REJECTED is retired too ("拒绝项不得复活").
    # The verdict is read from the arbitration records bound to THIS snapshot,
    # so an earlier verdict cannot silently retire a claim set it never saw.
    from ..review.arbitration import rejected_claim_ids

    retired_by_chief = rejected_claim_ids(
        run_dir, snapshot_sha256=(snapshot or {}).get("snapshot_sha256")
    )
    withdrawn = withdrawn | (retired_by_chief & set(snapshot_claims))
    # Gap detection reads the REVIEWED claim set — never a workers/ glob.
    undecided = set(snapshot_claims) - set(decided)
    unresolved_from_decisions: set[str] = set()

    claims_md: list[str] = []
    claims_json: list[dict[str, Any]] = []
    review_log: list[dict[str, Any]] = []
    for claim_id, decision in sorted(decided.items()):
        source = snapshot_claims.get(claim_id)
        if claim_id in withdrawn:
            by_chief = claim_id in retired_by_chief
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "rejected_by_chief" if by_chief else "withdrawn_by_review",
                    "decision": decision,
                    "note": (
                        "a chief verdict rejected this claim; it is excluded from the report body"
                        if by_chief else
                        "the review retracted this claim; it is excluded from the report body"
                    ),
                }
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
            unresolved_from_decisions.add(claim_id)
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
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    # The row must still declare the statement field: a delivery
                    # row without it is unreadable ("what was this about?"), and
                    # null is the honest value when no reviewed claim exists.
                    "statement": None,
                    "decision": decision,
                }
            )
            continue
        # F13: a decision made against a DIFFERENT claim set does not approve
        # this one. The operator accepted specific content; if the review has
        # since rewritten it (a new snapshot), that acceptance must be renewed
        # rather than silently transferred to text they never saw.
        decision_snapshot = decision.get("snapshot_sha256")
        current_snapshot = (snapshot or {}).get("snapshot_sha256")
        if decision_snapshot and current_snapshot and decision_snapshot != current_snapshot:
            unresolved_from_decisions.add(claim_id)
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": (
                        "the operator decision was made against snapshot "
                        f"{decision_snapshot[:12]}…, not the reviewed snapshot "
                        f"{current_snapshot[:12]}…; re-decision is required"
                    ),
                }
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "statement": source.get("statement"),
                    "decision": decision,
                }
            )
            continue
        # RC07: L1/L2 citations are not professional support. The body admits a
        # claim only when its immutable L3/L4 record for THIS snapshot says
        # supported + sufficient. A real-but-insufficient citation, a
        # deterministic contradiction, or a missing record all demote to
        # unresolved — never into a delivered fact.
        from ..review.support import SupportError, load_support, statement_hash

        try:
            support = load_support(run_dir, claim_id, str(current_snapshot or ""))
        except SupportError as exc:
            support = None
            support_error = str(exc)
        else:
            support_error = None
        if support is None:
            unresolved_from_decisions.add(claim_id)
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": (
                        "no frozen L3/L4 support record exists for this claim and snapshot; "
                        "citation existence is not professional support"
                        + (f" ({support_error})" if support_error else "")
                    ),
                }
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "statement": source.get("statement"),
                    "decision": decision,
                }
            )
            continue
        if support.get("statement_hash") != statement_hash(str(source.get("statement") or "")):
            unresolved_from_decisions.add(claim_id)
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": "the L3/L4 record was decided on different claim text",
                }
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "statement": source.get("statement"),
                    "decision": decision,
                }
            )
            continue
        if (
            support.get("support_status") != "supported"
            or support.get("sufficiency_status") != "sufficient"
        ):
            unresolved_from_decisions.add(claim_id)
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": (
                        "L3/L4 did not accept this claim "
                        f"(support={support.get('support_status')}, "
                        f"sufficiency={support.get('sufficiency_status')}): "
                        f"{support.get('reason')}"
                    ),
                }
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "statement": source.get("statement"),
                    "decision": decision,
                }
            )
            continue
        # F16/F7: an operator ACCEPT is a decision about a verified claim; it is
        # not itself verification. A claim the review left unresolved, whose
        # every citation was rejected, or which resolved to NO evidence at all
        # cannot enter the body as a fact just because someone accepted it
        # ("引用存在≠支持"). A claim with zero verified refs used to slip past
        # this filter and then fail validate_delivery — killing the WHOLE
        # delivery (and leaving an invalid version on disk) over one claim that
        # this branch is supposed to demote.
        if (
            source.get("status") == "unresolved"
            or not source.get("evidence_refs")
            or (source.get("rejected_refs") and not source.get("evidence_refs"))
        ):
            unresolved_from_decisions.add(claim_id)
            review_log.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "decision": decision,
                    "note": "the review did not verify this claim's evidence; it is not delivered as a fact",
                }
            )
            claims_json.append(
                {
                    "claim_id": claim_id,
                    "status": "unresolved",
                    "statement": source.get("statement"),
                    "decision": decision,
                }
            )
            continue
        content = _claim_content(source, _claim_provenance(run_dir, source, support))
        content["claim_id"] = claim_id
        content["status"] = "included"
        content["decision"] = decision
        claims_json.append(content)
        review_log.append({"claim_id": claim_id, "status": "included", "decision": decision})

    # Document fusion is evidence-led: a reviewed, supported and sufficient
    # claim does not need a fabricated operator acceptance to reach the body.
    # Winner/Build keep the original decision requirement.
    if delivery_strategy == "fusion" and _workspace_type(run_dir) == "Document":
        from ..review.support import SupportError, load_support, statement_hash

        current_snapshot = str((snapshot or {}).get("snapshot_sha256") or "")
        verified_without_decision: set[str] = set()
        unresolved_decision_ids = set(decided) - set(snapshot_claims)
        for claim_id in sorted(undecided):
            source = snapshot_claims.get(claim_id)
            if not source or claim_id in withdrawn or source.get("status") != "accepted":
                continue
            if source.get("legacy_claim_id") in unresolved_decision_ids:
                continue
            try:
                support = load_support(run_dir, claim_id, current_snapshot)
            except SupportError:
                support = None
            if not support or support.get("statement_hash") != statement_hash(str(source.get("statement") or "")):
                continue
            if support.get("support_status") != "supported" or support.get("sufficiency_status") != "sufficient":
                continue
            if not source.get("evidence_refs"):
                continue
            provenance = _claim_provenance(run_dir, source, support)
            content = _claim_content(source, provenance)
            content["claim_id"] = claim_id
            content["status"] = "included"
            content["decision"] = None
            content["strategy_basis"] = "verified_fusion"
            claims_json.append(content)
            review_log.append({
                "claim_id": claim_id,
                "status": "included_verified_fusion",
                "decision": None,
                "note": "reviewed L3/L4 supported and sufficient; no operator decision was invented",
                "provenance": provenance,
            })
            verified_without_decision.add(claim_id)
        undecided -= verified_without_decision

    # F6: the strategy must actually SELECT claims, not merely label them
    # (10 §5 "不能仅改 strategy 标签"). Winner keeps only the winning slot's
    # claims; Fusion keeps every accepted claim across slots. Both are then
    # reported honestly, including when Fusion added nothing.
    strategy_report = _apply_strategy(
        delivery_strategy, claims_json, review_log, run_dir, snapshot
    )
    strategy_report["claim_provenance"] = {
        claim_id: _claim_provenance(run_dir, source)
        for claim_id, source in snapshot_claims.items()
    }
    strategy_report["scorecard"] = _scorecard_selection_report(run_dir)
    # Markdown and the document body are built from the SAME filtered set, so
    # the formats cannot diverge (10 §5 "从同源生成").
    for content in claims_json:
        if content.get("status") == "included":
            claims_md.extend(_claim_markdown(content))
        elif content.get("status") == "withdrawn":
            by_chief = content.get("claim_id") in retired_by_chief
            claims_md.append(
                f"- **{content['claim_id']}**: "
                + ("已由首席裁决驳回" if by_chief else "已由复核撤回")
                + f"，未进入正文（操作员决定 {(content.get('decision') or {}).get('decision_id')}）"
            )
        elif content.get("status") == "excluded":
            if content.get("exclusion_reason") == "strategy":
                # Not an operator rejection: the claim was verified and accepted
                # but this delivery strategy does not carry it (F6). Saying
                # "excluded — <operator reason>" here would misreport why.
                claims_md.append(
                    f"- **{content['claim_id']}**: 未进入正文（{content.get('note')}）"
                )
            else:
                claims_md.append(
                    f"- **{content['claim_id']}**: excluded — {(content.get('decision') or {}).get('reason')}"
                )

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

    # Preserve counter-evidence and source metadata for every disposition in
    # the review log. The delivery claim schema intentionally stays unchanged.
    for entry in review_log:
        source = snapshot_claims.get(entry.get("claim_id"))
        if not source:
            continue
        provenance = _claim_provenance(run_dir, source)
        entry["provenance"] = provenance
        if provenance.get("counter_evidence"):
            suffix = "反证: " + "、".join(str(item) for item in provenance["counter_evidence"])
            entry["note"] = (str(entry.get("note") or "") + "；" + suffix).strip("；")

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
        # F6: what the strategy actually selected — not just its name.
        "strategy_report": strategy_report,
        "blind_compromised": _blind_compromised(run_dir),
        "anonymous_projection": True,
        "unresolved_claims": sorted((undecided | unresolved_from_decisions) - withdrawn),
    }
    strategy_lines = [f"- 交付策略: {delivery_strategy}（选择方式 {strategy_report.get('selection')}）"]
    if strategy_report.get("winning_slot"):
        strategy_lines.append(f"- 胜出候选槽位: {strategy_report['winning_slot']}")
    if strategy_report.get("scorecard", {}).get("near_tie"):
        strategy_lines.append("- 分差较小: 分数仅用于选择代表，不作精确排名宣称")
    else:
        strategy_lines.append("- 分数仅用于选择代表，不作精确排名宣称")
    if strategy_report.get("review_correction_claims"):
        strategy_lines.append(
            "- 复核阶段新增并已验证的主张（不属于任何候选槽位，随胜出者正文交付）: "
            + "、".join(strategy_report["review_correction_claims"])
        )
    if delivery_strategy == "fusion":
        if strategy_report.get("adds_beyond_winner") is None:
            strategy_lines.append(
                "- 融合相对胜出者的额外贡献: 未冻结胜出者，无法比较（如实说明）"
            )
        elif strategy_report.get("adds_beyond_winner"):
            strategy_lines.append(
                "- 融合相对胜出者的额外贡献: "
                + "、".join(strategy_report["added_beyond_winner"])
            )
        else:
            strategy_lines.append("- 融合相对胜出者的额外贡献: 无（融合内容与胜出者相同，如实说明）")
        merged = strategy_report.get("merged_groups") or []
        if merged:
            strategy_lines.append(
                "- 跨候选去重合并: "
                + "；".join(
                    f"{group['kept']} 吸收 " + "、".join(group["merged"])
                    for group in merged
                )
            )
    if strategy_report.get("dropped"):
        strategy_lines.append(
            "- 未进入正文（非胜出候选的主张）: " + "、".join(strategy_report["dropped"])
        )
    md = [
        f"# Delivery {delivery_id} ({delivery_strategy})",
        "",
        f"Reviewed claim snapshot: {(snapshot or {}).get('snapshot_id') or 'none'}"
        f" (sha256 {(snapshot or {}).get('snapshot_sha256') or 'none'})",
        "",
        "## Strategy",
        *strategy_lines,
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
        f"- unresolved (re-verification required): {', '.join(sorted((undecided | unresolved_from_decisions) - withdrawn)) or 'none'}",
    ]
    md_text = "\n".join(md) + "\n"
    # F16: validate BEFORE a version is allocated. Allocating first meant a
    # delivery that failed validation still burned the next version number AND
    # superseded the operator's previously approved version — the record then
    # said "v3 supersedes v2" while v3 was an invalid document that was never
    # deliverable. Validation reads only the claim rows, so it needs no version.
    from .validation import validate_delivery

    accepted_but_unsupported = any(
        claim.get("status") == "unresolved"
        and (claim.get("decision") or {}).get("decision_type") in {"accept", "amend", "override"}
        and bool(claim.get("statement"))
        for claim in doc.get("claims", [])
    )
    if not doc.get("body_claims") and accepted_but_unsupported and _workspace_type(run_dir) == "Build":
        raise RuntimeError("delivery refused: no supported body claims")
    validation = validate_delivery(context, doc)
    doc["validation"] = validation
    if not validation["valid"]:
        raise RuntimeError(f"delivery validation failed: {validation['problems']}")
    if validation.get("acceptance_status") == "pending":
        md_text += "\n## 任务专用验收\n\n状态：pending。下列标准已冻结，但尚未由任务专用验收执行或独立评审确认；不得把结构通过当作事实验收通过。\n"
        for criterion in validation["fact_checks"]["criteria"]:
            md_text += f"- {criterion['criterion']}\n"
    return doc, md_text, validation


def _write_artifact(path: Path, text: str) -> None:
    """Atomic, fsynced delivery artifact (RC03: durable before READY)."""
    import os
    import uuid

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    # newline="": `text` is hashed as delivered, so the file must hold exactly
    # those bytes. Without it Windows rewrites LF to CRLF and the stored
    # json_file_sha256/md_file_sha256 no longer match the artifact.
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def build_delivery(
    context: RunContext,
    *,
    delivery_id: str,
    delivery_strategy: str | None = None,
    expected_version: int | None = None,
) -> dict[str, Any]:
    from .version import create_delivery_version, mark_delivery_ready

    delivery_strategy = resolve_delivery_strategy(context.run_dir, delivery_strategy)
    doc, md_text, validation = assemble_delivery(
        context,
        delivery_id=delivery_id,
        delivery_strategy=delivery_strategy,
    )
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
    _write_artifact(md_path, md_text)
    doc["version"] = version
    doc["delivery_md_sha256"] = _sha256(md_text)
    # Content hash excludes its own field, so a reader can re-derive it.
    doc["delivery_json_sha256"] = _sha256(json.dumps(
        {key: value for key, value in doc.items() if key != "delivery_json_sha256"},
        indent=2, ensure_ascii=False, sort_keys=True,
    ) + "\n")
    json_text = json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    _write_artifact(json_path, json_text)
    ready = mark_delivery_ready(
        context,
        delivery_id=delivery_id,
        version=version,
        artifact_hashes={
            "json_file_sha256": _sha256(json_text),
            "md_file_sha256": _sha256(md_text),
        },
        validation=validation,
    )
    doc["state"] = ready["state"]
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
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return bool(manifest.get("blind_compromised"))


def _winning_slot(run_dir: Path) -> str | None:
    """The slot the frozen scorecard names as winner, if it names one."""
    scorecard = Path(run_dir) / "judge" / "scorecard.json"
    try:
        payload = json.loads(scorecard.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    slot = payload.get("winner_slot") or payload.get("winner")
    return slot if isinstance(slot, str) and slot else None


def _scorecard_selection_report(run_dir: Path) -> dict[str, Any]:
    """Describe scorecard use without inventing a statistical ranking claim."""
    try:
        payload = json.loads((Path(run_dir) / "judge" / "scorecard.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"selection_role": "representative_only", "near_tie": False, "precision_claim": "not_established"}
    if not isinstance(payload, dict):
        return {"selection_role": "representative_only", "near_tie": False, "precision_claim": "not_established"}
    raw_scores = payload.get("scores") if isinstance(payload.get("scores"), dict) else payload
    numeric: dict[str, float] = {}
    for slot, value in raw_scores.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        slot_text = str(slot)
        if not ((len(slot_text) == 1 and slot_text.isalpha()) or slot_text.startswith("S")):
            continue
        numeric[slot_text] = float(value)
    ordered = sorted(numeric.values(), reverse=True)
    margin = ordered[0] - ordered[1] if len(ordered) >= 2 else None
    threshold = payload.get("minimum_meaningful_margin")
    near_tie = payload.get("near_tie") is True or (
        margin is not None and isinstance(threshold, (int, float))
        and not isinstance(threshold, bool) and margin < float(threshold)
    )
    return {
        "selection_role": "representative_only",
        "near_tie": bool(near_tie),
        "margin": margin,
        "precision_claim": "near_tie_no_precise_ranking" if near_tie else "representative_only_no_precise_ranking",
    }


def _apply_strategy(
    strategy: str,
    claims_json: list[dict[str, Any]],
    review_log: list[dict[str, Any]],
    run_dir: Path,
    snapshot: dict | None,
) -> dict[str, Any]:
    """Make the strategy SELECT claims, and report what it actually did.

    F6: ``delivery_strategy`` used to be stamped onto every claim as
    ``strategy_basis`` and nothing else, so "winner" and "fusion" produced the
    same document. 10 §5 requires the strategy to change the CONTENT:

    * winner — the winning slot's supported claims (the original race rule).
      A claim the REVIEW itself established during correction belongs to no
      candidate; it is delivered too, labelled ``review_correction``, because
      dropping it would silently omit a verified fact the reviewed snapshot
      (and 12 §B's reference report) contains.
    * fusion — every accepted claim, deduplicated and grouped: the same claim
      found by several candidates becomes ONE body row carrying its
      corroboration, not N near-identical rows. If the merge adds nothing
      beyond the winner the report says so (10 §5 "若融合无额外有效贡献…
      要如实说明").

    The included set is filtered in place (non-delivered claims become
    ``excluded`` with an explicit note), so MD, JSON and every Office export
    see one consistent body.
    """
    from ..review.claims import CORRECTION_SLOT

    slots = {
        claim["claim_id"]: claim.get("public_slot")
        for claim in (snapshot or {}).get("claims") or []
        if isinstance(claim, dict) and claim.get("claim_id")
    }
    included = [claim for claim in claims_json if claim.get("status") == "included"]
    winner_slot = _winning_slot(run_dir)
    report: dict[str, Any] = {
        "strategy": strategy,
        "winning_slot": winner_slot,
        "included_before": len(included),
    }
    if strategy == "winner":
        if winner_slot is None:
            # No frozen winner means there is no winner path. Delivering every
            # claim under the label "winner" is exactly the defect this fixes.
            raise RuntimeError(
                "DELIVERY_STRATEGY_UNRESOLVED: a winner delivery requires a frozen "
                "scorecard naming the winning slot; use fusion to deliver across slots"
            )
        kept: list[str] = []
        dropped: list[str] = []
        review_owned: list[str] = []
        for claim in claims_json:
            if claim.get("status") != "included":
                continue
            slot = slots.get(claim["claim_id"])
            if slot == winner_slot:
                claim["strategy_basis"] = "winner"
                kept.append(claim["claim_id"])
            elif slot == CORRECTION_SLOT:
                claim["strategy_basis"] = "review_correction"
                kept.append(claim["claim_id"])
                review_owned.append(claim["claim_id"])
            else:
                _exclude_by_strategy(
                    claim,
                    review_log,
                    f"belongs to slot {slot}, not the winning slot {winner_slot}",
                )
                dropped.append(claim["claim_id"])
        report["selection"] = "winning_slot_only"
        report["kept"] = kept
        report["dropped"] = dropped
        report["review_correction_claims"] = review_owned
        winner_claims = [
            claim_id for claim_id, slot in slots.items() if slot == winner_slot
        ]
        if slots and not winner_claims:
            # The scorecard names a slot that has NO claim in the reviewed
            # snapshot, while the snapshot DOES hold claims from other slots —
            # the scorecard does not describe this run (stale or hand-edited).
            # Delivering an empty body and reporting success would hand the
            # operator a report that says nothing while claiming the winner
            # was delivered.
            #
            # A run with NO claims at all is different: nothing was asserted, so
            # an empty body is the honest outcome. And an operator who REJECTED
            # every winning claim is different again: the slot exists and the
            # empty body is their explicit choice, so it is reported as-is.
            raise RuntimeError(
                "DELIVERY_STRATEGY_UNRESOLVED: the frozen scorecard names winning "
                f"slot {winner_slot}, but no reviewed claim belongs to that slot; "
                "the scorecard does not match this run's candidates"
            )
        return report
    if strategy == "fusion":
        for claim in claims_json:
            if claim.get("status") == "included":
                if not claim.get("strategy_basis"):
                    claim["strategy_basis"] = "fusion"
        merged_groups: list[dict[str, Any]] = []
        snapshot_by_id = {
            row.get("claim_id"): row for row in (snapshot or {}).get("claims") or []
            if isinstance(row, dict)
        }
        for group in _fusion_groups(included, preferred_slot=winner_slot):
            members = [claim_id for claim_id in group["claim_ids"] if claim_id in slots]
            if len(members) < 2:
                continue
            lead = members[0]
            lead_claim = next(item for item in included if item["claim_id"] == lead)
            others = members[1:]
            # CR-030: the lead's own slot must never appear as ITS OWN
            # corroboration (a second claim from the lead's slot used to put
            # the lead slot in the list), and the merged claims' evidence_refs
            # union into the delivered claim so provenance survives the merge.
            lead_slot = slots.get(lead)
            lead_claim["corroborated_by"] = sorted(
                {
                    str(slots.get(claim_id))
                    for claim_id in others
                    if slots.get(claim_id) is not None and slots.get(claim_id) != lead_slot
                }
            )
            if lead_claim.get("evidence_refs") is None:
                lead_claim["evidence_refs"] = []
            lead_refs = lead_claim["evidence_refs"]
            for claim_id in others:
                target = next(item for item in included if item["claim_id"] == claim_id)
                target_source = snapshot_by_id.get(claim_id) or {}
                for ref in target_source.get("evidence_refs") or []:
                    # CR-030: only refs that satisfy the delivery contract
                    # (an object quoting a non-empty excerpt) union in —
                    # anchor-only refs would fail delivery validation.
                    if not isinstance(ref, dict) or not str(ref.get("excerpt") or "").strip():
                        continue
                    marker = json.dumps(ref, sort_keys=True, ensure_ascii=False)
                    if marker not in {json.dumps(existing, sort_keys=True, ensure_ascii=False) for existing in lead_refs}:
                        lead_refs.append(ref)
                for limitation in target_source.get("limitations") or []:
                    if limitation not in lead_claim["limitations"]:
                        lead_claim["limitations"].append(limitation)
                for counter in target_source.get("counter_evidence") or []:
                    note = f"反证: {counter}"
                    if note not in lead_claim["limitations"]:
                        lead_claim["limitations"].append(note)
                _exclude_by_strategy(
                    target,
                    review_log,
                    f"the same claim as {lead} (fusion merged {len(members)} corroborating candidates)",
                )
            merged_groups.append(
                {"group_id": group["group_id"], "kept": lead, "merged": others}
            )
        report["selection"] = "deduped_across_slots"
        report["merged_groups"] = merged_groups
        delivered = [claim for claim in claims_json if claim.get("status") == "included"]
        report["delivered"] = [claim["claim_id"] for claim in delivered]
        if winner_slot is None:
            report["adds_beyond_winner"] = None
            report["added_beyond_winner"] = []
        else:
            # "Extra contribution" means claims the WINNER delivery would NOT
            # have carried. Slot provenance is the wrong test: review-correction
            # claims live in the CORRECTION_SLOT but the winner strategy
            # delivers them too, so counting them made fusion claim an addition
            # while its body was byte-identical to the winner's — the opposite
            # of 10 §5 "如实说明".
            winner_ids = {
                claim["claim_id"]
                for claim in delivered
                if slots.get(claim["claim_id"]) in {winner_slot, CORRECTION_SLOT}
            }
            contributed = sorted(
                claim["claim_id"]
                for claim in delivered
                if claim["claim_id"] not in winner_ids
            )
            report["added_beyond_winner"] = contributed
            report["adds_beyond_winner"] = bool(contributed)
        return report
    # Any other strategy delivers the decided claims as-is.
    report["selection"] = "all_decided"
    report["dropped"] = []
    return report


def _exclude_by_strategy(
    claim: dict[str, Any], review_log: list[dict[str, Any]], note: str
) -> None:
    """Remove one accepted claim from the body, with a reviewable reason.

    ``status`` stays inside the delivery schema's enum (``excluded``); the
    strategy reason travels in ``note``/``exclusion_reason`` so the review log
    distinguishes "operator rejected" from "not delivered by this strategy".

    The claim's earlier ``included`` entry is RETRACTED first: the decision loop
    logs every accepted claim as included before the strategy runs, so a claim
    the strategy then drops was left with both "included" and
    "excluded_by_strategy" lines. The MD report printed both, telling the
    reader the same claim was in the body and not in it.
    """
    claim["status"] = "excluded"
    claim["exclusion_reason"] = "strategy"
    claim["note"] = note
    review_log[:] = [
        entry for entry in review_log
        if not (
            entry.get("claim_id") == claim["claim_id"]
            and entry.get("status") in {"included", "included_verified_fusion"}
        )
    ]
    review_log.append(
        {"claim_id": claim["claim_id"], "status": "excluded_by_strategy", "note": note}
    )


def _fusion_groups(
    included: list[dict[str, Any]], *, preferred_slot: str | None = None
) -> list[dict[str, Any]]:
    """Deterministic cross-slot grouping of accepted claims (BB01).

    Reuses the product's own grouper — same (subject, period, unit) bucket,
    statement similarity and anchor overlap thresholds, no amount conflicts —
    so "the same claim from four candidates" collapses into one group instead
    of four body rows.

    The grouper's representative is the alphabetically first claim id. When the
    frozen scorecard named a winner, the winning slot's copy leads instead: a
    fused row should read as the winner's statement corroborated by others, not
    as a non-winning candidate's wording that happened to sort first. Members
    are re-ordered only within the group the grouper produced, so grouping
    itself is unchanged.
    """
    from ..evidence.groups import build_claim_groups

    payload = [
        {
            "claim_id": claim["claim_id"],
            "subject": claim.get("subject") or "",
            "period": claim.get("period") or "",
            "unit": claim.get("unit") or "",
            "statement": claim.get("statement") or "",
            "anchor_ids": [
                ref.get("anchor_id")
                for ref in claim.get("evidence_refs") or []
                if isinstance(ref, dict) and ref.get("anchor_id")
            ],
            "amount": claim.get("amount_decimal"),
        }
        for claim in included
    ]
    groups = build_claim_groups(payload)
    if not preferred_slot:
        return groups
    for group in groups:
        claim_ids = list(group.get("claim_ids") or [])
        preferred = [
            claim_id for claim_id in claim_ids
            if claim_id.split(":", 1)[0] == preferred_slot
        ]
        if preferred and claim_ids[0] not in preferred:
            group["claim_ids"] = preferred + [
                claim_id for claim_id in claim_ids if claim_id not in preferred
            ]
    return groups


def _anonymous_projection(run_dir: Path) -> dict | None:
    """Return the anonymous verdict projection, or None when impossible."""
    verdict = run_dir / "judge" / "verdict.md"
    scorecard = run_dir / "judge" / "scorecard.json"
    if not verdict.exists() or not scorecard.exists():
        return None
    try:
        payload = json.loads(scorecard.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    anonymous = {
        "slot": payload.get("winner_slot") or payload.get("winner"),
        "scores": {key: value for key, value in payload.items() if key not in {"winner", "winner_slot"}},
    }
    return anonymous
