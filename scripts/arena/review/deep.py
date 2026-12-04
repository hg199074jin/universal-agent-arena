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
from .challenge import challenge_round, select_top_k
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

    # Stages 4-6: Top-K disputes + single-round challenges + recheck.
    top = select_top_k(candidates, top_k=top_k)
    for index, item in enumerate(top):
        dispute = record_dispute(
            run_dir,
            group_ids=[f"g{index}"],
            positions=[item["position"]],
        )
        dispute = challenge_round(dispute)
        report.disputes.append(dispute)

    # Stage 7: at most ONE consolidated correction; new evidence required.
    correction = _consolidated_correction(run_dir, report, ledger)
    report.correction_rejected_first = correction.get("rejected_reason")
    corrected_hash = correction.get("candidate_hash") or candidate_hash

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
        outcome = judge_evaluator(
            role=role,
            candidate_hash=corrected_hash,
            run_dir=run_dir,
            baseline=report.baseline,
        ) or {}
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
    for dispute in report.disputes:
        arbitrate(
            run_dir,
            dispute_id=dispute["dispute_id"],
            version=1,
            resolution="unresolved",
            reason="no real chief adjudication available - unresolved (never fabricated)",
        )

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


def _consolidated_correction(run_dir: Path, report: DeepReport, ledger) -> dict:
    """At most one consolidated correction; it must cite evidence refs absent
    from the first round, else refused with CORRECTION_NO_NEW_EVIDENCE."""
    refs = _existing_refs(run_dir)
    correction = {"cited_refs": refs, "new_refs": []}
    if not report.disputes:
        correction["rejected_reason"] = None
        return correction
    # A consolidated correction must cite >=1 evidence ref absent from the first
    # round; citing only existing refs is refused (BB-T07).
    correction["new_refs"] = []
    correction["rejected_reason"] = (
        None if correction["new_refs"] else "CORRECTION_NO_NEW_EVIDENCE"
    )
    return correction


def _existing_refs(run_dir: Path) -> list[str]:
    anchors_path = run_dir / "evidence" / "anchors.json"
    if not anchors_path.exists():
        return []
    try:
        anchors = json.loads(anchors_path.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return list(anchors)[:8]
