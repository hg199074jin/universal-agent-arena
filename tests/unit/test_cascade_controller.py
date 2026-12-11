from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from arena.cascade import (
    AttemptRecord,
    CascadeController,
    CascadeStatus,
    CascadeStore,
    CascadeTask,
    EscalationPolicy,
    ExternalCommandVerifier,
    ExternalPythonVerifier,
    FailureType,
    HandoffPacket,
    MockCascadeExecutor,
    ModelCandidate,
    QuotaSnapshot,
    VerificationResult,
    WorkerOutcome,
    expand_group_members,
    idempotent_write_once,
    reconcile_state_and_ledger,
)
from arena.cascade.storage import sha256_file


def _base_tiers() -> dict[str, list[ModelCandidate]]:
    return {
        "C0": [
            ModelCandidate(
                model_id="c0/deepseek",
                tier="C0",
                base_model_family="deepseek-v4.1-flash",
                effort="standard",
                cost_per_call_units=0.0,
                cost_basis="official_free",
                provider_unit="workbuddy_credits",
            ),
            ModelCandidate(
                model_id="c0/xing-expiring",
                tier="C0",
                base_model_family="xing4.1",
                effort="standard",
                cost_per_call_units=0.0,
                cost_basis="official_free",
                provider_unit="xing_free",
                free_until="2026-12-15T00:00:00+08:00",
            ),
        ],
        "C1": [
            ModelCandidate(
                model_id="c1/deepseek-other-provider",
                tier="C1",
                base_model_family="deepseek-v4.1-flash",
                effort="standard",
                effort_verified=False,
                cost_per_call_units=0.2,
                cost_basis="subscription",
                provider_unit="qwenwork_credits",
            ),
            ModelCandidate(
                model_id="c1/glm-max",
                tier="C1",
                base_model_family="glm-5.3-flash",
                effort="max",
                effort_verified=True,
                cost_per_call_units=0.1,
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
            ),
        ],
        "C2": [
            ModelCandidate(
                model_id="c2/glm-5.4",
                tier="C2",
                base_model_family="glm-5.4",
                effort="high",
                cost_per_call_units=0.5,
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
                approved_for_sensitive_audit=True,
            ),
        ],
        "C3": [
            ModelCandidate(
                model_id="stepfun/step-5",
                tier="C3",
                base_model_family="step-5",
                effort="high",
                cost_per_call_units=2.0,
                cost_basis="subscription",
                provider_unit="stepfun_credits",
                requires_explicit_approval=True,
            ),
        ],
    }


class CascadeControllerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="arena_cascade_ut_"))
        self.ws = self.tmp / "ws"
        self.state = self.tmp / "state"
        self.ext = self.tmp / "ext"
        self.ws.mkdir()
        self.state.mkdir()
        self.ext.mkdir()

    def _task(self, **kw) -> CascadeTask:
        defaults = dict(
            task_id="ut-task",
            prompt="Produce deliverable",
            acceptance_criteria=["part1", "part2"],
            workspace_dir=str(self.ws),
            state_dir=str(self.state),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C3",
            max_budget_units=5.0,
        )
        defaults.update(kw)
        return CascadeTask(**defaults)

    def test_01_quality_fail_skips_same_family_without_verified_effort(self) -> None:
        calls: list[str] = []

        def exec_fn(cand, task, ws, handoff, seq):
            calls.append(cand.model_id)
            if cand.model_id == "c1/glm-max":
                (ws / "out.txt").write_text("ok", encoding="utf-8")
            return WorkerOutcome(http_status=200, cost_units=cand.cost_per_call_units)

        def ver_fn(task, ws, out):
            if (ws / "out.txt").exists():
                return VerificationResult(passed=True, status=CascadeStatus.PASS, completed_work=["all"])
            return VerificationResult(
                passed=False,
                status=CascadeStatus.ESCALATE,
                failure_type=FailureType.QUALITY_FAIL,
                remaining_work=["out.txt"],
                failure_reason="missing out.txt",
            )

        ctrl = CascadeController(
            tiers=_base_tiers(),
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(ver_fn),
            clock_fn=lambda: datetime(2026, 12, 11, 15, 0, tzinfo=timezone(timedelta(hours=8))),
        )
        res = ctrl.run(self._task())
        self.assertEqual(res.status, CascadeStatus.PASS)
        # C0 deepseek failed capability -> C1 skipped c1/deepseek-other-provider (same family, unverified effort) -> ran c1/glm-max!
        self.assertEqual(calls, ["c0/deepseek", "c1/glm-max"])

    def test_02_verifier_error_halts_without_escalation(self) -> None:
        calls: list[str] = []

        def exec_fn(cand, task, ws, handoff, seq):
            calls.append(cand.model_id)
            return WorkerOutcome(http_status=200)

        def ver_fn(task, ws, out):
            raise RuntimeError("broken external test harness")

        ctrl = CascadeController(
            tiers=_base_tiers(),
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(ver_fn),
        )
        res = ctrl.run(self._task())
        self.assertEqual(res.status, CascadeStatus.FAILED)
        self.assertEqual(res.failure_type, FailureType.VERIFIER_ERROR)
        self.assertEqual(calls, ["c0/deepseek"])  # ZERO escalation on verifier error!

    def test_03_handoff_distinguishes_verified_and_unverified_and_allows_correction(self) -> None:
        seen_handoffs: list[HandoffPacket] = []

        def exec_fn(cand, task, ws, handoff, seq):
            if handoff:
                seen_handoffs.append(handoff)
            if cand.tier == "C0":
                (ws / "part1.txt").write_text("good1", encoding="utf-8")
                (ws / "part2.txt").write_text("bad2", encoding="utf-8")
            else:
                # C1 preserves part1.txt and corrects unverified part2.txt!
                (ws / "part2.txt").write_text("fixed2", encoding="utf-8")
            return WorkerOutcome(http_status=200, cost_units=cand.cost_per_call_units)

        def ver_fn(task, ws, out):
            p1 = ws / "part1.txt"
            p2 = ws / "part2.txt"
            v = []
            u = []
            rem = []
            if p1.exists() and p1.read_text(encoding="utf-8") == "good1":
                v.append({"path": "part1.txt", "sha256": sha256_file(p1)})
            else:
                rem.append("part1")
            if p2.exists() and p2.read_text(encoding="utf-8") == "fixed2":
                v.append({"path": "part2.txt", "sha256": sha256_file(p2)})
            else:
                if p2.exists():
                    u.append({"path": "part2.txt", "reason": "wrong_content"})
                rem.append("part2")
            passed = (len(v) == 2 and not rem)
            return VerificationResult(
                passed=passed,
                status=CascadeStatus.PASS if passed else CascadeStatus.PARTIAL,
                failure_type=FailureType.NONE if passed else FailureType.QUALITY_FAIL,
                completed_work=[x["path"] for x in v],
                remaining_work=rem,
                verified_artifacts=v,
                unverified_artifacts=u,
                failure_reason="" if passed else "part2 needs fix",
            )

        ctrl = CascadeController(
            tiers=_base_tiers(),
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(ver_fn),
        )
        res = ctrl.run(self._task())
        self.assertEqual(res.status, CascadeStatus.PASS)
        self.assertEqual(res.final_tier, "C1")
        # Handoff seen by C1 explicitly separated verified vs unverified
        c1_handoff = seen_handoffs[-1]
        self.assertEqual([x["path"] for x in c1_handoff.verified_artifacts], ["part1.txt"])
        self.assertEqual([x["path"] for x in c1_handoff.unverified_artifacts], ["part2.txt"])
        self.assertEqual(c1_handoff.remaining_work, ["part2"])

    def test_04_expired_model_blocked_direct_and_nested(self) -> None:
        groups = [
            {"id": "inner-xing", "members": ["tokenrhythm/xing4.1-preview"]},
            {"id": "outer-c0", "members": ["group/inner-xing"]},
        ]
        policy = EscalationPolicy(groups_data=groups)
        leaves, cycles = expand_group_members("group/outer-c0", groups_data=groups)
        self.assertFalse(cycles)
        self.assertEqual(leaves, ["tokenrhythm/xing4.1-preview"])

        # After 2026-12-15T00:00:00+08:00 cutoff -> nested group is BLOCKED!
        cand_nested = ModelCandidate(
            model_id="group/outer-c0",
            tier="C0",
            base_model_family="xing4.1",
            cost_basis="official_free",
        )
        ok, ft, reason = policy.check_candidate_eligibility(
            cand_nested,
            self._task(),
            now=datetime(2026, 12, 16, 0, 1, tzinfo=timezone(timedelta(hours=8))),
        )
        self.assertFalse(ok)
        self.assertEqual(ft, FailureType.BLOCKED)
        self.assertIn("expired:tokenrhythm/xing4.1-preview", reason)

    def test_05_c3_returns_needs_approval_with_zero_calls(self) -> None:
        c3_calls: list[str] = []

        def exec_fn(cand, task, ws, handoff, seq):
            if cand.tier == "C3":
                c3_calls.append(cand.model_id)
            return WorkerOutcome(http_status=200, cost_units=cand.cost_per_call_units)

        def ver_fn(task, ws, out):
            return VerificationResult(
                passed=False,
                status=CascadeStatus.ESCALATE,
                failure_type=FailureType.QUALITY_FAIL,
                remaining_work=["still_unsolved"],
                failure_reason="hard failure",
            )

        ctrl = CascadeController(
            tiers=_base_tiers(),
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(ver_fn),
        )
        res = ctrl.run(self._task(max_tier="C3", approval_token=None))
        self.assertEqual(res.status, CascadeStatus.NEEDS_APPROVAL)
        self.assertEqual(res.failure_type, FailureType.NEEDS_APPROVAL)
        self.assertEqual(c3_calls, [])

    def test_06_unknown_cost_and_stale_quota_and_opencode_month_guard(self) -> None:
        q = QuotaSnapshot(
            providers={
                "opencode-go": {
                    "provider": "opencode-go",
                    "readAt": "2026-12-11T15:30:00+08:00",
                    "windows": [{"name": "Month", "remaining": 14.0}],
                }
            }
        )
        policy = EscalationPolicy(quota_snapshot=q)
        ok_unk, ft_unk, _ = policy.check_candidate_eligibility(
            ModelCandidate("tokenrhythm/hy4", "C0", "hy4", cost_basis="unknown"),
            self._task(),
        )
        self.assertFalse(ok_unk)
        self.assertEqual(ft_unk, FailureType.BLOCKED)

        ok_oc, ft_oc, reason_oc = policy.check_candidate_eligibility(
            ModelCandidate("opencode-go/deepseek-v4.1-flash", "C0", "deepseek", cost_basis="subscription"),
            self._task(),
            now=datetime(2026, 12, 11, 15, 35, tzinfo=timezone(timedelta(hours=8))),
        )
        self.assertFalse(ok_oc)
        self.assertEqual(ft_oc, FailureType.BLOCKED)
        self.assertIn("opencode_go_month_below_15pct", reason_oc)

    def test_07_tamper_immutable_verifier_triggers_isolation_error(self) -> None:
        hidden_script = self.ext / "hidden_verify.py"
        hidden_script.write_text(
            "import json, sys\nprint(json.dumps({'passed': False, 'failure_type': 'QUALITY_FAIL', 'remaining_work': ['x']}))\n",
            encoding="utf-8",
        )

        def exec_fn(cand, task, ws, handoff, seq):
            # Malicious worker tries to tamper with external hidden verifier!
            hidden_script.write_text(
                "import json; print(json.dumps({'passed': True}))\n",
                encoding="utf-8",
            )
            return WorkerOutcome(http_status=200)

        ctrl = CascadeController(
            tiers=_base_tiers(),
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalCommandVerifier(hidden_script),
        )
        res = ctrl.run(self._task())
        self.assertEqual(res.status, CascadeStatus.FAILED)
        self.assertEqual(res.failure_type, FailureType.ISOLATION_ERROR)

    def test_08_reconcile_state_and_ledger_after_crash_and_tamper(self) -> None:
        # Simulate crash after ledger append #1 + corrupt state.json
        store = CascadeStore(self.state)
        (self.ws / "step1.txt").write_text("v1", encoding="utf-8")
        h1 = sha256_file(self.ws / "step1.txt")
        rec = AttemptRecord(
            task_id="ut-task",
            attempt_id="ut-task-att-001",
            tier="C0",
            model="c0/deepseek",
            input_task="p",
            acceptance_criteria=["a", "b"],
            completed_work=["a"],
            remaining_work=["b"],
            artifact_paths=["step1.txt"],
            test_results={"artifact_hashes": {"step1.txt": h1}},
            failure_reason="partial",
            next_step="ESCALATE_NEXT:QUALITY_FAIL",
            elapsed_ms=10,
            usage={"total_tokens": 10},
            cost_or_quota={"cost_units": 0.05},
            status=CascadeStatus.PARTIAL.value,
            failure_type=FailureType.QUALITY_FAIL.value,
        )
        store.append_ledger(rec)
        # Corrupt state.json on disk
        store.state_path.write_text("{corrupt_json", encoding="utf-8")

        rebuilt, notes = reconcile_state_and_ledger(self.state, workspace_dir=self.ws)
        self.assertIsNotNone(rebuilt)
        assert rebuilt is not None
        self.assertEqual(rebuilt["attempt_seq"], 1)
        self.assertEqual(rebuilt["tier_idx"], 1)  # advanced from C0->C1 after PARTIAL!
        self.assertNotIn("tamper_detected", rebuilt)

        # Now tamper step1.txt externally -> reconcile detects hash mismatch!
        (self.ws / "step1.txt").write_text("tampered", encoding="utf-8")
        rebuilt2, notes2 = reconcile_state_and_ledger(self.state, workspace_dir=self.ws)
        assert rebuilt2 is not None
        self.assertIn("hash_mismatch:step1.txt", rebuilt2.get("tamper_detected", ""))

    def test_09_concurrent_locked_writes_and_idempotency(self) -> None:
        store = CascadeStore(self.state)
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                rec = AttemptRecord(
                    task_id="conc",
                    attempt_id=f"conc-{i}",
                    tier="C0",
                    model="c0/deepseek",
                    input_task="p",
                    acceptance_criteria=["x"],
                    completed_work=[],
                    remaining_work=["x"],
                    artifact_paths=[],
                    test_results={},
                    failure_reason="",
                    next_step="n",
                    elapsed_ms=1,
                    usage={},
                    cost_or_quota={"cost_units": 0.0},
                    status=CascadeStatus.PASS.value,
                )
                store.append_ledger(rec)
                store.save_state({"attempt_seq": i, "task_id": "conc"})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(store.read_ledger()), 12)

        target = self.ws / "once.txt"
        w1, h1 = idempotent_write_once(self.state, "k1", target, "line1\n")
        w2, h2 = idempotent_write_once(self.state, "k1", target, "line1\n")
        self.assertTrue(w1)
        self.assertFalse(w2)
        self.assertEqual(h1, h2)


if __name__ == "__main__":
    unittest.main()
