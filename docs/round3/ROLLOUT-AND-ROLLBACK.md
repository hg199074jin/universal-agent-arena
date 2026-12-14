# Adaptive Model Cascade V1.0 — Controlled Rollout & Verified Rollback Guide

## 1. Rollout Scope & Hard Boundaries

Adaptive Model Cascade V1.0 (`feat/adaptive-cascade-r2`) is approved for **controlled operator-supervised use only** under the following boundaries:

1. **Concrete Model Allowlist Only (`group/*` banned)**:
   - Cascade Controller & Executors (`OpenCodeCascadeExecutor`, `HttpTextExecutor`) reject `group/*` and wildcard targets at both policy and execution boundaries.
   - Gateway Key `cascade-r2-test` holds concrete `provider/model` IDs only:
     `workbuddy/deepseek-v4.1-flash`, `workbuddy/deepseek-v4.1-flash:max`, `zhipu/glm-5.3-flash`, `zhipu/glm-5.3-flash:max`, `qwenwork/deepseek-flash`, `qwenwork/deepseek-flash:max`, `workbuddy/hy4flash`.
2. **Tier Escalation Caps in V1.0**:
   - **C0**: `workbuddy/deepseek-v4.1-flash` (`official_free`), `zhipu/glm-5.3-flash` (`subscription`), `qwenwork/deepseek-flash` (`subscription`, cutoff `2027-01-08T07:47:43+08:00`).
   - **C1**: `zhipu/glm-5.3-flash:max`, `workbuddy/deepseek-v4.1-flash:max`, `qwenwork/deepseek-flash:max` (note `effort_verified=False` on QwenWork).
   - **C2 (`zhipu/glm-5.4`)**: **Requires explicit operator authorization & HMAC `TrustedApprovalStore` token** (`allow_c2_live_execution=False` by default in `EscalationPolicy`).
   - **C3 (`stepfun/step-5`, `yundu/gpt-6.2-sol`, `grok/grok-4.7`, `aihubmix/coding-glm-5.4`)**: **Strictly disabled** (`allow_c3_execution=False`, returns `NEEDS_APPROVAL` with `0` live calls even if an approval record exists).
3. **Expiry & Quota Conservatism**:
   - `tokenrhythm/xing4.1-preview` conservatively pre-removed before `2026-12-15T00:00:00+08:00` across `c0-worker`, `cascade-c0`, `free-first` (transitive), and Gateway Key `cascade-r2-test`.
   - `opencode-go/*` automatically blocked while Month window remaining `< 15%`.
   - `zhipu` automatically blocked if 5h window remaining `< 15%` (`stop_when_zhipu_5h_remaining_below_pct=15.0`).
   - Stale, errored, or missing quota snapshots conservatively block non-free and expiring models.
4. **Data Classification & Env Isolation**:
   - `CascadeTask.data_classification` defaults to `"unclassified"` (default-deny for unapproved external models); `spec.json` cannot self-elevate by setting `sensitive_audit=False` nor reside inside `workspace_dir`.
   - Worker subprocesses receive strict `ISOLATED_ENV_ALLOWLIST` + `MAGPIE_CASCADE_KEY` only (no `os.environ.copy()`).

---

## 2. Verified Rollback Procedure

### A. Magpie Group & Gateway Key Rollback
Pre-hardening snapshots are backed up out-of-repo (`providers-pre-r2.json` and `providers-pre-r3.json`). Because `magpie restore` does not delete newly created groups, group rollback MUST pair configuration restore with explicit CLI removal:

1. Remove any temporary/test Cascade groups cleanly via Magpie CLI:
   ```powershell
   magpie group rm cascade-c0
   magpie group rm cascade-c1
   magpie group rm cascade-experimental
   magpie group rm cascade-canary-inner
   ```
   *(Verified live against `cascade-r3-rb-probe` in Step 5 T5 and `cascade-expiry-probe` in Step 1.)*
2. Restore pre-change Magpie `providers.json` or run the paired group rollback helper if needed.
3. Verify restoration via `arena.cascade.expiry_guard.scan_groups_for_expiry_and_leaks()` and `magpie gateway-key models <key_id>`.

### B. Arena Code & Skill Rollback
1. Cascade lives strictly in isolated branch `feat/adaptive-cascade-r2` (never merged into `main`). Switching back to baseline Arena leaves upstream untouched (`c745f70`).
2. Global `AGENTS.md`, `ov.conf`, and default production routes (`free-first` routing logic except conservative pre-removal of expiring `tokenrhythm/xing4.1-preview`) remain intact; remove `.zcode/skills/adaptive-cascade-runner/SKILL.md` to disable the project-level ZCode trigger immediately.

---

## 3. Residual Limitations & Observation Items

1. **Upstreams Without Pre-Request Native Cost Headers**: WorkBuddy and Zhipu report native consumption asynchronously via quota windows/credits after completion; Cascade mitigates burst overrun via per-window `conservative_reserve_units` and `SharedBudgetCoordinator`, retaining reserves on timeout/crash/unknown.
2. **Primary ZCode Harness Overhead**: When ZCode itself runs a primary session before invoking `arena.cascade.cli`, ZCode system prompts/MCP schemas add ~19k–125k tokens across turns (`r3_zcode_nl_trigger.json`). Production ZCode entrypoints MUST keep the primary orchestrator on C0/flash subscription tiers rather than C2/C3 models.
3. **Arena v3 Convergence**: Branch `feat/adaptive-cascade-r2` is intentionally anchored to `c745f70` rather than `origin/main` (`ddd9177`); see `ARENA-VERSION-BOUNDARY.md` before merging `arena/process.py` or `arena/cascade/` upward.
