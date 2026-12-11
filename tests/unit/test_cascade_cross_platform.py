from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from arena.cascade import (
    CascadeController,
    CascadeStatus,
    CascadeStore,
    CascadeTask,
    EscalationPolicy,
    ExternalPythonVerifier,
    FailureType,
    ModelCandidate,
    VerificationResult,
    idempotent_write_once,
)
from arena.cascade.cli import build_tiers_from_config, load_cascade_config, resolve_gateway_key
from arena.cascade.executors import resolve_opencode_bin
from arena.process import process_group_exists, terminate_process_group


def _child_lock_worker(state_dir: str, out_file: str, idx: int) -> None:
    # Helper imported/executed in subprocess for multi-process APFS/NTFS lock test
    from arena.cascade import AttemptRecord, CascadeStore, idempotent_write_once

    store = CascadeStore(state_dir)
    rec = AttemptRecord(
        task_id="mp-lock",
        attempt_id=f"mp-att-{idx:03d}",
        tier="C0",
        model="workbuddy/deepseek-v4.1-flash",
        input_task="lock test",
        acceptance_criteria=["ok"],
        completed_work=["ok"],
        remaining_work=[],
        artifact_paths=[],
        test_results={},
        failure_reason="",
        next_step="done",
        elapsed_ms=1,
        usage={},
        cost_or_quota={"cost_units": 0.0},
        status="PASS",
    )
    store.append_ledger(rec)
    idempotent_write_once(state_dir, "shared-step", out_file, "IDENTICAL_CONTENT\n")


class CascadeCrossPlatformTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="arena_xplat_"))

    def test_01_resolve_opencode_bin_posix_fallback(self) -> None:
        fake_bin = self.tmp / ".opencode" / "bin" / "opencode"
        fake_bin.parent.mkdir(parents=True)
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o755)
        with mock.patch("arena.cascade.executors.shutil.which", return_value=None):
            with mock.patch("arena.cascade.executors.os.name", "posix"):
                with mock.patch("arena.cascade.executors.Path.home", return_value=self.tmp):
                    resolved = resolve_opencode_bin()
                    self.assertEqual(resolved, str(fake_bin))

    @unittest.skipIf(os.name == "nt", "POSIX process group test")
    def test_02_posix_process_group_kills_parent_and_grandchild(self) -> None:
        pid_file = self.tmp / "grandchild.pid"
        script = (
            "import os, subprocess, sys, time\n"
            f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
            "time.sleep(30)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            import time
            deadline = time.monotonic() + 5.0
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(pid_file.exists(), "Grandchild PID was not written in time")
            grandchild_pid = int(pid_file.read_text().strip())

            ok = terminate_process_group(proc.pid, grace_seconds=1.5, reap=proc.poll)
            proc.wait(timeout=5)
            self.assertTrue(ok)
            self.assertFalse(process_group_exists(proc.pid))
            with self.assertRaises(ProcessLookupError):
                os.kill(grandchild_pid, 0)
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_03_multiprocess_lock_permissions_and_idempotency(self) -> None:
        state_dir = self.tmp / "state"
        out_file = self.tmp / "idempotent.txt"
        scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
        env = os.environ.copy()
        env["PYTHONPATH"] = scripts_dir
        env["PYTHONUTF8"] = "1"

        procs = []
        for idx in range(4):
            code = (
                "import sys; "
                f"sys.path.insert(0, {scripts_dir!r}); "
                "from arena.cascade.storage import CascadeStore, idempotent_write_once; "
                "from arena.cascade.models import AttemptRecord; "
                f"s = CascadeStore({str(state_dir)!r}); "
                "r = AttemptRecord(task_id='mp', attempt_id=f'a-{sys.argv[1]}', tier='C0', model='m', "
                "input_task='t', acceptance_criteria=['ok'], completed_work=['ok'], remaining_work=[], "
                "artifact_paths=[], test_results={}, failure_reason='', next_step='done', elapsed_ms=1, "
                "usage={}, cost_or_quota={'cost_units': 0.0}, status='PASS'); "
                "s.append_ledger(r); "
                f"idempotent_write_once({str(state_dir)!r}, 'k1', {str(out_file)!r}, 'ONCE_ONLY\\n')"
            )
            procs.append(subprocess.Popen([sys.executable, "-c", code, str(idx)], env=env))

        for p in procs:
            self.assertEqual(p.wait(timeout=15), 0)

        store = CascadeStore(state_dir)
        rows = store.read_ledger()
        self.assertEqual(len(rows), 4)
        self.assertEqual(out_file.read_text(encoding="utf-8"), "ONCE_ONLY\n")
        did_write, _ = idempotent_write_once(state_dir, "k1", out_file, "ONCE_ONLY\n")
        self.assertFalse(did_write)

        if os.name != "nt":
            with store.locked():
                mode = stat.S_IMODE(store.lock_path.stat().st_mode)
                self.assertEqual(mode, 0o600)

    def test_04_local_config_override_and_tier_parsing(self) -> None:
        cfg_file = self.tmp / "cascade.local.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "gateway_url": "http://127.0.0.1:3425/v1",
                    "device_id": "mac-test-node",
                    "keychain_service": "arena-cascade-mac-key",
                    "tiers": {
                        "C0": [
                            {
                                "model_id": "workbuddy/deepseek-v4.1-flash",
                                "tier": "C0",
                                "base_model_family": "deepseek-v4.1-flash",
                                "cost_basis": "official_free",
                                "provider_unit": "workbuddy_credits",
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        loaded = load_cascade_config(cfg_file)
        self.assertEqual(loaded["device_id"], "mac-test-node")
        tiers = build_tiers_from_config(loaded["tiers"])
        self.assertEqual(list(tiers.keys()), ["C0"])
        self.assertEqual(tiers["C0"][0].model_id, "workbuddy/deepseek-v4.1-flash")

    def test_05_keychain_lookup_and_env_precedence(self) -> None:
        with mock.patch.dict(os.environ, {"MAGPIE_CASCADE_KEY": "env-secret-key"}, clear=False):
            self.assertEqual(resolve_gateway_key("MAGPIE_CASCADE_KEY", "arena-cascade-mac-key"), "env-secret-key")

        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch("arena.cascade.cli.sys.platform", "darwin"):
                with mock.patch(
                    "arena.cascade.cli.subprocess.run",
                    return_value=mock.Mock(returncode=0, stdout="kc-secret-key\n"),
                ):
                    self.assertEqual(resolve_gateway_key("MAGPIE_CASCADE_KEY", "arena-cascade-mac-key"), "kc-secret-key")

    def test_06_free_period_expiry_and_unauthorized_c2_c3_gate(self) -> None:
        policy = EscalationPolicy(providers_path=None)
        xing = ModelCandidate(
            model_id="tokenrhythm/xing4.1-preview",
            tier="C0",
            base_model_family="xing4.1",
            cost_basis="official_free",
            free_until="2026-12-15T00:00:00+08:00",
        )
        c2 = ModelCandidate(
            model_id="zhipu/glm-5.4",
            tier="C2",
            base_model_family="glm-5.4",
            cost_basis="subscription",
        )
        c3 = ModelCandidate(
            model_id="stepfun/step-5",
            tier="C3",
            base_model_family="step-5",
            cost_basis="subscription",
            requires_explicit_approval=True,
        )
        task = CascadeTask(
            task_id="gate-test",
            prompt="p",
            acceptance_criteria=["a"],
            workspace_dir=str(self.tmp / "ws"),
            state_dir=str(self.tmp / "st"),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
        )
        ok_before, _, _ = policy.check_candidate_eligibility(
            xing, task, now=datetime(2026, 12, 11, 22, 0, tzinfo=timezone(timedelta(hours=8)))
        )
        self.assertTrue(ok_before)

        ok_at, ft_at, _ = policy.check_candidate_eligibility(
            xing, task, now=datetime(2026, 12, 15, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        )
        self.assertFalse(ok_at)
        self.assertEqual(ft_at, FailureType.BLOCKED)

        ok_c2, ft_c2, _ = policy.check_candidate_eligibility(c2, task)
        self.assertFalse(ok_c2)
        self.assertEqual(ft_c2, FailureType.NEEDS_APPROVAL)

        ok_c3, ft_c3, _ = policy.check_candidate_eligibility(c3, task)
        self.assertFalse(ok_c3)
        self.assertEqual(ft_c3, FailureType.NEEDS_APPROVAL)


if __name__ == "__main__":
    unittest.main()
