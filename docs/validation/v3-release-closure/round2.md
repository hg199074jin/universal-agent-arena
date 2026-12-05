# Round 2 — residual-only release closure

Status: **NOT STARTED** (this file is created before Round 2 and updated only
with observed results; no gate is pre-filled PASS).

RC1 SHA: PENDING.
Round-2 scope: only Round-1 residual blockers and true verification blockers.
No new product requirements, no module redesign, no broad refactor. A runtime
change invalidates the affected gate and requires a new final SHA plus the
affected regression.

## Entry conditions

- Round-1 RC01–RC11 targeted suites GREEN (see `round1.md`).
- Round-1 full suite, compileall, browser/real-V1 S26, Mac check-only preflight
  complete.
- RC1 frozen and independently reviewed before Round 2 fixes.
- Residual list below is the ONLY Round-2 work queue.

## Residual queue at RC1

| ID | Residual | Class | Planned action | Status |
|---|---|---|---|---|
| R2-01 | Windows V3 execution unavailable | EXTERNAL_UNVERIFIED | Keep Windows `not certified`; do not claim all-platform | OPEN |
| R2-02 | Real human oracle absent | EXTERNAL_BLOCKED | Keep real-model *quality* unclaimed; synthetic oracle only | OPEN |
| R2-03 | Real four-CLI Mac acceptance (G11) not yet run | MUST_VERIFY | Run Document Standard + four-Agent Deep + Build + Skill + seven-page browser + Office/PDF on synthetic data | OPEN |
| R2-04 | Clean install/upgrade/rollback must be re-run at final SHA | MUST_VERIFY | Run install/rollback gate + old-run read-only check | OPEN |
| R2-05 | Independent final review not yet performed | MUST_VERIFY | Independent reviewer checks RC1→RC2 and key invariants; 0 P0/P1 required | OPEN |

## Gate results

Filled in `release-checklist.md` with exact commands, exit codes, artifact
references and negative assertions. Final verdict is GO only when every
mandatory gate is PASS and the independent reviewer reports 0 open P0/P1.
