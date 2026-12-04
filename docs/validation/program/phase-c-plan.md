# Phase C / V2.5 智能任务与专业工作流 — 文件级实施计划（rev2，评审 APPROVE_WITH_FIXES 已落实）

分支 `feat/arena-v3-program`。基线：Gate B-b PARTIAL（`322a97f`，455 OK）。依据 `docs/implementation/full-program/04-phase-c.md`（C01–C04 / C-T01–C-T12）。不新建 Runner、Magpie 网关、商业计费或可视化 DAG 大编辑器；全部策略复用同一 Core、事件、冻结与资格门禁。rev1 → rev2：落实评审 10 项（关键 5 / 重要 3 / 轻微 2）。

## 0. 现状与目标

- 现状：`config.strategy` 仅 `race|review`（`config.py:191`）；runner 按 `manifest["strategy"]` 分派（`runner.py:1148-1204`）；`review_depth` Standard|Deep 正交；无统一 ExecutionPlan、无 usage 账本、无 task pack、无 /agents、/packs、/plans、/escalate。
- 目标：六策略一个统一计划、一个核心执行；预算/用量真实记账（unknown≠0）；六个首批任务包可安全导入并冻结 hash；Web/CLI/Skill 同一计划解析。

## 1. 数据结构与接口 Schema（冻结于预审）

### 1.1 ExecutionPlan（`schemas/execution-plan.schema.json`）
必备：`version, task_hash, input_hash, workspace_type, race_type, review_depth, strategy, nodes:[{node_id, role, task_ref, dependencies[], agent_ref, acceptance_ref, budget, baseline_group(nullable)}], risk, permissions, limits, selection_reason, policy_hash, plan_hash, pack_ref(nullable)`。
- `nodes` ≥1；`dependencies` 引用存在的 node_id；无环由 `dag.py` 校验。
- `baseline_group`：Hybrid 排名边界——仅同 `(task_ref, baseline_group)` 且 ≥2 有效候选可比；跨基准比较由 `gate.py` 拒绝（C-T03）。
- **`plan_hash` = sha256(canonical_json(version, task_hash, input_hash, workspace_type, race_type, review_depth, strategy, nodes, risk, permissions, limits, selection_reason, policy_hash, pack_ref))**。
- **`policy_hash` = sha256(canonical_json(workspace_type, race_type, review_depth, strategy, permissions, limits, risk, strategy_budget, pack_ref))**。
- **`task_hash` = sha256(utf8(task_text))`（仅内容，绝不含路径/task_handle）；`input_hash` = Document: `workspaces.document_manifest(input_path)` 的规范化哈希 / Build: git HEAD+tree 哈希（绝不含 input_handle/绝对路径）**。
- **明确排除瞬态/传输字段**：`create_key, session_id, request_id, run_id, created_at, input_handle, config_ref, expected_version, config_source.path`、绝对本地路径。
- CLI（`arena plan`/`arena start`）、Skill（调 `arena plan`）、Web（`POST /api/v1/plans`、`POST /api/v1/runs`）**全部调用同一** `strategy.planner.build_execution_plan(...)`。
- `POST /api/v1/plans`（mode=preview）持久化到内容寻址 `<root>/plans/<plan_hash>.json`（0600）；`POST /api/v1/runs` 的 `plan_hash`：缺失→404 `PLAN_NOT_FOUND`；内容不匹配→409 `PLAN_MISMATCH`。

### 1.2 Task Pack（`schemas/task-pack.schema.json`）
pack.yaml：`id, version, min_core_version, workspace_type, roles[], input_schema, output_schema, rubric, evidence_rules, assertions[], permissions, acceptance_refs[], license, hash`；目录：`pack.yaml, task-template.md, worker-instructions.md, output-templates/{report.md,result.json}, fixtures/{typical,counter}/*.md, golden-cases/（预留）, oracle/`（独立，不随提示词发 Worker；严格隐藏仅 Tier2 授权）。
- **纯标准库解析 pack.yaml**（D11/D16，无 PyYAML）：JSON 子集 YAML 1.2（`json.loads` 接受 `.yaml`），或严格最小子集解析器——显式拒绝 tag `!!`、anchor `&`、alias `*`、多文档流。
- **两类 pack 存储分离**：内置包 `<repo>/packs/<pack_id>/<version>/`（只读）；运行时导入包 `<root>/packs/<pack_id>/<version>/`（0700/0600），Web/CLI 导入绝不改动 git worktree。
- **`POST /api/v1/packs` 导入契约**：wire 格式 = `{pack_bytes_base64, source_ref, authorization_ref}`（或 handle）；字节包为 JSON 文件映射或 ZIP，受 `MAX_BODY_BYTES=1MiB`（`web/app.py:29`）约束；拒绝 zip-slip/`..`/symlink/绝对路径/可执行扩展名（`.sh/.py/.js/.exe/.ps1`）/shell-network 指令（`assertions[]` 白名单+来源验证+授权；外部包必须 source_ref+authorization_ref+白名单）。`handles.py:44` kind 增 `pack`。
- **`min_core_version`**：对 `version.py:3`（`__version__="1.5.0"`）做 semver 比较；不可解析/未知版本 fail-closed。六内置包统一 `"1.5.0"`。
- **`pack_hash` = sha256(canonical sorted (rel_path, file_sha256) 全体文件，排除自引用 `hash` 字段)**；历史版本不可变（编辑→新版本）；旧包可选择；未知兼容版本明确阻断（C-T09）。

### 1.3 Usage（`schemas/usage-record.schema.json`）
`run_id, strategy, scope, attempt_id, logical_stage_calls, api_requests, cli_invocations, turns_actual, turns_estimated, tokens_actual, tokens_estimated, tokens_status(actual|estimated|unknown), cost_actual_usd(nullable), cost_estimate_usd(nullable), cost_status(actual|estimated|unknown), billing_mode(subscription|api_metered|local_cli|unknown), duration_seconds, concurrency, controllability(hard_pre_call|observed_post_call), warnings[], note`。
- 未知费用必须 null + `warnings[]` 告警；**unknown 绝不当 0**（C-T07）。与 `adapters/http_api.py:161-173` 的 real/estimated/unknown 口径一致。

### 1.4 API（沿用 A 错误码；`api-contract.md` 增 Phase C 节）
- `GET /api/v1/agents`：安全 allowlist 能力/配置/观测/限制——绝不透传原始 env、凭据 env 值、命令秘密参数、配置别名外的私有主机路径（C-T11）。
- `GET/POST /api/v1/packs`：列表/安全导入/版本冻结（C-T08）。
- `POST /api/v1/plans`（preview 冻结计划+policy hash）（C-T01）。
- `POST /api/v1/runs` 增 `plan_hash`（见 §1.1 校验）。
- `POST /api/v1/runs/{id}/escalate`：版本/预算/授权；越界 409（C-T05）。

### 1.5 事件与幂等（`runtime/events.py` REQUIRES_IDEMPOTENCY 增）
- Run 流（`runs/<run_id>/events.jsonl`）：`PLAN_FROZEN`(`plan:<run_id>:<plan_hash>`)、`ESCALATION_APPROVED|ESCALATION_REJECTED|RUN_ESCALATED`(`escalate:<run_id>:v<N>:<reason_hash>`)、`USAGE_RECORDED`(`usage:<run_id>:<scope>:<attempt_id>`)、`STRATEGY_BUDGET_REACHED`(`budget:<run_id>:<strategy>:<metric>:<cap>`)、`CAPABILITY_DEGRADED|WORKER_SUBSTITUTED`(`degrade:<run_id>:<target>:<seq>`)。
- 跨 run 流：`packs/events.jsonl`（events.py envelope v1）：`PACK_IMPORTED`(`pack-import:<pack_id>:<version>:<pack_hash>`)——pack 导入发生在 run 之外，不能写入 run 的 events.jsonl。
- **升级不与状态机反向跳变**：`state.py:29-44` 无 `JUDGING→RUNNING` 等回边；升级仅写 `runs/<id>/escalations/v<N>/`（版本化记录）+ `manifest["escalations"]`，冻结候选快照与 RESULT_FROZEN 事件不动；VERDICT_FROZEN 或终态后升级 → 409 STATE_CONFLICT。

## 2. 文件级任务拆解

### C01 strategy/{planner,dag,gate} — 统一计划与六策略（RED: C-T01–04）
| 文件 | 职责 |
|---|---|
| `scripts/arena/strategy/{__init__,planner,dag,gate}.py` | 确定性生成 ExecutionPlan（同一内容输入 → 同一 plan_hash/policy_hash，§1.1 口径）；规则式策略建议 + 可选有界模型辅助（默认离线安全）+ 用户覆盖写入 `selection_reason`；dag 校验无环/依赖存在/并发上限/子任务边界；gate 六策略门禁 |
| `scripts/arena/manifest.py` | `create_run()` 内干净初始化 `strategy/execution_plan(摘要+plan_hash+policy_hash)/escalations:[]`；`public_status()` 匿名视图绝不泄漏 worker 身份/私有路径/配置秘密 |
| `scripts/arena/runner.py` | 三阶段分派（见 §3 修正 3）；扩展 review/race 分支至六策略 |
| `scripts/arena/results.py` | `determine_quorum` 策略感知（§3 修正 3） |
| `scripts/arena/judge_packet.py` | freeze 门对 debate 执行 R11a/R11b；非法排名/未复核冻结拒绝 |
| `scripts/arena/config.py` + `schemas/config.schema.json` | strategy 六值；`strategy_budget`/`capability_probe` 属性入 schema |
| `schemas/execution-plan.schema.json` | 冻结计划（含 plan_hash/baseline_group） |
| `tests/unit/strategy/*`、`tests/integration/test_strategy_flow.py` | C-T01–04（含 Skill） |

### C02 runtime/usage + 预算与动态升级（RED: C-T05–07）
| 文件 | 职责 |
|---|---|
| `scripts/arena/runtime/usage.py` | usage 记录（实际/估计分列、unknown 显式）；append-only JSONL |
| `scripts/arena/strategy/budget.py` | 策略级预算（config.strategy_budget）；**组合/委托 review/budget.py BudgetLedger**（单一预约/结算权威；向 run_deep_review 传共享账本或子预算切片，禁止 deep.py:73 无协调第二账本）；tokens/turns 是观测事实（上限约束后续阶段，不声称 CLI 内硬控）；严格 max_budget_usd 时 unknown 费用告警并 fail-closed |
| `scripts/arena/strategy/escalation.py` | 升级判定（重大分歧/覆盖不足/确定性失败/不可验收）；授权内自动追加、越界 409；原因/预算/模型组合差异冻结；替补 worker 替换、`substitute_not_equivalent: true`、`model_combination_diff` 显式记录（C-T06） |
| `scripts/arena/adapters/capability.py` | 能力探测（可执行性/超时/输出 schema）；探测失败显式降级不静默 fallback（C-T06） |
| `tests/unit/runtime/test_usage.py`、`tests/integration/test_escalation.py` | C-T05–07 |

### C03 task-packs（RED: C-T08–10）
| 文件 | 职责 |
|---|---|
| `scripts/arena/taskpacks/{__init__,loader}.py` | §1.2 全部：扫描/hash 冻结/版本不可变/导入安全；`golden-cases/` 预留 + `oracle/` 隔离（不入 worker 工作区/提示词，专用泄漏负例断言） |
| `scripts/arena/strategy/taskpacks.py` | pack → worker 指令/验收/rubric 注入；Oracle 独立不随提示词发 Worker；Tier2 严格隐藏仅授权 |
| `packs/<pack_id>/<version>/`（仓库内六包） | 企业资料问题识别、审计报告复核、合同风险、财务数据勾稽、代码需求实现、代码架构/安全评审；typical+counter fixture、rubric、证据规则、输出模板；合成资料，不硬编码未经核实法规 |
| `schemas/task-pack.schema.json` | 冻结包结构 |
| `tests/unit/taskpacks/test_loader.py`、`tests/integration/test_task_pack_runs.py` | C-T08–10 |

### C04 Web/CLI/Skill 统一入口（RED: C-T11/12）
| 文件 | 职责 |
|---|---|
| `scripts/arena/web/app.py` | `GET /agents`（allowlist 重脱敏）、`GET/POST /packs`、`POST /plans`、`POST /runs` plan_hash、`POST /runs/{id}/escalate`；费用未知可见不虚构计量 |
| `scripts/arena/web/static/{index.html,app.js,style.css}` | 策略选择器、任务包/模板选择器、Agent 能力/配置视图（无秘密）、计划预览、用量/成本未知面板；纯无构建前端（D11） |
| `scripts/arena.py` | CLI：`plan`、`packs list/import`、`escalate`；Skill 与 Web 同一 plan 解析 |
| `skills/universal-agent-arena/SKILL.md` | 更新过时"Deep mode 未实现"表述；接入 plan/--strategy/--pack/packs/escalate |
| `docs/validation/program/api-contract.md` | 冻结 Phase C 端点/状态码/CSRF-Origin-session/错误码 |
| `docs/validation/phase-c/` | Phase C 证据报告 + fixture 版本清单（04-phase-c.md:41） |
| `tests/security/test_web_c_contracts.py`、`tests/integration/test_six_strategy_e2e.py` | C-T11/12 |

## 3. 六策略 × review_depth × quick 兼容矩阵（冻结）

| strategy | review_depth | quick | 行为 |
|---|---|---|---|
| direct | 仅 Standard（Deep 拒：ConfigError/422） | 拒（双选手预设与单执行冲突） | 单执行+确定性验证；quorum 1/1→READY_FOR_VERIFICATION（非降级）；ranking 禁止 |
| review | Standard|Deep | 拒 | 1+1；R11a/R11b 保留 |
| race | Standard（Deep 拒，与既有 B-b 测试一致） | 允许（双选手预设） | 独立多选手 |
| debate | Deep（复用 run_review+run_deep_review+仲裁+R11b 冻结哈希绑定） | 拒 | Deep 语义 |
| team | Standard|Deep 皆可 | 按节点数 | 不同子任务不排名（ranking_allowed=False 无条件）；集成验收前置 |
| hybrid | Standard|Deep 皆可 | 按节点数 | 仅同 (task_ref, baseline_group) ≥2 有效候选排名；跨基准拒绝 |

**全部现存硬编码站点必须改**：`config.py:177-178,191-192`、`schemas/config.schema.json:139-145`、`runner.py:82-83,149-150,1148-1204`、`judge_packet.py:165-186`、`review/evidence.py:22-24`、`web/app.py:142-148`。既有测试（test_contract_schemas、test_web_deep_review、test_evidence）不回退。

**三阶段分派**（runner.py 非仅 1148-1152）：
1. Setup（`start_run`）：direct 备 1 worker；team/hybrid 按节点备 task_ref/指令与非冲突节点工作区；race/review/debate 沿用 `workers/<worker_id>`。
2. Execution（`run_existing`）：DAG 计划（team/hybrid）经既有 `Scheduler(max_concurrency)` 按拓扑波次执行（无第二 Runner），冻结上游输出传依赖节点；上游失败 → 下游 BLOCKED/SKIPPED_DEPENDENCY_FAILED（C-T04）。
3. Quorum/Review/Freeze：`determine_quorum` 策略感知——direct 1/1→READY_FOR_VERIFICATION、ranking_allowed=False；team ranking_allowed=False 无条件 + 集成验收前置；hybrid 仅同基准组 ≥2 有效候选可排名。

## 4. RED/GREEN（含 Skill 与负例）

- C-T01：同一任务 **CLI/Skill/Web** → 相同 plan_hash/policy_hash（§1.1 排除瞬态字段后断言相等）
- C-T02：Direct/Review/Race/Debate 合法状态/角色/排名边界；**缺必要复核→拒绝**（不伪造）；per-strategy 非法状态转换负例
- C-T03：Team 不同任务不排名；**Hybrid 跨基准比较拒绝**；循环 DAG→422；失败依赖→计划拒绝/停止传播
- C-T04：依赖满足/不满足→正确调度与集成验收；失败传播；无第二 Runner
- C-T05：重大分歧→按授权升级并记录原因；超预算→拒绝；已冻结候选不被覆盖
- C-T06：provider 失败/替补/不同模型/unknown usage→显式变化与降级（substitute_not_equivalent、model_combination_diff 记录；不静默 fallback）
- C-T07：token/金额/时长/并发实际与估计分列；未知口径告警；无虚构收费
- C-T08：非法版本/rubric/权限/恶意脚本→拒绝或禁执行；hash 冻结
- C-T09：包升级→历史不变、可选旧包、未知兼容版本阻断
- C-T10：六包 typical+counter→规则/模板实际可执行；领域限制真实（合成资料）
- C-T11：Agent/模板/策略 UI 与 CLI 闭环；配置不泄密（`GET /agents` 重脱敏负例）；成本未知可见
- C-T12：六策略真实或合成独立验收；**指定合成企业类任务包 + 固定四选手基线（claude/codex/agy/opencode）+ fixture 版本哈希**；完整 A/B 回归无 P0/P1

## 5. 验收矩阵

| ID | 判定 |
|---|---|
| C-T01..C-T10 | 单元/集成 RED→GREEN + 针对性负例 |
| C-T11 | Web/CLI e2e（HTTP 实跑） |
| C-T12 | 六策略合成端到端；A/B 全量回归（P0/P1=0） |
| 回归 | 全量套件 ≥455 继续绿；Gate A/B-a/B-b 既有测试不回退 |

## 6. 风险与边界

- 真实模型授权：D30 预算护栏内用本机既有 Agent/订阅/Magpie 路由做必要真实测试；不足如实 BLOCKED（不伪造）。**D18**：HTTP API 真实授权子项与人工核对继续 BLOCKED，合成测试不自证真实模型声明。
- Windows/Mac 渲染：沿用 Phase F 集中补验（D06）。
- **D11/D16**：纯标准库、无构建前端、不装全局软件。
- 不建设新网关/收费基础设施；usage 是事实账本，非计费系统。
- 六包内容为合成资料；不耦合外部审计仓库内部。
- schema union 类型：`arena/schema.py:_validate` 现仅支持单字符串 type——三个新 schema 的可空字段用专用校验器实现（或扩展 union 支持），并补 schema 契约测试。
