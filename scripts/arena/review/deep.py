"""BB02: Deep orchestrator — ordered stages, one shared baseline, judges once.

Stage order (plan rev2.1 R-1 / spec line 20):
  1 analysis (positions only, NO JudgeReview)
  2 deterministic verification (B-a L1/L2 re-run)
  3 shared baseline frozen (exactly one BASELINE_FROZEN per run)
  4 Top-K disputes
  5 two single-round challengers
  6 recheck
  7 at most one consolidated correction (needs new evidence refs)
  8 judges/arbitration (the ONLY JudgeReview producers)
  9 blind synthesis

Judges score the post-correction candidate_hash; budgets are enforced by
BudgetLedger; unknown requests are never auto-resent.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .arbitration import arbitrate, record_dispute
from .baseline import freeze_baseline, judge_review
from .challenge import select_top_k
from .budget import BudgetError, BudgetLedger

DEEP_STAGES = (
    "analysis",
    "deterministic_verification",
    "baseline_frozen",
    "top_k_disputes",
    "challenges",
    "recheck",
    "correction",
    "judges_arbitration",
    "blind_synthesis",
)


@dataclass
class DeepReport:
    def __getitem__(self, key):
        try:
            return getattr(self, key)
        except AttributeError:
            raise KeyError(key)
    stages: list[str] = field(default_factory=lambda: list(DEEP_STAGES))
    baseline: dict = field(default_factory=dict)
    disputes: list[dict] = field(default_factory=list)
    correction: dict = field(default_factory=dict)
    correction_rejected_first: str | None = None
    judges: list[dict] = field(default_factory=list)
    completed: bool = False
    incomplete: bool = False
    reason: str | None = None


def run_deep_review(
    run_dir: Path,
    *,
    roles: list[str] | None = None,
    top_k: int = 5,
    planned_logical_calls: int = 11,
    hard_cap: int = 12,
    wall_clock_seconds: int = 1800,
    concurrency: int = 4,
    ledger: BudgetLedger | None = None,
    judge_evaluator: Any = None,
) -> DeepReport:
    """Ordered Deep review; budgets come from config.deep (frozen caps)."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    if ledger is None:
        # R09: the ledger is the run-scoped SHARED budget book — file-backed
        # and atomic so judge threads AND other processes charge the same
        # quotas (never per-stage fresh ledgers that reset the allowance).
        ledger = BudgetLedger(
            planned_logical_calls=planned_logical_calls,
            hard_cap=hard_cap,
            wall_clock_seconds=wall_clock_seconds,
            concurrency=concurrency,
            ledger_path=run_dir / "budget-ledger.json",
        )
    report = DeepReport()

    # Stage 1: independent analysis -> dispute positions (no JudgeReview yet).
    claims = _load_claims(run_dir)
    positions = _analysis_positions(claims)
    candidates = [{"position": position} for position in positions]

    # Stage 2: deterministic verification (B-a L1/L2 facts stay authoritative).
    verification = _deterministic_verification(run_dir)

    # Stage 3: freeze the shared baseline ONCE (before any judge scores).
    # R05: baseline content comes from task/input/rubric/extractor ONLY —
    # derived from frozen run inputs, never from candidate material.
    candidate_hash = _candidate_hash(run_dir)
    import hashlib as _hashlib

    _manifest = {}
    try:
        _manifest = json.loads((run_dir / "manifest.json").read_text())
    except (OSError, json.JSONDecodeError):
        _manifest = {}
    _task_hash = ""
    try:
        _task_hash = _hashlib.sha256((run_dir / "task.md").read_bytes()).hexdigest()
    except OSError:
        pass
    _summary = {}
    try:
        _summary = json.loads((run_dir / "evidence" / "manifest-summary.json").read_text())
    except (OSError, json.JSONDecodeError):
        _summary = {}
    report.baseline = freeze_baseline(
        run_dir,
        candidate_hash=candidate_hash,
        task_hash=_task_hash,
        input_snapshot_hash=str((_manifest.get("input_manifest") or {}).get("input_sha256") or _summary.get("input_snapshot_hash") or ""),
        rubric_hash=str((_manifest.get("execution_plan") or {}).get("policy_hash") or ""),
        extractor_version=str(_summary.get("extractor_version") or ""),
    )

    # Stages 4-6: Top-K disputes + two INDEPENDENT single-round challengers.
    # R08 (R-T27): each challenger makes ONE real batch request over Top-K
    # with claim / counter-evidence refs / reason / suggestion; neither sees
    # the other's opinion. Without a real challenger adapter NO challenge is
    # fabricated — the dispute records that explicitly.
    top = select_top_k(candidates, top_k=top_k)
    for index, item in enumerate(top):
        dispute = record_dispute(
            run_dir,
            group_ids=[f"g{index}"],
            positions=[item["position"]],
        )
        report.disputes.append(dispute)
    anchors = _anchor_ids(run_dir)
    _run_challengers(
        run_dir, report, judge_evaluator, ledger,
        positions=[item["position"] for item in top],
        candidate_hash=candidate_hash, baseline=report.baseline, anchors=anchors,
    )

    # Stage 7: at most ONE consolidated correction (R-T28). Withdrawing an
    # error needs no new ref; a NEW substantive claim must cite a NEW valid
    # evidence ref. Nothing is invented without a real correction adapter.
    correction = _consolidated_correction(
        run_dir, report, ledger, judge_evaluator, anchors=anchors, candidate_hash=candidate_hash,
    )
    report.correction = correction
    report.correction_rejected_first = correction.get("rejected_reason")
    corrected_hash = correction.get("new_candidate_hash") or candidate_hash

    # Stage 8: judges score the post-correction candidate (the ONLY
    # JudgeReview producer); then disputes are arbitrated. The budget is
    # checked BEFORE each judge call: exhaustion stops the stage and emits
    # REVIEW_BUDGET_REACHED — it never raises mid-stage.
    from .panel import select_panel

    ledger.record(logical_stage_calls=1)  # analysis
    # R04: scores come ONLY from a real evaluator (production adapter or an
    # explicitly injected test double). Without one the chain is INCOMPLETE —
    # scores are never derived from judge order or fabricated.
    if judge_evaluator is None:
        report.incomplete = True
        report.reason = "no real judge adapter configured - Deep review incomplete (scores are never fabricated)"
        return report
    for role in select_panel({"judges": 4}, roles=roles):
        if report.incomplete:
            break  # an earlier real role failed/exhausted: no further calls
        if ledger.budget_reached("logical_stage_calls") or ledger.wall_reached():
            _emit_budget_reached(run_dir, ledger)
            report.incomplete = True
            report.reason = "budget reached before all judges scored"
            break
        try:
            ledger.record(logical_stage_calls=1)
        except BudgetError:
            _emit_budget_reached(run_dir, ledger)
            report.incomplete = True
            report.reason = "budget reached before all judges scored"
            break
        try:
            outcome = judge_evaluator(
                role=role,
                candidate_hash=corrected_hash,
                run_dir=run_dir,
                baseline=report.baseline,
            ) or {}
        except Exception as exc:
            # A failed adapter call is a MISSING judge, never a zero: the panel
            # stops here and the review is INCOMPLETE with the real reason.
            report.incomplete = True
            report.reason = f"judge adapter failed: {str(exc)[:200]}"
            break
        review = judge_review(
            run_dir,
            role=role,
            order_seed=len(report.judges) + 1,
            candidate_hash=corrected_hash,
            scores=outcome.get("scores"),
            score_source=outcome.get("score_source"),
            evidence_refs=outcome.get("evidence_refs"),
            rationale=outcome.get("rationale"),
            veto=bool(outcome.get("veto", False)),
        )
        report.judges.append(review)
    # Stage 8b: Chief arbitration (R-T26). The verdict is the chief's
    # EVIDENCE-BACKED call — never a tally of judge votes. An evidence-backed
    # minority opinion is preserved on the dispute; a "decided" verdict
    # without verifiable anchors is forced to unresolved (never fabricated).
    _arbitrate_disputes(run_dir, report, ledger, judge_evaluator, anchors)

    # Stage 9: blind synthesis (anonymous projection only).
    scored = [j for j in report.judges if j.get("scores") is not None]
    if not report.incomplete and len(scored) < len(report.judges):
        report.incomplete = True
        report.reason = "judge review missing scores from a real source"
    report.completed = not report.incomplete
    report.incomplete = not report.completed
    report.reason = None if report.completed else (report.reason or "budget reached before judges completed")
    return report


def _emit_budget_reached(run_dir: Path, ledger: BudgetLedger) -> None:
    from ..runtime.events import append as append_event

    if ledger.wall_reached():
        metric, observed, cap = "wall_clock", (
            time.monotonic() - ledger._started_at
        ), ledger.wall_clock_seconds
    else:
        metric, observed, cap = "logical_stage_calls", ledger.metrics["logical_stage_calls"], ledger.hard_cap
    append_event(
        run_dir / "events.jsonl",
        "REVIEW_BUDGET_REACHED",
        {
            "metric": metric,
            "observed": observed,
            "cap": cap,
        },
        idempotency_key=f"budget:{run_dir.name}:{metric}:{cap}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
    )


def _analysis_positions(claims: list[dict]) -> list[str]:
    seen: list[str] = []
    for claim in claims:
        statement = str(claim.get("statement", claim.get("claim_id", "")))
        if statement not in seen:
            seen.append(statement)
    return seen or ["no claims extracted"]


def _deterministic_verification(run_dir: Path) -> dict:
    summary_path = run_dir / "evidence" / "manifest-summary.json"
    if not summary_path.exists():
        return {"ran": False, "reason": "no frozen evidence snapshot"}
    try:
        summary = json.loads(summary_path.read_text())
    except (OSError, json.JSONDecodeError):
        return {"ran": False, "reason": "evidence snapshot unreadable"}
    checks = summary.get("checks") or []
    return {
        "ran": True,
        "l1_l2_checks": len([c for c in checks if c.get("layer") in {"L1", "L2"}]),
    }


def _load_claims(run_dir: Path) -> list[dict]:
    workers = run_dir / "workers"
    if not workers.exists():
        return []
    claims: list[dict] = []
    for result_path in sorted(workers.glob("*/result.json")):
        try:
            payload = json.loads(result_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for finding in payload.get("findings") or []:
            if isinstance(finding, dict):
                claims.append(
                    {
                        "claim_id": finding.get("finding_id"),
                        "statement": finding.get("statement"),
                        "subject": finding.get("subject"),
                        "period": finding.get("period"),
                        "unit": finding.get("unit"),
                    }
                )
    return claims


def _candidate_hash(run_dir: Path) -> str:
    import hashlib

    parts = [str(run_dir)]
    workers = run_dir / "workers"
    if not workers.exists():
        return hashlib.sha256(str(run_dir).encode()).hexdigest()[:32]
    for path in sorted(workers.glob("*/snapshot/*")):
        if path.is_file():
            parts.append(f"{path.relative_to(run_dir)}:{hashlib.sha256(path.read_bytes()).hexdigest()}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]


def _anchor_ids(run_dir: Path) -> set[str]:
    """The frozen anchor set — every cited ref is verified against it."""
    anchors_path = run_dir / "evidence" / "anchors.json"
    try:
        anchors = json.loads(anchors_path.read_text())
    except (OSError, json.JSONDecodeError):
        return set()
    return set(anchors) if isinstance(anchors, dict) else set()


def _first_round_refs(run_dir: Path) -> set[str]:
    """Anchors the FIRST round (the analysed findings) already relied on —
    a 'new' evidence ref must be absent from this set."""
    refs: set[str] = set()
    for result_path in sorted((run_dir / "workers").glob("*/result.json")):
        try:
            payload = json.loads(result_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for finding in payload.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            for ref in finding.get("evidence_refs") or []:
                if isinstance(ref, dict) and isinstance(ref.get("anchor_id"), str):
                    refs.add(ref["anchor_id"])
                elif isinstance(ref, str):
                    refs.add(ref)
    return refs


def _charge_or_stop(run_dir: Path, report: DeepReport, ledger, *, stage: str) -> bool:
    """Charge one real call to the shared ledger BEFORE it is made. False means
    the budget is gone: the event is emitted and the report is INCOMPLETE."""
    if ledger.budget_reached("logical_stage_calls") or ledger.wall_reached():
        _emit_budget_reached(run_dir, ledger)
        report.incomplete = True
        report.reason = f"budget reached before {stage}"
        return False
    try:
        ledger.record(logical_stage_calls=1)
    except BudgetError:
        _emit_budget_reached(run_dir, ledger)
        report.incomplete = True
        report.reason = f"budget reached before {stage}"
        return False
    return True


def _run_challengers(run_dir, report, judge_evaluator, ledger, *, positions, candidate_hash,
                     baseline, anchors) -> None:
    """R08 (R-T27): two independent challengers, ONE real batch request each.

    Each challenger sees the anonymous positions and the shared baseline only
    — never the other challenger's opinion. Counter-evidence refs are verified
    against the frozen anchors; unknown refs are dropped and recorded as
    unverified. Without a real challenger adapter no challenge is written.
    """
    for dispute in report.disputes:
        dispute["challenges"] = []
        dispute["challenge_status"] = "not_generated"
        dispute["challenge_reason"] = "no real challenger adapter - challenges are never fabricated"
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_challenges", False) else None
    if evaluator is None or not report.disputes:
        return
    batches: dict[str, list[dict]] = {}
    for challenger_id in ("challenger-1", "challenger-2"):
        if not _charge_or_stop(run_dir, report, ledger, stage=f"{challenger_id} ran"):
            break
        try:
            outcome = evaluator(
                kind="challenger",
                challenger_id=challenger_id,
                positions=list(positions),
                candidate_hash=candidate_hash,
                run_dir=run_dir,
                baseline=baseline,
            ) or {}
        except Exception as exc:  # adapter failure: honest, never a fake challenge
            report.incomplete = True
            report.reason = f"challenger adapter failed: {str(exc)[:200]}"
            break
        batches[challenger_id] = [c for c in (outcome.get("challenges") or []) if isinstance(c, dict)]
    for dispute in report.disputes:
        entries = []
        for challenger_id, batch in batches.items():
            raised = [c for c in batch if c.get("claim") in dispute["positions"]]
            if not raised:
                entries.append({
                    "challenger": challenger_id,
                    "claim": None,
                    "counter_evidence_refs": [],
                    "reason": None,
                    "suggestion": None,
                    "unresolved_reason": "challenger raised no challenge for this dispute",
                })
                continue
            for challenge in raised:
                refs = [r for r in (challenge.get("counter_evidence_refs") or []) if r in anchors]
                unverified = [r for r in (challenge.get("counter_evidence_refs") or []) if r not in anchors]
                entries.append({
                    "challenger": challenger_id,
                    "claim": challenge.get("claim"),
                    "counter_evidence_refs": refs,
                    "unverified_refs": unverified,
                    "reason": challenge.get("reason"),
                    "suggestion": challenge.get("suggestion"),
                    "unresolved_reason": challenge.get("unresolved_reason"),
                })
        dispute["challenges"] = entries
        if batches:
            dispute["challenge_status"] = "generated"
            dispute["challenge_reason"] = None


def _consolidated_correction(run_dir: Path, report: DeepReport, ledger, judge_evaluator=None, *,
                             anchors: set[str] | None = None, candidate_hash: str = "") -> dict:
    """At most ONE consolidated correction (R-T28).

    Withdrawing an error / lowering certainty needs NO new ref. A NEW
    substantive claim must cite a NEW valid evidence ref (in the frozen
    anchors AND absent from the first round) — already-cited refs and unknown
    refs are refused with the reason. A real correction adapter is required;
    without one nothing is proposed and the refusal is explicit.
    """
    anchors = anchors if anchors is not None else _anchor_ids(run_dir)
    first_refs = _first_round_refs(run_dir)
    correction = {
        "action": "none",
        "withdrawn_claims": [],
        "accepted_new_claims": [],
        "refused_new_claims": [],
        "rejected_reason": None,
        "old_candidate_hash": candidate_hash,
        "new_candidate_hash": candidate_hash,
    }
    if not report.disputes:
        return correction
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_correction", False) else None
    if evaluator is None:
        # No real correction adapter: no new evidence can be proposed — the
        # refusal is explicit (never a fabricated correction).
        correction["rejected_reason"] = "CORRECTION_NO_NEW_EVIDENCE"
        return correction
    if report.incomplete:
        correction["rejected_reason"] = "CORRECTION_SKIPPED_PANEL_INCOMPLETE"
        return correction
    if not _charge_or_stop(run_dir, report, ledger, stage="the consolidated correction"):
        correction["rejected_reason"] = "CORRECTION_BUDGET_REACHED"
        return correction
    positions = [p for dispute in report.disputes for p in dispute["positions"]]
    try:
        outcome = evaluator(
            kind="correction",
            positions=positions,
            candidate_hash=candidate_hash,
            run_dir=run_dir,
            baseline=report.baseline,
        ) or {}
    except Exception as exc:
        report.incomplete = True
        report.reason = f"correction adapter failed: {str(exc)[:200]}"
        correction["rejected_reason"] = "CORRECTION_ADAPTER_FAILED"
        return correction
    action = outcome.get("action")
    if action not in {"withdraw", "revise", "lower_confidence", "none"}:
        action = "none"
    known = set(positions)
    withdrawn = [c for c in (outcome.get("withdrawn_claims") or []) if c in known]
    for claim in outcome.get("new_claims") or []:
        if not isinstance(claim, dict):
            continue
        statement = str(claim.get("statement") or "")
        refs = [r for r in (claim.get("evidence_refs") or []) if isinstance(r, str)]
        unknown = [r for r in refs if r not in anchors]
        fresh = [r for r in refs if r in anchors and r not in first_refs]
        if not refs:
            reason = "NO_EVIDENCE"
        elif unknown:
            reason = "REF_UNKNOWN"
        elif not fresh:
            reason = "REF_NOT_NEW"
        else:
            reason = None
        if reason:
            correction["refused_new_claims"].append(
                {"statement": statement, "evidence_refs": refs, "reason": reason}
            )
        else:
            correction["accepted_new_claims"].append({"statement": statement, "evidence_refs": fresh})
    if not withdrawn and not correction["accepted_new_claims"]:
        correction["action"] = "none"
        correction["rejected_reason"] = "CORRECTION_NO_NEW_EVIDENCE"
        return correction
    correction["action"] = action if action != "none" else ("withdraw" if withdrawn else "revise")
    correction["withdrawn_claims"] = withdrawn
    # The revision binds old hash + new hash; the frozen original is untouched.
    import hashlib

    new_hash = hashlib.sha256(json.dumps(
        {
            "old_candidate_hash": candidate_hash,
            "action": correction["action"],
            "withdrawn_claims": withdrawn,
            "accepted_new_claims": correction["accepted_new_claims"],
        },
        sort_keys=True,
    ).encode()).hexdigest()[:32]
    correction["new_candidate_hash"] = new_hash
    from ..runtime.events import append as _append

    _append(
        run_dir / "events.jsonl",
        "CORRECTION_RECORDED",
        {
            "old_candidate_hash": candidate_hash,
            "new_candidate_hash": new_hash,
            "action": correction["action"],
            "withdrawn_claims": withdrawn,
            "accepted_new_claims": len(correction["accepted_new_claims"]),
            "refused_new_claims": len(correction["refused_new_claims"]),
        },
        idempotency_key=f"correction:{run_dir.name}:{candidate_hash}:{new_hash}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
    )
    correction["rejected_reason"] = None
    return correction


def _arbitrate_disputes(run_dir, report, ledger, judge_evaluator, anchors) -> None:
    """R08 (R-T26): the Chief decides on EVIDENCE, never by counting votes.

    Judges are shown to the chief ANONYMOUSLY (no role/order). An evidence-
    backed minority opinion is preserved on each dispute. A non-unresolved
    verdict must cite verifiable anchors and a reason, else it is forced to
    unresolved. Without a real chief adapter every dispute stays unresolved.
    """
    judges_anon = [
        {
            "scores": judge.get("scores"),
            "evidence_refs": list(judge.get("evidence_refs") or []),
            "rationale": judge.get("rationale"),
        }
        for judge in report.judges
    ]
    tally: dict[str, int] = {}
    for judge in judges_anon:
        key = json.dumps(judge["scores"], sort_keys=True)
        tally[key] = tally.get(key, 0) + 1
    minority = [
        judge for judge in judges_anon
        if judge["evidence_refs"] and any(ref in anchors for ref in judge["evidence_refs"])
        and tally.get(json.dumps(judge["scores"], sort_keys=True), 0) * 2 <= len(judges_anon)
    ]
    for dispute in report.disputes:
        dispute["minority_opinions"] = list(minority)
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_chief", False) else None
    decisions: dict[str, dict] = {}
    if evaluator is not None and report.disputes and not report.incomplete:
        if not _charge_or_stop(run_dir, report, ledger, stage="the chief arbitration"):
            return
        try:
            outcome = evaluator(
                kind="chief",
                disputes=[
                    {"dispute_id": d["dispute_id"], "positions": d["positions"], "challenges": d.get("challenges") or []}
                    for d in report.disputes
                ],
                judges=judges_anon,
                run_dir=run_dir,
                baseline=report.baseline,
            ) or {}
        except Exception as exc:
            report.incomplete = True
            report.reason = f"chief adapter failed: {str(exc)[:200]}"
            outcome = {}
        for decision in outcome.get("resolutions") or []:
            if isinstance(decision, dict) and isinstance(decision.get("dispute_id"), str):
                decisions[decision["dispute_id"]] = decision
    for dispute in report.disputes:
        decision = decisions.get(dispute["dispute_id"]) or decisions.get("*")
        resolution, reason = "unresolved", "no real chief adjudication available - unresolved (never fabricated)"
        refs: list[str] = []
        if decision is not None:
            resolution = decision.get("resolution")
            if resolution not in {"accepted", "rejected", "amended", "unresolved"}:
                resolution = "unresolved"
            reason = str(decision.get("reason") or "").strip()
            refs = [r for r in (decision.get("evidence_refs") or []) if r in anchors]
            if resolution != "unresolved" and (not refs or not reason):
                resolution = "unresolved"
                reason = (
                    f"chief verdict {decision.get('resolution')!r} lacked verifiable evidence "
                    "- unresolved (never fabricated)"
                )
            elif not reason:
                reason = "chief returned unresolved without a reason"
        arbitrate(
            run_dir,
            dispute_id=dispute["dispute_id"],
            version=1,
            resolution=resolution,
            reason=reason,
            evidence_refs=refs or None,
        )
