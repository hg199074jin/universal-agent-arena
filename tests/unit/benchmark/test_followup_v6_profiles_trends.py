"""S17 / F-R07: real profiles, trends, leaderboard and one report entry.

The defect this slice closes: ``metrics.py`` carried a second score model
(``MetricsInput``/``snapshot``) with 1.0 formulas, the trend helper needed six
dimensions no fact producer ever wrote, and ``backup.export_report`` counted
CONFIRMED GOLDEN CASES as if they were candidate findings (with the human
reviewer as the "candidate"). The three surfaces could therefore report three
different truths while all appearing to work.

The contract (05 §3, 11 §21):
- profiles/leaderboard/trends come from the SAME facts and units as the cohort
  numbers, keyed by config_fingerprint + family + race_type + rule version +
  track version (+ workspace/strategy, which decide comparability);
- ranking needs COMPLETE evaluations — 30 launches and 1 valid sample is not a
  sample of 30 — and only inside a comparable group;
- a trend bucket needs every dimension AND the week; a missing one never mixes;
- export/CLI/Web call ONE evaluation entry; sanitization touches display fields
  only, so the numbers stay identical;
- a metric-version upgrade archives the old report instead of overwriting it;
- tombstoning a case invalidates its points instead of turning correct work into
  a false positive.
"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark import aggregation
from arena.benchmark.aggregation import build_leaderboard, build_profiles, evaluate
from arena.benchmark.backup import export_report
from arena.benchmark.golden import _oracle_content_hash, confirm, propose, tombstone
from arena.benchmark.mappings import (
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    propose_mapping,
)
from arena.runtime.events import append
from arena.storage.catalog import register_run
import os


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _golden_case(self, case_id="case-a", *, task_family="bank-recon", claim="ledger ties"):
        record = propose(
            self.root, case_id=case_id, version="1.0", input_hash="a" * 64,
            oracle_version="v1", split="dev", claim=claim, task_family=task_family,
        )
        confirm(
            self.root, case_id=case_id, version="1.0", redaction_confirmed=True,
            authorization_ref="auth-1", reason="reviewed",
            oracle_reviewed_hash=_oracle_content_hash(record),
            channel="cli_tty", actor="human", human_reviewer="operator-42",
        )
        return f"{case_id}@1.0"

    def _register_run(
        self,
        run_id,
        *,
        state="COMPLETED",
        strategy="race",
        race_type="Mission",
        workspace_type="Document",
        task_family=None,
        workers=None,
        blind_state="SEALED",
        blind_map=None,
        scorecard=None,
    ):
        run_dir = self.root / "runs" / run_id
        run_dir.mkdir(parents=True)
        created = append(
            run_dir / "events.jsonl", "RUN_CREATED", {"x": 1},
            idempotency_key=f"created:{run_id}", run_id=run_id,
        )
        if state != "CREATED":
            append(
                run_dir / "events.jsonl", "RUN_STATE_CHANGED", {"to": state},
                idempotency_key=f"state:{run_id}", run_id=run_id,
            )
        manifest = {
            "run_id": run_id,
            "run_state": state,
            "state": state,
            "strategy": strategy,
            "race_type": race_type,
            "workspace_type": workspace_type,
            "task_family": task_family,
            "blind_state": blind_state,
            "workers": workers or {},
        }
        _write(run_dir / "manifest.json", manifest)
        if blind_map is not None:
            _write(run_dir / "blind-map.json", blind_map)
        if scorecard is not None:
            judge = run_dir / "judge"
            judge.mkdir()
            scorecard_path = judge / "scorecard.json"
            _write(scorecard_path, scorecard)
            _write(judge / "freeze.json", {
                "scorecard_sha256": hashlib.sha256(scorecard_path.read_bytes()).hexdigest(),
            })
        register_run(
            self.root / "runs", run_id=run_id, create_key=f"ck:{run_id}",
            initial_event_hash=created.event["sha256"], controlled_path=run_id,
        )
        return run_dir

    def _confirm_point(self, *, run_id, candidate, point_id, trial="", track="",
                       case_id="case-a", track_version=None):
        mapping = propose_mapping(
            self.root, track_ref=track, trial=trial, run_id=run_id,
            candidate=candidate, point_id=point_id, oracle_version="v1",
            case_id=case_id, track_version=track_version,
        )
        return confirm_mapping(
            self.root, mapping_id=mapping["mapping_id"], reviewer="human",
            channel="cli", reviewed_hash="h" * 16, reason="matches the point",
        )

    def _complete_track(self, *, track_id, track_version, trial_id, run_id, candidate,
                        case_id, oracle, confirmed):
        return complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="track", track_id=track_id, track_version=track_version,
                trial_id=trial_id, run_id=run_id, candidate_id=candidate,
                oracle_version="v1", case_id=case_id,
            ),
            oracle_points=oracle,
            reviewed_point_ids=oracle,
            confirmed_point_ids=confirmed,
            confirmed_false_claim_ids=[],
            actor="human",
            channel="cli",
            reason="reviewed every oracle point",
        )

    def _complete(self, *, run_id, candidate, case_id="case-a", oracle, confirmed):
        return complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="production", run_id=run_id, candidate_id=candidate,
                oracle_version="v1", case_id=case_id,
            ),
            oracle_points=oracle,
            reviewed_point_ids=oracle,
            confirmed_point_ids=confirmed,
            confirmed_false_claim_ids=[],
            actor="human",
            channel="cli",
            reason="reviewed every oracle point",
        )

    @staticmethod
    def _worker(model="stepfun/step-5[1m]", *, cli="2.1.327", status="SUCCESS", seconds=10.0, tokens=100):
        return {
            "status": status,
            "eligible": status == "SUCCESS",
            "elapsed_seconds": seconds,
            "usage": {"total_tokens": tokens},
            "model_evidence": {
                "observed": {"model": model, "provider": "firstParty", "source": "cli_envelope"},
                "requested": {"model": None, "effort": None, "source": "inherit"},
            },
            "capability": {"version": cli},
        }


class ProfileTests(_Base):
    def setUp(self):
        super().setUp()
        self.point = self._golden_case()
        self._register_run("run-claude", workers={"claude": self._worker()})
        self._register_run("run-codex", workers={"codex": self._worker(model=None, cli="codex-cli 0.170.0")})
        # claude found it; codex did not
        self._confirm_point(run_id="run-claude", candidate="claude", point_id=self.point)
        self._complete(run_id="run-claude", candidate="claude", oracle=[self.point], confirmed=[self.point])
        self._complete(run_id="run-codex", candidate="codex", oracle=[self.point], confirmed=[])

    def test_profiles_report_real_quality_per_candidate(self):
        result = evaluate(self.root, cohort="production")
        profiles = {row["agent"]: row for row in result["profiles"]}

        claude = profiles["claude"]
        self.assertEqual(claude["tp"], 1)
        self.assertEqual(claude["fp"], 0)
        self.assertEqual(claude["fn"], 0)
        self.assertAlmostEqual(claude["recall"], 1.0)
        self.assertEqual(claude["evaluable_samples"], 1)

        codex = profiles["codex"]
        self.assertEqual(codex["tp"], 0)
        self.assertEqual(codex["fn"], 1)
        self.assertEqual(codex["recall"], 0.0)

    def test_profile_key_uses_frozen_facts_and_lists_what_is_missing(self):
        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")

        self.assertEqual(claude["comparison"]["task_family"], "bank-recon")
        self.assertEqual(claude["comparison"]["race_type"], "Mission")
        self.assertTrue(claude["comparison"]["config_fingerprint"].startswith("cfg"))
        # A plain race persists no scoring-rule version, so it stays unknown and
        # the row is NOT ranked — the profile never invents a default.
        self.assertIn("rule_version", claude["missing_dimensions"])
        self.assertFalse(claude["comparable"])

    def test_runtime_and_cost_come_from_the_run_with_unknowns_labelled(self):
        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")

        self.assertEqual(claude["runtime"]["attempts"], 1)
        self.assertEqual(claude["runtime"]["attempts_failed"], 0)
        self.assertAlmostEqual(claude["runtime"]["duration_seconds"], 10.0)
        self.assertEqual(claude["runtime"]["tokens"], 100)
        # No usage record exists: cost is UNKNOWN, never 0.
        self.assertEqual(claude["runtime"]["run_cost"]["status"], "unknown")
        self.assertIsNone(claude["runtime"]["run_cost"]["usd"])
        self.assertEqual(claude["runtime"]["run_cost"]["unknown_runs"], 1)

    def test_launches_are_not_samples(self):
        # 12 more runs in the SAME comparison context, one completion: the
        # evaluable sample count is 1, never 13.
        for index in range(12):
            self._register_run(
                f"run-extra-{index}",
                task_family="bank-recon",
                workers={"claude": self._worker()},
            )
        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")
        self.assertEqual(claude["runtime"]["runs"], 13)
        self.assertEqual(claude["evaluable_samples"], 1)
        entry = next(row for row in result["leaderboard"] if row["agent"] == "claude")
        self.assertIsNone(entry["rank"])
        self.assertIn(entry["reason"], {"insufficient_evaluable_samples", "comparison_dimensions_missing"})

    def test_unique_contribution_is_cohort_level(self):
        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")
        self.assertEqual(claude["unique_contribution"]["unique_points"], 1)
        self.assertEqual(claude["unique_contribution"]["denominator"], 1)


class CohortIsolationInProfilesTests(_Base):
    """S16/S17: profiles and trends belong to ONE cohort's runs.

    A browser check of the History page showed the track cohort listing the
    trial AND an ordinary production run's worker in its profiles: the run
    enrichment pass saw the whole catalog. A cohort payload that contains the
    other cohort's attempts is the same leak S16 removed from the numbers, only
    one level down.
    """

    def test_track_profiles_exclude_ordinary_production_runs(self):
        from arena.benchmark.track import create_track, create_trial

        point = self._golden_case(case_id="case-a")
        self._register_run("run-prod", workers={"claude": self._worker()})
        create_track(
            self.root, track_id="t1", version="1.0",
            case_refs=[{
                "case_id": "case-a", "version": "1.0",
                "input_hash": "a" * 64, "oracle_version": "v1",
            }],
            rubric="r", acceptance="a", trial_policy={"budget": 1, "seed": 1},
        )
        self._register_run("run-trial", workers={"claude": self._worker()})
        trial = create_trial(
            self.root, track_id="t1", version="1.0", case_id="case-a",
            run_id="run-trial", status="completed",
        )
        self._confirm_point(
            track="t1", trial=trial["trial_id"], run_id="run-trial",
            candidate="claude", point_id=point, track_version="1.0",
        )
        self._complete_track(
            track_id="t1", track_version="1.0", trial_id=trial["trial_id"],
            run_id="run-trial", candidate="claude", case_id="case-a",
            oracle=[point], confirmed=[point],
        )

        controlled = evaluate(self.root, cohort="track")
        production = evaluate(self.root, cohort="production")

        self.assertTrue(controlled["profiles"])
        for profile in controlled["profiles"]:
            self.assertEqual(
                {sample["run_id"] for sample in profile["samples"]}, {"run-trial"},
                "the track cohort carried another cohort's run",
            )
            self.assertEqual(profile["runtime"]["runs"], 1)
        for profile in production["profiles"]:
            self.assertNotEqual(
                {sample["run_id"] for sample in profile["samples"]}, {"run-trial"},
            )
            self.assertNotIn(
                "run-trial", {sample["run_id"] for sample in profile["samples"]},
                "the production cohort carried a controlled trial's run",
            )

    def test_track_trends_only_use_trial_linked_runs(self):
        from arena.benchmark.track import create_track, create_trial

        point = self._golden_case(case_id="case-a")
        self._register_run("run-prod", workers={"claude": self._worker()})
        create_track(
            self.root, track_id="t1", version="1.0",
            case_refs=[{
                "case_id": "case-a", "version": "1.0",
                "input_hash": "a" * 64, "oracle_version": "v1",
            }],
            rubric="r", acceptance="a", trial_policy={"budget": 1, "seed": 1},
        )
        self._register_run("run-trial", workers={"claude": self._worker()})
        trial = create_trial(
            self.root, track_id="t1", version="1.0", case_id="case-a",
            run_id="run-trial", status="completed",
        )
        self._confirm_point(
            track="t1", trial=trial["trial_id"], run_id="run-trial",
            candidate="claude", point_id=point, track_version="1.0",
        )
        self._complete_track(
            track_id="t1", track_version="1.0", trial_id=trial["trial_id"],
            run_id="run-trial", candidate="claude", case_id="case-a",
            oracle=[point], confirmed=[point],
        )

        controlled = evaluate(self.root, cohort="track")
        production = evaluate(self.root, cohort="production")

        self.assertEqual(len(controlled["trends"]), 1)
        self.assertEqual(controlled["trends"][0]["comparison"]["track_version"], "1.0")
        self.assertEqual(production["trends"], [])


class LeaderboardGateTests(unittest.TestCase):
    """The gate/tie rules as pure functions — no fixture can hide a wrong rule."""

    def _profile(self, agent, *, precision, evaluable, comparable=True, missing=()):
        return {
            "agent": agent,
            "comparison": {},
            "comparison_signature": "ckX",
            "comparable": comparable,
            "missing_dimensions": list(missing),
            "evaluable_samples": evaluable,
            "precision": precision,
            "recall": None,
        }

    def test_thirty_launches_one_valid_sample_is_not_ranked(self):
        rows = build_leaderboard([
            self._profile("claude", precision=0.9, evaluable=1),
            self._profile("codex", precision=0.5, evaluable=40),
        ])
        # Only one candidate passes the gate, so there is no peer to rank
        # against; both rows state why they are not ranked.
        by_agent = {row["agent"]: row for row in rows}
        self.assertEqual(by_agent["claude"]["reason"], "insufficient_evaluable_samples")
        self.assertIsNone(by_agent["codex"]["rank"])
        self.assertEqual(by_agent["codex"]["reason"], "no_peer_in_group")

    def test_ranking_is_deterministic_and_precision_first(self):
        rows = build_leaderboard([
            self._profile("claude", precision=0.8, evaluable=40),
            self._profile("codex", precision=0.95, evaluable=40),
            self._profile("agy", precision=0.8, evaluable=50),
        ])
        ranked = [row for row in rows if row["rank"]]
        self.assertEqual([row["agent"] for row in ranked], ["codex", "agy", "claude"])
        self.assertEqual([row["rank"] for row in ranked], [1, 2, 3])

    def test_incomplete_comparison_never_ranks(self):
        rows = build_leaderboard([
            self._profile("claude", precision=0.9, evaluable=40, comparable=False,
                          missing=["rule_version"]),
            self._profile("codex", precision=0.9, evaluable=40, comparable=False,
                          missing=["rule_version"]),
        ])
        self.assertTrue(all(row["rank"] is None for row in rows))
        self.assertTrue(all(row["reason"] == "comparison_dimensions_missing" for row in rows))
        self.assertTrue(all("rule_version" in row["missing_dimensions"] for row in rows))


class FormalRaceTests(_Base):
    def _race(self, *, blind_state="REVEALED", winner="B", tamper=False):
        scorecard = {
            "winner": winner,
            "scores": {"B": 90, "C": 70},
            "quorum": {"ranking_allowed": True, "partial_quorum": False},
        }
        scorecard_path = self.root / "probe-scorecard.json"
        _write(scorecard_path, scorecard)
        self._register_run(
            "run-race",
            blind_state=blind_state,
            blind_map={"B": "claude", "C": "codex"},
            scorecard=scorecard,
        )
        if tamper:
            _write(self.root / "runs" / "run-race" / "judge" / "scorecard.json",
                   {"winner": "C", "scores": {"B": 10, "C": 99},
                    "quorum": {"ranking_allowed": True}})

    def test_winner_and_loser_come_from_the_frozen_scorecard(self):
        self._race()
        point = self._golden_case()
        for candidate in ("claude", "codex"):
            self._confirm_point(run_id="run-race", candidate=candidate, point_id=point)
            self._complete(
                run_id="run-race", candidate=candidate, oracle=[point], confirmed=[point],
            )
        result = evaluate(self.root, cohort="production")
        by_agent = {row["agent"]: row for row in result["profiles"]}

        self.assertEqual(by_agent["claude"]["formal"]["wins"], 1)
        self.assertEqual(by_agent["claude"]["formal"]["decided"], 1)
        self.assertAlmostEqual(by_agent["claude"]["formal"]["win_rate"], 1.0)
        self.assertEqual(by_agent["codex"]["formal"]["wins"], 0)
        self.assertAlmostEqual(by_agent["codex"]["formal"]["win_rate"], 0.0)

    def test_a_sealed_blind_map_yields_no_attribution(self):
        self._race(blind_state="SEALED")
        point = self._golden_case()
        self._confirm_point(run_id="run-race", candidate="claude", point_id=point)
        self._complete(run_id="run-race", candidate="claude", oracle=[point], confirmed=[point])

        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")
        self.assertIsNone(claude["formal"]["win_rate"])
        self.assertEqual(claude["formal"]["decided"], 0)

    def test_a_tampered_scorecard_is_not_truth(self):
        self._race(tamper=True)
        facts = aggregation.load_catalog_facts(self.root)
        verdict = facts[0]["frozen_verdict"]
        self.assertFalse(verdict["verified"])

        point = self._golden_case()
        self._confirm_point(run_id="run-race", candidate="claude", point_id=point)
        self._complete(run_id="run-race", candidate="claude", oracle=[point], confirmed=[point])
        result = evaluate(self.root, cohort="production")
        claude = next(row for row in result["profiles"] if row["agent"] == "claude")
        self.assertIsNone(claude["formal"]["win_rate"])


class TrendTests(_Base):
    def test_trend_bucket_carries_real_sums_and_its_own_week(self):
        point = self._golden_case()
        self._register_run("run-a", workers={"claude": self._worker()})
        self._confirm_point(run_id="run-a", candidate="claude", point_id=point)
        self._complete(run_id="run-a", candidate="claude", oracle=[point], confirmed=[point])

        result = evaluate(self.root, cohort="production")

        self.assertEqual(len(result["trends"]), 1, result["limitations"])
        bucket = result["trends"][0]
        self.assertRegex(bucket["week"], r"^\d{4}-W\d{2}$")
        self.assertEqual(bucket["sample_size"], 1)
        self.assertEqual(bucket["evaluable_samples"], 1)
        self.assertEqual(bucket["tp"], 1)
        self.assertEqual(bucket["fp"], 0)
        self.assertEqual(bucket["formal"]["decided"], 0)
        self.assertTrue(any("small bucket" in note for note in bucket["notes"]))

    def test_an_uncomparable_unit_is_omitted_with_the_reason(self):
        # No golden case -> no task_family and no oracle point, so the unit can
        # never enter a bucket, and the limitation names the dimension.
        self._register_run("run-a", workers={"claude": self._worker()})
        self._complete(
            run_id="run-a", candidate="claude", case_id="", oracle=[], confirmed=[],
        )
        result = evaluate(self.root, cohort="production")
        self.assertEqual(result["trends"], [])
        self.assertTrue(
            any("task_family" in line and "omitted" in line for line in result["limitations"]),
            result["limitations"],
        )


class ReportParityTests(_Base):
    def setUp(self):
        super().setUp()
        point = self._golden_case()
        self._register_run("run-claude", workers={"claude": self._worker()})
        self._confirm_point(run_id="run-claude", candidate="claude", point_id=point)
        self._complete(
            run_id="run-claude", candidate="claude", oracle=[point], confirmed=[point],
        )

    def test_report_numbers_equal_the_aggregation_numbers(self):
        evaluation = evaluate(self.root, cohort="production")
        report = export_report(self.root, cohort="production")
        metrics = report["metrics"]

        self.assertEqual(metrics["quality"], evaluation["quality"])
        self.assertEqual(metrics["counts"], evaluation["counts"])
        self.assertEqual(len(metrics["profiles"]), len(evaluation["profiles"]))
        self.assertEqual(metrics["profiles"][0]["tp"], evaluation["profiles"][0]["tp"])
        self.assertEqual(metrics["trends"], evaluation["trends"])
        self.assertEqual(report["metric_definition_version"], "1.3")

    def test_sanitization_masks_the_human_actor_only(self):
        report = export_report(self.root, cohort="production")
        serialized = json.dumps(report)
        self.assertNotIn("operator-42", serialized)  # golden case reviewer
        actor = report["metrics"]["units"][0]["completion_actor"]
        salt = report["sanitization"]["alias_salt"]
        self.assertEqual(
            actor, hashlib.sha256((salt + "human").encode()).hexdigest()[:12],
        )

    def test_a_metric_version_upgrade_archives_the_previous_report(self):
        path = self.root / "benchmark" / "reports" / "report-production.json"
        _write(path, {"metric_definition_version": "1.1", "cohort": "production",
                      "metrics": {"quality": {"tp": 99}}})
        report = export_report(self.root, cohort="production")

        self.assertEqual(report["metric_definition_version"], "1.3")
        archived = list((path.parent / "archive").glob("report-production-1.1-*.json"))
        self.assertEqual(len(archived), 1, "the 1.1 report was silently overwritten")
        self.assertEqual(json.loads(archived[0].read_text())["metric_definition_version"], "1.1")

    def test_the_cli_report_export_is_the_same_entry(self):
        import subprocess
        import os
        import sys

        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[3] / "scripts" / "arena.py"),
             "report", "export", "--cohort", "production", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=Path(__file__).resolve().parents[3],
            env={"PYTHONPATH": "scripts", "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        summary = json.loads(proc.stdout)
        self.assertEqual(summary["tp"], 1)
        self.assertEqual(summary["metric_definition_version"], "1.3")
        self.assertTrue((self.root / "benchmark" / "reports" / "report-production.json").is_file())


class TombstoneInvalidationTests(_Base):
    def test_a_tombstoned_point_is_invalidated_not_a_false_positive(self):
        point = self._golden_case(case_id="case-t")
        self._register_run("run-a", workers={"claude": self._worker()})
        self._confirm_point(run_id="run-a", candidate="claude", point_id=point,
                            case_id="case-t")
        self._complete(run_id="run-a", candidate="claude", case_id="case-t",
                       oracle=[point], confirmed=[point])

        tombstone(
            self.root, case_id="case-t", version="1.0",
            authorization_ref="auth-2", reason="case retracted",
        )
        result = evaluate(self.root, cohort="production")

        self.assertEqual(result["tp"], 0)
        self.assertEqual(
            result["fp"], 0,
            "a retracted case turned the candidate's correct work into a false positive",
        )
        self.assertEqual(result["quality"]["coverage"]["invalidated_points"], 1)
        self.assertTrue(any("invalidated" in line for line in result["limitations"]))


if __name__ == "__main__":
    unittest.main()
