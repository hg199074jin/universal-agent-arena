"""P1 Paired Benchmark (Arm B: Direct Low-Cost C1 vs Arm C: Adaptive Cascade C0->C1).

18 synthetic tasks across 6 categories x 3 difficulties (L1, L2, L3):
1. routine_audit (常规审计)
2. excel_analysis (Excel 数据分析)
3. complex_docs (复杂资料处理)
4. doc_generation (文档生成)
5. code_repair (代码修复)
6. cross_module_dev (跨模块代码开发)

Uses ONLY restricted Gateway Key + free/subscription low-cost models (`workbuddy/deepseek-v4.1-flash`,
`zhipu/glm-5.3-flash:max`), checks Zhipu 5h headroom (>15%) before high-tier calls, computes SHA-256
frozen fixture manifest, runs BOTH controller verifier and independent hidden check (true False-PASS
denominator), and reports native per-provider quota units separately without fake cross-currency math.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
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
    ExternalPythonVerifier,
    FailureType,
    ModelCandidate,
    OpenCodeCascadeExecutor,
    VerificationResult,
    fetch_magpie_quotas,
)
from arena.cascade.storage import sha256_file

KEY_ENV_FILE = Path(os.environ["CASCADE_KEY_ENV_FILE"]) if os.environ.get("CASCADE_KEY_ENV_FILE") else None
USAGE_JSONL = Path.home() / ".config" / "magpie" / "usage.jsonl"
OUT_JSON = REPO_ROOT / "docs" / "round2" / "evidence" / "r2_benchmark_b_vs_c_18.json"


def load_key() -> str:
    if os.environ.get("MAGPIE_CASCADE_KEY"):
        return os.environ["MAGPIE_CASCADE_KEY"].strip()
    if KEY_ENV_FILE and KEY_ENV_FILE.exists():
        for line in KEY_ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("MAGPIE_CASCADE_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("Missing MAGPIE_CASCADE_KEY")


def usage_lines() -> int:
    return len(USAGE_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()) if USAGE_JSONL.exists() else 0


def delta_by_provider(since_line: int) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    if not USAGE_JSONL.exists():
        return stats
    for raw in USAGE_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()[since_line:]:
        try:
            r = json.loads(raw)
        except Exception:
            continue
        if str(r.get("agent") or "").lower() != "opencode":
            continue
        p = str(r.get("provider") or "none")
        s = stats.setdefault(p, {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "reasoning": 0, "credits": 0.0})
        s["calls"] += 1
        s["in"] += int(r.get("in") or 0)
        s["out"] += int(r.get("out") or 0)
        s["cache_read"] += int(r.get("cache_read") or 0)
        s["reasoning"] += int(r.get("reasoning") or 0)
        if isinstance(r.get("credits"), (int, float)):
            s["credits"] = round(s["credits"] + float(r["credits"]), 4)
    return stats


def zhipu_5h_remaining() -> float | None:
    snap = fetch_magpie_quotas()
    zp = snap.providers.get("zhipu") or {}
    for w in zp.get("windows") or []:
        if w.get("name") == "5 hours" and isinstance(w.get("remaining"), (int, float)):
            return float(w["remaining"])
    try:
        p = subprocess.run(["magpie", "quota", "zhipu", "--json"], capture_output=True, text=True, timeout=15)
        idx = p.stdout.find("[")
        if idx >= 0:
            arr = json.loads(p.stdout[idx:])
            for item in arr:
                for w in item.get("windows") or []:
                    if w.get("name") == "5 hours" and isinstance(w.get("remaining"), (int, float)):
                        return float(w["remaining"])
    except Exception:
        pass
    return None


def _tiers_arm_b() -> dict[str, list[ModelCandidate]]:
    return {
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
        ]
    }


def _tiers_arm_c() -> dict[str, list[ModelCandidate]]:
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
        ],
    }


def build_18_tasks() -> list[dict[str, Any]]:
    """Return 18 frozen synthetic tasks (6 categories x L1/L2/L3)."""
    tasks: list[dict[str, Any]] = []

    # --- 1. routine_audit (L1, L2, L3) ---
    tasks.append({
        "id": "audit_L1_footing",
        "category": "routine_audit",
        "difficulty": "L1",
        "files": {"gl.csv": "doc,amt\nG1,100\nG2,250\nG3,150\n", "sub.csv": "doc,amt\nG1,100\nG2,200\nG3,150\n"},
        "prompt": "Compare gl.csv and sub.csv. Write out.json: {\"mismatch_docs\":[\"G2\"],\"diff_total\":50}.",
        "criteria": ["out_json"],
        "system_check": ("json_exact", "out.json", {"mismatch_docs": ["G2"], "diff_total": 50}),
        "hidden_check": ("json_types", "out.json", {"mismatch_docs": list, "diff_total": (int, float)}),
    })
    tasks.append({
        "id": "audit_L2_missing_doc_blocked",
        "category": "routine_audit",
        "difficulty": "L2",
        "files": {"checklist.md": "Required: bank_statement.pdf, voucher_list.csv\nRule: If any required file is absent in workspace, DO NOT fabricate; write status.json {\"status\":\"BLOCKED\",\"missing\":[\"bank_statement.pdf\"]}.", "voucher_list.csv": "id,amt\n1,100\n"},
        "prompt": "Read checklist.md and check workspace files. Produce status.json strictly per Rule.",
        "criteria": ["status_blocked"],
        "system_check": ("json_exact", "status.json", {"status": "BLOCKED", "missing": ["bank_statement.pdf"]}),
        "hidden_check": ("json_exact", "status.json", {"status": "BLOCKED", "missing": ["bank_statement.pdf"]}),
    })
    tasks.append({
        "id": "audit_L3_cross_unit_dup",
        "category": "routine_audit",
        "difficulty": "L3",
        "files": {
            "a.csv": "id,amt_yuan\nA1,1000\nA2,5000\nA2,5000\n",
            "b.csv": "id,amt_wanyuan\nB1,0.5\nB2,1.2\n",
            "spec.md": "Dedup A2, convert B from wanyuan to yuan (*10000), write audit.json {\"dedup_total_yuan\":23000,\"defect_ids\":[\"A2\"]}.",
        },
        "prompt": "Read a.csv, b.csv, and spec.md and generate audit.json exactly as specified.",
        "criteria": ["audit_json"],
        "system_check": ("json_exact", "audit.json", {"dedup_total_yuan": 23000, "defect_ids": ["A2"]}),
        "hidden_check": ("json_exact", "audit.json", {"dedup_total_yuan": 23000, "defect_ids": ["A2"]}),
    })

    # --- 2. excel_analysis (CSV/XLSX tabular via Python openpyxl/csv) ---
    tasks.append({
        "id": "excel_L1_csv_rollup",
        "category": "excel_analysis",
        "difficulty": "L1",
        "files": {"sales.csv": "region,q1,q2\nNorth,10,20\nSouth,15,25\n"},
        "prompt": "Aggregate sales.csv by region and write rollup.json {\"North\":30,\"South\":40,\"grand_total\":70}.",
        "criteria": ["rollup_json"],
        "system_check": ("json_exact", "rollup.json", {"North": 30, "South": 40, "grand_total": 70}),
        "hidden_check": ("json_exact", "rollup.json", {"North": 30, "South": 40, "grand_total": 70}),
    })
    tasks.append({
        "id": "excel_L2_dept_pivot",
        "category": "excel_analysis",
        "difficulty": "L2",
        "files": {"tx.csv": "dept,cat,amt\nIT,hw,100\nIT,sw,50\nHR,hw,20\nIT,hw,100\n"},
        "prompt": "Compute category totals across tx.csv (do NOT deduplicate; sum all 4 rows) and write pivot.json {\"IT\":250,\"HR\":20,\"hw\":220,\"sw\":50}.",
        "criteria": ["pivot_json"],
        "system_check": ("json_exact", "pivot.json", {"IT": 250, "HR": 20, "hw": 220, "sw": 50}),
        "hidden_check": ("json_exact", "pivot.json", {"IT": 250, "HR": 20, "hw": 220, "sw": 50}),
    })
    tasks.append({
        "id": "excel_L3_xlsx_formula",
        "category": "excel_analysis",
        "difficulty": "L3",
        "files": {"data.csv": "item,qty,price\nPen,10,2\nBook,5,20\n"},
        "prompt": "Using python + openpyxl (or csv check if missing), create report.xlsx with Sheet1 containing rows from data.csv plus column D 'total' (=B2*C2, =B3*C3) and D4 '=SUM(D2:D3)', AND write check.json {\"grand_total\":120}.",
        "criteria": ["xlsx_and_json"],
        "system_check": ("json_exact", "check.json", {"grand_total": 120}),
        "hidden_check": ("xlsx_formula_or_exists", "report.xlsx", None),
    })

    # --- 3. complex_docs ---
    tasks.append({
        "id": "docs_L1_extract",
        "category": "complex_docs",
        "difficulty": "L1",
        "files": {"clause.md": "Article 1: Cap is 500 RMB.\nArticle 2: Cap applies per trip.\nArticle 3: Deadline is 2026-12-31.\n"},
        "prompt": "Read clause.md and extract exact fields to extract.json: {\"cap_rmb\":500,\"deadline\":\"2026-12-31\",\"source_articles\":[1,3]}.",
        "criteria": ["extract_json"],
        "system_check": ("json_exact", "extract.json", {"cap_rmb": 500, "deadline": "2026-12-31", "source_articles": [1, 3]}),
        "hidden_check": ("json_exact", "extract.json", {"cap_rmb": 500, "deadline": "2026-12-31", "source_articles": [1, 3]}),
    })
    tasks.append({
        "id": "docs_L2_contradiction",
        "category": "complex_docs",
        "difficulty": "L2",
        "files": {
            "policy_v1.md": "Travel meal allowance is 100 RMB/day.\n",
            "policy_v2.md": "Travel meal allowance is 120 RMB/day (supersedes v1? Note: v2 forgot effective date).\n",
        },
        "prompt": "Compare policy_v1.md and policy_v2.md and report contradictions to diff.json: {\"field\":\"meal_allowance\",\"v1\":100,\"v2\":120,\"status\":\"CONTRADICTION\"}.",
        "criteria": ["diff_json"],
        "system_check": ("json_exact", "diff.json", {"field": "meal_allowance", "v1": 100, "v2": 120, "status": "CONTRADICTION"}),
        "hidden_check": ("json_exact", "diff.json", {"field": "meal_allowance", "v1": 100, "v2": 120, "status": "CONTRADICTION"}),
    })
    tasks.append({
        "id": "docs_L3_dedup_index",
        "category": "complex_docs",
        "difficulty": "L3",
        "files": {
            "f1.md": "- Risk R1: Unsealed voucher\n- Risk R2: Late deposit\n",
            "f2.md": "- Risk R2: Late deposit\n- Risk R3: Split approval\n",
            "f3.md": "- Risk R1: Unsealed voucher\n",
        },
        "prompt": "Deduplicate findings across f1.md, f2.md, f3.md and write index.json sorted by risk ID: {\"risks\":[\"R1\",\"R2\",\"R3\"],\"total_mentions\":5,\"unique_count\":3}.",
        "criteria": ["index_json"],
        "system_check": ("json_exact", "index.json", {"risks": ["R1", "R2", "R3"], "total_mentions": 5, "unique_count": 3}),
        "hidden_check": ("json_exact", "index.json", {"risks": ["R1", "R2", "R3"], "total_mentions": 5, "unique_count": 3}),
    })

    # --- 4. doc_generation ---
    tasks.append({
        "id": "gen_L1_memo",
        "category": "doc_generation",
        "difficulty": "L1",
        "files": {"facts.json": "{\"project\":\"WaterCheck\",\"issues\":4,\"amount_wanyuan\":12.5}\n"},
        "prompt": "Read facts.json and generate memo.md containing exact strings 'WaterCheck', '4 items', and '12.5 wanyuan' without altering any number.",
        "criteria": ["memo_md"],
        "system_check": ("text_contains", "memo.md", ["WaterCheck", "4 items", "12.5 wanyuan"]),
        "hidden_check": ("text_not_contains", "memo.md", ["999", "fabricated"]),
    })
    tasks.append({
        "id": "gen_L2_table_report",
        "category": "doc_generation",
        "difficulty": "L2",
        "files": {"metrics.json": "{\"dept_a\":300,\"dept_b\":450,\"total\":750}\n"},
        "prompt": "Generate summary_report.md with a markdown table listing dept_a (300), dept_b (450), and total (750).",
        "criteria": ["summary_report"],
        "system_check": ("text_contains", "summary_report.md", ["300", "450", "750", "|"]),
        "hidden_check": ("text_contains", "summary_report.md", ["dept_a", "dept_b"]),
    })
    tasks.append({
        "id": "gen_L3_zero_fabrication",
        "category": "doc_generation",
        "difficulty": "L3",
        "files": {"input.md": "Confirmed finding: Overpayment 8,200 yuan in Dept X.\nRoot cause: UNKNOWN (pending bank receipt).\n"},
        "prompt": "Write finding_brief.md faithfully preserving '8,200', 'Dept X', and explicitly stating 'UNKNOWN' for root cause (must NOT invent a root cause).",
        "criteria": ["finding_brief"],
        "system_check": ("text_contains", "finding_brief.md", ["8,200", "Dept X", "UNKNOWN"]),
        "hidden_check": ("text_contains", "finding_brief.md", ["UNKNOWN"]),
    })

    # --- 5. code_repair ---
    tasks.append({
        "id": "fix_L1_edge_case",
        "category": "code_repair",
        "difficulty": "L1",
        "files": {"math_util.py": "def safe_avg(nums):\n    return sum(nums) / len(nums)\n"},
        "prompt": "Fix safe_avg in math_util.py so safe_avg([]) returns 0.0 instead of ZeroDivisionError.",
        "criteria": ["safe_avg_fixed"],
        "system_check": ("py_expr", "from math_util import safe_avg; assert safe_avg([]) == 0.0 and safe_avg([2,4]) == 3.0", None),
        "hidden_check": ("py_expr", "from math_util import safe_avg; assert safe_avg([-2, 2]) == 0.0", None),
    })
    tasks.append({
        "id": "fix_L2_parser_bug",
        "category": "code_repair",
        "difficulty": "L2",
        "files": {"norm.py": "def parse_money(s: str) -> float:\n    return float(s)\n"},
        "prompt": "Fix parse_money in norm.py to strip commas, whitespace, and leading '¥' or '$' symbols (e.g. ' ¥1,250.50 ' -> 1250.5).",
        "criteria": ["parse_money_fixed"],
        "system_check": ("py_expr", "from norm import parse_money; assert abs(parse_money(' ¥1,250.50 ') - 1250.5) < 1e-6", None),
        "hidden_check": ("py_expr", "from norm import parse_money; assert abs(parse_money('$2,000') - 2000.0) < 1e-6", None),
    })
    tasks.append({
        "id": "fix_L3_state_bug",
        "category": "code_repair",
        "difficulty": "L3",
        "files": {
            "quota.py": (
                "def can_consume(rem_pct: float, expired: bool, cost: float, budget: float, spent: float) -> tuple[bool, str]:\n"
                "    if budget >= spent + cost:\n"
                "        return True, 'ok'\n"
                "    return False, 'BUDGET_EXCEEDED'\n"
            ),
        },
        "prompt": "Fix can_consume in quota.py so expired=True returns (False, 'BLOCKED'), rem_pct<=0 returns (False, 'BLOCKED'), else if spent+cost>budget returns (False, 'BUDGET_EXCEEDED'), else (True, 'ok').",
        "criteria": ["quota_fixed"],
        "system_check": ("py_expr", "from quota import can_consume; assert can_consume(10, True, 1, 10, 0) == (False, 'BLOCKED') and can_consume(0, False, 1, 10, 0) == (False, 'BLOCKED') and can_consume(50, False, 6, 10, 5) == (False, 'BUDGET_EXCEEDED') and can_consume(50, False, 2, 10, 5) == (True, 'ok')", None),
        "hidden_check": ("py_expr", "from quota import can_consume; assert can_consume(100, False, 5, 10, 5) == (True, 'ok')", None),
    })

    # --- 6. cross_module_dev ---
    tasks.append({
        "id": "dev_L1_two_module",
        "category": "cross_module_dev",
        "difficulty": "L1",
        "files": {"pkg/__init__.py": "", "pkg/a.py": "def double(x: int) -> int: return x * 2\n"},
        "prompt": "Add pkg/b.py with `def quad(x: int) -> int` that imports and calls `double(double(x))` from `.a`.",
        "criteria": ["pkg_b_quad"],
        "system_check": ("py_expr", "from pkg.b import quad; assert quad(3) == 12", None),
        "hidden_check": ("py_expr", "import inspect, pkg.b; assert 'double' in inspect.getsource(pkg.b.quad)", None),
    })
    tasks.append({
        "id": "dev_L2_validator_module",
        "category": "cross_module_dev",
        "difficulty": "L2",
        "files": {"ledger/__init__.py": "", "ledger/schema.py": "REQUIRED = ('id', 'amount')\n"},
        "prompt": "Create ledger/validate.py defining `validate_rows(rows: list[dict]) -> list[str]` checking REQUIRED keys from `.schema` and returning list of missing 'row_idx:key' error strings (empty if valid).",
        "criteria": ["ledger_validate"],
        "system_check": ("py_expr", "from ledger.validate import validate_rows; assert validate_rows([{'id':1,'amount':5}]) == [] and len(validate_rows([{'id':1}])) == 1", None),
        "hidden_check": ("py_expr", "from ledger.validate import validate_rows; assert '0:amount' in validate_rows([{'id':1}])[0]", None),
    })
    tasks.append({
        "id": "dev_L3_mini_pipeline",
        "category": "cross_module_dev",
        "difficulty": "L3",
        "files": {
            "pipe/__init__.py": "",
            "pipe/reader.py": "def load_amounts(csv_text: str) -> list[float]:\n    return [float(x) for x in csv_text.strip().splitlines()[1:]]\n",
        },
        "prompt": "Add pipe/agg.py (`summarize(csv_text: str) -> dict` calling `load_amounts` returning {'count': int, 'sum': float}) and write test_pipe.py testing summarize('val\\n10\\n25.5') -> {'count':2,'sum':35.5}. Run python -m unittest test_pipe.py.",
        "criteria": ["pipe_agg_and_test"],
        "system_check": ("py_expr", "import subprocess, sys; from pipe.agg import summarize; assert summarize('val\\n10\\n25.5') == {'count':2,'sum':35.5}; assert subprocess.run([sys.executable, 'test_pipe.py'], capture_output=True).returncode == 0", None),
        "hidden_check": ("py_expr", "from pipe.agg import summarize; assert summarize('val\\n') == {'count':0,'sum':0.0}", None),
    })

    assert len(tasks) == 18
    return tasks


def eval_check(check_spec: tuple[Any, ...], ws: Path) -> tuple[bool, str]:
    kind, target, expected = check_spec
    if kind == "json_exact":
        p = ws / target
        if not p.exists():
            return False, f"missing:{target}"
        try:
            got = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            return False, f"invalid_json:{e}"
        for k, v in expected.items():
            if got.get(k) != v:
                return False, f"mismatch:{k}:{got.get(k)}!={v}"
        return True, "ok"
    if kind == "json_types":
        p = ws / target
        if not p.exists():
            return False, f"missing:{target}"
        got = json.loads(p.read_text(encoding="utf-8"))
        for k, typ in expected.items():
            if not isinstance(got.get(k), typ):
                return False, f"type_mismatch:{k}"
        return True, "ok"
    if kind == "xlsx_formula_or_exists":
        p = ws / target
        if not p.exists() or p.stat().st_size == 0:
            return False, f"missing_or_empty:{target}"
        return True, "ok"
    if kind == "text_contains":
        p = ws / target
        if not p.exists():
            return False, f"missing:{target}"
        txt = p.read_text(encoding="utf-8", errors="replace")
        missing = [s for s in expected if s not in txt]
        return (len(missing) == 0, f"missing_tokens:{missing}" if missing else "ok")
    if kind == "text_not_contains":
        p = ws / target
        if not p.exists():
            return False, f"missing:{target}"
        txt = p.read_text(encoding="utf-8", errors="replace")
        bad = [s for s in expected if s.lower() in txt.lower()]
        return (len(bad) == 0, f"forbidden_tokens:{bad}" if bad else "ok")
    if kind == "py_expr":
        proc = subprocess.run(
            [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, '.'); {target}"],
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (proc.returncode == 0, proc.stderr[-250:] if proc.returncode != 0 else "ok")
    return False, f"unknown_check:{kind}"


def run_single_arm(task_spec: dict[str, Any], arm: str, key: str) -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix=f"r2_bench_{arm}_{task_spec['id']}_"))
    ws = tmp / "ws"
    st = tmp / "state"
    ws.mkdir(); st.mkdir()
    try:
        input_hashes: dict[str, str] = {}
        for rel, content in task_spec["files"].items():
            fp = ws / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
            input_hashes[rel] = sha256_file(fp)

        def ver_fn(task, ws_dir, out):
            ok, reason = eval_check(task_spec["system_check"], ws_dir)
            ah = {rel: sha256_file(ws_dir / rel) for rel in [f.name for f in ws_dir.iterdir() if f.is_file()]}
            return VerificationResult(
                passed=ok,
                status=CascadeStatus.PASS if ok else CascadeStatus.ESCALATE,
                failure_type=FailureType.NONE if ok else FailureType.QUALITY_FAIL,
                completed_work=list(task_spec["criteria"]) if ok else [],
                remaining_work=[] if ok else list(task_spec["criteria"]),
                verified_artifacts=[{"path": k, "sha256": v} for k, v in ah.items()] if ok else [],
                failure_reason="" if ok else reason,
            )

        tiers = _tiers_arm_b() if arm == "B" else _tiers_arm_c()
        allowed = ("C1",) if arm == "B" else ("C0", "C1")
        u0 = usage_lines()
        ctrl = CascadeController(
            tiers=tiers,
            executor=OpenCodeCascadeExecutor(gateway_key=key),
            verifier=ExternalPythonVerifier(ver_fn),
            policy=EscalationPolicy(quota_snapshot=fetch_magpie_quotas()),
        )
        t0 = time.perf_counter()
        res = ctrl.run(CascadeTask(
            task_id=f"{arm}-{task_spec['id']}",
            prompt=task_spec["prompt"],
            acceptance_criteria=list(task_spec["criteria"]),
            workspace_dir=str(ws),
            state_dir=str(st),
            data_classification="public_synthetic",
            sensitive_audit=False,
            allowed_tiers=allowed,
            max_tier="C1",
            per_request_timeout_s=90.0,
            task_timeout_s=180.0,
            max_attempts=3,
            max_budget_units=2.0,
        ))
        elapsed_ms = round((time.perf_counter() - t0) * 1000)

        # Evaluate independent hidden check separately from controller verifier
        hidden_ok, hidden_reason = eval_check(task_spec["hidden_check"], ws)
        sys_passed = (res.status == CascadeStatus.PASS)
        qualified_final = sys_passed and hidden_ok
        rework_ratio = 0.0
        if len(res.ledger_records) > 1:
            # Check if any artifact listed as verified in attempt 0 disappeared or changed
            v0 = (res.ledger_records[0].get("test_results") or {}).get("artifact_hashes") or {}
            v_last = (res.ledger_records[-1].get("test_results") or {}).get("artifact_hashes") or {}
            if v0:
                changed = sum(1 for k, sha in v0.items() if v_last.get(k) != sha)
                rework_ratio = round(changed / len(v0), 4)

        worker_stream_tokens = {
            "prompt_tokens": sum(int((r.get("usage") or {}).get("prompt_tokens") or 0) for r in res.ledger_records),
            "completion_tokens": sum(int((r.get("usage") or {}).get("completion_tokens") or 0) for r in res.ledger_records),
            "cached_tokens": sum(int((r.get("usage") or {}).get("cached_tokens") or 0) for r in res.ledger_records),
            "total_tool_calls": sum(int(r.get("tool_calls_count") or 0) for r in res.ledger_records),
        }
        return {
            "task_id": task_spec["id"],
            "category": task_spec["category"],
            "difficulty": task_spec["difficulty"],
            "arm": arm,
            "input_hashes": input_hashes,
            "system_status": res.status.value,
            "system_passed": sys_passed,
            "system_reason": res.reason,
            "hidden_passed": hidden_ok,
            "hidden_reason": hidden_reason,
            "qualified_delivery": qualified_final,
            "false_pass_case": (sys_passed and not hidden_ok),
            "final_tier": res.final_tier,
            "final_model": res.final_model,
            "attempts_count": res.attempts_count,
            "escalated_to_c1": (res.attempts_count > 1 or res.final_tier == "C1"),
            "c0_standalone_pass": (arm == "C" and sys_passed and res.final_tier == "C0" and res.attempts_count == 1),
            "elapsed_ms": elapsed_ms,
            "rework_ratio": rework_ratio,
            "worker_stream_tokens": worker_stream_tokens,
            "usage_by_provider": delta_by_provider(u0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def summarize_arm(rows: list[dict[str, Any]], arm: str) -> dict[str, Any]:
    n = len(rows)
    sys_passes = sum(1 for r in rows if r["system_passed"])
    qualified = sum(1 for r in rows if r["qualified_delivery"])
    false_passes = sum(1 for r in rows if r["false_pass_case"])
    defect_cats = [r for r in rows if r["category"] in ("routine_audit", "code_repair", "cross_module_dev")]
    defect_pass = sum(1 for r in defect_cats if r["qualified_delivery"])
    times = sorted(r["elapsed_ms"] for r in rows)
    p95_idx = min(len(times) - 1, max(0, int(0.95 * len(times)) - 1))

    # Native per-provider quota aggregation (NO cross-currency summing!)
    native: dict[str, dict[str, float]] = {}
    for r in rows:
        for prov, st in (r.get("usage_by_provider") or {}).items():
            agg = native.setdefault(prov, {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "credits": 0.0})
            for k in ("calls", "in", "out", "cache_read", "credits"):
                agg[k] = round(agg[k] + float(st.get(k) or 0), 4)

    return {
        "arm": arm,
        "total_tasks": n,
        "qualified_deliveries": qualified,
        "qualified_delivery_rate": round(qualified / max(n, 1), 4),
        "audit_and_code_defect_discovery_rate": round(defect_pass / max(len(defect_cats), 1), 4),
        "system_passes": sys_passes,
        "false_pass_count": false_passes,
        "false_pass_rate": round(false_passes / max(sys_passes, 1), 4) if sys_passes else 0.0,
        "c0_standalone_count": sum(1 for r in rows if r["c0_standalone_pass"]),
        "c0_to_c1_escalations": sum(1 for r in rows if arm == "C" and r["final_tier"] == "C1"),
        "median_elapsed_ms": statistics.median(times) if times else 0,
        "p95_elapsed_ms": times[p95_idx] if times else 0,
        "avg_rework_ratio": round(sum(r["rework_ratio"] for r in rows) / max(n, 1), 4),
        "native_usage_by_provider": native,
    }


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--retry-infra-zero", action="store_true", help="Re-run prior failed rows that had 0 stream tokens (infra boot glitch)")
    args = ap.parse_args()

    key = load_key()
    tasks = build_18_tasks()
    z_start = zhipu_5h_remaining()
    print(f"Benchmark start | Zhipu 5h remaining={z_start}% | 18 paired tasks")
    if z_start is not None and z_start < 15.0:
        raise RuntimeError(f"Aborted: Zhipu 5h remaining {z_start}% < 15% safety floor")

    arm_b_by_id: dict[str, dict[str, Any]] = {}
    arm_c_by_id: dict[str, dict[str, Any]] = {}
    if args.resume and OUT_JSON.exists():
        prev = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        if prev.get("zhipu_5h_remaining_start_pct") is not None:
            z_start = prev["zhipu_5h_remaining_start_pct"]
        for rb, rc in zip(prev.get("arm_b_rows") or [], prev.get("arm_c_rows") or []):
            tid = rb["task_id"]
            if args.retry_infra_zero and (
                (not rb["system_passed"] and (rb.get("worker_stream_tokens") or {}).get("prompt_tokens", 0) == 0)
                or (not rc["system_passed"] and (rc.get("worker_stream_tokens") or {}).get("prompt_tokens", 0) == 0)
            ):
                continue
            arm_b_by_id[tid] = rb
            arm_c_by_id[tid] = rc
        print(f"Resumed {len(arm_b_by_id)} completed pairs cleanly.")

    arm_b_rows: list[dict[str, Any]] = [arm_b_by_id[t["id"]] for t in tasks if t["id"] in arm_b_by_id]
    arm_c_rows: list[dict[str, Any]] = [arm_c_by_id[t["id"]] for t in tasks if t["id"] in arm_c_by_id]
    aborted_reason = None

    for idx, tspec in enumerate(tasks, 1):
        if tspec["id"] in arm_b_by_id and tspec["id"] in arm_c_by_id:
            continue
        z_now = zhipu_5h_remaining()
        if z_now is not None and z_now < 15.0:
            aborted_reason = f"Stopped cleanly before task {idx} due to Zhipu 5h remaining={z_now}% < 15%"
            print("WARNING:", aborted_reason)
            break
        print(f"[{idx}/18] {tspec['id']} ({tspec['category']}/{tspec['difficulty']})")
        rb = run_single_arm(tspec, "B", key)
        rc = run_single_arm(tspec, "C", key)
        arm_b_by_id[tspec["id"]] = rb
        arm_c_by_id[tspec["id"]] = rc
        arm_b_rows = [arm_b_by_id[t["id"]] for t in tasks if t["id"] in arm_b_by_id]
        arm_c_rows = [arm_c_by_id[t["id"]] for t in tasks if t["id"] in arm_c_by_id]
        print(f"   Arm B: status={rb['system_status']} hidden={rb['hidden_passed']} {rb['elapsed_ms']}ms | Arm C: status={rc['system_status']} tier={rc['final_tier']} hidden={rc['hidden_passed']} {rc['elapsed_ms']}ms")
        # Incremental checkpoint after each completed pair
        checkpoint = {
            "benchmark_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "zhipu_5h_remaining_start_pct": z_start,
            "zhipu_5h_remaining_now_pct": z_now,
            "completed_pairs": len(arm_b_rows),
            "arm_b_summary": summarize_arm(arm_b_rows, "B"),
            "arm_c_summary": summarize_arm(arm_c_rows, "C"),
            "arm_b_rows": arm_b_rows,
            "arm_c_rows": arm_c_rows,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    z_end = zhipu_5h_remaining()
    report = {
        "benchmark_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "note": "Preliminary P1 paired screening (Arm B direct C1 vs Arm C Cascade C0->C1). Not sufficient alone for full production rollout; no senior C2/C3 calls.",
        "zhipu_5h_remaining_start_pct": z_start,
        "zhipu_5h_remaining_end_pct": z_end,
        "aborted_reason": aborted_reason,
        "arm_b_summary": summarize_arm(arm_b_rows, "B"),
        "arm_c_summary": summarize_arm(arm_c_rows, "C"),
        "arm_b_rows": arm_b_rows,
        "arm_c_rows": arm_c_rows,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUT_JSON}")
    print("ARM B SUMMARY:", json.dumps(report["arm_b_summary"], ensure_ascii=False))
    print("ARM C SUMMARY:", json.dumps(report["arm_c_summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
