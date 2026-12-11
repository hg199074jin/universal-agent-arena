# Adaptive Model Cascade V1.0 — 第二轮工程实施报告（ROUND2-REPORT）

> **评审建议结论**：**READY FOR INDEPENDENT CODE REVIEW**（本轮全部 P0/P1 交付与验收项已按指令落地验证；**严守边界——未切换默认生产路由、未合并 `main`、未发布正式版本、未向任何未批准模型发送真实客户资料或调用付费主力模型**）。  
> **隔离分支**：`feat/adaptive-cascade-r2`（基于本地 Windows 验证通过的 `main @ c745f70`，与远端 `origin/main @ ddd9177` 差异详见第五节）。

---

## 一、执行摘要、遗留风险与明确边界

### 1.1 本轮核心成果
1. **完成全部 8 项 P0 数据口径纠偏**（`docs/round2/evidence/r2_baseline_audit.json`）。
2. **完成 Magpie 生产止血与并行测试分组建设**：移出 `c1-executor` 中的 `stepfun/step-5` 与 `opencode-go/subq-savant-1.4-free`，切断 `free-first` 到 `c3-strategic` 的自动泄漏，隔离 `c0-worker`，并并行新建 `cascade-c0`、`cascade-c1`、`text-free`、`cascade-experimental`，`deepseek-pool` 与 OpenViking 保持原样。
3. **验证真实回滚路径并补齐限制**：实测证实 `magpie restore` 仅恢复 Providers/Settings 而**不删除备份后新增的分组**；据此配套确定性组级回滚机制，并实测验证“新增组删除 + 既有组修改还原”。
4. **实测 Gateway Key 硬边界并发现关键旁路漏洞**：证实 `magpie gateway-key --models` 对直接禁调模型/分组与 `--tokens` 预算上限均严格生效，但**仅校验外层分组 ID、不递归校验嵌套内层成员**；已在 Cascade Controller 策略层补齐“递归展开 + 过期/未知费用/敏感渠道/C3 人工审批硬门禁”。
5. **实现可运行 Cascade Controller（复用 Arena）并解决 3 个 Windows 真实工程缺陷**：实现 `scripts/arena/cascade/` 与 `arena cascade run` CLI 入口，修复 OpenCode `.cmd` 多行参数截断、Windows NTFS 删除延迟锁竞争、以及 `taskkill.exe` WMI 超时挂起；全量回归 **`138 tests in 16.807s · OK (skipped=3)`**。
6. **完成多模型端到端实验（A / B1 / B2 / C / D）及 18 项 B 组 vs C 组 P1 配对筛选**：
   - `Exp A`、`Exp B2 (Natural)`、`Exp C (多模块代码修复+隐藏回归)` 均由 `workbuddy/deepseek-v4.1-flash`（C0）1 次通过独立验收；
   - `Exp B1 [FAULT_INJECTION]` 真实演示 `C0 PARTIAL -> HandoffPacket -> C1 (zhipu/glm-5.3-flash:max)` 跨级继承并保持 `part1_totals.json` SHA-256 完全不变；
   - `Exp D` 验证真实子进程超强终止后 `--resume` 恢复及 `sensitive_audit=True` 零调用阻断；
   - P1 18 项配对筛选中，**B 组（直连 C1）18/18 合格交付（`33.3s` 中位 / 耗智谱 136 次请求，5h 窗 56%→51%）**，**C 组（Cascade）18/18 由 C0 独立合格交付（`20.9s` 中位 / 耗 WorkBuddy 28.69 credits，0 次 C1 调用，False-PASS 均为 `0%`）**。

### 1.2 诚实风险与当前阻塞（`[当前阻塞]` / `[待验证假设]`）
- **`[当前阻塞]` DuMate 仍处于用户级 429 限流**：`15:53+08:00` 冷却期后复测仍连续返回 HTTP 429（被 Magpie 延迟冷却至 `16:00+08:00`），继续保留在暂停清单，未纳入 `c0-worker` / `cascade-c0`。
- **`[当前阻塞]` ZCode 独立无头 CLI（`zcode -p` 0.18.4）缺少 `--model` 覆写参数**：在不改动用户生产设置与会话数据库的前提下，通过隔离环境变量 `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` + `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 两次测试 `zcode -p`，均返回 `Error: Select a model before sending a message`（见 `docs/round2/evidence/r2_zcode_integration.json`）。因此 ZCode 与 Cascade 的衔接当前已通过 `arena.py cascade run` CLI 实测验证，而无头 `zcode -p` 主 Agent 真实 Token 开销占比仍待交互式/Desktop 会话下补测。
- **`[当前阻塞]` OpenCode Go 与 `subq-savant-1.4-free`**：当前月窗仅剩 `14%`（`<15%` 门禁阈值），且未知 `subq-savant-1.4-free` 精确小额配额归属，按规则暂停自动调度，**待 `2026-12-16T12:28:42+08:00` 月窗重置后单次对照实测确认**。
- **`[已实测验证]` `qwenwork/deepseek-flash:max` 推理档增幅有限**：在 `max_tokens=8192` 下 `:low`（215 reasoning tokens）vs `:max`（253 reasoning tokens，仅 `+17.7%`），远弱于 `zhipu/glm-5.3-flash:max`（124→494，`4.0x`）与 `workbuddy/deepseek-v4.1-flash`（`:none` 0 → `:max` 389），仅作 C1 末位备选。
- **`[待验证假设]` 自然长尾复杂任务上的 C0→C1 升级率与长期收益**：本轮 P1 18 项合成夹具难度下 `workbuddy/deepseek-v4.1-flash` 在 C0 即取得 `18/18` 通过，尚未完整暴露超大型真实工程下的自然升级率与 `C1→C2` 收益曲线（本次筛选仅作初步可行性验证，**不构成直接全面切流生产的充分依据**）。

---

## 二、P0 第一轮数据口径全面纠偏（核验自原始配置与流水）

| 纠偏项 | 第一轮误读 / 歧义 | 第二轮核实原始证据（精确口径） |
|---|---|---|
| **1. QwenWork 占比口径** | 将“71%”混写为调用量占比 | `usage.jsonl` + `magpie usage 7d` 核实：`2301/3593`（R1基线）与 `2307/3622`（当前7d、`63.69%`）及原始流水 `2307/3686`（`62.59%`）均为**调用量占比**；**71.06%**（`10,035,233 / 14,122,609` in+out tokens）实为**Token 占比**。 |
| **2. StepFun `73.58` 口径与重置** | 未区分百分比、credits 绝对值与现金余额 | 官方 `Token Plan Plus Annual` Credits 窗：**已用百分比 `73.576%`（`1,177,217,110 / 1,600,000,000 credits`）**，剩 `26.424%`；月度重置时间 **`2026-12-29T03:19:10+08:00`**；套餐至 **`2027-11-29T03:18:59+08:00`**；现金余额单独为 **`$0.00`**。 |
| **3. WorkBuddy `200M` 估算 vs 官方** | 混提免费额度与积分 | **官方窗口**：`Credits 0/500`（`2026-12-31T15:59:59Z` 重置）、`Extra credits 16.07/2355`（含 `283.93` credits 将于 `2026-12-14T06:19:19Z` = `14:19:19+08:00` 过期）、`Total 16.07/2855`（余 `99.44%`）。**Magpie 估算窗口**：`deepseek-v4.1-flash tokens (est.): 645 / ~200M`（`2026-12-12T07:22:04Z` 重置），已明确区分标签且记录各自 `readAt`（同时修正 `quotas.json` 内残留的 Dec-7 旧缓存）。 |
| **4. QwenWork 与 Xing 精确到期日与时区** | 缺精确时刻与时区边界 | `qwenwork` 官方 `until = 2027-01-07T23:47:43Z`（即 **`2027-01-08 07:47:43 +08:00`**）；`tokenrhythm/xing4.1-preview` 无上游额度 API，供应商公告免费日 `2026-12-15`（精确时刻 `[未知]`），系统执行**保守硬拦截边界 `2026-12-15T00:00:00+08:00`**。 |
| **5. 冒烟耗时 `607ms` vs `968ms`** | 文档与新生成 JSON 耗时数字未绑定运行号 | **Run #1**（初始 PoC 运行，写入 R1 `04-proof-of-concept.md`）= **`607ms`**（71 tok）；**Run #2**（最终复核覆盖写入 `poc_test_results.json`，`executed_at=2026-12-11T15:25:49.321223`，`attempt_id=live-smoke-c0-att-001`）= **`968ms`**（71 tok）。 |
| **6. OpenCode Go 月窗 `86%` 归因错误** | 隐含将 86% 月消耗归因于 SubQ 少量调用 | `usage.jsonl` 累计 532 条 OpenCode Go 记录（`2026-11-25` 起）实际主体为 **`deepseek-v4.1-flash`（450 次 / 3.94M in+out tokens）**、`hungerg-free`（17 次 / 350K tokens）与 `text-embedding-3-small`（42 次）；`subq-savant-1.4-free` 总计仅 **4–5 次**，故撤销不当归因。 |
| **7. SubQ Free 是否耗共享额度** | R1 直接断定占用 | 对比 `quota-history.json` 与流水时间戳：12-07 11:50–12:00 及 12-11 15:22 `subq` 调用前后 `Month/7d` 整数百分比均未跳变（12-07 `21% -> 21%`，12-11 `14% -> 14%`），但期间存在 26 次 `deepseek-v4.1-flash` 且接口仅暴露整数百分比；结论更新为 **`[待 2026-12-16 月窗重置后单次大请求对照实测确认]`**。 |
| **8. 统一权威口径与单位隔离** | 各指标混用估算/官方及跨币种估算 | 在 `r2_baseline_audit.json` 与所有台账中强制拆分 `official` / `estimated` / `unknown`、保留 `readAt`、严禁把积分/credits/tokens/USD 直接混加，**额度未知（如 `tokenrhythm/hy4`、`deepseek-v4.1-flash-1017`）一律阻止按零成本/无限额度自动调用**。 |

---

## 三、Magpie 分组止血结果、Effort 实测与权限硬门禁

### 3.1 最终路由组变更与递归防泄漏核验（详情见 `docs/round2/config/magpie-groups-diff.json`）
- **零循环与零漏斗验证**：递归展开所有 15 个可见组（`cycles_detected = False`），`c0-worker`、`c1-executor`、`tad-main`、`free-first`、`cascade-c0`、`cascade-c1`、`text-free` **受保护模型（`stepfun` / `yundu` / `aihubmix`）泄漏计数均为 `0`**；`deepseek-pool` 与 OpenViking（`v0.5.8`，`http://127.0.0.1:1933/health` 返回 200 healthy）**原样保留未动**。
- **既有生产组最小止血变更**：
  - `group/c1-executor`：移除 `stepfun/step-5`、`opencode-go/subq-savant-1.4-free` 与 `group/deepseek-pool`，调整为 `zhipu/glm-5.3-flash:max -> workbuddy/deepseek-v4.1-flash:max -> qwenwork/deepseek-flash:max`（同时消除 `tad-main -> c1-executor -> stepfun` 间接泄漏）。
  - `group/c0-worker`：移除 `group/deepseek-pool`（避免拉入停用的豆包、限流 DuMate 与低月窗 OpenCode Go），设为 `tokenrhythm/xing4.1-preview -> workbuddy/deepseek-v4.1-flash -> zhipu/glm-5.3-flash -> qwenwork/deepseek-flash`。
  - `group/free-first`：删除成员 `group/c3-strategic` 及意图规则 5（消除日常意图分类自动跳入 `stepfun/step-5` / `glm-5.4` 的通道）。
- **新增并行隔离测试组**：
  - `group/cascade-c0`：`tokenrhythm/xing4.1-preview -> workbuddy/deepseek-v4.1-flash -> zhipu/glm-5.3-flash -> qwenwork/deepseek-flash`
  - `group/cascade-c1`：`zhipu/glm-5.3-flash:max -> workbuddy/deepseek-v4.1-flash:max -> qwenwork/deepseek-flash:max`
  - `group/text-free`：`workbuddy/hy4flash -> workbuddy/deepseek-v4.1-flash -> zhipu/glm-5.3-flash`（纯文本无工具）
  - `group/cascade-experimental`：`opencode-go/subq-savant-1.4-free`（待月窗重置后复测）

### 3.2 上游真实 Effort（`:low` vs `:max`）与 DuMate 复测结论
| 候选模型 | 低档指标 | `:max` 指标 | 实测结论（`r2_effort_probe_results.json`） |
|---|---|---|---|
| `zhipu/glm-5.3-flash` | `:low` → `reasoning=124 tok` (`4,358ms`) | `:max` → `reasoning=494 tok` (`9,320ms`) | **`PASS`（推理 token +370 / 4.0x，真实生效）**，作为 C1 主力 |
| `workbuddy/deepseek-v4.1-flash` | `:none` → `0 rt`；`:low` → `239 rt` | `:max` → `304–389 rt`（`+150 rt` vs `:low`） | **`PASS`（开关及梯度均真实生效）**，作为 C1 次选 |
| `qwenwork/deepseek-flash` | `:low` → `215 rt` (`2,898ms`) | `:max` → `253 rt` (`3,020ms`) | **差异较弱（仅 +38 rt / +17.7%）**，仅列 C1 末位兜底 |
| `dumate/deepseek-v41-flash` | — | `15:53+08:00` 复测 | **FAIL（仍报 HTTP 429 `user_rate_limit_exceeded`）**，维持暂停 |

### 3.3 Magpie Gateway Key 五维硬边界实测矩阵（`r2_gateway_key_verification.json`）
使用测试 Key（`id=9a18096a078241a684032504`，白名单限定 C0/C1 免费与包内组）及临时 10m 金丝雀（免费模型 `workbuddy/hy4flash`）实测：
1. **直连禁止模型**（`stepfun/step-5`、`zhipu/glm-5.4` [同智谱账号]、`yundu/gpt-6.2-sol`、`aihubmix/coding-glm-5.4`）：全部在 5–30ms 内被 Magpie **HTTP 403 硬拦截，0 次上游请求**（仅记入 `provider=""` 拒绝审计行）。
2. **禁止路由组**（`group/c3-strategic`、`group/experimental`）：全部被 **HTTP 403 硬拦截，0 次上游请求**。
3. **嵌套分组内层成员穿透（关键漏洞实测）**：给临时 Key 授权 `group/cascade-canary-outer -> group/cascade-canary-inner -> workbuddy/hy4flash`（`hy4flash` 未进 Key 白名单）时，直连 `workbuddy/hy4flash` 被 403 拒绝，但调用 `group/cascade-canary-outer` 时 **Magpie 放行并返回 200 执行了 `workbuddy/hy4flash`**。  
   - **架构补救**：在 Cascade `EscalationPolicy`（`scripts/arena/cascade/policy.py`）中强制先执行 `expand_group_members()` 递归展开，**对任何直接或嵌套内层包含未授权/过期/未知计费/受保护模型的分组，在发往网关前硬拦截（`NEEDS_APPROVAL` / `BLOCKED`）**。
4. **短期 `--tokens 30` 预算阻断**：第 1 次 55 tokens 后，第 2 次请求立即被 **HTTP 429 `insufficient_quota` 硬阻断**。

---

## 四、Cascade 实现、回归测试与真实 E2E 实验证据

### 4.1 仓库、分支与源码清单
- **Arena Git 状态与基础选择说明**：本地 `E:\Zcode\universal-agent-arena` 停留在 `c745f70`（含 Windows 进程树与 `.cmd` 修复），而远端 `origin/main`（`ddd9177`，领先 193 提交）经实测在 Windows 上存在 **57 项既有单测失败/错误**（`10 failures, 47 errors`）。因此第二轮严格保留 `main` 原样不动，新建隔离工作树与分支 **`feat/adaptive-cascade-r2`** 从 Windows 全绿基线 `c745f70` 拉起，避免盲目覆盖本地修复。
- **核心代码目录**（`scripts/arena/cascade/` + `scripts/arena.py` + `tests/unit/test_cascade_controller.py`）：
  - `models.py`：9 类强类型 `FailureType`（`MODEL_ERROR`, `RATE_LIMIT`, `QUALITY_FAIL`, `VERIFIER_ERROR`, `FIXTURE_ERROR`, `ISOLATION_ERROR`, `BLOCKED`, `BUDGET_EXCEEDED`, `NEEDS_APPROVAL`）、6+2 状态 `CascadeStatus`、三段式 `HandoffPacket`（`verified_artifacts` / `unverified_artifacts` / `remaining_work`）与 15+ 字段 `AttemptRecord`。
  - `policy.py`：递归展开分组、直接与嵌套过期拦截、过期快照/未知价格保守拦截、OpenCode Go `<15%` 阻断、`C3` 返回 `NEEDS_APPROVAL`、能力失败优先换模型家族或已验证 `:max` 档、统一重试与无进展熔断。
  - `storage.py`：Windows NTFS delete-pending 并发锁重试、原子 `state.json` + 追加式 `ledger.jsonl`、`reconcile_state_and_ledger()` 状态-台账不一致修复及篡改哈希检查、`idempotent_write_once()`。
  - `verifier.py`：独立外部不可变验收器（前/后 SHA-256 校验防篡改，端到端复验后方判 `PASS`）。
  - `executors.py`：复用 `opencode_worker.py` 与 `process.py`，通过工作区 `.cascade_task.md` + 单行元字符安全 `argv` 规避 Windows `opencode.cmd` 换行截断缺陷、增加启动瞬间 `private server failed to start` 1 次重试、解析 OpenCode `tool_use` 与 `step_finish` 真实 token/工具流。
  - `scripts/arena/process.py`：将 `_windows_terminate_tree` 升级为 Win32 `Toolhelp32Snapshot` + `TerminateProcess` 进程树清理（消除宿主 `taskkill.exe` WMI 15 秒超时挂起问题）。
- **全量回归结果**（最终修改后执行 `python -m unittest discover -s tests -t .`）：**`Ran 138 tests in 16.807s · OK (skipped=3)`**（原有 129 项 0 退步 + Cascade 9 项全过）。

### 4.2 真实多模型端到端实验结果（`docs/round2/evidence/r2_e2e_experiments.json` + 单测）
| 实验 | 性质 | 实测链路与状态 | 关键指标 / 证据点 |
|---|---|---|---|
| **Exp A** | `[自然运行]` | `workbuddy/deepseek-v4.1-flash`（C0）→ **`PASS`**（1 次尝试） | `tool_calls=9`，改写 2 文件，`5,427 in + 1,058 out (+121,728 cached)`，`0.02 credits`，`18,831ms` |
| **Exp B1** | **`[FAULT_INJECTION]`** | C0 完成 `part1` 后注入 `part2` 残缺故障 → `PARTIAL` → 升 **C1 `zhipu/glm-5.3-flash:max`** → **`PASS`**（2 次尝试） | C0 `tool_calls=7`，C1 读取 `HandoffPacket` 后仅修改 `part2_exceptions.json`（`tool_calls=9`），**`part1_totals.json` SHA-256 完全一致（`part1_preserved_identical_sha=True`）** |
| **Exp B2** | `[自然尝试]` | 5 文件跨表/汇率/截止日/冲销复杂对账，无故障注入 → C0 **`PASS`**（1 次尝试） | `tool_calls=10`，生成 `nov_summary.json` 与 `exception_report.md`，`35,976ms` |
| **Exp C** | `[自然尝试]` | 3 模块 `billing/{parser,calculator,exporter}.py` 4 处缺陷 + 外部隐藏测试 → C0 **`PASS`**（1 次尝试） | `tool_calls=21`，全量隐藏测试与可见回归均一次通过，`52,861ms` |
| **Exp D** | `[故障/安全恢复]` | 实网 OpenCode 子进程 0.8s 强制终止 → `--resume` **`PASS`**；`sensitive_audit=True` → 零调用拦截；单测覆盖 429 同级切换、并发写锁、崩溃台账重构、防篡改 `ISOLATION_ERROR`、直接/嵌套过期阻断、未授权 C3 `NEEDS_APPROVAL` 零调用 | 全 Round 2 期间 `usage.jsonl` 审计确认：**`stepfun` / `yundu` / `aihubmix` / `grok` / `tokenrhythm/hy4` 上游调用均为 `0` 次**（`zhipu/glm-5.4` 仅 5 次 403 本地拦截） |
| **CLI / ZCode** | 集成验证 | `arena.py cascade run --spec` 实网 **`PASS`**（C0, `11,959ms`）；ZCode 候选工作流已暂存 OpenViking `_候选skill/adaptive-cascade-runner` | `zcode 0.18.4 -p` 独立无头调用受无 `--model` 参数阻塞（如实记录，待桌面端启用复测） |

---

## 五、P1 初步收益对照筛选（B 组直连 C1 vs C 组 Cascade，18 项配对）

> 口径说明：本节为 6 类任务 × 3 难度共 18 项合成夹具的初步配对筛选（`r2_benchmark_b_vs_c_18.json`）；首轮运行中 `excel_L2`/`excel_L3` 曾因 OpenCode 本地私服启动竞态报 `0 token` 失败，补齐启动重试后使用 `--resume --retry-infra-zero` 完成重跑，36 次独立隔离运行均启用外部隐藏检查。**跨平台额度严格按供应商原生单位分列，不做虚假货币加和或以 B 组零高级模型调用量为分母的“高级模型降幅”。**

| 指标 | Arm B（直连 C1 `zhipu/glm-5.3-flash:max`） | Arm C（Adaptive Cascade `C0 -> C1`） |
|---|---|---|
| **最终合格交付率（系统通过 ∧ 隐藏验收通过）** | **`18 / 18 (100.0%)`** | **`18 / 18 (100.0%)`** |
| **审计/代码缺陷发现率（audit + fix + dev 共 9 题）** | **`9 / 9 (100.0%)`** | **`9 / 9 (100.0%)`** |
| **False-PASS 率**（系统判过但隐藏不通过 / 系统判过） | **`0 / 18 (0.0%)`** | **`0 / 18 (0.0%)`** |
| **C0 独立完成比例 / 升级率** | N/A（直连 C1） | **`18 / 18 (100.0%)` C0 独立完成** / `0%` 升级 C1 |
| **端到端耗时（中位数 / P95）** | `33,336 ms` / `75,399 ms` | **`20,891.5 ms`（快 37.3%）** / **`51,903 ms`（快 31.2%）** |
| **上级返工比例（rework_ratio）** | `0.0` | **`0.0`** |
| **分渠道原生消耗（严格独立列示）** | 智谱 `GLM-5.3-Flash:max`：**136 次**，`357,879 in + 32,205 out + 2,088,000 cache_read`；5h 窗 **`56.0% → 51.0%`**（另伴随早先背景 3 次 WorkBuddy 调用） | WorkBuddy `DeepSeek-V4.1-Flash`：**161 次**，`247,030 in + 26,190 out + 2,810,496 cache_read`，消耗 **`28.69 credits`**（公式月额+Extra池内）；**智谱 C1 消耗为 `0` 次** |
| **主 Agent + 执行 Agent 总消耗** | OpenCode CLI 直接编排，无额外高阶主 Agent 开销 | 本地零 Token Python 控制器 + OpenCode CLI 执行，无主 Agent 编排税（ZCode 无头叠加开销待交互模式实测） |

---

## 六、回滚验证记录与脱敏证据索引

### 6.1 回滚实测摘要（`r2_rollback_verification.json` & `rollback_magpie_groups.py`）
1. `magpie backup --no-keys --no-library --no-usage` 已生成隔离外部备份（`54,212` 字节，未提交 Git）；
2. 添加探针组 `cascade-rollback-probe` 确认进入 `/v1/models` 后执行 `magpie restore` → 证实 **`magpie restore` 仅恢复 Providers/Settings，不删除新增分组**；再执行 `magpie group rm cascade-rollback-probe`，网关 `/v1/models` 立即精准回到备份前（18 组精确匹配）；
3. 针对既有组/测试组成员修改，运行 `rollback_magpie_groups.py --verify-temp-mutation`（删减 `cascade-c0` 成员 → 回滚恢复），确认 `exact_rollback_match = True` 且网关实时生效。

### 6.2 交付与证据文件索引（分支 `feat/adaptive-cascade-r2`）
- 报告：`docs/round2/ROUND2-REPORT.md`
- 候选 Skill（待复核）：`docs/round2/zcode-candidate-skill/SKILL.md`（同步暂存 `viking://user/default/resources/_候选skill/adaptive-cascade-runner/SKILL.md`）
- Cascade 源码：`scripts/arena/cascade/{__init__,models,policy,storage,verifier,executors,controller,cli,run_e2e_r2,benchmark_r2}.py`、`scripts/arena.py`、`scripts/arena/process.py`
- 单测与回归：`tests/unit/test_cascade_controller.py`（9 项）+ Arena 原有 129 项
- 脱敏配置差异与证据：
  - `docs/round2/config/magpie-groups-diff.json`
  - `docs/round2/evidence/{r2_baseline_audit,r2_rollback_verification,r2_effort_probe_results,r2_dumate_probe,r2_gateway_key_verification,r2_e2e_experiments,r2_zcode_integration,r2_benchmark_b_vs_c_18}.json`
- 下一阶段建议：请独立代码评审基于 `feat/adaptive-cascade-r2` 审查：① 递归权限门禁与 Windows 进程树/锁补丁；② 通过桌面端 ZCode 会话补充实际混合工作流的自然升级率与 `zcode` 主 Agent 真实配额观察；③ 在获明确预算授权且 `2026-12-16` OpenCode Go 月窗重置后，再决定是否推进老组退场与三臂基准验证。
