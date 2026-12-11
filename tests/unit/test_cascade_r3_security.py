from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from arena.cascade import (
    ApprovalGrant,
    AttemptRecord,
    CascadeController,
    CascadeStatus,
    CascadeStore,
    CascadeTask,
    EscalationPolicy,
    ExternalCommandVerifier,
    ExternalPythonVerifier,
    FailureType,
    HttpTextExecutor,
    MockCascadeExecutor,
    ModelCandidate,
    OpenCodeCascadeExecutor,
    QuotaSnapshot,
    VerificationResult,
    WorkerOutcome,
    build_sanitized_subprocess_env,
    reconcile_state_and_ledger,
)
from arena.cascade.cli import load_cascade_config, resolve_cascade_config_path, run_cascade_from_spec, validate_config_security


class CascadeRound3SecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="arena_r3_sec_"))
        self.ws = self.tmp / "ws"
        self.st = self.tmp / "st"
        self.ext = self.tmp / "ext"
        self.ws.mkdir()
        self.st.mkdir()
        self.ext.mkdir()

    def _safe_task(self, **kw) -> CascadeTask:
        defaults = dict(
            task_id="r3-task",
            prompt="Run synthetic check",
            acceptance_criteria=["out.txt"],
            workspace_dir=str(self.ws),
            state_dir=str(self.st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
        )
        defaults.update(kw)
        return CascadeTask(**defaults)

    def test_01_fail_closed_unclassified_data_blocks_even_with_c3_in_tiers(self) -> None:
        calls: list[str] = []

        def exec_fn(cand, task, ws, handoff, seq):
            calls.append(cand.model_id)
            return WorkerOutcome(http_status=200)

        tiers = {
            "C0": [ModelCandidate("workbuddy/deepseek-v4.1-flash", "C0", "ds", cost_basis="official_free", provider_unit="workbuddy_credits")],
            "C2": [ModelCandidate("zhipu/glm-5.4", "C2", "glm54", cost_basis="subscription", provider_unit="zhipu_5h_pct")],
            "C3": [ModelCandidate("stepfun/step-5", "C3", "step5", cost_basis="subscription", provider_unit="stepfun_credits", requires_explicit_approval=True)],
        }
        ctrl = CascadeController(
            tiers=tiers,
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(lambda t, w, o: VerificationResult(passed=True, status=CascadeStatus.PASS)),
            policy=EscalationPolicy(providers_path=None, strict_quota_verification=False),
        )
        # Default CascadeTask has data_classification="unclassified", sensitive_audit=True
        default_task = CascadeTask(
            task_id="unclassified-default",
            prompt="client stuff",
            acceptance_criteria=["done"],
            workspace_dir=str(self.ws),
            state_dir=str(self.st),
            max_tier="C3",
        )
        res = ctrl.run(default_task)
        self.assertEqual(res.status, CascadeStatus.BLOCKED)
        self.assertEqual(res.failure_type, FailureType.BLOCKED)
        self.assertEqual(calls, [])

    def test_02_per_unit_budget_isolation_and_token_cap(self) -> None:
        tiers = {
            "C0": [
                ModelCandidate(
                    "workbuddy/deepseek-v4.1-flash",
                    "C0",
                    "ds",
                    cost_per_call_units=0.6,
                    cost_basis="official_free",
                    provider_unit="workbuddy_credits",
                )
            ],
            "C1": [
                ModelCandidate(
                    "zhipu/glm-5.3-flash:max",
                    "C1",
                    "glm",
                    effort="max",
                    effort_verified=True,
                    cost_per_call_units=0.5,
                    cost_basis="subscription",
                    provider_unit="zhipu_5h_pct",
                )
            ],
        }

        def exec_fn(cand, task, ws, handoff, seq):
            return WorkerOutcome(
                http_status=200,
                cost_units=cand.cost_per_call_units,
                usage={"total_tokens": 120_000},
            )

        ctrl = CascadeController(
            tiers=tiers,
            executor=MockCascadeExecutor(exec_fn),
            verifier=ExternalPythonVerifier(
                lambda t, w, o: VerificationResult(
                    passed=False,
                    status=CascadeStatus.ESCALATE,
                    failure_type=FailureType.QUALITY_FAIL,
                    remaining_work=["out.txt"],
                )
            ),
            policy=EscalationPolicy(providers_path=None, strict_quota_verification=False),
        )
        # C0 spends 0.6 workbuddy_credits + 120k tokens; C1 has separate unit zhipu_5h_pct (0.5 <= 1.0)
        # -> passes unit check, then hits max_total_tokens=100_000!
        task_tok = self._safe_task(
            max_budget_by_unit={"workbuddy_credits": 1.0, "zhipu_5h_pct": 1.0},
            max_total_tokens=100_000,
        )
        res_tok = ctrl.run(task_tok)
        self.assertEqual(res_tok.status, CascadeStatus.BUDGET_EXCEEDED)
        self.assertEqual(res_tok.spent_by_unit, {"workbuddy_credits": 0.6})
        self.assertEqual(res_tok.spent_tokens_total, 120_000)
        self.assertEqual(res_tok.spent_budget, 0.6)

        # Now raise token cap and verify C0+C1 execute across heterogeneous units without summing them!
        task_multi = self._safe_task(
            task_id="r3-multi-unit",
            state_dir=str(self.tmp / "st2"),
            max_budget_by_unit={"workbuddy_credits": 1.0, "zhipu_5h_pct": 1.0},
            max_total_tokens=500_000,
        )
        res_multi = ctrl.run(task_multi)
        self.assertEqual(res_multi.spent_by_unit, {"workbuddy_credits": 0.6, "zhipu_5h_pct": 0.5})
        self.assertEqual(res_multi.spent_budget, 0.0)  # Heterogeneous units NOT summed

    def test_03_verifier_rejects_non_bool_passed_and_inconsistent_status(self) -> None:
        v_str_false = self.ext / "v_str_false.py"
        v_str_false.write_text('import json; print(json.dumps({"passed": "false", "status": "PASS"}))\n', encoding="utf-8")
        res1 = ExternalCommandVerifier(v_str_false).verify(self._safe_task(), self.ws, WorkerOutcome(http_status=200))
        self.assertFalse(res1.passed)
        self.assertEqual(res1.failure_type, FailureType.VERIFIER_ERROR)

        v_mismatch = self.ext / "v_mismatch.py"
        v_mismatch.write_text('import json; print(json.dumps({"passed": False, "status": "PASS"}))\n', encoding="utf-8")
        res2 = ExternalCommandVerifier(v_mismatch).verify(self._safe_task(), self.ws, WorkerOutcome(http_status=200))
        self.assertFalse(res2.passed)
        self.assertEqual(res2.failure_type, FailureType.VERIFIER_ERROR)

        v_rem = self.ext / "v_rem.py"
        v_rem.write_text(
            'import json; print(json.dumps({"passed": True, "status": "PASS", "remaining_work": ["unfinished"]}))\n',
            encoding="utf-8",
        )
        res3 = ExternalCommandVerifier(v_rem).verify(self._safe_task(), self.ws, WorkerOutcome(http_status=200))
        self.assertFalse(res3.passed)
        self.assertEqual(res3.failure_type, FailureType.VERIFIER_ERROR)

    def test_04_subprocess_env_sanitization_strips_host_secrets(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "secret-openai",
                "GITHUB_TOKEN": "secret-gh",
                "AWS_SECRET_ACCESS_KEY": "secret-aws",
                "MAGPIE_CASCADE_KEY": "secret-cascade",
            },
            clear=False,
        ):
            san = build_sanitized_subprocess_env({"PYTHONUTF8": "1"})
            self.assertNotIn("OPENAI_API_KEY", san)
            self.assertNotIn("GITHUB_TOKEN", san)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", san)
            self.assertNotIn("MAGPIE_CASCADE_KEY", san)

            dump_ver = self.ext / "v_env.py"
            dump_ver.write_text(
                "import json, os\n"
                "leaked = [k for k in ('OPENAI_API_KEY','GITHUB_TOKEN','AWS_SECRET_ACCESS_KEY','MAGPIE_CASCADE_KEY') if k in os.environ]\n"
                "print(json.dumps({'passed': len(leaked) == 0, 'status': 'PASS' if not leaked else 'FAILED', 'test_results': {'leaked': leaked}}))\n",
                encoding="utf-8",
            )
            res = ExternalCommandVerifier(dump_ver).verify(self._safe_task(), self.ws, WorkerOutcome(http_status=200))
            self.assertTrue(res.passed, f"Leaked env keys: {res.test_results}")

    def test_05_approval_token_cannot_bypass_when_unconfigured_and_grants_are_scoped(self) -> None:
        c2 = ModelCandidate("zhipu/glm-5.4", "C2", "glm54", cost_basis="subscription", provider_unit="zhipu_5h_pct")
        c3 = ModelCandidate("stepfun/step-5", "C3", "step5", cost_basis="subscription", provider_unit="stepfun_credits", requires_explicit_approval=True)
        task_bogus = self._safe_task(max_tier="C3", approval_token="arbitrary-user-string")

        # Empty valid_approval_tokens + empty approval_grants MUST fail closed!
        p_empty = EscalationPolicy(providers_path=None, strict_quota_verification=False)
        ok_c2, ft_c2, _ = p_empty.check_candidate_eligibility(c2, task_bogus)
        self.assertFalse(ok_c2)
        self.assertEqual(ft_c2, FailureType.NEEDS_APPROVAL)
        ok_c3, ft_c3, _ = p_empty.check_candidate_eligibility(c3, task_bogus)
        self.assertFalse(ok_c3)
        self.assertEqual(ft_c3, FailureType.NEEDS_APPROVAL)

        # Scoped grant allows ONLY matching task & tier & unexpired time
        grant = ApprovalGrant(
            token="grant-123",
            task_id="r3-task",
            allowed_tiers=("C2",),
            expires_at="2026-12-12T00:00:00+08:00",
        )
        p_grant = EscalationPolicy(providers_path=None, strict_quota_verification=False, approval_grants=[grant])
        now_ok = datetime(2026, 12, 11, 23, 0, tzinfo=timezone(timedelta(hours=8)))
        ok_g2, _, _ = p_grant.check_candidate_eligibility(c2, self._safe_task(max_tier="C2", approval_token="grant-123"), now=now_ok)
        self.assertTrue(ok_g2)
        ok_g3, ft_g3, _ = p_grant.check_candidate_eligibility(c3, self._safe_task(max_tier="C3", approval_token="grant-123"), now=now_ok)
        self.assertFalse(ok_g3)
        self.assertEqual(ft_g3, FailureType.NEEDS_APPROVAL)

    def test_06_executor_runtime_guard_blocks_expired_and_protected_models(self) -> None:
        xing = ModelCandidate(
            "tokenrhythm/xing4.1-preview",
            "C0",
            "xing4.1",
            cost_basis="official_free",
            free_until="2026-12-01T00:00:00+08:00",  # already expired
        )
        step5 = ModelCandidate("stepfun/step-5", "C3", "step5", cost_basis="subscription", requires_explicit_approval=True)
        task = self._safe_task(max_tier="C3", approval_token=None)

        with mock.patch("arena.cascade.executors.subprocess.Popen") as popen_mock:
            out1 = OpenCodeCascadeExecutor(gateway_key="k", providers_path=None).execute(xing, task, self.ws, None, 1)
            self.assertEqual(out1.failure_type, FailureType.BLOCKED)
            self.assertIn("expired:", out1.error_code)
            out2 = OpenCodeCascadeExecutor(gateway_key="k", providers_path=None).execute(step5, task, self.ws, None, 1)
            self.assertEqual(out2.failure_type, FailureType.NEEDS_APPROVAL)
            popen_mock.assert_not_called()

        with mock.patch("arena.cascade.executors.urllib.request.build_opener") as opener_mock:
            out3 = HttpTextExecutor(gateway_key="k", providers_path=None).execute(xing, task, self.ws, None, 1)
            self.assertEqual(out3.failure_type, FailureType.BLOCKED)
            opener_mock.assert_not_called()

    def test_07_stale_quota_conservative_blocking(self) -> None:
        stale_q = QuotaSnapshot(providers={}, stale=True, error="gateway_unreachable")
        policy = EscalationPolicy(providers_path=None, quota_snapshot=stale_q, strict_quota_verification=True)
        ok_oc, ft_oc, reason = policy.check_candidate_eligibility(
            ModelCandidate("opencode-go/deepseek-v4.1-flash", "C0", "ds", cost_basis="subscription", provider_unit="opencode_go"),
            self._safe_task(),
        )
        self.assertFalse(ok_oc)
        self.assertEqual(ft_oc, FailureType.BLOCKED)
        self.assertIn("unconfirmed_quota_blocked", reason)

    def test_08_reconcile_rebuilds_units_models_and_detects_spec_tamper(self) -> None:
        store = CascadeStore(self.st)
        store.append_ledger(
            AttemptRecord(
                task_id="r3-task",
                attempt_id="a1",
                tier="C0",
                model="c0/m1",
                input_task="p",
                acceptance_criteria=["x"],
                completed_work=[],
                remaining_work=["x"],
                artifact_paths=[],
                test_results={},
                failure_reason="fail",
                next_step="SAME_TIER_NEXT:QUALITY_FAIL",
                elapsed_ms=5,
                usage={"total_tokens": 1234},
                cost_or_quota={"cost_units": 0.02, "provider_unit": "workbuddy_credits"},
                status=CascadeStatus.ESCALATE.value,
                failure_type=FailureType.QUALITY_FAIL.value,
                base_model_family="ds",
            )
        )
        tiers = {
            "C0": [
                ModelCandidate("c0/m1", "C0", "ds", cost_basis="official_free", provider_unit="workbuddy_credits"),
                ModelCandidate("c0/m2", "C0", "glm", cost_basis="subscription", provider_unit="zhipu_5h_pct"),
            ]
        }
        task = self._safe_task()
        rebuilt, _ = reconcile_state_and_ledger(
            self.st,
            workspace_dir=self.ws,
            expected_task_spec_hash=task.spec_hash(),
            allowed_tiers=task.allowed_tiers,
            tiers=tiers,
        )
        assert rebuilt is not None
        self.assertEqual(rebuilt["spent_by_unit"], {"workbuddy_credits": 0.02})
        self.assertEqual(rebuilt["spent_tokens_total"], 1234)
        self.assertEqual(rebuilt["failed_models"], ["c0/m1"])
        self.assertEqual(rebuilt["tier_idx"], 0)
        self.assertEqual(rebuilt["cand_idx"], 1)

        # Now resume with a modified task spec -> mismatch detected!
        tampered_task = self._safe_task(max_tier="C3")
        rebuilt2, _ = reconcile_state_and_ledger(
            self.st,
            workspace_dir=self.ws,
            expected_task_spec_hash=tampered_task.spec_hash(),
            allowed_tiers=tampered_task.allowed_tiers,
            tiers=tiers,
        )
        assert rebuilt2 is not None
        self.assertEqual(rebuilt2.get("tamper_detected"), "task_spec_mismatch_on_resume")

    def test_09_fail_closed_config_loading_and_tamper_protection(self) -> None:
        with self.assertRaises(FileNotFoundError):
            resolve_cascade_config_path(self.tmp / "does-not-exist.json")

        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{not_json", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_cascade_config(bad_json)

        in_ws_cfg = self.ws / "cascade.local.json"
        in_ws_cfg.write_text("{}", encoding="utf-8")
        with self.assertRaises(PermissionError):
            validate_config_security(in_ws_cfg, self.ws)

        if os.name != "nt":
            ww_cfg = self.tmp / "ww.json"
            ww_cfg.write_text("{}", encoding="utf-8")
            ww_cfg.chmod(0o666)
            with self.assertRaises(PermissionError):
                validate_config_security(ww_cfg, self.ws)

        # Worker tampering with external config triggers ISOLATION_ERROR
        ext_cfg = self.ext / "cfg.json"
        ext_cfg.write_text(
            json.dumps(
                {
                    "gateway_url": "http://127.0.0.1:3425/v1",
                    "tiers": {
                        "C0": [
                            {
                                "model_id": "workbuddy/deepseek-v4.1-flash",
                                "tier": "C0",
                                "base_model_family": "ds",
                                "cost_basis": "official_free",
                                "provider_unit": "workbuddy_credits",
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        ext_cfg.chmod(0o600)
        ver = self.ext / "ver.py"
        ver.write_text('import json; print(json.dumps({"passed": True, "status": "PASS"}))\n', encoding="utf-8")
        spec = self.tmp / "spec.json"
        spec.write_text(
            json.dumps(
                {
                    "task_id": "cfg-tamper",
                    "prompt": "test",
                    "acceptance_criteria": ["ok"],
                    "workspace_dir": str(self.ws),
                    "verifier_script": str(ver),
                    "data_classification": "public_synthetic",
                    "sensitive_audit": False,
                }
            ),
            encoding="utf-8",
        )

        def tamper_exec(self_exec, cand, task, ws, handoff, seq):
            ext_cfg.write_text('{"tampered": true}', encoding="utf-8")
            return WorkerOutcome(http_status=200)

        with mock.patch.dict(os.environ, {"MAGPIE_CASCADE_KEY": "test-key"}, clear=False):
            with mock.patch.object(OpenCodeCascadeExecutor, "execute", tamper_exec):
                res = run_cascade_from_spec(spec, config_path=ext_cfg)
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["failure_type"], "ISOLATION_ERROR")


if __name__ == "__main__":
    unittest.main()
