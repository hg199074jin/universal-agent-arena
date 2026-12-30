"""Phase R / R04 + RC09: Deep professional verdicts come from a REAL source.

RED first (audit anchor 5232758): run_deep_review fabricated
``scores={"accuracy": float(len(report.judges) * 10)}`` from the judge count.

RC09 replaces the four-scorecard panel with ONE Evidence/Domain batch over the
post-correction ClaimSnapshot. The invariant under test is unchanged: support /
sufficiency verdicts must come from a real evaluator (or an explicitly injected
test double) with provenance, are bound to the reviewed claim set, and are never
derived from call order.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.deep import run_deep_review

POSITION = "The ledger total is 165.00."


def _seed(root: Path) -> Path:
    run_dir = root / "run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
        "A1": {
            "file_id": "f1", "locator": "p1",
            "excerpt_or_value": POSITION,
        },
    }))
    (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
        "input_snapshot_id": "snap-1",
        "files": [{
            "file_id": "f1", "relative_path": "input.md",
            "sha256": "a" * 64, "parse_status": "parsed", "type": "markdown",
        }],
        "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "pass", "layer": "L1"}],
        "extractor_version": "1.0",
    }))
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "summary": "ok",
        "findings": [{
            "finding_id": "F-1", "statement": POSITION,
            "evidence_refs": [{"anchor_id": "A1"}],
        }],
    }))
    (run_dir / "task.md").write_text("# task\n")
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": "run", "config": {}}))
    return run_dir


class _Verdicts:
    """Protocol-level fake: one ED batch plus the required challenger/chief."""

    supports_challenges = True
    supports_correction = True
    supports_chief = True

    def __init__(self, support: str = "supported"):
        self.support = support
        self.calls = []

    def __call__(self, *, role=None, kind="judge", **kw):
        self.calls.append((kind, kw))
        if kind == "challenger":
            return {"challenges": []}
        if kind == "evidence_domain":
            return {"claims": [{
                "claim_id": claim.get("claim_id"),
                "support": self.support,
                "sufficiency": "sufficient" if self.support == "supported" else "insufficient",
                "supporting_refs": ["A1"] if self.support == "supported" else [],
                "reason": "A1 states the total" if self.support == "supported" else "A1 does not establish it",
            } for claim in kw.get("claims") or []]}
        if kind == "correction":
            return {"action": "none"}
        if kind == "chief":
            return {"resolutions": [
                {"dispute_id": dispute.get("dispute_id"), "resolution": "unresolved",
                 "reason": "no decisive evidence"}
                for dispute in kw.get("disputes") or []
            ]}
        raise AssertionError(kind)


class R04RealVerdictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = _seed(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_deep_without_real_evaluator_is_incomplete(self):
        report = run_deep_review(self.run_dir)
        self.assertFalse(report.completed, "Deep completed without any real evaluator")
        self.assertTrue(report.incomplete)
        self.assertIn("evidence/domain", (report.reason or "").lower())
        self.assertEqual(report.judges, [])

    def test_verdicts_come_from_the_injected_source_with_provenance(self):
        evaluator = _Verdicts("supported")
        report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        self.assertEqual(len(report.judges), 1)
        review = report.judges[0]
        self.assertEqual(review["role"], "evidence_domain")
        self.assertIsNone(review["scores"], "support is not a fabricated 0-100 score")
        self.assertTrue(report.evidence_domain["claims"])
        for verdict in report.evidence_domain["claims"].values():
            self.assertEqual(verdict["support"], "supported")
            self.assertEqual(verdict["source"], "evidence_domain_evaluator")
        ed_calls = [call for call in evaluator.calls if call[0] == "evidence_domain"]
        self.assertEqual(len(ed_calls), 1)
        self.assertEqual(
            {claim["claim_id"] for claim in ed_calls[0][1]["claims"]},
            set(report.evidence_domain["claims"]),
        )

    def test_verdicts_are_not_order_derived(self):
        low = run_deep_review(self.run_dir, judge_evaluator=_Verdicts("contradicted"))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as other:
            other_dir = _seed(Path(other))
            high = run_deep_review(other_dir, judge_evaluator=_Verdicts("supported"))
        low_support = {v["support"] for v in low.evidence_domain["claims"].values()}
        high_support = {v["support"] for v in high.evidence_domain["claims"].values()}
        self.assertEqual(low_support, {"contradicted"})
        self.assertEqual(high_support, {"supported"})


if __name__ == "__main__":
    unittest.main()
