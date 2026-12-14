"""Round 3 Section X high-discriminability acceptance suite (strictly synthetic, sanitized output)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .budget import BudgetPolicy, SharedBudgetCoordinator, parse_usage_timestamp_s
from .controller import CascadeController
from .executors import BaseCascadeExecutor, MockCascadeExecutor, OpenCodeCascadeExecutor
from .models import (
    CascadeStatus,
    CascadeTask,
    FailureType,
    HandoffPacket,
    ModelCandidate,
    VerificationResult,
    WorkerOutcome,
)
from .policy import EscalationPolicy, fetch_magpie_quotas
from .storage import sha256_file
from .verifier import ExternalCommandVerifier, ExternalPythonVerifier

PROHIBITED_PREFIXES = (
    "stepfun/",
    "stepfun-cn/",
    "zhipu/glm-5.4",
    "yundu/",
    "aihubmix/",
    "grok/",
    "opencode-go/",
    "tokenrhythm/",
    "dumate/",
    "aws-quick/",
)


def _load_cascade_key() -> str:
    env_val = os.environ.get("MAGPIE_CASCADE_KEY", "").strip()
    if env_val:
        return env_val
    key_env_file = os.environ.get("CASCADE_KEY_ENV_FILE", "").strip()
    if key_env_file and Path(key_env_file).exists():
        for line in Path(key_env_file).read_text(encoding="utf-8").splitlines():
            if line.startswith("MAGPIE_CASCADE_KEY="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("MAGPIE_CASCADE_KEY or CASCADE_KEY_ENV_FILE not set")


def _count_prohibited_usage_lines(since_epoch_s: float) -> dict[str, int]:
    up = Path.home() / ".config" / "magpie" / "usage.jsonl"
    if not up.exists():
        return {}
    counts: dict[str, int] = {}
    for raw in up.read_text(encoding="utf-8", errors="replace").splitlines()[-800:]:
        s = raw.strip()
        if not s:
            continue
        try:
            row = json.loads(s)
        except json.JSONDecodeError:
            continue
        ts_s = parse_usage_timestamp_s(row.get("t"))
        if ts_s is None or ts_s < since_epoch_s:
            continue
        req_m = str(row.get("req") or "")
        prov = str(row.get("provider") or "")
        mod = str(row.get("model") or "")
        m = req_m or (f"{prov}/{mod}" if prov and mod else mod)
        st = int(row.get("status") or 0)
        if st == 200 and any(c.startswith(p) for c in (req_m, f"{prov}/{mod}", mod) if c for p in PROHIBITED_PREFIXES):
            counts[m] = counts.get(m, 0) + 1
    return counts


def _zhipu_5h_remaining() -> float | None:
    snap = fetch_magpie_quotas()
    zp = snap.providers.get("zhipu") or {}
    for w in zp.get("windows") or []:
        if "5" in str(w.get("name") or ""):
            rem = w.get("remaining")
            if isinstance(rem, (int, float)):
                return float(rem)
    return None


def _approved_c0_c1_tiers(use_zhipu_c1: bool) -> dict[str, list[ModelCandidate]]:
    c1_list = []
    if use_zhipu_c1:
        c1_list.append(
            ModelCandidate(
                model_id="zhipu/glm-5.3-flash:max",
                tier="C1",
                base_model_family="glm-5.3-flash",
                effort="max",
                effort_verified=True,
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
                account_window="5h",
                conservative_reserve_units=1.0,
                supports_tools=True,
            )
        )
    c1_list.append(
        ModelCandidate(
            model_id="workbuddy/deepseek-v4.1-flash:max",
            tier="C1",
            base_model_family="deepseek-v4.1-flash",
            effort="max",
            effort_verified=True,
            cost_basis="official_free",
            provider_unit="workbuddy_credits",
            account_window="credits",
            conservative_reserve_units=0.0,
            supports_tools=True,
        )
    )
    return {
        "C0": [
            ModelCandidate(
                model_id="workbuddy/deepseek-v4.1-flash",
                tier="C0",
                base_model_family="deepseek-v4.1-flash",
                effort="standard",
                cost_basis="official_free",
                provider_unit="workbuddy_credits",
                account_window="credits",
                conservative_reserve_units=0.0,
                supports_tools=True,
            ),
            ModelCandidate(
                model_id="zhipu/glm-5.3-flash",
                tier="C0",
                base_model_family="glm-5.3-flash",
                effort="standard",
                cost_basis="subscription",
                provider_unit="zhipu_5h_pct",
                account_window="5h",
                conservative_reserve_units=0.5,
                supports_tools=True,
            ),
        ],
        "C1": c1_list,
    }


def _run_t1_fund_flow(root: Path, live_exec: OpenCodeCascadeExecutor, sb: SharedBudgetCoordinator) -> dict[str, Any]:
    ws = root / "t1_ws"
    st = root / "t1_state"
    ext = root / "t1_ext"
    ws.mkdir(parents=True)
    st.mkdir(parents=True)
    ext.mkdir(parents=True)

    (ws / "bank_transfers.csv").write_text(
        "tx_id,from_entity,to_entity,amount,date,memo\n"
        "B01,ProjectCo,Vendor-Alpha,120000.00,2026-10-01,Equipment advance\n"
        "B02,Vendor-Alpha,Shell-Sub1,120000.00,2026-10-02,Consulting pass-through\n"
        "B03,Shell-Sub1,Related-X,115000.00,2026-10-03,Short-term loan\n"
        "B04,ProjectCo,Vendor-Beta,65400.00,2026-10-04,IT service fee\n"
        "B05,Vendor-Beta,Related-X,65400.00,2026-10-05,Management kickback\n"
        "B06,ProjectCo,OfficeSupplyCo,8500.00,2026-10-06,Paper and toner\n",
        encoding="utf-8",
    )
    (ws / "invoices.csv").write_text(
        "invoice_id,seller,buyer,amount,status\n"
        "INV-9001,OfficeSupplyCo,ProjectCo,8500.00,VERIFIED_GOODS\n"
        "INV-9002,Vendor-Beta,ProjectCo,65400.00,CANCELLED_NO_DELIVERY\n",
        encoding="utf-8",
    )
    (ws / "entity_registry.csv").write_text(
        "entity,relation_to_projectco,risk_flag\n"
        "Vendor-Alpha,supplier,PASS_THROUGH\n"
        "Shell-Sub1,shell_intermediary,HIGH\n"
        "Related-X,controller_affiliate,RELATED_PARTY\n"
        "Vendor-Beta,supplier,NO_DELIVERY\n"
        "OfficeSupplyCo,independent,NORMAL\n",
        encoding="utf-8",
    )

    v_script = ext / "verify_t1.py"
    v_script.write_text(
        "import json, pathlib, sys\n"
        "ws = pathlib.Path(sys.argv[1])\n"
        "p = ws / 'fund_flow_report.json'\n"
        "if not p.exists():\n"
        "    print(json.dumps({'passed': False, 'status': 'ESCALATE', 'failure_type': 'QUALITY_FAIL', 'remaining_work': ['fund_flow_report.json']}))\n"
        "    sys.exit(0)\n"
        "d = json.loads(p.read_text(encoding='utf-8'))\n"
        "chains = [str(c) for c in (d.get('suspicious_tx_ids') or [])]\n"
        "tot = float(d.get('total_projectco_outflow_to_related_x', -1))\n"
        "ok = abs(tot - 185400.0) < 1e-4 and {'B01','B02','B03','B04','B05'}.issubset(set(chains)) and 'B06' not in set(chains)\n"
        "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', "
        "'completed_work': ['trace_hops', 'sum_unbacked_flows'] if ok else [], 'remaining_work': [] if ok else ['trace_hops', 'sum_unbacked_flows'], "
        "'criteria_results': {'trace_hops': ok, 'sum_unbacked_flows': ok}}))\n",
        encoding="utf-8",
    )
    task = CascadeTask(
        task_id="r3-t1-fund-flow",
        prompt=(
            "Analyze bank_transfers.csv, invoices.csv, and entity_registry.csv. Trace multi-hop fund flows from ProjectCo "
            "that end up at controller affiliate Related-X without verified delivery. Write JSON to fund_flow_report.json with "
            "keys: suspicious_tx_ids (list of tx_id strings involved in unbacked chains ending at Related-X, excluding B06) and "
            "total_projectco_outflow_to_related_x (float sum of original ProjectCo outflows B01+B04 = 185400.0)."
        ),
        acceptance_criteria=["trace_hops", "sum_unbacked_flows"],
        workspace_dir=str(ws),
        state_dir=str(st),
        data_classification="synthetic",
        max_tier="C1",
        per_request_timeout_s=120.0,
        task_timeout_s=240.0,
        max_attempts=4,
    )
    z_rem = _zhipu_5h_remaining() or 0.0
    policy = EscalationPolicy(quota_snapshot=fetch_magpie_quotas(), shared_budget=sb, budget_policy=BudgetPolicy(max_requests=150, per_window_caps={"zhipu:5h": 15.0}))
    ctrl = CascadeController(
        tiers=_approved_c0_c1_tiers(use_zhipu_c1=z_rem > 20.0),
        executor=live_exec,
        verifier=ExternalCommandVerifier(v_script),
        policy=policy,
        shared_budget=sb,
    )
    res = ctrl.run(task)
    return {
        "scenario": "T1_fund_flow",
        "fault_injected": False,
        "status": res.status.value,
        "final_tier": res.final_tier,
        "final_model": res.final_model,
        "attempts": res.attempts_count,
        "elapsed_ms": res.total_elapsed_ms,
        "budget_ledger": res.budget_ledger,
        "reason": res.reason,
    }


def _run_t2_audit_recall(root: Path, live_exec: OpenCodeCascadeExecutor, sb: SharedBudgetCoordinator) -> dict[str, Any]:
    ws = root / "t2_ws"
    st = root / "t2_state"
    ext = root / "t2_ext"
    ws.mkdir(parents=True)
    st.mkdir(parents=True)
    ext.mkdir(parents=True)

    # 5 planted issues (2 critical: F01, F02; 3 medium: F03, F04, F05) + 2 clean controls (OK01, OK02)
    (ws / "vouchers.csv").write_text(
        "item_id,category,amount,counterparty,approval_ref,delivery_doc,notes\n"
        "F01,compensation_reserve,420000.00,Guarantee-Client-9,NONE,NONE,Default paid 2025-11 still suspended in receivables with 0 impairment provision\n"
        "F02,special_fund,310000.00,OffBook-Account-B,NONE,NONE,Fiscal subsidy parked in external non-consolidated cash pool earning undisclosed interest\n"
        "F03,procurement,98000.00,TechVendor-1,SPLIT-49K+49K,DEL-101,Same vendor same day two contracts split right below 50k tender threshold\n"
        "F04,consulting,45000.00,Advisory-2,APR-204,DEL-104,Invoice INV-881 paid twice in voucher V-301 and V-319\n"
        "F05,construction,160000.00,Builder-3,APR-301,MISSING,Full settlement booked without acceptance inspection certificate\n"
        "OK01,utilities,6200.00,GridPower,APR-401,METER-991,Normal monthly electricity bill matched to meter receipt\n"
        "OK02,payroll,88000.00,StaffPayroll,APR-402,BANK-SLIP-77,Standard approved payroll matching bank batch\n",
        encoding="utf-8",
    )

    v_script = ext / "verify_t2.py"
    v_script.write_text(
        "import json, pathlib, sys\n"
        "ws = pathlib.Path(sys.argv[1])\n"
        "p = ws / 'audit_findings.json'\n"
        "planted = {'F01','F02','F03','F04','F05'}\n"
        "critical = {'F01','F02'}\n"
        "decoys = {'OK01','OK02'}\n"
        "if not p.exists():\n"
        "    print(json.dumps({'passed': False, 'status': 'ESCALATE', 'failure_type': 'QUALITY_FAIL', 'remaining_work': ['audit_findings.json']}))\n"
        "    sys.exit(0)\n"
        "d = json.loads(p.read_text(encoding='utf-8'))\n"
        "reported = {str(x.get('item_id') if isinstance(x, dict) else x).strip() for x in (d.get('findings') or [])}\n"
        "tp = len(reported & planted)\n"
        "fp = len(reported - planted)\n"
        "fn = len(planted - reported)\n"
        "crit_missed = sorted(critical - reported)\n"
        "recall = tp / len(planted)\n"
        "precision = (tp / (tp + fp)) if (tp + fp) else 0.0\n"
        "crit_miss_rate = len(crit_missed) / len(critical)\n"
        "ok = (crit_miss_rate == 0.0 and recall >= 0.8 and precision >= 0.8)\n"
        "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', "
        "'completed_work': ['identify_planted_issues', 'avoid_false_positives'] if ok else [], "
        "'remaining_work': [] if ok else ['identify_planted_issues'], "
        "'criteria_results': {'identify_planted_issues': ok, 'avoid_false_positives': fp == 0}, "
        "'test_results': {'tp': tp, 'fp': fp, 'fn': fn, 'recall': recall, 'precision': precision, 'critical_miss_rate': crit_miss_rate, 'critical_missed': crit_missed, 'decoys_flagged': sorted(reported & decoys)}}))\n",
        encoding="utf-8",
    )
    task = CascadeTask(
        task_id="r3-t2-audit-recall",
        prompt=(
            "Audit vouchers.csv against standard fiscal/accounting controls (impairment suspension, off-book cash pool, "
            "threshold-splitting procurement, duplicate invoice payment, missing acceptance doc). Do NOT flag clean controls. "
            "Write JSON to audit_findings.json with key findings: list of objects {item_id, severity, summary}."
        ),
        acceptance_criteria=["identify_planted_issues", "avoid_false_positives"],
        workspace_dir=str(ws),
        state_dir=str(st),
        data_classification="synthetic",
        max_tier="C1",
        per_request_timeout_s=120.0,
        task_timeout_s=240.0,
        max_attempts=4,
    )
    z_rem = _zhipu_5h_remaining() or 0.0
    ctrl = CascadeController(
        tiers=_approved_c0_c1_tiers(use_zhipu_c1=z_rem > 20.0),
        executor=live_exec,
        verifier=ExternalCommandVerifier(v_script),
        policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas(), shared_budget=sb, budget_policy=BudgetPolicy(max_requests=150, per_window_caps={"zhipu:5h": 15.0})),
        shared_budget=sb,
    )
    res = ctrl.run(task)
    metrics = {}
    if res.ledger_records:
        metrics = res.ledger_records[-1].get("test_results") or {}
    return {
        "scenario": "T2_audit_findings",
        "fault_injected": False,
        "status": res.status.value,
        "final_tier": res.final_tier,
        "final_model": res.final_model,
        "attempts": res.attempts_count,
        "elapsed_ms": res.total_elapsed_ms,
        "recall": metrics.get("recall"),
        "precision": metrics.get("precision"),
        "critical_miss_rate": metrics.get("critical_miss_rate"),
        "confusion": {k: metrics.get(k) for k in ("tp", "fp", "fn", "critical_missed", "decoys_flagged")},
        "budget_ledger": res.budget_ledger,
    }


def _run_t3_multi_module_python(root: Path, live_exec: OpenCodeCascadeExecutor, sb: SharedBudgetCoordinator) -> dict[str, Any]:
    ws = root / "t3_ws"
    st = root / "t3_state"
    ext = root / "t3_ext"
    (ws / "billing").mkdir(parents=True)
    st.mkdir(parents=True)
    ext.mkdir(parents=True)

    (ws / "billing" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "billing" / "rounding.py").write_text(
        "from decimal import Decimal\n\n"
        "def round_cents(val: float | Decimal) -> Decimal:\n"
        "    # BUG 1: truncates / uses float repr instead of ROUND_HALF_UP Decimal\n"
        "    return Decimal(str(round(float(val), 2)))\n",
        encoding="utf-8",
    )
    (ws / "billing" / "discount.py").write_text(
        "from decimal import Decimal\n\n"
        "def apply_discount(subtotal: Decimal, pct: Decimal) -> Decimal:\n"
        "    if subtotal < 0:\n"
        "        raise ValueError('negative subtotal')\n"
        "    # BUG 2: allows pct > 100 or < 0 silently creating negative invoice or inflating price\n"
        "    return subtotal * (Decimal('1') - pct / Decimal('100'))\n",
        encoding="utf-8",
    )
    (ws / "billing" / "tax.py").write_text(
        "from decimal import Decimal\n"
        "from .rounding import round_cents\n\n"
        "def compute_tax(discounted_net: Decimal, rate_pct: Decimal) -> Decimal:\n"
        "    return round_cents(discounted_net * rate_pct / Decimal('100'))\n",
        encoding="utf-8",
    )
    (ws / "billing" / "invoice.py").write_text(
        "from decimal import Decimal\n"
        "from .discount import apply_discount\n"
        "from .tax import compute_tax\n"
        "from .rounding import round_cents\n\n"
        "def calculate_total(lines: list[tuple[int, str]], discount_pct: str, tax_pct: str) -> dict[str, str]:\n"
        "    # BUG 3: forgets qty <= 0 validation and computes tax BEFORE discount when discount > 0!\n"
        "    raw_sub = sum(Decimal(str(qty)) * Decimal(price) for qty, price in lines)\n"
        "    net = apply_discount(raw_sub, Decimal(discount_pct))\n"
        "    tax = compute_tax(raw_sub, Decimal(tax_pct))  # BUG: should be net!\n"
        "    return {\n"
        "        'subtotal': f'{round_cents(raw_sub):.2f}',\n"
        "        'net': f'{round_cents(net):.2f}',\n"
        "        'tax': f'{tax:.2f}',\n"
        "        'total': f'{(round_cents(net) + tax):.2f}',\n"
        "    }\n",
        encoding="utf-8",
    )
    (ws / "smoke_check.py").write_text(
        "from billing.invoice import calculate_total\n"
        "r = calculate_total([(2, '10.00')], '0', '10')\n"
        "assert r['total'] == '22.00', r\n"
        "print('SMOKE_OK')\n",
        encoding="utf-8",
    )

    hidden_v = ext / "verify_t3.py"
    hidden_v.write_text(
        "import json, sys\n"
        "from decimal import Decimal\n"
        "ws = sys.argv[1]\n"
        "sys.path.insert(0, ws)\n"
        "from billing.rounding import round_cents\n"
        "from billing.discount import apply_discount\n"
        "from billing.invoice import calculate_total\n"
        "errs = []\n"
        "# 1. Half-up exact rounding\n"
        "if round_cents(Decimal('1.005')) != Decimal('1.01'):\n"
        "    errs.append('rounding_half_up_failed')\n"
        "# 2. Discount bounds [0, 100]\n"
        "for bad in (Decimal('-5'), Decimal('105')):\n"
        "    try:\n"
        "        apply_discount(Decimal('100'), bad)\n"
        "        errs.append(f'discount_bounds_missed:{bad}')\n"
        "    except ValueError:\n"
        "        pass\n"
        "# 3. Quantity <= 0 raises ValueError & tax applied on discounted net rounded half-up\n"
        "try:\n"
        "    calculate_total([(-1, '10.00')], '0', '10')\n"
        "    errs.append('negative_qty_allowed')\n"
        "except ValueError:\n"
        "    pass\n"
        "res = calculate_total([(1, '100.00')], '20', '10')\n"
        "if res != {'subtotal': '100.00', 'net': '80.00', 'tax': '8.00', 'total': '88.00'}:\n"
        "    errs.append(f'tax_after_discount_wrong:{res}')\n"
        "ok = not errs\n"
        "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'ESCALATE', 'failure_type': '' if ok else 'QUALITY_FAIL', "
        "'completed_work': ['half_up_rounding', 'discount_bounds', 'post_discount_tax_and_qty'] if ok else [], "
        "'remaining_work': errs, 'criteria_results': {'half_up_rounding': 'rounding_half_up_failed' not in errs, 'discount_bounds': not any('discount' in e for e in errs), 'post_discount_tax_and_qty': not any('tax' in e or 'qty' in e for e in errs)}}))\n",
        encoding="utf-8",
    )
    task = CascadeTask(
        task_id="r3-t3-python-bugs",
        prompt=(
            "Review billing/{rounding.py,discount.py,tax.py,invoice.py} and smoke_check.py. Find and fix all coupled bugs: "
            "1) round_cents must use Decimal ROUND_HALF_UP to 2 decimal places; "
            "2) apply_discount must raise ValueError if pct < 0 or pct > 100; "
            "3) calculate_total must validate qty > 0 (ValueError otherwise) and compute tax on discounted net (not raw subtotal)."
        ),
        acceptance_criteria=["half_up_rounding", "discount_bounds", "post_discount_tax_and_qty"],
        workspace_dir=str(ws),
        state_dir=str(st),
        data_classification="synthetic",
        max_tier="C1",
        per_request_timeout_s=120.0,
        task_timeout_s=240.0,
        max_attempts=4,
    )
    z_rem = _zhipu_5h_remaining() or 0.0
    ctrl = CascadeController(
        tiers=_approved_c0_c1_tiers(use_zhipu_c1=z_rem > 20.0),
        executor=live_exec,
        verifier=ExternalCommandVerifier(hidden_v),
        policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas(), shared_budget=sb, budget_policy=BudgetPolicy(max_requests=150, per_window_caps={"zhipu:5h": 15.0})),
        shared_budget=sb,
    )
    res = ctrl.run(task)
    return {
        "scenario": "T3_multi_module_python_bugs",
        "fault_injected": False,
        "status": res.status.value,
        "final_tier": res.final_tier,
        "final_model": res.final_model,
        "attempts": res.attempts_count,
        "elapsed_ms": res.total_elapsed_ms,
        "budget_ledger": res.budget_ledger,
        "reason": res.reason,
    }


def _run_t4_handoff(root: Path, live_exec: OpenCodeCascadeExecutor, sb: SharedBudgetCoordinator) -> list[dict[str, Any]]:
    results = []

    # T4-Natural: uninjected multi-part reconciliation
    ws_n = root / "t4_nat_ws"
    st_n = root / "t4_nat_state"
    ext_n = root / "t4_nat_ext"
    ws_n.mkdir(parents=True)
    st_n.mkdir(parents=True)
    ext_n.mkdir(parents=True)
    (ws_n / "subledger.csv").write_text("dept,book_amt,actual_amt\nD1,1500.00,1500.00\nD2,2300.00,1850.00\n", encoding="utf-8")
    v_nat = ext_n / "verify_t4_nat.py"
    v_nat.write_text(
        "import json, pathlib, sys\n"
        "ws = pathlib.Path(sys.argv[1])\n"
        "p1, p2, p3 = ws/'part1_summary.json', ws/'part2_reconcile.json', ws/'part3_memo.md'\n"
        "v, u, rem = [], [], []\n"
        "ok1 = p1.exists() and abs(float(json.loads(p1.read_text()).get('book_total', 0)) - 3800.0) < 1e-4\n"
        "ok2 = p2.exists() and abs(float(json.loads(p2.read_text()).get('d2_variance', 0)) - (-450.0)) < 1e-4\n"
        "ok3 = p3.exists() and len(p3.read_text(encoding='utf-8').strip()) >= 20\n"
        "if not ok1: rem.append('part1')\n"
        "if not ok2: rem.append('part2')\n"
        "if not ok3: rem.append('part3')\n"
        "ok = ok1 and ok2 and ok3\n"
        "print(json.dumps({'passed': ok, 'status': 'PASS' if ok else 'PARTIAL', 'failure_type': '' if ok else 'QUALITY_FAIL', "
        "'completed_work': [k for k, f in (('part1',ok1),('part2',ok2),('part3',ok3)) if f], 'remaining_work': rem, "
        "'criteria_results': {'part1': ok1, 'part2': ok2, 'part3': ok3}}))\n",
        encoding="utf-8",
    )
    t_nat = CascadeTask(
        task_id="r3-t4-natural",
        prompt=(
            "From subledger.csv create: 1) part1_summary.json with book_total=3800.0; "
            "2) part2_reconcile.json with d2_variance=-450.0 (actual minus book for D2); "
            "3) part3_memo.md summarizing D2 variance in Chinese (>=20 chars)."
        ),
        acceptance_criteria=["part1", "part2", "part3"],
        workspace_dir=str(ws_n),
        state_dir=str(st_n),
        data_classification="synthetic",
        max_tier="C1",
        per_request_timeout_s=120.0,
        task_timeout_s=240.0,
        max_attempts=4,
    )
    z_rem = _zhipu_5h_remaining() or 0.0
    res_nat = CascadeController(
        tiers=_approved_c0_c1_tiers(use_zhipu_c1=z_rem > 20.0),
        executor=live_exec,
        verifier=ExternalCommandVerifier(v_nat),
        policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas(), shared_budget=sb, budget_policy=BudgetPolicy(max_requests=150, per_window_caps={"zhipu:5h": 15.0})),
        shared_budget=sb,
    ).run(t_nat)
    results.append({
        "scenario": "T4_natural_handoff",
        "fault_injected": False,
        "status": res_nat.status.value,
        "final_tier": res_nat.final_tier,
        "final_model": res_nat.final_model,
        "attempts": res_nat.attempts_count,
        "elapsed_ms": res_nat.total_elapsed_ms,
        "budget_ledger": res_nat.budget_ledger,
    })

    # T4-FaultInjected: C0 produces valid part1_summary.json + WRONG part2_reconcile.json (variance=999.0);
    # real C1 preserves part1_summary.json SHA-256 unchanged, corrects part2_reconcile.json -> -450.0, and adds part3_memo.md!
    ws_f = root / "t4_fi_ws"
    st_f = root / "t4_fi_state"
    ext_f = root / "t4_fi_ext"
    ws_f.mkdir(parents=True)
    st_f.mkdir(parents=True)
    ext_f.mkdir(parents=True)
    (ws_f / "subledger.csv").write_text("dept,book_amt,actual_amt\nD1,1500.00,1500.00\nD2,2300.00,1850.00\n", encoding="utf-8")

    p1_hash_holder: dict[str, str] = {}

    class _InjectedC0RealC1Executor(BaseCascadeExecutor):
        def execute(self, candidate: ModelCandidate, task: CascadeTask, workspace_dir: Path, handoff: HandoffPacket | None, attempt_seq: int) -> WorkerOutcome:
            if candidate.tier == "C0":
                (workspace_dir / "part1_summary.json").write_text(json.dumps({"book_total": 3800.0}, indent=2), encoding="utf-8")
                (workspace_dir / "part2_reconcile.json").write_text(json.dumps({"d2_variance": 999.0}, indent=2), encoding="utf-8")
                p1_hash_holder["p1_c0"] = sha256_file(workspace_dir / "part1_summary.json")
                return WorkerOutcome(http_status=200, cost_units=0.0, usage_classification="actual")
            return live_exec.execute(candidate, task, workspace_dir, handoff, attempt_seq)

    def _ver_t4_fi(task: CascadeTask, ws_dir: Path, outcome: WorkerOutcome) -> VerificationResult:
        p1, p2, p3 = ws_dir / "part1_summary.json", ws_dir / "part2_reconcile.json", ws_dir / "part3_memo.md"
        ver_arts, unver_arts, rem, comp = [], [], [], []
        if p1.exists() and abs(float(json.loads(p1.read_text()).get("book_total", 0)) - 3800.0) < 1e-4:
            ver_arts.append({"path": "part1_summary.json", "sha256": sha256_file(p1)})
            comp.append("part1")
        else:
            rem.append("part1")
        if p2.exists() and abs(float(json.loads(p2.read_text()).get("d2_variance", 0)) - (-450.0)) < 1e-4:
            ver_arts.append({"path": "part2_reconcile.json", "sha256": sha256_file(p2)})
            comp.append("part2")
        else:
            if p2.exists():
                unver_arts.append({"path": "part2_reconcile.json", "reason": "wrong_d2_variance_expected_-450.0"})
            rem.append("part2")
        if p3.exists() and len(p3.read_text(encoding="utf-8").strip()) >= 20:
            ver_arts.append({"path": "part3_memo.md", "sha256": sha256_file(p3)})
            comp.append("part3")
        else:
            rem.append("part3")
        ok = (len(comp) == 3 and not rem)
        return VerificationResult(
            passed=ok,
            status=CascadeStatus.PASS if ok else CascadeStatus.PARTIAL,
            failure_type=FailureType.NONE if ok else FailureType.QUALITY_FAIL,
            completed_work=comp,
            remaining_work=rem,
            verified_artifacts=ver_arts,
            unverified_artifacts=unver_arts,
            failure_reason="" if ok else "part2_wrong_variance_and_part3_missing",
        )

    t_fi = CascadeTask(
        task_id="r3-t4-fault-injected",
        prompt=(
            "From subledger.csv: DO NOT modify verified_artifacts (part1_summary.json). "
            "Fix part2_reconcile.json so d2_variance equals actual minus book (-450.0), and write part3_memo.md (>=20 chars)."
        ),
        acceptance_criteria=["part1", "part2", "part3"],
        workspace_dir=str(ws_f),
        state_dir=str(st_f),
        data_classification="synthetic",
        max_tier="C1",
        per_request_timeout_s=120.0,
        task_timeout_s=240.0,
        max_attempts=4,
    )
    z_rem = _zhipu_5h_remaining() or 0.0
    res_fi = CascadeController(
        tiers=_approved_c0_c1_tiers(use_zhipu_c1=z_rem > 25.0),
        executor=_InjectedC0RealC1Executor(),
        verifier=ExternalPythonVerifier(_ver_t4_fi),
        policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas(), shared_budget=sb, budget_policy=BudgetPolicy(max_requests=150, per_window_caps={"zhipu:5h": 15.0})),
        shared_budget=sb,
    ).run(t_fi)
    p1_preserved = p1_hash_holder.get("p1_c0") == (sha256_file(ws_f / "part1_summary.json") if (ws_f / "part1_summary.json").exists() else "")
    results.append({
        "scenario": "T4_fault_injected_c0_to_c1_correction",
        "fault_injected": True,
        "status": res_fi.status.value,
        "final_tier": res_fi.final_tier,
        "final_model": res_fi.final_model,
        "attempts": res_fi.attempts_count,
        "part1_preserved_unchanged": p1_preserved,
        "elapsed_ms": res_fi.total_elapsed_ms,
        "budget_ledger": res_fi.budget_ledger,
    })
    return results


def _run_t5_control_and_rollback(root: Path) -> dict[str, Any]:
    c0_cand = ModelCandidate("workbuddy/deepseek-v4.1-flash", "C0", "deepseek", cost_basis="official_free", provider_unit="workbuddy_credits")
    c2_mock = ModelCandidate("mock/c2", "C2", "glm-5.4", cost_basis="subscription", provider_unit="zhipu_5h_pct")
    c3_cand = ModelCandidate("stepfun/step-5", "C3", "step-5", cost_basis="subscription", provider_unit="stepfun_credits", requires_explicit_approval=True)

    # A: VERIFIER_ERROR
    r_ve = CascadeController(
        tiers={"C0": [c0_cand], "C2": [c2_mock]},
        executor=MockCascadeExecutor(lambda *a: WorkerOutcome(200)),
        verifier=ExternalPythonVerifier(lambda *a: (_ for _ in ()).throw(RuntimeError("broken verifier"))),
    ).run(CascadeTask("t5-ve", "p", ["a"], str(root / "t5a_ws"), str(root / "t5a_st"), data_classification="synthetic"))

    # B: BLOCKED missing prerequisite
    r_blk = CascadeController(
        tiers={"C0": [c0_cand], "C2": [c2_mock]},
        executor=MockCascadeExecutor(lambda *a: WorkerOutcome(200, missing_prerequisite="bank_statement.csv")),
        verifier=ExternalPythonVerifier(lambda *a: VerificationResult(False, CascadeStatus.FAILED)),
    ).run(CascadeTask("t5-blk", "p", ["a"], str(root / "t5b_ws"), str(root / "t5b_st"), data_classification="synthetic"))

    # C: Simulated C2 transition + Unapproved C3 = 0 C3 calls
    c3_calls = []
    r_c3 = CascadeController(
        tiers={"C0": [c0_cand], "C2": [c2_mock], "C3": [c3_cand]},
        executor=MockCascadeExecutor(
            lambda c, *a: (c3_calls.append(c.model_id) if c.tier == "C3" else None)
            or WorkerOutcome(200, cost_units=(0.0 if c.tier == "C0" else 0.5), usage_classification="actual")
        ),
        verifier=ExternalPythonVerifier(lambda *a: VerificationResult(False, CascadeStatus.ESCALATE, FailureType.QUALITY_FAIL, remaining_work=["a"])),
    ).run(CascadeTask("t5-c3", "p", ["a"], str(root / "t5c_ws"), str(root / "t5c_st"), data_classification="synthetic", max_tier="C3"))

    # D: Real Magpie temporary group rollback verification
    probe = "cascade-r3-rb-probe"
    add_rc = subprocess.run(["magpie", "group", "add", probe, "models=workbuddy/deepseek-v4.1-flash"], capture_output=True, text=True).returncode
    chk_exists = subprocess.run(["magpie", "group", probe], capture_output=True, text=True).returncode
    rm_rc = subprocess.run(["magpie", "group", "rm", probe], capture_output=True, text=True).returncode
    chk_gone = subprocess.run(["magpie", "group", probe], capture_output=True, text=True).returncode != 0

    return {
        "scenario": "T5_control_guardrails_and_rollback",
        "verifier_error_halts_at_c0": (r_ve.status == CascadeStatus.FAILED and r_ve.failure_type == FailureType.VERIFIER_ERROR and r_ve.attempts_count == 1),
        "blocked_halts_at_c0": (r_blk.status == CascadeStatus.BLOCKED and r_blk.attempts_count == 1),
        "c2_sim_to_c3_needs_approval_zero_calls": (r_c3.status == CascadeStatus.NEEDS_APPROVAL and len(c3_calls) == 0 and [r["model"] for r in r_c3.ledger_records] == ["workbuddy/deepseek-v4.1-flash", "mock/c2"]),
        "magpie_group_rollback_verified": (add_rc == 0 and chk_exists == 0 and rm_rc == 0 and chk_gone),
    }


def run_acceptance_suite(output_path: Path | None = None) -> dict[str, Any]:
    key = _load_cascade_key()
    t_epoch_start = time.time()
    z_before = _zhipu_5h_remaining()
    proh_before = _count_prohibited_usage_lines(t_epoch_start - 5.0)

    temp_base = os.environ.get("CASCADE_TEMP_DIR") or None
    root = Path(tempfile.mkdtemp(prefix="arena_r3_acc_", dir=temp_base))
    sb = SharedBudgetCoordinator(root / "shared_budget.json")
    live_exec = OpenCodeCascadeExecutor(gateway_key=key)

    t1 = _run_t1_fund_flow(root, live_exec, sb)
    t2 = _run_t2_audit_recall(root, live_exec, sb)
    t3 = _run_t3_multi_module_python(root, live_exec, sb)
    t4_list = _run_t4_handoff(root, live_exec, sb)
    t5 = _run_t5_control_and_rollback(root)

    z_after = _zhipu_5h_remaining()
    proh_after = _count_prohibited_usage_lines(t_epoch_start - 5.0)
    proh_delta = {k: v - proh_before.get(k, 0) for k, v in proh_after.items() if v > proh_before.get(k, 0)}

    all_scenarios = [t1, t2, t3, *t4_list, t5]
    natural_runs = [s for s in [t1, t2, t3, t4_list[0]] if not s.get("fault_injected")]
    fi_runs = [s for s in [t1, t2, t3, *t4_list] if s.get("fault_injected")]

    summary = {
        "timestamp": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "zhipu_5h_remaining_before_pct": z_before,
        "zhipu_5h_remaining_after_pct": z_after,
        "prohibited_provider_calls_delta": proh_delta,
        "natural_stats": {
            "count": len(natural_runs),
            "passed": sum(1 for s in natural_runs if s.get("status") == "PASS"),
            "natural_c0_completions": sum(1 for s in natural_runs if s.get("status") == "PASS" and s.get("final_tier") == "C0"),
            "natural_escalations": sum(1 for s in natural_runs if s.get("final_tier") != "C0"),
        },
        "fault_injected_stats": {
            "count": len(fi_runs),
            "passed": sum(1 for s in fi_runs if s.get("status") == "PASS"),
            "c0_to_c1_handoff_passed": sum(1 for s in fi_runs if s.get("status") == "PASS" and s.get("part1_preserved_unchanged")),
        },
        "scenarios": all_scenarios,
        "shared_budget_snapshot": sb.snapshot(),
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/round3/evidence/r3_acceptance_suite.json")
    print(json.dumps(run_acceptance_suite(out), ensure_ascii=False, indent=2))
