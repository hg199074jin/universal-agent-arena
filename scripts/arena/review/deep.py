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

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .arbitration import arbitrate, record_dispute
from .baseline import ScoreError, freeze_baseline, judge_review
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
    "evidence_domain_arbitration",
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
    evidence_domain: dict = field(default_factory=dict)
    completed: bool = False
    incomplete: bool = False
    reason: str | None = None
    snapshot_v1: dict | None = None
    snapshot_v2: dict | None = None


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
    _rubric = _rubric_for(run_dir)

    # Stage 2: deterministic verification (B-a L1/L2 facts stay authoritative).
    verification = _deterministic_verification(run_dir)

    # Stage 3: freeze the shared baseline ONCE (before any judge scores).
    # R05/F-R02: baseline content comes from task/input/rubric/extractor ONLY —
    # derived from frozen run inputs, never from candidate material. When the
    # runner already froze it (Standard stage), the SAME record is reused so
    # there is exactly one BASELINE_FROZEN per run and one shared truth.
    from .baseline import load_baseline

    _manifest = {}
    try:
        _manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _manifest = {}
    _task_hash = ""
    try:
        _task_hash = hashlib.sha256((run_dir / "task.md").read_bytes()).hexdigest()
    except OSError:
        pass
    _summary = {}
    try:
        _summary = json.loads((run_dir / "evidence" / "manifest-summary.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _summary = {}
    _frozen = load_baseline(run_dir)
    if isinstance(_frozen, dict) and _frozen.get("schema_version") == 2:
        # One baseline per run: the record already on disk is the shared truth
        # the Standard stage froze (and, in a resume, the one the judges saw).
        report.baseline = _frozen
    else:
        report.baseline = freeze_baseline(
            run_dir,
            task_hash=_task_hash,
            # The authoritative input hash is the frozen INGEST snapshot hash;
            # the summary is only a fallback for a bare fixture directory.
            input_snapshot_hash=str(
                ((_manifest.get("evidence") or {}).get("snapshot_hash")
                 or (_manifest.get("evidence") or {}).get("input_snapshot_id")
                 or _summary.get("snapshot_hash")
                 or _summary.get("input_snapshot_id")
                 or "")
            ),
            rubric=_rubric,
            extractor_version=str(_summary.get("extractor_version") or ""),
        )

    # Stage 1: the FROZEN candidates materialise as ClaimSnapshot v1. From here
    # on every stage reads the SNAPSHOT, never the raw workers/ glob (10-core-
    # contracts §4: build_evidence_context must not fall back to the workers).
    # The snapshot binds the baseline/input/rubric hashes it was reviewed under.
    if not report.baseline.get("complete"):
        # RC08/RC09: a verdict grounded on a baseline that established nothing
        # (no frozen input/coverage) is not a review. Freeze refuses it too;
        # stop before any role call so no budget is spent on unusable ground.
        report.incomplete = True
        report.reason = (
            "baseline is not complete: "
            + str(report.baseline.get("content_status") or "unknown")
            + " - Deep review cannot proceed"
        )
        return report
    from .claims import ClaimSnapshotError, load_snapshot, snapshot_v1

    try:
        v1 = load_snapshot(run_dir, version=1) or snapshot_v1(run_dir, rubric=_rubric)
    except ClaimSnapshotError as exc:
        report.incomplete = True
        report.reason = f"claim snapshot v1 is not readable: {exc}"
        return report
    report.snapshot_v1 = v1
    positions = _analysis_positions(v1.get("claims") or [])
    candidates = [{"position": position} for position in positions]

    # RC09: analysis is a DETERMINISTIC projection of the frozen snapshot
    # (claim statements -> dispute positions). It is not an AI role and must
    # not consume a logical call.

    # Stage 4-6: Top-K disputes + two INDEPENDENT single-round challengers.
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
        baseline=report.baseline, anchors=anchors,
        snapshot=v1,
    )

    # Stage 7: at most ONE consolidated correction (R-T28). Withdrawing an
    # error needs no new ref; a NEW substantive claim must cite NEW valid
    # evidence that actually SUPPORTS it. Nothing is invented without a real
    # correction adapter. The outcome is materialised as ClaimSnapshot v2 — a
    # FULL content document with its own hash, not a hash of the correction
    # note (10 §4: "V2 是完整内容…实际内容 hash，不是 correction record hash").
    correction, v2 = _consolidated_correction(
        run_dir, report, ledger, judge_evaluator, anchors=anchors,
        snapshot=v1, rubric=_rubric,
    )
    report.correction = correction
    report.correction_rejected_first = correction.get("rejected_reason")
    report.snapshot_v2 = v2
    reviewed = v2 or v1
    corrected_hash = reviewed["snapshot_sha256"]

    # Stage 8 (RC09): ONE Evidence/Domain evaluation of the post-correction
    # snapshot. The old chain ran Standard's AI evaluation and then FOUR more
    # judge calls; with four workers that exceeded the frozen 11/12 plan and
    # double-charged the same duty. The four fixed panel duties are now:
    # rule = deterministic (Standard stage), red_team = the two challengers,
    # evidence_domain = this ONE batch, chief = arbitration below.
    _evidence_domain_stage(
        run_dir, report, ledger, judge_evaluator, reviewed, _rubric,
        anchors=anchors,
    )
    # Stage 8b: Chief arbitration (R-T26). The verdict is the chief's
    # EVIDENCE-BACKED call — never a tally of judge votes. An evidence-backed
    # minority opinion is preserved on the dispute; a "decided" verdict
    # without verifiable anchors is forced to unresolved (never fabricated).
    # Even an incomplete panel records honest unresolved arbitrations, so a
    # later reader can see WHAT was left undecided (and why).
    _arbitrate_disputes(run_dir, report, ledger, judge_evaluator, anchors, snapshot=reviewed)

    # Stage 9: blind synthesis (anonymous projection only; deterministic).
    report.completed = not report.incomplete
    report.incomplete = not report.completed
    report.reason = None if report.completed else (report.reason or "Deep review incomplete")
    return report


def _evidence_domain_stage(
    run_dir: Path,
    report: DeepReport,
    ledger: BudgetLedger,
    judge_evaluator: Any,
    snapshot: dict,
    rubric: dict,
    *,
    anchors: set[str],
) -> dict:
    """The ONE professional Evidence/Domain pass over the reviewed snapshot.

    Every claim is answered exactly once in a single batch request; supporting
    and counter refs are verified against the frozen anchor set. The result is
    bound to the snapshot id + content hash (never to a worker glob) and
    persisted as a JudgeReview plus an L3/L4 verdict record. An adapter that is
    absent, unusable, or covers only some claims leaves Deep INCOMPLETE —
    missing professional judgement is never replaced by four shallow scores.
    """
    claims = [
        claim for claim in (snapshot.get("claims") or [])
        # RC15: a withdrawn claim is no longer part of the reviewed set. Sending
        # it to Evidence/Domain asks the model to support a statement the
        # correction already retracted; the empty refs then make the
        # deterministic layer unresolved, and finalize refuses the whole review
        # as a false "supported contradicts evidence" conflict. Only surviving
        # claims are required and answered.
        if claim.get("status") != "withdrawn"
    ]
    required = [claim["claim_id"] for claim in claims if claim.get("statement")]
    # The evaluator prompt uses the ``refs`` spelling (the Standard Review
    # shape). ClaimSnapshot stores ``evidence_refs``; translate so the model
    # receives the SAME citations the claim actually carries instead of an
    # empty ref list that would make every "supported" verdict look unsupported.
    claims_payload: list[dict] = []
    for claim in claims:
        refs: list[dict] = []
        for ref in claim.get("evidence_refs") or []:
            if isinstance(ref, str):
                refs.append({"anchor_id": ref})
            elif isinstance(ref, dict) and isinstance(ref.get("anchor_id"), str):
                entry = {"anchor_id": ref["anchor_id"]}
                if isinstance(ref.get("excerpt_or_value"), str):
                    entry["excerpt_or_value"] = ref["excerpt_or_value"]
                refs.append(entry)
        claims_payload.append({**claim, "refs": refs})
    report.evidence_domain = {
        "claims_required": required,
        "claims_answered": [],
        "claims": {},
        "refused_claims": [],
        "uncovered_claims": [],
        "evaluator_source": "none",
        "snapshot_sha256": snapshot.get("snapshot_sha256"),
    }
    if judge_evaluator is None:
        report.incomplete = True
        report.reason = (
            "no real Evidence/Domain evaluator configured - Deep review incomplete "
            "(professional support is never fabricated)"
        )
        return report.evidence_domain
    if not _charge_or_stop(run_dir, report, ledger, stage="the Evidence/Domain evaluation"):
        return report.evidence_domain
    try:
        outcome = judge_evaluator(
            kind="evidence_domain",
            role="evidence_domain",
            run_dir=run_dir,
            rubric=rubric,
            rubric_hash=(report.baseline or {}).get("rubric_hash"),
            claims=claims_payload,
            baseline=report.baseline,
            snapshot_id=snapshot.get("snapshot_id"),
            snapshot_sha256=snapshot.get("snapshot_sha256"),
        ) or {}
    except Exception as exc:
        report.incomplete = True
        report.reason = f"Evidence/Domain evaluator produced no usable output: {str(exc)[:200]}"
        return report.evidence_domain
    from .evidence import _validate_ai_claims

    anchors_doc = _anchors_doc(run_dir)
    try:
        validated = _validate_ai_claims(outcome, required, anchors_doc)
    except Exception as exc:
        report.incomplete = True
        report.reason = f"Evidence/Domain answer was unusable: {str(exc)[:200]}"
        return report.evidence_domain
    answered = validated["claims"]
    uncovered = [claim_id for claim_id in required if claim_id not in answered]
    if validated["refused"] and not answered:
        # The evaluator answered, but every entry was schema-invalid (bad enum,
        # missing reason, wrong type). That is an UNUSABLE professional answer,
        # not a legitimate "no claim reviewed" result.
        report.incomplete = True
        first = validated["refused"][0]
        report.reason = (
            "Evidence/Domain answer was unusable: "
            + str(first.get("reason") or "invalid claim verdict")
        )
        return report.evidence_domain
    report.evidence_domain.update({
        "claims_answered": sorted(answered),
        "claims": answered,
        "refused_claims": validated["refused"],
        "uncovered_claims": uncovered,
        "evaluator_source": "http_api" if getattr(judge_evaluator, "adapter", None) is not None else "injected",
    })
    if uncovered:
        report.incomplete = True
        report.reason = (
            f"Evidence/Domain did not answer {len(uncovered)} required claim(s): "
            + ", ".join(uncovered[:10])
        )
    cited: list[str] = []
    for verdict in answered.values():
        for ref in (verdict.get("supporting_refs") or []) + (verdict.get("counter_refs") or []):
            if ref in anchors and ref not in cited:
                cited.append(ref)
    try:
        review = judge_review(
            run_dir,
            role="evidence_domain",
            order_seed=1,
            candidate_hash=snapshot["snapshot_sha256"],
            scores=None,
            score_source=None,
            rubric_hash=(report.baseline or {}).get("rubric_hash"),
            rubric=rubric,
            evidence_refs=cited,
            rationale="single Evidence/Domain batch over the reviewed ClaimSnapshot",
            veto=False,
        )
        report.judges.append(review)
    except Exception as exc:
        report.incomplete = True
        report.reason = f"Evidence/Domain review could not be recorded: {str(exc)[:200]}"
    _persist_evidence_domain(run_dir, report, snapshot, answered)
    _record_deep_support(run_dir, report, snapshot, answered)
    return report.evidence_domain


def _record_deep_support(
    run_dir: Path, report: DeepReport, snapshot: dict, answered: dict[str, dict]
) -> None:
    """Publish the immutable L3/L4 record for every claim in the reviewed snapshot."""
    from .support import SupportError, evaluate_support, record_support

    try:
        summary_doc = json.loads((Path(run_dir) / "evidence" / "manifest-summary.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        summary_doc = {}
    files = [
        item for item in (summary_doc.get("files") or []) if isinstance(item, dict)
    ] if isinstance(summary_doc, dict) else []
    anchors_doc = _anchors_doc(run_dir)
    rubric_hash = (report.baseline or {}).get("rubric_hash")
    for claim in snapshot.get("claims") or []:
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str):
            continue
        outcome = evaluate_support(
            claim, anchors_doc, files,
            evaluator_verdict=answered.get(claim_id),
        )
        try:
            record_support(
                run_dir,
                claim=claim,
                snapshot_sha256=str(snapshot.get("snapshot_sha256") or ""),
                support_status=outcome["support_status"],
                sufficiency_status=outcome["sufficiency_status"],
                reason=outcome["reason"],
                supporting_refs=outcome["supporting_refs"],
                counter_refs=outcome["counter_refs"],
                checks=outcome["checks"],
                rubric_hash=rubric_hash,
                evaluator_source=report.evidence_domain.get("evaluator_source") or "evidence_domain",
            )
        except SupportError as exc:
            report.incomplete = True
            report.reason = f"L3/L4 support record could not be published: {exc}"
            return


def _anchors_doc(run_dir: Path) -> dict:
    try:
        anchors = json.loads((Path(run_dir) / "evidence" / "anchors.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return anchors if isinstance(anchors, dict) else {}


def _persist_evidence_domain(run_dir: Path, report: DeepReport, snapshot: dict,
                             answered: dict[str, dict]) -> None:
    """Persist the per-claim L3/L4 verdicts bound to the reviewed snapshot."""
    payload = {
        "snapshot_id": snapshot.get("snapshot_id"),
        "snapshot_sha256": snapshot.get("snapshot_sha256"),
        "claims": [
            {
                "claim_id": claim.get("claim_id"),
                "snapshot_sha256": snapshot.get("snapshot_sha256"),
                "support_status": (answered.get(claim.get("claim_id")) or {}).get("support"),
                "sufficiency_status": (answered.get(claim.get("claim_id")) or {}).get("sufficiency"),
                "supporting_refs": (answered.get(claim.get("claim_id")) or {}).get("supporting_refs") or [],
                "counter_refs": (answered.get(claim.get("claim_id")) or {}).get("counter_refs") or [],
                "reason": (answered.get(claim.get("claim_id")) or {}).get("reason"),
                "limitations": (answered.get(claim.get("claim_id")) or {}).get("limitations") or [],
                "evaluator_source": report.evidence_domain.get("evaluator_source"),
            }
            for claim in (snapshot.get("claims") or [])
        ],
    }
    payload["record_hash"] = _record_hash(payload)
    try:
        _write_record(Path(run_dir) / "review" / "l3l4" / "evidence-domain.json", payload)
    except OSError as exc:
        report.incomplete = True
        report.reason = (
            f"Evidence/Domain verdict record could not be persisted ({exc.__class__.__name__})"
            " - Deep review incomplete"
        )


def _emit_budget_reached(run_dir: Path, ledger: BudgetLedger) -> None:
    from ..runtime.events import append as append_event

    if ledger.wall_reached():
        # M8: the persisted wall clock is EPOCH time (budget.py), so the
        # observed elapsed value is time.time() - start (never monotonic).
        metric, observed, cap = "wall_clock", (
            time.time() - ledger._started_at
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
    """Distinct claim statements, in snapshot order, for dispute clustering."""
    seen: list[str] = []
    for claim in claims:
        if claim.get("status") in {"withdrawn"}:
            continue
        statement = str(claim.get("statement") or claim.get("claim_id") or "")
        if statement and statement not in seen:
            seen.append(statement)
    return seen or ["no claims extracted"]


def _rubric_for(run_dir: Path) -> dict:
    """The frozen rubric for this run's workspace type."""
    from .rubric import build_rubric

    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        manifest = {}
    return build_rubric(str((manifest or {}).get("workspace_type") or "Document"))


def _deterministic_verification(run_dir: Path) -> dict:
    summary_path = run_dir / "evidence" / "manifest-summary.json"
    if not summary_path.exists():
        return {"ran": False, "reason": "no frozen evidence snapshot"}
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ran": False, "reason": "evidence snapshot unreadable"}
    checks = summary.get("checks") or []
    return {
        "ran": True,
        "l1_l2_checks": len([c for c in checks if c.get("layer") in {"L1", "L2"}]),
    }


def _load_claims(run_dir: Path) -> list[dict]:
    """Deprecated: the reviewed claims come from ClaimSnapshot, never a glob.

    Kept as an explicit tombstone rather than silently removed so a stale
    caller gets a clear error instead of quietly reviewing worker output
    (10-core-contracts §4)."""
    raise RuntimeError(
        "review claims must come from the frozen ClaimSnapshot (arena.review.claims); "
        "the workers/ glob is not a review source"
    )


def _candidate_hash(run_dir: Path) -> str:
    """Deprecated: the reviewed identity is the ClaimSnapshot content hash.

    The pre-V4 chain used this value as the "candidate" the judges scored —
    a hash of ``workers/*/snapshot/*`` that no downstream reader could verify
    against a claim set. ClaimSnapshot v1/v2 carry their own content hash, so
    this is a tombstone rather than a second, unverifiable identity.
    """
    raise RuntimeError(
        "the reviewed candidate identity is ClaimSnapshot.snapshot_sha256; "
        "a workers/ snapshot hash is not a review identity"
    )


def _anchor_ids(run_dir: Path) -> set[str]:
    """The frozen anchor set — every cited ref is verified against it."""
    anchors_path = run_dir / "evidence" / "anchors.json"
    try:
        anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return set(anchors) if isinstance(anchors, dict) else set()


def _first_round_refs(run_dir: Path) -> set[str]:
    """Deprecated: first-round refs now come from the frozen V1 snapshot.

    Kept as a tombstone so a stale caller fails loudly instead of re-globbing
    ``workers/`` and silently changing what "new evidence" means.
    """
    raise RuntimeError(
        "first-round evidence refs must come from ClaimSnapshot v1 (arena.review.claims), "
        "not from the workers/ glob"
    )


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



def _record_hash(payload: dict) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def _write_record(path: Path, payload: dict) -> None:
    """Atomic 0600 write of a DERIVED review record (never an append-only
    event stream): challenge/correction records the Web payload reads."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _match_challenge(challenge: dict, positions: list[str]) -> str | None:
    """Attach a challenge to a dispute by its declared position, exact claim,
    or containment; None means it belongs to no listed dispute (M3)."""
    declared = challenge.get("dispute_position")
    if isinstance(declared, str) and declared in positions:
        return declared
    claim = challenge.get("claim")
    if not isinstance(claim, str):
        return None
    if claim in positions:
        return claim
    for position in positions:
        if position and (position in claim or claim in position):
            return position
    return None


def _run_challengers(run_dir, report, judge_evaluator, ledger, *, positions, baseline, anchors,
                     snapshot) -> None:
    """R08 (R-T27): two independent challengers, ONE real batch request each.

    Each challenger sees the anonymized positions, the shared baseline and the
    evidence context only — never the other challenger's opinion. Counter-
    evidence refs are verified against the frozen anchors; unknown refs are
    kept as unverified and never used as evidence. Without a real challenger
    adapter no challenge is written; an unusable challenger answer is a FAILED
    role (INCOMPLETE), never "no challenge". The real outputs are persisted
    under review/challenges/ (I3) — the frozen dispute record is untouched.

    ``snapshot`` is the ClaimSnapshot v1 the challenges are raised against:
    the request carries its id + content hash + claims, so the challenger
    reasons over the FROZEN claim set instead of a re-globbed ``workers/``
    directory (10-core-contracts §4).
    """
    for dispute in report.disputes:
        dispute["challenges"] = []
        dispute["challenge_status"] = "not_generated"
        dispute["challenge_reason"] = "no real challenger adapter - challenges are never fabricated"
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_challenges", False) else None
    if evaluator is None or not report.disputes:
        if report.disputes and evaluator is None:
            # RC09: the two red-team challenges are a REQUIRED role in the
            # frozen Deep plan. Their absence is a missing duty, not a
            # legitimate "nothing challenged" result.
            report.incomplete = True
            report.reason = (
                "no real challenger adapter configured - Deep review incomplete "
                "(challenges are never fabricated)"
            )
        _persist_challenge_records(run_dir, report)
        return
    snapshot_id = snapshot.get("snapshot_id")
    snapshot_sha256 = snapshot.get("snapshot_sha256")
    snapshot_claims = snapshot.get("claims") or []
    batches: dict[str, list[dict]] = {}
    failure_reason: str | None = None
    for challenger_id in ("challenger-1", "challenger-2"):
        if not _charge_or_stop(run_dir, report, ledger, stage=f"{challenger_id} ran"):
            break
        try:
            outcome = evaluator(
                kind="challenger",
                role=challenger_id,
                challenger_id=challenger_id,
                positions=list(positions),
                candidate_hash=snapshot_sha256,
                snapshot_id=snapshot_id,
                snapshot_sha256=snapshot_sha256,
                claims=snapshot_claims,
                run_dir=run_dir,
                baseline=baseline,
            ) or {}
        except Exception as exc:  # adapter failure / unusable answer: honest, never a fake challenge
            report.incomplete = True
            failure_reason = f"challenger produced no usable output: {str(exc)[:200]}"
            report.reason = failure_reason
            break
        batches[challenger_id] = [c for c in (outcome.get("challenges") or []) if isinstance(c, dict)]
    for dispute in report.disputes:
        entries = []
        unmatched: list[dict] = []
        for challenger_id, batch in batches.items():
            raised = []
            for challenge in batch:
                # Match ONCE per (challenge, dispute); the same verdict decides
                # both the entry and the unmatched list (no duplicate scan).
                if _match_challenge(challenge, dispute["positions"]) is None:
                    unmatched.append({"challenger": challenger_id,
                                      "claim": challenge.get("claim"),
                                      "reason": challenge.get("reason")})
                    continue
                raised.append(challenge)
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
                cited = challenge.get("counter_evidence_refs") or []
                refs = [r for r in cited if r in anchors]
                unverified = [r for r in cited if r not in anchors]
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
        # M3/CR-004: a challenge naming no listed position is recorded against the
        # dispute it was evaluated for — never copied across disputes.
        dispute["unmatched_challenges"] = unmatched
        if len(batches) == 2:
            dispute["challenge_status"] = "generated"
            dispute["challenge_reason"] = None
        elif batches:
            # M4: one challenger ran, the other did not — never "generated".
            dispute["challenge_status"] = "partial"
            dispute["challenge_reason"] = failure_reason or report.reason or "only one challenger produced output"
        else:
            # RC13: a required challenger that failed (or never ran) must carry
            # its REAL reason. Leaving the default "no real challenger adapter"
            # here hid a real adapter failure behind a false cause.
            dispute["challenge_status"] = "failed"
            dispute["challenge_reason"] = (
                failure_reason or report.reason or "required challenger produced no output"
            )
    if len(batches) != 2 and not report.incomplete:
        # RC09: both challengers are required by the frozen plan.
        report.incomplete = True
        report.reason = (
            f"only {len(batches)} of 2 required challengers produced output - "
            "Deep review incomplete"
        )
    _persist_challenge_records(run_dir, report)


def _persist_challenge_records(run_dir, report) -> None:
    """I3: persist the real challenger / minority outputs per dispute. The
    frozen dispute record (record_dispute) is never rewritten."""
    run_dir = Path(run_dir)
    for dispute in report.disputes:
        payload = {
            "dispute_id": dispute["dispute_id"],
            "positions": list(dispute["positions"]),
            "challenges": dispute.get("challenges") or [],
            "challenge_status": dispute.get("challenge_status"),
            "challenge_reason": dispute.get("challenge_reason"),
            "unmatched_challenges": dispute.get("unmatched_challenges") or [],
            "minority_opinions": dispute.get("minority_opinions") or [],
            "chief_minority_opinion": dispute.get("chief_minority_opinion"),
        }
        payload["record_hash"] = _record_hash({k: v for k, v in payload.items() if k != "record_hash"})
        try:
            _write_record(run_dir / "review" / "challenges" / f"{dispute['dispute_id']}.json", payload)
        except OSError as exc:
            # Round-4 review: a persistence failure is NOT a completed review —
            # a later reader (the Web payload) would see no challenges at all.
            report.incomplete = True
            report.reason = (
                f"review records could not be persisted ({exc.__class__.__name__}: {str(exc)[:120]})"
                " - Deep review incomplete"
            )


def _consolidated_correction(run_dir: Path, report: DeepReport, ledger, judge_evaluator=None, *,
                             anchors: set[str] | None = None, snapshot: dict | None = None,
                             rubric: dict | None = None) -> tuple[dict, dict | None]:
    """At most ONE consolidated correction (R-T28), materialised as V2.

    Withdrawing an error / lowering certainty needs NO new ref. A NEW
    substantive claim must cite a NEW valid evidence ref (in the frozen
    anchors AND absent from the first round) — already-cited refs and unknown
    refs are refused with the reason. A real correction adapter is required;
    without one nothing is proposed and the refusal is explicit. The outcome
    is persisted under review/correction/ (I3); the original candidate and
    the frozen dispute records are never modified.

    Returns ``(correction, v2_snapshot)``. The snapshot is the FULL corrected
    claim set with its own content hash — what the judges score and what the
    delivery is built from — so a downstream reader can prove which claims
    were reviewed. It is ``None`` when nothing was corrected (V1 stands).

    Two gates decide a new claim, and both are recorded:
      1. R-T28 provenance — the ref must be a known anchor the first round did
         not already cite (``REF_UNKNOWN`` / ``REF_NOT_NEW`` / ``NO_EVIDENCE``);
      2. V4 support — ``snapshot_v2`` re-verifies the supplied excerpt against
         the anchored content. A resolvable anchor whose content does not
         support the statement lands ``unresolved`` and is listed with the
         verification's own reason (gate-2 refusals are kept separately so the
         frozen R-T28 vocabulary is not overwritten).
    """
    anchors = anchors if anchors is not None else _anchor_ids(run_dir)
    correction = {
        "action": "none",
        "withdrawn_claims": [],
        "withdrawn_claim_ids": [],
        "unmatched_withdrawals": [],
        "accepted_new_claims": [],
        "refused_new_claims": [],
        "verification_refused": [],
        "rationale": None,
        "rejected_reason": None,
        "old_candidate_hash": (snapshot or {}).get("snapshot_sha256"),
        "new_candidate_hash": (snapshot or {}).get("snapshot_sha256"),
        "snapshot_v1_sha256": (snapshot or {}).get("snapshot_sha256"),
        "snapshot_v2_sha256": None,
    }
    if not report.disputes or snapshot is None:
        # Nothing to correct against: with no disputes there is no challenge to
        # consolidate, and with no frozen snapshot there is no reviewed claim
        # set a correction could revise. Both are an explicit refusal.
        correction["rejected_reason"] = "CORRECTION_NO_NEW_EVIDENCE"
        return correction, None
    # The refs the FIRST round already relied on come from the frozen V1
    # snapshot, never from a re-globbed workers/ directory.
    first_refs = _snapshot_refs(snapshot)
    statements, ids_by_statement = _snapshot_index(snapshot)
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_correction", False) else None
    if evaluator is None:
        # No real correction adapter: no new evidence can be proposed — the
        # refusal is explicit (never a fabricated correction).
        correction["rejected_reason"] = "CORRECTION_NO_NEW_EVIDENCE"
        _persist_correction(run_dir, correction, report)
        return correction, None
    if report.incomplete:
        correction["rejected_reason"] = "CORRECTION_SKIPPED_PANEL_INCOMPLETE"
        _persist_correction(run_dir, correction, report)
        return correction, None
    if not _charge_or_stop(run_dir, report, ledger, stage="the consolidated correction"):
        correction["rejected_reason"] = "CORRECTION_BUDGET_REACHED"
        _persist_correction(run_dir, correction, report)
        return correction, None
    positions = [p for dispute in report.disputes for p in dispute["positions"]]
    try:
        outcome = evaluator(
            kind="correction",
            role="correction",
            positions=positions,
            candidate_hash=snapshot.get("snapshot_sha256"),
            snapshot_id=snapshot.get("snapshot_id"),
            snapshot_sha256=snapshot.get("snapshot_sha256"),
            claims=snapshot.get("claims") or [],
            run_dir=run_dir,
            baseline=report.baseline,
            _first_round_refs=first_refs,
        ) or {}
    except Exception as exc:
        # I2: an unusable correction answer is a FAILED role, never "no new evidence".
        report.incomplete = True
        report.reason = f"correction produced no usable output: {str(exc)[:200]}"
        correction["rejected_reason"] = "CORRECTION_ADAPTER_FAILED"
        _persist_correction(run_dir, correction, report)
        return correction, None
    action = outcome.get("action")
    if action not in {"withdraw", "revise", "lower_confidence", "none"}:
        action = "none"
    correction["rationale"] = outcome.get("rationale")
    # The model names what it withdraws by POSITION (the statement it saw) or
    # by claim_id. A position is shared: several candidates can assert the same
    # error, and the dispute was raised over the POSITION — so withdrawing it
    # withdraws every claim asserting it, not one candidate's copy (otherwise
    # the same wrong claim survives in the report under another slot).
    withdrawn_statements: list[str] = []
    withdrawn_ids: list[str] = []
    unmatched_withdrawals: list[str] = []
    for named in outcome.get("withdrawn_claims") or []:
        if not isinstance(named, str):
            continue
        matched = sorted(ids_by_statement.get(named) or [])
        if not matched and named in _all_claim_ids(snapshot):
            matched = [named]
        if not matched:
            # F15: a name that resolves to no claim used to be dropped in
            # silence, so a correction could "withdraw" a statement that was
            # never in the snapshot and the report would look like the
            # withdrawal succeeded. Record it: the reader must see that the
            # correction asked for something the reviewed set cannot honour.
            if named not in unmatched_withdrawals:
                unmatched_withdrawals.append(named)
            continue
        for claim_id in matched:
            if claim_id not in withdrawn_ids:
                withdrawn_ids.append(claim_id)
        statement = named if named in statements else (_statement_of(snapshot, matched[0]) or matched[0])
        if statement not in withdrawn_statements:
            withdrawn_statements.append(statement)
    if unmatched_withdrawals:
        correction["unmatched_withdrawals"] = unmatched_withdrawals
    candidates: list[dict] = []
    for claim in outcome.get("new_claims") or []:
        if not isinstance(claim, dict):
            continue
        statement = str(claim.get("statement") or "").strip()
        raw_refs = claim.get("evidence_refs") or []
        refs: list[str] = []
        excerpted: dict[str, str] = {}
        for ref in raw_refs:
            if isinstance(ref, str):
                anchor_id = ref.split(":", 1)[1] if ref.startswith("anchor:") else ref
                refs.append(anchor_id)
                continue
            if not isinstance(ref, dict):
                continue
            anchor_id = ref.get("anchor_id")
            if not isinstance(anchor_id, str) or not anchor_id:
                continue
            refs.append(anchor_id)
            excerpt = ref.get("excerpt_or_value")
            if isinstance(excerpt, str) and excerpt.strip():
                excerpted[anchor_id] = excerpt.strip()
        unknown = [r for r in refs if r not in anchors]
        fresh = [r for r in refs if r in anchors and r not in first_refs]
        if not refs:
            reason = "NO_EVIDENCE"
        elif unknown:
            reason = "REF_UNKNOWN"
        elif not fresh:
            reason = "REF_NOT_NEW"
        elif not any(anchor_id in excerpted for anchor_id in fresh):
            # F2: with no excerpt the V2 gate would compare the anchor's own
            # text with itself and accept ANY claim citing a real-but-unrelated
            # anchor. 12 §B requires such a claim to be refused, so a new claim
            # must quote the excerpt it relies on.
            reason = "NO_EXCERPT"
        else:
            reason = None
        if reason:
            correction["refused_new_claims"].append(
                {"statement": statement, "evidence_refs": refs, "reason": reason}
            )
            continue
        candidates.append({**claim, "statement": statement, "evidence_refs": fresh, "_excerpts": excerpted})
    # Gate 2: the surviving claims are materialised into V2, where each one's
    # supplied excerpt is re-checked against the anchored content. Only what V2
    # accepts is reported as accepted here.
    v2: dict | None = None
    if withdrawn_ids or candidates:
        from .claims import CORRECTION_SLOT, ClaimSnapshotError, snapshot_v2

        prepared = []
        for index, claim in enumerate(sorted(candidates, key=lambda item: item["statement"]), start=1):
            excerpts = claim.get("_excerpts") or {}
            prepared.append({
                "claim_id": f"{CORRECTION_SLOT}:NEW-{index}",
                "statement": claim["statement"],
                "amount_decimal": claim.get("amount_decimal"),
                "currency": claim.get("currency"),
                "subject": claim.get("subject"),
                "period": claim.get("period"),
                "kind": claim.get("kind") or "fact",
                "severity": claim.get("severity"),
                "confidence": claim.get("confidence"),
                "recommendation": claim.get("recommendation"),
                "limitations": claim.get("limitations") or [],
                # Carry the model's own excerpt through: the V2 gate re-checks
                # it against the anchored content, which is the only thing that
                # can reject a claim citing a real-but-unrelated anchor.
                "evidence_refs": [
                    {"anchor_id": anchor_id, "excerpt_or_value": excerpts[anchor_id]}
                    if anchor_id in excerpts else anchor_id
                    for anchor_id in claim["evidence_refs"]
                ],
            })
        try:
            v2 = snapshot_v2(
                run_dir,
                withdrawn=withdrawn_ids,
                new_claims=prepared,
                rubric=rubric,
            )
        except ClaimSnapshotError as exc:
            # A correction whose corrected claim set cannot be materialised is
            # not a correction: nothing downstream may claim to have reviewed it.
            report.incomplete = True
            report.reason = f"corrected claim snapshot could not be materialised: {str(exc)[:200]}"
            correction["rejected_reason"] = "CORRECTION_SNAPSHOT_FAILED"
            _persist_correction(run_dir, correction, report)
            return correction, None
        by_id = {claim["claim_id"]: claim for claim in v2["claims"]}
        for claim in prepared:
            materialised = by_id.get(claim["claim_id"]) or {}
            if materialised.get("status") == "accepted":
                correction["accepted_new_claims"].append(
                    {"statement": claim["statement"], "evidence_refs": [
                        ref.get("anchor_id") for ref in materialised.get("evidence_refs") or []
                    ], "claim_id": claim["claim_id"]}
                )
            else:
                correction["verification_refused"].append(
                    {"statement": claim["statement"], "claim_id": claim["claim_id"],
                     "reason": "; ".join(materialised.get("limitations") or []) or "not verified"}
                )
    if not withdrawn_ids and not correction["accepted_new_claims"]:
        correction["action"] = "none"
        # F15: a correction that named only un-matched withdrawals and added
        # nothing did NOT "find no new evidence" — it asked to retract something
        # the reviewed set does not contain. The reason has to say which, and
        # the request has to survive in the event stream (a reader of the
        # correction record alone would see "nothing happened").
        correction["rejected_reason"] = (
            "CORRECTION_WITHDRAWAL_UNMATCHED"
            if correction["unmatched_withdrawals"] else
            "CORRECTION_NO_NEW_EVIDENCE"
        )
        if correction["unmatched_withdrawals"]:
            from ..runtime.events import append as _append_unmatched

            _append_unmatched(
                run_dir / "events.jsonl",
                "CORRECTION_UNMATCHED_WITHDRAWAL",
                {
                    "snapshot_v1_sha256": correction["snapshot_v1_sha256"],
                    "unmatched_withdrawals": correction["unmatched_withdrawals"],
                },
                idempotency_key=(
                    f"correction-unmatched:{run_dir.name}:"
                    f"{correction['snapshot_v1_sha256']}"
                ),
                stream_id=run_dir.name,
                run_id=run_dir.name,
            )
        _persist_correction(run_dir, correction, report)
        return correction, None
    correction["action"] = action if action != "none" else ("withdraw" if withdrawn_ids else "revise")
    correction["withdrawn_claims"] = withdrawn_statements
    correction["withdrawn_claim_ids"] = sorted(set(withdrawn_ids))
    correction["new_candidate_hash"] = v2["snapshot_sha256"]
    correction["snapshot_v2_sha256"] = v2["snapshot_sha256"]
    from ..runtime.events import append as _append

    _append(
        run_dir / "events.jsonl",
        "CORRECTION_RECORDED",
        {
            "old_candidate_hash": correction["old_candidate_hash"],
            "new_candidate_hash": correction["new_candidate_hash"],
            "snapshot_v1_sha256": correction["snapshot_v1_sha256"],
            "snapshot_v2_sha256": correction["snapshot_v2_sha256"],
            "action": correction["action"],
            "withdrawn_claims": correction["withdrawn_claim_ids"],
            "unmatched_withdrawals": correction["unmatched_withdrawals"],
            "accepted_new_claims": len(correction["accepted_new_claims"]),
            "refused_new_claims": len(correction["refused_new_claims"]),
            "verification_refused": len(correction["verification_refused"]),
        },
        idempotency_key=f"correction:{run_dir.name}:{correction['snapshot_v1_sha256']}:{correction['snapshot_v2_sha256']}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
    )
    correction["rejected_reason"] = None
    _persist_correction(run_dir, correction, report)
    return correction, v2


def _snapshot_refs(snapshot: dict) -> set[str]:
    """Anchor ids the frozen V1 claim set already relied on."""
    refs: set[str] = set()
    for claim in snapshot.get("claims") or []:
        for ref in claim.get("evidence_refs") or []:
            if isinstance(ref, dict) and isinstance(ref.get("anchor_id"), str):
                refs.add(ref["anchor_id"])
    return refs


def _snapshot_index(snapshot: dict) -> tuple[set[str], dict[str, list[str]]]:
    """(statements, statement -> claim_ids) for resolving withdrawal names.

    One statement can be asserted by several candidates; the mapping keeps ALL
    of them so a withdrawal retracts every copy.
    """
    statements: set[str] = set()
    ids_by_statement: dict[str, list[str]] = {}
    for claim in snapshot.get("claims") or []:
        statement = claim.get("statement")
        claim_id = claim.get("claim_id")
        if isinstance(statement, str) and statement and isinstance(claim_id, str):
            statements.add(statement)
            ids_by_statement.setdefault(statement, []).append(claim_id)
    return statements, ids_by_statement


def _all_claim_ids(snapshot: dict) -> set[str]:
    return {
        claim["claim_id"] for claim in snapshot.get("claims") or []
        if isinstance(claim.get("claim_id"), str)
    }


def _claim_ids_for_positions(snapshot: dict, positions: list[Any]) -> list[str]:
    """Every claim id asserting one of these positions.

    A dispute is raised over a POSITION, which several candidates can assert
    (12 §B: B/C/D repeat the wrong claim). The verdict therefore governs every
    copy, so a downstream consumer can retire all of them.
    """
    _, ids_by_statement = _snapshot_index(snapshot)
    found: list[str] = []
    for position in positions:
        for claim_id in ids_by_statement.get(str(position)) or []:
            if claim_id not in found:
                found.append(claim_id)
    return found


def _statement_of(snapshot: dict, claim_id: str) -> str | None:
    for claim in snapshot.get("claims") or []:
        if claim.get("claim_id") == claim_id:
            statement = claim.get("statement")
            return statement if isinstance(statement, str) else None
    return None


def _persist_correction(run_dir: Path, correction: dict, report: DeepReport | None = None) -> None:
    payload = dict(correction)
    payload["record_hash"] = _record_hash(payload)
    try:
        _write_record(Path(run_dir) / "review" / "correction" / "correction.json", payload)
    except OSError as exc:
        # Same rule as challenges: an unpersisted correction means the review is
        # not complete (the record a reader depends on is missing).
        if report is not None:
            report.incomplete = True
            report.reason = (
                f"correction record could not be persisted ({exc.__class__.__name__}: {str(exc)[:120]})"
                " - Deep review incomplete"
            )


def _arbitrate_disputes(run_dir, report, ledger, judge_evaluator, anchors, *, snapshot) -> None:
    """R08 (R-T26): the Chief decides on EVIDENCE, never by counting votes.

    Judges are shown to the chief ANONYMOUSLY (no role/order). An evidence-
    backed minority opinion is preserved on each dispute (and persisted, I3).
    A non-unresolved verdict must cite verifiable anchors and a reason, else
    it is forced to unresolved. Without a real chief adapter — or when the
    panel is incomplete — every dispute stays unresolved with an HONEST reason
    (never "no chief" when a chief exists but was not consulted, M5).

    ``snapshot`` is the reviewed claim set: the chief's request carries its id,
    content hash and claims so the verdict is bound to the claims it decided.
    """
    judges_anon = [
        {
            "claim_id": claim_id,
            "support": verdict.get("support"),
            "sufficiency": verdict.get("sufficiency"),
            "evidence_refs": list(
                (verdict.get("supporting_refs") or []) + (verdict.get("counter_refs") or [])
            ),
            "rationale": verdict.get("reason"),
            "limitations": list(verdict.get("limitations") or []),
        }
        for claim_id, verdict in sorted((report.evidence_domain.get("claims") or {}).items())
    ]
    by_claim = {entry["claim_id"]: entry for entry in judges_anon}
    for dispute in report.disputes:
        entries = [
            by_claim[claim_id]
            for claim_id in _claim_ids_for_positions(snapshot, dispute.get("positions") or [])
            if claim_id in by_claim
        ]
        dispute["claim_verdicts"] = entries
        # Preserve every evidence-backed dissent: a professional verdict that
        # contradicts/insufficiently supports the claim is a recorded minority
        # view, not a vote that can override the chief.
        dispute["minority_opinions"] = [
            entry for entry in entries
            if entry["support"] in {"contradicted", "insufficient"} and entry["evidence_refs"]
        ]
    evaluator = judge_evaluator if getattr(judge_evaluator, "supports_chief", False) else None
    decisions: dict[str, dict] = {}
    skip_reason = None
    if evaluator is None:
        skip_reason = "no real chief adjudication available - unresolved (never fabricated)"
        # RC09: the chief is a required Deep role. Without it the disputes have
        # no authority to decide them, so the review cannot be complete. Keep an
        # earlier role failure as the primary reason (it is the root cause).
        report.incomplete = True
        report.reason = report.reason or "no real chief adapter configured - Deep review incomplete"
    elif not report.disputes:
        skip_reason = None
    elif report.incomplete:
        # M5: the panel is incomplete — say so, do not claim no chief existed.
        skip_reason = f"chief arbitration skipped - review panel incomplete ({report.reason or 'unknown reason'})"
    else:
        if not _charge_or_stop(run_dir, report, ledger, stage="the chief arbitration"):
            skip_reason = "budget reached before the chief arbitration - unresolved (never fabricated)"
        else:
            try:
                outcome = evaluator(
                    kind="chief",
                    role="chief",
                    disputes=[
                        {"dispute_id": d["dispute_id"], "positions": d["positions"],
                         "challenges": d.get("challenges") or [],
                         "claim_verdicts": d.get("claim_verdicts") or []}
                        for d in report.disputes
                    ],
                    judges=judges_anon,
                    run_dir=run_dir,
                    baseline=report.baseline,
                    snapshot_id=(snapshot or {}).get("snapshot_id"),
                    snapshot_sha256=(snapshot or {}).get("snapshot_sha256"),
                    claims=(snapshot or {}).get("claims") or [],
                ) or {}
            except Exception as exc:
                # I2: an unusable chief answer is a FAILED role, never "no chief".
                report.incomplete = True
                report.reason = f"chief produced no usable output: {str(exc)[:200]}"
                skip_reason = (
                    f"chief arbitration failed - unresolved (never fabricated): {str(exc)[:160]}"
                )
            else:
                for decision in outcome.get("resolutions") or []:
                    if isinstance(decision, dict) and isinstance(decision.get("dispute_id"), str):
                        decisions[decision["dispute_id"]] = decision
                missing = [
                    dispute["dispute_id"] for dispute in report.disputes
                    if dispute["dispute_id"] not in decisions
                ]
                if missing:
                    # 10 §4: a catch-all / partial answer cannot stand in for the
                    # disputes the chief never answered.
                    report.incomplete = True
                    report.reason = (
                        f"chief did not decide {len(missing)} dispute(s): "
                        + ", ".join(missing[:10])
                    )
    for dispute in report.disputes:
        # 10 §4 "禁 wildcard": every dispute needs its OWN verdict. A single
        # catch-all answer would let one resolution silently decide unrelated
        # disputes the chief never actually considered.
        decision = decisions.get(dispute["dispute_id"])
        resolution = "unresolved"
        reason = skip_reason or "no chief verdict for this dispute - unresolved (never fabricated)"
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
            # M2: the chief's own minority opinion is kept with the dispute.
            chief_minority = decision.get("minority_opinion")
            if isinstance(chief_minority, str) and chief_minority.strip():
                dispute["chief_minority_opinion"] = chief_minority
        arbitrate(
            run_dir,
            dispute_id=dispute["dispute_id"],
            # Append the next version: a re-reviewed run records a new verdict
            # instead of colliding with an earlier frozen one.
            version=None,
            resolution=resolution,
            reason=reason,
            evidence_refs=refs or None,
            # F8: bind WHICH claims this verdict governs and WHICH snapshot it
            # was decided against, so a `rejected` verdict can actually retire a
            # claim downstream ("拒绝项不得复活") and cannot be applied to a
            # snapshot the chief never saw.
            claim_ids=_claim_ids_for_positions(snapshot, dispute.get("positions") or []),
            snapshot_sha256=(snapshot or {}).get("snapshot_sha256"),
        )
    _persist_challenge_records(run_dir, report)
