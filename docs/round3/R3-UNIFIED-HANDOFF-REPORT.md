# Adaptive Model Cascade — 双平台统一第三轮技术交接与安全整改报告（R3-UNIFIED-HANDOFF-REPORT）

> **发布门禁状态**：**`PENDING`（等待独立评审与 Windows 端同 commit 复验，严禁宣称正式生产上线或启用自动级联）**  
> **统一开发分支**：`feat/adaptive-cascade-r3-unified`（基于 macOS Compat `59aaf7de7edaecc4b5965e5716a38e9403f36936` 建立，未覆盖 `feat/adaptive-cascade-r2` 与 `main`，未合并 `main`）。

---

## 一、分支协调决策与基线演进

1. **远端调查结论**：
   - 查询 `https://github.com/hg199074jin/universal-agent-arena` 全部远端分支、PR 与 Issue：截至本次整改（`2026-12-11`），Windows 端第三轮整改分支尚未在 GitHub 提交，远端仍为：
     - `main`：`ddd9177540ac3052880e0fbc95c3465dbbee5fd4`（`v3.0.0`，保持不动）
     - `feat/adaptive-cascade-r2`：`37e6085ce8d17f224278c4de38856bb718546cd4`（Windows R2 基准）
     - `feat/adaptive-cascade-macos-compat`：`59aaf7de7edaecc4b5965e5716a38e9403f36936`（macOS 兼容阶段分支）
2. **统一路线决定**：
   - 严格执行“禁止 Mac 与 Windows 分别维护两套控制器”原则：以 `59aaf7d` 为起点创建 **`feat/adaptive-cascade-r3-unified`**，完整保留 macOS 已验证改进，并统一落地第三轮全部安全整改与跨平台加固项。
   - **macOS 稳定运行路径迁移**：将运行时 Worktree 部署至本机内置系统盘 **`~/Projects/universal-agent-arena-cascade-r3`**（不再依赖外置卷 `/Volumes/ORICO` 挂载状态）。

---

## 二、已保留的 macOS 兼容能力与现有成果

| 保留项 | 实现位置 | 状态 |
|---|---|---|
| OpenCode 可执行文件自动定位（`resolve_opencode_bin` + worker fallback） | `scripts/arena/cascade/executors.py`、`scripts/arena/opencode_worker.py` | 完整保留 |
| Windows/POSIX 进程树控制（Win32 snapshot vs POSIX `start_new_session` + `killpg` + `SIGTERM` 清理） | `scripts/arena/process.py`、`scripts/arena/cascade/executors.py`、`scripts/arena/opencode_worker.py` | 完整保留 |
| 本地配置覆盖（`--config` / `CASCADE_CONFIG` / `config/cascade.local.json` / `~/.config/arena-cascade/config.json`） | `scripts/arena/cascade/cli.py`、`config/cascade.example.json` | 保留并安全加固 |
| macOS Keychain 凭据读取（`arena-cascade-mac-key`） | `scripts/arena/cascade/cli.py`（`resolve_gateway_key`） | 保留，并删除冗余明文 `mac-key.env` |
| 按设备独立记录运行日志（`~/.config/arena-cascade/logs/<device_id>/runs.jsonl`） | `scripts/arena/cascade/cli.py` | 保留并新增分单位消费与 token 字段 |
| 双平台幂等安装脚本 | `scripts/install_cascade_macos.sh`、`scripts/install_cascade_windows.ps1` | 保留并新增门禁与非覆盖保护 |
| 跨平台候选 Skill 与指南 | `docs/round2/zcode-candidate-skill/SKILL.md`、`docs/cross-platform-install.md` | 保留并升级内置盘优先级与 R3 约束 |
| 跨平台测试与既有真实 E2E 证据 | `tests/unit/test_cascade_cross_platform.py`、`docs/macos/evidence/` | 完整保留（未重复跑简单模型探针） |

---

## 三、第三轮统一安全整改与 Mac 专项加固清单

### 3.1 核心安全缺陷修复（对应独立评审第 1–6 项）

| # | 缺陷项 | 第三轮统一修复 | 代码位置 |
|---|---|---|---|
| 1 | `cost_per_call_units` 固定估算与异构计费单位混加 | `CascadeTask` 新增 `max_budget_by_unit` 与 `max_total_tokens`（默认 `200,000`）；`EscalationPolicy` 按 `provider_unit` 独立校验预算上限（`usd` 未授权默认 `0.0`），绝不混加 `credits`/`%`/`usd`；`CascadeRunResult` 与台账记录 `spent_by_unit`、`spent_tokens_total` 与 `cost_estimation_mode`（`real_usage` / `conservative_floor`）；多单位场景下兼容字段 `spent_budget` 置 `0.0` 不作虚假加总 | `models.py`、`policy.py`、`executors.py`、`controller.py` |
| 2 | `verifier.py` 的 `bool()` 转换与 `passed`/`status` 不一致导致的 False-PASS | 新增 `validate_verification_result()`：严格校验 `type(payload.get("passed")) is bool`（拒绝 `"false"`/`"0"`/`1`），强校验 `passed=False` 与 `status=PASS`、以及 `passed=True` 与非零退出码 / 非空 `remaining_work` / 非 `NONE` 失败类型的矛盾，统一判为 `VERIFIER_ERROR`；`EscalationPolicy.decide_after_attempt()` 与 `Controller` 同步双重校验 `passed is True and status == PASS and failure_type == NONE` | `verifier.py`、`policy.py`、`controller.py` |
| 3 | `os.environ.copy()` 无差别向子进程继承宿主敏感环境变量 | 新增白名单函数 `build_sanitized_subprocess_env()`（剥离 `OPENAI_*`、`GITHUB_*`、`AWS_*`、`*_KEY`/`*_TOKEN`/`*_SECRET`/`*_PASSWORD`）；`OpenCodeCascadeExecutor` 仅显式注入 `MAGPIE_CASCADE_KEY`、`PYTHONUTF8`、`PWD`；`ExternalCommandVerifier` 不继承 `MAGPIE_CASCADE_KEY` | `executors.py`、`verifier.py` |
| 4 | `sensitive_audit` 默认 `False` 导致未分类资料未默认阻断 | `CascadeTask` 改为**默认安全失败（Fail-Closed）**：`data_classification="unclassified"`、`sensitive_audit=True`、`max_tier="C1"`；必须显式声明 `data_classification` 为 `"public_synthetic"` 或 `"internal_non_sensitive"` 且 `sensitive_audit=False` 才放行非审计渠道；且 `EscalationPolicy` 将敏感/未分类门禁前置到 Tier/C3 门禁之前，防止终态被 `NEEDS_APPROVAL` 覆盖 | `models.py`、`policy.py`、`controller.py`、`cli.py` |
| 5 | 审批、预算与断点恢复完整性缺陷 | ① `ApprovalGrant` 支持按 `token`、`task_id`、`allowed_tiers`、`allowed_models`、`expires_at` 校验；当未配置 `valid_approval_tokens` 或 `approval_grants` 时对 `C2/C3/paid` 一律拒绝（任意非空字符串不再绕过）；② `CascadeStore.locked()` 使用 `PID:monotonic_ns` 锁所有权令牌并支持 POSIX 死锁恢复；③ `reconcile_state_and_ledger()` 重建 `spent_by_unit`、`spent_tokens_total`、`failed_models`、`failed_families`、`cand_idx` 与 `no_progress_cross_tier_streak`，并校验 `task_spec_hash` 防恢复篡改 | `models.py`、`policy.py`、`storage.py`、`controller.py` |
| 6 | 免费到期保护未证明覆盖全部生产调用路径 | 在 `policy.py` 抽离共享运行时守卫 `check_expiry_and_protected()`，补充 `aws-quick/smart` 与 `doubao/deepseek-v4-1-flash` 截止时间，并在 `OpenCodeCascadeExecutor.execute()` 与 `HttpTextExecutor.execute()` 入口强制调用（即使绕过 `CascadeController` 直接调用执行器也无法越过到期或受保护模型拦截） | `policy.py`、`executors.py` |

### 3.2 macOS 专项评审加固（对应第四节补充要求）

1. **内置硬盘稳定部署 + 外置卷离线检查**：工作区迁移至内置 SSD `~/Projects/universal-agent-arena-cascade-r3`；`install_cascade_macos.sh` 检测 `/Volumes/*` 并发出内置盘部署告警；`SKILL.md` 优先查找内置盘路径并检查 `/Volumes/ORICO` 挂载状态。
2. **消除冗余明文凭据**：已删除 `~/.config/arena-cascade/mac-key.env`，Mac 仅通过 macOS Keychain（`arena-cascade-mac-key`）向子进程内存注入受限 Key。
3. **非本项目 Skill 目录防覆盖**：`install_cascade_macos.sh` 与 `install_cascade_windows.ps1` 在创建软链接/联接前检查目标路径，若存在非本项目的实体目录、文件或外部软链接直接报错退出（不覆盖）。
4. **发布门禁硬锁定（禁止 `--enable-production` 绕过评审）**：新增 `config/release-gate.json`（`production_approved: false`, `independent_review_verdict: "PENDING"`）；双端安装脚本在 `--enable-production` / `-EnableProduction` 时强制校验证书式门禁（`production_approved == true`、`verdict == "GO"`、`approved_commit == HEAD`、Git 工作区干净），否则报错阻断。
5. **配置加载 Fail-Closed 与防篡改**：显式 `--config` 或 `CASCADE_CONFIG` 缺失/非法直接报错退出（绝不静默回退）；校验配置 Schema；拒绝位于 `workspace_dir` 内部或 POSIX `0o022`（组/其他可写）的配置文件；并将配置文件加入 `ExternalCommandVerifier.protected_paths`，一旦被执行 Agent 篡改即触发 `ISOLATION_ERROR`。
6. **区分 Gateway Key 粗粒度兜底与实时成本控制**：Gateway Key 的 `5,000,000` tokens/天仅作粗粒度兜底，真实任务级防护由 `max_total_tokens`（默认 `200,000`）与 `max_budget_by_unit` 执行。

---

## 四、Magpie Sync 实测范围与共享额度治理

经核查 `~/.config/magpie/sync-state.json` 与 `sync-server.magpie-backup`：
- **Magpie Sync 同步范围**：通过坚果云 WebDAV（`dav.jianguoyun.com`，`autoEvery: 60`）同步 `providers`（含 `providers.json` 中全部模型与路由分组）、`settings`、`agents`、`profiles` 与 `library`（历史已发生过一次本地/远端 `providers` 冲突告警）。`magpie backup` 默认亦包含 `keys`（`caller-keys.json`），仅 `--no-keys` 时排除。
- **双端保守共享治理策略（不新增中央服务/数据库）**：
  1. **设备级隔离**：Windows 使用 `cascade-r2-test` 与 `cascade-c0`/`cascade-c1`；macOS 使用 `cascade-r2-mac-test`（`e16f64f5f039befb92410a9a`）与 `cascade-mac-c0`/`cascade-mac-c1`/`cascade-mac-text-free`，互不覆盖对方分组。
  2. **禁止双端重复计算共享配额**：WorkBuddy、Zhipu、StepFun、DuMate、OpenCode Go 为同一批上游账号，按上游账号窗口统计，不作本地累加幻觉。
  3. **未知/过期配额严格 fail-closed**：`EscalationPolicy(..., strict_quota_verification=True)` 在快照过期（`>1800s`）或网关不可达时，自动阻断带 `free_until`、`unknown`/`paid`、`opencode-go`、`dumate` 渠道。
  4. **C2/C3 默认关闭**：`max_tier` 默认 `"C1"`，且未配置有效 `ApprovalGrant` 时对 C2/C3 一律拒绝。

---

## 五、本轮新增与验证证据

| 验证项目 | 命令 / 范围 | 结果 |
|---|---|---|
| Cascade 全量单测（R2 + 跨平台 + R3 安全） | `PYTHONPATH=scripts PYTHONUTF8=1 python3 -m unittest tests/unit/test_cascade_controller.py tests/unit/test_cascade_cross_platform.py tests/unit/test_cascade_r3_security.py -v` | **24 tests in 0.468s · OK** |
| 全仓库回归测试 | `PYTHONPATH=scripts PYTHONUTF8=1 python3 -m unittest discover -s tests -p "test_*.py"` | **153 tests in 35.515s · OK (skipped=1)** |
| 发布门禁拦截实测 | `./scripts/install_cascade_macos.sh --enable-production` | **PASS（按预期被 `release-gate.json` 阻断退出）** |
| 非本项目 Skill 目录保护实测 | 在临时 `HOME` 预置自定义目录后运行 `./scripts/install_cascade_macos.sh` | **PASS（拒绝覆盖并保留原文件）** |
| 幂等安装与测试复跑 | 连续执行 `./scripts/install_cascade_macos.sh` 两次（指向 SSD 路径） | **PASS（候选软链接指向 `~/Projects/universal-agent-arena-cascade-r3/docs/round2/zcode-candidate-skill`，不触发生产目录）** |

---

## 六、Windows 端与独立评审待办（未解决事项）

1. **`[待 Windows 端执行]` 基于同一固定提交拉取并复验**：
   - Windows 端切换至 `feat/adaptive-cascade-r3-unified`（本次推送的固定 commit），跑通 `.\scripts\install_cascade_windows.ps1` 与全量 `tests/` 回归（验证 Win32 `.cmd` 参数、NTFS 锁、PowerShell 安装脚手架与 R3 安全单测）。
2. **`[待实测]` ZCode 无头/桌面端主 Agent 开销实测**：
   - 双端均已确认 `zcode 0.18.x -p` 缺少 `--model` 参数，需在交互式桌面会话下实测自然语言触发与主 Agent token 开销。
3. **`[渠道阻塞]` 外部渠道状态**：
   - DuMate 用户级 429 限流、OpenCode Go 月窗 `<15%`（`2026-12-16T12:28:42+08:00` 重置）、`tokenrhythm/xing4.1-preview` 免费期截止 `2026-12-15T00:00:00+08:00`。
4. **`[发布前提]` 独立评审 GO 签发**：
   - 仅当独立评审对 `feat/adaptive-cascade-r3-unified` 同一固定 commit 签发 `GO`，并按评审结果更新 `config/release-gate.json` 后，方可启用生产级联与正式 Skill。
