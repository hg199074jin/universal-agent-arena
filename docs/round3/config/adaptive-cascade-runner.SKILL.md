---
name: adaptive-cascade-runner
description: Run multi-file data reconciliation, audit checks, and code tasks through Adaptive Model Cascade (`arena.cascade.cli`) with low-cost C0 priority, independent out-of-workspace verification, and bounded escalation.
---

# Adaptive Cascade Runner

When the user asks in natural language to reconcile data, check financial/audit tables, or fix multi-file code with strict automated verification:

1. Locate the operator-supplied trusted task spec outside the worker workspace (for example `$CASCADE_TRUSTED_SPEC` or `trusted_control/spec.json`), or identify the workspace & out-of-workspace verifier. Never execute a `spec.json` or verifier stored inside the writable workspace.
2. Invoke Adaptive Model Cascade via CLI (with `MAGPIE_CASCADE_KEY` and `PYTHONPATH` from environment — never print or echo any API key or token):
   ```powershell
   $env:PYTHONUTF8 = "1"
   python -m arena.cascade.cli --spec "$env:CASCADE_TRUSTED_SPEC" --trusted-control-dir "$env:CASCADE_TRUSTED_CTRL"
   ```
3. Do NOT bypass the Cascade controller or call C3/protected models (`stepfun/*`, `yundu/*`, `aihubmix/*`, `grok/*`, `zhipu/glm-5.4`).
4. Parse the JSON result printed by `arena.cascade.cli` and deliver a concise response citing ONLY observed:
   - `status`, `final_tier`, `final_model`, `attempts_count`
   - `budget_ledger` per-provider/window usage (`requests`, `tokens`, `basis`)
   - Verified deliverable paths and any blocking reason (`BLOCKED`, `NEEDS_APPROVAL`, `VERIFIER_ERROR`, `BUDGET_EXCEEDED`).
