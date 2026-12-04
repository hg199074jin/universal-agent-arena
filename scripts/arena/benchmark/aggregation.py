"""Phase R R11: unified aggregation core (single authority for CLI/Web/export).

Builds canonical fact rows from the authoritative sources (catalog + run
manifest events + frozen verdict/eligibility + usage + mappings + track
events) so CLI history, Web history/metrics and export_report never hand-fill
different inputs. Honest semantics:

- AWAITING_JUDGE is NOT business-complete (the business review is pending).
- Failed / missing / cancelled / timeout / crashed trials are NOT dropped —
  they appear with their real terminal status; unknown is never completed.
- Production and Controlled cohorts are mutually exclusive for one trial.
- TP = confirmed mappings whose point is IN the frozen oracle point set;
  FN = oracle - TP computed per COMPLETE evaluation only (pending never
  counts as FN or TP); unconfirmed mappings stay pending separately.
- Trend bucketing needs config_fingerprint + family + race_type + rule
  version + track version + week; a missing dimension never mixes buckets.
- Cost unknown is never 0; denominators/sample sizes/coverage shown.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

COMPLETE_EVAL_STATUSES = {"completed", "COMPLETED"}
METRIC_DEFINITION_VERSION = "1.0"
PENDING_EVAL_STATUSES = {"awaiting_judge", "AWAITING_JUDGE", "pending"}


def load_catalog_facts(root: Path) -> list[dict]:
    """Run index facts from the authoritative catalog (real states only)."""
    from ..storage.catalog import discover_runs

    facts = []
    for run in discover_runs(Path(root) / "runs"):
        manifest_path = Path(root) / "runs" / run["run_id"] / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, json.JSONDecodeError):
            manifest = {}
        state = manifest.get("state")
        facts.append(
            {
                "run_id": run["run_id"],
                "state": state,
                "business_complete": state in {"COMPLETED", "DELIVERED"},
                "workspace_type": manifest.get("workspace_type"),
                "strategy": manifest.get("strategy"),
                "tombstoned": bool(run.get("tombstoned")),
            }
        )
    return facts


def load_mappings(root: Path) -> list[dict]:
    """Active (append-only) mapping projections from the persistent store."""
    from .mappings import list_mappings

    return list_mappings(Path(root))


def resolve_oracle_points(root: Path) -> list[str]:
    """Frozen oracle point set derived from confirmed golden cases (the SINGLE
    resolution used by both CLI history and Web /history/metrics — R11 C3).

    N4 (round-3 review): a MISSING stream honestly means "no oracle" ([]), but
    a CORRUPT stream must never be silently mistaken for it — that would
    quietly disable false-positive accounting. CorruptStream propagates.
    """
    from ..runtime.events import CorruptStream
    from .golden import confirmed_oracle_points

    try:
        return confirmed_oracle_points(Path(root))
    except CorruptStream:
        raise
    except Exception:
        return []


def evaluate(
    root: Path,
    *,
    oracle_points: list[str] | None = None,
    cohort: str = "production",
) -> dict[str, Any]:
    """One aggregated evaluation over the frozen truth inputs.

    oracle_points is the FROZEN oracle point set; when omitted it is resolved
    from confirmed golden cases (same resolution for every surface). Recall is
    honestly N/A (never 0) when no oracle set exists or no verdicts exist.
    """
    from .metrics import MappingInput, unique_contribution

    raw = load_mappings(root)
    # Active projection: one row per mapping_id, taking its LATEST status
    # (the stream is append-only; older payloads must not resurface).
    latest: dict[str, dict] = {}
    for mapping in raw:
        latest[mapping["mapping_id"]] = mapping
    active = list(latest.values())

    if oracle_points is None:
        oracle_points = resolve_oracle_points(Path(root))
    has_oracle = bool(oracle_points)
    oracle = set(oracle_points)

    confirmed_points = {
        m["point_id"] for m in active
        if m.get("status") == "confirmed" and m.get("point_id")
    }
    # R11: TP = confirmed mappings whose point is IN the frozen oracle set.
    tp_points = confirmed_points & oracle
    tp = len(tp_points)
    # FP = frozen error units: rejected points + (confirmed points outside the
    # oracle set ONLY when an oracle set exists) + frozen false_claim units.
    # R11 C3: with no oracle set at all, "outside" is meaningless — a
    # confirmed mapping must never become a false positive.
    rejected_points = {
        m["point_id"] for m in active
        if m.get("status") == "rejected" and m.get("point_id")
    }
    false_claims = {
        m["false_claim_id"] for m in active
        if m.get("status") == "confirmed" and m.get("false_claim_id")
    }
    outside_confirmed = (confirmed_points - oracle) if has_oracle else set()
    fp = len(rejected_points | outside_confirmed | false_claims)
    # FN = oracle − TP, per COMPLETE evaluation only: without the frozen
    # oracle set recall is honestly N/A (never 0); a pending-only evaluation
    # (no confirmed/rejected verdicts) is incomplete — recall is N/A too.
    has_verdicts = any(
        m.get("status") in {"confirmed", "rejected"} for m in active
    )
    if not has_oracle or not has_verdicts:
        recall = None
        fn = None
    else:
        fn = len(oracle - tp_points)
        recall = (tp / (tp + fn)) if (tp + fn) else None
    pending = sum(
        1 for m in active
        if m.get("status") in {"proposed", "unresolved"}
    )
    mappings_in = [
        MappingInput(
            point_id=str(m.get("point_id") or ""),
            candidate=str(m.get("candidate") or ""),
            human_status=str(m.get("status") or "proposed"),
        )
        for m in active
        if m.get("point_id")
    ]
    contribution = unique_contribution(mappings_in)
    return {
        "metric_definition_version": "1.0",
        "cohort": cohort,
        "mappings_seen": len(raw),
        "active_mappings": len(active),
        "pending": pending,
        "tp": tp,
        "fp": fp,
        "unresolved": sum(
            1 for m in active if m.get("status") == "unresolved"
        ),
        "precision": (tp / (tp + fp)) if (tp + fp) else None,
        "recall": recall,
        "fn": fn,
        # N4 (round-3 review): "no_verdicts" must only claim when NO verdict
        # exists — confirmed mappings without an oracle set (tp=fp=0) are a
        # truth-coverage situation, not a missing-adjudication one.
        "status": (
            "ok" if (tp or fp)
            else "no_oracle" if has_verdicts
            else "no_verdicts"
        ),
        "unique_contribution": contribution,
        "statuses_present": sorted({m.get("status") for m in active}),
    }


def trend_buckets(facts: list[dict], mappings: list[dict]) -> list[dict]:
    """Real trend bucketing: only rows carrying EVERY dimension (a missing
    dimension never mixes buckets — and never crashes sorting on None)."""
    buckets: dict[tuple, list[dict]] = {}
    for fact in facts:
        key = (
            fact.get("config_fingerprint"),
            fact.get("task_family"),
            fact.get("race_type"),
            fact.get("rule_version"),
            fact.get("track_version"),
            fact.get("week"),
        )
        if any(dim is None or (isinstance(dim, str) and not dim.strip()) for dim in key):
            continue  # a missing dimension never mixes buckets
        buckets.setdefault(key, []).append(fact)
    return [
        {
            "bucket_key": list(key),
            "sample_size": len(rows),
            "complete": sum(1 for r in rows if r.get("business_complete")),
            "pending": sum(1 for r in rows if not r.get("business_complete")),
        }
        for key, rows in sorted(buckets.items())
    ]
