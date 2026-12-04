# Phase C / V2.5 智能任务与专业工作流 — 文件级实施计划（rev1）

分支 `feat/arena-v3-program`。基线：Gate B-b PARTIAL（`322a97f`，455 OK）。依据 `docs/implementation/full-program/04-phase-c.md`（C01–C04 / C-T01–C-T12）。本阶段不新建 Runner、Magpie 网关、商业计费或可视化 DAG 大编辑器；全部策略复用同一 Core、事件、冻结与资格门禁。

## 0. 现状与目标

- 现状：`config.strategy` 仅 `race|review`（`config.py:191`）；runner 按 `manifest["strategy"]` 分派 review（1+1）与 race（`runner.py:1148-1152`）；`review_depth` Standard|Deep 是正交维度；`deep`/`export`/`apply` config 已存在；无统一 ExecutionPlan、无 usage 账本、无 task pack、无 /agents、/packs、/plans、/escalate。
- 目标：六个策略一个统一计划、一个核心执行；预算/用量真实记账（unknown≠0）；六个首批任务包可安全导入并冻结 hash；Web/CLI/Skill 同一计划解析。

## 1. 数据结构与接口 Schema（冻结于预审）

1. `schemas/execution-plan.schema.json`：ExecutionPlan 必备：`version, task_hash, input_hash, workspace_type, race_type, review_depth, strategy, nodes:[{node_id, role, task_ref, dependencies[], agent_ref, acceptance_ref, budget}], risk, permissions, limits, selection_reason, policy_hash`。`nodes` 至少 1；`dependencies` 引用存在的 node_id；无环由代码校验（C-T03）。
2. `schemas/task-pack.schema.json`：pack.yaml：`id, version, min_core_version, workspace_type, roles[], input_schema, output_schema, rubric, evidence_rules, assertions[], permissions, acceptance_refs[], license, hash`；包目录：`pack.yaml, task-template.md, worker-instructions.md, output-templates/{md,json}.md, fixtures/{typical,counter}/*.md`。
3. `schemas/usage-record.schema.json`：usage：`run_id, strategy, logical_stage_calls, api_requests, cli_invocations, turns, tokens, cost_estimate_usd(nullable), cost_actual_usd(nullable), duration_seconds, concurrency, note`；未知费用必须 null 并告警（C-T07）。
4. API（沿用 A 错误码）：
   - `GET /api/v1/agents`：能力/配置/观测/限制；私有敏感字段不透传（C-T11）
   - `GET/POST /api/v1/packs`：安全导入、版本冻结；POST body `{pack_bytes_base64}` 或 handle；非法/rubric/权限/恶意脚本 → 422/409（C-T08）
   - `POST /api/v1/plans`（mode=preview）：冻结 execution plan + policy hash（C-T01）
   - `POST /api/v1/runs` 新增 `plan_hash`（可选）：提供则复用该计划
   - `POST /api/v1/runs/{id}/escalate`：版本/预算/授权；越界 409（C-T05）

## 2. 文件级任务拆解

### C01 strategy/{planner,dag,gate} — 统一计划与六策略（RED: C-T01–04）
| 文件 | 职责 |
|---|---|
| `scripts/arena/strategy/__init__.py` + `planner.py` | 由 task+config 确定性生成 ExecutionPlan（同一输入 → 同一 policy_hash）；Quick=双选手预设、Deep=评审深度、strategy=六选一，三维度正交 |
| `scripts/arena/strategy/dag.py` | 依赖图校验：无环、依赖存在、并发上限、子任务边界；Team 不同子任务不排名；Hybrid 仅同基准子赛马 |
| `scripts/arena/strategy/gate.py` | 策略门禁：Direct（单执行+确定性验证）、Review 1+1、Race 独立、Debate（复用 Deep）、Team 分工集成、Hybrid 组合；缺必要复核不伪造 |
| `scripts/arena/manifest.py` | manifest 增 `execution_plan`（hash 引用 + 摘要）与 `escalations[]`（版本化） |
| `scripts/arena/runner.py` | 按 manifest.strategy 分派六策略（扩展 review/race 分支）；Team/Hybrid 节点调度复用 scheduler；失败传播/停止/无权限阻断 |
| `schemas/execution-plan.schema.json` | 冻结计划结构 |
| `tests/unit/strategy/test_*.py`、`tests/integration/test_strategy_flow.py` | C-T01–04 |

### C02 runtime/usage + 预算与动态升级（RED: C-T05–07）
| 文件 | 职责 |
|---|---|
| `scripts/arena/runtime/usage.py` | usage 记录（实际与估计分列；unknown 显式；订阅用量≠按次计费）；append-only JSONL |
| `scripts/arena/strategy/budget.py` | 策略级预算策略：逻辑调用/token/时长/并发/费用上限（config.strategy_budget）；越界拒绝；已冻结候选不被覆盖（C-T05） |
| `scripts/arena/strategy/escalation.py` | 升级判定：重大分歧/覆盖不足/确定性失败/不可验收触发；授权范围内自动追加，越界 409；升级原因/预算/模型组合差异冻结 |
| `scripts/arena/config.py` | 增 `strategy_budget: dict`（默认 {direct:{calls:2}, review:{calls:16}, race:{calls:8}, debate:{calls:12}, team:{calls:24}, hybrid:{calls:16}} + token/duration/concurrency 上限）与 `capability_probe: bool` |
| `scripts/arena/adapters/capability.py` | Agent 能力探测（可执行性/超时/输出 schema），探测失败显式降级不静默 fallback（C-T06） |
| `tests/unit/runtime/test_usage.py`、`tests/integration/test_escalation.py` | C-T05–07 |

### C03 task-packs（RED: C-T08–10）
| 文件 | 职责 |
|---|---|
| `scripts/arena/taskpacks/__init__.py` + `loader.py` | pack 目录扫描、hash 冻结、版本不可变（编辑→新版本）、导入安全（无任意脚本/Shell/network，默认白名单+来源验证+授权） |
| `scripts/arena/strategy/taskpacks.py` | pack → worker 指令/验收/rubric 注入；Oracle 独立不随提示词发 Worker；Tier2 严格隐藏仅授权 |
| `packs/`（仓库内） | 首批六包：企业资料问题识别、审计报告复核、合同风险、财务数据勾稽、代码需求实现、代码架构/安全评审；各含 typical+counter fixture、rubric、证据规则、输出模板；不硬编码未经核实法规或真实企业资料 |
| `schemas/task-pack.schema.json` | 冻结包结构 |
| `tests/unit/taskpacks/test_loader.py`、`tests/integration/test_task_pack_runs.py` | C-T08–10 |

### C04 Web/CLI/Skill 统一入口（RED: C-T11/12）
| 文件 | 职责 |
|---|---|
| `scripts/arena/web/app.py` | `GET /agents`、`GET/POST /packs`、`POST /plans`、`POST /runs` plan_hash、`POST /runs/{id}/escalate`；Web 任务模板/Agent 管理/策略预览/可观测费用（不虚构计量） |
| `scripts/arena.py` | CLI：`plan`（打印冻结计划）、`packs list/import`、`escalate`；Skill 与 Web 同一 plan 解析 |
| `tests/security/test_web_c_contracts.py`、`tests/integration/test_six_strategy_e2e.py` | C-T11/12 |

## 3. 依赖关系

C01（计划与策略门）→ C02（usage/budget/escalation 依赖计划节点）→ C03（pack 注入计划与 worker）→ C04（三个入口暴露全部）。C01 的 planner 先冻结 schema；C02 的 usage 记录独立于策略实现可并行；C03 的 loader 先于 pack 内容。

## 4. RED/GREEN 方案（先失败后实现）

- C-T01：同一任务 CLI 与 Web → 相同 plan_hash/policy_hash（除动态元数据）→ 断言相等
- C-T02：Direct/Review/Race/Debate 合法状态/角色/排名边界；缺必要复核 → 拒绝（不伪造）
- C-T03：Team 不同任务不排名；循环 DAG → 422；失败依赖 → 计划拒绝/停止传播
- C-T04：依赖满足/不满足 → 正确调度与集成验收；失败传播，无第二 Runner
- C-T05：重大分歧 → 按授权升级并记录原因；超预算 → 拒绝；已冻结候选不被覆盖
- C-T06：provider 失败/替补/不同模型/unknown usage → 显式变化与降级（不静默 fallback）
- C-T07：token/金额/时长/并发实际与估计分列；未知口径告警；无虚构收费
- C-T08：非法版本/rubric/权限/恶意脚本 → 拒绝或禁执行；hash 冻结
- C-T09：包升级 → 历史版本不变、可选择旧包、未知兼容版本明确阻断
- C-T10：六包 typical+counter → 规则/模板实际可执行；领域限制真实（合成资料）
- C-T11：Agent/模板/策略 UI 与 CLI 闭环；配置不泄密；成本未知可见
- C-T12：六策略真实或合成独立验收 + 企业类合成任务对比固定四选手；完整 A/B 回归无 P0/P1

## 5. 验收矩阵

| ID | 判定 |
|---|---|
| C-T01..C-T10 | 单元/集成 RED→GREEN + 针对性负例 |
| C-T11 | Web/CLI e2e（HTTP 实跑） |
| C-T12 | 六策略合成端到端；A/B 全量回归（P0/P1=0） |
| 回归 | 全量套件 ≥455 继续绿；Gate A/B-a/B-b 既有测试不回退 |

## 6. 风险与边界

- 真实模型授权：按 D30 在预算护栏内用本机既有 Agent/订阅/Magpie 路由做必要真实测试；不足如实 BLOCKED。
- Windows/渲染：沿用 Phase F 集中补验。
- 不建设新网关/收费基础设施；usage 记录是事实账本，不是计费系统。
- 六包内容为合成资料；不耦合外部审计仓库内部。
