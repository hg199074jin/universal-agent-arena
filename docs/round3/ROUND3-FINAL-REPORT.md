# Adaptive Model Cascade V1.0 — Round 3 Final Closure Report

- **Branch**: `feat/adaptive-cascade-r2` (based cleanly on Windows-verified Arena `c745f70`; NOT merged to `origin/main @ ddd9177`)
- **Review Baseline**: `37e6085ce8d17f224278c4de38856bb718546cd4`
- **Recommendation**: **CONTROLLED V1.0 GO** (strictly within approved C0/C1 + Gateway-Key concrete allowlist scope; C2/C3 gated behind HMAC `TrustedApprovalStore` and C3 isolated to `0` auto calls)

---

## 1. Executive Summary

Round 3 closed all blocking P0/P1 findings (`P0-01` through `P0-05`, `P1-06`, `P1-08`), verified every fix with explicit **counterexample regression tests**, unlocked isolated **ZCode Chinese natural-language triggering** end-to-end, verified Magpie pre-cutoff hardening against `2026-12-15T00:00:00+08:00` (`tokenrhythm/xing4.1-preview`) and Gateway Key `group/*` bypass removal, and passed the **5-scenario Section X high-discriminability acceptance suite** with zero calls to protected/prohibited channels (`stepfun/step-5`, `zhipu/glm-5.4`, `yundu/gpt-6.2-sol`, `aihubmix/*`, `grok/*`, `opencode-go/*`, `dumate/*`, `tokenrhythm/*`).

No new dashboards, background daemons, databases, or speculative abstractions were added; `AGENTS.md`, `ov.conf`, Magpie core source, and upstream Arena `main` remain untouched.

---

## 2. Launch Gate Checklist (Section XI Verification)

| # | Gate Criteria | Evidence | Result |
|---|---|---|---|
| 1 | P0-01..P0-05 all closed (`BUDGET`, `False-PASS`, `Isolation/Classification`, `Expiry`, `TrustedApproval`) | `REMEDIATION-LEDGER.md`, `tests/unit/test_cascade_r3_security.py` | **PASS** |
| 2 | Explicit counterexample regression tests cover every fix | `9` R3 security counterexample tests + `9` R2 Cascade tests + full Arena regression | **PASS** |
| 3 | Unapproved high-tier calls = `0` (`C3`, unapproved `C2`, `opencode-go`, `xing4.1-preview`) | `prohibited_calls_observed: []`, `prohibited_provider_calls_delta: {}`, live 403 probes in `r3_expiry_and_permissions.json` | **PASS** |
| 4 | No cross-tier budget leakage or incompatible unit mixing | `UnitMismatchError` enforcement, `SharedBudgetCoordinator` multi-process reserve/settle, conservative retention on 504/crash | **PASS** |
| 5 | No unapproved sensitive/unclassified data exfiltration | Default `data_classification="unclassified"` blocks unapproved channels (`spec.json` cannot self-clear via `sensitive_audit=False` nor live inside workspace); strict `build_isolated_worker_env` allowlist | **PASS** |
| 6 | All 7 False-PASS counterexamples rejected | `test_p0_02_all_seven_false_pass_counterexamples_rejected` + out-of-workspace boundary check | **PASS** |
| 7 | Free-period expiry protection covers production auto paths | Pre-removal of `tokenrhythm/xing4.1-preview` (`2026-12-15T00:00:00+08:00` cutoff) from `c0-worker`, `cascade-c0`, `free-first` (transitive), & Gateway Key; empty post-hardening findings (`[]`) | **PASS** |
| 8 | Duplicate/resumed task execution causes no duplicate side effects or corrupt silent skips | `task_lease()` rejects concurrent controller; `read_ledger(strict=True)` rejects corrupt JSONL; resume checks `task_fingerprint`, `verifier_version`, cumulative timeout, & re-verifies completed artifacts | **PASS** |
| 9 | Real ZCode natural-language trigger end-to-end verified | Isolated `zcode -p` Chinese NL prompt matched `adaptive-cascade-runner` skill -> invoked `arena.cascade.cli` -> C0 `workbuddy/deepseek-v4.1-flash` passed external verifier (`r3_zcode_nl_trigger.json`) | **PASS** |
| 10 | Real cross-model handoff & correction (`C0 -> C1`) verified | `T4_fault_injected_c0_to_c1_correction`: `zhipu/glm-5.3-flash:max` preserved verified `part1_summary.json` SHA-256 unchanged, fixed C0's wrong `part2_reconcile.json`, created `part3_memo.md` (`r3_acceptance_suite.json`) | **PASS** |
| 11 | Rollback empirically tested | Live creation & clean removal of `cascade-expiry-probe` (Step 1) and `cascade-r3-rb-probe` (Step 5 T5), plus pre-R2 & pre-R3 backups (`ROLLOUT-AND-ROLLBACK.md`) | **PASS** |
| 12 | Baseline Arena tests show zero regression | Full `python -m unittest discover -s tests -t .` run after final code edit (`0` failures, `0` errors) | **PASS** |

---

## 3. ZCode Natural-Language Trigger Findings (`docs/round3/evidence/r3_zcode_nl_trigger.json`)

- **Trigger Prompt**: Chinese natural-language request asking ZCode (`zcode -p --json --mode yolo`, fully isolated via `ZCODE_DATA_BASE_DIR`, `ZCODE_STORAGE_DIR`, `ZCODE_HOME`, `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`) to reconcile synthetic financial CSVs using `adaptive-cascade-runner` and run automated verification.
- **Execution Path**: ZCode discovered `.zcode/skills/adaptive-cascade-runner/SKILL.md` -> called `python -m arena.cascade.cli` via Bash -> Cascade ran `workbuddy/deepseek-v4.1-flash` (`1` attempt, `5` OpenCode requests, `6,690` tokens + `21,632` cached tokens, `0.0` `workbuddy_credits`) -> produced `reconcile_summary.json` (`ledger_total: 6539.75`, `bank_total: 5440.75`, discrepancies `TX-102`, `TX-104`) -> external verifier returned `PASS`.
- **Important Cost Observation (Primary Coordinator Tax)**:
  - **ZCode Primary Session (`magpie/zhipu/glm-5.3-flash`)**: `6` requests, **`125,891` total tokens** (`123,515` input / `2,376` output / `84,864` cache read).
  - **Cascade Worker (`workbuddy/deepseek-v4.1-flash`)**: `5` requests, **`6,690` total tokens** (`5,921` prompt / `684` completion / `85` reasoning / `21,632` cached).
  - **Engineering Implication**: Primary harness orchestration consumes **~18.8x** more tokens than the isolated Cascade worker because ZCode loads full IDE/MCP/skill context. Therefore, primary orchestrators invoking Cascade MUST stay on C0/flash tiers (never C2/C3).

---

## 4. Section X High-Discriminability Acceptance Suite (`docs/round3/evidence/r3_acceptance_suite.json`)

Strictly synthetic data, external immutable verifiers outside workspace, Zhipu 5h window checked before/after (`95.0% -> 95.0%`), `prohibited_provider_calls_delta: {}`.

### A. Natural (Uninjected) Scenarios
| Scenario | Status | Final Tier / Model | Attempts | Elapsed | Requests / Tokens | Key Quality Metric |
|---|---|---|---|---|---|---|
| **T1**: 3-file Fund Flow Tracing | `PASS` | `C0` / `workbuddy/deepseek-v4.1-flash` | 1 | 37.7s | 9 req / 42,941 tok (`0.007916` wb_credits) | Multi-hop sum exact (`185,400.00`) |
| **T2**: Audit Findings (5 planted, 2 benign) | `PASS` | `C0` / `workbuddy/deepseek-v4.1-flash` | 1 | 23.8s | 6 req / 41,207 tok (`0.007402` wb_credits) | **`recall=1.0`**, **`precision=1.0`**, **`critical_miss_rate=0.0`** (`tp=5, fp=0, fn=0`) |
| **T3**: 4-Module Python Subtle Bugs | `PASS` | `C0` / `workbuddy/deepseek-v4.1-flash` | 1 | 69.5s | 18 req / 49,470 tok (`0.010332` wb_credits) | Hidden regression suite all pass |
| **T4-Natural**: Multi-part Subledger | `PASS` | `C0` / `workbuddy/deepseek-v4.1-flash` | 1 | 32.9s | 13 req / 42,791 tok (`0.007638` wb_credits) | Uninjected natural C0 completion |

- **Natural Summary**: `4/4` PASS, `4/4` completed at `C0`, `0` natural escalations (reported as observed; failures were NOT artificially counted as natural escalations).

### B. Fault-Injected & Control-Plane Scenarios (Strictly Separated)
- **T4-FaultInjected (`fault_injected=True`)**: C0 created valid `part1_summary.json` and buggy `part2_reconcile.json` (`999.0` variance), omitting `part3_memo.md`. Real `C1` (`zhipu/glm-5.3-flash:max`, `7` req, `42,301` tok, `1.0` est. `zhipu_5h_pct`) preserved `part1_summary.json` SHA-256 unchanged (`part1_preserved_unchanged: true`), detected and fixed `part2_reconcile.json` (`-450.0`), and wrote `part3_memo.md` -> **`PASS`** (`2` attempts, `47.9s`).
- **T5 Control Guardrails & Rollback**:
  - `verifier_error_halts_at_c0`: **`true`**
  - `blocked_halts_at_c0`: **`true`**
  - `c2_sim_to_c3_needs_approval_zero_calls`: **`true`** (Mock C2 only -> C3 `NEEDS_APPROVAL` with `0` C3 calls)
  - `magpie_group_rollback_verified`: **`true`**

---

## 5. Companion Round 3 Artifacts

- Remediation Ledger: `docs/round3/REMEDIATION-LEDGER.md`
- Arena Version Boundary (`c745f70` vs `ddd9177`): `docs/round3/ARENA-VERSION-BOUNDARY.md`
- Rollout & Verified Rollback Guide: `docs/round3/ROLLOUT-AND-ROLLBACK.md`
- Sanitized Magpie Group & Gateway-Key Policy Template: `docs/round3/config/magpie-groups-r3-final.json`
- ZCode Skill Template: `docs/round3/config/adaptive-cascade-runner.SKILL.md`
- Sanitized Evidence JSONs:
  - `docs/round3/evidence/r3_expiry_and_permissions.json`
  - `docs/round3/evidence/r3_zcode_nl_trigger.json`
  - `docs/round3/evidence/r3_acceptance_suite.json`
