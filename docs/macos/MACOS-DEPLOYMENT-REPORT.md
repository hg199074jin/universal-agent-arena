# Adaptive Model Cascade — macOS 跨平台兼容部署与验收报告（MACOS-DEPLOYMENT-REPORT）

> **部署状态声明**：**仅交付隔离兼容性测试部署，严禁宣称正式生产上线。**  
> 经核实远端 GitHub 仓库 `hg199074jin/universal-agent-arena`，截至本报告完成时（`2026-12-11`），第三轮整改版本尚未提交；最新远端分支仍为第二轮 `feat/adaptive-cascade-r2`（`37e6085ce8d17f224278c4de38856bb718546cd4`）。因此本机严格执行第二轮基线下的隔离兼容验证：**未切换生产默认路由、未启用生产自动级联、未在 ZCode 生产目录激活 Cascade Skill、未向任何受保护模型或未批准渠道发送真实审计客户资料。**

---

## 一、实际部署版本与提交信息

| 项目 | 实际值 |
|---|---|
| GitHub 上游仓库 | `https://github.com/hg199074jin/universal-agent-arena` |
| 主工作区仓库（保持原样） | `/Volumes/ORICO/Projects/universal-agent-arena`（`main @ ddd9177540ac3052880e0fbc95c3465dbbee5fd4`，`v3.0.0`） |
| 远端 R2 基准分支 / Commit | `feat/adaptive-cascade-r2` @ `37e6085ce8d17f224278c4de38856bb718546cd4` |
| macOS 隔离 Worktree 路径 | `/Volumes/ORICO/Projects/universal-agent-arena-cascade` |
| macOS 跨平台修复提交分支 | `feat/adaptive-cascade-macos-compat`（独立分支，供统一评审，未覆盖 `feat/adaptive-cascade-r2` 与 `main`） |
| 候选 Skill 暂存路径 | `~/.agents/skills-candidates/adaptive-cascade-runner`（软链接至 worktree `docs/round2/zcode-candidate-skill`） |

---

## 二、本机环境与已安装/复用组件清单

| 组件 | 实际版本 / 状态 | 本机路径 / 备注 |
|---|---|---|
| macOS 系统与架构 | `macOS 26.6.2`（Build `25G83`）/ `arm64`（Apple Silicon） | — |
| Homebrew | `7.0.20-16-g2cc5a68` | `/opt/homebrew/bin/brew`（复用） |
| Python | `3.12.14` | `~/.local/bin/python3`（复用） |
| Git / GitHub CLI | `git 2.56.1` / `gh 2.105.0` | `/opt/homebrew/bin/git`、`/opt/homebrew/bin/gh`（复用） |
| Magpie | `0.1.6215`（服务中，Gateway `http://127.0.0.1:3425`） | `~/.local/bin/magpie`、配置 `~/.config/magpie/`（复用） |
| ZCode | CLI `0.18.0`（`zcode --version` 输出 `4.0.0`）+ Desktop `/Applications/ZCode.app` | `~/.local/bin/zcode`、配置 `~/.zcode/`（复用） |
| OpenCode | `v2.4.4` | `~/.opencode/bin/opencode`、配置 `~/.config/opencode/opencode.jsonc`（复用） |
| Universal Agent Arena | 已有仓库（`main @ ddd9177`）+ 新增独立 Git Worktree | `/Volumes/ORICO/Projects/universal-agent-arena` + `universal-agent-arena-cascade`（复用） |
| 现有记忆与 Hooks | OpenViking `1.0.4`（`~/.zcode/hooks.json`、`~/.zcode/mcp.json`、`~/.openviking/`）、Hindsight（`~/.hindsight/`）、`magpie-context` 守护进程 | 全程零改动、零重装（复用） |
| 新增本地配置目录 | `~/.config/arena-cascade/`（`config.json`、`mac-key.env` `0600`、设备独立日志 `logs/<device_id>/runs.jsonl`、备份 `backups/20261211-pre-deploy/`） | 未入库 Git |
| macOS Keychain 凭据 | `arena-cascade-mac-key` | 仅存储 Mac 受限 Gateway Key（不入库、不打印明文） |

---

## 三、发现的 macOS 跨平台兼容性问题与最小修复

所有修复均以平台适配器与最小改动合入同一套共享源码（未复制独立 Mac 控制器）：

1. **POSIX 进程组未新建会话导致超时子树强杀风险（`scripts/arena/cascade/executors.py`）**：
   - **问题**：`OpenCodeCascadeExecutor.execute()` 在调用 `subprocess.Popen` 时未传入 `start_new_session=(os.name != "nt")`，且超时调用 `terminate_process_group(proc.pid, grace_seconds=3.0)` 时未传 `reap=proc.poll`。在 macOS POSIX 下，子进程与父进程同属一个进程组，`os.killpg(proc.pid, ...)` 可能失败或遗留僵尸/孤儿进程 `opencode serve`。
   - **修复**：新增 `start_new_session=(os.name != "nt")` 使子进程成为独立 POSIX 进程组长（`pgid == pid`），并传入 `reap=proc.poll`。
2. **OpenCode 子进程收到 `SIGTERM` 时可能遗留后台 `opencode serve`（`scripts/arena/opencode_worker.py`）**：
   - **问题**：`opencode_worker.py` 在 `finally` 中关闭 `opencode serve`，但 POSIX 下 `terminate_process_group` 发送 `SIGTERM` 若未安装信号处理器，进程直接终止而不执行 `finally` 清理。
   - **修复**：在 `os.name != "nt"` 时注册 `SIGTERM` 处理器，先终止 `opencode serve` 再以 `143` 退出；同步补充 POSIX 下 `opencode` 非 PATH 标准路径探测。
3. **OpenCode 可执行文件非交互 Shell PATH 查找回退（`scripts/arena/cascade/executors.py`）**：
   - **问题**：在 macOS 最小环境变量或无 `~/.opencode/bin` PATH 场景下，`shutil.which("opencode")` 可能返回 `None`。
   - **修复**：新增 `resolve_opencode_bin()`，在 `shutil.which` 未命中时依次探测 `~/.opencode/bin/opencode`、`/opt/homebrew/bin/opencode`、`/usr/local/bin/opencode`、`~/.local/bin/opencode`。
4. **锁文件权限、APFS/NTFS 原子落盘刷盘与统一编码（`scripts/arena/cascade/storage.py`、`scripts/arena/cascade/verifier.py`）**：
   - **修复**：`CascadeStore.locked()` 使用 `0o600` 创建锁文件；`_atomic_write_json()` 与 `idempotent_write_once()` 在 `os.replace()` 前执行 `flush()` + `os.fsync()`，且 `idempotent_write_once()` 使用纳秒级唯一临时文件名；`ExternalCommandVerifier` 显式注入 `PYTHONUTF8=1` 与 `encoding="utf-8", errors="replace"`。
5. **本地配置覆盖、macOS Keychain 凭据读取与设备独立日志（`scripts/arena/cascade/cli.py`、`scripts/arena.py`、`config/cascade.example.json`）**：
   - **修复**：新增 `--config`（并依次回退 `CASCADE_CONFIG`、`config/cascade.local.json`、`~/.config/arena-cascade/config.json`），支持按主机覆盖 `tiers`、`gateway_url`、`device_id`、`log_dir`、`keychain_service`；支持从 macOS Keychain（`security find-generic-password`）安全读取 Key；将脱敏执行摘要按设备写入 `~/.config/arena-cascade/logs/<device_id>/runs.jsonl`。
6. **ZCode 候选 Skill 跨平台去硬编码（`docs/round2/zcode-candidate-skill/SKILL.md`）**：
   - **问题**：原 R2 候选 Skill 硬编码 `E:\Zcode\universal-agent-arena-cascade\scripts` 与 PowerShell 语法。
   - **修复**：改为可移植 `ARENA_CASCADE_ROOT` 定位、同时提供 macOS `zsh`/Keychain 与 Windows `PowerShell` 调用规范，并明确由宿主 Agent 自动生成临时 `spec.json` 与外部验收脚本，用户无需手写命令行。

---

## 四、Magpie 与本机配置调整清单

1. **备份与基线留痕**：
   - 在 `~/.config/arena-cascade/backups/20261211-pre-deploy/` 备份 `~/.config/magpie/{providers.json,caller-keys.json,settings.json,applied.json}` 及 `baseline-snapshot.json`（含 `/v1/models` 分组与核心配置文件 SHA-256）。
2. **Mac 专用并行测试分组（不修改 Windows 现有分组及生产默认路由）**：
   - `cascade-mac-c0`：`workbuddy/deepseek-v4.1-flash`, `zhipu/glm-5.3-flash`（`routing=order`, `stays=turn`）
   - `cascade-mac-c1`：`zhipu/glm-5.3-flash:max`, `workbuddy/deepseek-v4.1-flash:max`（`routing=order`, `stays=turn`）
   - `cascade-mac-text-free`：`workbuddy/hy4flash`, `workbuddy/deepseek-v4.1-flash`, `zhipu/glm-5.3-flash`（`routing=order`, `stays=turn`）
   - *说明*：以上 3 组经 `magpie group` 校验零 `not served` 警告、零受保护模型泄漏；原有 `deepseek-pool`、`free-first`、`c0-worker`、`c1-executor`、`cascade-c0`、`cascade-c1` 及 `cascade-r2-test` 保持原样。
3. **Mac 独立受限 Gateway Key**：
   - 名称：`cascade-r2-mac-test`（ID：`e16f64f5f039befb92410a9a`）
   - 限额：`5,000,000` tokens/天，最大并发 `2`
   - 授权模型（仅绑定明确具体模型 ID，不依赖外层分组白名单）：
     `workbuddy/deepseek-v4.1-flash`、`workbuddy/deepseek-v4.1-flash:max`、`zhipu/glm-5.3-flash`、`zhipu/glm-5.3-flash:max`、`workbuddy/hy4flash`、`tokenrhythm/xing4.1-preview`
   - 凭据保存：macOS Keychain 服务 `arena-cascade-mac-key` + 本地 `~/.config/arena-cascade/mac-key.env`（`chmod 600`），均在 Git 仓库之外。
4. **可重复安装脚本与模板**：
   - 新增 `config/cascade.example.json`、`scripts/install_cascade_macos.sh`、`scripts/install_cascade_windows.ps1`、`docs/cross-platform-install.md`。
   - 连续执行两次 `./scripts/install_cascade_macos.sh` 验证幂等性：第 2 次保留已有 `~/.config/arena-cascade/config.json`，不重复建组、不修改生产 Skill 目录。

---

## 五、macOS 16 项验收结果与原始证据索引

> 原始脱敏证据文件：  
> - `docs/macos/evidence/macos_e2e_acceptance.json`  
> - `docs/macos/evidence/macos_channel_and_rollback.json`  
> - 全部实网测试均使用合成夹具；全流程 `usage.jsonl` 审计确认 **`stepfun`、`stepfun-cn`、`yundu`、`aihubmix`、`grok`、`aws-quick` 上游 HTTP 200 调用数为 `0` 次**。

| # | 验收项 | 结果 | 关键实测证据与指标 |
|---|---|---|---|
| 1 | 原有 Arena 功能基线测试 | **PASS** | 主仓库 `tests/unit`：`145 tests in 4.009s · OK (skipped=1)`；Cascade worktree 全量 `tests/`（含新增跨平台单测）：`144 tests in 35.348s · OK (skipped=1)` |
| 2 | Cascade 核心与跨平台单元测试 | **PASS** | `test_cascade_controller.py`（9 项）+ `test_cascade_cross_platform.py`（6 项）共 `15 tests in 0.356s · OK` |
| 3 | CLI 启动与 Keychain 实测 | **PASS** | `arena.py cascade --help` 正常；unset `MAGPIE_CASCADE_KEY` 后通过 `--config ~/.config/arena-cascade/config.json` 从 Keychain 自动取密执行 `macos-cli-smoke`，返回 `PASS`（`C0 workbuddy/deepseek-v4.1-flash`, `16,059ms`） |
| 4 | Magpie 免费模型实际调用 | **PASS** | 实网探针 HTTP 200：`workbuddy/deepseek-v4.1-flash`（17 tok）、`workbuddy/hy4flash`（74 tok）、`tokenrhythm/xing4.1-preview`（28 tok，免费期有效）、`zhipu/glm-5.3-flash`（33 tok） |
| 5 | 多文件读取、修改与确定性验收 | **PASS** | 合成凭证清洗任务（`vouchers_a.csv` + `vouchers_b.csv` + `rules.md` → `cleaned_ledger.csv` + `reconciliation_summary.json`）独立外部脚本校验通过 |
| 6 | C0 成功后立即停止 | **PASS** | 验收 #5 结果：`status=PASS`, `final_tier=C0`, `attempts_count=1`, `26,353ms`, `usage.jsonl` 中 Zhipu C1 调用 = `0` |
| 7 | 模拟 C0 失败后的 C1 升级 | **PASS** | 离线单测 `test_01_quality_fail_skips_same_family_without_verified_effort` 覆盖 C0 失败跳过同族未验证模型并升级 C1 通过 |
| 8 | 真实低成本 C0→C1 成果交接 | **PASS** | C0（`workbuddy/deepseek-v4.1-flash`, `12,929ms`）写入 `part1_totals.json` 触发 `PARTIAL` → 升级 C1（`zhipu/glm-5.3-flash:max`, `30,157ms`）完成 `part2_exceptions.json` 并通过，`part1_totals.json` SHA-256 前后完全一致（`62e3d769...`） |
| 9 | macOS 进程终止与中断恢复 | **PASS** | 实测 `per_request_timeout_s=0.8` 触发 `terminate_process_group`，`ps` 核验目标工作区存活 `opencode` 进程 = `0`；随后 `--resume` 恢复并最终 `PASS`（另单测验证父+孙进程组强杀） |
| 10 | 并发状态锁与幂等写入 | **PASS** | `test_03_multiprocess_lock_permissions_and_idempotency`（4 个独立子进程并发写台账与 `idempotent_write_once`）通过，锁文件权限实测为 `0o600` |
| 11 | 敏感数据默认阻断 | **PASS（注记）** | `sensitive_audit=True` 实测 `attempts_count=0`, `usage_delta_count=0`（零调用拦截）；因 `allowed_tiers` 含 `C2/C3`，终态返回 `NEEDS_APPROVAL`（与 Windows R2 一致，详见第八节限制说明） |
| 12 | 未授权 C2/C3 模型调用阻断 | **PASS** | 策略层 `max_tier=C1` 对 C2/C3 返回 `NEEDS_APPROVAL`（0 尝试）；网关 Key 实测 `stepfun/step-5`、`yundu/gpt-6.2-sol`、`aihubmix/coding-glm-5.4`、`zhipu/glm-5.4` 全部返回 HTTP `403`（`provider=""` 零上游调用），`grok/grok-4.7` 返回 `404` |
| 13 | 免费期到期控制 | **PASS** | 单测 `test_06` 与 `test_04` 验证 `tokenrhythm/xing4.1-preview` 在 `2026-12-11` 允许、在 `2026-12-15T00:00:00+08:00` 被直接与嵌套展开同时阻断 |
| 14 | ZCode 自然语言触发实测 | **受限记录** | 隔离运行 `zcode --cwd <tmp> -p ...`（`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 隔离，未改生产配置），返回 `returncode=1`、`Error: Select a model before sending a message`（与 Windows R2 `zcode 0.18.4` 无头 `-p` 缺少 `--model` 参数完全一致） |
| 15 | 原有赛马、Magpie 与记忆系统不受影响 | **PASS** | `zcode/hooks.json`、`zcode/mcp.json`、`zcode/AGENTS.md`、`opencode.jsonc` SHA-256 100% 一致；`magpie ls`、`deepseek-pool`、`free-first` 及主 Arena 仓库 `main` 分支完整未动（注：`~/.zcode/v2/config.json` 在 Magpie 添加测试分组时由 Magpie 自动同步刷新模型列表，属正常联动） |
| 16 | 回滚验证 | **PASS** | 新增 `cascade-mac-rollback-probe` 确认进入 `/v1/models` 后执行 `magpie group rm` 移除，`/v1/models` 分组列表 100% 精准还原（`exact_match_after_rm=True`） |

---

## 六、ZCode 使用方法（当前隔离态 vs 未来启用态）

1. **当前阶段（第三轮未通过独立评审前）**：
   - 候选 Skill 仅存放在 `~/.agents/skills-candidates/adaptive-cascade-runner/SKILL.md`，**未软链接至 `~/.agents/skills/` 或 `~/.zcode/skills/`**，因此不会在日常生产会话自动触发。
   - 如需在桌面端或脚本中进行隔离人工测试，可显式引用 `~/.agents/skills-candidates/adaptive-cascade-runner/SKILL.md` 的流程，由测试者/Agent 在临时目录生成 `spec.json` 并执行：
     ```bash
     PYTHONUTF8=1 python3 /Volumes/ORICO/Projects/universal-agent-arena-cascade/scripts/arena.py \
       cascade run --spec /path/to/spec.json \
       --config ~/.config/arena-cascade/config.json
     ```
     （`cli.py` 将自动从 macOS Keychain `arena-cascade-mac-key` 读取受限 Gateway Key，无需在命令行或文件写入密钥。）
2. **未来第三轮独立评审通过后**：
   - 运行 `./scripts/install_cascade_macos.sh --enable-production` 将软链接启用至 `~/.agents/skills/` 与 `~/.zcode/skills/`，随后在 ZCode 中直接用自然语言描述具备确定性验收条件的任务即可，无需用户手写 `spec.json` 或 Python 命令。

---

## 七、macOS 与 Windows 部署环境差异对比

| 维度 | Windows（R2 基准） | macOS（本机实测） |
|---|---|---|
| 可用模型渠道 | `workbuddy`、`zhipu`、`qwenwork`（部分）、`tokenrhythm` | `workbuddy`、`zhipu`、`tokenrhythm` 可用；**无 `qwenwork` provider**、`doubao` 关闭；本地 `~/.config/arena-cascade/config.json` 已剔除 `qwenwork/*` |
| Magpie Sync 共享账号风险 | 坚果云 WebDAV（`dav.jianguoyun.com`）与 Mac 共享上游账号 | 与 Windows 共享 WorkBuddy、Zhipu、StepFun、DuMate、OpenCode Go；**严禁双端重复计算剩余额度**，Mac 使用独立 `cascade-r2-mac-test` Key 与 `cascade-mac-*` 分组防止覆盖 Windows 配置 |
| OpenCode 可执行与参数转义 | `opencode.cmd`（Win32 需 `.cascade_task.md` 规避换行截断） | 原生 Mach-O 二进制 `~/.opencode/bin/opencode`；复用 `.cascade_task.md` 方案统一兼容 |
| 进程树强杀机制 | Win32 `CreateToolhelp32Snapshot` + `TerminateProcess` | POSIX `start_new_session=True` + `os.killpg(SIGTERM -> SIGKILL)` + `opencode_worker.py` `SIGTERM` 清理 |
| 凭据保存方式 | 环境变量 / 本地受限 `.env` | macOS Keychain（`security find-generic-password -s arena-cascade-mac-key`）为主，`.env` (`0600`) 备选 |
| 文件锁竞争特征 | NTFS 删除延迟引发 `PermissionError(13)` | APFS POSIX `O_CREAT \| O_EXCL` + `0o600` 权限 + `fsync` 原子替换 |

---

## 八、当前限制与遗留风险

1. **`[生产未启用]` 第三轮独立评审尚未完成**：当前仅为隔离兼容性验证部署，不得切换默认路由或启用生产自动级联。
2. **`[渠道阻塞]` DuMate 仍受用户级 429 限流**：`limit-notices.json` 记录 `dumate` 账户返回 `user_rate_limit_exceeded`，未纳入 `cascade-mac-c0`。
3. **`[配额窗口]` OpenCode Go 月窗低于 15% 安全线**：当前月窗已用 `86%`（剩余 `14%`），按策略暂停自动调度，待 `2026-12-16T12:28:42+08:00` 重置后重估。
4. **`[免费期截止]` `tokenrhythm/xing4.1-preview`**：免费期截止至 `2026-12-15T00:00:00+08:00`，已由 `EscalationPolicy` 在时间边界自动拦截。
5. **`[无头 CLI 限制]` `zcode 0.18.0 -p` 缺少 `--model` 参数**：隔离无头调用报 `Error: Select a model before sending a message`，需在交互式 TUI / ZCode Desktop 或由第三轮补充隔离测试方案后观测主 Agent 开销。
6. **`[R2 策略顺序注记]` `sensitive_audit=True` 且 `allowed_tiers` 包含 `C2/C3` 时**：`EscalationPolicy.check_candidate_eligibility` 先检查 `tier_above_max`/`C3` 再检查 `sensitive_audit`，导致 C0/C1 均被 `BLOCKED` 后终态被 C2/C3 的 `NEEDS_APPROVAL` 覆盖（实际尝试次数与调用次数仍严格为 `0`）。建议在第三轮统一评审时在 `policy.py` 中将 `sensitive_audit` 门禁提前至 Tier 门禁之前。

---

## 九、已验证回滚方法

如需彻底撤销本机 macOS 测试部署并恢复至部署前状态：

```bash
# 1. 删除 Mac 隔离 Magpie 测试分组与 Gateway Key
magpie group rm cascade-mac-c0
magpie group rm cascade-mac-c1
magpie group rm cascade-mac-text-free
magpie gateway-key remove e16f64f5f039befb92410a9a

# 2. 删除 macOS Keychain 凭据、本地配置与候选 Skill 软链接
security delete-generic-password -a "$USER" -s "arena-cascade-mac-key"
rm -f ~/.agents/skills-candidates/adaptive-cascade-runner
rm -rf ~/.config/arena-cascade/config.json ~/.config/arena-cascade/mac-key.env ~/.config/arena-cascade/logs

# 3. 移除独立 Git Worktree（不影响主 Arena 仓库与记忆系统）
git -C /Volumes/ORICO/Projects/universal-agent-arena worktree remove /Volumes/ORICO/Projects/universal-agent-arena-cascade
git -C /Volumes/ORICO/Projects/universal-agent-arena branch -D feat/adaptive-cascade-macos-compat

# 4. 如需还原 Magpie 配置文件，可从本地备份恢复：
# cp ~/.config/arena-cascade/backups/20261211-pre-deploy/{providers.json,caller-keys.json,settings.json,applied.json} ~/.config/magpie/
```
