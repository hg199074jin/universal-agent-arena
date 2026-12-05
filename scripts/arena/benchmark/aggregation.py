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
#: 1.1: S15 changed the SEMANTICS, not just the shape. TP/FP/FN are now summed
#: over per-evaluation units, completeness comes from an explicit
#: EVALUATION_COMPLETED record, and FP counts confirmed false-claim units only
#: (a rejected mapping is no longer a false positive). A 1.0 number and a 1.1
#: number are therefore not comparable, which is why the version moves.
METRIC_DEFINITION_VERSION = "1.1"
PENDING_EVAL_STATUSES = {"awaiting_judge", "AWAITING_JUDGE", "pending"}


def load_catalog_facts(root: Path) -> list[dict]:
    """Canonical fact rows from the authoritative sources (S16).

    This used to index ``run["run_id"]`` on the strings ``discover_runs``
    returns, so it raised ``TypeError`` on the first registered run and was
    never called from any surface — the cohort split was a label on the output,
    not a filter on the facts.

    Facts come from the catalog + the run's own event stream, never from a
    stale ``manifest.state`` (R01 ``canonical_state``): a manifest left behind
    by a crash must not report a run as completed. Run terminal state is also
    NOT evaluation completeness — those are different questions and are
    reported separately.
    """
    from ..runtime.events import CorruptStream
    from ..runtime.lifecycle import canonical_state
    from ..storage.catalog import discover_runs

    runs_root = Path(root) / "runs"
    facts: list[dict] = []
    for run_id in discover_runs(runs_root):
        run_dir = runs_root / run_id
        manifest_path = run_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, json.JSONDecodeError):
            manifest = {}

        class _Run:  # minimal shape canonical_state needs
            pass

        probe = _Run()
        probe.run_dir = run_dir
        probe.manifest = manifest
        try:
            state = canonical_state(probe)
        except CorruptStream:
            # A corrupt chain is never silently reported as a normal state.
            state = "CORRUPT"
        usage = _run_usage(run_dir)
        facts.append(
            {
                "run_id": run_id,
                "state": state,
                "business_complete": state in {"COMPLETED", "DELIVERED"},
                "workspace_type": manifest.get("workspace_type"),
                "strategy": manifest.get("strategy"),
                "race_type": manifest.get("race_type"),
                "task_family": manifest.get("task_family"),
                "config_fingerprint": manifest.get("config_fingerprint"),
                "tombstoned": False,  # discover_runs already drops tombstoned runs
                "duration_seconds": usage.get("duration_seconds"),
                "cost_status": usage.get("cost_status"),
                "cost_usd": usage.get("cost_usd"),
            }
        )
    return facts


def _run_usage(run_dir: Path) -> dict:
    """Aggregate one run's usage records honestly.

    ``cost_status`` is only "actual" when every record is actual; otherwise the
    cost is unknown (null) and the status says which — an unknown cost is never
    reported as 0.
    """
    path = Path(run_dir) / "usage.jsonl"
    if not path.exists():
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    total_duration = 0.0
    saw_duration = False
    statuses: set[str] = set()
    cost_total = 0.0
    cost_complete = True
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        duration = record.get("duration_seconds")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            total_duration += float(duration)
            saw_duration = True
        status = str(record.get("cost_status") or "unknown")
        statuses.add(status)
        actual = record.get("cost_actual_usd")
        if isinstance(actual, (int, float)) and not isinstance(actual, bool):
            cost_total += float(actual)
        else:
            cost_complete = False
    if not statuses:
        return {"duration_seconds": None, "cost_status": "unknown", "cost_usd": None}
    if statuses == {"actual"} and cost_complete:
        cost_status, cost_usd = "actual", cost_total
    elif "actual" in statuses or "estimated" in statuses:
        # Partly known: report the status honestly and never a fabricated total.
        cost_status, cost_usd = "partial", None
    else:
        cost_status, cost_usd = "unknown", None
    return {
        "duration_seconds": total_duration if saw_duration else None,
        "cost_status": cost_status,
        "cost_usd": cost_usd,
    }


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


def _active_mappings(root: Path) -> list[dict]:
    """Active projection: one row per mapping_id, taking its LATEST status.

    The stream is append-only; an older payload for the same id must never
    resurface as a second fact.
    """
    latest: dict[str, dict] = {}
    for mapping in load_mappings(root):
        latest[mapping["mapping_id"]] = mapping
    return list(latest.values())


def _unit_key(mapping: dict) -> tuple[str, str, str, str, str, str]:
    """The evaluation unit a mapping belongs to (S15 / F-R08).

    An evaluation is per (track, trial, run, attempt, candidate, oracle
    version) — NOT global and not per trial alone. Two trials that both found
    the same oracle point are two independent samples; merging them silently
    halves the denominator and inflates nothing but the reader's confidence.
    Two production RUNS are the same case: production has no trial, so without
    the run in the key every production run collapsed into one unit — one run's
    completion was satisfied by ANOTHER run's confirmed mapping (reproduced),
    and two declared completions overwrote each other in the projection.
    """
    return (
        str(mapping.get("track_ref") or ""),
        str(mapping.get("trial") or ""),
        str(mapping.get("run_id") or ""),
        str(mapping.get("attempt_id") or ""),
        str(mapping.get("candidate") or ""),
        str(mapping.get("oracle_version") or ""),
    )


def _evaluate_unit(
    key: tuple[str, str, str, str, str, str],
    rows: list[dict],
    oracle: set[str],
    *,
    has_oracle: bool,
    completion: dict | None,
) -> dict:
    """Score ONE evaluation unit with honest denominators.

    ``complete`` comes from an EXPLICIT completion record, never from what the
    mappings happen to show (11 §1: "complete 只能由明确的完成动作产生"). Two
    failures came from inferring it:

    * a fully reviewed evaluation that found NOTHING left no mapping to observe,
      so the unit looked unreviewed and recall could never be 0;
    * a unit that happened to adjudicate every oracle point looked complete even
      though the reviewer had not finished with the claims.

    Without a completion the unit reports coverage and pending work, never FN
    or recall: "oracle 10 点、只人工确认 2 个" must read as null, not 20%.
    """
    confirmed = {r["point_id"] for r in rows if r.get("status") == "confirmed" and r.get("point_id")}
    rejected = {r["point_id"] for r in rows if r.get("status") == "rejected" and r.get("point_id")}
    adjudicated = confirmed | rejected
    # A completed evaluation carries the oracle it was completed against. Using
    # the caller's oracle instead would score FN against points the reviewer
    # never saw (and could report a "complete" unit with an inflated FN), so
    # the recorded denominator wins whenever there is a completion.
    completion_oracle = {
        str(point) for point in (completion or {}).get("oracle_points") or []
    }
    scoring_oracle = completion_oracle if completion_oracle else oracle
    has_oracle = has_oracle and bool(scoring_oracle)
    tp_points = confirmed & scoring_oracle if has_oracle else set()
    # FP counts frozen FALSE-CLAIM units only. A rejected mapping is an
    # adjudication that the claim does not match the point — it may be a
    # matching error, not a false claim, so it is not automatically a FP.
    false_claims = {
        r["false_claim_id"]
        for r in rows
        if r.get("status") == "confirmed" and r.get("false_claim_id")
    }
    outside_confirmed = (confirmed - scoring_oracle) if has_oracle else set()
    fp = len(false_claims | outside_confirmed)
    pending_points = len(scoring_oracle - adjudicated) if has_oracle else 0
    complete = bool(completion) and has_oracle
    if not has_oracle:
        status = "no_oracle"
    elif complete:
        status = "ok"
    elif adjudicated or rows:
        status = "incomplete"
    else:
        status = "no_verdicts"
    fn = (len(scoring_oracle) - len(tp_points)) if complete else None
    recall = (len(tp_points) / (len(tp_points) + fn)) if (complete and (len(tp_points) + fn)) else None
    precision = (len(tp_points) / (len(tp_points) + fp)) if (len(tp_points) + fp) else None
    track_ref, trial, run_id, attempt_id, candidate, oracle_version = key
    return {
        "track_ref": track_ref,
        "trial": trial,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "candidate": candidate,
        "oracle_version": oracle_version,
        "status": status,
        "complete": complete,
        "completion_actor": (completion or {}).get("completion_actor"),
        "completion_channel": (completion or {}).get("completion_channel"),
        "synthetic": bool((completion or {}).get("synthetic")),
        "oracle_source": "completion" if completion_oracle else "frozen",
        "tp": len(tp_points),
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "oracle_points": len(scoring_oracle),
        "adjudicated_points": len(adjudicated & scoring_oracle) if has_oracle else len(adjudicated),
        "pending_points": pending_points,
        "confirmed_points": sorted(confirmed),
        "rejected_points": sorted(rejected),
        "false_claims": sorted(false_claims),
        "mappings": len(rows),
    }


def _completions_by_unit(root: Path) -> dict[tuple[str, str, str, str, str, str], dict]:
    """Explicit completions keyed by evaluation unit (S15 / 11 §1).

    The key is the WHOLE evaluation identity, exactly as ``_unit_key`` builds it
    from a mapping. A shorter key made two production runs share one completion
    slot, so the later completion silently replaced the earlier one.
    """
    from .mappings import list_completed_evaluations

    by_unit: dict[tuple[str, str, str, str, str, str], dict] = {}
    for payload in list_completed_evaluations(Path(root)):
        key = payload.get("evaluation_key") or {}
        unit = (
            str(key.get("track_id") or ""),
            str(key.get("trial_id") or ""),
            str(key.get("run_id") or ""),
            str(key.get("attempt_id") or ""),
            str(key.get("candidate_id") or ""),
            str(key.get("oracle_version") or ""),
        )
        by_unit[unit] = payload
    return by_unit


def evaluate_units(
    root: Path,
    *,
    oracle_points: list[str] | None = None,
    cohort: str | None = None,
    scope: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Every evaluation unit, scored independently (S15 / F-R08).

    A completed evaluation with no mappings at all is still a unit: "完整评估
    无发现" must report FN=all / recall 0, which is impossible if the unit only
    exists when some mapping happens to exist.

    ``cohort``/``scope`` filter the units themselves (S16) — not the output
    label — so a caller asking for one cohort never receives the other's work.
    """
    root = Path(root)
    if oracle_points is None:
        oracle_points = resolve_oracle_points(root)
    oracle = set(oracle_points)
    has_oracle = bool(oracle)
    completions = _completions_by_unit(root)
    scope_set = {str(item) for item in scope} if scope is not None else None
    grouped: dict[tuple[str, str, str, str, str, str], list[dict]] = {}
    for mapping in _active_mappings(root):
        if cohort is not None and _cohort_of_mapping(mapping) != cohort:
            continue
        if scope_set is not None and not (
            str(mapping.get("run_id") or "") in scope_set
            or str(mapping.get("trial") or "") in scope_set
            or str(mapping.get("track_ref") or "") in scope_set
        ):
            continue
        grouped.setdefault(_unit_key(mapping), []).append(mapping)
    # A completion names the unit even when nothing was found.
    for unit, payload in completions.items():
        if cohort is not None and _cohort_of_completion(payload) != cohort:
            continue
        # scope authorizes run / trial / track ids; the unit carries all three,
        # so a scoped production session still sees its OWN completions (keying
        # only on track/trial dropped a run-only completion entirely).
        if scope_set is not None and not (
            unit[0] in scope_set or unit[1] in scope_set or unit[2] in scope_set
        ):
            continue
        grouped.setdefault(unit, [])
    units = [
        _evaluate_unit(
            key, rows, oracle, has_oracle=has_oracle, completion=completions.get(key)
        )
        for key, rows in grouped.items()
    ]
    units.sort(
        key=lambda unit: (
            unit["track_ref"], unit["trial"], unit["run_id"],
            unit["attempt_id"] or "", unit["candidate"], unit["oracle_version"],
        )
    )
    return units


def _cohort_of_mapping(mapping: dict) -> str:
    """Which cohort one mapping belongs to (S16).

    Production and Controlled are mutually exclusive: a controlled trial is
    identified by its track, a production run by its run_id with no track.
    A controlled trial executes IN a run, so carrying both ids stays controlled
    (the run is where it ran, never evidence of a production sample). A record
    with neither is reported as "unknown" rather than being folded into
    whichever cohort the caller asked for.
    """
    has_track = bool(str(mapping.get("track_ref") or "").strip())
    has_run = bool(str(mapping.get("run_id") or "").strip())
    if has_track and not has_run:
        return "track"
    if has_track and has_run:
        # A trial linked to a run is still a CONTROLLED sample — the run is
        # where it executed. It must not be counted as ordinary production.
        return "track"
    if has_run:
        return "production"
    return "unknown"


def _cohort_of_completion(payload: dict) -> str:
    key = payload.get("evaluation_key") or {}
    cohort = str(key.get("cohort") or "").strip()
    return cohort if cohort in {"production", "track"} else "unknown"


def evaluate(
    root: Path,
    *,
    oracle_points: list[str] | None = None,
    cohort: str = "production",
    scope: list[str] | None = None,
) -> dict[str, Any]:
    """One aggregated evaluation over the frozen truth inputs.

    ``cohort`` FILTERS the facts (S16): the previous implementation only
    relabelled the output, so "production" and "track" returned identical
    numbers. ``scope`` restricts to specific run/trial ids (a scoped Web
    session must only ever see its own authorized data).

    oracle_points is the FROZEN oracle point set; when omitted it is resolved
    from confirmed golden cases (same resolution for every surface). Recall is
    honestly N/A (never 0) when no oracle set exists or no verdicts exist.
    """
    from .metrics import MappingInput, unique_contribution

    if cohort not in {"production", "track"}:
        raise ValueError("cohort must be production or track")

    all_raw = load_mappings(root)
    all_active = _active_mappings(Path(root))
    scope_set = {str(item) for item in scope} if scope is not None else None

    def _in_scope(mapping: dict) -> bool:
        if scope_set is None:
            return True
        return (
            str(mapping.get("run_id") or "") in scope_set
            or str(mapping.get("trial") or "") in scope_set
            or str(mapping.get("track_ref") or "") in scope_set
        )

    # Cohort and scope are REAL filters over the authoritative records.
    raw = [m for m in all_raw if _cohort_of_mapping(m) == cohort and _in_scope(m)]
    active = [m for m in all_active if _cohort_of_mapping(m) == cohort and _in_scope(m)]
    unattributed = [
        m for m in all_active if _cohort_of_mapping(m) == "unknown" and _in_scope(m)
    ]

    if oracle_points is None:
        oracle_points = resolve_oracle_points(Path(root))
    has_oracle = bool(oracle_points)
    oracle = set(oracle_points)

    # S16: production facts come from the run catalog; the controlled cohort has
    # no production runs at all, so it reports no run facts rather than
    # borrowing production's.
    facts = []
    if cohort == "production":
        facts = [
            fact for fact in load_catalog_facts(Path(root))
            if scope_set is None or fact["run_id"] in scope_set
        ]

    # S15 / F-R08: score every evaluation unit on its own, then aggregate the
    # units. A point found by two trials is two true positives — a global set
    # would silently drop one and understate the work actually done. The same
    # cohort/scope filters are applied inside, so this list IS this cohort.
    units = evaluate_units(
        Path(root), oracle_points=list(oracle_points), cohort=cohort, scope=scope
    )
    complete_units = [unit for unit in units if unit["complete"]]
    tp = sum(unit["tp"] for unit in units)
    fp = sum(unit["fp"] for unit in units)
    # FN and recall exist only where EVERY contributing unit is complete. One
    # partially reviewed unit makes the aggregate recall unknowable, so it is
    # reported as None with the coverage that explains why.
    all_units_complete = bool(units) and len(complete_units) == len(units)
    fn = sum(unit["fn"] for unit in complete_units) if all_units_complete else None
    recall = (
        (tp / (tp + fn))
        if (all_units_complete and (tp + (fn or 0)))
        else None
    )
    pending_points = sum(unit["pending_points"] for unit in units)
    adjudicated_points = sum(unit["adjudicated_points"] for unit in units)

    confirmed_points = {
        m["point_id"] for m in active
        if m.get("status") == "confirmed" and m.get("point_id")
    }
    pending = sum(
        1 for m in active
        if m.get("status") in {"proposed", "unresolved"}
    )
    has_verdicts = any(
        m.get("status") in {"confirmed", "rejected"} for m in active
    )
    if not has_oracle:
        status = "no_oracle" if (has_verdicts or complete_units) else "no_verdicts"
    elif all_units_complete:
        status = "ok"
    elif units:
        status = "incomplete"
    else:
        # No unit exists at all: nothing has been reviewed. A completed
        # evaluation always creates a unit (even one that found nothing), so
        # this is genuinely "no verdicts", never a silent zero.
        status = "no_verdicts"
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
        "metric_definition_version": METRIC_DEFINITION_VERSION,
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
        # S15: the denominators behind the numbers above, stated explicitly.
        "units_total": len(units),
        "units_complete": len(complete_units),
        "oracle_points": len(oracle),
        "adjudicated_points": adjudicated_points,
        "coverage": {
            "pending_points": pending_points,
            "complete_units": len(complete_units),
            "incomplete_units": len(units) - len(complete_units),
        },
        "units": units,
        "status": status,
        "unique_contribution": contribution,
        "statuses_present": sorted({m.get("status") for m in active}),
        # S16: the facts behind the numbers, and what could NOT be attributed.
        # An unattributable record is listed, never silently folded into
        # whichever cohort the caller asked for.
        "facts": facts,
        "counts": {
            "runs": len(facts),
            "runs_complete": sum(1 for fact in facts if fact.get("business_complete")),
            "runs_failed": sum(
                1 for fact in facts
                if str(fact.get("state") or "").upper()
                in {"FAILED", "CANCELLED", "INTERRUPTED", "CRASHED", "CORRUPT"}
            ),
            "runs_unknown": sum(
                1 for fact in facts
                if str(fact.get("state") or "").upper()
                not in {
                    "COMPLETED", "DELIVERED", "FAILED", "CANCELLED",
                    "INTERRUPTED", "CRASHED", "CORRUPT",
                }
            ),
            "evaluations": len(units),
            "completed_evaluations": len(complete_units),
            "unattributed_mappings": len(unattributed),
        },
        "scope": sorted(scope_set) if scope_set is not None else None,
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
