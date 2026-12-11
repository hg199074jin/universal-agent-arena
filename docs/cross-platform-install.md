# Adaptive Model Cascade — Cross-Platform Deployment & Governance Guide

## 1. Shared Codebase & Release Gate Governance
- Windows and macOS run the **exact same Python source tree, tier policy rules, execution protocol, and Skill contract** from `hg199074jin/universal-agent-arena` (`scripts/arena/cascade/`).
- Production activation (`--enable-production` / `-EnableProduction`) is hard-gated by `config/release-gate.json` (`production_approved == true`, `independent_review_verdict == "GO"`, `approved_commit == HEAD`, clean git tree). Neither platform may bypass the independent review gate.
- **Never commit** API keys, Gateway Keys, `~/.config/magpie/`, client audit data, `.cascade/` task state, `config/cascade.local.json`, or `*.magpie-backup` to Git.

## 2. Internal SSD Runtime Recommendation & Installation (Idempotent)

### macOS (`zsh` / Apple Silicon or Intel)
- Keep external drives (`/Volumes/ORICO`) for development/backups if desired, and deploy the **runtime checkout** on the internal SSD (e.g., `~/Projects/universal-agent-arena-cascade-r3`) so unmounting an external drive never breaks CLI/Skill paths.
```bash
chmod +x scripts/install_cascade_macos.sh
./scripts/install_cascade_macos.sh
```
- Creates `~/.config/arena-cascade/config.json` (`0600`) from `config/cascade.example.json` **only if absent** (safe to re-run).
- Stages the candidate skill symlink in `~/.agents/skills-candidates/adaptive-cascade-runner` and **refuses to overwrite** any unrelated pre-existing directory or symlink.

### Windows (`PowerShell`)
```powershell
.\scripts\install_cascade_windows.ps1
```
- Equivalent idempotent setup using `%USERPROFILE%\.config\arena-cascade\config.json` and candidate junction under `%USERPROFILE%\.agents\skills-candidates\adaptive-cascade-runner`.

## 3. Fail-Closed Local Config, Credentials & Tamper Protection
Resolution order in `arena.py cascade run`:
1. `--config <path>` (if missing or invalid -> hard `FileNotFoundError` / `ValueError`, **no silent fallback**)
2. `CASCADE_CONFIG` environment variable (same fail-closed rule)
3. `<repo_root>/config/cascade.local.json`
4. `~/.config/arena-cascade/config.json`

Security invariants enforced at startup and per-attempt:
- Local config cannot reside inside the worker `workspace_dir` and cannot be group/world-writable on POSIX (`mode & 0o022 == 0`).
- Local config path is hashed as an immutable `protected_path` so worker modification triggers `ISOLATION_ERROR`.
- Subprocesses (`OpenCodeCascadeExecutor` and `ExternalCommandVerifier`) run under `build_sanitized_subprocess_env()` — stripping unrelated host API keys (`OPENAI_*`, `GITHUB_*`, `AWS_*`, etc.), and `ExternalCommandVerifier` never receives `MAGPIE_CASCADE_KEY`.
- On macOS, store the restricted Gateway Key **only in macOS Keychain** (`security add-generic-password -U -a "$USER" -s "arena-cascade-mac-key" -w "<SECRET>"`) rather than keeping duplicate plaintext `.env` files on disk.

## 4. Device-Scoped Logging
- Each device writes sanitized summary records (`spent_by_unit`, `spent_tokens_total`, zero secrets/prompts) to `~/.config/arena-cascade/logs/<device_id>/runs.jsonl`.
- Task-level `.cascade/ledger.jsonl` and `state.json` remain isolated inside each temporary/task workspace, with `task_spec_hash` checked on `--resume`.

## 5. Magpie Sync & Cross-Device Shared-Quota Coordination
Inspection of `~/.config/magpie/sync-state.json` confirms Magpie Sync (`dav.jianguoyun.com`, `autoEvery: 60`) syncs `providers` (including routing groups), `settings`, `agents`, `profiles`, and `library` across devices (with `caller-keys.json` also carried in `magpie backup` unless `--no-keys` is set).

To prevent cross-device overwrite and quota over-spend without building a central server/DB:
1. **Separate per-device Gateway Keys & routing groups**:
   - Windows keeps `cascade-r2-test` and `cascade-c0`/`cascade-c1`.
   - macOS uses `cascade-r2-mac-test` and `cascade-mac-c0`/`cascade-mac-c1` (omitting `qwenwork/*` and disabled `doubao/*`). Neither host edits the other host's test groups.
2. **Do NOT rely on Gateway Key daily token limit for real-time cost protection**:
   - A `5,000,000` tokens/day Gateway Key limit is only a coarse backstop.
   - Real-time protection comes from per-task `max_total_tokens` (default `200,000`) and per-unit `max_budget_by_unit` (never mixing credits, `%`, and USD).
3. **Shared upstream quota discipline**:
   - Upstream accounts (WorkBuddy, Zhipu, StepFun, DuMate, OpenCode Go) are shared across both hosts — never double-count remaining quota.
   - `EscalationPolicy` (`strict_quota_verification=True`) polls `/v1/magpie/quotas` before each attempt and fails closed when quota data is stale/unconfirmed for expiring, unknown-cost, `opencode-go`, or `dumate` channels.
   - `C2` (`zhipu/glm-5.4`) and `C3` (`stepfun/step-5`, `yundu/gpt-6.2-sol`) remain **closed by default** (`max_tier="C1"`) and require explicit scoped `ApprovalGrant` verification to unlock.
