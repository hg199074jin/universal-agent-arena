"""RC10 probe: full evaluation identity, oracle states, layer separation.

Run with the PRE-RC10 tree on PYTHONPATH (e.g. 5708fa4); every printed defect is
what the release-closure audit found. It uses only APIs present in both trees.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from arena.benchmark import comparison
from arena.benchmark.aggregation import evaluate
from arena.benchmark.mappings import (
    confirm_mapping,
    complete_evaluation,
    evaluation_key,
    propose_mapping,
)


def run(root: Path) -> dict:
    oracle = ["O1", "O2"]

    def propose(**overrides):
        fields = {
            "track_ref": "t1", "trial": "T1", "run_id": "r1",
            "candidate": "claude", "point_id": "O1", "oracle_version": "v1",
        }
        fields.update(overrides)
        return propose_mapping(root, **fields)

    v1 = propose()
    collision = None
    try:
        v2 = propose(oracle_version="v2")
    except Exception as exc:
        v2 = None
        collision = f"{type(exc).__name__}: {exc}"
    confirm_mapping(
        root, mapping_id=v1["mapping_id"], reviewer="human", channel="cli",
        reviewed_hash="h" * 16, reason="confirmed",
    )

    partial = evaluate(root, cohort="track", oracle_points=oracle)

    empty = None
    try:
        complete_evaluation(
            root,
            key=evaluation_key(
                cohort="track", track_id="t1", trial_id="T-empty",
                run_id="r-empty", candidate_id="claude", oracle_version="v1",
            ),
            oracle_points=[], reviewed_point_ids=[], confirmed_point_ids=[],
            confirmed_false_claim_ids=[], actor="human", channel="cli",
            reason="a human confirmed the oracle is empty",
        )
        # Isolate the completion's own unit; the partial mapping above is a
        # different unit and must not decide this probe.
        empty = evaluate(
            root, cohort="track", oracle_points=["O1"], scope=["r-empty"],
        )
    except Exception as exc:  # baseline may reject an empty completion outright
        empty = {"error": f"{type(exc).__name__}: {exc}"}

    run_dir = root / "layers-run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "findings": [{"finding_id": "F1", "statement": "O1 is true"}],
    }))
    normalized = comparison.normalize_arm(
        run_dir,
        oracle=(comparison.OraclePoint("O1", "O1 is true"),),
        false_claims=(),
    )
    return {
        "oracle_version_is_in_mapping_id": bool(v2) and v1["mapping_id"] != v2["mapping_id"],
        "propose_collision_across_oracle_versions": collision,
        "partial_evaluation": {
            "status": partial.get("status"),
            "precision": partial.get("precision"),
            "recall": partial.get("recall"),
        },
        "confirmed_empty_oracle": {
            "status": empty.get("status"),
            "oracle_state": empty.get("oracle_state"),
            "tp": empty.get("tp"),
            "fn": empty.get("fn"),
            "recall": empty.get("recall"),
            "error": empty.get("error"),
        },
        "normalizer_has_separate_layers": "layers" in normalized,
        "normalizer_returns_worker_raw_as_score_input": "layers" not in normalized,
    }


with tempfile.TemporaryDirectory() as tmp:
    print(json.dumps(run(Path(tmp)), ensure_ascii=False, indent=2))
