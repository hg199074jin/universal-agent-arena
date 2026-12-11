# Adaptive Model Cascade — Cross-Platform Deployment & Governance Guide

## 1. Shared Codebase & Version Governance
- Windows and macOS run the **exact same Python source tree, tier policy rules, execution protocol, and Skill contract** from `hg199074jin/universal-agent-arena` (`scripts/arena/cascade/`).
- Platform-specific behaviors (executable lookup, POSIX `killpg` vs Win32 snapshot tree termination, Keychain vs environment credentials, device-scoped log paths, and per-host available model overrides) live in minimal adapters (`executors.py`, `opencode_worker.py`, `process.py`, `cli.py`) and local untracked config files.
- **Never commit** API keys, Gateway Keys, `~/.config/magpie/`, client audit data, `.cascade/` task state, or `config/cascade.local.json` to Git.

## 2. Installation (Idempotent)

### macOS (`zsh` / Apple Silicon or Intel)
```bash
chmod +x scripts/install_cascade_macos.sh
./scripts/install_cascade_macos.sh
```
- Reuses existing `python3`, `git`, `magpie`, `opencode`, and `zcode`.
- Creates `~/.config/arena-cascade/config.json` from `config/cascade.example.json` **only if absent** (safe to re-run).
- Stages the candidate skill symlink in `~/.agents/skills-candidates/adaptive-cascade-runner` without auto-enabling production until Round 3 passes independent review (`--enable-production` activates `~/.agents/skills/` and `~/.zcode/skills/` only after explicit approval).

### Windows (`PowerShell`)
```powershell
.\scripts\install_cascade_windows.ps1
```
- Equivalent idempotent setup using `%USERPROFILE%\.config\arena-cascade\config.json` and candidate junction under `%USERPROFILE%\.agents\skills-candidates\adaptive-cascade-runner`.

## 3. Local Config Overrides & Secure Credentials
Resolution order in `arena.py cascade run`:
1. `--config <path>`
2. `CASCADE_CONFIG` environment variable
3. `<repo_root>/config/cascade.local.json`
4. `~/.config/arena-cascade/config.json`

Credential resolution (`resolve_gateway_key`):
1. Explicit environment variable (`MAGPIE_CASCADE_KEY` or `--key-env`)
2. On macOS, if `keychain_service` is configured (e.g., `"arena-cascade-mac-key"`), reads from macOS Keychain via `security find-generic-password -a "$USER" -s <service> -w` without storing plaintext secrets in repo files or logs.

## 4. Device-Scoped Logging
- Each device writes sanitized summary records (zero secrets, zero prompts) to `~/.config/arena-cascade/logs/<device_id>/runs.jsonl`.
- Task-level `.cascade/ledger.jsonl` and `state.json` remain isolated inside each temporary/task workspace.

## 5. Cross-Device Shared-Quota Coordination Design (No New Daemons/DBs)
Because Magpie Sync (`dav.jianguoyun.com`) shares upstream provider accounts (WorkBuddy, Zhipu, StepFun, DuMate, OpenCode Go) across Windows and macOS:
1. **No double counting**: Both devices observe the same upstream quota pool; neither device may add its own local estimate on top of remote allowance as "extra capacity".
2. **Per-device Gateway Keys & isolated test groups**:
   - Windows uses `cascade-r2-test` and `cascade-c0`/`cascade-c1`.
   - macOS uses `cascade-r2-mac-test` and `cascade-mac-c0`/`cascade-mac-c1` (omitting `qwenwork/*` and disabled `doubao/*` not served on Mac).
   - Both keys enforce explicit concrete model IDs (`--models ...`, never outer `group/*`) and per-device daily token caps (`5,000,000` tokens/day, concurrency `2`) so a runaway run on one host cannot exhaust shared upstream quotas.
3. **Real-time pre-flight floor via `/v1/magpie/quotas`**:
   - Before every cascade attempt, `EscalationPolicy` polls local Magpie `/v1/magpie/quotas` (which reflects upstream remaining windows).
   - Conservative safety floors block automatic scheduling before shared windows run dry (e.g., `opencode-go` Month `< 15%`, `quota_remaining_pct <= 0`, stale unknown-cost caches, and hard expiry dates such as `tokenrhythm/xing4.1-preview >= 2026-12-15T00:00:00+08:00`).
4. **Sequential/low-concurrency discipline without extra services**:
   - Keeping `maxConcurrency=2` on each device's restricted Gateway Key and relying on Magpie's upstream quota probe + 429 cooldown (`limit-notices.json`) avoids introducing any new coordinator daemon or external database.
