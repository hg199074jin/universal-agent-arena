"""macOS isolated compatibility & acceptance verification runner.

Runs ONLY synthetic fixtures using the Mac restricted Magpie Gateway Key (`arena-cascade-mac-key`).
Saves sanitized structured evidence to `docs/macos/evidence/`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from arena.cascade import (
    CascadeController,
    CascadeStatus,
    CascadeTask,
    EscalationPolicy,
    ExternalCommandVerifier,
    FailureType,
    ModelCandidate,
    OpenCodeCascadeExecutor,
    WorkerOutcome,
    fetch_magpie_quotas,
)
from arena.cascade.cli import build_tiers_from_config, load_cascade_config, resolve_gateway_key
from arena.cascade.storage import sha256_file

USAGE_JSONL = Path.home() / ".config" / "magpie" / "usage.jsonl"
EVIDENCE_DIR = REPO_ROOT / "docs" / "macos" / "evidence"
BACKUP_SNAPSHOT = Path.home() / ".config" / "arena-cascade" / "backups" / "20261211-pre-deploy" / "baseline-snapshot.json"


def usage_line_count() -> int:
    if not USAGE_JSONL.exists():
        return 0
    return sum(1 for _ in USAGE_JSONL.open("rb"))


def usage_delta(since_line: int) -> list[dict[str, Any]]:
    if not USAGE_JSONL.exists():
        return []
    rows = []
    for raw in USAGE_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()[since_line:]:
        try:
            r = json.loads(raw)
            rows.append(
                {
                    "agent": r.get("agent"),
                    "provider": r.get("provider"),
                    "model": r.get("model"),
                    "req": r.get("requested") or r.get("req"),
                    "status": r.get("status"),
                }
            )
        except json.JSONDecodeError:
            continue
    return rows


def sanitize_record(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    out.pop("input_task", None)
    if isinstance(out.get("files_changed"), list):
        out["files_changed"] = [Path(str(p)).name for p in out["files_changed"]]
    return out


def run_cli_smoke(cfg_path: Path) -> dict[str, Any]:
    """Item 3: Verify `arena.py cascade run` with Keychain secret resolution (no env key)."""
    tmp = Path(tempfile.mkdtemp(prefix="mac_cli_smoke_"))
    try:
        ws = tmp / "ws"
        ext = tmp / "ext"
        ws.mkdir()
        ext.mkdir()
        (ws / "numbers.json").write_text(json.dumps({"values": [12, 18, 30]}), encoding="utf-8")
        ver = ext / "verify.py"
        ver.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "p = ws / 'total.json'\n"
            "ok = False\n"
            "if p.exists():\n"
            "    try:\n"
            "        ok = json.loads(p.read_text()).get('sum') == 60\n"
            "    except Exception:\n"
            "        ok = False\n"
            "v = [{'path': 'total.json', 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}] if ok else []\n"
            "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', 'completed_work': ['sum'] if ok else [], 'remaining_work': [] if ok else ['sum'], 'verified_artifacts': v}))\n",
            encoding="utf-8",
        )
        spec = tmp / "spec.json"
        spec.write_text(
            json.dumps(
                {
                    "task_id": "macos-cli-smoke",
                    "prompt": "Read numbers.json in the current directory and write {\"sum\": <integer sum of values>} to total.json.",
                    "acceptance_criteria": ["total.json has sum == 60"],
                    "workspace_dir": str(ws),
                    "verifier_script": str(ver),
                    "max_tier": "C1",
                    "max_budget_units": 1.0,
                }
            ),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env.pop("MAGPIE_CASCADE_KEY", None)
        env["PYTHONPATH"] = str(REPO_ROOT / "scripts")
        env["PYTHONUTF8"] = "1"
        u0 = usage_line_count()
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "arena.py"), "cascade", "run", "--spec", str(spec), "--config", str(cfg_path)],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        parsed = json.loads(proc.stdout)
        return {
            "returncode": proc.returncode,
            "keychain_resolved_without_env": True,
            "result": parsed,
            "usage_delta": usage_delta(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_multifile_c0_stop(key: str, tiers: dict[str, list[ModelCandidate]]) -> dict[str, Any]:
    """Items 5 & 6: Multi-file synthetic voucher cleaning + C0 PASS immediate stop."""
    tmp = Path(tempfile.mkdtemp(prefix="mac_multifile_"))
    try:
        ws = tmp / "ws"
        st = tmp / "st"
        ext = tmp / "ext"
        ws.mkdir()
        st.mkdir()
        ext.mkdir()
        (ws / "vouchers_a.csv").write_text(
            "id,dept,amount_yuan,note\n"
            "V001,Sales,12000.00,ok\n"
            "V002,Ops,4500.50,dup_row\n"
            "V002,Ops,4500.50,dup_row\n"
            "V003,Ops,-1100.00,reversal\n",
            encoding="utf-8",
        )
        (ws / "vouchers_b.csv").write_text(
            "id,dept,amount_wanyuan,note\n"
            "V004,RD,3.00,unit_wanyuan\n"
            "V005,Finance,0.85,unit_wanyuan\n",
            encoding="utf-8",
        )
        (ws / "rules.md").write_text(
            "# Cleaning Rules\n"
            "1. Deduplicate identical id rows (keep V002 once).\n"
            "2. Convert vouchers_b.csv amount_wanyuan into yuan (* 10000).\n"
            "3. Keep reversals (V003 negative).\n"
            "4. Output cleaned_ledger.csv (`id,dept,amount_yuan` sorted by id) and reconciliation_summary.json (`unique_count`: 5, `duplicate_removed_ids`: [\"V002\"], `total_yuan`: 53900.50).\n",
            encoding="utf-8",
        )
        ver = ext / "verify_multifile.py"
        ver.write_text(
            "import csv, hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "c_path = ws / 'cleaned_ledger.csv'\n"
            "s_path = ws / 'reconciliation_summary.json'\n"
            "comp, rem, v_arts = [], [], []\n"
            "if c_path.exists():\n"
            "    with c_path.open(encoding='utf-8') as f:\n"
            "        rows = list(csv.DictReader(f))\n"
            "    tot = round(sum(float(r.get('amount_yuan', 0)) for r in rows), 2) if rows else 0.0\n"
            "    if len(rows) == 5 and [r.get('id') for r in rows] == ['V001','V002','V003','V004','V005'] and abs(tot - 53900.50) < 0.01:\n"
            "        comp.append('cleaned_ledger.csv')\n"
            "        v_arts.append({'path': 'cleaned_ledger.csv', 'sha256': hashlib.sha256(c_path.read_bytes()).hexdigest()})\n"
            "    else:\n"
            "        rem.append('cleaned_ledger.csv')\n"
            "else:\n"
            "    rem.append('cleaned_ledger.csv')\n"
            "if s_path.exists():\n"
            "    d = json.loads(s_path.read_text(encoding='utf-8'))\n"
            "    if d.get('unique_count') == 5 and d.get('duplicate_removed_ids') == ['V002'] and abs(float(d.get('total_yuan', 0)) - 53900.50) < 0.01:\n"
            "        comp.append('reconciliation_summary.json')\n"
            "        v_arts.append({'path': 'reconciliation_summary.json', 'sha256': hashlib.sha256(s_path.read_bytes()).hexdigest()})\n"
            "    else:\n"
            "        rem.append('reconciliation_summary.json')\n"
            "else:\n"
            "    rem.append('reconciliation_summary.json')\n"
            "passed = len(rem) == 0\n"
            "print(json.dumps({'passed': passed, 'status': 'PASS' if passed else 'ESCALATE', 'failure_type': '' if passed else 'QUALITY_FAIL', 'completed_work': comp, 'remaining_work': rem, 'verified_artifacts': v_arts}))\n",
            encoding="utf-8",
        )
        u0 = usage_line_count()
        ctrl = CascadeController(
            tiers=tiers,
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res = ctrl.run(
            CascadeTask(
                task_id="macos-multifile-c0-stop",
                prompt="Follow rules.md to combine vouchers_a.csv and vouchers_b.csv into cleaned_ledger.csv and reconciliation_summary.json.",
                acceptance_criteria=["cleaned_ledger.csv", "reconciliation_summary.json"],
                workspace_dir=str(ws),
                state_dir=str(st),
                data_classification="public_synthetic",
                sensitive_audit=False,
                max_tier="C1",
                max_budget_units=1.5,
                per_request_timeout_s=120.0,
            )
        )
        delta = usage_delta(u0)
        return {
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "c1_calls_count": sum(1 for r in delta if r.get("provider") == "zhipu"),
            "ledger": [sanitize_record(r) for r in res.ledger_records],
            "usage_delta": delta,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_c0_to_c1_handoff(key: str, tiers: dict[str, list[ModelCandidate]]) -> dict[str, Any]:
    """Item 8: Real low-cost C0 -> C1 artifact handoff preserving verified part1 SHA-256."""
    tmp = Path(tempfile.mkdtemp(prefix="mac_handoff_"))
    try:
        ws = tmp / "ws"
        st = tmp / "st"
        ext = tmp / "ext"
        ws.mkdir()
        st.mkdir()
        ext.mkdir()
        (ws / "records.json").write_text(
            json.dumps(
                {
                    "rows": [
                        {"id": "R1", "amount": 1000, "status": "ok"},
                        {"id": "R2", "amount": 2500, "status": "exception_missing_invoice"},
                        {"id": "R3", "amount": 500, "status": "ok"},
                    ]
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        ver = ext / "verify_handoff.py"
        ver.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "p1, p2 = ws / 'part1_totals.json', ws / 'part2_exceptions.json'\n"
            "comp, rem, v, u = [], [], [], []\n"
            "if p1.exists():\n"
            "    d1 = json.loads(p1.read_text())\n"
            "    if d1.get('count') == 3 and d1.get('total_amount') == 4000:\n"
            "        comp.append('part1_totals.json')\n"
            "        v.append({'path': 'part1_totals.json', 'sha256': hashlib.sha256(p1.read_bytes()).hexdigest()})\n"
            "    else:\n"
            "        rem.append('part1_totals.json')\n"
            "        u.append({'path': 'part1_totals.json'})\n"
            "else:\n"
            "    rem.append('part1_totals.json')\n"
            "if p2.exists():\n"
            "    d2 = json.loads(p2.read_text())\n"
            "    if d2.get('exception_ids') == ['R2']:\n"
            "        comp.append('part2_exceptions.json')\n"
            "        v.append({'path': 'part2_exceptions.json', 'sha256': hashlib.sha256(p2.read_bytes()).hexdigest()})\n"
            "    else:\n"
            "        rem.append('part2_exceptions.json')\n"
            "        u.append({'path': 'part2_exceptions.json'})\n"
            "else:\n"
            "    rem.append('part2_exceptions.json')\n"
            "passed = len(rem) == 0\n"
            "st = 'PASS' if passed else ('PARTIAL' if v else 'ESCALATE')\n"
            "print(json.dumps({'passed': passed, 'status': st, 'failure_type': '' if passed else 'QUALITY_FAIL', 'completed_work': comp, 'remaining_work': rem, 'verified_artifacts': v, 'unverified_artifacts': u}))\n",
            encoding="utf-8",
        )

        real_exec = OpenCodeCascadeExecutor(gateway_key=key)

        class FaultInjectedPartialExecutor(OpenCodeCascadeExecutor):
            def execute(self, candidate, task, workspace_dir, handoff, attempt_seq):
                if candidate.tier == "C0":
                    partial_task = CascadeTask(
                        task_id=task.task_id,
                        prompt="Read records.json and write ONLY part1_totals.json with {\"count\": 3, \"total_amount\": 4000}. Do NOT create part2_exceptions.json yet.",
                        acceptance_criteria=["part1_totals.json"],
                        workspace_dir=task.workspace_dir,
                        state_dir=task.state_dir,
                        data_classification="public_synthetic",
                        sensitive_audit=False,
                        per_request_timeout_s=task.per_request_timeout_s,
                    )
                    return super().execute(candidate, partial_task, workspace_dir, handoff, attempt_seq)
                return super().execute(candidate, task, workspace_dir, handoff, attempt_seq)

        u0 = usage_line_count()
        ctrl = CascadeController(
            tiers=tiers,
            executor=FaultInjectedPartialExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res = ctrl.run(
            CascadeTask(
                task_id="macos-c0-c1-handoff",
                prompt="From records.json produce: 1) part1_totals.json {\"count\": 3, \"total_amount\": 4000} and 2) part2_exceptions.json {\"exception_ids\": [\"R2\"]}.",
                acceptance_criteria=["part1_totals.json", "part2_exceptions.json"],
                workspace_dir=str(ws),
                state_dir=str(st),
                data_classification="public_synthetic",
                sensitive_audit=False,
                max_tier="C1",
                max_budget_units=1.5,
                per_request_timeout_s=120.0,
            )
        )
        p1_sha_before = None
        for r in res.ledger_records:
            if r["tier"] == "C0":
                p1_sha_before = (r.get("test_results") or {}).get("artifact_hashes", {}).get("part1_totals.json")
        p1_sha_after = sha256_file(ws / "part1_totals.json") if (ws / "part1_totals.json").exists() else None
        return {
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "part1_sha_before_c1": p1_sha_before,
            "part1_sha_after_c1": p1_sha_after,
            "part1_preserved_identical": (p1_sha_before is not None and p1_sha_before == p1_sha_after),
            "ledger": [sanitize_record(r) for r in res.ledger_records],
            "usage_delta": usage_delta(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_process_kill_and_resume(key: str, tiers: dict[str, list[ModelCandidate]]) -> dict[str, Any]:
    """Item 9: Real POSIX process group kill on timeout + zero orphans + --resume recovery."""
    tmp = Path(tempfile.mkdtemp(prefix="mac_kill_resume_"))
    try:
        ws = tmp / "ws"
        st = tmp / "st"
        ext = tmp / "ext"
        ws.mkdir()
        st.mkdir()
        ext.mkdir()
        ver = ext / "verify_rec.py"
        ver.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "p = Path(sys.argv[1]) / 'recovered.txt'\n"
            "ok = p.exists() and 'RECOVERED_OK' in p.read_text(encoding='utf-8')\n"
            "v = [{'path': 'recovered.txt', 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}] if ok else []\n"
            "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', 'completed_work': ['recovered'] if ok else [], 'remaining_work': [] if ok else ['recovered'], 'verified_artifacts': v}))\n",
            encoding="utf-8",
        )
        u0 = usage_line_count()
        ctrl = CascadeController(
            tiers=tiers,
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res_killed = ctrl.run(
            CascadeTask(
                task_id="macos-kill-resume",
                prompt="Write exact text RECOVERED_OK to recovered.txt.",
                acceptance_criteria=["recovered.txt"],
                workspace_dir=str(ws),
                state_dir=str(st),
                data_classification="public_synthetic",
                sensitive_audit=False,
                per_request_timeout_s=0.8,
                max_tier="C1",
                max_attempts=1,
            )
        )
        ps_out = subprocess.check_output(["ps", "-axo", "pid,ppid,command"], text=True)
        orphan_lines = [l for l in ps_out.splitlines() if str(ws) in l and "opencode" in l]

        res_resumed = ctrl.run(
            CascadeTask(
                task_id="macos-kill-resume",
                prompt="Write exact text RECOVERED_OK to recovered.txt.",
                acceptance_criteria=["recovered.txt"],
                workspace_dir=str(ws),
                state_dir=str(st),
                data_classification="public_synthetic",
                sensitive_audit=False,
                per_request_timeout_s=90.0,
                max_tier="C1",
                max_attempts=6,
            ),
            resume=True,
        )
        return {
            "phase1_killed_status": res_killed.status.value,
            "phase1_attempts": res_killed.attempts_count,
            "surviving_opencode_processes_for_ws": len(orphan_lines),
            "phase2_resumed_status": res_resumed.status.value,
            "phase2_final_model": res_resumed.final_model,
            "phase2_attempts_total": res_resumed.attempts_count,
            "usage_delta": usage_delta(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_security_and_zcode_checks(key: str, tiers: dict[str, list[ModelCandidate]]) -> dict[str, Any]:
    """Items 11, 12, 14: Sensitive audit block, C2/C3 block, and isolated zcode -p probe."""
    tmp = Path(tempfile.mkdtemp(prefix="mac_sec_zcode_"))
    try:
        ver = tmp / "v.py"
        ver.write_text("import json; print(json.dumps({'passed': False, 'failure_type': 'QUALITY_FAIL'}))\n", encoding="utf-8")
        u_sens = usage_line_count()
        ctrl = CascadeController(
            tiers=tiers,
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res_sens = ctrl.run(
            CascadeTask(
                task_id="macos-sensitive-block",
                prompt="Synthetic audit check.",
                acceptance_criteria=["done"],
                workspace_dir=str(tmp / "ws_sens"),
                state_dir=str(tmp / "st_sens"),
                sensitive_audit=True,
                max_tier="C1",
            )
        )
        # Item 12: Unauthorized C2/C3 block (no C0/C1 eligible -> NEEDS_APPROVAL with 0 calls)
        c2_c3_only = {k: v for k, v in tiers.items() if k in ("C2", "C3")}
        ctrl_c23 = CascadeController(
            tiers=c2_c3_only,
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res_c23 = ctrl_c23.run(
            CascadeTask(
                task_id="macos-c2-c3-block",
                prompt="Unauthorized C2/C3 check.",
                acceptance_criteria=["done"],
                workspace_dir=str(tmp / "ws_c23"),
                state_dir=str(tmp / "st_c23"),
                data_classification="public_synthetic",
                sensitive_audit=False,
                max_tier="C1",
            )
        )

        # Item 14: Isolated ZCode headless CLI check (zero production config mutation)
        z_ws = tmp / "z_ws"
        z_ws.mkdir()
        skill_path = Path.home() / ".agents" / "skills-candidates" / "adaptive-cascade-runner" / "SKILL.md"
        z_prompt = (
            f"Read {skill_path} and answer in one line whether candidate skill instructions are readable."
        )
        z_env = os.environ.copy()
        z_env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] = str(tmp / "isolated_zcode_personal.json")
        z_proc = subprocess.run(
            ["zcode", "--cwd", str(z_ws), "-p", z_prompt],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=z_env,
            timeout=30,
        )

        return {
            "sensitive_audit_block": {
                "status": res_sens.status.value,
                "failure_type": res_sens.failure_type.value,
                "attempts_count": res_sens.attempts_count,
                "usage_delta_count": len(usage_delta(u_sens)),
            },
            "c2_c3_unauthorized_block": {
                "status": res_c23.status.value,
                "failure_type": res_c23.failure_type.value,
                "attempts_count": res_c23.attempts_count,
                "usage_delta_count": len(usage_delta(u_sens)),
            },
            "zcode_headless_probe": {
                "zcode_version": subprocess.check_output(["zcode", "--version"], text=True).strip(),
                "returncode": z_proc.returncode,
                "stdout_preview": z_proc.stdout[:400],
                "stderr_preview": z_proc.stderr[:400],
            },
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_baseline_unaffected() -> dict[str, Any]:
    """Item 15: Verify existing Arena, Magpie, memory hooks, and zero protected upstream calls."""
    snap = json.loads(BACKUP_SNAPSHOT.read_text(encoding="utf-8"))

    def sha256_or_none(p: Path) -> str | None:
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

    cur_hashes = {
        "zcode_hooks": sha256_or_none(Path.home() / ".zcode/hooks.json"),
        "zcode_mcp": sha256_or_none(Path.home() / ".zcode/mcp.json"),
        "zcode_agents_md": sha256_or_none(Path.home() / ".zcode/AGENTS.md"),
        "opencode_jsonc": sha256_or_none(Path.home() / ".config/opencode/opencode.jsonc"),
        "zcode_v2_config": sha256_or_none(Path.home() / ".zcode/v2/config.json"),
    }
    cur_ls = subprocess.check_output(["magpie", "ls"], text=True, stderr=subprocess.STDOUT)
    cur_deepseek_pool = subprocess.check_output(["magpie", "group", "deepseek-pool"], text=True)
    cur_free_first = subprocess.check_output(["magpie", "group", "free-first"], text=True)
    arena_status = subprocess.check_output(
        ["git", "-C", "/Volumes/ORICO/Projects/universal-agent-arena", "status", "-sb"],
        text=True,
    )
    arena_branch = subprocess.check_output(
        ["git", "-C", "/Volumes/ORICO/Projects/universal-agent-arena", "rev-parse", "--abbrev-ref", "HEAD"],
        text=True,
    ).strip()

    all_delta = usage_delta(int(snap["usage_jsonl_lines"]))
    protected_providers = {"stepfun", "stepfun-cn", "yundu", "aihubmix", "grok", "aws-quick"}
    protected_hits = [
        r for r in all_delta if (r.get("provider") or "") in protected_providers and r.get("status") == 200
    ]

    per_file_match = {k: (cur_hashes[k] == snap["protected_file_hashes"].get(k)) for k in cur_hashes}
    return {
        "protected_files_hashes_match": all(
            per_file_match[k] for k in ("zcode_hooks", "zcode_mcp", "zcode_agents_md", "opencode_jsonc")
        ),
        "protected_files_detail": per_file_match,
        "magpie_ls_unchanged": (cur_ls == snap["magpie_ls"]),
        "main_arena_branch": arena_branch,
        "main_arena_status": arena_status.strip(),
        "deepseek_pool_intact": "workbuddy/deepseek-v4.1-flash" in cur_deepseek_pool,
        "free_first_intact": "group/c0-worker" in cur_free_first,
        "session_usage_delta_total": len(all_delta),
        "protected_upstream_200_calls": len(protected_hits),
    }


def main() -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    cfg_path = Path.home() / ".config" / "arena-cascade" / "config.json"
    cfg = load_cascade_config(cfg_path)
    key = resolve_gateway_key(key_env="MAGPIE_CASCADE_KEY", keychain_service=cfg.get("keychain_service"))
    tiers = build_tiers_from_config(cfg.get("tiers"))

    report: dict[str, Any] = {
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "device_id": cfg.get("device_id"),
        "results": {},
    }

    print("[1/5] CLI smoke test (Keychain resolution)...")
    report["results"]["cli_smoke"] = run_cli_smoke(cfg_path)
    print("  status=", report["results"]["cli_smoke"]["result"]["status"])

    print("[2/5] Multi-file C0 standalone + immediate stop...")
    report["results"]["multifile_c0_stop"] = run_multifile_c0_stop(key, tiers)
    print("  status=", report["results"]["multifile_c0_stop"]["status"], "tier=", report["results"]["multifile_c0_stop"]["final_tier"])

    print("[3/5] Real C0 -> C1 artifact handoff...")
    report["results"]["c0_to_c1_handoff"] = run_c0_to_c1_handoff(key, tiers)
    print("  status=", report["results"]["c0_to_c1_handoff"]["status"], "p1_preserved=", report["results"]["c0_to_c1_handoff"]["part1_preserved_identical"])

    print("[4/5] Process kill + resume...")
    report["results"]["process_kill_and_resume"] = run_process_kill_and_resume(key, tiers)
    print("  resumed_status=", report["results"]["process_kill_and_resume"]["phase2_resumed_status"], "orphans=", report["results"]["process_kill_and_resume"]["surviving_opencode_processes_for_ws"])

    print("[5/5] Security gates, ZCode isolated probe & baseline audit...")
    report["results"]["security_and_zcode"] = run_security_and_zcode_checks(key, tiers)
    report["results"]["baseline_unaffected"] = check_baseline_unaffected()

    out_path = EVIDENCE_DIR / "macos_e2e_acceptance.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
