"""RC15: withdrawn claims must not enter the Evidence/Domain batch.

The Skill-acceptance run 20261206-040237-79b448e4 hit this real failure:

* the correction withdrew C:F-03, D:F1, D:F2 and D:F3;
* the Deep Evidence/Domain stage still put those withdrawn claims in its
  "required" list (it filtered only on a non-empty statement);
* the evaluator answered them "supported" from their true text, while the
  deterministic layer saw their empty (withdrawn) refs as unresolved;
* finalize then refused the entire review with "claims marked supported
  contradict deterministic evidence", so the run could never freeze.

A withdrawn claim is no longer part of the reviewed set. This test pins the
filter at the single batch boundary.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.budget import BudgetLedger
from arena.review.deep import DeepReport, _evidence_domain_stage


class WithdrawnClaimBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        (evidence / "anchors.json").write_text(json.dumps({
            "A1": {
                "anchor_id": "A1",
                "file_id": "f1",
                "locator_type": "text",
                "locator_payload": {"path": "input.md", "line_start": 1, "line_end": 1},
                "excerpt_or_value": "The total is 165.00.",
                "content_hash": "h",
                "source_hash": "s",
            }
        }))
        (evidence / "manifest-summary.json").write_text(json.dumps({
            "files": [{"file_id": "f1", "relative_path": "input.md", "columns": [], "type": "text"}],
        }))
        baseline = self.run_dir / "review" / "baseline"
        baseline.mkdir(parents=True)
        (baseline / "baseline.json").write_text(json.dumps({"baseline_hash": "b1"}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_withdrawn_claim_is_not_required_or_sent_to_the_evaluator(self):
        snapshot = {
            "snapshot_id": "S1",
            "snapshot_sha256": "abc",
            "claims": [
                {
                    "claim_id": "K1", "statement": "The total is 165.00.",
                    "status": "accepted", "kind": "fact",
                    "evidence_refs": [{"anchor_id": "A1"}],
                },
                {
                    "claim_id": "K2", "statement": "A statement the correction withdrew.",
                    "status": "withdrawn", "kind": "fact",
                    "evidence_refs": [],
                },
            ],
        }
        seen: list[str] = []

        def evaluator(*, kind, role, run_dir, rubric, rubric_hash, claims,
                      baseline, snapshot_id, snapshot_sha256):
            seen.extend(claim["claim_id"] for claim in claims)
            return {"claims": [
                {
                    "claim_id": claim["claim_id"],
                    "support": "supported",
                    "sufficiency": "sufficient",
                    "reason": "the frozen anchor states it",
                    "supporting_refs": ["A1"],
                    "counter_refs": [],
                    "limitations": [],
                }
                for claim in claims
            ]}

        report = DeepReport()
        report.baseline = {"rubric_hash": "r1"}
        ledger = BudgetLedger(planned_logical_calls=11, hard_cap=12)
        _evidence_domain_stage(
            self.run_dir, report, ledger, evaluator, snapshot,
            {"rubric_id": "test", "version": "1"}, anchors={"A1"},
        )

        self.assertEqual(seen, ["K1"])
        self.assertEqual(report.evidence_domain["claims_required"], ["K1"])
        self.assertEqual(report.evidence_domain["claims_answered"], ["K1"])
        self.assertNotIn("K2", report.evidence_domain["claims"])


class MixedReferenceTests(unittest.TestCase):
    """Deep finalize: the reviewed snapshot's refs are the authority.

    Real Skill run 20261206-042522: the raw B:F-002 finding cited the valid
    data row plus a non-existent header-row anchor. The ClaimSnapshot carried
    only the valid row, the AI evaluator supported the claim from it, and the
    deterministic layer still said ``unresolved`` because of the extra raw ref.
    Finalize must not block a claim whose SNAPSHOT refs all verified, while a
    ghost ref that survives INTO the snapshot must still block.
    """

    def _run_dir(self) -> Path:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        run_dir = Path(tmp.name)
        review = run_dir / "review"
        review.mkdir()
        (review / "report.json").write_text(json.dumps({
            "completed": False,
            "incomplete": True,
            "deterministic_failure": False,
            "evidence_domain": {
                "deterministic": {
                    "claims": [{
                        "claim_id": "B:F-002",
                        "status": "unresolved",
                        "checks": [{"anchor_id": "A1", "status": "verified"}],
                        "rejected_refs": [],
                        "unresolved_refs": [{"anchor_id": None, "reason": "unresolved"}],
                    }]
                },
                "candidates": ["A"],
                "claims_required": ["B:F-002"],
                "claims_answered": [],
                "unsupported_citations": [],
                "uncovered_claims": [],
                "ref_checks": 1,
                "tool_rounds": 1,
            },
        }))
        return run_dir

    def _report(self, snapshot_refs, deterministic_status="unresolved"):
        report = DeepReport()
        report.snapshot_v2 = {
            "snapshot_sha256": "s",
            "claims": [{
                "claim_id": "B:F-002",
                "status": "accepted",
                "evidence_refs": [{"anchor_id": ref} for ref in snapshot_refs],
            }],
        }
        report.evidence_domain = {
            "claims_required": ["B:F-002"],
            "claims_answered": ["B:F-002"],
            "claims": {
                "B:F-002": {
                    "claim_id": "B:F-002",
                    "support": "supported",
                    "sufficiency": "sufficient",
                    "supporting_refs": [snapshot_refs[0]] if snapshot_refs else [],
                    "counter_refs": [],
                    "reason": "the valid row supports it",
                    "limitations": [],
                    "source": "evidence_domain_evaluator",
                }
            },
            "refused_claims": [],
            "uncovered_claims": [],
            "evaluator_source": "http_api",
        }
        report.incomplete = False
        report.completed = True
        report.reason = None
        return report

    def test_extra_raw_ref_does_not_block_a_snapshot_backed_claim(self):
        from arena.review.evidence import finalize_deep_review

        report = finalize_deep_review(self._run_dir(), self._report(["A1"]))
        self.assertTrue(report["completed"], report.get("reason"))
        self.assertEqual(report["evidence_domain"]["unsupported_citations"], [])

    def test_ghost_ref_that_survives_into_the_snapshot_still_blocks(self):
        from arena.review.evidence import finalize_deep_review

        run_dir = self._run_dir()
        path = run_dir / "review" / "report.json"
        payload = json.loads(path.read_text())
        payload["evidence_domain"]["deterministic"]["claims"][0] = {
            "claim_id": "B:F-002",
            "status": "unresolved",
            "checks": [],
            "rejected_refs": [],
            "unresolved_refs": [{"anchor_id": "GHOST", "reason": "unresolved"}],
        }
        path.write_text(json.dumps(payload))
        report = finalize_deep_review(run_dir, self._report(["GHOST"]))
        self.assertFalse(report["completed"])
        self.assertIn("B:F-002", report["evidence_domain"]["unsupported_citations"])


if __name__ == "__main__":
    unittest.main()
