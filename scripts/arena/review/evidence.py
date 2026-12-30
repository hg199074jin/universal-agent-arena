"""WP1 / F-R01: the real Standard Review (deterministic Rule + independent AI).

RED (b78a032): ``run_review`` called two DETERMINISTIC functions and called the
result "review". No model ever saw a claim, so a wrong finding could only be
rejected when its anchor id happened to be missing from the dictionary — a
fabricated but resolvable citation passed. The review also globbed every
``workers/*/result.json`` (including failed/unfrozen candidates), and reported
``completed`` purely from the two budget flags, so a run with no judge adapter
at all still froze a verdict.

GREEN design (03 §1):

* eligible, FROZEN candidates only (manifest eligibility + RESULT_FROZEN);
* deterministic Rule Judge (computed facts, veto) and deterministic evidence
  resolution stay — they are labelled ``deterministic_rule`` /
  ``deterministic_evidence``, never presented as the intelligent review;
* one real Evidence/Domain evaluator call over the anonymised claim set with
  the ACTUAL rubric content and the frozen evidence context; every required
  claim must be answered (missing → ``unresolved``, never complete);
* cited refs that resolve are not automatically "support": the model must say
  supported/contradicted/insufficient/unresolved plus a reason;
* no adapter / unusable output / uncovered claims → ``REVIEW_INCOMPLETE``;
* review never ranks.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..evidence.checks import check_accuracy
from .rule import run_rule_judge

SUPPORT_VALUES = {"supported", "contradicted", "insufficient", "unresolved"}
SUFFICIENCY_VALUES = {"sufficient", "insufficient", "unresolved"}

# Deterministic reference checks are local O(1) lookups, not model tool
# rounds. A realistic four-worker snapshot carries dozens of claims and
# hundreds of refs; the budget must cover it while still being finite.
MAX_DETERMINISTIC_REF_CHECKS = 10000


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def review_required(strategy: str) -> bool:
    """R11a: strategy=review (and debate, which reuses the same chain) requires
    completed Rule + Evidence review before verdict freeze."""
    return strategy in {"review", "debate"}


def _stream_was_created(stream: Path) -> bool:
    """True when an event stream exists AND was opened by a runner.

    ``create_run`` always writes ``RUN_CREATED`` before any work starts, so its
    presence is what distinguishes a managed run from a bare fixture directory
    that happens to hold a manifest-shaped file. Reading it (rather than merely
    checking that the file exists) means a truncated stream cannot be mistaken
    for a run's authority record either.
    """
    if not stream.exists():
        return False
    from ..runtime.events import replay

    try:
        return any(record.event.get("kind") == "RUN_CREATED" for record in replay(stream))
    except Exception:
        return True  # unreadable stream: it exists, so treat the directory as a run


def _frozen_eligible_candidates(run_dir: Path) -> tuple[list[dict], str]:
    """Only eligible, FROZEN candidates may enter a review.

    Returns ``(candidates, source)``. ``source`` is the contract actually
    applied, so a reader can tell why a run reviewed nothing:

    * ``manifest`` — a real run: manifest + event stream agree on the frozen
      attempt of every candidate.
    * ``legacy_glob`` — a BARE fixture directory (no manifest, no event stream,
      no public status): nothing claims to be a run, so name-ordered slots are
      assigned to the result files that exist.
    * ``manifest_corrupt`` / ``stream_absent`` / ``stream_unreadable`` — the
      directory claims to be a run but its authority artifacts are missing or
      broken; NO candidate is reviewed.

    F10: both fallbacks used to be fail-OPEN. A corrupt (or truncated, or
    hand-edited) manifest fell through to globbing ``workers/*/result.json``
    with no eligibility or freeze check at all, and an absent ``events.jsonl``
    let a manifest boolean alone authorize review. A run directory that has
    lost its authority artifacts is broken; it must not silently become a
    more permissive review than an intact one.
    """
    manifest_path = run_dir / "manifest.json"
    workers_dir = run_dir / "workers"
    stream = run_dir / "events.jsonl"
    manifest = _load_json(manifest_path)
    managed_run = _stream_was_created(stream)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("workers"), dict):
        if managed_run:
            # The event stream says a runner created this run, but the manifest
            # cannot enumerate its workers: never fall back to an unfiltered
            # glob (that would review ineligible and unfrozen candidates).
            return [], "manifest_corrupt"
        candidates = []
        if workers_dir.exists():
            # The slot is the ANONYMIZED identity the review and every model
            # payload may see. A bare fixture has no progress-map, but the
            # worker's name must still never become the slot — using it leaked
            # the candidate identity straight into the judge/challenger prompt
            # (e.g. "claude:F-1"). Assign A, B, C... in name order instead, the
            # same convention create_run uses for its slots.
            for index, path in enumerate(sorted(workers_dir.glob("*/result.json"))):
                candidates.append(
                    {
                        "worker_id": path.parent.name,
                        "slot": chr(ord("A") + index) if index < 26 else f"S{index}",
                        "result_path": path,
                    }
                )
        return candidates, "legacy_glob"

    frozen_attempts: set[str] = set()
    if not stream.exists():
        # F10: every real run gets its stream at creation (create_initial_event).
        # A manifest without one cannot prove any result was frozen, so its
        # eligibility flags are unbacked claims.
        return [], "stream_absent"
    from ..runtime.events import replay

    try:
        for record in replay(stream):
            if record.event.get("kind") == "RESULT_FROZEN":
                frozen_attempts.add(str(record.payload.get("attempt_id")))
    except Exception:
        # F-R01 (independent review finding): an UNREADABLE stream is not
        # evidence that results were frozen. Treating it as "no freeze
        # events, so trust the manifest flag" is fail-OPEN — a candidate
        # whose freeze was never proven could be reviewed. Refuse instead.
        return [], "stream_unreadable"
    progress_map = _load_json(run_dir / "progress-map.json")
    slot_by_worker = {
        str(worker): str(slot) for slot, worker in (progress_map or {}).items()
    } if isinstance(progress_map, dict) else {}
    candidates = []
    for index, (worker_id, worker) in enumerate(sorted(manifest["workers"].items())):
        if not isinstance(worker, dict) or not worker.get("eligible"):
            continue
        attempt_id = worker.get("current_attempt_id")
        # A manifest flag alone is not "frozen": the stream must carry
        # RESULT_FROZEN for THIS attempt. A worker with no attempt id, or an
        # attempt with no freeze event, is never reviewed (fail closed).
        if not isinstance(attempt_id, str) or not attempt_id:
            continue
        if attempt_id not in frozen_attempts:
            continue
        result_path = workers_dir / worker_id / "result.json"
        if not result_path.exists():
            continue
        candidates.append(
            {
                "worker_id": worker_id,
                # Never fall back to the worker NAME: that is candidate
                # identity, and the slot is what the review/anonymized payload
                # is allowed to expose.
                "slot": slot_by_worker.get(worker_id) or (
                    chr(ord("A") + index) if index < 26 else f"S{index}"
                ),
                "result_path": result_path,
                "attempt_id": attempt_id,
            }
        )
    return candidates, "manifest"


def _refs_of(items: Any) -> list[dict]:
    refs = []
    for ref in items or []:
        if isinstance(ref, dict):
            anchor_id = ref.get("anchor_id")
            refs.append(
                {
                    "anchor_id": anchor_id if isinstance(anchor_id, str) else None,
                    "excerpt_or_value": ref.get("excerpt_or_value"),
                    "relative_path": ref.get("relative_path"),
                    "locator": ref.get("locator"),
                }
            )
        elif isinstance(ref, str):
            anchor_id = ref.split(":", 1)[1] if ref.startswith("anchor:") else ref
            refs.append({"anchor_id": anchor_id, "excerpt_or_value": None, "relative_path": None, "locator": None})
    return refs


def _finding_identity(finding: dict) -> tuple[str, str] | None:
    """(finding_id, legacy_claim_id) — the SAME rule the snapshot normalizer uses.

    F17: 10 §4 requires the stable id to be "匿名 slot+真实 finding_id（旧 schema
    若叫 claim_id 用兼容映射）". ``claims._finding_identity`` implements exactly
    that; the Standard review used to require ``finding_id`` only, so a legacy
    result was snapshotted and delivered without ever being reviewed.
    """
    from .claims import _finding_identity as claims_identity

    return claims_identity(finding)


def _claim_id_for(slot: str, finding_id: str, legacy: str) -> str:
    """The canonical claim id — imported, never re-derived.

    ``claims._canonical_claim_id`` returns a legacy id VERBATIM (it is the
    finding's real identity in that schema) and ``<slot>:<finding_id>``
    otherwise. Building the id locally as ``f"{slot}:{finding_id}"`` produced a
    second name for the same claim: the evaluator answered ``A:LEGACY-1`` while
    the snapshot called it ``LEGACY-1``, so the answer never matched the claim
    it was about.
    """
    from .claims import _canonical_claim_id

    return _canonical_claim_id(slot, finding_id, legacy)


def _claims_for(candidates: list[dict], anchors: dict[str, Any]) -> list[dict]:
    """Anonymised claim set with STABLE ids (slot + finding_id, never statement).

    A finding with evidence but no statement is still resolved deterministically
    (its refs are checked), but only claims that carry a statement are put to
    the Evidence/Domain evaluator — there is nothing to judge otherwise.
    """
    claims: list[dict] = []
    for candidate in candidates:
        payload = _load_json(candidate["result_path"])
        if not isinstance(payload, dict):
            continue
        top_level_refs = _refs_of(payload.get("evidence_refs"))
        if top_level_refs:
            claims.append(
                {
                    "claim_id": f"{candidate['slot']}:__top_level__",
                    "public_slot": candidate["slot"],
                    "source_finding_id": "__top_level__",
                    "statement": None,
                    "kind": None,
                    "subject": None,
                    "period": None,
                    "unit": None,
                    "severity": None,
                    "refs": top_level_refs,
                }
            )
        for finding in payload.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            # F17: the Standard review and the ClaimSnapshot must agree on what
            # a finding IS. The snapshot normalizer accepts a legacy `claim_id`
            # as the finding's identity (10 §4 compat mapping); this loop used
            # to require `finding_id` and silently skipped exactly those
            # findings — so a legacy result was snapshotted and delivered but
            # never actually reviewed. Same identity rule, both places.
            identity = _finding_identity(finding)
            if identity is None:
                continue
            finding_id = identity[0]
            statement = finding.get("statement")
            refs = _refs_of(finding.get("evidence_refs"))
            if not refs and not (isinstance(statement, str) and statement.strip()):
                continue
            claims.append(
                {
                    "claim_id": _claim_id_for(candidate["slot"], finding_id, identity[1]),
                    "public_slot": candidate["slot"],
                    "source_finding_id": finding_id,
                    "legacy_claim_id": identity[1] or None,
                    "statement": statement.strip() if isinstance(statement, str) and statement.strip() else None,
                    "kind": finding.get("kind"),
                    "subject": finding.get("subject"),
                    "period": finding.get("period"),
                    "unit": finding.get("unit"),
                    "severity": finding.get("severity"),
                    "refs": refs,
                }
            )
    return claims


def _resolve_claim(claim: dict, anchors: dict[str, Any], *, max_rounds: int, rounds: int) -> tuple[dict, int]:
    """Deterministic per-claim evidence resolution (L1 existence + L2 accuracy).

    Distinguishes three outcomes explicitly: ``verified`` (anchor resolves AND
    the excerpt/locator actually matches), ``rejected`` (the claim cites
    something that does not hold) and ``unresolved`` (could not be checked).
    """
    checks = []
    rejected = []
    unresolved = []
    for ref in claim["refs"]:
        if rounds >= max_rounds:
            unresolved.append({"anchor_id": ref.get("anchor_id"), "reason": "review budget exceeded"})
            continue
        rounds += 1
        anchor_id = ref.get("anchor_id")
        anchor = anchors.get(anchor_id) if isinstance(anchor_id, str) else None
        if anchor is None:
            unresolved.append(
                {
                    "anchor_id": anchor_id,
                    "reason": "anchor id does not resolve against the frozen dictionary",
                }
            )
            continue
        excerpt = ref.get("excerpt_or_value")
        if excerpt is None:
            excerpt = anchor.get("excerpt_or_value")
        check = check_accuracy(
            claim_id=claim["claim_id"],
            excerpt=excerpt if isinstance(excerpt, str) else None,
            content_hash=anchor.get("content_hash"),
            text=str(anchor.get("excerpt_or_value") or ""),
            locator_payload=anchor.get("locator_payload") or {},
        )
        # RC15b: bind the check to the anchor that produced it. Deep finalize
        # needs to compare the REFS IN THE REVIEWED SNAPSHOT with the refs that
        # actually verified; the raw candidate may carry extra refs that the
        # snapshot dropped, and those must not block a snapshot-backed claim.
        check["anchor_id"] = anchor_id
        checks.append(check)
        if check["status"] == "rejected":
            rejected.append({"anchor_id": anchor_id, "reason": check.get("reason")})
    if rejected:
        status = "rejected"
    elif unresolved and not checks:
        status = "unresolved"
    elif unresolved:
        status = "unresolved"
    elif checks:
        status = "verified"
    else:
        status = "unresolved"
    return (
        {
            "claim_id": claim["claim_id"],
            "status": status,
            "checks": checks,
            "rejected_refs": rejected,
            "unresolved_refs": unresolved,
        },
        rounds,
    )


def _validate_ai_claims(answer: Any, required: list[str], anchors: dict[str, Any]) -> dict:
    """Validate the model's claim-level answer; unknown ids/refs are refused."""
    if not isinstance(answer, dict):
        raise ValueError("evidence_domain answer is not an object")
    raw = answer.get("claims")
    if not isinstance(raw, list):
        raise ValueError("evidence_domain answer has no claims list")
    required_set = set(required)
    accepted: dict[str, dict] = {}
    refused: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            refused.append({"reason": "claim entry is not an object"})
            continue
        claim_id = item.get("claim_id")
        if not isinstance(claim_id, str) or claim_id not in required_set:
            refused.append({"reason": "unknown claim_id", "claim_id": claim_id})
            continue
        if claim_id in accepted:
            refused.append({"reason": "duplicate claim_id", "claim_id": claim_id})
            continue
        support = item.get("support")
        sufficiency = item.get("sufficiency")
        if support not in SUPPORT_VALUES:
            refused.append({"reason": "invalid support value", "claim_id": claim_id, "support": support})
            continue
        if sufficiency not in SUFFICIENCY_VALUES:
            refused.append({"reason": "invalid sufficiency value", "claim_id": claim_id})
            continue
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            refused.append({"reason": "missing reason", "claim_id": claim_id})
            continue

        def _refs(key: str) -> list[str]:
            value = item.get(key)
            if not isinstance(value, list):
                return []
            return [ref for ref in value if isinstance(ref, str) and ref in anchors]

        rejected_refs = [
            ref
            for key in ("supporting_refs", "counter_refs")
            for ref in (item.get(key) or [])
            if isinstance(ref, str) and ref not in anchors
        ]
        limitations = [item for item in (item.get("limitations") or []) if isinstance(item, str)]
        accepted[claim_id] = {
            "claim_id": claim_id,
            "support": support,
            "sufficiency": sufficiency,
            "supporting_refs": _refs("supporting_refs"),
            "counter_refs": _refs("counter_refs"),
            "reason": reason.strip(),
            "limitations": limitations,
            "recommendation": item.get("recommendation") if isinstance(item.get("recommendation"), str) else None,
            "rejected_refs": rejected_refs,
            "source": "evidence_domain_evaluator",
        }
    return {"claims": accepted, "refused": refused}


def run_evidence_judge(
    run_dir: Path, *, max_ref_checks: int = MAX_DETERMINISTIC_REF_CHECKS
) -> dict[str, Any]:
    """Deterministic evidence resolution (no model). Kept for CLI/legacy callers.

    The production Standard review calls the full chain in ``run_review``; this
    entry point remains a deterministic pre-pass and never claims intelligence.

    RC13: ``max_ref_checks`` bounds local reference checks. It is deliberately
    decoupled from ``review.max_tool_rounds``, which bounds MODEL tool rounds;
    conflating them truncated every realistic review after 8 refs.
    """
    run_dir = Path(run_dir)
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    if not isinstance(anchors_doc, dict):
        anchors_doc = {}
    candidates, source = _frozen_eligible_candidates(run_dir)
    claims = _claims_for(candidates, anchors_doc)

    checks_done = 0
    resolved: list[str] = []
    unresolved: list[str] = []
    per_claim: list[dict] = []
    for claim in claims:
        outcome, checks_done = _resolve_claim(
            claim, anchors_doc, max_rounds=max_ref_checks, rounds=checks_done
        )
        per_claim.append(outcome)
        for ref in claim["refs"]:
            anchor_id = ref.get("anchor_id")
            if not isinstance(anchor_id, str):
                continue
            if anchor_id in anchors_doc:
                resolved.append(anchor_id)
            else:
                unresolved.append(anchor_id)

    incomplete = checks_done >= max_ref_checks and any(
        claim["unresolved_refs"] for claim in per_claim
    )
    summary_path = run_dir / "evidence" / "manifest-summary.json"
    checks: list[dict] = []
    summary = _load_json(summary_path)
    if isinstance(summary, dict):
        checks = [check for check in (summary.get("checks") or []) if isinstance(check, dict)]
    duplicate_evidence = any(
        check.get("status") == "rejected" and "duplicate" in str(check.get("reason", "")).lower()
        for check in checks
    )

    return {
        "judge": "deterministic_evidence",
        "candidate_source": source,
        "referenced_anchors": len(resolved) + len(unresolved),
        "resolved": sorted(set(resolved)),
        "unresolved": sorted(set(unresolved)),
        "duplicate_payment_evidence": duplicate_evidence,
        "ref_checks": checks_done,
        # Compatibility alias for pre-RC13 readers: this is LOCAL reference
        # checks, not model tool rounds (those live in the evaluator metrics).
        "tool_rounds": checks_done,
        "claims": per_claim,
        "incomplete": incomplete,
        "reason": "review budget exceeded (max_ref_checks)" if incomplete else None,
    }


def _rubric_and_hash(run_dir: Path, rubric: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    from .baseline import _rubric_hash
    from .rubric import build_rubric

    if rubric is None:
        manifest = _load_json(run_dir / "manifest.json") or {}
        workspace_type = manifest.get("workspace_type", "Document") if isinstance(manifest, dict) else "Document"
        rubric = build_rubric(workspace_type)
    return rubric, _rubric_hash(rubric)


def _record_review_support(
    run_dir: Path,
    claims: list[dict],
    anchors_doc: dict,
    deterministic_by_claim: dict[str, dict],
    ai_claims: dict[str, dict],
    rubric: dict | None,
    rubric_hash: str,
) -> dict[str, dict]:
    """RC07: publish an L3/L4 record for every reviewed claim.

    The deterministic L1/L2 status and the independent evaluator verdict are
    combined by ``support.evaluate_support``: arithmetic/structure can falsify a
    claim, the evaluator settles what it actually reviewed, and neither can
    promote a claim to "supported" by citing a real-but-insufficient anchor.
    """
    from .claims import ClaimSnapshotError, load_snapshot, snapshot_v1
    from .support import SupportError, evaluate_support, record_support

    try:
        snapshot = load_snapshot(run_dir, version=1) or snapshot_v1(run_dir, rubric=rubric)
    except ClaimSnapshotError:
        snapshot = None
    snapshot_sha = str((snapshot or {}).get("snapshot_sha256") or "")
    snapshot_claims = {
        claim["claim_id"]: claim for claim in (snapshot or {}).get("claims") or []
        if isinstance(claim, dict) and claim.get("claim_id")
    }
    summary = _load_json(run_dir / "evidence" / "manifest-summary.json")
    files = [item for item in (summary.get("files") or []) if isinstance(item, dict)] if isinstance(summary, dict) else []
    records: dict[str, dict] = {}
    for claim in claims:
        claim_id = str(claim.get("claim_id") or "")
        if not claim_id:
            continue
        source = snapshot_claims.get(claim_id) or claim
        verdict = ai_claims.get(claim_id) or {}
        outcome = evaluate_support(
            source, anchors_doc, files,
            evaluator_verdict=verdict if verdict else None,
        )
        source_name = "evidence_domain_evaluator" if verdict else "deterministic"
        try:
            records[claim_id] = record_support(
                run_dir,
                claim=source,
                snapshot_sha256=snapshot_sha,
                support_status=outcome["support_status"],
                sufficiency_status=outcome["sufficiency_status"],
                reason=outcome["reason"],
                supporting_refs=outcome["supporting_refs"],
                counter_refs=outcome["counter_refs"],
                checks=outcome["checks"],
                rubric_hash=rubric_hash,
                evaluator_source=source_name,
            )
        except SupportError:
            # An existing different record for the SAME snapshot means the
            # review is trying to rewrite an immutable professional verdict.
            raise
    return records


def run_review(
    run_dir: Path,
    root: Path,
    *,
    strategy: str = "race",
    rubric: dict[str, Any] | None = None,
    budgets: dict[str, Any] | None = None,
    evaluator: Any = None,
    evaluator_reason: str | None = None,
    evaluator_source: str | None = None,
    ledger: Any = None,
    run: Any = None,
    evaluate: bool = True,
) -> dict[str, Any]:
    """Run the real Standard Review chain and record REVIEW_COMPLETED.

    Completion requires ALL of: deterministic Rule Judge complete, deterministic
    evidence resolution complete, an actual evaluator answer covering every
    required claim, and no unresolved citation that the model claimed to
    support. Any missing piece is ``REVIEW_INCOMPLETE`` with the real reason.

    ``evaluate=False`` is for a Deep run: the deterministic Rule + L1/L2
    evidence stage runs here, while the ONE Evidence/Domain batch is executed
    by the Deep chain against the post-correction ClaimSnapshot (RC09: never a
    duplicate Standard AI pass followed by four more judges). The report is
    marked incomplete until ``finalize_deep_review`` merges the Deep result.

    ``evaluator_source`` lets the production runner state that the evaluator it
    resolved actually came from ``http_api``; an injected test double stays
    ``injected`` (the label describes provenance, not truth).
    """
    source_override = evaluator_source
    run_dir = Path(run_dir)
    # R06: budgets come from the FROZEN RUN config, never a fresh default —
    # a run configured with tighter caps must not silently get defaults.
    if budgets is None:
        manifest = _load_json(run_dir / "manifest.json") or {}
        budgets = manifest.get("review_budgets") or ((manifest.get("config") or {}).get("review"))
    from ..config import default_config

    defaults = default_config().review
    effective_budgets = {
        key: (budgets.get(key, defaults[key]) if isinstance(budgets, dict) else defaults[key])
        for key in defaults
    }
    rubric, rubric_hash = _rubric_and_hash(run_dir, rubric)

    candidates, candidate_source = _frozen_eligible_candidates(run_dir)
    anchors_doc = _load_json(run_dir / "evidence" / "anchors.json")
    if not isinstance(anchors_doc, dict):
        anchors_doc = {}
    claims = _claims_for(candidates, anchors_doc)

    rule_report = run_rule_judge(
        run_dir, rubric, max_judge_requests=int(effective_budgets["max_judge_requests"])
    )
    deterministic = run_evidence_judge(
        run_dir, max_ref_checks=int(effective_budgets["max_ref_checks"])
    )

    reasons: list[str] = []
    ai_claims: dict[str, dict] = {}
    ai_refused: list[dict] = []
    uncovered: list[str] = []
    evaluator_source = "none"
    required = [claim["claim_id"] for claim in claims if claim.get("statement")]
    if not evaluate:
        # Deep owns the single Evidence/Domain batch (RC09). Do not resolve or
        # call an evaluator here; the report is incomplete until the Deep
        # result is merged by finalize_deep_review.
        evaluator_source = "deferred_deep"
        reasons.append("Evidence/Domain evaluation deferred to the single Deep batch")
    # P2-2: provenance must describe where the evaluator ACTUALLY came from. A
    # caller-supplied object is "injected" no matter what reason it did or did
    # not come with — labelling an injected double "http_api" would claim a real
    # endpoint was exercised when no HTTP request was ever made. Only the
    # resolver can produce "http_api", and only when it returned no reason.
    injected = evaluator is not None
    if evaluate and evaluator is None:
        evaluator, evaluator_reason = _resolve_evaluator(run_dir, run=run, ledger=ledger)
    if evaluate and evaluator is not None:
        if source_override:
            evaluator_source = source_override
        elif injected:
            evaluator_source = "injected"
        elif evaluator_reason is None:
            evaluator_source = "http_api"
        else:
            evaluator_source = "injected"
        # Only claims that carry a statement can be judged; ref-only records
        # are still resolved deterministically below.
        if not required:
            reasons.append("no claim with a statement was found to review")
        try:
            answer = evaluator(
                kind="evidence_domain",
                run_dir=run_dir,
                rubric=rubric,
                rubric_hash=rubric_hash,
                claims=claims,
                baseline=_load_json(run_dir / "review" / "baseline" / "baseline.json"),
            )
            validated = _validate_ai_claims(answer, required, anchors_doc)
        except Exception as exc:
            reasons.append(f"evidence_domain evaluator unusable: {type(exc).__name__}: {exc}")
        else:
            ai_claims = validated["claims"]
            ai_refused = validated["refused"]
            uncovered = [claim_id for claim_id in required if claim_id not in ai_claims]
            if uncovered:
                reasons.append(f"evidence_domain did not answer {len(uncovered)} required claim(s)")
    elif evaluate:
        reasons.append(
            evaluator_reason
            or "no Evidence/Domain evaluator is configured - Standard review incomplete"
        )

    if rule_report["incomplete"]:
        reasons.append("deterministic rule judge exceeded its request budget")
    if deterministic["incomplete"]:
        reasons.append("deterministic evidence resolution exceeded max_ref_checks")
    if deterministic["duplicate_payment_evidence"]:
        reasons.append("deterministic duplicate-payment check rejected the evidence")

    # A claim the model called "supported" while its own evidence does not hold
    # is not a supported claim (引用存在≠支持). Four distinct failures count:
    #   * the model cites an anchor that does not resolve (rejected_refs);
    #   * the anchor resolves but the claim's excerpt/locator does not match it
    #     (deterministic L2 rejection);
    #   * the claim's own evidence could not be verified at all (deterministic
    #     "unresolved") — unverifiable is not support;
    #   * the model claims support while naming NO verifiable supporting ref.
    # F-R01 (independent review finding): the last two were previously accepted,
    # so "supported, sufficiency=sufficient, supporting_refs=[]" on a claim with
    # no evidence completed a review.
    deterministic_by_claim = {claim["claim_id"]: claim for claim in deterministic["claims"]}
    unsupported_citations: list[str] = []
    for claim_id, verdict in ai_claims.items():
        if verdict["support"] != "supported":
            continue
        deterministic_claim = deterministic_by_claim.get(claim_id) or {}
        status = deterministic_claim.get("status")
        if (
            verdict["rejected_refs"]
            or status == "rejected"
            or status != "verified"
            or not verdict["supporting_refs"]
        ):
            unsupported_citations.append(claim_id)
    if unsupported_citations:
        reasons.append(
            "claims marked supported cite evidence that does not hold: "
            + ", ".join(sorted(unsupported_citations))
        )

    support_records = _record_review_support(
        run_dir, claims, anchors_doc, deterministic_by_claim, ai_claims, rubric, rubric_hash
    )

    completed = not reasons
    report = {
        "strategy": strategy,
        "completed": completed,
        "incomplete": not completed,
        "reason": None if completed else "; ".join(reasons),
        "deterministic_failure": bool(
            rule_report["veto_hit"] or deterministic["duplicate_payment_evidence"]
        ),
        "rank": None,  # review never ranks (S02)
        "rule": rule_report,
        "evidence_domain": {
            "judge": "evidence_domain",
            "candidate_source": candidate_source,
            "candidates": [candidate["slot"] for candidate in candidates],
            "claims_required": [claim["claim_id"] for claim in claims],
            "claims_answered": sorted(ai_claims),
            "claims": ai_claims,
            "refused_claims": ai_refused,
            "uncovered_claims": uncovered,
            "unsupported_citations": sorted(unsupported_citations),
            "deterministic": deterministic,
            "ref_checks": deterministic["ref_checks"],
            "tool_rounds": deterministic["tool_rounds"],
            "incomplete": deterministic["incomplete"],
            "evaluator_source": evaluator_source,
        },
        "baseline": _baseline_summary(run_dir),
        "rubric_id": rubric["rubric_id"],
        "rubric_version": rubric["version"],
        "rubric_hash": rubric_hash,
        "budgets": effective_budgets,
    }
    review_dir = run_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    # CR-030: write atomically (unique temp file -> chmod 0600 -> replace) so
    # a crash mid-write can never leave a torn report.json that freeze_verdict
    # would refuse, and the report is never briefly world-readable.
    import os
    import tempfile

    report_path = review_dir / "report.json"
    fd, tmp_name = tempfile.mkstemp(dir=str(review_dir), prefix="report.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, report_path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return report


def finalize_deep_review(run_dir: Path, deep_report: Any) -> dict[str, Any]:
    """Merge the Deep chain's SINGLE Evidence/Domain result into report.json.

    RC09: a Deep run performs the deterministic Standard stage with
    ``evaluate=False`` and lets the Deep chain make the one professional batch
    over the post-correction ClaimSnapshot. The review report becomes complete
    only when that batch covered every required claim and no deterministic
    rejection contradicts a "supported" verdict. The same report is what
    ``freeze_verdict`` re-reads, so a manifest flag cannot substitute for it.
    """
    run_dir = Path(run_dir)
    path = run_dir / "review" / "report.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"review report is not readable: {exc}") from exc
    if not isinstance(report, dict):
        raise RuntimeError("review report is not an object")
    previous = report.get("evidence_domain") or {}
    ed = getattr(deep_report, "evidence_domain", None)
    if not isinstance(ed, dict):
        ed = {}
    answered = ed.get("claims") or {}
    deterministic = previous.get("deterministic") or {}
    by_claim = {
        claim.get("claim_id"): claim
        for claim in (deterministic.get("claims") or [])
        if isinstance(claim, dict)
    }
    # RC15b: the deterministic pass runs over the ORIGINAL candidate refs; the
    # Deep Evidence/Domain batch reviews the post-correction ClaimSnapshot. A
    # raw finding may cite an extra anchor (e.g. a CSV header row) that the
    # snapshot does not carry; that extra unresolved ref must not block a claim
    # whose SNAPSHOT refs all verified. Conversely, a ghost ref that survives
    # INTO the snapshot still blocks: only the refs the reviewer actually saw
    # are the authority here.
    reviewed_snapshot = (
        getattr(deep_report, "snapshot_v2", None)
        or getattr(deep_report, "snapshot_v1", None)
        or {}
    )
    snapshot_refs: dict[str, set[str]] = {}
    for claim in reviewed_snapshot.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        refs = set()
        for ref in claim.get("evidence_refs") or []:
            anchor_id = ref.get("anchor_id") if isinstance(ref, dict) else ref
            if isinstance(anchor_id, str) and anchor_id:
                refs.add(anchor_id)
        claim_id = claim.get("claim_id")
        if isinstance(claim_id, str):
            snapshot_refs[claim_id] = refs

    def _snapshot_refs_verified(claim_id: str, deterministic_claim: dict) -> bool:
        refs = snapshot_refs.get(claim_id)
        if refs is None:
            # A V2 claim added by the correction was not in the V1
            # deterministic set; its excerpt was re-checked when the V2
            # snapshot was materialised.
            return True
        if not refs:
            return False
        checks = deterministic_claim.get("checks") or []
        checked = {
            check.get("anchor_id") for check in checks
            if isinstance(check, dict) and check.get("status") == "verified"
        }
        unresolved = {
            ref.get("anchor_id") for ref in deterministic_claim.get("unresolved_refs") or []
            if isinstance(ref, dict)
        }
        return refs <= checked and not (refs & unresolved)

    unsupported: list[str] = []
    for claim_id, verdict in answered.items():
        if not isinstance(verdict, dict) or verdict.get("support") != "supported":
            continue
        deterministic_claim = by_claim.get(claim_id)
        if not verdict.get("supporting_refs"):
            unsupported.append(claim_id)
            continue
        # CR-027: match the Standard run_review() gate — a verdict whose own
        # anchor references were REJECTED (unresolvable) is not support, even
        # when other refs resolve. Deep used to skip this check.
        if verdict.get("rejected_refs"):
            unsupported.append(claim_id)
            continue
        if deterministic_claim is None:
            continue
        status = deterministic_claim.get("status")
        if status == "verified":
            continue
        if status == "rejected" or not _snapshot_refs_verified(claim_id, deterministic_claim):
            unsupported.append(claim_id)
    report["evidence_domain"] = {
        "judge": "evidence_domain",
        "candidate_source": "ClaimSnapshot",
        "candidates": previous.get("candidates") or [],
        "claims_required": list(ed.get("claims_required") or previous.get("claims_required") or []),
        "claims_answered": sorted(answered),
        "claims": answered,
        "refused_claims": ed.get("refused_claims") or [],
        "uncovered_claims": list(ed.get("uncovered_claims") or []),
        "unsupported_citations": sorted(unsupported),
        "deterministic": deterministic,
        "ref_checks": previous.get("ref_checks"),
        "tool_rounds": previous.get("tool_rounds"),
        "incomplete": bool(getattr(deep_report, "incomplete", True)),
        "evaluator_source": ed.get("evaluator_source") or "none",
    }
    reasons: list[str] = []
    if getattr(deep_report, "incomplete", True):
        reasons.append(str(getattr(deep_report, "reason", None) or "Deep review incomplete"))
    if report["evidence_domain"]["uncovered_claims"]:
        reasons.append(
            "Evidence/Domain did not answer required claim(s): "
            + ", ".join(report["evidence_domain"]["uncovered_claims"][:10])
        )
    if unsupported:
        reasons.append(
            "claims marked supported contradict deterministic evidence: "
            + ", ".join(sorted(unsupported))
        )
    if report.get("deterministic_failure"):
        reasons.append("deterministic veto failure")
    if report["evidence_domain"]["evaluator_source"] in {"none", "deferred_deep"}:
        reasons.append("no real Evidence/Domain evaluator answered the claim set")
    report["completed"] = not reasons
    report["incomplete"] = bool(reasons)
    report["reason"] = None if not reasons else "; ".join(reasons)
    report["deep"] = {
        "completed": bool(getattr(deep_report, "completed", False)),
        "reason": getattr(deep_report, "reason", None),
        "snapshot_sha256": ed.get("snapshot_sha256"),
        "evaluator_source": report["evidence_domain"]["evaluator_source"],
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return report


def _resolve_evaluator(run_dir: Path, *, run=None, ledger=None) -> tuple[Any, str | None]:
    """Resolve the configured Evidence/Domain evaluator, or explain why not."""
    manifest = _load_json(run_dir / "manifest.json") or {}
    config_payload = manifest.get("config") if isinstance(manifest, dict) else None
    if not isinstance(config_payload, dict):
        return None, "no frozen run config is available - Standard review incomplete"
    try:
        from ..config import config_from_dict
        from .evaluators import resolve_judge_evaluator

        config = config_from_dict(config_payload)
    except Exception as exc:
        return None, f"frozen run config is unusable: {exc}"
    return resolve_judge_evaluator(config, run_dir, run=run, ledger=ledger)


def _baseline_summary(run_dir: Path) -> dict | None:
    baseline = _load_json(run_dir / "review" / "baseline" / "baseline.json")
    if not isinstance(baseline, dict):
        return None
    return {
        "baseline_hash": baseline.get("baseline_hash"),
        "schema_version": baseline.get("schema_version"),
        "content_status": baseline.get("content_status"),
        "input_snapshot_hash": baseline.get("input_snapshot_hash"),
        "verified_fact_count": len(baseline.get("verified_facts") or []),
        "risk_hypothesis_count": len(baseline.get("risk_hypotheses") or []),
        "evidence_ref_count": len(baseline.get("evidence_refs") or []),
    }


def _default_rubric(run_dir: Path) -> dict[str, Any]:
    return _rubric_and_hash(run_dir, None)[0]
