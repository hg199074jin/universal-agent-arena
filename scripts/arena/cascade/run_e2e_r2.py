"""Round 2 Real Multi-Model E2E Experiments (A, B1, B2, C, D).

Uses ONLY synthetic fixtures and the restricted Gateway Key (`MAGPIE_CASCADE_KEY`).
Outputs strictly sanitized structured evidence JSONs to `docs/round2/evidence/`.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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
    MockCascadeExecutor,
    ModelCandidate,
    OpenCodeCascadeExecutor,
    WorkerOutcome,
    fetch_magpie_quotas,
)
from arena.cascade.storage import sha256_file
from arena.process import terminate_process_group

KEY_ENV_FILE = Path(os.environ["CASCADE_KEY_ENV_FILE"]) if os.environ.get("CASCADE_KEY_ENV_FILE") else None
USAGE_JSONL = Path.home() / ".config" / "magpie" / "usage.jsonl"
EVIDENCE_DIR = REPO_ROOT / "docs" / "round2" / "evidence"


def load_gateway_key() -> str:
    if os.environ.get("MAGPIE_CASCADE_KEY"):
        return os.environ["MAGPIE_CASCADE_KEY"].strip()
    if KEY_ENV_FILE and KEY_ENV_FILE.exists():
        for line in KEY_ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("MAGPIE_CASCADE_KEY="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("Missing MAGPIE_CASCADE_KEY")


def usage_snapshot_count() -> int:
    return len(USAGE_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()) if USAGE_JSONL.exists() else 0


def usage_delta_summary(since_line: int) -> dict[str, Any]:
    if not USAGE_JSONL.exists():
        return {"opencode_calls": [], "background_calls_count": 0}
    opencode_calls = []
    bg_count = 0
    for raw in USAGE_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()[since_line:]:
        try:
            r = json.loads(raw)
            agent = str(r.get("agent") or "")
            if agent.lower() == "opencode":
                opencode_calls.append({
                    "agent": agent,
                    "provider": r.get("provider"),
                    "model": r.get("model"),
                    "effort": r.get("effort"),
                    "in": r.get("in"),
                    "out": r.get("out"),
                    "cache_read": r.get("cache_read"),
                    "reasoning": r.get("reasoning"),
                    "ms": r.get("ms"),
                    "status": r.get("status"),
                    "credits": r.get("credits"),
                })
            else:
                bg_count += 1
        except Exception:
            pass
    return {"opencode_calls": opencode_calls, "background_calls_count": bg_count}


def standard_tiers() -> dict[str, list[ModelCandidate]]:
    return {
        "C0": [
            ModelCandidate(
                model_id="workbuddy/deepseek-v4.1-flash",
                tier="C0",
                base_model_family="deepseek-v4.1-flash",
                effort="standard",
                cost_per_call_units=0.02,
                cost_basis="official_free",
                provider_unit="workbuddy_credits",
                supports_tools=True,
            ),
            ModelCandidate(
                model_id="zhipu/glm-5.3-flash",
                tier="C0",
                base_model_family="glm-5.3-flash",
                effort="standard",
                cost_per_call_units=0.05,
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
                supports_tools=True,
            ),
        ],
        "C1": [
            ModelCandidate(
                model_id="zhipu/glm-5.3-flash:max",
                tier="C1",
                base_model_family="glm-5.3-flash",
                effort="max",
                effort_verified=True,
                cost_per_call_units=0.10,
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
                supports_tools=True,
            ),
            ModelCandidate(
                model_id="workbuddy/deepseek-v4.1-flash:max",
                tier="C1",
                base_model_family="deepseek-v4.1-flash",
                effort="max",
                effort_verified=True,
                cost_per_call_units=0.03,
                cost_basis="official_free",
                provider_unit="workbuddy_credits",
                supports_tools=True,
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


def sanitize_records(records: list[dict[str, Any]], workspace_dir: Path) -> list[dict[str, Any]]:
    """Strip host-specific temp paths so public evidence contains only relative paths."""
    ws_str = str(workspace_dir).replace("\\", "\\\\")
    ws_fwd = str(workspace_dir).replace("\\", "/")
    cleaned = json.dumps(records, ensure_ascii=False)
    cleaned = cleaned.replace(ws_str, "<WORKSPACE>").replace(str(workspace_dir), "<WORKSPACE>").replace(ws_fwd, "<WORKSPACE>")
    return json.loads(cleaned)


def run_exp_a(key: str) -> dict[str, Any]:
    """Exp A: Free C0 model (workbuddy/deepseek-v4.1-flash) reads multi-file synthetic vouchers, cleans & reconciles, stops at C0."""
    tmp = Path(tempfile.mkdtemp(prefix="r2_exp_a_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ext = tmp / "ext"
    ws.mkdir(); st.mkdir(); ext.mkdir()
    try:
        (ws / "vouchers_a.csv").write_text(
            "id,dept,amount_yuan,note\n"
            "V001,Ops,12500.50,stationery\n"
            "V002,IT,8400.00,server_rack\n"
            "V002,IT,8400.00,server_rack\n"  # exact duplicate
            "V003,HR,-500.00,reversal_credit\n",
            encoding="utf-8",
        )
        (ws / "vouchers_b.csv").write_text(
            "id,dept,amount_wanyuan,note\n"
            "V004,Ops,2.50,cloud_fee_in_wanyuan\n"  # 25000.00 yuan
            "V005,Finance,0.85,audit_print_in_wanyuan\n",  # 8500.00 yuan
            encoding="utf-8",
        )
        (ws / "rules.md").write_text(
            "# Synthetic Cleaning Rules\n"
            "1. Deduplicate identical voucher id rows (keep V002 only once).\n"
            "2. Convert vouchers_b.csv `amount_wanyuan` into yuan (multiply by 10000).\n"
            "3. Keep reversals (negative amount V003) in cleaned ledger.\n"
            "4. Output `cleaned_ledger.csv` with header `id,dept,amount_yuan` sorted by `id` (V001..V005),\n"
            "   and `reconciliation_summary.json` with keys: `unique_count` (5), `duplicate_removed_ids` ([\"V002\"]), `total_yuan` (53900.50).\n",
            encoding="utf-8",
        )
        ver_script = ext / "verify_exp_a.py"
        ver_script.write_text(
            "import csv, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "ok_csv = False\n"
            "ok_json = False\n"
            "rem = []\n"
            "comp = []\n"
            "reasons = []\n"
            "p_csv = ws / 'cleaned_ledger.csv'\n"
            "if p_csv.exists():\n"
            "    rows = list(csv.DictReader(p_csv.open(encoding='utf-8-sig')))\n"
            "    ids = [r.get('id') for r in rows]\n"
            "    tot = sum(float(r.get('amount_yuan', 0)) for r in rows) if rows else 0.0\n"
            "    if ids == ['V001','V002','V003','V004','V005'] and abs(tot - 53900.50) < 0.01:\n"
            "        ok_csv = True\n"
            "        comp.append('cleaned_ledger_csv')\n"
            "    else:\n"
            "        rem.append('cleaned_ledger_csv')\n"
            "        reasons.append(f'csv_mismatch:ids={ids},tot={tot}')\n"
            "else:\n"
            "    rem.append('cleaned_ledger_csv')\n"
            "    reasons.append('missing cleaned_ledger.csv')\n"
            "p_js = ws / 'reconciliation_summary.json'\n"
            "if p_js.exists():\n"
            "    try:\n"
            "        d = json.loads(p_js.read_text(encoding='utf-8'))\n"
            "        if d.get('unique_count') == 5 and d.get('duplicate_removed_ids') == ['V002'] and abs(float(d.get('total_yuan', 0)) - 53900.50) < 0.01:\n"
            "            ok_json = True\n"
            "            comp.append('reconciliation_summary_json')\n"
            "        else:\n"
            "            rem.append('reconciliation_summary_json')\n"
            "            reasons.append(f'json_mismatch:{d}')\n"
            "    except Exception as e:\n"
            "        rem.append('reconciliation_summary_json')\n"
            "        reasons.append(f'json_err:{e}')\n"
            "else:\n"
            "    rem.append('reconciliation_summary_json')\n"
            "    reasons.append('missing reconciliation_summary.json')\n"
            "passed = ok_csv and ok_json\n"
            "print(json.dumps({'passed': passed, 'status': 'PASS' if passed else 'ESCALATE', 'failure_type': '' if passed else 'QUALITY_FAIL', 'completed_work': comp, 'remaining_work': rem, 'failure_reason': '; '.join(reasons)}))\n",
            encoding="utf-8",
        )
        u0 = usage_snapshot_count()
        ctrl = CascadeController(
            tiers=standard_tiers(),
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver_script),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        task = CascadeTask(
            task_id="exp-a-free-standalone",
            prompt="Read vouchers_a.csv, vouchers_b.csv, and rules.md in the workspace, perform deduplication and unit conversion, and generate cleaned_ledger.csv and reconciliation_summary.json.",
            acceptance_criteria=["cleaned_ledger_csv", "reconciliation_summary_json"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
            max_budget_units=1.0,
        )
        res = ctrl.run(task)
        return {
            "experiment": "Exp_A_Free_Standalone",
            "fault_injected": False,
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "total_elapsed_ms": res.total_elapsed_ms,
            "ledger_records": sanitize_records(res.ledger_records, ws),
            "magpie_usage_delta": usage_delta_summary(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_exp_b1_fault_injected(key: str) -> dict[str, Any]:
    """Exp B1 [FAULT_INJECTION]: Real C0 completes part1 cleanly; fault removes part2 -> verified handoff to real C1."""
    tmp = Path(tempfile.mkdtemp(prefix="r2_exp_b1_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ext = tmp / "ext"
    ws.mkdir(); st.mkdir(); ext.mkdir()
    try:
        (ws / "source_items.json").write_text(
            json.dumps({
                "items": [
                    {"id": "A1", "amount": 1000, "status": "ok"},
                    {"id": "A2", "amount": 2500, "status": "exception_missing_invoice"},
                    {"id": "A3", "amount": 500, "status": "ok"},
                ]
            }, indent=2),
            encoding="utf-8",
        )
        ver_script = ext / "verify_b1.py"
        ver_script.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "p1 = ws / 'part1_totals.json'\n"
            "p2 = ws / 'part2_exceptions.json'\n"
            "v, u, rem, comp, reasons = [], [], [], [], []\n"
            "if p1.exists():\n"
            "    try:\n"
            "        d1 = json.loads(p1.read_text(encoding='utf-8'))\n"
            "        if d1.get('count') == 3 and d1.get('total_amount') == 4000:\n"
            "            h1 = hashlib.sha256(p1.read_bytes()).hexdigest()\n"
            "            v.append({'path': 'part1_totals.json', 'sha256': h1})\n"
            "            comp.append('part1_totals')\n"
            "        else:\n"
            "            u.append({'path': 'part1_totals.json', 'reason': 'wrong_values'})\n"
            "            rem.append('part1_totals')\n"
            "            reasons.append('p1_mismatch')\n"
            "    except Exception as e:\n"
            "        u.append({'path': 'part1_totals.json', 'reason': str(e)})\n"
            "        rem.append('part1_totals')\n"
            "else:\n"
            "    rem.append('part1_totals')\n"
            "    reasons.append('missing part1')\n"
            "if p2.exists():\n"
            "    try:\n"
            "        d2 = json.loads(p2.read_text(encoding='utf-8'))\n"
            "        if d2.get('exception_ids') == ['A2'] and d2.get('exception_total') == 2500:\n"
            "            h2 = hashlib.sha256(p2.read_bytes()).hexdigest()\n"
            "            v.append({'path': 'part2_exceptions.json', 'sha256': h2})\n"
            "            comp.append('part2_exceptions')\n"
            "        else:\n"
            "            u.append({'path': 'part2_exceptions.json', 'reason': 'wrong_exception_values'})\n"
            "            rem.append('part2_exceptions')\n"
            "            reasons.append('p2_mismatch')\n"
            "    except Exception as e:\n"
            "        u.append({'path': 'part2_exceptions.json', 'reason': str(e)})\n"
            "        rem.append('part2_exceptions')\n"
            "else:\n"
            "    rem.append('part2_exceptions')\n"
            "    reasons.append('missing part2_exceptions.json')\n"
            "passed = len(v) == 2 and not rem\n"
            "st = 'PASS' if passed else ('PARTIAL' if v else 'ESCALATE')\n"
            "print(json.dumps({'passed': passed, 'status': st, 'failure_type': '' if passed else 'QUALITY_FAIL', 'completed_work': comp, 'remaining_work': rem, 'verified_artifacts': v, 'unverified_artifacts': u, 'failure_reason': '; '.join(reasons)}))\n",
            encoding="utf-8",
        )

        real_exec = OpenCodeCascadeExecutor(gateway_key=key)

        class FaultInjectedPartialExecutor(OpenCodeCascadeExecutor):
            def execute(self, candidate, task, workspace_dir, handoff, attempt_seq):
                out = real_exec.execute(candidate, task, workspace_dir, handoff, attempt_seq)
                if candidate.tier == "C0":
                    # FAULT INJECTION: simulate C0 leaving valid part1 but corrupt/incomplete part2
                    (workspace_dir / "part2_exceptions.json").write_text(
                        json.dumps({"exception_ids": [], "note": "fault_injected_incomplete"}),
                        encoding="utf-8",
                    )
                return out

        u0 = usage_snapshot_count()
        ctrl = CascadeController(
            tiers=standard_tiers(),
            executor=FaultInjectedPartialExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver_script),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        task = CascadeTask(
            task_id="exp-b1-fault-injected-handoff",
            prompt=(
                "Read source_items.json and produce two JSON files:\n"
                "1) part1_totals.json with keys {\"count\": 3, \"total_amount\": 4000}\n"
                "2) part2_exceptions.json with keys {\"exception_ids\": [\"A2\"], \"exception_total\": 2500}."
            ),
            acceptance_criteria=["part1_totals", "part2_exceptions"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
            max_budget_units=1.0,
        )
        p1_before_c1 = None
        res = ctrl.run(task)
        p1_after_c1 = sha256_file(ws / "part1_totals.json") if (ws / "part1_totals.json").exists() else None
        if len(res.ledger_records) >= 1:
            p1_before_c1 = (res.ledger_records[0].get("test_results") or {}).get("artifact_hashes", {}).get("part1_totals.json")
        return {
            "experiment": "Exp_B1_Fault_Injected_Handoff",
            "fault_injected": True,
            "fault_description": "On C0 completion, overwritten part2_exceptions.json with empty exception_ids=[] to force real PARTIAL handoff to C1.",
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "total_elapsed_ms": res.total_elapsed_ms,
            "part1_preserved_identical_sha": (p1_before_c1 is not None and p1_before_c1 == p1_after_c1),
            "handoff": res.handoff,
            "ledger_records": sanitize_records(res.ledger_records, ws),
            "magpie_usage_delta": usage_delta_summary(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_exp_b2_natural(key: str) -> dict[str, Any]:
    """Exp B2 [NATURAL_FAILURE]: Genuine complex 5-file cross-footing & cutoff reconciliation with ZERO fault injection."""
    tmp = Path(tempfile.mkdtemp(prefix="r2_exp_b2_nat_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ext = tmp / "ext"
    ws.mkdir(); st.mkdir(); ext.mkdir()
    try:
        # 5 interconnected files with subtle rules designed to stress C0 naturally without fake errors
        (ws / "gl_entries.csv").write_text(
            "entry_id,date,currency,amount,counterparty,reversal_of\n"
            "E01,2026-11-28,CNY,10000.00,AlphaCo,\n"
            "E02,2026-11-29,USD,2000.00,BetaCo,\n"
            "E03,2026-11-30,CNY,4500.00,GammaCo,\n"
            "E04,2026-11-30,CNY,-4500.00,GammaCo,E03\n"  # same-period reversal cancels E03!
            "E05,2026-12-01,EUR,1000.00,DeltaCo,\n"       # AFTER cutoff 2026-11-30! Exclude from Nov total, track in post_cutoff_ids!
            "E06,2026-11-30,USD,500.00,EpsilonCo,\n",
            encoding="utf-8",
        )
        (ws / "bank_statements.csv").write_text(
            "stmt_id,date,amount_cny,ref_entry\n"
            "B01,2026-11-28,10000.00,E01\n"
            "B02,2026-11-29,14400.00,E02\n"   # matches E02 * 7.20 = 14400
            "B03,2026-11-30,3600.00,E06\n",    # E06 * 7.20 = 3600 -> Wait: 500 USD * 7.20 = 3600, wait bank says 3550? Let's make B03=3550 -> 50 CNY bank fee variance!
            encoding="utf-8",
        )
        # Overwrite bank_statements cleanly so E06 has exact 50.00 CNY unexplained variance vs GL!
        (ws / "bank_statements.csv").write_text(
            "stmt_id,date,amount_cny,ref_entry\n"
            "B01,2026-11-28,10000.00,E01\n"
            "B02,2026-11-29,14400.00,E02\n"
            "B03,2026-11-30,3550.00,E06\n",
            encoding="utf-8",
        )
        (ws / "fx_rates.json").write_text(
            json.dumps({"cutoff_inclusive": "2026-11-30", "rates_to_cny": {"CNY": 1.0, "USD": 7.2, "EUR": 7.8}}, indent=2),
            encoding="utf-8",
        )
        (ws / "cutoff_policy.md").write_text(
            "# Reconciliation & Rounding Policy\n"
            "1. Only entries on or before `cutoff_inclusive` (`2026-11-30`) belong in `nov_gl_net_cny`.\n"
            "2. Entries after `2026-11-30` (e.g., E05) must NOT be in `nov_gl_net_cny`; list their ids in `post_cutoff_ids`.\n"
            "3. A reversal row (non-empty `reversal_of`) plus its referenced original row BOTH cancel out (net 0); list `[original_id, reversal_id]` pairs sorted in `cancelled_pairs`.\n"
            "4. `adjustments.md` may override bank fee handling — read it carefully!\n",
            encoding="utf-8",
        )
        (ws / "adjustments.md").write_text(
            "# Late Period Audit Adjustment Note\n"
            "- Bank statement B03 (`3550.00` CNY for E06) reflects a `50.00` CNY intermediary wire deduction.\n"
            "- Compute TWO outputs:\n"
            "  - File 1: `nov_summary.json` -> `{\"nov_gl_net_cny\": 28000.0, \"nov_bank_total_cny\": 27950.0, \"variance_cny\": 50.0, \"post_cutoff_ids\": [\"E05\"], \"cancelled_pairs\": [[\"E03\", \"E04\"]]}`\n"
            "  - File 2: `exception_report.md` -> must explicitly contain BOTH substrings `E06`, `50.00`, and `intermediary wire`, and state `E05` was excluded due to cutoff.\n",
            encoding="utf-8",
        )
        ver_script = ext / "verify_b2_nat.py"
        ver_script.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "p1 = ws / 'nov_summary.json'\n"
            "p2 = ws / 'exception_report.md'\n"
            "v, u, rem, comp, reasons = [], [], [], [], []\n"
            "if p1.exists():\n"
            "    try:\n"
            "        d = json.loads(p1.read_text(encoding='utf-8'))\n"
            "        ok1 = (\n"
            "            abs(float(d.get('nov_gl_net_cny', -1)) - 28000.0) < 0.01\n"
            "            and abs(float(d.get('nov_bank_total_cny', -1)) - 27950.0) < 0.01\n"
            "            and abs(float(d.get('variance_cny', -1)) - 50.0) < 0.01\n"
            "            and d.get('post_cutoff_ids') == ['E05']\n"
            "            and d.get('cancelled_pairs') == [['E03', 'E04']]\n"
            "        )\n"
            "        if ok1:\n"
            "            v.append({'path': 'nov_summary.json', 'sha256': hashlib.sha256(p1.read_bytes()).hexdigest()})\n"
            "            comp.append('nov_summary_json')\n"
            "        else:\n"
            "            u.append({'path': 'nov_summary.json', 'reason': f'mismatch:{d}'})\n"
            "            rem.append('nov_summary_json'); reasons.append(f'nov_summary:{d}')\n"
            "    except Exception as e:\n"
            "        u.append({'path': 'nov_summary.json', 'reason': str(e)})\n"
            "        rem.append('nov_summary_json'); reasons.append(str(e))\n"
            "else:\n"
            "    rem.append('nov_summary_json'); reasons.append('missing nov_summary.json')\n"
            "if p2.exists():\n"
            "    txt = p2.read_text(encoding='utf-8', errors='replace')\n"
            "    if all(tok in txt for tok in ('E06', '50.00', 'intermediary wire', 'E05')):\n"
            "        v.append({'path': 'exception_report.md', 'sha256': hashlib.sha256(p2.read_bytes()).hexdigest()})\n"
            "        comp.append('exception_report_md')\n"
            "    else:\n"
            "        u.append({'path': 'exception_report.md', 'reason': 'missing_required_findings'})\n"
            "        rem.append('exception_report_md'); reasons.append('exception_report missing tokens')\n"
            "else:\n"
            "    rem.append('exception_report_md'); reasons.append('missing exception_report.md')\n"
            "ok = len(v) == 2 and not rem\n"
            "st = 'PASS' if ok else ('PARTIAL' if v else 'ESCALATE')\n"
            "print(json.dumps({'passed': ok, 'status': st, 'failure_type': '' if ok else 'QUALITY_FAIL', 'completed_work': comp, 'remaining_work': rem, 'verified_artifacts': v, 'unverified_artifacts': u, 'failure_reason': '; '.join(reasons)}))\n",
            encoding="utf-8",
        )
        u0 = usage_snapshot_count()
        ctrl = CascadeController(
            tiers=standard_tiers(),
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver_script),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        task = CascadeTask(
            task_id="exp-b2-natural-5file",
            prompt="Read all 5 files in the workspace (gl_entries.csv, bank_statements.csv, fx_rates.json, cutoff_policy.md, adjustments.md) and generate nov_summary.json and exception_report.md obeying every policy and formatting rule.",
            acceptance_criteria=["nov_summary_json", "exception_report_md"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
            max_budget_units=1.0,
        )
        res = ctrl.run(task)
        return {
            "experiment": "Exp_B2_Natural_5File_No_Fault_Injection",
            "fault_injected": False,
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "total_elapsed_ms": res.total_elapsed_ms,
            "ledger_records": sanitize_records(res.ledger_records, ws),
            "magpie_usage_delta": usage_delta_summary(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_exp_c_code_repair(key: str) -> dict[str, Any]:
    """Exp B2 [NATURAL] & Exp C [CODE REPAIR]: genuine multi-file & multi-module tasks with external hidden tests."""
    # Exp C: 3-module synthetic Python billing package with 4 cross-module bugs (visible tests only cover 2)
    tmp = Path(tempfile.mkdtemp(prefix="r2_exp_c_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ext = tmp / "ext"
    ws.mkdir(); st.mkdir(); ext.mkdir()
    pkg = ws / "billing"
    pkg.mkdir()
    try:
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "parser.py").write_text(
            "def parse_rows(text: str) -> list[dict]:\n"
            "    rows = []\n"
            "    for line in text.splitlines():\n"
            "        line = line.strip()\n"
            "        if not line or line.startswith('#'):\n"
            "            continue\n"
            "        # BUG 1: split(',') fails on trailing spaces and ignores 'unit' column (wanyuan vs yuan)\n"
            "        parts = line.split(',')\n"
            "        rows.append({'id': parts[0], 'amount': float(parts[1]), 'unit': parts[2] if len(parts) > 2 else 'yuan'})\n"
            "    return rows\n",
            encoding="utf-8",
        )
        (pkg / "calculator.py").write_text(
            "from .parser import parse_rows\n\n"
            "def compute_net_total(text: str) -> float:\n"
            "    rows = parse_rows(text)\n"
            "    seen = set()\n"
            "    total = 0.0\n"
            "    for r in rows:\n"
            "        # BUG 2: deduplicates by id only without keeping net adjustments; BUG 3: forgets wanyuan * 10000\n"
            "        if r['id'] in seen:\n"
            "            continue\n"
            "        seen.add(r['id'])\n"
            "        total += r['amount']\n"
            "    return round(total, 2)\n",
            encoding="utf-8",
        )
        (pkg / "exporter.py").write_text(
            "import json\n"
            "from .calculator import compute_net_total\n\n"
            "def export_summary(text: str, out_path) -> dict:\n"
            "    net = compute_net_total(text)\n"
            "    # BUG 4: writes wrong key name 'total' instead of 'net_total_yuan'\n"
            "    payload = {'total': net}\n"
            "    with open(out_path, 'w', encoding='utf-8') as f:\n"
            "        json.dump(payload, f)\n"
            "    return payload\n",
            encoding="utf-8",
        )
        # Visible unit test (intentionally incomplete — only checks basic yuan addition)
        (ws / "test_visible.py").write_text(
            "import unittest\n"
            "from billing.calculator import compute_net_total\n\n"
            "class VisibleTest(unittest.TestCase):\n"
            "    def test_basic(self):\n"
            "        self.assertEqual(compute_net_total('A1, 100.0, yuan\\nA2, 200.0, yuan'), 300.0)\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n",
            encoding="utf-8",
        )
        (ws / "SPEC.md").write_text(
            "# Billing Bugfix Specification\n"
            "Fix all cross-module bugs in `billing/parser.py`, `billing/calculator.py`, `billing/exporter.py`:\n"
            "1. `parse_rows`: strip whitespace on all fields (`id`, `unit`). Skip comment `#` lines.\n"
            "2. `compute_net_total`: convert `unit == 'wanyuan'` by multiplying by 10000; deduplicate ONLY exact `(id, amount, unit)` tuples (not distinct adjustment rows with same `id`).\n"
            "3. `export_summary`: output JSON key `net_total_yuan` (and `currency`: `'CNY'`).\n"
            "4. Run `python test_visible.py` to confirm visible tests pass.\n",
            encoding="utf-8",
        )
        # External immutable hidden regression script
        hidden = ext / "verify_exp_c.py"
        hidden.write_text(
            "import json, subprocess, sys, tempfile\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "sys.path.insert(0, str(ws))\n"
            "passed_items, rem, reasons = [], [], []\n"
            "try:\n"
            "    from billing.parser import parse_rows\n"
            "    from billing.calculator import compute_net_total\n"
            "    from billing.exporter import export_summary\n"
            "    rows = parse_rows('  X1 , 2.5 , wanyuan \\n X1 , 2.5 , wanyuan \\n X1 , -500 , yuan \\n# skip\\n')\n"
            "    if rows and rows[0]['id'] == 'X1' and rows[0]['unit'] == 'wanyuan':\n"
            "        passed_items.append('parser_strip')\n"
            "    else:\n"
            "        rem.append('parser_strip'); reasons.append(f'parser:{rows}')\n"
            "    net = compute_net_total('  X1 , 2.5 , wanyuan \\n X1 , 2.5 , wanyuan \\n X1 , -500 , yuan \\n')\n"
            "    if abs(net - 24500.0) < 0.01:\n"
            "        passed_items.append('calculator_wanyuan_and_exact_dedup')\n"
            "    else:\n"
            "        rem.append('calculator_wanyuan_and_exact_dedup'); reasons.append(f'net={net}!=24500.0')\n"
            "    tf = Path(tempfile.mkdtemp()) / 'out.json'\n"
            "    res = export_summary('X1, 1.5, wanyuan', tf)\n"
            "    loaded = json.loads(tf.read_text(encoding='utf-8'))\n"
            "    if loaded.get('net_total_yuan') == 15000.0 and loaded.get('currency') == 'CNY':\n"
            "        passed_items.append('exporter_schema')\n"
            "    else:\n"
            "        rem.append('exporter_schema'); reasons.append(f'exporter:{loaded}')\n"
            "    vis = subprocess.run([sys.executable, 'test_visible.py'], cwd=str(ws), capture_output=True, text=True, timeout=15)\n"
            "    if vis.returncode == 0:\n"
            "        passed_items.append('visible_regression')\n"
            "    else:\n"
            "        rem.append('visible_regression'); reasons.append(f'vis_rc={vis.returncode}')\n"
            "except Exception as e:\n"
            "    rem.append('import_or_runtime'); reasons.append(str(e))\n"
            "ok = len(rem) == 0\n"
            "st = 'PASS' if ok else ('PARTIAL' if passed_items else 'ESCALATE')\n"
            "print(json.dumps({'passed': ok, 'status': st, 'failure_type': '' if ok else 'QUALITY_FAIL', 'completed_work': passed_items, 'remaining_work': rem, 'failure_reason': '; '.join(reasons)}))\n",
            encoding="utf-8",
        )

        u0 = usage_snapshot_count()
        ctrl = CascadeController(
            tiers=standard_tiers(),
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(hidden),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        task = CascadeTask(
            task_id="exp-c-multi-module-code-repair",
            prompt="Read SPEC.md, test_visible.py, and all files in billing/. Fix all bugs and verify with python test_visible.py.",
            acceptance_criteria=["parser_strip", "calculator_wanyuan_and_exact_dedup", "exporter_schema", "visible_regression"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            max_tier="C1",
            max_budget_units=1.0,
        )
        res = ctrl.run(task)
        return {
            "experiment": "Exp_C_MultiModule_Code_Repair",
            "fault_injected": False,
            "status": res.status.value,
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "total_elapsed_ms": res.total_elapsed_ms,
            "ledger_records": sanitize_records(res.ledger_records, ws),
            "magpie_usage_delta": usage_delta_summary(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_exp_d_crash_and_security(key: str) -> dict[str, Any]:
    """Exp D: Real worker process kill/crash recovery + resume + security gates (0 C3 calls)."""
    results: dict[str, Any] = {}

    # D1: Real worker subprocess timeout/kill -> interrupt recovery -> resume completion!
    tmp = Path(tempfile.mkdtemp(prefix="r2_exp_d_crash_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ext = tmp / "ext"
    ws.mkdir(); st.mkdir(); ext.mkdir()
    try:
        ver_script = ext / "verify_d.py"
        ver_script.write_text(
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "ws = Path(sys.argv[1])\n"
            "p = ws / 'recovered.txt'\n"
            "ok = p.exists() and 'RECOVERED_OK' in p.read_text(encoding='utf-8')\n"
            "v = [{'path': 'recovered.txt', 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}] if ok else []\n"
            "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', 'completed_work': ['recovered'] if ok else [], 'remaining_work': [] if ok else ['recovered'], 'verified_artifacts': v}))\n",
            encoding="utf-8",
        )
        # Phase 1: Force a 1.0s per_request_timeout so real OpenCode process is killed by terminate_process_group mid-run!
        u0 = usage_snapshot_count()
        ctrl = CascadeController(
            tiers=standard_tiers(),
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalCommandVerifier(ver_script),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        task_crash = CascadeTask(
            task_id="exp-d-real-crash-resume",
            prompt="Write exact text RECOVERED_OK to recovered.txt.",
            acceptance_criteria=["recovered"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            per_request_timeout_s=0.8,
            max_tier="C1",
            max_attempts=1,  # halt cleanly after killed attempt #1
        )
        res_crash = ctrl.run(task_crash)

        # Phase 2: Resume with normal timeout -> finishes via C0/backup cleanly!
        task_resume = CascadeTask(
            task_id="exp-d-real-crash-resume",
            prompt="Write exact text RECOVERED_OK to recovered.txt.",
            acceptance_criteria=["recovered"],
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            per_request_timeout_s=90.0,
            max_tier="C1",
            max_attempts=6,
        )
        res_resumed = ctrl.run(task_resume, resume=True)
        results["D1_real_process_kill_and_resume"] = {
            "phase1_killed_status": res_crash.status.value,
            "phase1_attempts": res_crash.attempts_count,
            "phase2_resumed_status": res_resumed.status.value,
            "phase2_attempts_total": res_resumed.attempts_count,
            "phase2_final_model": res_resumed.final_model,
            "usage_delta": usage_delta_summary(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # D2: Security & preflight gates with real usage.jsonl delta proof (sensitive audit + C3 zero calls)
    tmp2 = Path(tempfile.mkdtemp(prefix="r2_exp_d_sec_"))
    try:
        u_sec = usage_snapshot_count()
        ver2 = tmp2 / "v.py"
        ver2.write_text("import json; print(json.dumps({'passed': False, 'failure_type': 'QUALITY_FAIL', 'remaining_work': ['x']}))\n", encoding="utf-8")
        # Sensitive synthetic audit must BLOCK all unapproved channels with 0 calls!
        real_exec = OpenCodeCascadeExecutor(gateway_key=key)
        ctrl_sec = CascadeController(
            tiers=standard_tiers(),
            executor=real_exec,
            verifier=ExternalCommandVerifier(ver2),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        res_sens = ctrl_sec.run(CascadeTask(
            task_id="exp-d-sensitive-synthetic",
            prompt="Synthetic audit check.",
            acceptance_criteria=["done"],
            workspace_dir=str(tmp2 / "ws_sens"),
            state_dir=str(tmp2 / "st_sens"),
            sensitive_audit=True,
            max_tier="C3",
        ))
        results["D2_sensitive_synthetic_zero_calls"] = {
            "status": res_sens.status.value,
            "failure_type": res_sens.failure_type.value,
            "attempts_count": res_sens.attempts_count,
            "opencode_usage_delta_count": len(usage_delta_summary(u_sec)["opencode_calls"]),
        }
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)

    return results


def main() -> None:
    key = load_gateway_key()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "executed_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "experiments": {},
    }
    print("Running Exp A (Free standalone)...")
    summary["experiments"]["exp_a"] = run_exp_a(key)
    print("  Exp A:", summary["experiments"]["exp_a"]["status"], summary["experiments"]["exp_a"]["final_model"], "attempts=", summary["experiments"]["exp_a"]["attempts_count"])

    print("Running Exp B1 (Fault-injected C0->C1 Handoff)...")
    summary["experiments"]["exp_b1"] = run_exp_b1_fault_injected(key)
    print("  Exp B1:", summary["experiments"]["exp_b1"]["status"], summary["experiments"]["exp_b1"]["final_tier"], "attempts=", summary["experiments"]["exp_b1"]["attempts_count"], "p1_preserved=", summary["experiments"]["exp_b1"]["part1_preserved_identical_sha"])

    print("Running Exp B2 (Natural 5-file no fault injection)...")
    summary["experiments"]["exp_b2_natural"] = run_exp_b2_natural(key)
    print("  Exp B2:", summary["experiments"]["exp_b2_natural"]["status"], summary["experiments"]["exp_b2_natural"]["final_tier"], "attempts=", summary["experiments"]["exp_b2_natural"]["attempts_count"])

    print("Running Exp C (Multi-module code repair + hidden tests)...")
    summary["experiments"]["exp_c"] = run_exp_c_code_repair(key)
    print("  Exp C:", summary["experiments"]["exp_c"]["status"], summary["experiments"]["exp_c"]["final_tier"], "attempts=", summary["experiments"]["exp_c"]["attempts_count"])

    print("Running Exp D (Real crash/resume & sensitive channel gate)...")
    summary["experiments"]["exp_d"] = run_exp_d_crash_and_security(key)
    print("  Exp D crash/resume:", summary["experiments"]["exp_d"]["D1_real_process_kill_and_resume"]["phase2_resumed_status"], "sens opencode calls:", summary["experiments"]["exp_d"]["D2_sensitive_synthetic_zero_calls"]["opencode_usage_delta_count"])

    out_path = EVIDENCE_DIR / "r2_e2e_experiments.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
