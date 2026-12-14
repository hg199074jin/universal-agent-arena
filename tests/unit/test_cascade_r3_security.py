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
    AccountWindowLedger,
    BudgetPolicy,
    CascadeController,
    CascadeStatus,
    CascadeStore,
    CascadeTask,
    EscalationPolicy,
    ExternalCommandVerifier,
    ExternalPythonVerifier,
    FailureType,
    HttpTextExecutor,
    LedgerCorruptionError,
    MockCascadeExecutor,
    ModelCandidate,
    OpenCodeCascadeExecutor,
    QuotaSnapshot,
    SharedBudgetCoordinator,
    TrustedApprovalStore,
    UnitMismatchError,
    UsageMeasurement,
    VerificationResult,
    WorkerOutcome,
    build_isolated_worker_env,
    idempotent_write_once,
    reconcile_state_and_ledger,
    resolve_safe_workspace_path,
    scan_gateway_key_allowlist,
    scan_groups_for_expiry_and_leaks,
    strict_validate_verification_payload,
)
from arena.cascade.cli import run_cascade_from_spec
from arena.process import (
    _windows_pid_start_token,
    _windows_process_exists,
    _windows_terminate_tree,
)


class CascadeR3SecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="arena_cascade_r3_"))
        self.ws = self.tmp / "ws"
        self.state = self.tmp / "state"
        self.ext = self.tmp / "ext"
        self.ws.mkdir()
        self.state.mkdir()
        self.ext.mkdir()

    def _task(self, **kw) -> CascadeTask:
        defaults = dict(
            task_id="r3-task",
            prompt="Run safe check",
            acceptance_criteria=["crit_a", "crit_b"],
            workspace_dir=str(self.ws),
            state_dir=str(self.state),
            data_classification="synthetic",
            max_tier="C2",
            max_budget_units=10.0,
        )
        defaults.update(kw)
        return CascadeTask(**defaults)

    # ------------------------------------------------------------------
    # P0-01: Multi-dimensional budget, unknown/timeout retention, concurrency
    # ------------------------------------------------------------------
    def test_p0_01_unit_mismatch_and_unknown_never_zeroed(self) -> None:
        ledger = AccountWindowLedger()
        ledger.record(
            UsageMeasurement(
                provider="workbuddy",
                account_window="credits",
                unit="workbuddy_credits",
                amount=0.0,
                basis="actual",
                prompt_tokens=100,
                completion_tokens=50,
            )
        )
        with self.assertRaises(UnitMismatchError):
            ledger.buckets["workbuddy:credits"].add(
                UsageMeasurement(
                    provider="zhipu",
                    account_window="5h",
                    unit="zhipu_5h_pct",
                    amount=1.5,
                    basis="estimated",
                )
            )

        sb = SharedBudgetCoordinator(self.ext / "shared_budget.json")
        pol = BudgetPolicy(
            per_window_caps={"zhipu:5h": 1.5},
            per_window_conservative_reserve={"zhipu:5h": 1.0},
        )
        cand = ModelCandidate(
            model_id="zhipu/glm-5.3-flash:max",
            tier="C1",
            base_model_family="glm-5.3-flash",
            effort="max",
            effort_verified=True,
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            account_window="5h",
            conservative_reserve_units=1.0,
        )

        # Simulate timeout (504) with 0 reported cost -> must STILL retain conservative reserve 1.0!
        def exec_timeout(c, t, ws, h, seq):
            return WorkerOutcome(
                http_status=504,
                failure_type=FailureType.MODEL_ERROR,
                usage_classification="unknown",
                cost_units=None,
                error_code="timeout",
            )

        ctrl = CascadeController(
            tiers={"C1": [cand]},
            executor=MockCascadeExecutor(exec_timeout),
            verifier=ExternalPythonVerifier(lambda t, w, o: VerificationResult(False, CascadeStatus.FAILED)),
            policy=EscalationPolicy(budget_policy=pol, shared_budget=sb),
            shared_budget=sb,
        )
        t = self._task(allowed_tiers=("C1",), max_tier="C1")
        res = ctrl.run(t)
        self.assertEqual(res.status, CascadeStatus.FAILED)
        self.assertGreaterEqual(res.spent_budget, 1.0)
        snap = sb.snapshot()
        zbucket = snap["windows"]["zhipu:5h"]
        self.assertEqual(zbucket["known_committed_amount"], 1.0)
        self.assertGreaterEqual(zbucket["unknown_events"], 1)

        # Second attempt needs reserve 1.0 (1.0 + 1.0 > cap 1.5) -> BLOCKED cleanly!
        ok_next, reason_next = sb.try_reserve(
            task_id="r3-task-2",
            attempt_id="att-1",
            provider="zhipu",
            account_window="5h",
            unit="zhipu_5h_pct",
            reserve_amount=1.0,
            policy=pol,
        )
        self.assertFalse(ok_next)
        self.assertIn("shared_window_cap_exceeded", reason_next)

    def test_p0_01_shared_budget_concurrency_and_request_token_caps(self) -> None:
        sb = SharedBudgetCoordinator(self.ext / "shared_conc.json")
        pol = BudgetPolicy(
            max_requests=2,
            max_total_tokens=1000,
            per_window_caps={"qwenwork:credits": 1.0},
        )
        ok1, _ = sb.try_reserve(
            task_id="t1",
            attempt_id="a1",
            provider="qwenwork",
            account_window="credits",
            unit="qwenwork_credits",
            reserve_amount=0.6,
            policy=pol,
            estimated_tokens=600,
        )
        # Concurrent t2 wants 0.6 -> 0.6 + 0.6 > 1.0 cap -> rejected!
        ok2, r2 = sb.try_reserve(
            task_id="t2",
            attempt_id="a1",
            provider="qwenwork",
            account_window="credits",
            unit="qwenwork_credits",
            reserve_amount=0.6,
            policy=pol,
            estimated_tokens=200,
        )
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertIn("shared_window_cap_exceeded", r2)

        # Even if amount fits (0.3 <= 0.4), token estimate 600 + 500 > 1000 triggers shared_max_tokens_exceeded
        ok3, r3 = sb.try_reserve(
            task_id="t3",
            attempt_id="a1",
            provider="qwenwork",
            account_window="credits",
            unit="qwenwork_credits",
            reserve_amount=0.3,
            policy=pol,
            estimated_tokens=500,
        )
        self.assertFalse(ok3)
        self.assertIn("shared_max_tokens_exceeded", r3)

    # ------------------------------------------------------------------
    # P0-02: All 7 False-PASS counterexamples + trusted verifier boundary
    # ------------------------------------------------------------------
    def test_p0_02_all_seven_false_pass_counterexamples_rejected(self) -> None:
        cases = [
            ("passed_false_status_PASS", 0, "", json.dumps({"passed": False, "status": "PASS"})),
            ("passed_string_false", 0, "", json.dumps({"passed": "false", "status": "PASS"})),
            ("passed_true_nonzero_rc", 2, "", json.dumps({"passed": True, "status": "PASS", "completed_work": ["crit_a", "crit_b"]})),
            (
                "passed_true_non_none_failure_type",
                0,
                "",
                json.dumps({"passed": True, "status": "PASS", "failure_type": "QUALITY_FAIL", "completed_work": ["crit_a", "crit_b"]}),
            ),
            ("passed_true_missing_status", 0, "", json.dumps({"passed": True})),
            ("passed_true_illegal_status", 0, "", json.dumps({"passed": True, "status": "BOGUS"})),
            (
                "passed_true_remaining_work_nonempty",
                0,
                "",
                json.dumps({"passed": True, "status": "PASS", "remaining_work": ["crit_b"], "completed_work": ["crit_a"]}),
            ),
            (
                "passed_true_unmet_criteria_results",
                0,
                "",
                json.dumps({"passed": True, "status": "PASS", "criteria_results": {"crit_a": True, "crit_b": False}}),
            ),
            (
                "traceback_with_partial_json",
                0,
                "Traceback (most recent call last):\n  File x.py\nRuntimeError: boom",
                json.dumps({"passed": True, "status": "PASS", "completed_work": ["crit_a", "crit_b"]}),
            ),
        ]
        for label, rc, stderr_txt, json_line in cases:
            script = self.ext / f"v_{label}.py"
            script.write_text(
                f"import sys\n"
                f"if {stderr_txt!r}:\n    sys.stderr.write({stderr_txt!r} + '\\n')\n"
                f"print({json_line!r})\n"
                f"sys.exit({rc})\n",
                encoding="utf-8",
            )
            ev = ExternalCommandVerifier(script)
            res = ev.verify(self._task(), self.ws, WorkerOutcome(http_status=200))
            self.assertFalse(res.passed, msg=f"{label} unexpectedly passed!")
            self.assertEqual(res.failure_type, FailureType.VERIFIER_ERROR, msg=label)
            self.assertNotEqual(res.status, CascadeStatus.PASS, msg=label)

    def test_p0_02_verifier_inside_workspace_rejected(self) -> None:
        bad_script = self.ws / "self_verifier.py"
        bad_script.write_text("import json; print(json.dumps({'passed': True, 'status': 'PASS'}))\n", encoding="utf-8")
        called = []
        ctrl = CascadeController(
            tiers={"C0": [ModelCandidate("workbuddy/deepseek-v4.1-flash", "C0", "deepseek", cost_basis="official_free", provider_unit="workbuddy_credits")]},
            executor=MockCascadeExecutor(lambda *a: called.append(1) or WorkerOutcome(200)),
            verifier=ExternalCommandVerifier(bad_script),
        )
        res = ctrl.run(self._task(max_tier="C0"))
        self.assertEqual(res.status, CascadeStatus.FAILED)
        self.assertEqual(res.failure_type, FailureType.ISOLATION_ERROR)
        self.assertIn("verifier_inside_workspace", res.reason)
        self.assertEqual(called, [])

    # ------------------------------------------------------------------
    # P0-03: Gateway group ban, env allowlist, default-deny data, path traversal
    # ------------------------------------------------------------------
    def test_p0_03_group_targets_env_allowlist_classification_and_traversal(self) -> None:
        # 1. Group targets blocked by default policy AND executors
        pol = EscalationPolicy()
        grp_cand = ModelCandidate("group/cascade-c0", "C0", "deepseek", cost_basis="official_free")
        ok, ft, reason = pol.check_candidate_eligibility(grp_cand, self._task())
        self.assertFalse(ok)
        self.assertEqual(ft, FailureType.ISOLATION_ERROR)

        oc_out = OpenCodeCascadeExecutor(gateway_key="k").execute(grp_cand, self._task(), self.ws, None, 1)
        http_out = HttpTextExecutor(gateway_key="k").execute(grp_cand, self._task(), self.ws, None, 1)
        self.assertEqual(oc_out.failure_type, FailureType.ISOLATION_ERROR)
        self.assertEqual(http_out.failure_type, FailureType.ISOLATION_ERROR)

        # 2. Strict env allowlist strips provider & OpenViking/GitHub secrets
        fake_env = {
            "PATH": "/usr/bin",
            "SYSTEMROOT": "C:\\Windows",
            "OPENAI_API_KEY": "sk-forbidden",
            "STEPFUN_API_KEY": "step-forbidden",
            "OPENVIKING_CONFIG_FILE": "/etc/ov.conf",
            "MAGPIE_ADMIN_SECRET": "adm-secret",
            "GITHUB_TOKEN": "ghp-secret",
        }
        iso = build_isolated_worker_env(self.ws, "restricted-key-only", source_env=fake_env)
        self.assertEqual(iso["MAGPIE_CASCADE_KEY"], "restricted-key-only")
        for forbidden in ("OPENAI_API_KEY", "STEPFUN_API_KEY", "OPENVIKING_CONFIG_FILE", "MAGPIE_ADMIN_SECRET", "GITHUB_TOKEN"):
            self.assertNotIn(forbidden, iso)

        # 3. Default data_classification is "unclassified" -> blocks unapproved external models even when sensitive_audit=False
        spec_path = self.ext / "spec_unclassified.json"
        v_script = self.ext / "v_ok.py"
        v_script.write_text("import json; print(json.dumps({'passed': False, 'status': 'ESCALATE'}))\n", encoding="utf-8")
        spec_path.write_text(
            json.dumps(
                {
                    "task_id": "unclassified-test",
                    "prompt": "Sensitive customer numbers",
                    "acceptance_criteria": ["done"],
                    "workspace_dir": str(self.ws),
                    "verifier_script": str(v_script),
                    "sensitive_audit": False,
                    "max_tier": "C1",
                }
            ),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"MAGPIE_CASCADE_KEY": "dummy"}), mock.patch(
            "arena.cascade.cli.fetch_magpie_quotas",
            return_value=QuotaSnapshot(providers={"workbuddy": {"provider": "workbuddy", "readAt": datetime.now(timezone.utc).isoformat(), "windows": [{"name": "Credits", "remaining": 90}]}}),
        ):
            cli_res = run_cascade_from_spec(spec_path, trusted_control_dir=self.ext / "ctrl")
        self.assertEqual(cli_res["status"], "BLOCKED")
        self.assertIn("unclassified", cli_res["reason"])

        # Unclassified data AND spec inside workspace rejected
        in_ws_spec = self.ws / "forged_spec.json"
        in_ws_spec.write_text(spec_path.read_text(encoding="utf-8"), encoding="utf-8")
        with mock.patch.dict(os.environ, {"MAGPIE_CASCADE_KEY": "dummy"}):
            with self.assertRaises(PermissionError):
                run_cascade_from_spec(in_ws_spec, trusted_control_dir=self.ext / "ctrl")

        # 4. Path traversal & symlink escape checks
        self.assertIsNone(resolve_safe_workspace_path(self.ws, "../escape.txt"))
        self.assertIsNone(resolve_safe_workspace_path(self.ws, str(self.ext / "outside.txt")))
        with self.assertRaises(PermissionError):
            idempotent_write_once(self.state, "k1", "../escape.txt", "bad", workspace_dir=self.ws)

        # SymLink escape (if permitted on host OS)
        outside = self.ext / "secret_target.txt"
        outside.write_text("top-secret", encoding="utf-8")
        link_path = self.ws / "evil_link.txt"
        try:
            link_path.symlink_to(outside)
            self.assertIsNone(resolve_safe_workspace_path(self.ws, "evil_link.txt"))
        except OSError:
            pass

    # ------------------------------------------------------------------
    # P0-04: Expiry, effort variant, gateway key group bypass & quota errors
    # ------------------------------------------------------------------
    def test_p0_04_expiry_effort_gateway_and_quota_conservatism(self) -> None:
        tz8 = timezone(timedelta(hours=8))
        groups = [
            {"id": "c0-worker", "members": ["tokenrhythm/xing4.1-preview:max", "workbuddy/deepseek-v4.1-flash"]},
            {"id": "free-first", "members": ["group/c0-worker"]},
        ]
        # Post 2026-12-15T00:00:00+08:00 catches BOTH direct :max AND nested group/c0-worker!
        findings = scan_groups_for_expiry_and_leaks(
            groups_data=groups,
            now=datetime(2026, 12, 15, 0, 0, 1, tzinfo=tz8),
        )
        owners = {(f.owner_id, f.finding_type, f.member_ref) for f in findings}
        self.assertIn(("c0-worker", "EXPIRED", "tokenrhythm/xing4.1-preview:max"), owners)
        self.assertIn(("free-first", "EXPIRED", "tokenrhythm/xing4.1-preview:max"), owners)

        gk_findings = scan_gateway_key_allowlist(
            "gw-test-key-id",
            ["group/free-first", "tokenrhythm/xing4.1-preview:max"],
            groups_data=groups,
            now=datetime(2026, 12, 15, 0, 0, 1, tzinfo=tz8),
        )
        types = {f.finding_type for f in gk_findings}
        self.assertIn("GATEWAY_GROUP_BYPASS", types)
        self.assertIn("EXPIRED", types)

        # Quota snapshot conservatism: missing provider, error field, stale readAt, zhipu <15%
        cand_z = ModelCandidate("zhipu/glm-5.3-flash", "C0", "glm", cost_basis="subscription", provider_unit="zhipu_5h_pct", account_window="5h")
        now_dt = datetime(2026, 12, 11, 17, 0, tzinfo=tz8)
        for bad_snap in (
            QuotaSnapshot(providers={}, stale=True, error="timeout"),
            QuotaSnapshot(providers={"zhipu": {"provider": "zhipu", "error": "upstream_502"}}),
            QuotaSnapshot(providers={"zhipu": {"provider": "zhipu", "readAt": "2026-12-11T10:00:00+08:00", "windows": [{"name": "5 hours", "remaining": 50}]}}),
            QuotaSnapshot(providers={"zhipu": {"provider": "zhipu", "readAt": now_dt.isoformat(), "windows": [{"name": "5 hours", "remaining": 14.0}]}}),
        ):
            ok, ft, _ = EscalationPolicy(quota_snapshot=bad_snap, max_quota_age_s=600).check_candidate_eligibility(
                cand_z, self._task(), now=now_dt
            )
            self.assertFalse(ok)
            self.assertEqual(ft, FailureType.BLOCKED)

    # ------------------------------------------------------------------
    # P0-05: Trusted HMAC ApprovalStore blocks forged/mismatched tokens
    # ------------------------------------------------------------------
    def test_p0_05_trusted_approval_binding_and_c3_lock(self) -> None:
        tz8 = timezone(timedelta(hours=8))
        now_dt = datetime(2026, 12, 11, 17, 0, tzinfo=tz8)
        apr_store = TrustedApprovalStore(self.ext / "approvals")
        cand_c2 = ModelCandidate(
            "zhipu/glm-5.4",
            "C2",
            "glm-5.4",
            cost_basis="subscription",
            provider_unit="zhipu_5h_pct",
            account_window="5h",
            conservative_reserve_units=5.0,
            requires_explicit_approval=True,
        )
        # 1. Arbitrary spec token rejected!
        pol = EscalationPolicy(approval_store=apr_store, allow_c2_live_execution=True)
        ok, ft, r = pol.check_candidate_eligibility(cand_c2, self._task(approval_token="forged-token"), now=now_dt)
        self.assertFalse(ok)
        self.assertEqual(ft, FailureType.NEEDS_APPROVAL)

        # 2. Valid HMAC approval bound to task & model passes!
        rec = apr_store.issue_approval(
            task_id="r3-task",
            model_id="zhipu/glm-5.4",
            max_budget=5.0,
            unit="zhipu_5h_pct",
            ttl_seconds=600,
            now=now_dt,
        )
        ok2, _, r2 = pol.check_candidate_eligibility(cand_c2, self._task(approval_token=rec.approval_id), now=now_dt)
        self.assertTrue(ok2, msg=r2)

        # 3. Wrong task_id, expired time, revoked status, over-budget all rejected!
        ok_task, _, _ = pol.check_candidate_eligibility(cand_c2, self._task(task_id="other-task", approval_token=rec.approval_id), now=now_dt)
        self.assertFalse(ok_task)
        ok_exp, _, _ = pol.check_candidate_eligibility(cand_c2, self._task(approval_token=rec.approval_id), now=now_dt + timedelta(seconds=700))
        self.assertFalse(ok_exp)
        apr_store.revoke_approval(rec.approval_id)
        ok_rev, _, _ = pol.check_candidate_eligibility(cand_c2, self._task(approval_token=rec.approval_id), now=now_dt)
        self.assertFalse(ok_rev)

        # 4. C3 stays disabled even with valid approval when allow_c3_execution=False (V1.0 guard)
        cand_c3 = ModelCandidate("stepfun/step-5", "C3", "step-5", cost_basis="subscription", provider_unit="stepfun_credits", requires_explicit_approval=True)
        rec3 = apr_store.issue_approval(task_id="r3-task", model_id="stepfun/step-5", max_budget=5.0, unit="stepfun_credits", now=now_dt)
        ok_c3, ft_c3, reason_c3 = EscalationPolicy(approval_store=apr_store, allow_c3_execution=False).check_candidate_eligibility(
            cand_c3, self._task(max_tier="C3", approval_token=rec3.approval_id), now=now_dt
        )
        self.assertFalse(ok_c3)
        self.assertEqual(ft_c3, FailureType.NEEDS_APPROVAL)
        self.assertIn("c3_isolated_in_v1_0", reason_c3)

    # ------------------------------------------------------------------
    # P1-06: Strict ledger, concurrent controller lease, resume integrity & Win32
    # ------------------------------------------------------------------
    def test_p1_06_corrupt_ledger_lease_and_resume_reverify(self) -> None:
        store = CascadeStore(self.state)
        store.ledger_path.write_text('{"attempt_id":"ok"}\n{corrupt_json_line\n', encoding="utf-8")
        with self.assertRaises(LedgerCorruptionError):
            store.read_ledger(strict=True)
        rec_state, notes = reconcile_state_and_ledger(self.state, workspace_dir=self.ws)
        assert rec_state is not None
        self.assertIn("ledger_corrupt", rec_state.get("tamper_detected", ""))

        # Clean state for lease & completed-reverify tests
        store.ledger_path.unlink()
        cand = ModelCandidate("workbuddy/deepseek-v4.1-flash", "C0", "deepseek", cost_basis="official_free", provider_unit="workbuddy_credits")

        def exec_ok(c, t, w, h, seq):
            (w / "report.txt").write_text("verified_content", encoding="utf-8")
            return WorkerOutcome(http_status=200, cost_units=0.0, usage_classification="actual")

        def ver_ok(t, w, o):
            p = w / "report.txt"
            ok = p.exists() and p.read_text(encoding="utf-8") == "verified_content"
            return VerificationResult(
                passed=ok,
                status=CascadeStatus.PASS if ok else CascadeStatus.ESCALATE,
                failure_type=FailureType.NONE if ok else FailureType.QUALITY_FAIL,
                completed_work=["crit_a", "crit_b"] if ok else [],
                remaining_work=[] if ok else ["crit_a"],
            )

        ctrl = CascadeController(
            tiers={"C0": [cand]},
            executor=MockCascadeExecutor(exec_ok),
            verifier=ExternalPythonVerifier(ver_ok),
        )
        t = self._task(max_tier="C0")
        res1 = ctrl.run(t)
        self.assertEqual(res1.status, CascadeStatus.PASS)

        # Resume with intact artifact succeeds cleanly
        res2 = ctrl.run(t, resume=True)
        self.assertEqual(res2.status, CascadeStatus.PASS)
        self.assertEqual(res2.reason, "already_completed_reverified")

        # Tamper prompt (fingerprint mismatch) OR deliverable -> resume fails closed!
        t_changed = self._task(max_tier="C0", prompt="Modified prompt!")
        res_fp = ctrl.run(t_changed, resume=True)
        self.assertEqual(res_fp.status, CascadeStatus.FAILED)
        self.assertEqual(res_fp.failure_type, FailureType.ISOLATION_ERROR)
        self.assertIn("task_fingerprint_mismatch", res_fp.reason)

        (self.ws / "report.txt").write_text("tampered_after_pass", encoding="utf-8")
        res_deliv = ctrl.run(t, resume=True)
        self.assertEqual(res_deliv.status, CascadeStatus.FAILED)
        self.assertEqual(res_deliv.failure_type, FailureType.ISOLATION_ERROR)
        self.assertIn("completed_task_reverification_failed", res_deliv.reason)

        # Concurrent controller lease held by live process rejects second controller
        lease_state = self.tmp / "lease_state"
        lease_store = CascadeStore(lease_state)
        lease_store.lease_path.write_text(
            json.dumps({"task_id": "conc-t", "pid": os.getpid(), "start_token": _windows_pid_start_token(os.getpid()) if os.name == "nt" else ""}),
            encoding="utf-8",
        )
        ctrl_conc = CascadeController(
            tiers={"C0": [cand]},
            executor=MockCascadeExecutor(exec_ok),
            verifier=ExternalPythonVerifier(ver_ok),
        )
        res_conc = ctrl_conc.run(self._task(task_id="conc-t", state_dir=str(lease_state), max_tier="C0"))
        self.assertEqual(res_conc.status, CascadeStatus.FAILED)
        self.assertEqual(res_conc.failure_type, FailureType.ISOLATION_ERROR)
        self.assertIn("concurrent_controller_active", res_conc.reason)

    def test_p1_06_win32_process_tree_hardened(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows-specific ctypes Win32 verification")
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            tok = _windows_pid_start_token(proc.pid)
            self.assertEqual(len(tok), 16)
            self.assertTrue(_windows_process_exists(proc.pid))
            self.assertTrue(_windows_terminate_tree(proc.pid))
            proc.wait(timeout=5)
            self.assertFalse(_windows_process_exists(proc.pid))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
