"""RC13 RED-GREEN: production blockers found by the real four-agent Deep run.

The real run (20261206-011423-f6fa3240) exposed these on the production path:

1. ``review.max_tool_rounds`` (a MODEL tool-round budget, default 8) was also
   used as the total reference-check budget of the deterministic resolver.
   A real four-worker snapshot carries 26 claims / 157 refs, so the resolver
   stopped after 8 refs and EVERY realistic Standard review was incomplete.
2. The judge tool executor aborted the whole required role when one assistant
   turn carried more than 8 tool calls (``MAX_TOOL_CALLS_PER_ROUND``). A real
   model asking for one anchor per claim is a legitimate OpenAI tool batch;
   volume now degrades gracefully while the total stays bounded.
3. A required challenger that FAILED was recorded as
   "no real challenger adapter - challenges are never fabricated", hiding the
   real adapter error behind a false cause.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from arena.review.evidence import MAX_DETERMINISTIC_REF_CHECKS, run_review


class DeterministicBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name) / "run"
        (self.run_dir / "workers" / "claude").mkdir(parents=True)
        (self.run_dir / "evidence").mkdir(parents=True)
        self.count = 26
        anchors = {
            f"A{i:02d}": {"anchor_id": f"A{i:02d}", "file_id": "f1",
                          "locator_type": "text", "locator_payload": {"line": i},
                          "excerpt_or_value": f"row {i}"}
            for i in range(1, self.count + 1)
        }
        (self.run_dir / "evidence" / "anchors.json").write_text(json.dumps(anchors))
        findings = [
            {"finding_id": f"F-{i:02d}", "statement": f"claim {i}",
             "evidence_refs": [{"anchor_id": f"A{i:02d}"}]}
            for i in range(1, self.count + 1)
        ]
        (self.run_dir / "workers" / "claude" / "result.json").write_text(
            json.dumps({"summary": "ok", "findings": findings})
        )
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document", "config": {},
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_review_checks_every_cited_reference(self):
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        deterministic = report["evidence_domain"]["deterministic"]
        self.assertEqual(deterministic["ref_checks"], self.count)
        self.assertEqual(deterministic["tool_rounds"], self.count)  # alias
        self.assertFalse(deterministic["incomplete"])
        self.assertNotIn(
            "deterministic evidence resolution exceeded",
            report.get("reason") or "",
        )

    def test_the_deterministic_budget_is_its_own_knob(self):
        # A frozen ``review.max_ref_checks`` must still bound local checks.
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document",
            "config": {"review": {"max_judge_requests": 32, "max_ref_checks": 1}},
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        deterministic = report["evidence_domain"]["deterministic"]
        self.assertEqual(deterministic["ref_checks"], 1)
        self.assertTrue(deterministic["incomplete"])

    def test_model_tool_budget_does_not_starve_local_checks(self):
        # The MODEL tool-round budget must never bound deterministic checks.
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document",
            "config": {"review": {"max_judge_requests": 32, "max_tool_rounds": 1}},
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        deterministic = report["evidence_domain"]["deterministic"]
        self.assertEqual(deterministic["ref_checks"], self.count)
        self.assertFalse(deterministic["incomplete"])

    def test_default_ref_budget_is_generous(self):
        self.assertGreaterEqual(MAX_DETERMINISTIC_REF_CHECKS, 1000)


class ToolBatchTests(unittest.TestCase):
    """A legitimate multi-call assistant turn must not abort a required role."""

    def setUp(self):
        from arena.manifest import create_run

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        evidence = self.run.run_dir / "evidence"
        evidence.mkdir(parents=True, exist_ok=True)
        anchors = {
            "A1": {"anchor_id": "A1", "file_id": "F1", "locator_type": "text",
                   "locator_payload": {"line": 1}, "excerpt_or_value": "one"},
            "A2": {"anchor_id": "A2", "file_id": "F1", "locator_type": "text",
                   "locator_payload": {"line": 2}, "excerpt_or_value": "two"},
        }
        (evidence / "anchors.json").write_text(json.dumps(anchors))
        (evidence / "manifest-summary.json").write_text(json.dumps({
            "input_snapshot_id": "snap", "files": [
                {"file_id": "F1", "relative_path": "input.txt", "type": "text",
                 "sha256": "0" * 64, "parse_status": "parsed"},
            ], "checks": [],
        }))
        self.run_id = self.run.manifest["run_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def _scope(self):
        from arena.review.tools import EvidenceToolScope

        return EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)

    def test_bad_arguments_return_an_error_instead_of_aborting_the_role(self):
        # A malformed row_id/anchor_id is a model mistake. The bounded loop must
        # return an error result and continue; scope/authorization failures
        # still abort (next test).
        from arena.review.tools import execute_tool_calls

        calls = [
            {"id": "call_bad", "name": "get_anchor",
             "arguments": {"run_id": self.run_id, "anchor_id": "not a valid id"}},
            {"id": "call_good", "name": "get_anchor",
             "arguments": {"run_id": self.run_id, "anchor_id": "A1"}},
        ]
        scope = self._scope()
        messages = execute_tool_calls(
            calls, prior=[], provider="openai-compatible", scope=scope,
        )
        self.assertEqual(len(messages), 2)
        self.assertFalse(json.loads(messages[0]["content"])["executed"])
        self.assertNotIn("error", json.loads(messages[1]["content"]))
        self.assertEqual(scope.calls, 2)

    def test_run_id_mismatch_still_fails_closed(self):
        from arena.review.tools import ToolError, execute_tool_calls

        calls = [{"id": "call_x", "name": "get_manifest",
                  "arguments": {"run_id": "another-run"}}]
        with self.assertRaises(ToolError):
            execute_tool_calls(
                calls, prior=[], provider="openai-compatible", scope=self._scope(),
            )

    def test_context_exposes_the_authorized_run_id_for_tool_calls(self):
        # RC13: the model cannot guess run_id; the evidence context must carry
        # the exact value the tool scope verifies.
        from arena.review.evaluators import build_evidence_context

        context = build_evidence_context(self.run.run_dir, claims=[])
        self.assertEqual(context["run_id"], self.run_id)

    def test_nine_authorized_calls_in_one_turn_execute(self):
        from arena.review.tools import execute_tool_calls

        calls = []
        for index in range(9):
            anchor = "A1" if index % 2 == 0 else "A2"
            calls.append({
                "id": f"call_{index}",
                "name": "get_anchor",
                "arguments": {"run_id": self.run_id, "anchor_id": anchor},
            })
        scope = self._scope()
        messages = execute_tool_calls(
            calls, prior=[], provider="openai-compatible", scope=scope,
        )
        self.assertEqual(len(messages), 9)
        self.assertEqual(scope.calls, 9)
        self.assertTrue(all(message["role"] == "tool" for message in messages))

    def test_oversized_batch_degrades_without_aborting_the_role(self):
        # Volume alone must never fail a required role. Calls beyond the role's
        # total budget get an explicit error result; the model must answer
        # with the evidence it already has.
        from arena.review.tools import MAX_TRACKED_CALLS, execute_tool_calls

        calls = [
            {"id": f"call_{index}", "name": "get_manifest",
             "arguments": {"run_id": self.run_id}}
            for index in range(MAX_TRACKED_CALLS + 1)
        ]
        scope = self._scope()
        messages = execute_tool_calls(
            calls, prior=[], provider="openai-compatible", scope=scope,
        )
        self.assertEqual(len(messages), MAX_TRACKED_CALLS + 1)
        self.assertEqual(scope.calls, MAX_TRACKED_CALLS)
        overflow = json.loads(messages[-1]["content"])
        self.assertFalse(overflow["executed"])
        self.assertIn("limit", overflow["error"])


class ChallengerFailureRecordTests(unittest.TestCase):
    def test_real_adapter_failure_is_not_mislabeled_as_missing_adapter(self):
        from arena.review.budget import BudgetLedger
        from arena.review.deep import DeepReport, _run_challengers

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        run_dir = Path(tmp.name) / "run"
        run_dir.mkdir()
        report = DeepReport()
        report.disputes = [{
            "dispute_id": "d1", "positions": ["claim x"],
            "challenges": [], "challenge_status": "not_generated",
        }]
        ledger = BudgetLedger(planned_logical_calls=2, hard_cap=2)

        class FailingChallenger:
            supports_challenges = True

            def __call__(self, **kwargs):
                raise RuntimeError("judge endpoint returned 502")

        _run_challengers(
            run_dir, report, FailingChallenger(), ledger,
            positions=["claim x"], baseline={}, anchors=set(),
            snapshot={"snapshot_id": "s1", "snapshot_sha256": "0" * 64, "claims": []},
        )
        dispute = report.disputes[0]
        self.assertEqual(dispute["challenge_status"], "failed")
        self.assertIn("502", dispute["challenge_reason"])
        self.assertNotIn("no real challenger adapter", dispute["challenge_reason"])
        self.assertTrue(report.incomplete)
        self.assertIn("502", report.reason)


class ApiRequestBudgetTests(unittest.TestCase):
    def test_tool_continuations_fit_inside_the_frozen_api_cap(self):
        # RC13: each judge tool continuation reserves api_requests. A cap equal
        # to the logical-call cap blocked the second tool round of any role.
        from arena.config import default_config
        from arena.review.budget import BudgetError
        from arena.runtime.budget_plan import build_plan
        from arena.strategy.budget import strategy_ledger

        ledger = strategy_ledger(
            "debate", default_config(), planned_logical_calls=11, hard_cap=12
        )
        self.assertEqual(ledger.api_request_cap, 12 * (1 + 8))
        plan = build_plan(ledger=ledger, run_id="r", records=[])
        self.assertEqual(plan["metric_caps"]["api_requests"], 12 * 9)

        for _ in range(40):
            ledger.record(api_requests=1)
        self.assertEqual(ledger.metrics["api_requests"], 40)
        ledger.metrics["api_requests"] = ledger.api_request_cap
        with self.assertRaises(BudgetError):
            ledger.record(api_requests=1)

        tight = default_config()
        tight.review["max_tool_rounds"] = 1
        tight_ledger = strategy_ledger(
            "debate", tight, planned_logical_calls=11, hard_cap=12
        )
        self.assertEqual(tight_ledger.api_request_cap, 24)


class PreparedWorkspaceTests(unittest.TestCase):
    """Real workspaces live outside the run dir (configured workspace_root)."""

    def setUp(self):
        import hashlib
        from arena.manifest import create_run

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root / "root", task_sha256="b" * 64,
                              workspace_type="Document")
        workspace = self.root / "workspaces" / "slot-a"
        (workspace / "input").mkdir(parents=True)
        self.source = workspace / "input" / "input.txt"
        self.content = "alpha\nbeta\n"
        self.source.write_text(self.content)
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        from tests.unit.evidence.test_docx import _docx

        self.docx = _docx(workspace / "input" / "doc.docx", tables=False)
        docx_digest = hashlib.sha256(self.docx.read_bytes()).hexdigest()
        evidence = self.run.run_dir / "evidence"
        evidence.mkdir(parents=True, exist_ok=True)
        (evidence / "manifest-summary.json").write_text(json.dumps({
            "input_snapshot_id": "snap", "checks": [], "files": [{
                "file_id": "F1", "relative_path": "input.txt", "type": "text",
                "sha256": digest, "parse_status": "parsed",
            }, {
                "file_id": "F2", "relative_path": "doc.docx", "type": "docx",
                "sha256": docx_digest, "parse_status": "parsed",
            }],
        }))
        (self.run.run_dir / "worker-runtime.json").write_text(json.dumps({
            "workers": [{"worker_id": "claude", "cwd": str(workspace)}],
        }))
        self.run_id = self.run.manifest["run_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self):
        from arena.review.tools import EvidenceToolScope

        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)
        return scope.call("read_range", {
            "run_id": self.run_id, "file_id": "F1", "locator_type": "text",
            "locator_payload": {"line_start": 1, "line_end": 1},
        })

    def test_external_prepared_copy_is_resolved_by_hash(self):
        payload = self._call()
        self.assertIn("alpha", json.dumps(payload))

    def test_docx_range_reads_a_real_docx_block(self):
        # RC13-11: the docx read path imported a helper from the wrong module,
        # so every real DOCX read_range failed with ImportError.
        from arena.review.tools import EvidenceToolScope

        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)
        payload = scope.call("read_range", {
            "run_id": self.run_id, "file_id": "F2", "locator_type": "docx",
            "locator_payload": {"block_index": 0},
        })
        self.assertIn("Payment due within 30 days.", json.dumps(payload))

    def test_anchor_locator_round_trips_without_becoming_a_path_input(self):
        payload = self._call_with_locator({
            "line_start": 1, "line_end": 1, "relative_path": "input.txt",
        })
        self.assertIn("alpha", json.dumps(payload))

    def _call_with_locator(self, locator_payload):
        from arena.review.tools import EvidenceToolScope

        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)
        return scope.call("read_range", {
            "run_id": self.run_id, "file_id": "F1", "locator_type": "text",
            "locator_payload": locator_payload,
        })

    def test_tampered_prepared_copy_is_refused(self):
        from arena.review.tools import ToolError

        self.source.write_text("tampered\n")
        with self.assertRaises(ToolError) as raised:
            self._call()
        self.assertIn("no longer matches", str(raised.exception))


class PreparedIntegrityTests(unittest.TestCase):
    """Scratch outside input/ is allowed; the input tree stays closed."""

    def setUp(self):
        import hashlib
        from arena.workspaces import PreparedWorkspace

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        (self.root / "input" / "a.txt").write_text("alpha\n")
        (self.root / "TASK.md").write_text("# task\n")
        prepared = {
            relative: hashlib.sha256((self.root / relative).read_bytes()).hexdigest()
            for relative in ("input/a.txt", "TASK.md")
        }
        self.workspace = PreparedWorkspace(
            worker_id="claude", cwd=self.root, archive_dir=self.root / "archive",
            workspace_type="Document", task_sha256="0" * 64,
            source_root=self.root / "source", source_snapshot={},
            prepared_hashes=prepared,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_worker_scratch_outside_input_is_not_an_input_change(self):
        from arena.workspaces import _verify_prepared

        (self.root / "build").mkdir()
        (self.root / "build" / "make_result.py").write_text("print('helper')\n")
        _verify_prepared(self.workspace)  # must not raise

    def test_modified_prepared_file_is_refused(self):
        from arena.workspaces import IntegrityError, _verify_prepared

        (self.root / "TASK.md").write_text("tampered\n")
        with self.assertRaises(IntegrityError):
            _verify_prepared(self.workspace)

    def test_added_input_file_is_refused(self):
        from arena.workspaces import IntegrityError, _verify_prepared

        (self.root / "input" / "b.txt").write_text("injected\n")
        with self.assertRaises(IntegrityError):
            _verify_prepared(self.workspace)


class WorkerPlanCapsTests(unittest.TestCase):
    def test_deep_workers_freeze_the_11_plus_1_plan(self):
        # RC13: workers reserve CLI quota first, freezing the run's ONE budget
        # plan. A Deep run must freeze 11/12 (role plan ∩ strategy ∩ deep),
        # not the looser strategy-level 12/13.
        from arena.config import default_config
        from arena.review.panel import deep_role_plan
        from arena.runner import _worker_budget_caps

        cfg = default_config()
        role_plan = deep_role_plan("debate")

        class FakeRun:
            manifest = {
                "strategy": "debate",
                "review_depth": "Deep",
                "config": cfg.to_dict(),
                "execution_plan": {"role_plan": role_plan},
            }

        self.assertEqual(_worker_budget_caps(FakeRun(), cfg), (11, 12))

        from arena.review.panel import standard_role_plan

        expected = {"review": (3, 4), "race": (5, 6), "direct": (1, 2)}
        for strategy, caps in expected.items():
            class StandardRun:
                manifest = {}

            StandardRun.manifest = {
                "strategy": strategy,
                "review_depth": "Standard",
                "config": cfg.to_dict(),
                "execution_plan": {"role_plan": standard_role_plan(strategy)},
            }
            self.assertEqual(
                _worker_budget_caps(StandardRun(), cfg), caps,
                f"{strategy} must freeze its canonical Standard plan",
            )

        class TeamRun:
            manifest = {
                "strategy": "team",
                "review_depth": "Standard",
                "config": cfg.to_dict(),
                "execution_plan": {"role_plan": standard_role_plan("team")},
            }

        self.assertEqual(_worker_budget_caps(TeamRun(), cfg), (None, None))


if __name__ == "__main__":
    unittest.main()
